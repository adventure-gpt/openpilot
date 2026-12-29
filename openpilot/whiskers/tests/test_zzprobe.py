"""Temporary: the warning right after a chime, over and over, on a busy computer. Says everything when it is missing."""
# ruff: noqa: E501
import multiprocessing as mp
import time
import unittest
import warnings

import numpy as np

from openpilot.whiskers.tests import test_chimes as tc


def one(style, sd_class, speaker, submaster):
  """TestFromSelfdrived.drive for this case, with everything written down"""
  from unittest.mock import MagicMock
  tc.choose(style)
  sd = sd_class(CP=tc.long_cp())
  sd.initialized, sd.pm = True, MagicMock()
  sd.state_machine.state = tc.State.disabled
  soundd, sm = speaker(), submaster(['selfdriveState'])
  soundd.current_volume = 0.5
  heard, told = [], []
  for frame in range(210):
    CS = tc.car_state()
    sd.sm.frame = frame
    sd.events.clear()
    if frame == 0:
      sd.events.add(tc.EventName.buttonEnable)
    if frame >= 10:
      sd.events.add(tc.EventName.steerUnavailable)
    sd.enabled, sd.active = sd.state_machine.update(sd.events)
    sd.update_alerts(CS)
    sd.publish_selfdriveState(CS)
    sd.CS_prev = CS
    if frame % 5 == 0:
      sent = [call.args[1] for call in sd.pm.send.call_args_list if call.args[0] == 'selfdriveState']
      sm.update_msgs(frame * tc.DT_CTRL, [sent[-1].as_reader()])
      soundd.get_audible_alert(sm)
      sd.pm.reset_mock()
      s = sm['selfdriveState']
      told.append((frame, str(s.alertSound), str(s.alertType), str(s.state), str(soundd.current_alert), str(soundd.current_sound), soundd.chime_gain, soundd.current_volume,
                   soundd.current_sound_frame, sm.updated['selfdriveState'], soundd.pending_stop))
    block = np.zeros((tc.STEP, 1), dtype=np.float32)
    soundd.callback(block, tc.STEP, None, None)
    heard.append(block[:, 0].copy())
  warned = np.concatenate(heard[10:])
  return bool(warned[-tc.SECOND:].any()), float(np.abs(warned).max()), told


class Loop(tc.OpenpilotTestCase):
  def test(self):
    from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD
    end, n, peaks = time.monotonic() + 420, 0, set()
    while time.monotonic() < end:
      for style in tc.STYLES:
        any_, peak, told = one(style, SelfdriveD, tc.Soundd, tc.messaging.SubMaster)
        n += 1
        peaks.add(round(peak, 5))
        if not any_ or peak <= 0.45:
          print("PROBE MISSING", style, n, any_, peak, flush=True)
          for line in told:
            print("PROBE  ", line, flush=True)
    print("PROBE done", n, "peaks", sorted(peaks), flush=True)


def work(_):
  warnings.simplefilter("error")
  result = unittest.TestResult()
  Loop("test").run(result)
  for _test, text in result.errors + result.failures:
    print("PROBE ERROR", text, flush=True)


class TestProbe(unittest.TestCase):
  def test_many(self):
    with mp.get_context("spawn").Pool(6) as pool:
      pool.map(work, range(6))
