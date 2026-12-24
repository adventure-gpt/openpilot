#!/usr/bin/env python3
"""Does a second pair of eyes see stop signs and lights that the driving model didn't act on?

  python -m openpilot.tools.whiskers.lab.sign_check $WHISKERS_LAB/drives

An ordinary object detector trained on everyday pictures (COCO) looks at the road video: RT-DETRv2 from Hugging Face, Apache-2.0. Each approach
to a stop sign or a light is compared with what the driving model planned at the time (modelV2 in the log): did it plan to stop, and how far
did the car itself get before it slowed? The distance is estimated from the size of the thing in the picture and is rough, about a quarter off.
COCO knows "traffic light" but not its color; red is guessed from the color of the lit lamp. Results stay on this computer.
"""
from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from openpilot.common.constants import CV
from openpilot.tools.lib.logreader import LogReader
from openpilot.tools.whiskers.lab import library
from openpilot.tools.whiskers.lab.modelrun import camera_of

# Apache-2.0, pinned. r101vd for the desktop card, r18vd for a try on a processor
MODELS = {"large": ("PekingU/rtdetr_v2_r101vd", "2c5dbbd2d4d8c8814827a3b42737ba1afce3cf2a", "310 MB"),
          "small": ("PekingU/rtdetr_v2_r18vd", "5650961749fa93567c0d46fc7f43ea4f9e914107", "81 MB")}
CLASSES = ("stop sign", "traffic light")
# meters: a 30 inch stop sign, and a three lamp head with 12 inch lenses
HEIGHT = {"stop sign": 0.75, "traffic light": 1.07}
THRESHOLD = 0.5
EVERY = 0.25  # seconds between pictures
GAP = 1.5  # seconds without seeing it that end an approach
STOP_SPEED = 2.0  # m/s. A plan that gets below this is a plan to stop


@dataclass
class Detection:
  label: str
  score: float
  box: tuple[float, float, float, float]  # x0, y0, x1, y1 in the picture
  distance: float = 0.0
  red: bool = False


def distance(label: str, box, focal: float) -> float:
  return float(focal * HEIGHT[label] / max(box[3] - box[1], 1.0))


def is_red(picture: np.ndarray, box) -> bool:
  """A lit red lamp: saturated, bright red pixels in the upper part of the head."""
  x0, y0, x1, y1 = (int(round(v)) for v in box)
  crop = picture[max(y0, 0):max(y0, 0) + max((y1 - y0) // 2, 1), max(x0, 0):max(x1, x0 + 1)].astype(int)
  if not crop.size:
    return False
  r, g, b = crop[..., 0], crop[..., 1], crop[..., 2]
  red = (r > 170) & (r - g > 60) & (r - b > 40)
  green = (g > 150) & (g - r > 50)
  return bool(red.mean() > 0.02 and red.sum() > green.sum())


class Detector:
  def __init__(self, size: str = "large", yes: bool = False, device: str | None = None):
    import torch
    from huggingface_hub import try_to_load_from_cache
    from transformers import AutoImageProcessor, AutoModelForObjectDetection
    name, revision, megabytes = MODELS[size]
    here = isinstance(try_to_load_from_cache(name, "model.safetensors", revision=revision), str)
    library.ask_to_download(f"the detector {name} (Apache-2.0, from Hugging Face)", megabytes, yes, here)
    self.torch = torch
    self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
    self.processor = AutoImageProcessor.from_pretrained(name, revision=revision)
    self.model = AutoModelForObjectDetection.from_pretrained(name, revision=revision).to(self.device).eval()

  def __call__(self, picture: np.ndarray) -> list[tuple[str, float, tuple]]:
    inputs = self.processor(images=picture, return_tensors="pt").to(self.device)
    with self.torch.inference_mode():
      outputs = self.model(**inputs)
    found = self.processor.post_process_object_detection(outputs, threshold=THRESHOLD, target_sizes=[picture.shape[:2]])[0]
    names = self.model.config.id2label
    return [(names[int(label)], float(score), tuple(float(v) for v in box))
            for label, score, box in zip(found["labels"], found["scores"], found["boxes"], strict=True)]


def detections(picture: np.ndarray, detector: Callable, focal: float) -> list[Detection]:
  w = picture.shape[1]
  out = []
  for label, score, box in detector(picture):
    if label not in CLASSES or score < THRESHOLD:
      continue
    width, height, middle = box[2] - box[0], box[3] - box[1], (box[0] + box[2]) / 2
    if label == "stop sign" and not 0.6 < width / max(height, 1.0) < 1.6:
      continue  # turned away, so it is somebody else's
    if not 0.1 * w < middle < 0.9 * w or height < 8:
      continue
    d = Detection(label, round(score, 2), tuple(round(v, 1) for v in box), round(distance(label, box, focal), 1))
    d.red = label == "traffic light" and is_red(picture, box)
    out.append(d)
  return out


@dataclass
class Approach:
  label: str
  first: float  # seconds into the drive
  last: float
  first_distance: float
  closest: float
  seen: int = 1
  red: int = 0
  speed_mph: float = 0.0  # when first seen
  min_speed_mph: float = 0.0  # the car's lowest, while it was in sight and until it would have been there
  model_planned_stop: bool = False
  model_min_accel: float = 0.0
  verdict: str = ""
  track: list = field(default_factory=list)  # (seconds, meters)


def track(approaches: list[Approach], seen: Detection, t: float) -> Approach:
  """The approach this belongs to: the same kind of thing, a moment ago, not much farther away."""
  for approach in reversed(approaches):
    if approach.label == seen.label and t - approach.last <= GAP and seen.distance <= approach.track[-1][1] * 1.3 + 5:
      break
  else:
    approach = Approach(seen.label, t, t, seen.distance, seen.distance, seen=0)
    approaches.append(approach)
  approach.last, approach.closest = t, min(approach.closest, seen.distance)
  approach.seen += 1
  approach.red += seen.red
  approach.track.append((t, seen.distance))
  return approach


def judge(approach: Approach, speeds: list[tuple[float, float]], plans: list[tuple[float, float, float]]) -> Approach:
  """speeds are (t, m/s) of the car, plans (t, lowest planned speed, desired acceleration) of the driving model."""
  t = np.array([s[0] for s in speeds])
  v = np.array([s[1] for s in speeds])
  start_speed = float(np.interp(approach.first, t, v)) if t.size else 0.0
  arrival = approach.last + approach.track[-1][1] / max(float(np.interp(approach.last, t, v)) if t.size else 0.0, 3.0)
  window = (t >= approach.first) & (t <= arrival)
  lowest = float(v[window].min()) if window.any() else start_speed
  during = [p for p in plans if approach.first <= p[0] <= arrival]
  approach.speed_mph, approach.min_speed_mph = round(start_speed * CV.MS_TO_MPH, 1), round(lowest * CV.MS_TO_MPH, 1)
  approach.model_planned_stop = any(p[1] < STOP_SPEED for p in during)
  approach.model_min_accel = round(min((p[2] for p in during), default=0.0), 2)
  matters = approach.label == "stop sign" or approach.red > approach.seen // 2
  if start_speed < 3.0:
    approach.verdict = "already nearly stopped"
  elif not matters:
    approach.verdict = "not seen red"
  elif not during:
    approach.verdict = "no model plan in the log"
  elif approach.model_planned_stop:
    approach.verdict = "the model planned a stop"
  elif approach.model_min_accel < -0.5:
    approach.verdict = "the model slowed, without planning a stop"
  else:
    approach.verdict = "ignored by the model"
  return approach


def check_drive(parts: list[library.Minute], detector: Callable, say=print) -> list[Approach]:
  approaches: list[Approach] = []
  speeds: list[tuple[float, float]] = []
  plans: list[tuple[float, float, float]] = []
  for minute in parts:
    road = minute.video.get("road") or minute.video.get("small")
    if road is None:
      continue
    offset = 60.0 * minute.number
    messages = list(LogReader(str(minute.log), sort_by_time=True)) if minute.log else []
    start = library.start_time(messages)
    for m in messages:
      t = offset + (m.logMonoTime - start) * 1e-9
      if m.which() == "carState":
        speeds.append((t, m.carState.vEgo))
      elif m.which() == "modelV2" and len(m.modelV2.velocity.x):
        plans.append((t, min(m.modelV2.velocity.x), m.modelV2.action.desiredAcceleration))
    h = library.video_size(road)[1]
    camera = camera_of(messages).narrow_road
    focal = camera.intrinsics[1, 1] * h / camera.height
    say(f"  minute {minute.number}")
    for at, picture in library.pictures(road, EVERY):
      for seen in detections(picture, detector, focal):
        track(approaches, seen, round(offset + at, 2))
  # a single sighting is as likely a mistake as a sign
  return [judge(a, speeds, plans) for a in approaches if a.seen >= 3]


def main(argv: list[str] | None = None) -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("drives", type=Path, nargs="?", default=library.LAB / "drives")
  p.add_argument("--size", choices=list(MODELS), default="large")
  p.add_argument("--yes", action="store_true", help="download the detector without asking")
  p.add_argument("--redo", action="store_true")
  args = p.parse_args(argv)
  todo = {d: parts for d, parts in library.drives(args.drives).items()
          if any(m.video.get("road") or m.video.get("small") for m in parts) and (args.redo or not (library.drive_folder(parts) / "signs.json").is_file())}
  if not todo:
    print(f"nothing new with road video in {args.drives}")
    return 0
  from openpilot.tools.whiskers.lab.idle import wait_until_idle
  detector = Detector(args.size, args.yes)
  for drive, parts in todo.items():
    wait_until_idle()
    print(drive)
    approaches = check_drive(parts, detector)
    out = library.drive_folder(parts) / "signs.json"
    library.write_json(out, {"version": 1, "drive": drive, "detector": MODELS[args.size][0], "approaches": [asdict(a) for a in approaches]})
    for a in approaches:
      print(f"    {int(a.first // 60)}:{int(a.first % 60):02d}  {a.label:13s} seen from {a.first_distance:4.0f} m, closest {a.closest:4.0f} m, " +
            f"{a.speed_mph:3.0f} -> {a.min_speed_mph:3.0f} mph: {a.verdict}")
    print(f"  {len(approaches)} approaches, {sum(a.verdict == 'ignored by the model' for a in approaches)} ignored -> {out}")
  return 0


if __name__ == "__main__":
  sys.exit(main())
