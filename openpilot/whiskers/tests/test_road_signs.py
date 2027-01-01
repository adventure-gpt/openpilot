"""Stop signs and lights from the camera, joined with the map's: what the car is told to do about each (road_signs.py). A made-up road, seen through the
real camera's geometry, with the kinds of things that fooled a big detector on real drives."""
import itertools
import math
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.whiskers import notices, road_signs as rs, sign_camera_off, signsd, stop_line
from openpilot.whiskers.road_signs import Eye, MapStop, Path, Pose, Seen, Stop, Stops
from openpilot.whiskers.sign_camera_off import NO_ROOM, SWITCHED_OFF, SignCameraOff

RED, GREEN, OFF = (0.95, 0.02, 0.01, 0.02), (0.01, 0.01, 0.95, 0.03), (0.02, 0.02, 0.02, 0.94)
YELLOW = (0.02, 0.94, 0.02, 0.02)


class Thing:
  """Something beside the road, at a place on the odometer"""
  share = 1.0  # of the way to that place, where it is in truth

  def __init__(self, kind, place, side=4.0, up=2.2, height=0.75, faces=1.0, lamps=OFF, score=0.8, bar=0.0):
    self.kind, self.place, self.side, self.up, self.height, self.faces, self.lamps, self.score = kind, place, side, up, height, faces, lamps, score
    self.bar = bar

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
    return Seen(self.kind, self.score, (u - w / 2, v - h / 2, u + w / 2, v + h / 2), self.lamps, self.bar if h >= rs.BAR_HEIGHT else None)


class TailLight(Thing):
  """On a truck that is `share` of the way to a place on the road ahead, and brakes: it grows like a traffic light that hangs there, 1.05 m high"""
  def __init__(self, place, share, side, up):
    super().__init__("signal", place, side=side, up=up, height=1.05 * share, lamps=RED)
    self.share = share

  def seen(self, eye: Eye, at: float, rng) -> Seen | None:
    gap = Thing(self.kind, at + self.share * (self.place - at), self.side, self.up, self.height, lamps=self.lamps)
    return gap.seen(eye, at, rng)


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
      seen = [s for t in self.things if (s := t.seen(self.stops.eye, self.at, self.rng)) is not None and t.share * (t.place - self.at) < self.blocked]
      self.stops.look(seen, self.at, self.time, self.speed, self.blocked)
      self.told.append((self.at, self.stops.update(self.at, self.time)))
    return self

  def actions(self) -> set[str]:
    return {s.action for _, stops in self.told for s in stops}

  def first(self, action: str) -> float:
    return next((at for at, stops in self.told if any(s.action == action for s in stops)), math.inf)


class TestBars(unittest.TestCase):
  """What is written on the sign, drawn in the camera's picture and blurred as by a bumpy road"""
  @staticmethod
  def picture(what: str, size: float, blur: int, tilt: float = 0.0) -> tuple[np.ndarray, tuple[float, float, float, float]]:
    fine, n = 8, 60
    y, x = np.mgrid[0:n * fine, 0:n * fine] / fine - n / 2
    x, y = (x * math.cos(tilt) + y * math.sin(tilt)) / size, (y * math.cos(tilt) - x * math.sin(tilt)) / size  # -0.5 to 0.5 is the sign
    out = np.full(x.shape, 90.0)
    if what == "stop":
      sign = (np.abs(x) < 0.5) & (np.abs(y) < 0.5) & (np.abs(x) + np.abs(y) < 0.7)
      inside = (np.abs(x) < 0.47) & (np.abs(y) < 0.47) & (np.abs(x) + np.abs(y) < 0.66)
      out[sign], out[inside] = 190.0, 70.0
      row, column = (y + 0.17) / 0.34, (x + 0.40) / 0.205  # four letters, a third as high as the sign
      letter, within = np.floor(column), (column - np.floor(column)) / 0.8
      up, line = (row >= 0) & (row < 1) & (within < 1) & (letter >= 0) & (letter < 4), 0.2
      top, mid, low = row < line, np.abs(row - 0.5) < line / 2, row > 1 - line
      left, right = within < 0.28, within > 0.72
      strokes = [top | mid | low | (left & (row < 0.5)) | (right & (row > 0.5)), top | (np.abs(within - 0.5) < 0.14), top | low | left | right,
                 top | mid | left | (right & (row < 0.5))]
      for i, stroke in enumerate(strokes):
        out[up & (letter == i) & stroke] = 190.0
    else:
      out[(np.abs(x) < 0.5) & (np.abs(y) < 0.5)] = 190.0
      out[np.hypot(x, y) < 0.47] = 70.0
      out[(np.abs(x) < 0.38) & (np.abs(y) < 0.08)] = 190.0
      for at in (-0.27, 0.25):  # DO NOT above, ENTER below
        out[(np.abs(x) < 0.24) & (np.abs(y - at) < 0.06) & (np.floor(x / 0.035) % 2 == 0)] = 190.0
    small = out.reshape(n, fine, n, fine).mean((1, 3))
    small = np.stack([np.convolve(line, np.ones(blur) / blur, "same") for line in small])
    whole = np.full((200, 300), 90, np.uint8)
    whole[80:140, 120:180] = small + np.random.default_rng(3).normal(0, 2, small.shape)
    return whole, (150 - size / 2, 110 - size / 2, 150 + size / 2, 110 + size / 2)

  def test_stop_and_do_not_enter(self):
    for size, blur, tilt in itertools.product((19, 24, 33, 50), (1, 3, 5), (0.0, 0.04)):
      with self.subTest(size=size, blur=blur, tilt=tilt):
        self.assertLess(rs.white_bar(*self.picture("stop", size, blur, tilt)), 0.35)
        self.assertGreater(rs.white_bar(*self.picture("enter", size, blur, tilt)), rs.BAR)

  def test_at_the_edge_and_flat(self):
    whole = np.full((100, 100), 80, np.uint8)
    for box in ((-5, -5, 20, 20), (85, 85, 120, 130), (50, 50, 50.2, 50.2)):
      self.assertEqual(rs.white_bar(whole, box), 0.0)

  def test_only_what_can_be_read(self):
    whole, box = self.picture("enter", 40, 1)
    matrix = np.array([[0.5, 0, 4], [0, 0.5, 0], [0, 0, 1]])  # a camera with half as many pixels
    there = tuple((v - (4, 0)[i % 2]) * 2 for i, v in enumerate(box))
    far = (100.0, 100.0, 110.0, 110.0)
    seen = rs.look_for_bars([Seen("stopSign", 0.9, there), Seen("signal", 0.9, there), Seen("stopSign", 0.9, far)], whole, matrix)
    self.assertGreater(seen[0].bar, rs.BAR)
    self.assertEqual([s.bar for s in seen[1:]], [None, None])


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

  def test_do_not_enter(self):
    """The network gives it as much as a stop sign, 0.92 on a recorded drive. Beside the car's own road, at the ramps of a highway"""
    for speed in (6.0, 13.0, 20.0):
      for seed in range(5):
        with self.subTest(speed=speed, seed=seed):
          sign = Thing("stopSign", 200.0, score=0.92, bar=0.78)
          road = Road([sign], speed=speed, seed=seed).drive(196)
          self.assertEqual(road.actions(), {"nothing"})
          self.assertEqual({s.why for s in road.told[-1][1]}, {"do not enter"})
          road = Road([sign], mapped=[(215.0, "stopSign", True)], speed=speed, seed=seed).drive(170)
          self.assertEqual({s.why for s in road.told[-1][1] if s.on_map}, {"map"}, "it says nothing about the map's stop sign behind it")

  def test_a_shop_sign(self):
    """Red, with a white border and a white word of four letters, scored up to 0.83 on a recorded drive. But it is an oval of 1.4 by 1.15 m"""
    for speed, seed in itertools.product((9.0, 13.0, 20.0), range(5)):
      with self.subTest(speed=speed, seed=seed):
        road = Road([Thing("stopSign", 200.0, height=1.15, faces=1.24)], speed=speed, seed=seed).drive(190)
        self.assertNotIn("stop", {s.action for at, stops in road.told if at > 130 for s in stops})
        drawn_out = Road([Thing("stopSign", 200.0, faces=1.24)], speed=speed, seed=seed).drive(185)
        self.assertEqual({s.action for s in drawn_out.told[-1][1]}, {"stop"}, "a real one, blurred by a bend")

  def test_one_bad_look_at_a_stop_sign(self):
    sign = Thing("stopSign", 200.0)
    road = Road([sign]).drive(120)
    sign.bar = 0.9
    road.drive(121)
    sign.bar = 0.0
    self.assertLess(road.first("stop"), 200 - 55)
    self.assertEqual({s.action for _, stops in road.drive(190).told[-15:] for s in stops}, {"stop"})

  def test_map_and_camera(self):
    for off in (-14.0, 0.0, 14.0):  # the map's point is rarely where the sign is
      road = Road([Thing("stopSign", 200.0)], [(200.0 + off, "stopSign", True)]).drive(185)
      stops = road.told[-1][1]
      self.assertEqual([(s.kind, s.action, s.camera, s.on_map) for s in stops], [("stopSign", "stop", True, True)])
      self.assertAlmostEqual(stops[0].place, 198.0, delta=4.0)
      self.assertEqual(len({s.id for _, stops in road.told for s in stops}), 1)  # one place, one number

  def test_map_behind_the_sign(self):
    """The map's point is farther on than the sign: once the car is past the sign, there is nothing more to stop for"""
    for off in (12.0, 20.0):
      road = Road([Thing("stopSign", 200.0)], [(200.0 + off, "stopSign", True)], speed=5.0).drive(225)
      self.assertIn("stop", {s.action for at, stops in road.told if at < 197.0 for s in stops})
      behind = [s for at, stops in road.told if at > 201.0 for s in stops if s.place > 201.0]
      self.assertEqual({s.action for s in behind}, {"nothing"}, {s.why for s in behind})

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
      "the side street's at a fork, 0000000e at 6:04": Thing("stopSign", 200.0, side=7.2),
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

  def test_place_from_both(self):
    """The map's point 30 m past the sign counts less the nearer the sign is, and doesn't lose it"""
    road = Road([Thing("stopSign", 200.0)], [(230.0, "stopSign", True)]).drive(195)
    ahead = {at: s.place - 198.0 for at, stops in road.told for s in stops if s.action == "stop" and s.camera and s.on_map}
    self.assertLess(max(abs(off) for at, off in ahead.items() if at > 170), 5.0)
    self.assertEqual(len({s.id for at, stops in road.told if at > 150 for s in stops}), 1)

  def test_sign_on_a_yellow_one(self):
    """What the network gave the sign on a "stop ahead" sign from afar was never this much"""
    self.assertNotIn("stop", Road([Thing("stopSign", 200.0, score=0.67)]).drive(196).actions())

  def test_large_sign(self):
    """48 inches, as on wide roads"""
    road = Road([Thing("stopSign", 200.0, height=1.22)]).drive(180)
    self.assertEqual(road.told[-1][1][0].action, "stop", road.told[-1][1][0].why)

  def test_believed_until_its_size_speaks_against_it(self):
    """No stop, no stop, stop, no stop around one limit"""
    road = Road([Thing("stopSign", 200.0)]).drive(170)
    self.assertEqual(road.told[-1][1][0].action, "stop")
    track = next(t for t in road.stops.tracks if t.believed)
    for proven, action in ((0.8, "stop"), (0.4, "nothing")):
      track.proven = proven
      self.assertEqual(road.stops.update(road.at, road.time)[0].action, action)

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
    told = self.bend(radius=250.0, speed=10.0, sign=120.0, side=4.0, to=80.0)
    self.assertEqual(told[-1][1][0].action, "stop", told[-1][1][0].why)

  @staticmethod
  def bend(radius: float, speed: float, sign: float, side: float, to: float, straight=0.0, gyro=0.0, seed=2):
    """A bend to the right (left if negative) up to some meters before the sign, which is m along the road and m to the right of it. gyro: rad/s
    that the turning is off by"""
    def road(s):
      s, more = min(s, sign - straight), max(s - sign + straight, 0.0)
      return *Pose(radius * math.sin(s / radius), radius * (1 - math.cos(s / radius)), s / radius).point(more, 0.0), s / radius
    (x, y, heading), eye, rng, stops, pose, told, at = road(sign), Eye(), np.random.default_rng(seed), Stops(Eye()), Pose(), [], 0.0
    where = Pose(x, y, heading).point(0.0, side)
    while at < to:
      now = Pose(*road(at))
      ahead, right = now.view(*where)
      seen = Thing("stopSign", at + ahead, side=right).seen(eye, at, rng) if ahead > 1.0 else None
      s = np.linspace(0.0, 60.0, 40)
      way = np.array([now.view(*road(at + d)[:2]) for d in s])
      way = way[:int(np.argmax(np.r_[np.diff(way[:, 0]) <= 0.0, True])) + 1]
      stops.look([seen] if seen else [], at, at / speed, speed, pose=pose, path=Path(way[:, 0], way[:, 1]))
      told.append((at, stops.update(at, at / speed)))
      step = speed * 0.25
      pose, at = pose.moved(step, road(at + step)[2] - road(at)[2] + gyro * 0.25), at + step
    return told

  def test_tight_bend(self):
    """As on drive 7: in the bend before the junction the sign swept across the picture, and was a new one every time"""
    for radius in (25.0, -25.0, 60.0, -60.0):
      for gyro in (-0.02, 0.0, 0.02):
        for seed in range(3):
          with self.subTest(radius=radius, gyro=gyro, seed=seed):
            told = self.bend(radius, 6.0, sign=70.0, side=3.5, to=65.0, straight=22.0, gyro=gyro, seed=seed)
            first = next((at for at, stops in told if any(s.action == "stop" for s in stops)), math.inf)
            self.assertLess(first, 70.0 - 16.0)
            near = [s for at, stops in told if at > 60.0 for s in stops if s.action == "stop"]
            self.assertTrue(near and all(abs(s.place - 68.0) < 3.0 for s in near), [round(s.place, 1) for s in near])

  def test_bend_past_another_roads_sign(self):
    """Beside the bend, but far from the way that the car takes"""
    for radius in (30.0, -30.0):
      for side in (22.0, -16.0):
        with self.subTest(radius=radius, side=side):
          told = self.bend(radius, 6.0, sign=45.0, side=side, to=42.0)
          self.assertNotIn("stop", {s.action for _, stops in told for s in stops})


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
    road.drive(158)  # two looks
    self.assertEqual(road.told[-1][1][0].action, "nothing")

  def test_red_and_green(self):
    """Red for turning left, green for going on: nobody here can tell which one is ours"""
    self.assertEqual(Road([self.light(GREEN), self.light(RED, side=-3.0)]).drive(175).actions(), {"nothing"})

  def test_red_for_a_turning_lane(self):
    """The green one over our lane hangs behind the junction, 40 m farther than the turning lane's red: they don't count as one place"""
    road = Road([Thing("signal", 260.0, side=0.5, up=5.5, height=1.05, lamps=GREEN), self.light(RED, side=-6.0)]).drive(195)
    self.assertEqual(road.actions(), {"nothing"})
    # but a red one over our lane does count, whatever the next junction shows
    road = Road([Thing("signal", 260.0, side=0.5, up=5.5, height=1.05, lamps=GREEN), self.light(RED, side=0.5)]).drive(195)
    self.assertIn("stop", road.actions())

  def place(self, road) -> float:
    stop, = [s for s in road.told[-1][1] if s.action == "stop"]
    return stop.place

  def test_place(self):
    """From the lamps and the map's point, each with what it is usually off by: from afar the middle of both, close by the nearer one"""
    lights = [self.light(RED), self.light(RED, side=4.0)]
    camera = 220.0 - rs.LIGHT_TO_LINE
    self.assertAlmostEqual(self.place(Road(lights).drive(170)), camera, delta=4.0)
    for mapped in (190.0, 230.0):
      place = mapped - rs.MAP_LIGHT_TO_LINE
      road = Road(lights, [(mapped, "signal", True)]).drive(120)
      self.assertAlmostEqual(self.place(road), (camera + place) / 2, delta=7.0)
      self.assertAlmostEqual(self.place(road.drive(172)), min(camera, place), delta=4.0)

  def test_one_large_light(self):
    """One with five lamps seems nearer than it is: the others beside it tell better"""
    lights = [Thing("signal", 220.0, side=-3.0, up=5.5, height=1.9, lamps=RED), self.light(RED), self.light(RED, side=4.0)]
    self.assertAlmostEqual(self.place(Road(lights).drive(150)), 220.0 - rs.LIGHT_TO_LINE, delta=8.0)

  def test_cannot_tell_for_a_moment(self):
    """A wiper or spray doesn't make a red light another one, green does at once"""
    lights = [self.light(RED), self.light(RED, side=4.0)]
    road = Road(lights).drive(150)
    for light in lights:
      light.lamps = OFF
    self.assertEqual({s.action for _, stops in road.drive(163).told[-4:] for s in stops}, {"stop"})
    self.assertEqual({s.action for _, stops in road.drive(190).told[-2:] for s in stops}, {"nothing"})

  def test_yellow(self):
    """It will be red after having been green. One that was never seen green may flash all night"""
    lights = [self.light(GREEN), self.light(GREEN, side=4.0)]
    road = Road(lights).drive(130)
    self.assertEqual(road.actions(), {"nothing"})
    for light in lights:
      light.lamps = YELLOW
    self.assertEqual(road.drive(145).told[-1][1][0].action, "stop")
    self.assertEqual(Road([self.light(YELLOW), self.light(YELLOW, side=4.0)]).drive(175).actions(), {"nothing"})

  # m to the map's light, and the height of the box in pixels, as simulated at 55 mph
  FROM_AFAR = (
    (243, 19), (237, 17), (231, 18), (225, 18), (219, 18), (212, 23), (206, 22), (200, 20), (194, 22), (188, 24), (182, 24), (175, 25),
    (169, 21), (163, 24), (157, 21), (151, 22), (145, 24), (138, 25), (132, 28), (126, 25), (120, 24), (114, 27), (107, 25), (101, 29),
    (95, 33), (89, 30), (83, 31), (77, 32), (70, 37), (64, 36),
  )

  def from_afar(self, lamps, width=lambda height: 0.54 * height) -> list[tuple[float, Stop]]:
    stops, told = Stops(Eye()), []
    for n, (ahead, height) in enumerate(self.FROM_AFAR):
      at, time = 300.0 - ahead, 100.0 + 0.25 * n
      stops.map([MapStop(ahead, "signal", True)], at)
      box = (960.0 - width(height) / 2, 540.0 - height / 2, 960.0 + width(height) / 2, 540.0 + height / 2)
      stops.look([Seen("signal", 0.55 if ahead > 170 else 0.75, box, lamps(ahead))], at, time, 24.6)
      told.append((ahead, stops.update(at, time)[0]))
    return told

  def test_not_a_giant_behind_the_maps_light(self):
    """The boxes are too high from afar and grow too slowly, so that the light seemed to be 2.8 m high and to hang 130 m farther on. It turned yellow 166 m
    ahead, and nothing braked"""
    told = self.from_afar(lambda ahead: GREEN if ahead > 166 else YELLOW)
    self.assertEqual({s.action for ahead, s in told if ahead > 166}, {"nothing"})
    self.assertEqual({(s.action, s.on_map) for ahead, s in told if ahead < 140}, {("stop", True)})

  def test_red_from_afar(self):
    """Some pixels too wide, not seen well, and at first it seems to hang 70 m before the map's light: it is that one all the same"""
    told = self.from_afar(lambda ahead: RED, lambda height: 0.45 * height + 4.0)
    self.assertEqual({(s.action, s.on_map) for ahead, s in told if ahead < 190}, {("stop", True)})

  def test_a_nearer_light_that_the_map_lacks(self):
    """Red, and the map's light behind it is green: the stop is before the nearer one, not up to 30 m too far"""
    for gap in (40.0, 55.0, 65.0):
      lights = [Thing("signal", 315.0 - gap, side=0.5, up=5.5, height=1.3, lamps=RED), Thing("signal", 315.0, side=0.5, up=5.5, height=1.05, lamps=GREEN)]
      road = Road(lights, [(300.0, "signal", True)], speed=20.0, start=50.0).drive(300.0 - gap - 12.0)
      line = 295.0 - gap
      places = [s.place - line for at, stops in road.told for s in stops if s.action == "stop" and 25.0 < line - at < 80.0]
      self.assertGreater(len(places), 5)
      self.assertLess(max(places), 12.0, f"{gap:.0f} m before the map's")

  def test_the_next_junctions_light_stays_there(self):
    """The map has ours, which is dark, and not the next one, 120 m farther on, which is red: that isn't ours"""
    road = Road([self.light(RED, place=340.0), self.light(RED, side=4.0, place=340.0)], [(200.0, "signal", True)]).drive(180)
    for at, stops in road.told:
      for stop in stops:
        if stop.action == "stop":
          self.assertGreater(stop.place, 270.0, at)

  def test_yellow_where_the_map_says_otherwise(self):
    """The camera has the light 40 m behind the map's place. Whether the car can stop is decided as it turns yellow, so the nearer place has to count"""
    lights = [self.light(GREEN, place=240.0), self.light(GREEN, side=4.0, place=240.0)]
    road = Road(lights, [(200.0, "signal", True)]).drive(100)
    for light in lights:
      light.lamps = YELLOW
    road.drive(115)
    for at, stops in road.told:
      if at > 60:
        self.assertAlmostEqual(stops[0].place, 200.0 - rs.MAP_LIGHT_TO_LINE, delta=0.1, msg=at)
    self.assertEqual([(s.action, s.on_map) for s in road.told[-1][1]], [("stop", True)])

  def test_red_arrow_on_the_same_arm(self):
    """Its size makes it seem 40 m nearer than the green ones beside it, but one arm is one junction"""
    lights = [Thing("signal", 220.0, side=side, up=5.5, height=height, lamps=lamps) for side, height, lamps in
              ((-2.0, 1.35, RED), (1.0, 1.05, GREEN), (4.0, 1.05, GREEN))]
    self.assertEqual(Road(lights).drive(185).actions(), {"nothing"})

  def test_dim_red_beside_a_green_one(self):
    """At night the cross street's red ones seem small and near, 0000012 at 0:36. A green one over our way that is taller in the picture can't hang
    behind them"""
    def track(lamp, place, beside, height, when=36.0, score=0.6, faces=0.55):
      lamps = GREEN if lamp == "green" else RED
      return SimpleNamespace(kind="signal", lamp=lamp, place=place, beside=beside, strong=True, score=score, faces=faces,
                             last=SimpleNamespace(time=when, seen=SimpleNamespace(height=height, lamps=lamps)))
    red = [track("red", 45.0, -1.5, 27.0, faces=0.52), track("red", 52.0, 3.0, 26.0)]
    stops = Stops(Eye())
    for green, overruled in ((track("green", 95.0, -7.3, 46.0), True), (track("green", 113.0, 16.7, 63.0, faces=0.4), True),
                             (track("green", 95.0, -7.3, 20.0), False),              # it hangs behind them: the next junction's
                             (track("green", 95.0, -7.3, 46.0, score=0.4), False),   # not surely a light
                             (track("green", 95.0, -7.3, 46.0, faces=0.25), False),  # turned to another road
                             (track("green", 95.0, 60.0, 46.0), False),              # nowhere near our way
                             (track("green", 95.0, -7.3, 46.0, when=35.0), False)):  # not in the same picture
      stops.tracks = [*red, green]
      self.assertEqual(stops._green_is_nearer(red, 0.0), overruled, vars(green))
    # and the next junction's green one, smaller in the picture than our red ones, never lets the car through, on its own and with the map
    for mapped in ([], [(200.0, "signal", True)]):
      road = Road([Thing("signal", 330.0, side=-2.0, up=5.5, height=1.05, lamps=GREEN), self.light(RED), self.light(RED, side=4.0)], mapped).drive(195)
      self.assertEqual([s.action for s in road.told[-1][1] if s.place < 230], ["stop"])

  def test_the_number_of_a_red_light_is_given_once(self):
    """Its lights are taken for another place for a moment: the red one stays, and the other place gets a number of its own"""
    stops = rs.Stops(rs.Eye())
    red = rs.Stop(9, "signal", 50.0, action="stop", lamp="red", camera=True)
    stops.red, stops.known, stops.ids = {9: (1.0, red)}, {21: 9, 27: 9}, itertools.count(10)
    told = [rs.Stop(9, "signal", 112.0, lamp="green", camera=True)]
    stops._still_red(told, 25.0, 1.1)
    self.assertEqual(sorted((s.id, s.action) for s in told), [(9, "stop"), (10, "nothing")])
    self.assertEqual(stops.known, {21: 10, 27: 10})

  def test_numbers(self):
    """No two places have the same one, and a place keeps its own"""
    things = [self.light(RED, place=200.0), self.light(RED, place=330.0), Thing("stopSign", 120.0)]
    road = Road(things, [(190.0, "signal", True), (322.0, "signal", True), (121.0, "stopSign", True)]).drive(170)
    for _, stops in road.told:
      self.assertEqual(len({s.id for s in stops}), len(stops))
    self.assertEqual(len({s.id for at, stops in road.told if at > 110 for s in stops if s.kind == "signal" and s.place < 230 and s.action == "stop"}), 1)

  def test_red_hand(self):
    """A crossing's signal at the side of the road, 0000000e at 1:38 and 5:54: only the map may say that it is ours"""
    for side in (7.5, 9.0, -7.5):
      for seed in range(4):
        with self.subTest(side=side, seed=seed):
          self.assertNotIn("stop", Road([self.light(RED, side=side)], seed=seed).drive(200).actions())
    self.assertIn("stop", Road([self.light(RED, side=7.5)], [(200.0, "signal", True)]).drive(200).actions())
    self.assertIn("stop", Road([self.light(RED, side=4.5)]).drive(200).actions())

  def test_red_hand_that_was_believed(self):
    """The car was told to stop, for the red light and with it for the red hand beside it. Then the light turns green, and the car goes past it"""
    ours, hand = self.light(RED, place=200.0), self.light(RED, side=10.0, place=230.0)
    road = Road([ours, hand], [(200.0, "signal", True)]).drive(140)
    self.assertEqual(road.told[-1][1][0].action, "stop")
    self.assertTrue(any(t.believed and t.beside > 6.0 for t in road.stops.tracks))
    ours.lamps, told = GREEN, len(road.told)
    road.drive(215)
    self.assertEqual({s.action for at, stops in road.told[told:] if at > 150 for s in stops}, {"nothing"})

  def test_tail_lights_high_on_a_truck(self):
    """0000000e at 6:18: they grow while it brakes, as a light does that hangs 100 m away"""
    for up in (0.7, 1.1):
      for seed in range(4):
        with self.subTest(up=up, seed=seed):
          road = Road([TailLight(220.0, 0.3, side, up) for side in (-1.1, 1.1)], seed=seed)
          for at in np.arange(100.0, 175.0, 3.0):
            road.blocked = 0.3 * (220.0 - at) + 1.0
            road.at = max(road.at, at - 3.0)
            road.drive(at)
          self.assertNotIn("stop", road.actions())

  def test_a_light_over_the_car_ahead(self):
    """Only what shows in that car's body is a part of it"""
    for mapped in ([], [(200.0, "signal", True)]):
      road = Road([self.light(RED), self.light(RED, side=4.0)], mapped)
      look = road.stops.look
      road.stops.look = lambda seen, at, time, speed, blocked, look=look: look(seen, at, time, speed, 25.0)
      self.assertEqual(road.drive(185).told[-1][1][0].action, "stop")

  def test_brake_lights(self):
    self.assertNotIn("stop", Road([Thing("signal", 220.0, side=0.8, up=0.9, height=0.5, lamps=RED)]).drive(200).actions())

  def test_map_alone(self):
    road = Road([], [(200.0, "signal", True)]).drive(195)
    self.assertEqual(road.actions(), {"nothing"})


class TestMapsWord(unittest.TestCase):
  def told(self, basis: str, things: list[Thing]) -> list:
    stop = signsd.map_stop(SimpleNamespace(distance=200.0, kind="stopSign", facesUs=True, basis=basis))
    return Road(things, [(stop.distance, stop.kind, stop.sure)]).drive(188).told

  def test_where_the_car_has_always_stopped(self):
    """There may be no sign to see: a clear view of nothing is no reason to slow down to 10 mph and go on, and a sign in sight counts as on the map"""
    for basis, action in (("mapped", "slow"), ("published", "slow"), ("expected", "nothing"), ("learned", "nothing")):
      self.assertEqual({s.action for _, stops in self.told(basis, [])[-4:] for s in stops}, {action}, basis)
    stop = self.told("learned", [Thing("stopSign", 202.0)])[-1][1][0]
    self.assertEqual((stop.action, stop.on_map, stop.camera), ("stop", True, True))


class TestPath(unittest.TestCase):
  def test_the_pictures_own(self):
    """The network is done some pictures later: by then the car may be turning, and the path another"""
    signs = signsd.RoadSigns()
    paths = [Path(np.array([0.0, 50.0]), np.array([0.0, side])) for side in (0.0, 1.0, 2.0)]
    signs.history = [(10.0 + 0.05 * i, 0.5 * i, Pose(), path) for i, path in enumerate(paths)]
    assert signs.path_at(10.02) is paths[1] and signs.path_at(9.0) is paths[0] and signs.path_at(11.0) is paths[2]
    assert signsd.RoadSigns().path_at(1.0).side(20.0) == 0.0


class TestPace(unittest.TestCase):
  def setUp(self):
    self.pace, self.now = signsd.Pace(), 100.0

  def looks(self, seconds: float, look: float = 0.068, model=0.031, drops=0.0, stopping=False, behind=0.0) -> str:
    """Why it paused, if it did"""
    for _ in range(round(seconds / 0.25)):
      self.now += 0.25
      self.pace.update(self.now, 0.25, look, model, drops, stopping, behind)
      if self.pace.stopped:
        break
    return self.pace.stopped

  def test_as_measured(self):
    assert not self.looks(60.0, 0.068, model=0.0342), "on the desk: the driving model hardly waits for a piece"
    assert not self.looks(600.0, sum((0.057, 0.013, 0.020, 0.019)), model=0.0365), "in the car, where it was off after 15 s"

  def test_the_driving_model_goes_first(self):
    for how, why in (({"look": 0.2}, "a look took too long"), ({"model": 0.043}, "a look took too long"), ({"drops": 10.0}, "the driving model lost pictures")):
      with self.subTest(how):
        self.setUp()
        began = self.now
        assert self.looks(60.0, **how) == why and self.now - began < 4.0

  def test_beside_the_route_model(self):
    """On the processor its 46 ms are no reason to stop, but it still goes first"""
    for how, why in (({}, ""), ({"behind": 0.06}, ""), ({"model": 0.049}, "a look took too long"), ({"behind": 0.09}, "the driving model was late"),
                     ({"drops": 5.0}, "the driving model lost pictures")):
      with self.subTest(how):
        self.setUp()
        self.pace = signsd.Pace(beside=True)
        self.assertEqual(self.looks(60.0, 0.1, **{"model": 0.0465} | how), why)

  def test_the_way_to_a_red_light_on_0x3f(self):
    """ms of each look until the camera was turned off at the crossing (2026-12-31). The driving model took 31 ms and lost nothing.
    For the last five the light was no longer red, so the car wasn't stopping for it, and the 8 s of patience with that were over"""
    looks = [128, 129, 128, 125, 154, 161, 152, 131, 166, 161, 160, 159, 157, 160, 160, 156, 156, 158, 160, 160, 160, 162, 160, 156,
             160, 158, 161, 158, 157, 161, 162, 162, 165, 161, 165, 162, 161, 168, 167, 169, 162, 160, 168, 161, 164, 159, 161, 160,
             161]
    for beside, paused in ((False, True), (True, False)):
      with self.subTest(beside=beside):
        self.setUp()
        self.pace = signsd.Pace(beside)
        self.assertEqual(any(self.looks(0.25, look / 1e3, stopping=n < len(looks) - 5) for n, look in enumerate(looks)), paused)
        if beside:
          self.assertEqual(self.looks(600.0, max(looks) / 1e3, behind=0.05), "", "nor if it stays like that")

  def test_long_looks_alone_pause_only_shortly(self):
    """Beside a driving model without trouble, however often. With trouble it stays at a minute, and four times"""
    self.pace = signsd.Pace(beside=True)
    for _ in range(3 * signsd.MOST_PAUSES):
      self.assertEqual(self.looks(10.0, 0.24), "a look took too long")
      self.now += signsd.SHORT_PAUSE + 1
      self.assertTrue(self.pace.again(self.now))
    for pause in range(1, signsd.MOST_PAUSES + 1):
      self.assertTrue(self.looks(10.0, 0.24, drops=5.0))
      self.assertFalse(self.pace.again(self.now + signsd.SHORT_PAUSE + 1))
      self.now += signsd.PAUSE + 1
      self.assertEqual(self.pace.again(self.now), pause < signsd.MOST_PAUSES)

  def test_one_slow_look_is_nothing(self):
    for _ in range(200):
      assert not self.looks(0.5, 0.400) and not self.looks(5.0)

  def test_it_tries_again(self):
    for pause in range(1, signsd.MOST_PAUSES + 1):
      assert self.looks(10.0, 0.2)
      assert not self.pace.again(self.now + signsd.PAUSE - 1)
      self.now += signsd.PAUSE + 1
      assert self.pace.again(self.now) == (pause < signsd.MOST_PAUSES), "but not all day"
      assert not self.pace.again(self.now), "once"

  def test_not_in_the_middle_of_a_stop(self):
    assert not self.looks(signsd.TROUBLE + signsd.PUT_OFF - 1, 0.2, stopping=True)
    assert self.looks(2.0, 0.2, stopping=True), "but not forever"


class TestRoom(unittest.TestCase):
  def test_beside_the_standard_model(self):
    """One of five pictures takes longer, with the first piece of a look beside it. No piece may wait for that, or half of the looks are lost"""
    room = signsd.Room()
    assert all(room.update(0.044 if n % 5 == 1 else 0.034) for n in range(2000)) and not room.full

  def test_beside_the_route_model(self):
    room = signsd.Room()
    assert room.update(0.034)
    fits = [room.update(0.046) for _ in range(200)]
    assert fits.count(True) == signsd.SLOW_FRAMES - 1 and room.full
    for _ in range(50):  # a quick picture now and then is no other model
      assert not room.update(0.038) and not room.update(0.046) and room.full
    fits = [room.update(0.034) for _ in range(200)]
    assert fits.index(True) == signsd.FREE_FRAMES - 1 and all(fits[signsd.FREE_FRAMES:])


class TestBlind(unittest.TestCase):
  """Looking stops while something is in sight"""
  def stop_looking(self, thing: Thing, mapped=()) -> tuple[Road, list[tuple[float, list[Stop]]]]:
    road = Road([thing], mapped).drive(140)
    self.assertIn("stop", {s.action for s in road.told[-1][1]})
    after = [(t, road.stops.update(road.at + 5.0 * t, road.time + t)) for t in np.arange(0.25, 8.0, 0.25)]
    return road, after

  def test_a_red_light_does_not_stay_red(self):
    _, after = self.stop_looking(Thing("signal", 200.0, side=0.5, up=5.5, height=1.0, lamps=RED))
    for t, stops in after:
      actions = {s.action for s in stops if s.kind == "signal"}
      if t < rs.BLIND:
        self.assertIn("stop", actions, t)
      if t > rs.BLIND + rs.STILL_RED + 0.3:
        self.assertNotIn("stop", actions, t)

  def test_a_sign_stays(self):
    _, after = self.stop_looking(Thing("stopSign", 200.0))
    self.assertTrue(all("stop" in {s.action for s in stops} for _, stops in after))

  def test_the_map_stays(self):
    stops = Stops(Eye())
    stops.map([MapStop(80.0, "stopSign", True)], 0.0)
    self.assertEqual([(s.action, s.why) for s in stops.update(0.0, 100.0)], [("stop", "map")])


class FakeNetwork:
  """Finds nothing. seconds: how long a piece takes, steps: how many there were"""
  seconds = 0.001
  steps = 0

  def __init__(self, width, height):
    self.left = 0

  @property
  def busy(self):
    return self.left > 0

  def start(self, data, matrix):
    self.left = rs.PARTS

  def drop(self):
    self.left = 0

  def step(self):
    FakeNetwork.steps += 1
    time.sleep(self.seconds)
    self.left -= 1
    return None if self.busy else np.zeros(1)


class FakeProcessor:
  """Finds nothing either, and is done some pictures later"""
  looks, pictures = 0, 2

  def __init__(self, width, height):
    self.busy, self.took = False, [0.004, 0.097]

  def start(self, data, matrix):
    assert not self.busy
    self.busy, self.left = True, self.pictures

  def step(self):
    self.left -= 1
    if self.left >= 0:
      return None
    self.busy = False
    FakeProcessor.looks += 1
    return np.zeros(1)


class FakeCamera:
  width, height = 1928, 1208
  there, frames = True, True
  frame_id = 1

  def __init__(self, *_):
    self.timestamp_sof = 0

  def is_connected(self):
    return self.there

  def connect(self, wait):
    return self.there

  def recv(self, ms):
    self.timestamp_sof = time.monotonic() * 1e9
    return SimpleNamespace(data=np.zeros(1928 * 1208 * 3 // 2, np.uint8), stride=1928, height=1208, width=1928) if self.frames else None


class Enough(BaseException):
  """Ends signsd's endless loop"""


class TestProcess(OpenpilotTestCase):
  """signsd's own loop, with a made-up camera and network. Its parts were all tested when it turned itself off in the car and nobody was told"""
  def run_it(self, pictures: int, setting=True, each=None, model=lambda n: 0.034, processor=False, **limits) -> list:
    """What it said to each of the driving model's pictures: (looking, why). model: s that it takes"""
    Params().put_bool("WhiskersSignCamera", setting, block=True)
    said, frame = [], itertools.count()

    class Model(messaging.SubMaster):
      def update(self, timeout=0):
        n = next(frame)
        if n >= pictures:
          raise Enough
        if each is not None:
          each(n)
        msg = messaging.new_message('modelV2')
        msg.modelV2.frameId, msg.modelV2.modelExecutionTime = n, model(n)
        self.update_msgs(time.monotonic(), [msg.as_reader()])

    class Mail:
      def __init__(self, _):
        pass

      def send(self, _, msg):
        said.append((msg.whiskersRoadSigns.looking, msg.whiskersRoadSigns.why))

    with mock.patch.object(messaging, "SubMaster", Model), mock.patch.object(messaging, "PubMaster", Mail), \
         mock.patch("msgq.visionipc.VisionIpcClient", FakeCamera), \
         mock.patch.object(signsd, "config_realtime_process"), mock.patch.object(signsd, "read", lambda output: []), \
         mock.patch.multiple(signsd, Network=FakeNetwork, OnProcessor=FakeProcessor, **limits), \
         mock.patch.object(signsd.signs_cpu, "available", lambda: processor), self.assertRaises(Enough):
      signsd.main()
    return said

  def test_it_looks(self):
    said = self.run_it(200)
    self.assertGreater(len(said), 30)
    self.assertEqual(set(said), {(True, "")})

  def test_switched_off(self):
    said = self.run_it(200, setting=False, each=lambda n: time.sleep(0.002))
    self.assertEqual(set(said), {(False, SWITCHED_OFF)})

  def test_it_pauses_and_looks_again(self):
    slow = lambda n: setattr(FakeNetwork, "seconds", 0.02 if n < 60 else 0.001)  # noqa: E731
    self.addCleanup(setattr, FakeNetwork, "seconds", 0.001)
    said = [s for s, _ in itertools.groupby(self.run_it(700, each=lambda n: (slow(n), time.sleep(0.002)), LOOK_MOST=0.05, TROUBLE=0.3, PAUSE=0.5))]
    self.assertEqual(said, [(True, ""), (False, "a look took too long"), (True, "")])

  def test_each_thread_has_a_core_of_its_own(self):
    """The 3X's kernel never moves a thread between cores 6 and 7 (isolcpus). Both free to use both, they shared one, and a look took 200 ms"""
    given: list[set[int]] = []
    with mock.patch.object(signsd, "COMMA_HARDWARE", True), mock.patch.object(signsd.os, "sched_setscheduler"), \
         mock.patch.object(signsd.os, "sched_setaffinity", lambda pid, cores: given.append(set(cores))), \
         mock.patch.object(signsd.signs_cpu, "Look", side_effect=lambda cores: given.append(set(cores))), self.assertRaises(RuntimeError):
      signsd.OnProcessor(1928, 1208)  # there is no network, so it ends there
    self.assertEqual(sorted(map(len, given)), [1, 1])
    self.assertEqual(set.union(*given), set(signsd.CORES))

  def test_not_beside_the_route_model(self):
    """A route from picture 101 to 300: not one more try, and by itself again afterwards"""
    steps = {}
    said = self.run_it(500, each=lambda n: (steps.setdefault(n, FakeNetwork.steps), time.sleep(0.002)), model=lambda n: 0.046 if 100 < n <= 300 else 0.034)
    self.assertEqual([s for s, _ in itertools.groupby(said)], [(True, ""), (False, NO_ROOM), (True, "")])
    self.assertGreater(steps[100] - steps[0], 70)
    self.assertLessEqual(steps[300] - steps[101], signsd.SLOW_FRAMES)
    self.assertEqual(steps[340], steps[300])
    self.assertGreater(steps[499] - steps[345], 110)

  def test_beside_the_route_model(self):
    """On the processor it looks four times a second all along, whichever model drives"""
    FakeProcessor.looks = 0
    said = self.run_it(500, model=lambda n: 0.046 if 100 < n <= 300 else 0.034, processor=True)
    self.assertEqual(set(said), {(True, "")})
    self.assertGreaterEqual(FakeProcessor.looks, 99)

  def test_long_looks_on_the_processor(self):
    """signsd itself has to use the processor's limits: 169 ms was the longest look on 0x3f"""
    for seconds, expected in ((0.169, {(True, "")}), (0.240, {(True, ""), (False, "a look took too long")})):
      class Slow(FakeProcessor):
        def __init__(self, width, height, seconds=seconds):
          super().__init__(width, height)
          self.took = [0.006, seconds - 0.006]
      with self.subTest(seconds), mock.patch(f"{__name__}.FakeProcessor", Slow):
        said = self.run_it(300, each=lambda n: time.sleep(0.002), processor=True, TROUBLE=0.1, PUT_OFF=0.0)
        self.assertEqual(set(said), expected)

  def test_the_processor_fails(self):
    with mock.patch.object(FakeProcessor, "step", side_effect=RuntimeError("no memory")):
      self.assertEqual(self.run_it(200, each=lambda n: time.sleep(0.002), processor=True)[-1], (False, "it failed"))

  def test_no_camera(self):
    for name in ("there", "frames"):
      with self.subTest(name), mock.patch.object(FakeCamera, name, False):
        said = self.run_it(300, each=lambda n: time.sleep(0.003), NO_PICTURE=0.3)
        self.assertEqual(said[-1], (False, "no picture from the camera"))

  def test_it_fails(self):
    with mock.patch.object(FakeNetwork, "step", side_effect=RuntimeError("no memory")):
      self.assertEqual(self.run_it(200, each=lambda n: time.sleep(0.002))[-1], (False, "it failed"))


class TestSignCameraOff(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.source, self.shown, self.text = SignCameraOff(), "", ""
    self.sm = messaging.SubMaster(['whiskersRoadSigns'])

  def drive(self, seconds, looking=False, why="a look took too long", speed=12.0, alive=True, covered=False, engaged=True, stops=()) -> float:
    """Seconds that it was on the screen"""
    msg = messaging.new_message('whiskersRoadSigns', valid=False)
    msg.whiskersRoadSigns.stops = [{"kind": kind, "distance": 40.0, "action": action, "camera": seen} for kind, action, seen in stops]
    msg.whiskersRoadSigns.looking, msg.whiskersRoadSigns.why = looking, why
    self.sm.data['whiskersRoadSigns'] = msg.as_reader().whiskersRoadSigns
    self.sm.alive['whiskersRoadSigns'] = self.sm.updated['whiskersRoadSigns'] = alive
    CS = messaging.new_message('carState').carState
    CS.vEgo = speed
    on = 0
    for _ in range(round(seconds * 100)):
      alert = self.source.update(self.sm, CS, engaged, self.shown, False)
      self.text = f"{alert.alert_text_1}: {alert.alert_text_2}" if alert is not None else self.text
      self.shown = alert.alert_type if alert is not None and not covered else ""
      on += bool(self.shown)
    return on / 100

  def test_it_is_said_once(self):
    assert self.drive(0.9) == 0 and abs(self.drive(60) - 6) < 0.1 and self.drive(3600) == 0

  def test_the_route_model(self):
    """Said for each route, in its own words, but not for each short pause"""
    look = {"looking": True, "why": ""}
    for _ in range(2):
      assert self.drive(90, **look) == 0
      assert abs(self.drive(600, why=NO_ROOM) - 6) < 0.1 and "route model" in self.text
    for _ in range(5):
      assert self.drive(50, **look) == 0 and self.drive(60) == 0

  def test_the_title_is_the_largest(self):
    """Beside the map one of 35 letters came out smaller than the line below it, on every drive with a destination"""
    for first, _ in (sign_camera_off.OFF, sign_camera_off.OFF_FOR_THE_ROUTE, *sign_camera_off.LOST.values()):
      assert len(first) <= 15, first

  def test_not_before_he_drives(self):
    assert self.drive(60, speed=0.0) == 0
    self.drive(1)
    assert self.drive(20, speed=0.0) > 4, "and it doesn't vanish when he stops"

  def test_when_there_is_nothing_to_say(self):
    for name, how in (("not started yet", {"alive": False}), ("it still loads", {"why": ""}), ("switched off", {"why": SWITCHED_OFF}),
                      ("it looks", {"looking": True, "why": ""})):
      assert self.drive(30, **how) == 0, name

  def test_it_was_stopping(self):
    """The car lets go of the brakes then, so it is said at once, and each time"""
    look = {"looking": True, "why": ""}
    for kind, text in (("signal", "You Brake: Light ahead"), ("stopSign", "You Brake: Stop sign ahead"), ("signal", "You Brake: Light ahead")):
      assert self.drive(5, stops=[(kind, "stop", True)], **look) == 0
      assert self.drive(0.5) > 0.4 and self.text.startswith(text)
      assert abs(self.drive(55) - 5.5) < 0.1 and self.text.startswith(text)
    assert self.drive(5, **look) == 0 and self.drive(60) == 0, "nothing was ahead"

  def test_what_is_no_stop_of_the_camera(self):
    look = {"looking": True, "why": ""}
    assert abs(self.drive(60) - 6) < 0.1
    for name, stops, engaged in (("the map's own", ("stopSign", "stop", False), True), ("a green light", ("signal", "nothing", True), True),
                                 ("he brakes himself", ("signal", "stop", True), False)):
      self.drive(5, stops=[stops], engaged=engaged, **look)
      assert self.drive(60, engaged=engaged) == 0, name

  def test_signsd_never_came(self):
    assert self.drive(59, alive=False) == 0 and abs(self.drive(30, alive=False) - 6) < 0.1

  def test_signsd_is_gone(self):
    self.drive(30, looking=True, why="")
    assert abs(self.drive(30, alive=False) - 6) < 0.1

  def test_waits_for_other_alerts(self):
    self.drive(30, covered=True)
    assert abs(self.drive(30) - 6) < 0.1

  def test_goes_with_the_setting(self):
    assert ("WhiskersSignCamera", SignCameraOff) in notices.SOURCES


class TestDraft(unittest.TestCase):
  def test_draft(self):
    """The lab's first guess of what there was on a drive: the car stood at the map's sign, then behind a car, then for nothing that anybody knows"""
    from openpilot.tools.whiskers.lab.signs.evaluate import draft
    speeds = [10.0] * 200 + [0.0] * 60 + [10.0] * 200 + [0.0] * 60 + [10.0] * 200 + [0.0] * 60 + [10.0] * 40
    odometer = np.r_[0.0, np.cumsum(speeds[1:]) * 0.05]
    road = np.array([0.0, 100.0]), np.zeros(2)
    behind = range(460, 520)
    model = [(i * 0.05, i, v, 0.0, False, False, i in behind, 6.0 if i in behind else 0.0, 0.0, False, *road, 0.0) for i, v in enumerate(speeds)]
    signs = [(i * 0.05, True, [(102.0 - odometer[i], "stopSign", True, "mapped", False)] if odometer[i] < 102.0 else [], None)
             for i in range(0, len(speeds), 20)]
    drive = SimpleNamespace(data={"model": model, "map": signs, "calibration": []}, seen={}, odometer=odometer, second=lambda now: now)
    self.assertEqual([(d["kind"], round(d["t"])) for d in draft(drive)], [("stopSign", 10), ("?", 36)])


class TestAgain(unittest.TestCase):
  def test_again(self):
    """The lab's drive at other speeds: a sign at which the car has to stand, and lights that nobody wrote down, so braking for them is wrong"""
    from openpilot.tools.whiskers.lab.signs.again import MPH, again
    things = [Thing("stopSign", 402.0), *(Thing("signal", 1000.0, side=side, up=5.5, height=1.25, lamps=RED) for side in (0.0, 4.0))]
    eye, rng, road = Eye(), np.random.default_rng(3), (np.array([0.0, 100.0]), np.zeros(2))
    odometer = np.arange(0.0, 1200.0, 0.5)  # recorded at 10 m/s
    times = 0.05 * np.arange(len(odometer))
    model = [(t, i, 10.0, 0.0, False, False, False, 0.0, 0.0, False, *road, 0.0) for i, t in enumerate(times)]
    seen = {i: (times[i], [s for t in things if (s := t.seen(eye, odometer[i], rng)) is not None]) for i in range(0, len(times), 4)}
    listed = [(times[i], True, [(400.0 - odometer[i], "stopSign", True, "mapped", False)] if 100.0 < odometer[i] < 400.0 else [], None)
              for i in range(0, len(times), 20)]
    drive = SimpleNamespace(data={"model": model, "map": listed, "calibration": [(0.0, [0.0, 0.0, 0.0])]}, seen=seen, odometer=odometer, times=times,
                            second=lambda now: now, place=lambda second: float(np.interp(second, times, odometer)))
    truth = [{"t": 40.0, "kind": "stopSign"}]
    for mph, use_map, stands in ((25, True, True), (25, False, True), (45, True, True), (55, False, False)):
      with self.subTest(mph=mph, use_map=use_map):
        (sign,), wrong, meters = again(drive, truth, mph * MPH, use_map)
        self.assertEqual(sign.stands is not None, stands)
        if stands:
          self.assertAlmostEqual(sign.stands, 0.0, delta=6.0)
          self.assertLess(-sign.hardest, 2.4)
        self.assertEqual([w.kind for w in wrong], ["signal"])
        self.assertGreater(meters, 1100.0)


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

  def test_a_seam_is_no_line(self):
    """0000003d 1:21: a bright edge between new asphalt in the sun and old in the shade, as bright as paint"""
    eye = Eye(cx=964)

    def seam(x, y):
      return np.where(x < 11.0, 0.45, 0.0) + 0.45 * ((x > 10.6) & (x < 11.0))

    road = stop_line.from_above(self.picture(eye, seam), self.FIRST, eye, np.zeros_like)
    self.assertIsNone(stop_line.find(road))
    self.assertAlmostEqual(stop_line.find(road, sure=False), 10.6, delta=0.35)

  def test_shown(self):
    eye = Eye(cx=964)

    def above(picture):
      return stop_line.shown(stop_line.from_above(picture, self.FIRST, eye, np.zeros_like))

    plain = self.picture(eye, lambda x, y: 0 * x)
    near, far = above(plain)
    self.assertLess(near, 7.7)
    self.assertAlmostEqual(far, stop_line.SHOWN_TO, delta=0.15, msg="farther on even a bright line doesn't show")
    self.assertEqual(above(plain // 4), (0.0, 0.0), "night")
    self.assertEqual(above(self.picture(eye, lambda x, y: 1.0 * (np.sin(9 * y) > 0))), (0.0, 0.0), "shadows")

  def test_only_nearer(self):
    """The line moves a stop nearer, never farther, and makes none"""
    for paint, place in ((None, 198.0), (194.0, 194.0 - rs.BUMPER), (204.0, 198.0), (170.0, 198.0)):
      with self.subTest(paint=paint):
        road = Road([Thing("stopSign", 200.0)], [(198.0, "stopSign", True)]).drive(180)
        road.stops.paint = paint
        stop, = road.stops.update(road.at, road.time)
        self.assertAlmostEqual(stop.place, place, delta=2.5 if place == 198.0 else 0.01)
    empty = Stops()
    empty.paint = 30.0
    self.assertEqual(empty.update(10.0, 1.0), [])
    road = Road([], [(200.0, "signal", True)]).drive(180)
    road.stops.paint = 195.0
    self.assertEqual({s.action for s in road.stops.update(road.at, road.time)}, {"nothing"})

  def test_two_looks(self):
    line = stop_line.StopLine()
    for at, sure in ((100.0, True), (101.0, False), (102.0, True), (103.0, False), (104.0, False)):  # 0000003d 1:21, a seam
      line.look(112.0 - at, at, sure)
    self.assertIsNone(line.place)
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
    """Something 50 m ahead, 4 m to the right and 2.5 m above the road, put into the picture with openpilot's own matrices for this calibration"""
    from openpilot.common.transformations.camera import view_frame_from_device_frame
    from openpilot.common.transformations.orientation import rot_from_euler
    eye = Eye()
    seen = Seen("stopSign", 0.9, (950, 594, 970, 614))
    self.assertAlmostEqual(eye.beside(seen, 100.0)[0], 0.0, delta=0.1)
    for rpy in ([0.0, 0.0488, -0.0118], [0.01, -0.03, 0.02]):  # the first is the car's
      eye.aim(rpy)
      x, y, z = view_frame_from_device_frame @ rot_from_euler(rpy) @ np.array([50.0, 4.0, eye.height - 2.5])
      u, v = eye.cx + eye.focal * x / z, eye.cy + eye.focal * y / z
      side, up = eye.beside(Seen("stopSign", 0.9, (u - 10, v - 10, u + 10, v + 10)), 50.0)
      self.assertAlmostEqual(side, 4.0, delta=0.05)
      self.assertAlmostEqual(up, 2.5, delta=0.05)
      np.testing.assert_allclose(eye.picture(50.0, side, up), (u, v), atol=0.1)
    eye.aim([math.nan, 0, 0])  # ignored
    self.assertAlmostEqual(eye.beside(Seen("stopSign", 0.9, (u - 10, v - 10, u + 10, v + 10)), 50.0)[0], side)

  def test_nothing(self):
    stops = Stops()
    stops.look([], 0.0, 0.0, 0.0)
    self.assertEqual(stops.update(0.0, 0.0), [])
    stops.map([MapStop(math.nan, "stopSign", True), MapStop(50.0, "yield", True)], 0.0)
    self.assertEqual(stops.update(0.0, 0.0), [])


if __name__ == "__main__":
  unittest.main()
