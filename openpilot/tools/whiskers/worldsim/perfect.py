"""A driving model with perfect sight, for asking whose fault something was.

It knows where the lane and the things in the way are, and steers for the lane's middle. It has no opinion about speed, so nothing slows down for a bend
or a stop unless another part of the software does it of its own accord. A run with it shows what the rest of the software (following, lane changes,
limits, slowing by the map) does with faultless input: a crash with the car ahead that also happens here isn't the driving model's fault. It needs no
pictures, model or graphics card, and runs faster than real time.
"""
from __future__ import annotations

import math

import numpy as np

from openpilot.cereal import log
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.modeld.constants import ModelConstants as M
from openpilot.selfdrive.modeld.constants import Plan
from openpilot.tools.whiskers.worldsim.judge import FRONT

NO_OPINION = 2.0     # m/s^2: anything else asks for less
CHANGE = 5.0         # s for a lane change
META = 55


class PerfectSight:
  inputs = {"desire": ((1, M.DESIRE_LEN), np.float32)}
  metadata: dict = {}

  def reset(self) -> None:
    self.change: tuple[int, float] | None = None  # (-1 left or 1 right, when)
    self.lane = 0
    self.view: dict = {}
    self.lead: tuple[str, float] = ("", 0.0)  # what was ahead a moment ago, and its speed: how hard it brakes shows from that

  def sees(self, scene, pose, s: float, d: float, v: float, t: float) -> None:
    """What is there, as the runner knows it."""
    self.view = {"scene": scene, "pose": pose, "s": s, "d": d, "v": v, "t": t}

  def step(self, _images, _action_t, _traffic=(1., 0.), desire: np.ndarray | None = None, **_more) -> dict[str, np.ndarray]:
    see = self.view
    scene, pose, s, v, t = see["scene"], see["pose"], see["s"], see["v"], see["t"]
    track, x = scene.track, np.array(M.X_IDXS)
    out = {"plan_stds": np.full((1, M.IDX_N, 15), 0.1), "lane_lines_stds": np.full((1, 4, M.IDX_N, 2), 0.05),
           "road_edges_stds": np.full((1, 2, M.IDX_N, 2), 0.2), "lead_stds": np.full((1, 3, len(M.LEAD_T_IDXS), 4), 0.2),
           "meta": np.zeros((1, META)), "desire_pred": np.zeros((1, 4, M.DESIRE_LEN)), "desire_state": np.zeros((1, M.DESIRE_LEN))}

    wanted = self._lateral(desire, t, out["desire_state"]) * scene.width(s)
    # the lane's middle ahead, from the car
    along = np.arange(s - 5.0, s + 210.0, 1.0)
    middle = pose.to_local(track.at(along, wanted))
    look = max(1.3 * v, 7.0)
    k = min(int(np.searchsorted(middle[:, 0], look)), len(middle) - 1)
    forward, right = middle[k]
    curvature = 2 * right / max(forward ** 2 + right ** 2, 1.0)

    times = np.array(M.T_IDXS)
    # the plan's bends are the lane's, after a second and a half of getting there: rules that slow down for a bend look for it here
    headings = np.unwrap(np.arctan2(*np.gradient(middle, axis=0).T[::-1]))
    bends = np.convolve(np.pad(np.gradient(headings), 5, mode="edge"), np.full(11, 1 / 11), mode="valid")
    settled = np.interp(times, [0.5, 1.5], [0.0, 1.0])
    turns = (1 - settled) * curvature + settled * np.interp(v * times, along - s, bends)
    plan = np.zeros((1, M.IDX_N, 15))
    nothing = np.zeros(len(times))

    def fill(what, *columns):
      plan[0, :, what] = np.stack(columns, axis=1)
    x_there, y_there = (np.interp(v * times, along - s, middle[:, i]) for i in (0, 1))
    fill(Plan.POSITION, x_there - x_there[0], y_there * np.minimum(times / 2.0, 1.0), nothing + 1.22)
    fill(Plan.VELOCITY, nothing + v, nothing, nothing)
    fill(Plan.ORIENTATION_RATE, nothing, nothing, turns * v)
    fill(Plan.T_FROM_CURRENT_EULER, nothing, nothing, np.concatenate(([0.0], np.cumsum((turns[1:] + turns[:-1]) / 2 * v * np.diff(times)))))
    out["plan"], out["action"] = plan, np.array([[curvature * max(v, 2.5) ** 2, NO_OPINION]])

    left, right_side = track.lines(s)
    lines, edges = np.zeros((1, 4, M.IDX_N, 2)), np.zeros((1, 2, M.IDX_N, 2))
    width, base = left + right_side, wanted if self.change is None else 0.0
    here = round(base / max(width, 1.0)) * width
    for i, side in enumerate((-left - width, -left, right_side, right_side + width)):
      local = pose.to_local(track.at(along, here + side))
      lines[0, i] = np.stack((np.interp(x, local[:, 0], local[:, 1]), np.full(M.IDX_N, 1.22)), axis=1)
    ramp, outer = getattr(scene.world, "ramp", None), right_side + width * track.lanes_right + 1
    if ramp is not None:  # with grass between, the edge is still ours
      outer = outer + np.where(ramp.there(along) & (ramp.inner(along) < 2.0), ramp.outer(along), 0.0)
    for i, side in enumerate((-left - width * (track.lanes_left + track.oncoming) - 1, outer)):
      local = pose.to_local(track.at(along, side))
      edges[0, i] = np.stack((np.interp(x, local[:, 0], local[:, 1]), np.full(M.IDX_N, 1.22)), axis=1)
    known = 0.95 if track.lines_known(s) else 0.1
    out["lane_lines"], out["road_edges"] = lines, edges
    out["lane_lines_prob"] = np.array([[0, 0.3, 0, known, 0, known, 0, 0.3]])

    gap, speed, name = scene.nearest(s, see["d"], v)
    lead, seconds = np.zeros((1, 3, len(M.LEAD_T_IDXS), 4)), np.array(M.LEAD_T_IDXS)
    there = math.isfinite(gap) and gap < 130
    distance, speed = (gap + FRONT, speed) if there else (150.0, v)
    gaining = (speed - self.lead[1]) / DT_MDL if there and self.lead[0] == name else 0.0
    self.lead = (name, speed) if there else ("", 0.0)
    speeds = np.maximum(speed + gaining * seconds, 0.0)
    went = np.concatenate(([0.0], np.cumsum((speeds[1:] + speeds[:-1]) / 2 * np.diff(seconds))))
    lead[0, :] = np.stack((distance + went, np.zeros(len(seconds)), speeds, np.where(speeds > 0, gaining, 0.0)), axis=1)
    out["lead"], out["lead_prob"] = lead, np.full((1, 3), 0.99 if there else 0.0)
    return out

  def _lateral(self, desire: np.ndarray | None, t: float, state: np.ndarray) -> float:
    """The lane to be in, counted from the first one, with a lane change under way in between."""
    sides = {int(log.Desire.laneChangeLeft): -1, int(log.Desire.laneChangeRight): 1}
    if desire is not None and self.change is None:
      for index, side in sides.items():
        if np.asarray(desire).reshape(-1)[index] > 0.5:
          self.change = side, t
    state[0, 0] = 1.0
    if self.change is None:
      return float(self.lane)
    side, since = self.change
    done = float(np.clip((t - since) / CHANGE, 0, 1))
    state[0, next(i for i, v in sides.items() if v == side)] = 1.0 if done < 0.8 else (1 - done) / 0.2
    state[0, 0] = 1 - state[0].sum() + state[0, 0]
    if done >= 1:
      self.lane, self.change = self.lane + side, None
      return float(self.lane)
    return self.lane + side * (3 * done ** 2 - 2 * done ** 3)
