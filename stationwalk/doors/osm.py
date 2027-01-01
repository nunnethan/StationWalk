"""Reads rail.opl and fences.opl (pick.c) into plain Python: tracks,
platforms, platform edges, stop positions, stations and fences. Coordinates are kept as whole 1e-7 degrees, which is how
OpenStreetMap stores them, so two tracks meet where they share a coordinate."""
from __future__ import annotations

import re

# Anything a train, tram or Underground train could be standing on. Used when asking what is
# beside a platform. Only ROUTE kinds are followed from station to station.
TRACK = {"rail", "light_rail", "subway", "tram", "narrow_gauge", "preserved", "monorail"}
ROUTE = {"rail", "light_rail", "subway"}


def refs(tags: dict) -> list[str]:
    """The platform numbers on a feature, as the sign shows them: '2;3' → ['2', '3']."""
    text = tags.get("ref") or tags.get("local_ref") or ""
    out = []
    for part in re.split(r"[;,/&+]|\band\b", text):
        part = re.sub(r"^\s*(platforms?|plat\.?)\s+", "", part, flags=re.I).strip().upper()
        if re.fullmatch(r"\d{1,2}[A-Z]?|[A-Z]", part) and part not in out:
            out.append(part)
        elif m := re.fullmatch(r"(\d{1,2})\s*[-–]\s*(\d{1,2})", part):
            out += [str(n) for n in range(int(m[1]), int(m[2]) + 1) if str(n) not in out]
    return out


def unread(tags: dict) -> bool:
    """True if the platform carries a number this program couldn't read."""
    return bool((tags.get("ref") or tags.get("local_ref") or "").strip()) and not refs(tags)


def _text(s: str) -> str:
    return re.sub(r"%([0-9a-fA-F]+)%", lambda m: chr(int(m[1], 16)), s)


_POINT = re.compile(r"n\d+x(-?\d+)\.(\d{1,7})y(-?\d+)\.(\d{1,7})")


def _deg(whole: str, part: str) -> int:
    v = abs(int(whole)) * 10000000 + int(part.ljust(7, "0"))
    return -v if whole.startswith("-") else v


def _read(line: str):
    """One line of OPL → (id, tags, points, members)."""
    fields = line.rstrip("\n").split(" ")
    tags, pts, members, x, y = {}, [], [], None, None
    for f in fields[1:]:
        if f[:1] == "T" and len(f) > 1:
            tags = {_text(k): _text(v) for k, _, v in (kv.partition("=") for kv in f[1:].split(","))}
        elif f[:1] == "N":
            pts = [(_deg(m[1], m[2]), _deg(m[3], m[4])) for m in _POINT.finditer(f)]
        elif f[:1] == "M" and len(f) > 1:
            members = [tuple(m.split("@", 1)) for m in f[1:].split(",")]
        elif f[:1] == "x":
            x = _deg(*f[1:].split("."))
        elif f[:1] == "y":
            y = _deg(*f[1:].split("."))
    return fields[0], tags, ([(x, y)] if x is not None and y is not None else pts), members


def near_platforms(rail, fences, target):
    """Copies the fences with a point within 50 m or so of a platform. Nothing else about a
    fence matters here, and Britain has over a million."""
    close = set()
    xy = re.compile(r"x(-?[\d.]+)y(-?[\d.]+)")
    with open(rail) as f:
        for line in f:
            if line[0] == "w" and "platform" in line:
                pts = [(float(a), float(b)) for a, b in xy.findall(line)]
                for (x0, y0), (x1, y1) in zip(pts, pts[1:] or pts):
                    n = max(1, int(max(abs(x1 - x0), abs(y1 - y0)) / .0004))
                    for i in range(n + 1):
                        gx, gy = int((x0 + (x1 - x0) * i / n) * 1000), int((y0 + (y1 - y0) * i / n) * 1000)
                        close.update((gx + p, gy + q) for p in (-1, 0, 1) for q in (-1, 0, 1))
    wide = {(x // 20 + i, y // 20 + j) for x, y in close for i in (-1, 0, 1) for j in (-1, 0, 1)}
    with open(fences) as f, open(target, "w") as out:
        for line in f:
            m = xy.search(line)
            if m and (int(float(m[1]) * 1000) // 20, int(float(m[2]) * 1000) // 20) in wide:
                pts = [(float(a), float(b)) for a, b in xy.findall(line)]
                if any((int(x * 1000), int(y * 1000)) in close for x, y in pts) or any(
                        max(abs(x1 - x0), abs(y1 - y0)) > .001 for (x0, y0), (x1, y1) in zip(pts, pts[1:])):
                    out.write(line)


def _rings(ways: list) -> list:
    """Outline ways of a relation, joined end to end."""
    ways, rings = [list(w) for w in ways if len(w) > 1], []
    while ways:
        ring = ways.pop()
        while ring[0] != ring[-1]:
            for i, w in enumerate(ways):
                if ring[-1] in (w[0], w[-1]):
                    ring += (w if w[0] == ring[-1] else w[::-1])[1:]
                    ways.pop(i)
                    break
            else:
                break
        rings.append(ring)
    return rings


def load(rail, fences=None) -> dict:
    data = {"tracks": [], "platforms": [], "edges": [], "stops": [], "stations": [], "nodes": {}, "fences": []}
    ways, relations = {}, []
    for line in open(rail):
        oid, tags, pts, members = _read(line)
        if oid[0] == "r":
            relations.append((oid, tags, members))
            continue
        if oid[0] == "w":
            ways[oid] = pts
        if pts:
            _place(data, oid, tags, [pts])
    for oid, tags, members in relations:
        if tags.get("type") == "multipolygon":
            parts = _rings([ways[m] for m, _ in members if m in ways])
            if parts:
                _place(data, oid, tags, parts)
    if fences:
        data["fences"] = [{"id": oid, "pts": pts} for oid, _, pts, _ in map(_read, open(fences)) if len(pts) > 1]
    return data


def disused(tags: dict) -> bool:
    """A platform trains no longer use, even if it's still tagged as a platform as well."""
    return any(tags.get(k) == "yes" for k in ("disused", "abandoned")) or any(
        tags.get(f"{was}:{key}") in ("platform", "platform_edge")
        for was in ("disused", "abandoned") for key in ("railway", "public_transport"))


def _place(data: dict, oid: str, tags: dict, parts: list):
    kind, pub = tags.get("railway"), tags.get("public_transport")
    if "platform" in (kind, pub, tags.get("highway")) or kind == "platform_edge":
        if disused(tags):
            return
    if re.fullmatch(r"[A-Za-z]{3}", tags.get("ref:crs", "")) and (kind in ("station", "halt") or pub == "station"):
        pts = parts[0]
        data["stations"].append({"id": oid, "tags": tags, "at": (sum(x for x, _ in pts) // len(pts),
                                                                  sum(y for _, y in pts) // len(pts))})
    if oid[0] == "n":
        if kind in ("railway_crossing", "switch", "buffer_stop"):
            data["nodes"][parts[0][0]] = kind
        if kind == "stop" or (pub == "stop_position" and tags.get("bus") != "yes"):
            data["stops"].append({"id": oid, "at": parts[0][0], "tags": tags, "refs": refs(tags)})
    elif kind == "platform_edge":
        data["edges"].append({"id": oid, "tags": tags, "parts": parts, "refs": refs(tags)})
    elif "platform" in (kind, pub, tags.get("highway")):
        if tags.get("bus") != "yes" or tags.get("train") == "yes" or kind == "platform":
            data["platforms"].append({"id": oid, "tags": tags, "parts": parts, "refs": refs(tags)})
    elif kind in TRACK and oid[0] == "w":
        data["tracks"].append({"id": oid, "kind": kind, "tags": tags, "pts": parts[0]})

