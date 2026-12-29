"""Real approaches to standing cars, played faster than they were driven: every second picture of an approach at 27 mph looks like one at 54.

This asks one thing with real pictures that no generated road can answer: from where the driving model sees a standing car, and for how fast it takes it.
The car isn't simulated here. What moves faster is everything in the picture, so this is only for approaches where nothing else moves much."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from openpilot.tools.whiskers.worldsim.recorded import FPS, Recording, RecordedWorld, drives_in
from openpilot.tools.whiskers.worldsim.scenario import MPH
from openpilot.tools.whiskers.worldsim.space import MODEL_VIEWS, model_input

FAR, NEAR = 38.0, 16.0      # m; first seen from beyond FAR, and followed until NEAR
SPEED = 8.0                 # m/s when first seen
SLOW = 4.5                  # m/s; what the model took it for at most when it was driven: a car that stands or nearly does
MOVES = 5.0                 # m; a car that moves more than this in the second half of the approach didn't stand
BEFORE = 6.0                # s of pictures before that, for the model's memory
DISTANCES = (90, 80, 70, 60, 50, 40, 30, 20)
ACTION_T = (0.45, 0.45)


def approaches(s: np.ndarray, v: np.ndarray, prob: np.ndarray, x: np.ndarray, lead_v: np.ndarray) -> list[tuple[int, int, float]]:
  """(row where it is first seen, row where it is near, where along the road it stands) for every standing car that the drive came up to."""
  out, k = [], 0
  while k < len(s) - 40:
    if not (prob[k] > 0.5 and x[k] > FAR and v[k] > SPEED and lead_v[k] < SLOW):
      k += 1
      continue
    near = np.flatnonzero((x[k:k + 15 * FPS] < NEAR) & (prob[k:k + 15 * FPS] > 0.5))
    if not len(near):
      k += FPS
      continue
    last = k + int(near[0])
    place = s[k:last + 1] + x[k:last + 1]
    stands = float(np.median(place[-10:]))
    if abs(stands - np.median(place[len(place) // 2:][:10])) < MOVES:
      out.append((k, last, stands))
    k = last + 1
  return out


def play(rec: Recording, model, first: int, last: int, stands: float, step: int) -> np.ndarray:
  """Every step-th picture: (how far away the car really is, how sure the model is, the distance and the speed it reports, how fast the pictures go by)."""
  model.reset()
  begin = max(first - round(BEFORE * FPS) * step, 0)
  world, out = RecordedWorld(rec, begin), []
  try:
    for j in range(begin, last, step):
      world.j = j
      pose = rec.pose(j)
      outputs = model.step(np.stack([model_input(world.look(view, pose)) for view in MODEL_VIEWS]), ACTION_T)
      lead = outputs["lead"][0]
      out.append((stands - rec.s[j], float(np.asarray(outputs["lead_prob"]).ravel()[0]), lead[0, 0, 0], lead[0, 0, 2], rec.v[j] * step))
  finally:
    world.close()
  return np.array(out)


def at_distances(played: np.ndarray) -> dict[int, np.ndarray]:
  """The mean of the five pictures around each distance."""
  out = {}
  for d in DISTANCES:
    i = int(np.argmin(np.abs(played[:, 0] - d)))
    if abs(played[i, 0] - d) < 3:
      out[d] = played[max(i - 2, 0):i + 3].mean(axis=0)
  return out


def main(data: Path, cache: Path, drive: str, model, steps: tuple[int, ...] = (1, 2)) -> int:
  found = 0
  for name, minutes in drives_in(data).items():
    if not name.startswith(drive):
      continue
    for run in np.split(np.array(minutes), np.flatnonzero(np.diff(minutes) != 1) + 1):
      rec = Recording(data, name, [int(m) for m in run], cache)
      r = rec.rows
      for first, last, stands in approaches(rec.s, rec.v, r["lead_p"], r["lead_x"], r["lead_v"]):
        found += 1
        print(f"\n{name[:8]} {rec.minute[first]}:{r['frame'][first] / FPS:04.1f}, first seen from {r['lead_x'][first]:.0f} m at {rec.v[first] / MPH:.0f} mph")
        print("  how fast the model takes the standing car to be, in m/s (- where it doesn't report one)")
        print("  " + "".join(f"{d:>7} m" for d in DISTANCES))
        for step in steps:
          seen = at_distances(play(rec, model, first, last, stands, step))
          cells = [f"{seen[d][3]:9.1f}" if d in seen and seen[d][1] > 0.5 else f"{'-' if d in seen else '':>9}" for d in DISTANCES]
          print("  " + "".join(cells) + f"   x{step}, {step * rec.v[first] / MPH:.0f} mph", flush=True)
  if not found:
    print("no approach to a standing car on these drives")
  return 0
