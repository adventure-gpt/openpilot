"""The power steering ends angle steering with a fault: what the driver is told, with openpilot's own events and real messages"""
from types import SimpleNamespace

from openpilot.cereal import messaging
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.car.car_events import CarEvents
from openpilot.selfdrive.selfdrived.events import AudibleAlert
from openpilot.whiskers.angle_ended import AngleEnded
from openpilot.whiskers.tests.test_spas_steering import params_of_car

TIMES = [10 * (i / 32) ** 2 for i in range(33)]
SERVICES = ('whiskersCarState', 'modelV2', 'controlsState', 'carControl')
LOUD = "steerTempUnavailable"


class Drive:
  """100 Hz. whiskersCarState comes with every tenth step, phase: which"""
  def __init__(self, phase=0, v=13.0, sideways=0.0, soon=0.0):
    self.ended, self.events, self.phase, self.frame, self.v = AngleEnded(), CarEvents(params_of_car()), phase, 0, v
    self.sm = type("SM", (dict,), {})({name: getattr(messaging.new_message(name), name) for name in SERVICES})
    self.sm.alive, self.sm.valid = dict.fromkeys(SERVICES, True), dict.fromkeys(SERVICES, True)
    model = self.sm['modelV2']
    model.orientationRate.t = model.velocity.t = TIMES
    model.orientationRate.z = [(soon if 0.5 < t < 3 else sideways) / v for t in TIMES]
    model.velocity.x = [v] * 33
    model.action.desiredCurvature = self.sm['controlsState'].curvature = sideways / v ** 2
    self.last = self.state()
    self.taken = False
    self.enabled = True

  def state(self, **more):
    CS = messaging.new_message('carState').carState
    CS.vEgo, CS.canValid = self.v, True
    CS.cruiseState.available = CS.cruiseState.enabled = True
    CS.gearShifter = "drive"
    for name, value in more.items():
      setattr(CS, name, value)
    return CS

  def run(self, seconds, by_angle=False, torque=False, fault=False, lat=True, **more):
    """[(the fault's events, the quiet text is shown)] for every step"""
    seen = []
    for _ in range(round(seconds * 100)):
      self.frame += 1
      self.taken |= torque
      if self.frame % 10 == self.phase:
        car = self.sm['whiskersCarState']
        car.steersByAngle, car.steersByTorque, self.taken = by_angle, self.taken, False
      self.sm['carControl'].latActive = lat and not fault
      CS = self.state(steerFaultTemporary=fault, **more)
      events = self.ended.update(self.events.update(CS, self.last, self.sm['carControl']).to_msg(), CS, self.sm, self.enabled)
      self.last = CS
      seen.append(([str(e.name) for e in events if str(e.name).startswith("steer")], self.ended.notice() is not None))
    return seen


def loud(seen):
  return sum(LOUD in names for names, _ in seen)


class TestAngleEnded(OpenpilotTestCase):
  def test_as_on_the_road(self):
    """0000004a, 3:20.9: 0.05 s of fault, torque after another 0.04 s, then the power steering is asked for angles again"""
    for phase in range(10):
      drive = Drive(phase)
      drive.run(5, by_angle=True)
      seen = drive.run(0.05, by_angle=True, fault=True) + drive.run(0.04) + drive.run(0.15, torque=True) + drive.run(0.3, by_angle=True)
      assert not any(names for names, _ in seen), (phase, seen)
      assert seen[-1][1] and not seen[0][1] and next(i for i, s in enumerate(seen) if s[1]) < 20
      shown = drive.run(5, torque=True)
      assert shown[200][1] and not shown[-1][1] and not loud(shown)
    alert = drive.ended.alert
    assert alert.audible_alert == AudibleAlert.none and "TAKE CONTROL" not in alert.alert_text_1.upper()

  def test_a_fault_that_stays_is_told(self):
    drive = Drive()
    drive.run(5, by_angle=True)
    seen = drive.run(2, by_angle=True, fault=True)
    first = next(i for i, (names, _) in enumerate(seen) if LOUD in names)
    assert 20 <= first <= 26 and loud(seen) == 200 - first and not any(text for _, text in seen)

  def test_told_if_torque_does_not_take_over(self):
    """the fault is gone, and nothing steers"""
    drive = Drive()
    drive.run(5, by_angle=True)
    seen = drive.run(0.05, by_angle=True, fault=True) + drive.run(1)
    first = next(i for i, (names, _) in enumerate(seen) if LOUD in names)
    assert 20 <= first <= 26 and loud(seen) == len(seen) - first and not any(text for _, text in seen)
    assert loud(drive.run(0.3, torque=True)[11:]) == 0  # it does now

  def test_nothing_asked_for_is_nothing_missing(self):
    """Pause Steering on Signal: no torque, and no alert for that"""
    drive = Drive()
    drive.run(5, by_angle=True)
    assert not loud(drive.run(0.05, by_angle=True, fault=True) + drive.run(3, lat=False))

  def test_in_a_bend_or_just_before_one_as_always(self):
    for bend in ({"sideways": 0.8}, {"sideways": -0.8}, {"soon": 1.0}):
      drive = Drive(**bend)
      drive.run(5, by_angle=True)
      assert loud(drive.run(0.05, by_angle=True, fault=True)) == 5, bend

  def test_without_angle_steering_as_always(self):
    drive = Drive()
    drive.run(5, torque=True)
    assert loud(drive.run(0.05, fault=True)) == 5
    drive = Drive()
    drive.run(5, by_angle=True)
    drive.run(1, torque=True)
    assert loud(drive.run(0.05, fault=True)) == 5
    drive = Drive()
    drive.run(5, by_angle=True)
    drive.sm.alive['whiskersCarState'] = False
    assert loud(drive.run(0.05, by_angle=True, fault=True)) == 5

  def test_the_second_one_soon_after_as_always(self):
    drive = Drive()
    drive.run(5, by_angle=True)
    assert not loud(drive.run(0.05, by_angle=True, fault=True) + drive.run(1, torque=True) + drive.run(3, by_angle=True))
    assert loud(drive.run(0.05, by_angle=True, fault=True)) == 5
    drive.run(0.5, torque=True)
    drive.run(11, by_angle=True)
    assert not loud(drive.run(0.05, by_angle=True, fault=True))

  def test_permanent_and_off_as_always(self):
    drive = Drive()
    drive.run(5, by_angle=True)
    drive.run(0.05, by_angle=True, fault=True)
    assert any("steerUnavailable" in names for names, _ in drive.run(0.1, steerFaultPermanent=True))
    drive = Drive()
    drive.enabled = False
    drive.run(5, by_angle=True)
    assert loud(drive.run(0.05, by_angle=True, fault=True)) == 5 and drive.ended.notice() is None

  def test_an_error_leaves_openpilots_alert(self):
    drive = Drive()
    drive.run(5, by_angle=True)
    drive.sm = SimpleNamespace(alive={}, valid={}, __getitem__=None)
    CS = drive.state(steerFaultTemporary=True)
    events = drive.events.update(CS, drive.last, messaging.new_message('carControl').carControl).to_msg()
    assert len(drive.ended.update(events, CS, drive.sm, True)) == len(events) and drive.ended.failed
