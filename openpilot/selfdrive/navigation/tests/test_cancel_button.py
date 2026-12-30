import unittest
from unittest.mock import MagicMock

from opendbc.car.structs import car
from openpilot.cereal import messaging
from openpilot.selfdrive.navigation.cancel_button import HOLD, ButtonType, CancelButton
from openpilot.selfdrive.navigation.navd import cancel_with_button


def states(first: float, seconds: float, events: dict | None = None):
  """carState at 100 Hz; events: seconds from the start -> [(button, pressed)]"""
  at = {round(t * 100): e for t, e in (events or {}).items()}
  out = []
  for i in range(round(seconds * 100)):
    CS = car.CarState.new_message()
    CS.buttonEvents = [car.CarState.ButtonEvent.new_message(type=kind, pressed=pressed) for kind, pressed in at.get(i, [])]
    out.append((first + i / 100, CS))
  return out


def held(messages, per_look: int = 100) -> list[int]:
  """In which looks of navd, one a second, it said so"""
  button = CancelButton()
  return [i // per_look for i in range(0, len(messages), per_look) if button.held(messages[i:i + per_look])]


CANCEL = ButtonType.cancel


class TestCancelButton(unittest.TestCase):
  def test_a_long_press_counts_once(self):
    assert held(states(100.0, 20.0, {1.2: [(CANCEL, True)], 14.0: [(CANCEL, False)]})) == [6]

  def test_a_short_one_does_not(self):
    assert held(states(100.0, 12.0, {1.0: [(CANCEL, True)], 1.3: [(CANCEL, False)]})) == []
    assert held(states(100.0, 12.0, {1.0: [(CANCEL, True)], 1.0 + HOLD - 0.05: [(CANCEL, False)]})) == []

  def test_several_short_ones_do_not_add_up(self):
    events = {float(t): [(CANCEL, t % 2 == 1)] for t in range(1, 18)}
    assert held(states(100.0, 19.0, events)) == []

  def test_other_buttons(self):
    for kind in (ButtonType.accelCruise, ButtonType.decelCruise, ButtonType.gapAdjustCruise):
      assert held(states(100.0, 12.0, {1.0: [(kind, True)]})) == []
      assert held(states(100.0, 12.0, {1.0: [(CANCEL, True)], 3.0: [(kind, True)]})) == []

  def test_messages_that_are_missing(self):
    messages = states(100.0, 12.0, {1.0: [(CANCEL, True)]})
    assert held(messages[:300] + messages[400:]) == []

  def test_twice(self):
    events = {1.0: [(CANCEL, True)], 8.0: [(CANCEL, False)], 10.0: [(CANCEL, True)], 17.0: [(CANCEL, False)]}
    assert len(held(states(100.0, 20.0, events))) == 2

  def test_navd(self):
    """With real messages: the destination goes, unless the setting is off"""
    for on in (True, False):
      values = {"NavDestination": {"latitude": 0, "longitude": 0}, "WhiskersCancelButtonRoute": on}
      params = MagicMock()
      params.get.side_effect = lambda key, *a, _values=values, **k: _values.get(key)
      params.get_bool.side_effect = lambda key, *a, _values=values, **k: bool(_values.get(key))
      params.remove.side_effect = lambda key, _values=values: _values.pop(key, None)
      messages = []
      for t, CS in states(100.0, 8.0, {1.0: [(CANCEL, True)]}):
        m = messaging.new_message("carState", valid=True)
        m.logMonoTime, m.carState = round(t * 1e9), CS
        messages.append(m)
      button = CancelButton()
      for i in range(0, len(messages), 100):
        cancel_with_button(params, button, messages[i:i + 100])
      assert ("NavDestination" in values) is not on

  def test_nothing(self):
    assert not CancelButton().held([])
