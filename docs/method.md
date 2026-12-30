# Method

This is how StationWalk turns an OpenStreetMap extract into walks between platforms. Every step is in the code (`stationwalk/build.py`, `graph.py`, `route.py`). Nothing is added, corrected or removed by hand, and no data source other than the OpenStreetMap extract is read.

## 1. The extract

The build reads a Great Britain extract in `.osm.pbf` format. Releases use Geofabrik’s `great-britain-latest.osm.pbf`. The build records the extract’s replication timestamp (`osmDate`), its file name and its SHA-256 in the database’s `meta` table, along with the osmium-tool version.

## 2. Filtering

osmium-tool puts coordinates on every way (`add-locations-to-ways`), then keeps two sets of features:

- **Stations:** anything tagged `railway=station` or `public_transport=station`.
- **Walking features:**
  - footways, paths, steps, corridors, lifts (`highway=elevator`), pedestrian areas and platforms;
  - public roads from service roads up to primary roads, and trunk roads or cycleways only where `foot=yes` or `foot=designated`;
  - level crossings, station entrances and ticket gates;
  - indoor areas and corridors;
  - platforms drawn as ways or as multipolygon relations, with the outer ways of those relations.

## 3. Stations

A station is any of those features with a `ref:crs` tag. The code is the three-letter Computer Reservation System code used on Britain’s railways, as OpenStreetMap contributors have tagged it. Where two features carry the same code, the first one osmium reads is used. A station’s position is its node, or the mean of its way’s nodes.

## 4. Splitting

Each walking feature goes to every station whose box it touches. The box is 500 m in each direction from the station’s position. A relation goes wherever its member ways went.

## 5. The walking graph

For each station:

- **Nodes** are the OSM nodes on walkable ways, plus one node for each platform number (“P9”) and one for each walkable area (a hub).
- **Edges** are the segments of walkable ways, each with a kind:
  - **stairs:** `highway=steps`;
  - **escalator:** `highway=steps` with `conveying=*`;
  - **lift:** `highway=elevator`;
  - **ramp:** any `incline` other than 0;
  - **level:** everything else.

  Edges also carry flags: bridge, tunnel, indoor, `level=*`, road and the bridge or tunnel’s name.
- **Platforms** are numbered by their `ref` tag (or `local_ref`). `ref=9;10` is two platforms, and `ref=9A` is both 9A and 9. A platform joins every walkable node on its outline or within 1.5 m of it.
- **Islands:** two platforms that share OSM nodes, such as the two faces of an island or a bay at the end of another platform, are joined directly. The pair is recorded as an island.
- **Areas:** a concourse, hall or pedestrian area drawn as an area is walked across, not only round its edge. Every walkable node on it or inside it is joined to a hub at its centre, if it’s on the area’s own level. That stops a footbridge passing over a concourse from being joined to it.

## 6. Routes

For every ordered pair of a station’s platforms, StationWalk finds the quickest route with Dijkstra’s algorithm. It walks at these speeds:

| Kind | Time |
|---|---|
| level and ramps | 1.2 m/s |
| stairs | 0.5 m/s, plus 15 s a flight |
| escalators | 0.7 m/s, plus 10 s |
| lifts | 60 s to wait and ride |
| a change of level with no stairs, escalator or lift mapped | 25 s, counted as probably stairs |
| the same change of level on a public road | no extra time (a road rising onto its bridge) |

A change of level is a move between ground, up (a bridge, or a `level` above 0) and down (a tunnel, or a `level` below 0).

The quoted `minutes` is the route’s time plus 90 seconds, rounded up to a whole minute. The extra 90 seconds is there because a walk starts and ends somewhere along a platform, not at its centre.

## 7. The step-free way

If the quickest route uses stairs, escalators or an unmapped change of level, StationWalk looks for another route that uses none of them. If one exists, it records it with its time and the OSM ids of the lifts it uses. If none exists, `sf_ok` is 0.

This only reflects what is mapped. A lift that isn’t mapped, or isn’t joined to the paths, looks like no lift at all. A lift that is mapped but out of service still looks usable.

## 8. The description

Each route gets one short description, taken from what it passes through, in this order:

1. **Footbridge or subway:** “over the footbridge” or “through the subway”. A bridge or a raised level counts as a footbridge; a tunnel or a lowered level counts as a subway.
2. **A road:** “over the level crossing”, “over the road bridge”, “under the railway” or “via the street”.
3. **A concourse, or two platforms that aren’t an island:** “via the concourse”.
4. **The two faces of an island with no change of level:** “across the platform” under 90 seconds, otherwise “along the platform”.

If the route passes ticket gates, “, through the ticket gates” is added. Two names that resolve to the same platform (section 9) are “same platform”, 1 minute.

## 9. Platform names

Timetables often name part of a platform with a letter: halves (12A, 12B), front and rear (2F, 2R), or ends (8E). Most of OpenStreetMap only maps the whole platform. So when asked about a platform that isn’t in the database, `platform_of` tries the number without its last letter. 12B becomes 12 unless the database has 12B itself.

## 10. What the database leaves out

- Stations without `ref:crs` in OpenStreetMap.
- Platforms without a `ref`.
- Anything about trains, timetables, which platforms are in use, how busy a station is, or whether a lift is working. StationWalk has no data of that kind.
- Walks between different stations (in development).

## Known limits

- Many stations are mapped without platform numbers, or with platforms that aren’t joined to any path. StationWalk reports such a station but has no walks for it.
- The 500 m box can miss a long way round at a very large station.
- The 1.2 m/s walking speed and the other times are fixed estimates. They aren’t measured at each station.

## Walks between stations (0.2)

`python -m stationwalk links` reads every station feature (`railway=station`, `public_transport=station`, `railway=tram_stop`) and, for each National Rail station, works out the quickest walk to every station within 1 km in a straight line, over the same walkable ways and public roads as the walks inside stations. Areas walked across (concourses, squares) are crossed by way of their centre.

A station's ways in are its mapped entrances within 150 m. For a National Rail station they are never an Underground entrance (`railway=subway_entrance`), and they include its own platforms: every point where a mapped path meets a railway platform within 400 m of the station and nearer to it than to any other (0.3). Without a mapped entrance, the mapped way nearest the station's point (within 150 m) counts too, and that gap is counted as estimated, not mapped. The `mapped` and `estimated` columns give the two parts in metres, so a user can see how much of each walk OSM has.
