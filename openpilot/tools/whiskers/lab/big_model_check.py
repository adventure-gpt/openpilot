#!/usr/bin/env python3
"""Where does comma's big driving model see a stop or a slow car that the 3X's model doesn't, and the other way round?

  python -m openpilot.tools.whiskers.lab.big_model_check $WHISKERS_LAB/drives

The big model is the one for comma's larger computer. The newest one comma published as ONNX (766 MB, from 2026-09-14; the newer ones only come
compiled for comma's own external GPU) runs on a desktop card. Both models see the same recorded video. Moments where they disagree are sorted by
how hard the braking would be that one of them asks for and the other doesn't, and written to big_model.json next to each drive, which the
drive report shows. The big model is wrong too: these are moments to watch, not verdicts. Results stay on this computer.
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from openpilot.common.constants import CV
from openpilot.selfdrive.modeld.constants import ModelConstants, Plan
from openpilot.selfdrive.modeld.helpers import MODELS_DIR
from openpilot.tools.whiskers.lab import library
from openpilot.tools.whiskers.lab.modelrun import Replay, Step, load_model

# the commit of commaai/openpilot that last had the big model as ONNX, and the file it names
BIG_COMMIT = "64f9b47b6ea7b622967acd7042148e7a92f0ccc4"
BIG_URL = f"https://media.githubusercontent.com/media/commaai/openpilot/{BIG_COMMIT}/openpilot/selfdrive/modeld/models/big_driving_supercombo.onnx"
BIG_SHA256 = "6fee5937923c74848df4a63f6239eb6331c6274dd4bdb7a5d6ec0388a8b543d5"
BIG_PATH = library.LAB / "models" / "big_driving_supercombo.onnx"
STOCK_PATH = MODELS_DIR / "driving_supercombo.onnx"

LEAD_PROB = 0.5
STOPPED = 1.0  # m/s
MIN_SPEED = 3.0  # m/s below which there is nothing to disagree about
MIN_SCORE = 0.5  # m/s^2 of braking
MIN_FRAMES = 5  # a quarter of a second
JOIN = 2.0  # seconds: closer moments are one


@dataclass
class View:
  """What one model says about the road ahead."""
  lead: bool
  lead_distance: float
  lead_speed: float
  stop_distance: float  # where its plan comes to a stop, or inf
  min_speed: float  # in the next ten seconds
  accel: float


def view(step: Step) -> View:
  lead = step.outputs["lead"][0, 0, 0]
  plan = step.outputs["plan"][0]
  speed, x = plan[:, Plan.VELOCITY][:, 0], plan[:, Plan.POSITION][:, 0]
  slow = np.flatnonzero(speed < STOPPED)
  return View(bool(step.outputs["lead_prob"][0, 0] > LEAD_PROB), float(lead[0]), float(lead[2]), float(x[slow[0]]) if slow.size else float("inf"),
              float(np.min(speed[np.array(ModelConstants.T_IDXS) <= 10.0])), float(step.accel))


def needed(v_ego: float, distance: float, speed: float = 0.0) -> float:
  """The braking it takes to reach that speed by that distance, m/s^2."""
  return max(v_ego ** 2 - max(speed, 0.0) ** 2, 0.0) / (2 * max(distance, 5.0))


def disagreements(v_ego: float, stock: View, big: View) -> list[tuple[str, str, float]]:
  """(kind, which model sees it, how much it matters) of one frame."""
  if v_ego < MIN_SPEED:
    return []
  out = []
  asks = {}
  for name, v in (("stock", stock), ("big", big)):
    slow_lead = v.lead and v.lead_speed < max(STOPPED, 0.5 * v_ego)
    asks[name] = (needed(v_ego, v.lead_distance - 4.0, v.lead_speed) if slow_lead else 0.0,
                  needed(v_ego, v.stop_distance) if np.isfinite(v.stop_distance) else 0.0, v.lead_speed)
  for i, kind in enumerate(("car", "stop")):
    a, b = asks["stock"][i], asks["big"][i]
    seer = "big" if b > a else "stock"
    mine, other = max(a, b), min(a, b)
    if mine >= MIN_SCORE and other < 0.5 * mine:
      name = kind if kind == "stop" else ("stopped_car" if asks[seer][2] < STOPPED else "slowing_car")
      out.append((name, seer, mine - other))
  if not out and abs(stock.accel - big.accel) > 1.0 and min(stock.accel, big.accel) < -MIN_SCORE:
    out.append(("braking", "big" if big.accel < stock.accel else "stock", abs(stock.accel - big.accel)))
  return out


@dataclass
class Moment:
  kind: str
  seen_by: str
  start: float  # seconds into the drive
  end: float
  t: float  # where it matters most
  minute: int
  score: float
  speed_mph: float
  stock: dict
  big: dict
  frames: int = 1


def add(moments: dict, found: list[Moment], key: tuple[str, str], moment: Moment) -> None:
  """Frames close together are one moment, known by its worst frame."""
  current = moments.get(key)
  if current is not None and moment.t - current.end <= JOIN:
    current.end, current.frames = moment.t, current.frames + 1
    if moment.score > current.score:
      for name in ("t", "minute", "score", "speed_mph", "stock", "big"):
        setattr(current, name, getattr(moment, name))
    return
  if current is not None:
    found.append(current)
  moments[key] = moment


WORDS = {"stopped_car": "a stopped car ahead", "slowing_car": "a slower car ahead", "stop": "a stop ahead", "braking": "a reason to brake"}


def check_drive(parts: list[library.Minute], stock, big, seconds: float | None = None, say=print) -> list[dict]:
  """stock and big are Replays' models."""
  found: list[Moment] = []
  open_moments: dict[tuple[str, str], Moment] = {}
  for minute in parts:
    if minute.log is None or not (minute.video.get("road") or minute.video.get("small")):
      continue
    say(f"  minute {minute.number}")
    offset = 60.0 * minute.number
    for step_stock, step_big in zip(Replay(stock).run(minute), Replay(big).run(minute), strict=False):
      if seconds is not None and step_stock.t > seconds:
        break
      views = view(step_stock), view(step_big)
      for kind, seer, score in disagreements(step_stock.v_ego, *views):
        t = round(offset + step_stock.t, 2)
        add(open_moments, found, (kind, seer), Moment(kind, seer, t, t, t, minute.number, round(score, 2), round(step_stock.v_ego * CV.MS_TO_MPH, 1),
                                                      {k: (None if v == float("inf") else v) for k, v in asdict(views[0]).items()},
                                                      {k: (None if v == float("inf") else v) for k, v in asdict(views[1]).items()}))
  found += list(open_moments.values())
  out = []
  for m in sorted((m for m in found if m.frames >= MIN_FRAMES), key=lambda m: -m.score):
    other = "3X's" if m.seen_by == "big" else "big"
    text = (f"At {int(m.t // 60)}:{int(m.t % 60):02d}, {m.speed_mph:.0f} mph: the {'big' if m.seen_by == 'big' else '3X'} model sees " +
            f"{WORDS[m.kind]}, the {other} model doesn't.")
    out.append(asdict(m) | {"text": text})
  return out


def sha256(path: Path) -> str:
  with open(path, "rb") as f:
    return hashlib.file_digest(f, "sha256").hexdigest()


def fetch_big(path: Path = BIG_PATH, yes: bool = False, say=print) -> Path:
  library.ask_to_download("comma's big driving model (MIT, from GitHub)", "766 MB", yes, path.is_file())
  if not path.is_file():
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".partial")
    say(f"downloading to {path}")
    urllib.request.urlretrieve(BIG_URL, partial)
    if sha256(partial) != BIG_SHA256:
      partial.unlink()
      raise SystemExit("the download is not the model this expects")
    partial.replace(path)
  return path


def main(argv: list[str] | None = None) -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("drives", type=Path, nargs="?", default=library.LAB / "drives")
  p.add_argument("--stock", type=Path, default=STOCK_PATH)
  p.add_argument("--big", type=Path, help=f"default: downloaded once to {BIG_PATH}")
  p.add_argument("--yes", action="store_true", help="download the big model without asking")
  p.add_argument("--redo", action="store_true", help="also drives that already have a big_model.json")
  p.add_argument("--seconds", type=float, help="only the first part of each minute, for a try")
  args = p.parse_args(argv)

  todo = {}
  for drive, parts in library.drives(args.drives).items():
    if args.redo or not (library.drive_folder(parts) / "big_model.json").is_file():
      if any(m.log and (m.video.get("road") or m.video.get("small")) for m in parts):
        todo[drive] = parts
  if not todo:
    print(f"nothing new with a log and road video in {args.drives}")
    return 0
  big_path = args.big or fetch_big(yes=args.yes)
  from openpilot.tools.whiskers.lab.idle import wait_until_idle
  stock, big = load_model(args.stock), load_model(big_path)
  print(f"models on {big.provider}")
  for drive, parts in todo.items():
    wait_until_idle()
    print(drive)
    for model in (stock, big):
      model.reset()
    moments = check_drive(parts, stock, big, args.seconds)
    out = library.drive_folder(parts) / "big_model.json"
    library.write_json(out, {"version": 1, "drive": drive, "stock_model": sha256(args.stock)[:16], "big_model": sha256(big_path)[:16],
                             "moments": moments})
    print(f"  {len(moments)} moments -> {out}")
    for moment in moments[:5]:
      print(f"    {moment['text']}")
  return 0


if __name__ == "__main__":
  sys.exit(main())
