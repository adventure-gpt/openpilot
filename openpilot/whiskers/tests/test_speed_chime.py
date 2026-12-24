"""The chime for being well over the speed limit."""
import unittest

from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.selfdrived.events import ET
from openpilot.whiskers import features, notices
from openpilot.whiskers.speed_chime import ALERT_TYPE, SpeedChime
from openpilot.whiskers.tests.test_stop_ahead import FakeSM, car_state

LIMIT = 45 * CV.MPH_TO_MS
MPH = CV.MPH_TO_MS


class Drive:
  def __init__(self, margin=5, speed=52 * MPH, dash=LIMIT, mapped=0.0):
    self.chime, self.sm = SpeedChime(), FakeSM()
    self.chime.margin = margin * MPH
    self.speed, self.dash, self.mapped, self.frame, self.sending = speed, dash, mapped, 0, True
    self.starts: list[float] = []
    self.showing = False
    self.alert = None

  def run(self, seconds):
    for _ in range(round(seconds / DT_CTRL)):
      self.sm.updated = dict.fromkeys(self.sm.updated, False)
      if self.sending and self.frame % 10 == 0:
        self.sm.send('whiskersCarState', dashSpeedLimit=self.dash)
        self.sm.send('whiskersMapInfo', speedLimit=self.mapped)
      alert = self.chime.update(self.sm, car_state(vEgo=self.speed), False, "", False)
      if alert is not None:
        self.alert = alert
        if not self.showing:
          self.starts.append(self.frame * DT_CTRL)
      self.showing = alert is not None
      self.frame += 1
    return self


class TestChime(unittest.TestCase):
  def test_once_after_a_few_seconds(self):
    drive = Drive().run(60)
    assert len(drive.starts) == 1 and 4.9 < drive.starts[0] < 5.3, drive.starts
    assert drive.alert.alert_text_2 == "Limit 45 mph" and drive.alert.alert_type == ALERT_TYPE and drive.alert.event_type == ET.PERMANENT

  def test_margin(self):
    assert not Drive(speed=49 * MPH).run(20).starts
    assert Drive(margin=5, speed=51 * MPH).run(20).starts
    assert not Drive(margin=10, speed=52 * MPH).run(20).starts

  def test_again_only_after_being_below(self):
    drive = Drive().run(10)
    for speed in (49.8, 52, 49.8, 52):  # hovering at the threshold
      drive.speed = speed * MPH
      drive.run(8)
    assert len(drive.starts) == 1, drive.starts
    drive.speed = 45 * MPH
    drive.run(5)
    drive.speed = 52 * MPH
    drive.run(10)
    assert len(drive.starts) == 2

  def test_a_new_limit(self):
    drive = Drive().run(10)
    drive.dash, drive.speed = 35 * MPH, 52 * MPH
    drive.run(10)
    assert len(drive.starts) == 2
    for limit in (45, 35, 45, 35):  # a map or a car that can't make up its mind
      drive.dash = limit * MPH
      drive.run(7)
    assert len(drive.starts) == 2, drive.starts

  def test_the_car_before_the_map(self):
    assert not Drive(dash=55 * MPH, mapped=35 * MPH).run(20).starts
    assert Drive(dash=0.0, mapped=LIMIT).run(20).starts

  def test_nothing_to_go_by(self):
    for dash in (0.0, -1.0, 500.0, float('nan')):
      assert not Drive(dash=dash).run(10).starts, dash

  def test_stale_and_invalid(self):
    drive = Drive().run(2)
    drive.sending = False
    assert not drive.run(20).starts
    drive = Drive()
    original = drive.sm.send
    drive.sm.send = lambda name, **fields: original(name, **(fields | {"valid": False}))
    assert not drive.run(20).starts

  def test_off(self):
    assert not Drive(margin=0, speed=90 * MPH).run(30).starts


class TestSetting(OpenpilotTestCase):
  def test_choices(self):
    board = notices.Notices(Params())
    chime = next(source for _, source in board.sources if isinstance(source, SpeedChime))
    default = features.BY_PARAM["WhiskersSpeedChime"].default
    assert abs(chime.margin - default * MPH) < 1e-6
    for chosen, margin in ((5, 5), (10, 10), (7, default), (0, 0)):
      Params().put("WhiskersSpeedChime", chosen, block=True)
      board.read_settings(Params())
      assert abs(chime.margin - margin * MPH) < 1e-6 and board.on["WhiskersSpeedChime"] == bool(margin), chosen


if __name__ == "__main__":
  unittest.main()
