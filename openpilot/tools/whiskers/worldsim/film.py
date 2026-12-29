"""A run to watch: what the car sees, what the model plans, and the scene from above."""
from __future__ import annotations

import math
import subprocess
from pathlib import Path

import cv2
import numpy as np

from openpilot.tools.whiskers.worldsim import judge as j
from openpilot.tools.whiskers.worldsim.scenario import MPH, Scenario
from openpilot.tools.whiskers.worldsim.space import SCREEN, Pose

FPS = 10
PANEL = 320
INK, SOFT, GOOD, BAD, BLUE = (236, 238, 240), (150, 156, 164), (88, 196, 140), (240, 92, 78), (92, 160, 255)
FONT = cv2.FONT_HERSHEY_SIMPLEX


def write(image, text, at, size=0.5, color=INK, weight=1):
  for dx, dy in ((1, 1), (-1, 1), (1, -1), (-1, -1)):  # the same weight: OpenCV 5 makes heavier text wider
    cv2.putText(image, text, (at[0] + dx, at[1] + dy), FONT, size, (12, 14, 18), weight, cv2.LINE_AA)
  cv2.putText(image, text, at, FONT, size, color, weight, cv2.LINE_AA)


class Film:
  def __init__(self, path: Path, scenario: Scenario):
    from openpilot.tools.whiskers.lab.library import ffmpeg
    from openpilot.tools.whiskers.worldsim.recorded import _ffmpeg
    path.parent.mkdir(parents=True, exist_ok=True)
    self.path, self.scenario = path, scenario
    self.trail: list[tuple[float, float]] = []
    self.size = (SCREEN.width + PANEL, SCREEN.height)
    command = [_ffmpeg(ffmpeg), "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{self.size[0]}x{self.size[1]}",
               "-r", str(FPS), "-i", "pipe:0",
               "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-threads", "2", "-movflags", "+faststart", str(path)]
    self.process = subprocess.Popen(command, stdin=subprocess.PIPE)

  def add(self, picture: np.ndarray, row: j.Row, thought, scene, pose: Pose, s: float, d: float, dreamed: list[np.ndarray] | None = None) -> None:
    picture = picture.copy()
    self._plan(picture, thought, scene)
    for i, (seen, what) in enumerate(zip(dreamed or [], ("dreamed, narrow", "dreamed, wide"), strict=False)):
      h, w = seen.shape[:2]
      x, y = 16 + i * (w + 8), 44
      picture[y - 1:y + h + 1, x - 1:x + w + 1] = INK
      picture[y:y + h, x:x + w] = seen
      write(picture, what, (x + 6, y + h - 8), 0.45, INK)
    self._words(picture, row, thought)
    frame = np.hstack((picture, self._above(row, thought, scene, pose, s, d)))
    assert self.process.stdin is not None
    self.process.stdin.write(frame.tobytes())

  def _plan(self, picture: np.ndarray, thought, scene) -> None:
    """The path the model plans, on the road."""
    x, y = np.array(thought.model.position.x), np.array(thought.model.position.y)
    good = (x > 3.0) & (x < 120)
    if good.sum() < 2:
      return
    x, y = x[good], y[good]
    down = np.array([scene.world.ground_at(float(v))[0] for v in x])
    sides = [SCREEN.project(np.stack((x, y + off, down), axis=1)) for off in (-0.85, 0.85)]
    over = picture.copy()
    accel = thought.accel_target
    color = BAD if accel < -1.0 else (240, 184, 72) if accel < -0.3 else GOOD
    cv2.fillPoly(over, [np.round(np.clip(np.vstack((sides[0], sides[1][::-1])), -20000, 20000) * 16).astype(np.int32)], color, cv2.LINE_AA, 4)
    cv2.addWeighted(over, 0.38, picture, 0.62, 0, picture)

  def _words(self, picture: np.ndarray, row: j.Row, thought) -> None:
    write(picture, self.scenario.name[:70], (16, 28), 0.6, INK, 1)
    write(picture, f"{row.t:4.1f} s", (SCREEN.width - 76, 28), 0.55, SOFT)
    write(picture, f"{row.v / MPH:.0f}", (16, SCREEN.height - 24), 1.7, INK, 3)
    write(picture, "mph", (100, SCREEN.height - 24), 0.55, SOFT)
    write(picture, f"asks {row.target:+.1f} m/s2 ({row.source})", (160, SCREEN.height - 44), 0.5, BAD if row.target < -1 else INK)
    if math.isfinite(row.gap):
      write(picture, f"{row.gap_name}: {max(row.gap, 0):.0f} m", (160, SCREEN.height - 22), 0.5, SOFT)
    seen = f"model sees a car at {row.lead_x - j.FRONT:.0f} m ({row.lead_p:.0%})" if row.lead_p > 0.3 else "model sees no car"
    write(picture, seen, (430, SCREEN.height - 22), 0.5, BLUE if row.lead_p > 0.5 else SOFT)
    if row.sign_says:
      write(picture, f"sign camera: {row.sign_says}, {row.sign:.0f} m", (430, SCREEN.height - 44), 0.5, BLUE)
    if row.warning:
      write(picture, "BRAKE!", (SCREEN.width // 2 - 70, 90), 1.4, BAD, 3)

  def _above(self, row: j.Row, thought, scene, pose: Pose, s: float, d: float) -> np.ndarray:
    """From above, the way the road goes: 100 m ahead at the top."""
    image = np.full((SCREEN.height, PANEL, 3), (22, 25, 30), dtype=np.uint8)
    scale, base = 4.4, SCREEN.height - 70

    def at(points) -> np.ndarray:
      local = pose.to_local(np.asarray(points))
      return np.stack((PANEL / 2 + local[..., 1] * scale, base - local[..., 0] * scale), axis=-1)

    def poly(points, color, closed=True, width=1):
      p = [np.round(np.clip(at(points), -9000, 9000) * 16).astype(np.int32)]
      if closed:
        cv2.fillPoly(image, p, color, cv2.LINE_AA, 4)
      else:
        cv2.polylines(image, p, False, color, width, cv2.LINE_AA, 4)
    track = scene.track
    along = np.linspace(s - 20, s + 125, 60)
    left, right = track.lines(s)
    lane = left + right
    low, high = -left - lane * (track.lanes_left + track.oncoming), right + lane * track.lanes_right
    poly(np.vstack((track.at(along, low - 1), track.at(along, high + 1)[::-1])), (52, 56, 62))
    for k in range(-(track.lanes_left + track.oncoming), track.lanes_right + 2):
      edge = -left + lane * k
      yellow = track.oncoming and k == -track.lanes_left
      poly(track.at(along, edge), (214, 176, 60) if yellow else (196, 200, 204), False)
    self.trail.append((pose.x, pose.y))
    if len(self.trail) > 1:
      poly(np.array(self.trail[-60:]), (70, 110, 170), False, 2)
    x, y = np.array(thought.model.position.x), np.array(thought.model.position.y)
    poly(np.array([pose.ahead(float(a), float(b)) for a, b in zip(x, y, strict=True)]), GOOD, False, 2)
    for c in scene.cast:
      if c.is_line:
        a, b = track.lines(c.s)
        color = INK if c.kind == "stop-sign" else {"red": BAD, "yellow": (240, 184, 72), "green": GOOD}[c.state(row.t)]
        poly(track.at(np.array([c.s, c.s]), np.array([-a, b])), color, False, 3)
        continue
      body = c.body(row.t)
      px, py = track.at(c.s, c.d)
      poly(j.corners(float(px), float(py), track.heading(c.s) + c.yaw, 0, body.length, max(body.width, 0.7)), (224, 128, 66))
    poly(j.corners(pose.x, pose.y, pose.yaw, j.FRONT - j.CAR_LENGTH, j.FRONT, j.CAR_WIDTH), BLUE)
    if row.lead_p > 0.5:
      px, py = pose.ahead(row.lead_x, 0.0)
      cx, cy = at([(px, py)])[0]
      cv2.drawMarker(image, (int(cx), int(np.clip(cy, 8, SCREEN.height - 8))), BLUE, cv2.MARKER_DIAMOND, 12, 2)
    write(image, "from above", (12, 24), 0.45, SOFT)
    write(image, f"line {min(row.line_left, row.line_right):.2f} m", (12, SCREEN.height - 34), 0.45, BAD if min(row.line_left, row.line_right) < 0 else SOFT)
    if scene.world.kind == "recorded":
      write(image, f"off the recording {row.off_right:+.1f} m", (12, SCREEN.height - 14), 0.45, BAD if abs(row.off_right) > j.FAR_OFF[0] else SOFT)
    return image

  def close(self) -> None:
    if self.process.stdin is not None:
      self.process.stdin.close()
    self.process.wait()
