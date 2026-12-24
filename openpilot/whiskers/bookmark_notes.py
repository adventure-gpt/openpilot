"""Spoken notes: after a bookmark, about 20 seconds of sound are kept next to the drive's record (WhiskersPilot).

researchd records from the rawAudioData that micd sends anyway; the microphone isn't opened a second time. The note is a WAV file,
<drive>.note-<seconds>.wav, about 640 kB, which stays on the device until the computer copies it. selfdrived shows that it listens.
"""
from __future__ import annotations

import shutil
import struct
from pathlib import Path

import openpilot.cereal.messaging as messaging
from openpilot.common.realtime import DT_CTRL
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.selfdrived.events import ET, Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert
from openpilot.whiskers import drive_records

NOTE_SECONDS = 20.0
MAX_NOTES_PER_DRIVE = 30
MAX_BYTES = 200_000_000  # of notes on the device, the oldest go first
MIN_FREE = 1_000_000_000
DEFAULT_RATE = 16000
ALERT_TYPE = "whiskersListening/permanent"


def wav_header(samples: int, rate: int) -> bytes:
  """16-bit mono."""
  data = samples * 2
  return struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + data, b"WAVE", b"fmt ", 16, 1, 1, rate, rate * 2, 2, 16, b"data", data)


def prune(folder: Path, limit: int = MAX_BYTES) -> None:
  notes = sorted(folder.glob("*.note-*.wav"), key=lambda path: path.stat().st_mtime_ns, reverse=True)
  total = 0
  for note in notes:
    total += note.stat().st_size
    if total > limit:
      note.unlink(missing_ok=True)


class Recorder:
  """One note at a time. The header says the full length from the start, so that a note cut off by a power loss still plays."""

  def __init__(self):
    self.sock = None
    self.file = None
    self.path: Path | None = None
    self.rate = 0
    self.written = 0
    self.until = 0.0
    self.taken = 0
    self.notes: list[dict] = []  # {"file", "seconds"}: what was finished

  @property
  def recording(self) -> bool:
    return self.sock is not None

  def start(self, drive: str, seconds: float, now: float) -> bool:
    if self.recording or not drive or self.taken >= MAX_NOTES_PER_DRIVE:
      return False
    try:
      drive_records.folder().mkdir(parents=True, exist_ok=True)
      if shutil.disk_usage(drive_records.folder()).free < MIN_FREE:
        return False
      if not drive_records.DRIVE_NAME.fullmatch(drive):  # it becomes part of a path
        return False
      self.path = drive_records.folder() / f"{drive}.note-{round(seconds)}.wav"
      self.sock = messaging.sub_sock("rawAudioData")
    except (OSError, ValueError):
      cloudlog.exception("couldn't start a spoken note")
      return False
    self.file, self.written, self.rate, self.until = None, 0, 0, now + NOTE_SECONDS
    self.taken += 1
    return True

  def step(self, now: float) -> None:
    if self.sock is None:
      return
    self.feed((msg.rawAudioData for msg in messaging.drain_sock(self.sock)), now)

  def feed(self, chunks, now: float) -> None:
    if self.sock is None:  # finished: more sound mustn't start the file over
      return
    try:
      for chunk in chunks:
        if self.file is None:
          self.rate = chunk.sampleRate or DEFAULT_RATE
          self.file = open(self.path, "wb")
          self.file.write(wav_header(int(NOTE_SECONDS * self.rate), self.rate))
        room = int(NOTE_SECONDS * self.rate) * 2 - self.written
        data = bytes(chunk.data)[:room]
        self.file.write(data)
        self.written += len(data)
      if self.file is not None:
        self.file.flush()
        if self.written >= int(NOTE_SECONDS * self.rate) * 2:
          self.finish()
          return
      if now >= self.until:
        self.finish()
    except OSError:  # a full storage
      cloudlog.exception("couldn't write a spoken note")
      self.finish()

  def finish(self) -> None:
    """Also when the drive ends first: the header then says what is really there."""
    self.sock = None
    file, self.file = self.file, None
    if file is None:
      return
    try:
      file.seek(0)
      file.write(wav_header(self.written // 2, self.rate))
      file.close()
      if self.written >= self.rate:  # half a second says nothing
        self.notes.append({"file": self.path.name, "seconds": round(self.written / 2 / self.rate, 1)})
      else:
        self.path.unlink(missing_ok=True)
      prune(drive_records.folder())
    except OSError:
      cloudlog.exception("couldn't finish a spoken note")


class ListeningNotice:
  """In selfdrived (notices.py): a beep and a line, for as long as researchd listens."""

  def __init__(self):
    self.frames = 0

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    if sm.updated['userBookmark'] and self.frames <= 0:
      self.frames = round(NOTE_SECONDS / DT_CTRL)
    if self.frames <= 0:
      return None
    self.frames -= 1
    alert = Alert("Listening for Your Note", "", AlertStatus.normal, AlertSize.small, Priority.LOWER, VisualAlert.none, AudibleAlert.prompt, .2)
    alert.alert_type, alert.event_type = ALERT_TYPE, ET.PERMANENT
    return alert
