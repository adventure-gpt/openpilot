#!/usr/bin/env python3
"""Looks for stop signs and traffic lights in the road camera's picture and joins them with the map's (WhiskersPilot). Publishes whiskersRoadSigns.

What it finds and decides is in road_signs.py, the network is lab/signs/net.py, made into models/road_signs_1.onnx and so on, and built with the driving model.
This process only moves things around, four times a second: picture in, message out.

The graphics unit belongs to the driving model. So the network runs on two of the processor's big cores (signs_cpu.py), in threads that only get
what nothing else wants: everything that drives goes first there. A look takes about 0.1 s, and that also beside the route
model, which leaves the graphics unit no time.

Where that wasn't built, the network runs on the graphics unit in pieces, one right after the driving model is done with a picture: a look takes four pictures,
and what it finds is known 0.15 s after the picture. The standard model leaves room for that, the route model doesn't. Room sees that without trying.

Pace watches what looking costs: if the driving model loses pictures, gets slow or late, or a look takes too long, it pauses for a minute, and after a few
pauses for the rest of the drive. On the processor a look may take longer, and where only the looks are long, it pauses for some seconds. Without the network,
whether it wasn't built or has paused, the map's stops are still sent, and sign_camera_off.py tells the driver.
"""
from __future__ import annotations

import math
import os
import threading
import time

import numpy as np

from openpilot.cereal import messaging
from openpilot.common.hardware import COMMA_HARDWARE
from openpilot.common.params import Params
from openpilot.common.realtime import config_realtime_process
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import features, signs_cpu
from openpilot.whiskers.road_signs import PARTS, PICTURE_H, Eye, MapStop, Path, Pose, Seen, Stop, Stops, look_for_bars, read
from openpilot.whiskers.sign_camera_off import NO_ROOM, SWITCHED_OFF
from openpilot.whiskers.stop_line import FARTHEST, StopLine, find, from_above, shown

EVERY = 5                # pictures of the camera, 20 a second
# What counts is how long the driving model takes, and that a look is done when the next one begins, 0.25 s later. Not how long one piece takes: on the desk
# (2026-12-29, model_timing.py) the slowest took 28 ms, and in the car (2026-12-30) 57, the first one, with the picture's preparation, beside the screen and
# the cameras. The limit was 40 ms for a piece, so the camera part turned itself off after 15 s. But the driving model took 34.1 instead of 33.6 ms and lost
# no picture, and a whole look took 109 ms at most
LOOK_MOST = 0.160        # s for all pieces of a look
MODEL_MOST = 0.042       # s for the driving model, of the 0.050 between two pictures
# On the processor a look doesn't take the driving model's time, so the route model's 41 to 46 ms are no trouble. At 48 modeld gives a route model up
MODEL_MOST_BESIDE = 0.048  # s for the driving model then
# Nor does a long look there take anything from the driving model. It only has to be done before the next one, 0.25 s later. On 0x3f (2026-12-31) looks
# went from 125 to 169 ms on the way to a red light, for 11 s, while the driving model took 31 ms and lost nothing. With LOOK_MOST that turned the camera
# off for a minute, at the crossing. In 10656 looks of that day's six drives only one took longer than 169 ms
LOOK_MOST_BESIDE = 0.200  # s for a look then
LATE = 0.075             # s from the end of a picture to the driving model's answer. 0.053 is usual, and 0x20 and 0x23 wandered up to 0.1
CORES = (6, 7)           # the planner, the radar and the cameras are on the one, modeld on the other. All of them go before this
DROPS = 4.0              # percent of the driving model's pictures lost, modelV2.frameDropPerc
TROUBLE = 3.0            # s of either before it pauses...
PUT_OFF = 8.0            # ...so much later while the car stops for something that the camera sees
PAUSE = 60.0             # s until it tries again...
MOST_PAUSES = 4          # ...but after so many pauses not in this drive
SHORT_PAUSE = 10.0       # s, on the processor, when only the looks were long and the driving model had no trouble. Those pauses aren't counted
# On 0x20 (2026-12-30) the route model drove for three minutes. Each look beside it cost up to 5.6 % of its pictures, and as this tried again after each
# pause, "Driving Model Lagging" came four times and once "TAKE CONTROL IMMEDIATELY". The standard model takes 33.9 ms, and up to 44 beside the first piece
# of a look, but never for two pictures in a row (0x1c and 0x1f, 14335 pictures)
ROOM = 0.040             # s, a driving model that always takes longer has no time for a piece of a look
SLOW_FRAMES = 2          # of its pictures in a row that took longer: no piece now...
FULL_FRAMES = 4          # ...and no more looking...
FREE_FRAMES = 40         # ...until so many in a row didn't
NO_PICTURE = 10.0        # s without a picture from the camera, or without a look being done, until that is said
MAP_STALE = 3.0          # s
TOO_OLD = 0.5            # s, a picture whose pieces took that long says nothing about now
MOTORWAY = 16.0          # m/s, 36 mph. A motorway has no signs or lights to stop for but those of toll booths, and there the car is slower. On a recorded
                         # drive the brake lights of a van that took an exit passed for a red light at 57 mph, and its radar echo was gone by then
LINE_NEAR = 30.0         # m to a stop from where on a painted line is looked for
SERVICES = ['modelV2', 'carState', 'whiskersMapInfo', 'extrinsicsCalibration', 'radarState']


class Pace:
  """Whether to look at all, so that the driving model never waits. Looking half as often is no way out: over 186 recorded minutes that braked for three
  wrong red lights, two of them a crossing's red hand, and late for real signs."""
  def __init__(self, beside: bool = False):
    """beside: the network runs on the processor, beside the driving model and not in its time"""
    self.beside = beside
    self.model_most, self.look_most = (MODEL_MOST_BESIDE, LOOK_MOST_BESIDE) if beside else (MODEL_MOST, LOOK_MOST)  # s
    self.trouble = 0.0
    self.model_suffers = False  # in this trouble
    self.pauses = 0
    self.until = 0.0
    self.stopped = ""

  def update(self, now: float, dt: float, look: float, model_seconds: float, drops: float, stopping: bool = False, behind: float = 0.0) -> None:
    """Once for each look. dt: s since the last one, look: s for all of its pieces, model_seconds: s that the driving model takes,
    stopping: the car is on its way to a sign or light that the camera sees, and would let go of the brakes without it,
    behind: s from a picture to the driving model's answer"""
    dt = min(dt, 2.0)
    too_long = look > self.look_most or model_seconds > self.model_most
    suffers = model_seconds > self.model_most or drops > DROPS or behind > LATE
    self.trouble = self.trouble + dt if too_long or suffers else max(self.trouble - dt, 0.0)
    self.model_suffers = suffers or (self.model_suffers and self.trouble > 0.0)
    if self.trouble > (TROUBLE + PUT_OFF if stopping else TROUBLE):
      if self.beside and not self.model_suffers:
        self.until = now + SHORT_PAUSE
      else:
        self.pauses += 1
        self.until = now + PAUSE if self.pauses < MOST_PAUSES else math.inf
      self.trouble, self.model_suffers = 0.0, False
      self.stopped = "a look took too long" if too_long else "the driving model lost pictures" if drops > DROPS else "the driving model was late"

  def again(self, now: float) -> bool:
    """Whether a pause is over"""
    if not self.stopped or now < self.until:
      return False
    self.stopped = ""
    return True


class Room:
  """Whether the driving model leaves time for a look, by how long it takes itself"""
  def __init__(self):
    self.full = False
    self.frames = 0  # in a row that say otherwise

  def update(self, model_seconds: float) -> bool:
    """Once for each of its pictures. Whether a piece may run now"""
    slow = model_seconds > ROOM
    self.frames = self.frames + 1 if slow != self.full else 0
    if self.frames >= (FREE_FRAMES if self.full else FULL_FRAMES):
      self.full, self.frames = slow, 0
    return not self.full and self.frames < SLOW_FRAMES


class Network:
  """The compiled network and the warp that makes its input, as modeld and dmonitoringmodeld use theirs. In PARTS pieces: the driving model leaves some
  19 of its 50 ms free on the 3X, and the whole network at once would make it wait."""
  def __init__(self, width: int, height: int):
    from openpilot.common.transformations.camera import DEVICE_CAMERAS  # noqa: F401  a cheap check that the sizes are known
    from openpilot.selfdrive.modeld.helpers import load_model
    from openpilot.system.camerad.cameras.nv12_info import get_nv12_info
    from tinygrad.tensor import Tensor
    self.Tensor = Tensor
    self.parts = [load_model(f'road_signs_{n + 1}') for n in range(PARTS)]
    self.shape, _, self.device = self.parts[0]['input_specs']['planes']
    self.outputs = [{name: Tensor(np.zeros(shape, dtype=dtype), device=device).realize() for name, (shape, dtype, device) in part['output_specs'].items()}
                    for part in self.parts]
    self.warp = load_model(f'signs_warp_{width}x{height}')['run']
    self.size = get_nv12_info(width, height)[3]
    self.matrix = np.zeros((3, 3), np.float32)
    self.matrix_host = Tensor(self.matrix, device='NPY')
    self.blobs: dict = {}
    self.have: dict = {}  # what the pieces so far made of the picture
    self.next = PARTS

  @property
  def busy(self) -> bool:
    return self.next < PARTS

  def drop(self) -> None:
    """The rest of this look isn't wanted anymore"""
    self.next = PARTS

  def start(self, data, matrix: np.ndarray) -> None:
    """A new picture. After this the camera can have its buffer back."""
    address = np.frombuffer(data, dtype=np.uint8).ctypes.data
    if address not in self.blobs:  # the camera has a few buffers and uses them in turn
      self.blobs[address] = self.Tensor.from_blob(address, (self.size,), dtype='uint8', device=self.device)
    self.matrix[:] = matrix
    self.have = {'planes': self.warp(input_frame=self.blobs[address], M_inv=self.matrix_host).reshape(self.shape).cast('float32').contiguous().realize()}
    self.next = 0

  def step(self) -> np.ndarray | None:
    """The next piece, waits until it is done. The network's output after the last one"""
    part, outputs = self.parts[self.next], self.outputs[self.next]
    part['run'](output_buffers=outputs, **{name: self.have[name] for name in part['input_specs']})
    self.have |= outputs
    self.next += 1
    if not self.busy:
      return outputs['signs'].numpy().astype(np.float32)[0]
    self.wait()
    return None

  def wait(self) -> None:
    from tinygrad.device import Device
    Device[self.device].synchronize()

  def __call__(self, data, matrix: np.ndarray) -> np.ndarray:
    self.start(data, matrix)
    while (output := self.step()) is None:
      pass
    return output


class OnProcessor:
  """The same network on CORES, in a thread of its own. As with the other one, start gives it a picture and step asks for what it found"""
  def __init__(self, width: int, height: int):
    self.size = width, height
    self.go, self.done = threading.Event(), threading.Event()
    self.data, self.matrix = None, np.eye(3, dtype=np.float32)
    self.output: np.ndarray | None = None
    self.error: BaseException | None = None
    self.took: list[float] = []  # s for the picture, and for the network
    self.busy = False
    threading.Thread(target=self.work, daemon=True).start()
    if not self.done.wait(20.0):
      raise TimeoutError("the network didn't load")
    self.check()

  def check(self) -> None:
    if self.error is not None:
      raise RuntimeError("the network on the processor failed") from self.error

  def work(self) -> None:
    try:
      if COMMA_HARDWARE:  # this thread alone, and the one that Look starts. signsd itself stays on the small cores
        # and only when nothing else wants the core. camerad has ordinary priority and lives on core 6: as its equal, this kept 1 % of the driving
        # model's pictures waiting for 23 ms instead of 3
        os.sched_setscheduler(0, os.SCHED_IDLE, os.sched_param(0))
        # each on a core of its own: the 3X's kernel starts with isolcpus=6,7 and never moves a thread between these two. Free to use both,
        # the two sat on core 6 together, and a look took 200 ms instead of 118
        os.sched_setaffinity(0, CORES[:1])
      from openpilot.system.camerad.cameras.nv12_info import get_nv12_info
      stride, y_height, _, _ = get_nv12_info(*self.size)
      look = signs_cpu.Look(cores=CORES[1:])
      look.run()  # the first one is slow
      self.done.set()
      while True:
        self.go.wait()
        self.go.clear()
        began = time.monotonic()
        look.camera(self.matrix, *self.size, stride, stride * y_height)
        look.picture(self.data)
        read_at = time.monotonic()
        self.output = look.run()
        self.took = [read_at - began, time.monotonic() - read_at]
        self.done.set()
    except BaseException as e:
      self.error = e
      self.done.set()

  def start(self, data, matrix: np.ndarray) -> None:
    """A new picture, not while busy. The camera has 18 buffers, so it comes back to this one long after it was read"""
    self.data, self.matrix = data, matrix
    self.done.clear()
    self.busy = True
    self.go.set()

  def step(self, wait: float = 0.0) -> np.ndarray | None:
    """The network's output, once, or None while it is at work"""
    if not self.done.wait(wait):
      return None
    self.busy = False
    self.check()
    return self.output

  def __call__(self, data, matrix: np.ndarray) -> np.ndarray:
    self.start(data, matrix)
    while (output := self.step(1.0)) is None:
      pass
    return output


def age(sm) -> float:
  """s from the end of the picture to the driving model's answer"""
  end = sm['modelV2'].timestampEof
  return (sm.logMonoTime['modelV2'] - end) * 1e-9 if end > 0 else 0.0


class RoadSigns:
  """Everything but the camera and the network: messages in, message out."""
  def __init__(self, eye: Eye | None = None):
    self.stops = Stops(eye)
    self.line = StopLine()
    self.road: tuple[float, float, float] | None = None  # of the last picture, by the odometer: a band that may be a line, the road shown from, to
    self.odometer = 0.0
    self.last: float | None = None
    self.speed = 0.0
    self.map_at = -math.inf
    self.motorway = False
    self.pose = Pose()
    self.history: list[tuple[float, float, Pose, Path]] = []  # time, odometer, pose and the model's path, for a picture that is some ms old

  def drive(self, sm, now: float) -> None:
    CS = sm['carState']
    self.speed = max(CS.vEgo, 0.0) if math.isfinite(CS.vEgo) else 0.0
    if self.last is not None:
      dt = min(max(now - self.last, 0.0), 0.5)
      self.odometer += self.speed * dt
      self.pose = self.pose.moved(self.speed * dt, turning(sm['modelV2']) * dt)
    self.last = now
    self.history = [*self.history[-60:], (now, self.odometer, self.pose, self.path(sm))]
    if sm.updated['extrinsicsCalibration']:
      self.stops.eye.aim(list(sm['extrinsicsCalibration'].rpyCalib))
    if sm.updated['whiskersMapInfo'] and sm.valid['whiskersMapInfo']:
      self.map_at = now
      self.motorway = sm['whiskersMapInfo'].motorway
      self.stops.map([map_stop(s) for s in sm['whiskersMapInfo'].stops], self.odometer)
    elif now - self.map_at > MAP_STALE:
      self.stops.forget_map()
      self.motorway = False

  def at(self, when: float) -> float:
    """The odometer at that time"""
    if not self.history:
      return self.odometer
    times, places, *_ = zip(*self.history, strict=True)
    return float(np.interp(when, times, places))

  def pose_at(self, when: float) -> Pose:
    """The nearest one, taken on or back by what is missing"""
    if not self.history:
      return self.pose
    i = min(range(len(self.history)), key=lambda n: abs(self.history[n][0] - when))
    time_, place, pose, _ = self.history[i]
    j = i + 1 if i + 1 < len(self.history) else i - 1
    rate = (self.history[j][2].heading - pose.heading) / (self.history[j][0] - time_) if j >= 0 and self.history[j][0] != time_ else 0.0
    return pose.moved(self.at(when) - place, rate * min(max(when - time_, -0.1), 0.1))

  def path_at(self, when: float) -> Path:
    """What the driving model made of a picture of that time comes a moment later"""
    return next((path for time_, _, _, path in self.history if time_ >= when), self.history[-1][3] if self.history else Path())

  def look(self, sm, seen: list[Seen], when: float) -> None:
    lead = sm['radarState'].leadOne
    self.stops.look(seen, self.at(when), when, self.speed, lead.dRel if lead.present else math.inf, self.pose_at(when), self.path_at(when))

  def wants_line(self, sm) -> bool:
    """Is a stop close, and the road up to it free?"""
    lead = sm['radarState'].leadOne
    return any(s.action == "stop" and 0.0 < s.place - self.odometer < LINE_NEAR for s in self.stops.stops) and \
           not (lead.present and lead.dRel < FARTHEST)

  def look_for_line(self, sm, rows: np.ndarray, first_row: int, matrix: np.ndarray, when: float) -> None:
    """rows: the brightness of the camera's picture from first_row on"""
    path = self.path(sm)
    road = from_above(rows, first_row, self.stops.eye.on_camera(matrix), lambda x: np.array([path.side(float(d)) for d in x]))
    at = self.at(when)
    band, (near, far) = find(road, sure=False), shown(road)
    self.line.look(band, at, sure=band is not None and find(road) is not None)
    self.stops.paint = self.line.place
    self.road = at + band if band is not None else -math.inf, at + near, at + far if far > 0.0 else -math.inf

  @staticmethod
  def path(sm) -> Path:
    position = sm['modelV2'].position
    return Path(np.array(position.x), np.array(position.y)) if len(position.x) > 1 and len(position.x) == len(position.y) else Path()

  def decide(self, sm, now: float) -> list[Stop]:
    stops = self.stops.update(self.odometer, now)
    if self.motorway and self.speed > MOTORWAY:
      for stop in stops:
        if stop.action != "nothing" and not stop.on_map:
          stop.action, stop.why = "nothing", "not on a motorway"
    return stops

  @property
  def has_map(self) -> bool:
    return self.map_at > -math.inf and self.last is not None and self.last - self.map_at <= MAP_STALE


def turning(model) -> float:
  """rad/s to the right, as the driving model sees it"""
  rate = model.orientationRate.z
  return float(rate[0]) if len(rate) and math.isfinite(rate[0]) and abs(rate[0]) < 2.0 else 0.0


def map_stop(stop) -> MapStop:
  # whiskerspilot-maps adds how the map knows it. An "expected" one is only a guess, and at a "learned" one the car has stopped before, whatever for.
  # Neither says that there is a sign to see, so not seeing one says nothing. With a sign in sight, both agree. approach.py and learned_road.py stop
  # for the learned ones by themselves
  guess = str(getattr(stop, "basis", "mapped")) in ("expected", "learned")
  return MapStop(stop.distance, str(stop.kind), stop.facesUs and not guess)


def message(signs: RoadSigns, stops: list[Stop], seen: list[Seen], frame: int, looking: bool, took: list[float], why: str):
  msg = messaging.new_message('whiskersRoadSigns', valid=looking or signs.has_map)
  out = msg.whiskersRoadSigns
  out.frameId, out.looking, out.why = frame, looking, why
  out.executionTime, out.slowestPart = sum(took), max(took, default=0.0)
  out.stops = [{'id': s.id % 2**32, 'kind': s.kind, 'distance': float(s.place - signs.odometer), 'action': s.action, 'lamp': s.lamp,
                'camera': s.camera, 'strong': s.strong, 'onMap': s.on_map, 'sure': s.sure, 'clearLooks': min(s.clear_looks, 65535),
                'side': float(s.side), 'height': float(s.real), 'why': s.why} for s in stops[:12]]
  if signs.stops.paint is not None:
    out.line = max(float(signs.stops.paint - signs.odometer), 0.0)
  if signs.road is not None:  # each picture once
    band, near, far = (place - signs.odometer for place in signs.road)
    out.band = float(band) if band > 0.0 else 0.0
    out.roadFrom, out.roadTo = (float(near), float(far)) if far > 0.0 else (0.0, 0.0)
    signs.road = None
  out.seen = [{'kind': s.kind, 'score': float(s.score), 'lamp': LAMP_OF[int(np.argmax(s.lamps))], 'left': s.box[0], 'top': s.box[1],
               'right': s.box[2], 'bottom': s.box[3]} for s in seen[:16]]
  return msg


LAMP_OF = ("red", "yellow", "green", "other")


def main():
  from openpilot.cereal.visionipc import VisionStreamType
  from msgq.visionipc import VisionIpcClient
  config_realtime_process([0, 1, 2, 3], 5)
  sm = messaging.SubMaster(SERVICES, poll='modelV2')
  pm = messaging.PubMaster(['whiskersRoadSigns'])
  camera = features.on(Params(), "WhiskersSignCamera")
  on_processor = signs_cpu.available()
  signs, pace, room, network, matrix, client = RoadSigns(), Pace(on_processor), Room(), None, np.eye(3, dtype=np.float32), None
  why = "" if camera else SWITCHED_OFF
  seen: list[Seen] = []
  frame, when, looked_at, sent_at = 0, 0.0, 0.0, 0.0
  took: list[float] = []  # s for each piece of the last look
  taking: list[float] = []  # and of the one at hand
  stops: list[Stop] = []
  waiting = time.monotonic()  # for the first look or the next one, since then
  picture = np.zeros((0, 0), np.uint8)  # its brightness: the camera's own buffer is in use again when the network is done

  while True:
    sm.update(100)
    now = time.monotonic()
    if sm.updated['modelV2']:
      signs.drive(sm, now)
    if not sm.updated['modelV2']:
      continue

    if pace.again(now):
      cloudlog.warning("signsd: looking again")
      why, looked_at, waiting = "", 0.0, now
    fits = on_processor or room.update(sm['modelV2'].modelExecutionTime)
    if room.full and not why:
      why, seen = NO_ROOM, []
      if network is not None:
        network.drop()
      cloudlog.warning("signsd: not looking while the driving model needs all the time")
    elif why == NO_ROOM and not room.full:
      why, looked_at, waiting = "", 0.0, now
      cloudlog.warning("signsd: looking again, the driving model is faster")
    if not why and fits:
      try:
        if client is None:
          client = VisionIpcClient("camerad", VisionStreamType.VISION_STREAM_NARROW_ROAD, True)
        there = client.is_connected() or client.connect(False)
        if there and network is None:
          assert client.width and client.height
          focal = 2648.0 if client.width == 1928 else 1522.0 * 3 / 4
          signs.stops.eye, matrix = Eye.of_camera(client.width, client.height, focal)
          network = (OnProcessor if on_processor else Network)(client.width, client.height)
          waiting = time.monotonic()
          cloudlog.warning(f"signsd: looking for signs and lights, on the {'processor' if on_processor else 'graphics unit'}")
        # on the graphics unit one piece after each of the driving model's pictures, so that it never waits for more than that
        buf, output, start = None, None, time.monotonic()
        if network is not None and network.busy:
          output = network.step()
          taking.append(time.monotonic() - start)
        elif network is not None and there and sm['modelV2'].frameId % EVERY == 0 and (buf := client.recv(20)) is not None:
          start = time.monotonic()
          network.start(buf.data, matrix)
          output = network.step()
          taking = [time.monotonic() - start]
          frame, when = client.frame_id, min(client.timestamp_sof * 1e-9, now)
          whole = np.frombuffer(buf.data, np.uint8, buf.stride * buf.height).reshape(buf.height, buf.stride)[:, :buf.width]
          picture = whole[:math.ceil(matrix[1, 1] * PICTURE_H + matrix[1, 2])].copy()
          if signs.wants_line(sm):
            first = buf.height // 2
            signs.look_for_line(sm, whole[first:], first, matrix, when)
        if output is not None:
          seen, took = look_for_bars(read(output), picture, matrix), network.took if on_processor else taking
          if now - when < TOO_OLD:
            signs.look(sm, seen, when)
          if looked_at > 0.0:  # the first one is slow, everything is loaded then
            stopping = any(s.camera and s.action == "stop" and s.place > signs.odometer for s in stops)
            pace.update(now, now - looked_at, sum(took), sm['modelV2'].modelExecutionTime, sm['modelV2'].frameDropPerc, stopping,
                        age(sm) if on_processor else 0.0)
          looked_at = waiting = now
          if pace.stopped:
            why, seen = pace.stopped, []
            cloudlog.error(f"signsd: no longer looking, {why}, pieces of {[round(t * 1e3) for t in took]} ms")
      except Exception:
        cloudlog.exception("signsd: the camera part failed, and is off for this drive")
        why, seen = "it failed", []

    if now - sent_at > 0.24 or looked_at == now:
      sent_at = now
      stops = signs.decide(sm, now)
      blind = why or ("no picture from the camera" if now - waiting > NO_PICTURE else "")
      pm.send('whiskersRoadSigns', message(signs, stops, seen, frame, not blind and network is not None, took, blind))


if __name__ == "__main__":
  main()
