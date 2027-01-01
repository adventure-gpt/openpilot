"""A late deviceState or managerState alone doesn't switch WhiskersPilot off: late_status.py, in the real selfdrived. And hardwared doesn't wait for the disk."""
import threading
import time
from unittest import mock

from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.selfdrived.events import ET, EventName
from openpilot.whiskers import notices
from openpilot.whiskers.late_status import PATIENCE, SERVICES, LateStatus, needed

COMM = {EventName.commIssue, EventName.commIssueAvgFreq}


class TestLateStatus(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD
    from openpilot.whiskers.tests.test_dm_off import sonata_cp
    self.sd = SelfdriveD(CP=sonata_cp())
    self.sd.initialized = self.sd.enabled = True
    self.sm = self.sd.sm
    self.sm.frame = 10000
    for s in self.sm.data:
      self.on_time(s)

  def on_time(self, s: str) -> None:
    self.sm.seen[s] = self.sm.alive[s] = self.sm.freq_ok[s] = self.sm.valid[s] = True
    self.sm.recv_frame[s] = self.sm.frame

  def late(self, s: str, seconds: float) -> None:
    self.sm.alive[s] = self.sm.freq_ok[s] = False
    self.sm.recv_frame[s] = self.sm.frame - round(seconds / DT_CTRL)

  def events(self) -> set:
    CS = messaging.new_message('carState').carState
    CS.canValid = True
    self.sd.update_events(CS)
    found = COMM & set(self.sd.events.names)
    assert not found or (self.sd.events.contains(ET.SOFT_DISABLE) and self.sd.events.contains(ET.NO_ENTRY))
    return found

  def test_a_stalled_disk(self):
    assert not self.events()
    for services in (SERVICES[:1], SERVICES[1:], SERVICES):
      for seconds, off in ((6.8, False), (8.4, False), (PATIENCE - 0.1, False), (PATIENCE + 0.1, True), (60.0, True)):
        for s in services:
          self.late(s, seconds)
        assert bool(self.events()) == off, (services, seconds)
      for s in services:  # it is back, and its average rate isn't yet
        self.on_time(s)
        self.sm.freq_ok[s] = False
      assert not self.events()
      for s in services:
        self.on_time(s)

  def test_every_other_service_as_before(self):
    checked = [s for s in self.sm.data if s not in SERVICES and s not in self.sm.ignore_alive]
    assert {'modelV2', 'pandaStates', 'longitudinalPlan', 'radarState', 'controlsState', 'deviceMotion'} <= set(checked), checked
    for with_status in (False, True):
      if with_status:
        self.late('deviceState', 7.0)
      for s in checked:
        for broken in (self.sm.alive, self.sm.valid, self.sm.freq_ok):
          if broken is self.sm.freq_ok and not self.sm._check_avg_freq(s):
            continue
          broken[s] = False
          assert not self.sm.all_checks(needed(self.sm)), s
          # the loop asks for it in the same way. Some of these have an event of their own, which comes first
          assert self.events() or self.sd.events.contains(ET.SOFT_DISABLE), s
          broken[s] = True

  def test_invalid_or_never_seen_is_not_late(self):
    for s in SERVICES:
      self.late(s, 1.0)
      self.sm.valid[s] = False
      assert self.events(), s
      self.on_time(s)
      self.late(s, 1.0)
      self.sm.seen[s] = False
      assert self.events(), s
      self.on_time(s)

  def test_the_note(self):
    source = LateStatus()
    assert source.update(self.sm, None, True, "", False) is None
    self.late('deviceState', 7.0)
    alert = source.update(self.sm, None, True, "", False)
    assert alert is not None and ET.WARNING in alert.alert_type
    assert source.update(self.sm, None, False, "", False) is None
    self.on_time('deviceState')
    self.sm.freq_ok['deviceState'] = False
    assert source.update(self.sm, None, True, "", False) is None, "it is back"
    assert ("", LateStatus) in notices.SOURCES


class TestHardwared(OpenpilotTestCase):
  def test_a_slow_disk(self):
    """deviceState goes on while every write takes seconds"""
    from openpilot.system.hardware import hardwared
    Params().put_bool("IsEngaged", True, block=True)
    put, put_bool, waited = Params.put, Params.put_bool, []

    def slowly(write):
      def wrapped(self, key, value, block=False):
        if block:
          waited.append(key)
          time.sleep(3.0)
        write(self, key, value, block)
      return wrapped
    end = threading.Event()
    pm = messaging.PubMaster(['pandaStates', 'selfdriveState'])
    sm = messaging.SubMaster(['deviceState'])
    with mock.patch.object(Params, "put", slowly(put)), mock.patch.object(Params, "put_bool", slowly(put_bool)):
      thread = threading.Thread(target=hardwared.hardware_thread, args=(end, hardwared.queue.Queue(maxsize=1)), daemon=True)
      thread.start()
      began, came = time.monotonic(), []
      while time.monotonic() - began < 6.0:
        pm.send('pandaStates', messaging.new_message('pandaStates', 1))
        msg = messaging.new_message('selfdriveState')
        msg.selfdriveState.enabled = int(time.monotonic() - began) % 2 == 1  # switched on and off all the time
        pm.send('selfdriveState', msg)
        sm.update(0)
        if sm.updated['deviceState']:
          came.append(time.monotonic())
        time.sleep(0.1)
      end.set()
      thread.join(5.0)
    assert not waited, waited
    assert len(came) >= 8 and max(b - a for a, b in zip(came, came[1:], strict=False)) < 1.5, [b - a for a, b in zip(came, came[1:], strict=False)]
