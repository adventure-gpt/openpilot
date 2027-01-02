"""The parked lock test, against panda's real safety code, a pretend power steering and the real card.py"""
import json
import time
from itertools import pairwise
from types import SimpleNamespace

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
from openpilot.whiskers.box_cmd import CARRIER, COMMAND, frames
from openpilot.whiskers.spas_parked_test import GIVE_UP, HOLD_STEPS, PARKED, PARKED_HOLD, PARKED_RESULT, SAS11, STEPS, ParkedTest, create
from openpilot.whiskers.spas_steering import MDPS11, SPEED_ONE, SpasSteering
from openpilot.whiskers.spas_sweep_test import SWEEP
from openpilot.whiskers.speed_steps import FLAGS
from openpilot.whiskers.tests.test_spas_steering import SONATA, params_of_car

ButtonType = structs.CarState.ButtonEvent.Type
WHOLE = 75  # s, longer than the test


def answers(state, stat):
  """as the car: after a cancel it takes nothing but 3"""
  if stat == 7 and state not in (3, 7):
    return 7
  return {0: 2, 1: 2, 2: 2, 3: 3, 4: 4, 5: 5, 7: 7}[state]


class Parked:
  def __init__(self, eps=answers, param=SONATA & ~HyundaiSafetyFlags.STEER_AFTER_BRAKING | HyundaiSafetyFlags.SPAS_TEST | SPAS_CAPS[45], stat=1, angle=-6.0,
               end=474.0):
    self.eps, self.stat, self.angle, self.end, self.follow = eps, stat, angle, end, 0.3
    self.gear, self.lamp, self.t, self.hand = 0, 0, 0, 0
    self.echo, self.sent, self.refused, self.offs, self.saved = [], [], [], 0, None
    self.enabled = self.quiet = False
    self.cs = SimpleNamespace(gearShifter="park", standstill=True, vEgo=0.0, brakePressed=True, parkingBrake=True, seatbeltUnlatched=False, doorOpen=False,
                              steeringPressed=False, canValid=True, steerFaultTemporary=False, steerFaultPermanent=False, steeringTorqueEps=0.0,
                              steeringTorque=0.0, steeringRateDeg=0.0, steeringAngleDeg=angle, buttonEvents=[])
    self.panda = libsafety_py.libsafety
    self.panda.set_safety_hooks(CarParams.SafetyModel.hyundai, param)
    self.panda.init_tests()
    self.test = ParkedTest(lambda r: setattr(self, "saved", json.loads(json.dumps(r))), lambda: setattr(self, "offs", self.offs + 1))

  def rx(self, address, data):
    self.panda.safety_rx_hook(libsafety_py.make_CANPacket(address, 0, data))
    return address, data, 0

  def step(self):
    self.t += 10000
    self.panda.set_timer(self.t % 2**32)
    raw = round(self.angle * 10) & 0xFFFF
    can, self.echo = self.echo, []
    if not self.quiet:
      can += [self.rx(SAS11, bytes([raw & 0xFF, raw >> 8, 0, 7, 0, 0])), self.rx(0x367, bytes([0, 0, 0, 0, 0x80 | self.gear, 0, 0, 0])),
              self.rx(MDPS11, bytes([(self.stat & 1) << 7 | self.lamp, 0x30 | self.stat >> 1, 0x40, 0, 0, 0, 0, 5]))]
    self.rx(0x386, bytes(8))
    self.panda.safety_a.state.brake_pressed = self.panda.safety_b.state.brake_pressed = self.cs.brakePressed
    self.panda.set_controls_allowed(self.enabled)
    self.cs.steeringAngleDeg = self.angle
    for m in self.test.update(self.cs, SimpleNamespace(enabled=self.enabled), None, can, False):
      passed = self.panda.safety_tx_hook(libsafety_py.make_CANPacket(m.address, m.src, m.dat))
      self.echo.append((m.address, m.dat, 128 if passed else 192))
      state, asked = m.dat[0] & 0xF, int.from_bytes(m.dat[1:3], "little", signed=True) / 10
      if not passed:
        self.refused.append((state, asked))
        continue
      self.sent.append((state, asked))
      self.stat = self.eps(state, self.stat)
      if self.stat == 5:
        self.angle = max(-self.end, min(self.end, self.angle + self.follow * (asked - self.angle)))

  def run(self, seconds):
    for _ in range(round(seconds * 100)):
      self.step()
    return self

  def until(self, side, target):
    for _ in range(WHOLE * 100):
      if self.test.step is not None and self.test.step[:2] == (side, target):
        return self.run(0.3)
      self.step()
    raise AssertionError(self.test.text)


class TestParked(OpenpilotTestCase):
  def tearDown(self):
    libsafety_py.libsafety.set_timer(0)
    super().tearDown()

  def check_done(self, car, start):
    assert car.saved["end"] == "done" and not car.refused, (car.saved["end"], car.refused[:3])
    asked = [a for _, a in car.sent]
    assert (min(asked), max(asked)) == (-420.0, 420.0) and abs(car.angle) < 1 and car.sent[0][1] == start
    assert max(abs(b - a) for a, b in pairwise(asked)) <= 1.91
    assert [p["target"] for p in car.saved["phases"] if p["target"] is not None] == [s[1] for s in STEPS]
    assert asked.index(420.0) < asked.index(-420.0)
    assert [s for s, _ in car.sent[-45:]] == [7] * 45 and car.stat == 7 and car.test.over
    n = len(car.sent)
    car.run(30)
    assert len(car.sent) == n                                  # never again by itself

  def test_lock_to_lock(self):
    for stat, start in ((1, -6.0), (1, 31.6), (7, -31.6), (8, 0.0)):  # 7: after an earlier test
      car = Parked(stat=stat, angle=start)
      car.run(4.9)
      assert not car.sent and not car.offs and car.test.urgent
      car.run(0.3)
      assert car.sent and car.offs == 1                        # switched off as it begins
      self.check_done(car.run(WHOLE), start)
      assert car.test.text[0] == "Parked Lock Test Done"

  def test_ten_degree_hold(self):
    car = Parked()
    car.test = ParkedTest(lambda r: setattr(car, "saved", json.loads(json.dumps(r))), lambda: None, HOLD_STEPS)
    car.run(40)
    assert car.test.running and abs(car.angle - 10) < 1 and car.test.step[:2] == ("LEFT", 10)
    car.run(45)
    asked = [a for _, a in car.sent]
    assert car.saved["end"] == "done" and not car.refused and max(asked) == 10.0 and min(asked) >= -6.0 and abs(car.angle) < 1 and car.stat == 7
    assert sum(1 for s, a in car.sent if s == 5 and a == 10.0) * 0.02 > 59  # a minute at 10 degrees

  def test_titles(self):
    car, titles = Parked(), []
    for _ in range(WHOLE * 100):
      car.step()
      if car.test.text[0] not in titles:
        titles.append(car.test.text[0])
    for title in ("Wheel Turns by Itself in 5", "Wheel Turns by Itself in 1", "Parked Lock Test: LEFT 180°", "Parked Lock Test: LEFT 420°",
                  "Parked Lock Test: LEFT Done, Back to 0°", "Parked Lock Test: RIGHT 420°", "Parked Lock Test Done"):
      assert title in titles, (title, titles)

  def test_wheel_that_ends_earlier(self):
    car = Parked(end=405.0).run(WHOLE + 10)
    assert car.saved["end"] == "done" and not car.refused and car.saved["reached"] == {"LEFT": 405.0, "RIGHT": 405.0}
    car = Parked(end=200.0).run(WHOLE)
    assert car.saved["end"] == "notFollowing" and car.sent[-1][0] == 7 and not car.refused

  def test_every_condition(self):
    for change in ({"gearShifter": "reverse"}, {"standstill": False}, {"brakePressed": False}, {"parkingBrake": False}, {"seatbeltUnlatched": True},
                   {"doorOpen": True}, {"steeringPressed": True}, {"canValid": False}, {"vEgo": 0.5}, {"steerFaultTemporary": True}):
      car = Parked()
      before = vars(car.cs).copy()
      vars(car.cs).update(change)
      car.run(10)
      assert not car.sent and car.test.text[0] == "Parked Lock Test: Armed" and car.test.text[1] and car.test.ended is None, change
      vars(car.cs).update(before)
      assert car.run(5.5).sent                                 # a fault while the car starts doesn't end it, either

  def test_every_end_while_it_runs(self):
    for change, why in (({"steeringPressed": True}, "hand"), ({"brakePressed": False}, "brakePedal"), ({"doorOpen": True}, "doors"),
                        ({"gearShifter": "drive"}, "park"), ({"steerFaultTemporary": True}, "fault"), ({"steeringTorqueEps": 81.0}, "motorOutput"),
                        ({"steeringRateDeg": -251.0}, "wheelSpeed"), ({"parkingBrake": False}, "parkingBrake"), ({"vEgo": 2.0}, "standing"),
                        ({"buttonEvents": [SimpleNamespace(type=SimpleNamespace(raw=ButtonType.cancel), pressed=True)]}, "cancel")):
      for when in (5.2, 6.5, None):                            # the handshake, its end, and with the wheel far to the left
        car = Parked()
        if when is None:
          car.until("LEFT", 360)
        else:
          car.run(when)
        before, n = vars(car.cs).copy(), len(car.sent)
        vars(car.cs).update(change)
        car.run(0.02)
        assert [s for s, _ in car.sent[n:]] and car.sent[-1][0] == 7 and not car.refused, (change, when)
        car.run(1)
        vars(car.cs).update({k: v for k, v in before.items() if k != "steeringAngleDeg"})
        car.run(20)
        assert car.saved["end"] == why and all(s == 7 for s, _ in car.sent[n + 1:]) and 48 <= len(car.sent) - n <= 52, (change, when, car.saved["end"])
        assert car.test.text[0] == "Parked Lock Test Ended" and car.offs

  def test_lamp_engaged_and_silence(self):
    for change, why in (({"lamp": 1}, "warningLight"), ({"enabled": True}, "openpilotOff"), ({"quiet": True}, "notFollowing")):
      car = Parked()
      vars(car).update(change)
      assert not car.run(8).sent
      car = Parked().until("RIGHT", -90)
      vars(car).update(change)
      car.run(2)
      assert car.saved["end"] == why and car.sent[-1][0] == 7

  def test_power_steering(self):
    car = Parked(eps=lambda state, stat: 1).run(20)
    assert car.saved["end"] == "noReaction" and {s for s, _ in car.sent} == {0, 1, 2, 7}
    car = Parked(eps=lambda state, stat: 7, stat=7).run(20)
    assert car.saved["end"] == "epsLeft"
    car = Parked().until("LEFT", 180)
    car.stat, car.eps = 8, lambda state, stat: 8
    car.run(1)
    assert car.saved["end"] == "epsLeft"

  def test_panda_refuses(self):
    car = Parked(param=SONATA).run(20)
    assert car.saved["end"] == "pandaRefused" and not [s for s, _ in car.sent if s != 7]

  def test_drives_off_or_waits_too_long(self):
    car = Parked()
    car.cs.gearShifter, car.cs.vEgo, car.cs.standstill = "drive", 2.0, False
    car.run(0.1)
    assert car.test.ended == "droveOff" and car.test.over and car.offs == 1 and not car.sent
    car = Parked()
    car.cs.parkingBrake = False
    car.run(GIVE_UP / 100 + 1)
    assert car.test.ended == "tooLate" and car.offs == 1
    car.cs.parkingBrake = True
    assert not car.run(10).sent

  def test_error_and_lost_controls(self):
    car = Parked().until("LEFT", 90)
    car.cs.steeringTorqueEps = None
    car.run(2)
    assert car.saved["end"] == "error" and car.sent[-1][0] == 7
    car = Parked().until("LEFT", 90)
    sends = [*car.test.lost_control(car.cs), *car.test.lost_control(car.cs)]
    assert [m.dat[0] & 0xF for m in sends] == [7] and car.saved["end"] == "controls"

  def test_create(self):
    CP = params_of_car()
    before = CP.safetyConfigs[-1].safetyParam
    Params().put_bool(SWEEP, True, block=True)
    assert create(CP, Params()) is None and CP.safetyConfigs[-1].safetyParam == before and Params().get_bool(SWEEP)
    Params().put_bool(PARKED, True, block=True)
    assert create(params_of_car(CAR.HYUNDAI_ELANTRA_2021), Params()) is None
    test = create(CP, Params())
    assert test is not None and CP.safetyConfigs[-1].safetyParam == before | 32 | SPAS_CAPS[45]
    test.finish("done")
    for _ in range(100):                                       # written in the background
      if not Params().get_bool(PARKED) and not Params().get_bool(SWEEP) and Params().get(PARKED_RESULT):
        break
      time.sleep(0.02)
    assert not Params().get_bool(PARKED) and not Params().get_bool(SWEEP) and Params().get(PARKED_RESULT)["end"] == "done"
    assert test.steps == list(STEPS)
    Params().put_bool(PARKED, True, block=True)
    Params().put_bool(PARKED_HOLD, True, block=True)
    assert create(params_of_car(), Params()).steps == list(HOLD_STEPS)


class TestRealCard(OpenpilotTestCase):
  def card(self):
    from openpilot.selfdrive.car.card import Car as Card
    CP = params_of_car()
    interface = interfaces[CP.carFingerprint]
    return Card(CI=interface(CP), RI=interface.RadarInterface(CP))

  def test_which_one_card_uses(self):
    card = self.card()
    assert card.parked is None and card.sweep is None and type(card.spas) is SpasSteering
    Params().put_bool(SWEEP, True, block=True)
    card = self.card()
    assert card.parked is None and card.spas is card.sweep is not None and card.straighten is None  # nothing else turns the wheel by angle
    Params().put_bool(PARKED, True, block=True)
    card = self.card()
    assert card.sweep is None and card.spas is card.parked is not None and type(card.spas_usual) is SpasSteering

  def test_the_speed_test_on_the_same_drive(self):
    """panda gets its flag when the car starts, and the usual angle steering is back after the parked test"""
    Params().put_bool(SPEED_ONE, True, block=True)
    for test, flag in ((None, FLAGS[9]), (SWEEP, 0), (PARKED, FLAGS[9])):
      if test is not None:
        Params().put_bool(test, True, block=True)
      assert flag == self.card().CP.alternativeExperience, test

  def test_the_whole_run(self):
    """With commands for the EPS speed box while it counts down and while the wheel turns"""
    Params().put_bool(PARKED, True, block=True)
    from openpilot.selfdrive.selfdrived.events import AlertStatus, Priority, sweep_test_alert
    card = self.card()
    card.initialized_prev = True
    packer = CANPacker("hyundai_can_generated")
    pm, sent = messaging.PubMaster(['can', 'carControl']), messaging.sub_sock('sendcan', conflate=False)
    sm = messaging.SubMaster(['whiskersCarState', 'carState'])
    stat, wheel, angles, titles, torques, drive = 1, -6.0, [], [], set(), 0
    commands, said = [(2, 3, 7), (1, 0, 8)], []
    for i in range(9000):
      out = [packer.make_can_msg("WHL_SPD11", 0, {f"WHL_SPD_{w}": 0.0 for w in ("FL", "FR", "RL", "RR")}),
             packer.make_can_msg("MDPS12", 0, {"CF_Mdps_ToiActive": 1, "CR_Mdps_StrColTq": 0, "CR_Mdps_OutTq": 0}),
             packer.make_can_msg("SAS11", 0, {"SAS_Angle": wheel}),
             packer.make_can_msg("TCS13", 0, {"DriverOverride": 2, "ACC_EQUIP": 1, "PBRAKE_ACT": 1}),
             packer.make_can_msg("CGW1", 0, {"CF_Gway_DrvSeatBeltSw": 1}),
             packer.make_can_msg("LVR12", 0, {"CF_Lvr_Gear": 5 if drive else 0}),
             (0x381, bytes([(stat & 1) << 7, stat >> 1, 0x40, 0, 0, 0, 0, 0]), 0)]
      pm.send('can', can_list_to_can_capnp(out))
      pm.send('carControl', messaging.new_message('carControl', valid=True))
      time.sleep(0.0005)
      CS, RD = card.state_update()
      CS.canValid = True
      card.state_publish(CS, RD)
      card.controls_update(CS, card.sm['carControl'])
      if (i == 200 and len(commands) == 2) or (card.parked is not None and card.parked.step == STEPS[3] and len(commands) == 1):
        op, value, ticket = commands.pop(0)
        Params().put(COMMAND, {"op": op, "value": value, "ticket": ticket, "at": time.monotonic()}, block=True)
      card.box.poll(card.params)
      if card.parked is not None:
        assert card.straighten is not None and card.straighten.frame == 0  # not beside the test, in Park
      if i == 100:
        assert str(CS.gearShifter) == "park" and CS.standstill and CS.brakePressed and CS.parkingBrake and not CS.seatbeltUnlatched, CS
      sm.update(0)
      title = sm['whiskersCarState'].sweepTitle
      if title and title not in titles:
        titles.append(title)
        alert = sweep_test_alert(sm, Priority.LOW)
        assert alert.alert_text_1 == title and (alert.alert_status == AlertStatus.userPrompt) == sm['whiskersCarState'].sweepUrgent
      for m in (m for e in messaging.drain_sock(sent) for m in e.sendcan):
        if m.address == 0x340:
          torques.add((m.dat[3] >> 3 & 1, (int.from_bytes(m.dat[:4], "little") >> 16) & 0x7FF))
        elif m.address == CARRIER:
          said.append(m.dat)
        elif m.address == 0x390:
          state = m.dat[0] & 0xF
          stat = {0: 2, 3: 3, 4: 4, 5: 5, 7: 7}[state]
          angles.append((state, int.from_bytes(m.dat[1:3], "little", signed=True) / 10))
          if state == 5:
            wheel += 0.5 * (angles[-1][1] - wheel)
      if card.parked is not None and card.parked.over and not drive:
        assert Params().get(PARKED_RESULT) is not None
        drive = i
      if drive and i > drive + 50:
        break
    assert drive and card.parked is None and type(card.spas) is SpasSteering and card.spas is card.spas_usual  # usual angle steering, without a restart
    asked = [a for _, a in angles]
    assert (min(asked), max(asked)) == (-420.0, 420.0) and abs(wheel) < 1 and angles[-1][0] == 7
    assert [d for d in said if d != b"\x01\x00"] == [*frames(2, 3, 7), *frames(1, 0, 8)]
    assert torques == {(0, 1024)}                              # never torque beside it
    assert titles[-1] == "Parked Lock Test Done" and "Parked Lock Test: RIGHT 420°" in titles and not Params().get_bool(PARKED)
