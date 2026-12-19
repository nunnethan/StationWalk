"""Routes between two platforms over a station's graph, and generic words for them:

- Walking 1.2 m/s on the level, stairs 0.5 m/s plus 15 s a flight, escalators 0.7 m/s
  plus 10 s, a lift 60 s (wait and ride).
- A change of level with no stairs, escalator or lift mapped (a bridge drawn straight
  onto a platform) counts as "probably stairs": 25 s, never step-free. On a road it is a
  slope (a road rising onto its bridge).
- Public roads are walked (graph.ROADS); the words say so: "over the level crossing",
  "over the road bridge", "under the railway", "via the street".
- Step-free routes leave out stairs, escalators and unmapped changes of level.
- A lift out of service is left out.
- "allow N min" is the upper end: the walk starts and ends mid-platform, which can add
  up to 90 s.
"""
from __future__ import annotations

import heapq
import math

WALK = 1.2


def grade(kind, flags):
    if kind in ("stairs", "escalator", "lift"):
        return "mid"
    lv = None
    for f in flags:
        if f.startswith("level="):
            try:
                lv = float(f[6:])
            except ValueError:
                lv = None
    if "bridge" in flags or (lv is not None and lv > 0):
        return "up"
    if "tunnel" in flags or (lv is not None and lv < 0):
        return "down"
    return "ground"


def edge_cost(m, kind):
    if kind == "stairs":
        return m / 0.5 + 15
    if kind == "escalator":
        return m / 0.7 + 10
    if kind == "lift":
        return 60
    return m / WALK


def platform_of(platforms, ref: str) -> str:
    """A platform name as the graph has it: a part of a platform (12B, 2F, 8E) is the
    whole platform unless OSM has the part itself."""
    r = ref.upper()
    if r in platforms:
        return r
    # Timetables name parts of a platform with a letter: halves (12B), front and rear
    # (2F, 2R), ends (8E). OSM mostly has whole platforms.
    return r[:-1] if r[:-1].isdigit() and r[-1:].isalpha() else r


def route(st, a: str, b: str, step_free=False, lifts_out=()) -> dict:
    pa, pb = platform_of(st.platforms, a), platform_of(st.platforms, b)
    if pa not in st.platforms or pb not in st.platforms:
        return {"ok": False, "why": "platform not in the map data"}
    start, goal = "P" + pa, "P" + pb
    lifts = set(st.lifts) - set(lifts_out)
    dist = {(start, "ground"): 0.0}
    prev = {}
    # Node ids are numbers (OSM) and names (platforms, area hubs): the counter breaks ties.
    pq = [(0.0, 0, start, "ground")]
    tie = 0
    best = None
    while pq:
        d, _, n, g = heapq.heappop(pq)
        if d > dist.get((n, g), 1e18):
            continue
        if n == goal:
            best = (n, g)
            break
        for m, length, kind, flags in st.adj[n]:
            if kind == "lift" and n not in lifts and m not in lifts:
                continue
            g2 = grade(kind, flags)
            extra, change = 0.0, None
            if g != g2 and "mid" not in (g, g2):
                if n in st.lifts:
                    if n not in lifts:
                        continue
                    change, extra = "lift", 60
                elif n in st.road_nodes:
                    change = "slope"
                else:
                    change, extra = "unmapped", 25
            if step_free and (kind in ("stairs", "escalator") or change == "unmapped"):
                continue
            nd = d + edge_cost(length, kind) + extra
            if nd < dist.get((m, g2), 1e18):
                dist[(m, g2)] = nd
                prev[(m, g2)] = ((n, g), kind, flags, change)
                tie += 1
                heapq.heappush(pq, (nd, tie, m, g2))
    if not best:
        return {"ok": False, "why": "no step-free route in the map data" if step_free else "not joined in the map data"}
    legs = []
    s = best
    while s in prev:
        p, kind, flags, change = prev[s]
        legs.append({"from": p[0], "to": s[0], "kind": kind, "flags": flags, "change": change, "grade": s[1]})
        s = p
    legs.reverse()
    # "Across" or "along the platform" only between two faces of one island; any other
    # level change goes round by the concourse (the platform ends at a terminus).
    island = (pa, pb) in st.islands or (pb, pa) in st.islands
    return describe(st, legs, dist[best], island)


def describe(st, legs, total, island=True) -> dict:
    crossing, vertical, gates, road, concourse = None, [], False, None, False
    for leg in legs:
        if any(isinstance(x, str) and x.startswith("A") and not x.startswith("AP") for x in (leg["from"], leg["to"])):
            concourse = True
        k, f, g = leg["kind"], leg["flags"], leg["grade"]
        if leg["change"] and leg["change"] != "slope":
            vertical.append(leg["change"])
        if leg["to"] in st.level_crossings or leg["from"] in st.level_crossings:
            road = road or "level crossing"
        if k in ("stairs", "escalator", "lift"):
            vertical.append(k)
        if leg["to"] in st.barriers or leg["from"] in st.barriers:
            gates = True
        if k in ("level", "ramp") and "road" in f:
            if "bridge" in f:
                road = road or "road bridge"
            elif "tunnel" in f:
                road = road or "under the railway"
            else:
                road = road or "street"
        elif k in ("level", "ramp"):
            if g == "up" or "bridge" in f:
                crossing = crossing or "footbridge"
            elif g == "down" or "tunnel" in f:
                crossing = crossing or "subway"
    if crossing:
        via = {"footbridge": "over the footbridge", "subway": "through the subway"}[crossing]
    elif road:
        via = {"level crossing": "over the level crossing", "road bridge": "over the road bridge",
               "under the railway": "under the railway", "street": "via the street"}[road]
    elif concourse or not island:
        via = "via the concourse"
    elif not vertical:
        via = "across the platform" if total < 90 else "along the platform"
    else:
        via = {"footbridge": "over the footbridge", "subway": "through the subway"}.get(crossing, "via the concourse")
    if gates:
        via += ", through the ticket gates"
    return {"ok": True, "via": via, "seconds": round(total),
            "minutes": math.ceil((total + 90) / 60),
            "step_free": not any(v in ("stairs", "escalator", "unmapped") for v in vertical),
            "lifts": [leg["from"] for leg in legs if leg["change"] == "lift"]}


def pair(st, a: str, b: str) -> dict:
    """What the database keeps for one change from platform `a` to `b`: the quickest way,
    and the step-free way with the lifts it needs."""
    if platform_of(st.platforms, a) == platform_of(st.platforms, b):
        return {"via": "same platform", "minutes": 1, "sf_ok": True, "sf_via": "same platform",
                "sf_minutes": 1, "lifts": []}
    fast = route(st, a, b)
    if not fast["ok"]:
        return {"via": None}
    out = {"via": fast["via"], "minutes": fast["minutes"]}
    if fast["step_free"]:
        out.update(sf_ok=True, sf_via=fast["via"], sf_minutes=fast["minutes"], lifts=fast["lifts"])
        return out
    sf = route(st, a, b, step_free=True)
    if sf["ok"]:
        out.update(sf_ok=True, sf_via=sf["via"], sf_minutes=sf["minutes"], lifts=sf["lifts"])
    else:
        out.update(sf_ok=False, sf_via=None, sf_minutes=None, lifts=[])
    return out
