"""Whether the car has been driven since it was switched on, with real messages, and the screen that goes by it."""
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("RAYLIB_BACKEND", "headless")  # before raylib is imported: without a display it would crash the worker

from opendbc.car.car_helpers import interfaces
from opendbc.car.mock.values import CAR as MOCK
from openpilot.cereal import messaging
from openpilot.common.basedir import BASEDIR
from openpilot.common.params import ParamKeyFlag, Params
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers import destination, drive_start
from openpilot.selfdrive.ui.whiskers.drive_start import DRIVEN, FORWARD, PARAM, PULL_AWAY_SPEED, PULL_AWAY_TIME, SURE_SPEED, DriveLatch, DriveStart
from openpilot.whiskers import features, safe_start
from openpilot.whiskers.tests.test_dm_off import sonata_cp

FRAME = 0.05  # s
GEARS = ("unknown", "park", "drive", "neutral", "reverse", "sport", "low", "brake", "eco", "manumatic")


class TestLatch(unittest.TestCase):
  def after(self, seconds: float, speed: float | None, gear: str, engaged: bool = False, gps: float = 0.0) -> bool:
    latch = DriveLatch()
    for frame in range(round(seconds / FRAME) + 1):
      latch.update(100 + frame * FRAME, speed, gear, engaged, gps)
    return latch.driving

  def test_pulling_away(self):
    for gear in GEARS:
      assert self.after(PULL_AWAY_TIME + 0.01, PULL_AWAY_SPEED, gear) == (gear in FORWARD), gear
      assert not self.after(60, PULL_AWAY_SPEED - 0.05, gear), f"creeping in {gear}"
      assert self.after(0, SURE_SPEED, gear) == (gear != "reverse"), gear
    assert not self.after(PULL_AWAY_TIME - FRAME, PULL_AWAY_SPEED, "drive"), "it has to last"

  def test_the_time_starts_again(self):
    latch = DriveLatch()
    for frame in range(200):  # faster than creeping, but never for long
      latch.update(frame * FRAME, 2.4 if frame % 9 else 1.0, "drive", False)
    assert not latch.driving

  def test_engaged_and_gps(self):
    assert self.after(0, 0.0, "drive", engaged=True) and self.after(0, None, "unknown", engaged=True)
    assert self.after(0, None, "unknown", gps=SURE_SPEED) and not self.after(60, None, "unknown", gps=SURE_SPEED - 0.1)
    assert not self.after(60, 0.0, "park", gps=30.0), "the car says that it stands"

  def test_nothing_undoes_it(self):
    latch = DriveLatch()
    latch.update(0, SURE_SPEED, "drive", False)
    for frame, gear in enumerate(GEARS * 100):
      assert latch.update(frame, 0.0, gear, False)
    assert latch.update(5000, None, "unknown", False)
    latch.reset()
    assert not latch.driving


class TestDriveStart(OpenpilotTestCase):
  """The whole way from the messages, through the ui_state that the screen really uses. Only the clock is the test's."""

  def setUp(self):
    super().setUp()
    self.params, self.now = Params(), 1000.0
    kept = {name: getattr(ui_state, name) for name in ("sm", "started", "ignition", "panda_type", "navigation_enabled", "nav_destination_set", "CP")}
    self.addCleanup(lambda: [setattr(ui_state, name, value) for name, value in kept.items()])
    self.enterContext(mock.patch.object(drive_start.cloudlog, "exception", side_effect=AssertionError))
    self.restart_ui()

  def restart_ui(self) -> None:
    ui_state.sm = messaging.SubMaster(ui_state.sm.services)
    ui_state.started = ui_state.ignition = False
    ui_state.panda_type = messaging.new_message("pandaStates", 1).pandaStates[0].pandaType
    ui_state.navigation_enabled = True
    self.drive = DriveStart(self.params)

  def run_for(self, seconds: float, *, gear="park", speed=0.0, ignition=True, car=True, valid=True, engaged=None, gps=None, CP=None) -> bool:
    """The messages of that many seconds. Whether the screen still asks where to go after them."""
    for _ in range(max(1, round(seconds / FRAME))):
      self.now += FRAME
      device, pandas = messaging.new_message("deviceState", valid=True), messaging.new_message("pandaStates", 1, valid=True)
      device.deviceState.started = ignition
      pandas.pandaStates[0].pandaType, pandas.pandaStates[0].ignitionLine = "tres", ignition
      messages = [device, pandas]
      if car and ignition:
        m = messaging.new_message("carState", valid=valid)
        m.carState.vEgo, m.carState.gearShifter, m.carState.standstill = speed, gear, speed == 0
        messages.append(m)
      if CP is not None:
        m = messaging.new_message("carParams", valid=True)
        m.carParams = CP
        messages.append(m)
      if engaged is not None:
        m = messaging.new_message("selfdriveState", valid=True)
        m.selfdriveState.enabled = engaged
        messages.append(m)
      if gps is not None:
        m = messaging.new_message("gpsLocationExternal", valid=True)
        m.gpsLocationExternal.hasFix, m.gpsLocationExternal.speed = True, gps
        messages.append(m)
      with mock.patch("time.monotonic", lambda: self.now):
        ui_state.sm.update_msgs(self.now, [m.as_reader() for m in messages])
        ui_state._update_state()
        self.drive.update()
    return self.drive.parked

  def wait_until_stored(self) -> None:
    """The param is written on a thread, so that no frame waits for the disk."""
    deadline = time.monotonic() + 10
    while not self.params.get_bool(DRIVEN):
      assert time.monotonic() < deadline, "it was never stored"
      time.sleep(0.01)

  def switch_on(self) -> None:
    self.run_for(1, ignition=False)
    assert self.run_for(1), "just switched on"

  def test_park(self):
    self.switch_on()
    assert self.run_for(300)
    assert not self.params.get_bool(DRIVEN)

  def test_backing_out_then_driving(self):
    self.switch_on()
    for speed in (0.5, 1.5, 3.0, 6.0):
      assert self.run_for(5, gear="reverse", speed=speed), "backing out is not driving off"
    assert self.run_for(2, gear="neutral", speed=3.0)
    assert self.run_for(2, gear="drive"), "stopped, and in drive"
    assert not self.run_for(PULL_AWAY_TIME + 2 * FRAME, gear="drive", speed=2.5)

  def test_creeping(self):
    self.switch_on()
    assert self.run_for(60, gear="drive", speed=1.5)
    assert self.run_for(0.3, gear="drive", speed=2.5), "not long enough yet"
    assert self.run_for(5, gear="drive", speed=0.4)

  def test_it_lasts_until_the_car_is_off(self):
    self.switch_on()
    assert not self.run_for(1, gear="drive", speed=8.0)
    self.wait_until_stored()
    for gear in ("drive", "park", "reverse", "neutral"):
      assert not self.run_for(120, gear=gear), f"standing in {gear}"
    assert not self.run_for(10, car=False), "no car data for a while"
    self.run_for(1, ignition=False)
    assert not self.params.get_bool(DRIVEN)
    assert self.run_for(1), "and the next time it asks again"

  def test_the_last_drives_data(self):
    self.switch_on()
    self.run_for(1, gear="drive", speed=20.0, engaged=True)
    self.run_for(FRAME, ignition=False)
    assert ui_state.sm["carState"].vEgo == 20.0 and ui_state.sm["selfdriveState"].enabled
    ui_state.sm.recv_time["carState"] = ui_state.sm.recv_time["selfdriveState"] = self.now + 1000  # as if it still counted as alive
    assert self.run_for(5, car=False), "nothing of it counts"
    assert ui_state.sm.alive["carState"] and ui_state.sm.alive["selfdriveState"]

  def test_the_ui_restarts_at_a_light(self):
    self.switch_on()
    self.run_for(1, gear="drive", speed=8.0)
    self.wait_until_stored()
    self.restart_ui()
    assert not self.run_for(5, gear="drive"), "the car was driven before"
    self.run_for(1, ignition=False)
    assert self.run_for(1)

  def test_the_ui_restarts_before_driving(self):
    self.switch_on()
    self.restart_ui()
    assert self.run_for(5)

  def test_a_start_that_only_this_process_saw(self):
    """A param from the last drive that manager didn't clear yet."""
    self.run_for(1, ignition=False)
    self.params.put_bool(DRIVEN, True, block=True)
    assert self.run_for(1) and not self.params.get_bool(DRIVEN)

  def test_manager_clears_it(self):
    for flag in (ParamKeyFlag.CLEAR_ON_IGNITION_ON, ParamKeyFlag.CLEAR_ON_MANAGER_START):
      self.params.put_bool(DRIVEN, True, block=True)
      self.params.clear_all(flag)
      assert self.params.get(DRIVEN) is None

  def test_no_car_data(self):
    self.switch_on()
    assert self.run_for(30, car=False)
    assert self.run_for(5, car=False, gps=2.0), "GPS wanders"
    assert not self.run_for(1, car=False, gps=8.0)

  def test_a_car_that_openpilot_doesnt_know(self):
    self.switch_on()
    CP = interfaces[MOCK.MOCK].get_non_essential_params(MOCK.MOCK)
    assert self.run_for(5, CP=CP)
    assert not self.run_for(1, CP=CP, gps=8.0), "its carState says 0 all the time"

  def test_gps_doesnt_overrule_the_car(self):
    self.switch_on()
    assert self.run_for(10, CP=sonata_cp(), gps=8.0)

  def test_invalid_car_data(self):
    self.switch_on()
    assert self.run_for(5, gear="drive", speed=20.0, valid=False)

  def test_engaging_at_a_standstill(self):
    self.switch_on()
    assert self.run_for(1, gear="drive", engaged=False)
    assert not self.run_for(0.2, gear="drive", engaged=True)

  def test_the_setting_and_navigation(self):
    self.switch_on()
    self.params.put_bool(PARAM, False, block=True)
    assert not self.run_for(2)
    self.params.put_bool(PARAM, True, block=True)
    assert self.run_for(2)
    ui_state.navigation_enabled = False
    assert not self.run_for(1)

  def test_turned_on_in_the_middle_of_a_drive(self):
    self.params.put_bool(PARAM, False, block=True)
    self.run_for(1, ignition=False)
    self.run_for(2, gear="drive", speed=8.0)
    self.params.put_bool(PARAM, True, block=True)
    assert not self.run_for(5, gear="drive"), "the car has been driven, wanted or not"

  def test_a_failure_stays_here(self):
    self.switch_on()
    with mock.patch.object(drive_start.cloudlog, "exception") as log, mock.patch.object(DriveLatch, "update", side_effect=RuntimeError):
      assert not self.run_for(1), "then it is today's screen"
      assert log.call_count == 1

  def test_typing(self):
    self.switch_on()
    assert destination.may_type()
    self.run_for(0.2, gear="reverse", speed=0.6)
    assert not destination.may_type()
    self.run_for(0.2)
    assert destination.may_type()
    self.run_for(0.5, car=False, gps=8.0)
    with mock.patch("time.monotonic", lambda: self.now):
      assert not destination.may_type(), "moving, by GPS"

  def test_on_by_default(self):
    assert features.on(self.params, PARAM)

  def test_safe_start(self):
    """After three failed starts it is as it was installed, like every feature, and what was set is kept for the button on the home screen."""
    self.params.put_bool(PARAM, False, block=True)
    self.params.put_bool(DRIVEN, True, block=True)
    assert PARAM in safe_start.standard_settings(self.params, safe_start.LIMIT)
    assert self.params.get_bool(PARAM) and self.params.get_bool(DRIVEN), "whether the car was driven is no setting"
    assert PARAM in safe_start.restore(self.params) and not self.params.get_bool(PARAM)


class TestPage(unittest.TestCase):
  def test_page(self):
    """In its own process: the screen's size and the messages' prefix are fixed when the UI is imported."""
    with OpenpilotPrefix():
      env = os.environ | {"RAYLIB_BACKEND": "headless", "BIG": "1", "OFFSCREEN": "1", "SCALE": "1"}
      run = subprocess.run([sys.executable, "-m", "unittest", "-v", "openpilot.whiskers.tests.start_page"], env=env, cwd=BASEDIR, capture_output=True,
                           text=True, timeout=300)
    print("\n".join(line for line in run.stderr.splitlines() if line.endswith(("ok", "FAIL", "ERROR")) or line.startswith("Ran ")))
    assert run.returncode == 0, run.stderr[-6000:]
    assert "Ran 0 tests" not in run.stderr

  def test_the_preview_is_always_a_drive(self):
    text = (Path(BASEDIR) / "openpilot/selfdrive/ui/whiskers/drive_preview.py").read_text(encoding="utf-8")
    assert "drive_start" not in text and "    super().__init__()\n    self.set_enabled(False)" in text


if __name__ == "__main__":
  unittest.main()
