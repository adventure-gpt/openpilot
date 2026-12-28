"""The drive preview on the 3X: the installed recording, how it is read, and, in a process of its own, every button of the real page."""
import os
import subprocess
import sys
import unittest

import numpy as np

from openpilot.common.basedir import BASEDIR
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.common.test import OpenpilotTestCase
from openpilot.whiskers import drive_preview as preview
from openpilot.whiskers.drives import Segment
from openpilot.whiskers.playback import still

NAV = ("navInstruction", "navRoute")


class RecordingTest(OpenpilotTestCase):
  @classmethod
  def setUpClass(cls):
    super().setUpClass()
    cls.recording = preview.Recording()
    cls.recording.load()


class TestRecording(RecordingTest):
  def test_it_comes_with_the_installation(self):
    """As ordinary files: the 3X needs no download, and no Git LFS, to have them."""
    files = [preview.FOLDER / name for name in preview.FILES]
    assert sorted(path.name for path in preview.FOLDER.iterdir()) == sorted(preview.FILES)
    assert sum(path.stat().st_size for path in files) < 10_000_000
    for path in files:
      assert not path.read_bytes()[:40].startswith(b"version https://git-lfs"), path
    said = subprocess.run(["git", "check-attr", "filter", "--", *map(str, files)], cwd=BASEDIR, capture_output=True, text=True, check=True).stdout
    assert said.count("filter: unset") == len(files), said
    tracked = subprocess.run(["git", "ls-files", "--", *map(str, files)], cwd=BASEDIR, capture_output=True, text=True, check=True).stdout.split()
    assert len(tracked) == len(files), f".gitignore leaves out .mp4 and .zst files elsewhere; only these are in git: {tracked}"

  def test_the_two_drives(self):
    without, navigating = self.recording.tracks(False), self.recording.tracks(True)
    assert not set(NAV) & without.keys() and set(NAV) <= navigating.keys()
    for tracks in (without, navigating):
      assert tracks["carState"].frames == list(range(self.recording.frames)), "every picture has its speed"
      assert len(tracks["modelV2"].frames) > 0.98 * self.recording.frames
      assert all(event.selfdriveState.enabled for event in tracks["selfdriveState"].events)
    assert without["carState"] is navigating["carState"], "it is one drive"
    models = {on: {str(e.whiskersModelState.activeModel) for e in self.recording.tracks(on)["whiskersModelState"].events} for on in (False, True)}
    assert models[False] == {"stock"} and "knav" in models[True]
    assert any(e.whiskersModelState.routeConditioned for e in navigating["whiskersModelState"].events), "the route model was given the route"
    assert not any(e.whiskersModelState.routeConditioned for e in without["whiskersModelState"].events)

  def test_nothing_private(self):
    CP = self.recording.tracks(False)["carParams"].events[0].carParams
    assert CP.carVin == "" and not len(CP.carFw)
    services = self.recording.tracks(True).keys()
    assert not {"driverStateV2", "driverMonitoringState", "initData", "can", "sendcan", "cabinCameraState"} & services, services

  def test_the_video(self):
    segment = Segment(str(self.recording.video), 0.0, self.recording.duration)
    for seconds in (0.0, 30.0, 59.0):
      assert still(segment, seconds, 672, 380) is not None, seconds
    changes = [frame for frame in range(1, self.recording.frames) if self.recording.wide(frame) != self.recording.wide(frame - 1)]
    assert 0 < len(changes) < 6 and not self.recording.wide(0), "the wide camera is for low speed"
    speeds = [event.carState.vEgo for event in self.recording.tracks(False)["carState"].events]
    assert max(v for frame, v in enumerate(speeds) if self.recording.wide(frame)) < 11 < max(speeds)

  def test_the_map(self):
    from openpilot.selfdrive.navigation.pmtiles import PMTiles
    from openpilot.selfdrive.navigation.tile_sources import LocalTiles
    archive = PMTiles(LocalTiles(self.recording.map))
    coordinates = self.recording.tracks(True)["navRoute"].events[-1].navRoute.coordinates
    for point in (coordinates[0], coordinates[len(coordinates) // 2], coordinates[-1]):
      n = 2 ** 15
      x, latitude = (point.longitude + 180) / 360 * n, np.radians(point.latitude)
      y = (1 - np.arcsinh(np.tan(latitude)) / np.pi) / 2 * n
      assert archive.get(15, int(x), int(y)), "the route leaves the map"

  def test_refused(self):
    with self.assertRaises(FileNotFoundError):
      preview.Recording(preview.FOLDER / "nothing").load()


class TestMessages(RecordingTest):
  SERVICES = ["carState", "modelV2", "selfdriveState", "extrinsicsCalibration", "navInstruction", "navRoute", "onroadEvents", "pandaStates"]

  def test_forward_and_back(self):
    messages, tracks = preview.RecordedMessages(self.SERVICES), self.recording.tracks(True)
    messages.show(tracks, 100, jumped=True)
    assert messages.updated["carState"] and messages.updated["navRoute"], "after a jump everything is new"
    assert messages["carState"].vEgo == tracks["carState"].events[100].carState.vEgo
    messages.show(tracks, 101, jumped=False)
    assert messages.updated["carState"] and not messages.updated["navRoute"]
    messages.hold()
    assert not any(messages.updated.values()) and messages.alive["carState"] and messages.valid["carState"]
    messages.show(self.recording.tracks(False), 101, jumped=True)
    assert not messages.seen["navRoute"] and not len(messages["navRoute"].coordinates), "the other drive has no route"
    assert not messages.seen["pandaStates"] and not len(messages["pandaStates"]), "what the recording doesn't have is empty, as before a first message"

  def test_it_cant_reach_anything(self):
    messages = preview.RecordedMessages(self.SERVICES)
    assert not hasattr(messages, "sock") and not hasattr(messages, "update")


class TestPage(unittest.TestCase):
  def test_page(self):
    """In its own process: the screen's size and the messages' prefix are fixed when the UI is imported."""
    with OpenpilotPrefix():
      env = os.environ | {"RAYLIB_BACKEND": "headless", "BIG": "1", "OFFSCREEN": "1", "SCALE": "1"}
      run = subprocess.run([sys.executable, "-m", "unittest", "-v", "openpilot.whiskers.tests.preview_page"], env=env, cwd=BASEDIR, capture_output=True,
                           text=True, timeout=300)
    print("\n".join(line for line in run.stderr.splitlines() if line.endswith(("ok", "FAIL", "ERROR")) or line.startswith("Ran ")))
    assert run.returncode == 0, run.stderr[-6000:]
    assert "Ran 0 tests" not in run.stderr


if __name__ == "__main__":
  unittest.main()
