"""A second witness for the car ahead (WhiskersPilot): what the radar, or the car's own camera, says next to the driving model.

radard follows a car only when the driving model is more than 50% sure of it, and HardBrake waits for 80%. In Bryan's drives the model takes a
typical 1.7 s from its first hint to 80%, and at 45 mph that is 33 m of road. A sensor that has been reporting the same thing at the same place
and speed is a reason not to wait for that. Five rules, all only for the nearest lead:

  confirm  The model hints at a car (25%), and an object agrees with it about distance, speed and side for a moment. It counts as the car ahead
           from then on instead of from 50%.
  nearer   The model sees a car, and a moving object is in the path well before that car. The object counts as the car ahead: somebody has cut in,
           and the model still follows the one that was there before.
  merges   The same a moment earlier: a moving object isn't in the path yet but slides into it, and the model is torn between that car and the one before
           it. Then it gives a distance between the two, where no car is, and says itself that it is unsure. On 2026-12-30 (drive 00000020, 57:46) the
           radar had the car that merged for 3.5 s before it counted, 28 m ahead of us at 64 mph. In 248 minutes of four drives this rule speaks for 7
           slower cars that came in, 0.1 to 2.2 s sooner, and once for 0.1 s for one that didn't.
  stays    An object was the model's car, and then the model's distance drifts away from it. radard drops it at 5 m of difference and goes on with the
           model's distance. In the simulator that let go of the brakes in the last 12 m before a standing car, which the model had 7 m further away.
           The object stays the car ahead as long as the model is sure of one, its own distance doesn't jump, and the object is in the path.
           It also keeps the model's certainty below walking pace, where radard's own rule takes the same object with none, and HardBrake let go.

  stands   The model sees a car that is slower than us, but takes it for much faster than it is: at the end of a queue at 65 mph it said 45 mph for a car
           that stood. radard refuses a standing object then, for 2 s, because it may be a bridge. But the model's own distance shrinks as for a car that
           stands. If it does so together with an object for 0.6 s, that object is the car.
           In the dark the model first puts a standing car 35 to 45% too far away and takes it for one that drives (simulated, 50 and 55 mph). But
           a car that drives there would be among the radar's objects. If none in our lane drives, and something stands in the path nearer than the
           model says, that is the car (alone), unless the car that the model has been following (known) has driven past it. HardBrake takes it at 50% once the
           model's distance falls faster than we drive: then the model is correcting itself, see Rushes.

None acts on a sensor alone. Radars report bridges, signs and parked cars in the path, 74 an hour on public Sonata drives, and in Bryan's drives a
car that was turning off lay in the path for two seconds while the model rightly saw nobody. The first two lead to ordinary braking only: a lead taken
this way has less of the model's certainty than HardBrake asks for. HardBrake has a rule of its own, see witnessed().

The objects are radarTracks, whoever reports them: the radar's points, the lead of the radar's own cruise, or the car's camera.
"""
import math
from collections import deque
from collections.abc import Callable, Iterable
from typing import Any

import numpy as np

from openpilot.common.realtime import DT_MDL

RADAR_TO_CAMERA = 1.52  # m, as in radard

HINT = 0.25            # the model's certainty from which an object can confirm it
HINT_GONE = 0.10       # and below which a confirmed one is dropped again
FRAMES = 4             # 0.2 s, how long an object has to agree, or to be in the path
OLD_ENOUGH = 5         # frames it has existed
MOVING = 3.0           # m/s over ground. Slower ones need the model
IN_PATH, OUT_OF_PATH = 0.9, 1.5  # m from the middle of the path: in from here, out again from there
NEAR = 60.0            # m
JUMP = 5.0, 0.25       # m, or the share of the distance if that is more. If the model's distance changes by more in one frame, it means another car
NEAR_TIME = 2.5        # s, further away than this there is time for the model to see it
# How much faster than the sensor says the model may take the car ahead to be, as a share of the closing speed. While it is unsure it sees fast
# closing badly: in Bryan's drives it was off by 18% and 35% of it for cars it became sure of later, and by 58 to 97% when it meant another car than
# the sensor. HardBrake asks for more: once the model was more than 50% sure, 9 in 10 were within 20%.
TOO_FAST = 0.40
TOO_FAST_HARD_BRAKE = 0.25
STANDS_FRAMES = 12     # 0.6 s
STANDS_SHARE = 0.5     # how much of our own speed the model's distance has to shrink with. Before standing cars it was 0.55 to 0.99 in the simulator
STANDS_SLOWER = 0.8    # the model has to see the car slower than this share of our speed. On Bryan's drives its distance shrank like that 12 times in 4.4
                       # minutes behind moving cars, for a moment. In 10 of them it saw a car as fast as ours
# Alone: on 219 recorded minutes over 29 mph (230 miles, five drives) 1 to 4 things a km stood in the path for the radar. This changed the car ahead in
# no frame of them. Even from 25% on, and up to 1.2 times our speed, only for 0.1 s, for a car that crawled
ALONE_FRAMES = 3       # that the radar has no moving object in our lane
ALONE_ABOVE = 13.0     # m/s of our own, slower wasn't looked at
ALONE_SURE = 0.4       # the model's certainty. From then on HINT is enough: in the dark it goes up and down for half a second
ALONE_SLOWER = 1.0     # the model has to see the car slower than this share of our speed, but driving: one that it sees standing it has at the right place...
ALONE_NEAREST = 0.5    # ...and the object may be this much nearer than the model says
RUSH_FRAMES = 6        # 0.3 s
RUSHES = 1.2           # times our speed. The distance to a standing car that the model has right falls with 1.0
ALONE_SIDE = 2.6       # m, a moving object this close to the middle of the path is a car in our lane. Then the model may mean that one, or something between
                       # two of them: drive 00000020, 77:55, a car left our lane at 52 m, the next was at 143 m, the model said 103 m, and a bridge was there.
                       # And what a car ahead has just passed isn't in the way
ALONE_STILL = 2.0      # m/s
# But a car that the model has been following drives, and what stands in the path is something else. On an empty highway at 63 mph the car ahead went
# out of the radar's sight at 103 m, the model had it 108 m away and 0.7 mph slower than us, that is as fast, and a sign at 55 m was taken for it: 6 m/s^2 of
# braking for nothing (simulated, 2026-12-31). In the dark the model's certainty came up from nothing within a second, and never was above KNOWN_SURE this long
KNOWN_SURE = 0.8
KNOWN_FRAMES = 10      # 0.5 s of that, without its distance shrinking as for a car that stands (STANDS_SHARE)
# Unless that car has just left our lane, for the radar: then what the model sees may be the car that stands behind it, and it goes on being as sure and as far
# away as before for a moment. At 65 mph the brakes came up to 0.9 s later than without knowing (simulated cut-outs, 2026-12-31)
LEFT_BEFORE = 40       # 2 s: it was in the path so short a time ago...
LEFT_FRAMES = 60       # ...and for so long after that, 3 s, the model has nobody that it knows
# And only what the known car has driven past can't be in the way: the sign at 55 m under a car at 108 m. What stands farther on than that car ever was counts.
# Where the car was moves on no faster than it drives: a distance that grows faster has slid over to another car, the one that stands
PASSED_ROOM = 10.0     # m, more than the 5 m that an object may be beyond the model's car, so that a sign doesn't count just before that car passes it
PASSED_FASTER = 1.2    # times its speed
MERGE_FRAMES = 15      # 0.75 s of its way to the side
MERGES = 0.4           # m/s toward the middle of the path...
MERGE_SOON = 2.5       # s, ...so that it is in the path by then
MERGE_SIDE = 3.4       # m from the middle, that is the next lane
MERGE_NEAREST = 8.0    # m, a car beside us seems to slide in while we pass it
MERGE_TORN = 8.0       # m, how unsure the model has to be about its distance...
MERGE_SEEN = 90.0      # m, ...which has to be nearer than this: with nobody ahead it is just as unsure, about a car 100 to 120 m ahead
MERGE_SLOWER = 0.3     # m/s slower than us. Most cars that come in have just passed us, and braking sooner for those is no use
MERGE_JUMP = 1.0       # m to the side in one frame: another car
SAME = 2.0, 1.0        # m, m/s: a new object this close to where the car ahead was one frame ago is that car. Radars renumber them
HARD_BRAKE_PROB = 0.5  # what HardBrake needs of the model when there is a second witness, instead of 0.8


def agrees(v_ego: float, d_rel: float, y_rel: float, v_lead: float, d_model: float, y_model: float, v_model: float, slack: float = 1.0,
           too_fast: float = TOO_FAST) -> bool:
  """Whether an object is the car that the model sees. Much tighter than radard's own matching, which only picks the best of them."""
  faster = v_model - v_lead
  return abs(d_rel - d_model) < slack * max(5.0, 0.2 * d_model) and abs(y_rel - y_model) < slack * 1.5 and \
         -slack * 3.0 < faster < slack * max(3.0, too_fast * (v_ego - v_lead))


def seen_by_model(model, i: int, v_ego: float) -> tuple[float, float, float]:
  """Distance from the bumper, side (left positive) and speed over ground of the model's lead number i"""
  lead = model.leadsV3[i]
  if not (len(lead.x) and len(lead.y) and len(lead.v)):
    return math.inf, 0.0, 0.0  # nothing agrees with that
  model_v_ego = model.velocity.x[0] if len(model.velocity.x) else v_ego
  return lead.x[0] - RADAR_TO_CAMERA, -lead.y[0], v_ego + lead.v[0] - model_v_ego


def witnessed(sm, rushes: bool = False) -> tuple[bool, bool]:
  """For each of radard's two leads, whether HardBrake may take HARD_BRAKE_PROB for enough: a sensor measured the lead and agrees with what the
  model sees now, or the factory's own collision warning is on (only when the radar was kept on).
  rushes: from Rushes, for the first lead."""
  warning, v_ego = bool(sm['carState'].stockFcw), sm['carState'].vEgo
  model, leads = sm['modelV2'], (sm['radarState'].leadOne, sm['radarState'].leadTwo)
  if len(model.leadsV3) < 2:
    return False, False
  first, second = (warning or (lead.radar and agrees(v_ego, lead.dRel, lead.yRel, lead.vLead, *seen_by_model(model, i, v_ego), too_fast=TOO_FAST_HARD_BRAKE))
                   for i, lead in enumerate(leads))
  return first or rushes, second


class Rushes:
  """For plannerd: whether the model's distance to a standing car that the radar measures falls faster than we drive. In the dark the model has the car much
  too far away and then corrects itself, from 112 to 80 m in 0.4 s. Then it is about that car, and HardBrake needn't wait until the two agree."""
  def __init__(self):
    self.distances: deque[float] = deque(maxlen=RUSH_FRAMES + 1)
    self.track = -1

  def update(self, sm) -> bool:
    model, lead, v_ego = sm['modelV2'], sm['radarState'].leadOne, sm['carState'].vEgo
    if len(model.leadsV3) == 0:
      return False
    d_model = seen_by_model(model, 0, v_ego)[0]
    if model.leadsV3[0].prob < HINT or not math.isfinite(d_model) or \
       (len(self.distances) and abs(d_model - self.distances[-1]) > max(JUMP[0], JUMP[1] * self.distances[-1])):
      self.distances.clear()
    if math.isfinite(d_model):
      self.distances.append(d_model)
    if not (lead.present and lead.radar and abs(lead.vLead) < ALONE_STILL):
      self.track = -1
    elif lead.radarTrackId != self.track:
      self.track = -1
      if v_ego > ALONE_ABOVE and lead.dRel < d_model + 5.0 and len(self.distances) > RUSH_FRAMES and \
         -float(np.polyfit(np.arange(len(self.distances)) * DT_MDL, self.distances, 1)[0]) > RUSHES * v_ego:
        self.track = lead.radarTrackId
    return self.track != -1


class SecondWitness:
  def __init__(self):
    self.agreed: dict[int, int] = {}   # by track: frames in a row
    self.in_path: dict[int, int] = {}
    self.confirmed: int | None = None  # the tracks that are used now
    self.nearer: int | None = None
    self.sides: dict[int, deque[float]] = {}  # by track: how far it was to the side of the path
    self.merging: dict[int, int] = {}         # by track: frames in a row
    self.kept: int | None = None
    self.stands: int | None = None
    self.alone = 0                     # frames in a row that the radar has no moving object in our lane and the model sees a car
    self.followed: int | None = None   # the track that radard itself took for the model's car, or that was kept since
    self.followed_at = (0.0, 0.0)      # its distance and speed over ground
    self.model_distance = 0.0          # one frame ago
    self.distances: deque[float] = deque(maxlen=STANDS_FRAMES + 1)  # the model's, while it is the same car
    self.known = 0                     # frames in a row that the model has followed a driving car, KNOWN_FRAMES from then on
    self.ahead: dict[int, int] = {}    # by track: frames that are left of LEFT_BEFORE since it drove in the path, where the model has its car
    self.ahead_at: dict[int, tuple[float, float]] = {}  # their distance and speed over ground
    self.left = 0                      # frames that are left of LEFT_FRAMES
    self.odometer = 0.0                # m
    self.passed: float | None = None   # up to where the car that the model knows has driven, on the odometer

  def choose(self, v_ego: float, model, tracks: Iterable[Any], lead: dict[str, Any]) -> dict[str, Any]:
    """For radard: its lead, or the one to take instead. tracks: radard's"""
    position = model.position
    has_path = len(position.x) > 1

    def path(d_rel: float) -> float:
      return -float(np.interp(d_rel + RADAR_TO_CAMERA, position.x, position.y)) if has_path else 0.0

    prob = model.leadsV3[0].prob
    seen = seen_by_model(model, 0, v_ego)
    if lead['present'] and lead['radar'] and lead['modelProb'] == 0.0 and lead['radarTrackId'] == self.followed and prob > 0.5 and self._same_car(seen[0]):
      lead = lead | {'modelProb': prob}
    following = lead['dRel'] if lead['present'] else None
    matched = lead['radarTrackId'] if lead['present'] and lead['radar'] and lead['modelProb'] > 0.0 else None  # 0: only its rule for walking pace
    torn = model.leadsV3[0].xStd[0] if len(model.leadsV3[0].xStd) else 0.0
    track = self.update(v_ego, prob, seen, tracks, path, following, matched, torn)
    if track is None:
      return lead
    if self.nearer is not None:
      return track.get_RadarState(0.0)  # the model's certainty is about another car
    state = track.get_RadarState(prob if self.kept is None else lead['modelProb'])
    if self.stands is not None and track.identifier == self.stands:
      # it may be a sign behind the car, as long as the radar hasn't seen the car itself. So never further away than the model says
      state['dRel'] = min(state['dRel'], seen[0])
    return state

  def update(self, v_ego: float, prob: float, seen: tuple[float, float, float], tracks: Iterable[Any], path: Callable[[float], float],
             following: float | None, matched: int | None = None, torn: float = 0.0) -> Any | None:
    """The track to take for the car ahead instead, or None to leave it at what radard found.
    prob, seen: the model's certainty now, and the distance, side and speed it sees. path: the side of the path at a distance, left positive.
    following, matched: the distance of the car that radard follows, None without one, and its track, None if it has only the model's word for it.
    torn: how unsure the model is about the distance, in m."""
    tracks = list(tracks)
    if self.followed is not None and not any(t.identifier == self.followed for t in tracks):
      self.followed = next((t.identifier for t in tracks if t.cnt <= 1 and abs(t.dRel - self.followed_at[0]) < SAME[0] and
                            abs(t.vLead - self.followed_at[1]) < SAME[1]), None)
    self.agreed = {t.identifier: self.agreed.get(t.identifier, 0) + 1 for t in tracks
                   if agrees(v_ego, t.dRel, t.yRel, t.vLead, *seen, slack=1.5 if t.identifier == self.confirmed else 1.0)}
    self.in_path = {t.identifier: self.in_path.get(t.identifier, 0) + 1 for t in tracks
                    if abs(t.yRel - path(t.dRel)) < (OUT_OF_PATH if t.identifier == self.nearer else IN_PATH)}

    self._slide(tracks, path)
    self.merging = {t.identifier: self.merging.get(t.identifier, 0) + 1 for t in tracks if self._merges(t, v_ego, seen[0], torn)}

    confirmed = self._nearest(t for t in tracks if self._confirms(t, prob)) if following is None else None
    self.confirmed = None if confirmed is None else confirmed.identifier
    if confirmed is not None:
      following = confirmed.dRel

    same_car = self._same_car(seen[0])
    self.model_distance = seen[0]
    if not same_car or prob < HINT:
      self.distances.clear()
    self.distances.append(seen[0])
    self._leaves(tracks, path, seen[0])
    self._know(v_ego, prob, same_car)
    self._drives_on(v_ego, seen)
    sure = prob >= HINT if self.stands is not None else prob > ALONE_SURE and MOVING < seen[2] < ALONE_SLOWER * v_ego
    alone = sure and v_ego > ALONE_ABOVE and not any(self._drives_there(t, path) for t in tracks)
    self.alone = self.alone + 1 if alone else 0
    look = matched is None and confirmed is None and (following is not None or self.alone >= ALONE_FRAMES)
    stands = self._nearest(t for t in tracks if self._stands(t, v_ego, seen, path)) if look else None
    self.stands = None if stands is None else stands.identifier
    if stands is not None:
      matched = stands.identifier  # from here on it stays, too
    kept = None
    if matched is None and confirmed is None and following is not None and same_car:
      kept = next((t for t in tracks if t.identifier == self.followed and t.dRel < following and abs(t.yRel - path(t.dRel)) < OUT_OF_PATH), None)
    self.kept = None if kept is None else kept.identifier
    self.followed = matched if matched is not None else self.kept
    if kept is not None or stands is not None:
      following = (kept or stands).dRel
    self.followed_at = next(((t.dRel, t.vLead) for t in tracks if t.identifier == self.followed), (0.0, 0.0))

    # where the model's car is, as far as it says so
    nearer = self._nearest(t for t in tracks if self._is_nearer(t, v_ego, prob, seen[0] if following is None else following))
    self.nearer = None if nearer is None else nearer.identifier
    return nearer or stands or kept or confirmed

  def _same_car(self, d_model: float) -> bool:
    return abs(d_model - self.model_distance) < max(JUMP[0], JUMP[1] * self.model_distance)

  def _leaves(self, tracks: list[Any], path: Callable[[float], float], d_model: float) -> None:
    """Whether a car that drove in our lane, where the model has the car ahead, has just gone to the side. One that only drives out of sight hasn't."""
    ahead, now = {}, {t.identifier for t in tracks}
    gone = [(self.ahead[i], *at) for i, at in self.ahead_at.items() if i not in now]
    for t in tracks:
      side, before = abs(t.yRel - path(t.dRel)), self.ahead.get(t.identifier, 0)
      if t.cnt <= 1:  # radars renumber a car just when it goes to the side
        before = max([before, *(left for left, d, v in gone if abs(t.dRel - d) < SAME[0] and abs(t.vLead - v) < SAME[1])])
      if abs(t.vLead) > ALONE_STILL and self.in_path.get(t.identifier, 0) >= FRAMES and abs(t.dRel - d_model) < max(JUMP[0], JUMP[1] * d_model):
        ahead[t.identifier] = LEFT_BEFORE
      elif before > 0 and side > ALONE_SIDE:
        self.left = LEFT_FRAMES + 1
      elif before > 1:
        ahead[t.identifier] = before - 1
    self.ahead = ahead
    self.ahead_at = {t.identifier: (t.dRel, t.vLead) for t in tracks if t.identifier in ahead}
    self.left = max(self.left - 1, 0)

  def _know(self, v_ego: float, prob: float, same_car: bool) -> None:
    """Whether the model's car is one that it knows well and that drives. It stays known while the model becomes less sure of it, as of one that drives away."""
    if self.left > 0 or not same_car or prob < HINT or self._shrinks() > STANDS_SHARE * v_ego:
      self.known = 0
    elif self.known < KNOWN_FRAMES:
      self.known = self.known + 1 if prob > KNOWN_SURE and len(self.distances) > STANDS_FRAMES else 0

  def _drives_on(self, v_ego: float, seen: tuple[float, float, float]) -> None:
    self.odometer += v_ego * DT_MDL
    there = self.odometer + seen[0]
    if self.known < KNOWN_FRAMES or not math.isfinite(there):
      self.passed = None
    elif self.passed is None:
      self.passed = there
    else:
      self.passed = max(self.passed, min(there, self.passed + PASSED_FASTER * max(seen[2], 0.0) * DT_MDL))

  def _shrinks(self) -> float:
    """m/s that the model's distance falls with, 0 until there is enough of it"""
    if len(self.distances) <= STANDS_FRAMES or not np.isfinite(self.distances).all():
      return 0.0
    return -float(np.polyfit(np.arange(len(self.distances)) * DT_MDL, self.distances, 1)[0])

  def _confirms(self, t, prob: float) -> bool:
    if t.identifier == self.confirmed:
      return prob >= HINT_GONE and t.identifier in self.agreed
    return prob >= HINT and t.cnt >= OLD_ENOUGH and self.agreed.get(t.identifier, 0) >= FRAMES

  @staticmethod
  def _drives_there(t, path: Callable[[float], float]) -> bool:
    return abs(t.vLead) > ALONE_STILL and abs(t.yRel - path(t.dRel)) < ALONE_SIDE

  def _stands(self, t, v_ego: float, seen: tuple[float, float, float], path: Callable[[float], float]) -> bool:
    d_model, y_model, v_model = seen
    goes_on = t.identifier == self.stands
    slack = 1.5 if goes_on else 1.0
    if t.vLead > MOVING or v_ego < MOVING or abs(t.yRel - y_model) > slack * 1.5 or \
       abs(t.yRel - path(t.dRel)) > (OUT_OF_PATH if goes_on else float(np.interp(t.dRel, (NEAR, 2 * NEAR), (IN_PATH, OUT_OF_PATH)))):
      return False
    if self.alone >= ALONE_FRAMES and abs(t.vLead) < ALONE_STILL and t.cnt >= OLD_ENOUGH and ALONE_NEAREST * d_model < t.dRel < d_model + 5.0 and \
       (self.passed is None or self.odometer + t.dRel > self.passed + PASSED_ROOM):
      return True
    if abs(t.dRel - d_model) > slack * max(5.0, 0.2 * d_model):
      return False
    if goes_on:
      return True
    if t.cnt < STANDS_FRAMES or len(self.distances) <= STANDS_FRAMES or v_model > STANDS_SLOWER * v_ego:
      return False
    return self._shrinks() > STANDS_SHARE * v_ego

  def _is_nearer(self, t, v_ego: float, prob: float, following: float) -> bool:
    merges = self.merging.get(t.identifier, 0)
    if (t.identifier not in self.in_path and merges == 0) or t.vLead < MOVING or t.dRel < 1.0:
      return False
    if t.identifier == self.nearer:
      return prob >= HINT_GONE and t.dRel < following - 1.0
    return prob >= HINT and t.cnt >= OLD_ENOUGH and max(self.in_path.get(t.identifier, 0), merges) >= FRAMES and \
           t.dRel < min(NEAR, max(NEAR_TIME * v_ego, 10.0)) and t.dRel < following - max(4.0, 0.2 * following)

  def _slide(self, tracks: list[Any], path: Callable[[float], float]) -> None:
    sides = {}
    for t in tracks:
      side, before = t.yRel - path(t.dRel), self.sides.get(t.identifier)
      sides[t.identifier] = before if before is not None and abs(side - before[-1]) < MERGE_JUMP else deque(maxlen=MERGE_FRAMES)
      sides[t.identifier].append(side)
    self.sides = sides

  def _merges(self, t, v_ego: float, d_model: float, torn: float) -> bool:
    sides = self.sides[t.identifier]
    if len(sides) < MERGE_FRAMES or t.dRel < MERGE_NEAREST:
      return False
    toward = -float(np.polyfit(np.arange(MERGE_FRAMES) * DT_MDL, sides, 1)[0]) * np.sign(sides[-1])
    if t.identifier == self.nearer:  # once it counts, until it is in the path or stays where it is
      return toward > 0.0 and abs(sides[-1]) < MERGE_SIDE
    if torn < MERGE_TORN or d_model > MERGE_SEEN or t.vLead > v_ego - MERGE_SLOWER:
      return False
    return toward > MERGES and abs(sides[-1]) < MERGE_SIDE and abs(sides[-1]) - MERGE_SOON * toward < IN_PATH

  @staticmethod
  def _nearest(tracks: Iterable[Any]) -> Any | None:
    return next(iter(sorted(tracks, key=lambda t: t.dRel)), None)
