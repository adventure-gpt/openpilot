"""Stop signs and lights from the camera, joined with the map's: what the car is told to do about each (road_signs.py). A made-up road, seen through the
real camera's geometry, with the kinds of things that fooled a big detector on real drives."""
import math
import unittest

import numpy as np

from openpilot.whiskers import road_signs as rs, stop_line
from openpilot.whiskers.road_signs import Eye, MapStop, Path, Seen, Stops

RED, GREEN, OFF = (0.95, 0.02, 0.01, 0.02), (0.01, 0.01, 0.95, 0.03), (0.02, 0.02, 0.02, 0.94)


class Thing:
  """Something beside the road, at a place on the odometer"""
  def __init__(self, kind, place, side=4.0, up=2.2, height=0.75, faces=1.0, lamps=OFF, score=0.8):
    self.kind, self.place, self.side, self.up, self.height, self.faces, self.lamps, self.score = kind, place, side, up, height, faces, lamps, score

  def seen(self, eye: Eye, at: float, rng) -> Seen | None:
    ahead = self.place - at
    if ahead < 4.0:
      return None
    h = eye.focal * self.height / ahead
    if h < 9.0:
      return None
    u, v = eye.cx + eye.focal * self.side / ahead, eye.cy - eye.focal * (self.up - eye.height) / ahead
    u, v, h = u + rng.normal(0, 1.0), v + rng.normal(0, 1.0), h * (1 + rng.normal(0, 0.03)) + rng.normal(0, 0.7)
    w = h * self.faces * (0.4 if self.kind == "signal" else 1.0)
    if not (w / 2 < u < rs.PICTURE_W - w / 2 and h / 2 < v < rs.PICTURE_H):
      return None
    return Seen(self.kind, self.score, (u - w / 2, v - h / 2, u + w / 2, v + h / 2), self.lamps)


class Road:
  """Drives toward it and keeps what was decided, as signsd does: four looks a second"""
  def __init__(self, things=(), mapped=(), speed=13.0, start=0.0, blocked=math.inf, seed=0):
    self.things, self.mapped, self.speed, self.at, self.blocked = list(things), list(mapped), speed, start, blocked
    self.stops, self.rng, self.time = Stops(Eye()), np.random.default_rng(seed), 100.0
    self.told = []  # (odometer, stops)

  def drive(self, to: float, dt: float = 0.25):
    while self.at < to:
      self.at += self.speed * dt
      self.time += dt
      if round(self.time / dt) % 4 == 0:
        self.stops.map([MapStop(place - self.at, kind, sure) for place, kind, sure in self.mapped if -5 < place - self.at < 300], self.at)
      seen = [s for t in self.things if (s := t.seen(self.stops.eye, self.at, self.rng)) is not None and t.place - self.at < self.blocked]
      self.stops.look(seen, self.at, self.time, self.speed, self.blocked)
      self.told.append((self.at, self.stops.update(self.at, self.time, Path())))
    return self

  def actions(self) -> set[str]:
    return {s.action for _, stops in self.told for s in stops}

  def first(self, action: str) -> float:
    return next((at for at, stops in self.told if any(s.action == action for s in stops)), math.inf)


class TestStopSigns(unittest.TestCase):
  def test_camera_only(self):
    for speed in (9.0, 13.0, 20.0):
      for seed in range(5):
        with self.subTest(speed=speed, seed=seed):
          road = Road([Thing("stopSign", 200.0)], speed=speed, seed=seed).drive(185)
          self.assertLess(road.first("stop"), 200 - 55)
          stops = road.told[-1][1]
          self.assertEqual(len(stops), 1)
          self.assertTrue(stops[0].alone)
          self.assertAlmostEqual(stops[0].place, 200 - rs.SIGN_TO_LINE, delta=2.5)
          self.assertAlmostEqual(stops[0].real, 0.75, delta=0.12)

  def test_map_and_camera(self):
    for off in (-14.0, 0.0, 14.0):  # the map's point is rarely where the sign is
      road = Road([Thing("stopSign", 200.0)], [(200.0 + off, "stopSign", True)]).drive(185)
      stops = road.told[-1][1]
      self.assertEqual([(s.kind, s.action, s.camera, s.on_map) for s in stops], [("stopSign", "stop", True, True)])
      self.assertAlmostEqual(stops[0].place, 198.0, delta=4.0)
      self.assertEqual(len({s.id for _, stops in road.told for s in stops}), 1)  # one place, one number

  def test_map_alone(self):
    """The camera is blind behind a truck: the map's stop stays a stop"""
    road = Road([Thing("stopSign", 200.0)], [(200.0, "stopSign", True)], blocked=12.0).drive(180)
    self.assertEqual(road.told[-1][1][0].action, "stop")
    self.assertFalse(road.told[-1][1][0].camera)

  def test_map_is_wrong(self):
    """A clear view of the place and no sign: only slow down, but not before the camera had a fair chance"""
    road = Road([], [(200.0, "stopSign", True)]).drive(188)
    self.assertEqual(road.told[-1][1][0].action, "slow")
    self.assertGreater(road.first("slow"), 200 - rs.CLEAR[1])

  def test_expected_only_with_the_camera(self):
    self.assertEqual(Road([], [(200.0, "stopSign", False)]).drive(195).actions(), {"nothing"})
    self.assertIn("stop", Road([Thing("stopSign", 200.0)], [(200.0, "stopSign", False)]).drive(195).actions())

  def test_not_for_us(self):
    """All of these were taken for stop signs by a big detector on real drives"""
    for name, thing in {
      "small one on a stop-ahead sign": Thing("stopSign", 200.0, height=0.28, up=2.3),
      "at a side street, turned away": Thing("stopSign", 200.0, faces=0.45),
      "left of the road": Thing("stopSign", 200.0, side=-7.0),
      "far to the right, another road's": Thing("stopSign", 200.0, side=22.0),
      "a billboard": Thing("stopSign", 200.0, height=2.0, up=6.0),
      "a glimpse": Thing("stopSign", 200.0, score=0.3),
    }.items():
      for seed in range(4):
        with self.subTest(name, seed=seed):
          self.assertNotIn("stop", Road([thing], seed=seed).drive(196).actions())

  def test_moving(self):
    """A stop sign on the back of a school bus that drives ahead at our speed never comes closer"""
    stops, eye, rng = Stops(Eye()), Eye(), np.random.default_rng(1)
    for i in range(80):
      at = 13.0 * 0.25 * i
      seen = Thing("stopSign", at + 40.0, side=-1.0).seen(eye, at, rng)
      stops.look([seen], at, 0.25 * i, 13.0)
      self.assertTrue(all(s.action == "nothing" for s in stops.update(at, 0.25 * i)), i)

  def test_sign_on_the_left_with_one_on_the_right(self):
    road = Road([Thing("stopSign", 200.0, side=4.5), Thing("stopSign", 201.0, side=-8.0)]).drive(180)
    self.assertIn("stop", road.actions())

  def test_sign_on_a_median(self):
    for mapped in ([], [(200.0, "stopSign", True)]):
      road = Road([Thing("stopSign", 200.0, side=-3.8)], mapped).drive(185)
      self.assertEqual([(s.action, s.camera) for s in road.told[-1][1]], [("stop", True)])
      self.assertLess(road.first("stop"), 200 - 55)

  def test_curve(self):
    """The sign is beside the road, which bends to the right"""
    stops, eye, rng = Stops(Eye()), Eye(), np.random.default_rng(2)
    x = np.linspace(0, 150, 40)
    for i in range(30):
      at = 10.0 * 0.25 * i
      seen = Thing("stopSign", 120.0, side=(120 - at) ** 2 / 500 + 4.0).seen(eye, at, rng)
      stops.look([seen] if seen else [], at, 0.25 * i, 10.0)
      told = stops.update(at, 0.25 * i, Path(x, x ** 2 / 500))
    self.assertEqual(told[0].action, "stop", told[0].why)


class TestLights(unittest.TestCase):
  @staticmethod
  def light(lamps, side=0.5, place=220.0):
    return Thing("signal", place, side=side, up=5.5, height=1.05, lamps=lamps)

  def test_colors(self):
    for lamps, lamp, action in ((RED, "red", "stop"), (GREEN, "green", "nothing"), (OFF, "other", "nothing")):
      for mapped in ([], [(200.0, "signal", True)]):
        with self.subTest(lamp, mapped=bool(mapped)):
          road = Road([self.light(lamps), self.light(lamps, side=4.0)], mapped).drive(175)
          stops = road.told[-1][1]
          self.assertEqual([(s.kind, s.lamp, s.action, s.on_map) for s in stops], [("signal", lamp, action, bool(mapped))])

  def test_turns_green(self):
    lights = [self.light(RED), self.light(RED, side=4.0)]
    road = Road(lights).drive(150)
    self.assertEqual(road.told[-1][1][0].action, "stop")
    for light in lights:
      light.lamps = GREEN
    road.drive(155)
    self.assertEqual(road.told[-1][1][0].action, "nothing")

  def test_red_and_green(self):
    """Red for turning left, green for going on: nobody here can tell which one is ours"""
    self.assertEqual(Road([self.light(GREEN), self.light(RED, side=-3.0)]).drive(175).actions(), {"nothing"})

  def test_brake_lights(self):
    self.assertNotIn("stop", Road([Thing("signal", 220.0, side=0.8, up=0.9, height=0.5, lamps=RED)]).drive(200).actions())

  def test_map_alone(self):
    road = Road([], [(200.0, "signal", True)]).drive(195)
    self.assertEqual(road.actions(), {"nothing"})


class TestStopLine(unittest.TestCase):
  """A made-up picture of a road, gray and a little noisy, with paint on it"""
  FIRST = 604

  @classmethod
  def picture(cls, eye: Eye, paint, seed=0) -> np.ndarray:
    """paint(ahead, side): what is painted there, from 0 to 1"""
    v, u = np.mgrid[cls.FIRST:1208, 0:1928].astype(np.float32)
    down = np.maximum((v - eye.cy) / eye.focal, 1e-4)
    ahead = eye.height / down
    shade = 90 + 80 * paint(ahead, (u - eye.cx) / eye.focal * ahead)
    return np.clip(shade + np.random.default_rng(seed).normal(0, 4, u.shape), 0, 255).astype(np.uint8)

  @staticmethod
  def line_at(place, width=0.45, left=-1.8, right=1.8):
    return lambda x, y: (x > place) & (x < place + width) & (y > left) & (y < right)

  def find(self, paint, **kwargs):
    eye = Eye(cx=964)
    return stop_line.find(stop_line.from_above(self.picture(eye, paint, **kwargs), self.FIRST, eye, np.zeros_like))

  def test_line(self):
    for place in (9.0, 11.0, 13.5):
      for width in (0.3, 0.6):
        with self.subTest(place=place, width=width):
          self.assertAlmostEqual(self.find(self.line_at(place, width)), place, delta=0.35)

  def test_other_paint(self):
    for name, paint in {
      "nothing": lambda x, y: 0 * x,
      "lane lines": lambda x, y: (abs(abs(y) - 1.75) < 0.07),
      "an arrow in the lane": lambda x, y: (x > 9) & (x < 12) & (abs(y) < 0.1 + 0.15 * (12 - x)),
      "bars of a crosswalk": lambda x, y: (x > 10) & (x < 13) & (np.mod(y, 1.2) < 0.6),
      "the edge of a new surface": lambda x, y: 0.5 * (x > 11),
      "a line of the lane beside": self.line_at(11.0, left=1.8, right=5.0),
      "half a line": self.line_at(11.0, left=0.0),
    }.items():
      with self.subTest(name):
        self.assertIsNone(self.find(paint))

  def test_only_nearer(self):
    """The line moves a stop nearer, never farther, and makes none"""
    for paint, place in ((None, 198.0), (194.0, 194.0 - rs.BUMPER), (204.0, 198.0), (170.0, 198.0)):
      with self.subTest(paint=paint):
        road = Road([Thing("stopSign", 200.0)], [(198.0, "stopSign", True)]).drive(180)
        road.stops.paint = paint
        stop, = road.stops.update(road.at, road.time, Path())
        self.assertAlmostEqual(stop.place, place, delta=2.5 if place == 198.0 else 0.01)
    empty = Stops()
    empty.paint = 30.0
    self.assertEqual(empty.update(10.0, 1.0), [])
    road = Road([], [(200.0, "signal", True)]).drive(180)
    road.stops.paint = 195.0
    self.assertEqual({s.action for s in road.stops.update(road.at, road.time, Path())}, {"nothing"})

  def test_two_looks(self):
    line = stop_line.StopLine()
    line.look(12.0, 100.0)
    self.assertIsNone(line.place)
    line.look(None, 101.0)
    line.look(9.4, 102.0)
    self.assertAlmostEqual(line.place, 111.7, delta=0.01)
    line.look(None, 113.0)
    self.assertIsNone(line.place)


class TestParts(unittest.TestCase):
  def test_read(self):
    out = np.zeros((10, rs.INPUT_H // 4, rs.INPUT_W // 4), np.float32)
    out[0, 50, 100], out[6:, 50, 100] = 0.9, (20, 22, 21, 19)
    out[1, 20, 30], out[2:6, 20, 30], out[6:, 20, 30] = 0.6, (0.9, 0, 0.1, 0), (5, 12, 5, 12)
    out[0, 51, 100], out[6:, 51, 100] = 0.5, (20, 30, 21, 11)  # the same sign again
    out[0, 3, 3] = np.nan
    first, second = rs.read(out)
    self.assertEqual((first.kind, first.box), ("stopSign", (804 - 20, 404 - 22, 804 + 21, 404 + 19)))
    self.assertEqual((second.kind, second.lamps[0] > 0.8), ("signal", True))

  def test_eye(self):
    """A calibration turned to one side is undone"""
    eye = Eye()
    seen = Seen("stopSign", 0.9, (950, 594, 970, 614))
    self.assertAlmostEqual(eye.beside(seen, 100.0)[0], 0.0, delta=0.1)
    eye.aim([0.0, 0.02, 0.03])
    side, up = eye.beside(seen, 100.0)
    self.assertAlmostEqual(abs(side), 3.0, delta=0.1)
    self.assertAlmostEqual(abs(up - eye.height), 2.0, delta=0.1)
    eye.aim([math.nan, 0, 0])  # ignored
    self.assertAlmostEqual(eye.beside(seen, 100.0)[0], side)

  def test_nothing(self):
    stops = Stops()
    stops.look([], 0.0, 0.0, 0.0)
    self.assertEqual(stops.update(0.0, 0.0), [])
    stops.map([MapStop(math.nan, "stopSign", True), MapStop(50.0, "yield", True)], 0.0)
    self.assertEqual(stops.update(0.0, 0.0), [])


if __name__ == "__main__":
  unittest.main()
