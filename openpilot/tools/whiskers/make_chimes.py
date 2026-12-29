#!/usr/bin/env python3
"""Makes the Soft engage and disengage chimes from scratch, and measures them beside the usual ones (WhiskersPilot). Needs only numpy.

  python openpilot/tools/whiskers/make_chimes.py            writes openpilot/selfdrive/assets/whiskers/chimes/*.wav
  python openpilot/tools/whiskers/make_chimes.py --check    only measures the files that are there

Two notes a fifth apart, E5 and B5: up for on, and down again for off, where it comes to rest. Each note is a few sine waves like those of a wooden
bar struck with a soft mallet, and the first rings on under the second. Nothing is sampled: the sounds are the numbers below.
"""
from __future__ import annotations

import argparse
import wave
from pathlib import Path

import numpy as np

ASSETS = Path(__file__).parents[2] / "selfdrive/assets"
OUT = ASSETS / "whiskers/chimes"
USUAL = ASSETS / "sounds"
RATE = 48000              # soundd takes nothing else: 48 kHz, mono, 16 bit

E5, B5 = 659.26, 987.77   # Hz. The 3X's small speaker has little below 500
CHIMES = {                # name: (start in s, Hz, level) of each note
  "soft_engage": ((0.0, E5, 0.8), (0.15, B5, 1.0)),
  "soft_disengage": ((0.0, B5, 0.9), (0.15, E5, 1.0)),
}
PARTIALS = (              # times the note's pitch, level, s to fall to a third
  (1.0, 1.00, 0.170),
  (2.0, 0.20, 0.090),
  (3.0, 0.05, 0.050),
  (4.0, 0.05, 0.030),     # the touch of the mallet, gone at once
)
ATTACK = 0.045            # s, slower than the usual ones, see attack() below: 25 ms and 16 ms
SECONDS = 0.95
FADE = 0.12               # s at the end, to exactly nothing
LOUDNESS = -16.5          # dB(A) of the loudest 125 ms. The usual ones have -11.0 and -11.6


def note(hz: float) -> np.ndarray:
  t = np.arange(round(SECONDS * RATE)) / RATE
  tone = sum(level * np.sin(2 * np.pi * hz * times * t) * np.exp(-t / fall) for times, level, fall in PARTIALS)
  return tone * (0.5 - 0.5 * np.cos(np.pi * np.minimum(t / ATTACK, 1)))


def a_weighted(x: np.ndarray, rate: int = RATE) -> np.ndarray:
  """As loud as the ear takes each pitch, IEC 61672."""
  f2 = np.maximum(np.fft.rfftfreq(len(x), 1 / rate), 1e-3) ** 2
  weights = 1.2589 * 12194 ** 2 * f2 ** 2 / ((f2 + 20.6 ** 2) * np.sqrt((f2 + 107.7 ** 2) * (f2 + 737.9 ** 2)) * (f2 + 12194 ** 2))
  return np.fft.irfft(np.fft.rfft(x) * weights, len(x))


def loudness(x: np.ndarray, rate: int = RATE) -> float:
  """dB(A) below full scale, of the loudest 125 ms."""
  n = rate // 8
  total = np.cumsum(np.concatenate([[0.0], a_weighted(x, rate) ** 2]))
  return float(10 * np.log10(np.max(total[n:] - total[:-n]) / n))


def chime(name: str) -> np.ndarray:
  """The samples as they are in the file."""
  x = np.zeros(round(SECONDS * RATE))
  for start, hz, level in CHIMES[name]:
    first = round(start * RATE)
    x[first:] += level * note(hz)[:len(x) - first]
  fade = round(FADE * RATE)
  x[-fade:] *= 0.5 + 0.5 * np.cos(np.pi * np.arange(1, fade + 1) / fade)
  x *= 10 ** ((LOUDNESS - loudness(x)) / 20)
  assert np.abs(x).max() < 0.7, "too close to clipping"
  return np.round(x * 32767).astype(np.int16)


def read(path: Path) -> tuple[np.ndarray, int]:
  with wave.open(str(path), "rb") as f:
    if (f.getnchannels(), f.getsampwidth()) != (1, 2):
      raise ValueError(f"{path.name}: not mono with 16 bit")
    return np.frombuffer(f.readframes(f.getnframes()), dtype=np.int16) / 32768, f.getframerate()


def write(path: Path, samples: np.ndarray) -> None:
  with wave.open(str(path), "wb") as f:
    f.setnchannels(1)
    f.setsampwidth(2)
    f.setframerate(RATE)
    f.writeframes(samples.astype("<i2").tobytes())


def pitch(x: np.ndarray, rate: int, start: float, seconds: float = 0.1) -> float:
  """The strongest pitch in this part, Hz."""
  part = x[round(start * rate):round((start + seconds) * rate)]
  size = 1 << 18
  return float(np.argmax(np.abs(np.fft.rfft(part * np.hanning(len(part)), size))) * rate / size)


def attack(x: np.ndarray, rate: int) -> float:
  """s from the first sound to 70% of the first note's height."""
  size = np.abs(x[:round(0.12 * rate)])
  return float((np.argmax(size > 0.7 * size.max()) - np.argmax(size > 0.01 * size.max())) / rate)


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--check", action="store_true", help="only measure")
  args = parser.parse_args()
  if not args.check:
    OUT.mkdir(parents=True, exist_ok=True)
    for name in CHIMES:
      write(OUT / f"{name}.wav", chime(name))
  print(f"{'':16}{'seconds':>8}{'peak':>7}{'dB(A)':>7}{'attack':>8}   notes")
  for path in [*sorted(OUT.glob("*.wav")), USUAL / "engage.wav", USUAL / "disengage.wav"]:
    try:
      x, rate = read(path)
    except wave.Error:
      print(f"{path.stem:16}not here, only its LFS pointer")
      continue
    notes = f"{pitch(x, rate, 0.02):.0f}, then {pitch(x, rate, 0.25):.0f} Hz"
    print(f"{path.stem:16}{len(x) / rate:8.2f}{np.abs(x).max():7.3f}{loudness(x, rate):7.1f}{attack(x, rate) * 1000:5.1f} ms   {notes}")


if __name__ == "__main__":
  main()
