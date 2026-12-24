#!/usr/bin/env python3
"""Listens for "Whiskers" and a few commands, on this device only (WhiskersPilot).

The sound micd publishes goes through a small speech recognizer that only knows the phrases below (voice_model.py downloads it). A command counts
when the wake word and the command are both heard clearly, the command ending within four seconds of the wake word, and "Whiskers" starts what is
said: the recognizer forces other talk into its few words, so "he said Whiskers would not take me home" sounds to it much like a command.

Sound and words are not kept, logged or sent. No command does anything to the driving: they set or end a destination, mark a moment, ask how far it
is, or mute the directions. voiced.py says the answer. See docs/whiskerspilot/VOICE.md.
"""
from __future__ import annotations

import ctypes
import json
import os
import platform
import time
from dataclasses import dataclass
from pathlib import Path

import openpilot.cereal.messaging as messaging
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation import destinations
from openpilot.whiskers import features, voice_model

SAMPLE_RATE = 16000
WAKE = "whiskers"
COMMANDS = {
  "take me home": "home", "take me to work": "work", "cancel the route": "cancel", "cancel route": "cancel", "bookmark this": "bookmark",
  "how far": "how_far", "how far is it": "how_far", "mute directions": "mute", "directions off": "mute", "directions on": "unmute",
}
UNKNOWN = "[unk]"
GRAMMAR = [WAKE, *(f"{WAKE} {phrase}" for phrase in COMMANDS), *COMMANDS, UNKNOWN]
PAUSE_BEFORE_WAKE = 0.4  # s of quiet: a "whiskers" in the middle of a sentence is talk about something else
WINDOW = 4.0         # s from the end of the wake word to the end of the command
WAKE_CONFIDENCE = 0.9
WORD_CONFIDENCE = 0.6  # the least sure word of a command
MEAN_CONFIDENCE = 0.85
MAX_BACKLOG = 2.0    # s of sound: older sound is dropped when the recognizer falls behind


@dataclass(frozen=True)
class Word:
  word: str
  confidence: float
  start: float  # s of sound
  end: float


class WakeWord:
  """From the recognizer's words to commands."""

  def __init__(self):
    self.woken: float | None = None  # where the wake word ended, while waiting for the command

  def feed(self, words: list[Word]) -> str | None:
    """The words of one utterance. Returns the command, if this completes one."""
    for i in range(len(words) - 1, -1, -1):
      if words[i].word == WAKE and words[i].confidence >= WAKE_CONFIDENCE:
        if i > 0 and words[i - 1].word != WAKE and words[i].start - words[i - 1].end < PAUSE_BEFORE_WAKE:
          self.woken = None
          return None
        self.woken, words = words[i].end, words[i + 1:]
        if words and all(w.word == UNKNOWN for w in words):
          self.woken = None  # it went on with something else
        break
    if self.woken is None or all(w.word == UNKNOWN for w in words):
      return None
    woken, self.woken = self.woken, None
    command = COMMANDS.get(" ".join(w.word for w in words))
    if command is None or words[-1].end - woken > WINDOW:
      return None
    if min(w.confidence for w in words) < WORD_CONFIDENCE or sum(w.confidence for w in words) / len(words) < MEAN_CONFIDENCE:
      return None
    return command


class Recognizer:
  """Vosk through ctypes, so that nothing has to be installed."""

  def __init__(self, library: Path, model: Path, grammar: list[str] | None = GRAMMAR):
    if platform.system() == "Windows":  # for tests on the PC
      os.add_dll_directory(str(library.parent))
    self.lib = lib = ctypes.CDLL(str(library))
    lib.vosk_model_new.restype = lib.vosk_recognizer_new.restype = lib.vosk_recognizer_new_grm.restype = ctypes.c_void_p
    lib.vosk_model_new.argtypes = [ctypes.c_char_p]
    lib.vosk_model_free.argtypes = lib.vosk_recognizer_free.argtypes = [ctypes.c_void_p]
    lib.vosk_recognizer_new.argtypes = [ctypes.c_void_p, ctypes.c_float]
    lib.vosk_recognizer_new_grm.argtypes = [ctypes.c_void_p, ctypes.c_float, ctypes.c_char_p]
    lib.vosk_recognizer_set_words.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.vosk_recognizer_accept_waveform.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    lib.vosk_recognizer_result.argtypes = lib.vosk_recognizer_final_result.argtypes = [ctypes.c_void_p]
    lib.vosk_recognizer_result.restype = lib.vosk_recognizer_final_result.restype = ctypes.c_char_p
    lib.vosk_set_log_level(-1)
    self.model = lib.vosk_model_new(str(model).encode())
    if not self.model:
      raise RuntimeError("the speech model can't be read")
    if grammar is None:
      self.handle = lib.vosk_recognizer_new(self.model, SAMPLE_RATE)
    else:
      self.handle = lib.vosk_recognizer_new_grm(self.model, SAMPLE_RATE, json.dumps(grammar).encode())
    if not self.handle:
      raise RuntimeError("the recognizer can't start")
    lib.vosk_recognizer_set_words(self.handle, 1)

  def accept(self, audio: bytes) -> list[Word] | None:
    """16 bit mono sound. The words of an utterance when one has ended."""
    if self.lib.vosk_recognizer_accept_waveform(self.handle, audio, len(audio)) != 1:
      return None
    return self._words(self.lib.vosk_recognizer_result(self.handle))

  def finish(self) -> list[Word]:
    return self._words(self.lib.vosk_recognizer_final_result(self.handle))

  @staticmethod
  def _words(result: bytes) -> list[Word]:
    return [Word(w["word"], w["conf"], w["start"], w["end"]) for w in json.loads(result).get("result", [])]

  def close(self) -> None:
    self.lib.vosk_recognizer_free(self.handle)
    self.lib.vosk_model_free(self.model)


def perform(command: str, params: Params) -> str:
  """Does what was asked, and returns what voiced says about it: the name of a recording, or "how_far"."""
  if command in ("home", "work"):
    if not params.get_bool("NavigationEnabled"):
      return "navigation_off"
    place = destinations.favorites(params).get(command)
    if place is None:
      return f"no_{command}"
    destinations.set_destination(params, place)
    return "going_home" if command == "home" else "going_to_work"
  if command == "cancel":
    if destinations.current(params) is None:
      return "no_route"
    destinations.clear_destination(params)
    return "route_canceled"
  return {"bookmark": "bookmarked", "how_far": "how_far", "mute": "muted", "unmute": "unmuted"}[command]


class Listener:
  def __init__(self, recognizer, params: Params):
    self.recognizer = recognizer
    self.params = params
    self.wake = WakeWord()

  def hear(self, audio: bytes) -> str | None:
    words = self.recognizer.accept(audio)
    if not words:
      return None
    command = self.wake.feed(words)
    if command is None or not features.on(self.params, "WhiskersVoiceCommands"):
      return None
    reply = perform(command, self.params)
    self.params.put("WhiskersVoiceHeard", {"reply": reply, "at": time.monotonic()}, block=True)
    return command


def main():
  os.nice(10)  # nothing that drives waits for this
  params = Params()
  while not (features.on(params, "WhiskersVoiceCommands") and voice_model.installed()):
    time.sleep(2.0)
  listener = Listener(Recognizer(voice_model.library_path(), voice_model.model_path()), params)
  sock = messaging.sub_sock('rawAudioData', timeout=1000)
  while True:
    messages = messaging.drain_sock(sock, wait_for_one=True)
    audio = [m.rawAudioData.data for m in messages if m.rawAudioData.sampleRate == SAMPLE_RATE]
    while sum(len(a) for a in audio) > MAX_BACKLOG * 2 * SAMPLE_RATE:
      audio.pop(0)
    try:
      for chunk in audio:
        listener.hear(chunk)
    except Exception:
      cloudlog.exception("listend failed")
      time.sleep(5.0)


if __name__ == "__main__":
  main()
