"""The message that there is no GPS, or no map (whiskers/no_gps.py)."""
import unittest

import openpilot.cereal.messaging as messaging
from openpilot.common.test import OpenpilotTestCase
from openpilot.whiskers import notices
from openpilot.whiskers.no_gps import LOST, NEVER_YET, NoGps


class TestNoGps(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.source, self.shown, self.text = NoGps(), "", ""
    self.sm = messaging.SubMaster(['gpsLocation', 'whiskersMapInfo', 'managerState'])
    self.manager(("qcomgpsd", True), ("ubloxd", False), ("mapinfod", True))

  def manager(self, *processes):
    msg = messaging.new_message('managerState')
    msg.managerState.processes = [{"name": name, "shouldBeRunning": wanted, "running": False} for name, wanted in processes]
    self.sm.data['managerState'] = msg.as_reader().managerState

  def drive(self, seconds, gps=True, fix=True, map_there=True, speed=12.0, covered=False) -> float:
    """Seconds that it was on the screen"""
    msg = messaging.new_message('gpsLocation')
    msg.gpsLocation.hasFix = fix
    self.sm.data['gpsLocation'] = msg.as_reader().gpsLocation
    self.sm.alive['gpsLocation'], self.sm.alive['whiskersMapInfo'] = gps, map_there
    CS = messaging.new_message('carState').carState
    CS.vEgo = speed
    on = 0
    for _ in range(round(seconds * 100)):
      alert = self.source.update(self.sm, CS, True, self.shown, False)
      self.text = alert.alert_text_1 if alert is not None else self.text
      self.shown = alert.alert_type if alert is not None and not covered else ""
      on += bool(self.shown)
    return on / 100

  def test_a_drive_without_gps(self):
    """2026-12-30: the modem was stuck, not one message in 45 minutes"""
    assert self.drive(600, gps=False, speed=0.0) == 0, "parked, in a garage"
    assert self.drive(NEVER_YET - 1, gps=False) == 0
    assert abs(self.drive(60, gps=False) - 6) < 0.1 and self.text == "No GPS"
    assert self.drive(2700, gps=False) == 0, "once"

  def test_a_receiver_without_a_position(self):
    assert abs(self.drive(NEVER_YET + 10, fix=False) - 6) < 0.1 and self.text == "No GPS"

  def test_it_waits_for_its_turn(self):
    assert self.drive(NEVER_YET + 60, gps=False, covered=True) == 0 and abs(self.drive(60, gps=False) - 6) < 0.1

  def test_a_drive_with_gps(self):
    assert self.drive(3600) == 0

  def test_a_tunnel(self):
    self.drive(60)
    assert self.drive(LOST - 5, gps=False) == 0 and self.drive(60) == 0
    assert abs(self.drive(LOST + 60, gps=False) - 6) < 0.1 and self.text == "GPS Lost"
    self.drive(60)
    assert self.drive(LOST + 60, gps=False) == 0, "once"

  def test_the_map_is_gone(self):
    self.drive(60)
    assert abs(self.drive(60, map_there=False) - 6) < 0.1 and self.text == "The Map Stopped Working"
    assert self.drive(600, map_there=False) == 0

  def test_where_there_is_no_gps_and_no_map(self):
    """A replay or a simulation: openpilot's recorded drives said that the map had stopped working"""
    for processes in ((), (("qcomgpsd", False), ("mapinfod", False)), (("modeld", True),)):
      self.manager(*processes)
      assert self.drive(300, gps=False, map_there=False) == 0, processes
    self.manager(("mapinfod", True))
    assert self.drive(10, gps=False, map_there=False) > 5 and self.text == "The Map Stopped Working"

  def test_it_is_a_notice(self):
    assert ("WhiskersMapInfo", NoGps) in notices.SOURCES
    assert 'gpsLocation' not in notices.SERVICES and 'whiskersMapInfo' in notices.SERVICES, "selfdrived has the GPS that the car uses"


if __name__ == "__main__":
  unittest.main()
