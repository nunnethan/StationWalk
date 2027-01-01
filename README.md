# StationWalk

StationWalk works out how to walk between the platforms of Great Britain’s railway stations, and from each station to the stations near it, using only OpenStreetMap. For each station it builds a walking graph from the platforms, footbridges, subways, stairs, lifts, ramps, concourses, level crossings and nearby streets that OpenStreetMap contributors have mapped. It then finds a route for every ordered pair of platforms, with an estimated walking time and a short description such as “over the footbridge”.

From 0.4 it also works out which side of the train the doors open at a platform ([docs/doors.md](docs/doors.md)).

The results go into a single SQLite database, which is published with each release under the Open Database Licence. The software that builds it is under the MIT licence.

```
$ python -m stationwalk walk stationwalk.sqlite OXF 4 3
{
  "from": "4",
  "to": "3",
  "via": "over the footbridge",
  "minutes": 4,
  "stepFree": {"via": "over the footbridge", "minutes": 5, "lifts": [...]}
}
```

## Please read before relying on it

StationWalk estimates routes from community mapping. OpenStreetMap may be incomplete, out of date or wrong at any station, and StationWalk doesn’t check it against anything else. In particular:

- It can’t tell you whether a lift is working, whether a route is open today, or whether a station is staffed.
- A “step-free” route only means that OpenStreetMap shows no steps, escalators or unmapped changes of level along it. It isn’t an accessibility assessment, and it shouldn’t be the only thing anyone relies on to plan a journey.
- Walking times are estimates for an unhurried adult with no luggage, on an empty station.
- Platform numbers are matched as they’re tagged in OpenStreetMap (`ref` on the platform). Where a station is mapped without platform numbers, StationWalk has nothing to say about it.

For current information about a station, ask the train company or National Rail.

StationWalk isn’t associated with, or endorsed by, National Rail, Network Rail, any train company, or the OpenStreetMap Foundation.

## What it covers

- Reading a Great Britain extract (`.osm.pbf`) with osmium-tool, and finding stations by `ref:crs`
- Platforms drawn as ways or multipolygons, with their `ref` numbers
- Footways, steps, escalators, lifts, ramps, corridors, indoor areas and pedestrian areas, bridges and tunnels, ticket gates, level crossings and public roads near the station
- The quickest route between each ordered pair of platforms, and the quickest one with no steps if there is one, with the lifts it uses
- Generic descriptions of the way (“over the footbridge”, “through the subway”, “via the concourse”, “across the platform”, “over the level crossing”, “via the street”, “through the ticket gates”)
- Walks over the street from each National Rail station to every station within 1 km: other National Rail stations, and Underground, DLR, Overground, tram, Metro and subway stations (from 0.2). Each walk says how much of it followed mapped ways and how much was estimated in a straight line, where a station has no mapped way next to it.
- A database check and a CSV export

## Getting the database

Each [release](../../releases) carries:

| File | What it is |
|---|---|
| `stationwalk-YYYY-MM-DD.sqlite.gz` | the database (SQLite, gzip) |
| `stationwalk-YYYY-MM-DD-csv.zip` | the same tables as CSV, with the licence and provenance |
| `stationwalk-doors-YYYY-MM-DD.sqlite.gz`, `-csv.zip` | the side the doors open, as a separate file (from 0.4) |
| `provenance.json` | the OpenStreetMap extract, its date and SHA-256, the software version and counts |
| `SHA256SUMS` | checksums of the files above |

Database releases are tagged `db-YYYY-MM-DD`, after the date of the OpenStreetMap data. The software is tagged `vX.Y.Z`, and each database records the version that built it (`meta.software`). The columns are described in [docs/schema.md](docs/schema.md).

## Building it yourself

You need Python 3.12 or later and [osmium-tool](https://osmcode.org/osmium-tool/) (tested with 1.15.0, from Debian 12). There are no Python dependencies outside the standard library (pytest for the tests).

```
pip install .
python -m stationwalk build --download --work work/ --out stationwalk.sqlite
python -m stationwalk links --extract work/great-britain-latest.osm.pbf --work work/ --db stationwalk.sqlite
python -m stationwalk check stationwalk.sqlite
```

`--download` fetches Geofabrik’s `great-britain-latest.osm.pbf` (about 2 GB). To use a file you already have, give `--extract path/to/file.osm.pbf` instead. On a 4-core server with the 9 December 2026 Britain and Ireland extract, the build took 23 minutes and peaked at 3.8 GB of memory, almost all of it in the first step, which puts coordinates on every way. `--only OXF,RDG` builds just those stations. The walks between stations (`links`) must use the same extract; on the same server they took 19 minutes and also peaked at 3.8 GB.

Or with Docker, which pins the versions:

```
docker build -t stationwalk .
docker run --rm -v "$PWD/work:/work" stationwalk build --download --work /work --out /work/stationwalk.sqlite
docker run --rm -v "$PWD/work:/work" stationwalk links --extract /work/great-britain-latest.osm.pbf --work /work --db /work/stationwalk.sqlite
```

The method, the walking speeds and the rules behind the descriptions are in [docs/method.md](docs/method.md). Building the same extract with the same software version gives the same rows.

## Fixing a wrong route

If a route is wrong because the map is wrong or missing something, the fix belongs in OpenStreetMap, where it helps everyone. You can [edit the map](https://www.openstreetmap.org/) yourself, or leave a note at the station on openstreetmap.org describing what’s wrong for a local mapper to look at. The next database release will pick the change up.

If OpenStreetMap is right and StationWalk still gets it wrong, please open an issue here with the station’s code, the two platforms, and what the way actually is.

StationWalk never changes OpenStreetMap data, and it doesn’t accept hand corrections to its database.

## Licences

- The software (everything in this repository except the test fixtures) is under the [MIT licence](LICENSE).
- The databases StationWalk builds, and the test fixtures in `tests/fixtures/osm/`, contain information from OpenStreetMap and are under the [Open Database Licence (ODbL) 1.0](DATA-LICENCE.md).

Contains information from [OpenStreetMap](https://www.openstreetmap.org/copyright), © OpenStreetMap contributors, which is made available here under the [Open Database License (ODbL)](https://opendatacommons.org/licenses/odbl/1-0/).

If you show StationWalk’s routes to other people, credit OpenStreetMap as its [attribution guidelines](https://osmfoundation.org/wiki/Licence/Attribution_Guidelines) describe. If you make and use a changed version of the database publicly, the ODbL asks you to share it on the same terms. [docs/licensing.md](docs/licensing.md) explains how I read the licence for this project, and where it isn’t clear.
