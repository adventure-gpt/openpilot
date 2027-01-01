"""tools/whiskers/pipeline/dream, without a car, a server or a driving model. The drives are made up."""

import ast
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import numpy as np

from openpilot.tools.whiskers.pipeline import gate, hosts
from openpilot.tools.whiskers.pipeline.dream import approve, book, commands, moments, places, profile, replay, runner, score, server, tickets, trial, wheel
from openpilot.tools.whiskers.pipeline.facts import DT, Signals

DRIVE = "00000001--abc"
OLD, NEW = "a" * 40, "b" * 40
HERE = Path(runner.__file__).parent
PERSON_HERE = approve.person_here


def signals(n=1200, v=15.0, **columns) -> Signals:
  """WhiskersPilot drives in the middle of its lane."""
  base = {
    "v": np.full(n, v), "a": np.zeros(n), "enabled": np.ones(n), "long_on": np.ones(n), "lat_on": np.ones(n), "curvature": np.zeros(n),
    "set_speed": np.full(n, v), "line_l": np.full(n, -1.8), "line_r": np.full(n, 1.8), "line_l_p": np.ones(n), "line_r_p": np.ones(n),
    "plan_accel": np.zeros(n),
  }  # fmt: skip
  return Signals({k: np.asarray(x, float) for k, x in (base | columns).items()} | {"slot": np.arange(n)})


def stopping(n=1200, start=600, v=15.0, way=60.0, by_driver=True):
  """Even braking to a stop, by the driver from its first moment or by WhiskersPilot."""
  a = v**2 / (2 * way)
  t = np.maximum(np.arange(n) - start, 0) * DT
  speed = np.maximum(v - a * t, 0)
  acc = np.where((t > 0) & (speed > 0), -a, 0.0)
  mine = np.arange(n) < start if by_driver else np.ones(n, bool)
  return {"v": speed, "a": acc, "enabled": mine, "long_on": mine, "lat_on": mine, "brake": ~mine & (speed > 0), "plan_accel": np.where(mine, acc, 0)}


class Temporary(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    self.addCleanup(folder.cleanup)
    self.tmp = Path(folder.name)
    self.db = book.connect(self.tmp / "dream.db")
    self.addCleanup(self.db.close)
    for module, name, value in (
      (profile, "HOME", self.tmp), (wheel, "HOME", self.tmp), (wheel, "REPORTS", self.tmp / "reports"), (wheel, "CHOICES", self.tmp / "c.json"),
      (wheel, "LOCK", self.tmp / "lock"),
      (places, "HOME", self.tmp), (trial, "FOLDER", self.tmp / "trials"), (runner, "KEPT", self.tmp / "kept"), (hosts, "HOME", self.tmp / "pipeline"),
    ):  # fmt: skip
      self.enterContext(mock.patch.object(module, name, value))

  def add_drive(self, name=DRIVE, km=20.0, version=OLD, driver=None):
    card = score.card(dict.fromkeys(score.MEASURES, float("nan")), {})
    with self.db:
      self.db.execute("insert into drives values(?,0,?,?,?,'x',?,?,'{}','{}','map',?,'')", (name, km, km, version, card["total"], json.dumps(card), driver))

  def add_moment(self, kind="over_line", t=60.0, severity=3.0, drive=DRIVE, who="WhiskersPilot", **facts):
    with self.db:
      return self.db.execute(
        "insert into moments(drive,minute,second,t,length,kind,part,severity,who,facts,near) values(?,?,?,?,1,?,?,?,?,?,null)",
        (drive, int(t // 60), t % 60, t, kind, moments.KINDS[kind][0], severity, who, json.dumps(facts)),
      ).lastrowid

  def add_trial(self, verdict="win", commit=NEW, key="over_line-inside", params=None):
    result = {"tickets": {key: {"verdict": "win", "why": "", "moments": [], "counts": {}}}, "measures": {}, "verdict": verdict, "errors": [], "off": [0, 0],
              "road_minutes": 1, "stretches": 1, "dropped": 0, "on": "server", "provider": "x", "not_replayed": [], "newest": DRIVE}  # fmt: skip
    candidate = {"commit": commit, "ref": "whiskerspilot-x", "params": params or {}}
    with self.db:
      return self.db.execute(
        "insert into trials(at,name,state,before,after,windows,result,verdict,tickets,folder) values(0,'fix','done',?,?,'{}',?,?,?,'')",
        (json.dumps({"commit": OLD}), json.dumps(candidate), json.dumps(result), verdict, json.dumps([key])),
      ).lastrowid


class TestMoments(unittest.TestCase):
  def kinds(self, s, crossings=None):
    return [m["kind"] for m in moments.find(s, crossings)]

  def test_a_quiet_drive_has_none(self):
    self.assertEqual(self.kinds(signals()), [])

  def test_the_driver_had_to_stop_at_a_sign(self):
    near = np.where(np.arange(1200) < 690, 20.0, np.nan)
    s = signals(**stopping(way=40), stop_d=near, stop_kind=np.zeros(1200))
    late = next(m for m in moments.find(s) if m["kind"] == "late_brake")
    self.assertEqual((late["who"], late["facts"]["stopped_for"]), ("WhiskersPilot", "stop sign"))
    self.assertAlmostEqual(late["facts"]["needed"], 15**2 / 80, delta=0.3)

  def test_stopping_to_turn_is_not_its_fault(self):
    signal = np.arange(1200) > 595
    self.assertNotIn("late_brake", self.kinds(signals(**stopping(way=40), blinker_l=signal)))
    self.assertIn("late_brake", self.kinds(signals(**stopping(way=40))))

  def test_slowing_for_nothing_and_for_something(self):
    n = 1200
    dip = np.where((np.arange(n) >= 600) & (np.arange(n) < 630), -1.5, 0.0) + np.where((np.arange(n) >= 640) & (np.arange(n) < 730), 0.5, 0.0)
    v = 20 + np.cumsum(dip) * DT
    for there in (0.0, 1.0):
      lead = {"lead": np.full(n, there), "lead_d": np.full(n, 25.0), "lead_vrel": np.full(n, -4.0), "lead_v": v - 4}
      self.assertEqual("false_brake" in self.kinds(signals(n, v=v, a=dip, plan_accel=dip, set_speed=np.full(n, 20.0), **lead)), not there)

  def test_which_side_of_the_curve(self):
    n = 1200
    for bend, expected in ((0.004, "inside of a curve"), (-0.004, "outside of a curve"), (0.0, "straight")):
      s = signals(n, v=np.full(n, 12.0), curvature=np.full(n, bend), line_r=np.where((np.arange(n) > 600) & (np.arange(n) < 640), 0.6, 1.8))
      self.assertEqual([m["facts"]["road"] for m in moments.find(s) if m["kind"] == "over_line"], [expected])

  def test_words(self):
    said = moments.say({"over_m": 0.29, "side": "right", "road": "straight", "mph": 34.4, "stopped_for": "unknown"})
    self.assertEqual(said, "29 cm over, on the right, straight, at 34 mph")


class TestTruth(Temporary):
  """What somebody saw in the pictures of a drive counts more than the map."""

  def lay(self, s, crossings, *seen):
    known = places.lay_truth(s, {"source": "map", "crossings": crossings}, [(m, sec, places.TRUTH[kind]) for m, sec, kind in seen], {0: 0, 1: 600})
    return moments.find(s, known["crossings"]), known["crossings"]

  def test_a_sign_that_the_map_does_not_know(self):
    s = signals(**stopping(way=40))
    self.assertEqual([m["facts"]["stopped_for"] for m in moments.find(s) if m["kind"] == "late_brake"], ["unknown"])
    found, crossings = self.lay(s, [], (1, 5.4, "sign"))
    self.assertEqual([m["facts"]["stopped_for"] for m in found if m["kind"] == "late_brake"], ["stop sign"])
    self.assertEqual([c[1:] for c in crossings], [[moments.STOP, True]])

  def test_a_sign_that_is_not_there(self):
    wrong = [[645, moments.STOP, True]]
    slow = np.maximum(np.abs(np.arange(1200) - 650) * 0.2, 2.0).clip(max=15.0)  # around a corner, without a sign
    self.assertIn("rolled_stop", [m["kind"] for m in moments.find(signals(v=slow), wrong)])
    found, crossings = self.lay(signals(v=slow), wrong, (1, 5.0, "turn"))
    self.assertEqual((crossings, [m for m in found if m["kind"] in ("ran_stop", "rolled_stop", "late_brake")]), ([], []))

  def test_the_next_one_ahead_counts(self):
    s = signals(v=np.where(np.isin(np.arange(1200), (400, 500)), 14.0, 15.0))
    self.lay(s, [], (0, 40.0, "sign"), (0, 50.0, "light"))
    self.assertAlmostEqual(s.stop_d[380], 30, delta=2)
    self.assertEqual((s.stop_kind[380], s.stop_kind[460]), (moments.STOP, moments.LIGHT))

  def test_the_file(self):
    with mock.patch.object(places.hosts, "REPO", self.tmp):
      self.assertEqual(places.truth(), {})
      text = json.dumps({"places": [["00000001", "8:08.5", "sign"], ["00000001", "9:00.0", "lot"]]})
      with mock.patch.object(gate, "git", return_value=text):
        self.assertTrue(places.fetch_truth("whiskerspilot-x"))
      with mock.patch.object(gate, "git", side_effect=subprocess.CalledProcessError(128, "git")):
        self.assertFalse(places.fetch_truth("whiskerspilot-gone"))
      self.assertEqual(places.truth(), {"00000001": [(8, 8.5, 1), (9, 0.0, 7)]})


class TestScore(unittest.TestCase):
  def test_too_little_is_unknown_and_not_fine(self):
    card = score.card(*score.measure(signals(100), [], []))
    self.assertIsNone(card["parts"]["lights"])
    self.assertIsNone(card["total"])

  def test_better_and_worse_need_more_than_noise(self):
    noise = score.MEASURES["over_line"].noise
    self.assertEqual([score.better("over_line", 1.0, 1.0 + d) for d in (-3 * noise, 0.5 * noise, 3 * noise)], [1, 0, -1])
    self.assertEqual(score.better("stops_alone", 50, 90), 1)  # more is better there

  def test_ends_of_every_measure(self):
    for name, m in score.MEASURES.items():
      self.assertEqual((score.points(m, m.good), score.points(m, m.bad)), (100, 0), name)
      self.assertIn(m.part, score.WEIGHTS)


class TestTickets(Temporary):
  def test_open_once_and_keep_what_people_decided(self):
    self.add_drive()
    for t in (60, 120, 180):
      self.add_moment(t=t, road="inside of a curve")
    self.assertEqual(tickets.update(self.db), ["over_line-inside"])
    self.assertEqual(tickets.update(self.db), [])
    tickets.set_state(self.db, tickets.listing(self.db)[0]["id"], "parked")
    tickets.update(self.db)
    self.assertEqual(tickets.listing(self.db), [])
    self.assertEqual(tickets.listing(self.db, everything=True)[0]["facts"]["moments"], 3)

  def test_says_who_can_judge_a_fix(self):
    said = {key: tickets.who_judges({"key": key, "facts": {"replay_can_judge": split[4]}}) for key, split in tickets.SPLIT.items()}
    self.assertEqual({key for key, words in said.items() if "WhiskersSim" in words}, {"late_brake-car", "following"})
    self.assertIn("A replay of the drives can", said["rolled_stop"])
    self.assertIn("Only new drives", said["steer_help"])

  def test_one_mild_moment_is_no_ticket_and_a_missed_sign_is(self):
    self.add_drive()
    self.add_moment(severity=1.0, road="straight")
    self.add_moment("ran_stop", severity=1.0)
    self.assertEqual(tickets.update(self.db), ["ran_stop"])

  def test_what_no_drive_shows_any_more(self):
    self.add_drive()
    self.add_moment("marked", t=30.0)
    for kind in ("curve_fast", "hard_brake"):
      self.add_moment(kind, severity=5)
    self.assertEqual(len(tickets.update(self.db)), 3)
    tickets.set_state(self.db, next(t["id"] for t in tickets.listing(self.db) if t["key"] == "hard_brake"), "trying", trial=1)
    with self.db:
      self.db.execute("delete from moments")
    tickets.update(self.db)
    self.assertEqual([t["key"] for t in tickets.listing(self.db)], ["hard_brake"])  # somebody works on that one

  def test_what_somebody_called_fine_does_not_count(self):
    self.add_drive()
    self.add_moment("curve_fast", 60.0)
    self.add_moment("curve_fast", 90.0)
    with self.db:
      self.db.execute("insert into ratings(at,drive,t,about,said,by,note) values(0,?,60.0,'curves','not a problem','','')", (DRIVE,))
    self.assertEqual([m["t"] for m in tickets.of(self.db, "curve_fast")], [90.0])

  def test_fixed_only_after_enough_road_with_the_fix(self):
    self.add_drive(km=20)
    for t in range(60, 660, 60):
      self.add_moment(t=t, road="inside of a curve")
    tickets.update(self.db)
    tickets.set_state(self.db, tickets.listing(self.db)[0]["id"], "installed", fix=NEW, per_10_km_before=5.0)

    def state():
      tickets.update(self.db)
      return tickets.listing(self.db, everything=True)[0]["state"]

    self.add_drive("00000002--def", km=10, version=NEW)
    self.assertEqual(state(), "installed")
    self.add_drive("00000003--def", km=30, version=NEW)
    self.assertEqual(state(), "fixed")
    for t in range(60, 1260, 60):
      self.add_moment(t=t, drive="00000003--def", road="inside of a curve")
    self.assertEqual(state(), "open")

  def test_the_audit(self):
    found = [
      {"id": "A1", "kind": "curve_fast", "what": "too fast", "severity": 4},
      {"id": "A2", "kind": "else", "what": "something new"},
      {"id": "A3", "kind": "jerk", "what": "fine", "verdict": "pass"},
      "nonsense",
    ]
    (self.tmp / "audit.json").write_text(json.dumps(found), encoding="utf-8")
    self.assertEqual([tickets.import_seeds(self.db, self.tmp) for _ in range(2)], [2, 0])
    self.assertEqual({t["key"] for t in tickets.listing(self.db)}, {"curve_fast", "audit:A2"})


def arm(**columns) -> trial.Arm:
  s = signals(**({"rec_slot": np.arange(1200) * 1.0} | columns))
  return trial.Arm(s, np.ones(s.n, bool), [], [(0, s.n, DRIVE)], moments.find(s))


class TestTrial(Temporary):
  def record(self, **columns):
    return trial.Recording(DRIVE, signals(**columns), [], 0, [(0, 0, True), (600, 1, True)])

  def moment(self, kind, a, b, **facts):
    key = {"over_line": "over_line-straight", "late_brake": "late_brake-sign"}[kind]
    return {"ticket": key, "drive": DRIVE, "a": a, "b": b, "kind": kind, "severity": 3, "facts": facts, "minute": 1, "second": 0.0}

  def over(self, by):
    return {"line_r": np.where((np.arange(1200) > 600) & (np.arange(1200) < 660), 0.93 - by, 1.8)}

  def test_win_mixed_and_worse(self):
    r, m = {DRIVE: self.record(**self.over(0.3))}, [self.moment("over_line", 601, 659, side="right")]
    before = arm(**self.over(0.3))
    good = trial.decide(trial.compare(before, arm(), r, m))
    self.assertEqual((good["verdict"], good["tickets"]["over_line-straight"]["moments"][0]["is"]), ("win", "fixed"))
    self.assertEqual(trial.decide(trial.compare(before, before, r, m))["verdict"], "no change")
    self.assertEqual(trial.decide(trial.compare(before, arm(**self.over(0.6)), r, m))["verdict"], "worse")
    harmed = trial.decide(trial.compare(before, arm(v=np.full(1200, 11.0), set_speed=np.full(1200, 15.0)), r, m))
    self.assertEqual((harmed["verdict"], "under" in harmed["harm"]), ("mixed", True))

  def test_it_admits_what_it_cannot_say(self):
    r, m = {DRIVE: self.record(**self.over(0.3))}, [self.moment("over_line", 601, 659, side="right")]
    self.assertEqual(trial.decide(trial.compare(arm(), arm(), r, m))["verdict"], "can't tell")  # the old version doesn't show it
    self.assertEqual(trial.decide(trial.compare(arm(**self.over(0.3)), arm(), r, m), runs_change=False)["verdict"], "can't tell")

  def test_how_late_a_stop_was(self):
    there = stopping(way=60)["v"]
    r = self.record(v=there + np.clip((np.arange(1200) - 800) * 0.2, 0, 15))  # it stands, and drives on
    m = self.moment("late_brake", 600, int(np.flatnonzero(r.s.v < 0.1)[0]))
    way = np.concatenate(([0.0], np.cumsum(r.s.v) * DT))[:-1] + np.arange(1200) * 1e-6

    def drives(speed):
      place = np.concatenate(([0.0], np.cumsum(speed) * DT))[:-1]
      return trial.value(arm(v=speed, rec_slot=np.interp(place, way, np.arange(1200))), r, m)

    self.assertAlmostEqual(drives(stopping(way=60)["v"]), 15**2 / 120, delta=0.4)
    self.assertGreater(drives(stopping(start=626, way=21)["v"]), 4)
    self.assertEqual(drives(np.full(1200, 15.0)), trial.NEVER)
    # it stood, and then the driver drove on: that isn't rolling through
    self.assertAlmostEqual(drives(r.s.v), 15**2 / 120, delta=0.4)
    rolled = m | {"kind": "rolled_stop"}
    place = np.concatenate(([0.0], np.cumsum(r.s.v) * DT))[:-1]
    at = np.interp(place, way, np.arange(1200))
    self.assertEqual(trial.value(arm(v=r.s.v, rec_slot=at), r, rolled), 0.0)
    # from where the driver braked, the replay goes as the recording did: only what was needed until then counts, and whether it would have stood is unknown
    fast, taken = np.full(1200, 15.0), np.arange(1200) > 620
    at = np.interp(np.concatenate(([0.0], np.cumsum(fast) * DT))[:-1], way, np.arange(1200))
    helped = arm(v=fast, rec_slot=at, brake=taken * 1.0)
    self.assertTrue(1.8 < trial.value(helped, r, m) < trial.NEVER)
    self.assertIsNone(trial.value(helped, r, rolled))
    self.assertEqual([trial.judge("late_brake", 3.5, x) for x in (2.0, 3.4, 2.5, 9.9, None)], ["fixed", "same", "less", "worse", "unknown"])
    self.assertEqual([trial.judge("late_brake", 1.9, x) for x in (1.9, 4.0)], ["not shown", "broke"])

  def test_the_same_road_for_both_and_no_replay_twice(self):
    records, windows = {DRIVE: self.record()}, {DRIVE: [[100, 350], [500, 900]]}

    def jobs(commit, **params):
      return trial.jobs_for(records, windows, commit, params, True)

    settings = Path(self.enterContext(tempfile.TemporaryDirectory())) / "car.json"
    self.enterContext(mock.patch.object(trial, "CAR_SETTINGS", settings))
    without = jobs(OLD)[0]
    settings.write_text(json.dumps({"WhiskersSignCamera": "1", "Other": "x"}), encoding="utf-8")
    self.assertEqual((without.get("car"), jobs(OLD)[0]["car"]), (None, {"WhiskersSignCamera": "1"}))
    self.assertNotEqual(without["key"], jobs(OLD)[0]["key"])
    self.assertEqual([j["windows"] for j in jobs(OLD)], [j["windows"] for j in jobs(NEW)])
    self.assertEqual(jobs(OLD)[0]["key"], jobs(OLD)[0]["key"])
    self.assertEqual(len({jobs(OLD)[0]["key"], jobs(NEW)[0]["key"], jobs(OLD, WhiskersX=True)[0]["key"]}), 3)

  def test_only_where_there_is_video(self):
    root = Path(self.enterContext(tempfile.TemporaryDirectory()))
    (root / "d" / "files" / "1").mkdir(parents=True)
    with mock.patch.object(trial.archive, "root", return_value=root) as where:
      for name in runner.VIDEO:
        self.assertFalse(trial.has_video("d", 1))
        (root / "d" / "files" / "1" / name).touch()
      self.assertTrue(trial.has_video("d", 1))
      where.side_effect = trial.archive.NotReady("no disk")
      self.assertTrue(trial.has_video("d", 2))

  def test_a_model_that_says_something_else_is_not_trusted(self):
    n = 200
    w = {"warm": np.ones(n), "v": np.full(n, 20.0)} | {k: np.zeros(n) for k in ("m_accel", "rec_m_accel", "m_curvature", "rec_m_curvature")}
    self.assertEqual(trial.faithful(w), (0, 0))
    self.assertGreater(trial.faithful(w | {"m_accel": np.full(n, 0.5)})[0], trial.FAITHFUL[0])
    self.assertGreater(trial.faithful(w | {"m_curvature": np.full(n, 0.002)})[1], trial.FAITHFUL[1])

  def test_never_against_itself(self):
    self.add_drive()
    with mock.patch.object(runner, "commit_of", return_value=OLD), self.assertRaises(ValueError):
      trial.run(self.db, "x")


class TestReplay(unittest.TestCase):
  def test_the_virtual_camera(self):
    """A point of the road, seen from the virtual car, comes from where the real camera had it."""
    height, ahead, aside, turned = 1.2, 1.0, 0.4, 0.03
    x, y = 20.0, -2.0  # meters from the real camera, forward and to the right
    c, s = np.cos(turned), np.sin(turned)
    dx, dy = x - ahead, y - aside
    ray = replay.moved(ahead, aside, turned, height) @ np.array([c * dx + s * dy, -s * dx + c * dy, height])
    np.testing.assert_allclose(ray / ray[2] * height, [x, y, height], atol=1e-6)
    np.testing.assert_allclose(replay.moved(0, 0, 0, height), np.eye(3))

  @unittest.skipUnless(sys.platform == "linux", "named pipes")
  def test_a_video_that_is_not_there_is_an_error(self):
    """It waited for the first picture forever, and the whole night's trial with it."""
    folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
    frames = replay.Frames(folder, "d", "fcamera", 64, 32)
    found = []

    def look():
      try:
        frames.get(3, 0)
      except EOFError as e:
        found.append(str(e))

    thread = threading.Thread(target=look, daemon=True)
    thread.start()
    thread.join(20)
    self.assertEqual(found, ["fcamera 3 ends after 0 frames"])
    frames.close()

  def test_a_picture_of_its_own_size(self):
    w, h = 64, 32
    buffer = np.arange(w * h * 3 // 2, dtype=np.uint16)
    planes = replay.yuv(buffer, np.eye(3), w, h, w, h, replay.grid(w, h), replay.grid(w // 2, h // 2))
    np.testing.assert_array_equal(np.concatenate([p.ravel() for p in planes]), buffer)

  @unittest.skipUnless(sys.platform == "linux", "cereal is built on Linux")
  def test_the_sign_camera_tells_the_planner(self):
    """Pictures of nothing: it looks four times a second, and what it says arrives as a new message once."""
    from openpilot.cereal import messaging

    feed = replay.Feed(messaging)
    try:
      camera = replay.SignCamera(1928, 1208, 1)
    except ImportError as e:  # no onnxruntime
      self.skipTest(str(e))
    buffer, news = np.full(1928 * 1208 * 3 // 2, 110, np.uint8), 0
    for step in range(20):
      now = 100 + step * replay.DT
      for name in ("carState", "modelV2", "radarState"):
        feed.put(name, getattr(messaging.new_message(name), name), now)
      camera.deliver(feed, now)
      news += feed.updated["whiskersRoadSigns"]
      camera.update(feed, now, step, buffer, None if step % 2 else np.eye(3))
    self.assertEqual(camera.looks, 4)
    self.assertTrue(3 <= news <= 5)
    self.assertTrue(feed["whiskersRoadSigns"].looking)

  def rows(self, n=600, **changes):
    base = {"long": True, "brake": False, "gas": False, "left": False, "right": False, "v": 10.0, "curvature": 0.0}
    return [base | {"t": i * replay.DT} | {k: f(i) for k, f in changes.items()} for i in range(n)]

  def test_it_goes_on_after_the_driver_braked(self):
    def drives(**changes):
      return int(replay.would_drive(self.rows(**changes)).sum())

    braked = {"long": lambda i: i < 100, "brake": lambda i: 100 <= i < 160}
    self.assertEqual(drives(**braked), 100 + int(replay.HOLD / replay.DT))
    self.assertEqual(drives(long=lambda i: i < 100), 100)  # switched off: then it is off
    self.assertEqual(drives(**braked, left=lambda i: i > 90, curvature=lambda i: 0.05 * (i > 200)), 201)  # a turn
    self.assertEqual(drives(**braked, gas=lambda i: i > 150), 151)

  def test_it_needs_nothing_of_the_pipeline(self):
    self.assertNotIn("whiskers.pipeline", (HERE / "replay.py").read_text(encoding="utf-8"))

  @unittest.skipUnless(sys.platform == "linux", "the settings' library is built on Linux")
  def test_settings_that_are_not_compiled_in(self):
    script = (
      "from openpilot.tools.whiskers.pipeline.dream import replay\nfrom openpilot.common.params import Params\nreplay.know_new_settings()\n"
      + "p = Params()\nassert p.get('WhiskersNotThere') is None\np.put_bool('WhiskersNotThere', True)\n"
      + "assert Params().get('WhiskersNotThere') is True and p.get_bool('WhiskersNotThere')\n"
      + "p.put_bool('IsMetric', True, block=True)\nassert p.get_bool('IsMetric')\n"
    )
    with tempfile.TemporaryDirectory() as folder:
      subprocess.run([sys.executable, "-c", script], check=True, cwd=hosts.REPO, env=os.environ | {"PARAMS_ROOT": folder, "PYTHONPATH": str(hosts.REPO)})


class TestRunner(unittest.TestCase):
  def test_an_old_copy_of_a_branch_is_not_the_version(self):
    here = {"b": "1" * 40, "origin/b": "2" * 40, "only": "3" * 40}

    def git(*arguments):
      name = arguments[-1].removesuffix("^{commit}")
      if name not in here:
        raise RuntimeError(name)
      return here[name] + "\n"

    with mock.patch.object(runner, "git", side_effect=git), mock.patch.object(runner, "contains", return_value=True) as contains:
      self.assertEqual((runner.commit_of("b"), runner.commit_of("only")), ("2" * 40, "3" * 40))
      contains.return_value = False  # work here that isn't pushed yet
      self.assertEqual(runner.commit_of("b"), "1" * 40)
      self.assertRaises(ValueError, runner.commit_of, "nothing")

  def test_the_map_goes_with_the_version_that_has_it(self):
    file = Path(self.enterContext(tempfile.TemporaryDirectory())) / "a.details.sqlite"
    file.write_bytes(b"one")
    place = runner.Place("laptop", mock.Mock(), {"GPU": "1"}, 1, 1, map=str(file), map_since="b" * 40)
    with mock.patch.object(runner, "contains", side_effect=lambda commit, older: commit == "c" * 40):
      self.assertEqual((place.map_for("a" * 40), place.map_for("c" * 40)), ("", "/media/map/7692c3ad3540"))
      file.write_bytes(b"another")  # a new map is another replay
      self.assertNotEqual(place.map_for("c" * 40), "/media/map/7692c3ad3540")
    self.assertEqual(runner.Place("server", mock.Mock(), {"GPU": "0"}, 1, 1).map_for("c" * 40), "")
    keys = {runner.key_of({"drive": "d", "windows": [], "params": {}} | m, "c" * 40, True) for m in ({}, {"map": "/media/map"})}
    self.assertEqual(len(keys), 2)

  def test_a_submodule_version_that_is_not_here_is_fetched(self):
    folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
    there, here = folder / "there", folder / "here"

    def run(where, *arguments):
      return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *arguments], cwd=where, capture_output=True, text=True, check=True).stdout

    there.mkdir()
    run(there, "init", "-q")
    run(there, "commit", "-q", "--allow-empty", "-m", "one")
    run(folder, "clone", "-q", str(there), "here")
    run(there, "commit", "-q", "--allow-empty", "-m", "two")
    newer = run(there, "rev-parse", "HEAD").strip()
    self.assertRaises(subprocess.CalledProcessError, run, here, "cat-file", "-e", newer)
    runner.have(here, newer)
    run(here, "cat-file", "-e", newer)
    self.assertRaises(subprocess.CalledProcessError, runner.have, here, "1" * 40)

  def test_compiled_changes_are_refused(self):
    names = ("M\topenpilot/whiskers/a.py", "M\topenpilot/common/params_keys.h", "M\tpanda/x.h", "M\tdocs/x.md", "D\topenpilot/gone.py", "A\topenpilot/b.cc")
    with mock.patch.object(gate, "git", return_value="\n".join(names)):
      self.assertEqual(runner.differs(OLD, NEW), (["openpilot/whiskers/a.py", "openpilot/common/params_keys.h"], ["openpilot/b.cc"]))
    place = runner.Place("server", mock.Mock(), {"GPU": "0"}, 1, 1, facts={"base": OLD, "versions": []})
    for where, changed in (("/ci", "openpilot/b.cc"), ("", "models/driving_supercombo.onnx"), ("", "opendbc_repo (its version 123 isn't here)")):
      place.env["ROOTFS"] = where
      with mock.patch.object(runner, "bundle", return_value=(b"", [], [changed])), self.assertRaises(ValueError):
        runner.give(place, NEW)
    self.assertFalse(place.host.run.called)

  def test_compiled_changes_are_built(self):
    place = runner.Place("laptop", mock.Mock(folder="/x"), {"GPU": "1", "ROOTFS": ""}, 1, 1, facts={"base": OLD, "versions": []})
    self.enterContext(mock.patch.object(runner, "bundle", return_value=(b"files", [], ["openpilot/b.cc"])))
    self.enterContext(mock.patch.object(runner, "sources", return_value=b"code"))
    name = runner.give(place, NEW)
    said = [c.args[0] for c in place.host.run.call_args_list]
    self.assertIn(f"./host.sh build {name} openpilot/common/libparams_c.so", said[2])
    self.assertIn(".complete", said[-1])
    place.facts["versions"].clear()
    place.host.run.side_effect = lambda script, *_, **__: (_ for _ in ()).throw(RuntimeError("error: x")) if "host.sh build" in script else ""
    with self.assertRaisesRegex(ValueError, "can't be built"):
      runner.give(place, NEW)
    self.assertNotIn(".complete", place.host.run.call_args.args[0])
    self.assertEqual(place.facts["versions"], [])

  def test_what_no_replay_runs_refuses_nothing(self):
    """Every version since the sign camera changes these, and for two days nothing could be tried because of them."""
    models = "openpilot/selfdrive/modeld/models/"
    unused = ("openpilot/selfdrive/modeld/SConscript", "openpilot/whiskers/signs_cpu.c", "openpilot/system/loggerd/loggerd.cc", "openpilot/tools/x/main.c")
    used = ("openpilot/cereal/custom.capnp", "openpilot/system/networkd.py", models + "road_signs_1.onnx")
    needs_a_build = ("openpilot/selfdrive/controls/lib/longitudinal_mpc_lib/x.c", "openpilot/common/transformations/x.pyx", models + "driving_supercombo.onnx")
    with mock.patch.object(gate, "git", return_value="\n".join(f"M\t{n}" for n in (*unused, *used, *needs_a_build))):
      self.assertEqual(runner.differs(OLD, NEW), (list(used), list(needs_a_build)))

  @unittest.skipUnless(shutil.which("bash"), "no bash")
  def test_a_file_arrives_whole_or_not_at_all(self):
    folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
    file = folder / "from.bin"
    file.write_bytes(bytes(range(256)) * 5000)
    place = runner.Place("laptop", runner.Wsl("laptop", ["bash"], folder.as_posix(), "/y", "python3"), {}, 1, 1)
    runner.send(place, file, "drives/a--1/rlog.zst")
    self.assertEqual((folder / "drives/a--1/rlog.zst").read_bytes(), file.read_bytes())
    with mock.patch.object(runner.shutil, "copyfileobj", side_effect=lambda f, to, _: to.write(b"x" * 1280000)), self.assertRaises(hosts.Unreachable):
      runner.send(place, file, "drives/a--1/fcamera.hevc")
    self.assertFalse((folder / "drives/a--1/fcamera.hevc").exists())

  def test_only_what_is_missing_is_sent(self):
    here = Path(self.enterContext(tempfile.TemporaryDirectory()))
    for minute in (1, 2):
      (here / "d" / "files" / str(minute)).mkdir(parents=True)
      for name in runner.VIDEO:
        (here / "d" / "files" / str(minute) / name).write_bytes(b"x")
    host = runner.Wsl("laptop", ["ssh", "x"], "/x", "/y", "python3")
    place = runner.Place("laptop", host, {"DATA": "/y", "LEAST_DISK_MB": "10"}, 1, 1)
    answers = mock.Mock(side_effect=lambda script, **_: "d--1\n" if "for d in" in script else "500")
    with mock.patch.object(host, "run", answers), mock.patch.object(runner, "send") as send, mock.patch.object(runner.archive, "root", return_value=here):
      runner.supply(place, [{"key": "none", "drive": "d", "minutes": [1, 2]}], lambda _: None)
      self.assertEqual([c.args[2] for c in send.call_args_list], [f"drives/d--2/{n}" for n in runner.VIDEO])
      answers.side_effect = lambda script, **_: "" if "for d in" in script else "5"
      with self.assertRaises(hosts.Unreachable):
        runner.supply(place, [{"key": "none", "drive": "d", "minutes": [1, 2]}], lambda _: None)

  def test_nothing_begins_while_the_game_runs(self):
    place = runner.Place("desktop", mock.Mock(), {"GPU": "1", "LEAST_MB": "1"}, 1, 1, shares_with_game=True)
    with mock.patch.object(gate, "gaming", return_value=True), self.assertRaises(hosts.Unreachable):
      runner.ready(place)
    self.assertFalse(place.host.method_calls)

  def test_everything_ends_when_the_game_starts(self):
    place = runner.Place("desktop", mock.Mock(folder="/x", run=mock.Mock(return_value="")), {"GPU": "1"}, 1, 1, shares_with_game=True)
    job = {"key": "k", "commit": OLD, "drive": DRIVE, "windows": [[0, 100]]}
    self.enterContext(mock.patch.object(gate, "gaming", return_value=True))
    self.enterContext(mock.patch.object(runner, "give", return_value="base"))
    self.enterContext(mock.patch.object(runner, "kept", return_value=None))
    with mock.patch.object(runner.time, "sleep"), self.assertRaises(hosts.Unreachable):
      runner.replay(place, [job], say=lambda _: None)
    self.assertIn("host.sh stop k", place.host.run.call_args.args[0])

  def play(self, answers, workers=1):
    """The other side answers with these, in this order, to every look at the jobs. A result is always the same."""
    said, answers = [], iter(answers)

    def run(script, stdin=b"", timeout=60, check=True):
      said.append(script)
      if "echo $k" in script or "begun" in script:
        answer = next(answers)
        if isinstance(answer, Exception):
          raise answer
        return answer
      return ""

    place = runner.Place("laptop", mock.Mock(folder="/x", run=run), {"GPU": "1", "SUDO": ""}, workers, 1)
    jobs = [{"key": k, "commit": OLD, "drive": DRIVE, "windows": [[0, 100]]} for k in ("one", "two")]
    done = iter([None, None, {"rows": 1}, {"rows": 2}])
    with (
      mock.patch.object(runner, "give", return_value="base"),
      mock.patch.object(runner, "kept", side_effect=lambda _: next(done)),
      mock.patch.object(runner.time, "sleep"),
    ):
      result = runner.replay(place, jobs, say=lambda _: None)
    return result, [s.split("host.sh ")[1] for s in said if "host.sh start" in s or "host.sh stop" in s]

  def test_a_lost_connection_is_no_end(self):
    result, said = self.play(["", hosts.Unreachable("gone"), "", "one 0", hosts.Unreachable("gone"), "two 0"])
    self.assertEqual((result, said), ({"one": {"rows": 1}, "two": {"rows": 2}}, ["start base one", "start base two"]))
    result, said = self.play(["two", "two 0", "one 0"], workers=2)  # begun by a trial that broke off
    self.assertEqual((sorted(result), said), (["one", "two"], ["start base one"]))

  def test_a_replay_that_broke_off(self):
    result, said = self.play(["", "one 1", "two 0", "one 0"])
    self.assertEqual((sorted(result), said), (["one", "two"], ["start base one", "start base two", "start base one"]))

  def test_a_damaged_result_is_none(self):
    runner_kept = self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True))
    with mock.patch.object(runner, "KEPT", Path(runner_kept)):
      for data in (b"", b"PK half", b"nonsense"):
        (Path(runner_kept) / "x.npz").write_bytes(data)
        self.assertIsNone(runner.kept("x"))

  def test_no_memory_just_now(self):
    result, said = self.play(["", "one 75", "two 0", "one 0"])
    self.assertEqual((sorted(result), said), (["one", "two"], ["start base one", "start base two", "start base one"]))

  @unittest.skipUnless(shutil.which("bash"), "no bash")
  def test_scripts(self):
    text = (HERE / "host.sh").read_bytes().replace(b"\r\n", b"\n")
    self.assertEqual(subprocess.run(["bash", "-n"], input=text, capture_output=True).stderr, b"")
    host = runner.Wsl("test", ["bash"], "/x", "/y", "python3")
    self.assertEqual(host.raw("cat; echo \"it's\" | wc -l", b"two\nlines '$x'\n").split(b"\n")[:2], [b"two", b"lines '$x'"])
    with self.assertRaises(RuntimeError):
      host.raw("false")


class TestApproval(Temporary):
  """Nothing gets to the car without a person, for the exact commit that won, while it is parked."""

  def setUp(self):
    super().setUp()
    self.add_drive()
    self.add_moment(severity=5, road="inside of a curve")
    tickets.update(self.db)
    self.deployed = []
    self.enterContext(mock.patch.object(approve, "person_here"))
    self.heads = self.enterContext(mock.patch.object(gate, "git", return_value=f"{NEW}\trefs/heads/whiskerspilot-x"))
    self.gate = self.enterContext(mock.patch.object(approve, "gate_of", return_value=""))
    self.parked = self.enterContext(mock.patch.object(approve, "parked", return_value=""))

  def install(self, ident, typed=NEW[:7]):
    return approve.install(self.db, ident, lambda _: typed, mock.Mock(), lambda c: self.deployed.append(c) or 0, lambda _: None)

  def state(self):
    return tickets.listing(self.db)[0]["state"]

  def test_the_whole_way(self):
    ident = self.add_trial()
    with self.assertRaises(approve.Refused):
      self.install(ident)
    approve.approve(self.db, ident, NEW[:7], "somebody")
    self.assertEqual(self.state(), "approved")
    self.assertFalse(self.install(ident, "no"))
    self.assertEqual(self.deployed, [])
    self.assertTrue(self.install(ident))
    self.assertEqual(self.deployed[0][-3:], ["deploy", "--ref", "whiskerspilot-x"])
    self.assertEqual(self.state(), "installed")

  def test_what_is_refused(self):
    wrong = [("no change", NEW, "x"), ("can't tell", NEW, "x"), ("win", OLD, "x"), ("win", NEW[:3], "x"), ("win", NEW, " "), ("mixed", NEW, "x")]
    for verdict, typed, by in wrong:
      with self.assertRaises(approve.Refused, msg=(verdict, by)):
        approve.approve(self.db, self.add_trial(verdict), typed, by)
    self.assertEqual(self.db.execute("select count(*) from approvals").fetchone()[0], 0)

  def test_everything_is_looked_at_again(self):
    ident = self.add_trial()
    approve.approve(self.db, ident, NEW, "somebody")
    for patched, bad in ((self.parked, "the car is on"), (self.gate, "failed"), (self.heads, f"{OLD}\trefs/heads/whiskerspilot-x")):
      good, patched.return_value = patched.return_value, bad
      with self.assertRaises(approve.Refused):
        self.install(ident)
      patched.return_value = good
    self.parked.side_effect = ["", "the car is on"]  # somebody starts the car while the question is on the screen
    with self.assertRaises(approve.Refused):
      self.install(ident)
    self.parked.side_effect = None
    approve.withdraw(self.db, ident, "somebody")
    with self.assertRaises(approve.Refused):
      self.install(ident)
    self.assertEqual(self.deployed, [])

  def test_not_for_agents_and_scheduled_jobs(self):
    nobody = dict.fromkeys(approve.AGENTS, "")
    for name in approve.AGENTS:
      with mock.patch.dict(os.environ, nobody | {name: "1"}), self.assertRaises(approve.Refused):
        PERSON_HERE()
    with mock.patch.dict(os.environ, nobody), mock.patch.object(approve.sys, "stdin", None), self.assertRaises(approve.Refused):
      PERSON_HERE()

  def test_only_one_command_leads_to_the_car(self):
    for path in HERE.glob("*.py"):
      text = path.read_text(encoding="utf-8")
      calls = {n.func.attr for n in ast.walk(ast.parse(text)) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
      if path.name != "commands.py":
        self.assertNotIn("install", calls, path.name)
      if path.name != "approve.py":
        self.assertNotIn("device.py", text, path.name)


class TestProfile(Temporary):
  def test_few_observations_change_little(self):
    taste = profile.TASTES["curves"]
    self.assertEqual(profile.estimate(taste, [])["value"], taste.usual)
    one, many = profile.estimate(taste, [3.0]), profile.estimate(taste, [3.0] * 60)
    self.assertLess(one["value"], 2.2)
    self.assertGreater(many["value"], 2.85)
    self.assertLess(many["high"] - many["low"], one["high"] - one["low"])

  def test_from_driving_and_from_ratings(self):
    n = 1200
    own = stopping(n) | {"enabled": np.zeros(n), "long_on": np.zeros(n), "lat_on": np.zeros(n)}
    self.assertAlmostEqual(profile.own_driving(signals(n, **own))["stopping"][0], 15**2 / 120, delta=0.1)
    self.assertEqual(profile.own_driving(signals(n, **stopping(n)))["stopping"], [])  # WhiskersPilot had been driving
    self.add_drive(driver="ann")
    s = signals(n, v=np.full(n, 20.0), curvature=np.full(n, 0.0075))
    with self.db:
      self.db.execute("insert into ratings(at,drive,t,about,said,by,note) values(0,?,60,'curves','too fast','ben','')", (DRIVE,))
    with mock.patch.object(profile.facts, "load", return_value=({"slot": s.slot, "v": s.v, "a": s.a, "curvature": s.curvature}, [])):
      learned = profile.learn(self.db)
    self.assertEqual((learned["ben"]["ratings"], learned["ann"]["ratings"]), (1, 0))
    self.assertAlmostEqual(learned["ben"]["tastes"]["curves"]["seen"], 3.0 * 0.8, delta=0.05)
    self.assertFalse(any(p["ready"] for p in learned["ben"]["proposals"]))


class TestServer(Temporary):
  def setUp(self):
    super().setUp()
    self.add_drive()
    self.moment = self.add_moment("curve_fast", severity=5)
    tickets.update(self.db)
    self.dream = server.Dream(self.db, 0)
    page = ThreadingHTTPServer(("127.0.0.1", 0), server.handler(self.dream))
    self.dream.port = page.server_address[1]
    page.RequestHandlerClass = server.handler(self.dream)
    threading.Thread(target=page.serve_forever, daemon=True).start()
    self.addCleanup(page.server_close)
    self.addCleanup(page.shutdown)
    self.enterContext(mock.patch.object(gate, "gaming", return_value=False))

  def ask(self, method, path, body=None, **headers):
    c = http.client.HTTPConnection("127.0.0.1", self.dream.port, timeout=20)
    mine = {"Origin": f"http://127.0.0.1:{self.dream.port}", "X-Dream": self.dream.key} if method == "POST" else {}
    c.request(method, path, None if body is None else json.dumps(body), {k: v for k, v in (mine | headers).items() if v is not None})
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, data

  def test_pages(self):
    ticket = tickets.listing(self.db)[0]["id"]
    for path in ("/", "/dream.js", "/dream.css", "/api/overview", f"/api/ticket?id={ticket}", f"/api/drive?drive={DRIVE}", "/api/comfort"):
      self.assertEqual(self.ask("GET", path)[0], 200, path)
    for path in ("/../server.py", "/api/ticket?id=99", "/api/moment?id=x", "/clip?id=99", "/api/trial?id=1"):
      self.assertEqual(self.ask("GET", path)[0], 404, path)
    self.assertNotIn(self.dream.key.encode(), self.ask("GET", "/dream.js")[1])
    self.assertIn("can judge a fix", json.loads(self.ask("GET", f"/api/ticket?id={ticket}")[1])["judged_by"])

  def test_other_websites_get_nothing(self):
    self.assertEqual(self.ask("GET", "/api/overview", Host="evil.example")[0], 403)
    self.assertEqual(self.ask("GET", "/api/overview", **{"Sec-Fetch-Site": "cross-site"})[0], 403)
    body = {"moment": self.moment, "said": "too fast"}
    for headers in ({"Origin": "http://evil.example"}, {"Origin": None}, {"X-Dream": "guess"}, {"X-Dream": None}, {"Sec-Fetch-Site": "same-site"}):
      self.assertEqual(self.ask("POST", "/api/rate", body, **headers)[0], 403, headers)
    self.assertEqual(self.db.execute("select count(*) from ratings").fetchone()[0], 0)

  def test_rating(self):
    self.assertEqual(self.ask("POST", "/api/rate", {"moment": self.moment, "said": "too fast", "by": "Ann"})[0], 200)
    self.assertEqual(self.ask("POST", "/api/rate", {"moment": self.moment, "said": "good", "by": "ann"})[0], 200)  # changed their mind
    self.assertEqual([tuple(r) for r in self.db.execute("select about, said, by from ratings")], [("curves", "good", "ann")])
    for wrong in ({"moment": self.moment, "said": "great"}, {"moment": 99, "said": "good"}, {"moment": self.moment, "said": 5}, []):
      self.assertEqual(self.ask("POST", "/api/rate", wrong)[0], 400)

  def test_approving_installs_nothing(self):
    ident = self.add_trial(key="curve_fast")
    self.assertEqual(self.ask("POST", "/api/approve", {"trial": ident, "typed": "bbb", "by": "ann"})[0], 400)
    self.assertEqual(self.ask("POST", "/api/approve", {"trial": ident, "typed": NEW[:7], "by": "ann"})[0], 200)
    self.assertTrue(approve.approved(self.db, ident))
    self.assertEqual(self.ask("POST", "/api/install", {"trial": ident})[0], 400)
    ticket = tickets.listing(self.db)[0]["id"]
    self.assertEqual(self.ask("POST", "/api/ticket-state", {"id": ticket, "state": "installed"})[0], 400)

  def test_video_in_parts(self):
    clip, whole = self.tmp / "c.mp4", bytes(range(100))
    clip.write_bytes(whole)
    parts = ((None, 200, whole), ("bytes=10-19", 206, whole[10:20]), ("bytes=90-", 206, whole[90:]), ("bytes=-5", 206, whole[95:]), ("bytes=200-", 416, b""))
    with mock.patch.object(server.evidence, "clip", return_value=clip):
      for wanted, status, data in parts:
        self.assertEqual(self.ask("GET", f"/clip?id={self.moment}", Range=wanted), (status, data), wanted)


class TestWheel(Temporary):
  def turn(self):
    self.enterContext(mock.patch.object(book, "look", return_value=[]))
    self.enterContext(mock.patch.object(wheel, "clips", return_value=0))
    self.enterContext(mock.patch.object(wheel, "fetch"))
    self.enterContext(mock.patch.object(places, "fetch_truth", return_value=False))
    self.enterContext(mock.patch.object(tickets, "import_seeds", return_value=0))
    self.enterContext(mock.patch.object(wheel, "_collect", side_effect=hosts.Unreachable("no connection")))
    return wheel.turn(self.db, say=lambda _: None)

  def test_a_turn_goes_on_without_what_fails(self):
    self.add_drive()
    self.add_moment(severity=5, road="inside of a curve")
    wheel.keep({"watch": [{"ref": "whiskerspilot-x", "params": {}, "tickets": None}]})
    with mock.patch.object(wheel, "try_one", side_effect=RuntimeError("busy")), mock.patch.object(wheel, "fix") as fix:
      text = self.turn().read_text(encoding="utf-8")
    for words in ("no connection", "busy", "Cuts the inside line in curves", "Nothing was changed in the car"):
      self.assertIn(words, text)
    self.assertFalse(fix.called)  # it costs money, and nobody gave any
    self.assertEqual(self.db.execute("select ok from runs").fetchone()[0], 0)

  def test_one_at_a_time(self):
    with wheel.Lock(), self.assertRaises(wheel.Busy), wheel.Lock():
      pass
    with wheel.Lock():
      pass
    held = "import sys, time; from pathlib import Path; from openpilot.tools.whiskers.pipeline.dream import wheel\n"
    held += "wheel.LOCK = Path(sys.argv[1]); lock = wheel.Lock(); lock.__enter__(); print('held', flush=True); time.sleep(60)"
    env = os.environ | {"PYTHONPATH": os.pathsep.join((str(hosts.REPO), *sys.path))}
    python = getattr(sys, "_base_executable", None) or sys.executable  # not a launcher, whose child would live on
    with subprocess.Popen([python, "-c", held, str(wheel.LOCK)], stdout=subprocess.PIPE, env=env) as p:
      self.assertEqual(p.stdout.readline().strip(), b"held")
      with self.assertRaises(wheel.Busy), wheel.Lock():
        pass
      p.kill()
    with wheel.Lock():  # it was killed, and nobody has to clean up
      pass

  def test_a_candidate_is_tried_once_for_the_same_drives(self):
    self.add_drive()
    self.add_trial(commit=NEW)
    self.assertTrue(wheel.tried(self.db, OLD, NEW, {}))
    self.assertFalse(wheel.tried(self.db, OLD, NEW, {"x": True}))
    self.add_drive("00000002--def")
    self.assertFalse(wheel.tried(self.db, OLD, NEW, {}))

  def test_waiting_for_the_game(self):
    with mock.patch.object(wheel.time, "sleep"):
      with mock.patch.object(gate, "gaming", side_effect=[True, False]):
        self.assertTrue(wheel.wait_for_game(wheel.time.monotonic() + 100, lambda _: None))
      with mock.patch.object(gate, "gaming", return_value=True):
        self.assertFalse(wheel.wait_for_game(wheel.time.monotonic() - 1, lambda _: None))

  def test_the_task_for_claude(self):
    self.add_drive()
    self.add_moment("late_brake", severity=5, stopped_for="stop sign", needed=3.0)
    tickets.update(self.db)
    goal, accept, evidence = wheel.goal_of(self.db, tickets.listing(self.db)[0])
    self.assertIn("stop signs", goal)
    self.assertIn("--ticket late_brake-sign", accept[0])
    self.assertIn(DRIVE, evidence)

  def test_nothing_to_try(self):
    self.add_drive()
    with mock.patch.object(runner, "commit_of", return_value=OLD), mock.patch.object(trial, "run", return_value={"id": 1}) as run:
      self.assertIsNone(wheel.try_one(self.db, {"ref": "whiskerspilot"}, 60, None, lambda _: None))  # the car has it
      self.assertFalse(run.called)
      wheel.try_one(self.db, {"ref": "whiskerspilot", "params": {"WhiskersX": True}}, 60, None, lambda _: None)
      self.assertTrue(run.called)

  def test_every_night(self):
    with (
      mock.patch.object(commands.sys, "platform", "win32"),
      mock.patch.object(commands, "HOME", self.tmp),
      mock.patch.object(commands.subprocess, "run", return_value=mock.Mock(returncode=0)) as run,
    ):
      self.assertEqual(commands.main(["every-night", "--at", "03:15", "--no-3x"]), 0)
    self.assertIn("-Daily -At '03:15'", run.call_args.args[0][-1])
    program = (self.tmp / "every-night.pyw").read_text(encoding="utf-8")
    compile(program, "every-night.pyw", "exec")
    for word in ('"--wait"', '"--no-3x"', "DREAM_UNATTENDED", "BELOW_NORMAL"):
      self.assertIn(word, program)

  def test_settings_on_the_command_line(self):
    self.assertEqual(commands.settings_of(["WhiskersX=1", "WhiskersY=0", "Z=time"]), {"WhiskersX": True, "WhiskersY": False, "Z": "time"})
    with self.assertRaises(SystemExit):
      commands.settings_of(["rm -rf"])


if __name__ == "__main__":
  unittest.main()
