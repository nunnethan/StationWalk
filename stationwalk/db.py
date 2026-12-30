"""The StationWalk database: its schema, and reading walks from it.

The schema is described in docs/schema.md. Everything in it comes from OpenStreetMap,
so the database is available under the Open Database Licence (ODbL) 1.0.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

from .route import platform_of

LICENCE = "Open Database License (ODbL) 1.0, https://opendatacommons.org/licenses/odbl/1-0/"
ATTRIBUTION = ("Contains information from OpenStreetMap (https://www.openstreetmap.org/copyright), "
               "© OpenStreetMap contributors, made available under the Open Database License (ODbL).")
SCHEMA_VERSION = "3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS stations (
    crs TEXT PRIMARY KEY,         -- the station's ref:crs in OSM
    name TEXT,                    -- its name tag in OSM
    osm TEXT,                     -- the OSM element the code came from: n123, w456 or r789
    lat REAL, lon REAL,           -- that element's position (a way's: the mean of its nodes)
    platforms INTEGER NOT NULL,   -- platforms found (by ref) within BOX_METRES
    groups INTEGER NOT NULL,      -- groups of platforms joined to each other on foot
    signature TEXT,               -- what the walks depend on, to notice changes between builds
    built TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS platforms (
    crs TEXT NOT NULL, ref TEXT NOT NULL,
    grp INTEGER,                  -- 1 is the largest group joined on foot; same number, same group
    island TEXT NOT NULL,         -- JSON list of platforms sharing its edge (the other face of an island)
    lat REAL, lon REAL,           -- the centre of its outline
    PRIMARY KEY (crs, ref));
CREATE TABLE IF NOT EXISTS pairs (
    crs TEXT NOT NULL, a TEXT NOT NULL, b TEXT NOT NULL,
    via TEXT,                     -- "over the footbridge"; NULL when the two aren't joined on foot
    minutes INTEGER,              -- the walk, rounded up, with 90 s for starting and ending mid-platform
    sf_ok INTEGER,                -- whether OSM has a way with no steps, escalators or unmapped changes of level
    sf_via TEXT, sf_minutes INTEGER,
    lifts TEXT,                   -- JSON list of the OSM node ids of the lifts that way uses
    PRIMARY KEY (crs, a, b));
CREATE TABLE IF NOT EXISTS links (
    crs TEXT NOT NULL,            -- a National Rail station (ref:crs)
    other TEXT NOT NULL,          -- a station within 1 km: its CRS, else naptan:AtcoCode, else OSM id
    other_crs TEXT, other_atco TEXT, other_name TEXT,
    other_kind TEXT,              -- train, subway, light_rail, tram...: its station tag
    other_osm TEXT, other_lat REAL, other_lon REAL,
    straight INTEGER NOT NULL,    -- metres in a straight line
    seconds INTEGER,              -- the quickest walk; NULL when OSM doesn't join them within 20 minutes
    minutes INTEGER,              -- seconds, rounded up
    mapped INTEGER,               -- metres walked on ways mapped in OSM
    estimated INTEGER,            -- metres from a station's point to the nearest mapped way (no entrance mapped)
    road INTEGER,                 -- metres of the mapped part on public roads
    streets TEXT,                 -- JSON: [[name or null, metres], ...] of the ways walked along, in order (schema 3)
    PRIMARY KEY (crs, other));
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def connect(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    if "streets" not in {row[1] for row in con.execute("PRAGMA table_info(links)")}:    # a schema 2 database
        con.execute("ALTER TABLE links ADD COLUMN streets TEXT")
    con.execute("INSERT OR REPLACE INTO meta VALUES ('schema', ?)", (SCHEMA_VERSION,))
    return con


class Walks:
    """Reads walks from a StationWalk database. Reopens the file when it's replaced."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._con = None
        self._ino = None
        self._lock = threading.Lock()

    def _open(self):
        try:
            ino = self.path.stat().st_ino
        except FileNotFoundError:
            return None
        if self._con is None or ino != self._ino:
            if self._con is not None:
                self._con.close()
            self._con = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, check_same_thread=False)
            self._ino = ino
        return self._con

    def meta(self) -> dict:
        with self._lock:
            con = self._open()
            return dict(con.execute("SELECT key, value FROM meta").fetchall()) if con else {}

    def platforms(self, crs: str) -> list[str]:
        with self._lock:
            con = self._open()
            if con is None:
                return []
            return [r[0] for r in con.execute("SELECT ref FROM platforms WHERE crs = ?", (crs.upper(),))]

    def walk(self, crs: str, a: str, b: str) -> dict | None:
        """The walk from platform `a` to `b` at a station, or None when OSM doesn't have
        both platforms joined on foot. Platform names are matched as `route.platform_of`
        does: "12B" is platform 12 unless OSM has 12B itself."""
        with self._lock:
            con = self._open()
            if con is None:
                return None
            refs = [r[0] for r in con.execute("SELECT ref FROM platforms WHERE crs = ?", (crs.upper(),))]
            pa, pb = platform_of(refs, a), platform_of(refs, b)
            if pa not in refs or pb not in refs:
                return None
            if pa == pb:
                return {"from": pa, "to": pb, "via": "same platform", "minutes": 1,
                        "stepFree": {"via": "same platform", "minutes": 1, "lifts": []}}
            row = con.execute("SELECT via, minutes, sf_ok, sf_via, sf_minutes, lifts FROM pairs "
                              "WHERE crs = ? AND a = ? AND b = ?", (crs.upper(), pa, pb)).fetchone()
        if row is None or row[0] is None:
            return None
        via, minutes, sf_ok, sf_via, sf_minutes, lifts = row
        return {"from": pa, "to": pb, "via": via, "minutes": minutes,
                "stepFree": {"via": sf_via, "minutes": sf_minutes, "lifts": json.loads(lifts or "[]")}
                if sf_ok else None}

    def links(self, crs: str) -> list[dict]:
        """The walks from a National Rail station to the stations within 1 km of it."""
        with self._lock:
            con = self._open()
            if con is None:
                return []
            ask = ("SELECT other, other_crs, other_atco, other_name, other_kind, other_lat, other_lon, "
                   "straight, seconds, minutes, mapped, estimated, road{} FROM links WHERE crs = ?")
            try:
                rows = con.execute(ask.format(", streets"), (crs.upper(),)).fetchall()
            except sqlite3.OperationalError:
                try:
                    rows = [(*row, None) for row in con.execute(ask.format(""), (crs.upper(),))]    # schema 2
                except sqlite3.OperationalError:  # a schema 1 database
                    return []
        keys = ("other", "crs", "atco", "name", "kind", "lat", "lon", "straight", "seconds", "minutes", "mapped",
                "estimated", "road", "streets")
        return [{**dict(zip(keys, r)), "streets": json.loads(r[-1]) if r[-1] else []} for r in rows]
