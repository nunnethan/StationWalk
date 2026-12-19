"""A station's walking graph from OpenStreetMap (read only, never corrected by hand).

The input is osmium's text format (OPL) with coordinates on ways
(`osmium cat -f opl,locations_on_ways`), or an Overpass JSON extract.

- Nodes are OSM nodes on walkable ways, plus one node per platform ("P9").
- Edges are way segments, typed level, stairs, escalator, lift, ramp; flagged bridge,
  tunnel, indoor, level=n.
- A platform joins every walkable node on or inside its outline. Platforms drawn as a
  multipolygon relation (outer ways joined into rings) count like platform ways.
- Platforms sharing OSM nodes (two faces of one island, a bay at the end of another)
  are joined directly.
"""
from __future__ import annotations

import collections
import json
import math
import re

WALKABLE = {"footway", "steps", "path", "pedestrian", "corridor", "elevator", "living_street", "platform"}
# Public roads, walked where a station's platforms are joined only by the street, a road
# bridge or a level crossing (most small stations: without roads, the platforms of
# hundreds of stations weren't joined to each other). Motorways and trunk roads are not walked.
ROADS = {"residential", "unclassified", "tertiary", "tertiary_link", "secondary", "secondary_link",
         "primary", "primary_link", "service", "road"}
GATES = {"turnstile", "ticket_barrier", "full-height_turnstile"}
REF = re.compile(r"^\d+[A-Z]?$|^[A-Z]$")


# --- Reading OSM ------------------------------------------------------------------------

def _unescape(s: str) -> str:
    """OPL writes special characters as %hex%: "%20%" is a space."""
    if "%" not in s:
        return s
    return re.sub(r"%([0-9a-fA-F]+)%", lambda m: chr(int(m.group(1), 16)), s)


def _tags(field: str) -> dict[str, str]:
    out = {}
    if field:
        for kv in field.split(","):
            k, _, v = kv.partition("=")
            out[_unescape(k)] = _unescape(v)
    return out


def read_opl(lines) -> tuple[dict, list, list]:
    """nodes {id: (lon, lat, tags)}, ways [(id, [node ids], tags)], relations
    [(id, [(type, id, role)], tags)]. Ways bring their nodes' coordinates."""
    nodes, ways, rels = {}, [], []
    for line in lines:
        parts = line.rstrip("\n").split(" ")
        if not parts or not parts[0]:
            continue
        kind, oid = parts[0][0], int(parts[0][1:])
        f = {p[0]: p[1:] for p in parts[1:] if p}
        tags = _tags(f.get("T", ""))
        if kind == "n":
            if "x" in f and f["x"]:
                old = nodes.get(oid)
                nodes[oid] = (float(f["x"]), float(f["y"]), tags or (old[2] if old else {}))
        elif kind == "w":
            ids = []
            for ref in filter(None, f.get("N", "").split(",")):
                m = re.match(r"n(-?\d+)(?:x(-?[\d.]+)y(-?[\d.]+))?", ref)
                if not m:
                    continue
                nid = int(m.group(1)); ids.append(nid)
                if m.group(2) and nid not in nodes:
                    nodes[nid] = (float(m.group(2)), float(m.group(3)), {})
            ways.append((oid, ids, tags))
        elif kind == "r":
            members = []
            for ref in filter(None, f.get("M", "").split(",")):
                m = re.match(r"([nwr])(-?\d+)@(.*)", ref)
                if m:
                    members.append((m.group(1), int(m.group(2)), _unescape(m.group(3))))
            rels.append((oid, members, tags))
    return nodes, ways, rels


def read_overpass(path) -> tuple[dict, list, list]:
    d = json.load(open(path))
    nodes, ways, rels = {}, [], []
    for e in d["elements"]:
        if e["type"] == "node":
            old = nodes.get(e["id"])
            nodes[e["id"]] = (e["lon"], e["lat"], e.get("tags") or (old[2] if old else {}))
        elif e["type"] == "way":
            ways.append((e["id"], e["nodes"], e.get("tags", {})))
        elif e["type"] == "relation":
            rels.append((e["id"], [(m["type"][0], m["ref"], m.get("role", "")) for m in e.get("members", [])],
                         e.get("tags", {})))
    return nodes, ways, rels


# --- Geometry ---------------------------------------------------------------------------

def dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def point_in_poly(p, poly):
    x, y = p
    inside = False
    for i in range(len(poly)):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % len(poly)]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def seg_dist(p, a, b):
    ax, ay = a
    bx, by = b
    px, py = p
    dx, dy = bx - ax, by - ay
    length = dx * dx + dy * dy
    t = 0 if length == 0 else max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / length))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def rings(way_nodes: list[list[int]]) -> list[list[int]]:
    """Outer ways of a multipolygon joined end to end into closed rings."""
    pending = [list(w) for w in way_nodes if len(w) > 1]
    out = []
    while pending:
        ring = pending.pop(0)
        grew = True
        while ring[0] != ring[-1] and grew:
            grew = False
            for i, w in enumerate(pending):
                if w[0] == ring[-1]:
                    ring += w[1:]
                elif w[-1] == ring[-1]:
                    ring += w[-2::-1]
                elif w[-1] == ring[0]:
                    ring = w[:-1] + ring
                elif w[0] == ring[0]:
                    ring = w[:0:-1] + ring
                else:
                    continue
                pending.pop(i)
                grew = True
                break
        out.append(ring)
    return out


def _level(t: dict, h) -> str:
    """Which level a way or area is on, as a word to compare: its level tag, else
    "bridge"/"tunnel", else "0"."""
    if t.get("level"):
        return t["level"].split(";")[0].strip()
    if t.get("bridge") and t.get("bridge") != "no":
        return "bridge"
    if t.get("tunnel") and t.get("tunnel") != "no":
        return "tunnel"
    if t.get("layer") and t.get("layer") not in ("0",):
        return "layer" + t["layer"]
    return "0"


def walkable(t: dict) -> bool:
    h = t.get("highway")
    if t.get("access") in ("private", "no") and t.get("foot") not in ("yes", "designated"):
        return False
    if t.get("foot") == "no":
        return False
    if h in WALKABLE or h in ROADS:
        return True
    return h in ("cycleway", "trunk", "trunk_link") and t.get("foot") in ("yes", "designated")


AREA_HIGHWAYS = {"pedestrian", "footway", "platform"}
INDOOR_AREAS = {"area", "corridor", "room"}


def walk_area(t: dict) -> bool:
    """A space walked across, not along: a concourse or hall drawn as an area. Walked
    only round their edges, areas left platforms apart at Edinburgh, Cardiff Central,
    Sheffield, Haymarket and Glasgow Central."""
    if t.get("access") in ("private", "no") or t.get("foot") == "no":
        return False
    return (t.get("area") == "yes" and t.get("highway") in AREA_HIGHWAYS) \
        or t.get("area:highway") in AREA_HIGHWAYS or t.get("indoor") in INDOOR_AREAS \
        or (is_platform(t) and t.get("area") != "no")


def is_platform(t: dict) -> bool:
    return t.get("railway") == "platform" or (
        t.get("public_transport") == "platform" and t.get("train") != "no" and t.get("highway") != "bus_stop"
        and t.get("bus") != "yes")


def platform_refs(t: dict) -> list[str]:
    """Platform numbers a platform carries: "9;10" is two, "9A" also counts as 9."""
    ref = t.get("ref") or t.get("local_ref")
    if not ref:
        return []
    out = []
    for r in ref.replace(",", ";").split(";"):
        r = r.strip().upper().removeprefix("PLATFORM ").strip()
        if not REF.match(r):
            continue
        out.append(r)
        m = re.match(r"^(\d+)[A-Z]$", r)
        if m:
            out.append(m.group(1))
    return list(dict.fromkeys(out))


class Station:
    """A station's walking graph. `data` is (nodes, ways, relations) from read_opl or
    read_overpass."""

    def __init__(self, data, lat0: float | None = None):
        nodes, ways, rels = data
        self.nodes = nodes
        if lat0 is None:
            lat0 = sum(n[1] for n in nodes.values()) / max(1, len(nodes))
        k = math.cos(math.radians(lat0))
        self.P = lambda nid: (nodes[nid][0] * 111320 * k, nodes[nid][1] * 110540)
        self.pos: dict = {}
        self.adj = collections.defaultdict(list)    # node -> [(other, metres, kind, flags)]
        self.platforms: dict[str, dict] = {}         # ref -> {"polys", "nodes", "access", "centre"}
        self.lifts = {nid: n[2] for nid, n in nodes.items() if n[2].get("highway") == "elevator"}
        self.level_crossings = {nid for nid, n in nodes.items() if n[2].get("railway") in ("level_crossing", "crossing")}
        self.road_nodes: set = set()
        self.node_level: dict = {}
        self.barriers = {nid for nid, n in nodes.items() if n[2].get("barrier") in GATES
                         and n[2].get("access") not in ("no", "private")}
        self._build(ways, rels)

    def _add(self, a, b, m, kind, flags):
        self.adj[a].append((b, m, kind, flags))
        self.adj[b].append((a, m, kind, flags))

    def _platform(self, refs, outline_ids: list[list[int]]):
        polys = [[self.P(i) for i in ring if i in self.nodes] for ring in outline_ids]
        polys = [p for p in polys if len(p) >= 2]
        if not polys:
            return
        ids = {i for ring in outline_ids for i in ring}
        for r in refs:
            e = self.platforms.setdefault(r, {"polys": [], "nodes": set()})
            e["polys"] += polys
            e["nodes"] |= ids

    def _build(self, ways, rels):
        by_id = {w[0]: w for w in ways}
        for _, ids, t in ways:
            if is_platform(t) and (refs := platform_refs(t)):
                self._platform(refs, [ids])
            if not walkable(t):
                continue
            h = t.get("highway")
            kind = "level"
            if h == "steps":
                kind = "escalator" if t.get("conveying") in ("yes", "forward", "backward", "reversible") else "stairs"
            elif h == "elevator":
                kind = "lift"
            elif t.get("incline") and t.get("incline") not in ("0", "0%", "no"):
                kind = "ramp"
            flags = set()
            if t.get("bridge") and t.get("bridge") != "no":
                flags.add("bridge")
            if t.get("tunnel") and t.get("tunnel") != "no":
                flags.add("tunnel")
            if t.get("indoor") and t.get("indoor") != "no":
                flags.add("indoor")
            if t.get("level"):
                flags.add("level=" + t["level"])
            if h in ROADS:
                flags.add("road")
            if t.get("name") and (flags & {"bridge", "tunnel"}):
                flags.add("name=" + t["name"])
            flags = frozenset(flags)
            ids = [i for i in ids if i in self.nodes]
            if h in ROADS:
                self.road_nodes.update(ids)
            for a, b in zip(ids, ids[1:]):
                pa, pb = self.P(a), self.P(b)
                self.pos[a], self.pos[b] = pa, pb
                self._add(a, b, dist(pa, pb), kind, flags)
                if kind == "level":
                    lv = _level(t, h)
                    self.node_level.setdefault(a, lv)
                    self.node_level.setdefault(b, lv)
        # Hubs: "A…" a concourse or hall, "AP…" a platform drawn as an area.
        areas = [(("AP" if is_platform(t) else "A") + str(wid), [ids], t) for wid, ids, t in ways if len(ids) > 3 and ids[0] == ids[-1] and walk_area(t)]
        for rid, members, t in rels:
            outer = [by_id[m[1]][1] for m in members if m[0] == "w" and m[1] in by_id and m[2] in ("outer", "")]
            if is_platform(t) and (refs := platform_refs(t)):
                self._platform(refs, rings(outer))
            if walk_area(t) and outer:
                areas.append((("AP" if is_platform(t) else "A") + f"{rid}r", rings(outer), t))
        for hub, outlines, t in areas:
            self._area(hub, outlines, t)
        for ref, p in self.platforms.items():
            pts = [q for poly in p["polys"] for q in poly]
            p["centre"] = (sum(q[0] for q in pts) / len(pts), sum(q[1] for q in pts) / len(pts))
            x0 = min(q[0] for q in pts) - 1.5
            x1 = max(q[0] for q in pts) + 1.5
            y0 = min(q[1] for q in pts) - 1.5
            y1 = max(q[1] for q in pts) + 1.5
            access = []
            for nid, q in self.pos.items():
                if isinstance(nid, str) or not (x0 <= q[0] <= x1 and y0 <= q[1] <= y1):
                    continue
                if any(point_in_poly(q, poly) or min(seg_dist(q, poly[i], poly[(i + 1) % len(poly)])
                                                     for i in range(len(poly))) < 1.5 for poly in p["polys"]):
                    access.append(nid)
            p["access"] = access
        for ref, p in self.platforms.items():
            node = "P" + ref
            self.pos[node] = p["centre"]
            for nid in p["access"]:
                self._add(node, nid, dist(p["centre"], self.pos[nid]), "platform", frozenset({"on-platform:" + ref}))
        refs = sorted(self.platforms)
        self.islands = []
        for i, a in enumerate(refs):
            for b in refs[i + 1:]:
                if self.platforms[a]["nodes"] & self.platforms[b]["nodes"]:
                    self.islands.append((a, b))
                    self._add("P" + a, "P" + b, dist(self.platforms[a]["centre"], self.platforms[b]["centre"]),
                              "platform", frozenset({"same-island"}))

    def _area(self, hub, outlines, t):
        """Joins every walkable node on or inside an area to a node at its centre, so
        the area can be crossed (straight across, by way of the centre)."""
        polys = [[self.P(i) for i in ring if i in self.nodes] for ring in outlines]
        polys = [p for p in polys if len(p) >= 3]
        if not polys:
            return
        pts = [q for poly in polys for q in poly]
        x0, x1 = min(q[0] for q in pts) - 1.5, max(q[0] for q in pts) + 1.5
        y0, y1 = min(q[1] for q in pts) - 1.5, max(q[1] for q in pts) + 1.5
        # The outline itself is walked: a platform or a door sharing an edge with the
        # area is joined to it, even where no footpath is drawn (as at Sheffield).
        on = {i for ring in outlines for i in ring if i in self.nodes}
        for i in on:
            self.pos.setdefault(i, self.P(i))
        # Inside it, only paths on the area's own level: not a bridge or platform drawn
        # over a concourse below (as at London Bridge).
        level = _level(t, None)
        for nid, q in list(self.pos.items()):
            if nid in on or isinstance(nid, str) or not (x0 <= q[0] <= x1 and y0 <= q[1] <= y1):
                continue
            if self.node_level.get(nid, "?") == level and any(point_in_poly(q, poly) for poly in polys):
                on.add(nid)
        if not on:
            return
        centre = (sum(q[0] for q in pts) / len(pts), sum(q[1] for q in pts) / len(pts))
        flags = set()
        if t.get("indoor") and t.get("indoor") != "no":
            flags.add("indoor")
        if t.get("level"):
            flags.add("level=" + t["level"].split(";")[0])
        flags = frozenset(flags)
        self.pos[hub] = centre
        for nid in on:
            self._add(hub, nid, dist(centre, self.pos[nid]), "level", flags)

    def component_of(self, start) -> set:
        seen = {start}
        stack = [start]
        while stack:
            a = stack.pop()
            for b, *_ in self.adj[a]:
                if b not in seen:
                    seen.add(b)
                    stack.append(b)
        return seen

    def signature(self) -> str:
        """What the sentence depends on, to notice when a rebuild changed a station:
        its platforms, lifts, and bridges and tunnels."""
        crossings = sorted({f for edges in self.adj.values() for *_, flags in edges for f in flags
                            if f in ("bridge", "tunnel") or f.startswith("name=")})
        return json.dumps([sorted(self.platforms), len(self.lifts), crossings])
