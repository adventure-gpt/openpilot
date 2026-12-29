"""The desktop lab tools (IDEAS.md 19, 33, 36 to 39, 44, 45, 47, 48), with real cereal messages and no graphics card, model download or dataset."""
import json
import os
import pickle
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import numpy as np

from opendbc.car.hyundai.values import CAR as HYUNDAI
from opendbc.car.car_helpers import interfaces
import openpilot.cereal.messaging as messaging
from openpilot.common.transformations.model import medmodel_intrinsics
from openpilot.selfdrive.modeld.constants import ModelConstants, Plan
from openpilot.tools.lib.logreader import save_log
from openpilot.tools.whiskers.lab import big_model_check, dm_review, dream_car, drive_search, experiments, hugsim_client, idle, library, sign_check
from openpilot.tools.whiskers.lab import lane_replay, takeover_suite
from openpilot.tools.whiskers.lab.modelrun import Step

GEAR_DRIVE = "drive"


def event(service: str, t: float, valid: bool = True):
  msg = messaging.new_message(service, valid=valid)
  msg.logMonoTime = int(1e9 + t * 1e9)
  return msg


def car_state(t: float, v: float = 20.0, **fields):
  msg = event("carState", t)
  msg.carState.vEgo = v
  msg.carState.gearShifter = GEAR_DRIVE
  for name, value in fields.items():
    setattr(msg.carState, name, value)
  return msg


def driver_state(t: float, service: str = "driverStateV2", face: float = 1.0, yaw: float = 0.0, sunglasses: float = 0.0, phone: float = 0.0):
  msg = event(service, t)
  state = getattr(msg, service)
  for side in (state.leftDriverData, state.rightDriverData):
    side.faceProb = face
    side.faceOrientation = [0.0, yaw, 0.0]
    side.faceOrientationStd = [0.01, 0.01, 0.01]
    side.facePosition = [0.0, 0.0]
    side.facePositionStd = [0.01, 0.01]
    side.leftEyeProb = side.rightEyeProb = 1.0
    side.sunglassesProb = sunglasses
    side.phoneProb = phone
  return msg


def drive_log(folder: Path, seconds: float, driver, engaged: bool = True, service: str = "driverStateV2", car=lambda t: {}) -> None:
  """driver(t) gives the driver state at t."""
  messages = []
  for i in range(int(seconds * 20)):
    t = i / 20
    if i % 20 == 0:
      selfdrive = event("selfdriveState", t)
      selfdrive.selfdriveState.enabled = engaged
      messages.append(selfdrive)
    messages.append(car_state(t + 0.001, **car(t)))
    messages.append(driver_state(t + 0.002, service, **driver(t)))
  folder.mkdir(parents=True, exist_ok=True)
  save_log(str(folder / "rlog.zst"), [m.as_reader() for m in messages])


class Folder(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder = Path(folder.name)


def make_video(path: Path, seconds: int = 3, color: str = "") -> None:
  """A small road video: one color, or bars that move."""
  def frame(i: int) -> np.ndarray:
    out = np.zeros((330, 526, 3), np.uint8)
    if color:
      out[..., ("red", "green", "blue").index(color)] = 230
    else:
      out[:] = ((np.arange(526) + 4 * i) % 256)[None, :, None]
    return out
  library.encode((frame(i) for i in range(20 * seconds)), path)


class TestLibrary(Folder):
  def test_layouts(self):
    for name in ("0000002b--abc--0", "0000002b--abc--1", "route--x/0", "lonely"):
      (self.folder / name).mkdir(parents=True)
      (self.folder / name / "rlog.zst").write_bytes(b"x")
    (self.folder / "0000002b--abc--1" / "qlog.zst").write_bytes(b"x")
    drives = library.drives(self.folder)
    assert sorted(drives) == ["0000002b--abc", "lonely", "route--x"]
    assert [m.number for m in drives["0000002b--abc"]] == [0, 1]
    assert library.drive_folder(drives["route--x"]) == self.folder / "route--x"
    assert library.drive_folder(drives["0000002b--abc"]) == self.folder / "0000002b--abc--0"

  def test_a_qlog_alone_is_not_a_log(self):
    (self.folder / "a--b--0").mkdir()
    (self.folder / "a--b--0" / "qlog.zst").write_bytes(b"x")
    assert library.drives(self.folder) == {}

  def test_videos_prefer_the_small_one_and_skip_the_cabin(self):
    seg = self.folder / "a--b--0"
    seg.mkdir()
    for name in ("qcamera.ts", "fcamera.hevc", "dcamera.hevc", "ecamera.hevc"):
      (seg / name).write_bytes(b"x")
    dashcam = self.folder / "2026-01-02 08.00 (c--d)"
    dashcam.mkdir()
    (dashcam / "003.ts").write_bytes(b"x")
    found = [(p.name, drive, minute) for p, drive, minute in library.videos(self.folder)]
    assert found == [("qcamera.ts", "a--b", 0), ("003.ts", "c--d", 3)]

  def test_pictures(self):
    make_video(self.folder / "v.ts")
    pictures = list(library.pictures(self.folder / "v.ts"))
    assert len(pictures) == 3 and pictures[0][1].shape == (330, 526, 3)
    assert len(list(library.planes(self.folder / "v.ts"))) == 60
    assert library.jpeg(pictures[0][1])[:2] == b"\xff\xd8"


class TestIdle(unittest.TestCase):
  def test_busy(self):
    assert not idle.why_busy(5.0, (0.0, 500.0))
    assert "graphics card" in idle.why_busy(5.0, (80.0, 500.0))
    assert "graphics memory" in idle.why_busy(5.0, (2.0, 6000.0))
    assert not idle.why_busy(5.0, (2.0, 6000.0), own_gpu_mb=5000.0), "what we hold ourselves doesn't count"
    assert "processor" in idle.why_busy(90.0, None)
    assert "processor" in idle.why_busy(5.0, None, windows=90.0)
    assert not idle.why_busy(None, None), "nothing to measure with"
    assert idle.parse_gpu("12, 3456\n") == (12.0, 3456.0) and idle.parse_gpu("no") is None

  def test_waits_and_goes_on(self):
    answers, said, naps = iter(["the graphics card is busy", "still", ""]), [], []
    idle.wait_until_idle(said.append, lambda: next(answers), naps.append)
    assert len(naps) == 2 and said == ["waiting: the graphics card is busy", "going on"]


class TestDmReview(Folder):
  def review(self, seconds, driver, **kwargs):
    drive_log(self.folder / "a--b--0", seconds, driver, **kwargs)
    return dm_review.review(self.folder, dm_review.TIMINGS, say=lambda *_: None)["results"]

  def test_attentive_driver_gets_nothing(self):
    results = self.review(30, lambda t: {})
    assert results["upstream"]["alerts"] == 0 and abs(results["upstream"]["hours"] - 30 / 3600) < 2 / 3600

  def test_a_mirror_look_is_a_likely_wrong_complaint_and_patience_removes_it(self):
    results = self.review(30, lambda t: {"yaw": 0.9} if 10 < t < 16 else {})
    alerts = results["upstream"]["list"]
    assert [a["reason"] for a in alerts] == ["mirror or shoulder check"], alerts
    assert alerts[0]["likely_wrong"] and 14 < alerts[0]["at"] < 17
    assert results["very patient"]["alerts"] == 0
    assert results["upstream"]["likely_wrong_per_hour_by_reason"]["mirror or shoulder check"] > 100

  def test_a_phone_is_a_right_complaint_and_ends_in_a_lockout(self):
    results = self.review(60, lambda t: {"phone": 0.9} if t > 5 else {})  # the first lockout lasts a minute, and ends after this
    upstream = results["upstream"]
    assert upstream["list"][0]["reason"] == "phone" and not upstream["list"][0]["likely_wrong"]
    assert upstream["list"][0]["level"] == 3 and upstream["lockouts"] == 1 and upstream["list"][0]["lockout"], upstream
    assert upstream["by_level"]["3"] == 1

  def test_glasses(self):
    results = self.review(30, lambda t: {"face": 0.2, "sunglasses": 0.95})
    assert results["upstream"]["list"][0]["reason"] == "glasses"

  def test_one_hand(self):
    results = self.review(30, lambda t: {"face": 0.2}, car=lambda t: {"steeringTorque": 60.0 if int(t * 4) % 2 else 40.0})
    assert results["upstream"]["list"][0]["reason"] == "one hand on the wheel"
    results = self.review(30, lambda t: {"face": 0.2})
    assert results["upstream"]["list"][0]["reason"] == "face not seen, hands not felt"

  def test_shadow_messages_are_read_and_never_engaged_means_always(self):
    drive_log(self.folder / "a--b--0", 30, lambda t: {"phone": 0.9}, engaged=False, service="whiskersShadowDriverState")
    report = dm_review.review(self.folder, dm_review.TIMINGS, say=lambda *_: None)
    assert report["results"]["upstream"]["alerts"] > 0
    logged = dm_review.review(self.folder, dm_review.TIMINGS, engaged="logged", say=lambda *_: None)
    assert logged["results"]["upstream"]["alerts"] == 0 and logged["results"]["upstream"]["hours"] == 0

  def test_a_drive_without_the_driver_is_listed(self):
    folder = self.folder / "a--b--0"
    folder.mkdir()
    save_log(str(folder / "rlog.zst"), [car_state(0).as_reader()])
    report = dm_review.review(self.folder, dm_review.TIMINGS, say=lambda *_: None)
    assert report["drives"] == 0 and report["without_driver_data"] == ["a--b"]
    assert dm_review.main([str(self.folder)]) == 1

  def test_report_and_timings(self):
    drive_log(self.folder / "a--b--0", 20, lambda t: {})
    assert dm_review.main([str(self.folder), "--timing", "mine:vision=1/2/3"]) == 0
    assert "mine" in json.loads((self.folder / "dm_review.json").read_text())["results"]
    assert dm_review.parse_timing("x:wheel=20/30/40") == ("x", {"wheel": (20.0, 30.0, 40.0)})
    for bad in ("x", "x:vision=3/2/1", "x:vision=1/2", "x:eyes=1/2/3", ":vision=1/2/3"):
      with self.assertRaises(ValueError):
        dm_review.parse_timing(bad)
    assert dm_review.settings_for({})._VISION_POLICY_ALERT_1_TIMEOUT == 5.0, "upstream's own numbers are untouched"


class FakeSiglip:
  """Pictures that are mostly red look like 'red'."""
  calls = 0

  def images(self, pictures):
    self.calls += 1
    out = np.array([p.reshape(-1, 3).mean(axis=0) for p in pictures])
    return out / np.linalg.norm(out, axis=1, keepdims=True)


class TestDriveSearch(Folder):
  def test_index_is_incremental_and_search_finds_the_moment(self):
    make_video(self.folder / "a--b--0" / "qcamera.ts", color="blue")
    make_video(self.folder / "a--b--1" / "qcamera.ts", color="red")
    model = FakeSiglip()
    assert drive_search.index_drives(self.folder, model, "fake", say=lambda *_: None, limit=1) == (1, 1), "stopped half way"
    assert drive_search.index_drives(self.folder, model, "fake", say=lambda *_: None) == (1, 0), "goes on where it was"
    before = model.calls
    assert drive_search.index_drives(self.folder, model, "fake", say=lambda *_: None) == (0, 0) and model.calls == before
    hits = drive_search.Index(self.folder, "fake").search(np.array([1.0, 0.0, 0.0]), top=5)
    assert hits[0]["drive"] == "a--b" and hits[0]["minute"] == 1 and drive_search.clock(hits[0]).startswith("1:0")
    assert len(hits) == 2, "one hit per moment"
    page = drive_search.page(self.folder, {"red <things>": hits[:1]})
    assert "data:image/jpeg;base64," in page and "red &lt;things&gt;" in page and "http" not in page
    assert drive_search.Index(self.folder, "another model").files == {}

  def test_changed_and_deleted_videos(self):
    video = self.folder / "a--b--0" / "qcamera.ts"
    make_video(video, seconds=2)
    model = FakeSiglip()
    drive_search.index_drives(self.folder, model, "fake", say=lambda *_: None)
    make_video(video, seconds=4)
    assert drive_search.index_drives(self.folder, model, "fake", say=lambda *_: None) == (1, 0)
    video.unlink()
    drive_search.index_drives(self.folder, model, "fake", say=lambda *_: None)
    assert drive_search.Index(self.folder, "fake").files == {} and not list((self.folder / drive_search.FOLDER).glob("*.npy"))

  def test_broken_video_is_skipped(self):
    (self.folder / "a--b--0").mkdir()
    (self.folder / "a--b--0" / "qcamera.ts").write_bytes(b"not a video")
    assert drive_search.index_drives(self.folder, FakeSiglip(), "fake", say=lambda *_: None) == (0, 1)


def outputs(speed: float = 20.0, stop_at: float | None = None, lead=None, accel: float = 0.0) -> dict:
  """A model's parsed outputs: cruising, unless told it plans to stop `stop_at` meters ahead or sees a lead (distance, speed)."""
  t = np.array(ModelConstants.T_IDXS)
  plan = np.zeros((1, 33, 15))
  if stop_at is None:
    v, x = np.full(33, speed), speed * t
  else:
    a = speed ** 2 / (2 * stop_at)
    v = np.maximum(speed - a * t, 0.0)
    x = np.where(v > 0, speed * t - a * t ** 2 / 2, stop_at)
    plan[0, :, Plan.ACCELERATION.start] = np.where(v > 0, -a, 0.0)
  plan[0, :, Plan.VELOCITY.start], plan[0, :, Plan.POSITION.start] = v, x
  out = {"plan": plan, "plan_stds": np.zeros_like(plan), "lane_lines": np.zeros((1, 4, 33, 2)), "lane_lines_stds": np.zeros((1, 4, 33, 2)),
         "lane_lines_prob": np.zeros((1, 8)), "road_edges": np.zeros((1, 2, 33, 2)), "road_edges_stds": np.zeros((1, 2, 33, 2)),
         "lead": np.zeros((1, 3, 6, 4)), "lead_stds": np.ones((1, 3, 6, 4)), "lead_prob": np.zeros((1, 3)), "desire_state": np.zeros((1, 8)),
         "desire_pred": np.zeros((1, 4, 8)), "meta": np.zeros((1, 55)), "action": np.array([[0.0, accel]])}
  if lead is not None:
    out["lead"][0, :, :, 0], out["lead"][0, :, :, 2] = lead
    out["lead_prob"][:] = 0.99
  return out


def step(t: float, v: float, **kwargs) -> Step:
  out = outputs(v, **kwargs)
  return Step(t, v, out, None, 0.0, accel=float(out["action"][0, 1]))


class TestBigModel(unittest.TestCase):
  def test_who_sees_what(self):
    cruise, stops = big_model_check.view(step(0, 20)), big_model_check.view(step(0, 20, stop_at=60, accel=-3))
    assert cruise.stop_distance == float("inf") and 55 < stops.stop_distance <= 61
    assert big_model_check.disagreements(20, cruise, cruise) == []
    assert big_model_check.disagreements(20, stops, stops) == []
    ((kind, seer, score),) = big_model_check.disagreements(20, cruise, stops)
    assert (kind, seer) == ("stop", "big") and score > 2
    car = big_model_check.view(step(0, 20, lead=(50, 0)))
    assert big_model_check.disagreements(20, car, cruise)[0][:2] == ("stopped_car", "stock")
    assert big_model_check.disagreements(20, cruise, big_model_check.view(step(0, 20, lead=(50, 8))))[0][:2] == ("slowing_car", "big")
    assert big_model_check.disagreements(1.0, cruise, stops) == [], "standing still"

  def test_moments(self):
    found, current = [], {}
    for t, score in ((1.0, 1.0), (1.05, 3.0), (1.1, 2.0), (30.0, 1.0)):
      big_model_check.add(current, found, ("stop", "big"), big_model_check.Moment("stop", "big", t, t, t, 0, score, 45, {}, {}))
    found += current.values()
    assert [(m.t, m.score, m.frames) for m in found] == [(1.05, 3.0, 3), (30.0, 1.0, 1)]


class TestSigns(unittest.TestCase):
  def test_distance_and_red(self):
    assert abs(sign_check.distance("stop sign", (0, 0, 30, 30), 2648) - 66.2) < 0.1
    picture = np.zeros((100, 100, 3), np.uint8)
    picture[12:22, 45:55] = (255, 20, 20)
    assert sign_check.is_red(picture, (40, 10, 60, 50))
    picture[:] = 0
    picture[35:45, 45:55] = (20, 255, 60)
    assert not sign_check.is_red(picture, (40, 10, 60, 50))
    assert not sign_check.is_red(picture, (200, 200, 220, 240)), "outside the picture"

  def test_detections_are_filtered(self):
    picture = np.zeros((400, 800, 3), np.uint8)
    boxes = [("stop sign", 0.9, (500, 100, 540, 140)), ("stop sign", 0.9, (500, 100, 505, 140)), ("car", 0.99, (300, 200, 500, 300)),
             ("stop sign", 0.3, (500, 100, 540, 140)), ("traffic light", 0.8, (2, 10, 12, 40))]
    found = sign_check.detections(picture, lambda _: boxes, 1000.0)
    assert [(d.label, d.distance) for d in found] == [("stop sign", 18.8)], "turned away, another thing, unsure and far to the side are left out"

  def approach(self, plan_speed: float, accel: float, car_speed: float = 12.0, label: str = "stop sign", red: int = 0):
    approaches: list = []
    for i in range(12):
      t = i * 0.25
      sign_check.track(approaches, sign_check.Detection(label, 0.9, (0, 0, 1, 1), 40 - 3 * i, bool(red)), t)
    assert len(approaches) == 1
    speeds = [(t / 10, car_speed) for t in range(100)]
    return sign_check.judge(approaches[0], speeds, [(t / 10, plan_speed, accel) for t in range(100)])

  def test_verdicts(self):
    assert self.approach(12.0, 0.0).verdict == "ignored by the model"
    assert self.approach(0.5, -2.0).verdict == "the model planned a stop"
    assert self.approach(8.0, -1.0).verdict == "the model slowed, without planning a stop"
    assert self.approach(12.0, 0.0, car_speed=1.0).verdict == "already nearly stopped"
    assert self.approach(12.0, 0.0, label="traffic light").verdict == "not seen red"
    assert self.approach(12.0, 0.0, label="traffic light", red=1).verdict == "ignored by the model"


class TestTakeover(Folder):
  def steps(self, a_target: float, speed: float = 15.0, curvature: float = 0.0):
    return [Step(i / 20, speed, {}, None, 0.0, a_target=a_target, plan_speeds=np.full(17, speed), curvature=curvature) for i in range(240)]

  def test_brake_and_gas(self):
    result = takeover_suite.judge("a", "brake", "brake", 10.0, self.steps(-2.0), [])
    assert result.in_time and result.lead_time == 5.0 and result.verdict.startswith("would have slowed")
    assert takeover_suite.judge("a", "brake", "brake", 10.0, self.steps(-0.2), []).in_time is False
    assert takeover_suite.judge("a", "gas", "gas", 10.0, self.steps(-0.2), []).in_time
    assert takeover_suite.judge("a", "gas", "gas", 10.0, self.steps(-2.0), []).in_time is False
    assert takeover_suite.judge("a", "x", "brake", 100.0, self.steps(-2.0), []).in_time is None
    assert takeover_suite.judge("a", "x", "brake", 10.0, self.steps(-2.0, speed=0.0), []).verdict == "already stopped"

  def test_steering(self):
    after = [(t / 10, 0.0 if t < 95 else 0.01) for t in range(120)]
    good = takeover_suite.judge("a", "steer", "steer", 10.0, self.steps(0.0, curvature=0.008), after)
    assert good.in_time and good.verdict == "would have steered", good
    assert takeover_suite.judge("a", "steer", "steer", 10.0, self.steps(0.0, curvature=0.0), after).in_time is False
    assert takeover_suite.judge("a", "steer", "steer", 10.0, self.steps(0.0), [(0.0, 0.0), (20.0, 0.0)]).in_time is None

  def test_what_the_driver_did(self):
    messages = [car_state(t / 10, brakePressed=t >= 100) for t in range(120)]
    assert takeover_suite.what_the_driver_did({}, messages, 10.0) == "brake"
    assert takeover_suite.what_the_driver_did({"kind": "gas override"}, messages, 10.0) == "gas"
    assert takeover_suite.what_the_driver_did({}, messages, 2.0) == "unknown"

  def test_table_compares_versions(self):
    now = [{"id": "c1", "kind": "brake", "driver": "brake", "moment": 1, "speed_mph": 30, "verdict": "v", "in_time": True, "lead_time": 1.0,
            "strongest": -2.0}]
    before = {"name": "stock", "results": [now[0] | {"in_time": False}]}
    text = takeover_suite.table(now, before)
    assert "[better]" in text and "1 of 1 in time" in text and "stock: 0 of 1" in text

  def case(self, name: str, kind: str, seconds: int = 6):
    """A case as the drive report cuts them: a Sonata driving at 15 m/s, the driver braking near the end, and a small video."""
    folder = self.folder / "cases" / name
    make_video(folder / "qcamera.ts", seconds=seconds)
    CP = interfaces[HYUNDAI.HYUNDAI_SONATA].get_non_essential_params(HYUNDAI.HYUNDAI_SONATA)
    params = event("carParams", 0)
    params.carParams = CP
    device = event("deviceState", 0)
    device.deviceState.deviceType = "tizi"
    messages = [params, device]
    for i in range(seconds * 20):
      t = i / 20 + 0.01
      camera = event("narrowRoadCameraState", t)
      camera.narrowRoadCameraState.sensor = "ar0231"
      index = event("narrowRoadEncodeIdx", t)
      index.narrowRoadEncodeIdx.segmentId = i
      controls = event("controlsState", t)
      messages += [camera, car_state(t, 15.0, brakePressed=t > seconds - 1), controls, event("radarTracks", t), index]
    save_log(str(folder / "rlog.zst"), [m.as_reader() for m in messages])
    (folder / "case.json").write_text(json.dumps({"kind": kind, "moment": seconds - 1, "driver": "braked"}))
    return folder

  def test_a_case_runs_through_the_real_planner(self):
    class Model:
      def __init__(self, **kwargs):
        self.kwargs, self.steps = kwargs, 0

      def reset(self):
        self.steps = 0

      def step(self, images, action_t, traffic):
        assert images.shape == (2, 6, 128, 256) and images.std() > 0
        self.steps += 1
        return outputs(15.0, **self.kwargs)

    folder = self.case("c1", "brake")
    stops, cruises = Model(stop_at=40, accel=-3.0), Model()
    result = takeover_suite.run_case(folder, stops)
    assert result.driver == "brake" and result.in_time and result.strongest < -1.5 and 0 < result.lead_time <= 5.0, result
    assert stops.steps > 90
    result = takeover_suite.run_case(folder, cruises)
    assert result.in_time is False and result.strongest > -0.5, result
    assert takeover_suite.cases(self.folder / "cases") == [folder]

  def test_a_broken_case_is_reported_and_the_rest_run(self):
    (self.folder / "bad").mkdir()
    (self.folder / "bad" / "case.json").write_text("{}")
    with self.assertRaises((ValueError, KeyError)):
      takeover_suite.run_case(self.folder / "bad", None)
    assert takeover_suite.main([str(self.folder / "none")]) == 1


class TestLaneReplay(unittest.TestCase):
  W, H, HEIGHT = 526, 330, 1.22

  def setUp(self):
    from openpilot.common.transformations.camera import DEVICE_CAMERAS
    camera = DEVICE_CAMERAS[("tizi", "ox03c10")].narrow_road
    self.intrinsics = np.diag([self.W / camera.width, self.H / camera.height, 1.0]) @ camera.intrinsics

  def view(self, picture: bytes, car, rpy=(0.0, 0.0, 0.0)) -> np.ndarray:
    from openpilot.common.transformations.model import calib_from_medmodel
    return lane_replay.model_image(picture, self.intrinsics @ lane_replay.seen_from(car, rpy, self.HEIGHT) @ calib_from_medmodel, self.W, self.H)

  def test_on_the_recorded_line_it_sees_what_modeld_saw(self):
    from openpilot.tools.whiskers.lab.driver import Warp
    rng, rpy = np.random.default_rng(0), (0.0, 0.03, -0.02)
    planes = [rng.integers(0, 255, shape, np.uint8) for shape in ((self.H, self.W), (self.H // 2, self.W // 2), (self.H // 2, self.W // 2))]
    seen = self.view(b"".join(p.tobytes() for p in planes), lane_replay.Car(), rpy)
    expected = Warp(np.array(rpy), self.intrinsics, False, self.W, self.H)(*planes)
    self.assertGreater(np.mean(seen == expected), 0.999)

  def test_a_car_farther_right_sees_the_line_farther_left(self):
    """A line on the road, 2 m to the right of the recorded car: seen from 0.5 m farther right it is where a line at 1.5 m would have been."""
    from openpilot.common.transformations.camera import view_frame_from_device_frame

    def road(line: float) -> bytes:
      u, v = np.meshgrid(np.arange(self.W), np.arange(self.H))
      rays = np.linalg.inv(self.intrinsics @ view_frame_from_device_frame) @ np.stack((u.ravel(), v.ravel(), np.ones(u.size)))
      y = np.where(rays[2] > 0.01 * rays[0], rays[1] / np.maximum(rays[2], 1e-6) * self.HEIGHT, 1e3)
      luma = np.where(np.abs(y - line) < 0.15, 250, 20).astype(np.uint8)
      return luma.tobytes() + bytes([128]) * (self.W * self.H // 2)
    there, moved, here = lane_replay.Car(), lane_replay.Car(), lane_replay.Car()
    moved.y = 0.5
    seen, expected = self.view(road(2.0), moved)[0], self.view(road(1.5), there)[0]
    self.assertGreater(np.mean(expected > 100), 0.01, "the line is in the picture")
    self.assertGreater(np.mean((seen > 100) == (expected > 100)), 0.97)
    self.assertLess(np.sum((seen > 100) & (self.view(road(2.0), here)[0] > 100)), 0.5 * np.sum(seen > 100), "and not where it was")

  def test_the_car_answers_late_and_only_to_a_change(self):
    car = lane_replay.Car()
    for _ in range(100):
      car.update(0.0, 15.0)
    self.assertEqual(car.y, 0.0, "nothing changed: the recorded line")
    places = []
    for _ in range(40):
      car.update(0.6 / 15.0 ** 2, 15.0)
      places.append(car.y)
    self.assertEqual(max(places[:car.steps]), 0.0)
    self.assertAlmostEqual(places[-1], 0.95 * 0.6 * 1.5 ** 2 / 2, delta=0.15)

  def rows(self, places, signal=0) -> np.ndarray:
    """A car at these places in a lane of 3.4 m, in m to the right of its middle."""
    rows = np.zeros((len(places), len(lane_replay.COLUMNS)), np.float32)
    for name, value in {"v": 15.0, "y": np.array(places), "recorded_left": -1.7, "recorded_right": 1.7, "recorded_left_prob": 0.9, "recorded_right_prob": 0.9,
                        "alone": 1, "index": np.arange(len(places)), "signal": signal}.items():
      rows[:, lane_replay.C[name]] = value
    return rows

  def test_score(self):
    places = np.zeros(600)
    places[300:320] = 0.9  # 13 cm over the right line for a second
    places[400:440] = -0.6
    s = lane_replay.score(self.rows(places))
    self.assertEqual(s["crossings"], [{"side": "right", "seconds": 1.0, "over_m": 0.13, "minute": 0, "second": 15.0}])
    self.assertAlmostEqual(s["within_15cm_s"], 1.0)
    self.assertAlmostEqual(s["within_30cm_s"], 3.0)
    self.assertAlmostEqual(s["minutes"], 0.5)
    self.assertEqual(lane_replay.score(self.rows(places), signal=True)["minutes"], 0.0)
    self.assertEqual(lane_replay.score(self.rows(places, signal=-1), signal=True)["crossings"], s["crossings"])
    self.assertEqual(lane_replay.score(self.rows(np.zeros(20)))["crossings"], [], "too short to say anything")
    unseen = self.rows(places)
    unseen[:, lane_replay.C["recorded_right_prob"]] = 0.1
    self.assertEqual(lane_replay.score(unseen)["crossings"], [], "no line, no crossing")

  def test_where_in_a_road_without_lines(self):
    rows = self.rows(np.full(400, 0.5))
    for name, value in {"recorded_left_prob": 0.05, "recorded_right_prob": 0.05, "recorded_edge_left": -4.4, "recorded_edge_right": 2.6}.items():
      rows[:, lane_replay.C[name]] = value
    s = lane_replay.score(rows)
    self.assertEqual(s["without_lines"], {"seconds": 18, "room_right_m": [1.17] * 3, "over_the_middle": 0.0})
    rows[:, lane_replay.C["y"]] = -0.1
    self.assertEqual(lane_replay.score(rows)["without_lines"]["over_the_middle"], 1.0)
    self.assertEqual(lane_replay.score(self.rows(np.zeros(400)))["without_lines"], {})

  def test_swings(self):
    t = np.arange(0, 20, 0.05)
    self.assertEqual(lane_replay.swings(0.02 * np.sin(t)), 0)
    self.assertIn(lane_replay.swings(0.2 * np.sin(np.pi * t / 2)), (9, 10))


class TestExperiments(Folder):
  def test_dry_runs_start_nothing(self):
    lab, library.LAB = library.LAB, self.folder
    try:
      for name in experiments.EXPERIMENTS:
        assert experiments.main([name, "--dry-run"]) == 0
      assert experiments.main(["list"]) == 0
      assert not (self.folder / "experiments").exists()
      assert experiments.main(["sonata", "--start"]) == 1, "its gate is shut"
      assert experiments.main(["stops", "--start"]) == 0
      assert json.loads((self.folder / "experiments" / "stops" / "stops.json").read_text()) == {"approaches": []}
    finally:
      library.LAB = lab

  def test_checks(self):
    rl = experiments.EXPERIMENTS["rl"]
    assert experiments.checks(rl, self.folder, free_gb=500, card=(0.0, 500.0), card_total=16000) == []
    problems = experiments.checks(rl, self.folder, free_gb=5, card=(0.0, 9000.0), card_total=16000)
    assert len(problems) == 2 and "GB free" in problems[0] and "graphics memory" in problems[1]
    assert "no NVIDIA" in experiments.checks(rl, self.folder, free_gb=500, card=None)[0]

  def test_the_download_script_compiles(self):
    code = experiments.FETCH_COMMA5K.format(segment=experiments.RL_SEGMENT, count=experiments.RL_SEGMENTS)
    compile(code, "fetch", "exec")
    assert experiments.RL_SEGMENT in code and 'f"data/{segment}/{file}"' in code

  def test_loss_verdict(self):
    text = "\n".join(f"step {i}/40: loss={1.0 / (1 + i / 4):.6g} frames=0:1 time=1s" for i in range(40))
    start, end = experiments.rl_loss(text)
    assert end < experiments.RL_GAIN * start
    assert experiments.rl_loss("step 1/1: loss=1") is None
    (self.folder / "rl_train.log").write_text(text)
    experiments.rl_decide(self.folder)
    assert json.loads((self.folder / "result.json").read_text())["go_on"]

  def test_hugsim_for_a_new_card(self):
    toml = ('torch = { version = "==2.4.1", index = "x/cu118" }\ntorchvision = { version = "==0.19.1" }\ntorchmetrics = "1"\n' +
            '# install from source code\nhugsim-env = { path = "./sim" }\n\ngsplat = { git = "x" }\n')
    new = experiments.pixi_for_new_cards(toml)
    assert "cu128" in new and "2.4.1" not in new and 'torchmetrics = "1"' in new
    without = experiments.pixi_without_sources(new)
    assert "# hugsim-env" in without and "# gsplat" in without and without.startswith("torch = ")

  def test_runs_each_step_once(self):
    ran = []
    experiment = experiments.EXPERIMENTS["stops"]
    steps = [experiments.Step("a", run=lambda: ran.append("a")), experiments.Step("b", [sys.executable, "-c", "raise SystemExit(1)"], str(self.folder))]
    with self.assertRaises(SystemExit):
      experiments.run(experiment, self.folder, steps)
    steps[1] = experiments.Step("b", [sys.executable, "-c", "pass"], str(self.folder))
    experiments.run(experiment, self.folder, steps)
    assert ran == ["a"] and json.loads((self.folder / "done.json").read_text()) == ["a", "b"]

  def test_stops_are_collected(self):
    (self.folder / "d").mkdir()
    (self.folder / "d" / "big_model.json").write_text(json.dumps({"drive": "d", "moments": [
      {"seen_by": "big", "kind": "stop", "t": 5, "score": 2}, {"seen_by": "stock", "kind": "stop", "t": 9, "score": 2}]}))
    (self.folder / "d" / "signs.json").write_text(json.dumps({"drive": "d", "approaches": [
      {"first": 7, "label": "stop sign", "verdict": "ignored by the model"}, {"first": 8, "label": "stop sign", "verdict": "x"}]}))
    assert [a["t"] for a in experiments.stop_approaches(self.folder)] == [5, 7]


class TestDreamCar(unittest.TestCase):
  def test_the_car_grows_as_it_comes_closer(self):
    far, near = dream_car.car_box(medmodel_intrinsics, 40), dream_car.car_box(medmodel_intrinsics, 10)
    assert near[2] - near[0] > 3 * (far[2] - far[0]) and abs((far[0] + far[2]) / 2 - 128) < 2 and near[3] > far[3]
    real = np.full((5, 128, 256, 6), 128, np.uint8)
    painted, gaps = dream_car.insert(real, [(0, 0, 0)] + [(5, 0, 0)] * 4, 30.0)
    assert list(gaps) == [30, 25, 20, 15, 10]
    assert (painted[0, ..., :3] != 128).sum() < (painted[-1, ..., :3] != 128).sum() and (painted[..., 3:] != 128).any()
    assert np.array_equal(dream_car.paint(real[0, ..., :3], medmodel_intrinsics, 1.0), real[0, ..., :3])
    assert np.array_equal(real, np.full_like(real, 128)), "the original pictures are untouched"

  def test_kept(self):
    plain = np.full((2, 128, 256, 6), 128, np.uint8)
    painted, gaps = dream_car.insert(plain, [(0, 0, 0), (1, 0, 0)], 10.0)
    assert min(dream_car.kept(painted, painted, plain, gaps)) > 0.95
    assert max(dream_car.kept(plain, painted, plain, gaps)) < 0.05


@unittest.skipUnless(hasattr(os, "mkfifo"), "named pipes")
class TestHugsimClient(Folder):
  def test_answers_until_done(self):
    obs, plan = self.folder / "obs_pipe", self.folder / "plan_pipe"
    os.mkfifo(obs)
    os.mkfifo(plan)
    answered = []

    def simulator():
      for i in range(3):
        obs.write_bytes(pickle.dumps(({"rgb": {}}, {"i": i})))
        answered.append(pickle.loads(plan.read_bytes()))
      obs.write_bytes(pickle.dumps("Done"))
    thread = threading.Thread(target=simulator, daemon=True)
    thread.start()
    assert hugsim_client.drive(str(self.folder)) == 3
    thread.join(5)
    assert len(answered) == 3 and answered[0].shape == (6, 2) and np.all(np.diff(answered[0][:, 1]) > 0) and not answered[0][:, 0].any()


if __name__ == "__main__":
  unittest.main()
