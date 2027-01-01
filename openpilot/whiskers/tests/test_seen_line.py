import unittest
from types import SimpleNamespace as NS

from openpilot.whiskers.road_signs import BUMPER
from openpilot.whiskers.seen_line import LIGHT_BEFORE, LIGHT_MOST, LOOKS, NO_LINE, NO_LINE_SIGN, SERVICE, TO_LINE, SeenLine

DT = 0.05


class Mail:
  def __init__(self, valid=True, **signs):
    self.data = {SERVICE: NS(**{"line": 0.0, "band": 0.0, "roadFrom": 0.0, "roadTo": 0.0, "stops": (), **signs})}
    self.updated = self.valid = {SERVICE: valid}

  def __getitem__(self, name):
    return self.data[name]


def drive(line=None, band=None, road=True, stop=20.0, valid=True) -> float:
  """Up to 4 m before the model's place at 4 m/s, a picture every 0.25 s. Places are m from the start. How much farther the car may stand"""
  seen, at = SeenLine(), 0.0
  for i in range(int((stop - 4.0) / (4.0 * DT))):
    at += 4.0 * DT
    ahead = {name: place - at if place is not None and 7.5 < place - at < 10.5 else 0.0 for name, place in (("line", line), ("band", band or line))}
    if i % 5 == 0:
      seen.update(Mail(valid, roadFrom=7.5 if road else 0.0, roadTo=10.5 if road else 0.0, **ahead), 4.0, DT)
    else:
      seen.update(NS(data={}), 4.0, DT)
  return seen.farther(stop - at)


class TestSeenLine(unittest.TestCase):
  def test_a_line_is_where_it_stands(self):
    for after in (-0.3, 0.6, 1.0, 2.0, BUMPER):  # the bumper is at it already
      assert drive(line=20.0 + after) < 0.05, after
    assert abs(drive(line=20.0 + BUMPER + 0.8) - 0.8) < 0.25
    assert drive(line=26.0) == TO_LINE

  def test_the_nearest_look_counts(self):
    """00000007 2:17: the same line each look from nearer shows the same line nearer, by 2.3 m in all"""
    seen = SeenLine()
    for place in (5.2, 4.1, 3.6, 3.2, 2.9):
      seen.update(Mail(line=8.0 + place, band=8.0 + place), 0.0, DT)
    self.assertAlmostEqual(seen.farther(8.0), 2.9 - BUMPER)

  def test_a_road_without_one(self):
    assert drive() == NO_LINE
    assert drive(road=False) == 0.0, "the road wasn't shown, as at night"
    assert drive(valid=False) == 0.0

  def test_not_clear(self):
    for after in (-1.5, 0.1, 1.0, 3.0, 5.0):
      assert drive(band=20.0 + after) == 0.0, after

  def test_too_few_looks(self):
    seen = SeenLine()
    for n in range(LOOKS):
      assert seen.farther(6.3) == 0.0, n
      seen.update(Mail(roadFrom=7.5, roadTo=10.5), 0.0, DT)
    assert seen.farther(6.3) == NO_LINE
    assert seen.farther(5.5) == seen.farther(7.0) == 0.0, "only a part of the road there was seen from close enough"
    assert seen.farther(30.0) == 0.0, "another place"
    assert seen.farther(float("nan")) == 0.0

  def test_up_to_the_place_for_the_sign(self):
    """0000004f 1:28: the sign's place was 2.3 m after the model's, no line, and Bryan drove on to 3.4 m after it"""
    def room(after, road=14.0, **kwargs):
      seen, sign = SeenLine(), NS(**{"kind": "stopSign", "camera": True, "action": "stop", "distance": 6.0 + after, **kwargs.pop("sign", {})})
      for _ in range(LOOKS):
        seen.update(Mail(roadFrom=7.0, roadTo=road, stops=(sign,), **kwargs), 0.0, DT)
      return seen.farther(6.0)
    assert room(2.3) == NO_LINE_SIGN
    self.assertAlmostEqual(room(1.6), 1.6)
    assert room(0.4) == room(-1.0) == room(20.0) == NO_LINE, "no farther than without the sign"
    assert room(2.3, road=10.2) == NO_LINE, "what lies before the bumper there wasn't shown"
    assert room(2.3, band=8.0) == 0.0, "something like a line"
    for other in ({"kind": "signal"}, {"camera": False}, {"action": "nothing"}, {"distance": float("nan")}):
      assert room(2.3, sign=other) == NO_LINE, other

  def test_one_look_at_a_band_where_the_car_has_stopped_before(self):
    """00000051 4:18: one look of nine had something 1.3 m after the model's place. The sign's place was 1.7 m after it, the learned one 3 m"""
    def room(learned=9.0, sign=1.7, bands=(7.3,), line=0.0, road=14.0):
      seen = SeenLine()
      for band in (*bands, *[0.0] * LOOKS):
        stop = NS(kind="stopSign", camera=True, action="stop", distance=6.0 + sign)
        seen.update(Mail(roadFrom=7.0, roadTo=road, band=band, line=line, stops=(stop,)), 0.0, DT)
      return seen.farther(6.0, learned)
    self.assertAlmostEqual(room(), 1.7)
    self.assertAlmostEqual(room(learned=7.4), 1.4)
    assert room(sign=5.0) == NO_LINE_SIGN, "never farther than this"
    for no in ({"learned": 0.0}, {"learned": 6.5}, {"learned": 20.0}, {"sign": 0.5}, {"sign": 12.0}, {"road": 10.2}):
      assert room(**no) == 0.0, no
    assert room(bands=(7.3, 7.6)) == 0.0, "seen twice, it may be a line"
    self.assertAlmostEqual(room(bands=(7.3, 9.6, 9.9)), 9.6 - BUMPER - 6.0)
    self.assertAlmostEqual(room(bands=(7.3, 12.0, 12.2)), 1.7)
    assert room(line=7.3, bands=(7.3,)) == 0.0, "a line is one"

  def test_at_a_light_only_up_to_a_line(self):
    def room(line=0.0, band=0.0):
      seen = SeenLine()
      for _ in range(2 * LOOKS):
        seen.update(Mail(line=line, band=band, roadFrom=5.0, roadTo=14.0), 0.0, DT)
      return seen.to_light(6.0)
    assert room() is None and room(band=10.0) is None, "no line, or not surely one"
    assert abs(room(line=10.5, band=10.5) - (10.5 - LIGHT_BEFORE)) < 1e-6
    assert room(line=10.5, band=9.8) < 7.0, "the nearest look counts"
    assert room(line=13.0) == 6.0 + LIGHT_MOST and room(line=7.0) == 6.0, "never nearer than the model's place"
    assert room(line=14.5) is None, "another one's"
    assert type(room(line=10.5)) is float
