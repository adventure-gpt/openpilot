"""Warns when there is a stop sign or a red light ahead and the car isn't slowing down for it (WhiskersPilot).

mapinfod says where the stops are (whiskersMapInfo). This class, in selfdrived, only decides when to say so. It returns an alert for the screen and
the speaker; it never brakes, and nothing about the driving depends on it. It works with WhiskersPilot on and while driving by hand.

* Stop signs that face us only. The map doesn't know a light's color: a warning at every green light would teach the driver to ignore the one that
  matters. Lights, yields and railroad crossings are only drawn (ui/whiskers/overlays/stop_ahead.py).
* With Look for Signs and Lights, signsd says which places are to stop at (whiskersRoadSigns): also signs that the map doesn't have, and lights while
  the camera sees them red. A light that turns green takes its warning along.
* At the last moment from which stopping is still comfortable (COMFORT), with time to react (REACTION).
* Quiet while the driver brakes or speeds up on purpose, while the car already slows enough, while WhiskersPilot's plan stops, below walking-fast
  speeds, and while a sharp turn comes first. Not while WhiskersPilot brakes too little to stop at the line: the driver may think that it will.
* The camera may tell one red light twice, and the nearer place may be wrong: at 0000004a 8:44 it jumped from 43 m to 14 m ahead, while the car braked as it
  should for the one at 43 m, and the warning came. So a light that turns up short of one that is known already is part of that one's stop.
* One warning for each sign. A sign that was warned about and then driven through without slowing is taken to be a mistake of the map, and is not
  warned about again this drive.
"""
from __future__ import annotations

import math

from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived.events import ET, Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert
from openpilot.whiskers.seen_lights import SeenLights
from openpilot.whiskers.tight_turn import HERE, distance_text

ALERT_TYPE = f"stopAhead/{ET.PERMANENT}"  # not ET.WARNING: selfdrived drops those while WhiskersPilot is off, and this is for driving by hand too

COMFORT = 2.5              # m/s^2, the braking that is still comfortable
REACTION = 1.0             # s until the driver brakes
MIN_SPEED = 8.0            # m/s, about 18 mph. Below it stopping takes a few meters, and a warning would come with every ordinary stop
LATE = 3.0                 # m before the line, closer than which a new warning is no use
CONFIRM_SECONDS = 0.3      # the reason has to last, so that a jump of the GPS says nothing
SHOW_SECONDS = 6.0
CHIME_SECONDS = 1.0
SEEN_WINDOW = 1.4          # times the warning distance: braking this close to the sign is braking for it
BRAKING = 1.2              # m/s^2, this much slowing answers the warning, or...
BRAKING_SHARE = 0.7        # ...this share of what stopping at the line takes, if that is less
TOO_LITTLE = 0.85          # WhiskersPilot's braking doesn't stop the car in time with less than this share, where that takes more than...
FIRM = 1.9                 # m/s^2
ON_PURPOSE = 0.6           # m/s^2 with the gas pedal down
STALE_SECONDS = 3.0        # mapinfod sends once a second
CAMERA_STALE = 1.0         # signsd four times
SAME_STOP = 40.0           # m, reports this close together are one sign
KNOWN = 1.0                # s that a light has been told for, for another one short of it to be the same
FORGET = 100.0             # m behind the car
TURN_HEADING = 60.0        # degrees, and...
TURN_RADIUS = 40.0         # m: a turn the car slows for anyway
PASSED_CLOSE = 30.0        # m, the map listed it this close before it was passed, so the car did drive past it
REJECTED_NEAR = 40.0       # m, plus a part of the distance, for where the sign would be along the car's heading
REJECTED_HEADING = 45.0    # degrees
EARTH = 6371000.0


class Sign:
  def __init__(self, position: float, light: bool = False):
    self.position = position          # on the odometer
    self.light = light                # a red light. Red ends, so it is never remembered as a mistake
    self.reported = math.inf          # m, the last distance from the map
    self.listed = False               # in the map's last message
    self.learned = False              # not on the map: the car has always stopped there, see road_memory.py
    self.age = 0.0                    # s since it was first told
    self.confirm = 0.0
    self.shown: float | None = None   # seconds since the warning began
    self.heard = 0.0
    self.done = False                 # answered or over: nothing more is said about it
    self.warned = False
    self.slowest = math.inf           # m/s, near the line
    self.judged = False
    self.same_as: Sign | None = None  # the light that was known before, if this one turned up short of it


class StopAhead:
  def __init__(self):
    self.signs: list[Sign] = []
    self.turns: list[float] = []      # where sharp turns start, on the odometer
    self.usual: list[float] = []      # places on the odometer where every drive has stopped, see road_memory.py
    self.lights = SeenLights()
    self.odometer = 0.0
    self.age = math.inf               # of the map's last message
    self.camera_age = math.inf        # and of signsd's last one while it looks at the camera
    self.fix: tuple[float, float, float] | None = None  # latitude, longitude, heading
    self.fix_age = math.inf
    self.rejected: list[tuple[float, float, float]] = []

  def _track(self, sm, CS) -> None:
    self.odometer += max(CS.vEgo, 0.0) * DT_CTRL
    self.lights.drive(max(CS.vEgo, 0.0) * DT_CTRL)
    self.age += DT_CTRL
    self.fix_age += DT_CTRL
    self.camera_age += DT_CTRL
    self._locate(sm)
    looking = sm.updated.get('whiskersRoadSigns') and sm.valid['whiskersRoadSigns'] and sm['whiskersRoadSigns'].looking
    if looking:
      self.camera_age = 0.0
      self._read_camera(sm['whiskersRoadSigns'])
    if sm.updated['whiskersMapInfo']:
      self.age = 0.0
      self._read_usual(sm)
      if self.camera_age > CAMERA_STALE:  # signsd has the map's stops too
        self._read(sm)
      self._read_turns(sm)
    if self.age > STALE_SECONDS or not sm.valid['whiskersMapInfo']:
      self.usual = []
    if self.camera_age > CAMERA_STALE and (self.age > STALE_SECONDS or not sm.valid['whiskersMapInfo']):
      for sign in self.signs:
        sign.listed = False
      self.turns = []

  def _locate(self, sm) -> None:
    for name in ('gpsLocationExternal', 'gpsLocation'):
      if sm.updated.get(name):
        gps = sm[name]
        if gps.hasFix and all(map(math.isfinite, (gps.latitude, gps.longitude, gps.bearingDeg))):
          self.fix, self.fix_age = (gps.latitude, gps.longitude, gps.bearingDeg), 0.0

  def _read(self, sm) -> None:
    signs = [stop for stop in sm['whiskersMapInfo'].stops if stop.kind == 'stopSign' and stop.facesUs]
    self._list([(stop.distance, False, stop.basis == 'learned') for stop in signs])

  def _read_camera(self, signs) -> None:
    self.lights.read(signs)
    # without a sign in sight, signsd has an action only for the map's own stops, never for a learned one
    self._list([(stop.distance, stop.kind == 'signal', False) for stop in signs.stops if stop.action != 'nothing'])

  def _read_usual(self, sm) -> None:
    info = sm['whiskersMapInfo']
    self.usual = [self.odometer + stop.distance for stop in (*info.stops, *info.usualStops)
                  if stop.basis == 'learned' and stop.kind == 'stopSign' and stop.facesUs and math.isfinite(stop.distance)]

  def _list(self, stops: list[tuple[float, bool, bool]]) -> None:
    """(m ahead, a light, a usual stop) of what is known now, from the camera or the map. The usual stops come on top: signsd says nothing about them.
    Not where the camera sees a green light that the map doesn't have: it was red then"""
    stops = stops + [(place - self.odometer, False, True) for place in self.usual if not self.lights.go(place - self.odometer)]
    for sign in self.signs:
      sign.listed = False
    for distance, light, learned in stops:
      if not math.isfinite(distance):
        continue
      position = self.odometer + distance
      if learned and any(s.listed and abs(s.position - position) < SAME_STOP for s in self.signs):
        continue  # the map or the camera has it too
      near = [s for s in self.signs if not s.listed and s.light == light and abs(s.position - position) < SAME_STOP]
      if light:  # the one that stayed where it was keeps its place, in whatever order they are told
        others = [self.odometer + d for d, is_light, _ in stops if is_light and math.isfinite(d) and d != distance]
        near = [s for s in near if not any(abs(s.position - other) < abs(s.position - position) for other in others)]
      sign = min(near, key=lambda s: abs(s.position - position)) if near else Sign(position, light)
      if not near:
        if light:
          sign.same_as = next((s for s in self.signs if s.light and s.age > KNOWN and not s.done and 0.0 < s.position - position < SAME_STOP), None)
        self.signs.append(sign)
      sign.position, sign.reported, sign.listed = position, distance, True
      sign.learned = learned

  def _read_turns(self, sm) -> None:
    info = sm['whiskersMapInfo']
    self.turns = [self.odometer + c.start for c in info.curves
                  if abs(c.heading) >= TURN_HEADING and 0 < c.radius <= TURN_RADIUS and math.isfinite(c.start)]
    if sm.valid.get('whiskersNavState'):
      self.turns += [self.odometer + t.start for t in sm['whiskersNavState'].turns if t.tight and math.isfinite(t.start)]

  def _spot(self, ahead: float) -> tuple[float, float, float] | None:
    """Where something this far ahead is, going straight on."""
    if self.fix is None or self.fix_age > STALE_SECONDS:
      return None
    latitude, longitude, heading = self.fix
    north, east = ahead * math.cos(math.radians(heading)), ahead * math.sin(math.radians(heading))
    return (latitude + math.degrees(north / EARTH), longitude + math.degrees(east / EARTH / max(math.cos(math.radians(latitude)), 0.1)), heading)

  def _was_wrong(self, ahead: float) -> bool:
    spot = self._spot(ahead)
    if spot is None:
      return False
    for latitude, longitude, heading in self.rejected:
      north = math.radians(spot[0] - latitude) * EARTH
      east = math.radians(spot[1] - longitude) * EARTH * math.cos(math.radians(latitude))
      turned = abs((spot[2] - heading + 180) % 360 - 180)
      if math.hypot(north, east) < REJECTED_NEAR + 0.2 * abs(ahead) and turned < REJECTED_HEADING:
        return True
    return False

  def _judge(self, sign: Sign, v_ego: float) -> None:
    """Passed: was the warning about something that isn't there?"""
    if abs(sign.position - self.odometer) < PASSED_CLOSE:
      sign.slowest = min(sign.slowest, v_ego)
    if not sign.judged and self.odometer > sign.position + PASSED_CLOSE / 2:
      sign.judged = sign.done = True
      if sign.warned and not sign.light and sign.reported < PASSED_CLOSE and MIN_SPEED < sign.slowest < math.inf:
        spot = self._spot(sign.position - self.odometer)
        if spot is not None:
          self.rejected.append(spot)

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    """The alert to show now, if any, given the type of the one that is on the screen."""
    self._track(sm, CS)
    v = max(CS.vEgo, 0.0)
    for sign in self.signs:
      sign.age += DT_CTRL
      self._judge(sign, v)
    self.signs = [s for s in self.signs if s.position > self.odometer - FORGET]

    # one that is being shown stays while the map's jitter puts it just behind the car
    ahead = [s for s in self.signs if s.listed and not s.done and s.position > self.odometer - (0.0 if s.shown is None else HERE)]
    if not ahead:
      return None
    itself = sm['carControl'].longActive and sm.valid['longitudinalPlan']
    asked = -sm['longitudinalPlan'].aTarget if itself else 0.0
    sign = min(ahead, key=lambda s: s.position)
    if (first := sign.same_as) is not None and sign.shown is None and first in ahead and itself and not CS.brakePressed:
      if asked >= TOO_LITTLE * v ** 2 / (2 * max(first.position - self.odometer, 1.0)):
        sign = first
    distance = sign.position - self.odometer
    window = v * (REACTION + CONFIRM_SECONDS) + v ** 2 / (2 * COMFORT)

    need = v ** 2 / (2 * max(distance, 1.0))
    too_little = itself and not CS.brakePressed and need > FIRM and asked < TOO_LITTLE * need
    slowing = (CS.aEgo <= -max(min(BRAKING, BRAKING_SHARE * need), 0.5) and not too_little) or (CS.brakePressed and CS.aEgo < -0.5)
    stops_itself = itself and not too_little and (sm['longitudinalPlan'].shouldStop or asked >= BRAKING)
    if distance <= window * SEEN_WINDOW and slowing and not (itself and not CS.brakePressed):
      sign.done = True  # by the driver. WhiskersPilot's own braking may turn out to be too little farther on: the place was told too far away
    quiet = (sign.done or slowing or v < MIN_SPEED or CS.brakePressed or (CS.gasPressed and CS.aEgo > ON_PURPOSE) or stops_itself
             or any(self.odometer - 5 < turn < sign.position - 15 for turn in self.turns))

    if sign.shown is None:
      sign.confirm = sign.confirm + DT_CTRL if not quiet and LATE < distance <= window and not self._was_wrong(distance) else 0.0
      if sign.confirm < CONFIRM_SECONDS:
        return None
      sign.shown, sign.warned = 0.0, True
    elif quiet or sign.shown > SHOW_SECONDS:
      sign.done = True
      return None

    sign.shown += DT_CTRL
    if shown == ALERT_TYPE:
      sign.heard += DT_CTRL
    chime = sign.heard < CHIME_SECONDS
    text = f"In {distance_text(distance, metric)}" if distance > HERE else ""
    title = "Red Light Ahead" if sign.light else "You Always Stop Here" if sign.learned else "Stop Sign Ahead"
    alert = Alert(title, text, AlertStatus.userPrompt, AlertSize.mid, Priority.LOWER, VisualAlert.none,
                  AudibleAlert.prompt if chime else AudibleAlert.none, .2)
    alert.alert_type, alert.event_type = ALERT_TYPE, ET.PERMANENT
    return alert
