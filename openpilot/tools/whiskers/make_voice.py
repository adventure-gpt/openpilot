#!/usr/bin/env python3
"""Makes the recordings of the spoken directions with Piper, on the PC (WhiskersPilot). Nothing is synthesized on the 3X.

  python -m venv venv && venv/bin/pip install piper-tts==1.9.2 numpy        # its own environment: Piper is GPL, and only its sound files go in the fork
  venv/bin/python openpilot/tools/whiskers/make_voice.py --models <an empty folder> [--out openpilot/selfdrive/assets/whiskers/voice]

The voice is en_US-ljspeech-high from rhasspy/piper-voices: trained from scratch on the LJ Speech dataset (https://keithito.com/LJ-Speech-Dataset/),
which is in the public domain. The model is pinned by its hash and made without noise, so the same versions give the same files.
--test-phrases makes the recordings the voice command tests use, with other public domain voices (norman, kristin, bryce; same source).
"""
from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
import tempfile
import urllib.request
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).parents[3]
sys.path.insert(0, str(ROOT))
from openpilot.whiskers.voice_phrases import PHRASES, TONES

BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US"
VOICES = {
  "ljspeech-high": "5d4f08ba6a2a48c44592eed3ce56bf85e9de3dd4e20df90541ae68a8310c029a",
  "norman-medium": "b9739443232a80a59c7d18810dd856899bf16a7964725f5ab81ea49b1351cb71",
  "kristin-medium": "5849957f929cbf720c258f8458692d6103fff2f0e3d3b19c8259474bb06a18d4",
  "bryce-medium": "dc9caa6c313199ffb5ac698b6e542fa6cba388aeaf2731e25262e33b9810aef1",
}
RATE = 48000
TARGET_DB = -17.0       # of the parts that aren't silent, all clips the same
PEAK = 10 ** (-1 / 20)  # -1 dBFS
SILENCE_DB = -45.0
LENGTH = 0.85           # a little brisker than the voice's own pace
PAD = 0.03              # s of quiet kept at each end
FADE = 0.008

# what the tests of listend.py say, per voice: (file, text)
TEST_PHRASES = [("home", "Whiskers, take me home."), ("work", "Whiskers, take me to work."), ("cancel", "Whiskers, cancel the route."),
                ("bookmark", "Whiskers, bookmark this."), ("how_far", "Whiskers, how far?"), ("mute", "Whiskers, mute directions."),
                ("unmute", "Whiskers, directions on."), ("no_wake", "Take me home."), ("talk", "My cat's whiskers are very long today."),
                ("talk2", "I will take you home after work, and then we can cancel the other plan."),
                ("talk3", "How far is it to the next town? Turn the music down, please."),
                ("talk4", "I think Whiskers is a good name for a cat."),
                ("talk5", "He said whiskers would never take me home from there.")]
TEST_VOICES = ("norman-medium", "kristin-medium", "bryce-medium")


def model(folder: Path, name: str) -> Path:
  path = folder / f"en_US-{name}.onnx"
  quality_of = name.rsplit("-", maxsplit=1)
  for target in (path, path.with_suffix(".onnx.json")):
    if not target.exists():
      urllib.request.urlretrieve(f"{BASE}/{quality_of[0]}/{quality_of[1]}/{target.name}", target)
  digest = hashlib.sha256(path.read_bytes()).hexdigest()
  if digest != VOICES[name]:
    raise SystemExit(f"{path.name}: hash {digest}, expected {VOICES[name]}")
  return path


def speak(voice: Path, text: str, out: Path, length: float = 1.0) -> tuple[np.ndarray, int]:
  subprocess.run([sys.executable, "-m", "piper", "-m", str(voice), "-f", str(out), "--noise-scale", "0", "--noise-w-scale", "0",
                  "--length-scale", str(length), "--", text], check=True, capture_output=True, cwd=out.parent)
  with wave.open(str(out), "rb") as f:
    return np.frombuffer(f.readframes(f.getnframes()), dtype=np.int16).astype(np.float64) / 32768, f.getframerate()


def resample(x: np.ndarray, rate: int, new_rate: int, taps: int = 32) -> np.ndarray:
  """Windowed sinc."""  # codespell:ignore sinc
  t = np.arange(int(len(x) * new_rate / rate)) * rate / new_rate
  base = np.floor(t).astype(np.int64)
  cutoff = min(1.0, new_rate / rate) * 0.95
  out = np.zeros(len(t))
  padded = np.pad(x, (taps, taps))
  for k in range(-taps // 2 + 1, taps // 2 + 1):
    d = t - (base + k)
    window = 0.5 + 0.5 * np.cos(np.pi * d / (taps / 2))
    out += padded[base + k + taps] * cutoff * np.sinc(cutoff * d) * window  # codespell:ignore sinc
  return out


def active(x: np.ndarray) -> np.ndarray:
  """The 10 ms blocks that aren't silent."""
  block = RATE // 100
  blocks = x[:len(x) // block * block].reshape(-1, block)
  return blocks[np.sqrt(np.mean(blocks ** 2, axis=1)) > 10 ** (SILENCE_DB / 20)]


def trim(x: np.ndarray) -> np.ndarray:
  loud = np.flatnonzero(np.abs(x) > 10 ** (SILENCE_DB / 20))
  pad = int(PAD * RATE)
  x = x[max(loud[0] - pad, 0):loud[-1] + pad]
  fade = np.linspace(0, 1, int(FADE * RATE))
  x[:len(fade)] *= fade
  x[-len(fade):] *= fade[::-1]
  return x


def level(x: np.ndarray) -> np.ndarray:
  """To TARGET_DB, with a soft limit for the few peaks above PEAK."""
  x = x * 10 ** (TARGET_DB / 20) / np.sqrt(np.mean(active(x) ** 2))
  knee = 0.7 * PEAK
  over = np.abs(x) > knee
  x[over] = np.sign(x[over]) * (knee + (PEAK - knee) * np.tanh((np.abs(x[over]) - knee) / (PEAK - knee)))
  return x


def heard_tone() -> np.ndarray:
  """Two short rising notes, nothing like an alert."""
  def note(hz: float) -> np.ndarray:
    t = np.arange(int(0.09 * RATE)) / RATE
    return np.sin(2 * np.pi * hz * t) * np.minimum(1, np.minimum(t, t[-1] - t) / 0.015)
  return np.concatenate([note(660), np.zeros(int(0.03 * RATE)), note(880)]) * 0.25


def write(path: Path, x: np.ndarray, rate: int = RATE) -> None:
  with wave.open(str(path), "wb") as f:
    f.setnchannels(1)
    f.setsampwidth(2)
    f.setframerate(rate)
    f.writeframes(np.round(np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--models", type=Path, required=True, help="where the voice models are downloaded to")
  parser.add_argument("--out", type=Path, default=ROOT / "openpilot/selfdrive/assets/whiskers/voice")
  parser.add_argument("--only", nargs="+", help="make only these recordings again")
  parser.add_argument("--test-phrases", type=Path, help="make the recordings for the tests here instead")
  args = parser.parse_args()
  args.models.mkdir(parents=True, exist_ok=True)

  with tempfile.TemporaryDirectory() as temp:
    wav = Path(temp) / "out.wav"
    if args.test_phrases:
      args.test_phrases.mkdir(parents=True, exist_ok=True)
      for name in TEST_VOICES:
        voice = model(args.models, name)
        for file, text in TEST_PHRASES:
          x, rate = speak(voice, text, wav)
          x = resample(x, rate, 16000)  # as micd hears it
          write(args.test_phrases / f"{file}__{name.split('-')[0]}.wav", x * 0.6 / max(np.abs(x).max(), 1e-3), 16000)
      return
    voice = model(args.models, "ljspeech-high")
    args.out.mkdir(parents=True, exist_ok=True)
    for name, text in PHRASES.items():
      if args.only and name not in args.only:
        continue
      x, rate = speak(voice, text, wav, LENGTH)
      write(args.out / f"{name}.wav", level(trim(resample(x, rate, RATE))))
    for name in TONES:
      write(args.out / f"{name}.wav", heard_tone())
  files = sorted(args.out.glob("*.wav"))
  print(f"{len(files)} files, {sum(f.stat().st_size for f in files) / 1e6:.1f} MB")


if __name__ == "__main__":
  main()
