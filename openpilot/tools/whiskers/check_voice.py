#!/usr/bin/env python3
"""Checks the recordings of the spoken directions by numbers, and runs a speech recognizer over whole sentences (WhiskersPilot).

  python openpilot/tools/whiskers/check_voice.py            the numbers, and what the recognizer makes of the sentences (downloads it if needed)
  python openpilot/tools/whiskers/check_voice.py a.wav ...  what listend.py would make of recordings (16 kHz mono), with --snr for added car noise

Nobody has listened to the recordings on the device; this is what can be checked without ears.
"""
from __future__ import annotations

import argparse
import difflib
import re
import wave
from pathlib import Path

import numpy as np

from openpilot.common.basedir import BASEDIR
from openpilot.whiskers import voice_model
from openpilot.whiskers.listend import GRAMMAR, SAMPLE_RATE, Recognizer, WakeWord
from openpilot.whiskers.voice_phrases import PHRASES

VOICE_DIR = Path(BASEDIR) / "openpilot/selfdrive/assets/whiskers/voice"
SILENCE_DB = -45.0
# sentences as voiced.py puts them together
SENTENCES = [
  ["in_500_feet", "turn_left"], ["in_quarter_mile", "turn_right"], ["in_2_miles", "exit_right"], ["in_half_mile", "exit_left"],
  ["in_1000_feet", "keep_left"], ["in_200_meters", "bear_right"], ["in_1_kilometer", "ramp_right"], ["turn_left", "then", "turn_right"],
  ["in_300_feet", "at_roundabout", "take_2"], ["at_roundabout", "take_3"], ["in_500_feet", "uturn"], ["in_500_feet", "arrive_left"],
  ["arrived", "destination_right"], ["recalculating"], ["keep_right"], ["merge_left"], ["sharp_left"], ["straight"], ["going_home"],
  ["going_to_work"], ["route_canceled"], ["muted"], ["no_home"], ["n_12", "miles", "to_go", "about", "n_20", "n_5", "minutes"],
]


def read(path: Path) -> tuple[np.ndarray, int]:
  with wave.open(str(path), "rb") as f:
    assert f.getnchannels() == 1 and f.getsampwidth() == 2, path.name
    return np.frombuffer(f.readframes(f.getnframes()), dtype=np.int16) / 32768, f.getframerate()


def measure(path: Path) -> dict[str, float]:
  x, rate = read(path)
  block = rate // 100
  blocks = x[:len(x) // block * block].reshape(-1, block)
  loud = blocks[np.sqrt(np.mean(blocks ** 2, axis=1)) > 10 ** (SILENCE_DB / 20)]
  samples = np.flatnonzero(np.abs(x) > 10 ** (SILENCE_DB / 20))
  return {"rate": rate, "seconds": len(x) / rate, "peak": float(np.abs(x).max()), "db": float(10 * np.log10(np.mean(loud ** 2))),
          "lead": samples[0] / rate, "tail": (len(x) - 1 - samples[-1]) / rate}


def car_noise(n: int, rms: float, seed: int = 0) -> np.ndarray:
  """Low rumble, as in a car."""
  white = np.random.default_rng(seed).standard_normal(n + 200)
  x = np.convolve(white, 0.96 ** np.arange(200), mode="valid")[:n]
  return x / np.sqrt(np.mean(x ** 2)) * rms


def as_microphone(x: np.ndarray, snr: float | None = None, seed: int = 0) -> bytes:
  """16 kHz sound with a moment of quiet around it, and car noise at this signal to noise ratio in dB."""
  x = np.concatenate([np.zeros(SAMPLE_RATE // 2), x, np.zeros(SAMPLE_RATE * 3 // 2)])
  if snr is not None:
    speech = np.sqrt(np.mean(x[np.abs(x) > 0.01] ** 2))
    x = x + car_noise(len(x), speech / 10 ** (snr / 20), seed)
  return (np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes()


def utterances(recognizer: Recognizer, audio: bytes):
  for i in range(0, len(audio), 1600):
    if words := recognizer.accept(audio[i:i + 1600]):
      yield words
  if words := recognizer.finish():
    yield words


def commands_in(recognizer: Recognizer, audio: bytes) -> list[str]:
  wake = WakeWord()
  return [command for words in utterances(recognizer, audio) if (command := wake.feed(words))]


def spoken(clips: list[str]) -> np.ndarray:
  """A sentence at 16 kHz."""
  x = np.concatenate([read(VOICE_DIR / f"{clip}.wav")[0] for clip in clips])
  t = np.arange(len(x) // 3) * 3
  return np.convolve(x, np.ones(3) / 3, mode="same")[t]


def words_of(text: str) -> list[str]:
  text = re.sub("cancel+ed", "canceled", text.lower().replace("u-turn", "u turn"))
  return re.sub(r"[^a-z ]", " ", text).split()


def understood(recognizer: Recognizer) -> list[tuple[str, str, float]]:
  """(what was said, what a recognizer with a full vocabulary heard, the share of words that are right) for each sentence."""
  result = []
  for clips in SENTENCES:
    said = " ".join(PHRASES[c] for c in clips)
    heard = " ".join(w.word for words in utterances(recognizer, as_microphone(spoken(clips))) for w in words)
    expected, got = words_of(said), words_of(heard)
    matched = sum(block.size for block in difflib.SequenceMatcher(a=expected, b=got).get_matching_blocks())
    result.append((said, heard, matched / max(len(expected), len(got))))
  return result


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("wavs", type=Path, nargs="*")
  parser.add_argument("--snr", type=float, help="add car noise, in dB below the speech")
  args = parser.parse_args()
  if not voice_model.installed():
    voice_model.download()
  if args.wavs:
    recognizer = Recognizer(voice_model.library_path(), voice_model.model_path(), GRAMMAR)
    for path in args.wavs:
      x, rate = read(path)
      assert rate == SAMPLE_RATE, f"{path.name}: {SAMPLE_RATE} Hz is needed"
      print(path.name, commands_in(recognizer, as_microphone(x, args.snr)) or "nothing")
    return
  stats = {path.stem: measure(path) for path in sorted(VOICE_DIR.glob("*.wav"))}
  size = sum(p.stat().st_size for p in VOICE_DIR.glob("*.wav"))
  print(f"{len(stats)} recordings, {size / 1e6:.1f} MB, {sum(s['seconds'] for s in stats.values()):.0f} s")
  for key in ("seconds", "peak", "db", "lead", "tail"):
    values = [s[key] for name, s in stats.items() if name != "heard"]
    print(f"{key:8} {min(values):8.3f} to {max(values):8.3f}")
  results = understood(Recognizer(voice_model.library_path(), voice_model.model_path(), None))
  for said, heard, share in results:
    print(f"{share:4.0%}  {said!r} -> {heard!r}")
  print(f"words right: {sum(r[2] for r in results) / len(results):.0%}")


if __name__ == "__main__":
  main()
