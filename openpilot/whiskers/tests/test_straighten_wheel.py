"""The parked car straightens its wheel: against panda's real safety code, a pretend power steering with tires that twist, and the real card.py"""
import json
import time
from itertools import pairwise
from types import SimpleNamespace
from unittest import mock

from opendbc.can import CANPacker
from opendbc.car.car_helpers import interfaces
from opendbc.car.hyundai.values import CAR, SPAS_CAPS, HyundaiSafetyFlags
from opendbc.car.structs import CarParams
from opendbc.car.structs import car as structs
from opendbc.safety.tests.libsafety import libsafety_py
from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.pandad import can_list_to_can_capnp
from openpilot.whiskers import spas_steering, straighten_wheel
from openpilot.whiskers.spas_steering import EMS_366, MDPS11
from openpilot.whiskers.straighten_wheel import GIVE_UP, PAST, STRAIGHTEN, STRAIGHTEN_RESULT, StraightenWheel, create
from openpilot.whiskers.straightening import Straightening
from openpilot.whiskers.tests.test_spas_steering import SONATA, params_of_car

ButtonType = structs.CarState.ButtonEvent.Type
PANDA = SONATA | HyundaiSafetyFlags.SPAS_TEST | SPAS_CAPS[45] | HyundaiSafetyFlags.SPAS_STRAIGHTEN


def answers(state, stat):
  """as the car: after a cancel it takes nothing but 3"""
  if stat == 7 and state not in (3, 7):
    return 7
  return {0: 2, 1: 2, 2: 2, 3: 3, 4: 4, 5: 5, 7: 7}[state]


class Parked:
  """twist: degrees at the wheel that the standing tires twist before they slip, 32 on the car"""
  def __init__(self, angle=200.0, eps=answers, param=PANDA, stat=1, twist=32.0):
    self.eps, self.stat, self.angle, self.tires, self.twist = eps, stat, angle, angle, twist
    self.gear, self.lamp, self.rpm, self.hand, self.speed, self.t = "drive", 0, 750.0, 0.0, 0.0, 0
    self.motor, self.blocked_at = 300.0, None   # degrees per second, and a curb
    self.offset, self.busy, self.paused, self.enabled = 0.0, False, False, False
    self.echo, self.sent, self.refused, self.saved, self.seen = [], [], [], {}, []
    self.cs = SimpleNamespace(gearShifter="drive", standstill=True, vEgo=0.0, brakePressed=False, doorOpen=False, canValid=True, steerFaultTemporary=False,
                              steerFaultPermanent=False, steeringTorqueEps=0.0, steeringTorque=0.0, steeringRateDeg=0.0, steeringAngleDeg=angle,
                              buttonEvents=[])
    self.panda = libsafety_py.libsafety
    self.panda.set_safety_hooks(CarParams.SafetyModel.hyundai, param)
    self.panda.init_tests()
    self.panda.take_own_sent(libsafety_py.make_CANPacket(0, 0, bytes(8)))
    self.it = StraightenWheel(lambda r: setattr(self, "saved", json.loads(json.dumps(r))))

  def rx(self, address, data):
    self.panda.safety_rx_hook(libsafety_py.make_CANPacket(address, 0, data))
    return address, data, 0

  def step(self, lost=False):
    self.t += 10000
    self.panda.set_timer(self.t % 2**32)
    raw = round(self.angle * 10) & 0xFFFF
    can, self.echo = self.echo, []
    self.rx(0x2B0, bytes([raw & 0xFF, raw >> 8, 0, 7, 0, 0]))
    self.rx(0x367, bytes([0, 0, 0, 0, 0x80 | {"park": 0, "drive": 5, "reverse": 7, "neutral": 6, "unknown": 15}[self.gear], 0, 0, 0]))
    can.append(self.rx(MDPS11, bytes([(self.stat & 1) << 7 | self.lamp, 0x30 | self.stat >> 1, 0x40, 0, 0, 0, 0, 5])))
    can.append(self.rx(EMS_366, bytes([0x11]) + round(self.rpm * 4).to_bytes(2, "little") + bytes([0x0E, 0, 0, 1])))
    self.rx(0x251, ((round(self.hand) + 1024) & 0x7FF).to_bytes(2, "little") + bytes(6))
    for side in (self.panda.safety_a.state, self.panda.safety_b.state):
      side.brake_pressed, side.vehicle_moving = self.cs.brakePressed, self.speed > 0
    self.panda.set_controls_allowed(self.enabled)
    self.cs.gearShifter, self.cs.vEgo, self.cs.standstill = self.gear, self.speed, self.speed == 0
    self.cs.steeringAngleDeg, self.cs.steeringTorque = round(self.angle, 1), self.hand
    vp = SimpleNamespace(angleOffsetDeg=self.offset)
    sends = self.it.lost_control(self.cs) if lost else self.it.update(self.cs, SimpleNamespace(enabled=self.enabled), vp, can, self.busy, self.paused)
    before, asked = self.angle, None
    for m in sends:
      passed = self.panda.safety_tx_hook(libsafety_py.make_CANPacket(m.address, m.src, m.dat))
      self.echo.append((m.address, m.dat, 128 if passed else 192))
      state, asked = m.dat[0] & 0xF, int.from_bytes(m.dat[1:3], "little", signed=True) / 10
      (self.sent if passed else self.refused).append((state, asked))
      if passed:
        self.stat = self.eps(state, self.stat)
    if self.stat == 5 and self.sent:
      self.angle += max(-self.motor / 100, min(self.motor / 100, 0.3 * (self.sent[-1][1] - self.angle)))
      if self.blocked_at is not None:
        self.angle = max(self.angle, self.blocked_at)
    elif self.stat != 5:
      self.angle += 0.1 * (self.tires - self.angle)
    self.tires = max(self.angle - self.twist, min(self.angle + self.twist, self.tires))
    self.cs.steeringRateDeg = (self.angle - before) * 100
    self.seen.append(self.angle)

  def run(self, seconds):
    for _ in range(round(seconds * 100)):
      self.step()
    return self

  def park(self, seconds=0.0):
    self.cs.brakePressed = True
    self.run(0.5)
    self.gear = "park"
    self.run(0.1)
    self.cs.brakePressed = False
    return self.run(seconds)

  def turning(self, by=60.0):
    """parked, and the wheel has come along by so many degrees"""
    self.park()
    start = self.angle
    for _ in range(600):
      self.step()
      if abs(self.angle - start) > by:
        assert self.it.turns and not self.refused
        return self
    raise AssertionError(self.saved)

  def check_let_go(self, why):
    assert self.saved["end"] == why, self.saved
    assert self.sent[-1][0] == 7 and not self.it.turns and not self.it.owns


class TestStraighten(OpenpilotTestCase):
  def tearDown(self):
    libsafety_py.libsafety.set_timer(0)
    super().tearDown()

  def test_straightens_without_a_foot_on_the_brake(self):
    for start in (-450.0, -420.0, -200.0, -45.0, -16.0, 16.0, 30.0, 90.0, 300.0, 450.0):
      for stat in (1, 7):  # 7: after a drive by angle
        car = Parked(start, stat=stat).park(1.0)
        assert not car.sent, start
        car.run(12)
        assert car.saved["end"] == "done" and not car.refused, (start, stat, car.saved, car.refused[:3])
        assert abs(car.angle) < 3 and abs(car.saved["rests"]) < 3, (start, car.angle, car.saved)
        asked = [a for s, a in car.sent if s == 5]
        assert max(abs(b - a) for a, b in pairwise(asked)) < 1.95 and max(map(abs, asked)) <= max(abs(start), PAST)
        assert car.saved["seconds"] < 8.5, car.saved
        car.check_let_go("done")
        n = len(car.sent)
        car.run(60)
        assert len(car.sent) == n                              # once

  def test_the_tires(self):
    """Just to the middle it would end up 32 degrees off, as on the recorded runs. On slippery ground, or if they twist more, it is still nearly straight"""
    with mock.patch.object(straighten_wheel, "PAST", 0.0):
      assert 28 < abs(Parked(-420.0).park(12).angle) < 33
    for twist in (0.0, 5.0, 16.0, 25.0, 40.0):
      for start in (-420.0, 40.0):
        car = Parked(start, twist=twist).park(12)
        assert car.saved["end"] == "done" and abs(car.angle) < 17, (twist, start, car.angle)

  def test_to_where_the_car_goes_straight(self):
    for offset, middle in ((4.0, 4.0), (-6.0, -6.0), (10.0, 10.0), (-10.0, -10.0), (25.0, 0.0), (float("nan"), 0.0)):
      for start in (-300.0, 300.0):
        car = Parked(start)
        car.offset = offset
        car.park(12)
        assert car.saved["end"] == "done" and not car.refused and abs(car.angle - middle) < 3, (offset, start, car.angle, car.refused[:2])

  def test_already_straight(self):
    for angle, offset in ((0.0, 0.0), (14.9, 0.0), (-15.0, 0.0), (19.0, 5.0)):
      car = Parked(angle)
      car.offset = offset
      car.park(30)
      assert not car.sent and car.saved["end"] == "straight", (angle, car.saved)

  def test_once_each_time_in_park(self):
    car = Parked().park(12)
    assert car.saved["end"] == "done"
    for gear in ("unknown", "park"):  # no new time in Park
      car.gear = gear
      car.run(0.5)
    car.angle = car.tires = 150.0
    n = len(car.sent)
    assert len(car.run(30).sent) == n
    car.gear = "reverse"
    car.run(1)
    car.park(12)
    assert len(car.sent) > n and abs(car.angle) < 3 and not car.refused

  def test_not_when_the_car_is_started_in_park(self):
    car = Parked()
    car.gear = "unknown"
    car.run(1)
    car.gear = "park"
    assert not car.run(30).sent and not car.saved

  def test_what_ends_it(self):
    def cancel(car):
      car.cs.buttonEvents = [SimpleNamespace(pressed=True, type=SimpleNamespace(raw=ButtonType.cancel))]
    changes = {"hand": lambda car: setattr(car, "hand", 190.0), "door": lambda car: setattr(car.cs, "doorOpen", True),
               "park": lambda car: setattr(car, "gear", "drive"), "cancel": cancel, "engineOff": lambda car: setattr(car, "rpm", 0.0),
               "moved": lambda car: setattr(car, "speed", 0.5), "fault": lambda car: setattr(car.cs, "steerFaultTemporary", True),
               "warningLight": lambda car: setattr(car, "lamp", 1), "engaged": lambda car: setattr(car, "enabled", True),
               "messages": lambda car: setattr(car.cs, "canValid", False), "motorOutput": lambda car: setattr(car.cs, "steeringTorqueEps", 90.0),
               "epsLeft": lambda car: setattr(car, "eps", lambda state, stat: 7 if state == 7 else 3)}
    for why, change in changes.items():
      for start in (-200.0, 200.0):
        car = Parked(start).turning()
        car.tires = car.angle            # no spring in them: the wheel stays where it is let go
        change(car)
        car.run(0.11 if why in ("hand", "epsLeft") else 0.01)
        assert car.saved["end"] == why and car.sent[-1][0] == 7, (why, car.saved, car.sent[-3:])
        at = len(car.sent)
        car.run(3)
        assert {state for state, _ in car.sent[at:]} == {7} and not car.it.owns, why
        # everything is well again, and it stays away until the next time in Park
        car.hand, car.rpm, car.speed, car.lamp, car.enabled, car.gear, car.eps = 0.0, 750.0, 0.0, 0, False, "park" if why != "park" else "drive", answers
        car.cs.doorOpen, car.cs.steerFaultTemporary, car.cs.canValid, car.cs.buttonEvents, car.cs.steeringTorqueEps = False, False, True, [], 0.0
        n = len(car.sent)
        car.run(30)
        assert (len(car.sent) > n) == (why == "moved"), why

  def test_a_hand_either_way_is_felt_in_a_tenth_of_a_second(self):
    for torque in (-300.0, 300.0):
      car = Parked().turning()
      car.hand = torque
      car.run(0.1)
      assert car.saved["end"] == "hand" and not car.refused

  def test_the_wheels_own_swing_is_no_hand(self):
    car = Parked(400.0).park()
    for i in range(1200):
      car.hand = 240.0 if i // 5 % 2 else -240.0
      car.hand *= car.it.state == "turn"
      car.step()
    assert car.saved["end"] == "done" and not car.refused, car.saved

  def test_settles_on_the_lever(self):
    """The car rolls a little as the brake is let go: it begins once more, and only once"""
    car = Parked(300.0).turning()
    for again in (True, False):
      car.speed = 0.2
      car.run(0.3)
      car.speed = 0.0
      assert car.saved["end"] == "moved" and not car.it.turns
      n = len(car.sent)
      car.run(3)
      assert (5 in {state for state, _ in car.sent[n:]}) == again
    assert not car.refused

  def test_waits_for_the_hand_to_let_go(self):
    car = Parked().park()
    car.hand = 120.0
    car.run(8)
    assert not car.sent
    car.hand = 20.0
    assert car.run(12).saved["end"] == "done" and abs(car.angle) < 3

  def test_gives_up(self):
    def never(car):
      car.hand = 120.0
    def far(car):
      car.angle = car.tires = 460.0
    def rolls(car):
      car.speed = 0.2
    for change in (never, far, rolls):
      car = Parked().park()
      change(car)
      car.run(GIVE_UP / 100)
      car.hand, car.speed, car.angle, car.tires = 0.0, 0.0, 200.0, 200.0
      assert not car.run(20).sent and car.saved["end"] in ("tooLate", "moved"), change

  def test_a_door_or_cancel_before_it_begins(self):
    for change in ("door", "cancel"):
      car = Parked().park(0.5)
      if change == "door":
        car.cs.doorOpen = True
      else:
        car.cs.buttonEvents = [SimpleNamespace(pressed=True, type=SimpleNamespace(raw=ButtonType.cancel))]
      car.run(0.1)
      car.cs.doorOpen, car.cs.buttonEvents = False, []
      assert not car.run(30).sent and car.saved["end"] == change

  def test_engine_off_never_begins(self):
    car = Parked().park()
    car.rpm = 0.0
    assert not car.run(30).sent and car.saved["end"] == "engineOff"

  def test_waits_for_panda_to_notice(self):
    """Engaged and standing, then Park without the brake: panda may still allow openpilot's controls for 3 s"""
    car = Parked()
    car.enabled = True
    car.run(1)
    car.gear = "park"
    car.run(0.05)
    car.enabled = False
    car.run(4.4)
    assert not car.sent
    assert car.run(12).saved["end"] == "done"

  def test_not_beside_the_usual_angle_steering(self):
    car = Parked().park()
    car.busy = True
    assert not car.run(5).sent
    car.busy = False
    assert car.run(12).saved["end"] == "done"

  def test_a_curb(self):
    car = Parked(200.0)
    car.blocked_at = 120.0
    car.park(6)
    car.check_let_go("notFollowing")
    assert min(a for s, a in car.sent if s == 5) >= 94 and not car.refused

  def test_refused(self):
    # by panda, without the option: one message, and no second try
    car = Parked(param=PANDA & ~HyundaiSafetyFlags.SPAS_STRAIGHTEN, stat=7).park(25)
    car.check_let_go("pandaRefused")
    assert len(car.refused) <= 2 and car.angle == 200.0
    # by the power steering
    for eps in (lambda state, stat: 1, lambda state, stat: 7 if state == 7 else min(answers(state, stat), 3)):
      car = Parked(eps=eps).park(25)
      assert car.saved["end"].startswith("refusedAfter") and not car.it.owns and len(car.sent) < 120 and car.angle == 200.0, car.saved

  def test_takes_too_long(self):
    car = Parked(450.0)
    car.motor = 30.0
    with mock.patch.multiple(straighten_wheel, MAX_BEHIND=30.0):
      car.park(16)
    car.check_let_go("timeout")
    assert sum(s == 5 for s, _ in car.sent) <= 505

  def test_controls_lost_and_errors(self):
    car = Parked().turning()
    for _ in range(300):
      car.step(lost=True)
    car.check_let_go("controls")
    car = Parked().turning()
    with mock.patch.object(car.it, "turn", side_effect=ZeroDivisionError):
      car.run(0.01)
    assert car.sent[-1][0] == 7
    with mock.patch.object(car.it, "read", side_effect=ZeroDivisionError):  # for good: it still lets go, and then is quiet
      car.run(3)
      car.check_let_go("error")
      n = len(car.sent)
      assert len(car.run(3).sent) == n

  def test_only_with_angle_steering_and_this_car(self):
    params, CP = Params(), params_of_car()
    assert params.get_default_value(STRAIGHTEN) is True
    assert create(CP, params) is None                          # angle steering comes first
    flag = HyundaiSafetyFlags.SPAS_STRAIGHTEN
    assert not CP.safetyConfigs[-1].safetyParam & flag
    assert spas_steering.create(CP, params) is not None and create(CP, params) is not None and CP.safetyConfigs[-1].safetyParam & flag
    params.put_bool(STRAIGHTEN, False, block=True)
    CP = params_of_car()
    assert spas_steering.create(CP, params) is not None and create(CP, params) is None and not CP.safetyConfigs[-1].safetyParam & flag
    params.put_bool(STRAIGHTEN, True, block=True)
    assert create(params_of_car(CAR.HYUNDAI_ELANTRA_2021), params) is None

  def test_on_the_screen(self):
    for valid, turns in ((True, True), (True, False), (False, True)):
      message = messaging.new_message('whiskersCarState')
      message.whiskersCarState.wheelStraightens = turns
      sm = mock.MagicMock()
      sm.__getitem__.return_value = message.whiskersCarState
      sm.alive, sm.valid = {'whiskersCarState': True}, {'whiskersCarState': valid}
      alert = Straightening().update(sm, None, False, "", False)
      assert (alert is not None) == (valid and turns)
      assert alert is None or (alert.alert_text_1 == "Straightening Wheel" and alert.audible_alert == 0)


class TestCard(OpenpilotTestCase):
  def test_the_real_card(self):
    """Drive, Park, and the wheel goes to the middle: CAN in, sendcan out"""
    from openpilot.selfdrive.car.card import Car as Card
    Params().put_bool("OpenpilotEnabledToggle", True, block=True)
    packer, CP = CANPacker("hyundai_can_generated"), params_of_car()
    interface = interfaces[CP.carFingerprint]
    card = Card(CI=interface(CP), RI=interface.RadarInterface(CP))
    assert card.straighten is not None and card.CP.safetyConfigs[-1].safetyParam & HyundaiSafetyFlags.SPAS_STRAIGHTEN
    card.initialized_prev = True
    pm, sent = messaging.PubMaster(['can', 'carControl']), messaging.sub_sock('sendcan', conflate=False)
    states = messaging.sub_sock('whiskersCarState', conflate=False)
    angle, stat, asked, shown, torques = 120.0, 1, [], [], set()
    for i in range(900):
      msgs = [packer.make_can_msg("LVR12", 0, {"CF_Lvr_Gear": 5 if i < 20 else 0}), packer.make_can_msg("SAS11", 0, {"SAS_Angle": round(angle, 1)}),
              packer.make_can_msg("WHL_SPD11", 0, {}), packer.make_can_msg("TCS13", 0, {"DriverOverride": 2 if i < 30 else 0}),
              (EMS_366, bytes.fromhex("11a60c110e0001"), 0), (MDPS11, bytes([(stat & 1) << 7, stat >> 1, 0x40, 0, 0, 0, 0, 0]), 0)]
      pm.send('can', can_list_to_can_capnp(msgs))
      pm.send('carControl', messaging.new_message('carControl', valid=True))
      time.sleep(0.002)
      CS, RD = card.state_update()
      CS.canValid = True                 # only a few of the car's messages are sent here
      card.state_publish(CS, RD)
      card.controls_update(CS, card.sm['carControl'])
      shown += [m.whiskersCarState.wheelStraightens for m in messaging.drain_sock(states)]
      for event in messaging.drain_sock(sent):
        for m in event.sendcan:
          if m.address == 0x390:
            asked.append((m.dat[0] & 0xF, int.from_bytes(m.dat[1:3], "little", signed=True) / 10))
            stat = answers(asked[-1][0], stat)
          elif m.address == 0x340:
            torques.add(((int.from_bytes(m.dat[:4], "little") >> 16) & 0x7FF) - 1024)
          assert m.address != EMS_366   # the car stands: nobody has to hear a false speed
      if stat == 5:
        angle += 0.3 * (asked[-1][1] - angle)
    assert [s for s, _ in asked[:2]] == [0, 0] and asked[-1][0] == 7 and stat == 7 and abs(angle) < 1 and torques == {0}, (asked[:3], asked[-3:], angle)
    assert min(a for _, a in asked) == -PAST and any(shown) and not shown[0] and not shown[-1]
    for _ in range(100):
      if (result := Params().get(STRAIGHTEN_RESULT)) and "rests" in result:
        break
      time.sleep(0.01)
    assert result["end"] == "done" and result["start"] == 120.0, result
