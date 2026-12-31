"""Attention (whiskers/attention.py), the stop when nobody answers, and the two chimes at a stop, over fake clocks and with real messages."""
from __future__ import annotations

from itertools import pairwise
from unittest.mock import MagicMock, patch

import openpilot.cereal.messaging as messaging
from openpilot.cereal import log
from opendbc.car.structs import car
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL, DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.selfdrived.events import EventName, Events
from openpilot.whiskers import attention, notices
from openpilot.whiskers.attention import AGAIN_SECONDS, ASK_SECONDS, STOP_AFTER_ASKING, STOP_AFTER_TURN, TURN_ALERT, Attention
from openpilot.whiskers.departures import GreenLight, LeadDeparture
from openpilot.whiskers.slowdowns import Slowdowns
from openpilot.whiskers.tests.test_dm_off import sonata_cp
from openpilot.whiskers.unanswered_stop import STOP_ACCEL, UnansweredStop

State = log.SelfdriveState.OpenpilotState
ButtonType = car.CarState.ButtonEvent.Type
Gear = car.CarState.GearShifter


def long_cp():
  CP = sonata_cp()
  CP.openpilotLongitudinalControl = True
  return CP


def car_state(v=20., button=None, **fields):
  CS = messaging.new_message('carState').carState
  CS.vEgo, CS.canValid, CS.standstill, CS.gearShifter = v, True, v == 0., Gear.drive
  for name, value in fields.items():
    setattr(CS, name, value)
  if button is not None:
    CS.init('buttonEvents', 1)
    CS.buttonEvents[0].type, CS.buttonEvents[0].pressed = button, True
  return CS.as_reader()


class SM(dict):
  """The parts of a SubMaster that are read."""
  def __init__(self):
    self.alive, self.valid, self.updated = {}, {}, {}
    self.put('userBookmark', messaging.new_message('userBookmark').userBookmark, updated=False)

  def put(self, service, data, alive=True, valid=True, updated=True):
    self[service] = data
    self.alive[service], self.valid[service], self.updated[service] = alive, valid, updated


class Drive:
  def __init__(self, minutes=30, stop=True, CP=None):
    params = Params()
    params.put("WhiskersAttentionCheck", minutes, block=True)
    params.put_bool("WhiskersUnansweredStop", stop, block=True)
    self.att = Attention(CP or long_cp(), params)
    self.sm, self.events = SM(), Events()
    self.alert = None

  def step(self, seconds=DT_CTRL, state=State.enabled, shown="", events=(), fresh=True, **cs):
    CS = car_state(**cs)
    for _ in range(max(round(seconds / DT_CTRL), 1)):
      self.events.clear()
      for name in events:
        self.events.add(name)
      self.alert = self.att.update(self.sm, CS, fresh, state, self.events, shown)
    return self.alert.alert_type.split("/")[-1] if self.alert else None

  def nearly_asked(self):
    self.att.idle = self.att.ask_after - 1.0

  def to_stop(self):
    self.nearly_asked()
    return self.step(1.0 + ASK_SECONDS + AGAIN_SECONDS + STOP_AFTER_ASKING + 0.1)


class TestAskAndStop(OpenpilotTestCase):
  def test_off(self):
    Params().put("WhiskersAttentionCheck", 0, block=True)
    Params().put_bool("WhiskersUnansweredStop", False, block=True)
    att = Attention(long_cp(), Params())
    assert att.ask_after == 0 and not att.may_stop
    sm, events = SM(), Events()
    att.idle = 1e6
    assert att.update(sm, car_state(), True, State.enabled, events, "") is None and att.state == "fine"

  def test_each_choice(self):
    for minutes in (10, 30, 60):
      drive = Drive(minutes)
      assert drive.att.ask_after == minutes * 60
      drive.att.idle = minutes * 60 - 1.0
      assert drive.step(0.9) is None and drive.att.state == "fine"
      assert drive.step(0.2) == "ask" and drive.att.state == "asking"

  def test_the_three_steps_and_the_stop(self):
    drive = Drive()
    drive.nearly_asked()
    assert drive.step(1.1) == "ask"
    assert drive.step(ASK_SECONDS) == "again"
    assert drive.step(AGAIN_SECONDS) == "unanswered" and drive.att.state == "unanswered" and drive.att.since_alert > 0
    assert drive.step(STOP_AFTER_ASKING - 1.0) == "unanswered"
    assert drive.step(1.0) == "stopping" and drive.att.state == "stopping"
    assert drive.step(v=0.) == "stopped" and drive.att.state == "stopped"

  def test_it_only_alerts_when_it_may_not_stop(self):
    for drive in (Drive(stop=False), Drive(CP=sonata_cp())):  # the setting off, or the car's own speed control
      assert drive.to_stop() == "unanswered"
      assert drive.step(60.) == "unanswered" and drive.att.state == "unanswered"

  def test_every_input_answers(self):
    inputs = [{"steeringPressed": True}, {"gasPressed": True}, {"brakePressed": True}, {"button": ButtonType.gapAdjustCruise},
              {"button": ButtonType.cancel}]
    for cs in inputs:
      drive = Drive()
      drive.nearly_asked()
      assert drive.step(2.0) == "ask", cs
      assert drive.step(**cs) is None and drive.att.state == "fine" and drive.att.since_input == 0 and drive.att.idle == 0, cs
      assert drive.to_stop() == "stopping"
      assert drive.step(**cs) is None and drive.att.state == "fine", f"{cs} doesn't end the stop"
    drive = Drive()
    drive.to_stop()
    drive.sm.updated['userBookmark'] = True  # the flag on the screen
    assert drive.step() is None and drive.att.state == "fine"

  def test_a_hand_on_the_wheel(self):
    drive = Drive()
    drive.step(2.0, steeringTorque=10.)
    drive.nearly_asked()
    for torque in (40., -20., 30.):  # road and column, not a hand
      assert drive.step(1.0, steeringTorque=torque) in (None, "ask")
      assert drive.att.since_input > 1
    assert drive.step(0.2, steeringTorque=140.) is None
    assert drive.att.since_input < 0.2
    mock_brand = sonata_cp()
    mock_brand.brand = "mazda"  # its sensor's units aren't known here
    drive = Drive(CP=mock_brand)
    drive.step(2.0)
    drive.step(1.0, steeringTorque=900.)
    assert drive.att.since_input > 2.9

  def test_one_noisy_frame_is_not_a_touch(self):
    drive = Drive()
    drive.step(2.0)
    drive.step(steeringTorque=200.)
    drive.step(1.0)
    assert drive.att.since_input > 3.0

  def test_after_the_stop_only_the_driver_goes_on(self):
    for go in ({"gasPressed": True}, {"button": ButtonType.resumeCruise}, {"button": ButtonType.setCruise}):
      drive = Drive()
      drive.to_stop()
      assert drive.step(v=0.) == "stopped"
      assert drive.step(v=0., steeringPressed=True) == "held" and drive.att.state == "stopped", "a hand on the wheel silences it, and it stays"
      assert drive.step(5.0, v=0.) == "held"
      assert drive.step(v=2.) == "held", "rolling on a slope doesn't let go"
      assert drive.step(v=0., **go) is None and drive.att.state == "fine", go

  def test_brake_disengages_and_everything_is_over(self):
    for state_after in (State.disabled,):
      drive = Drive()
      drive.to_stop()
      assert drive.step(state=state_after, brakePressed=True) is None and drive.att.state == "fine"
      drive.to_stop()
      drive.step(v=0.)
      assert drive.step(v=0., state=state_after) is None and drive.att.state == "fine"

  def test_nothing_while_disengaged(self):
    drive = Drive()
    drive.nearly_asked()
    assert drive.step(100., state=State.disabled) is None and drive.att.idle == 0

  def test_soft_and_immediate_disable(self):
    drive = Drive()
    drive.to_stop()
    assert drive.step(1.0, state=State.softDisabling, events=(EventName.commIssue,)) is None, "openpilot's own alert has the screen"
    assert drive.att.state == "stopping", "a passing fault doesn't forget the stop"
    assert drive.step() == "stopping"
    assert drive.step(state=State.disabled, events=(EventName.canError,)) is None and drive.att.state == "fine"
    drive = Drive()
    drive.nearly_asked()
    drive.step(1.0 + ASK_SECONDS + AGAIN_SECONDS + STOP_AFTER_ASKING - 1.0)
    assert drive.step(30., state=State.softDisabling, events=(EventName.commIssue,)) is None and drive.att.state == "unanswered", "no stop begins"

  def test_the_turn_alert(self):
    drive = Drive(minutes=0)
    turn = {"shown": TURN_ALERT, "events": (EventName.steerSaturated,)}
    assert drive.step(STOP_AFTER_TURN - 0.5, **turn) is None and drive.att.state == "unanswered"
    assert drive.step(0.5, shown="", events=()) is None, "a short gap is the same alert"
    assert drive.step(0.1, **turn) == "stopping"
    drive = Drive(minutes=0)
    drive.step(STOP_AFTER_TURN - 1.0, **turn)
    drive.step(steeringPressed=True)
    assert drive.step(STOP_AFTER_TURN - 1.0, **turn) is None and drive.att.state == "unanswered", "a touch starts over"
    drive = Drive(minutes=0)
    drive.step(STOP_AFTER_TURN - 1.0, **turn)
    drive.step(2.0)
    assert drive.step(2.0, **turn) is None, "after a long gap it is a new alert"
    drive = Drive(minutes=0, stop=False)
    assert drive.step(60., **turn) is None and drive.att.state == "unanswered"
    drive = Drive(minutes=0)
    assert drive.step(60., shown="steerTempUnavailableSilent/warning", events=(EventName.steerTempUnavailableSilent,)) is None
    assert drive.att.state == "fine", "no steering: not an alert that leads to a stop"

  def test_without_news_from_the_car_nothing(self):
    for cs in ({"fresh": False}, {"canValid": False}):
      drive = Drive()
      drive.to_stop()
      assert drive.step(1.0, **cs) is None and drive.att.state == "fine", cs
      drive.nearly_asked()
      assert drive.step(60., **cs) is None
    drive = Drive()
    drive.to_stop()
    assert drive.step(0.1, fresh=False) == "stopping", "a late message is not a lost car"

  def test_a_failure_turns_it_off(self):
    drive = Drive()
    drive.to_stop()
    with patch.object(Attention, "_update", side_effect=RuntimeError):
      assert drive.step() is None
    assert drive.step(60.) is None and drive.att.state == "fine" and drive.att.failed
    assert not drive.att.message(0, True).valid

  def test_message(self):
    drive = Drive()
    sent = []
    for frame in range(100):
      drive.step()
      msg = drive.att.message(frame, True)
      if msg is not None:
        sent.append(msg)
    assert len(sent) == 10 and all(m.valid and m.whiskersAttention.state == "fine" for m in sent)
    drive.nearly_asked()
    drive.step(1.1)
    assert drive.att.message(101, True).whiskersAttention.state == "asking", "at once on a change"

  def test_the_simulators_shortcut(self):
    with patch.dict("os.environ", {"SIMULATION": "1", "WHISKERS_ASK_AFTER": "5"}):
      assert Drive().att.ask_after == 5 and Drive(minutes=0).att.ask_after == 0
    with patch.dict("os.environ", {"WHISKERS_ASK_AFTER": "5"}):
      assert Drive().att.ask_after == 1800


def attention_message(state):
  msg = messaging.new_message('whiskersAttention', valid=True)
  msg.whiskersAttention.state = state
  return msg.whiskersAttention


class TestStop(OpenpilotTestCase):
  def sm(self, state, gas=False, alive=True, valid=True):
    sm = SM()
    sm.put('whiskersAttention', attention_message(state), alive=alive, valid=valid)
    sm.put('carState', car_state(gasPressed=gas))
    return sm

  def test_gentle_and_then_held(self):
    stop = UnansweredStop(long_cp(), DT_MDL)
    accels = [stop.update(self.sm("stopping"), 20., 0., 0.5) for _ in range(60)]
    assert accels[0] > -0.1 and accels[-1] == STOP_ACCEL and min(accels) == STOP_ACCEL
    assert all(a - b < 0.8 * DT_MDL + 1e-6 for a, b in pairwise(accels))
    assert not stop.hold
    assert stop.update(self.sm("stopping"), 0.2, -1., 0.) == STOP_ACCEL and stop.hold
    assert stop.update(self.sm("stopped"), 0.6, 0., 0.) == STOP_ACCEL and stop.hold

  def test_nothing_without_a_clear_order(self):
    for sm in (self.sm("fine"), self.sm("asking"), self.sm("unanswered"), self.sm("stopping", gas=True), self.sm("stopping", alive=False),
               self.sm("stopping", valid=False)):
      stop = UnansweredStop(long_cp(), DT_MDL)
      stop.update(self.sm("stopping"), 20., 0., 0.)
      assert stop.update(sm, 20., 0., 0.) is None and not stop.hold

  def test_as_a_slowdown(self):
    Params().put_bool("WhiskersUnansweredStop", True, block=True)
    slow = Slowdowns(long_cp(), DT_MDL, Params())
    for _ in range(100):
      accel = slow.update(self.sm("stopping"), 15., 0., 0.8)
    assert accel == STOP_ACCEL and slow.slowed_by == "unansweredStop"
    assert slow.update(self.sm("stopping"), 15., 0., -3.0) == -3.0, "what openpilot brakes harder for stays"
    assert slow.update(self.sm("fine"), 15., 0., 0.8) == 0.8
    Params().put_bool("WhiskersUnansweredStop", False, block=True)
    assert "unansweredStop" not in Slowdowns(long_cp(), DT_MDL, Params()).sources
    Params().put_bool("WhiskersUnansweredStop", True, block=True)
    assert "unansweredStop" not in Slowdowns(sonata_cp(), DT_MDL, Params()).sources


def radar(present=True, d=6., v=0.):
  msg = messaging.new_message('radarState')
  lead = msg.radarState.leadOne
  lead.present, lead.dRel, lead.vLead = present, d, v
  return msg.radarState


def model(stop=True, far=2., lead_prob=0.):
  msg = messaging.new_message('modelV2')
  m = msg.modelV2
  m.action.shouldStop = stop
  m.position.x = [0., far / 2, far]
  m.init('leadsV3', 1)
  m.leadsV3[0].prob, m.leadsV3[0].x = lead_prob, [8.]
  return m


def signs(*lights):
  """What the sign camera tells: (id, lamp, m to the line), or with the action as the fourth"""
  msg = messaging.new_message('whiskersRoadSigns')
  stops = msg.whiskersRoadSigns.init('stops', len(lights))
  for stop, (number, lamp, distance, *action) in zip(stops, lights, strict=True):
    stop.id, stop.kind, stop.lamp, stop.distance, stop.camera = number, "signal", lamp, distance, True
    stop.action = action[0] if action else "stop" if lamp == "red" else "nothing"
  return msg.whiskersRoadSigns


class Standing:
  def __init__(self, source):
    self.source, self.sm, self.said = source, SM(), []

  def step(self, seconds, lead=None, mdl=None, stale=False, invalid=False, v=0., seen=(), blind=False, **cs):
    self.sm.put('radarState', lead if lead is not None else radar(False), alive=not stale, valid=not invalid)
    self.sm.put('modelV2', mdl if mdl is not None else model(), alive=not stale, valid=not invalid)
    self.sm.put('whiskersRoadSigns', signs(*seen), alive=not blind, valid=not blind)
    CS = car_state(v=v, **cs)
    heard = 0
    for _ in range(round(seconds / DT_CTRL)):
      alert = self.source.update(self.sm, CS, False, "", False)
      if alert is not None and (not self.said or self.said[-1] is not alert or heard == 0):
        self.said.append(alert)
      heard += alert is not None
    return heard


GO = {"stop": False, "far": 30.}


class TestLeadDeparture(OpenpilotTestCase):
  def test_once_per_stop(self):
    at = Standing(LeadDeparture())
    assert at.step(3., lead=radar(d=6.)) == 0
    assert at.step(1., lead=radar(d=8., v=2.)) == 0, "not far enough yet"
    assert at.step(2., lead=radar(d=11., v=3.)) > 0 and at.said[0].alert_text_1 == "Car Ahead Has Left"
    at.step(5., lead=radar(d=40., v=8.))
    assert at.step(1., lead=radar(d=50., v=8.)) == 0
    at.step(1., lead=radar(False), v=5.)  # drove to the next stop
    at.step(3., lead=radar(d=5.))
    assert at.step(1., lead=radar(d=10., v=3.)) > 0

  def test_quiet(self):
    for cs in ({"gasPressed": True}, {"v": 3.}, {"gearShifter": Gear.reverse}, {"gearShifter": Gear.park}, {"gearShifter": Gear.neutral},
               {"canValid": False}):
      at = Standing(LeadDeparture())
      at.step(3., lead=radar(d=6.))
      assert at.step(3., lead=radar(d=14., v=3.), **cs) == 0, cs
    for fault in ({"stale": True}, {"invalid": True}):
      at = Standing(LeadDeparture())
      at.step(3., lead=radar(d=6.))
      assert at.step(3., lead=radar(d=14., v=3.), **fault) == 0, fault
    at = Standing(LeadDeparture())
    at.step(3., lead=radar(d=40.))  # not the one we stand behind
    assert at.step(3., lead=radar(d=55., v=3.)) == 0
    at = Standing(LeadDeparture())
    at.step(3., lead=radar(d=6.))
    assert at.step(3., lead=radar(False)) == 0, "a lead that is only lost says nothing"


class TestGreenLight(OpenpilotTestCase):
  def test_once_per_stop(self):
    at = Standing(GreenLight())
    assert at.step(6.) == 0
    assert at.step(0.5, mdl=model(**GO)) == 0, "for a second"
    assert at.step(1., mdl=model(**GO)) > 0 and at.said[0].alert_text_1 == "Light May Be Green"
    at.step(5., mdl=model(**GO))
    assert at.step(3.) == 0 and at.step(3., mdl=model(**GO)) == 0

  def test_quiet(self):
    for cs in ({"gasPressed": True}, {"gearShifter": Gear.reverse}, {"gearShifter": Gear.park}, {"v": 3.}):
      at = Standing(GreenLight())
      at.step(6.)
      assert at.step(3., mdl=model(**GO), **cs) == 0, cs
    at = Standing(GreenLight())
    assert at.step(8., mdl=model(**GO)) == 0, "it never saw a stop"
    for fault in ({"stale": True}, {"invalid": True}):
      at = Standing(GreenLight())
      at.step(6.)
      assert at.step(3., mdl=model(**GO), **fault) == 0, fault
      assert at.step(3., mdl=model(**GO)) == 0, "and what it saw before the gap is forgotten"
    for lead in (radar(d=6.), None):
      at = Standing(GreenLight())
      at.step(6., lead=lead, mdl=model(lead_prob=0.9 if lead is None else 0.))
      assert at.step(3., lead=lead, mdl=model(**GO, lead_prob=0.9 if lead is None else 0.)) == 0, "behind a car"
    at = Standing(GreenLight())
    at.step(1.)
    assert at.step(2., mdl=model(**GO)) == 0, "at a stop sign the model wants to go almost at once"

  def test_the_car_ahead_left_first(self):
    at = Standing(GreenLight())
    at.step(6., lead=radar(d=6.))
    assert at.step(4., mdl=model(**GO)) == 0, "the lead chime covers this one"

  RED, GREEN = {"seen": ((7, "red", 8.),)}, {"seen": ((7, "green", 6.),)}

  def test_the_sign_camera_sees_it(self):
    """0x3e 3:14: the driving model says "stop" until the driver presses the gas"""
    at = Standing(GreenLight())
    assert at.step(6., **self.RED) == 0
    assert at.step(0.2, **self.GREEN) == 0, "one look can be wrong"
    assert at.step(0.3, **self.GREEN) > 0 and at.said[0].alert_text_1 == "Light May Be Green"
    at.step(5., **self.GREEN)
    assert at.step(2., **self.RED) == 0 and at.step(3., **self.GREEN) == 0, "once per stop"

  def test_the_sign_camera_sees_no_green_for_us(self):
    for name, before, after in (
      ("never red while we stood", self.GREEN, self.GREEN),
      ("the light of another lane was red", {"seen": ((7, "red", 8., "nothing"),)}, self.GREEN),
      ("another light is green", self.RED, {"seen": ((8, "green", 8.),)}),
      ("one is still red for us", self.RED, {"seen": ((7, "green", 6.), (8, "red", 8.))}),
      ("the next junction's", {"seen": ((7, "red", 60.),)}, {"seen": ((7, "green", 60.),)}),
      ("its color can't be told", self.RED, {"seen": ((7, "other", 8.),)}),
      ("the camera doesn't look", self.RED, {**self.GREEN, "blind": True}),
      ("behind a car", {**self.RED, "lead": radar(d=6.)}, {**self.GREEN, "lead": radar(d=6.)}),
      ("the driver is on the way", self.RED, {**self.GREEN, "gasPressed": True}),
    ):
      at = Standing(GreenLight())
      at.step(6., **before)
      assert at.step(3., **after) == 0, name


class TestNotices(OpenpilotTestCase):
  def test_settings(self):
    Params().put_bool("WhiskersGreenLight", False, block=True)
    board = notices.Notices(Params())
    assert board.on["WhiskersLeadDeparture"] and not board.on["WhiskersGreenLight"]
    for param, on in (("WhiskersLeadDeparture", False), ("WhiskersGreenLight", True)):
      Params().put_bool(param, on, block=True)
    board.read_settings(Params())
    assert not board.on["WhiskersLeadDeparture"] and board.on["WhiskersGreenLight"]


class TestSelfdrived(OpenpilotTestCase):
  """The real selfdrived: the question, the alerts and the message go out, and openpilot stays engaged."""

  def run_one(self, minutes, stop, seconds=60.):
    from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD
    params = Params()
    params.put("WhiskersAttentionCheck", minutes, block=True)
    params.put_bool("WhiskersUnansweredStop", stop, block=True)
    sd = SelfdriveD(CP=long_cp())
    sd.initialized, sd.pm = True, MagicMock()
    sd.state_machine.state = State.enabled
    if minutes:
      sd.attention.idle = minutes * 60 - 1.0
    for frame in range(round(seconds / DT_CTRL)):
      CS = car_state()
      sd.sm.frame = frame
      sd.events.clear()
      sd.enabled, sd.active = sd.state_machine.update(sd.events)
      sd.update_alerts(CS)
      sd.publish_selfdriveState(CS)
      sd.CS_prev = CS
    sent = {}
    for call in sd.pm.send.call_args_list:
      sent.setdefault(call.args[0], []).append(call.args[1].as_reader())
    return sd, sent

  def test_the_whole_way(self):
    sd, sent = self.run_one(30, True)
    states = [s.selfdriveState for s in sent['selfdriveState']]
    heard = []
    for s in states:
      if not heard or heard[-1][0] != s.alertText1:
        heard.append((s.alertText1, str(s.alertSound)))
    assert heard == [("", "none"), ("Are You There?", "preAlert"), ("TAKE CONTROL", "warningSoft"),
                     ("Stopping: Nobody Answered", "warningSoft")], heard
    assert sd.enabled and sd.active and all(s.enabled for s in states)
    assert [str(m.whiskersAttention.state) for m in sent['whiskersAttention']][-1] == "stopping"
    stop = UnansweredStop(sd.CP, DT_MDL)
    sm = SM()
    sm.put('whiskersAttention', sent['whiskersAttention'][-1].whiskersAttention)
    sm.put('carState', car_state())
    assert stop.update(sm, 20., 0., 0.) < 0, "plannerd understands what selfdrived says"

  def test_off_changes_nothing(self):
    _, sent = self.run_one(0, False, seconds=10.)
    assert all(s.selfdriveState.alertText1 == "" for s in sent['selfdriveState'])
    assert all(m.whiskersAttention.state == "fine" for m in sent['whiskersAttention'])

  def test_the_alerts_fit_their_types(self):
    for alert in (attention.ASK, attention.ASK_AGAIN, attention.UNANSWERED, attention.STOPPING, attention.STOPPED, attention.HELD):
      assert alert.alert_type.startswith("attention/") and alert.event_type == "warning"
