"""Builds the StationWalk database from an OpenStreetMap extract of Great Britain.

    python -m stationwalk build --extract great-britain-latest.osm.pbf --out stationwalk.sqlite
    python -m stationwalk build --download --work work/ --out stationwalk.sqlite

Only OpenStreetMap is read. Nothing is corrected or added by hand, and no other data
source is used (docs/method.md).

Steps (osmium-tool does the heavy reading):
 1. Optionally download Geofabrik's great-britain-latest.osm.pbf (about 2 GB).
 2. Put coordinates on every way, with the node index in a file on disk.
 3. Stations (railway=station or public_transport=station with ref:crs) and walking
    features (walkways, steps, lifts, platforms, entrances, ticket gates, roads).
    Platforms drawn as multipolygons bring their outer ways (osmium getid).
 4. One pass splits the features into boxes of BOX_METRES round each station.
 5. Each station: its walking graph, which platforms are joined to which, and a route
    for every ordered pair of its platforms.
 6. The database is written beside the old one and swapped in.

Peak memory is about 3 GB (step 2); the rest stays under 100 MB.
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import os
import re
import resource
import shutil
import subprocess
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from . import __version__, db as database
from .graph import Station, _tags, read_opl
from .route import pair

EXTRACT_URL = "https://download.geofabrik.de/europe/great-britain-latest.osm.pbf"
BOX_METRES = 500.0
LOC = "-f", "pbf,locations_on_ways=true"
WALK_TAGS = [
    "w/highway=footway,steps,path,pedestrian,corridor,elevator,living_street,platform,service,cycleway,"
    "unclassified,residential,tertiary,tertiary_link,secondary,secondary_link,primary,primary_link,road,"
    "trunk,trunk_link",
    "n/railway=level_crossing,crossing",
    "w/railway=platform", "w/public_transport=platform", "r/railway=platform", "r/public_transport=platform",
    "n/railway=train_station_entrance,subway_entrance", "n/entrance", "n/highway=elevator",
    "n/barrier=turnstile,ticket_barrier,full-height_turnstile",
    "w/building=train_station", "w/railway=station", "w/indoor", "w/area:highway",
    "r/indoor", "r/highway=pedestrian,footway,platform", "r/area:highway",
]


def log(*words):
    print(datetime.now().strftime("%H:%M:%S"), *words, flush=True)


def peak_mb() -> int:
    """The largest resident size of this process or any osmium it ran (Linux: KB)."""
    return max(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
               resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss) // 1024


def osmium(*args):
    subprocess.run(["osmium", *args], check=True)


def osmium_version() -> str:
    out = subprocess.run(["osmium", "--version"], capture_output=True, text=True).stdout
    return out.splitlines()[0] if out else "unknown"


def download(target: Path, url: str = EXTRACT_URL):
    part = target.with_suffix(".part")
    req = urllib.request.Request(url, headers={"User-Agent": f"StationWalk/{__version__}"})
    with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)
    part.rename(target)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def station_positions(opl_lines) -> dict[str, dict]:
    """CRS → {"lon", "lat", "name", "osm"} for every station feature tagged ref:crs. A
    way's position is the mean of its nodes. The first feature with a code wins."""
    found: dict[str, dict] = {}
    for line in opl_lines:
        m = re.search(r"ref:crs=([A-Za-z]{3})(?:,| |$)", line)
        if not m:
            continue
        crs = m.group(1).upper()
        if crs in found:
            continue
        if line.startswith("n"):
            p = re.search(r" x(-?[\d.]+) y(-?[\d.]+)", line)
            pts = [(float(p.group(1)), float(p.group(2)))] if p else []
        else:
            pts = [(float(a), float(b)) for a, b in re.findall(r"n\d+x(-?[\d.]+)y(-?[\d.]+)", line)]
        if not pts:
            continue
        fields = line.rstrip("\n").split(" ")
        tags = _tags(next((f[1:] for f in fields if f.startswith("T")), ""))
        found[crs] = {"lon": sum(x for x, _ in pts) / len(pts), "lat": sum(y for _, y in pts) / len(pts),
                      "name": tags.get("name"), "osm": fields[0]}
    return found


def split(opl_lines, positions: dict, out: Path, members: set[int], box_metres: float = BOX_METRES) -> int:
    """Writes each feature to the stations whose box it touches. A relation goes where
    its member ways went. `positions`: CRS → {"lon", "lat", ...}."""
    grid = {}
    for crs, where in positions.items():
        x, y = where["lon"], where["lat"]
        dy = box_metres / 110540
        dx = box_metres / (111320 * math.cos(math.radians(y)))
        for gx in range(math.floor((x - dx) * 100), math.floor((x + dx) * 100) + 1):
            for gy in range(math.floor((y - dy) * 100), math.floor((y + dy) * 100) + 1):
                grid.setdefault((gx, gy), []).append((crs, x - dx, y - dy, x + dx, y + dy))
    point = re.compile(r"x(-?[\d.]+)y(-?[\d.]+)")
    node = re.compile(r" x(-?[\d.]+) y(-?[\d.]+)")
    member = re.compile(r"w(\d+)@")
    went: dict[int, set] = {}
    buf: dict[str, list] = {}
    out.mkdir(parents=True, exist_ok=True)

    def flush():
        for crs, lines in buf.items():
            with open(out / f"{crs}.opl", "a") as f:
                f.writelines(lines)
        buf.clear()

    n = 0
    for line in opl_lines:
        n += 1
        hit = set()
        if line.startswith("r"):
            for wid in member.findall(line):
                hit |= went.get(int(wid), set())
        else:
            pts = [m.groups()] if line.startswith("n") and (m := node.search(line)) else \
                point.findall(line) if line.startswith("w") else []
            for a, b in pts:
                x, y = float(a), float(b)
                for crs, x0, y0, x1, y1 in grid.get((math.floor(x * 100), math.floor(y * 100)), ()):
                    if x0 <= x <= x1 and y0 <= y <= y1:
                        hit.add(crs)
            if line.startswith("w") and hit and int(line[1:line.index(" ")]) in members:
                went[int(line[1:line.index(" ")])] = hit
        for crs in hit:
            buf.setdefault(crs, []).append(line)
        if n % 500000 == 0:
            flush()
    flush()
    return n


def components(st: Station) -> dict[str, int]:
    """Platform → the number of the group of platforms joined to it on foot (1 is the
    largest group; ties go to the group whose first platform sorts first)."""
    groups: list[list[str]] = []
    seen: set = set()
    for ref in sorted(st.platforms, key=lambda r: (len(r), r)):
        if ref in seen:
            continue
        joined = st.component_of("P" + ref)
        group = [r for r in st.platforms if "P" + r in joined]
        seen.update(group)
        groups.append(group)
    groups.sort(key=lambda g: -len(g))
    return {ref: i + 1 for i, g in enumerate(groups) for ref in g}


def station_rows(crs: str, info: dict | None, st: Station, built: str):
    """The rows one station adds: (stations row, platform rows, pair rows)."""
    groups = components(st)
    islands = {}
    for a, b in st.islands:
        islands.setdefault(a, set()).add(b)
        islands.setdefault(b, set()).add(a)
    plats = []
    for ref, p in sorted(st.platforms.items()):
        polys = [pt for poly in p["polys"] for pt in poly]
        k = math.cos(math.radians(info["lat"])) if info else 1
        lon = lat = None
        if polys and info:
            # Back from the graph's local metres to degrees.
            lon = round(sum(x for x, _ in polys) / len(polys) / (111320 * k), 6)
            lat = round(sum(y for _, y in polys) / len(polys) / 110540, 6)
        plats.append((crs, ref, groups.get(ref), json.dumps(sorted(islands.get(ref, ()))), lon, lat))
    pairs = []
    for a, b in itertools.permutations(sorted(st.platforms), 2):
        p = pair(st, a, b)
        pairs.append((crs, a, b, p["via"], p.get("minutes"), p.get("sf_ok"), p.get("sf_via"),
                      p.get("sf_minutes"), json.dumps(p.get("lifts", []))))
    station = (crs, info.get("name") if info else None, info.get("osm") if info else None,
               round(info["lat"], 6) if info else None, round(info["lon"], 6) if info else None,
               len(st.platforms), max(groups.values(), default=0), st.signature(), built)
    return station, plats, pairs


def read_extract(extract: Path, work: Path, only: set[str] | None):
    """Steps 2 to 4. Returns (positions, station files folder, OSM replication date)."""
    withloc, stations_pbf, walk_pbf, members_pbf, all_pbf = (work / n for n in (
        "withloc.osm.pbf", "stations.osm.pbf", "walk.osm.pbf", "members.osm.pbf", "all.osm.pbf"))
    index = work / "nodes.idx"
    osmium("add-locations-to-ways", "-O", "-i", f"sparse_file_array,{index}", "--ignore-missing-nodes",
           "-o", str(withloc), str(extract))
    index.unlink(missing_ok=True)
    osmium("tags-filter", "-O", "-R", *LOC, "-o", str(stations_pbf), str(withloc),
           "nwr/railway=station", "nwr/public_transport=station")
    osmium("tags-filter", "-O", "-R", *LOC, "-o", str(walk_pbf), str(withloc), *WALK_TAGS)
    rels = subprocess.run(["osmium", "cat", "-t", "relation", "-f", "opl", str(walk_pbf)],
                          check=True, capture_output=True, text=True).stdout
    members = {int(w) for w in re.findall(r"w(\d+)@", rels)}
    (work / "members.txt").write_text("".join(f"w{w}\n" for w in sorted(members)))
    osmium("getid", "-O", *LOC, "-i", str(work / "members.txt"), "-o", str(members_pbf), str(withloc))
    osmium("merge", "-O", *LOC, "-o", str(all_pbf), str(walk_pbf), str(members_pbf))
    osm_date = subprocess.run(["osmium", "fileinfo", "-g", "header.option.osmosis_replication_timestamp",
                               str(extract)], capture_output=True, text=True).stdout.strip() or None
    cat = subprocess.Popen(["osmium", "cat", "-f", "opl,locations_on_ways", "-o", "-", str(stations_pbf)],
                           stdout=subprocess.PIPE, text=True)
    positions = station_positions(cat.stdout)
    cat.wait()
    if only:
        positions = {c: p for c, p in positions.items() if c in only}
    boxes = work / "stations"
    shutil.rmtree(boxes, ignore_errors=True)
    cat = subprocess.Popen(["osmium", "cat", "-f", "opl,locations_on_ways", "-o", "-", str(all_pbf)],
                           stdout=subprocess.PIPE, text=True)
    split(cat.stdout, positions, boxes, members)
    cat.wait()
    (work / "positions.json").write_text(json.dumps(positions))
    for p in (withloc, stations_pbf, walk_pbf, members_pbf, all_pbf, work / "members.txt"):
        p.unlink(missing_ok=True)
    return positions, boxes, osm_date


def build(boxes: Path, positions: dict, out: Path, provenance: dict) -> dict:
    """Step 5 and 6: a fresh database at `out` from the station files in `boxes`."""
    new = out.with_name(out.name + ".new")
    new.unlink(missing_ok=True)
    con = database.connect(new)
    built = datetime.now(timezone.utc).isoformat(timespec="seconds")
    counts = {"stations": 0, "platforms": 0, "pairs": 0, "pairsJoined": 0}
    for crs in sorted(positions):
        f = boxes / f"{crs}.opl"
        info = positions[crs]
        st = Station(read_opl(open(f)) if f.exists() else ({}, [], []), lat0=info["lat"] if info else None)
        station, plats, pairs = station_rows(crs, info, st, built)
        con.execute("INSERT INTO stations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", station)
        con.executemany("INSERT INTO platforms VALUES (?, ?, ?, ?, ?, ?)", plats)
        con.executemany("INSERT INTO pairs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", pairs)
        counts["stations"] += 1
        counts["platforms"] += len(plats)
        counts["pairs"] += len(pairs)
        counts["pairsJoined"] += sum(1 for p in pairs if p[3])
    meta = {**provenance, "built": built, "software": f"StationWalk {__version__}", "counts": json.dumps(counts),
            "licence": database.LICENCE, "attribution": database.ATTRIBUTION}
    con.executemany("INSERT OR REPLACE INTO meta VALUES (?, ?)", meta.items())
    con.commit()
    con.execute("VACUUM")
    con.close()
    os.replace(new, out)
    return counts


def main(argv=None):
    ap = argparse.ArgumentParser(prog="stationwalk build")
    ap.add_argument("--extract", type=Path, help="an .osm.pbf extract of Great Britain")
    ap.add_argument("--download", action="store_true", help=f"download the extract first ({EXTRACT_URL})")
    ap.add_argument("--work", type=Path, default=Path("work"), help="folder for intermediate files")
    ap.add_argument("--out", type=Path, default=Path("stationwalk.sqlite"))
    ap.add_argument("--only", help="CRS codes to build, comma separated (for testing)")
    ap.add_argument("--release", default="", help="the release tag to record in meta, e.g. db-2026-12-18")
    ap.add_argument("--reuse", action="store_true",
                    help="build from the station files a previous run left in --work, without reading the extract")
    args = ap.parse_args(argv)
    args.work.mkdir(parents=True, exist_ok=True)
    started = time.time()
    only = {c.strip().upper() for c in args.only.split(",")} if args.only else None
    prov_file = args.work / "provenance.json"
    if args.reuse:
        saved = args.work / "positions.json"
        # Without positions.json (station files from elsewhere) names and positions are blank.
        positions = json.loads(saved.read_text()) if saved.exists() else \
            {f.stem: None for f in (args.work / "stations").glob("*.opl")}
        if only:
            positions = {c: p for c, p in positions.items() if c in only}
        provenance = json.loads(prov_file.read_text()) if prov_file.exists() else {}
        boxes = args.work / "stations"
    else:
        extract = args.extract or args.work / "great-britain-latest.osm.pbf"
        if args.download:
            log("downloading", EXTRACT_URL)
            download(extract)
        log("reading", extract)
        provenance = {"extractUrl": EXTRACT_URL if args.download else "",
                      "extractFile": extract.name, "extractSha256": sha256(extract),
                      "osmium": osmium_version()}
        positions, boxes, osm_date = read_extract(extract, args.work, only)
        provenance["osmDate"] = osm_date or ""
        prov_file.write_text(json.dumps(provenance))
    counts = build(boxes, positions, args.out, {**provenance, "release": args.release})
    log("done", counts, "seconds", round(time.time() - started), "peak MB", peak_mb())
