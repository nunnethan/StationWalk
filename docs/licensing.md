# How the licences apply

This is how I read the Open Database License (ODbL) 1.0 and the OpenStreetMap Foundation’s community guidelines for this project. I’m not a lawyer, and this isn’t legal advice. Where the licence or the guidelines aren’t clear, I say so below and take the more cautious reading. Nothing here is a promise that any particular use complies.

Sources, read in December 2026:

- the ODbL 1.0, especially sections 4.3 to 4.6 (https://opendatacommons.org/licenses/odbl/1-0/);
- the OSMF guidelines on attribution, produced works, collective databases, horizontal map layers, substantial extracts and trivial transformations (https://osmfoundation.org/wiki/Licence/Community_Guidelines).

## The pieces

| Piece | What it is under the ODbL | Licence |
|---|---|---|
| OpenStreetMap (the Great Britain extract) | the Database | ODbL, © OpenStreetMap contributors |
| StationWalk’s code | not data: software that reads the Database | MIT |
| The intermediate files a build writes (filtered `.pbf`, one OPL file per station) | Derivative Databases, used only inside the build | not published; anyone can make them again with the code |
| The StationWalk database (`stationwalk-*.sqlite`, the CSV export) | a Derivative Database | ODbL, published in full |
| The doors database (`stationwalk-doors-*.sqlite`, the CSV export) | a Derivative Database | ODbL, published in full |
| Routes and descriptions shown to people (“Plat 3, over the footbridge · 4 min”) | Produced Works | need the credit to OpenStreetMap (section 4.3) |
| The test fixtures in `tests/fixtures/osm/` | extracts of the Database, unchanged | ODbL |

## Why the database is a Derivative Database

A Derivative Database is a database “based upon the Database” that includes a substantial part of it. StationWalk’s database holds the code, name, position and OSM element of 2,857 stations and the numbers and positions of about 6,500 platforms, all copied from OpenStreetMap. It also holds walks worked out from OpenStreetMap’s paths: about 29,500 between platforms and, since 0.2, about 2,800 between neighbouring stations. For those, the other station’s code is its `ref:crs` or `naptan:AtcoCode` tag as mapped in OpenStreetMap; nothing is taken from NaPTAN itself. The Foundation’s Substantial guideline treats fewer than 100 features as insubstantial, and this is many times that.

The draft Trivial Transformations guideline suggests that routing data worked out from OpenStreetMap alone might not need sharing. That guideline is at the proposal stage and isn’t endorsed. Either way, I publish the whole database, which meets section 4.6(a) without relying on it.

## Publishing it (sections 4.4, 4.6 and 4.7)

- Each database anyone uses publicly is released here in full under the ODbL. That includes the maintainer’s own uses, and covers section 4.6(a). The code and `docs/method.md` also describe how to make it again (section 4.6(b)).
- The release is a machine-readable file (SQLite and CSV), free to download with no account or key, as section 4.6 asks.
- Nothing in it is encrypted, signed in a way that restricts use, or tied to a service (section 4.7).
- It contains nothing except OpenStreetMap data and what the code works out from it. That keeps section 4.4(d) simple, because nothing with an incompatible licence goes in.

## The code isn’t the data

Publishing the code alone wouldn’t satisfy the ODbL. Section 4.6(b) allows a method instead of the database, but only together with “any additional Contents” the derivative database used. StationWalk uses no additional contents, and the full database is published anyway.

The code is under MIT because it contains no OpenStreetMap data. The test fixtures are the exception: they’re OpenStreetMap extracts, kept in their own folder with their own notice, and the licences say so.

## Produced Works (section 4.3)

A route shown to a person, an app’s change card, or a printed sentence such as “over the footbridge, allow 4 min” is a Produced Work. Anyone who shows them publicly must credit OpenStreetMap:

> Contains information from OpenStreetMap, © OpenStreetMap contributors, made available under the Open Database License (ODbL). https://www.openstreetmap.org/copyright

The Foundation’s attribution guidelines have a section on routing engines:

- an application that incorporates a routing engine using OpenStreetMap data must credit OpenStreetMap;
- the routing instructions themselves need not each carry the credit, “as long as they do not form a Derivative Database”.

Where an app shows routes from a StationWalk database, section 4.6 also asks it to offer that database to the people using it. A link from the app to the release it uses does that.

## Using it with other data

Section 4.5(b) says that making a Produced Work from a Derivative Database doesn’t create a further Derivative Database. So an app can look up a walk for the platforms in a live train departure, show it, and throw it away, without the train data becoming part of an ODbL database. That kind of lookup is a query at the time someone asks, and nothing is kept.

It’s different if someone stores the combination, for example a table that joins StationWalk’s walks to another source’s platform lists or station list and keeps the result. In the Foundation’s Collective Database guideline, a join by key between OpenStreetMap data and other data is a “reference”, and keeping the two in separate files doesn’t change that. A stored table of that kind is likely a Derivative Database in its own right. If it’s used publicly, it must be shared under the ODbL, or the method and the additional contents must be offered under section 4.6(b).

## Where it isn’t clear

1. **Change times worked out from walks.** A single number per station, such as “allow 6 minutes to change here”, worked out from StationWalk’s walks and kept as a table, is a small database derived from OpenStreetMap. If it’s combined with other data (which platforms trains use, how busy the station is), the guideline on references suggests it’s a Derivative Database. It isn’t obvious that one number per station is a “substantial” part of OpenStreetMap. With more than 100 stations, though, the cautious reading is that it is.
2. **Lookups repeated over time.** The Substantial guideline counts repeated small extractions as one. An app that only looks walks up one at a time, and keeps nothing, makes Produced Works. A cache of looked-up walks that grows to cover many stations could become a Derivative Database.
3. **Station codes.** The `ref:crs` codes are assigned by the rail industry and copied into OpenStreetMap by its contributors. StationWalk takes them from OpenStreetMap only. Matching them to another source’s codes is the kind of reference described above.
4. **Draft guidelines.** The Trivial Transformations guideline isn’t endorsed, and the attribution guideline’s section on routing engines says detailed guidelines don’t exist. Neither is relied on here.

## Third-party software

StationWalk uses only the Python standard library. The build runs osmium-tool (GPL-3.0) as a separate program, and the Docker image installs it from Debian. None of osmium’s code is in this repository. The tests use pytest (MIT).
