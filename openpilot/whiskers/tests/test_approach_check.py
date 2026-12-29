"""approach_check.py on made-up recordings: real messages through the real planners. Recordings of real drives stay out of the repository."""
import math
import unittest

import numpy as np

from openpilot.cereal import log, messaging
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.tools.whiskers.approach_check import Frame, drives, missed_stops, moments, replay, report
from openpilot.tools.whiskers.lead_scenarios import sonata
from openpilot.whiskers.features import FEATURES

T = np.array(ModelConstants.T_IDXS)


def recording(line: float | None, seconds: float, v: float = 15.0, engaged: bool = True, settings: dict | None = None, rolls: float = 1.5):
  """A drive at this speed whose model plans to slow down evenly for a line this many m ahead, roll over it, and go on, and asks for too little until late"""
  stamp = 10 ** 9
  start = messaging.new_message('initData')
  start.initData.init('params').init('entries', len(settings or {}))
  for entry, (key, value) in zip(start.initData.params.entries, (settings or {}).items(), strict=True):
    entry.key, entry.value = key, value
  CP = messaging.new_message('carParams')
  CP.carParams = sonata()
  out, x = [start, CP], 0.0
  for _ in range(round(seconds / DT_MDL)):
    stamp += round(DT_MDL * 1e9)
    left = math.inf if line is None else line - x
    msgs = {s: messaging.new_message(s, valid=True) for s in ('carState', 'controlsState', 'radarState', 'selfdriveState', 'vehicleParameters', 'modelV2')}
    msgs['carState'].carState.vEgo, msgs['carState'].carState.vCruise = v, 15.0 * 3.6
    msgs['controlsState'].controlsState.longControlState = 'pid' if engaged else 'off'
    model = msgs['modelV2'].modelV2
    model.init('leadsV3', 3)
    a = max((v ** 2 - rolls ** 2) / (2 * left), 0.0) if 0.0 < left < 90.0 else 0.0
    speeds = np.maximum(v - a * T, min(v, rolls))
    model.velocity.x, model.velocity.t = speeds.tolist(), T.tolist()
    model.position.x = np.concatenate(([0.0], np.cumsum(np.diff(T) * (speeds[1:] + speeds[:-1]) / 2))).tolist()
    model.position.t, model.orientationRate.z = T.tolist(), [0.0] * len(T)
    model.action.desiredAcceleration = wanted = -0.2 if left > 40.0 else -a if left > 0.0 else 0.5
    if line is None:
      wanted = model.action.desiredAcceleration = 0.0
    for m in msgs.values():
      m.logMonoTime = stamp
      out.append(m)
    v = max(v + (wanted if line is not None and left < 90.0 else 0.0) * DT_MDL, 0.0)
    x += v * DT_MDL
  return [log.Event.from_bytes(m.to_bytes()).__enter__() for m in out]


def with_plans(messages: list, change: float = 0.0) -> list:
  """The recorded plans, as the version without the rule made them"""
  frames, out = {round(f.t * 1e9): f for f in replay(messages)}, []
  for m in messages:
    out.append(m)
    if m.which() == 'modelV2':
      plan = messaging.new_message('longitudinalPlan', valid=True)
      plan.logMonoTime, plan.longitudinalPlan.modelMonoTime = m.logMonoTime + 1, m.logMonoTime
      plan.longitudinalPlan.aTarget = frames[min(frames, key=lambda t: abs(t - m.logMonoTime))].without + change
      out.append(plan.as_reader())
  return out


class TestReplay(OpenpilotTestCase):
  def test_a_rolled_stop(self):
    messages = with_plans(recording(120.0, 14.0))
    frames = replay(messages)
    found = moments(frames)
    assert found and any("stop" in m.reasons for m in found) and not any(m.needless for m in found), found
    assert found[0].v > 13.0 and found[0].hardest < -1.0 and found[0].without > -0.5, "starts while the plan asks for next to nothing"
    assert all(f.asked <= f.without + 0.02 for f in frames if f.reason != "nothing")
    assert not missed_stops(frames)
    lines = report("x", frames)
    assert "100.0%" in lines[0] and "0 of them for nothing" in lines[-1] and "0 stops not seen" in lines[-1], lines

  def test_another_version_shows(self):
    frames = replay(with_plans(recording(None, 5.0), change=0.3))
    assert " 0.0%" in report("x", frames)[0]

  def test_clear_road_and_not_engaged(self):
    assert not moments(replay(recording(None, 5.0)))
    frames = replay(recording(120.0, 14.0, engaged=False))
    assert not moments(frames) and "nothing to compare" in report("x", frames)[0]

  def test_the_drives_own_settings(self):
    """Those that it recorded, but not the rule's: a drive from before it doesn't turn it off."""
    replay(recording(None, 0.5, settings={"WhiskersLongFollow": b"0", "WhiskersFullStop": b"0", "WhiskersNoLongerThere": b"1"}))
    params = Params()
    assert not params.get_bool("WhiskersLongFollow") and params.get_bool("WhiskersFullStop") and not params.get_bool("WhiskersKeepSpeed")
    replay(recording(None, 0.5), speed=True)
    replay(recording(None, 0.5, settings={"WhiskersLongFollow": b"1"}), speed=True)
    assert params.get_bool("WhiskersLongFollow") and params.get_bool("WhiskersKeepSpeed")
    assert {"WhiskersLongFollow", "WhiskersFullStop"} <= {feature.param for feature in FEATURES}


class TestReport(OpenpilotTestCase):
  @staticmethod
  def frames(speeds: list[float], **kwargs) -> list[Frame]:
    return [Frame(**{"t": i * DT_MDL, "v": v, "engaged": True, "gas": False, "brake": False, "lead": False, "sideways": 0.0, "without": 0.0,
                     "asked": 0.0} | kwargs) for i, v in enumerate(speeds)]

  def test_needless(self):
    frames = self.frames([15.0] * 200)
    for f in frames[20:40]:
      f.asked, f.reason = -0.8, "even"
    found, = moments(frames)
    assert found.needless and "NOTHING CAME OF IT" in str(found)
    for f in frames[60:]:
      f.sideways = 2.5
    assert not moments(frames)[0].needless, "there was a curve"
    for f in frames[60:]:
      f.sideways, f.v = 0.0, 9.0
    assert not moments(frames)[0].needless, "the car did slow down"

  def test_moments_are_counted_once(self):
    frames = self.frames([15.0] * 400)
    for i in (*range(20, 40), *range(50, 60), *range(200, 210)):
      frames[i].asked, frames[i].reason = -0.8, "curve"
    assert [round(m.start) for m in moments(frames)] == [1, 10]

  def test_a_stop_it_did_not_see(self):
    speeds = [12.0] * 100 + list(np.linspace(12.0, 0.0, 100)) + [0.0, 1.2] * 50 + [12.0] * 20
    assert len(missed_stops(self.frames(speeds, brake=True))) == 1, "once, however the car rocks"
    lines = report("x", self.frames(speeds, recorded=0.0))
    assert "A STOP IT DIDN'T SEE, all the way to it" in "\n".join(lines) and "1 stops not seen" in lines[-1]
    for reason in ({"lead": True}, {"stopping": True}, {"engaged": False}):
      assert not missed_stops(self.frames(speeds, **reason)), reason
    assert not missed_stops(self.frames([3.0] * 100 + [0.5] * 50)), "never fast: a parking lot"

  def test_the_driver_was_first(self):
    speeds = [12.0] * 100 + list(np.linspace(12.0, 0.0, 100)) + [0.0] * 20
    frames = self.frames(speeds, recorded=0.0)
    for f in frames[100:]:
      f.engaged, f.brake = False, True
    lines = report("x", frames)
    assert "until the driver took over 30 m before it, at 27 mph" in lines[1] and "1 stops not seen" in lines[-1], lines
    for reason in ("curve", "even"):
      for f in frames[90:100]:
        f.reason, f.asked = reason, -0.5
      assert ("1 stops not seen" in report("x", frames)[-1]) == (reason == "curve"), "a bend says nothing about a stop"
    lines = report("x", frames)
    assert "slowing down (even), not yet for a stop" in lines[-2] and "0 stops not seen" in lines[-1], lines

  def test_files(self):
    files = [f"/data/media/0/realdata/0000000{r}--ab12--{n}/rlog.zst" for r, n in ((7, 10), (7, 9), (8, 0))]
    assert drives([*files, "some.rlog"]) == {"00000007--ab12": [files[1], files[0]], "00000008--ab12": [files[2]], "some.rlog": ["some.rlog"]}


if __name__ == "__main__":
  unittest.main()
