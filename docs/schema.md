# Database schema

One SQLite file with five tables. The CSV export holds the same tables, one file each, plus `meta.json`. Schema version 3 (`meta.schema`); version 1 had no `links` table.

## stations

One row for each station feature in OpenStreetMap with a `ref:crs` tag.

| Column | Type | Meaning |
|---|---|---|
| crs | text, key | the `ref:crs` tag, in capitals |
| name | text | the `name` tag |
| osm | text | the OSM element the code came from: `n123` (node), `w456` (way) or `r789` (relation) |
| lat, lon | real | that element’s position, or the mean of its nodes |
| platforms | integer | how many numbered platforms were found within 500 m |
| groups | integer | how many separate groups the platforms fall into on foot (1 means every platform is joined to every other) |
| signature | text | what the walks depend on (platform numbers, number of lifts, bridges and tunnels), to see which stations changed between releases |
| built | text | when the row was built (UTC, ISO 8601) |

## platforms

| Column | Type | Meaning |
|---|---|---|
| crs, ref | text, key | the station and the platform’s `ref` |
| grp | integer | the group it is joined to on foot: 1 is the largest group, and platforms with the same number are joined |
| island | text | JSON list of the platforms it shares OSM nodes with (the other face of an island, for example) |
| lat, lon | real | the centre of its outline |

## pairs

One row for each ordered pair of platforms at a station (a to b and b to a are separate rows).

| Column | Type | Meaning |
|---|---|---|
| crs, a, b | text, key | the station and the two platforms |
| via | text | the description, for example “over the footbridge”; NULL when OSM has no way between them |
| minutes | integer | the quickest walk, rounded up, with 90 s added for starting and ending along the platforms |
| sf_ok | integer | 1 if OSM has a way with no steps, escalators or unmapped changes of level, 0 if not, NULL when there’s no way at all |
| sf_via, sf_minutes | text, integer | that step-free way’s description and time |
| lifts | text | JSON list of the OSM node ids of the lifts the step-free way uses |

## meta

| Key | Meaning |
|---|---|
| schema | the schema version |
| release | the release tag, for example `db-2026-12-18` |
| osmDate | the extract’s replication timestamp |
| extractUrl, extractFile, extractSha256 | where the extract came from, and its checksum |
| osmium | the osmium-tool version used |
| software | the StationWalk version that built the stations and the walks inside them |
| linksSoftware, linksBuilt | the version that worked out the walks between stations, and when (from 0.3) |
| built | when the build finished (UTC) |
| counts | JSON: stations, platforms, pairs, pairs with a walk |
| licence, attribution | the ODbL and the credit to OpenStreetMap |

## links

Walks over the street from a National Rail station to every station within 1 km of it in a straight line: other National Rail stations, and Underground, DLR, Overground, tram, Metro and subway stations. Added in StationWalk 0.2 (`python -m stationwalk links`).

| Column | Type | Meaning |
|---|---|---|
| crs | text | the National Rail station |
| other | text | the other station: its `ref:crs`, else its `naptan:AtcoCode`, else its OSM element (`n123`) |
| other_crs, other_atco, other_name | text | its `ref:crs`, `naptan:AtcoCode` and `name` tags |
| other_kind | text | its `station` tag (`subway`, `light_rail`, `train`…), or `tram` for a tram stop |
| other_osm, other_lat, other_lon | text, real | the OSM element and its position |
| straight | integer | metres in a straight line |
| seconds, minutes | integer | the quickest walk, and that rounded up to minutes; empty when OSM doesn't join the two within 20 minutes |
| mapped | integer | metres walked on ways mapped in OSM |
| estimated | integer | metres from a station's point to the nearest mapped way, where it has no entrance mapped |
| road | integer | metres of the mapped part on public roads |
| streets | text | JSON: `[[name, metres], …]`, the ways walked along in order, those of one name together. The names are OSM's; `null` where a way has none, or crosses an area, or is railway too. Added in schema version 3 |

The walk is from entrance to entrance where OSM has the entrances (`railway=train_station_entrance`, `railway=subway_entrance`) within 150 m of the station. A National Rail station's ways in also include its own platforms, wherever a mapped path meets one, and never an Underground entrance (0.3). Nothing is added for walking inside the stations.
