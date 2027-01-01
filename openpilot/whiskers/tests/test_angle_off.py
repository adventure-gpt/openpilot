"""The driver is told that angle steering is paused or off, with real messages"""
from types import SimpleNamespace

from openpilot.cereal import messaging
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.selfdrived.events import AudibleAlert
from openpilot.whiskers.angle_ended import AngleEnded
from openpilot.whiskers.angle_off import ALERT_TYPE, PAUSE_FROM, WHY, AngleOff


class Screen:
  def __init__(self):
    self.source, self.shown = AngleOff(), ""
    self.sm = type("SM", (dict,), {})(whiskersCarState=messaging.new_message('whiskersCarState').whiskersCarState)
    self.sm.alive = {'whiskersCarState': True}

  def run(self, seconds, state, again_in=0, engaged=True, hidden=False):
    """The alerts of every step. hidden: a more important one is on the screen"""
    self.sm['whiskersCarState'].angleSteering, self.sm['whiskersCarState'].angleSteeringAgainIn = state, again_in
    seen = []
    for _ in range(round(seconds * 100)):
      alert = self.source.update(self.sm, SimpleNamespace(vEgo=10.0), engaged, self.shown, False)
      self.shown = alert.alert_type if alert and not hidden else ""
      seen.append(alert)
    return seen


def seconds(seen):
  return sum(a is not None for a in seen) / 100


class TestAngleOff(OpenpilotTestCase):
  def test_nothing_while_it_can_be_counted_on(self):
    screen = Screen()
    assert not any(screen.run(5, "unknown") + screen.run(60, "ready"))

  def test_a_pause_is_quiet_and_promises_no_time(self):
    screen = Screen()
    screen.run(5, "ready")
    for n in (15, 30):
      assert not any(screen.run(PAUSE_FROM - 0.1, "waits", n))
      seen = screen.run(15, "waits", n)
      assert 3.9 < seconds(seen) < 4.1 and not any(c.isdigit() for c in seen[20].alert_text_2) and seen[20].audible_alert == AudibleAlert.none
      assert not any(screen.run(20, "ready"))

  def test_a_short_pause_says_nothing(self):
    screen = Screen()
    for _ in range(5):
      assert not any(screen.run(1.5, "waits", 1) + screen.run(5, "ready"))

  def test_off_comes_with_a_chime_once(self):
    for state, text in WHY.items():
      screen = Screen()
      screen.run(5, "waits", 20)
      seen = screen.run(300, state)
      assert 5.9 < seconds(seen) < 6.1 and seen[0].alert_type == ALERT_TYPE and seen[0].audible_alert == AudibleAlert.prompt
      assert seen[0].alert_text_2 == text and "off for this drive" in text and len(text) <= 62

  def test_off_waits_until_somebody_sees_it(self):
    screen = Screen()
    assert not any(screen.run(60, "offFault", engaged=False))
    assert seconds(screen.run(30, "offFault", hidden=True)) == 30
    assert 5.9 < seconds(screen.run(30, "offFault")) < 6.1

  def test_a_pause_that_is_old_is_not_said(self):
    screen = Screen()
    screen.run(14, "waits", 30, engaged=False)
    assert not any(screen.run(20, "waits", 48))

  def test_not_for_now_when_it_is_off(self):
    """angle_ended.py's "has ended for now" goes before this one, and would be wrong"""
    ended = AngleEnded()
    services = ('whiskersCarState', 'modelV2', 'controlsState', 'carControl')
    sm = type("SM", (dict,), {})({name: getattr(messaging.new_message(name), name) for name in services})
    sm.alive, sm.valid = dict.fromkeys(services, True), dict.fromkeys(services, True)
    for state, shown in (("waits", True), ("offFault", False), ("offDropouts", False)):
      ended.show = 2.0
      sm['whiskersCarState'].angleSteering = state
      ended.update([], messaging.new_message('carState').carState, sm, True)
      assert (ended.notice() is not None) == shown, state
