"""How far the simulator can be believed: the same stretches of road, once as WhiskersPilot really drove them and once simulated.

A stretch counts where WhiskersPilot had both the wheel and the pedals and nobody touched either. The simulation starts with the same speed and place,
sees the same road, and decides for itself from there. What is left between the two is the simulator's error, plus whatever changed in the software since
the drive.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from openpilot.tools.whiskers.worldsim.judge import Row, _r, _runs
from openpilot.tools.whiskers.worldsim.recorded import FPS, Recording, _runs as runs_of_minutes, drives_in
from openpilot.tools.whiskers.worldsim.scenario import MPH, Scenario, make


def alone(rec: Recording) -> np.ndarray:
  """Where WhiskersPilot drove by itself."""
  r = rec.rows
  touched = (r["gas"] > 0) | (r["brake"] > 0) | (r["steer_pressed"] > 0)
  return (r["long_on"] > 0) & (r["lat_on"] > 0) & ~touched & (r["signal"] == 0)


def stretches(data: Path, cache: Path | None, seconds: float, drive: str = "", every: float = 0.0) -> list[Scenario]:
  out = []
  for name, minutes in drives_in(data).items():
    if not name.startswith(drive):
      continue
    for some in runs_of_minutes(minutes):
      try:
        rec = Recording(data, name, some, cache)
      except (ValueError, OSError):
        continue
      n = round(seconds * FPS)
      for a, b in _runs(alone(rec) & (rec.v > 3)):
        a = max(a, 110)
        while b - a >= n:
          minute, second = int(rec.minute[a]), float(rec.rows["frame"][a]) / FPS
          out.append(make(name=f"as driven {name[:8]} {minute}:{second:04.1f}", drive=name[:8], at=minute * 60 + second, seconds=seconds))
          a += n + round(every * FPS)
  return out


def against(rec: Recording, start: int, rows: list[Row]) -> dict:
  """A run beside the recording of the same time."""
  n = min(len(rows), len(rec) - start)
  if n < 20:
    return {}
  v, w = np.array([r.v for r in rows[:n]]), rec.v[start:start + n]
  sideways = np.array([r.off_right for r in rows[:n]])
  went = np.array([r.s for r in rows[:n]])
  same = went - went[0] - (rec.s[start:start + n] - rec.s[start])
  model, real = np.array([r.target for r in rows[:n]]), np.gradient(w, 1 / FPS)
  real = np.convolve(np.pad(real, 5, mode="edge"), np.ones(11) / 11, "valid")
  shared = alone(rec)[start:start + n]
  return {"alone_share": _r(float(shared.mean())), "speed_off_mean_mph": _r(float(np.abs(v - w).mean()) / MPH),
          "speed_off_most_mph": _r(float(np.abs(v - w).max()) / MPH), "along_off_end_m": _r(float(same[-1])), "along_off_most_m": _r(float(np.abs(same).max())),
          "sideways_off_mean_m": _r(float(np.abs(sideways).mean())),
          "sideways_off_most_m": _r(float(np.abs(sideways).max())), "accel_off_mean": _r(float(np.abs(model - real).mean()))}


def summary(results: list[dict]) -> str:
  some = [r["metrics"]["recording"] for r in results if r["metrics"].get("recording")]
  if not some:
    return "nothing to compare"
  def middle(key):
    values = np.array([abs(s[key]) for s in some if s[key] is not None and math.isfinite(s[key])])
    return f"{np.median(values):.2f} (90% under {np.percentile(values, 90):.2f})"
  return "\n".join([f"{len(some)} stretches that WhiskersPilot drove alone, simulated from the same start. Median of each:",
                    f"  speed differs by        {middle('speed_off_mean_mph')} mph on average",
                    f"  at the end it is        {middle('along_off_end_m')} m ahead or behind",
                    f"  beside the real path    {middle('sideways_off_mean_m')} m on average, {middle('sideways_off_most_m')} m at most",
                    f"  acceleration differs by {middle('accel_off_mean')} m/s² on average"])
