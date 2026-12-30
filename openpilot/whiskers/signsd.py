#!/usr/bin/env python3
"""Looks for stop signs and traffic lights in the road camera's picture and joins them with the map's (WhiskersPilot). Publishes whiskersRoadSigns.

What it finds and decides is in road_signs.py, the network is lab/signs/net.py, made into models/road_signs_1.onnx and so on, and built with the driving model.
This process only moves things around, four times a second: picture in, message out.

The graphics unit belongs to the driving model, which leaves some 19 of 50 ms free. So the network is in pieces, and one of them is run right after the
driving model is done with a picture: a look takes four pictures, and what it finds is known 0.15 s after the picture. Pace watches what that costs: if the
driving model loses pictures or gets slow, or a piece takes too long, it looks half as often, then not at all for the rest of the drive. Without the
network, whether it wasn't built or has paused, the map's stops are still sent.
"""
from __future__ import annotations

import math
import time

import numpy as np

from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.realtime import config_realtime_process
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import features
from openpilot.whiskers.road_signs import PARTS, PICTURE_H, Eye, MapStop, Path, Pose, Seen, Stop, Stops, look_for_bars, read
from openpilot.whiskers.sign_camera_off import SWITCHED_OFF
from openpilot.whiskers.stop_line import FARTHEST, StopLine, find, from_above

EVERY = 5                # pictures of the camera, 20 a second
# measured on the 3X on 2026-12-29 (model_timing.py): a piece takes 17 ms, the slowest 28, more than the 18 that are free. Still the driving model beside it
# took 32.5 instead of 32.1 ms, 34.2 at most: it hardly waits for a piece. So what counts is how long the driving model takes, not whether both fit in a row
# In the car, 2026-12-30: 55, 13, 20 and 19 ms, the first with the picture's preparation, beside the screen and the cameras. The driving model took 34.1 instead
# of 33.6 ms and lost no picture, and a look was done every 0.25 s. The limit was 40 ms then, and the camera part turned itself off after 15 s
PIECE_MOST = 0.080       # s for a piece of the network. Past two of the driving model's pictures, a look is no longer done when the next one begins
MODEL_MOST = 0.042       # s for the driving model, of the 0.050 between two pictures
DROPS = 4.0              # percent of the driving model's pictures lost, modelV2.frameDropPerc
TROUBLE = 3.0            # s of either before looking less often
HOLD_OFF = 60.0          # s after which it may look as often as before again, once
MAP_STALE = 3.0          # s
TOO_OLD = 0.5            # s, a picture whose pieces took that long says nothing about now
LINE_NEAR = 30.0         # m to a stop from where on a painted line is looked for
SERVICES = ['modelV2', 'carState', 'whiskersMapInfo', 'extrinsicsCalibration', 'radarState']


class Pace:
  """How often to look, so that the driving model never waits."""
  def __init__(self):
    self.every = EVERY
    self.trouble = 0.0
    self.since_trouble = 0.0
    self.times_slowed = 0
    self.stopped = ""

  def update(self, dt: float, slowest: float, model_seconds: float, drops: float) -> None:
    """Once for each look. dt: s since the last one, slowest: s for the network's slowest piece, model_seconds: s that the driving model takes"""
    if self.stopped:
      return
    dt = min(dt, 2.0)
    too_long = slowest > PIECE_MOST or model_seconds > MODEL_MOST
    if too_long or drops > DROPS:
      self.trouble += dt
      self.since_trouble = 0.0
    else:
      self.trouble = max(self.trouble - dt, 0.0)
      self.since_trouble += dt
    if self.trouble > TROUBLE:
      self.trouble = 0.0
      self.times_slowed += 1
      if self.every > EVERY or self.times_slowed > 2:
        self.stopped = "a look took too long" if too_long else "the driving model lost pictures"
      else:
        self.every = 2 * EVERY
    elif self.every > EVERY and self.since_trouble > HOLD_OFF:
      self.every, self.since_trouble = EVERY, 0.0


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


class RoadSigns:
  """Everything but the camera and the network: messages in, message out."""
  def __init__(self, eye: Eye | None = None):
    self.stops = Stops(eye)
    self.line = StopLine()
    self.odometer = 0.0
    self.last: float | None = None
    self.speed = 0.0
    self.map_at = -math.inf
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
      self.stops.map([map_stop(s) for s in sm['whiskersMapInfo'].stops], self.odometer)
    elif now - self.map_at > MAP_STALE:
      self.stops.forget_map()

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
    self.line.look(find(road), self.at(when))
    self.stops.paint = self.line.place

  @staticmethod
  def path(sm) -> Path:
    position = sm['modelV2'].position
    return Path(np.array(position.x), np.array(position.y)) if len(position.x) > 1 and len(position.x) == len(position.y) else Path()

  def decide(self, sm, now: float) -> list[Stop]:
    return self.stops.update(self.odometer, now)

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
  signs, pace, network, matrix, client = RoadSigns(), Pace(), None, np.eye(3, dtype=np.float32), None
  why = "" if camera else SWITCHED_OFF
  seen: list[Seen] = []
  frame, when, looked_at, sent_at = 0, 0.0, 0.0, 0.0
  took: list[float] = []  # s for each piece of the last look
  taking: list[float] = []  # and of the one at hand
  picture = np.zeros((0, 0), np.uint8)  # its brightness: the camera's own buffer is in use again when the network is done

  while True:
    sm.update(100)
    now = time.monotonic()
    if sm.updated['modelV2']:
      signs.drive(sm, now)
    if not sm.updated['modelV2']:
      continue

    if not why:
      try:
        if client is None:
          client = VisionIpcClient("camerad", VisionStreamType.VISION_STREAM_NARROW_ROAD, True)
        if not client.is_connected() and not client.connect(False):
          continue
        if network is None:
          assert client.width and client.height
          focal = 2648.0 if client.width == 1928 else 1522.0 * 3 / 4
          signs.stops.eye, matrix = Eye.of_camera(client.width, client.height, focal)
          network = Network(client.width, client.height)
          cloudlog.warning("signsd: looking for signs and lights")
        # one piece after each of the driving model's pictures, so that it never waits for more than that
        buf, output, start = None, None, time.monotonic()
        if network.busy:
          output = network.step()
          taking.append(time.monotonic() - start)
        elif sm['modelV2'].frameId % pace.every == 0 and (buf := client.recv(20)) is not None:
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
          seen, took = look_for_bars(read(output), picture, matrix), taking
          if now - when < TOO_OLD:
            signs.look(sm, seen, when)
          if looked_at > 0.0:  # the first one is slow, everything is loaded then
            pace.update(now - looked_at, max(took), sm['modelV2'].modelExecutionTime, sm['modelV2'].frameDropPerc)
          looked_at = now
          if pace.stopped:
            why = pace.stopped
            cloudlog.error(f"signsd: no longer looking, {why}, pieces of {[round(t * 1e3) for t in took]} ms")
      except Exception:
        cloudlog.exception("signsd: the camera part failed, and is off for this drive")
        why, seen = "it failed", []

    if now - sent_at > 0.24 or looked_at == now:
      sent_at = now
      pm.send('whiskersRoadSigns', message(signs, signs.decide(sm, now), seen, frame, not why and network is not None, took, why))


if __name__ == "__main__":
  main()
