"""The warning before a turn that the steering torque can't finish, with real messages"""
from types import SimpleNamespace

from opendbc.car.car_helpers import interfaces
from opendbc.car.hyundai.values import CAR
from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.selfdrived.events import AudibleAlert
from openpilot.whiskers import notices
from openpilot.whiskers.too_tight import ALERT_TYPE, TooTight

TIMES = [10 * (i / 32) ** 2 for i in range(33)]


class Messages(dict):
  def __init__(self, accel_at, v, by_angle, off_path=False):
    """accel_at: m/s^2 sideways in so many s"""
    super().__init__()
    model = messaging.new_message("modelV2").modelV2
    model.orientationRate.t = model.velocity.t = TIMES
    model.orientationRate.z = [accel_at(t) / v for t in TIMES]
    model.velocity.x = [v] * 33
    state = messaging.new_message("whiskersCarState").whiskersCarState
    state.steersByAngle, state.angleOffPath = by_angle, off_path
    self["modelV2"], self["whiskersCarState"] = model.as_reader(), state.as_reader()
    self.alive = self.valid = dict.fromkeys(self, True)
    self.updated = dict.fromkeys(self, False)


class TestTooTight(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    name = CAR.HYUNDAI_SONATA
    CP = interfaces[name].get_params(name, {i: {} for i in range(8)}, [], alpha_long=True, is_release=False, docs=False)
    Params().put("CarParams", CP.to_bytes(), block=True)
    self.source = TooTight()
    self.source.read_settings(Params())
    self.shown = ""

  def drive(self, seconds, accel=lambda t: 0.0, v=10.0, by_angle=False, engaged=True, off_path=False, **car_state):
    """[alert or None] for every step"""
    CS = SimpleNamespace(**({"steeringPressed": False, "brakePressed": False, "standstill": False, "vEgo": v} | car_state))
    sm, seen = Messages(accel, v, by_angle, off_path), []
    for i in range(round(seconds * 100)):
      sm.updated["modelV2"] = i % 5 == 0
      alert = self.source.update(sm, CS, engaged, self.shown, False)
      self.shown = alert.alert_type if alert is not None else ""
      seen.append(alert)
    return seen

  def test_before_the_turn_and_one_chime(self):
    self.drive(3)
    seen = self.drive(3, lambda t: 2.8 if t > 2 else 0.0)
    first = next(i for i, a in enumerate(seen) if a is not None)
    assert first < 25 and all(seen[first:]) and seen[first].alert_type == ALERT_TYPE
    sounds = [a.audible_alert != AudibleAlert.none for a in seen[first:]]
    assert 25 <= sum(sounds) <= 35 and not any(sounds[40:])
    assert self.drive(4)[-1] is None

  def test_not_in_what_torque_holds(self):
    assert not any(self.drive(5, lambda t: 1.8))
    assert not any(self.drive(5, lambda t: 2.5, v=25.0)) and any(self.drive(2, lambda t: 2.8, v=25.0))

  def test_not_while_it_steers_by_angle_or_the_driver_does(self):
    tight = lambda t: 4.0  # noqa: E731
    for state in ({"by_angle": True}, {"engaged": False}, {"steeringPressed": True}, {"brakePressed": True}, {"standstill": True}):
      assert not any(self.drive(3, tight, **state)), state

  def test_a_corner_that_is_too_tight_by_angle_too(self):
    assert not any(self.drive(3, lambda t: 1.2, v=5.0, by_angle=True))      # 120 degrees
    assert not any(self.drive(3, lambda t: 2.5, v=5.0, by_angle=True))      # 250, that it holds
    self.drive(3, by_angle=True)
    seen = self.drive(3, lambda t: 4.0 if t > 2 else 0.0, v=5.0, by_angle=True)  # 400
    first = next(i for i, a in enumerate(seen) if a is not None)
    assert first < 25 and all(seen[first:]) and 25 <= sum(a.audible_alert != AudibleAlert.none for a in seen[first:]) <= 35
    for state in ({"engaged": False}, {"steeringPressed": True}, {"brakePressed": True}, {"standstill": True}):
      assert not any(self.drive(3, lambda t: 4.0, v=5.0, by_angle=True, **state)), state

  def test_a_wheel_that_cannot_be_where_the_path_is(self):
    self.drive(6, by_angle=True)
    assert all(self.drive(1, by_angle=True, off_path=True)[1:])
    assert self.drive(4, by_angle=True)[-1] is None
    assert not any(self.drive(1, off_path=True))                            # torque steers: its own limits count

  def test_when_a_hand_leaves_it_to_torque_in_the_turn(self):
    tight = lambda t: 4.0  # noqa: E731
    self.drive(2, tight, by_angle=True)
    self.drive(1, tight, steeringPressed=True)
    seen = self.drive(1.5, tight)
    assert not any(seen[:55]) and all(seen[65:])
    assert not any(self.drive(0.5, tight, steeringPressed=True))

  def test_a_path_that_flickers(self):
    for _ in range(30):
      assert not any(self.drive(0.1, lambda t: 4.0) + self.drive(0.3))

  def test_it_is_a_notice_with_a_switch(self):
    assert notices.Notices(Params()).on["WhiskersTooTight"]
    Params().put_bool("WhiskersTooTight", False, block=True)
    assert not notices.Notices(Params()).on["WhiskersTooTight"]
