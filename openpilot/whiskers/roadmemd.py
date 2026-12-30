#!/usr/bin/env python3
"""Learns the roads that the car drives, and says what it knows of the one ahead (WhiskersPilot). Sends whiskersRoadMemory, once a second.

While driving it writes down ten times a second what road_memory.py learns from, in one small file beside the recordings (1 KB a second). The next time
the car is started that drive is learned and the file is deleted, so nothing has to be computed when the car is turned off, and until then the last drive
can be forgotten as if it had never been. What the free map on this device says about a road is noted beside what was seen.

What it holds is where the car goes: it stays in a folder that no upload, backup or record reads, nothing of it is ever logged, and Forget in
Settings deletes it. The messages only have distances. Nothing here steers or brakes, and nothing waits for it: learned_road.py uses it, if chosen.

A file made on the computer (`pipeline twin device`) can be put beside it as from_pc.npz: it is taken over at the next start, with what it says to forget.
"""
from __future__ import annotations

import math
import time
from pathlib import Path

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.common.params import Params
from openpilot.common.realtime import Ratekeeper
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation import map_details
from openpilot.selfdrive.navigation.helpers import latest_gps_source
from openpilot.selfdrive.navigation.route import RouteTracker
from openpilot.selfdrive.navigation.tile_sources import media_dir
from openpilot.whiskers import road_memory as rm

RATE = 10.0
SAVE_EVERY = 30 * RATE       # rows
LONGEST = 12 * 3600 * RATE   # rows, 45 MB
MAP_SECONDS = 20.0           # at the start of a drive, for asking the map about new roads. The rest waits for the next one
MAX_POSITION_ERROR = 50.0    # m
SLOWEST_COURSE = 2.0         # m/s; slower, the GPS course says nothing
ROUTE_TIMEOUT = 25.0         # s; navd repeats the route every 10
MOST = 8                     # of each kind in a message

EXACT = ("gps_lat", "gps_lon", "gps_time")
ROW = np.dtype([(name, "<f8") for name in EXACT] + [(name, "<f4") for name in (
  "v", "a", "set_speed", "gas", "brake", "steer_pressed", "blinker_l", "blinker_r", "long_on", "lat_on", "curvature", "lead", "lead_d", "lane_change",
  "line_l", "line_r", "line_l_p", "line_r_p", "line_ll_p", "line_rr_p", "shake")])
SERVICES = ['carState', 'carControl', 'controlsState', 'radarState', 'drivingModelData', 'modelV2', 'gpsLocation', 'gpsLocationExternal', 'navRoute']


# *** the files ***


def roads_file() -> Path:
  return rm.folder() / "roads.npz"


def read_memory() -> rm.Memory:
  path = roads_file()
  try:
    return rm.Memory.load(path)
  except FileNotFoundError:
    return rm.Memory()
  except (OSError, ValueError) as e:  # no names of places in what these say
    cloudlog.error(f"roadmemd: the memory can't be read, and a new one begins ({type(e).__name__})")
    try:
      path.replace(path.with_suffix(".unreadable"))
    except OSError:
      pass
    return rm.Memory()


def learn(current: str = "") -> rm.Memory:
  """At the start of a drive: the memory, with the drives in it that are over and what came from the computer. current: the key of this drive."""
  folder = rm.folder()
  if not folder.is_dir():
    return rm.Memory()
  # each file is renamed before it is read: one that ended this process twice is given up
  for path in (*folder.glob("*.again"), *folder.glob("*.taking")):
    path.unlink(missing_ok=True)
  drives = [path.replace(path.with_suffix(".again")) for path in sorted(folder.glob("*.learning"))]
  drives += [path.replace(path.with_suffix(".learning")) for path in sorted(folder.glob("*.drive")) if path.stem != current]
  memory = read_memory()
  changed = bool(drives)
  from_pc = folder / "from_pc.npz"
  if from_pc.exists():
    from_pc = from_pc.replace(from_pc.with_suffix(".taking"))
    try:
      memory, changed = rm.Memory.load(from_pc).joined(memory), True
    except ValueError as e:
      cloudlog.error(f"roadmemd: the computer's file can't be read ({e})")
  for path in drives:
    try:
      memory.add(rm.passes_of(read_drive(path), path.stem))
    except Exception as e:
      cloudlog.error(f"roadmemd: a drive can't be learned ({type(e).__name__})")
  if ask_maps(memory) or changed:
    memory.save(roads_file())
  for path in (*drives, from_pc):  # only now
    path.unlink(missing_ok=True)
  return memory


def ask_maps(memory: rm.Memory) -> int:
  until, count = time.monotonic() + MAP_SECONDS, 0
  for path in map_details.files_in(media_dir()):
    try:
      details = map_details.MapDetails(path)
    except Exception:  # mapinfod says so in the log
      continue
    try:
      count += rm.ask_map(memory, details, f"{path.name} {path.stat().st_size}", max(until - time.monotonic(), 0.0))
    except Exception as e:
      cloudlog.error(f"roadmemd: the map can't be asked ({type(e).__name__})")
    finally:
      details.close()
  return count


def read_drive(path: Path) -> dict[str, np.ndarray]:
  data = path.read_bytes()
  rows = np.frombuffer(data[:len(data) // ROW.itemsize * ROW.itemsize], dtype=ROW)  # the last one may be half written
  return {name: rows[name].astype(np.float64) for name in ROW.names or ()}


# *** what is driven now ***


def row_of(sm, shake: float) -> tuple:
  """One row of ROW from the newest messages, under the names and with the rules of tools/whiskers/pipeline/signals.py. NaN: nobody said."""
  nan = math.nan
  row = dict.fromkeys(ROW.names or (), nan)
  row["shake"] = shake
  if sm.seen['carState']:
    CS = sm['carState']
    row |= {"v": CS.vEgo, "a": CS.aEgo, "set_speed": CS.vCruiseCluster / 3.6 if 0 < CS.vCruiseCluster < 250 else nan, "gas": CS.gasPressed,
            "brake": CS.brakePressed, "steer_pressed": CS.steeringPressed, "blinker_l": CS.leftBlinker, "blinker_r": CS.rightBlinker}
  if sm.seen['carControl']:
    row |= {"long_on": sm['carControl'].longActive, "lat_on": sm['carControl'].latActive}
  if sm.seen['controlsState']:
    row["curvature"] = sm['controlsState'].curvature
  if sm.seen['radarState']:
    lead = sm['radarState'].leadOne
    row |= {"lead": lead.present, "lead_d": lead.dRel if lead.present else nan}
  if sm.seen['drivingModelData']:
    lines, meta = sm['drivingModelData'].laneLineMeta, sm['drivingModelData'].meta
    row |= {"line_l": lines.leftY, "line_r": lines.rightY, "line_l_p": lines.leftProb, "line_r_p": lines.rightProb,
            "lane_change": meta.laneChangeState.raw}
  if sm.seen['modelV2'] and len(probs := sm['modelV2'].laneLineProbs) == 4:
    row |= {"line_ll_p": probs[0], "line_rr_p": probs[3]}
  source = latest_gps_source(sm)
  if source is not None:
    gps = sm[source]
    if gps.horizontalAccuracy < MAX_POSITION_ERROR:
      row |= {"gps_lat": gps.latitude, "gps_lon": gps.longitude}
    if gps.unixTimestampMillis > 1_500_000_000_000:
      row["gps_time"] = gps.unixTimestampMillis / 1000
  return tuple(float(row[name]) for name in ROW.names or ())


class Recorder:
  """Rows of this drive, added to its file every half minute."""

  def __init__(self, key: str):
    self.path = rm.folder() / f"{key}.drive"
    self.path.parent.mkdir(parents=True, exist_ok=True)
    self.path.touch()
    self.rows: list[tuple] = []
    self.written = self.path.stat().st_size // ROW.itemsize
    self.forgotten = False  # the driver used Forget during this drive

  def add(self, row: tuple, times: int = 1) -> None:
    if self.written + len(self.rows) < LONGEST:
      self.rows += [row] * times
    if len(self.rows) >= SAVE_EVERY:
      self.save()

  def save(self) -> None:
    if not self.path.exists():
      self.forgotten, self.written, self.rows = True, 0, []
    self.path.parent.mkdir(parents=True, exist_ok=True)
    with open(self.path, "ab") as f:
      f.write(np.array(self.rows, dtype=ROW).tobytes())
    self.written, self.rows = self.written + len(self.rows), []


class RoadMemory:
  def __init__(self, memory: rm.Memory):
    self.follower = rm.Follower(memory)
    self.size = rm.size(memory)
    self.fix_at = 0
    self.tracker: RouteTracker | None = None
    self.route_key: bytes | None = None

  def _route(self, sm):
    """How far a (latitude, longitude) is from the active route, or None without one."""
    if sm.updated['navRoute']:
      route = [(c.longitude, c.latitude) for c in sm['navRoute'].coordinates]
      key = np.array(route, dtype=np.float64).tobytes()
      if key != self.route_key:
        self.route_key, line = key, np.array(route, dtype=np.float64).reshape(-1, 2)
        self.tracker = RouteTracker(line) if len(line) >= 2 and np.isfinite(line).all() else None
    if self.tracker is None or time.monotonic() - sm.recv_time['navRoute'] > ROUTE_TIMEOUT:
      return None
    tracker = self.tracker
    return lambda place: tracker.distance_from(place[1], place[0])

  def moved(self, meters: float) -> None:
    self.follower.move(meters)

  def update(self, sm) -> rm.Ahead | None:
    source = latest_gps_source(sm)
    if source is None:
      self.follower.now = None
      return None
    gps = sm[source]
    if sm.logMonoTime[source] != self.fix_at and gps.speed >= SLOWEST_COURSE and gps.horizontalAccuracy < MAX_POSITION_ERROR:
      self.fix_at = sm.logMonoTime[source]
      self.follower.fix(gps.latitude, gps.longitude, gps.bearingDeg, sm['carState'].vEgo, time.monotonic() - sm.recv_time[source])
    return self.follower.look(route=self._route(sm))


def message(ahead: rm.Ahead | None, size: dict):
  msg = messaging.new_message('whiskersRoadMemory', valid=ahead is not None)
  out = msg.whiskersRoadMemory
  out.drives, out.roadLength = min(size["drives"], 65535), float(size["km"])
  if ahead is None:
    return msg

  def seen(s: rm.Seen) -> dict:
    return {'passes': min(s.passes, 255), 'times': min(s.times, 255), 'days': min(s.days, 255), 'learned': bool(s.learned)}

  here, things = ahead.here, ahead.things
  out.here, out.until, out.fork = seen(ahead.seen), float(ahead.until), bool(ahead.fork)
  out.usualSpeed, out.speedByHand, out.setSpeed = float(here["speed"]), float(here["hand"]), float(here["wish"])
  out.lanePosition, out.lanePositionByHand, out.laneWidth = float(here["offset"]), float(here["offset_hand"]), float(here["width"])
  out.stops = [{'distance': float(d), 'seen': seen(s.seen), 'always': bool(s.always), 'sure': bool(s.sure), 'spread': float(s.spread),
                'brakedFrom': float(s.braked_from)} for d, s in things.stops[:MOST]]
  out.curves = [{'start': float(d), 'tight': float(d + c.tight - c.start), 'end': float(d + c.end - c.start), 'radius': float(c.radius),
                 'heading': float(c.heading), 'seen': seen(c.seen), 'speed': float(c.comfort), 'room': float(c.inside), 'cuts': bool(c.cuts)}
                for d, c in things.curves[:MOST]]
  worth = [(d, s) for d, s in things.spots if s.seen.times > 1]
  out.spots = [{'start': float(d), 'end': float(d + s.end - s.start), 'kind': s.kind, 'seen': seen(s.seen), 'size': float(s.size)} for d, s in worth[:MOST]]
  out.disputed = [float(d) for d, _, s in things.disputed[:MOST] if s.learned]
  return msg


def this_drive(params: Params, seconds: float = 10.0) -> str:
  """The recording's name, which loggerd chooses when the drive starts. The computer calls the drive the same."""
  until = time.monotonic() + seconds
  while not (route := params.get("CurrentRoute")) and time.monotonic() < until:
    time.sleep(0.5)
  return rm.key_of(route or f"not recorded {time.monotonic_ns()}")


def main() -> None:
  key = this_drive(Params())
  try:
    memory = learn(key)
  except Exception as e:  # a full disk, for example. The drive goes on without what is known, and nothing is deleted
    cloudlog.error(f"roadmemd: learning failed ({type(e).__name__})")
    memory = rm.Memory()
  roads, recorder = RoadMemory(memory), Recorder(key)
  sm = messaging.SubMaster(SERVICES)
  pm = messaging.PubMaster(['whiskersRoadMemory'])
  shakes = messaging.sub_sock('accelerometer', conflate=False)

  rk = Ratekeeper(RATE, print_delay_threshold=None)
  last, ticks = time.monotonic(), 0
  while True:
    sm.update(0)
    now = time.monotonic()
    elapsed = now - last
    times = max(round(elapsed * RATE), 1)  # a tenth that this process missed counts as the one after it
    last = now
    shake = math.nan
    for m in messaging.drain_sock(shakes):
      v = m.accelerometer.acceleration.v
      if len(v) == 3:
        shake = float(np.fmax(shake, abs(math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2) - 9.81)))
    try:
      if sm.seen['carState']:
        recorder.add(row_of(sm, shake), min(times, 50))
        roads.moved(sm['carState'].vEgo * elapsed)
      if recorder.forgotten:
        roads, recorder.forgotten = RoadMemory(read_memory()), False
    except OSError as e:
      cloudlog.error(f"roadmemd: this drive can't be written down ({type(e).__name__})")
      recorder.rows = []
    ticks += 1
    if ticks % int(RATE) == 0:
      ahead = None
      try:
        ahead = roads.update(sm)
      except Exception as e:  # no traceback: it could hold a place
        cloudlog.error(f"roadmemd: following failed ({type(e).__name__})")
        roads = RoadMemory(rm.Memory())
      pm.send('whiskersRoadMemory', message(ahead, roads.size))
    rk.keep_time()


if __name__ == "__main__":
  main()
