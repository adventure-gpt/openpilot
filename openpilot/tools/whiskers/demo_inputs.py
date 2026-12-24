"""What replay_demo.py plays: the drive, the variants, the moments and the engagement it pretends (WhiskersPilot).

Nothing here needs openpilot's compiled parts, so that the choosing can be tested on any computer.
"""
from __future__ import annotations

import bisect
import json
import os
import urllib.request
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

# comma's public CI test drive (openpilot's model_replay uses the same segment): 60 s of city driving at night (9:20 PM) on West Washington
# Street, San Diego, from a comma four in a Kia EV6. openpilot was never engaged during it.
SAMPLE_ROUTE, SAMPLE_SEGMENT = "98395b7c5b27882e/0000002b--2686b5a2d0", 1
SAMPLE_URL = f"https://commadataci.blob.core.windows.net/openpilotci/{SAMPLE_ROUTE}/{SAMPLE_SEGMENT}"
DRIVE_FILES = ("rlog.zst", "fcamera.hevc", "ecamera.hevc")
# the route to Dove Street matches the street the car drove, and turns off it 250 m past where the drive ends
SAMPLE_DESTINATION = (32.7468, -117.1688)
SAMPLE_ROUTE_FILE = Path(__file__).with_name("demo_route.json")

FPS = 20  # loggerd's camera rate
VARIANTS = {"off": "navigation_off", "on": "navigation_on"}
STATES = ("engaged", "disengaged", "override", "recorded")
# moments of the sample drive worth a still, in seconds: following a car, braking behind it, after the curve, stopped, pulling away
SAMPLE_MOMENTS = ((8.0, "following"), (22.0, "braking"), (29.0, "curve"), (42.0, "stopped"), (58.5, "leaving"))
MPH_PER_MS = 2.2369362920544
# The night screen fades the camera's picture away in the dark, and the sample drive is at night: off, so that the road can be seen.
# Everything else is as the version that is run has it by default.
DEMO_SETTINGS = {"WhiskersNightScreen": False}


def variants(navigation: bool | None) -> tuple[str, ...]:
  """--navigation, --no-navigation, or neither: both, which also makes the side by side."""
  if navigation is None:
    return ("off", "on")
  return ("on",) if navigation else ("off",)


@dataclass(frozen=True)
class Engagement:
  """What the demo makes of selfdriveState; the drive itself was never engaged."""
  state: str  # selfdriveState.state
  enabled: bool
  synthetic: bool


def engagement(choice: str) -> Engagement | None:
  """None: pass the recorded selfdriveState through."""
  if choice == "recorded":
    return None
  if choice not in STATES:
    raise ValueError(f"unknown state {choice!r}: one of {', '.join(STATES)}")
  return Engagement(*{"engaged": ("enabled", True), "disengaged": ("disabled", False), "override": ("overriding", True)}[choice], synthetic=True)


def settings(choices: list[str]) -> dict[str, bool]:
  """The settings to change for the demo: its own, and "--setting NAME=on|off" over them."""
  out = dict(DEMO_SETTINGS)
  for choice in choices:
    name, _, value = choice.partition("=")
    if not name or value.lower() not in ("on", "off", "1", "0"):
      raise ValueError(f"--setting {choice}: NAME=on or NAME=off")
    out[name] = value.lower() in ("on", "1")
  return out


def model_coverage(frames: range, modelled) -> dict:
  """Whether the model's output is there to be drawn. modeld gives none for a video's first frame when the log has no camera
  message for it (the sample drive's), and may miss one at the end of a window."""
  there = sum(1 for frame in frames if frame in modelled)
  return {"check": "the model's output is there for the frames", "ok": len(frames) - there <= 2, "detail": f"{there} of {len(frames)} frames"}


def frame_range(count: int, start: float, seconds: float | None, fps: int = FPS) -> range:
  """The frames to show: from `start` seconds, for `seconds` (or to the end of the drive)."""
  if start < 0 or (seconds is not None and seconds <= 0):
    raise ValueError("--start can't be negative, and --seconds has to be more than nothing")
  first = round(start * fps)
  if first >= count:
    raise ValueError(f"--start {start:g} is past the end of the drive ({count / fps:.1f} s)")
  last = count if seconds is None else min(count, first + round(seconds * fps))
  return range(first, max(last, first + 1))


def latest(times: list[float], at: float) -> int | None:
  """The index of the last message at or before `at`; None before the first."""
  index = bisect.bisect_right(times, at) - 1
  return index if index >= 0 else None


def frame_times(stamps: dict[int, float], count: int, fps: int = FPS) -> list[float]:
  """The time of every frame of the video, from the camera messages (by their frame id). A log can lack a message for a frame,
  above all the first one: its time is filled in from its neighbors at the camera's rate."""
  known = sorted(i for i in stamps if 0 <= i < count)
  if not known:
    raise ValueError("no camera message belongs to a frame of the video")
  out = []
  for i in range(min(count, known[-1] + 1)):
    if i in stamps:
      out.append(stamps[i])
    elif i < known[0]:
      out.append(stamps[known[0]] - (known[0] - i) / fps)
    else:
      out.append(out[-1] + 1 / fps)
  return out


def from_the_start(messages: list[tuple[float, str, bytes]]) -> list[tuple[float, str, bytes]]:
  """With each service's first message also at the start. A log's first deviceState can come after the first picture,
  and until then the screen would still be the parked one."""
  first: dict[str, tuple[float, bytes]] = {}
  for at, service, dat in messages:
    if service not in first or at < first[service][0]:
      first[service] = (at, dat)
  return messages + [(0.0, service, dat) for service, (at, dat) in first.items() if at > 0]


class Timeline:
  """Messages of some services in time order, asked for by moment: a service's latest, and whether it is new since the last asking."""

  def __init__(self, messages: Iterable[tuple[float, str, bytes]] = ()):
    self.times: dict[str, list[float]] = {}
    self.data: dict[str, list[bytes]] = {}
    self._sent: dict[str, int] = {}
    for at, service, dat in sorted(messages, key=lambda m: m[0]):
      self.times.setdefault(service, []).append(at)
      self.data.setdefault(service, []).append(dat)

  @property
  def services(self) -> list[str]:
    return sorted(self.times)

  def at(self, service: str, at: float, only_new: bool = False) -> bytes | None:
    index = latest(self.times.get(service, []), at)
    if index is None or (only_new and self._sent.get(service) == index):
      return None
    self._sent[service] = index
    return self.data[service][index]


def moments(spec: list[str] | None, frames: range, fps: int = FPS) -> list[tuple[int, str]]:
  """(frame, name) of the stills: "--moments 8 42:stopped", or the sample drive's, those of the window only."""
  wanted = []
  if spec is None:
    wanted = list(SAMPLE_MOMENTS)
  else:
    for item in spec:
      seconds, _, name = item.partition(":")
      wanted.append((float(seconds), name or f"at_{float(seconds):g}s"))
  out = [(round(seconds * fps), name) for seconds, name in wanted]
  chosen = [(frame, name) for frame, name in out if frame in frames]
  if not chosen:  # a short window still gets a still
    chosen = [(frames[len(frames) // 2], "middle")]
  return chosen


def fetch(folder: Path, base_url: str = SAMPLE_URL, files: tuple[str, ...] = DRIVE_FILES, opener=urllib.request.urlopen) -> Path:
  """Download the sample drive once. A file is complete or not there, so an interrupted run resumes cleanly."""
  folder.mkdir(parents=True, exist_ok=True)
  for name in files:
    path = folder / name
    if path.is_file() and path.stat().st_size > 0:
      continue
    partial = path.with_name(name + ".partial")
    print(f"downloading {name} ...", flush=True)
    with opener(f"{base_url}/{name}", timeout=60) as response, open(partial, "wb") as f:
      expected = int(response.headers.get("Content-Length") or 0)
      while chunk := response.read(1 << 20):
        f.write(chunk)
    size = partial.stat().st_size
    if size == 0 or (expected and size != expected):
      partial.unlink()
      raise OSError(f"{name}: got {size} of {expected} bytes")
    os.replace(partial, path)
  return folder


def check_drive(folder: Path) -> None:
  missing = [name for name in DRIVE_FILES if not (folder / name).is_file()]
  if missing:
    raise SystemExit(f"{folder} is not a drive segment: missing {', '.join(missing)}")


def stored_route(path: Path = SAMPLE_ROUTE_FILE) -> dict:
  """The routing server's answer for the sample drive, kept so that a run needs none and looks the same."""
  data = json.loads(path.read_text())
  if not data.get("steps"):
    raise ValueError(f"{path} has no route steps")
  return data


def is_sample(drive: Path | None) -> bool:
  return drive is None


def speed_text(v_ms: float, metric: bool = False) -> str:
  """The number the HUD draws for this speed, to tell a wrong one."""
  return str(round(max(0.0, v_ms * (3.6 if metric else MPH_PER_MS))))


def caption(variant: str, *, engagement_choice: str, inferred: bool, longitudinal: bool, sample: bool) -> tuple[str, str]:
  """The two lines above the picture: what is real and what is not, so that a frame taken out of the video can't mislead."""
  footage = "comma's public test drive, San Diego: Kia EV6, comma four camera" if sample else "your drive"
  if variant == "off":
    first = "NAVIGATION OFF: " + ("stock model, run on this footage now" if inferred else "recorded model output")
  elif inferred:
    first = "NAVIGATION ON: route from OpenStreetMap, real map, route-conditioned k-model run on this footage now"
  else:
    first = "NAVIGATION ON: route and map only, the model did not see them (recorded model output)"
  pretend = []
  if engagement_choice != "recorded":
    pretend.append({"engaged": "WhiskersPilot engaged", "disengaged": "WhiskersPilot disengaged", "override": "a driver override"}[engagement_choice])
  if longitudinal:
    pretend.append("WhiskersPilot longitudinal")
  second = f"Footage: {footage}. " + (("Simulated: " + ", ".join(pretend) + ". ") if pretend else "") + "Not a WhiskersPilot road test."
  return first, second
