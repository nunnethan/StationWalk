#!/bin/sh
# Packs a checked doors database for a GitHub release of its own (docs/releasing.md).
#   scripts/package-doors.sh work/stationwalk-doors.sqlite doors-2026-12-09
set -eu
db=$1
tag=$2
date=${tag#doors-}
here=$(cd "$(dirname "$0")/.." && pwd)
out=$here/release-doors
rm -rf "$out"
mkdir -p "$out"
cd "$here"
python3 - "$db" "$tag" <<'PY'
import sqlite3, sys
meta = dict(sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True).execute("SELECT key, value FROM meta"))
if meta.get("release") != sys.argv[2]:
    sys.exit(f"the database says release {meta.get('release')!r}, not {sys.argv[2]!r}: rebuild with --release")
PY
python3 -m stationwalk doors --check "$db" --csv "$out/stationwalk-doors-$date-csv.zip"
gzip -9 -n -c "$db" > "$out/stationwalk-doors-$date.sqlite.gz"
python3 - "$db" "$out/provenance.json" <<'PY'
import hashlib, json, sqlite3, sys
meta = dict(sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True).execute("SELECT key, value FROM meta"))
meta["counts"] = json.loads(meta["counts"])
meta["sqliteSha256"] = hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest()
open(sys.argv[2], "w").write(json.dumps(meta, indent=2, ensure_ascii=False) + "\n")
PY
cd "$out" && shasum -a 256 stationwalk-doors-* provenance.json > SHA256SUMS
cat SHA256SUMS
