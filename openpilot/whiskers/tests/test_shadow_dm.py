"""Shadow driver monitoring: the same model and policy as the real one, but only for the log."""
import os
import subprocess
import unittest
from unittest import mock

import openpilot.cereal.messaging as messaging
from openpilot.cereal import log
from openpilot.common.basedir import BASEDIR
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.monitoring.policy import DriverMonitoring
from openpilot.selfdrive.monitoring.test_monitoring import make_msg
from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD
from openpilot.whiskers import dm, policy
from openpilot.whiskers.tests.test_dm_off import DM_EVENTS, sonata_cp

AlertLevel = log.DriverMonitoringState.AlertLevel
LOCKOUTS = ("DriverLockoutCount", "DriverTooDistracted")


class DriveSM(dict):
  """An engaged drive at 25 m/s, with the driver's face as given."""

  def __init__(self, face, shadow: bool):
    super().__init__({service: getattr(messaging.new_message(service), service) for service in dm.INPUTS})
    self["selfdriveState"].enabled = True
    self["carState"].vEgo = 25.0
    self["extrinsicsCalibration"].rpyCalib = [0.0, 0.0, 0.0]
    self["modelV2"].meta.disengagePredictions.brakeDisengageProbs = [0.0]
    self["driverStateV2"] = log.DriverStateV2.new_message() if shadow else face
    self[dm.SHADOW_INPUT] = face
    self.alive = self.valid = dict.fromkeys((*dm.INPUTS, "driverStateV2", dm.SHADOW_INPUT), True)
    self.updated = {"driverStateV2": not shadow, dm.SHADOW_INPUT: shadow}
    self.recv_frame = dict.fromkeys(self.alive, 1)


class TestShadow(OpenpilotTestCase):
  def setup_method(self):
    os.environ.pop("WHISKERS_DM", None)
    self.params = Params()
    self.params.put("WhiskersDrivingModel", "stock", block=True)

  def test_only_when_asked_for(self):
    assert not policy.shadow_dm_enabled()
    self.params.put_bool("WhiskersShadowDm", True, block=True)
    assert policy.shadow_dm_enabled()
    self.params.put_bool("WhiskersDriverMonitoring", True, block=True)
    assert not policy.shadow_dm_enabled(), "the real one is on"
    self.params.put_bool("WhiskersDriverMonitoring", False, block=True)
    self.params.put("WhiskersDrivingModel", "auto", block=True)
    assert not policy.shadow_dm_enabled(), "the GPU has no time for it next to the route model"

  def test_same_as_the_real_one_and_without_effect(self):
    """A driver who looks away for a minute: what the shadow writes down is what driver monitoring says, and the car hears nothing of it."""
    real, shadow, neutral = DriverMonitoring(params=dm.NoMemory()), dm.ShadowDriverMonitoring(self.params), dm.NeutralDriverMonitoring(self.params)
    levels = set()
    for i in range(20 * 60):
      face = make_msg(True, distracted=i > 100)
      real.run_step(DriveSM(face, shadow=False))
      sm = DriveSM(face, shadow=True)
      logged = shadow.step(sm)
      assert logged is not None and logged.which() == dm.SHADOW_OUTPUT and logged.valid
      assert logged.whiskersShadowMonitoringState.to_dict() == real.get_state_packet().driverMonitoringState.to_dict()
      levels.add(str(logged.whiskersShadowMonitoringState.alertLevel))
      state = neutral.step(sm).driverMonitoringState
      assert state.to_dict() == dm.neutral_state_packet().driverMonitoringState.to_dict()
    assert levels == {"none", "one", "two", "three"}
    assert logged is not None and logged.whiskersShadowMonitoringState.lockout
    assert all(self.params.get(key) is None for key in LOCKOUTS), "the real one, turned on later, would start with a lockout"

  def test_no_input(self):
    shadow = dm.ShadowDriverMonitoring(self.params)
    sm = DriveSM(make_msg(True), shadow=True)
    sm.updated[dm.SHADOW_INPUT] = False
    assert shadow.step(sm) is None
    sm.updated[dm.SHADOW_INPUT], sm.valid = True, sm.valid | {"modelV2": False}
    out = shadow.step(sm)
    assert out is not None and not out.valid

  def test_failure_stays_inside(self):
    """dmonitoringd is needed to drive."""
    shadow = dm.ShadowDriverMonitoring(self.params)
    with mock.patch.object(shadow.policy, "run_step", side_effect=ValueError("test")):
      assert shadow.step(DriveSM(make_msg(True), shadow=True)) is None and shadow.failed
    assert shadow.step(DriveSM(make_msg(True), shadow=True)) is None

  def test_model_output(self):
    """dmonitoringmodeld's output goes to one place: the real service with driver monitoring on, and for the camera preview."""
    def service() -> str:
      msg = messaging.new_message("driverStateV2", valid=True)
      msg.driverStateV2.frameId = 7
      name, out = dm.DriverStateOutput(self.params).route(msg)
      assert getattr(out, name).frameId == 7 and out.valid and out.logMonoTime == msg.logMonoTime and out.which() == name
      return name
    assert service() == "driverStateV2"
    self.params.put_bool("WhiskersShadowDm", True, block=True)
    assert service() == dm.SHADOW_INPUT
    self.params.put_bool("IsDriverViewEnabled", True, block=True)
    assert service() == "driverStateV2"
    self.params.put_bool("IsDriverViewEnabled", False, block=True)
    self.params.put_bool("WhiskersDriverMonitoring", True, block=True)
    assert service() == "driverStateV2"

  def _events_without(self, *processes: str) -> set:
    selfdrived = SelfdriveD(CP=sonata_cp())
    selfdrived.initialized = True
    msg = messaging.new_message("managerState")
    msg.managerState.processes = [{"name": name, "running": False, "shouldBeRunning": True} for name in processes]
    selfdrived.sm.data["managerState"] = msg.managerState
    selfdrived.sm.recv_frame["managerState"] = 1
    selfdrived.update_events(messaging.new_message("carState").carState)
    return set(selfdrived.events.names)

  def test_drive_goes_on_without_the_recorders(self):
    not_running = log.OnroadEvent.EventName.processNotRunning
    assert not_running in self._events_without("plannerd"), "control"
    self.params.put_bool("WhiskersShadowDm", True, block=True)
    assert not_running not in self._events_without("researchd", "dmonitoringmodeld")
    self.params.put_bool("WhiskersDriverMonitoring", True, block=True)
    assert not_running in self._events_without("dmonitoringmodeld"), "with driver monitoring on it is needed"
    assert not DM_EVENTS & self._events_without("researchd")


class TestNobodyReadsIt(unittest.TestCase):
  def test_users(self):
    """Only the log gets the shadow's messages and the recorder's. A new reader has to be looked at: could it change how the car drives?"""
    names = "whiskersShadowDriverState|whiskersShadowMonitoringState|whiskersDriveMode|whiskersFactoryAeb|whiskersMark"
    command = ["git", "grep", "--untracked", "-lE", names, "--", "openpilot/*.py", "openpilot/*.cc", "openpilot/*.h"]
    files = subprocess.run(command, cwd=BASEDIR, capture_output=True, text=True).stdout.split()
    writers = {"openpilot/cereal/services.py", "openpilot/selfdrive/modeld/dmonitoringmodeld.py", "openpilot/whiskers/dm.py", "openpilot/whiskers/researchd.py",
               "openpilot/whiskers/factory_aeb.py"}
    found = {f for f in files if "/tests/" not in f and not f.startswith("openpilot/tools/")}
    assert found == writers, sorted(found ^ writers)


if __name__ == "__main__":
  unittest.main()
