"""Plays the sentences of voiced.py inside soundd (WhiskersPilot).

A sentence's recordings are read in a thread and joined into one buffer, so there is no gap between them and the sound card's callback never
touches a file. Only the sentence being said is held in memory. An alert that makes a sound ends it at once.
"""
from __future__ import annotations

import queue
import re
import threading
import wave
from pathlib import Path

import numpy as np

from openpilot.common.basedir import BASEDIR
from openpilot.common.swaglog import cloudlog

VOICE_DIR = Path(BASEDIR) / "openpilot/selfdrive/assets/whiskers/voice"
SAMPLE_RATE = 48000
MAX_CLIPS = 16
NAME = re.compile(r"[a-z0-9_]+")


class SpeechPlayer:
  def __init__(self, folder: Path = VOICE_DIR):
    self.folder = folder
    self._sound: tuple[int, np.ndarray] | None = None  # (generation, samples), handed from the thread to the callback
    self._generation = 0
    self._position = 0
    self._playing_generation = -1
    self._requests: queue.Queue = queue.Queue()
    self._thread: threading.Thread | None = None

  @property
  def playing(self) -> bool:
    sound = self._sound
    return sound is not None and (sound[0] != self._playing_generation or self._position < len(sound[1]))

  def say(self, clips: list[str]) -> None:
    """In place of whatever is being said."""
    self.stop()
    if self._thread is None:
      self._thread = threading.Thread(target=self._load_forever, daemon=True)
      self._thread.start()
    self._requests.put((self._generation, list(clips)))

  def stop(self) -> None:
    self._generation += 1
    self._sound = None

  def load(self, clips: list[str]) -> np.ndarray | None:
    """The whole sentence, or None if any recording is missing or wrong."""
    if not 0 < len(clips) <= MAX_CLIPS:
      return None
    parts = []
    for clip in clips:
      if not NAME.fullmatch(clip):
        return None
      try:
        with wave.open(str(self.folder / f"{clip}.wav"), "rb") as f:
          if (f.getnchannels(), f.getsampwidth(), f.getframerate()) != (1, 2, SAMPLE_RATE):
            raise ValueError("not 48 kHz mono 16 bit")
          parts.append(np.frombuffer(f.readframes(f.getnframes()), dtype=np.int16))
      except (OSError, EOFError, ValueError, wave.Error):
        cloudlog.exception(f"speech: can't read {clip}")
        return None
    return np.concatenate(parts).astype(np.float32) / 32768

  def _load_forever(self) -> None:
    while True:
      generation, clips = self._requests.get()
      try:
        if generation == self._generation and (samples := self.load(clips)) is not None and generation == self._generation:
          self._sound = (generation, samples)
      except Exception:
        cloudlog.exception("speech: failed to load a sentence")

  def mix(self, out: np.ndarray, volume: float, interrupted: bool) -> None:
    """In the sound card's callback. out holds silence, or an alert's sound when interrupted, and is then left alone."""
    if interrupted:
      self.stop()
      return
    sound = self._sound
    if sound is None:
      return
    generation, samples = sound
    if generation != self._playing_generation:
      self._playing_generation, self._position = generation, 0
    part = samples[self._position:self._position + len(out)]
    out[:len(part)] = part * volume
    self._position += len(part)
