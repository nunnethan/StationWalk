"""Walks between neighbouring stations over the street (StationWalk 0.2, 19 Dec 2026).

    python -m stationwalk links --extract great-britain-latest.osm.pbf --work work/ --db stationwalk.sqlite

Only OpenStreetMap is read, as for the walks inside stations (docs/method.md).

Stations are every OSM feature tagged railway=station, public_transport=station or
railway=tram_stop: National Rail stations (with ref:crs), Underground, DLR, Overground,
tram, Metro and subway stations. Features of one station drawn more than once (a node and
an area, both named alike, within DEDUPE_METRES) are one station.

For each National Rail station (ref:crs), a walk is worked out to every other station
within LINK_METRES in a straight line:
1. Each station's ways in: the station entrances mapped within ENTRANCE_METRES of it
   (railway=train_station_entrance, railway=subway_entrance, or entrance=* nodes tagged
   with railway=*) that lie on a walkable way. A National Rail station has no use for a
   subway_entrance, but has its own platforms too: wherever a mapped path meets one within
   PLATFORM_METRES of the station and nearer to it than to any other. (Until 0.3 Waterloo
   East's only way in was the Underground's at Southwark, and the walk from Waterloo 817 m
   by the streets, not over the footbridge.) With no entrance mapped, the walkable node
   nearest to the station too, within SNAP_METRES. From the station's point to that node is not walked
   over mapped paths: it is counted as estimated, at 1.2 m/s.
2. The quickest walk over OSM's walkable ways and public roads, at the speeds of route.py
   (1.2 m/s on the level, stairs, escalators and lifts slower). That part is mapped.
3. Nothing is added for walking inside either station to its platforms: a user adds that.
4. The names of the ways walked along, in order, with the metres along each (`streets`):
   names as OSM has them, null for a way without one.

The rows go into the `links` table of the StationWalk database (schema version 3).
"""
from __future__ import annotations

import argparse
import collections
import heapq
import json
import math
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from . import __version__, db as database
from .build import LOC, WALK_TAGS, log, osmium, peak_mb, sha256, split
from .graph import ROADS, _tags, is_platform, read_opl, walk_area, walkable
from .route import edge_cost

LINK_METRES = 1000.0
BOX_METRES = LINK_METRES + 400.0
ENTRANCE_METRES = 150.0
SNAP_METRES = 150.0
PLATFORM_METRES = 400.0
DEDUPE_METRES = 150.0
WALK = 1.2
# Walks longer than this aren't kept: a train or the Tube is the way.
MAX_SECONDS = 20 * 60
STATION_TAGS = ["nwr/railway=station", "nwr/public_transport=station", "n/railway=tram_stop"]
ENTRANCES = {"train_station_entrance", "subway_entrance"}


def metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Between two (lat, lon), near enough for a kilometre."""
    k = math.cos(math.radians((a[0] + b[0]) / 2))
    return math.hypot((a[0] - b[0]) * 110540, (a[1] - b[1]) * 111320 * k)


def kind_of(tags: dict) -> str:
    """train, subway, light_rail, tram, monorail...: the station tag, else what it is."""
    if tags.get("railway") == "tram_stop" or tags.get("tram") == "yes" and tags.get("train") != "yes":
        return "tram"
    return tags.get("station") or ("train" if tags.get("ref:crs") else "station")


def station_points(opl_lines) -> list[dict]:
    """Every station feature: {"key", "crs", "atco", "name", "kind", "lat", "lon", "osm"}.
    `key` is the CRS for a National Rail station, else naptan:AtcoCode, else the OSM id."""
    found: list[dict] = []
    for line in opl_lines:
        fields = line.rstrip("\n").split(" ")
        if not fields or not fields[0]:
            continue
        tags = _tags(next((f[1:] for f in fields if f.startswith("T")), ""))
        if line.startswith("n"):
            p = re.search(r" x(-?[\d.]+) y(-?[\d.]+)", line)
            pts = [(float(p.group(1)), float(p.group(2)))] if p else []
        else:
            pts = [(float(a), float(b)) for a, b in re.findall(r"n\d+x(-?[\d.]+)y(-?[\d.]+)", line)]
        if not pts:
            continue
        crs = (tags.get("ref:crs") or "").strip().upper()
        crs = crs if re.fullmatch(r"[A-Z]{3}", crs) else ""
        atco = (tags.get("naptan:AtcoCode") or "").split(";")[0].strip()
        found.append({"key": crs or atco or fields[0], "crs": crs, "atco": atco, "name": tags.get("name") or "",
                      "kind": kind_of(tags), "osm": fields[0],
                      "lon": sum(x for x, _ in pts) / len(pts), "lat": sum(y for _, y in pts) / len(pts)})
    return dedupe(found)


def _same_name(a: str, b: str) -> bool:
    clean = lambda s: re.sub(r"\b(underground|station|rail|dlr|tram stop|stop)\b|[^a-z0-9]", "", s.lower())  # noqa: E731
    return bool(a) and clean(a) == clean(b)


def dedupe(points: list[dict]) -> list[dict]:
    """One feature per station: a CRS beats an AtcoCode beats an OSM id; a node beats an
    area. Features with one CRS, or alike names and kinds close together, are one."""
    order = sorted(points, key=lambda p: (not p["crs"], not p["atco"], not p["osm"].startswith("n")))
    kept: list[dict] = []
    by_crs: dict[str, dict] = {}
    for p in order:
        if p["crs"]:
            if p["crs"] in by_crs:
                continue
            by_crs[p["crs"]] = p
            kept.append(p)
            continue
        if any(q["kind"] == p["kind"] and not q["crs"] and _same_name(q["name"], p["name"]) and
               metres((q["lat"], q["lon"]), (p["lat"], p["lon"])) < DEDUPE_METRES for q in kept):
            continue
        kept.append(p)
    return kept


def neighbours(points: list[dict]) -> dict[str, list[dict]]:
    """CRS → the stations within LINK_METRES of it."""
    grid: dict[tuple[int, int], list[dict]] = {}
    for p in points:
        grid.setdefault((int(p["lat"] * 100), int(p["lon"] * 60)), []).append(p)
    out: dict[str, list[dict]] = {}
    for p in points:
        if not p["crs"]:
            continue
        gy, gx = int(p["lat"] * 100), int(p["lon"] * 60)
        near = [q for dy in (-1, 0, 1) for dx in (-1, 0, 1) for q in grid.get((gy + dy, gx + dx), ())
                if q is not p and metres((p["lat"], p["lon"]), (q["lat"], q["lon"])) <= LINK_METRES]
        if near:
            out[p["crs"]] = near
    return out


class Streets:
    """The walking graph round one station: OSM's walkable ways and public roads
    (graph.walkable), and areas walked across (graph.walk_area) by way of their centre.
    Lighter than graph.Station, which also finds platforms: a box here is 3 km across."""

    def __init__(self, data, lat0: float, lon0: float):
        nodes, ways, rels = data
        self.k = math.cos(math.radians(lat0))
        self.pos: dict = {}
        self.adj = collections.defaultdict(list)
        P = lambda nid: (nodes[nid][0] * 111320 * self.k, nodes[nid][1] * 110540)  # noqa: E731
        for wid, ids, t in ways:
            ids = [i for i in ids if i in nodes]
            if walkable(t):
                h = t.get("highway")
                kind = "level"
                if h == "steps":
                    kind = "escalator" if t.get("conveying") in ("yes", "forward", "backward", "reversible") else "stairs"
                elif h == "elevator":
                    kind = "lift"
                # (a way that's railway too has the line's name, not a street's)
                road, name = h in ROADS, None if t.get("railway") else (t.get("name") or "").strip() or None
                for a, b in zip(ids, ids[1:]):
                    pa, pb = P(a), P(b)
                    self.pos[a], self.pos[b] = pa, pb
                    m = math.dist(pa, pb)
                    self.adj[a].append((b, m, kind, road, name))
                    self.adj[b].append((a, m, kind, road, name))
            elif len(ids) > 3 and ids[0] == ids[-1] and walk_area(t):
                self._area(f"A{wid}", ids, P)
        self.platforms = self._platforms(ways, rels, P)
        self.tags = nodes
        self.entrances = [nid for nid, n in nodes.items() if nid in self.adj and
                          (n[2].get("railway") in ENTRANCES or (n[2].get("entrance") and n[2].get("railway")))]

    def _platforms(self, ways, rels, P) -> list[tuple[tuple[float, float], list]]:
        """(centre, the nodes where a mapped path meets it) for each railway platform."""
        nodes_of = {wid: ids for wid, ids, _ in ways}
        drawn = [(ids, t) for _, ids, t in ways] + [
            ([i for kind, ref, _ in members if kind == "w" for i in nodes_of.get(ref, ())], t) for _, members, t in rels]
        out = []
        for ids, t in drawn:
            metro = any(t.get(k) == "yes" for k in ("subway", "light_rail", "tram", "monorail")) and t.get("train") != "yes"
            if not is_platform(t) or metro or (t.get("name") or "").endswith(" Line"):
                continue
            on = [i for i in dict.fromkeys(ids) if i in self.adj]
            if on:
                pts = [self.pos[i] for i in on]
                out.append(((sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)), on))
        return out

    def _area(self, hub, ids, P):
        on = [i for i in dict.fromkeys(ids) if i in self.adj]
        if not on:
            return
        pts = [P(i) for i in ids]
        centre = (sum(q[0] for q in pts) / len(pts), sum(q[1] for q in pts) / len(pts))
        self.pos[hub] = centre
        for i in on:
            m = math.dist(centre, self.pos[i])
            self.adj[hub].append((i, m, "level", False, None))
            self.adj[i].append((hub, m, "level", False, None))

    def local(self, lat: float, lon: float) -> tuple[float, float]:
        return lon * 111320 * self.k, lat * 110540

    def ways_in(self, p: dict, others: list[dict] = ()) -> list[tuple[object, float]]:
        """(graph node, metres not on mapped paths) for a station's ways in. `others`: the
        stations near it, as a platform belongs to the nearest."""
        here = self.local(p["lat"], p["lon"])
        pos = self.pos
        rail = bool(p["crs"]) and p["kind"] not in ("subway", "light_rail", "tram", "monorail")
        doors = [(n, math.dist(here, pos[n])) for n in self.entrances if n in pos
                 and not (rail and self.tags[n][2].get("railway") == "subway_entrance")]
        doors = [(n, d) for n, d in doors if d <= ENTRANCE_METRES]
        mapped = bool(doors)        # with platforms alone, the nearest path stays a way in too: some aren't joined to it
        if rail:
            rivals = [self.local(q["lat"], q["lon"]) for q in others if q["crs"] and q["crs"] != p["crs"]]
            for centre, on in self.platforms:
                away = math.dist(here, centre)
                if away <= PLATFORM_METRES and all(away <= math.dist(r, centre) for r in rivals):
                    doors += [(n, 0.0) for n in on]
        out = [(n, 0.0) for n in dict.fromkeys(n for n, _ in doors)]
        if mapped:
            return out
        best = None
        for n, q in pos.items():
            if isinstance(n, str) or n not in self.adj:
                continue
            d = math.dist(here, q)
            if d <= SNAP_METRES and (best is None or d < best[1]):
                best = (n, d)
        return out + ([best] if best else [])

    def walk(self, start: list[tuple[object, float]], targets: dict[str, list[tuple[object, float]]]) -> dict:
        """The quickest walk from the start to each target: key → (seconds, mapped metres,
        estimated metres, metres on roads, [[name or None, metres], …] along the way)."""
        dist: dict = {}
        came: dict = {}
        heap = []
        tie = 0
        for n, gap in start:
            s = gap / WALK
            if s < dist.get(n, (1e18,))[0]:
                dist[n] = (s, 0.0, gap, 0.0)
                tie += 1
                heap.append((s, tie, n))
        heapq.heapify(heap)
        wanted: dict[object, list[tuple[str, float]]] = {}
        for key, ways in targets.items():
            for n, gap in ways:
                wanted.setdefault(n, []).append((key, gap))
        found: dict[str, tuple] = {}
        left = {k for k in targets if targets[k]}
        while heap and left:
            s, _, n = heapq.heappop(heap)
            if s > dist[n][0]:
                continue
            if s > MAX_SECONDS:
                break
            _, mapped, est, road = dist[n]
            for key, gap in wanted.get(n, ()):
                total = s + gap / WALK
                if key not in found or total < found[key][0]:
                    found[key] = (total, mapped, est + gap, road, self._streets(came, n))
                left.discard(key)
            for m, length, kind, on_road, name in self.adj[n]:
                ns = s + edge_cost(length, kind)
                if ns < dist.get(m, (1e18,))[0]:
                    dist[m] = (ns, mapped + length, est, road + (length if on_road else 0.0))
                    came[m] = (n, name, length)
                    tie += 1
                    heapq.heappush(heap, (ns, tie, m))
        return found


    @staticmethod
    def _streets(came: dict, end) -> list[list]:
        """The ways walked along to `end`, in order, those of one name together."""
        out: list[list] = []
        while end in came:
            end, name, length = came[end]
            if out and out[-1][0] == name:
                out[-1][1] += length
            else:
                out.append([name, length])
        return [[name, round(m)] for name, m in reversed(out)]


def link_rows(crs: str, here: dict, near: list[dict], data) -> list[tuple]:
    streets = Streets(data, here["lat"], here["lon"])
    start = streets.ways_in(here, near)
    targets = {q["key"]: streets.ways_in(q, [here, *near]) for q in near}
    found = streets.walk(start, targets) if start else {}
    rows = []
    for q in near:
        straight = metres((here["lat"], here["lon"]), (q["lat"], q["lon"]))
        got = found.get(q["key"])
        if got is None or got[0] > MAX_SECONDS:
            rows.append((crs, q["key"], q["crs"] or None, q["atco"] or None, q["name"], q["kind"], q["osm"],
                         round(q["lat"], 6), round(q["lon"], 6), round(straight), None, None, None, None, None, None))
            continue
        seconds, mapped, est, road, along = got
        rows.append((crs, q["key"], q["crs"] or None, q["atco"] or None, q["name"], q["kind"], q["osm"],
                     round(q["lat"], 6), round(q["lon"], 6), round(straight), round(seconds),
                     math.ceil(seconds / 60), round(mapped), round(est), round(road), json.dumps(along, ensure_ascii=False)))
    return rows


def read_extract(extract: Path, work: Path) -> tuple[list[dict], Path]:
    """Every station, and the walking features in a box round each National Rail station
    with a neighbour (work/links/CRS.opl)."""
    withloc, stations_pbf, walk_pbf = (work / n for n in ("withloc.osm.pbf", "stations.osm.pbf", "walk.osm.pbf"))
    index = work / "nodes.idx"
    osmium("add-locations-to-ways", "-O", "-i", f"sparse_file_array,{index}", "--ignore-missing-nodes",
           "-o", str(withloc), str(extract))
    index.unlink(missing_ok=True)
    osmium("tags-filter", "-O", "-R", *LOC, "-o", str(stations_pbf), str(withloc), *STATION_TAGS)
    osmium("tags-filter", "-O", "-R", *LOC, "-o", str(walk_pbf), str(withloc), *WALK_TAGS)
    withloc.unlink(missing_ok=True)
    cat = subprocess.Popen(["osmium", "cat", "-f", "opl,locations_on_ways", "-o", "-", str(stations_pbf)],
                           stdout=subprocess.PIPE, text=True)
    points = station_points(cat.stdout)
    cat.wait()
    near = neighbours(points)
    positions = {p["crs"]: p for p in points if p["crs"] in near}
    boxes = work / "links"
    import shutil
    shutil.rmtree(boxes, ignore_errors=True)
    cat = subprocess.Popen(["osmium", "cat", "-f", "opl,locations_on_ways", "-o", "-", str(walk_pbf)],
                           stdout=subprocess.PIPE, text=True)
    split(cat.stdout, positions, boxes, set(), box_metres=BOX_METRES)
    cat.wait()
    import json
    (work / "points.json").write_text(json.dumps(points))
    for p in (stations_pbf, walk_pbf):
        p.unlink(missing_ok=True)
    return points, boxes


def build_links(points: list[dict], boxes: Path, db_path: Path, extract_sha: str = "", release: str = "") -> dict:
    near = neighbours(points)
    by_crs = {p["crs"]: p for p in points if p["crs"]}
    con = database.connect(db_path)
    con.execute("DELETE FROM links")
    counts = {"stations": 0, "links": 0, "walked": 0, "mappedMetres": 0, "estimatedMetres": 0}
    for crs in sorted(near):
        f = boxes / f"{crs}.opl"
        data = read_opl(open(f)) if f.exists() else ({}, [], [])
        rows = link_rows(crs, by_crs[crs], near[crs], data)
        con.executemany(f"INSERT OR REPLACE INTO links VALUES ({', '.join('?' * 16)})", rows)
        counts["stations"] += 1
        counts["links"] += len(rows)
        for r in rows:
            if r[10] is not None:
                counts["walked"] += 1
                counts["mappedMetres"] += r[12]
                counts["estimatedMetres"] += r[13]
    con.execute("INSERT OR REPLACE INTO meta VALUES ('links', ?)", (str(counts),))
    con.execute("INSERT OR REPLACE INTO meta VALUES ('schema', ?)", (database.SCHEMA_VERSION,))
    con.execute("INSERT OR REPLACE INTO meta VALUES ('linksExtractSha256', ?)", (extract_sha,))
    con.execute("INSERT OR REPLACE INTO meta VALUES ('linksSoftware', ?)", (f"StationWalk {__version__}",))
    con.execute("INSERT OR REPLACE INTO meta VALUES ('linksBuilt', ?)", (datetime.now(timezone.utc).isoformat(timespec="seconds"),))
    if release:      # these walks made again for a database already released: a release of its own
        con.execute("INSERT OR REPLACE INTO meta VALUES ('release', ?)", (release,))
    con.commit()
    con.close()
    return counts


def main(argv=None):
    ap = argparse.ArgumentParser(prog="stationwalk links")
    ap.add_argument("--extract", type=Path)
    ap.add_argument("--work", type=Path, default=Path("work"))
    ap.add_argument("--db", type=Path, default=Path("stationwalk.sqlite"))
    ap.add_argument("--reuse", action="store_true", help="use the boxes a previous run left in --work")
    ap.add_argument("--release", default="", help="the release tag to record, when only these walks are made again, e.g. db-2026-12-18-r2")
    args = ap.parse_args(argv)
    args.work.mkdir(parents=True, exist_ok=True)
    started = time.time()
    import json
    import sqlite3
    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    built_from = dict(con.execute("SELECT key, value FROM meta")).get("extractSha256", "")
    con.close()
    if args.reuse:
        points, boxes = json.loads((args.work / "points.json").read_text()), args.work / "links"
        extract_sha = json.loads((args.work / "links-extract.json").read_text())["sha256"] \
            if (args.work / "links-extract.json").exists() else ""
    else:
        extract_sha = sha256(args.extract)
        if built_from and extract_sha != built_from:
            log("the database was built from a different extract; build both from the same file")
            return 1
        log("reading", args.extract)
        points, boxes = read_extract(args.extract, args.work)
        (args.work / "links-extract.json").write_text(json.dumps({"sha256": extract_sha}))
    log("stations", len(points))
    counts = build_links(points, boxes, args.db, extract_sha, args.release)
    log("done", counts, "seconds", round(time.time() - started), "peak MB", peak_mb())
