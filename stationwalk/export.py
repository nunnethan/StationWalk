"""Exports a StationWalk database as CSV files with its licence, for anyone who would
rather not use SQLite:

    python -m stationwalk export stationwalk.sqlite --out stationwalk-csv.zip
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sqlite3
import zipfile
from pathlib import Path

from . import db as database

TABLES = ("stations", "platforms", "pairs", "links")
README = """StationWalk database, CSV export

Contains information from OpenStreetMap (https://www.openstreetmap.org/copyright),
© OpenStreetMap contributors. This database is made available under the Open Database
License (ODbL) 1.0: https://opendatacommons.org/licenses/odbl/1-0/ (full text in
LICENSE-ODbL.txt). Any rights in individual contents of the database are licensed
under the Database Contents License: https://opendatacommons.org/licenses/dbcl/1-0/

The columns are described in docs/schema.md of the StationWalk repository, and the
build's provenance (extract, date, checksum, software version) is in meta.json.
"""


def export(src: Path, out: Path, licence_text: str | None = None) -> None:
    con = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        present = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        for name in (t for t in TABLES if t in present):
            cur = con.execute(f"SELECT * FROM {name} ORDER BY 1, 2" + (", 3" if name == "pairs" else ""))
            buf = io.StringIO()
            w = csv.writer(buf, lineterminator="\n")
            w.writerow([d[0] for d in cur.description])
            w.writerows(cur)
            z.writestr(f"{name}.csv", buf.getvalue())
        z.writestr("meta.json", json.dumps(dict(con.execute("SELECT key, value FROM meta")), indent=2))
        z.writestr("README.txt", README)
        if licence_text:
            z.writestr("LICENSE-ODbL.txt", licence_text)
    con.close()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="stationwalk export")
    ap.add_argument("database", type=Path)
    ap.add_argument("--out", type=Path, default=Path("stationwalk-csv.zip"))
    args = ap.parse_args(argv)
    here = Path(__file__).resolve().parent.parent / "LICENSE-ODbL.txt"
    export(args.database, args.out, here.read_text() if here.exists() else None)
    print("wrote", args.out)
