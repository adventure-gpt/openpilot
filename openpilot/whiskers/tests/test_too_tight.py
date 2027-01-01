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
  def __init__(self, accel_at, v, by_angle, off_path=False, status="unknown"):
    """accel_at: m/s^2 sideways in so many s"""
    super().__init__()
    model = messaging.new_message("modelV2").modelV2
    model.orientationRate.t = model.velocity.t = TIMES
    model.orientationRate.z = [accel_at(t) / v for t in TIMES]
    model.velocity.x = [v] * 33
    state = messaging.new_message("whiskersCarState").whiskersCarState
    state.steersByAngle, state.angleOffPath, state.angleSteering = by_angle, off_path, status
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

  def drive(self, seconds, accel=lambda t: 0.0, v=10.0, by_angle=False, engaged=True, off_path=False, status="unknown", **car_state):
    """[alert or None] for every step"""
    CS = SimpleNamespace(**({"steeringPressed": False, "brakePressed": False, "standstill": False, "vEgo": v} | car_state))
    sm, seen = Messages(accel, v, by_angle, off_path, status), []
    for i in range(round(seconds * 100)):
      sm.updated["modelV2"] = i % 5 == 0
      alert = self.source.update(sm, CS, engaged, self.shown, False)
      self.shown = alert.alert_type if alert is not None else ""
      seen.append(alert)
    return seen

  def test_before_the_turn_and_one_chime(self):
    self.drive(3)
    seen = self.drive(3, lambda t: 3.0 if t > 2 else 0.0)
    first = next(i for i, a in enumerate(seen) if a is not None)
    assert first < 25 and all(seen[first:]) and seen[first].alert_type == ALERT_TYPE
    sounds = [a.audible_alert != AudibleAlert.none for a in seen[first:]]
    assert 25 <= sum(sounds) <= 35 and not any(sounds[40:])
    assert self.drive(4)[-1] is None

  def test_not_in_what_torque_holds(self):
    assert not any(self.drive(5, lambda t: 1.8))
    assert not any(self.drive(5, lambda t: 2.4, v=25.0)) and any(self.drive(2, lambda t: 2.9, v=25.0))

  def test_not_in_the_bends_that_torque_made_on_0000004f(self):
    """0.78 to 0.97 of torque in the path for a moment, 0.66 to 0.82 when driven"""
    for share in (0.82, 0.9):
      assert not any(self.drive(0.7, lambda t, a=share * self.source.capacity: a if t > 2 else 0.0, v=12.0)), share
      assert not any(self.drive(3, v=12.0))

  def test_nearly_too_tight_for_a_second(self):
    seen = self.drive(3, lambda t: 0.9 * self.source.capacity if t > 2 else 0.0, v=12.0)
    assert not any(seen[:90]) and all(seen[110:])

  def test_it_ends_when_angle_steering_takes_the_bend(self):
    tight = lambda t: 3.2 if t > 1 else 0.0  # noqa: E731
    assert self.drive(1.5, tight, status="ready")[-1] is not None
    assert not any(self.drive(3, tight, by_angle=True, status="ready"))

  def test_it_says_what_is_missing(self):
    for status, v, accel, text in (("unknown", 10.0, 3.2, "Motor"), ("waits", 10.0, 3.2, "Without Angle"), ("waits", 5.0, 4.0, "Motor")):
      self.drive(6)
      assert text in self.drive(1.5, lambda t, a=accel: a, v=v, status=status)[-1].alert_text_2, (status, v)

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

  def test_not_at_a_walk(self):
    """00000051 4:22, 1.5 mph before a line"""
    for by_angle in (False, True):
      assert not any(self.drive(3, lambda t: 9.0, v=2.0, by_angle=by_angle, off_path=by_angle))
    assert self.drive(1, lambda t: 9.0, v=2.5, by_angle=True, off_path=True)[-1] is not None

  def test_a_path_that_flickers(self):
    for _ in range(30):
      assert not any(self.drive(0.1, lambda t: 4.0) + self.drive(0.3))

  def test_it_is_a_notice_with_a_switch(self):
    assert notices.Notices(Params()).on["WhiskersTooTight"]
    Params().put_bool("WhiskersTooTight", False, block=True)
    assert not notices.Notices(Params()).on["WhiskersTooTight"]
