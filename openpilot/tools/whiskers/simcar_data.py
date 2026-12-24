#!/usr/bin/env python3
"""Fetch public Sonata drives and keep only the numbers simcar_fit.py needs. Meant for GitHub Actions (.github/workflows/simcar-fit.yml):
it downloads gigabytes, so don't run it on the desk PC.

Both datasets are MIT licensed (huggingface.co/datasets/commaai/commaCarSegments and commaai/commaSteeringControl, checked 2026-12-24).

  simcar_data.py segments OUT SHARD SHARDS   CAN signals of HYUNDAI_SONATA from commaCarSegments, at 50 Hz
  simcar_data.py steering OUT SHARD SHARDS   HYUNDAI_SONATA_2020 from commaSteeringControl, at 10 Hz

What comes out has no positions, no times of day and no names: cars are numbers.
"""
import io
import json
import os
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

import numpy as np

HF = "https://huggingface.co/datasets/commaai"
PLATFORM = "HYUNDAI_SONATA"
DT = 0.02
STALE = 0.5  # s without a message before a signal counts as absent
RADAR_TRACKS = range(0x500, 0x520)

# name: (address, start bit, length, factor, offset, signed), from opendbc's hyundai_can.dbc. All little endian.
SIGNALS = {
  "wheel_fl": (0x386, 0, 14, 0.03125, 0, False), "wheel_fr": (0x386, 16, 14, 0.03125, 0, False),
  "wheel_rl": (0x386, 32, 14, 0.03125, 0, False), "wheel_rr": (0x386, 48, 14, 0.03125, 0, False),
  "acc_mode": (0x421, 13, 2, 1, 0, False), "stop_req": (0x421, 15, 1, 1, 0, False),
  "areq_raw": (0x421, 24, 11, 0.01, -10.23, False), "areq": (0x421, 37, 11, 0.01, -10.23, False),
  "obj_valid": (0x420, 16, 1, 1, 0, False), "obj_dist": (0x420, 33, 11, 0.1, 0, False), "obj_rel": (0x420, 44, 12, 0.1, -170, False),
  "driver_braking": (0x394, 55, 1, 1, 0, False), "brake_light": (0x394, 11, 1, 1, 0, False), "gas": (0x260, 62, 2, 1, 0, False),
  "lkas_torque": (0x340, 16, 11, 1, -1024, False), "lkas_active": (0x340, 27, 1, 1, 0, False),
  "driver_torque": (0x251, 0, 11, 1, -1024, False), "toi_unavail": (0x251, 12, 1, 1, 0, False), "toi_active": (0x251, 13, 1, 1, 0, False),
  "toi_fault": (0x251, 14, 1, 1, 0, False), "fail_stat": (0x251, 15, 1, 1, 0, False),
  "angle": (0x2B0, 0, 16, 0.1, 0, True),
  "lat_accel": (0x220, 0, 11, 0.01, -10.23, False), "long_accel": (0x220, 13, 11, 0.01, -10.23, False),
  "yaw_rate": (0x220, 40, 13, 0.01, -40.95, False),
}
# Who sent it: the car's side of panda, the camera's, or openpilot. panda echoes what goes out with 128 added to the bus, and that
# includes what it only passes on: 130 is the car's own messages passed to the camera, so only 128 (sent to the car) is openpilot's.
SOURCES = {0x421: ("car", "cam", "op"), 0x420: ("car", "cam"), 0x340: ("cam", "op")}
BUSES = {"car": (0,), "cam": (2,), "op": (128,)}


def columns() -> list[tuple[str, str]]:
  return [(name, src) for name, spec in SIGNALS.items() for src in SOURCES.get(spec[0], ("car",))]


def names() -> list[str]:
  return [name if len(SOURCES.get(SIGNALS[name][0], ("car",))) == 1 else f"{name}_{src}" for name, src in columns()]


def fetch(url: str, tries: int = 5) -> bytes:
  for i in range(tries):
    try:
      with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "simcar-fit"}), timeout=120) as r:
        return r.read()
    except Exception:
      if i == tries - 1:
        raise
      time.sleep(5 * (i + 1))
  raise AssertionError


def bits(raw: np.ndarray, spec: tuple) -> np.ndarray:
  _, start, size, factor, offset, signed = spec
  v = ((raw >> np.uint64(start)) & np.uint64((1 << size) - 1)).astype(np.int64)
  if signed:
    v = np.where(v >= 1 << (size - 1), v - (1 << size), v)
  return v * factor + offset


def motorola(data: bytes, start: int, size: int, signed: bool) -> int:
  """A big-endian signal of a DBC: start is the most significant bit, numbered from the top of each byte down"""
  first = start // 8 * 8 + 7 - start % 8
  v = (int.from_bytes(data, "big") >> (len(data) * 8 - first - size)) & ((1 << size) - 1)
  return v - (1 << size) if signed and v >= 1 << (size - 1) else v


def radar_lead(tracks: list[tuple[float, int, bytes]]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
  """The nearest object within 1.5 m of straight ahead, once every 0.1 s: times, distance, relative speed"""
  best: dict[int, tuple[float, float]] = {}
  for t, _, dat in tracks:
    k = int(t * 10)
    best.setdefault(k, (np.nan, np.nan))
    if motorola(dat, 15, 3, False) not in (3, 4):
      continue
    dist, azimuth = motorola(dat, 18, 11, False) * 0.1, np.radians(motorola(dat, 12, 10, True) * 0.2)
    if abs(dist * np.sin(azimuth)) < 1.5 and not dist >= best[k][0]:
      best[k] = (dist, motorola(dat, 53, 14, True) * 0.01)
  keys = sorted(best)
  return np.array(keys) / 10, np.array([best[k][0] for k in keys]), np.array([best[k][1] for k in keys])


def hold(t: np.ndarray, at: np.ndarray, value: np.ndarray) -> np.ndarray:
  """The last value before each time, or nan when there is none or it is old"""
  if not len(at):
    return np.full(len(t), np.nan)
  i = np.searchsorted(at, t, side="right") - 1
  out = value[np.maximum(i, 0)].astype(float)
  out[(i < 0) | (t - at[np.maximum(i, 0)] > STALE)] = np.nan
  return out


def decode(frames: dict, t0: float, t1: float) -> np.ndarray:
  """frames: {(address, source): [(t, bytes)]}. One row every DT, one column for each of names()"""
  t = np.arange(t0, t1, DT)
  out = []
  for name, src in columns():
    spec = SIGNALS[name]
    got = frames.get((spec[0], src), [])
    at = np.array([g[0] for g in got])
    raw = np.array([int.from_bytes(g[1][:8], "little") for g in got], dtype=np.uint64)
    out.append(hold(t, at, bits(raw, spec)) if got else np.full(len(t), np.nan))
  lead_t, dist, rel = radar_lead(frames.get("tracks", []))
  out += [hold(t, lead_t, dist), hold(t, lead_t, rel)]
  return np.stack(out, axis=1).astype(np.float32)


def read_segment(log, raw: bytes) -> np.ndarray | None:
  import zstandard
  data = zstandard.ZstdDecompressor().decompressobj().decompress(raw)
  wanted = {spec[0]: SOURCES.get(spec[0], ("car",)) for spec in SIGNALS.values()}
  frames: dict = {}
  times = []
  for event in log.Event.read_multiple_bytes(data, traversal_limit_in_words=2 ** 62):
    if event.which() != "can":
      continue
    t = event.logMonoTime * 1e-9
    times.append(t)
    for c in event.can:
      address, bus = c.address, c.src
      if address in wanted:
        for src in wanted[address]:
          if bus in BUSES[src]:
            frames.setdefault((address, src), []).append((t, bytes(c.dat)))
      elif bus == 1 and address in RADAR_TRACKS:
        frames.setdefault("tracks", []).append((t, address, bytes(c.dat)))
  if len(times) < 100:
    return None
  return decode(frames, min(times), max(times))


def segments(out: Path, shard: int, shards: int) -> None:
  import capnp
  root = Path(__file__).resolve().parents[2]
  log = capnp.load(str(root / "cereal" / "log.capnp"), imports=[str(root.parent / "opendbc_repo" / "opendbc" / "car")])
  database = json.loads(fetch(f"{HF}/commaCarSegments/resolve/main/database.json"))
  # device/drive/minute
  paths = sorted("/".join(p.replace("|", "/").split("/")[:3]) for p in database[PLATFORM])
  cars = sorted({p.split("/")[0] for p in paths})
  drives = sorted({p.rsplit("/", 1)[0] for p in paths})
  print(f"{len(paths)} segments of {len(cars)} cars, this is shard {shard} of {shards}")
  got: dict[str, np.ndarray] = {}
  failed = 0
  from concurrent.futures import ThreadPoolExecutor

  def url(path: str) -> str:
    return f"{HF}/commaCarSegments/resolve/main/segments/{urllib.parse.quote(path)}/rlog.zst"

  def one(i: int):
    try:
      return i, read_segment(log, fetch(url(paths[i])))
    except Exception as e:
      print(f"segment {i}: {type(e).__name__}")
      return i, None

  with ThreadPoolExecutor(8) as pool:
    for i, a in pool.map(one, range(shard, len(paths), shards)):
      if a is None:
        failed += 1
        continue
      drive, minute = paths[i].rsplit("/", 1)
      got[f"{cars.index(drive.split('/')[0])}_{drives.index(drive)}_{int(minute)}"] = a  # car, drive and minute, all numbers
  print(f"kept {len(got)}, failed {failed}")
  assert got and failed <= len(got) // 10, "too many segments could not be read"
  np.savez_compressed(out / f"segments_{shard}.npz", names=np.array(names() + ["radar_dist", "radar_rel"]), **got)


STEER_COLUMNS = ["vEgo", "steerFiltered", "latAccelSteeringAngle", "latAccelLocalizer", "roll", "aEgo", "latActive", "steeringPressed"]


def steering(out: Path, shard: int, shards: int) -> None:
  import pandas as pd
  archive = out / "sonata.zip"
  url = f"{HF}/commaSteeringControl/resolve/main/data/HYUNDAI_SONATA_2020.zip"
  urllib.request.urlretrieve(url, archive)
  rows, ids, firmware = [], [], []
  fw_names: list[str] = []
  with zipfile.ZipFile(archive) as z:
    files = sorted(n for n in z.namelist() if n.endswith(".csv"))
    print(f"{len(files)} one-minute files, this is shard {shard} of {shards}")
    for i in range(shard, len(files), shards):
      d = pd.read_csv(io.BytesIO(z.read(files[i])))
      # The files are already 10 Hz (checked here, not assumed). Engaged, and the driver's hands off the wheel for a second
      step = max(int(round(0.1 / float(np.median(np.diff(d["t"]))))), 1)
      second = 10 * step
      pressed = d["steeringPressed"].astype(float).rolling(second, min_periods=1).max()
      d["latActive"] = d["latActive"].astype(float).rolling(second // 2, min_periods=1).min()
      d["steeringPressed"] = pressed
      a = d[STEER_COLUMNS].to_numpy(dtype=np.float32)[::step]
      rows.append(a)
      ids.append(np.full(len(a), i, dtype=np.int32))
      fw = str(d["epsFwVersion"].iloc[0]) if "epsFwVersion" in d else ""
      if fw not in fw_names:
        fw_names.append(fw)
      firmware.append(np.full(len(a), fw_names.index(fw), dtype=np.int16))
  os.remove(archive)
  np.savez_compressed(out / f"steering_{shard}.npz", data=np.concatenate(rows), ids=np.concatenate(ids), firmware=np.concatenate(firmware),
                      files=len(files), firmware_names=len(fw_names))


if __name__ == "__main__":
  what, out_dir, shard, shards = sys.argv[1], Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
  out_dir.mkdir(parents=True, exist_ok=True)
  {"segments": segments, "steering": steering}[what](out_dir, shard, shards)
