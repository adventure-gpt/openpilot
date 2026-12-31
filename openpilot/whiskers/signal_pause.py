"""Below a chosen speed, the driver's own turn signal pauses the steering (WhiskersPilot): WhiskersSignalPause, for controlsd.

For turning at a corner: WhiskersPilot lets go of the wheel instead of holding the lane against the driver. Speed control goes on as before.

The rule, so that it can be predicted from the driver's seat: below the speed, your own signal always means you steer, also at a turn on the
route. It comes back a second after the signal ends. These don't pause anything:

* hazard lights (both signals);
* a lane change that is already under way;
* a signal that WhiskersPilot switched on itself, and one it asked you for to change lanes on the route. It is going to do that change.
  One it asked for ahead of a turn is not excepted: at the turn you steer, unless...
* ...it is a turn of the route that WhiskersPilot is going to make (WhiskersTryTurns). It keeps the lane up to the sign or the light, waits for your gas
  there, and turns. So the signal can be on for the others all the time;
* the rest of a turn of the route that you have begun, once you let go of the wheel (WhiskersFinishTurn, see route_turn.py). Not with your foot on the
  brake and not while the car stands: you may be waiting for somebody. After a stop in the turn it is yours again until the car rolls and you let go;
* a stop because nobody answered (attention.py): with nobody there, a signal that was left on must not take the steering away.

Once paused it stays paused until the signal ends, or until the car is clearly faster than the setting, so that it doesn't come and go around
the chosen speed. The idea is StarPilot's and FrogPilot's "pause lateral on signal" (both MIT); the code is this fork's.
"""
from __future__ import annotations

from openpilot.cereal import log
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import features

LaneChangeState = log.LaneChangeState

NONE, LEFT, RIGHT = "none", "left", "right"

RESUME_DELAY = 1.0                 # seconds after the signal ends
SPEED_HYSTERESIS = 5 * CV.MPH_TO_MS
LET_GO = 0.2                       # seconds without a hand that steers. In recorded corners his longest gap was 0.16 s.
# A light grip can't be told from none: with the wheel slipping back through his hands the sensor showed 50 to 60 in the middle, and up to 140 of the 150
# from which on it counts as steering. A lower limit would only make it later, and then the car runs wide


class SignalPause:
  def __init__(self, params: Params):
    self.failed = False
    self.speed = 0.0  # m/s; 0 is off. Read once, when the drive starts: controlsd reads no settings while it steers
    try:
      self.speed = float(features.value(params, "WhiskersSignalPause")) * CV.MPH_TO_MS
    except Exception:
      cloudlog.exception("signal pause has no setting, and is off for this drive")
    self._forget()

  def _forget(self) -> None:
    self.signal = NONE
    self.ours = False   # the signal now on is for something WhiskersPilot does
    self.paused = False
    self.ended = 0.0    # seconds since the signal that paused it ended
    self.hands_off = 0.0
    self.finishing = False  # it has taken over the rest of the driver's turn

  def update(self, sm) -> bool:
    """Whether steering is paused. Called with every step of controlsd, engaged or not."""
    if self.failed or not self.speed:
      return False
    try:
      return self._update(sm)
    except Exception:
      cloudlog.exception("signal pause failed, and is off for this drive")
      self.failed = True
      return False

  def _update(self, sm) -> bool:
    CS = sm['carState']
    if self._stopping_alone(sm):
      self._forget()
      return False
    signal = LEFT if CS.leftBlinker and not CS.rightBlinker else RIGHT if CS.rightBlinker and not CS.leftBlinker else NONE
    if signal != self.signal:
      self.signal, self.ours, self.finishing = signal, False, False
    if signal == NONE:
      if self.paused:
        self.ended += DT_CTRL
        self.paused = self.ended < RESUME_DELAY - DT_CTRL / 2
      return self.paused

    self.ended = 0.0
    self.hands_off = 0.0 if CS.steeringPressed or CS.brakePressed or CS.standstill else self.hands_off + DT_CTRL
    if self.finishing and CS.standstill:
      self.ours = self.finishing = False
    if self._makes_the_turn(sm):
      self.ours, self.paused = True, False
    elif self.paused and self.hands_off >= LET_GO and self._finishes_the_turn(sm):
      self.ours, self.paused, self.finishing = True, False, True
    if self.paused:
      self.paused = CS.vEgo < self.speed + SPEED_HYSTERESIS
    else:
      self.ours |= self._asked_for(sm, signal)
      changing = sm['modelV2'].meta.laneChangeState in (LaneChangeState.laneChangeStarting, LaneChangeState.laneChangeFinishing)
      self.paused = not self.ours and not changing and CS.vEgo < self.speed
    return self.paused

  @staticmethod
  def _stopping_alone(sm) -> bool:
    return sm.alive['whiskersAttention'] and sm.valid['whiskersAttention'] and str(sm['whiskersAttention'].state) in ("stopping", "stopped")

  @staticmethod
  def _makes_the_turn(sm) -> bool:
    return bool(sm.alive['whiskersLaneChange'] and sm.valid['whiskersLaneChange'] and sm['whiskersLaneChange'].turnOurs)

  @staticmethod
  def _finishes_the_turn(sm) -> bool:
    return bool(sm.alive['whiskersLaneChange'] and sm.valid['whiskersLaneChange'] and sm['whiskersLaneChange'].turnFinish)

  @staticmethod
  def _asked_for(sm, signal: str) -> bool:
    """Whether this signal is WhiskersPilot's: switched on by it, or asked for to change lanes."""
    if not (sm.alive['whiskersLaneChange'] and sm.valid['whiskersLaneChange']):
      return False
    state = sm['whiskersLaneChange']
    return str(state.signalRequest) == signal or str(state.routeRequest) == signal
