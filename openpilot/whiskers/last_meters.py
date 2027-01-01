"""The last meters of a stop, for spas_steering.py: how far it is, if no turn is known (WhiskersPilot). WhiskersSpasHoldAtStop, on by default.

On 2027-01-01 (0000004a, 5:24) the wheel turned from 3 to 42 degrees to the left in the last 5 m before a stop sign, by itself. The driver went right. The
driving model's path is a few meters long there, and where it points at its end is a guess at where the driver will go. Torque follows that weakly, angle
steering would do it firmly: simulated 19 degrees at 5 m already, 35 after that, and back to 2.

NEAR is from his own stops: with a wheel that was nearly straight 7 m before (11 stops), he turned it by 32 degrees at most, and holding it would have
ended 9 cm beside his place at worst. From 8 and 10 m on some are meters off. At 5 m the path of that drive had already begun to wander.

So the wheel is held once approach.py or seen_stops.py is making a stop (stop sign, light, end of the road) and it is less than NEAR away. Not if a turn is
known: the driver's turn signal, a turn of the route at that corner, or one that WhiskersPilot is making. Not with a foot on the gas either.
It isn't for stops behind a car: the place is the other car's then, and may move on.
"""
from __future__ import annotations

from openpilot.common.swaglog import cloudlog
from openpilot.whiskers.route_turn import MANEUVERS

PARAM = "WhiskersSpasHoldAtStop"
SERVICES = ['whiskersSpeedPlan', 'whiskersLaneChange', 'navInstruction']

NEAR, FAR = 7.0, 9.0      # m to where the car will stand: it begins, and ends. The place moves by 1 m or so
SLOW = 6.0                # m/s. Faster than that so near, it isn't going to stand there
ROUTE_NEAR = 60.0         # m to a turn of the route that may be at this stop


def turn_known(sm, CS) -> bool:
  if CS.leftBlinker or CS.rightBlinker:
    return True
  lane, nav = sm['whiskersLaneChange'], sm['navInstruction']
  if sm.alive['whiskersLaneChange'] and (lane.turnOurs or lane.turnWaits or lane.turnFinish):
    return True
  return sm.alive['navInstruction'] and sm.valid['navInstruction'] and nav.maneuverType in MANEUVERS and nav.maneuverDistance < ROUTE_NEAR


class LastMeters:
  def __init__(self, on: bool = True):
    self.on = on
    self.near = False

  def update(self, sm, CS) -> float | None:
    """Every step. m to where the car will stand, or None: steer as always"""
    if not self.on:
      return None
    try:
      distance = self._distance(sm, CS)
    except Exception:
      cloudlog.exception("last meters failed, and is off for this drive")
      self.on, distance = False, None
    self.near = distance is not None
    return distance

  def _distance(self, sm, CS) -> float | None:
    if not (sm.alive['whiskersSpeedPlan'] and sm.valid['whiskersSpeedPlan']) or CS.gasPressed or CS.vEgo > SLOW or turn_known(sm, CS):
      return None
    plan = sm['whiskersSpeedPlan']
    places = [plan.approach.stopDistance] if plan.approach.stopping else []
    places += [plan.seenStop.distance] if plan.seenStop.active else []
    if not places:
      return None
    distance = max(min(places), 0.0)
    return distance if distance < (FAR if self.near else NEAR) else None
