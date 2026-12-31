"""The review of every drive finds what is planted in a made-up drive, and nothing in one where all is well. Needs neither a build nor the car."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from openpilot.tools.whiskers.audit import faults, foot, hands, quality, review, short, silent, tomorrow
from openpilot.tools.whiskers.audit.drive import Drive
from openpilot.tools.whiskers.audit.full import C_NAMES, R_NAMES

DT = 0.05
NAME = "0000000f--0123456789"


def speeds(seconds, *points):
  """m/s at each picture, straight between (s, m/s), with corners as round as a car makes them"""
  t, v = zip(*points, strict=True)
  return np.convolve(np.pad(np.interp(np.arange(int(seconds / DT)) * DT, t, v), 10, mode="edge"), np.ones(21) / 21, "valid")


def between(seconds, a, b):
  t = np.arange(int(seconds / DT)) * DT
  return ((t >= a) & (t < b)).astype(float)


class TestReview(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.tmp = Path(folder.name)

  def drive(self, v, other=None, gap=30.0, notes=(), **columns):
    """As full.py writes it: we at v, a car ahead at `other`, gap m ahead at first"""
    n = len(v)
    c: dict[str, np.ndarray] = {name: np.zeros(n) for name in R_NAMES}
    c.update(
      t=100.0 + np.arange(n) * DT,
      v=v,
      v_raw=v,
      a=np.gradient(v, DT),
      set=np.full(n, 60.0),
      enabled=np.ones(n),
      long_on=np.ones(n),
      lat_on=np.ones(n),
      personality=np.ones(n),
    )
    c["cmd_a"], c["plan_src"], c["lp1"], c["lp2"] = c["a"].copy(), np.full(n, 4.0), np.ones(n), np.ones(n)
    if other is not None:
      place = gap + np.cumsum((other - v) * DT)
      c.update(r1_on=np.ones(n), r1_d=place, r1_v=other, r1_a=np.gradient(other, DT), r1_p=np.ones(n))
    c.update(columns)
    lines = np.zeros((n, 4, 33))
    lines[:, 1], lines[:, 2] = -1.8, 1.8
    fine = np.arange(0, n * DT, DT / 5) + 100.0
    C = {name: np.interp(fine, c["t"], c[name]) if name in c else np.zeros(len(fine)) for name in C_NAMES}
    C["t"] = fine
    first = self.tmp / f"{NAME}--0.npz"
    per = 1200
    for minute in range((n + per - 1) // per):
      s, q = slice(minute * per, (minute + 1) * per), slice(minute * per * 5, (minute + 1) * per * 5)
      own = [(100.0 + t, kind, text) for t, kind, text in notes if minute * 60 <= t < minute * 60 + 60]
      np.savez(
        self.tmp / f"{NAME}--{minute}.npz",
        R=np.stack([c[k][s] for k in R_NAMES], 1),
        C=np.stack([C[k][q] for k in C_NAMES], 1),
        R_names=R_NAMES,
        C_names=C_NAMES,
        plan=np.zeros((len(v[s]), 3, 33)),
        mpc=np.zeros((len(v[s]), 2, 17)),
        lines=lines[s],
        notes=np.array(own, dtype=object),
        info=np.array([{"commit": "abc", "params": {}}], dtype=object),
      )
    assert first.exists()
    return Drive(str(self.tmp))

  def kinds(self, d):
    return {f["kind"] for f in faults.find(d)}

  def test_a_good_drive_has_no_faults(self):
    other = speeds(120, (0, 15), (40, 15), (60, 0), (80, 0), (90, 13), (120, 13))
    # evenly, and about 6 m behind it. It starts right after the other
    ours = speeds(120, (0, 15), (41.5, 15), (62.5, 0), (80.7, 0), (92.4, 13), (120, 13))
    self.assertEqual(self.kinds(self.drive(ours, other, 36.0)), set())

  def test_braking_late_behind_a_car(self):
    other = speeds(60, (0, 15), (20, 15), (30, 0), (60, 0))
    ours = speeds(60, (0, 15), (26, 15), (31, 0), (60, 0))
    d = self.drive(ours, other, 36.0)
    found = [f for f in faults.find(d) if f["kind"] == "late, hard stop behind a car"]
    self.assertEqual(len(found), 1)
    self.assertAlmostEqual(found[0]["hardest"], 3.0, delta=0.3)
    self.assertLess(found[0]["fair"], 2.0)
    self.assertEqual(faults.score(d, [])["stops_behind_cars"], 1)

  def test_the_driver_takes_over_behind_a_car(self):
    other = speeds(60, (0, 15), (20, 15), (27, 1), (60, 1))
    ours = speeds(60, (0, 15), (25, 15), (29, 1), (60, 1))
    foot = between(60, 25, 60)
    d = self.drive(ours, other, 30.0, brake=foot, long_on=1 - foot, enabled=1 - foot, cmd_a=np.zeros(1200))
    found = [f for f in faults.find(d) if f["kind"] == "took over behind a car"]
    self.assertEqual([f["at"] for f in found], ["0:25.0"])
    self.assertNotIn("the driver braked", self.kinds(d))  # said once
    self.assertGreater(found[0]["danger"], 6)

  def test_a_change_of_cars_is_not_a_standing_car(self):
    """The 3X goes over from a car 90 m ahead to one 45 m ahead, a bit nearer in each picture. Both go as fast as we do"""
    n = 1200
    v = np.full(n, 14.0)
    d = self.drive(v, v.copy(), 90.0, r1_d=np.interp(np.arange(n) * DT, (0, 20, 24, 60), (90, 90, 45, 45)))
    eye = np.full(n, 14.0)
    d.c.update(eye_v=eye, eye_d=d.r1_d.copy())
    self.assertFalse([k for k in self.kinds(d) if "behind a car" in k])
    self.assertGreater(d.unsure.sum(), 20)

  def test_braking_and_crawling_for_nothing(self):
    v = speeds(120, (0, 60 / 3.6), (20, 60 / 3.6), (24, 10), (60, 10), (75, 60 / 3.6), (120, 60 / 3.6))
    self.assertEqual(self.kinds(self.drive(v)), {"brakes for nothing", "slower than set for no reason"})

  def test_the_foot_that_starts_the_car(self):
    other = speeds(60, (0, 10), (10, 10), (20, 0), (40, 0), (46, 12), (60, 12))
    ours = speeds(60, (0, 10), (11, 10), (23, 0), (41.5, 0), (48, 12), (60, 12))
    self.assertIn("the driver started the car", self.kinds(self.drive(ours, other, 26.0, gas=between(60, 41, 43))))

  def test_why_the_driver_pressed_the_gas(self):
    v = np.full(1200, 14.0)
    d = self.drive(v, gas=between(60, 10, 12) + between(60, 30, 32), cmd_a=np.where(np.arange(1200) * DT < 20, -0.6, 0.0))
    said = {cause: n for cause, n in faults.score(d, faults.find(d))["gas_by_cause"].items() if n}
    self.assertEqual(said, {"while it braked on free road": 1, "free road, no braking": 1})

  def test_rolling_through_a_stop_sign(self):
    v = speeds(60, (0, 15), (20, 15), (30, 2), (31, 2.5), (32, 0), (40, 0), (50, 15), (60, 15))
    dist = np.cumsum(v * DT)
    place = dist[int(30.5 / DT)]
    notes = [
      (t, "map", json.dumps({"stops": [{"d": float(place - dist[int(t / DT)]), "kind": "stopSign", "us": True, "ends": False}]})) for t in np.arange(24.0, 30.0)
    ]
    foot = between(60, 31, 34)
    d = self.drive(v, notes=notes, brake=foot, long_on=1 - foot, enabled=1 - between(60, 31.2, 45), cmd_a=np.where(foot > 0, 0.0, 0.8))
    found = faults.find(d)
    self.assertIn("was rolling through a stop sign", {f["kind"] for f in found})
    self.assertEqual(faults.score(d, found)["signs_missed"], 1)

  def test_rolling_where_the_map_has_no_sign(self):
    rolls = speeds(60, (0, 15), (20, 15), (30, 1.7), (31, 1.7), (40, 14), (60, 14))
    self.assertIn("slowed to a crawl and drove on", self.kinds(self.drive(rolls)))
    stands = speeds(60, (0, 15), (20, 15), (30, 0), (33, 0), (42, 14), (60, 14))
    self.assertNotIn("slowed to a crawl and drove on", self.kinds(self.drive(stands)))
    turns = np.where(np.abs(np.arange(1200) * DT - 30.5) < 2, 1 / 12, 0.0)
    self.assertNotIn("slowed to a crawl and drove on", self.kinds(self.drive(rolls, curv=turns)))

  def test_a_turn_warning_without_a_turn(self):
    v = np.full(1800, 10.0)
    bend = np.where((np.arange(1800) > 1000) & (np.arange(1800) < 1060), 1 / 20, 0.0)
    notes = [
      (10.0, "alert", "tightTurn/warning | You Steer | Tight Turn in 200 ft | none"),
      (48.0, "alert", "tightTurn/warning | You Steer | Tight Turn in 200 ft | none"),
    ]
    found = [f for f in faults.find(self.drive(v, notes=notes, curv=bend, set=np.full(1800, 36.0))) if f["kind"] == "tight turn warning for nothing"]
    self.assertEqual([(f["at"], f["times"], f["of"]) for f in found], [("0:10.0", 1, 2)])

  def test_the_log_keeps_no_places(self):
    v = np.full(1200, 10.0)
    notes = [(5.0, "log", '{"levelname": "ERROR", "msg": "lost at 43.12345,-70.54321 KMHL14JA5LA012345"}')]
    d = self.drive(v, notes=notes)
    faults.find(d)
    said = json.dumps(d.log_errors)
    self.assertIn("lost at", said)
    for private in ("43.12345", "70.54321", "KMHL14JA5LA012345"):
      self.assertNotIn(private, said)

  def rows(self, seconds, push, wheel, mph=35.0, **columns):
    """As hands.py writes it, at 100 Hz: the driver's push and the wheel's angle by time"""
    t = np.arange(int(seconds / hands.DT)) * hands.DT
    c = dict.fromkeys(hands.NAMES, np.zeros(len(t))) | {"t": t, "steers": np.ones(len(t)), "v": np.full(len(t), mph / 2.23694)}
    c.update(hand=push(t), angle=wheel(t), **{name: f(t) for name, f in columns.items()})
    return np.stack([c[name] for name in hands.NAMES], 1)

  def test_a_shake_of_the_wheel_is_told_from_a_bump_and_a_nudge(self):
    def push(t):
      shake = 300 * np.sin(2 * np.pi * 4 * (t - 20)) * ((t >= 20) & (t < 20.75))  # back and forth, 8 pushes a second
      bump = 250 * np.sin(2 * np.pi * 14 * (t - 30)) * ((t >= 30) & (t < 30.4))  # much faster, and the wheel stays where it is
      return shake + bump + 160.0 * ((t >= 40) & (t < 40.6)) + 160.0 * ((t >= 50) & (t < 50.6))

    wheel = lambda t: 5 * np.sin(2 * np.pi * 4 * (t - 20)) * ((t >= 20) & (t < 20.75))  # noqa: E731
    # the last nudge comes with the turn signal on: that is an answer, no complaint
    found = hands.find(self.rows(60, push, wheel, out=lambda t: 1.0 * ((t > 17) & (t < 19)), blink=lambda t: 1.0 * ((t > 48) & (t < 53))))
    self.assertEqual([(f["kind"], round(f["t"])) for f in found], [("shake", 20), ("nudge", 40)])
    self.assertGreaterEqual(found[0]["turns"], hands.SHAKE_TURNS)
    self.assertAlmostEqual(found[0]["full"], 2.0, delta=0.1)
    self.assertEqual(found[1]["mph"], 35)

  def test_a_shake_blames_what_went_wrong_before_it(self):
    v = speeds(120, (0, 60 / 3.6), (20, 60 / 3.6), (24, 10), (60, 10), (75, 60 / 3.6), (120, 60 / 3.6))
    before = {f["kind"]: f for f in faults.find(self.drive(v))}["brakes for nothing"]
    d = self.drive(v)
    d.hands = [{"kind": "shake", "t": before["end"] + 3, "seconds": 0.7, "push": 300, "turns": 5, "mph": 22, "full": 0.0, "sideways": 0.4, "bend": False}]
    found = {f["kind"]: f for f in faults.find(d)}
    self.assertAlmostEqual(found["brakes for nothing"]["felt"], min(before["felt"] + 3, 10), places=3)
    self.assertIn("brakes for nothing", found[faults.SHOOK]["cause"])
    self.assertEqual(faults.score(d, list(found.values()))["driver_shakes"], 1)

  def test_what_happens_often_counts_for_more(self):
    f = lambda kind, felt: {"kind": kind, "felt": felt, "danger": 0.0}  # noqa: E731
    order = [k for k, _, _ in review.grouped([f("once", 6.0), *[f("often", 5.0)] * 8, f("small", 1.0)], "felt")]
    self.assertEqual(order, ["often", "once", "small"])

  def test_finds_both_layouts_of_logs(self):
    for path in (f"near/{NAME}--0", f"near/{NAME}--10", f"near/{NAME}--2", "far/0000000e--9876543210/files/3"):
      (self.tmp / path).mkdir(parents=True)
      (self.tmp / path / "rlog.zst").write_bytes(b"")
      os.utime(self.tmp / path / "rlog.zst", (1, 1))
    with mock.patch.object(review, "DRIVES", [str(self.tmp / "near"), str(self.tmp / "far")]):
      self.assertEqual(list(review.minutes("0000000f")), [0, 2, 10])
      self.assertEqual(review.known(), ["0000000e--9876543210", NAME])
      (self.tmp / f"near/{NAME}--11").mkdir()
      (self.tmp / f"near/{NAME}--11/rlog.zst").write_bytes(b"")
      self.assertEqual(review.known(), ["0000000e--9876543210"], "a drive that still grows waits")

  def test_a_drive_with_only_short_logs_is_named(self):
    for file in ("near/0000000d--1111111111--0/qlog.zst", "far/0000000c--2222222222/files/0/qlog.zst", "far/0000000c--2222222222/files/1/qlog.zst",
                 "near/0000000e--3333333333--0/qlog.zst", "far/0000000e--3333333333/files/0/rlog.zst"):
      (self.tmp / file).parent.mkdir(parents=True, exist_ok=True)
      (self.tmp / file).touch()
    with mock.patch.object(review, "DRIVES", [str(self.tmp / "near"), str(self.tmp / "far")]):
      short = review.short_only()
    self.assertEqual({name: len(paths) for name, paths in short.items()}, {"0000000c--2222222222": 2, "0000000d--1111111111": 1}, "0e has a full one")

  def test_a_drive_that_is_still_arriving_waits(self):
    for minute in range(5):
      (folder := self.tmp / f"0000001a--1111111111/files/{minute}").mkdir(parents=True)
      (folder / "qlog.zst").touch()
      if minute != 1:
        (folder / "rlog.zst").touch()
        os.utime(folder / "rlog.zst", (0, 0))
    with mock.patch.object(review, "DRIVES", [str(self.tmp)]):
      self.assertEqual(review.known(), ["0000001a--1111111111"], "one minute may be missing")
      for minute in (2, 3, 4):
        (self.tmp / f"0000001a--1111111111/files/{minute}/rlog.zst").unlink()
      self.assertEqual((review.known(), list(review.short_only())), ([], ["0000001a--1111111111"]))

  def test_the_story_of_the_short_logs(self):
    t = np.arange(0.0, 120.0, 0.1)
    v = np.interp(t, [0, 10, 50, 60, 80, 90, 120], [0, 20, 20, 0, 0, 27, 27])
    a = np.gradient(v, t)
    on = ((t > 5) & (t < 110)).astype(float)
    foot = ((t > 80) & (t < 81)).astype(float)
    ahead, brake = np.where((t > 48) & (t < 62), 90.0, np.nan), ((t > 109.9) & (t < 112)).astype(float)
    d = {"car": np.stack([t, v, a, on, foot, brake, 0 * t, ahead, 0 * t], 1), "alerts": [(70.0, "Something")], "lost": [], "slowed": {},
         "dark": [], "errors": {},
         "places": {(1, "stopSign"): [(50.0, 60.0, 5.0, False), (59.0, 1.0, 6.0, False)]},
         "model": np.array([(s, 34.0, 0.5 * (40 < s < 41), 0) for s in t[::5]])}
    text = "\n".join(short.story(d))
    for part in ("ended while driving: 1:49.9 at 60 mph (brake)", "1 times to start, 0 while driving",
                 "braked with more than 3 s to the car ahead: 0:49.9 for 8 s",
                 "NOT ON THE MAP, the car went down to 0 mph, engaged", "lost pictures at: 0:40.5", '1:10.0 "Something"'):
      self.assertIn(part, text)
    self.assertIn("parked all the time", short.story(d | {"car": d["car"] * ([1.0, 0.0] + [1.0] * 7)})[0])
    text = "\n".join(short.story(d | {"dark": [(7.8, 2605.5)], "errors": {"encoderd: encoder dequeue poll timeout": [8.8, 2605.4, 10393],
                                                                           "roadinfo.py: road info request failed": [5.0, 5.0, 2]}}))
    self.assertIn("NO VIDEO from 0:07.8 to 43:25.5, 43.3 min", text)
    self.assertIn('10393 times from 0:08.8 to 43:25.4: "encoderd: encoder dequeue poll timeout"', text)
    self.assertNotIn("road info", text, "once or twice is no news")

  def test_who_said_an_error(self):
    line = json.dumps({"ctx": {"daemon": "encoderd"}, "msg": "encoder dequeue poll timeout", "filename": "v4l_encoder.cc"})
    self.assertEqual(short.who_and_what(line), "encoderd: encoder dequeue poll timeout")
    self.assertEqual(short.who_and_what(json.dumps({"ctx": {}, "filename": "a.py", "msg": {"event": "failed", "host": "x"}})), "a.py: failed")
    self.assertEqual(short.who_and_what("no json"), "no json")

  def test_what_a_drive_lacked(self):
    """0000001a had no GPS for 45 minutes, and the reviews of the two starts before it, 00000018 and 00000019, had said nothing of it"""
    def drive(minutes=6, top=20.0, **changed):
      usual = {"gpsLocation": 60, "whiskersMapInfo": 60, "modelV2": 1200, "whiskersNavState": 60, "thumbnail": 1}
      return {n: {"all": usual | changed, "good": {k: (usual | changed)[k] for k in ("gpsLocation", "whiskersMapInfo")}, "top": top} for n in range(minutes)}
    before = [drive(), drive(), drive()]
    self.assertEqual(silent.missing(drive(), before), [])
    self.assertEqual(silent.missing(drive(whiskersNavState=0, thumbnail=0), before), [])  # no route, and a rare message
    self.assertIn("no GPS", " ".join(silent.missing(drive(gpsLocation=0, whiskersMapInfo=0), before)))
    self.assertIn("no GPS", " ".join(silent.missing(drive(minutes=1, gpsLocation=0), before)))
    self.assertEqual(len(silent.missing(drive(modelV2=300), before)), 1)
    # parked off the road the map has nothing, and that is right
    self.assertEqual(silent.missing(drive(top=1.0) | {n: {**m, "good": {"gpsLocation": 60}} for n, m in drive(top=1.0).items()}, before), [])
    # from the middle on, and with a message that the drives before didn't have
    signs = drive()
    for n, m in signs.items():
      m["all"], m["good"] = m["all"] | {"whiskersRoadSigns": 240}, m["good"] | {"whiskersRoadSigns": 240 if n < 2 else 0}
    self.assertEqual(silent.missing(signs, before), ["the sign camera wasn't looking, in minute 2 to 4 (whiskersRoadSigns)"])

  def test_dream_drives_list_keeps_what_others_wrote(self):
    path = self.tmp / "audit.json"
    path.write_text(json.dumps([{"id": "audit-01", "what": "theirs"}]), encoding="utf8")
    found = [
      {"kind": "took over behind a car", "felt": 9.0, "danger": 10.0, "t": 271.4, "at": "4:31.4", "text": "x"},
      {"kind": "message", "felt": 9.0, "danger": 9.0, "t": 1.0, "at": "0:01.0", "text": "y"},
    ]
    for _ in range(2):  # a second review of the same drive adds nothing twice
      review.to_dream(NAME, found, {"commit": "abc"}, str(path))
    there = json.loads(path.read_text(encoding="utf8"))
    self.assertEqual([x["id"] for x in there], ["audit-01", "review-0000000f-271"])
    self.assertEqual((there[1]["kind"], there[1]["severity"]), ("closing_fast", 5))

  def felt(self, stop, brake, clamp=0.0, slope=0.3):
    """The accelerometer around a stop: braking, a clamp in the last 0.4 s, and the swing back"""
    t = np.arange(stop - 6, stop + 4, 0.0096)
    x = np.where(t < stop, -brake - clamp * (t > stop - 0.4), 0.3 * brake * np.exp(-(t - stop) / 0.15) * (t >= stop)) + slope
    return np.stack([t, x], 1)

  def test_the_jolt_is_measured_on_the_body(self):
    gentle, clamped = (quality.jump(self.felt(50.0, 0.3, clamp), 49.9)[0] for clamp in (0.0, 0.6))
    self.assertAlmostEqual(gentle, 0.39, delta=0.1)
    self.assertGreater(clamped, gentle + 0.5)
    self.assertIsNone(quality.jump(self.felt(50.0, 0.3), 80.0))  # nothing recorded there
    gap = self.felt(50.0, 0.3)
    self.assertIsNone(quality.jump(gap[(gap[:, 0] < 49.5) | (gap[:, 0] > 49.8)], 49.9))

  def test_who_finished_the_stop(self):
    v = speeds(120, (0, 15), (40, 15), (50, 0), (60, 0), (70, 15), (90, 15), (100, 0), (120, 0))
    d = self.drive(v, standstill=(v < 0.05).astype(float), brake=between(120, 92, 101))
    A = np.concatenate([self.felt(100 + 49.9, 0.3), self.felt(100 + 99.9, 1.0)])
    first, second = quality.stops(d, A)
    self.assertEqual((first["ours"], first["own"], second["ours"], second["own"]), (True, False, False, True))
    self.assertLess(first["jump"], second["jump"])

  def test_quality_of_a_calm_and_a_nervous_drive(self):
    calm = self.drive(np.full(6000, 25.0))
    faults.find(calm)
    q = quality.look(calm, np.zeros((0, 2)), [])
    self.assertEqual(quality.improvements(q), [])
    self.assertIsNone(q["rows"]["stop_jump"]["value"])
    self.assertIn("not enough to say", "\n".join(quality.report(q, [])))
    t = np.arange(6000) * DT
    nervous = self.drive(25.0 + 2.0 * np.sin(t))
    faults.find(nervous)
    keys = {m.key for m in quality.improvements(quality.look(nervous, np.zeros((0, 2)), []))}
    self.assertIn("hunting", keys)

  def test_a_review_without_a_judgement_says_so(self):
    d = self.drive(np.full(6000, 25.0))
    q = quality.look(d, np.zeros((0, 2)), faults.find(d))
    self.assertIn("NOT WRITTEN YET", "\n".join(quality.report(q, [])))
    self.assertNotIn("NOT WRITTEN YET", "\n".join(quality.report(q, [], "It felt calm.")))

  def test_what_the_device_marks_isnt_the_driver(self):
    notes = [(20, "mark", '(kind = recordingIncomplete, detail = "qcamera.ts")'), (40, "mark", '(kind = bookmark, detail = "")'),
             (50, "mark", '(kind = hardBraking, value = 5.1)')]
    d = self.drive(np.full(2400, 15.0), notes=notes)
    self.assertEqual([f["at"] for f in faults.find(d) if f["kind"] == "marked by the driver"], ["0:40.0"])
    self.assertEqual([f["at"] for f in faults.find(d) if f["kind"] == "the 3X marked"], ["0:50.0"])

  def test_the_next_version_on_todays_drive(self):
    """The plan of a new version beside the one that drove: only real differences while the car drove itself, and every pedal of the driver"""
    n = int(60 / DT)
    t, at = np.arange(n) * DT, lambda a, b: slice(int(a / DT), int(b / DT))
    D = {c: np.zeros(n) for c in tomorrow.KEPT} | {c: np.full(n, "nothing", dtype="<U12") for c in tomorrow.KEPT if c.endswith(("_by", "_src"))}
    D |= {"t": t, "v": np.full(n, 30.), "set": np.full(n, 110.), "ld": np.full(n, np.nan)}
    D |= {c: np.zeros(n, bool) for c in ("gas", "brake", "new_stop", "old_stop")}
    D["on"] = np.ones(n, bool)
    D["new"][at(10, 13)], D["new_by"][at(10, 13)] = -1., "mergeRoom"
    for pedal, a, b in (("brake", 20, 21), ("gas", 30, 32), ("gas", 32.4, 33), ("gas", 45, 46)):
      D[pedal][at(a, b)] = True
    D["on"][at(30, 33)] = D["on"][at(40, 50)] = False
    D["limit"][:], D["follows"][:] = 65, 110.
    D["limit"][at(8, 60)], D["follows"][at(8, 60)] = 45, 80.5  # he stays at 67 mph, and the set speed would have gone to 50
    D["new"][at(30, 33)] = -2.  # his foot is on the gas: no difference that counts
    self.assertEqual([(p, round(a), round(s)) for p, a, s in tomorrow.pedals(D)], [("brake", 20, 1), ("gas", 30, 3)])
    with tempfile.TemporaryDirectory() as folder:
      np.savez(os.path.join(folder, "plan.npz"), **D)
      with mock.patch("builtins.print") as said:
        tomorrow.changes(mock.Mock(out=os.path.join(folder, "plan.npz"), least=.25))
        tomorrow.limits(mock.Mock(out=os.path.join(folder, "plan.npz")))
    said = "\n".join(" ".join(str(x) for x in c.args) for c in said.call_args_list)
    self.assertIn("brakes harder or eases off more: 1\n   0:10.0 to  0:13.0  67 mph", said)
    self.assertIn("another reason: 1", said)
    self.assertIn("goes faster or brakes less: 0", said)
    self.assertIn("nobody ahead", said)
    self.assertIn("1 times, limit known in 100% of the drive\n 0:08.0  67 mph, limit 45: set  68 ->  50", said)
    self.assertIn("SLOWER than the driver", said)

  def feet(self, **columns):
    """As foot.py writes it, at 50 Hz over 40 s: he brakes from 20 to 26 s, WhiskersPilot is on until then"""
    t = np.arange(2000) * 0.02
    c = dict.fromkeys(foot.NAMES, np.zeros(len(t))) | {"t": t, "v": np.full(len(t), 13.0), "brake": 1.0 * ((t >= 20) & (t < 26)), "on": 1.0 * (t < 20.05)}
    c |= {"steers": c["on"], "mode": c["on"], "button": np.full(len(t), 1.0)}
    return np.stack([(columns.get(n) or (lambda _t, x=c[n]: x))(t) for n in foot.NAMES], 1)

  def braked(self, **columns):
    d = self.drive(speeds(40, (0, 13), (20, 13), (26, 6), (40, 6)))
    d.feet = foot.find(self.feet(**columns))
    self.assertEqual(len(d.feet), 1)
    found = faults.find(d)
    ours = [f for f in found if f["kind"] in (faults.PUSHED, "the brake didn't switch it off")]
    return [(f["kind"], f["at"], f["text"], f["danger"]) for f in ours], faults.score(d, found)

  def test_the_brake_has_the_last_word(self):
    """Drive 0x3a: "cruise on" under his brake, and the throttle went to 100%"""
    found, score = self.braked()
    self.assertEqual((found, score["engine_against_brake"], score["brake_not_off"]), ([], 0, 0))
    found, score = self.braked(on=lambda t: 1.0 * (t > 0), mode=lambda t: 2.0 * (t > 0), torque=lambda t: 69.0 * ((t > 22) & (t < 25)),
                               throttle=lambda t: 100.0 * ((t > 22) & (t < 25)))
    self.assertEqual([f[:2] for f in found], [(faults.PUSHED, "0:20.0"), ("the brake didn't switch it off", "0:20.0")])
    self.assertIn("for 3.0 s: up to 69% torque for the cruise control, throttle 100%", found[0][2])
    self.assertIn("on for 5.7 s, saying 'cruise on' to the car for 5.7 s, on or steering again 0.0 s after it, without a button", found[1][2])
    self.assertEqual((found[0][3], score["engine_against_brake"], score["brake_not_off"]), (10, 1, 1))

  def test_what_the_brake_may_leave(self):
    """His own gas pedal, a push that ends as the brake begins, Set pressed after the brake"""
    self.assertEqual(self.braked(torque=lambda t: 50.0 * ((t > 22) & (t < 25)), gas=lambda t: 1.0 * (t > 21))[0], [])
    self.assertEqual(self.braked(torque=lambda t: 50.0 * (t < 20.1))[0], [])
    again = {"on": lambda t: 1.0 * ((t < 20.05) | (t > 28)), "steers": lambda t: 1.0 * ((t < 20.05) | (t > 28))}
    self.assertEqual(self.braked(**again, button=lambda t: np.where(t > 27.9, 27.9, 1.0))[0], [])
    self.assertIn("on or steering again 2.0 s after it, without a button", self.braked(**again)[0][0][2])

  def test_two_reviews_at_once(self):
    """The other one was first with the same minute and holds the file open. Only a file that nobody made is a problem"""
    def other_was_first(_path, dst):
      Path(dst).write_bytes(b"theirs")
      raise PermissionError("used by another process")

    with tempfile.TemporaryDirectory() as folder:
      job = ("hands", "rlog.zst", os.path.join(folder, "a--1.npz"))
      with mock.patch.object(hands, "one", side_effect=PermissionError("no rights")):
        self.assertIn("no rights", review.extract(job))
      with mock.patch.object(hands, "one", side_effect=other_was_first):
        self.assertIsNone(review.extract(job))
      self.assertEqual(Path(job[2]).read_bytes(), b"theirs")

  def test_the_report(self):
    other = speeds(300, (0, 15), (20, 15), (30, 0), (300, 0))
    d = self.drive(speeds(300, (0, 15), (26, 15), (31, 0), (300, 0)), other, 36.0)
    found = faults.find(d)
    score = faults.score(d, found) | {"drive": NAME}
    text = review.report(NAME, d, found, score, {"0000000a--0000000000": score | {"commit": "old", "stop_hardest_worst": 1.0}}, {})
    self.assertIn("late, hard stop behind a car", text)
    self.assertIn("Worse than usual: stop hardest worst: 3.0, before 1.0", text)

  def test_reads_what_the_device_writes(self):
    """Real messages through full.py and second_eye.py, so that a change of their layout shows here"""
    try:
      from openpilot.cereal import messaging
      from openpilot.tools.whiskers.audit import full, second_eye
    except (ImportError, OSError) as e:
      self.skipTest(f"needs a built tree: {e}")
    import zstandard

    log = []
    for i in range(40):
      at = 10**9 + i * 50_000_000
      for service in ("carState", "carControl", "controlsState", "selfdriveState", "radarState", "longitudinalPlan", "can", "modelV2"):
        m = messaging.new_message(service, 1) if service == "can" else messaging.new_message(service)
        m.logMonoTime, m.valid = at, True
        if service == "carState":
          m.carState.vEgo, m.carState.brakePressed, m.carState.vCruise = 12.5, i > 20, 72.0
        elif service == "radarState":
          m.radarState.leadOne.present, m.radarState.leadOne.dRel, m.radarState.leadOne.vLead = True, 33.0, 9.0
        elif service == "modelV2":
          m.modelV2.action.desiredAcceleration = -0.5
        elif service == "can":
          # the last object of the Sonata's camera: 40.0 m ahead, 10 m/s
          m.can[0].address, m.can[0].src = second_eye.FIRST + 3 * (second_eye.PLACES - 1), 1
          m.can[0].dat = bytes([400 >> 4, (400 & 15) << 4 | 1, 0x80, 0, 2200 >> 4, (2200 & 15) << 4, 0, 5 << 1])
        log.append(m.to_bytes())
    (self.tmp / f"{NAME}--0").mkdir()
    (self.tmp / "eye").mkdir()
    path = self.tmp / f"{NAME}--0/rlog.zst"
    path.write_bytes(zstandard.ZstdCompressor().compress(b"".join(log)))
    with mock.patch.dict(os.environ):
      os.environ.pop("AUDIT_SCHEMA", None)
      self.assertEqual(full.one(str(path), str(self.tmp / f"{NAME}--0.npz"))[0], 40)
      self.assertEqual(second_eye.one(str(path), str(self.tmp / "eye/eye.npz")), 40)
      self.assertEqual(hands.one(str(path), str(self.tmp / "eye/hands--0.npz")), 40)
      self.assertEqual(foot.one(str(path), str(self.tmp / "eye/foot--0.npz")), 0)  # WhiskersPilot was never on
    with np.load(self.tmp / "eye/eye.npz") as z:
      self.assertEqual([round(float(x), 1) for x in z["things"][-1, -1]], [5, 1, 40.0, 0.0, 10.0])
    d = Drive(str(self.tmp))
    self.assertAlmostEqual(float(d.v[30]), 12.5, places=3)
    self.assertAlmostEqual(float(d.r1_d[30]), 33.0, places=3)
    self.assertAlmostEqual(float(d.m_a[30]), -0.5, places=3)
    self.assertEqual((d.brake[10], d.brake[30]), (0, 1))


class TestVirtualCarAtAStop(unittest.TestCase):
  """A stop that only the driving model saw: the recorded car slows evenly from 10 m/s and stands after 40 m. Ours is elsewhere on the road when that begins."""
  T = np.array([10. * (i / 32) ** 2 for i in range(33)])

  def recorded(self, now):
    """The recorded car and what its model said, at `now` seconds: speed, m driven, message"""
    v, d = max(10. - 1.25 * now, 0.), 40. - max(10. - 1.25 * now, 0.) ** 2 / 2.5
    speeds = np.maximum(v - 1.25 * self.T, 0.)
    plan = SimpleNamespace(velocity=SimpleNamespace(x=speeds.tolist()), position=SimpleNamespace(x=((v ** 2 - speeds ** 2) / 2.5).tolist(), t=self.T.tolist()),
                           action=SimpleNamespace(desiredAcceleration=-1.25 if v > 0 else 0., shouldStop=v <= 0))
    return v, d, plan

  def car(self, v, ahead):
    car = tomorrow.Virtual(0., SimpleNamespace(vEgo=v, aEgo=0.), 50.)
    car.ahead = ahead
    return car

  def test_what_it_takes_from_here(self):
    for v, ahead, asks in ((10., 0., -1.25), (10., 15., -2.), (10., -15., -.909), (12., 0., -1.8), (5., 0., -.3125)):
      with self.subTest(v=v, ahead=ahead):
        car, (car.recorded, _, plan) = self.car(v, ahead), self.recorded(0.)
        self.assertTrue(car.same_place(plan))
        self.assertAlmostEqual(plan.action.desiredAcceleration, asks, 2)
        self.assertAlmostEqual(plan.position.x[0], 0., 3)
        self.assertAlmostEqual(plan.velocity.x[0], v, 3)
        self.assertLess(plan.position.x[-1], 40. - ahead + .5)
        self.assertTrue(all(np.diff(plan.position.x) >= 0))

  def test_only_a_slowdown_that_lies_ahead(self):
    car, (car.recorded, _, plan) = self.car(10., 44.), self.recorded(0.)
    self.assertFalse(car.same_place(plan), "it is past the place")
    going = SimpleNamespace(velocity=SimpleNamespace(x=[10.] * 33), position=SimpleNamespace(x=(10. * self.T).tolist(), t=self.T.tolist()),
                            action=SimpleNamespace(desiredAcceleration=0., shouldStop=False))
    self.assertFalse(self.car(10., -15.).same_place(going))

  def test_it_stands_where_the_recorded_car_stood(self):
    for v, ahead in ((10., 0.), (10., 12.), (10., -20.), (12., 0.), (8., -5.)):
      with self.subTest(v=v, ahead=ahead):
        car, at = self.car(v, ahead), ahead
        for i in range(600):
          car.recorded, d, plan = self.recorded(i * .05)
          car.ahead = at - d
          if not car.same_place(plan):
            break
          car.v = max(car.v + plan.action.desiredAcceleration * .05, 0.)
          at += car.v * .05
          if car.v < .05:
            break
        self.assertLess(car.v, .05)
        self.assertAlmostEqual(at, 40., delta=1.)


if __name__ == "__main__":
  unittest.main()
