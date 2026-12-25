"""Plays a recorded drive for the screen (WhiskersPilot).

ffmpeg decodes in a process of its own, at low priority and away from the core that draws the screen. A thread keeps the next half second of
pictures ready. update() is all that runs on the screen's own thread, and it never waits for anything.
"""
from __future__ import annotations

import contextlib
import os
import subprocess
import threading
from collections import deque

import ffmpeg
import numpy as np

from openpilot.common.swaglog import cloudlog
from openpilot.system.loggerd.config import CAMERA_FPS
from openpilot.whiskers.drives import Segment

# twice loggerd's qcamera, enlarged smoothly by ffmpeg: drawing only repeats pixels, and three times the size of the recording that shows
WIDTH, HEIGHT = 2 * 526, 2 * 330
FRAME = 1 / CAMERA_FPS
AHEAD = 12  # pictures kept ready, of 1 MB each
KEYFRAMES = 1.0  # seconds, more than loggerd leaves between two


def decode(path: str, at: float, *output: str) -> subprocess.Popen[bytes]:
  """Raw pictures from this many seconds into a video on, on the process's stdout."""
  # a jump in the file ends at the next keyframe after it. So jump to before the picture, and let the decoder leave out the rest
  jump = max(0.0, at - KEYFRAMES)
  command = [os.path.join(ffmpeg.BIN_DIR, "ffmpeg"), "-nostdin", "-v", "quiet", "-threads", "1", *(("-ss", f"{jump:.3f}") if jump else ()), "-i", path,
             "-map", "0:v:0", "-ss", f"{max(0.0, at - jump - FRAME / 4):.4f}", *output, "-f", "rawvideo", "pipe:1"]
  # a new process stays on the cores of the thread that starts it, and this one's is the screen's
  own = os.sched_getaffinity(0)
  others = set(range(os.cpu_count() or 1)) - own if len(own) == 1 else set()
  with contextlib.suppress(OSError):
    os.sched_setaffinity(0, others or own)
  try:
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, pipesize=1 << 20)
  finally:
    with contextlib.suppress(OSError):
      os.sched_setaffinity(0, own)
  with contextlib.suppress(OSError):
    os.setpriority(os.PRIO_PROCESS, process.pid, 10)
  return process


def stop(process: subprocess.Popen[bytes]) -> None:
  process.kill()
  if process.stdout is not None:
    process.stdout.close()
  process.wait()


def still(segment: Segment, at: float, width: int, height: int) -> np.ndarray | None:
  """One picture as RGBA."""
  process = decode(segment.path, at, "-frames:v", "1", "-s", f"{width}x{height}", "-pix_fmt", "rgba")
  try:
    assert process.stdout is not None
    data = process.stdout.read(width * height * 4)
  finally:
    stop(process)
  return np.frombuffer(data, np.uint8).reshape(height, width, 4) if len(data) == width * height * 4 else None


class Playback:
  def __init__(self, segments: tuple[Segment, ...], size: tuple[int, int] = (WIDTH, HEIGHT)):
    self.duration = segments[-1].end
    self.position = 0.0
    self.playing = True
    self.failed = False  # there is no picture in it
    self.size = size  # of the pictures, enlarged or not
    self.frame: np.ndarray | None = None  # NV12
    self.frame_time = 0.0  # where in the drive that picture is. The position moves on between two pictures

    self._segments = segments
    self._changed = threading.Condition()
    self._frames: deque[tuple[float, bytes]] = deque()
    self._wanted: float | None = 0.0  # where the thread should start over
    self._finished = False  # nothing comes after what is ready
    self._closed = False
    self._first = True  # the next picture is the first one after a jump
    self._zero: float | None = None  # when, on update()'s clock, the drive would have started
    self._thread = threading.Thread(target=self._run, daemon=True)
    self._thread.start()

  @property
  def ended(self) -> bool:
    return not self.playing and self.position >= self.duration

  def toggle(self) -> None:
    if self.ended:
      self.seek(0.0)
    self.playing, self._zero = not self.playing, None

  def seek(self, position: float) -> None:
    """Shows the picture there as soon as it is decoded, playing or not."""
    with self._changed:
      self.position = self._wanted = min(max(position, 0.0), max(self.duration - 2 * FRAME, 0.0))
      self._frames.clear()
      self._finished, self._first = False, True
      self._changed.notify()

  def close(self) -> None:
    with self._changed:
      self._closed = True
      self._frames.clear()
      self._changed.notify()
    self.frame = None  # now, since the screen's process runs without a garbage collector

  def update(self, now: float) -> bool:
    """Moves on to the picture for this moment. Whether it is a new one."""
    with self._changed:
      if self._wanted is not None or (self._first and not self._frames and not self._finished):
        return False  # on its way
      shown = None
      if self._first:
        self._first, self._zero = False, None
        if self._frames:
          shown = self._frames.popleft()
          self.position = shown[0]
        else:
          self.failed, self.playing = self.frame is None, False
      elif self.playing:
        if self._zero is None:
          self._zero = now - self.position
        due = now - self._zero
        while self._frames and self._frames[0][0] <= due + FRAME / 4:
          shown = self._frames.popleft()
        if self._frames:
          self.position = due
        elif self._finished:
          self.position = min(due, self.duration)
          self.playing = self.position < self.duration
        else:  # the decoder is late, so time waits for it
          self.position = min(due, (shown[0] if shown else self.position) + FRAME)
          self._zero = now - self.position
      if shown is None:
        return False
      self._changed.notify()
    self.frame_time, self.frame = shown[0], np.frombuffer(shown[1], np.uint8)
    return True

  def _interrupted(self) -> bool:
    return self._closed or self._wanted is not None

  def _run(self) -> None:
    while True:
      with self._changed:
        self._changed.wait_for(self._interrupted)
        if self._closed:
          return
        assert self._wanted is not None
        position, self._wanted = self._wanted, None
      try:
        for segment in self._segments:
          if segment.end > position and not self._decode(segment, max(0.0, position - segment.start)):
            break
        else:
          with self._changed:
            self._finished = not self._interrupted()
      except Exception:
        cloudlog.exception("couldn't play a recording")
        with self._changed:
          self._finished = True

  def _decode(self, segment: Segment, at: float) -> bool:
    """Whether it got to the end of the segment, and not only to the next jump."""
    width, height = self.size
    frame_bytes = width * height * 3 // 2  # NV12
    # at a constant rate, so that the number of a picture says when it is due, whatever the recording left out
    process = decode(segment.path, at, "-fps_mode", "cfr", "-r", str(CAMERA_FPS), "-s", f"{width}x{height}", "-sws_flags", "bicubic",
                     "-pix_fmt", "nv12")
    try:
      assert process.stdout is not None
      time_in = at
      while time_in < segment.duration - FRAME / 2 and len(data := process.stdout.read(frame_bytes)) == frame_bytes:
        with self._changed:
          self._changed.wait_for(lambda: self._interrupted() or len(self._frames) < AHEAD)
          if self._interrupted():
            return False
          self._frames.append((segment.start + time_in, data))
        time_in += FRAME
      return True
    finally:
      stop(process)
