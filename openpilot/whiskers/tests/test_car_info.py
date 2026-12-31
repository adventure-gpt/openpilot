"""What the car's own sensors say: from CAN frames to whiskersCarState, the rain and ice notices, and what the screen makes of it."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("RAYLIB_BACKEND", "headless")  # before raylib is imported

import openpilot.cereal.messaging as messaging
from opendbc.can import CANPacker
from opendbc.car.car_helpers import interfaces
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.pandad import can_list_to_can_capnp
from openpilot.selfdrive.selfdrived.events import AudibleAlert
from openpilot.whiskers import lines_hidden, notices, rain_ice
from openpilot.whiskers.car_state import MESSAGES, CarSignals
from openpilot.whiskers.lights_off import LightsOff
from openpilot.whiskers.lines_hidden import LinesHidden
from openpilot.whiskers.tests.test_dm_off import sonata_cp

MPH = 0.44704
PSI = 6.894757
SECOND = 1_000_000_000

# a Sonata on a dry, mild day, as its messages say it
CAR = {
  "CLU11": {"CF_Clu_SPEED_UNIT": 1},  # mph
  "CGW1": {},
  "CGW2": {"CF_Gway_WiperParkPosition": 1},
  "DATC11": {"CR_Datc_OutTempC": 21.5},
  "TPMS11": {"UNIT": 0, "PRESSURE_FL": 35, "PRESSURE_FR": 36, "PRESSURE_RL": 34, "PRESSURE_RR": 35},
  "Navi_HU": {"SpeedLim_Nav_Clu": 45},
}


class Bus:
  """CAN as card receives it: batches of frames with a time, built from the DBC."""

  def __init__(self):
    self.interface = interfaces[sonata_cp().carFingerprint](sonata_cp())
    self.signals = CarSignals(self.interface)
    self.packer = CANPacker("hyundai_can_generated")
    self.now = 100 * SECOND

  def send(self, car: dict, seconds: float = 0.1, bus: int = 0):
    for _ in range(max(1, round(seconds * 10))):
      self.now += SECOND // 10
      frames = [self.packer.make_can_msg(name, bus, values) for name, values in car.items()]
      self.signals.update([(self.now, [(address, data, src) for address, data, src in frames])])
    return self.state()

  def state(self):
    msg = messaging.new_message('whiskersCarState')
    self.signals.fill(msg.whiskersCarState)
    return msg.whiskersCarState.as_reader()


def car(**changes) -> dict:
  return {name: values | changes.get(name, {}) for name, values in CAR.items()}


class TestSignals(OpenpilotTestCase):
  def test_a_normal_day(self):
    state = Bus().send(CAR, 1.0)
    assert state.wipers == "off" and state.headlights == "off"
    assert state.outsideTempValid and state.outsideTemp == 21.5
    assert [round(p / PSI) for p in state.tirePressures] == [35, 36, 34, 35]
    assert list(state.tireLow) == [False] * 4
    self.assertAlmostEqual(state.dashSpeedLimit, 45 * MPH, places=3)

  def test_wiper_switches(self):
    for signal, expected in (("CF_Gway_WiperIntSw", "intermittent"), ("CF_Gway_WiperLowSw", "low"), ("CF_Gway_WiperHighSw", "high")):
      assert Bus().send(car(CGW1={signal: 1}), 0.5).wipers == expected, signal

  def test_auto_wipers_count_while_they_move(self):
    bus = Bus()
    auto = car(CGW1={"CF_Gway_WiperAutoSw": 1})
    assert bus.send(auto, 1.0).wipers == "off"
    away = car(CGW1={"CF_Gway_WiperAutoSw": 1}, CGW2={"CF_Gway_WiperParkPosition": 0})
    assert bus.send(away, 0.6).wipers == "intermittent"
    assert bus.send(auto, 8.0).wipers == "intermittent", "a slow interval pauses this long"
    assert bus.send(auto, 3.0).wipers == "off"

  def test_auto_wipers_are_unknown_without_the_arm(self):
    bus = Bus()
    message = car(CGW1={"CF_Gway_WiperAutoSw": 1})
    del message["CGW2"]
    assert bus.send(message, 1.0).wipers == "unknown"
    # and an arm that was never seen at rest says nothing
    assert Bus().send(car(CGW1={"CF_Gway_WiperAutoSw": 1}, CGW2={"CF_Gway_WiperParkPosition": 0}), 1.0).wipers == "unknown"

  def test_headlights(self):
    for signal in ("CF_Gway_HeadLampLow", "CF_Gway_HeadLampHigh"):
      assert Bus().send(car(CGW1={signal: 1}), 0.5).headlights == "on"

  def test_temperature_must_be_plausible(self):
    for raw, valid in ((-41.0, False), (-40.0, True), (60.0, True), (61.0, False), (86.5, False)):
      state = Bus().send(car(DATC11={"CR_Datc_OutTempC": raw}), 0.5)
      assert state.outsideTempValid == valid, raw

  def test_tires(self):
    state = Bus().send(car(TPMS11={"PRESSURE_FL": 255, "PRESSURE_FR": 0, "PRESSURE_RL": 26, "PRESSURE_RR": 200, "POS_RL_W_LAMP": 1,
                                   "TREAD_W_LAMP": 1}), 0.5)
    assert [round(p / PSI) for p in state.tirePressures] == [0, 0, 26, 0], "0, 0xFF and 1379 kPa are no readings"
    assert list(state.tireLow) == [False, False, True, False]
    nothing = Bus().send(car(TPMS11={"PRESSURE_FL": 255, "PRESSURE_FR": 255, "PRESSURE_RL": 255, "PRESSURE_RR": 255}), 0.5)
    assert list(nothing.tirePressures) == []
    other_unit = Bus().send(car(TPMS11={"UNIT": 1, "POS_FL_W_LAMP": 1}), 0.5)
    assert list(other_unit.tirePressures) == [] and list(other_unit.tireLow) == [True, False, False, False], "the warning needs no unit"

  def test_speed_limit(self):
    for value, unit, expected in ((65, 1, 65 * MPH), (100, 0, 100 / 3.6), (0, 1, 0), (255, 1, 0), (110, 1, 0), (110, 0, 110 / 3.6)):
      state = Bus().send(car(Navi_HU={"SpeedLim_Nav_Clu": value}, CLU11={"CF_Clu_SPEED_UNIT": unit}), 0.5)
      self.assertAlmostEqual(state.dashSpeedLimit, expected, places=3, msg=f"{value} {unit}")
    without_unit = car()
    del without_unit["CLU11"]
    assert Bus().send(without_unit, 0.5).dashSpeedLimit == 0

  def test_missing_messages_stay_unknown(self):
    state = Bus().state()
    assert state.wipers == "unknown" and state.headlights == "unknown" and not state.outsideTempValid
    assert not state.tirePressures and not state.tireLow and state.dashSpeedLimit == 0
    for missing in MESSAGES:
      message = car()
      del message[missing]
      Bus().send(message, 1.0)  # nothing fails

  def test_other_buses_are_not_heard(self):
    assert Bus().send(CAR, 1.0, bus=2).wipers == "unknown"

  def test_a_message_that_stops_is_forgotten(self):
    bus = Bus()
    bus.send(CAR, 1.0)
    rest = car()
    del rest["DATC11"]
    assert bus.send(rest, 4.0).outsideTempValid
    state = bus.send(rest, 2.0)
    assert not state.outsideTempValid and state.wipers == "off" and state.tirePressures

  def test_all_of_can_stops(self):
    bus = Bus()
    bus.send(CAR, 1.0)
    bus.signals.update([(bus.now + 30 * SECOND, [])])
    assert bus.state().wipers == "unknown" and not bus.state().tireLow

  def test_the_car_port_is_left_alone(self):
    """Listening must not add a message that the car port then requires, or CAN would be invalid without it."""
    bus = Bus()
    before = {name: set(parser.addresses) for name, parser in bus.interface.can_parsers.items()}
    bus.send(CAR, 1.0)
    assert {name: set(parser.addresses) for name, parser in bus.interface.can_parsers.items()} == before
    assert all(state.ignore_alive for state in bus.signals.parser.message_states.values())

  def test_another_brand(self):
    from opendbc.car.toyota.values import CAR as TOYOTA
    interface = interfaces[TOYOTA.TOYOTA_COROLLA_TSS2](interfaces[TOYOTA.TOYOTA_COROLLA_TSS2].get_non_essential_params(TOYOTA.TOYOTA_COROLLA_TSS2))
    signals = CarSignals(interface)
    signals.update([(SECOND, [])])
    msg = messaging.new_message('whiskersCarState')
    signals.fill(msg.whiskersCarState)
    assert signals.parser is None and msg.whiskersCarState.wipers == "unknown"

  def test_a_failure_leaves_card_alone(self):
    bus = Bus()
    bus.signals.update([(SECOND, "not frames")])
    assert bus.signals.parser is None and bus.state().wipers == "unknown"


class TestCard(OpenpilotTestCase):
  def test_from_the_can_socket_to_the_message(self):
    """The real card: CAN in, whiskersCarState out."""
    from openpilot.selfdrive.car.card import Car
    CP = sonata_cp()
    interface = interfaces[CP.carFingerprint](CP)
    card = Car(CI=interface, RI=interfaces[CP.carFingerprint].RadarInterface(CP))
    out = messaging.sub_sock('whiskersCarState', timeout=100)
    pm = messaging.PubMaster(['can'])
    packer = CANPacker("hyundai_can_generated")
    received = None
    for frame in range(100):
      frames = [packer.make_can_msg(name, 0, values) for name, values in car(DATC11={"CR_Datc_OutTempC": -3.0}).items()]
      pm.send('can', can_list_to_can_capnp(frames))
      time.sleep(0.005)
      CS, RD = card.state_update()
      card.state_publish(CS, RD)
      for msg in messaging.drain_sock(out):
        if msg.whiskersCarState.outsideTempValid:
          received = msg.whiskersCarState
      if received is not None and frame > 20:
        break
    assert received is not None and received.outsideTemp == -3.0 and len(received.tirePressures) == 4


class Drive:
  """The rain and ice notice on a clock of its own, hearing whiskersCarState as selfdrived does."""

  def __init__(self, source: rain_ice.RainIce | None = None, memory: Path | None = None, now: float = 0.0):
    self.now = now
    self.source = source or rain_ice.RainIce(memory=memory or Path(tempfile.mkdtemp()) / "memory.json")
    self.source.clock = lambda: self.now
    self.sm = messaging.SubMaster(['whiskersCarState'])
    self.said: list[tuple[float, str]] = []
    self.alert_type = ""

  def run(self, seconds: float, wipers="off", temperature: float | None = 20.0, heard=True, valid=True, covered=False, step=0.5, board=None, speed=15.0):
    car = messaging.new_message('carState').carState
    car.vEgo = speed
    for _ in range(round(seconds / step)):
      self.now += step
      msg = messaging.new_message('whiskersCarState', valid=valid)
      msg.whiskersCarState.wipers = wipers
      if temperature is not None:
        msg.whiskersCarState.outsideTempValid, msg.whiskersCarState.outsideTemp = True, temperature
      self.sm.update_msgs(self.now, [msg.as_reader()] if heard else [])
      if board is None:
        alert = self.source.update(self.sm, car, False, "other" if covered else self.alert_type, False)
      else:
        alert = board.update(self.sm, car, False, self.alert_type, False)
      if alert is not None and (not self.said or self.alert_type != alert.alert_type):
        self.said.append((self.now, alert.alert_text_1))
      self.alert_type = "" if alert is None else alert.alert_type
    return [text for _, text in self.said]


class TestRain(OpenpilotTestCase):
  def test_after_a_minute_of_wiping(self):
    drive = Drive()
    assert drive.run(59, wipers="low") == []
    assert drive.run(2, wipers="low") == ["Rain: Leave More Room"]

  def test_a_wipe_or_washing_says_nothing(self):
    drive = Drive()
    for _ in range(5):
      drive.run(10, wipers="intermittent")
      drive.run(120)
    assert drive.said == []

  def test_short_pauses_are_the_same_rain(self):
    drive = Drive()
    for _ in range(5):
      drive.run(12, wipers="intermittent")
      drive.run(8)
    assert drive.run(1) == ["Rain: Leave More Room"]

  def test_once_and_again_only_after_a_long_dry_spell(self):
    drive = Drive()
    drive.run(300, wipers="high")
    drive.run(600)
    assert drive.run(300, wipers="high") == ["Rain: Leave More Room"]
    drive.run(rain_ice.AGAIN_AFTER + 30)
    assert drive.run(90, wipers="high") == ["Rain: Leave More Room"] * 2

  def test_it_is_shown_for_a_while_and_waits_for_other_alerts(self):
    drive = Drive()
    drive.run(61, wipers="low")
    drive.run(2, wipers="low", covered=True)
    assert drive.alert_type == "whiskersRain/warning"
    drive.run(rain_ice.SHOW_SECONDS + 1, wipers="low")
    assert drive.alert_type == ""
    covered = Drive()
    covered.run(60 + rain_ice.GIVE_UP_SECONDS + 5, wipers="low", covered=True)
    assert covered.source.rain.due_since is None, "old news isn't kept forever"

  def test_no_message_no_notice(self):
    drive = Drive()
    drive.run(200, wipers="unknown", temperature=None)
    drive.run(200, wipers="high", temperature=-5, heard=False)
    drive.run(200, wipers="high", temperature=-5, valid=False)
    assert drive.said == []

  def test_a_stale_message_stops_counting(self):
    drive = Drive()
    drive.run(40, wipers="high")
    drive.run(120, heard=False)
    assert drive.run(40, wipers="high") == []


class TestIce(OpenpilotTestCase):
  def test_near_freezing(self):
    drive = Drive()
    drive.run(60, temperature=3.5)
    assert drive.said == []
    assert drive.run(15, temperature=3.0) == ["Ice Possible"]

  def test_one_odd_reading_says_nothing(self):
    drive = Drive()
    drive.run(5, temperature=-10)
    assert drive.run(30) == []

  def test_once_while_it_hovers(self):
    drive = Drive()
    for _ in range(100):
      drive.run(30, temperature=2)
      drive.run(30, temperature=4)
    assert [text for _, text in drive.said] == ["Ice Possible"]
    drive.run(rain_ice.AGAIN_AFTER + 30, temperature=12)
    assert drive.run(30, temperature=1) == ["Ice Possible"] * 2

  def test_alert_is_quiet_and_small(self):
    drive = Drive()
    drive.run(10, temperature=0)
    alert = None
    for _ in range(4):
      drive.run(0.5, temperature=0)
      alert = drive.source.update(drive.sm, messaging.new_message('carState', carState={'vEgo': 15.0}).carState, False, "", False) or alert
    assert alert.audible_alert == AudibleAlert.none
    assert alert.alert_text_2 == "" and alert.event_type is None, "an event type would have it cleared while not engaged"


class TestStopsOnTheWay(OpenpilotTestCase):
  """Every start of the car is a new process that knows nothing. The evening of 2026-12-29: five starts in 35 minutes, all of them in the cold."""

  def setUp(self):
    super().setUp()
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.memory = Path(folder.name) / "memory.json"

  def start(self, now: float) -> Drive:
    return Drive(memory=self.memory, now=now)

  def test_not_while_parked(self):
    drive = self.start(100)
    assert drive.run(900, temperature=0, wipers="low", speed=0.0) == []
    assert drive.run(2, temperature=0, wipers="low") == ["Ice Possible"], "but at once when it drives off"
    drive.run(10, temperature=0, wipers="low")
    assert [text for _, text in drive.said] == ["Ice Possible", "Rain: Leave More Room"]

  def test_five_starts_say_it_once(self):
    said = []
    for minute in (15, 18, 21, 38, 49):
      said += self.start(minute * 60.0).run(150, temperature=1, wipers="low")
    assert said == ["Ice Possible", "Rain: Leave More Room"]

  def test_the_next_morning_and_after_a_restart_it_is_said_again(self):
    assert self.start(100).run(60, temperature=1) == ["Ice Possible"]
    assert self.start(160 + rain_ice.SAME_TRIP - 60).run(60, temperature=1) == []
    assert self.start(400 + 2 * rain_ice.SAME_TRIP).run(60, temperature=1) == ["Ice Possible"]
    assert self.start(20).run(60, temperature=1) == ["Ice Possible"], "the clock began anew"

  def test_cut_off_before_it_was_read(self):
    assert self.start(100).run(12, temperature=1) == ["Ice Possible"]
    assert self.start(200).run(60, temperature=1) == ["Ice Possible"]

  def test_warm_for_long_in_between(self):
    self.start(100).run(60, temperature=1)
    drive = self.start(200)
    drive.run(rain_ice.AGAIN_AFTER + 30, temperature=12)
    assert drive.run(30, temperature=1) == ["Ice Possible"]

  def test_a_damaged_or_forbidden_memory(self):
    for text in ("", "{", "[]", "5", "null", '{"whiskersIce/warning": "x"}', '{"whiskersIce/warning": null}', '{"other": 1}'):
      self.memory.write_text(text)
      assert self.start(100).run(60, temperature=1) == ["Ice Possible"], text
    self.memory = self.memory.parent / "no such folder" / "memory.json"
    for _ in range(2):
      assert self.start(100).run(60, temperature=1) == ["Ice Possible"]


class TestLightsOff(OpenpilotTestCase):
  """The messages are real ones, the car's go through the parser."""
  SWITCH = {"off": (0, 0), "parking": (1, 0), "low": (2, 1), "auto": (3, 1)}  # as measured in the car: the switch, the low beam

  def setUp(self):
    super().setUp()
    self.source, self.heard, self.shown = LightsOff(), [], ""
    self.sm = messaging.SubMaster(['whiskersCarState', 'wideRoadCameraState'])

  def drive(self, seconds, switch="off", sensor=1, light=2.0, speed=10.0, camera=True, covered=False):
    position, low = self.SWITCH[switch]
    state = Bus().send(car(CGW1={"CF_Gway_LightSwState": position, "CF_Gway_HeadLampLow": low}, CGW2={"CF_Gway_AutoLightValue": sensor}), 0.3)
    assert state.lightSwitch == switch and state.darkOutside == bool(sensor)
    picture = messaging.new_message('wideRoadCameraState')
    picture.wideRoadCameraState.exposureValPercent = 100.0 - light
    self.sm.data.update({'whiskersCarState': state, 'wideRoadCameraState': picture.wideRoadCameraState.as_reader()})
    for name, known in (('whiskersCarState', True), ('wideRoadCameraState', camera)):
      self.sm.alive[name] = self.sm.valid[name] = known
    CS = messaging.new_message('carState').carState
    CS.vEgo = speed
    texts = set()
    for _ in range(round(seconds * 100)):
      alert = self.source.update(self.sm, CS, False, self.shown, False)
      if alert is not None and not self.shown and not covered:
        self.heard.append(alert.alert_text_1)
      self.shown = alert.alert_type if alert is not None and not covered else ""
      texts |= {alert.alert_text_1} if alert is not None else set()
    return texts

  def test_switch_positions(self):
    for switch, expected in (("off", {"Headlights Are Off"}), ("parking", {"Only Parking Lights Are On"}), ("low", set()), ("auto", set())):
      self.source = LightsOff()
      assert self.drive(5, switch) == expected, switch

  def test_only_in_the_dark_and_moving(self):
    for name, how in (("parked", {"speed": 1.0}), ("rain by day", {"light": 60.0}), ("the sensor says day", {"sensor": 0}), ("no camera", {"camera": False})):
      assert not self.drive(10, **how), name
    assert not self.drive(2.5) and not self.drive(1, light=30.0) and not self.drive(2.5), "a bridge"

  def test_again_every_two_minutes_until_they_are_on(self):
    self.drive(250)
    assert self.heard == ["Headlights Are Off"] * 2
    assert not self.drive(200, "low")
    assert self.drive(4) == {"Headlights Are Off"}

  def test_waits_for_other_alerts(self):
    self.drive(10, covered=True)
    self.drive(5)
    assert self.heard == ["Headlights Are Off"]

  def test_it_has_a_setting(self):
    params = Params()
    params.remove("WhiskersLightsOff")
    assert notices.Notices(params).on["WhiskersLightsOff"]
    params.put_bool("WhiskersLightsOff", False, block=True)
    assert not notices.Notices(params).on["WhiskersLightsOff"]


class TestLinesHidden(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.source, self.heard, self.shown = LinesHidden(), [], ""
    self.sm = messaging.SubMaster(['whiskersCarState', 'modelV2'])

  def drive(self, seconds, left=0.35, right=0.35, temperature: float | None = -1.0, speed=12.0, engaged=True, changing="off", alive=True, covered=False,
            wipers="low"):
    msg = messaging.new_message('modelV2')
    msg.modelV2.laneLineProbs = [0.9, left, right, 0.9]  # the outer ones are no lines of this lane
    msg.modelV2.meta.laneChangeState = changing
    state = messaging.new_message('whiskersCarState')
    state.whiskersCarState.wipers = wipers
    if temperature is not None:
      state.whiskersCarState.outsideTempValid, state.whiskersCarState.outsideTemp = True, temperature
    self.sm.data.update({'modelV2': msg.as_reader().modelV2, 'whiskersCarState': state.as_reader().whiskersCarState})
    for name in ('modelV2', 'whiskersCarState'):
      self.sm.alive[name] = self.sm.valid[name] = alive
    CS = messaging.new_message('carState').carState
    CS.vEgo = speed
    for i in range(round(seconds * 100)):
      self.sm.updated['modelV2'] = i % 5 == 0
      alert = self.source.update(self.sm, CS, engaged, self.shown, False)
      if alert is not None and not self.shown and not covered:
        self.heard.append(alert.alert_text_1)
      self.shown = alert.alert_type if alert is not None and not covered else ""
    return len(self.heard)

  def test_wheel_tracks_in_the_snow(self):
    """The model takes them for lines, and is 0.35 sure."""
    assert self.drive(3.9) == 0 and self.drive(6) == 1
    assert self.heard == ["Lane Lines Hard to See: Hold the Wheel"]
    assert self.drive(lines_hidden.AGAIN_AFTER - 10) == 1 and self.drive(25) == 2

  def test_the_clear_morning_after_the_snow(self):
    """The wipers stay off, and the model is as sure of the wheel tracks as while it snows. It has to go on for longer then."""
    assert self.drive(7.9, wipers="off") == 0 and self.drive(6, wipers="off") == 1
    self.source, self.shown = LinesHidden(), ""
    for _ in range(6):  # worn paint, as on a drive without snow
      self.drive(5, wipers="off")
      self.drive(12, wipers="off", left=0.97)
    assert len(self.heard) == 1

  def test_snow_that_fell_a_while_ago(self):
    self.drive(1, engaged=False)
    assert self.drive(lines_hidden.WIPED_WITHIN / 2, wipers="off", left=0.95) == 0
    assert self.drive(7, wipers="off") == 1
    self.source = LinesHidden()
    self.drive(1, engaged=False)
    self.drive(lines_hidden.WIPED_WITHIN, wipers="off", left=0.95)
    assert self.drive(7, wipers="off") == 1
    assert self.drive(7, wipers="off") == 2

  def test_one_line_is_enough(self):
    for name, how in (("left", {"left": 0.95}), ("right", {"right": 0.95})):
      assert self.drive(30, **how) == 0, name

  def test_when_it_does_not_matter(self):
    for name, how in (("warm", {"temperature": 12.0}), ("no thermometer", {"temperature": None}), ("he steers", {"engaged": False}), ("slow", {"speed": 9.0}),
                      ("changing lanes", {"changing": "laneChangeStarting"}), ("no word from the model", {"alive": False})):
      assert self.drive(30, left=0.0, right=0.0, **how) == 0, name

  def test_a_crossing(self):
    for _ in range(6):
      self.drive(2, left=0.1, right=0.1)
      self.drive(12, left=0.97)
    assert self.heard == []

  def test_it_ends_when_he_takes_over(self):
    self.drive(8)
    assert self.shown
    self.drive(0.1, engaged=False)
    assert not self.shown

  def test_waits_for_other_alerts(self):
    self.drive(15, covered=True)
    self.drive(3)
    assert len(self.heard) == 1

  def test_it_has_a_setting(self):
    params = Params()
    params.remove("WhiskersLinesHidden")
    assert notices.Notices(params).on["WhiskersLinesHidden"]
    params.put_bool("WhiskersLinesHidden", False, block=True)
    assert not notices.Notices(params).on["WhiskersLinesHidden"]


class TestSetting(OpenpilotTestCase):
  def test_on_by_default_and_can_be_switched_off(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.enterContext(mock.patch.object(rain_ice.Paths, "shm_path", return_value=folder.name))
    params = Params()
    for value, expected in ((None, ["Ice Possible"]), (True, ["Ice Possible"]), (False, [])):
      if value is None:
        params.remove("WhiskersRainIce")
      else:
        params.put_bool("WhiskersRainIce", value, block=True)
      board = notices.Notices(params)
      board.sources = [(name, source) for name, source in board.sources if name == "WhiskersRainIce"]  # the others want other messages
      (Path(folder.name) / "whiskers_rain_ice.json").unlink(missing_ok=True)
      drive = Drive(board.sources[0][1])
      assert drive.run(30, temperature=-2, board=board) == expected, value


class TestScreen(OpenpilotTestCase):
  def test_distance_words_and_colors(self):
    from openpilot.selfdrive.ui.ui_state import ui_state
    from openpilot.selfdrive.ui.whiskers.overlays.car_data import LIGHT_RED
    from openpilot.selfdrive.ui.whiskers.overlays.lead_marker import LeadMarker
    from openpilot.whiskers import theme
    ui_state.is_metric = False
    assert LeadMarker._describe(26.0, 0.0, True)[:2] == ("85 ft", "")
    distance, closing, radar, color = LeadMarker._describe(40.0, -5.0, False)
    assert (distance, closing, radar) == ("130 ft", "closing 11 mph", False) and color == theme.TEXT
    assert LeadMarker._describe(15.0, -5.0, True)[3] == theme.AMBER
    assert LeadMarker._describe(8.0, -5.0, True)[3] == LIGHT_RED
    assert LeadMarker._describe(30.0, 3.0, True)[1] == "", "pulling away is no news"
    ui_state.is_metric = True
    assert LeadMarker._describe(26.0, -5.0, True)[:2] == ("26 m", "closing 18 km/h")
    ui_state.is_metric = False

  def test_a_value_is_held_for_a_moment(self):
    from openpilot.selfdrive.ui.ui_state import ui_state
    from openpilot.selfdrive.ui.whiskers.overlays.car_data import Held
    held = Held(0.05)
    assert held(None) is None and held(5) == 5 and held(None) == 5
    time.sleep(0.1)
    assert held(None) is None
    assert held(5) == 5
    ui_state.started_time += 1
    assert held(None) is None, "nothing is left from the drive before"


if __name__ == "__main__":
  unittest.main()
