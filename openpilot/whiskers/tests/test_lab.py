"""The parts of the evaluation and training lab that run without a GPU or datasets."""
import io
import tarfile
import tempfile
import unittest
from pathlib import Path

import numpy as np

from openpilot.common.transformations.camera import DEVICE_CAMERAS
from openpilot.common.transformations.orientation import rot_from_euler
from openpilot.selfdrive.navigation.route import METERS_PER_DEGREE
from openpilot.tools.whiskers.lab import pull_drives
from openpilot.tools.whiskers.lab.driver import Warp, at_time, wrap_degrees
from openpilot.tools.whiskers.lab.find_turns import find
from openpilot.tools.whiskers.lab.label_drives import gps_delay, motion_delay, ned_to_ecef
from openpilot.tools.whiskers.lab.route_eval import corner, offset, simplify
from openpilot.tools.whiskers.lab.segments import Segment

LISTING = """100 0000002a--aaaaaaaaaa--0/rlog.zst
100 0000002b--bbbbbbbbbb--0/rlog.zst
5000 0000002b--bbbbbbbbbb--0/fcamera.hevc
100 0000002b--bbbbbbbbbb--10/rlog.zst
100 0000002b--bbbbbbbbbb--2/rlog.zst
50 0000002b--bbbbbbbbbb--11/rlog.zst
0 0000002b--bbbbbbbbbb--11/rlog.lock
10 boot/file with spaces.zst
"""


class TestPullDrives(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder = Path(folder.name)

  def test_listing(self):
    segments = pull_drives.parse_listing(LISTING)
    assert "0000002b--bbbbbbbbbb--11" not in segments, "still recording"
    assert "boot" not in segments
    assert pull_drives.newest_drives(segments, 1) == ["0000002b--bbbbbbbbbb"]

  def test_only_missing_files_in_order(self):
    segments = pull_drives.parse_listing(LISTING)
    drive = pull_drives.newest_drives(segments, 1)
    done = self.folder / "0000002b--bbbbbbbbbb--0"
    done.mkdir()
    (done / "rlog.zst").write_bytes(b"x" * 100)
    (done / "fcamera.hevc").write_bytes(b"x" * 10)  # interrupted
    names = [n for n, _ in pull_drives.missing(segments, drive, pull_drives.LOGS + pull_drives.VIDEO, self.folder)]
    assert names == [f"0000002b--bbbbbbbbbb--{f}" for f in ("0/fcamera.hevc", "2/rlog.zst", "10/rlog.zst")]

  def test_receive_ignores_paths_outside_the_folder(self):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as tar:
      for name in ("seg--0/rlog.zst", "../evil", "/etc/evil", "seg--0/a/b"):
        info = tarfile.TarInfo(name)
        info.size = 4
        tar.addfile(info, io.BytesIO(b"data"))
    stream.seek(0)
    pull_drives.receive(stream, self.folder / "drives", 4)
    assert [str(p.relative_to(self.folder)) for p in self.folder.rglob("*") if p.is_file()] == ["drives/seg--0/rlog.zst"]

  def test_records(self):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as tar:
      for name in ("realdata_records/0000002b--bbbbbbbbbb.json", "realdata_records/../evil", "realdata_records/a/b"):
        member = tarfile.TarInfo(name)
        member.size = 2
        tar.addfile(member, io.BytesIO(b"{}"))
    target = self.folder / "drives_records"
    assert pull_drives.receive_records(stream.getvalue(), target) == 1
    assert [path.name for path in target.iterdir()] == ["0000002b--bbbbbbbbbb.json"] and not (self.folder / "evil").exists()


class TestGeometry(unittest.TestCase):
  def test_future_is_forward_right_down(self):
    """Driving straight north and then bearing right must come out as +x, then +y."""
    t = np.arange(200) / 20
    heading = np.where(t < 5, 0., (t - 5) * 0.2)
    velocity = 10 * np.stack((np.cos(heading), np.sin(heading), np.zeros_like(t)), axis=1)
    ned = np.cumsum(velocity, axis=0) / 20
    to_ecef = ned_to_ecef(40., -100.)
    rotations = np.array([to_ecef @ rot_from_euler([0., 0., h]) for h in heading])
    seg = Segment(Path("x"), t, ned @ to_ecef.T + 1e6, rotations, velocity @ to_ecef.T, np.zeros(3), "tizi", (1928, 1208), True)
    ahead = seg.future(0, np.array([2., 4., 8.]))
    np.testing.assert_allclose(ahead[:2], [[20, 0, 0], [40, 0, 0]], atol=1e-6)
    assert ahead[2, 1] > 5 and abs(ahead[2, 2]) < 1e-6

  def test_intersection_corner(self):
    start = np.array([0.01, 40.])
    turn = corner(start, 0., offset(offset(start, 0., 30.), 90., 25.), 90.)
    np.testing.assert_allclose((turn - offset(start, 0., 30.)) * METERS_PER_DEGREE, 0, atol=0.05)
    assert corner(start, 0., offset(start, 0., 50.), 0.) is None, "parallel lines don't meet"

  def test_simplify_keeps_the_corner(self):
    a = np.array([[0., 0.]])
    path = np.vstack([a + [0, i * 1e-5] for i in range(50)] + [a + [i * 1e-5, 49e-5] for i in range(1, 50)])
    np.testing.assert_allclose(simplify(path, 1.0), [[0, 0], [0, 49e-5], [49e-5, 49e-5]], atol=1e-9)

  def test_find_turns(self):
    t = np.arange(1200) / 20
    speed = np.full(1200, 8.)
    for sign in (1, -1):
      heading = np.radians(np.clip((t - 25) * 15, 0, 90)) * sign
      xy = np.cumsum(np.stack((np.sin(heading), np.cos(heading)), axis=1) * 8 / 20, axis=0)
      turns = find(t, xy / METERS_PER_DEGREE, speed)
      assert len(turns) == 1 and abs(turns[0]["change"] - 90 * sign) < 5 and abs(turns[0]["frame"] / 20 - 25) < 1
    straight = np.stack((np.zeros(1200), t * 8), axis=1) / METERS_PER_DEGREE
    assert find(t, straight, speed) == []

  def test_warp_shape_and_horizon(self):
    camera = DEVICE_CAMERAS[("tizi", "ar0231")].narrow_road
    warp = Warp(np.zeros(3), camera.intrinsics, False, camera.width, camera.height)
    ramp = np.repeat(np.linspace(0, 255, camera.height).astype(np.uint8)[:, None], camera.width, axis=1)
    out = warp(ramp, ramp[::2, ::2], ramp[::2, ::2])
    assert out.shape == (6, 128, 256) and out.dtype == np.uint8
    assert np.all(np.diff(out[0, :, 128].astype(int)) >= 0), "up stays up"
    assert abs(int(out[4, 64, 128]) - int(out[0, 64, 128])) < 4, "luma and chroma line up"

  def test_plan_interpolation(self):
    from openpilot.selfdrive.modeld.constants import ModelConstants
    t = np.array(ModelConstants.T_IDXS)
    np.testing.assert_allclose(at_time(np.stack((t * 10, t), axis=1), 3.0), [30, 3], atol=1e-6)
    assert list(wrap_degrees([190, -190, 10])) == [-170, 170, 10]


class TestDelays(unittest.TestCase):
  def test_recovers_logged_delays(self):
    t = np.arange(0, 60, 0.01)
    speed = lambda x: 12 + 4 * np.sin(x / 4)  # noqa: E731
    yaw = lambda x: 0.8 * np.sin(x / 7)  # noqa: E731
    gps_t = np.arange(1, 59, 0.1)
    logged_gps, logged_motion = gps_t + 0.2, t + 0.1
    delay = gps_delay(logged_gps, speed(gps_t), t, speed(t))
    self.assertAlmostEqual(delay, 0.2, delta=0.021)
    found = motion_delay(logged_gps - delay, np.degrees(yaw(gps_t)) % 360, np.ones(len(gps_t), bool), logged_motion, yaw(t), delay)
    self.assertAlmostEqual(found, 0.1, delta=0.041)


if __name__ == "__main__":
  unittest.main()
