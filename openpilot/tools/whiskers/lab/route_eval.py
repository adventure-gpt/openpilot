#!/usr/bin/env python3
"""Does a route-conditioned model follow the route at real intersections?

For each real turn (find_turns.py), the model sees the same recorded video under different routes, rendered from the
real road map by the production renderer with the production maneuver vector:

  none      no route
  correct   the route the driver took
  mirrored  the opposite turn, onto a road that exists on the map
  straight  straight across, onto a road that exists on the map

and its plan is compared with the driven path, before and at the start of the turn. A model that follows routes
turns the way the route says; one that only reads the scene plans the same thing every time. Open loop: the car
never moves differently, so this measures intent, not closed-loop behavior.

  WHISKERS_LAB=... python -m openpilot.tools.whiskers.lab.route_eval --turns 40
Results on comma5k are confidential under its license: they are written to $WHISKERS_LAB/results, keep them there.
"""
import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from openpilot.common.basedir import BASEDIR
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.selfdrive.navigation.odin import encode_nav_instruction
from openpilot.selfdrive.navigation.pmtiles import PMTiles
from openpilot.selfdrive.navigation.renderer import MapRenderer, mercator, project
from openpilot.selfdrive.navigation.route import HEADING_HALF_WINDOW, METERS_PER_DEGREE, RouteTracker, cumulative_distance, local_meters
from openpilot.selfdrive.navigation.tiles import RemoteTiles
from openpilot.tools.whiskers.lab.driver import DEFAULT_ACTION_T, OnnxDriver, Warp, at_time, plan_of, video_planes, wrap_degrees
from openpilot.tools.whiskers.lab.segments import LAB, Segment, fetch, headings, load
from openpilot.tools.whiskers.maps import latest_build

MODELS = Path(BASEDIR) / "openpilot/selfdrive/modeld/models"
CONTEXT = 160               # frames of video before the first evaluated one
EVAL_AT = (-60, -40, -20, 0)  # frames relative to the start of the turn
ADE_TIMES = np.arange(0.5, 6.01, 0.5)
TURNED = 30.0               # degrees of planned heading change by the end of the plan that counts as turning
BRANCH = 300.0              # meters of route after the intersection
CONDITIONS = ("none", "correct", "mirrored", "straight")


def offset(lonlat, bearing: float, meters: float) -> np.ndarray:
  b = math.radians(bearing)
  return np.asarray(lonlat) + np.array([math.sin(b) / math.cos(math.radians(lonlat[1])), math.cos(b)]) * meters / METERS_PER_DEGREE


def simplify(points: np.ndarray, tolerance: float) -> np.ndarray:
  """Douglas-Peucker in meters: routes are road centerlines with few vertices, not a dense driven track."""
  xy = local_meters(points, points[0])
  keep = np.zeros(len(points), bool)
  keep[[0, -1]] = True
  stack = [(0, len(points) - 1)]
  while stack:
    a, b = stack.pop()
    if b <= a + 1:
      continue
    ab = xy[b] - xy[a]
    ap = xy[a + 1:b] - xy[a]
    n2 = max(float(ab @ ab), 1e-9)
    t = np.clip(ap @ ab / n2, 0, 1)
    d = np.linalg.norm(ap - t[:, None] * ab, axis=1)
    k = int(d.argmax())
    if d[k] > tolerance:
      keep[a + 1 + k] = True
      stack += [(a, a + 1 + k), (a + 1 + k, b)]
  return points[keep]


def corner(p0, h0: float, p1, h1: float) -> np.ndarray | None:
  """Where the approach line and the exit line meet."""
  d0, d1 = (np.array([math.sin(math.radians(h)), math.cos(math.radians(h))]) for h in (h0, h1))
  q = local_meters(p1, p0)
  try:
    s, _ = np.linalg.solve(np.column_stack((d0, -d1)), q)
  except np.linalg.LinAlgError:
    return None
  return offset(p0, h0, float(s)) if 0 < s < 60 else None


def branch_heading(renderer: MapRenderer, at: np.ndarray, heading: float) -> float | None:
  """The heading near `heading` of a road leaving the intersection, or None if the map has none."""
  image, _ = renderer.render(at[0], at[1], heading, np.array([at, at]))
  best, best_cover = None, 0.0
  for delta in sorted(range(-24, 25, 4), key=abs):
    points = np.array([offset(at, heading + delta, d) for d in range(24, 90, 3)])
    px = np.round(project(mercator(points), at[0], at[1], heading)).astype(int)
    inside = ((px >= 0) & (px < 256)).all(axis=1)
    cover = float((image[px[inside, 1], px[inside, 0]] > 200).mean()) if inside.sum() > 10 else 0.0
    if cover > best_cover + 0.02:
      best, best_cover = heading + delta, cover
  return best if best_cover >= 0.9 else None


def routes_for(seg: Segment, turn: dict, renderer: MapRenderer) -> tuple[dict, float] | None:
  i = turn["frame"]
  lonlat, heading = seg.geodetic(), headings(seg.geodetic(), seg.speed, seg.t)
  j = min(int(np.searchsorted(seg.t, seg.t[i] + 9.0)), len(lonlat) - 1)
  at = corner(lonlat[i], heading[i], lonlat[j], heading[j])
  if at is None:
    return None
  start = offset(lonlat[0], heading[0] + 180, 200.0)
  approach = simplify(np.vstack((start, lonlat[:i + 1:4], at)), 3.0)
  exit_track = lonlat[j::4]
  exit_track = np.vstack((exit_track, offset(lonlat[-1], heading[-1], BRANCH)))
  change = float(wrap_degrees(heading[j] - heading[i]))
  routes = {"correct": np.vstack((approach, simplify(np.vstack((at, exit_track)), 3.0)[1:]))}
  for name, h in (("mirrored", heading[i] - change), ("straight", heading[i])):
    found = branch_heading(renderer, at, h)
    if found is not None:
      routes[name] = np.vstack((approach, offset(at, found, BRANCH)))
  return {"routes": routes, "corner_m": float(cumulative_distance(approach)[-1]), "lonlat": lonlat, "speed": seg.speed}, change


def nav_frames(renderer: MapRenderer, info: dict, name: str, change: float, frames: range, distance_mode: str, include_destination: bool,
               gps_hz: float = 20.0, gps_delay: float = 0.0, navd_hz: float = 20.0, advance: bool = False, heading_window: float = HEADING_HALF_WINDOW):
  """The model's (nav_map, navigation) per frame, as mapsd and navd would produce them.

  gps_hz and gps_delay (seconds) degrade the position the way a real receiver does: held between fixes, and late. navd_hz is
  how often the distance to the maneuver is refreshed. advance moves both on by the car's speed in between, as the fork does."""
  hold, navd_hold = max(round(20 / gps_hz), 1), max(round(20 / navd_hz), 1)
  published = None  # (frame, distance) of navd's last message
  route = info["routes"][name]
  tracker = RouteTracker(route, heading_window)
  side = {"correct": change, "mirrored": -change}.get(name)
  for f in frames:
    received = f - f % hold
    fix = max(received - round(gps_delay * 20), 0)
    progress = tracker.project(*info["lonlat"][fix])
    ahead = info["speed"][fix] * (f - received) / 20 if advance else 0.0
    image, valid = renderer.render(*tracker.pose(progress + ahead), route)
    if published is None or f % navd_hold == 0:
      published = (f, info["corner_m"] - progress)
    remaining = published[1] - (info["speed"][f] * (f - published[0]) / 20 if advance else 0.0)
    if side is None:
      maneuver = ("arrive", "", remaining + BRANCH)
    else:
      maneuver = ("turn", "right" if side > 0 else "left", max(remaining, 0.0))
    vector = encode_nav_instruction(*maneuver, valid=valid, distance_mode=distance_mode, include_destination=include_destination)
    yield (image.astype(np.float32) if valid else np.zeros((256, 256), np.float32)), vector


def video(seg: Segment, start: int, stop: int) -> np.ndarray:
  w, h = seg.size
  narrow = Warp(seg.rpy, seg.cameras.narrow_road.intrinsics, False, w, h)
  wide = Warp(seg.rpy, (seg.cameras.wide_road if seg.has_wide else seg.cameras.narrow_road).intrinsics, True, w, h)
  main = np.stack([narrow(*p) for _, *p in video_planes(str(seg.path / "fcamera.hevc"), start, stop)])
  extra = np.stack([wide(*p) for _, *p in video_planes(str(seg.path / ("ecamera.hevc" if seg.has_wide else "fcamera.hevc")), start, stop)])
  n = min(len(main), len(extra))
  return np.stack((main[:n], extra[:n]), axis=1)


def measure(seg: Segment, frame: int, outputs: dict, change: float) -> dict:
  plan = plan_of(outputs)
  truth = seg.future(frame, ADE_TIMES)
  predicted = np.array([at_time(plan["position"], t) for t in ADE_TIMES])
  yaw = math.degrees(float(plan["yaw"][-1])) * math.copysign(1, change)  # positive toward the side the driver turned
  return {"ade": float(np.linalg.norm((predicted - truth)[:, :2], axis=1).mean()), "yaw": yaw,
          "yaw6": math.degrees(float(at_time(plan["yaw"], 6.0))) * math.copysign(1, change),
          "speed4": float(at_time(plan["velocity"], 4.0)[0]), "action_y": float(outputs["action"][0, 0]) * math.copysign(1, change)}


def prepare(turn: dict):
  seg = load(fetch(turn["segment"]))
  first, last = turn["frame"] + EVAL_AT[0] - CONTEXT, turn["frame"] + EVAL_AT[-1] + 1
  if first < 0 or last >= len(seg.t):
    return None
  return seg, first, last, video(seg, first, last)


def summarize(rows: list[dict]) -> dict:
  table = {}
  for model in sorted({r["model"] for r in rows}):
    for at in EVAL_AT:
      for condition in CONDITIONS:
        chosen = [r for r in rows if r["model"] == model and r["at"] == at and r["condition"] == condition]
        if chosen:
          yaw = np.array([r["yaw"] for r in chosen])
          table[f"{model}|{at / 20:+.0f}s|{condition}"] = {
            "n": len(chosen), "ade_m": float(np.mean([r["ade"] for r in chosen])), "yaw_deg": float(yaw.mean()),
            "turns_drivers_way": float((yaw > TURNED).mean()), "turns_other_way": float((yaw < -TURNED).mean())}
  return table


def main():
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("--turns", type=int, default=40)
  p.add_argument("--models", nargs="+", default=[f"stock={MODELS / 'driving_supercombo.onnx'}", f"knav={MODELS / 'driving_knav.onnx'}"])
  p.add_argument("--out", default="route_eval")
  p.add_argument("--conditions", nargs="+", default=list(CONDITIONS), choices=CONDITIONS)
  p.add_argument("--gps-hz", type=float, default=20.0, help="how often the position updates")
  p.add_argument("--gps-delay", type=float, default=0.0, help="seconds the position is late")
  p.add_argument("--navd-hz", type=float, default=20.0, help="how often the distance to the turn updates (navd: 1)")
  p.add_argument("--advance", action="store_true", help="move both on by the car's speed between updates")
  p.add_argument("--dump", type=int, default=0, help="save the inputs of the first N turns as PNGs")
  args = p.parse_args()

  models = {name: OnnxDriver(path) for name, path in (m.split("=", 1) for m in args.models)}
  source = LAB / "tiles_source.txt"
  if not source.is_file():
    source.write_text(latest_build())
  archive = PMTiles(RemoteTiles(source.read_text()))
  renderer = MapRenderer(archive)

  every = json.loads((LAB / "turns.json").read_text())
  sides = [[t for t in every if t["change"] < 0], [t for t in every if t["change"] > 0]]
  turns = [t for pair in zip(*sides, strict=False) for t in pair]  # balanced left/right
  rows, used, skipped = [], 0, {"no corner": 0, "no alternative road": 0, "no video": 0}
  results = LAB / "results"
  results.mkdir(parents=True, exist_ok=True)
  with ThreadPoolExecutor(3) as pool:
    waiting = iter(turns)
    queue = [(t, pool.submit(prepare, t)) for _, t in zip(range(4), waiting, strict=False)]
    while queue and used < args.turns:
      turn, future = queue.pop(0)
      if (following := next(waiting, None)) is not None:
        queue.append((following, pool.submit(prepare, following)))
      try:
        prepared = future.result()
      except Exception as e:
        print("skipping", turn["segment"], type(e).__name__, str(e)[:100], flush=True)
        prepared = None
      if prepared is None:
        skipped["no video"] += 1
        continue
      seg, first, last, frames = prepared
      found = routes_for(seg, turn, renderer)
      if found is None:
        skipped["no corner"] += 1
        continue
      info, change = found
      if "mirrored" not in info["routes"]:
        skipped["no alternative road"] += 1
        continue
      used += 1
      wanted = {turn["frame"] + e: e for e in EVAL_AT}
      rendered = {}  # models with the same input conventions see the same maps
      for name, model in models.items():
        convention = (model.metadata.get("nav_distance_mode", "linear"), model.metadata.get("nav_include_destination") == "1")
        window = float(model.metadata.get("nav_heading_half_window", HEADING_HALF_WINDOW))
        for condition in args.conditions if model.takes_route else ("none",):
          if condition != "none" and condition not in info["routes"]:
            continue
          nav = None
          if condition != "none":
            if (condition, convention, window) not in rendered:
              rendered[condition, convention, window] = [(m, v.copy()) for m, v in nav_frames(
                renderer, info, condition, change, range(first, last), *convention, args.gps_hz, args.gps_delay, args.navd_hz, args.advance, window)]
            nav = rendered[condition, convention, window]
          model.reset()
          for k, image in enumerate(frames):
            nav_map, vector = nav[k] if nav is not None else (None, None)
            outputs = model.step(image, DEFAULT_ACTION_T, nav_map=nav_map, navigation=vector)
            if (at := wanted.get(first + k)) is not None:
              rows.append({"model": name, "condition": condition, "at": at, "segment": turn["segment"], "change": change,
                           **measure(seg, first + k, outputs, change)})
              if used <= args.dump and nav_map is not None and at in (-40, 0):
                from PIL import Image
                Image.fromarray(nav_map.astype(np.uint8)).save(results / f"{args.out}_{used:02d}_{condition}_{at}.png")
      print(f"{used}/{args.turns} {turn['segment'][:8]} {'right' if change > 0 else 'left '} " +
            " ".join(f"{r['model']}:{r['condition']}={r['yaw']:+.0f}" for r in rows if r["segment"] == turn["segment"] and r["at"] == 0), flush=True)
      (results / f"{args.out}.json").write_text(json.dumps({"models": args.models, "summary": summarize(rows), "skipped": skipped, "rows": rows}, indent=1))
  print(json.dumps(skipped))
  print(f"{'model|when|route':28s} {'n':>3s} {'ADE 6s':>7s} {'yaw':>6s} {'driver way':>11s} {'other way':>10s}")
  for key, r in summarize(rows).items():
    print(f"{key:28s} {r['n']:3d} {r['ade_m']:7.2f} {r['yaw_deg']:+6.0f} {r['turns_drivers_way']:11.0%} {r['turns_other_way']:10.0%}")


assert math.isclose(ModelConstants.T_IDXS[-1], 10.0)

if __name__ == "__main__":
  main()
