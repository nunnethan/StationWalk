# Which side the doors open

From 0.4, StationWalk also works out which side of the train a platform is on, from OpenStreetMap alone. You give it a station, a platform and the station the train comes from. It says “left”, “right” or nothing. Left and right are as you face the way the train goes.

```
$ python -m stationwalk side stationwalk-doors.sqlite ACT 1 MAO
{
  "side": "left",
  "checked": true
}
```

It’s a separate file, `stationwalk-doors-YYYY-MM-DD.sqlite`, so the walks database stays as it was.

## Please read before relying on it

A wrong side is worse than none: somebody with a suitcase or a wheelchair waits at the wrong door. So it says nothing wherever the map doesn’t settle it. It can still be wrong where the map is wrong, and above all where a platform has the wrong number on the map.

- `checked` is 1 when the number is on the track that trains going that way normally keep to. That catches two platforms with their numbers the wrong way round.
- `checked` is 0 when that can’t be tested, because other lines run on both sides or on neither, or the line ends there. Those answers are only as good as the platform number in OpenStreetMap.

I compared 272 stations with the platforms trains used on one day. At eight of them the map had the numbers the wrong way round for every train, and the file gives those trains no side. A mistake like that where `checked` is 0 would go unnoticed.

## How it works

1. **What is beside each track.** Every 4 m along the track it looks straight out to the left and right. The first thing within 5 m counts: a platform, or another track.
2. **Which track is the platform’s.** The number comes from the platform (`ref`), a platform edge (`railway=platform_edge`) or a stop position (`railway=stop`) on the track. An island drawn as one shape with two numbers needs an edge or a stop position to tell its faces apart.
3. **Platforms on both sides of a track.** The number decides, when the platform opposite has a different one. If it has the same number or none, a fence or wall along its edge can settle it. Platforms tagged as disused don’t count.
4. **The way in.** It follows the tracks from the station before, without turning sharper than a train can, and finds which end of the platform the train arrives at. If the other end is less than twice as far, it says nothing.
5. **Keeping left.** Trains in Britain normally keep left. If the only other line is on the train’s left, or the track is tagged with the opposite direction (`railway:preferred_direction`), then either the train is running the unusual way or the number is on the wrong platform. Nothing tells those apart, so it says nothing.

The distances and limits are at the top of `stationwalk/doors/sides.py`. Nothing is corrected by hand, and there is no list of exceptions.

## The file

`sides` has one row for each station, platform and station before:

| Column | Type | Meaning |
|---|---|---|
| crs | text, key | the station’s `ref:crs` |
| platform | text, key | the number in OpenStreetMap: `4`, `4A` |
| before | text, key | the station the train comes from: the next along the track |
| side | text | `left`, `right`, or NULL for no answer |
| checked | integer | 1 or 0, as above; NULL when there’s no answer |
| why | text | why there’s no answer, or why it can’t be checked |

`stations` has each station’s `crs`, `name`, OSM element (`osm`) and how many numbered platforms it has (`platforms`). `meta` has the same keys as the walks database. Schema version 1.

## Asking it

- **Before** is the last station the train passes, whether or not it stops there. The file holds only neighbours along the track.
- **Parts of platforms.** 12B is looked up as 12 where the map has no 12B. 12 is answered from 12A and 12B only if they agree. `Sides.side` in `stationwalk/doors/db.py` does this.
- The side is for the train coming in. If it leaves the way it came, left and right swap.

## Building it

```
python -m stationwalk doors --extract great-britain-latest.osm.pbf --out stationwalk-doors.sqlite
python -m stationwalk doors --check stationwalk-doors.sqlite --csv stationwalk-doors-csv.zip
```

It needs a C compiler and zlib, for the small program that reads the extract (`pick.c`), and not osmium. On an 18 GB Mac it took about three minutes and 2.3 GB of memory.
