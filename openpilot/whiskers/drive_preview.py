"""The recorded drive that the 3X plays on its own driving screen: Settings, Whiskers, Drive Preview (WhiskersPilot).

It comes with the installation, in selfdrive/assets/whiskers/drive_preview: the road video, and what the driving screen would have received with
it, 20 times a second, once without navigation and once with it. tools/whiskers/drive_preview_build.py makes it. Nothing here draws, sends a
message or needs a network. selfdrive/ui/whiskers/drive_preview.py is the screen.
"""
from __future__ import annotations

import bisect
import json
import time
from pathlib import Path

import zstandard

from openpilot.cereal import log, messaging
from openpilot.common.basedir import BASEDIR
from openpilot.system.loggerd.config import CAMERA_FPS

FOLDER = Path(BASEDIR) / "openpilot/selfdrive/assets/whiskers/drive_preview"
MANIFEST, VIDEO, MAP = "preview.json", "road.mp4", "map.pmtiles"
COMMON, WITHOUT, WITH = "drive.zst", "without_navigation.zst", "with_navigation.zst"
FILES = (MANIFEST, VIDEO, MAP, COMMON, WITHOUT, WITH)
VERSION = 1  # of the format

FRAME_NS = 1_000_000_000 // CAMERA_FPS
MAX_MESSAGES_SIZE = 100_000_000  # bytes, uncompressed


def stamp(frame: int) -> int:
  """logMonoTime of a message that is new with this picture. Not 0, which means never."""
  return frame * FRAME_NS + 1


def frame_of(log_mono_time: int) -> int:
  return log_mono_time // FRAME_NS


class Track:
  """One service's messages, each with the picture it came with."""

  def __init__(self):
    self.frames: list[int] = []
    self.events: list = []

  def at(self, frame: int) -> int | None:
    """The index of the last message up to this picture."""
    index = bisect.bisect_right(self.frames, frame) - 1
    return index if index >= 0 else None


def read_tracks(path: Path) -> dict[str, Track]:
  data = zstandard.ZstdDecompressor().decompress(path.read_bytes(), max_output_size=MAX_MESSAGES_SIZE)
  tracks: dict[str, Track] = {}
  for event in log.Event.read_multiple_bytes(data, traversal_limit_in_words=messaging.NO_TRAVERSAL_LIMIT):
    track = tracks.setdefault(event.which(), Track())
    track.frames.append(frame_of(event.logMonoTime))
    track.events.append(event)
  return tracks


class Recording:
  """The files, read into memory. load() takes a second or two on the 3X, so it runs on a thread."""

  def __init__(self, folder: Path = FOLDER):
    self.folder = folder
    self.video, self.map = folder / VIDEO, folder / MAP
    self.frames, self.width, self.height = 0, 0, 0
    self._camera_changes: list[int] = []
    self._tracks: dict[bool, dict[str, Track]] = {}

  def load(self) -> None:
    """Raises if a file is missing or isn't what it should be."""
    manifest = json.loads((self.folder / MANIFEST).read_text())
    if manifest["version"] != VERSION:
      raise ValueError(f"the recording has format {manifest['version']}, not {VERSION}")
    for path in (self.video, self.map):
      if path.stat().st_size == 0:
        raise ValueError(f"{path.name} is empty")
    self.frames, self.width, self.height = manifest["frames"], manifest["width"], manifest["height"]
    self._camera_changes = manifest["camera_changes"]
    common = read_tracks(self.folder / COMMON)
    tracks = {navigating: common | read_tracks(self.folder / name) for navigating, name in ((False, WITHOUT), (True, WITH))}
    for navigating, of_drive in tracks.items():
      needed = {"carState", "modelV2", "selfdriveState", "extrinsicsCalibration", *(("navInstruction", "navRoute") if navigating else ())}
      if missing := needed - of_drive.keys():
        raise ValueError(f"the recording has no {', '.join(sorted(missing))}")
    self._tracks = tracks

  @property
  def duration(self) -> float:
    return self.frames / CAMERA_FPS

  def frame_at(self, seconds: float) -> int:
    return min(max(round(seconds * CAMERA_FPS), 0), self.frames - 1)

  def wide(self, frame: int) -> bool:
    """Whether this picture is the wide camera's, as the driving screen shows it at low speed."""
    return bool(bisect.bisect_right(self._camera_changes, frame) % 2)

  def tracks(self, navigating: bool) -> dict[str, Track]:
    return self._tracks[navigating]


class RecordedMessages:
  """What the driving screen reads of a SubMaster, at one picture of the recording. It has no sockets: it can't receive or send anything."""

  def __init__(self, services: list[str]):
    self.services = list(services)
    self.frame = 0
    self._empty = {}
    for service in self.services:
      try:
        message = messaging.new_message(service)
      except Exception:  # a list, which needs a size
        message = messaging.new_message(service, 0)
      self._empty[service] = getattr(message.as_reader(), service)
    self._forget()

  def _forget(self) -> None:
    self.data = dict(self._empty)
    self.updated = dict.fromkeys(self.services, False)
    self.seen, self.alive, self.valid, self.freq_ok = (dict.fromkeys(self.services, False) for _ in range(4))
    self.recv_frame, self.logMonoTime = dict.fromkeys(self.services, 0), dict.fromkeys(self.services, 0)
    self.recv_time = dict.fromkeys(self.services, 0.0)
    self._index: dict[str, int] = {}

  def __getitem__(self, service: str):
    return self.data[service]

  def show(self, tracks: dict[str, Track], frame: int, jumped: bool) -> None:
    """Everything as it was at this picture. After a jump everything counts as new, and what came later is forgotten."""
    if jumped:
      self._forget()
    self.frame += 1
    self.updated = dict.fromkeys(self.services, False)
    for service in self.services:
      track = tracks.get(service)
      index = track.at(frame) if track is not None else None
      if track is None or index is None or self._index.get(service) == index:
        continue
      event = track.events[index]
      self._index[service] = index
      self.data[service] = getattr(event, service)
      self.valid[service], self.logMonoTime[service], self.recv_frame[service] = event.valid, event.logMonoTime, self.frame
      self.updated[service] = self.seen[service] = self.alive[service] = self.freq_ok[service] = True
    self.stay()

  def hold(self) -> None:
    """No new picture yet, or paused."""
    self.updated = dict.fromkeys(self.services, False)
    self.stay()

  def stay(self) -> None:
    """While the recording stands still, nothing in it gets old."""
    now = time.monotonic()
    for service in self._index:
      self.recv_time[service] = now
