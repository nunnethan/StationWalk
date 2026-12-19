#!/bin/sh
# Packs a checked StationWalk database for a GitHub release (docs/releasing.md).
#   scripts/package.sh work/stationwalk.sqlite db-2026-12-18
set -eu
db=$1
tag=$2
date=${tag#db-}
here=$(cd "$(dirname "$0")/.." && pwd)
out=$here/release
rm -rf "$out"
mkdir -p "$out"
python3 -m stationwalk check "$db"
python3 - "$db" "$tag" <<'PY'
import sqlite3, sys
meta = dict(sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True).execute("SELECT key, value FROM meta"))
if meta.get("release") != sys.argv[2]:
    sys.exit(f"the database says release {meta.get('release')!r}, not {sys.argv[2]!r}: rebuild with --release")
PY
gzip -9 -n -c "$db" > "$out/stationwalk-$date.sqlite.gz"
python3 -m stationwalk export "$db" --out "$out/stationwalk-$date-csv.zip"
python3 - "$db" "$out/provenance.json" <<'PY'
import json, sqlite3, sys
meta = dict(sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True).execute("SELECT key, value FROM meta"))
meta["counts"] = json.loads(meta.get("counts", "{}"))
meta["sqliteSha256"] = __import__("hashlib").sha256(open(sys.argv[1], "rb").read()).hexdigest()
open(sys.argv[2], "w").write(json.dumps(meta, indent=2, ensure_ascii=False) + "\n")
PY
cd "$out" && shasum -a 256 stationwalk-* provenance.json > SHA256SUMS
cat SHA256SUMS
