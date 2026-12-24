"""The simplest possible driver for HUGSIM's closed loop: straight ahead at a steady speed.

HUGSIM's closed_loop.py hands each camera picture to a driving program through a named pipe and reads back a path. Ours ignores the pictures,
which is enough to show that a scene renders and drives on this computer (IDEAS.md idea 45, the first cheap test). Run by HUGSIM's own Python:
  python hugsim_client.py <output folder>
"""
import os
import pickle
import sys
import time


def path(speed: float = 4.0, points: int = 6, step: float = 0.5):
  """Waypoints every half second, x to the right and y forward, as HUGSIM's planners give them."""
  import numpy as np
  return np.array([[0.0, speed * step * (i + 1)] for i in range(points)])


def drive(folder: str, speed: float = 4.0) -> int:
  """Answer until HUGSIM says it is done. Returns how many pictures came."""
  obs, plan = os.path.join(folder, "obs_pipe"), os.path.join(folder, "plan_pipe")
  for _ in range(600):
    if os.path.exists(obs) and os.path.exists(plan):
      break
    time.sleep(1)
  count = 0
  while True:
    with open(obs, "rb") as f:
      data = pickle.loads(f.read())  # from HUGSIM, which runs on this computer
    if isinstance(data, str) and data == "Done":
      return count
    count += 1
    with open(plan, "wb") as f:
      f.write(pickle.dumps(path(speed)))


if __name__ == "__main__":
  print(f"{drive(sys.argv[1])} pictures")
