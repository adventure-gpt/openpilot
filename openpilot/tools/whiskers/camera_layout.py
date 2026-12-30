#!/usr/bin/env python3
"""Which outside cameras, and where: what each arrangement on the 2020 Sonata can see, measured the same way for all of them.

  python openpilot/tools/whiskers/camera_layout.py                      # the table, the lost-camera check and the search
  python openpilot/tools/whiskers/camera_layout.py --json scores.json --svg docs/whiskerspilot/cameras

It is geometry: a camera sees a point if the point is inside its picture and the car's own body isn't in the way. It says nothing about dirt,
glare, darkness or how good a detector is. The body is five boxes and the mounts are estimates from the outside dimensions, to be replaced by
measurements of the real car. x is forward from the middle of the car, y is left, z is up from the road; meters. Yaw is 0 forward, 90 left.
See docs/whiskerspilot/CAMERAS.md. Needs only numpy.
"""
import argparse
import functools
import itertools
import json
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

LENGTH, WIDTH, HEIGHT = 4.90, 1.86, 1.445  # published; 4.90 is the figure Hyundai gives for the US car
NOSE, TAIL, SIDE = LENGTH / 2, -LENGTH / 2, WIDTH / 2
# x from, x to, half width, z from, z to. The slopes of the real car are inside these boxes, so they hide slightly too much
BODY = np.array([
  [TAIL, NOSE, SIDE, 0.20, 0.72],        # up to the bumpers' and doors' widest part
  [0.55, NOSE - 0.25, 0.82, 0.72, 0.95],   # hood
  [TAIL + 0.10, -1.45, 0.80, 0.72, 1.08],  # trunk
  [-1.60, 0.95, 0.76, 0.72, 1.05],       # doors up to the windows
  [-1.00, 0.45, 0.62, 1.05, HEIGHT],     # roof; the windshield and the rear window slope away from it, with room for a camera behind them
])


@dataclass(frozen=True)
class Lens:
  name: str
  hfov: float
  vfov: float
  width: int = 1920
  height: int = 1536
  fisheye: bool = False

  @property
  def px_per_deg(self) -> float:
    """At the center. A fisheye is about the same all over, a normal lens has more toward the edge."""
    return self.width / self.hfov if self.fisheye else self.width / 2 / np.tan(np.radians(self.hfov / 2)) * np.pi / 180


FISHEYE = Lens("190", 190, 155, fisheye=True)  # sold as H190; the makers say 196 or 197 by 162, the outer ring is not counted
WIDE = Lens("100", 100, 78)
NARROW = Lens("60", 60, 48)
DEVICE_WIDE = Lens("3X wide", 119, 85, 1928, 1208)      # from the focal length of 567 in common/transformations/camera.py
DEVICE_NARROW = Lens("3X road", 40, 25.7, 1928, 1208)  # from its 2648


@dataclass(frozen=True)
class Cam:
  name: str
  x: float
  y: float
  z: float
  yaw: float
  pitch: float  # down is negative
  lens: Lens
  roof_hides: bool = True  # False is the best case for a camera inside: no roof, pillars, seats or people in its way


def pair(name: str, x: float, y: float, z: float, yaw: float, pitch: float, lens: Lens) -> list[Cam]:
  return [Cam(name + " L", x, y, z, yaw, pitch, lens), Cam(name + " R", x, -y, z, -yaw, pitch, lens)]


DEVICE = [Cam("3X wide", 0.50, 0, 1.25, 0, 0, DEVICE_WIDE), Cam("3X road", 0.50, 0, 1.25, 0, 0, DEVICE_NARROW)]

# the places a camera can go
GRILLE = [Cam("grille", NOSE + 0.02, 0.30, 0.65, 0, -20, FISHEYE)]  # to the left: the radar is in the middle, behind the grille
TRUNK = [Cam("trunk", TAIL - 0.02, 0, 0.92, 180, -25, FISHEYE)]
MIRROR_DOWN = pair("mirror down", 0.72, 1.00, 0.95, 90, -45, FISHEYE)
MIRROR_BACK = pair("mirror back", 0.68, 1.02, 0.98, 165, -4, NARROW)
FENDER_BACK = pair("fender back", 1.15, SIDE + 0.03, 0.80, 150, -4, WIDE)
FENDER_BACK_LONG = pair("fender back 60", 1.15, SIDE + 0.03, 0.80, 162, -3, NARROW)
PILLAR_SIDE = pair("pillar side", -0.25, 0.79, 1.15, 90, -10, WIDE)
PILLAR_FRONT = pair("pillar front", -0.25, 0.79, 1.15, 60, -5, WIDE)
QUARTER_BACK = pair("rear quarter", -1.75, 0.83, 1.00, 140, -8, WIDE)
QUARTER_GLASS = pair("rear side glass", -1.05, 0.77, 1.20, 125, -8, WIDE)
BUMPER_FRONT = pair("front corner", NOSE + 0.01, 0.75, 0.55, 70, -3, WIDE)
BUMPER_REAR = pair("rear corner", TAIL - 0.01, 0.75, 0.60, 125, -3, WIDE)
REAR_GLASS = [Cam("rear glass", -1.05, 0, 1.36, 180, -3, NARROW)]
REAR_WIDE = [Cam("rear wide", TAIL - 0.02, 0, 0.92, 180, -8, WIDE)]
ROOF = [Cam(f"roof {yaw}", 0.9 * float(np.cos(np.radians(yaw))) - 0.4, 0.60 * float(np.sin(np.radians(yaw))), HEIGHT + 0.12, yaw, -8, WIDE)
        for yaw in (0, 60, 120, 180, 240, 300)]

LAYOUTS: dict[str, tuple[str, list[Cam]]] = {
  "3X": ("3X alone", []),
  "A": ("As described: side, rear side, rear (5)", PILLAR_SIDE + QUARTER_BACK + REAR_WIDE),
  "B": ("Tesla style: pillar, fender, rear (5)", PILLAR_FRONT + FENDER_BACK + REAR_WIDE),
  "C": ("Factory surround view: four fisheyes (4)", GRILLE + MIRROR_DOWN + TRUNK),
  "D": ("Roof ring (6)", ROOF),
  "E": ("Four corners and rear (5)", BUMPER_FRONT + BUMPER_REAR + REAR_WIDE),
  "F": ("All behind glass (5)", PILLAR_FRONT + QUARTER_GLASS + REAR_GLASS),
  "G": ("Fisheyes and one look back (5)", GRILLE + MIRROR_DOWN + TRUNK + REAR_GLASS),
  "H": ("Fisheyes, fenders, rear glass (7)", GRILLE + MIRROR_DOWN + TRUNK + FENDER_BACK_LONG + REAR_GLASS),
  "I": ("Fisheyes, mirrors back, rear glass (7)", GRILLE + MIRROR_DOWN + TRUNK + MIRROR_BACK + REAR_GLASS),
  "J": ("Fisheyes, fenders, pillars (8)", GRILLE + MIRROR_DOWN + TRUNK + FENDER_BACK_LONG + PILLAR_FRONT),
}

# The cheap way: USB cameras. Sellers give one angle, taken here as the diagonal, so the width of the picture is an estimate.
WEBCAM = Lens("webcam 1440p", 77, 48, 2560, 1440)
USB_FISHEYE = Lens("USB 160", 140, 78, 1920, 1080, True)


def fitted(cams: list[Cam], lens: Lens, pitch: float) -> list[Cam]:
  return [replace(c, lens=lens, pitch=pitch) for c in cams]


USB_REAR = fitted(REAR_GLASS, WEBCAM, -3)
CHEAP: dict[str, tuple[str, list[Cam]]] = {
  "C1": ("One behind the rear glass", USB_REAR),
  "C3": ("Three behind glass", USB_REAR + fitted(QUARTER_GLASS, WEBCAM, -15)),
  "C4": ("Four outside, one behind glass", fitted(GRILLE, USB_FISHEYE, -15) + fitted(TRUNK, USB_FISHEYE, -20) +
         fitted(MIRROR_DOWN, USB_FISHEYE, -25) + USB_REAR),
}

# What comma's own devices see, for comparison: the outside cameras and the device's. The comma four's lenses are from common/transformations/camera.py
FOUR_WIDE = Lens("four wide", 115.3, 83.6, 1344, 760)
FOUR_NARROW = Lens("four road", 61.0, 36.8, 1344, 760)
CABIN = Cam("3X cabin", 0.45, 0, 1.25, 180, 0, DEVICE_WIDE, roof_hides=False)
COMMA: dict[str, tuple[str, list[Cam], list[Cam]]] = {
  "A1": ("3X, road cameras", [], DEVICE),
  "A2": ("3X with its cabin camera, best case", [CABIN], DEVICE),
  "A3": ("3X, its wide camera moved to the rear glass", fitted(REAR_GLASS, DEVICE_WIDE, -3), DEVICE[1:]),
  "D1": ("comma four instead of the 3X", [], [replace(DEVICE[0], lens=FOUR_WIDE), replace(DEVICE[1], lens=FOUR_NARROW)]),
  "D2": ("3X and a comma four looking back", fitted(REAR_GLASS, FOUR_WIDE, -3) + fitted(REAR_GLASS, FOUR_NARROW, -3), DEVICE),
}


def hidden(origin: np.ndarray, points: np.ndarray, body: np.ndarray = BODY) -> np.ndarray:
  """Whether the car's own body is between the camera and each point."""
  d = points - origin
  d = np.where(np.abs(d) < 1e-9, 1e-9, d)
  out = np.zeros(len(points), bool)
  for x0, x1, half, z0, z1 in body:
    a = (np.array([x0, -half, z0]) - origin) / d
    b = (np.array([x1, half, z1]) - origin) / d
    enter, leave = np.minimum(a, b).max(axis=1), np.maximum(a, b).min(axis=1)
    out |= (enter < leave) & (leave > 0.0) & (enter < 0.999)
  return out


def angles(cam: Cam, points: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
  """Right and down of the points in the camera's picture and their angle from its axis in degrees, and which way from the axis in radians."""
  yaw, pitch = np.radians(cam.yaw), np.radians(cam.pitch)
  forward = np.array([np.cos(yaw) * np.cos(pitch), np.sin(yaw) * np.cos(pitch), np.sin(pitch)])
  right = np.array([np.sin(yaw), -np.cos(yaw), 0.0])
  down = np.cross(forward, right)
  d = points - np.array([cam.x, cam.y, cam.z])
  d = d / np.linalg.norm(d, axis=1, keepdims=True)
  f, r, w = d @ forward, d @ right, d @ down
  return np.degrees(np.arctan2(r, f)), np.degrees(np.arctan2(w, f)), np.degrees(np.arccos(np.clip(f, -1, 1))), np.arctan2(w, r)


def sees(cam: Cam, points: np.ndarray) -> np.ndarray:
  h, v, axis, roll = angles(cam, points)
  if cam.lens.fisheye:  # a round picture cut off above and below
    inside = (axis <= cam.lens.hfov / 2) & (np.abs(axis * np.sin(roll)) <= cam.lens.vfov / 2)
  else:
    inside = (np.abs(h) <= cam.lens.hfov / 2) & (np.abs(v) <= cam.lens.vfov / 2)
  inside[inside] = ~hidden(np.array([cam.x, cam.y, cam.z]), points[inside], BODY if cam.roof_hides else BODY[:-1])
  return inside


def grid(xs, ys, zs) -> np.ndarray:
  return np.stack(np.meshgrid(xs, ys, zs, indexing="ij"), -1).reshape(-1, 3)


@functools.cache
def seen(cam: Cam, where: str) -> np.ndarray:
  """The same for one of the fixed sets of points in PLACES, remembered: the search asks for every camera thousands of times."""
  return sees(cam, PLACES[where])


def share(cams: list[Cam], where: str, at_least: int = 1) -> float:
  return float((np.sum([seen(c, where) for c in cams], axis=0) >= at_least).mean())


@functools.cache
def reach(cam: Cam, direction: int, side: int, needed: float = 25.0) -> float:
  """How far away a car (1.8 m across) in the next lane still has this many pixels in this camera; direction -1 is behind."""
  dist = np.arange(150, 4, -2.5)
  points = np.stack([direction * dist, np.full_like(dist, side * 3.6), np.full_like(dist, 0.8)], -1)
  away = np.linalg.norm(points - np.array([cam.x, cam.y, cam.z]), axis=1)
  enough = sees(cam, points) & (cam.lens.px_per_deg * np.degrees(2 * np.arctan(0.9 / away)) >= needed)
  return float(dist[enough].max(initial=0.0))


@functools.cache
def sticks_out(cam: Cam, end: float, side: int) -> float:
  """How far the car's end sticks out into the crossing before this camera sees a car 30 m up the road on that side; meters. A wall or a
  parked van stands beside the car, so a camera further back has to come further out. 9.9 is never."""
  point = np.array([[end + np.sign(end) * 1.5, side * 30.0, 0.8]])
  return max(0.0, abs(end) - np.sign(end) * cam.x) if sees(cam, point)[0] else 9.9


def around(radius: float, z: float) -> np.ndarray:
  a = np.radians(np.arange(0, 360, 1.0))
  return np.stack([radius * np.cos(a), radius * np.sin(a), np.full_like(a, z)], -1)


def near_ground() -> np.ndarray:
  """The road within 2 m of the body, where the wheels, curbs and a child's feet are."""
  p = grid(np.arange(TAIL - 2, NOSE + 2.01, 0.1), np.arange(-SIDE - 2, SIDE + 2.01, 0.1), [0.05])
  return p[~((np.abs(p[:, 0]) < LENGTH / 2 + 0.05) & (np.abs(p[:, 1]) < SIDE + 0.05))]


PLACES = {
  "ring": around(30, 0.8),
  "near": near_ground(),
  # from beside the front seats to 8 m behind the bumper, the whole next lane, bumper to window height
  "blind L": grid(np.arange(TAIL - 8, 0.51, 0.25), np.arange(1.4, 5.01, 0.3), [0.4, 0.8, 1.2]),
  "blind R": grid(np.arange(TAIL - 8, 0.51, 0.25), -np.arange(1.4, 5.01, 0.3), [0.4, 0.8, 1.2]),
}


def scores(outside: list[Cam], device: list[Cam] = DEVICE) -> dict[str, float]:
  cams = outside + device
  return {
    "ring": share(cams, "ring"),
    "ring2": share(cams, "ring", 2),
    "blind": min(share(cams, "blind L"), share(cams, "blind R")),
    "blind2": min(share(cams, "blind L", 2), share(cams, "blind R", 2)),
    "near": share(cams, "near"),
    "behind_m": min(max(reach(c, -1, side) for c in cams) for side in (1, -1)),
    "front_out_m": max(min(sticks_out(c, NOSE, side) for c in cams) for side in (1, -1)),
    "rear_out_m": max(min(sticks_out(c, TAIL, side) for c in cams) for side in (1, -1)),
  }


# what each number is for, and how much it counts; the choice of weights is a judgment, so --weights lets them be changed
WEIGHTS = {"ring": 15, "ring2": 10, "blind": 20, "blind2": 10, "near": 15, "behind_m": 15, "front_out_m": 10, "rear_out_m": 5}


def total(s: dict[str, float], weights: dict[str, float] = WEIGHTS) -> float:
  """0 to 100. Behind counts up to 100 m: 5 s for a car that is 45 mph faster."""
  part = {**{k: s[k] for k in ("ring", "ring2", "blind", "blind2", "near")}, "behind_m": min(s["behind_m"] / 100, 1.0),
          "front_out_m": max(0.0, 1 - s["front_out_m"] / 2.5), "rear_out_m": max(0.0, 1 - s["rear_out_m"] / 2.5)}
  return 100 * sum(weights[k] * part[k] for k in weights) / sum(weights.values())


def without_one(cams: list[Cam]) -> tuple[str, float, float]:
  """The camera whose loss costs the most: its name, the score and the blind spot share left."""
  found = []
  for c in cams:
    s = scores([o for o in cams if o is not c])
    found.append((total(s), c.name, s["blind"]))
  score, name, blind = min(found)
  return name, score, blind


BLOCKS = {"grille": GRILLE, "trunk": TRUNK, "mirror down": MIRROR_DOWN, "mirror back": MIRROR_BACK, "fender back": FENDER_BACK,
          "fender back 60": FENDER_BACK_LONG, "pillar side": PILLAR_SIDE, "pillar front": PILLAR_FRONT, "rear quarter": QUARTER_BACK,
          "rear side glass": QUARTER_GLASS, "front corner": BUMPER_FRONT, "rear corner": BUMPER_REAR, "rear glass": REAR_GLASS, "rear wide": REAR_WIDE}


def search(most: int = 8, weights: dict[str, float] = WEIGHTS) -> dict[int, list[tuple[float, tuple[str, ...]]]]:
  """Every combination of the mounts above, best first, for each number of cameras."""
  out: dict[int, list[tuple[float, tuple[str, ...]]]] = {}
  for n in range(1, len(BLOCKS) + 1):
    for names in itertools.combinations(BLOCKS, n):
      cams = [c for name in names for c in BLOCKS[name]]
      if len(cams) <= most:
        out.setdefault(len(cams), []).append((total(scores(cams), weights), names))
  return {k: sorted(v, reverse=True) for k, v in sorted(out.items())}


def best_share(keys: list[str], tries: int = 2000) -> dict[str, float]:
  """How often each of these layouts scores highest when all the weights are drawn at random: whether the choice hangs on our weights."""
  rng = np.random.default_rng(0)
  found = {k: scores(LAYOUTS[k][1]) for k in keys}
  wins = dict.fromkeys(keys, 0)
  for _ in range(tries):
    w = dict(zip(WEIGHTS, rng.dirichlet(np.ones(len(WEIGHTS))), strict=True))
    wins[max(keys, key=lambda k: total(found[k], w))] += 1
  return {k: n / tries for k, n in wins.items()}


def tolerance(cams: list[Cam], degrees: float = 5.0) -> float:
  """The lowest score with all cameras turned or tilted that much the same way: mounts are never exact."""
  ways = ((degrees, 0), (-degrees, 0), (0, degrees), (0, -degrees))
  return min(total(scores([replace(c, yaw=c.yaw + dy, pitch=c.pitch + dp) for c in cams])) for dy, dp in ways)


def svg(title: str, cams: list[Cam]) -> str:
  """The layout from above, 24 m by 24 m: what one camera sees at 0.8 m height is light, two or more darker."""
  size, scale = 24.0, 20
  step = 0.4
  p = grid(np.arange(-size / 2, size / 2, step) + step / 2, np.arange(-size / 2, size / 2, step) + step / 2, [0.8])
  count = np.sum([sees(c, p) for c in cams + DEVICE], axis=0)
  colors = ["#f3d3cd", "#cfe3f5", "#8fbce6", "#4d8fcf"]
  px = lambda x, y: ((size / 2 - y) * scale, (size / 2 - x) * scale)  # noqa: E731
  w = int(size * scale)
  out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {w + 66}" font-family="sans-serif" font-size="13">',
         f'<rect width="{w}" height="{w + 66}" fill="#fff"/>']
  rows = np.minimum(count, 3).reshape(round(size / step), -1)  # by x, then y
  for i, row in enumerate(rows):
    for n, run in itertools.groupby(range(len(row)), key=lambda j, row=row: int(row[j])):  # one box for neighbors of the same color
      cells = list(run)
      a, b = px(-size / 2 + (i + 1) * step, -size / 2 + (cells[-1] + 1) * step)
      out.append(f'<rect x="{a:.0f}" y="{b:.0f}" width="{len(cells) * step * scale:.0f}" height="{step * scale:.0f}" fill="{colors[n]}"/>')
  a, b = px(NOSE, SIDE)
  out.append(f'<rect x="{a:.1f}" y="{b:.1f}" width="{WIDTH * scale:.1f}" height="{LENGTH * scale:.1f}" rx="10" fill="#555"/>')
  for c in cams + DEVICE[:1]:
    a, b = px(c.x, c.y)
    yaw = np.radians(c.yaw)
    e, f = px(c.x + 1.3 * np.cos(yaw), c.y + 1.3 * np.sin(yaw))
    color = "#888" if c in DEVICE else "#c0392b"
    out.append(f'<line x1="{a:.1f}" y1="{b:.1f}" x2="{e:.1f}" y2="{f:.1f}" stroke="{color}" stroke-width="2.5"/>')
    out.append(f'<circle cx="{a:.1f}" cy="{b:.1f}" r="4.5" fill="{color}" stroke="#fff"/>')
  out.append(f'<text x="8" y="{w + 20}" font-weight="bold">{title}</text>')
  for i, label in enumerate(("nothing sees it", "one camera", "two", "three or more")):
    out.append(f'<rect x="{8 + i * 118}" y="{w + 34}" width="14" height="14" fill="{colors[i]}"/><text x="{27 + i * 118}" y="{w + 46}">{label}</text>')
  return "\n".join([*out, "</svg>"]) + "\n"


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--json", type=Path, help="write all numbers here")
  parser.add_argument("--svg", type=Path, help="write the pictures into this folder")
  parser.add_argument("--weights", help="as in near=30,ring=5; the rest stay")
  args = parser.parse_args()
  weights = {**WEIGHTS, **{k: float(v) for k, v in (w.split("=") for w in (args.weights or "").split(",") if w)}}
  assert set(weights) == set(WEIGHTS), f"known: {', '.join(WEIGHTS)}"

  result: dict[str, dict] = {}
  heads = (("all round", 10), ("by two", 8), ("blind sp.", 10), ("by two", 8),
           ("ground 2m", 10), ("behind", 8), ("front out", 10), ("rear out", 9), ("score", 7))
  print(f"{'':3}{'layout':43}" + "".join(f"{name:>{width}}" for name, width in heads))
  for key, (title, cams) in LAYOUTS.items():
    s = scores(cams)
    result[key] = {"title": title, "cameras": len(cams), **s, "score": total(s, weights)}
    print(f"{key:3}{title:43}{s['ring']:10.0%}{s['ring2']:8.0%}{s['blind']:10.0%}{s['blind2']:8.0%}{s['near']:10.0%}{s['behind_m']:7.0f}m"
          + f"{s['front_out_m']:9.1f}m{s['rear_out_m']:8.1f}m{result[key]['score']:7.0f}")
  print("\nIf the worst one fails, and with all mounts 5 degrees off:")
  for key, (_, cams) in LAYOUTS.items():
    if cams:
      name, score, blind = without_one(cams)
      result[key].update(worst_loss=name, score_after_loss=score, blind_after_loss=blind, score_5deg_off=tolerance(cams))
      print(f"{key:3} without {name:18} score {score:3.0f}, blind spots {blind:4.0%}; 5 degrees off {result[key]['score_5deg_off']:3.0f}")
  for most in (5, 7):
    keys = [k for k, (_, cams) in LAYOUTS.items() if 0 < len(cams) <= most]
    wins = best_share(keys)
    result.setdefault("wins", {})[str(most)] = wins
    print(f"Best with random weights, up to {most} cameras: " + ", ".join(f"{k} {n:.0%}" for k, n in sorted(wins.items(), key=lambda x: -x[1]) if n))
  print("\nBest combinations of all mounts:")
  best = search(weights=weights)
  for n, found in best.items():
    print(f"{n} cameras: " + "; ".join(f"{score:.0f} {' + '.join(names)}" for score, names in found[:3]))
  result["search"] = {str(n): [{"score": score, "mounts": names} for score, names in found[:5]] for n, found in best.items()}

  if args.json:
    args.json.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8", newline="\n")
  if args.svg:
    args.svg.mkdir(parents=True, exist_ok=True)
    for key, (title, cams) in LAYOUTS.items():
      (args.svg / f"layout-{key}.svg").write_text(svg(f"{key}: {title}", cams), encoding="utf-8", newline="\n")


if __name__ == "__main__":
  main()
