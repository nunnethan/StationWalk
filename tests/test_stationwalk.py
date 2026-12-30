"""Walking graphs, routes, the database build and reading walks back."""
import json
import sqlite3
from pathlib import Path

from stationwalk import build, db
from stationwalk.graph import Station, read_opl, read_overpass, rings
from stationwalk.route import pair, platform_of

OSM = Path(__file__).parent / "fixtures" / "osm"


def test_oxford_and_reading():
    oxford = Station(read_overpass(OSM / "oxford.json"))
    assert sorted(oxford.platforms) == ["1", "2", "3", "4"]
    p = pair(oxford, "4", "3")
    assert (p["via"], p["minutes"], p["sf_ok"], p["sf_minutes"], len(p["lifts"])) == \
        ("over the footbridge", 4, True, 5, 2)
    reading = Station(read_overpass(OSM / "reading.json"))
    assert pair(reading, "15A", "8")["via"] == "over the footbridge"
    assert pair(reading, "11", "10")["via"] == "across the platform"
    lifts = pair(reading, "9", "7")
    assert lifts["minutes"] == 3 and lifts["sf_ok"] and len(lifts["lifts"]) == 2
    assert pair(reading, "9", "9B")["via"] == "same platform"


# A small station in osmium's text format, coordinates on ways: platform 1 a way,
# platform 2 a multipolygon of two halves, stairs up to a footbridge between them.
OPL = """\
n1 v1 T x-1.00000 y51.00000
n50 v1 Thighway=elevator x-1.00010 y51.00010
w10 v1 Trailway=platform,ref=1 Nn1x-1.00000y51.00000,n2x-1.00100y51.00000,n3x-1.00100y51.00004,n4x-1.00000y51.00004,n1x-1.00000y51.00000
w20 v1 T Nn5x-1.00000y51.00030,n6x-1.00050y51.00030,n7x-1.00050y51.00034
w21 v1 T Nn7x-1.00050y51.00034,n8x-1.00000y51.00034,n5x-1.00000y51.00030
w30 v1 Thighway=steps Nn11x-1.00040y51.00002,n12x-1.00040y51.00010
w31 v1 Thighway=footway,bridge=yes,name=Foot%20%bridge Nn12x-1.00040y51.00010,n13x-1.00040y51.00024
w32 v1 Thighway=steps Nn13x-1.00040y51.00024,n14x-1.00040y51.00032
r40 v1 Ttype=multipolygon,railway=platform,ref=2 Mw20@outer,w21@outer
"""


def test_osmium_text_with_a_multipolygon_platform():
    st = Station(read_opl(OPL.splitlines()))
    assert sorted(st.platforms) == ["1", "2"]
    assert any("name=Foot bridge" in f for edges in st.adj.values() for *_, flags in edges for f in flags)
    assert rings([[5, 6, 7], [7, 8, 5]]) == [[5, 6, 7, 8, 5]]
    p = pair(st, "1", "2")
    assert p["via"] == "over the footbridge" and not p["sf_ok"]


def test_split_sends_a_relation_where_its_ways_went(tmp_path):
    positions = build.station_positions(["n9 v1 Trailway=station,ref:crs=tst,name=Test%20%Halt x-1.00050 y51.00017"])
    assert positions == {"TST": {"lon": -1.0005, "lat": 51.00017, "name": "Test Halt", "osm": "n9"}}
    build.split([line + "\n" for line in OPL.splitlines()], positions, tmp_path, members={20, 21})
    got = (tmp_path / "TST.opl").read_text()
    assert "r40 " in got and "w20 " in got and "w31 " in got


ROAD_OPL = """\
n3 v1 Trailway=level_crossing x-1.00060 y51.00020
w10 v1 Trailway=platform,ref=1 Nn1x-1.00000y51.00000,n2x-1.00050y51.00000,n9x-1.00050y51.00004,n8x-1.00000y51.00004,n1x-1.00000y51.00000
w11 v1 Trailway=platform,ref=2 Nn4x-1.00000y51.00036,n5x-1.00050y51.00036,n6x-1.00050y51.00040,n7x-1.00000y51.00040,n4x-1.00000y51.00036
w20 v1 Thighway=footway Nn2x-1.00050y51.00000,n21x-1.00060y51.00000
w21 v1 Thighway=unclassified Nn21x-1.00060y51.00000,n3x-1.00060y51.00020,n22x-1.00060y51.00040
w22 v1 Thighway=footway Nn22x-1.00060y51.00040,n6x-1.00050y51.00040
"""


def test_platforms_joined_by_a_road_over_a_level_crossing():
    p = pair(Station(read_opl(ROAD_OPL.splitlines())), "1", "2")
    assert p["via"] == "over the level crossing" and p["sf_ok"]


AREA_OPL = """\
w10 v1 Trailway=platform,ref=1 Nn1x-1.00000y51.00000,n2x-1.00050y51.00000,n3x-1.00050y51.00004,n4x-1.00000y51.00004,n1x-1.00000y51.00000
w11 v1 Trailway=platform,ref=2 Nn5x-1.00000y51.00040,n6x-1.00050y51.00040,n7x-1.00050y51.00044,n8x-1.00000y51.00044,n5x-1.00000y51.00040
w20 v1 Thighway=steps Nn3x-1.00050y51.00004,n31x-1.00060y51.00012
w21 v1 Thighway=steps Nn6x-1.00050y51.00040,n32x-1.00060y51.00032
w30 v1 Tindoor=area,name=Concourse Nn31x-1.00060y51.00012,n33x-1.00090y51.00012,n34x-1.00090y51.00032,n32x-1.00060y51.00032,n31x-1.00060y51.00012
"""


def test_a_concourse_drawn_as_an_area_is_walked_across():
    p = pair(Station(read_opl(AREA_OPL.splitlines())), "1", "2")
    assert p["via"] == "via the concourse" and not p["sf_ok"]


def test_a_bridge_over_a_concourse_isnt_joined_to_it():
    opl = AREA_OPL + "w40 v1 Thighway=footway,bridge=yes Nn41x-1.00080y51.00020,n42x-1.00070y51.00022\n"
    st = Station(read_opl(opl.splitlines()))
    hub = next(n for n in st.pos if isinstance(n, str) and n.startswith("A3"))
    joined = {m for m, *_ in st.adj[hub]}
    assert 41 not in joined and 31 in joined


def test_platform_parts():
    assert platform_of(["1", "12", "12B"], "12B") == "12B"
    assert platform_of(["1", "12"], "12B") == "12"
    assert platform_of(["2"], "2F") == "2"
    assert platform_of(["A", "B"], "b") == "B"


def test_build_and_read_a_database(tmp_path):
    """The build from station files to a database, and reading walks from it."""
    boxes = tmp_path / "stations"
    boxes.mkdir()
    (boxes / "TST.opl").write_text(OPL + "w60 v1 Trailway=platform,ref=3 Nn61x-1.00900y51.00900,"
                                   "n62x-1.00950y51.00900,n63x-1.00950y51.00904,n61x-1.00900y51.00900\n")
    positions = {"TST": {"lon": -1.0005, "lat": 51.00017, "name": "Test Halt", "osm": "n9"},
                 "NON": {"lon": -2.0, "lat": 52.0, "name": "Nowhere", "osm": "n10"}}
    out = tmp_path / "sw.sqlite"
    counts = build.build(boxes, positions, out, {"osmDate": "2026-12-18T21:21:19Z", "extractSha256": "x"})
    assert counts == {"stations": 2, "platforms": 3, "pairs": 6, "pairsJoined": 2}
    con = sqlite3.connect(out)
    assert con.execute("SELECT name, platforms, groups FROM stations WHERE crs = 'TST'").fetchone() == ("Test Halt", 3, 2)
    assert dict(con.execute("SELECT ref, grp FROM platforms")) == {"1": 1, "2": 1, "3": 2}
    meta = dict(con.execute("SELECT key, value FROM meta"))
    assert meta["osmDate"] == "2026-12-18T21:21:19Z" and "ODbL" in meta["licence"] and "OpenStreetMap" in meta["attribution"]
    walks = db.Walks(out)
    assert walks.walk("TST", "1", "2")["via"] == "over the footbridge"
    assert walks.walk("tst", "2B", "1")["to"] == "1"              # a part of platform 2
    assert walks.walk("TST", "1", "3") is None                    # not joined on foot
    assert walks.walk("TST", "1", "7") is None                    # not in OSM
    assert walks.walk("TST", "2", "2")["via"] == "same platform"
    assert walks.walk("NON", "1", "2") is None


def test_check_passes_a_built_database(tmp_path):
    from stationwalk.check import check
    boxes = tmp_path / "stations"
    boxes.mkdir()
    (boxes / "TST.opl").write_text(OPL)
    out = tmp_path / "sw.sqlite"
    build.build(boxes, {"TST": {"lon": -1.0005, "lat": 51.00017, "name": "Test", "osm": "n9"}}, out,
                {"osmDate": "2026-12-18T21:21:19Z", "extractSha256": "x"})
    failures, coverage = check(out)
    assert failures == [] and coverage["pairsWithWalk"] == 2 and coverage["stationsAllJoined"] == 1


# Two stations 300 m apart: a National Rail station with an entrance on a street, and an
# Underground station drawn as a node and again as an area, with no entrance mapped.
LINKS_STATIONS = """\
n1 v1 Trailway=station,ref:crs=AAA,name=Alpha x-1.00000 y51.00000
n2 v1 Trailway=station,station=subway,name=Beta%20%Underground%20%Station,naptan:AtcoCode=940GZZLUBET x-1.00000 y51.00270
w3 v1 Tpublic_transport=station,station=subway,name=Beta Nn31x-1.00010y51.00265,n32x-0.99990y51.00265,n33x-0.99990y51.00275,n31x-1.00010y51.00265
n4 v1 Trailway=station,ref:crs=FAR,name=Far x-1.10000 y51.00000
"""
LINKS_WAYS = """\
n10 v1 Trailway=train_station_entrance x-1.00000 y51.00020
w20 v1 Thighway=footway Nn10x-1.00000y51.00020,n11x-1.00000y51.00100
w21 v1 Thighway=residential Nn11x-1.00000y51.00100,n12x-1.00000y51.00260
"""


def test_a_walk_between_two_stations(tmp_path):
    from stationwalk import links
    points = links.station_points(LINKS_STATIONS.splitlines())
    assert sorted(p["key"] for p in points) == ["940GZZLUBET", "AAA", "FAR"]   # Beta once
    near = links.neighbours(points)
    assert [q["key"] for q in near["AAA"]] == ["940GZZLUBET"] and "FAR" not in near
    boxes = tmp_path / "links"
    boxes.mkdir()
    (boxes / "AAA.opl").write_text(LINKS_WAYS)
    out = tmp_path / "sw.sqlite"
    counts = links.build_links(points, boxes, out)
    assert counts["links"] == 1 and counts["walked"] == 1
    [walk] = db.Walks(out).links("aaa")
    # 265 m mapped from the entrance (177 of them on a road), 11 m from Beta's point to the street
    assert (walk["atco"], walk["kind"], walk["mapped"], walk["road"], walk["estimated"]) == \
        ("940GZZLUBET", "subway", 265, 177, 11)
    assert walk["minutes"] == 4 and 250 < walk["straight"] < 310


# A Tube station's entrance lies nearest to a railway station's name, and a footbridge from its
# platforms to the next railway station goes the other way (Waterloo East, 0.3.0).
EAST_STATIONS = """\
n1 v1 Trailway=station,ref:crs=WST,name=West x-1.00000 y51.00000
n2 v1 Trailway=station,ref:crs=EST,name=East x-0.99500 y51.00000
"""
EAST_WAYS = """\
n10 v1 Trailway=train_station_entrance x-1.00000 y51.00000
n30 v1 Trailway=subway_entrance x-0.99480 y51.00010
w20 v1 Thighway=footway,name=The%20%Footbridge Nn10x-1.00000y51.00000,n11x-0.99600y51.00000
w21 v1 Trailway=platform,ref=A Nn11x-0.99600y51.00000,n12x-0.99500y51.00000,n13x-0.99500y51.00005,n14x-0.99600y51.00005,n11x-0.99600y51.00000
w22 v1 Thighway=residential,name=Long%20%Road Nn10x-1.00000y51.00000,n15x-1.00000y51.00300
w23 v1 Thighway=residential Nn15x-1.00000y51.00300,n16x-0.99480y51.00300
w24 v1 Thighway=residential,name=Short%20%Street Nn16x-0.99480y51.00300,n30x-0.99480y51.00010
w25 v1 Trailway=platform,ref=1,subway=yes Nn15x-1.00000y51.00300,n17x-1.00010y51.00300
"""


def test_a_railway_station_is_reached_by_its_platforms_not_the_undergrounds_door(tmp_path):
    from stationwalk import links
    points = links.station_points(EAST_STATIONS.splitlines())
    boxes = tmp_path / "links"
    boxes.mkdir()
    for crs in ("WST", "EST"):
        (boxes / f"{crs}.opl").write_text(EAST_WAYS)
    out = tmp_path / "sw.sqlite"
    links.build_links(points, boxes, out)
    [walk] = db.Walks(out).links("WST")
    assert walk["crs"] == "EST" and 275 < walk["mapped"] < 290 and walk["estimated"] == 0
    assert walk["streets"] == [["The Footbridge", walk["mapped"]]]
    [back] = db.Walks(out).links("EST")
    assert back["mapped"] == walk["mapped"] and back["streets"] == walk["streets"]
