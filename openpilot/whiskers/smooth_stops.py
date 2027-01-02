"""Smoother last meters of a stop, and a gentler start behind a car (WhiskersPilot). Setting WhiskersSmoothStops, on by default.

It changes the acceleration that openpilot asks of the car (controlsd, after LongControl) in three places, and when the car is told to stop:

- Below V_SOFT, while braking: the braking is let off toward SOFT as the car comes to a stop, so the body doesn't nod at the last moment.
- Braking builds no faster than BUILD while the car is below V_SOFT, so letting off isn't followed by a second lurch.
- Starting off: the push builds no faster than START_JERK. This never brakes less, only accelerates later.
- The limo stop: openpilot tells the car to stop and hold (StopReq) at 0.28 m/s, still rolling. The car's own brake controller then grabs, whatever is asked:
  in 8 of 9 stops of 2026-12-30 the body went from 0.3 to 0.9 m/s^2 to 1.0 to 1.2 within 0.45 s, with 0.45 asked. Rolling that slowly, the same 0.45 slows
  the car by 0.2 only. So it is told once it stands (setting WhiskersLimoStop). For ROLL_TIME and ROLL_ROOM at most, and at once if anything below is urgent.

Letting off the brake lengthens the stop. What that costs is counted while it happens, and at MAX_EXTRA meters the request is passed through
unchanged for the rest of the stop. It is also passed through, at once, whenever the plan or the request is HARD or more (from HARD_TO_THE_END on for the
rest of the stop), the forward collision warning is up, the car ahead is close, or nothing is known about the car ahead.
Measured on public Sonata drives (tools/whiskers/simcar_fit.py on
branch whiskerspilot-simcar), openpilot's stops on this car end at a median of 0.6 m/s^2, 0.8 in one of ten.

Written for this fork. Never tried in a car. See docs/whiskerspilot/SMOOTH-STOPS.md.
"""
from __future__ import annotations

from collections import deque

import numpy as np

from openpilot.common.realtime import DT_CTRL

V_SOFT = 2.0            # m/s, below this the last part of a stop begins
CAP_BP = [0.0, 0.5, V_SOFT]
CAP_V = [0.4, 0.5, 2.0]  # m/s^2 of braking allowed at these speeds
# Asking for more once it crawls comes too late: the brakes let go by themselves from about 0.4 m/s on and take a second to answer. What decides is how the
# car arrives. In 41 recorded ends, 24 of the 25 that came to 0.5 m/s with 0.7 or more stood within 0.4 to 0.9 s, and the 16 with less took 1.1 to 2.7 s
# (00000054 4:24: 0.5, and 2.4 s). The driver's own foot: 1.0, and 0.7 s. So it arrives with CARRY, if the plan asks for that much. Where the car
# slows harder than that anyway, that much less is allowed
CARRY = ((0.25, 0.4, 1.0, 1.4), (0.0, 0.8, 0.8, 0.0))  # m/s, m/s^2
# At walking pace the engine pushes at idle: the car slows by 0 to 0.5 less than asked, more at one stop than at another (23 stops, 2026-12-29 to 31).
# The last half meter took up to 2.8 s at under 1 mph, and at 00000042 0:44 it gained speed with the brakes on. So while it slows by less than LAZY it gets
# more, little by little, and never more than the request
LAZY = 0.2              # m/s^2. With 0.25 and more the car grabs again as it comes to rest: 0.36 to 0.5 m/s^2 in place of 0.3
LAZY_SEEN = 0.2         # s
LAZY_BUILD = 2.0        # m/s^3. It was 1.0, and 0000004c 10:34 took 1.2 s from 1.2 to 0.9 mph
LAZY_MOST = 0.5         # m/s^2
BRAKES_LATE = 0.35      # s until the car does what was asked. So the letting off goes by the speed it will have then, or it always comes that much too late:
# 0000003d 6:24, 2026-12-31, asked for 0.5 at 0.5 m/s and the car still slowed down with 1.1
STOPPED = 0.05          # m/s
MOVING = 3.0            # m/s, above this the stop is over and the next one starts from nothing
FLICKER_SPEED = 0.35    # m/s. The plan's stop goes off and on again while the car comes to rest, in 4 of 5 stops: 0.05 to 0.6 s long, and the brakes let go
FLICKER = 0.7           # s
HALT = 3.0              # s from the first time it is to stop. Later it is the plan that starts to drive off
GOES = 0.25             # m/s^2. The flickers ask for up to 0.18
LEAD_GOES = 0.15        # m/s
# Standing, it still flickers after HALT and close behind a car: 0.05 to 0.1 s, 15 times in 206 s on drives 0000000d and 0000000e. Each time the brakes went
# from up to 2 m/s^2 to nothing at once, and took up to 2 s to come back
STANDS_FLICKER = 0.12   # s
STANDS_GOES = 0.3       # m/s^2. The car doesn't roll for less than about 0.5, so a real start loses next to nothing
HARD = 2.0              # m/s^2 of braking from which on nothing is changed...
# ...and from here on for the rest of the stop, too. It was HARD: a firm stop at a sign asks for 2.0 to 2.5 at 10 to 5 mph, and so the end of just those stops
# was never made soft, and never a limo stop. 0000003d 1:21, 2026-12-31: 2.4 at the most, and it still braked with 1.4 at 1 mph
HARD_TO_THE_END = 3.0
BUILD = 2.0             # m/s^3, braking builds no faster than this below V_SOFT, and no faster than HOLD_BUILD once standing
HOLD_BUILD = 1.5        # m/s^3
RELEASE_BACK = 3.0      # m/s^3, letting off goes no faster than this while it rolls in
BACK = 1.0              # m/s^3 to get back to the request once the softening has to end. With 3 it bit just as the car stopped
START_JERK = 1.5        # m/s^3, unless the driving mode's setting for pulling off says otherwise (driving_mode.py)
START_SPEED = 5.0       # m/s
MAX_EXTRA = 0.25        # m that the softening may add to the stop, by its own count. Then it lets off no further, but doesn't brake harder again either:
# that came just as the car stopped, and was the jolt
MOST_EXTRA = 0.5        # m, and from here on the request is passed through
MAX_SOFT_TIME = 3.0     # s of softening in one stop
ROLL_FROM = 0.6         # m/s, slower than this the car may roll in without being told to stop
STANDS = 0.07           # m/s. The reading falls behind: 0.10 to 0.15 in most stops when the body had come to rest, 0.07 some 0.2 s later
ROLL_TIME = 2.5         # s
ROLL_ROOM = 0.45        # m. From 0.28 m/s it takes about 0.2, where the grab took 0.07. It was 0.35 and 2 s: let off earlier it rolls in from 0.5 m/s,
# and was told at 0.12 m/s, still rolling
ROLL_GAINS = 0.03       # m/s that it may get faster meanwhile: on a slope the light braking may not do
UPHILL = 0.04           # rad. Steeper, and it could roll back before it is told
TOLD_SOFT = 0.5         # s that the light braking goes on for after it was told while rolling: its own brakes come on top
CLOSE = 3.5             # m to the car ahead
CLOSE_BRAKING = 1.5     # m/s^2 that it takes to stay that far away. It was 3 s to contact, and so every stop behind a car ended with full braking


def lead_is_close(distance: float, closing: float) -> bool:
  """closing: m/s by which the gap shrinks"""
  return distance < CLOSE or (closing > 0.0 and closing ** 2 > 2 * CLOSE_BRAKING * (distance - CLOSE))


class SmoothStops:
  def __init__(self, dt: float = DT_CTRL, limo: bool = False):
    """limo: the setting WhiskersLimoStop"""
    self.dt = dt
    self.limo = limo
    self.reset()

  def reset(self) -> None:
    self.out: float | None = None  # the last request; None: nothing to be smooth against yet
    self.extra_speed = self.extra = self.soft_time = 0.0  # what the softening has cost, m/s and m
    self.enough = False  # lets off no further in this stop
    self.speeds: deque[float] = deque(maxlen=round(LAZY_SEEN / self.dt) + 1)
    self.slows = 0.0    # m/s^2, as measured
    self.more = 0.0     # m/s^2 of braking allowed on top, as the car hardly slows down
    self.off = False    # for the rest of this stop
    self.urgent = False  # the same, for the limo stop
    self.held = False   # it has come to a stop
    self._new_roll()

  def _new_roll(self) -> None:
    self.roll_time = self.rolled = 0.0
    self.slowest = ROLL_FROM
    self.rolls_in = False   # it is to stop, but isn't told yet
    self.told = False
    self.told_for = 0.0
    self.halting = False    # it is to stop, also while the plan flickers
    self.halt_time = self.not_stopping = 0.0

  def _new_stop(self) -> None:
    self.extra_speed = self.extra = self.soft_time = 0.0
    self.enough = self.off = self.urgent = self.held = False
    self.more = 0.0

  def _see_lazy(self, v_ego: float) -> None:
    """Whether the car slows down as it should in the last half meter"""
    self.speeds.append(v_ego)
    if v_ego > ROLL_FROM:
      self.more = 0.0
    elif v_ego > STANDS and len(self.speeds) == self.speeds.maxlen and self.speeds[0] - v_ego < LAZY * LAZY_SEEN:
      self.more = min(self.more + LAZY_BUILD * self.dt, LAZY_MOST)

  def _halts(self, v_ego: float, stopping: bool, planned: float, lead_goes: bool) -> bool:
    """Whether the car is coming to rest, over a flicker of the plan"""
    self.not_stopping = 0.0 if stopping else self.not_stopping + self.dt
    if self.halting or stopping:
      self.halt_time += self.dt
    goes = lead_goes or planned > GOES or self.not_stopping > FLICKER or self.halt_time > HALT or v_ego > FLICKER_SPEED or self.urgent
    brief = self.held and v_ego < STOPPED and planned < STANDS_GOES and self.not_stopping < STANDS_FLICKER
    return stopping or (self.halting and (brief or not goes))

  def _roll_in(self, v_ego: float, stopping: bool, uphill: bool) -> bool:
    if v_ego > ROLL_FROM:
      self._new_roll()
    if self.told:
      self.told_for += self.dt
    if not stopping or v_ego > ROLL_FROM or self.told:
      return False
    self.roll_time += self.dt
    self.rolled += v_ego * self.dt
    self.slowest = min(self.slowest, v_ego)
    self.told = self.urgent or v_ego < STANDS or self.roll_time > ROLL_TIME or self.rolled > ROLL_ROOM or \
                v_ego > self.slowest + ROLL_GAINS or uphill
    return not self.told

  def _cap(self, v_ego: float, last: float) -> float:
    """The braking allowed now, m/s^2: that of the speed when the brakes have followed. last: the braking asked for until then, negative"""
    return max(float(np.interp(v_ego + min(last, 0.0) * BRAKES_LATE, CAP_BP, CAP_V)) + self.more, self._carry(v_ego))

  def _carry(self, v_ego: float) -> float:
    """The braking it may arrive at walking pace with, so that it doesn't crawl from there"""
    return float(np.interp(v_ego, *CARRY)) - max(self.slows - max(CARRY[1]), 0.0) if self.limo else 0.0

  def _softened(self, v_ego: float, wanted: float, last: float) -> float:
    """The braking to ask for in the last meters, never more braking than wanted and never more than the budget allows"""
    if self.off:
      return max(wanted, last - BACK * self.dt)
    light = -self._cap(v_ego, last)
    out = max(wanted, min(light, last) if self.enough else light, last - BUILD * self.dt)
    self.extra_speed += (out - wanted) * self.dt
    self.extra += self.extra_speed * self.dt
    self.soft_time += self.dt * (out > wanted)
    # what is owed already, plus what the extra speed still adds until the car stands
    extra = self.extra + self.extra_speed * v_ego / max(-wanted, 0.3)
    self.enough |= extra >= MAX_EXTRA
    self.off = extra >= MOST_EXTRA or self.soft_time >= MAX_SOFT_TIME
    return out

  def update(self, v_ego: float, wanted: float, planned: float, fcw: bool, close: bool, start_jerk: float = START_JERK,
             stopping: bool = False, lead_goes: bool = False, pitch: float = 0.0, a_ego: float = 0.0) -> float:
    """wanted: LongControl's acceleration. planned: the plan's. close: the car ahead is close, or isn't known.
    stopping: LongControl is to stop the car. Whether it may be told already is the opposite of rolls_in.
    pitch: rad, uphill is positive. a_ego: m/s^2, as measured"""
    self.slows = -a_ego
    if v_ego > MOVING:
      self._new_stop()
    elif v_ego < STOPPED:
      self.held = True
    elif v_ego > 1.0:
      self.held = False

    self._see_lazy(v_ego)
    last = wanted if self.out is None else self.out
    # LongControl brakes harder and harder while it is to stop, and is at HARD after 1.5 s: that says nothing about the road
    ramps = self.limo and stopping and last > -HARD
    asked = planned if ramps else min(wanted, planned)
    emergency = fcw or close or asked < -HARD
    if fcw or close or asked < -HARD_TO_THE_END:
      self.off = self.urgent = True
    if self.limo:
      self.halting = self._halts(v_ego, stopping, planned, lead_goes)
      self.rolls_in = self._roll_in(v_ego, self.halting, pitch > UPHILL)
      if self.halting and (not stopping or (self.held and v_ego < STOPPED)):
        # what it braked with goes on: the only place where this asks for more than the plan.
        # Standing, also after the flicker, for LongControl begins at 0 again
        wanted = min(wanted, last)

    if wanted > 0.0 and v_ego < START_SPEED:
      out = min(wanted, max(last, 0.0) + start_jerk * self.dt)
    elif emergency or wanted >= 0.0 or v_ego >= V_SOFT:
      out = wanted
    elif self.rolls_in or (self.halting and not self.held and not self.urgent and self.told_for < TOLD_SOFT):
      # its own limits, or the budget below runs out on the last centimeters and ends them with full braking
      # Where the plan wants more braking than that but no stop yet, downhill, it gets it
      light = max(float(np.interp(v_ego, CAP_BP, CAP_V)) + self.more, self._carry(v_ego), 0.0 if stopping else -planned)
      out = min(max(wanted, -light, last - BUILD * self.dt), last + RELEASE_BACK * self.dt)
    elif self.held:
      # standing: the brakes may build to what holds the car. Rolling is not held, so nothing is taken away then
      out = max(wanted, last - HOLD_BUILD * self.dt) if v_ego < STOPPED else wanted
    else:
      out = self._softened(v_ego, wanted, last)
    self.out = out
    return out
