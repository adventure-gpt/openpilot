#!/usr/bin/env python3
"""Decides what to say out loud, for soundd to play (WhiskersPilot). Sends whiskersSpeech.

A maneuver is said up to three times, depending on the speed: early ("In two miles, take the exit on the right."), near, and at the turn
("Turn left."). A second one that follows closely is added with "Then". Nothing is said off the route, after arrival, or while the route keeps
changing, and no sentence is started that couldn't end before the turn. It also speaks the answers to the voice commands of listend.py.
See docs/whiskerspilot/VOICE.md.
"""
from __future__ import annotations

import math
import time
import wave
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import openpilot.cereal.messaging as messaging
from openpilot.common.basedir import BASEDIR
from openpilot.common.params import Params
from openpilot.common.realtime import Ratekeeper
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import features
from openpilot.whiskers.voice_phrases import METRIC_DISTANCES, PHRASES, US_DISTANCES

VOICE_DIR = Path(BASEDIR) / "openpilot/selfdrive/assets/whiskers/voice"
SERVICES = ['navInstruction', 'whiskersNavState', 'navRoute', 'carState', 'selfdriveState']
ARRIVE_TYPES = ("arrive",)
ROUNDABOUTS = ("roundabout", "rotary")
SILENT_TYPES = ("depart", "exit roundabout", "exit rotary", "notification")

SAME_MANEUVER = 80.0      # m: maneuvers of one kind this close together, counted from the destination, are the same one
FLAPPING_CHANGES = 3      # new routes within FLAPPING_WINDOW: silent until it has been steady for QUIET_AFTER_FLAPPING
FLAPPING_WINDOW = 60.0    # s
QUIET_AFTER_FLAPPING = 30.0
RECALCULATING_EVERY = 30.0
PAUSE = 0.4               # s between sentences
HEARD_MAX_AGE = 3.0       # s: an older command from listend is from before this process


def load_durations(folder: Path = VOICE_DIR) -> dict[str, float]:
  """Seconds of each recording that is there and can be read."""
  durations = {}
  for path in folder.glob("*.wav"):
    try:
      with wave.open(str(path), "rb") as f:
        durations[path.stem] = f.getnframes() / f.getframerate()
    except (OSError, EOFError, wave.Error):
      cloudlog.warning(f"voiced: can't read {path.name}")
  return durations


@dataclass(frozen=True)
class Maneuver:
  distance: float  # m from the car
  type: str
  modifier: str
  exit: int = 0    # of a roundabout


@dataclass(frozen=True)
class Ahead:
  """The route as it is now."""
  maneuvers: tuple[Maneuver, ...]  # nearest first
  remaining: float                 # m to the destination


def clip_for(m: Maneuver) -> str | None:
  """The recording that names a maneuver, or None when there is nothing to say."""
  kind, modifier = m.type, m.modifier
  side = "left" if "left" in modifier else "right" if "right" in modifier else ""
  if kind in SILENT_TYPES:
    return None
  if kind in ARRIVE_TYPES:
    return f"arrive_{side}" if side else "arrive"
  if kind in ROUNDABOUTS:
    return f"roundabout_{m.exit}" if 1 <= m.exit <= 7 else "roundabout"
  if modifier == "uturn":
    return "uturn"
  if kind in ("off ramp", "on ramp", "merge", "fork"):
    name = {"off ramp": "exit", "on ramp": "ramp", "merge": "merge", "fork": "keep"}[kind]
    if side:
      return f"{name}_{side}"
    return None if name == "keep" else name
  if "slight" in modifier:
    return f"bear_{side}"
  if "sharp" in modifier:
    return f"sharp_{side}"
  if side:
    return f"turn_{side}"
  # going straight on is only worth saying where the road ends or the driver is asked to choose
  return "straight" if modifier == "straight" and kind in ("turn", "end of road") else None


def expand(clip: str) -> list[str]:
  """The recordings of a maneuver. A roundabout exit is two, which keeps the recordings small."""
  kind, _, number = clip.partition("_")
  return ["at_roundabout", f"take_{number}"] if kind == "roundabout" and number else [clip]


def stages(speed: float, motorway: bool, metric: bool) -> tuple[float | None, float, float]:
  """(early, near, now) in meters: where each of the announcements belongs at this speed."""
  now = min(max(speed * 4.0, 30.0), 130.0)
  if speed >= 22.0 or (motorway and speed >= 18.0):
    return (2000.0, 500.0, now) if metric else (3218.7, 804.7, now)
  if speed >= 13.0:
    return (500.0, 200.0, now) if metric else (402.3, 152.4, now)
  return None, 152.4, now


def due(d: float, speed: float, motorway: bool, metric: bool) -> str | None:
  early, near, now = stages(speed, motorway, metric)
  if d < 0:
    return None
  if d <= now:
    return "now"
  if max(now * 1.5, near * 0.5) <= d <= near + speed * 1.5:
    return "near"
  if early is not None and max(near * 1.4, early * 0.6) <= d <= early + speed * 2.0:
    return "early"
  return None


def distance_clip(d: float, metric: bool) -> str:
  table = METRIC_DISTANCES if metric else US_DISTANCES
  return min(table, key=lambda name: abs(math.log(table[name] / max(d, 1.0))))


def number_clips(n: int) -> list[str]:
  n = min(max(n, 1), 999)
  clips = []
  if n >= 100:
    clips += [f"n_{n // 100}", "hundred"]
    n %= 100
  if n >= 20:
    clips.append(f"n_{n // 10 * 10}")
    n %= 10
  if n:
    clips.append(f"n_{n}")
  return clips


def how_far_clips(meters: float, seconds: float, metric: bool) -> list[str]:
  length = meters / (1000.0 if metric else 1609.344)
  unit, units = ("kilometer", "kilometers") if metric else ("mile", "miles")
  if length < 0.95:
    clips = ["less_than", "n_1", unit]
  else:
    clips = [*number_clips(round(length)), unit if round(length) == 1 else units]
  clips += ["to_go", "about"]
  minutes = max(1, round(seconds / 60))
  if minutes >= 60:
    hours, minutes = divmod(minutes, 60)
    clips += [*number_clips(hours), "hour" if hours == 1 else "hours"]
  if minutes:
    clips += [*number_clips(minutes), "minute" if minutes == 1 else "minutes"]
  return clips


@dataclass
class Told:
  clip: str
  to_end: float                      # m from the maneuver to the destination: the same for it whatever the car does
  stages: set[str] = field(default_factory=set)


class Announcer:
  """Which recordings to play now, if any. No messages and no files here, so that whole drives can be run through it."""

  def __init__(self, durations: dict[str, float]):
    self.durations = durations
    self.reset(None)

  def reset(self, destination) -> None:
    self.destination = destination
    self.told: list[Told] = []
    self.route_id: int | None = None
    self.changes: list[float] = []
    self.quiet_until = 0.0
    self.last_recalculating = -math.inf
    self.recalculate = False
    self.arrived = False
    self.busy_until = 0.0

  def duration(self, clips: list[str]) -> float:
    """Of the whole sentence; infinite if a recording is missing: half a direction can mislead."""
    return sum(self.durations.get(clip, math.inf) for clip in clips)

  def say(self, now: float, clips: list[str]) -> list[str] | None:
    length = self.duration(clips)
    if not clips or math.isinf(length):
      return None
    self.busy_until = now + length + PAUSE
    return clips

  def route_changed(self, now: float, route_id: int) -> None:
    if route_id == self.route_id:
      return
    if self.route_id is not None:
      self.changes = [t for t in self.changes if now - t < FLAPPING_WINDOW] + [now]
      if len(self.changes) >= FLAPPING_CHANGES:
        self.quiet_until = now + QUIET_AFTER_FLAPPING
      self.recalculate = True
    self.route_id = route_id

  def record(self, clip: str, to_end: float) -> Told:
    for told in self.told:
      if told.clip == clip and abs(told.to_end - to_end) < SAME_MANEUVER:
        told.to_end = to_end
        return told
    self.told = self.told[-20:] + [Told(clip, to_end)]
    return self.told[-1]

  def update(self, now: float, ahead: Ahead | None, speed: float, motorway: bool, metric: bool, off_route: bool) -> list[str] | None:
    if ahead is None or off_route or self.arrived or now < self.quiet_until or now < self.busy_until:
      return None
    if self.recalculate:
      self.recalculate = False
      if now - self.last_recalculating >= RECALCULATING_EVERY:
        self.last_recalculating = now
        return self.say(now, ["recalculating"])
    if not ahead.maneuvers:
      return None
    first = ahead.maneuvers[0]
    clip = clip_for(first)
    if clip is None:
      return None
    d = first.distance
    stage = due(d, speed, motorway, metric)
    if stage is None:
      return None
    told = self.record(clip, ahead.remaining - d)
    order = ("early", "near", "now")
    if stage in told.stages:
      return None

    arriving = first.type in ARRIVE_TYPES
    if stage == "now":
      side = clip.partition("_")[2]
      sentence = ["arrived", *([f"destination_{side}"] if side else [])] if arriving else expand(clip)
    else:
      sentence = [distance_clip(d - speed * 1.2, metric), *expand(clip)]

    following = None
    if stage != "early" and not arriving and len(ahead.maneuvers) > 1:
      second = ahead.maneuvers[1]
      second_clip = clip_for(second)
      if second_clip is not None and second.distance - d <= max(150.0, speed * 8.0):
        following = (second_clip, ahead.remaining - second.distance)

    time_left = d / speed if speed > 1.0 else math.inf
    room = time_left - (1.0 if stage != "now" else 0.0)
    if following is not None and self.duration([*sentence, "then", *expand(following[0])]) <= room:
      sentence += ["then", *expand(following[0])]
    else:
      following = None
    # an arrival is told even when the car is all but there: nothing comes after it to be late for
    if self.duration(sentence) > room and not (arriving and stage == "now"):
      return None

    told.stages.update(order[:order.index(stage) + 1])
    if following is not None:
      self.record(*following).stages.update(("early", "near"))  # only the reminder at the turn is left to say
    if arriving and stage == "now":
      self.arrived = True
    return self.say(now, sentence)


class Voiced:
  def __init__(self, sm, params: Params | None = None, durations: dict[str, float] | None = None):
    self.sm = sm
    self.params = params or Params()
    self.announcer = Announcer(load_durations() if durations is None else durations)
    self.id = 0
    self.speaking_until = 0.0
    self.muted = False
    self.answering = False  # the sentence being said is the answer to a command, which "mute" doesn't cut off
    self.directions = self.metric = False
    self.destination = None
    self.heard_at: float | None = None
    self.settings_at = -math.inf

  def read_settings(self, now: float) -> None:
    if now - self.settings_at < 0.5:
      return
    self.settings_at = now
    self.directions = features.on(self.params, "WhiskersSpokenDirections") and self.params.get_bool("NavigationEnabled")
    self.metric = self.params.get_bool("IsMetric")
    destination = self.params.get("NavDestination")
    key = (destination.get("latitude"), destination.get("longitude")) if isinstance(destination, dict) else None
    if key != self.destination:
      self.destination = key
      self.announcer.reset(key)

  def ahead(self, now: float) -> tuple[Ahead | None, bool, bool]:
    """(the route, off it, on a motorway) from the latest messages."""
    sm = self.sm
    if self.destination is None or not sm.alive['navInstruction'] or not sm.valid['navInstruction']:
      return None, False, False
    ni = sm['navInstruction']
    state_ok = sm.alive['whiskersNavState'] and sm.valid['whiskersNavState']
    state = sm['whiskersNavState']
    off_route = state_ok and state.offRoute
    motorway = state_ok and state.motorway
    traveled = sm['carState'].vEgo * min(max(now - sm.recv_time['navInstruction'], 0.0), 1.5) if sm.alive['carState'] else 0.0
    upcoming = [(m.distance, m.type, m.modifier) for m in ni.allManeuvers]
    if not upcoming:
      upcoming = [(ni.maneuverDistance, ni.maneuverType, ni.maneuverModifier)]
    # allManeuvers come from the same step as maneuverDistance, which is corrected for the age of the GPS fix
    shift = ni.maneuverDistance - upcoming[0][0]
    maneuvers = tuple(Maneuver(distance + shift - traveled, kind, modifier, state.roundaboutExit if state_ok and i == 0 else 0)
                      for i, (distance, kind, modifier) in enumerate(upcoming[:2]))
    return Ahead(maneuvers, ni.distanceRemaining - traveled), off_route, motorway

  def heard(self, now: float) -> list[str] | None:
    """The answer to a new voice command from listend."""
    command = self.params.get("WhiskersVoiceHeard")
    if not isinstance(command, dict) or command.get("at") == self.heard_at:
      return None
    self.heard_at = command.get("at")
    if not isinstance(self.heard_at, float) or not 0 <= now - self.heard_at < HEARD_MAX_AGE:
      return None
    reply = command.get("reply")
    if reply == "how_far":
      sm = self.sm
      if not sm.alive['navInstruction'] or not sm.valid['navInstruction']:
        return ["heard", "no_route"]
      ni = sm['navInstruction']
      return ["heard", *how_far_clips(ni.distanceRemaining, ni.timeRemaining, self.metric)]
    if reply in ("muted", "unmuted"):
      self.muted = reply == "muted"
    return ["heard", reply] if reply in PHRASES else None

  def update(self, now: float) -> tuple[int, list[str]] | None:
    """What to send now: (id, recordings), with id 0 to stop what is being said. None: nothing."""
    self.read_settings(now)
    sm = self.sm
    if sm.updated['navRoute']:
      coordinates = sm['navRoute'].coordinates
      if len(coordinates):
        points = [coordinates[0], coordinates[len(coordinates) // 2], coordinates[-1]]
        self.announcer.route_changed(now, zlib.crc32(repr((len(coordinates), [(p.longitude, p.latitude) for p in points])).encode()))

    answer = self.heard(now)
    if answer is not None:
      clips = self.announcer.say(now, answer)
      return self.send(clips) if clips else None

    if self.speaking_until > now and (self.muted or not self.directions) and not self.answering:
      self.speaking_until = 0.0
      self.announcer.busy_until = 0.0
      return 0, []
    if not self.directions or self.muted or (sm.alive['selfdriveState'] and sm['selfdriveState'].alertSound.raw != 0):
      return None  # an alert goes first: the sentence waits for it, if it still fits then
    ahead, off_route, motorway = self.ahead(now)
    speed = sm['carState'].vEgo if sm.alive['carState'] else 0.0
    clips = self.announcer.update(now, ahead, speed, motorway, self.metric, off_route)
    return self.send(clips) if clips else None

  def send(self, clips: list[str]) -> tuple[int, list[str]]:
    self.id += 1
    self.answering = clips[0] == "heard"
    self.speaking_until = self.announcer.busy_until - PAUSE
    return self.id, clips


def speech_text(clips: list[str]) -> str:
  """The sentence as it reads, with numbers in digits: for the screen and the log."""
  words: list[str] = []
  number = 0
  for clip in [*clips, ""]:
    if clip.startswith("n_"):
      number += int(clip[2:])
    elif clip == "hundred":
      number *= 100
    else:
      if number:
        words.append(str(number))
        number = 0
      if clip in PHRASES:
        word = PHRASES[clip]
        words.append(word[0].lower() + word[1:] if words and words[-1].endswith(",") else word)
  text = " ".join(words)
  return text if not text or text.endswith(".") else text.rstrip(",") + "."


def speech_message(sentence_id: int, clips: list[str]):
  msg = messaging.new_message('whiskersSpeech', valid=True)
  msg.whiskersSpeech.id = sentence_id
  msg.whiskersSpeech.clips = clips
  msg.whiskersSpeech.text = speech_text(clips)
  return msg


def main():
  pm = messaging.PubMaster(['whiskersSpeech'])
  sm = messaging.SubMaster(SERVICES)
  voiced = Voiced(sm)
  rk = Ratekeeper(5.0, print_delay_threshold=None)
  while True:
    sm.update(0)
    try:
      sentence = voiced.update(time.monotonic())
      if sentence is not None:
        pm.send('whiskersSpeech', speech_message(*sentence))
    except Exception:
      cloudlog.exception("voiced failed")
    rk.keep_time()


if __name__ == "__main__":
  main()
