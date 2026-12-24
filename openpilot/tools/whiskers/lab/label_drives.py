#!/usr/bin/env python3
"""Turn your own drives into training and evaluation segments: where the car actually went, per camera frame.

  python -m openpilot.tools.whiskers.lab.label_drives                 # every drive in $WHISKERS_LAB/drives
  python -m openpilot.tools.whiskers.lab.label_drives --check rlog.zst  # labels against the drive's own GPS

Uses what openpilot already logs (deviceMotion, wheel speed, GPS), so it works on a 3X; openpilot.distill's localizer
needs a comma four's raw GNSS. Labels are for paths a few seconds long: heading and shape come from the motion filter
and wheel speed, GPS only places the drive on the map.
"""
import argparse
import sys
from pathlib import Path

import numpy as np

from openpilot.common.transformations.coordinates import geodetic2ecef
from openpilot.common.transformations.orientation import quat_from_rot, rot_from_euler
from openpilot.tools.lib.logreader import LogReader
from openpilot.tools.whiskers.lab.segments import LAB

MIN_COURSE_SPEED = 4.0  # m/s above which GPS course is a heading


def ned_to_ecef(latitude: float, longitude: float) -> np.ndarray:
  la, lo = np.radians([latitude, longitude])
  return np.array([[-np.sin(la) * np.cos(lo), -np.sin(lo), -np.cos(la) * np.cos(lo)],
                   [-np.sin(la) * np.sin(lo), np.cos(lo), -np.cos(la) * np.sin(lo)],
                   [np.cos(la), 0.0, -np.sin(la)]])


def interpolate(t, xt, x):
  x = np.asarray(x, dtype=np.float64)
  return np.interp(t, xt, x) if x.ndim == 1 else np.stack([np.interp(t, xt, x[:, i]) for i in range(x.shape[1])], axis=1)


def xyz(m) -> list[float]:
  return [m.x, m.y, m.z]


def gps_delay(gps_t: np.ndarray, gps_speed: np.ndarray, car_t: np.ndarray, car_speed: np.ndarray) -> float:
  """Seconds a GPS fix is logged after it was true: the lag at which its speed best matches the wheels."""
  moving = gps_speed > MIN_COURSE_SPEED
  if moving.sum() < 20 or np.ptp(gps_speed[moving]) < 2:
    return 0.15  # nothing to line up; a typical receiver
  lags = np.arange(0.0, 0.41, 0.02)
  spread = []
  for lag in lags:
    wheels = np.interp(gps_t[moving] - lag, car_t, car_speed)
    spread.append(np.std(gps_speed[moving] - np.median(gps_speed[moving] / np.maximum(wheels, 0.1)) * wheels))
  return float(lags[int(np.argmin(spread))])


def motion_delay(gps_t: np.ndarray, course: np.ndarray, moving: np.ndarray, t: np.ndarray, yaw: np.ndarray, delay: float) -> float:
  """Seconds deviceMotion is logged after it was true. gps_t is already corrected by `delay`; the heading of the two
  agrees best at some lag between them, which gives the motion filter's own delay."""
  if moving.sum() < 20 or np.ptp(np.interp(gps_t[moving], t, yaw)) < np.radians(15):
    return delay
  lags = np.arange(0.0, 0.41, 0.02)
  course = np.unwrap(np.radians(course[moving]))
  return float(lags[int(np.argmin([np.std(course - np.interp(gps_t[moving] + lag, t, yaw)) for lag in lags]))])


def label(rlog: Path) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
  """(localizer tensors, frame_info tensors) in comma5k's layout, for the parts the lab uses."""
  motion, car, gps, frames, calibration, wide, device = [], [], [], [], None, np.zeros(3), None
  for m in LogReader(str(rlog), sort_by_time=True):
    kind = m.which()
    if kind == 'deviceMotion' and m.valid:
      d = m.deviceMotion
      motion.append((m.logMonoTime, *xyz(d.orientationNED), *xyz(d.velocityDevice), *xyz(d.angularVelocityDevice), *xyz(d.accelerationDevice)))
    elif kind == 'carState':
      car.append((m.logMonoTime, m.carState.vEgo))
    elif kind in ('gpsLocationExternal', 'gpsLocation') and getattr(m, kind).hasFix:
      g = getattr(m, kind)
      gps.append((m.logMonoTime, g.latitude, g.longitude, g.altitude, g.speed, g.bearingDeg))
    elif kind == 'narrowRoadEncodeIdx' and str(m.narrowRoadEncodeIdx.type) == 'fullHEVC':
      frames.append((m.narrowRoadEncodeIdx.segmentId, m.narrowRoadEncodeIdx.timestampEof))
    elif kind == 'extrinsicsCalibration' and str(m.extrinsicsCalibration.calStatus) == 'calibrated':
      calibration = np.array(m.extrinsicsCalibration.rpyCalib)
      if len(m.extrinsicsCalibration.wideFromDeviceEuler) == 3:
        wide = np.array(m.extrinsicsCalibration.wideFromDeviceEuler)
    elif kind == 'deviceState' and device is None:
      device = m.deviceState.deviceType.raw
  for name, value in (("calibration", calibration), ("motion", motion), ("wheel speed", car), ("GPS", gps), ("camera frames", frames)):
    if value is None or len(value) < 1:
      raise ValueError(f"no {name} in the log")
  motion, car, gps = (np.array(v, dtype=np.float64) for v in (motion, car, gps))
  frame_t = np.array([t for _, t in sorted(frames)], dtype=np.float64) * 1e-9
  t, car_t, gps_t = motion[:, 0] * 1e-9, car[:, 0] * 1e-9, gps[:, 0] * 1e-9
  delay = gps_delay(gps_t, gps[:, 4], car_t, car[:, 1])
  gps_t = gps_t - delay

  # heading: the motion filter's yaw is relative; one constant offset lines it up with GPS course
  ned_from_device = rot_from_euler(motion[:, 1:4])
  device_from_calib = rot_from_euler(calibration)
  forward = ned_from_device @ device_from_calib[:, 0]
  yaw = np.unwrap(np.arctan2(forward[:, 1], forward[:, 0]))
  moving = gps[:, 4] > MIN_COURSE_SPEED
  t = t - motion_delay(gps_t, gps[:, 5], moving, t, yaw, delay)
  offset, scale = 0.0, 1.0
  if moving.sum() >= 5:
    # wheel speed is a percent or two off with tire size and pressure; GPS Doppler speed isn't
    scale = float(np.clip(np.median(gps[moving, 4] / np.maximum(np.interp(gps_t[moving], car_t, car[:, 1]), 0.1)), 0.95, 1.05))
    error = np.radians(gps[moving, 5]) - np.interp(gps_t[moving], t, yaw)
    offset = float(np.arctan2(np.median(np.sin(error)), np.median(np.cos(error))))
  spin = rot_from_euler([0.0, 0.0, offset])
  ned_from_device = spin @ ned_from_device

  # velocity: direction from the motion filter, magnitude from the wheels
  velocity = motion[:, 4:7] @ device_from_calib
  velocity[:, 0] = scale * np.interp(t, car_t, car[:, 1])
  velocity[velocity[:, 0] < 0.1] = 0.0
  velocity_ned = np.einsum('kij,kj->ki', ned_from_device, velocity @ device_from_calib.T)
  steps = np.diff(t, prepend=t[0])[:, None]
  position = np.cumsum(velocity_ned * steps, axis=0)

  # place it on the earth: the offset that best fits all fixes
  origin_lat, origin_lon, origin_alt = gps[0, 1:4]
  ecef_from_ned = ned_to_ecef(origin_lat, origin_lon)
  origin = np.array(geodetic2ecef([origin_lat, origin_lon, origin_alt]))
  fixes = (np.array([geodetic2ecef(g) for g in gps[:, 1:4]]) - origin) @ ecef_from_ned
  position += np.median(fixes - interpolate(gps_t, t, position), axis=0)

  states = np.zeros((len(frame_t), 43))
  states[:, 0:3] = origin + interpolate(frame_t, t, position) @ ecef_from_ned.T
  rotations = ecef_from_ned @ ned_from_device
  quaternions = np.array([quat_from_rot(r) for r in rotations])
  for i in range(1, len(quaternions)):
    if quaternions[i] @ quaternions[i - 1] < 0:
      quaternions[i] *= -1
  q = interpolate(frame_t, t, quaternions)
  states[:, 3:7] = q / np.linalg.norm(q, axis=1, keepdims=True)
  states[:, 7:10] = interpolate(frame_t, t, velocity_ned) @ ecef_from_ned.T
  states[:, 10:13] = interpolate(frame_t, t, motion[:, 7:10])
  states[:, 19:22] = interpolate(frame_t, t, motion[:, 10:13])
  localizer = {"frame_t": frame_t, "frame_states": states, "rpy": calibration, "wide_from_device_euler": wide}
  return localizer, {"device_type": np.asarray(device, dtype=np.int64)}


def video_info(folder: Path) -> dict[str, np.ndarray]:
  import av
  info = {}
  for camera in ("fcamera", "ecamera"):
    path = folder / f"{camera}.hevc"
    if path.is_file():
      with av.open(str(path)) as c:
        s = c.streams.video[0]
        size = s.codec_context
        info[f"{camera}/width"], info[f"{camera}/height"] = np.array([size.width]), np.array([size.height])
        info[f"{camera}/index"] = np.zeros((1, 2), dtype=np.int64)
  return info


def check(rlog: Path) -> dict[float, tuple[float, float]]:
  """Compare with the drive's own GPS receiver: {seconds: (median, 95th percentile) meters} between the displacement the
  labels give and the one GPS measured. GPS only sets a constant heading offset and position in the labels, so their
  shape is independent of it; GPS noise is included in the numbers."""
  localizer, _ = label(rlog)
  t, position = localizer["frame_t"], localizer["frame_states"][:, :3]
  gps = [(m.logMonoTime * 1e-9, getattr(m, k).latitude, getattr(m, k).longitude, getattr(m, k).altitude, getattr(m, k).speed)
         for m in LogReader(str(rlog), sort_by_time=True) if (k := m.which()) in ("gpsLocationExternal", "gpsLocation") and getattr(m, k).hasFix]
  car = np.array([(m.logMonoTime * 1e-9, m.carState.vEgo) for m in LogReader(str(rlog), sort_by_time=True) if m.which() == "carState"])
  gps = np.array(gps)
  gps[:, 0] -= gps_delay(gps[:, 0], gps[:, 4], car[:, 0], car[:, 1])
  gps = gps[(gps[:, 0] >= t[0]) & (gps[:, 0] <= t[-1])]
  up = ned_to_ecef(*gps[0, 1:3])[:, :2].T  # horizontal axes
  fixes = np.array([geodetic2ecef(g) for g in gps[:, 1:4]]) @ up.T
  labels = interpolate(gps[:, 0], t, position) @ up.T
  out = {}
  for seconds in (1., 2., 5., 10.):
    k = np.searchsorted(gps[:, 0], gps[:, 0] + seconds)
    good = (k < len(gps)) & (gps[:, 4] > 1)
    a = np.flatnonzero(good)
    error = np.linalg.norm((labels[k[a]] - labels[a]) - (fixes[k[a]] - fixes[a]), axis=1)
    out[seconds] = (float(np.median(error)), float(np.percentile(error, 95)))
  return out


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("--check", type=Path, metavar="RLOG", help="compare one log's labels with its GPS")
  p.add_argument("--redo", action="store_true")
  args = p.parse_args()
  if args.check:
    for seconds, (median, p95) in check(args.check).items():
      print(f"{seconds:4.0f} s: median {median:.2f} m, 95% within {p95:.2f} m")
    return 0
  from safetensors.numpy import save_file
  done = failed = 0
  for rlog in sorted((LAB / "drives").glob("*/rlog.zst")):
    if (rlog.parent / "localizer.safetensors").is_file() and not args.redo:
      continue
    try:
      localizer, info = label(rlog)
      save_file({k: np.ascontiguousarray(v) for k, v in (info | video_info(rlog.parent)).items()}, rlog.parent / "frame_info.safetensors")
      save_file({k: np.ascontiguousarray(v) for k, v in localizer.items()}, rlog.parent / "localizer.safetensors")
      done += 1
    except ValueError as e:
      failed += 1
      print(f"{rlog.parent.name}: {e}")
  print(f"{done} labelled, {failed} skipped")
  return 0


if __name__ == "__main__":
  sys.exit(main())
