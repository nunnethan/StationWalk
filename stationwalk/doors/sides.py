"""Which side the doors open.

For a station, a platform number and the station before, the answer is "left", "right" or
None with the reason. Left and right are as somebody facing the way the train goes sees them.

 1. What is beside each track: from points every few metres along the track, look straight out
    to the left and to the right. The first thing met within REACH metres counts: a platform,
    or another track (then any platform behind it belongs to that other track).
 2. A platform on both sides: the number decides, when the one opposite has a number of its
    own and it's another. If the one opposite has the same number or none, a fence or wall
    along nearly all of its edge can settle it. Otherwise there's no answer. Platforms tagged
    as disused don't count at all.
 3. Which tracks could be platform N: those beside a platform or a platform edge that carries
    N and no other number, or those with a stop position numbered N (which
    also gives a number to a platform that has none of its own).
 4. Which way the train comes in: follow the tracks from the station before, never turning
    sharper than MAX_TURN at a point, to each end of those tracks.
 5. The side, for every stretch of every track that could be N. One that differs is enough
    for no answer.
 6. Keeping left: on a through line with another track only to the train's left, this would be
    the wrong track for its direction. Either the train is running the unusual way or the
    number is on the wrong platform in OpenStreetMap, and nothing says which: no answer.
    The same goes for a track tagged with a normal direction that isn't the train's.
"""
from __future__ import annotations

import heapq
import math
from collections import defaultdict

from .osm import ROUTE

REACH = 5.0         # metres from the middle of a track to its platform, at most
STEP = 4.0          # metres between looks along a track
MAX_TURN = 50.0     # degrees a train can turn at one point
PARALLEL = 30.0     # degrees between a track and the platform edge beside it, at most
BOX = 700.0         # metres round a station in which its platforms are looked for
NEIGHBOUR = 20.0    # metres to the next running line, at most (an island can be between)
THROUGH = 1000.0    # metres a line goes on past the platform, at least, to be a through line
METRO_AWAY = 150.0  # Waterloo's Underground marker is nearer platforms 15 to 24 than its own is
MIN_RUN = 40.0      # metres of track beside the platform, at least
CRUMB = 0.15        # a track beside less than this share of the longest one is only passing
FENCE_BEHIND = 1.2  # metres from the platform's edge back to a fence that closes it off, at most
FENCED, OPEN = 0.9, 0.1     # shares of the platform fenced for it to be shut, and not to be
OTHER_WAY = 2.0     # coming in from the other end must be this many times further
DETOUR = 1.5        # a platform this many times further by rail than the nearest: not this line


def kx(lat7: float) -> float:
    return 0.0111320 * math.cos(math.radians(lat7 / 1e7))


KY = 0.0110540


def metres(a, b) -> float:
    return math.hypot((b[0] - a[0]) * kx(a[1]), (b[1] - a[1]) * KY)


def turn(a, b, c) -> float:
    k = kx(b[1])
    x1, y1, x2, y2 = (b[0] - a[0]) * k, (b[1] - a[1]) * KY, (c[0] - b[0]) * k, (c[1] - b[1]) * KY
    return abs(math.degrees(math.atan2(x1 * y2 - y1 * x2, x1 * x2 + y1 * y2)))


def share(rows, which: int) -> float:
    """The share, by length, of rows with this yes-or-no column set."""
    return sum(r[2] for r in rows if r[which]) / (sum(r[2] for r in rows) or 1)


def squares(a, b):
    """The squares of 0.01 degrees that the box with corners a and b touches."""
    return [(x, y) for x in range(min(a[0], b[0]) // 100000, max(a[0], b[0]) // 100000 + 1)
            for y in range(min(a[1], b[1]) // 100000, max(a[1], b[1]) // 100000 + 1)]


def metro(tags: dict) -> bool:
    """Whether a station is only for the Underground, a tram or the like."""
    return tags.get("train") != "yes" and "National Rail" not in tags.get("network", "") and (
        tags.get("station") in ("subway", "light_rail", "tram", "monorail")
        or "yes" in (tags.get("subway"), tags.get("light_rail"), tags.get("tram")))


class Railway:
    def __init__(self, data: dict):
        self.data = data
        self.next = defaultdict(list)       # node → nodes joined to it by track
        self.way_of = {}                    # (a, b) → track, both ways round
        for t in data["tracks"]:
            for a, b in zip(t["pts"], t["pts"][1:]):
                if a == b:
                    continue
                self.way_of[a, b] = self.way_of[b, a] = t
                if t["kind"] in ROUTE:
                    self.next[a].append(b)
                    self.next[b].append(a)
        # Pieces of track with a tagged normal direction, that way round.
        self.normal = set()
        for t in data["tracks"]:
            if (way := t["tags"].get("railway:preferred_direction")) in ("forward", "backward"):
                pts = t["pts"] if way == "forward" else t["pts"][::-1]
                self.normal.update(zip(pts, pts[1:]))
        self.stations = {}
        for s in data["stations"]:
            self.stations.setdefault(s["tags"]["ref:crs"].upper(), s)
        # Pieces of track and of fence by square of 0.01 degrees, and stop positions by place.
        self.squares, self.fences = defaultdict(list), defaultdict(list)
        for t in data["tracks"]:
            for a, b in zip(t["pts"], t["pts"][1:]):
                if a != b:
                    for sq in squares(a, b):
                        self.squares[sq].append((a, b))
        for f in data.get("fences", ()):
            for a, b in zip(f["pts"], f["pts"][1:]):
                for sq in squares(a, b):
                    self.fences[sq].append((a, b))
        self.stops_at = defaultdict(list)
        for s in data["stops"]:
            self.stops_at[s["at"]].append(s)
        by_square = defaultdict(list)
        for c, s in self.stations.items():
            by_square[s["at"][0] // 500000, s["at"][1] // 500000].append((c, s))
        self._beside, self._reach, self._near = {}, {}, {}
        # A platform belongs to the nearest station with a code; one beside ordinary railway
        # track counts a station only for the Underground or a tram as METRO_AWAY further off.
        self.platforms_of, self.edges_of = defaultdict(list), defaultdict(list)
        rail = self._cells(t for t in data["tracks"] if t["kind"] == "rail")
        for key, out in (("platforms", self.platforms_of), ("edges", self.edges_of)):
            for p in data[key]:
                pts = p["parts"][0]
                mid = (sum(x for x, _ in pts) / len(pts), sum(y for _, y in pts) / len(pts))
                main = self._near_track(rail, pts)
                near = min(((min(metres(s["at"], mid), *(metres(s["at"], q) for q in pts))
                             + (METRO_AWAY if main and metro(s["tags"]) else 0), c)
                            for i in (-1, 0, 1) for j in (-1, 0, 1)
                            for c, s in by_square.get((mid[0] // 500000 + i, mid[1] // 500000 + j), ())
                            if abs(s["at"][1] - mid[1]) * KY < 2 * BOX and abs(s["at"][0] - mid[0]) * 0.0068 < 2 * BOX),
                           default=None)
                if near and near[0] <= BOX:
                    out[near[1]].append(p)

    @staticmethod
    def _cells(tracks) -> dict:
        """Points every 5 m or so along tracks, by square of 0.0002 degrees."""
        cells = defaultdict(list)
        for t in tracks:
            for a, b in zip(t["pts"], t["pts"][1:]):
                n = max(1, round(metres(a, b) / 5))
                for i in range(n + 1):
                    q = (a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n)
                    cells[int(q[0] // 2000), int(q[1] // 2000)].append(q)
        return cells

    @staticmethod
    def _near_track(cells, pts) -> bool:
        for a, b in zip(pts, pts[1:]):
            n = max(1, round(metres(a, b) / 5))
            for i in range(n + 1):
                q = (a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n)
                gx, gy = int(q[0] // 2000), int(q[1] // 2000)
                if any(metres(q, c) <= REACH for i in (-1, 0, 1) for j in (-1, 0, 1)
                       for c in cells.get((gx + i, gy + j), ())):
                    return True
        return False

    # -- following the tracks ----------------------------------------------------------------

    def onward(self, a, b):
        """Where a train that has just run from a to b can go next."""
        ways = [(turn(a, b, c), c) for c in self.next[b] if c != a]
        ways = [w for w in ways if w[0] <= MAX_TURN]
        if len(ways) > 1 and self.data["nodes"].get(b) == "railway_crossing":
            ways = [min(ways)]
        return [c for _, c in ways]

    def reach(self, crs: str, limit: float = 60000.0) -> dict:
        """(a, b) → metres by rail from the platforms of `crs` to arriving at b from a."""
        if crs in self._reach:
            return self._reach[crs]
        far, heap = {}, []
        starts = {seg for look in self.beside(crs)["looks"] for seg in (look["seg"], look["seg"][::-1])
                  if self.way_of[look["seg"]]["kind"] in ROUTE}
        for s in starts:
            far[s] = 0.0
            heapq.heappush(heap, (0.0, s))
        while heap:
            d, (a, b) = heapq.heappop(heap)
            if d > far[a, b] or d > limit:
                continue
            for c in self.onward(a, b):
                e = d + metres(b, c)
                if e < far.get((b, c), math.inf):
                    far[b, c] = e
                    heapq.heappush(heap, (e, (b, c)))
        self._reach[crs] = far
        return far

    # -- what is beside each track -----------------------------------------------------------

    def beside(self, crs: str) -> dict:
        """Every look sideways from a track near the station's platforms that met a platform."""
        if crs in self._beside:
            return self._beside[crs]
        plats, edges = self.platforms_of[crs], self.edges_of[crs]
        out = self._beside[crs] = {"looks": []}
        pts = [q for p in plats + edges for part in p["parts"] for q in part]
        if not pts:
            return out
        lat = sum(y for _, y in pts) / len(pts)
        k, x0, y0 = kx(lat), pts[0][0], pts[0][1]

        def loc(q):
            return (q[0] - x0) * k, (q[1] - y0) * KY

        lx, ly = zip(*(loc(q) for q in pts))
        w, s, e, n = min(lx) - 20, min(ly) - 20, max(lx) + 20, max(ly) + 20
        grid = defaultdict(list)
        C = 10.0

        def put(a, b, what):
            for gx in range(math.floor(min(a[0], b[0]) / C), math.floor(max(a[0], b[0]) / C) + 1):
                for gy in range(math.floor(min(a[1], b[1]) / C), math.floor(max(a[1], b[1]) / C) + 1):
                    grid[gx, gy].append((a, b, what))

        for p in plats + edges:
            what = ("edge" if p["tags"].get("railway") == "platform_edge" else "platform", p)
            for part in p["parts"]:
                q = [loc(c) for c in part]
                for a, b in zip(q, q[1:]):
                    put(a, b, what)
        segs = []
        corners = (min(x for x, _ in pts) - 5000, min(y for _, y in pts) - 3000), \
                  (max(x for x, _ in pts) + 5000, max(y for _, y in pts) + 3000)
        for a, b in sorted({g for sq in squares(*corners) for g in self.squares.get(sq, ())}):
            la, lb = loc(a), loc(b)
            if max(la[0], lb[0]) >= w and min(la[0], lb[0]) <= e and \
                    max(la[1], lb[1]) >= s and min(la[1], lb[1]) <= n:
                segs.append((a, b, la, lb))
                put(la, lb, ("track", (a, b)))
        for a, b in {g for sq in squares(*corners) for g in self.fences.get(sq, ())}:
            la, lb = loc(a), loc(b)
            if max(la[0], lb[0]) >= w and min(la[0], lb[0]) <= e and \
                    max(la[1], lb[1]) >= s and min(la[1], lb[1]) <= n:
                put(la, lb, ("fence", None))
        for a, b, la, lb in segs:
            dx, dy = lb[0] - la[0], lb[1] - la[1]
            length = math.hypot(dx, dy)
            if length < 0.05:
                continue
            ux, uy = dx / length, dy / length
            n_looks = max(1, round(length / STEP))
            for i in range(n_looks):
                at = (i + 0.5) / n_looks
                px, py = la[0] + dx * at, la[1] + dy * at
                met, fenced = {}, {}
                for side, nx, ny in (("left", -uy, ux), ("right", uy, -ux)):
                    if hit := self._look(grid, C, px, py, nx, ny, ux, uy, (a, b)):
                        met[side] = hit
                        fenced[side] = hit[2]
                if any(h[1][0] != "track" for h in met.values()):
                    out["looks"].append({"seg": (a, b), "len": length / n_looks, "met": met, "fence": fenced,
                                         "way": self.way_of[a, b]["id"]})
        return out

    @staticmethod
    def _look(grid, C, px, py, nx, ny, ux, uy, me):
        """The first thing met looking from (px, py) towards (nx, ny): (metres, what, whether
        a fence stands before it or just behind its edge). A
        platform edge wins over its own platform's outline, drawn on the same line."""
        seen, best, edge, fence = set(), None, None, math.inf
        far = REACH + FENCE_BEHIND
        for gx in range(math.floor(min(px, px + nx * far) / C), math.floor(max(px, px + nx * far) / C) + 1):
            for gy in range(math.floor(min(py, py + ny * far) / C), math.floor(max(py, py + ny * far) / C) + 1):
                for a, b, what in grid.get((gx, gy), ()):
                    key = (a, b, id(what[1]))
                    if key in seen or what[1] == me:
                        continue
                    seen.add(key)
                    ex, ey = b[0] - a[0], b[1] - a[1]
                    length = math.hypot(ex, ey)
                    if length < 0.05 or abs(ux * ex + uy * ey) < math.cos(math.radians(PARALLEL)) * length:
                        continue
                    den = nx * ey - ny * ex
                    if abs(den) < 1e-9:
                        continue
                    d = ((a[0] - px) * ey - (a[1] - py) * ex) / den
                    along = ((a[0] - px) * ny - (a[1] - py) * nx) / den
                    if what[0] == "fence":
                        if 0.05 < d and -1e-9 <= along <= 1 + 1e-9:
                            fence = min(fence, d)
                    elif 0.05 < d <= REACH and -1e-9 <= along <= 1 + 1e-9:
                        if best is None or d < best[0]:
                            best = (d, what)
                        if what[0] == "edge" and (edge is None or d < edge[0]):
                            edge = (d, what)
        if edge and best and best[1][0] == "platform" and edge[0] - best[0] < 1.5:
            best = edge
        return (*best, fence <= best[0] + FENCE_BEHIND) if best else None

    # -- which tracks a number could be -------------------------------------------------------

    def numbers(self, crs: str) -> list[str]:
        found = {r for p in self.platforms_of[crs] + self.edges_of[crs] for r in p["refs"]}
        beside = {n for look in self.beside(crs)["looks"] for n in look["seg"]}
        found |= {s["refs"][0] for n in beside for s in self.stops_at.get(n, ()) if len(s["refs"]) == 1}
        return sorted(found, key=lambda r: (not r[:1].isdigit(), int("".join(c for c in r if c.isdigit()) or 0), r))

    def candidates(self, crs: str, ref: str):
        """([(segment, side, metres beside, both sides?, way)], how) or (None, why not)."""
        looks = self.beside(crs)["looks"]
        edge_known = any(ref in e["refs"] for e in self.edges_of[crs])
        named, shared, plain = [], [], []
        for look in looks:
            platform_sides = [s for s, h in look["met"].items() if h[1][0] != "track"]
            for side in platform_sides:
                d, (kind, p), fence = look["met"][side]
                if p["refs"] and ref not in p["refs"]:
                    continue
                other = {"left": "right", "right": "left"}[side]
                facing = look["met"][other][1][1]["refs"] if len(platform_sides) > 1 else [""]
                row = (look["seg"], side, look["len"], not facing or ref in facing, look["way"], d,
                       fence, look["fence"].get(other, False), p["id"])
                if not p["refs"]:
                    plain.append(row)
                elif kind == "edge" and p["refs"] == [ref]:
                    named.append((row, "edge"))
                elif p["refs"] == [ref]:
                    named.append((row, "platform"))
                else:
                    shared.append(row)
        by_edge = [r for r, how in named if how == "edge"]
        by_platform = [r for r, how in named if how == "platform"]
        # A stop position with this number picks out its own track.
        near = {seg for r in by_edge + by_platform + shared for seg in (r[0],)} or {r[0] for r in plain}
        stop_ways = set()
        for a, b in near:
            if any(s["refs"] == [ref] for node in (a, b) for s in self.stops_at.get(node, ())):
                stop_ways.add(self.way_of[a, b]["id"])
        # The marker's own piece of track may be short: take the joined length it's part of.
        by_stop = [r for run in self._runs(by_edge + by_platform + shared or plain)
                   if any(q[4] in stop_ways for q in run) for r in run]
        if by_edge:
            rows, how = by_edge, "edge"
        elif by_platform:
            rows, how = by_platform, "platform"
            if by_stop:
                # The stop may settle a platform with a track on each side, never overrule it.
                rows, how = by_stop, "platform and stop"
        elif by_stop:
            rows, how = by_stop, "stop" if shared else "stop, beside a platform without a number"
        elif shared:
            return None, "one platform drawn for several numbers, and nothing says which face is which"
        elif edge_known or ref in self.numbers(crs):
            return None, "no track drawn close beside the platform"
        else:
            return None, "no platform with this number"
        if by_edge and by_stop and not {r[4] for r in by_edge} & {r[4] for r in by_stop}:
            return None, "the edge and the stop position disagree about the track"
        rows = self._drop(rows)
        return (rows, how) if rows else (None, "the platform is fenced off from the track")

    def _drop(self, rows):
        """Leaves out tracks that only pass the end of a platform (far shorter beside it than
        the longest), and the ones with a fence between them and the platform all the way."""
        runs = self._runs(rows)
        longest = max(sum(r[2] for r in run) for run in runs)
        runs = [run for run in runs if sum(r[2] for r in run) >= CRUMB * longest]
        return [r for run in runs if share(run, 6) < FENCED for r in run]

    @staticmethod
    def _runs(rows):
        """Rows grouped by platform and by joined length of track beside it."""
        ends, runs, by = defaultdict(list), [], defaultdict(list)
        for r in rows:
            by[r[0], r[8]].append(r)
        for seg, p in by:
            for node in seg:
                ends[node, p].append((seg, p))
        seen = set()
        for key in by:
            if key in seen:
                continue
            todo, run = [key], []
            seen.add(key)
            while todo:
                seg, p = todo.pop()
                run += by[seg, p]
                for node in seg:
                    for o in ends[node, p]:
                        if o not in seen:
                            seen.add(o)
                            todo.append(o)
            runs.append(run)
        return runs

    # -- keeping left -------------------------------------------------------------------------

    def _lines(self, crs: str):
        """Running lines near the station, in a grid of 25 m squares."""
        if crs not in self._near:
            pts = [q for p in self.platforms_of[crs] + self.edges_of[crs] for q in p["parts"][0]]
            x0, x1 = min(x for x, _ in pts) - 5000, max(x for x, _ in pts) + 5000
            y0, y1 = min(y for _, y in pts) - 3000, max(y for _, y in pts) + 3000
            k, grid = kx(y0), defaultdict(set)
            for a, b in {g for sq in squares((x0, y0), (x1, y1)) for g in self.squares.get(sq, ())}:
                t = self.way_of[a, b]
                if t["kind"] == "rail" and not t["tags"].get("service") and \
                        max(a[0], b[0]) >= x0 and min(a[0], b[0]) <= x1 and \
                        max(a[1], b[1]) >= y0 and min(a[1], b[1]) <= y1:
                    p, q = ((a[0] - x0) * k, (a[1] - y0) * KY), ((b[0] - x0) * k, (b[1] - y0) * KY)
                    for gx in range(math.floor(min(p[0], q[0]) / 25), math.floor(max(p[0], q[0]) / 25) + 1):
                        for gy in range(math.floor(min(p[1], q[1]) / 25), math.floor(max(p[1], q[1]) / 25) + 1):
                            grid[gx, gy].add((p, q))
            self._near[crs] = (x0, y0, k, grid)
        return self._near[crs]

    def _neighbours(self, crs: str, a, b) -> set:
        """Whether another running line is to the left or right of a train going from a to b."""
        x0, y0, k, grid = self._lines(crs)
        p, q = ((a[0] - x0) * k, (a[1] - y0) * KY), ((b[0] - x0) * k, (b[1] - y0) * KY)
        length = math.dist(p, q)
        if length < 0.05:
            return set()
        ux, uy = (q[0] - p[0]) / length, (q[1] - p[1]) / length
        mx, my = (p[0] + q[0]) / 2, (p[1] + q[1]) / 2
        gx, gy, found = math.floor(mx / 25), math.floor(my / 25), set()
        for c, d in {s for i in (-1, 0, 1) for j in (-1, 0, 1) for s in grid.get((gx + i, gy + j), ())}:
            ex, ey = d[0] - c[0], d[1] - c[1]
            if abs(ux * ex + uy * ey) < math.cos(math.radians(PARALLEL)) * math.hypot(ex, ey):
                continue
            s1, s2 = (c[0] - mx) * ux + (c[1] - my) * uy, (d[0] - mx) * ux + (d[1] - my) * uy
            if s1 * s2 > 0 or s1 == s2:
                continue
            at = -s1 / (s2 - s1)
            off = ux * (c[1] + ey * at - my) - uy * (c[0] + ex * at - mx)
            if 2.0 < abs(off) <= NEIGHBOUR:
                found.add("left" if off > 0 else "right")
        return found

    def _goes_on(self, a, b) -> bool:
        """Whether the track goes on for THROUGH metres beyond b for a train from a."""
        seen, todo = {(a, b): 0.0}, [(0.0, (a, b))]
        while todo:
            d, (a, b) = heapq.heappop(todo)
            if d >= THROUGH:
                return True
            for c in self.onward(a, b):
                e = d + metres(b, c)
                if e < seen.get((b, c), math.inf):
                    seen[b, c] = e
                    heapq.heappush(todo, (e, (b, c)))
        return False

    # -- the answer ---------------------------------------------------------------------------

    def side(self, crs: str, ref: str, before: str) -> dict:
        rows, how = self.candidates(crs, ref)
        if rows is None:
            return {"side": None, "why": how}
        facts = {"how": how, "ways": sorted({r[4] for r in rows}), "metres": round(sum(r[2] for r in rows)),
                 "gap": round(sum(r[5] * r[2] for r in rows) / sum(r[2] for r in rows), 1)}
        if facts["metres"] < MIN_RUN:
            return {"side": None, "why": "too little track drawn beside the platform", **facts}
        facts["fenced"] = round(share(rows, 6), 2)
        if share(rows, 3) > 0.1:
            both = [r for r in rows if r[3]]
            facts["fenced opposite"] = round(share(both, 7), 2)
            if share(both, 7) < FENCED or share(both, 6) > OPEN:
                return {"side": None, "why": "a platform on both sides of the track, and the number doesn’t tell them apart", **facts}
            facts["how"] += ", and a fence on the one opposite"
        far = self.reach(before)
        nearest = min((min(far.get(l["seg"], math.inf), far.get(l["seg"][::-1], math.inf))
                       for l in self.beside(crs)["looks"]), default=math.inf)
        votes, unreached = defaultdict(float), 0.0
        wayin = min(min(far.get(r[0], math.inf), far.get(r[0][::-1], math.inf)) for r in rows)
        for (a, b), side, length, *_ in rows:
            there, back = far.get((a, b), math.inf), far.get((b, a), math.inf)
            if min(there, back) > DETOUR * wayin + 500 or there == back == math.inf:
                unreached += length
            elif max(there, back) < OTHER_WAY * min(there, back):
                return {"side": None, "why": "a train could come in from either end", **facts}
            else:
                votes[side if there < back else {"left": "right", "right": "left"}[side]] += length
        facts["km"] = None if wayin == math.inf else round(wayin / 1000, 2)
        if not votes or wayin > DETOUR * nearest + 500:
            return {"side": None, "why": "no direct way in by rail from that station", **facts}
        if len(votes) > 1:
            return {"side": None, "why": "tracks on both faces of the platform, and nothing says which is meant", **facts}
        if unreached > 0.05 * facts["metres"]:
            return {"side": None, "why": "another track beside the platform isn’t joined to the line", **facts}
        # Keeping left, over every stretch as the train would run it.
        runs = [(seg if far.get(seg, math.inf) < far.get(seg[::-1], math.inf) else seg[::-1], r[2])
                for r in rows for seg in (r[0],)]
        last = max(runs, key=lambda r: far.get(r[0], -1) if far.get(r[0], math.inf) < math.inf else -1)[0]
        lines = [(self._neighbours(crs, *seg), length) for seg, length in runs]
        total = sum(length for _, length in lines)
        wrong = sum(length for n, length in lines if n == {"left"}) / total
        right = sum(length for n, length in lines if n == {"right"}) / total
        against = sum(length for (a, b), length in runs if (b, a) in self.normal) / total
        along = sum(length for seg, length in runs if seg in self.normal) / total
        if against > 0.5:
            return {"side": None, "why": "trains that way normally use the other track, so the number may be on "
                                         "the wrong platform", **facts}
        if along > 0.5 and wrong <= 0.5:
            facts["keeps left"] = "yes"
        elif not self._goes_on(*last):
            facts["keeps left"] = "ends here"
        elif wrong > 0.5:
            return {"side": None, "why": "trains that way normally use the other track, so the number may be on "
                                         "the wrong platform", **facts}
        else:
            facts["keeps left"] = "yes" if right > 0.5 else "can’t tell"
        return {"side": next(iter(votes)), "why": "", **facts}

    def ask(self, crs: str, platform: str, before: str) -> dict:
        """The side for a platform as a timetable names it. 12B is 12 where the map has no 12B.
        12, where the map has parts of it (12A, 12B), is only answered if they all agree."""
        platform, known = platform.strip().upper(), self.numbers(crs)
        names = [n for n in known if n == platform or n[:-1] == platform and n[-1:].isalpha()]
        if not names and platform[-1:].isalpha() and platform[:-1] in known:
            names = [platform[:-1]]
        answers = [self.side(crs, n, before) for n in names]
        if not answers:
            return {"side": None, "why": "no platform with this number"}
        if len({a["side"] for a in answers}) > 1:
            return {"side": None, "why": "the parts of this platform differ"}
        return answers[0]
