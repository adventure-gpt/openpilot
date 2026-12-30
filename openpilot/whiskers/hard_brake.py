"""Braking harder than WhiskersPilot's usual 3.5 m/s^2, only when nothing less avoids the car ahead (WhiskersPilot).

Upstream's planner is left alone: it still plans every ordinary drive, with the same 3.5 m/s^2 limit and the same
result. Next to it, HardBrake works out how hard the car has to brake to stay clear of each lead, from the distance,
both speeds, how the lead is braking, and the time the brakes need to respond. While 3.5 m/s^2 is enough it says
nothing. When it is not, it asks for what is needed and no more, up to the limit the car was set up with.

The limit comes from CarParams, the same safety parameter panda enforces (min_accel in opendbc), so the planner, the car
controller and panda can't disagree about it.

One bad radar or camera frame must not slam the brakes, so every one of the last CONFIRM_FRAMES frames has to agree,
and the camera has to see the vehicle too: a radar echo alone, from a bridge or a manhole cover, never counts.
With the setting WhiskersSecondWitness, less certainty of the camera is enough while a sensor measures the same car (second_witness.py), and also to
go on braking for a car that a sensor measures: in the last 2 m the car fills the picture, and the camera model gets unsure of it.
"""
from collections import deque

from opendbc.car.hyundai.values import HyundaiFlags, HyundaiSafetyFlags, min_accel
from opendbc.car.interfaces import ACCEL_MIN
from openpilot.common.realtime import DT_MDL
from openpilot.whiskers.lead_braking import HARD, NOTHING, Seen
from openpilot.whiskers.second_witness import HARD_BRAKE_PROB, SAME

CONFIRM_FRAMES = 4      # 0.2 s of agreement
MIN_LEAD_PROB = 0.8     # the camera model's certainty that there is a vehicle
MIN_SPEED = 3.0         # m/s, below this the usual limit stops the car within its own length
MIN_CLOSING = 1.5       # m/s
STOP_MARGIN = 2.0       # m, the gap to keep; the usual planner aims for 6 m, this only cares about not hitting
LEAD_BRAKE_MAX = 9.0    # m/s^2, about what tires allow
RESERVE = 1.1           # ask for slightly more than needed, for grade and brake temperature
# The brakes take most of a second to get there, and until then the need grows. So for a car that a sensor measures it asks for more, until the car
# brakes as hard as it has to
RESERVE_BEHIND = 1.3
# Radars miss a car for a moment, renumber it, or take the sign behind it instead, and the camera model isn't sure of a car that fills the picture. 5 m behind
# a car one such frame ended the braking for good: a hit with 2 mph (simulated). So it goes on without either of them for this long
MISSED_FRAMES = 4       # 0.2 s

# The lead planner takes most of a second to believe in hard braking. What it takes to stay clear is asked for at once, up to the usual 3.5 m/s^2
LEAST = 1.0             # m/s^2, less is the planner's
LEAST_ON, LEAST_OFF = 10.0, 3.0  # m/s^3
# Each m/s^2 over lead_braking's threshold counts this much, up to all of it. In 14 recorded minutes behind cars three of nine
# were just over it for 0.3 s, for a car that lost 4 mph. With all of it counted each would have been a jab of 2 m/s^2
LEAST_COUNTS = 2.0
# m to keep behind a car that is seen to brake hard, instead of STOP_MARGIN: the camera places it 1 to 1.5 m too far away, and the brakes give 0.2 to 0.4 m/s^2
# less than asked
SEEN_MARGIN = 4.0
# Harder braking than usual goes on until our car is as slow as the one ahead. Close behind it the camera model puts it 7 m too far away, and the braking that
# would just have been enough was eased from 5.3 to 3.5 m/s^2 for that: a hit at 8 to 10 mph, 5 of 5 times (simulated, 45 mph, 6 m/s^2).
# Not for a car that a sensor measures: its distance is right. And the brakes take a second to let go, so behind traffic that crept on at 10 mph our car came
# to a stop and was left behind, 9 of 9 times
LETS_GO = 0.3           # m/s^3
HOLDS_BEHIND = 5.0      # m/s, only behind a car that has almost stopped. One that slows down for a moment and drives on would get a jab for nothing


def can_brake_harder(CP) -> bool:
  """Whether this car has a stronger limit to choose. WhiskersPilot has to control the speed, and only this fork's car is prepared."""
  return CP.brand == "hyundai" and CP.openpilotLongitudinalControl and not CP.flags & HyundaiFlags.CANFD


def allow_hard_braking(CP) -> None:
  """Move the limit for the car controller, the planner and panda together. card calls this before anything reads CarParams."""
  if can_brake_harder(CP):
    CP.safetyConfigs[-1].safetyParam |= HyundaiSafetyFlags.STRONG_BRAKING.value


def braking_limit(CP) -> float:
  """The hardest braking WhiskersPilot may ask of this car, negative m/s^2."""
  return min_accel(CP) if CP.brand == "hyundai" else ACCEL_MIN


def required_decel(v_ego: float, a_ego: float, d_rel: float, v_lead: float, a_lead: float, delay: float, margin: float = STOP_MARGIN) -> float:
  """The constant deceleration (positive, m/s^2) that just keeps the margin to the lead, starting after the delay.
  Assumes the lead keeps braking as it does now, and never that it speeds up. Infinite when it is too late."""
  brake_lead = min(max(-a_lead, 0.0), LEAD_BRAKE_MAX)

  # where both are when the brakes start to answer
  v = max(v_ego + a_ego * delay, 0.0)
  gap = d_rel - (v_ego + v) / 2 * delay - margin
  lead_moves = min(delay, v_lead / brake_lead) if brake_lead > 0 else delay
  gap += v_lead * lead_moves - brake_lead * lead_moves ** 2 / 2
  v_lead = max(v_lead - brake_lead * delay, 0.0)

  if v <= 0.0:
    return 0.0
  if gap <= 0.0:
    return float('inf') if v > v_lead else 0.0

  # match the lead's speed before the gap is used up
  closing = v - v_lead
  matching = brake_lead + closing ** 2 / (2 * gap) if closing > 0 else 0.0
  if brake_lead == 0.0:
    return matching
  # when the lead stops first, stop behind where it ends up
  stopping = v ** 2 / (2 * (gap + v_lead ** 2 / (2 * brake_lead)))
  lead_stops_first = closing <= 0 or closing / max(matching - brake_lead, 1e-6) >= v_lead / brake_lead
  return stopping if lead_stops_first else matching


def calls_for_it(need: deque[float]) -> bool:
  """Whether every one of the last frames needed more than the usual limit"""
  return len(need) == CONFIRM_FRAMES and min(need) > -ACCEL_MIN


class HardBrake:
  def __init__(self, CP, limit: float, dt: float = DT_MDL):
    """limit: the hardest braking allowed on this car, negative m/s^2. At ACCEL_MIN this never does anything."""
    self.limit = limit
    self.delay = CP.longitudinalActuatorDelay + dt
    self.needs: list[deque[float]] = [deque(maxlen=CONFIRM_FRAMES), deque(maxlen=CONFIRM_FRAMES)]
    self.objects = [-1, -1]  # the sensor's object that each lead was in the last frame, -1 for the camera's word alone
    self.places = [(0.0, 0.0), (0.0, 0.0)]  # m, m/s of those objects
    self.missed = [0, 0]     # frames in a row without them, while the brakes stay on for them
    self.active = False
    self.asked = 0.0
    self.strong = 0.0  # m/s^2, what update() asked for last

  @property
  def enabled(self) -> bool:
    return self.limit < ACCEL_MIN

  def reset(self) -> None:
    for need in self.needs:
      need.clear()
    self.objects, self.missed = [-1, -1], [0, 0]
    self.active = False
    self.asked = self.strong = 0.0

  def least(self, v_ego: float, a_ego: float, lead, seen: Seen, planned: float) -> float:
    """The plan, or what it takes to stay clear of a car ahead whose speed shows that it brakes hard, down to ACCEL_MIN. Needs no stronger limit"""
    need = 0.0
    if seen.after and lead.present and v_ego > MIN_SPEED:
      braking = min(seen.braking, LEAST_COUNTS * max(seen.braking - HARD, 0.0))
      need = RESERVE * required_decel(v_ego, a_ego, lead.dRel - seen.nearer, max(lead.vLead - seen.slower, 0.0), min(lead.aLeadK, -braking), self.delay,
                                      SEEN_MARGIN)
      need = min(need, -ACCEL_MIN) if need > LEAST else 0.0
    before = max(self.asked, min(-planned, -ACCEL_MIN), 0.0)
    self.asked = min(need, before + LEAST_ON * DT_MDL) if need > self.asked else max(need, self.asked - LEAST_OFF * DT_MDL)
    return min(planned, -self.asked) if self.asked > 0.0 else planned

  def _same(self, i: int, lead, v_ego: float) -> bool:
    """Whether a sensor still measures the object that this lead was, maybe under another number"""
    if self.objects[i] == -1 or not (lead.present and lead.radar):
      return False
    distance, speed = self.places[i]
    distance += (speed - v_ego) * DT_MDL * (self.missed[i] + 1)
    return lead.radarTrackId == self.objects[i] or (abs(lead.dRel - distance) < SAME[0] and abs(lead.vLead - speed) < SAME[1])

  def update(self, v_ego: float, a_ego: float, radar_state, witnessed: tuple[bool, bool] | None = None, seen: Seen = NOTHING) -> float | None:
    """The acceleration to ask for, below ACCEL_MIN, or None while the usual limit is enough.
    witnessed: from second_witness.py, for each lead. None with its setting off.
    seen: how the nearest lead brakes by its speed, from lead_braking.py, where the reports are late"""
    if not self.enabled:
      return None

    for i, (need, lead) in enumerate(zip(self.needs, (radar_state.leadOne, radar_state.leadTwo), strict=True)):
      goes_on = witnessed is not None and calls_for_it(need) and self.objects[i] != -1
      same = self._same(i, lead, v_ego)
      if goes_on and not (same and lead.modelProb >= HARD_BRAKE_PROB) and self.missed[i] < MISSED_FRAMES and v_ego > MIN_SPEED:
        self.missed[i] += 1
        continue
      self.objects[i] = lead.radarTrackId if lead.present and lead.radar else -1
      self.places[i], self.missed[i] = (lead.dRel, lead.vLead), 0
      sure = HARD_BRAKE_PROB if witnessed is not None and (witnessed[i] or (goes_on and same)) else MIN_LEAD_PROB
      if lead.present and lead.modelProb >= sure and v_ego > MIN_SPEED and v_ego - lead.vLead + (seen.slower if i == 0 else 0.0) > MIN_CLOSING:
        braking, slower, nearer, after = seen if i == 0 else NOTHING
        need.append(required_decel(v_ego, a_ego, lead.dRel - nearer, max(lead.vLead - slower, 0.0), min(lead.aLeadK, -braking) if braking else lead.aLeadK,
                                   self.delay, SEEN_MARGIN if after else STOP_MARGIN))
      else:
        need.clear()

    # the mildest of the last frames has to call for it, so no single frame can
    need, sensor = max(((min(n), o != -1) for n, o in zip(self.needs, self.objects, strict=True) if calls_for_it(n)), default=(0.0, False))
    reserve = RESERVE_BEHIND if sensor and a_ego > -need else RESERVE
    ahead = radar_state.leadOne
    holds = seen.after and ahead.present and not ahead.radar and ahead.vLead - seen.slower < HOLDS_BEHIND and v_ego > MIN_SPEED
    held = self.strong - LETS_GO * DT_MDL if holds else 0.0
    asked = min(max(need * reserve, held), -self.limit)
    self.active = asked > -ACCEL_MIN
    self.strong = asked if self.active else 0.0
    return -asked if self.active else None
