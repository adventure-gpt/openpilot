"""The warning for a stop sign that nobody slows down for: simulated approaches in selfdrived's 100 Hz loop, with real messages."""
import math
import random
import unittest
from unittest.mock import MagicMock

import openpilot.cereal.messaging as messaging
from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.selfdrived.alertmanager import AlertManager
from openpilot.selfdrive.selfdrived.events import ET
from openpilot.whiskers import features, notices
from openpilot.whiskers.stop_ahead import ALERT_TYPE, COMFORT, CONFIRM_SECONDS, EARTH, MIN_SPEED, REACTION, StopAhead
from openpilot.whiskers.tests.test_dm_off import sonata_cp

AudibleAlert = log.SelfdriveState.AudibleAlert
SPEEDS = (9., 11., 15.6, 20., 25., 31.)  # m/s, 20 to 70 mph


class FakeSM(dict):
  """What the warning reads, as real messages."""
  SERVICES = ('whiskersMapInfo', 'whiskersNavState', 'whiskersCarState', 'carControl', 'longitudinalPlan', 'gpsLocation', 'gpsLocationExternal',
              'whiskersRoadSigns')

  def __init__(self):
    super().__init__()
    self.updated = dict.fromkeys(self.SERVICES, False)
    self.valid = dict.fromkeys(self.SERVICES, True)
    for name in self.SERVICES:
      self.send(name)
    self.updated = dict.fromkeys(self.SERVICES, False)

  def send(self, name: str, valid: bool = True, **fields):
    msg = messaging.new_message(name, valid=valid)
    body = getattr(msg, name)
    for key, value in fields.items():
      setattr(body, key, value)
    self[name], self.updated[name], self.valid[name] = getattr(msg.as_reader(), name), True, valid


def car_state(**fields):
  CS = messaging.new_message('carState').carState
  for key, value in fields.items():
    setattr(CS, key, value)
  return CS


class Drive:
  """A car on a straight road north, with stops on it. The map says where they are once a second."""

  def __init__(self, stops, speed, warner=None, noise=0.0, seed=0, **map_info):
    self.stops = [{"at": at, "kind": "stopSign", "facesUs": True} if isinstance(at, float | int) else dict(at) for at in stops]
    self.v, self.a, self.brake, self.gas, self.engaged = speed, 0.0, False, False, False
    self.map_info, self.noise, self.rng = map_info, noise, random.Random(seed)
    self.warner, self.manager, self.sm = warner or StopAhead(), AlertManager(), FakeSM()
    self.x, self.frame, self.mapd, self.latitude = 0.0, 0, True, 32.0
    self.warnings: list[tuple[float, float]] = []  # (position, speed) where each began
    self.showing = False
    self.usual: float | None = None  # where every drive has stopped, from road memory
    self.camera: list[dict] | None = None  # what signsd says while it looks at the camera
    self.titles: set[str] = set()
    self.sound_frames = 0
    self.texts: list[str] = []

  def step(self):
    self.sm.updated = dict.fromkeys(self.sm.updated, False)
    if self.frame % 10 == 0:
      self.sm.send('gpsLocation', hasFix=True, latitude=self.latitude + math.degrees(self.x / EARTH), longitude=-117.0, bearingDeg=0.0)
    if self.mapd and self.frame % 100 == 0:
      ahead = [{"distance": s["at"] - self.x + self.rng.uniform(-self.noise, self.noise), "kind": s["kind"], "facesUs": s["facesUs"]}
               for s in self.stops if -10 < s["at"] - self.x < 500]
      if self.usual is not None:
        self.map_info["usualStops"] = [{"distance": self.usual - self.x, "kind": "stopSign", "facesUs": True, "basis": "learned"}]
      self.sm.send('whiskersMapInfo', stops=ahead, **self.map_info)
    if self.camera is not None and self.frame % 25 == 0:
      self.sm.send('whiskersRoadSigns', looking=True, stops=[s | {"distance": s["distance"] - self.x} for s in self.camera])
    CS = car_state(vEgo=self.v, aEgo=self.a, standstill=self.v < 0.1, brakePressed=self.brake, gasPressed=self.gas)
    alert = self.warner.update(self.sm, CS, self.engaged, self.manager.current_alert.alert_type, False)
    self.manager.add_many(self.frame, [alert] if alert is not None else [])
    self.manager.process_alerts(self.frame, set() if self.engaged else {ET.WARNING})
    current = self.manager.current_alert
    showing = current.alert_type == ALERT_TYPE
    if showing and not self.showing and alert is not None:
      self.warnings.append((self.x, self.v))
    if showing:
      self.texts.append(current.alert_text_2)
      self.titles.add(current.alert_text_1)
      self.sound_frames += current.audible_alert == AudibleAlert.prompt
    self.showing = showing
    self.v = max(self.v + self.a * DT_CTRL, 0.0)
    self.x += self.v * DT_CTRL
    self.frame += 1

  def until(self, x=math.inf, seconds=60.0, driver=None):
    end = self.frame + round(seconds / DT_CTRL)
    while self.frame < end and self.x < x:
      if driver is not None:
        driver(self)
      self.step()
    return self


def comfortable(stop_at, decel, pedal=True, margin=0.0):
  """A driver who sees the sign: brakes at this rate so as to stand at the line, and waits there."""
  def driver(d):
    left = stop_at - margin - d.x
    if d.v > 0 and left <= d.v ** 2 / (2 * decel) + 0.3:
      d.a, d.brake = -min(d.v ** 2 / (2 * max(left, 0.5)), 4.0) if d.v > 0.5 else -1.0, pedal  # the last bit, or it only creeps
    elif d.v == 0:
      d.a, d.brake = 0.0, True
  return driver


class TestApproach(unittest.TestCase):
  def test_nobody_brakes(self):
    for speed in SPEEDS:
      drive = Drive([400], speed).until(x=420)
      assert len(drive.warnings) == 1, (speed, drive.warnings)
      at, _ = drive.warnings[0]
      left, window = 400 - at, speed * (REACTION + CONFIRM_SECONDS) + speed ** 2 / (2 * COMFORT)
      assert window - speed * 0.5 - 1 <= left <= window + 1, (speed, left, window)
      # still time to react and stop comfortably
      assert speed ** 2 / (2 * (left - speed * REACTION)) <= COMFORT + 0.35, (speed, left)
      assert abs(drive.sound_frames - 1.0 / DT_CTRL) <= 3, drive.sound_frames

  def test_braking_after_the_warning_stops_in_time(self):
    for speed in SPEEDS:
      drive = Drive([400], speed)
      drive.until(x=420, driver=lambda d: d.warnings and self._react(d))
      assert len(drive.warnings) == 1 and drive.v == 0 and drive.x <= 401.5, (speed, drive.x)

  @staticmethod
  def _react(d):
    if not hasattr(d, 'seen'):
      d.seen, d.hardest = d.frame + round(REACTION / DT_CTRL), 0.0
    if d.frame >= d.seen and d.v > 0:
      d.a, d.brake = -min(d.v ** 2 / (2 * max(400 - d.x, 0.5)), 6.0) if d.v > 0.5 else -1.0, True
      assert d.a > -COMFORT - 0.6, d.a
    elif d.v == 0:
      d.a = 0.0

  def test_a_comfortable_stop_says_nothing(self):
    for speed in SPEEDS:
      for decel in (0.8, 1.2, 1.5):  # harder than this, begun late, is what the warning is timed for
        drive = Drive([400], speed, noise=1.0).until(x=420, seconds=90, driver=comfortable(400, decel))
        assert not drive.warnings and drive.v == 0, (speed, decel, drive.warnings)

  def test_openpilot_stopping_says_nothing(self):
    """WhiskersPilot's own stop, with no pedal: its plan says it is braking."""
    for speed in SPEEDS:
      drive = Drive([400], speed)
      drive.engaged = True
      drive.sm.send('carControl', longActive=True)
      drive.sm.send('longitudinalPlan', aTarget=-1.4, shouldStop=False)
      drive.until(x=420, seconds=90, driver=comfortable(400, 1.4, pedal=False))
      assert not drive.warnings, speed

  def test_openpilot_not_stopping_warns(self):
    drive = Drive([400], 15.0)
    drive.engaged = True
    drive.sm.send('carControl', longActive=True)
    drive.sm.send('longitudinalPlan', aTarget=0.1)
    assert len(drive.until(x=420).warnings) == 1

  def test_openpilot_brakes_too_little(self):
    """It slows down, but the car won't stand at the line: the driver has to know"""
    for share, warned in ((0.6, True), (1.0, False)):
      drive = Drive([90], 20.0)  # known this late, stopping takes 2.2 m/s^2
      drive.engaged = True
      drive.sm.send('carControl', longActive=True)

      def plan(d, share=share):
        d.a = -share * d.v ** 2 / (2 * max(90 - d.x, 1.0))
        d.sm.send('longitudinalPlan', aTarget=d.a, shouldStop=False)
      drive.until(x=80, driver=plan)
      assert bool(drive.warnings) == warned, (share, drive.warnings)

  def test_openpilot_brakes_too_little_after_a_while(self):
    """Told 38 m too far at first: the braking looks right, and only 45 m before the line it is seen that it isn't"""
    for off in (0.0, 38.0):
      drive = Drive([], 18.0)
      drive.engaged = True
      drive.sm.send('carControl', longActive=True)
      light = {"distance": 300.0, "kind": "signal", "action": "stop", "lamp": "red", "camera": True}

      def brakes(d, off=off, light=light):
        told = 300.0 + (off if d.x < 255.0 else 0.0)
        d.camera = [light | {"distance": told}]
        asked = d.v ** 2 / (2 * max(told - d.x, 1.0)) if told - d.x < 110.0 else 0.0
        d.a = -min(asked, 2.2)
        d.sm.send('longitudinalPlan', aTarget=d.a, shouldStop=False)

      drive.until(299.0, 40.0, driver=brakes)
      self.assertEqual(len(drive.warnings), int(off > 0.0), off)
      if off:
        self.assertGreater(300.0 - drive.warnings[0][0], 20.0)

  def test_one_red_light_told_twice(self):
    """0000004a 8:44: 43 m before the light its place jumped to 14 m, with a second one where it had been. The car braked as it should"""
    light = {"kind": "signal", "action": "stop", "lamp": "red", "camera": True}
    for share, engaged, known, warned in ((1.0, True, True, 0), (0.5, True, True, 1), (1.0, False, True, 1), (1.0, True, False, 1)):
      for nearer_first in (True, False):
        drive = Drive([], 13.0)
        drive.engaged = engaged
        drive.sm.send('carControl', longActive=engaged)

        def brakes(d, share=share, known=known, nearer_first=nearer_first):
          jumped = d.x > 257.0
          far, near = light | {"id": 62, "distance": 300.0}, light | {"id": 60, "distance": 271.0}
          d.camera = ([near, far] if nearer_first else [far, near]) if jumped else [far] if known else []
          d.a = -share * d.v ** 2 / (2 * max(300.0 - d.x, 1.0)) if d.x > 215.0 else 0.0
          d.sm.send('longitudinalPlan', aTarget=d.a, shouldStop=False)

        drive.until(290.0, 40.0, driver=brakes)
        self.assertEqual(len(drive.warnings), warned, (share, engaged, known, nearer_first, drive.warnings))

  def test_plan_counts_only_when_it_drives(self):
    drive = Drive([400], 15.0)
    drive.sm.send('longitudinalPlan', aTarget=-2.0, shouldStop=True)  # by hand, or with the car's own cruise control
    assert len(drive.until(x=420).warnings) == 1

  def test_once_however_the_map_jitters(self):
    for seed in range(20):
      drive = Drive([400], 12.0, noise=12.0, seed=seed).until(x=450)
      assert len(drive.warnings) == 1, (seed, drive.warnings)

  def test_one_for_each_stop(self):
    drive = Drive([300, 600, 900], 15.0).until(x=950)
    assert len(drive.warnings) == 3, drive.warnings

  def test_text(self):
    drive = Drive([400], 15.6).until(x=420)
    assert drive.texts[0] == "In 200 ft" and drive.texts[-1] == "", drive.texts[:1]

  def test_only_stop_signs_that_face_us(self):
    for stop in ({"kind": "signal", "facesUs": True}, {"kind": "yield", "facesUs": True}, {"kind": "railroad", "facesUs": True},
                 {"kind": "stopSign", "facesUs": False}):
      assert not Drive([{"at": 300} | stop], 15.0).until(x=320).warnings, stop

  def test_quiet_reasons(self):
    for name, change in (("braking", {"brake": True, "a": -1.5}), ("on the brake", {"brake": True}), ("slowing", {"a": -1.3}),
                         ("speeding up", {"gas": True, "a": 1.0})):
      drive = Drive([200], 12.0)
      drive.until(x=100)
      for key, value in change.items():
        setattr(drive, key, value)
      drive.until(x=195, driver=lambda d: setattr(d, 'v', 12.0))  # held, so that the reason stays all the way
      assert not drive.warnings, name

  def test_holding_the_gas_is_not_on_purpose(self):
    drive = Drive([300], 12.0)
    drive.gas = True
    assert len(drive.until(x=320).warnings) == 1

  def test_too_slow(self):
    assert not Drive([100], MIN_SPEED - 0.5).until(x=120).warnings

  def test_no_second_warning_after_letting_go(self):
    """Braked in answer, then off the pedal before the line: it has been said."""
    drive = Drive([400], 15.0)
    drive.until(x=420, driver=lambda d: d.warnings and (setattr(d, 'brake', d.v > 8), setattr(d, 'a', -2.0 if d.v > 8 else 0.0)))
    assert len(drive.warnings) == 1 and drive.sound_frames < 120

  def test_turn_first(self):
    """A sharp turn comes before the sign: the car slows for it anyway."""
    drive = Drive([300], 12.0)
    original = drive.sm.send

    def with_turn(name, **fields):
      if name == 'whiskersMapInfo':
        fields['curves'] = [{"start": 250 - drive.x, "end": 270 - drive.x, "radius": 15., "heading": 90.}]
      original(name, **fields)
    drive.sm.send = with_turn
    drive.until(x=245)
    assert not drive.warnings
    drive.until(x=320)  # past the turn it is said
    assert len(drive.warnings) == 1

  def test_stale_and_invalid(self):
    drive = Drive([400], 15.0)
    drive.until(x=100)
    drive.mapd = False
    assert not drive.until(x=420).warnings
    drive = Drive([400], 15.0)
    original = drive.sm.send
    drive.sm.send = lambda name, **fields: original(name, **(fields | ({"valid": False} if name == 'whiskersMapInfo' else {})))
    assert not drive.until(x=420).warnings

  def test_bad_numbers(self):
    for distance in (math.nan, math.inf, -50.0):
      drive = Drive([], 15.0)
      drive.mapd = False
      drive.sm.send('whiskersMapInfo', stops=[{"distance": distance, "kind": "stopSign", "facesUs": True}])
      drive.step()
      assert not drive.until(seconds=2.0).warnings, distance

  def test_a_wrong_sign_is_remembered(self):
    """Warned about, then driven through: the map is wrong there, and the next time past it nothing is said."""
    warner = StopAhead()
    first = Drive([300], 15.0, warner=warner).until(x=360)
    assert len(first.warnings) == 1 and len(warner.rejected) == 1
    again = Drive([300], 15.0, warner=warner)
    assert not again.until(x=360).warnings
    elsewhere = Drive([300], 15.0, warner=warner)
    elsewhere.latitude = 32.1
    assert len(elsewhere.until(x=360).warnings) == 1

  def test_a_usual_stop(self):
    """A place where every drive has stopped is warned about like a sign, and once, also if the map has one there."""
    crossing = {"at": 306, "kind": "stopSign", "facesUs": False}
    for signs, title in (([], "You Always Stop Here"), ([306], "Stop Sign Ahead"), ([crossing], "You Always Stop Here")):
      drive, titles = Drive(signs, 15.0), set()
      drive.usual = 300.0
      drive.until(x=360, driver=lambda d, titles=titles: titles.add(d.manager.current_alert.alert_text_1))
      assert len(drive.warnings) == 1 and titles - {""} == {title}, (signs, drive.warnings, titles)

  def test_a_usual_stop_next_to_the_camera(self):
    """signsd says nothing about the usual stops, and takes over from the map while it looks. What it lists without a sign in sight is on the map"""
    sign = {"distance": 300.0, "kind": "stopSign", "action": "stop"}
    light = {"distance": 300.0, "kind": "signal", "action": "stop", "camera": True, "strong": True, "lamp": "red"}
    green = light | {"action": "nothing", "lamp": "green"}
    for camera, usual, titles in (([], 300.0, {"You Always Stop Here"}), ([sign | {"camera": True}], 310.0, {"Stop Sign Ahead"}),
                                  ([sign | {"onMap": True, "sure": True}], 310.0, {"Stop Sign Ahead"}), ([light], None, {"Red Light Ahead"}),
                                  ([green], None, set()), ([green], 290.0, set()),
                                  ([green | {"lamp": "other"}], 290.0, {"You Always Stop Here"}),
                                  ([light], 290.0, {"Red Light Ahead"}), ([], None, set())):
      with self.subTest(camera=camera, usual=usual):
        drive = Drive([], 20.0)
        drive.camera, drive.usual = camera, usual
        drive.until(x=330.0)
        self.assertEqual((drive.titles, len(drive.warnings)), (titles, len(titles)))

  def test_usual_stops_end_with_the_map(self):
    drive = Drive([], 20.0)
    drive.camera, drive.usual = [], 300.0
    drive.until(x=100.0)
    drive.mapd = False
    drive.until(x=330.0)
    self.assertEqual(drive.warnings, [])

  def test_a_rolling_stop_is_not_a_wrong_sign(self):
    warner = StopAhead()
    drive = Drive([300], 15.0, warner=warner)
    drive.until(x=360, driver=lambda d: d.warnings and (setattr(d, 'a', -3.0 if d.v > 2 else 0.0), setattr(d, 'brake', d.v > 2)))
    assert len(drive.warnings) == 1 and not warner.rejected

  def test_random_drives(self):
    rng = random.Random(1)
    for _ in range(40):
      drive = Drive([rng.uniform(100, 400)], rng.uniform(0, 30), noise=rng.uniform(0, 8), seed=rng.randrange(1000))
      def driver(d):
        if rng.random() < 0.01:
          d.a, d.brake, d.gas = rng.uniform(-3, 2), rng.random() < 0.2, rng.random() < 0.3
      drive.until(seconds=40, driver=driver)
      assert len(drive.warnings) <= 1, drive.warnings


class TestSelfdrived(OpenpilotTestCase):
  """The real selfdrived, while driving by hand: the warning reaches the screen and the speaker, and nothing else."""

  def run_one(self, on: bool):
    from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD, State
    Params().put_bool("WhiskersStopAhead", on, block=True)
    sd = SelfdriveD(CP=sonata_cp())
    sd.initialized = True
    sd.pm = MagicMock()
    sd.state_machine.state = State.disabled
    fake = FakeSM()
    CS = car_state(vEgo=15.0, canValid=True)
    for frame in range(150):
      sd.sm.frame = frame
      fake.send('whiskersMapInfo', stops=[{"distance": 60.0 - 0.15 * frame, "kind": "stopSign", "facesUs": True}])
      sd.sm.data['whiskersMapInfo'] = fake['whiskersMapInfo']
      sd.sm.updated['whiskersMapInfo'], sd.sm.valid['whiskersMapInfo'] = frame % 100 == 0 or frame == 0, True
      sd.events.clear()
      sd.update_alerts(CS)
      sd.publish_selfdriveState(CS)
    states = [c.args[1].as_reader().selfdriveState.to_dict() for c in sd.pm.send.call_args_list if c.args[0] == 'selfdriveState']
    return sd, states

  def test_default_on_and_off(self):
    assert features.on(Params(), "WhiskersStopAhead")
    sd, warned = self.run_one(True)
    assert warned[60]['alertText1'] == "Stop Sign Ahead" and warned[60]['alertType'] == ALERT_TYPE and warned[60]['alertSound'] == 'prompt'
    assert not sd.events.names and 'whiskersMapInfo' in sd.sm.ignore_alive and 'whiskersMapInfo' in sd.sm.ignore_valid
    _, plain = self.run_one(False)
    assert all(state['alertType'] != ALERT_TYPE for state in plain)
    assert [name for name, _ in notices.SOURCES][0] == "WhiskersStopAhead"


if __name__ == "__main__":
  unittest.main()
