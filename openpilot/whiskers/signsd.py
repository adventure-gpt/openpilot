#!/usr/bin/env python3
"""Looks for stop signs and traffic lights in the road camera's picture and joins them with the map's (WhiskersPilot). Publishes whiskersRoadSigns.

What it finds and decides is in road_signs.py, the network is lab/signs/net.py, made into models/road_signs.onnx and built with the driving model.
This process only moves things around, four times a second: picture in, message out.

The graphics unit belongs to the driving model. So a picture is only looked at right after the driving model is done with it, and Pace watches what
that costs: if the driving model loses pictures or this takes too long, it looks half as often, then not at all for the rest of the drive. Without the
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
from openpilot.whiskers.road_signs import Eye, MapStop, Path, Pose, Seen, Stop, Stops, read
from openpilot.whiskers.stop_line import FARTHEST, StopLine, find, from_above

EVERY = 5                # pictures of the camera, 20 a second
SLOW_LOOK = 0.080        # s, a look longer than this is too long
DROPS = 4.0              # percent of the driving model's pictures lost, modelV2.frameDropPerc
TROUBLE = 3.0            # s of either before looking less often
HOLD_OFF = 60.0          # s after which it may look as often as before again, once
MAP_STALE = 3.0          # s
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

  def update(self, dt: float, look_seconds: float, drops: float) -> None:
    """Once for each look. dt: s since the last one"""
    if self.stopped:
      return
    dt = min(dt, 2.0)
    if look_seconds > SLOW_LOOK or drops > DROPS:
      self.trouble += dt
      self.since_trouble = 0.0
    else:
      self.trouble = max(self.trouble - dt, 0.0)
      self.since_trouble += dt
    if self.trouble > TROUBLE:
      self.trouble = 0.0
      self.times_slowed += 1
      if self.every > EVERY or self.times_slowed > 2:
        self.stopped = "a look took too long" if look_seconds > SLOW_LOOK else "the driving model lost pictures"
      else:
        self.every = 2 * EVERY
    elif self.every > EVERY and self.since_trouble > HOLD_OFF:
      self.every, self.since_trouble = EVERY, 0.0


class Network:
  """The compiled network and the warp that makes its input, as modeld and dmonitoringmodeld use theirs."""
  def __init__(self, width: int, height: int):
    from openpilot.common.transformations.camera import DEVICE_CAMERAS  # noqa: F401  a cheap check that the sizes are known
    from openpilot.selfdrive.modeld.helpers import load_model
    from openpilot.system.camerad.cameras.nv12_info import get_nv12_info
    from tinygrad.tensor import Tensor
    self.Tensor = Tensor
    net = load_model('road_signs')
    self.run_net, specs = net['run'], net['input_specs']
    self.shape, _, self.device = specs['planes']
    self.outputs = {name: Tensor(np.zeros(shape, dtype=dtype), device=device).realize() for name, (shape, dtype, device) in net['output_specs'].items()}
    self.warp = load_model(f'signs_warp_{width}x{height}')['run']
    self.size = get_nv12_info(width, height)[3]
    self.matrix = np.zeros((3, 3), np.float32)
    self.matrix_host = Tensor(self.matrix, device='NPY')
    self.blobs: dict = {}

  def __call__(self, data, matrix: np.ndarray) -> np.ndarray:
    address = np.frombuffer(data, dtype=np.uint8).ctypes.data
    if address not in self.blobs:  # the camera has a few buffers and uses them in turn
      self.blobs[address] = self.Tensor.from_blob(address, (self.size,), dtype='uint8', device=self.device)
    self.matrix[:] = matrix
    planes = self.warp(input_frame=self.blobs[address], M_inv=self.matrix_host).reshape(self.shape).cast('float32').contiguous().realize()
    self.run_net(output_buffers=self.outputs, planes=planes)
    return self.outputs['signs'].numpy().astype(np.float32)[0]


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
    self.history: list[tuple[float, float, Pose]] = []  # time, odometer and pose, to place a picture that is some ms old

  def drive(self, sm, now: float) -> None:
    CS = sm['carState']
    self.speed = max(CS.vEgo, 0.0) if math.isfinite(CS.vEgo) else 0.0
    if self.last is not None:
      dt = min(max(now - self.last, 0.0), 0.5)
      self.odometer += self.speed * dt
      self.pose = self.pose.moved(self.speed * dt, turning(sm['modelV2']) * dt)
    self.last = now
    self.history = [*self.history[-60:], (now, self.odometer, self.pose)]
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
    times, places, _ = zip(*self.history, strict=True)
    return float(np.interp(when, times, places))

  def pose_at(self, when: float) -> Pose:
    """The nearest one, taken on or back by what is missing"""
    if not self.history:
      return self.pose
    i = min(range(len(self.history)), key=lambda n: abs(self.history[n][0] - when))
    time_, place, pose = self.history[i]
    j = i + 1 if i + 1 < len(self.history) else i - 1
    rate = (self.history[j][2].heading - pose.heading) / (self.history[j][0] - time_) if j >= 0 and self.history[j][0] != time_ else 0.0
    return pose.moved(self.at(when) - place, rate * min(max(when - time_, -0.1), 0.1))

  def look(self, sm, seen: list[Seen], when: float) -> None:
    lead = sm['radarState'].leadOne
    self.stops.look(seen, self.at(when), when, self.speed, lead.dRel if lead.present else math.inf, self.pose_at(when), self.path(sm))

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
  # whiskerspilot-maps adds how the map knows it: an "expected" one is only a guess
  expected = str(getattr(stop, "basis", "mapped")) == "expected"
  return MapStop(stop.distance, str(stop.kind), stop.facesUs and not expected)


def message(signs: RoadSigns, stops: list[Stop], seen: list[Seen], frame: int, looking: bool, seconds: float, why: str):
  msg = messaging.new_message('whiskersRoadSigns', valid=looking or signs.has_map)
  out = msg.whiskersRoadSigns
  out.frameId, out.looking, out.executionTime, out.why = frame, looking, seconds, why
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
  why = "" if camera else "Look for Signs and Lights is off"
  seen: list[Seen] = []
  frame, seconds, looked_at, sent_at = 0, 0.0, 0.0, 0.0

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
        if sm['modelV2'].frameId % pace.every == 0:
          buf = client.recv(20)
          if buf is not None:
            start = time.monotonic()
            seen = read(network(buf.data, matrix))
            seconds = time.monotonic() - start
            frame = client.frame_id
            when = min(client.timestamp_sof * 1e-9, now)
            signs.look(sm, seen, when)
            if signs.wants_line(sm):
              first = buf.height // 2
              rows = np.frombuffer(buf.data, np.uint8, buf.stride * buf.height).reshape(buf.height, buf.stride)[first:, :buf.width]
              signs.look_for_line(sm, rows, first, matrix, when)
            pace.update(now - looked_at, seconds, sm['modelV2'].frameDropPerc)
            looked_at = now
            why = pace.stopped
            if why:
              cloudlog.error(f"signsd: no longer looking, {why}")
      except Exception:
        cloudlog.exception("signsd: the camera part failed, and is off for this drive")
        why, seen = "it failed", []

    if now - sent_at > 0.24 or looked_at == now:
      sent_at = now
      pm.send('whiskersRoadSigns', message(signs, signs.decide(sm, now), seen, frame, not why and network is not None, seconds, why))


if __name__ == "__main__":
  main()
