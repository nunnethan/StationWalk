"""Checks a StationWalk database before release and prints its coverage:

    python -m stationwalk check stationwalk.sqlite

Exits with 1 if any check fails. The checks are about the file, not about OpenStreetMap:
a station with no platforms is reported in the coverage, not as a failure.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from .db import SCHEMA_VERSION


def check(path: Path) -> tuple[list[str], dict]:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    q = lambda sql: con.execute(sql).fetchall()  # noqa: E731
    meta = dict(q("SELECT key, value FROM meta"))
    failures = []
    if meta.get("schema") != SCHEMA_VERSION:
        failures.append(f"schema {meta.get('schema')!r}, expected {SCHEMA_VERSION}")
    for key in ("osmDate", "extractSha256", "software", "licence", "attribution", "built"):
        if not meta.get(key):
            failures.append(f"meta has no {key}")
    if q("SELECT 1 FROM links LIMIT 1") and meta.get("linksExtractSha256") != meta.get("extractSha256"):
        failures.append("the links weren't built from the same extract as the rest")
    if "ODbL" not in meta.get("licence", ""):
        failures.append("meta licence doesn't name the ODbL")
    if bad := q("SELECT crs FROM stations WHERE length(crs) != 3 OR crs != upper(crs)"):
        failures.append(f"{len(bad)} station codes aren't three capital letters")
    if bad := q("SELECT DISTINCT crs FROM platforms WHERE crs NOT IN (SELECT crs FROM stations)"):
        failures.append(f"{len(bad)} stations in platforms but not in stations")
    if bad := q("SELECT crs, a, b FROM pairs WHERE NOT EXISTS (SELECT 1 FROM platforms p WHERE p.crs = pairs.crs "
                "AND p.ref = pairs.a) OR NOT EXISTS (SELECT 1 FROM platforms p WHERE p.crs = pairs.crs AND p.ref = pairs.b)"):
        failures.append(f"{len(bad)} pairs name a platform not in platforms")
    if bad := q("SELECT crs, a, b FROM pairs WHERE via IS NOT NULL AND (minutes IS NULL OR minutes < 1 OR minutes > 60)"):
        failures.append(f"{len(bad)} walks with minutes missing or outside 1 to 60")
    if bad := q("SELECT crs, a, b FROM pairs WHERE (via IS NULL) != (minutes IS NULL)"):
        failures.append(f"{len(bad)} pairs with a route but no minutes, or the other way round")
    if bad := q("SELECT p.crs, p.a, p.b FROM pairs p JOIN pairs r ON r.crs = p.crs AND r.a = p.b AND r.b = p.a "
                "WHERE (p.via IS NULL) != (r.via IS NULL)"):
        failures.append(f"{len(bad)} pairs joined one way and not the other")
    if bad := q("SELECT crs, a, b FROM pairs WHERE sf_ok = 1 AND sf_minutes < minutes"):
        failures.append(f"{len(bad)} step-free ways quicker than the quickest way")
    n = lambda sql: q(sql)[0][0]  # noqa: E731
    coverage = {
        "stations": n("SELECT COUNT(*) FROM stations"),
        "stationsWithPlatforms": n("SELECT COUNT(*) FROM stations WHERE platforms > 0"),
        "stationsAllJoined": n("SELECT COUNT(*) FROM stations WHERE platforms > 1 AND groups = 1"),
        "platforms": n("SELECT COUNT(*) FROM platforms"),
        "pairs": n("SELECT COUNT(*) FROM pairs"),
        "pairsWithWalk": n("SELECT COUNT(*) FROM pairs WHERE via IS NOT NULL"),
        "pairsStepFree": n("SELECT COUNT(*) FROM pairs WHERE sf_ok = 1"),
        "links": n("SELECT COUNT(*) FROM links"),
        "linksWalked": n("SELECT COUNT(*) FROM links WHERE seconds IS NOT NULL"),
        "via": dict(q("SELECT via, COUNT(*) FROM pairs WHERE via IS NOT NULL GROUP BY via ORDER BY 2 DESC")),
    }
    con.close()
    return failures, coverage


def main(argv=None):
    ap = argparse.ArgumentParser(prog="stationwalk check")
    ap.add_argument("database", type=Path)
    args = ap.parse_args(argv)
    failures, coverage = check(args.database)
    print(json.dumps(coverage, indent=2, ensure_ascii=False))
    for f in failures:
        print("FAIL", f)
    print("ok" if not failures else f"{len(failures)} checks failed")
    return 1 if failures else 0
