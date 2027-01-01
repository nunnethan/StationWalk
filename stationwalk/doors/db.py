"""The doors database: its schema (docs/doors.md), its checks, and asking it."""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_VERSION = "1"
SCHEMA = """
CREATE TABLE stations (
    crs TEXT PRIMARY KEY,       -- the station's ref:crs in OSM
    name TEXT, osm TEXT,        -- its name there, and the element: n123, w456 or r789
    platforms INTEGER NOT NULL  -- platforms with a number
);
CREATE TABLE sides (
    crs TEXT NOT NULL,
    platform TEXT NOT NULL,     -- the number in OSM: 4, 4A
    before TEXT NOT NULL,       -- the station the train comes from: the next along the track
    side TEXT,                  -- left or right, facing the way the train goes; NULL for no answer
    checked INTEGER,            -- 1: the number is on the track that trains that way keep to. 0: can't be checked
    why TEXT,                   -- why there's no answer, or why it can't be checked
    PRIMARY KEY (crs, platform, before)) WITHOUT ROWID;
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
"""


class Sides:
    def __init__(self, path: Path):
        self._con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)

    def side(self, crs: str, platform: str, before: str) -> dict:
        """`before` is the last station the train passes, stopping or not. 12B is 12 where the
        map has no 12B. 12, where the map has only parts of it, is answered if they agree."""
        crs, platform, before = crs.upper(), platform.strip().upper(), before.upper()
        rows = {r[0]: r[1:] for r in self._con.execute(
            "SELECT platform, side, checked, why FROM sides WHERE crs = ? AND before = ?", (crs, before))}
        if not rows:
            return {"side": None, "why": "not a station next to this one along the track, or no numbers here"}
        names = [n for n in rows if n == platform or n[:-1] == platform and n[-1].isalpha()]
        if not names and platform[-1:].isalpha() and platform[:-1] in rows:
            names = [platform[:-1]]
        if not names:
            return {"side": None, "why": "no platform with this number"}
        found = [rows[n] for n in names]
        if len({r[0] for r in found}) > 1:
            return {"side": None, "why": "the parts of this platform differ"}
        if found[0][0] is None:
            return {"side": None, "why": found[0][2]}
        return {"side": found[0][0], "checked": all(r[1] for r in found)}


def check(path: Path) -> list[str]:
    """What's wrong with the file, if anything. About the file, not about OpenStreetMap."""
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    n = lambda sql: con.execute(sql).fetchone()[0]  # noqa: E731
    meta = dict(con.execute("SELECT key, value FROM meta"))
    bad = [f"meta has no {k}" for k in ("osmDate", "extractSha256", "software", "licence", "attribution", "built")
           if not meta.get(k)]
    if meta.get("schema") != SCHEMA_VERSION:
        bad.append("the schema's version is wrong")
    for what, sql in {
        "sides other than left and right": "SELECT COUNT(*) FROM sides WHERE side NOT IN ('left', 'right')",
        "no answer and no reason": "SELECT COUNT(*) FROM sides WHERE side IS NULL AND why IS NULL",
        "answers that don't say whether they're checked": "SELECT COUNT(*) FROM sides WHERE (side IS NULL) != (checked IS NULL)",
        "stations not in the list": "SELECT COUNT(*) FROM sides WHERE crs NOT IN (SELECT crs FROM stations) "
                                    "OR before NOT IN (SELECT crs FROM stations)",
        "stations that come before themselves": "SELECT COUNT(*) FROM sides WHERE crs = before",
    }.items():
        if count := n(sql):
            bad.append(f"{count} {what}")
    if not n("SELECT COUNT(*) FROM sides WHERE side IS NOT NULL"):
        bad.append("no answers at all")
    con.close()
    return bad
