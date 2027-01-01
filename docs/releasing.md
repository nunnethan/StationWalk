# Releasing the database

Every database that anyone uses publicly is first published here, byte for byte, as a GitHub release. That includes any app or service using it, including ones run by the maintainer. Nothing private is added to it on the way. Releases are free to download without an account or key.

## Steps

1. **Software.** If the code changed since the last release, tag it `vX.Y.Z` and update `__version__` in `stationwalk/__init__.py` and `pyproject.toml`.
2. **Build** from a fresh extract, in the pinned Docker environment, with the release tag named after the extract’s date:

   ```
   docker build -t stationwalk .
   docker run --rm --memory=4g -v "$PWD/work:/work" stationwalk \
       build --download --work /work --out /work/stationwalk.sqlite --release db-YYYY-MM-DD
   docker run --rm --memory=4g -v "$PWD/work:/work" stationwalk \
       links --extract /work/great-britain-latest.osm.pbf --work /work --db /work/stationwalk.sqlite
   ```

   To make only the walks between stations again, from the same extract, run `links` on the released database with `--release db-YYYY-MM-DD-r2`.

   The walks between stations must come from the same extract as the rest: `links` refuses a different file, and `check` fails if they differ.

3. **Check** it: `python -m stationwalk check work/stationwalk.sqlite` must print `ok`. Compare its coverage with the last release’s, and look at the stations whose `signature` changed.
4. **Package** it: `scripts/package.sh work/stationwalk.sqlite db-YYYY-MM-DD` writes to `release/`:
   - `stationwalk-YYYY-MM-DD.sqlite.gz`
   - `stationwalk-YYYY-MM-DD-csv.zip`
   - `provenance.json`
   - `SHA256SUMS`
5. **Publish** the release:

   ```
   gh release create db-YYYY-MM-DD release/* --title "Database YYYY-MM-DD" --notes-file release/NOTES.md
   ```

   `release/NOTES.md` is written by hand. It gives the extract date, the software version, the counts, what changed since the last release, and the attribution.
6. **Only then** put the same file into use. Anyone running StationWalk in production should check the file’s SHA-256 against `SHA256SUMS` before switching to it.

## The doors file

The doors file ([doors.md](doors.md)) has releases of its own, tagged `doors-YYYY-MM-DD` after the extract’s date, and the same rules apply:

```
python -m stationwalk doors --extract work/great-britain-latest.osm.pbf --out work/stationwalk-doors.sqlite --release doors-YYYY-MM-DD
scripts/package-doors.sh work/stationwalk-doors.sqlite doors-YYYY-MM-DD
gh release create doors-YYYY-MM-DD release-doors/* --title "Doors YYYY-MM-DD" --notes-file NOTES
```

## Keeping old releases

Old releases stay up, so that anyone can get the exact version an app used at a given time.

## What a release must not contain

Only what the build writes from OpenStreetMap: no other data, no hand corrections, and no files from a private system. `scripts/package.sh` packs only the database and files it writes itself.
