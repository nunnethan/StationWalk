"""Builds the doors database from an OpenStreetMap extract (docs/doors.md).

    python -m stationwalk doors --extract great-britain-latest.osm.pbf --out stationwalk-doors.sqlite

Needs a C compiler and zlib, for pick.c. Only OpenStreetMap is read, and nothing is corrected
or added by hand. Every station, every numbered platform, from every station next to it."""
from __future__ import annotations

import argparse
import csv
import heapq
import io
import json
import os
import sqlite3
import subprocess
import time
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from .. import __version__
from ..build import log, sha256
from ..db import ATTRIBUTION, LICENCE
from .db import SCHEMA, SCHEMA_VERSION, check
from .osm import ROUTE, load, near_platforms
from .sides import DETOUR, OTHER_WAY, Railway, metres, metro

FURTHEST = 90000.0      # metres of track between neighbouring stations, at most
UNCHECKED = {"can’t tell": "running lines on both sides or none, so the number can’t be checked",
             "ends here": "the line ends here, so the number can’t be checked"}


def starts(rail: Railway, crs: str) -> set:
    return {seg for look in rail.beside(crs)["looks"] for seg in (look["seg"], look["seg"][::-1])
            if rail.way_of[seg]["kind"] in ROUTE}


def neighbours(rail: Railway, crs: str, owner: dict) -> dict:
    """The stations a train from `crs` comes to first, on any track, with the metres there."""
    far = dict.fromkeys(starts(rail, crs), 0.0)
    heap, found = [(0.0, s) for s in far], {}
    heapq.heapify(heap)
    while heap:
        d, (a, b) = heapq.heappop(heap)
        if d > far[a, b]:
            continue
        if there := owner.get((a, b), set()) - {crs}:
            for o in there:
                found.setdefault(o, d)
            continue
        for c in rail.onward(a, b):
            e = d + metres(b, c)
            if e < far.get((b, c), FURTHEST):
                far[b, c] = e
                heapq.heappush(heap, (e, (b, c)))
    return found


def rows(rail: Railway):
    ours = sorted(c for c, s in rail.stations.items() if not metro(s["tags"]) and rail.platforms_of.get(c))
    owner = defaultdict(set)
    for c in ours:
        for seg in starts(rail, c):
            owner[seg].add(c)
    for i, before in enumerate(ours, 1):
        if near := neighbours(rail, before, owner):
            # Far enough to see the longer way in, where there is one.
            rail.reach(before, OTHER_WAY * (DETOUR * max(near.values()) + 500) + 1000)
        for crs in sorted(near):
            for ref in rail.numbers(crs):
                a = rail.side(crs, ref, before)
                yes = a.get("keeps left") == "yes"
                yield (crs, ref, before, a["side"], int(yes) if a["side"] else None,
                       (None if yes else UNCHECKED[a["keeps left"]]) if a["side"] else a["why"])
        rail._reach.clear()
        if i % 500 == 0:
            log(i, "of", len(ours), "stations")


def write(rail: Railway, out: Path, meta: dict) -> dict:
    new = out.with_name(out.name + ".new")
    new.unlink(missing_ok=True)
    con = sqlite3.connect(new)
    con.executescript(SCHEMA)
    con.executemany("INSERT INTO sides VALUES (?,?,?,?,?,?)", sorted(rows(rail)))
    con.executemany("INSERT INTO stations VALUES (?,?,?,?)", sorted(
        (c, s["tags"].get("name"), s["id"], len(rail.numbers(c)))
        for c, s in rail.stations.items() if not metro(s["tags"])))
    counts = Counter(r[0] or "nothing" for r in con.execute("SELECT side FROM sides"))
    counts["checked"] = con.execute("SELECT COUNT(*) FROM sides WHERE checked = 1").fetchone()[0]
    meta = {**meta, "schema": SCHEMA_VERSION, "software": f"StationWalk {__version__}", "licence": LICENCE,
            "attribution": ATTRIBUTION, "counts": json.dumps(counts),
            "built": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    con.executemany("INSERT INTO meta VALUES (?,?)", sorted(meta.items()))
    con.commit()
    con.close()
    os.replace(new, out)
    return counts


def export(src: Path, out: Path, licence_text: str | None) -> None:
    """The same tables as CSV, with the licence."""
    con = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in ("stations", "sides"):
            cur, buf = con.execute(f"SELECT * FROM {name} ORDER BY 1, 2, 3"), io.StringIO()
            w = csv.writer(buf, lineterminator="\n")
            w.writerow([d[0] for d in cur.description])
            w.writerows(cur)
            z.writestr(f"{name}.csv", buf.getvalue())
        z.writestr("meta.json", json.dumps(dict(con.execute("SELECT key, value FROM meta")), indent=2, ensure_ascii=False))
        z.writestr("README.txt", f"StationWalk doors, CSV export. The columns are described in docs/doors.md.\n\n"
                                 f"{ATTRIBUTION}\n{LICENCE}\n")
        if licence_text:
            z.writestr("LICENSE-ODbL.txt", licence_text)
    con.close()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="stationwalk doors")
    ap.add_argument("--extract", type=Path)
    ap.add_argument("--work", type=Path, default=Path("work"))
    ap.add_argument("--out", type=Path, default=Path("stationwalk-doors.sqlite"))
    ap.add_argument("--release", default="", help="the release tag to record, e.g. db-2026-12-18")
    ap.add_argument("--check", type=Path, metavar="DATABASE", help="only check a doors database")
    ap.add_argument("--csv", type=Path, metavar="ZIP", help="with --check: also write it as CSV")
    args = ap.parse_args(argv)
    here = Path(__file__).resolve().parent
    if not args.check:
        if not args.extract:
            ap.error("--extract is needed")
        began, work = time.time(), args.work / "doors"
        work.mkdir(parents=True, exist_ok=True)
        subprocess.run(["cc", "-O2", "-o", str(work / "pick"), str(here / "pick.c"), "-lz", "-lpthread"], check=True)
        log("reading", args.extract)
        current = subprocess.run([str(work / "pick"), str(args.extract), str(work / "rail.opl"), str(work / "fences.opl")],
                                 check=True, stdout=subprocess.PIPE, text=True).stdout.strip()
        near_platforms(work / "rail.opl", work / "fences.opl", work / "platform-fences.opl")
        rail = Railway(load(work / "rail.opl", work / "platform-fences.opl"))
        log("working out the sides")
        counts = write(rail, args.out, {
            "extractFile": args.extract.name, "extractSha256": sha256(args.extract), "release": args.release,
            "osmDate": datetime.fromtimestamp(int(current), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            if int(current or 0) else ""})
        log("done", dict(counts), "seconds", round(time.time() - began))
    path = args.check or args.out
    bad = check(path)
    for b in bad:
        print("FAIL", b)
    print("ok" if not bad else f"{len(bad)} checks failed")
    if args.csv and not bad:
        licence = here.parent.parent / "LICENSE-ODbL.txt"
        export(path, args.csv, licence.read_text() if licence.exists() else None)
        print("wrote", args.csv)
    return 1 if bad else 0
