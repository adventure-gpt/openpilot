import io
import json
import math
import os
import tempfile
import unittest
from pathlib import Path

import numpy as np

from openpilot.whiskers import road_memory as rm

HOME = (30.0, -40.0)  # in the middle of the Atlantic: nobody lives there
MPH = 1 / 2.23694

# (length in m, radius in m or 0, positive to the right)
STREET = [(400, 0), (150, 120), (600, 0), (120, -80), (900, 0)]


class Way:
  """A made-up road, every meter of it."""

  def __init__(self, parts, start=HOME, course=20.0):
    bend = np.concatenate([np.full(int(n), 1 / r if r else 0.0) for n, r in parts])
    self.bend = np.convolve(np.pad(bend, 15, mode="edge"), np.ones(31) / 31, mode="valid")  # as roads do, it eases into a curve
    self.course = math.radians(course) + np.cumsum(self.bend)
    north, east = np.cumsum(np.cos(self.course)), np.cumsum(np.sin(self.course))
    self.lat = start[0] + north / rm.M_LAT
    self.lon = start[1] + east / (rm.M_LON * math.cos(math.radians(start[0])))

  def place(self, s, right=0.0):
    i = min(int(s), len(self.lat) - 1)
    return (float(self.lat[i] - right * math.sin(self.course[i]) / rm.M_LAT),
            float(self.lon[i] + right * math.cos(self.course[i]) / (rm.M_LON * math.cos(math.radians(self.lat[i])))))

  def __len__(self):
    return len(self.lat)

  def back(self):
    other = object.__new__(Way)
    other.bend, other.course = -self.bend[::-1], self.course[::-1] + math.pi
    other.lat, other.lon = self.lat[::-1], self.lon[::-1]
    return other


def drive(way: Way, day=20000, speed=15.0, stops=(), seed=0, begin=0.0, end=None, noise=1.5, queue=0.0, curve_speed=None, **columns):
  """Ten samples a second of one drive. stops: (m, s) or (m, s, "queued"). columns: a value, or a function of the m driven."""
  rng = np.random.default_rng(seed)
  end = len(way) - 5 if end is None else end
  s, v, rows = begin, speed, []
  waits = [[*stop, None][:3] for stop in sorted(stops)]
  while s < end:
    want = speed
    if curve_speed:
      ahead = np.abs(way.bend[int(s) : int(s) + 80])
      if len(ahead) and ahead.max() > 1 / 300:
        want = min(want, curve_speed)
    lead = 0.0
    if waits:
      gap = waits[0][0] - s
      if gap < 0.4 or (v < 0.3 and gap < 2):
        rows += [(s, 0.0, 6.0 if waits[0][2] else 0.0)] * int(waits[0][1] / rm.DT)
        waits.pop(0)
        s += 0.5
      else:
        want, lead = min(want, math.sqrt(2 * 1.5 * max(gap, 0.05))), 6.0 if waits[0][2] and gap < 60 else 0.0
    v += float(np.clip(want - v, -3.0 * rm.DT, 1.5 * rm.DT))
    v = max(v, 0.2)
    rows.append((s, v, lead))
    s += v * rm.DT
  s, v, lead = (np.array(x) for x in zip(*rows, strict=True))
  n = len(s)
  index = np.minimum(s.astype(int), len(way) - 1)
  arrays = {"v": v, "a": np.gradient(v, rm.DT), "curvature": way.bend[index], "lead": (lead > 0).astype(float), "lead_d": np.where(lead > 0, lead, np.nan)}
  bias = rng.normal(0, noise, 2)
  lat, lon, clock = np.full(n, np.nan), np.full(n, np.nan), np.full(n, np.nan)
  for i in range(0, n, 10):  # one position a second, that is GPS_LAG old
    then = index[max(i - round(rm.GPS_LAG / rm.DT), 0)]
    north, east = bias + rng.normal(0, 0.4, 2)
    lat[i : i + 10] = way.lat[then] + north / rm.M_LAT
    lon[i : i + 10] = way.lon[then] + east / (rm.M_LON * math.cos(math.radians(way.lat[then])))
    clock[i : i + 10] = day * 86400 + 40000 + i * rm.DT
  arrays |= {"gps_lat": lat, "gps_lon": lon, "gps_time": clock}
  base = {"line_l": -1.8, "line_r": 1.8, "line_l_p": 0.9, "line_r_p": 0.9, "long_on": 1.0, "lat_on": 1.0, "set_speed": speed, "shake": 0.6}
  for name, value in (base | columns).items():
    arrays[name] = np.array([value(x) for x in s], dtype=float) if callable(value) else np.full(n, float(value))
  return arrays


def learned(*drives) -> rm.Memory:
  memory = rm.Memory()
  for i, arrays in enumerate(drives):
    memory.add(rm.passes_of(arrays, f"drive{i}"))
  return memory


def follow(memory: rm.Memory, arrays: dict, horizon=800.0, route=None):
  """What the follower says at each new position: (m driven, Ahead or None)."""
  follower = rm.Follower(memory)
  driven, said = np.cumsum(arrays["v"]) * rm.DT, []
  for i in range(10, len(driven), 10):
    course = math.atan2((arrays["gps_lon"][i] - arrays["gps_lon"][i - 10]) * math.cos(math.radians(HOME[0])), arrays["gps_lat"][i] - arrays["gps_lat"][i - 10])
    if arrays["v"][i] > 2:
      follower.move(float(driven[i] - driven[i - 10]))
      follower.fix(arrays["gps_lat"][i], arrays["gps_lon"][i], math.degrees(course) % 360, arrays["v"][i])
    said.append((float(driven[i]), follower.look(horizon, route)))
  return said


class TestPasses(unittest.TestCase):
  def test_a_drive_as_it_was(self):
    way = Way(STREET)
    p, = rm.passes_of(drive(way, stops=[(1000, 5)], shake=lambda s: 8.0 if 700 < s < 704 else 0.6), "a")
    self.assertAlmostEqual(len(p) * rm.STEP, len(way), delta=60)
    self.assertEqual(p.day, 20000)
    self.assertEqual(len(p.stops), 1)
    self.assertAlmostEqual(p.stops[0, 0], 1000, delta=15)
    self.assertAlmostEqual(p.stops[0, 2], 5, delta=1)
    self.assertAlmostEqual(np.nanmedian(p.get("wish")), 15, delta=0.2)
    self.assertEqual(int((p.get("shake") > 4).sum()), 1)
    self.assertAlmostEqual(np.nanmax(p.get("bend")), 1 / 120, delta=3e-4)
    self.assertAlmostEqual(np.nanmin(p.get("bend")), -1 / 80, delta=5e-4)
    where = [way.place(i * rm.STEP) for i in range(20, len(p) - 20)]
    off = [rm.apart(a, b) for a, b in zip(p.points[20:-20], where, strict=True)]
    self.assertLess(np.percentile(off, 90), 6)

  def test_what_is_not_there_stays_unknown(self):
    arrays = drive(Way(STREET))
    few = {name: arrays[name] for name in ("v", "gps_lat", "gps_lon")}
    p, = rm.passes_of(few, "a")
    self.assertTrue(np.isnan(p.get("bend")).all() and np.isnan(p.get("shake")).all() and np.isnan(p.get("wish")).all())
    self.assertEqual((int(p.flags.max()), p.day), (0, 0))
    self.assertEqual(rm.passes_of({}, "a"), [])
    self.assertEqual(rm.passes_of({"v": np.zeros(0)}, "a"), [])
    self.assertEqual(rm.passes_of({"v": np.full(6000, 15.0)}, "a"), [])  # no GPS at all
    self.assertEqual(rm.passes_of({"v": np.full(50, np.nan)}, "a"), [])

  def test_a_wrong_position_and_a_hole(self):
    way = Way([(6000, 0)])
    arrays = drive(way)
    arrays["gps_lat"][1000:1010] += 0.01  # a kilometer away for a second
    p, = rm.passes_of(arrays, "a")
    self.assertLess(max(rm.apart(x, way.place(i * rm.STEP)) for i, x in enumerate(p.points[:500])), 12)
    arrays["gps_lat"][2000:2300] = np.nan  # 450 m
    self.assertEqual(len(rm.passes_of(arrays, "a")), 2)

  def test_around_the_block_twice_is_two_passes(self):
    block = [(300, 0), (47, 30), (300, 0), (47, 30), (300, 0), (47, 30), (300, 0), (47, 30)]
    passes = rm.passes_of(drive(Way(block * 2), speed=8.0), "a")
    self.assertEqual(len(passes), 2)
    memory = learned(drive(Way(block * 2), speed=8.0))
    self.assertLess(sum(len(r) for r in memory.roads) * rm.STEP, 1700)

  def test_values_survive_packing(self):
    examples = {"v": [0, 13.4, 60, np.nan], "bend": [0.01, -0.3, 0.0, np.nan], "left": [1.8, 0.0, 5.0, np.nan], "shake": [0.6, 12.0, 45.0, np.nan]}
    for name, values in examples.items():
      back = rm.unpack(name, rm.pack(name, np.array(values)))
      np.testing.assert_allclose(back, values, atol=rm.COLUMNS[name][1] / 2 + 1e-9)
    self.assertLessEqual(float(rm.unpack("v", rm.pack("v", np.array([500.0])))[0]), 63.5)  # as much as fits, never "not known"


class TestRoads(unittest.TestCase):
  def test_the_same_way_again_is_the_same_road(self):
    way = Way(STREET)
    memory = learned(*(drive(way, seed=i, day=20000 + i) for i in range(6)))
    self.assertEqual(len(memory.roads), 1)
    self.assertTrue((memory.evidence(0).here.sum(axis=0)[5:-8] == 6).all())
    # the line is the middle of all drives
    off = [min(rm.apart(x, way.place(s)) for s in range(max(i * 10 - 30, 0), i * 10 + 30)) for i, x in enumerate(memory.roads[0].points[:200])]
    self.assertLess(np.median(off), 2.0)

  def test_the_other_direction_a_parallel_road_and_a_bridge_are_other_roads(self):
    way = Way([(2000, 0)])
    self.assertEqual(len(learned(drive(way), drive(way.back(), day=20001)).roads), 2)
    beside = Way([(2000, 0)], start=way.place(0, right=40))
    self.assertEqual(len(learned(drive(way), drive(beside, day=20001)).roads), 2)
    across = Way([(2000, 0)], start=way.place(1000, right=-1000), course=110)
    self.assertEqual(len(learned(drive(way), drive(across, day=20001)).roads), 2)

  def test_a_part_of_a_known_road(self):
    way = Way(STREET)
    memory = learned(drive(way), drive(way, day=20001, begin=700, end=1600, seed=3))
    self.assertEqual(len(memory.roads), 1)
    count = memory.evidence(0).here.sum(axis=0)
    self.assertAlmostEqual(int((count == 2).sum()) * rm.STEP, 900, delta=40)

  def test_an_exit_is_a_road_of_its_own_from_where_it_begins(self):
    straight, exit_ = Way([(2500, 0)]), Way([(1000, 0), (400, 300), (900, 0)])
    memory = learned(drive(straight), drive(exit_, day=20001, seed=1))
    self.assertEqual(len(memory.roads), 2)
    (leaves, ways), = memory.exits[0].items()
    self.assertAlmostEqual(leaves * rm.STEP, 1050, delta=90)
    self.assertEqual({r for r, _ in ways}, {1})

  def test_a_drive_is_learned_once_and_can_be_left_out(self):
    way = Way(STREET)
    memory = learned(drive(way), drive(way, day=20001, seed=1, stops=[(800, 4)]))
    self.assertEqual(memory.add(rm.passes_of(drive(way), "drive1")), 0)
    self.assertEqual(len(memory.evidence(0).stops), 1)
    self.assertEqual(memory.without({"drive1"}).evidence(0).stops, [])
    self.assertEqual(memory.without({"drive0", "drive1"}).roads, [])
    forgetful = memory.without({"drive1"}, forget=True)
    self.assertEqual(forgetful.add(rm.passes_of(drive(way, day=20001, seed=1), "drive1")), 0)

  def test_two_memories_become_one(self):
    way = Way(STREET)
    pc = learned(drive(way), drive(way, day=20001, seed=1))
    pc.forgotten = {"private"}
    car = rm.Memory()
    for name in ("drive1", "drive2", "private"):
      car.add(rm.passes_of(drive(way, day=20002, seed=3), name))
    self.assertEqual(pc.joined(car).drives(), {"drive0", "drive1", "drive2"})
    self.assertEqual(len(pc.roads), 1)
    both = car.joined(learned())
    self.assertEqual(both.drives(), {"drive1", "drive2", "private"})
    told = learned()
    told.forgotten = {"private"}
    self.assertEqual(car.joined(told).drives(), {"drive1", "drive2"})  # what the PC says is private leaves the car too

  def test_only_the_newest_passes_are_kept(self):
    way = Way([(1500, 0)])
    memory = learned(*(drive(way, seed=i, day=20000 + i) for i in range(rm.KEEP + 6)))
    self.assertLessEqual(len(memory.passes), rm.KEEP + 2)
    self.assertNotIn("drive0", memory.drives())
    self.assertIn(f"drive{rm.KEEP + 5}", memory.drives())


class TestEvidence(unittest.TestCase):
  def test_a_stop_sign(self):
    way = Way(STREET)
    memory = learned(*(drive(way, seed=i, day=20000 + i, stops=[(1000, 3 + i)]) for i in range(5)))
    stop, = memory.evidence(0).stops
    self.assertAlmostEqual(stop.at, 1000, delta=15)
    self.assertEqual((stop.seen, stop.full, stop.went), (rm.Seen(5, 5, 5), 5, 0))
    self.assertTrue(stop.always and stop.sure)
    self.assertEqual(stop.map, "")  # nobody asked a map

  def test_a_light_is_not_a_place_to_stop_at(self):
    way = Way(STREET)
    memory = learned(*(drive(way, seed=i, day=20000 + i, stops=[(1000, 20)] if i % 2 else []) for i in range(6)))
    stop, = memory.evidence(0).stops
    self.assertEqual((stop.seen.times, stop.seen.passes, stop.went), (3, 6, 3))
    self.assertFalse(stop.always or stop.sure or stop.seen.learned)

  def test_three_reds_in_a_row_are_not_a_stop_sign(self):
    way = Way(STREET)
    memory = learned(*(drive(way, seed=i, day=20000 + i, stops=[(1000, 20)]) for i in range(3)))
    self.assertTrue(memory.evidence(0).stops[0].always)
    self.assertFalse(memory.evidence(0).stops[0].sure)  # not enough to act on, without the map's word
    memory.roads[0].facts = {"osm": rm.Facts("map", [(1010.0, rm.KINDS.index("signal"), True)])}
    memory.add(rm.passes_of(drive(way, day=20009, seed=9, stops=[(1000, 20)]), "more"))
    self.assertEqual(memory.evidence(0).stops[0].map, "signal")
    self.assertFalse(memory.evidence(0).stops[0].always)
    memory.roads[0].facts = {"osm": rm.Facts("map", [(1010.0, rm.KINDS.index("stopSign"), True)])}
    memory.add(rm.passes_of(drive(way, day=20010, seed=10, stops=[(1000, 20)]), "and more"))
    self.assertTrue(memory.evidence(0).stops[0].sure)

  def test_the_line_is_where_the_first_car_stands(self):
    way = Way(STREET)
    memory = learned(drive(way, stops=[(1000, 3)]), drive(way, day=20001, seed=1, stops=[(960, 20, "queued")]), drive(way, day=20002, seed=2, stops=[(998, 3)]))
    stop, = memory.evidence(0).stops
    self.assertAlmostEqual(stop.at, 1000, delta=15)
    self.assertEqual(stop.seen.times, 3)

  def test_a_parking_place_is_not_a_stop(self):
    way = Way(STREET)
    arrays = drive(way, stops=[(1000, 400)])
    self.assertEqual(learned(arrays).evidence(0).stops, [])

  def test_curves(self):
    way = Way(STREET)
    def one(i):
      return drive(way, seed=i, day=20000 + i, curve_speed=10 + i / 4, long_on=float(i % 2), line_r=lambda s: 0.95 if 400 < s < 560 else 1.8)
    memory = learned(*(one(i) for i in range(4)))
    right, left = memory.evidence(0).curves
    self.assertAlmostEqual(right.radius, 120, delta=8)
    self.assertAlmostEqual(left.radius, 80, delta=8)
    self.assertAlmostEqual(right.heading, math.degrees(150 / 120), delta=8)
    self.assertAlmostEqual(right.start, 400, delta=45)
    self.assertLess(left.heading, 0)
    self.assertEqual((right.seen.times, right.by_hand, right.cut, right.steered), (4, 2, 4, 4))
    self.assertAlmostEqual(right.hand, 10.25, delta=0.5)
    self.assertAlmostEqual(right.inside, 0.02, delta=0.02)
    self.assertEqual((left.cut, left.cuts, right.cuts), (0, False, True))
    self.assertAlmostEqual(right.comfort, math.sqrt(1.5 * right.radius), delta=0.01)  # they were slower than anybody has to be
    self.assertAlmostEqual(learned(one(1)).evidence(0).curves[0].comfort, math.sqrt(2.0 * 120), delta=0.8)
    self.assertTrue(right.seen.learned)

  def test_rough_slow_and_helped(self):
    way = Way([(3000, 0)])
    def one(i):
      return drive(way, seed=i, day=20000 + i, speed=20.0, shake=lambda s: 9.0 if 500 < s < 504 else 0.7, set_speed=lambda s: 23.0 if 1500 < s < 1900 else 20.0,
                   steer_pressed=lambda s: float(2400 < s < 2440))
    spots = {s.kind: s for s in learned(*(one(i) for i in range(3))).evidence(0).spots}
    self.assertEqual(set(spots), {"rough", "slow", "help"})
    self.assertAlmostEqual(spots["rough"].start, 500, delta=20)
    self.assertAlmostEqual(spots["slow"].size, 3, delta=0.3)
    self.assertTrue(all(s.seen.learned for s in spots.values()))

  def test_how_it_was_driven_here(self):
    way = Way([(3000, 0)])
    by_hand = drive(way, day=20001, seed=1, speed=17.0, long_on=0, lat_on=0, line_l=-1.6, line_r=2.0)
    here = learned(drive(way), by_hand).evidence(0).at(1500)
    self.assertAlmostEqual(here["hand"], 17, delta=0.3)
    self.assertAlmostEqual(here["offset_hand"], -0.2, delta=0.03)
    self.assertAlmostEqual(here["offset"], 0.0, delta=0.03)
    self.assertAlmostEqual(here["width"], 3.6, delta=0.05)
    self.assertTrue(math.isnan(here["limit"]))

  def test_the_map_is_never_evidence(self):
    way = Way(STREET)
    signs = {"osm": rm.Facts("map", [(1000.0, 0, True), (1500.0, 0, False)], [(0.0, 2000.0, 13.4)])}
    memory = learned(*(drive(way, seed=i, day=20000 + i, long_on=0) for i in range(3)))
    memory.roads[0].facts = signs
    known = memory.evidence(0)
    self.assertEqual(known.stops, [])
    (at, kind, seen), = known.disputed()  # people never slowed down for it. The other one may be for the other direction, and says nothing
    self.assertEqual((at, kind, seen), (1000.0, "stopSign", rm.Seen(3, 3, 3)))
    self.assertAlmostEqual(known.at(500)["limit"], 13.4)
    memory.add(rm.passes_of(drive(way, day=20005, seed=9, long_on=0, stops=[(1000, 2)]), "stopped"))
    self.assertEqual(memory.evidence(0).disputed(), [])

  def test_rolling_through_a_sign_is_not_evidence_against_it(self):
    """As on the first drives: WhiskersPilot took a stop sign at walking pace, or didn't slow down for it at all."""
    way = Way(STREET)
    signs = {"osm": rm.Facts("map", [(1000.0, 0, True)])}
    rolled = drive(way, stops=[(1000, 0)])
    self.assertGreater(rolled["v"][300:].min(), 0.1)  # it never stood
    memory = learned(rolled, drive(way, day=20001, seed=1), drive(way, day=20002, seed=2), drive(way, day=20003, seed=3))
    memory.roads[0].facts = signs
    known = memory.evidence(0)
    self.assertEqual(known.disputed(), [])
    self.assertEqual((known.stops[0].map, known.stops[0].went, known.stops[0].went_by_hand), ("stopSign", 3, 0))
    # driven past by WhiskersPilot only: nothing is said about the sign, and people who stop make it a sure one all the same
    memory = learned(*(drive(way, seed=i, day=20000 + i) for i in range(3)))
    memory.roads[0].facts = signs
    self.assertEqual(memory.evidence(0).disputed(), [])
    memory.add(p for i in range(3) for p in rm.passes_of(drive(way, seed=9 + i, day=20010 + i, long_on=0, stops=[(1000, 2)]), f"by hand {i}"))
    stop, = memory.evidence(0).stops
    self.assertEqual((stop.seen.times, stop.seen.passes, stop.went, stop.sure), (3, 6, 3, True))
    memory.roads[0].facts = {}
    memory.changed()
    self.assertFalse(memory.evidence(0).stops[0].sure)  # without the sign it could as well be a light

  def test_nothing_is_learned_from_one_day(self):
    self.assertFalse(rm.Seen(5, 5, 1).learned)
    self.assertFalse(rm.Seen(2, 2, 2).learned)
    self.assertFalse(rm.Seen(6, 4, 4).learned)
    self.assertTrue(rm.Seen(5, 4, 2).learned)


class TestFollower(unittest.TestCase):
  def setUp(self):
    self.way = Way(STREET)
    self.memory = learned(*(drive(self.way, seed=i, day=20000 + i, stops=[(1000, 3)]) for i in range(5)))

  def test_a_known_road(self):
    said = follow(self.memory, drive(self.way, seed=9, day=20010, stops=[(1000, 3)]))
    known = [(s, x) for s, x in said if x]
    self.assertGreater(len(known) / len(said), 0.9)
    errors = [s + x.things.stops[0][0] - 1000 for s, x in known if x.things.stops and s < 940]
    self.assertGreater(len(errors), 20)
    self.assertLess(np.percentile(np.abs(errors), 90), 12)
    self.assertFalse(any(x.things.stops for s, x in known if s > 1050))
    self.assertTrue(any(x.things.curves for _, x in known))
    self.assertFalse(any(x.fork for _, x in known))
    self.assertLessEqual(max(x.until for _, x in known), 800)
    self.assertLessEqual(max(x.things.stops[0][0] for _, x in known if x.things.stops), 810)

  def test_a_road_that_was_never_driven(self):
    away = Way(STREET, start=(31.0, -41.0))
    self.assertFalse(any(x for _, x in follow(self.memory, drive(away))))
    self.assertFalse(any(x for _, x in follow(self.memory, drive(self.way.back()))))
    across = Way([(2000, 0)], start=self.way.place(300, right=-1000), course=110)
    self.assertFalse(any(x for _, x in follow(self.memory, drive(across))))

  def test_without_a_position_it_is_silent(self):
    follower = rm.Follower(self.memory)
    self.assertFalse(follower.fix(math.nan, math.nan, 0, 10))
    self.assertFalse(follower.fix(*HOME, math.nan, 10))
    self.assertFalse(follower.fix(200.0, 500.0, 20, 10))
    self.assertIsNone(follower.look())
    self.assertFalse(rm.Follower(rm.Memory()).fix(*HOME, 20, 10))

  def test_one_position_is_not_enough(self):
    follower = rm.Follower(self.memory)
    self.assertFalse(follower.fix(*self.way.place(200), 20, 10))
    self.assertTrue(follower.fix(*self.way.place(210), 20, 10))
    self.assertIsNotNone(follower.look())

  def test_nobody_knows_which_way_at_a_fork(self):
    straight = Way([(2500, 0)])
    turning = Way([(1000, 0), (400, 300), (900, 0)])
    drives = [drive(straight if i % 2 else turning, seed=i, day=20000 + i, stops=[(1900, 3)]) for i in range(6)]
    memory = learned(*drives)
    new = drive(straight, seed=20, day=20010, stops=[(1900, 3)])
    before = [(s, x) for s, x in follow(memory, new, 1500.0) if x and 500 < s < 950]
    self.assertTrue(before and all(x.fork and s + x.until < 1200 and not x.things.stops for s, x in before))
    after = [x for s, x in follow(memory, new, 1500.0) if x and 1300 < s < 1800]
    self.assertTrue(after and all(x.things.stops and not x.fork for x in after))
    # a route knows
    def off_route(place):
      return min(rm.apart(place, straight.place(s)) for s in range(0, len(straight), 5))
    routed = [(s, x) for s, x in follow(memory, new, 1500.0, off_route) if x and 500 < s < 950]
    self.assertTrue(all(x.things.stops and not x.fork for _, x in routed))
    self.assertAlmostEqual(np.median([s + x.things.stops[0][0] for s, x in routed]), 1900, delta=25)

  def test_a_new_turn_off_a_known_road(self):
    turning = Way([(700, 0), (400, 300), (900, 0)], start=self.way.place(0))
    memory = learned(*(drive(Way([(2500, 0)]), seed=i, day=20000 + i) for i in range(3)))
    said = follow(memory, drive(turning, seed=8))
    self.assertTrue(all(x for s, x in said if 100 < s < 700))
    self.assertFalse(any(x for s, x in said if s > 950))


class TestFile(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.path = Path(tmp.name) / "roads.npz"

  def test_there_and_back(self):
    way = Way(STREET)
    memory = learned(*(drive(way, seed=i, day=20000 + i, stops=[(1000, 3)]) for i in range(3)))
    memory.roads[0].facts = {"osm": rm.Facts("map", [(1000.0, 0, True)], [(0.0, 500.0, 13.4)])}
    size = memory.save(self.path)
    self.assertLess(size, 12_000)
    again = rm.Memory.load(self.path)
    self.assertEqual([p.key for p in again.passes], ["drive0", "drive1", "drive2"])
    self.assertEqual(again.roads[0].facts, memory.roads[0].facts)
    a, b = memory.evidence(0), again.evidence(0)
    self.assertEqual(len(a.curves), len(b.curves))
    self.assertAlmostEqual(a.stops[0].at, b.stops[0].at, delta=0.1)
    np.testing.assert_allclose(again.roads[0].points, memory.roads[0].points, atol=1e-6)
    self.assertEqual(again.add(rm.passes_of(drive(way, day=20005, seed=5), "new")), 1)
    self.assertEqual(len(again.roads), 1)
    self.assertEqual(os.listdir(self.path.parent), ["roads.npz"])
    rm.Memory().save(self.path)
    self.assertEqual(rm.Memory.load(self.path).roads, [])

  def test_a_broken_file_says_so(self):
    memory = learned(drive(Way(STREET)))
    memory.save(self.path)
    whole = self.path.read_bytes()
    for bad in (b"", b"hello", whole[: len(whole) // 2], whole[:200] + b"\0" * 400 + whole[600:]):
      self.path.write_bytes(bad)
      with self.assertRaises(ValueError):
        rm.Memory.load(self.path)
    with np.load(io.BytesIO(whole)) as file:
      data = {k: file[k] for k in file.files}
    about = json.loads(data["about"].tobytes())
    data["about"] = np.frombuffer(json.dumps(about | {"format": rm.FORMAT + 1}).encode(), dtype=np.uint8)
    np.savez_compressed(self.path, **data)
    with self.assertRaisesRegex(ValueError, "format"):
      rm.Memory.load(self.path)

  def test_it_holds_no_names_and_no_time_of_day(self):
    learned(drive(Way(STREET))).save(self.path)
    with np.load(self.path) as file:
      self.assertEqual({k for k in file.files if "time" in k or "name" in k or "driver" in k}, set())
      about = json.loads(file["about"].tobytes())
    self.assertEqual(set(about), {"format", "roads", "passes", "facts", "forgotten"})
    self.assertEqual(about["passes"][0][1], 20000)  # the day is all there is


if __name__ == "__main__":
  unittest.main()
