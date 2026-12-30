"""Whether somebody is there, going by the wheel, the pedals and the buttons (WhiskersPilot). No camera is involved.

selfdrived runs this once a frame and publishes what it finds as whiskersAttention. It does two things, each with a setting. The first is off by default,
the second on: without the question it still acts on the steering limit warning.

* "Are You There?" asks after a long time engaged without any touch, then asks again, and then alerts as openpilot does to have the driver take over.
  It never disengages.
* "Stop if Nobody Answers": once a take-over alert has gone unanswered for several seconds, it says so, and plannerd (unanswered_stop.py) brings the
  car to a stop in its lane. openpilot stays engaged and steers as before. Any touch ends it.

This isn't one of notices.SOURCES: those only tell the driver something and have the lowest priority, while this one escalates to take-over priority
and is what plannerd acts on.

Which alerts count is a short list, see docs/whiskerspilot/ATTENTION.md. A soft disable doesn't: openpilot already brakes during its 3 seconds and then
stops controlling, so there is no time to stop, and most of its causes mean that steering or what openpilot sees can't be trusted. An immediate disable
never does. While a soft disable is under way, this waits.
"""
from __future__ import annotations

import os

import openpilot.cereal.messaging as messaging
from openpilot.cereal import log
from opendbc.car.structs import car
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.selfdrived.events import ET, Alert, AlertSize, AlertStatus, AudibleAlert, EventName, Events, Priority, VisualAlert
from openpilot.selfdrive.selfdrived.state import ENABLED_STATES
from openpilot.whiskers import features

State = log.SelfdriveState.OpenpilotState
ButtonType = car.CarState.ButtonEvent.Type

TURN_ALERT = f"steerSaturated/{ET.WARNING}"  # "Take Control, Turn Exceeds Steering Limit": openpilot goes on steering and braking

ASK_SECONDS = 15.0         # the first, gentle question
AGAIN_SECONDS = 10.0       # the second, clearer one
STOP_AFTER_ASKING = 8.0    # s of the take-over alert that follows them, before the car stops
STOP_AFTER_TURN = 6.0      # s of the turn alert, before the car stops
TURN_GAP = 1.0             # s that the turn alert may be gone and still be the same one
STALE_SECONDS = 0.5        # without news from the car for longer, nothing is known

# A hand on the wheel that is too light for steeringPressed still moves the torque sensor. In the sensor's units, so only for brands whose units are known:
# half of the Sonata's own threshold for steeringPressed. Not measured in the car
TORQUE_CHANGE = {"hyundai": 75.0}
TORQUE_SECONDS = 0.5       # the torque is compared with its average over about this long
TORQUE_HELD = 0.1          # s that the change has to last

GO_ON_BUTTONS = (ButtonType.accelCruise, ButtonType.decelCruise, ButtonType.resumeCruise, ButtonType.setCruise)


def _alert(name: str, text1: str, text2: str, status, size, sound, visual=VisualAlert.none, priority=Priority.LOW) -> Alert:
  alert = Alert(text1, text2, status, size, priority, visual, sound, .2)
  alert.alert_type, alert.event_type = f"attention/{name}", ET.WARNING
  return alert


ASK = _alert("ask", "Are You There?", "Touch the Steering Wheel", AlertStatus.normal, AlertSize.mid, AudibleAlert.preAlert)
ASK_AGAIN = _alert("again", "Are You There?", "Touch the Steering Wheel Now", AlertStatus.userPrompt, AlertSize.mid, AudibleAlert.promptRepeat,
                   VisualAlert.steerRequired)
UNANSWERED = _alert("unanswered", "TAKE CONTROL", "Nobody Answered", AlertStatus.critical, AlertSize.full, AudibleAlert.warningSoft,
                    VisualAlert.steerRequired, Priority.MID)
STOPPING = _alert("stopping", "Stopping: Nobody Answered", "Hazard lights are NOT on", AlertStatus.critical, AlertSize.full, AudibleAlert.warningSoft,
                  VisualAlert.steerRequired, Priority.MID)
STOPPED = _alert("stopped", "Stopped: Nobody Answered", "Hazard lights are NOT on", AlertStatus.critical, AlertSize.full, AudibleAlert.warningSoft,
                 VisualAlert.steerRequired, Priority.MID)
HELD = _alert("held", "Car Held Stopped", "Press Gas or Resume to Go On", AlertStatus.userPrompt, AlertSize.mid, AudibleAlert.none)


class Attention:
  def __init__(self, CP, params: Params):
    self.torque_change = TORQUE_CHANGE.get(CP.brand)
    self.long_control = CP.openpilotLongitudinalControl
    # once, like plannerd, which is what brakes. Without openpilot's own speed control nothing could
    self.may_stop = self.long_control and features.on(params, "WhiskersUnansweredStop")
    self.ask_after = 0.0
    self.failed = False
    self.since_input = 0.0
    self.stale = 0.0
    self.torque_average: float | None = None
    self.torque_time = 0.0
    self.state = "fine"
    self.published = ""
    self.answered = False
    self._clear()
    self.read_settings(params)

  def read_settings(self, params: Params) -> None:
    """Not in selfdrived's own loop: it reads files."""
    seconds = 60.0 * int(features.value(params, "WhiskersAttentionCheck"))
    if seconds and "SIMULATION" in os.environ and "WHISKERS_ASK_AFTER" in os.environ:  # sim_drive.py can't wait half an hour
      seconds = float(os.environ["WHISKERS_ASK_AFTER"])
    self.ask_after = seconds

  def _clear(self) -> None:
    """Forget any alert and any stop. since_input goes on."""
    self.state = "fine"
    self.idle = 0.0          # engaged without any input
    self.since_alert = 0.0   # a take-over alert that nobody has answered
    self.turn = 0.0          # the turn alert's part of it
    self.turn_gone = 0.0
    self.answered = False

  def _torque_moved(self, CS) -> bool:
    if self.torque_change is None:
      return False
    torque = float(CS.steeringTorque)
    average = torque if self.torque_average is None else self.torque_average
    self.torque_average = average + (torque - average) * DT_CTRL / TORQUE_SECONDS
    self.torque_time = self.torque_time + DT_CTRL if abs(torque - average) > self.torque_change else 0.0
    return self.torque_time >= TORQUE_HELD - DT_CTRL / 2

  def _touched(self, sm, CS) -> bool:
    moved = self._torque_moved(CS)  # always, to keep the average
    return bool(moved or CS.steeringPressed or CS.gasPressed or CS.brakePressed or len(CS.buttonEvents) or sm.updated['userBookmark'])

  def update(self, sm, CS, fresh: bool, state, events: Events, shown: str) -> Alert | None:
    """The alert to show, if any. fresh: CS is new. state: openpilot's. shown: the type of the alert that is on the screen."""
    if self.failed:
      return None
    try:
      return self._update(sm, CS, fresh, state, events, shown)
    except Exception:
      cloudlog.exception("attention failed, and is off for this drive")
      self.failed = True
      self._clear()
      return None

  def _update(self, sm, CS, fresh: bool, state, events: Events, shown: str) -> Alert | None:
    self.stale = 0.0 if fresh else self.stale + DT_CTRL
    if not fresh or not CS.canValid:
      if self.stale > STALE_SECONDS or not CS.canValid:
        self._clear()
        return None
      return self._showing()

    self.since_input += DT_CTRL
    touched = self._touched(sm, CS)
    if touched:
      self.since_input = 0.0

    if state not in ENABLED_STATES:
      self._clear()
      return None
    if self.state == "stopped":
      return self._standing(CS, touched)
    if touched:
      self._clear()
      return None
    if state == State.softDisabling:  # openpilot's own alert has the screen, and it is braking already
      return None

    self.idle += DT_CTRL
    if self.state == "stopping":
      self.since_alert += DT_CTRL
      if CS.standstill:
        self.state = "stopped"
        return STOPPED
      return STOPPING
    return self._ask(CS, events, shown)

  def _ask(self, CS, events: Events, shown: str) -> Alert | None:
    if shown == TURN_ALERT and EventName.steerSaturated in events.names:
      self.turn += DT_CTRL + self.turn_gone
      self.turn_gone = 0.0
    elif self.turn:
      self.turn_gone += DT_CTRL
      if self.turn_gone > TURN_GAP:
        self.turn = self.turn_gone = 0.0

    late = self.idle - self.ask_after if self.ask_after else -1.0
    unanswered = late - ASK_SECONDS - AGAIN_SECONDS
    self.since_alert = max(unanswered, self.turn, 0.0)
    # nor after the driver's brake with Keep Steering After Braking: without the speed control it can't stop
    nothing_else = not any(events.contains(kind) for kind in (ET.SOFT_DISABLE, ET.IMMEDIATE_DISABLE, ET.OVERRIDE_LONGITUDINAL))
    if self.may_stop and nothing_else and (unanswered >= STOP_AFTER_ASKING or self.turn >= STOP_AFTER_TURN):
      self.state = "stopping"
      cloudlog.event("attention.stopping", turn=self.turn, idle=self.idle, v_ego=CS.vEgo)
      return STOPPING

    if unanswered >= 0.0 or self.turn:
      self.state = "unanswered"
      return UNANSWERED if unanswered >= 0.0 else None  # the turn alert is openpilot's
    if late >= 0.0:
      self.state = "asking"
      return ASK if late < ASK_SECONDS else ASK_AGAIN
    self.state = "fine"
    return None

  def _standing(self, CS, touched: bool) -> Alert | None:
    """Stopped because nobody answered. A touch ends the alarm, but the car only goes on when the driver asks for it: a hand that finds the wheel
    must not send the car off. Nor does the car rolling on a slope end the hold."""
    go = CS.gasPressed or any(be.pressed and be.type in GO_ON_BUTTONS for be in CS.buttonEvents)
    if go:
      self._clear()
      return None
    self.answered = self.answered or touched
    return self._showing()

  def _showing(self) -> Alert | None:
    if self.state == "stopped":
      return HELD if self.answered else STOPPED
    if self.state == "stopping":
      return STOPPING
    if self.state == "unanswered":
      return UNANSWERED if not self.turn else None
    if self.state == "asking":
      return ASK if self.idle - self.ask_after < ASK_SECONDS else ASK_AGAIN
    return None

  def message(self, frame: int, can_valid: bool):
    """whiskersAttention, at 10 Hz and at once when the state changes, so that plannerd lets go without delay. None in between."""
    if self.state == self.published and frame % round(0.1 / DT_CTRL):
      return None
    self.published = self.state
    msg = messaging.new_message('whiskersAttention', valid=not self.failed and self.stale <= STALE_SECONDS and can_valid)
    msg.whiskersAttention.sinceInput = self.since_input
    msg.whiskersAttention.state = self.state
    msg.whiskersAttention.sinceAlert = self.since_alert
    return msg
