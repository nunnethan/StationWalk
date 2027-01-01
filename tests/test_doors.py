"""Made-up stations whose answers are known. """
import math
import unittest

from stationwalk.doors.osm import disused, refs
from stationwalk.doors.sides import Railway

LAT = 51.4


def pt(x, y):
    """Metres east and north of a point in Berkshire → 1e-7 degrees."""
    return round((-0.8 + x / (111320 * math.cos(math.radians(LAT)))) * 1e7), round((LAT + y / 110540) * 1e7)


def track(i, *pts, kind="rail"):
    return {"id": i, "kind": kind, "tags": {}, "pts": [pt(*p) for p in pts]}


def plat(i, ref, x0, y0, x1, y1):
    ring = [pt(*p) for p in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0))]
    return {"id": i, "tags": {"railway": "platform", "ref": ref}, "parts": [ring], "refs": refs({"ref": ref})}


def edge(i, ref, *pts):
    return {"id": i, "tags": {"railway": "platform_edge", "ref": ref}, "parts": [[pt(*p) for p in pts]],
            "refs": refs({"ref": ref})}


def stop(ref, x, y):
    return {"id": "s", "at": pt(x, y), "tags": {"railway": "stop"}, "refs": refs({"ref": ref})}


def station(crs, x, y=0):
    return {"id": crs, "at": pt(x, y), "tags": {"ref:crs": crs}}


def railway(tracks, platforms, edges=(), stops=(), nodes=None, fences=()):
    """AAA at x=0, BBB at x=3000, CCC at x=6000: AAA and CCC each have a platform beside y=0."""
    ends = [plat("pa", "1", -60, 1.6, 60, 5), plat("pc", "1", 5940, 1.6, 6060, 5)]
    return Railway({"tracks": tracks, "platforms": ends + platforms, "edges": list(edges), "stops": list(stops),
                    "stations": [station("AAA", 0), station("BBB", 3000), station("CCC", 6000)], "nodes": nodes or {},
                    "fences": [{"id": "f", "pts": [pt(*p) for p in f]} for f in fences]})


# Two tracks joined by crossovers near each outer station, so both can be reached from both.
MAIN = track("down", (-200, 0), (300, 0), (2900, 0), (3100, 0), (5700, 0), (6200, 0))
OTHER = track("up", (300, 0), (360, -3.4), (2900, -3.4), (3100, -3.4), (5640, -3.4), (5700, 0))
WIDE = track("up", (300, 0), (400, -12), (2900, -12), (3100, -12), (5600, -12), (5700, 0))


class Sides(unittest.TestCase):
    def test_side_platforms(self):
        r = railway([MAIN, OTHER], [plat("p1", "1", 2940, 1.6, 3060, 5), plat("p2", "2", 2940, -8, 3060, -5)])
        # Going east, platform 1 (to the north) is on the left.
        self.assertEqual(r.side("BBB", "1", "AAA")["side"], "left")
        self.assertEqual(r.side("BBB", "2", "CCC")["side"], "left")

    def test_wrong_track_for_the_direction_is_silent(self):
        # As at Earley: the numbers may be on the wrong platforms.
        r = railway([MAIN, OTHER], [plat("p1", "1", 2940, 1.6, 3060, 5), plat("p2", "2", 2940, -8, 3060, -5)])
        self.assertIn("other track", r.side("BBB", "1", "CCC")["why"])
        self.assertIn("other track", r.side("BBB", "2", "AAA")["why"])

    def test_tagged_direction(self):
        # A middle line, with others on both sides: only its tag says which way trains run.
        def middle(way):
            tags = {"railway:preferred_direction": way} if way else {}
            return railway([dict(MAIN, tags=tags), track("n", (300, 0), (400, 12), (5600, 12), (5700, 0)), WIDE],
                           [plat("p1", "1", 2940, 1.6, 3060, 5)])
        self.assertEqual(middle(None).side("BBB", "1", "AAA")["keeps left"], "can’t tell")
        self.assertEqual(middle("forward").side("BBB", "1", "AAA")["keeps left"], "yes")
        self.assertIsNone(middle("backward").side("BBB", "1", "AAA")["side"])

    def test_single_line_both_ways(self):
        r = railway([MAIN], [plat("p1", "1", 2940, 1.6, 3060, 5)])
        self.assertEqual(r.side("BBB", "1", "AAA")["side"], "left")
        self.assertEqual(r.side("BBB", "1", "CCC")["side"], "right")

    def test_way_drawn_backwards_changes_nothing(self):
        back = dict(MAIN, pts=MAIN["pts"][::-1])
        r = railway([back, OTHER], [plat("p1", "1", 2940, 1.6, 3060, 5)])
        self.assertEqual(r.side("BBB", "1", "AAA")["side"], "left")

    def test_island_without_faces_is_silent(self):
        r = railway([MAIN, WIDE], [plat("p", "1;2", 2940, -10.4, 3060, -1.6)])
        self.assertIsNone(r.side("BBB", "1", "AAA")["side"])

    def test_island_with_one_number_is_silent(self):
        r = railway([MAIN, WIDE], [plat("p", "1", 2940, -10.4, 3060, -1.6)])
        self.assertIsNone(r.side("BBB", "1", "AAA")["side"])

    def test_island_with_edges(self):
        r = railway([MAIN, WIDE], [plat("p", "1;2", 2940, -10.4, 3060, -1.6)],
                    [edge("e1", "1", (2940, -1.6), (3060, -1.6)), edge("e2", "2", (2940, -10.4), (3060, -10.4))])
        self.assertEqual(r.side("BBB", "1", "AAA")["side"], "right")
        self.assertEqual(r.side("BBB", "2", "CCC")["side"], "right")

    def test_island_with_stops(self):
        r = railway([MAIN, WIDE], [plat("p", "1;2", 2940, -10.4, 3060, -1.6)], stops=[stop("2", 2900, -12)])
        self.assertEqual(r.side("BBB", "2", "CCC")["side"], "right")
        self.assertIsNone(r.side("BBB", "1", "AAA")["side"])

    def test_stop_gives_a_platform_its_number(self):
        r = railway([MAIN, WIDE], [plat("p", "", 2940, -10.4, 3060, -1.6)], stops=[stop("2", 2900, -12)])
        self.assertEqual(r.numbers("BBB"), ["2"])
        self.assertEqual(r.side("BBB", "2", "CCC")["side"], "right")
        self.assertIsNone(r.side("BBB", "1", "AAA")["side"])

    def test_edge_and_stop_disagree(self):
        r = railway([MAIN, WIDE], [plat("p", "1;2", 2940, -10.4, 3060, -1.6)],
                    [edge("e1", "1", (2940, -1.6), (3060, -1.6))], [stop("1", 2900, -12)])
        self.assertIsNone(r.side("BBB", "1", "AAA")["side"])

    def test_platform_on_both_sides(self):
        def both(a, b):
            return railway([MAIN], [plat("p1", a, 2940, 1.6, 3060, 5), plat("p2", b, 2940, -5, 3060, -1.6)])
        self.assertEqual(both("1", "2").side("BBB", "1", "AAA")["side"], "left")
        self.assertEqual(both("1", "2").side("BBB", "2", "AAA")["side"], "right")
        for a, b in (("1", "1"), ("1", ""), ("1", "1;2")):
            self.assertIsNone(both(a, b).side("BBB", "1", "AAA")["side"])

    def test_disused(self):
        self.assertTrue(disused({"railway": "platform", "disused:railway": "platform", "ref": "1"}))
        self.assertFalse(disused({"railway": "platform", "ref": "1"}))

    def test_fence_settles_a_platform_on_both_sides(self):
        both = [plat("p1", "1", 2940, 1.6, 3060, 5), plat("p2", "", 2940, -5, 3060, -1.6)]
        r = railway([MAIN], both, fences=[[(2935, -2.2), (3065, -2.2)]])
        self.assertEqual(r.side("BBB", "1", "AAA")["side"], "left")
        shut = railway([MAIN], [plat("p2", "2", 2940, -5, 3060, -1.6)], fences=[[(2935, -2.2), (3065, -2.2)]])
        self.assertIsNone(shut.side("BBB", "2", "AAA")["side"])
        half = railway([MAIN], both, fences=[[(2935, -2.2), (3000, -2.2)]])
        self.assertIsNone(half.side("BBB", "1", "AAA")["side"])
        back = railway([MAIN], both, fences=[[(2935, -5), (3065, -5)]])     # the far edge of platform 2
        self.assertIsNone(back.side("BBB", "1", "AAA")["side"])

    def test_platform_behind_another_track_is_not_this_tracks(self):
        r = railway([MAIN, OTHER], [plat("p2", "2", 2940, -8, 3060, -4.9)])
        self.assertEqual(r.side("BBB", "2", "AAA")["ways"], ["up"])

    def test_loop_reached_from_either_end(self):
        # From AAA a second line runs round and comes back into BBB from the east.
        bend = [(3600 + 100 * math.sin(math.radians(d)), 100 + 100 * math.cos(math.radians(d))) for d in range(0, 181, 20)]
        loop = track("loop", (300, 0), (800, 150), (1500, 200), *bend)
        r = railway([track("down", (-200, 0), (300, 0), (2900, 0), (3100, 0), (3600, 0), (6200, 0)), loop],
                    [plat("p1", "1", 2940, 1.6, 3060, 5)])
        self.assertIsNone(r.side("BBB", "1", "AAA")["side"])

    def test_no_way_in(self):
        r = railway([track("a", (-200, 0), (1000, 0)), track("b", (1100, 0), (6200, 0))],
                    [plat("p1", "1", 2940, 1.6, 3060, 5)])
        self.assertIsNone(r.side("BBB", "1", "AAA")["side"])
        self.assertEqual(r.side("BBB", "1", "CCC")["side"], "right")

    def test_parts_of_a_platform(self):
        one = railway([MAIN], [plat("p1", "1", 2940, 1.6, 3060, 5)])
        self.assertEqual(one.ask("BBB", "1b", "AAA")["side"], "left")
        self.assertIsNone(one.ask("BBB", "2", "AAA")["side"])
        same = railway([MAIN], [plat("a", "1A", 2900, 1.6, 2995, 5), plat("b", "1B", 3005, 1.6, 3100, 5)])
        self.assertEqual(same.ask("BBB", "1", "AAA")["side"], "left")
        differ = railway([MAIN], [plat("a", "1A", 2900, 1.6, 2995, 5), plat("b", "1B", 3005, -5, 3100, -1.6)])
        self.assertIsNone(differ.ask("BBB", "1", "AAA")["side"])
        self.assertEqual(differ.ask("BBB", "1B", "AAA")["side"], "right")

    def test_numbers(self):
        self.assertEqual(refs({"ref": "2;3"}), ["2", "3"])
        self.assertEqual(refs({"ref": "Platform 4a"}), ["4A"])
        self.assertEqual(refs({"ref": "1-3"}), ["1", "2", "3"])
        self.assertEqual(refs({"ref": "WAT-X9"}), [])


class File(unittest.TestCase):
    def test_write_check_ask_and_export(self):
        import tempfile
        from pathlib import Path
        from stationwalk.doors.build import export, write
        from stationwalk.doors.db import Sides, check
        rail = railway([MAIN, OTHER], [plat("p1", "1", 2940, 1.6, 3060, 5), plat("a", "2A", 2900, -8, 2995, -5),
                                       plat("b", "2B", 3005, -8, 3100, -5)])
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "doors.sqlite"
            write(rail, f, {"osmDate": "x", "extractSha256": "x"})
            self.assertEqual(check(f), [])
            ask = Sides(f).side
            self.assertEqual(ask("bbb", "1", "aaa"), {"side": "left", "checked": True})
            self.assertEqual(ask("BBB", "1C", "AAA")["side"], "left")       # no 1C on the map
            self.assertEqual(ask("BBB", "2", "CCC")["side"], "left")        # both parts agree
            self.assertIsNone(ask("BBB", "2", "AAA")["side"])               # the wrong track that way
            self.assertIsNone(ask("BBB", "7", "AAA")["side"])
            self.assertIsNone(ask("CCC", "1", "AAA")["side"])               # not next to each other
            export(f, Path(d) / "x.zip", None)


if __name__ == "__main__":
    unittest.main()
