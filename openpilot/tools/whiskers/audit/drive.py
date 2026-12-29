"""One drive from full.py's files, as columns. T counts from the start of the recording, so 754.3 is 12:34.3 in the video."""

import glob
import json
import os

import numpy as np

MPH = 2.23694
FT = 3.28084


def clock(t):
  return f"{int(t // 60)}:{t % 60:04.1f}"


def runs(mask, least=1, gap=0):
  """(first, one past the last) of each stretch of True; stretches up to gap apart count as one"""
  mask = np.asarray(mask, bool)
  edge = np.flatnonzero(np.diff(np.concatenate(([0], mask.view(np.int8), [0]))))
  out = []
  for a, b in zip(edge[::2], edge[1::2], strict=True):
    if out and a - out[-1][1] <= gap:
      out[-1][1] = b
    else:
      out.append([a, b])
  return [(int(a), int(b)) for a, b in out if b - a >= least]


class Drive:
  def __init__(self, folder):
    files = sorted(glob.glob(os.path.join(folder, "*.npz")), key=lambda f: int(f[:-4].rsplit("--", 1)[1]))
    assert files, folder
    self.folder, self.name = folder, os.path.basename(files[0])[:20]
    parts = [np.load(f, allow_pickle=True) for f in files]
    whole = [i for i, p in enumerate(parts) if len(p["R"]) and len(p["C"])]  # a minute can end before the first picture
    assert whole, "no pictures in " + folder
    parts, files = [parts[i] for i in whole], [files[i] for i in whole]
    self.files = files
    self.minutes = [int(f[:-4].rsplit("--", 1)[1]) for f in files]
    names, cnames = [str(n) for n in parts[0]["R_names"]], [str(n) for n in parts[0]["C_names"]]
    R = [p["R"] for p in parts]
    T = []
    for k, r in zip(self.minutes, R, strict=True):
      T.append((60.0 * (k + 1) - (len(r) - np.arange(len(r))) * 0.05) if k == 0 else 60.0 * k + np.arange(len(r)) * 0.05)
    self.T, R = np.concatenate(T), np.concatenate(R)
    self.c = {n: R[:, i] for i, n in enumerate(names)}
    C = np.concatenate([p["C"] for p in parts])
    self.C = {n: C[:, i] for i, n in enumerate(cnames)}
    self.C["T"] = np.interp(self.C["t"], self.c["t"], self.T)
    self.plan, self.mpc, self.lines = (np.concatenate([p[n] for p in parts]) for n in ("plan", "mpc", "lines"))
    self.notes = [(float(np.interp(t, self.c["t"], self.T)), kind, text) for p in parts for t, kind, text in p["notes"]]
    self.info = next((p["info"][0] for p in parts if p["info"][0].get("commit")), {})
    self.clean()

  def __getattr__(self, name):
    c = self.__dict__.get("c", {})
    if name in c:
      return c[name]
    raise AttributeError(name)

  def on(self, name):
    return self.c[name] > 0.5

  def clean(self):
    a_long = np.interp(self.t, self.C["t"], self.C["a"])
    self.c["accel"] = a_long
    self.c["auto"] = (self.on("long_on") & ~self.on("gas") & ~self.on("brake")).astype(float)
    d = np.where(self.on("r1_on"), self.r1_d, np.nan)
    self.c["gap_s"] = np.where(self.v > 2.0, d / np.maximum(self.v, 0.1), np.nan)
    self.c["dist"] = np.concatenate(([0.0], np.cumsum(self.v[:-1] * 0.05)))

  def at(self, t):
    return int(np.clip(np.searchsorted(self.T, t), 0, len(self.T) - 1))

  def map_notes(self):
    return [(t, json.loads(x)) for t, k, x in self.notes if k == "map"]
