"""tools/whiskers/pipeline, without a device or a server. All drives here are made up, in the middle of the Atlantic."""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import random
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from openpilot.tools.whiskers.cloud import encode
from openpilot.tools.whiskers.pipeline import __main__ as program
from openpilot.tools.whiskers.pipeline import agents, archive, archive_service, dashboard, facts, gate, habits, hosts, hunt, improve, signals, store
from openpilot.tools.whiskers.pipeline import collect, twin, twin_page
from openpilot.whiskers import road_memory as rm

HOME, WORK, SHOP = (30.0, -40.0), (30.05, -40.05), (30.02, -39.95)


def between(a, b, bend=0.0, n=80, rng=None):
  t = np.linspace(0, 1, n)
  line = np.array(a) + (np.array(b) - np.array(a)) * t[:, None]
  line[:, 0] += bend * np.sin(np.pi * t)
  if rng is not None:
    line += rng.normal(0, 8 / 111_000, line.shape)  # a GPS is some meters off
  return line


def trip(a, b, when: datetime, driver=None, name="", **options):
  start = when.timestamp()
  return {
    "id": name or f"{start}",
    "drive": name or f"{start}",
    "start": start,
    "stop": start + 900,
    "km": 8.0,
    "line": json.dumps(between(a, b, **options).tolist()),
    "partial": 0,
    "driver": driver,
  }


def drive(folder: Path, columns: dict, minutes=1, **about):
  """Files as signals.py writes them, a minute at a time."""
  folder.mkdir(parents=True, exist_ok=True)
  for m in range(minutes):
    part = slice(m * 600, (m + 1) * 600)
    arrays = {k: np.asarray(v, dtype=np.float32 if not k.startswith("gps") else np.float64)[part] for k, v in columns.items()}
    np.savez(folder / f"{m}.npz", slot=np.arange(m * 600, (m + 1) * 600) + 5000, **arrays)
    (folder / f"{m}.json").write_text(
      json.dumps(
        {
          "minute": m,
          "log": "full",
          "whole": True,
          "first": (5000 + m * 600) * 100_000_000,
          "modes": {},
          "settings": {},
          "context": [],
          "info": {},
          "logged": {},
        }
        | about
      )
    )


def cruising(n=600, v=15.0):
  return {
    "v": np.full(n, v),
    "a_min": np.zeros(n),
    "a": np.zeros(n),
    "enabled": np.ones(n),
    "long_on": np.ones(n),
    "lat_on": np.ones(n),
    "curvature": np.zeros(n),
  }


class Temporary(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.tmp = Path(folder.name)
    self.db = store.connect(self.tmp / "drives.db")
    self.addCleanup(self.db.close)

  def events(self, columns, minutes=1, **about):
    drive(self.tmp / "s" / "00000001--abc", columns, minutes, **about)
    result = facts.of_drive(self.tmp / "s" / "00000001--abc")
    return [e | {"facts": json.loads(e["facts"])} for e in result[2]]


class TestFacts(Temporary):
  def kinds(self, columns, **options):
    return [e["kind"] for e in self.events(columns, **options)]

  def test_quiet_drive_has_no_events(self):
    self.assertEqual(self.kinds(cruising()), ["engaged"])

  def test_stop_and_rolling_stop(self):
    for lowest, kind in ((0.0, "stop"), (1.0, "rolling_stop")):
      c = cruising()
      c["v"] = np.concatenate([np.full(200, 15.0), np.linspace(15, lowest, 60), np.full(40, lowest), np.linspace(lowest, 15, 100), np.full(200, 15.0)])
      c["a"] = np.gradient(c["v"], 0.1)
      c["a_min"] = c["a"]
      found = [e for e in self.events(c) if e["kind"] in ("stop", "rolling_stop")]
      self.assertEqual([e["kind"] for e in found], [kind])
      self.assertEqual(found[0]["who"], "WhiskersPilot")
      self.assertAlmostEqual(found[0]["facts"]["hardest"], (15 - lowest) / 5.9, delta=0.1)
      self.assertAlmostEqual(found[0]["facts"]["braking_from_m"], 45, delta=6)

  def test_creeping_in_a_queue_is_not_many_stops(self):
    c = cruising()
    c["v"] = np.abs(np.sin(np.arange(600) / 30)) * 4
    self.assertNotIn("stop", self.kinds(c))

  def test_curve_side_and_margin(self):
    c = cruising() | {"line_l": np.full(600, -1.9), "line_r": np.full(600, 1.1), "line_l_p": np.ones(600), "line_r_p": np.ones(600)}
    c["curvature"][100:200] = 0.012
    curve = next(e for e in self.events(c) if e["kind"] == "curve")
    self.assertEqual(curve["facts"]["side"], "right")
    self.assertAlmostEqual(curve["facts"]["lat_accel"], 2.7, delta=0.01)
    self.assertAlmostEqual(curve["facts"]["inside_margin_m"], 1.1 - facts.HALF_WIDTH, delta=0.01)

  def test_over_line_but_not_with_a_signal_or_an_unclear_line(self):
    c = cruising() | {"line_l": np.full(600, -1.7), "line_r": np.full(600, 0.6), "line_l_p": np.ones(600), "line_r_p": np.ones(600)}
    self.assertIn("over_line", self.kinds(c))
    self.assertNotIn("over_line", self.kinds(c | {"blinker_r": np.ones(600)}))
    self.assertNotIn("over_line", self.kinds(c | {"line_r_p": np.full(600, 0.3)}))

  def test_taking_over(self):
    c = cruising()
    c["enabled"][300:] = 0
    c["brake"] = np.zeros(600)
    c["brake"][299:350] = 1
    off = next(e for e in self.events(c) if e["kind"] == "disengaged")
    self.assertEqual((off["facts"]["by"], off["who"], off["second"]), ("brake", "driver", 30.0))

  def test_turning_the_car_off_is_not_a_fault(self):
    c = cruising() | {"steer_fault": np.zeros(600)}
    c["steer_fault"][580:] = 1
    self.assertIn("steer_fault", self.kinds(c))
    c["v"][500:] = 0
    self.assertNotIn("steer_fault", self.kinds(c))

  def test_setting_changes_count_only_once_the_car_is_known(self):
    context = [[5020, "set.X", True], [5300, "set.X", False]]
    changed = [e for e in self.events(cruising(), modes={"X": False}, context=context) if e["kind"] == "setting_changed"]
    self.assertEqual([(e["second"], e["facts"]["after"]) for e in changed], [(30.0, False)])

  def test_missing_columns_minutes_and_broken_files(self):
    folder = self.tmp / "s" / "00000001--abc"
    drive(folder, {"v": np.full(1800, 10.0)}, 3)
    (folder / "1.npz").write_bytes(b"not a zip")
    row, minutes, events, _ = facts.of_drive(folder)
    self.assertEqual(len(minutes), 2)
    self.assertEqual(json.loads(row["facts"])["missing_minutes"], [1])
    self.assertIn("recording_gap", [e["kind"] for e in events])
    self.assertAlmostEqual(row["km"], 1.2, delta=0.01)

  def test_random_signals_never_crash(self):
    names = [n for group in signals.COLUMNS.values() for n in group]
    rng = np.random.default_rng(1)
    for _ in range(25):
      columns = {}
      for name in rng.choice(names, 40, replace=False):
        values = rng.normal(0, 10 ** rng.integers(0, 5), 600)
        values[rng.random(600) < rng.random()] = np.nan
        columns[str(name)] = values
      for event in self.events(columns):
        json.dumps(event, allow_nan=False)

  def test_update_reads_only_what_is_new(self):
    drive(self.tmp / "s" / "00000001--abc", cruising())
    self.assertEqual([facts.update(self.db, self.tmp / "s") for _ in range(2)], [1, 0])
    drive(self.tmp / "s" / "00000001--abc", cruising(1200), 2)
    self.assertEqual(facts.update(self.db, self.tmp / "s"), 1)
    self.assertEqual(self.db.execute("select count(*) from minutes").fetchone()[0], 2)


class TestHabits(Temporary):
  def week(self, seed=0):
    rng = np.random.default_rng(seed)
    out = []
    for day in range(7, 12):  # a Monday to a Friday
      out.append(trip(HOME, WORK, datetime(2030, 1, day, 8, 5 + day), rng=rng))
      out.append(trip(WORK, HOME, datetime(2030, 1, day, 17, 20 + day), rng=rng))
    out.append(trip(HOME, SHOP, datetime(2030, 1, 12, 11, 0), rng=rng))
    return out

  def test_finds_the_commute(self):
    known = habits.understand(self.week())
    self.assertEqual(len(known["places"]), 3)
    self.assertEqual([(w["count"], w["state"]) for w in known["ways"]], [(5, "common"), (5, "common"), (1, "seen once")])
    self.assertAlmostEqual(known["ways"][0]["usual_hour"], 8.23, delta=0.1)

  def test_order_of_arrival_does_not_matter(self):
    trips = self.week()
    first = habits.lines(habits.understand(trips))
    random.Random(3).shuffle(trips)
    self.assertEqual(habits.lines(habits.understand(trips)), first)

  def test_two_ways_between_the_same_places(self):
    trips = self.week()[:4] + [trip(HOME, WORK, datetime(2030, 1, 14, 8), bend=0.03)]
    known = habits.understand(trips)
    self.assertEqual((len(known["places"]), len(known["ways"])), (2, 3))

  def test_three_times_on_one_day_is_not_common(self):
    known = habits.understand([trip(HOME, WORK, datetime(2030, 1, 7, h)) for h in (8, 10, 12)])
    self.assertEqual(known["ways"][0]["state"], "seen again")

  def test_around_midnight(self):
    timing = habits.timing([trip(HOME, WORK, datetime(2030, 1, 7, 23, 30)), trip(HOME, WORK, datetime(2030, 1, 9, 0, 30))])
    self.assertLess(min(timing["usual_hour"], 24 - timing["usual_hour"]), 0.01)
    self.assertAlmostEqual(timing["hour_spread"], 0.5, delta=0.01)

  def test_guess_fits_the_time_and_admits_doubt(self):
    known = habits.understand(self.week())
    morning = habits.likely_next(known, HOME, datetime(2030, 1, 15, 8, 10))
    self.assertLess(habits.apart(known["places"][morning[0][0]]["at"], WORK), 50)
    self.assertGreater(morning[0][1], 0.6)
    self.assertLess(sum(p for _, p in morning), 1)
    self.assertLess(habits.likely_next(known, HOME, datetime(2030, 1, 15, 3))[0][1], morning[0][1])
    self.assertEqual(habits.likely_next(known, (31.0, -40.0), datetime(2030, 1, 15, 8)), [])
    self.assertEqual(habits.likely_next(known, HOME, datetime(2029, 1, 1)), [])  # nothing from the future

  def store(self, trips):
    facts.insert(self.db, "trips", [{k: v for k, v in t.items() if k != "driver"} | {"source": ""} for t in trips])

  def test_a_driver_is_only_who_somebody_said(self):
    trips = self.week()
    self.store(trips)
    self.assertEqual(habits.from_store(self.db)["ways"][0]["drivers"], {"not labeled": 5})
    self.assertEqual(habits.from_store(self.db, "robin")["ways"], [])
    self.db.execute("insert into labels values(?,?,'')", (trips[0]["drive"], "robin"))
    mine = habits.from_store(self.db, "Robin")
    self.assertEqual([w["count"] for w in mine["ways"]], [1])
    self.assertEqual(len(mine["places"]), 3)
    self.assertIn("not enough", str(habits.style(self.db, "robin")))

  def test_trips_from_signals(self):
    n = 6000
    v = np.full(n, 15.0)
    v[2000:5200] = 0  # more than five minutes
    v[:20] = v[-20:] = 0
    line = np.array(HOME) + np.cumsum(v)[:, None] * 0.1 / 111_000 * np.array([1, 0])
    c = {"v": v, "gps_time": 1.9e9 + np.arange(n) * 0.1, "gps_lat": line[:, 0], "gps_lon": line[:, 1]}
    drive(self.tmp / "s" / "00000001--abc", c, 10)
    facts.update(self.db, self.tmp / "s")
    self.assertEqual([habits.learn(self.db, self.tmp / "s") for _ in range(2)], [2, 0])
    rows = self.db.execute("select km, partial from trips order by start").fetchall()
    self.assertEqual([r["partial"] for r in rows], [0, 0])
    self.assertAlmostEqual(rows[0]["km"], 2.97, delta=0.02)

  def test_a_drive_that_is_not_all_here_teaches_no_place(self):
    c = {"v": np.full(3000, 15.0), "gps_time": 1.9e9 + np.arange(3000) * 0.1, "gps_lat": 30 + np.arange(3000) * 1.5 / 111_000, "gps_lon": np.full(3000, -40.0)}
    drive(self.tmp / "s" / "00000001--abc", c, 5)
    facts.update(self.db, self.tmp / "s")
    habits.learn(self.db, self.tmp / "s")
    self.assertEqual(habits.from_store(self.db)["places"], [])

  def test_for_the_device(self):
    known = habits.understand(self.week(), {"Work": WORK})
    pairs = habits.for_device(known)
    to_work = next(p for p in pairs if p.get("name") == "Work")
    self.assertEqual(to_work["ways"][0]["count"], 5)
    self.assertLess(habits.apart(to_work["spot"], WORK), 30)
    self.assertTrue(all(set(p) >= {"from", "to", "ways", "last"} for p in pairs))

  def test_output_has_no_coordinates(self):
    self.store(self.week())
    text = "\n".join(habits.lines(habits.from_store(self.db))) + dashboard.page(self.db) + str(store.query(self.db, "select * from trips"))
    self.assertNotRegex(text, r"30\.0\d|-?40\.0\d")


class TestTwin(Temporary):
  """The same made-up way several times, as signals, trips and roads."""

  def drives(self, *who):
    from openpilot.whiskers.tests.test_road_memory import STREET, Way
    from openpilot.whiskers.tests.test_road_memory import drive as road_drive

    self.names = []
    for i, driver in enumerate(who):
      name = f"{i:08d}--made-up"
      c = road_drive(Way(STREET), day=22000 + i, seed=i, stops=[(1100, 3.0)], curve_speed=11.0)
      n = len(c["v"]) // 600 * 600
      north, east = (c[k][10:] - c[k][:-10] for k in ("gps_lat", "gps_lon"))
      c["gps_bearing"] = np.degrees(np.arctan2(np.r_[np.full(10, east[0]), east] * np.cos(np.radians(30)), np.r_[np.full(10, north[0]), north])) % 360
      drive(self.tmp / "s" / name, {k: v[:n] for k, v in c.items()}, n // 600)
      self.names.append(name)
      if driver:
        self.db.execute("insert into labels values(?,?,'')", (name, driver))
    facts.update(self.db, self.tmp / "s")
    habits.learn(self.db, self.tmp / "s")
    self.db.execute("update trips set partial=0")
    for target, value in (("FILE", self.tmp / "roads.npz"), ("SOURCES", self.tmp / "roads.json"), ("MAPS", self.tmp / "none")):
      patcher = mock.patch.object(twin, target, value)
      patcher.start()
      self.addCleanup(patcher.stop)

  def test_learns_what_is_new_once(self):
    self.drives("", "", "")
    self.assertEqual([twin.learn(self.tmp / "s") for _ in range(2)], [3, 0])
    self.assertEqual(len(twin.read().drives()), 3)
    (self.tmp / "roads.npz").write_bytes(b"broken")
    self.assertEqual(twin.learn(self.tmp / "s"), 3)

  def test_a_way_with_what_is_on_it(self):
    self.drives("", "", "")
    twin.learn(self.tmp / "s")
    (way,) = twin.routes(self.db, twin.read())
    self.assertEqual((way["drives"], way["days"], way["drivers"]), (3, 3, {"not labeled": 3}))
    kinds = {(i["what"], i["seen"]["state"]) for i in way["items"]}
    self.assertIn(("usual stop", "learned"), kinds)
    self.assertIn(("curve", "learned"), kinds)
    self.assertGreater(way["known_again_km"], 1.4)
    self.assertEqual({len(v) for v in way["chart"].values()}, {len(way["chart"]["m"])})

  def test_somebody_private_is_shown_only_by_name(self):
    self.drives("robin", "robin", "alex")
    twin.learn(self.tmp / "s")
    self.db.execute("insert into private values('alex')")
    self.assertEqual([w["count"] for w in habits.from_store(self.db)["ways"]], [2])
    self.assertEqual([w["count"] for w in habits.from_store(self.db, "Alex")["ways"]], [1])
    everybody = twin.visible(self.db, twin.read())
    self.assertEqual(len(everybody.drives()), 2)
    self.assertEqual(twin.visible(self.db, twin.read(), "Alex").drives(), {rm.key_of(self.names[2])})
    text = str(twin.routes(self.db, everybody)) + twin_page.page(twin.routes(self.db, everybody), twin.summary(everybody)) + dashboard.page(self.db)
    self.assertIn("robin", text)
    self.assertNotIn("alex", text.split("<h2>Drives</h2>")[0])

  def test_what_the_3x_gets(self):
    self.drives("robin", "", "alex")
    twin.learn(self.tmp / "s")
    self.db.execute("insert into private values('alex')")
    robin, nobody, alex = (rm.key_of(n) for n in self.names)
    memory, about = twin.for_device(self.db, twin.read())
    self.assertEqual((memory.drives(), memory.forgotten), ({robin}, {alex}), "one without a label could be anybody's")
    self.assertEqual((about["private"], about["without_a_label"]), (1, 1))
    memory, _ = twin.for_device(self.db, twin.read(), unlabeled=True)
    self.assertEqual(memory.drives(), {robin, nobody})
    memory.save(self.tmp / "device.npz")
    raw = b"".join(np.asarray(v).tobytes() for v in np.load(self.tmp / "device.npz").values())
    self.assertNotIn(b"alex", raw)
    self.assertNotIn(b"robin", raw)
    on_the_3x = rm.Memory.load(self.tmp / "device.npz").joined(twin.read())
    self.assertNotIn(alex, on_the_3x.drives(), "what it had learned of them itself is forgotten")

  def test_how_good_it_is(self):
    self.drives("", "", "")
    result = twin.check(self.tmp / "s")
    self.assertEqual((result["drives"], result["stops_there"], result["stops_expected"]), (3, 3, 3))
    self.assertLess(result["stop_line_m"]["half_within"], 6)
    self.assertGreater(result["km_on_a_known_road"], 0.8 * result["km"])

  def test_no_coordinates_and_no_way_out_of_the_page(self):
    self.drives("", "", "<script>")
    twin.learn(self.tmp / "s")
    memory = twin.read()
    found = twin.routes(self.db, memory)
    text = twin_page.page(found, twin.summary(memory)) + "\n".join(twin.lines(found))
    self.assertNotRegex(text, r"(?<![\d.])(30|-40)\.\d{3}")
    self.assertNotIn("<script>\"", text)
    self.assertIn("\\u003cscript>", text)
    self.assertIn("No way", twin_page.page([], ["nothing"]))


class TestWrite(Temporary):
  def test_two_at_once(self):
    path = self.tmp / "seen" / "seen.json"
    path.parent.mkdir()
    with ThreadPoolExecutor(6) as pool:
      list(pool.map(lambda i: archive.write(path, {"by": i}), range(300)))
    self.assertIn(archive.read(path, {})["by"], range(300))
    self.assertEqual([p.name for p in path.parent.iterdir()], ["seen.json"])


class TestArchive(Temporary):
  def setUp(self):
    super().setUp()
    self.enterContext(mock.patch.object(archive, "CONFIG", self.tmp / "archive.json"))
    self.enterContext(mock.patch.object(archive, "RAN", self.tmp / "collected.json"))
    self.enterContext(mock.patch.object(archive.hosts, "oracle", return_value=None))
    self.enterContext(mock.patch.object(archive.hosts, "threex", return_value=None))
    self.where = self.tmp / "disk"

  def test_needs_the_right_disk(self):
    with self.assertRaises(archive.NotReady):
      archive.root()
    with self.assertRaises(archive.NotReady):  # the system's disk, or a small one
      archive.init(self.where)
    with self.assertRaises(archive.NotReady):
      archive.init(hosts.REPO / "x", small=True)
    archive.init(self.where, small=True)
    (self.where / archive.MARKER).unlink()  # as when it isn't plugged in
    with self.assertRaises(archive.NotReady):
      archive.root()

  def test_logs_before_video_and_nothing_twice(self):
    names = [f"0000000{d}--abc/files/0/{f}" for d in (1, 2) for f in ("fcamera.hevc", "qcamera.ts", "rlog.zst")]
    there = {n: (4, n) for n in names}
    self.assertEqual([n[7] + n[-4:] for n in archive.wanted(there, self.where)], ["2.zst", "1.zst", "2a.ts", "1a.ts", "2hevc", "1hevc"])
    self.assertEqual([n[7] + n[-4:] for n in archive.wanted(there, self.where, True)], ["1.zst", "2.zst", "1a.ts", "2a.ts", "1hevc", "2hevc"])  # the 3X
    target = self.where / names[2]
    target.parent.mkdir(parents=True)
    target.write_bytes(b"1234")
    self.assertNotIn(names[2], archive.wanted(there, self.where))

  def test_listing_leaves_out_what_is_open_or_strange(self):
    text = """5 00000001--abc--0/rlog.zst
5 00000001--abc--1/rlog.zst
0 00000001--abc--1/rlog.lock
5 ../x/rlog.zst
0 00000001--abc--0/qlog.zst
5 00000001--abc--0/notes.txt
"""
    host = mock.Mock(reader="", drives="/d", run=mock.Mock(return_value=text))
    host.name = "3x"
    self.assertEqual(archive.listing(host), {"00000001--abc/files/0/rlog.zst": (5, "00000001--abc--0/rlog.zst")})

  def copy(self, content, original):
    name = "00000001--abc/files/0/rlog.zst"
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
      info = tarfile.TarInfo(name)
      info.size = len(content)
      tar.addfile(info, io.BytesIO(content))
    host = mock.Mock(reader="", drives="/d", ssh=["x"], run=mock.Mock(return_value=f"{hashlib.sha256(original).hexdigest()}  /d/{name}\n"))
    host.name = "oracle"
    process = mock.Mock(stdin=io.BytesIO(), stdout=io.BytesIO(out.getvalue()))
    with mock.patch.object(archive.subprocess, "Popen", return_value=process):
      return archive.copy(host, [name], {name: (len(content), name)}, self.where), self.where / name

  def test_what_is_only_on_the_3x_waits_for_wifi(self):
    """On 2026-12-30 58 GB of a day's drives would have gone over the car's SIM card."""
    where, way = self.fresh(), []
    device = mock.Mock(run=lambda command, timeout: way.pop(0) if "NetworkMetered" in command else "")
    device.name = "3x"
    there = {f"00000001--abc/files/{m}/fcamera.hevc": (archive.GB, f"{m}") for m in range(3)}
    copied = []

    def copy(host, batch, there, where):
      copied.extend(batch)
      return sum(there[n][0] for n in batch), []

    with (mock.patch.object(archive.hosts, "threex", return_value=device), mock.patch.object(archive, "listing", return_value=there),
          mock.patch.object(archive, "copy", copy), mock.patch.object(archive.Room, "make", return_value="fits")):  # fmt: skip
      way[:] = ["1\n"]
      said = archive.run(say=lambda _: None)
      self.assertEqual((copied, said["left"], said["stopped"]), ([], 3, "the 3X is on cellular, this waits for Wi-Fi"))
      self.assertRegex(archive.health(where)["text"], r"\. 3\.0 GB of full-size recordings are only on the 3X\. .* deletes its oldest\.$")
      way[:] = ["0\n", "1\n"]  # it drives off after the first
      self.assertEqual((archive.run(say=lambda _: None)["left"], len(copied)), (2, 1))
      self.assertIn("2.0 GB of full-size recordings are only on the 3X", archive.health(where)["text"])
      way[:] = ["0", "", "0"]  # an older version says nothing
      self.assertEqual((archive.run(say=lambda _: None)["left"], len(copied), way), (0, 4, []))
      self.assertNotIn("only on the 3X", archive.health(where)["text"])
      self.assertEqual((archive.run(say=lambda _: None, paid=True)["left"], len(copied)), (0, 7))  # somebody asked for it

  def test_health_says_when_the_runs_stop(self):
    """On 2026-12-30 two were missed, and nothing said so."""
    where, now = self.fresh(), time.time()  # noqa: TID251
    archive.RAN.write_text(json.dumps({"at": now - 4 * 3600}))
    said = archive.health(where)
    self.assertTrue(said["problem"])
    self.assertIn("The PC hasn't looked for new drives since", said["text"])
    self.assertNotIn("hasn't looked", archive.health(where, up=600)["text"])  # it was just turned on
    archive.RAN.write_text(json.dumps({"at": now - 3600}))
    self.assertNotIn("hasn't looked", archive.health(where)["text"])

  def test_the_task_has_a_python_that_stays(self):
    """uv's own is deleted when the command that made the task ends: on 2026-12-30 every run after that failed."""
    asked = []
    with (mock.patch.object(program.sys, "platform", "win32"), mock.patch.object(program.sys, "executable", str(self.tmp / "uv" / "python.exe")),
          mock.patch.object(program.hosts, "HOME", self.tmp), mock.patch.object(archive_service, "put_program", return_value=self.tmp / "program"),
          mock.patch.object(program.subprocess, "run", side_effect=lambda command: asked.append(command) or mock.Mock(returncode=0))):  # fmt: skip
      self.assertEqual(program.schedule(True), 0)
    lasting = str(Path(sys.base_prefix) / "python")
    self.assertIn(lasting, asked[0][-1])
    self.assertIn(lasting, (self.tmp / "update.pyw").read_text())
    self.assertNotIn(str(self.tmp / "uv"), asked[0][-1] + (self.tmp / "update.pyw").read_text())

  def test_the_copy_comes_before_reading_on_the_3x(self):
    """Reading an afternoon there takes most of an hour, and the Wi-Fi may be gone by then."""
    did = []
    with (mock.patch.object(collect, "collect", lambda use_3x=True, jobs=1, server=True: did.append(("read", use_3x, server))),
          mock.patch.object(facts, "update", return_value=0), mock.patch.object(habits, "learn", return_value=0),
          mock.patch.object(twin, "learn", return_value=0),
          mock.patch.object(archive, "root"), mock.patch.object(gate, "gaming", return_value=False),
          mock.patch.object(archive, "run", lambda **_: did.append("copy") or {}), contextlib.redirect_stdout(io.StringIO())):  # fmt: skip
      program.update(None, True)
      program.update(None, False)
    self.assertEqual(did, [("read", False, True), "copy", ("read", True, False), ("read", False, True), "copy"])

  def test_only_what_arrived_whole_counts(self):
    (done, wrong), path = self.copy(b"right", b"right")
    self.assertEqual((done, wrong, path.read_bytes()), (5, [], b"right"))
    self.assertIn("0/rlog.zst", json.loads((self.where / "00000001--abc" / "sha256.json").read_text()))
    path.unlink()
    (done, wrong), path = self.copy(b"wrong", b"right")
    self.assertEqual((done, len(wrong), path.exists(), list(path.parent.iterdir())), (0, 1, False, []))

  def test_a_broken_connection_keeps_what_was_whole(self):
    names = [f"00000001--abc/files/{m}/rlog.zst" for m in range(2)]
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
      for name in names:
        info = tarfile.TarInfo(name)
        info.size = 50_000
        tar.addfile(info, io.BytesIO(b"x" * 50_000))
    host = mock.Mock(reader="", drives="/d", ssh=["x"], run=mock.Mock(return_value=f"{hashlib.sha256(b'x' * 50_000).hexdigest()}  /d/{names[0]}\n"))
    host.name = "oracle"
    process = mock.Mock(stdin=io.BytesIO(), stdout=io.BytesIO(out.getvalue()[:70_000]))
    with mock.patch.object(archive.subprocess, "Popen", return_value=process), self.assertRaises(hosts.Unreachable):
      archive.copy(host, names, {n: (50_000, n) for n in names}, self.where)
    self.assertEqual([(self.where / n).is_file() for n in names], [True, False])

  def test_a_long_video_goes_on_where_it_broke_off(self):
    """On 2026-12-31 the 3X's Wi-Fi gave 0.1 MB/s, and every try began a video of 75 MB again."""
    path, name = "00000001--abc--0/fcamera.hevc", "00000001--abc/files/0/fcamera.hevc"
    video, commands = bytes(range(256)) * 2000, []
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
      info = tarfile.TarInfo(path)
      info.size = len(video)
      tar.addfile(info, io.BytesIO(video))
    host = mock.Mock(reader="", drives="/d", ssh=["x"], run=mock.Mock(return_value=f"{hashlib.sha256(video).hexdigest()}  {path}\n"))
    host.name = "3x"
    partial = (self.where / name).with_name("fcamera.hevc.partial")

    def answer(data):
      return mock.patch.object(archive.subprocess, "Popen", side_effect=lambda command, **_: commands.append(command[-1]) or
                               mock.Mock(stdin=io.BytesIO(), stdout=io.BytesIO(data)))

    def go():
      return archive.copy(host, [name], {name: (len(video), path)}, self.where)

    with answer(out.getvalue()[:300_000]), self.assertRaises(hosts.Unreachable):
      go()
    have = partial.stat().st_size
    self.assertGreater(have, 0)
    with answer(video[have : have + 10_000]), self.assertRaises(hosts.Unreachable):
      go()
    self.assertEqual(partial.read_bytes(), video[: have + 10_000])
    with answer(b""), self.assertRaises(hosts.Unreachable):  # nothing came at all
      go()
    with answer(video[have + 10_000 :]):
      self.assertEqual(go(), (len(video), []))
    self.assertEqual((self.where / name).read_bytes(), video)
    self.assertIn(f"tail -c +{have + 10_001} /d/{path}", commands[-1])
    (self.where / name).unlink()
    partial.write_bytes(b"x" * 500)  # a beginning that was wrong
    with answer(video[500:]):
      self.assertEqual(go(), (0, [name]))
    self.assertFalse(partial.exists() or (self.where / name).exists())

  def test_a_broken_copy_goes_on_at_once(self):
    name = "00000001--abc/files/0/fcamera.hevc"
    host = mock.Mock()
    host.name = "3x"
    partial = (self.where / name).with_name("fcamera.hevc.partial")
    partial.parent.mkdir(parents=True)
    grows = []

    def copy(host, names, there, where):
      if not grows:
        return 100, []
      partial.write_bytes(b"x" * grows.pop(0))
      raise hosts.Unreachable("gone")

    def go(may=True):
      return archive.patient_copy(host, [name], {name: (100, "x")}, self.where, lambda: may, lambda _: None)

    with mock.patch.object(archive, "copy", copy), mock.patch.object(archive.time, "sleep"):
      grows[:] = [30, 60]
      self.assertEqual((go(), grows), ((100, []), []))
      grows[:] = [70, 70, 90]  # nothing more came: it is really gone
      with self.assertRaises(hosts.Unreachable):
        go()
      self.assertEqual(grows, [90])
      with self.assertRaises(hosts.Unreachable):  # the time is over, or it is on cellular now
        go(may=False)

  def test_from_the_3x_the_road_comes_before_the_cabin(self):
    files = ("dcamera.hevc", "ecamera.hevc", "fcamera.hevc", "rlog.zst")
    names = [f"{d}/files/{m}/{f}" for d in ("00000002--b", "00000001--a") for m in (10, 9) for f in files]
    found = archive.wanted({n: (1, n) for n in names}, self.where, oldest_first=True)
    self.assertEqual([n.replace("/files/", " ").replace("/", " ") for n in found[:6]],
                     ["00000001--a 9 rlog.zst", "00000001--a 10 rlog.zst", "00000002--b 9 rlog.zst", "00000002--b 10 rlog.zst",
                      "00000001--a 9 fcamera.hevc", "00000001--a 10 fcamera.hevc"])
    self.assertEqual([n.rsplit("/", 1)[1][0] for n in found[4:]], list("ffffeeeedddd"))

  def test_what_a_broken_copy_leaves_is_said(self):
    where = self.fresh()
    device = mock.Mock(run=lambda command, timeout: "0")
    device.name = "3x"
    there = {f"00000001--abc/files/{m}/fcamera.hevc": (archive.GB, f"{m}") for m in range(3)}
    with (mock.patch.object(archive.hosts, "threex", return_value=device), mock.patch.object(archive, "listing", return_value=there),
          mock.patch.object(archive, "copy", side_effect=[(archive.GB, []), hosts.Unreachable("gone")]),
          mock.patch.object(archive.Room, "make", return_value="fits")):  # fmt: skip
      said = archive.run(say=lambda _: None)
    self.assertEqual((said["left"], said["errors"]), (2, ["gone"]))
    self.assertIn("2.0 GB of full-size recordings are only on the 3X", archive.health(where)["text"])

  def test_the_cloud_s_copies_come_before_full_video(self):
    names = [f"0000000{d}--abc/{f}" for d in (1, 2) for f in ("files/0/fcamera.hevc", "view/0/road.hd.h264", "files/0/qcamera.ts", "files/record.json")]
    order = archive.wanted({n: (4, n) for n in names}, self.where)
    self.assertEqual([n[7] + n[-4:] for n in order], ["2json", "1json", "2a.ts", "1a.ts", "2h264", "1h264", "2hevc", "1hevc"])
    text = "".join(f"5 {n}\n" for n in (*names, "00000001--abc/view/0/road.failed", "00000001--abc/view/0/roof.hd.h264",
                                         "00000001--abc/view/0/../../x/road.hd.h264",
                                         "00000001--abc/meta.json", "00000001--abc/view/0/road.hd.h264.partial"))
    host = mock.Mock(reader="", drives="/d", run=mock.Mock(return_value=text))
    host.name = "oracle"
    self.assertEqual(sorted(archive.listing(host)), sorted(names))

  def test_hashes_of_copies_have_names_of_their_own(self):
    archive.compared(self.fresh(), {"00000001--abc": {"0/rlog.zst": "a", "view/0/road.hd.h264": "b"}})
    archive.compared(self.where, {"00000001--abc": {"record.json": "c"}})
    sums = json.loads((self.where / "00000001--abc" / "sha256.json").read_text())
    self.assertEqual(sums, {"0/rlog.zst": "a", "record.json": "c", "view/0/road.hd.h264": "b"})

  def fresh(self) -> Path:
    archive.init(self.where, small=True)
    (self.where / "00000001--abc").mkdir()
    return self.where

  def test_one_at_a_time(self):
    archive.init(self.where, small=True)
    with archive.only_one(self.where), self.assertRaises(archive.NotReady):
      archive.run()
    self.assertEqual(archive.run()["files"], 0)

  def test_copies_are_made_here_but_not_beside_a_game(self):
    folder = self.fresh() / "00000001--abc" / "files" / "3"
    folder.mkdir(parents=True)
    for name in ("fcamera.hevc", "ecamera.hevc", "dcamera.hevc"):
      (folder / name).write_bytes(name.encode())
    asked = []

    def encode_(root, drive, minute, view, source, ffmpeg, drives=None):
      asked.append(view)
      if view == "cabin":
        return "it is broken"
      for size in encode.copies(view):
        path = drives / drive / "view" / str(minute) / f"{view}.{size}.h264"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"{view} {size}".encode())
      return None
    with mock.patch.object(encode, "encode", encode_), mock.patch.object(archive.shutil, "which", return_value="ffmpeg"):
      said = archive.copies(quiet=lambda: True, floor=0, say=lambda _: None)
      self.assertEqual((said["made"], said["left"], asked), (0, 3, []))
      said = archive.copies(floor=1 << 60, say=lambda _: None)
      self.assertEqual((said["made"], asked), (0, []))
      said = archive.copies(floor=0, say=lambda _: None)
      self.assertEqual((said["made"], len(said["failed"]), said["left"]), (2, 1, 0))
      archive.copies(floor=0, say=lambda _: None)  # and what can't be done isn't tried every time
    self.assertEqual(sorted(asked), ["cabin", "road", "wide"])
    sums = json.loads((self.where / "00000001--abc" / "sha256.json").read_text())
    self.assertEqual(sums["view/3/wide.sd.h264"], hashlib.sha256(b"wide sd").hexdigest())
    self.assertEqual({(folder / n).read_bytes() for n in ("fcamera.hevc", "ecamera.hevc")}, {b"fcamera.hevc", b"ecamera.hevc"})

  def test_prune_leaves_what_somebody_watches(self):
    video = self.fresh() / "00000001--abc" / "files" / "0" / "fcamera.hevc"
    video.parent.mkdir(parents=True)
    video.write_bytes(b"x")
    self.db.execute("insert into drives(drive) values('00000001--abc')")
    with mock.patch.object(Path, "unlink", side_effect=PermissionError):
      self.assertEqual(archive.prune(self.db, 1 << 60, really=True), [])
    self.assertTrue(video.exists())
    self.assertEqual(archive.prune(self.db, 1 << 60, really=True), ["00000001--abc/files/0/fcamera.hevc"])
    self.assertFalse(video.exists())

  def test_prune_takes_only_plain_video(self):
    archive.init(self.where, small=True)
    for d in ("00000001--abc", "00000002--abc", "00000003--abc"):
      for m in "01":
        for f in ("rlog.zst", "qcamera.ts", "fcamera.hevc"):
          p = self.where / d / "files" / m / f
          p.parent.mkdir(parents=True, exist_ok=True)
          p.write_bytes(b"x")
      if d[7] != "3":  # the third was never looked at
        self.db.execute("insert into drives(drive) values(?)", (d,))
    self.db.execute("insert into events(drive,minute,second,kind) values('00000001--abc',0,30,'bookmark')")
    archive.write(self.where / "room.json", {"kept": ["00000002--abc"]})
    expected = ["00000001--abc/files/1/fcamera.hevc"]
    self.assertEqual(archive.prune(self.db, 1 << 60), expected)
    self.assertTrue((self.where / expected[0]).exists())
    archive.prune(self.db, 1 << 60, really=True)
    self.assertFalse((self.where / expected[0]).exists())
    self.assertEqual(archive.pruned(self.where), set(expected))


# one evening of driving, at a millionth of its size: 75 minutes as if they were one
EVENING = {"files/0/rlog.zst": 860, "files/0/qlog.zst": 30, "files/record.json": 2, "files/0/qcamera.ts": 190, "view/0/road.hd.h264": 1770,
           "view/0/road.sd.h264": 275, "files/0/fcamera.hevc": 5400, "files/0/ecamera.hevc": 5400, "files/0/dcamera.hevc": 5400}
FULL = {n for n in EVENING if n.endswith(".hevc")}


class Disk(Temporary):
  """A small made-up disk with the archive on it, and a server whose drives the 3X brought. Every day has a drive."""

  TOTAL = 2_000_000  # for the 2 TB
  LIMITS = archive.Limits(logs=60_000, last=5_000, spare=20_000)
  SIZE = 1  # bytes for each of those above

  def setUp(self):
    super().setUp()
    self.where, self.other = self.disk() / "WhiskersArchive", 0
    self.start = self.clock = time.time()  # noqa: TID251
    self.server: dict[str, int] = {}  # what it has, and how large
    self.kept: list[str] = []
    self.copied: dict[str, int] = {}  # how often each file came
    self.said: list[str] = []
    for what in (
      mock.patch.object(archive, "CONFIG", self.tmp / "archive.json"),
      mock.patch.object(archive, "RAN", self.tmp / "collected.json"),
      mock.patch.object(archive, "GB", 1000 * self.SIZE),
      mock.patch.object(archive, "FLOOR", self.LIMITS.logs),
      mock.patch.object(archive, "DRIVING", 257 * self.SIZE),
      mock.patch.object(archive, "BATCH", {"oracle": 4000 * self.SIZE}),
      mock.patch.object(archive, "time", SimpleNamespace(time=lambda: self.clock, monotonic=time.monotonic, sleep=time.sleep)),
      mock.patch.object(archive.hosts, "threex", return_value=None),
    ):
      self.enterContext(what)
    self.connect()
    archive.init(self.where, small=True)
    archive.keep_all(False)  # somebody turned deleting on

  def disk(self) -> Path:
    return self.tmp / "disk"

  def connect(self) -> None:
    """Stand-ins for the server, and for the disk's own idea of how full it is."""
    self.taken, unlink = 0, Path.unlink

    def delete(path, missing_ok=False):
      size = path.stat().st_size if path.suffix == ".hevc" else 0
      unlink(path, missing_ok)
      self.taken -= size

    self.enterContext(mock.patch.object(Path, "unlink", delete))
    host = SimpleNamespace(name="oracle")
    self.enterContext(mock.patch.object(archive.hosts, "oracle", side_effect=lambda: host))
    self.enterContext(mock.patch.object(archive, "listing", lambda _: {n: (size, n) for n, size in self.server.items()}))
    self.enterContext(mock.patch.object(archive, "kept", lambda _: sorted(self.kept)))
    self.enterContext(mock.patch.object(archive, "copy", self.copy))
    self.enterContext(mock.patch.object(archive.shutil, "disk_usage", lambda _: SimpleNamespace(total=self.TOTAL, free=self.TOTAL - self.used())))

  def used(self) -> int:
    return self.other + self.taken

  def smaller(self, free: int) -> None:
    """As if the disk had been so much smaller from the start: others have the rest, and somebody accepted that."""
    self.other += self.free() - free
    archive.keep_all(False)

  def copy(self, _host, names, there, where):
    size = sum(there[n][0] for n in names)
    self.assertLessEqual(self.used() + size, self.TOTAL, "there is no such disk")
    for name in names:
      path = where / name
      path.parent.mkdir(parents=True, exist_ok=True)
      path.write_bytes(b"x" * there[name][0])
      os.utime(path, (self.clock, self.clock))
      self.copied[name] = self.copied.get(name, 0) + 1
    self.taken += size
    return size, []

  def drive(self, day: int, *events: str, started: float | None = None, known: bool = True, times: int = 1) -> str:
    name = f"{day:08x}--made0up0dr"
    self.server.update({f"{name}/{n}": size * times for n, size in EVENING.items()})
    if known:
      self.db.execute("insert into drives(drive, started) values(?,?)", (name, self.clock if started is None else started))
      self.db.executemany("insert into events(drive,minute,second,kind) values(?,0,30,?)", [(name, e) for e in events])
    return name

  def run_(self) -> dict:
    return archive.run(db=self.db, limits=self.LIMITS, say=self.said.append)

  def here(self, *names) -> set[str]:
    """The full-size videos on the disk."""
    return {p.relative_to(self.where).as_posix() for p in self.where.glob("*/files/*/*.hevc")}

  def free(self) -> int:
    return archive.shutil.disk_usage(self.where).free

  def everything_small_is_here(self) -> None:
    lost = [n for n in self.server if not n.endswith(".hevc") and not (self.where / n).is_file()]
    self.assertEqual(lost, [])


class TestRoom(Disk):
  def test_200_days(self):
    foreign = [self.disk() / "Photos" / "00000000--old" / "files" / "0" / "fcamera.hevc", self.where / "notes" / "files" / "0" / "fcamera.hevc",
               self.where / "00000001--made0up0dr" / "files" / "0" / "mine.hevc"]  # fmt: skip
    for path in foreign:
      path.parent.mkdir(parents=True)
      path.write_bytes(b"not the archive's")
    drives, went = [], []
    for i in range(100):  # every other day, and then twice as much
      self.clock = self.start + 2 * i * archive.DAY
      drives.append(self.drive(i, *(["bookmark"] if i == 3 else ["hard_brake"] if i % 5 == 0 else []), times=2))
      if i == 4:
        self.kept.append(drives[4])
      before = self.here()
      said, here = self.run_(), self.here()
      self.assertEqual((said["stopped"], said["left"], said["too_old"], said["deleted"]), ("", 0, 0, len(before - here)), i)
      self.assertGreaterEqual(self.free(), self.LIMITS.logs, i)
      self.assertLessEqual({f"{d}/{n}" for d in drives[-7:] for n in FULL}, here, i)
      if before - here:
        went.append((i, len(before - here)))
        plain = [f"{d}/files/0/fcamera.hevc" for j, d in enumerate(drives) if j % 5 and j not in (3, 4)]
        gone = [n for n in plain if n not in here]
        self.assertEqual(gone, plain[: len(gone)], "not the oldest first")
      health = archive.health(self.where)
      self.assertFalse(health["problem"], health)
      self.assertIn("The oldest full-size videos make room:" if went else "Then the oldest full-size videos make room.", health["text"])
    self.everything_small_is_here()
    self.assertTrue(40 <= went[0][0] < 55, went)  # full after about 90 days, and it goes on
    self.assertLess(max(n for _, n in went), 13, "it deletes a little every time")
    self.assertLessEqual({f"{drives[i]}/{n}" for i in (3, 4) for n in FULL}, here, "bookmarked or kept, and gone")
    left = [j for j, d in enumerate(drives) if f"{d}/files/0/fcamera.hevc" in here]
    first = next(j for j in left if j % 5 and j not in (3, 4))
    self.assertLess(next(j for j in left if j % 5 == 0), first - 20, "what tells something stays longer")
    self.assertNotIn(0, left)  # but not for ever
    self.assertEqual({n: c for n, c in self.copied.items() if c != 1}, {}, "copied again after it went")
    self.assertTrue(all(p.read_bytes() == b"not the archive's" for p in foreign))
    self.assertEqual(sum(n for _, n in went), json.loads((self.where / "room.json").read_text())["deleted"]["files"])

  def fill(self, days: int = 60) -> list[str]:
    names = []
    for day in range(days):
      self.clock = self.start + day * archive.DAY
      names.append(self.drive(day))
    self.run_()
    return names

  def test_something_else_grows_on_the_disk(self):
    """Other projects move their things there. No drive goes for that, logs still come, and Health says what it is."""
    names = self.fill()
    before = self.here()
    for day in range(60, 80):  # as much every day as four evenings of driving
      self.clock = self.start + day * archive.DAY
      self.other += min(60_000, self.free() - 2 * self.LIMITS.last)
      names.append(self.drive(day))
      self.assertEqual(self.run_()["deleted"], 0)
    self.assertLess(self.free(), self.LIMITS.logs)
    self.assertEqual(before - self.here(), set())
    lost = [n for n in self.server if n.endswith((".zst", ".ts", ".json")) and not (self.where / n).is_file()]
    self.assertEqual(lost, [])  # the logs' room is for these
    with mock.patch.object(archive, "GB", 1000):
      said = archive.health(self.where)
    self.assertTrue(said["problem"])
    self.assertIn("no drive is deleted for other files", said["text"])
    archive.keep_all(False)  # what they have by now is theirs: from here on the archive makes do with the rest
    self.assertGreater(self.run_()["deleted"], 0)
    self.assertGreaterEqual(self.free(), self.LIMITS.logs)

  def test_only_what_the_archive_grew_goes_beside_others(self):
    """Both grow at once. What goes is never more than what the archive itself needed."""
    self.fill()
    self.clock += 20 * archive.DAY
    self.other += self.free() - self.LIMITS.logs  # full to the logs' room, by others
    self.drive(90)
    before = self.free()
    self.assertEqual(self.run_()["deleted"], 0)
    self.assertLess(self.free(), before)  # the logs came

  def test_nothing_goes_before_somebody_turned_it_on(self):
    self.fill()
    self.clock += 20 * archive.DAY
    self.other = self.free() - 50_000
    for config in ({"root": str(self.where)}, {"root": str(self.where), "others": "much"}, {"root": str(self.where), "others": 0, "keep_all": True}):
      archive.write(archive.CONFIG, config)
      self.assertEqual(self.run_()["deleted"], 0, config)

  def test_said_before_it_is_full(self):
    archive.keep_all(True)
    for free, problem in ((1700, False), (200, True)):
      with mock.patch.object(archive.shutil, "disk_usage", lambda _, free=free: SimpleNamespace(total=2000 * archive.GB, free=free * archive.GB)):
        archive.write(self.where / "room.json", {"asked": archive.time.time(), "others": 250 * archive.GB})
        said = archive.health(self.where)
      self.assertEqual(said["problem"], problem)
      self.assertIn("Other files take 250 GB", said["text"])
    self.assertIn("full soon", said["text"])

  def test_only_the_last_two_weeks_are_left(self):
    names = self.fill(10)
    self.smaller(40_000)  # less than the logs' room
    self.clock += archive.DAY
    names.append(self.drive(10))
    said = self.run_()
    self.assertEqual((said["deleted"], said["stopped"], said["left"]), (0, "the archive's disk is full", 5))
    self.assertEqual(len(self.here()), 30)
    self.assertTrue(all((self.where / names[10] / n).is_file() for n in ("files/0/rlog.zst", "files/0/qlog.zst", "files/0/qcamera.ts")))
    health = archive.health(self.where)
    self.assertTrue(health["problem"])
    self.assertIn("It is full, and no old video is left that may go. New full-size videos aren't saved. Logs still are.", health["text"])
    self.other += self.free() - 5_500  # and now there is no room for logs either
    names.append(self.drive(11))
    self.assertEqual(self.run_()["stopped"], "the archive's disk is full")
    self.assertGreaterEqual(self.free(), self.LIMITS.last)
    self.assertIn("not even logs", archive.health(self.where)["text"])
    self.other = 0  # somebody makes room: everything comes after all
    said = self.run_()
    self.assertEqual((said["left"], archive.health(self.where)["problem"]), (0, False))
    self.assertEqual(len(self.here()), 36)

  def test_nothing_to_copy_and_the_logs_room_is_needed(self):
    self.fill()
    self.clock += 30 * archive.DAY
    self.smaller(50_000)
    self.assertEqual(self.run_()["files"], 0)
    self.assertGreaterEqual(self.free(), self.LIMITS.logs)

  def test_older_than_all_that_is_there(self):
    names = self.fill()
    self.smaller(self.LIMITS.logs + 100)
    self.clock += 20 * archive.DAY
    late = self.drive(1000, started=self.start - 10 * archive.DAY)  # an old drive that came to the server only now
    said = self.run_()
    self.everything_small_is_here()
    self.assertEqual((said["too_old"], said["left"]), (3, 0))
    self.assertNotIn(f"{late}/files/0/fcamera.hevc", self.here())
    self.assertLess(said["deleted"], 9)  # only for its small files
    self.assertEqual(self.run_()["files"], 0)  # and it doesn't come the next time either
    self.assertFalse(archive.health(self.where)["problem"])
    self.assertIn(f"{names[-1]}/files/0/fcamera.hevc", self.here())
    self.kept.append(late)  # but it does when somebody keeps it, and so does one with a bookmark
    marked = self.drive(1001, "bookmark", started=self.start - 11 * archive.DAY)
    self.assertEqual((self.run_()["left"], archive.health(self.where)["problem"]), (0, False))
    self.assertLessEqual({f"{d}/{n}" for d in (late, marked) for n in FULL}, self.here())

  def test_the_server_does_not_say_what_is_kept(self):
    names = self.fill()
    self.kept.append(names[0])
    self.run_()
    self.clock += 20 * archive.DAY
    self.smaller(50_000)
    names.append(self.drive(60))
    with mock.patch.object(archive, "kept", side_effect=RuntimeError("oracle: grep failed")):
      said = self.run_()
    self.assertEqual((said["left"], said.get("errors")), (0, None))
    self.assertGreater(said["deleted"], 0)
    self.assertLessEqual({f"{d}/{n}" for d in (names[0], names[-1]) for n in FULL}, self.here())

  def test_a_wrong_clock_and_a_drive_nobody_looked_at(self):
    names = self.fill()
    self.clock += 20 * archive.DAY
    wrong, unknown = self.drive(1001, started=1e9), self.drive(1002, known=False)
    self.run_()
    self.clock += 20 * archive.DAY
    self.smaller(self.LIMITS.logs - 200_000)
    said = self.run_()
    self.assertGreater(said["deleted"], 30)
    self.assertNotIn(f"{names[0]}/files/0/fcamera.hevc", self.here())
    self.assertTrue({f"{d}/{n}" for d in (wrong, unknown) for n in FULL} <= self.here())

  def test_kept_is_not_known(self):
    """The server never answered. What is kept there isn't known, so nothing goes. Afterwards the last answer counts."""
    names = self.fill()
    self.clock += 20 * archive.DAY
    self.smaller(50_000)
    with mock.patch.object(archive, "listing", side_effect=hosts.Unreachable("oracle: no answer")):
      before = self.here()
      archive.write(self.where / "room.json", {})
      self.run_()
      self.assertEqual(self.here(), before)
      self.assertTrue(archive.health(self.where)["problem"])
      with self.assertRaises(archive.NotReady):
        archive.prune(self.db, 1 << 40)
      archive.write(self.where / "room.json", {"kept": names[:1]})
      self.assertGreater(self.run_()["deleted"], 0)
    self.assertIn(f"{names[0]}/files/0/fcamera.hevc", self.here())
    self.assertNotIn(f"{names[1]}/files/0/fcamera.hevc", self.here())

  def test_turned_off(self):
    self.fill()
    self.clock += 20 * archive.DAY
    self.smaller(50_000)
    archive.keep_all(True)
    self.assertEqual(self.run_()["deleted"], 0)
    self.assertIn("deleting old videos is turned off", archive.health(self.where)["text"])
    archive.init(self.where, small=True)  # again: the choice stays
    self.assertEqual(self.run_()["deleted"], 0)
    archive.keep_all(False)
    self.assertGreater(self.run_()["deleted"], 0)
    self.assertFalse(archive.health(self.where)["problem"])
    self.assertEqual(archive.run(limits=self.LIMITS, say=self.said.append)["deleted"], 0)  # without the drives' facts

  def test_deleting_that_makes_no_room_ends(self):
    self.fill()
    self.clock += 20 * archive.DAY
    with mock.patch.object(archive.shutil, "disk_usage", lambda _: SimpleNamespace(total=self.TOTAL, free=30_000)):
      archive.keep_all(False)
      said = self.run_()
      self.drive(200)
      self.assertLess(said["deleted"], 12)  # once for the logs' room, and not again and again
      self.assertIn("didn't make room", archive.health(self.where)["text"])

  def test_the_disk_goes_away(self):
    self.fill()
    self.clock += 20 * archive.DAY
    self.smaller(50_000)
    before = self.here()
    room = archive.Room(self.where, self.db, self.LIMITS, self.said.append)
    going = room.videos()[:3]
    (self.where / archive.MARKER).unlink()
    with self.assertRaises(archive.NotReady):
      room.delete(going)
    self.assertEqual(self.here(), before)
    with mock.patch.object(archive.shutil, "disk_usage", side_effect=FileNotFoundError):
      self.assertEqual(archive.health(self.where), {"problem": True, "text": "The archive's disk isn't connected."})
    self.assertEqual(archive.health()["text"], "The archive's disk isn't connected.")

  def test_somebody_watches_and_a_link_leads_out(self):
    names = self.fill()
    room = archive.Room(self.where, self.db, self.LIMITS, self.said.append)
    unlink = Path.unlink
    video = archive.Video(f"{names[0]}/files/0/fcamera.hevc", 5400, 0, 0)
    with mock.patch.object(Path, "unlink", side_effect=PermissionError):
      room.delete([video])
    self.assertEqual((room.gone, len(self.here())), (set(), 180))
    with mock.patch.object(Path, "unlink", unlink), mock.patch.object(Path, "resolve", lambda p: self.tmp / "elsewhere" / p.name if p.suffix else p):
      room.delete([video])
    self.assertEqual((room.gone, len(self.here())), (set(), 180))

  def test_health_when_nothing_comes_anymore(self):
    self.fill(2)
    text = archive.health(self.where)["text"]
    self.assertRegex(text, r"^1,9\d\d of 2,000 GB free\. That is about 12\d hours of driving\. Then the oldest full-size videos make room\.$")
    self.clock += 2 * archive.DAY
    self.assertIn("Nothing new was copied since", archive.health(self.where)["text"])
    self.assertFalse(archive.health(self.where, up=600)["problem"])  # the computer was just turned on
    with mock.patch.object(archive, "listing", side_effect=hosts.Unreachable("oracle: no answer")):
      self.run_()
    self.assertTrue(archive.health(self.where)["problem"])
    self.run_()
    self.assertFalse(archive.health(self.where)["problem"])
    for strange in ("[]", "{", '{"deleted": 5, "asked": "x"}'):
      (self.where / "room.json").write_text(strange)
      self.assertIn("GB free", archive.health(self.where)["text"])


def small_disk_possible() -> bool:
  return sys.platform == "linux" and os.geteuid() == 0 and shutil.which("mount") is not None and shutil.which("tar") is not None


@unittest.skipUnless(small_disk_possible(), "needs Linux and root, for a file system of its own")
class TestSmallDisk(Disk):
  """The same with a real file system of 40 MB, and with the real way there: the list, tar, both hashes."""

  SIZE = 20
  TOTAL = 2_000_000 * SIZE
  LIMITS = archive.Limits(logs=60_000 * SIZE, last=5_000 * SIZE, spare=20_000 * SIZE)

  def disk(self) -> Path:
    where = self.tmp / "disk"
    if not where.is_dir():
      where.mkdir()
      done = subprocess.run(["mount", "-t", "tmpfs", "-o", f"size={self.TOTAL}", "tmpfs", str(where)], capture_output=True, text=True)
      if done.returncode:
        self.skipTest(done.stderr.strip())  # a container may not
      self.addCleanup(subprocess.run, ["umount", "-l", str(where)], check=True)
    return where

  def connect(self) -> None:
    self.there = self.tmp / "server"
    self.there.mkdir()
    host = hosts.Host("oracle", ["bash", "-c"], "", str(self.there), "")
    self.enterContext(mock.patch.object(archive.hosts, "oracle", side_effect=lambda: host))
    # the files here are far smaller than real ones, but a disk still gives each a whole block. For the archive that would be somebody else's: 8 MB of
    # 1,650 GB on the real one, and most of this one
    own = lambda where: sum(p.stat().st_blocks * 512 for p in where.rglob("*") if p.is_file() and p.name != "something else")  # noqa: E731
    self.enterContext(mock.patch.object(archive, "own", side_effect=own))
    self.enterContext(mock.patch.object(archive.Room, "came", lambda room, size: setattr(room, "_own", None)))  # counted again, in blocks

  def drive(self, day: int, *events: str, started: float | None = None, known: bool = True) -> str:
    name = super().drive(day, *events, started=started, known=known)
    for rel, size in EVENING.items():
      path = self.there / name / rel
      path.parent.mkdir(parents=True, exist_ok=True)
      path.write_bytes(random.Random(f"{day}{rel}").randbytes(size * self.SIZE))
    (self.there / name / "meta.json").write_text(json.dumps({"keep": day == 4, "files": {}}))
    return name

  def test_125_days(self):
    names = []
    for day in range(125):
      self.clock = self.start + day * archive.DAY
      names.append(self.drive(day, *(["bookmark"] if day == 3 else [])))
      if day % 5 == 4 or day > 100:
        said = self.run_()
        self.assertEqual((said["wrong"], said["stopped"], said["left"], said.get("errors")), ([], "", 0, None), day)
        self.assertGreaterEqual(self.free(), self.LIMITS.logs)
        self.everything_small_is_here()
    self.assertEqual(json.loads((self.where / "room.json").read_text())["kept"], [names[4]])
    gone = archive.pruned(self.where)
    self.assertGreater(len(gone), 60)
    self.assertFalse(gone & self.here())
    self.assertTrue({f"{names[i]}/{n}" for i in (3, 4, *range(111, 125)) for n in FULL} <= self.here())
    for name in names:  # what is left is what was recorded
      sums = json.loads((self.where / name / "sha256.json").read_text())
      for path in (p for p in (self.where / name).rglob("*") if p.is_file() and p.name != "sha256.json"):
        rel = path.relative_to(self.where / name).as_posix()
        self.assertEqual(sums[rel.removeprefix("files/")], hashlib.sha256((self.there / name / rel).read_bytes()).hexdigest())
        self.assertEqual(path.read_bytes(), (self.there / name / rel).read_bytes())
    ballast, before = self.where / "something else", self.here()  # now others fill the disk: no drive goes for that, and the logs still come
    ballast.write_bytes(b"x" * (self.free() - 30_000 * self.SIZE))
    for day in range(125, 128):
      self.clock += archive.DAY
      names.append(self.drive(day))
      self.assertEqual(self.run_()["deleted"], 0)
    self.assertEqual(before - self.here(), set())
    came = {p.relative_to(self.there).as_posix() for name in names[-3:] for p in (self.there / name).rglob("*") if p.name.endswith((".zst", ".ts"))}
    self.assertEqual({n for n in came if not (self.where / n.replace("/", "/files/", 1)).is_file() and not (self.where / n).is_file()}, set())
    self.assertGreaterEqual(self.free(), self.LIMITS.last)


class TestHunt(Temporary):
  """What it starts, and what it calls bad although nothing was hit. GitHub is made up."""

  def setUp(self):
    super().setUp()
    for name, value in (("HOME", self.tmp), ("LEDGER", self.tmp / "runs.json")):
      self.enterContext(mock.patch.object(hunt, name, value))
    self.enterContext(mock.patch.object(hosts, "threex", return_value=None))  # never the real one
    self.said: list[str] = []
    self.asked: list[tuple[str, ...]] = []

  def github(self, *command, timeout=60):
    if command[:2] == ("git", "ls-tree"):  # every commit has other files
      return command[-1]
    self.asked.append(command)
    if command[:3] == ("gh", "workflow", "run"):
      return f"https://github.com/x/y/actions/runs/{100 + len(self.asked)}"
    if command[:3] == ("gh", "run", "view"):
      return json.dumps({"status": "completed", "conclusion": "success"})
    where = Path(command[command.index("-D") + 1])
    where.mkdir(parents=True)
    share = int(command[command.index("-n") + 1][-1])
    (where / "results.json").write_text(json.dumps({"runs": [self.drive(f"scene {share}")]}))
    return ""

  @staticmethod
  def drive(name, verdict="pass", **metrics):
    return {"name": name, "verdict": verdict, "why": ["hit car 32 at 8 mph"] if verdict == "fail" else [], "metrics": metrics}

  def test_every_simulation_in_the_list_exists(self):
    """GitHub would say it after ten minutes of building."""
    import shlex

    from openpilot.tools.whiskers.worldsim import __main__ as simulator
    names = [b["name"] for b in hunt.batches()]
    self.assertEqual(len(names), len(set(names)))
    for batch in hunt.batches():
      words, options = shlex.split(batch["sim"]), []
      if start := next((i for i, w in enumerate(words) if w.startswith("--")), 0):
        words, options = words[:start], words[start:]
      self.assertIn(words[0], ("suite", "sweep"), batch)
      if words[0] == "suite" and len(words) > 1 and words[1].endswith(".toml"):
        self.assertTrue(simulator.suites([Path(hosts.REPO) / words[1]]), batch)
      if words[0] == "sweep":
        scenes = [w for w in words[1:] if "=" not in w]
        combos = simulator.combinations([w for w in words[1:] if "=" in w])
        made = [s.with_values(c) for s in simulator.pick(scenes, simulator.suites()) for c in combos]
        self.assertEqual(len({m.name for m in made}), len(scenes) * len(combos))
        cars = int(options[options.index("--seeds") + 1]) if "--seeds" in options else 1
        self.assertLessEqual(len(made) * cars, 30, "more takes GitHub too long")

  def test_two_at_once_and_nothing_twice(self):
    todo = [{"name": "a", "sim": "suite"}, {"name": "b", "sim": 'sweep "x y" speed=1'}]
    with mock.patch.object(hunt, "run", self.github), mock.patch.object(hunt, "versions", return_value={"car": "c" * 40, "next": "d" * 40}), \
         mock.patch.object(hunt, "batches", return_value=todo):
      self.assertEqual(hunt.start(None, self.said.append), 2)
      self.assertEqual(hunt.start(None, self.said.append), 0)
      self.assertEqual([(r["batch"], r["commit"][0]) for r in json.loads((self.tmp / "runs.json").read_text())], [("a", "c"), ("a", "d")])
      self.assertEqual(len(hunt.collect(self.said.append)), 2)
      self.assertEqual(sorted(hunt.results(next((self.tmp / "results/a").glob("c" * 9 + "*")))), ["scene 1", "scene 2", "scene 3"])
      self.assertEqual(hunt.start(None, self.said.append), 2)
      hunt.collect(self.said.append)
      self.assertEqual(hunt.start(None, self.said.append), 0)
    self.assertIn('worldsim=sweep "x y" speed=1', sum(self.asked, ()))
    hunt.report(self.said.append)

  def test_versions_are_compared_in_one_simulator(self):
    versions = {"car": "c" * 40}
    with mock.patch.object(hunt, "run", self.github), mock.patch.object(hunt, "versions", side_effect=lambda db: dict(versions)), \
         mock.patch.object(hunt, "batches", return_value=[{"name": "a", "sim": "suite"}, {"name": "b", "sim": "sweep"}]), \
         mock.patch.object(hunt, "simulator", return_value="old") as sim:
      self.assertEqual(hunt.start(None, self.said.append, most=1), 1)
      hunt.collect(self.said.append)
      sim.return_value = "newer"
      self.assertEqual(hunt.start(None, self.said.append), 1)  # b, not a again
      hunt.collect(self.said.append)
      self.assertEqual(hunt.start(None, self.said.append), 0)
      versions["next"] = "d" * 40
      sim.return_value = "newest"
      for _ in range(2):
        self.assertEqual(hunt.start(None, self.said.append), 2)  # with something to compare, both drive in the same one
        hunt.collect(self.said.append)
      self.assertEqual(hunt.start(None, self.said.append), 0)
      sim.return_value = "after that"
      self.assertEqual(hunt.start(None, self.said.append), 0)  # compared already
    ledger = json.loads((self.tmp / "runs.json").read_text())
    self.assertEqual([(r["batch"], r["commit"][0], r["simulator"]) for r in ledger],
                     [("a", "c", "old"), ("b", "c", "newer")] + [(b, c, "newest") for b in "ab" for c in "cd"])
    self.assertEqual(len({hunt.folder(r) for r in ledger}), 6)
    self.said.clear()
    hunt.report(self.said.append)
    self.assertIn(f"a: {'c' * 9} against {'d' * 9}", " ".join(self.said))

  def test_the_report_never_mixes_two_simulators(self):
    ledger = [{"batch": "a", "sim": "suite", "commit": c * 40, "state": "done", "simulator": sim} for c, sim in (("c", "old"), ("d", "new"))]
    hunt.write(hunt.LEDGER, ledger)
    hunt.report(self.said.append)
    self.assertIn("a: ddddddddd alone", " ".join(self.said))

  KEYS = """    {"WhiskersTurnSpeed", {PERSISTENT, BOOL, "0"}},
    {"WhiskersSeenStops", {PERSISTENT | BACKUP, INT, "0"}},  // 0 off, 1 what the map has too
    {"WhiskersFullStop", {PERSISTENT, BOOL, "1"}},
    {"WhiskersMapNote", {PERSISTENT, STRING}},
"""

  def test_drives_with_the_settings_of_the_car(self):
    car = {"WhiskersTurnSpeed": "1", "WhiskersSeenStops": "2", "WhiskersFullStop": "1", "WhiskersOnlyLater": "1", "WhiskersMapNote": "a; b"}

    def git(*command, timeout=60):
      return self.KEYS if command[:2] == ("git", "show") else self.github(*command)
    todo = [{"name": "a", "sim": "suite"}]
    with mock.patch.object(hunt, "run", git), mock.patch.object(hunt, "versions", return_value={"car": "c" * 40}), \
         mock.patch.object(hunt, "batches", return_value=todo):
      self.assertEqual(hunt.start(None, self.said.append), 1)  # nothing known about the car yet
      hunt.collect(self.said.append)
      with mock.patch.object(hunt, "car_settings", return_value=car):
        self.assertEqual(hunt.words(todo[0], "c", car), "suite --real-radar --set WhiskersSeenStops=2 --set WhiskersTurnSpeed=1")
        self.assertEqual(hunt.words({"sim": "suite radar=60"}, "c", car | {"WhiskersSeenStops": "0"}), "suite radar=60 --set WhiskersTurnSpeed=1")
        self.assertNotIn("radar", hunt.words(todo[0], "c", car | {"WhiskersIgnoreRadarPoints": "1"}))
        self.assertEqual(hunt.start(None, self.said.append), 1)  # so it counts as not driven
        hunt.collect(self.said.append)
        self.assertEqual(hunt.start(None, self.said.append), 0)
      with mock.patch.object(hunt, "car_settings", return_value=car | {"WhiskersTurnSpeed": "0"}):
        self.assertEqual(hunt.start(None, self.said.append), 1)  # switched off in the car
    folders = {hunt.folder(r) for r in json.loads((self.tmp / "runs.json").read_text())}
    self.assertEqual(len(folders), 3, "each keeps its own results")

  def test_reads_the_settings_of_the_parked_car(self):
    car = mock.Mock()
    car.run.return_value = "WhiskersTurnSpeed=1\nWhiskersSeenStops=2\n"
    with mock.patch.object(hosts, "threex", return_value=car):
      self.assertEqual(hunt.car_settings(), {"WhiskersTurnSpeed": "1", "WhiskersSeenStops": "2"})
      asked = car.run.call_args.args[0]
      self.assertIn('"$(cat IsOffroad)" = 1', asked)
      for private in ("Token", "NavDestination", "Places", "python"):
        self.assertNotIn(private, asked)
      car.run.return_value = ""  # it drives
      self.assertEqual(hunt.car_settings()["WhiskersSeenStops"], "2")
      car.run.side_effect = hosts.Unreachable("no answer")
      self.assertEqual(hunt.car_settings()["WhiskersSeenStops"], "2")

  def test_late_frames_of_the_screen(self):
    """From recorded minutes. The first one has the start, a log that broke off is left out, and one that is still being copied too."""
    import zstandard
    schema = signals.load_schema()

    def minute(number, late, name="rlog.zst", cut=None):
      events = b""
      for i in range(200):
        m = schema.Event.new_message()
        m.init("uiDebug")
        m.uiDebug.frameTimeMillis, m.uiDebug.cpuTimeMillis = (67.0, 47.0) if i < late else (50.0, 36.0)
        events += m.to_bytes()
      where = self.tmp / "0000001c--aa/files" / str(number)
      where.mkdir(parents=True, exist_ok=True)
      (where / name).write_bytes(zstandard.compress(events[:cut]))
    minute(0, 200)
    minute(1, 0)
    minute(2, 40)
    minute(3, 100, cut=-7)
    minute(4, 200, name="rlog.zst.partial")
    self.assertEqual(hunt.screen(self.tmp / "0000001c--aa"), {"late": 10.0, "worst": 2, "minutes": {1: 0.0, 2: 20.0}, "work": 36.0})
    self.assertIsNone(hunt.screen(self.tmp / "nothing"))

  def test_a_version_that_drives_the_same_was_driven_already(self):
    """The same files, or others that the simulator doesn't use: the screen, the maps, tests and texts. Everything else counts"""
    files = {"openpilot/whiskers/approach.py": 1, "openpilot/selfdrive/navigation/route.py": 1, "openpilot/selfdrive/navigation/road_ahead.py": 1,
             "openpilot/selfdrive/ui/ui.py": 1, "openpilot/whiskers/tests/test_ui.py": 1, "docs/whiskerspilot/MAPS.md": 1, "STATUS.md": 1}
    trees = {"a": files, "b": files | {"openpilot/whiskers/approach.py": 2}, "c": files | dict.fromkeys(list(files)[2:], 3),
             "d": files | {"openpilot/selfdrive/navigation/route.py": 2}, "e": files | {"openpilot/whiskers/approach.py": 2, "STATUS.md": 2}}

    def git(*command, timeout=60):
      if command[-1] not in trees:
        raise RuntimeError("unknown commit")
      return "\n".join(f"100644 blob {blob}\t{name}" for name, blob in trees[command[-1]].items())
    with mock.patch.object(hunt, "run", git):
      ledger = [{"commit": "gone"}, {"commit": "a"}, {"commit": "b"}]
      self.assertEqual([hunt.twin(c, ledger) for c in "abcdex"], ["a", "b", "a", "d", "b", "x"])

  def test_which_versions(self):
    """What is on the 3X, not what its newest drive had. A branch that is already in the car isn't the next version."""
    heads = {"origin/whiskerspilot-release": "b", "origin/whiskerspilot-candidate": "c", "origin/whiskerspilot-morning": "a", "old": "d"}
    older = {("a", "b"), ("b", "b")}

    def git(*command, timeout=60):
      if command[1] == "rev-parse" and command[2].split("^")[0] in heads:
        return heads[command[2].split("^")[0]]
      if command[1] == "fetch" or (command[1] == "merge-base" and command[3:] in older):
        return ""
      raise RuntimeError("git")
    db = mock.Mock()
    db.execute.return_value.fetchone.return_value = ("old",)
    self.assertTrue(hunt.candidates())
    names = ["whiskerspilot-gone", "whiskerspilot-candidate", "whiskerspilot-morning"]
    with mock.patch.object(hunt, "run", git), mock.patch.object(hunt, "candidates", return_value=names):
      self.assertEqual(hunt.versions(db), {"car": "b", "next": "c"})
      del heads["origin/whiskerspilot-candidate"]
      self.assertEqual(hunt.versions(db), {"car": "b"})
      del heads["origin/whiskerspilot-release"]
      self.assertEqual(hunt.versions(db), {"car": "d", "next": "a"})
      db.execute.return_value.fetchone.return_value = None
      self.assertEqual(hunt.versions(db), {"next": "a"})

  def test_one_at_a_time(self):
    todo = [{"name": "a", "sim": "suite"}]
    with mock.patch.object(hunt, "run", self.github), mock.patch.object(hunt, "versions", return_value={"car": "c" * 40}), \
         mock.patch.object(hunt, "batches", return_value=todo):
      with hunt.alone() as first:
        self.assertTrue(first)
        self.assertEqual((hunt.start(None, self.said.append), hunt.collect(self.said.append), self.asked), (0, [], []))
      (self.tmp / "lock").touch()
      os.utime(self.tmp / "lock", (0, 0))  # its owner was ended
      self.assertEqual(hunt.start(None, self.said.append), 1)
    self.assertFalse((self.tmp / "lock").exists())

  def test_a_run_without_results_is_tried_once_more(self):
    def nothing(*command, timeout=60):
      if command[:3] == ("gh", "run", "download"):
        raise RuntimeError("gh run download: no artifact matches any of the names")
      return self.github(*command)
    with mock.patch.object(hunt, "run", nothing), mock.patch.object(hunt, "versions", return_value={"car": "c" * 40}), \
         mock.patch.object(hunt, "batches", return_value=[{"name": "a", "sim": "suite"}]):
      for expected in (1, 1, 0):
        self.assertEqual(hunt.start(None, self.said.append), expected)
        self.assertEqual(hunt.collect(self.said.append), [])

  def test_feel_and_what_got_worse(self):
    car = {n: self.drive(n, **m) for n, m in {"nod": {"left_at_stop": 1.4}, "bend": {"side_accel_most": 2.0}, "same": {"jerk_95": 1.7},
                                               "lane change left": {"line_least_m": -2.9}}.items()} | {"hit": self.drive("hit", "fail")}
    following = {n: self.drive(n, **m) for n, m in {"nod": {"left_at_stop": 0.5}, "bend": {"side_accel_most": 2.8}, "same": {"jerk_95": 1.7},
                                                     "lane change left": {"line_least_m": -2.9}, "only there": {}}.items()} | {"hit": self.drive("hit")}
    said = hunt.judge(car, following)
    self.assertEqual(said, {"worse": ["bend: fast through the bend (2.8)"], "both": ["same: uneven (1.7)"],
                            "better": ["hit: was hit car 32 at 8 mph", "nod: was nods at the end of the stop (1.4)"]})

  def test_what_is_left_of_the_braking_when_it_stands(self):
    for left in (0.4, 1.5):
      t = np.arange(0, 12, 0.1)
      a = np.where(t < 5, 0.0, -left)
      v = np.maximum(5 * left - np.maximum(t - 5, 0) * left, 0)
      np.savez(self.tmp / "x.npz", t=t, v=v, a=np.where(v > 0.01, a, 0))
      self.assertAlmostEqual(hunt.left_at_stop(self.tmp / "x.npz"), left, delta=0.05)
    np.savez(self.tmp / "x.npz", t=t, v=np.full(len(t), 9.0), a=np.zeros(len(t)))
    self.assertIsNone(hunt.left_at_stop(self.tmp / "x.npz"))

  def test_what_has_been_driven_with(self):
    for drive, km in (("00000001--a", 20.0), ("00000002--b", 10.0), ("00000003--c", 0.0)):
      self.db.execute("insert into drives(drive, engaged_km) values(?, ?)", (drive, km))
      for param, value in (("WhiskersMapCurves", "True"), ("WhiskersMemoryless", "True"), ("WhiskersSeenStops", "0"), ("Gone", "True")):
        self.db.execute("insert into settings(drive, name, value) values(?, ?, ?)", (drive, param, value))
    self.assertEqual(hunt.settings(self.db, self.said.append), ["WhiskersMapCurves"])
    self.assertEqual(hunt.driven_with(self.db), {"WhiskersMapCurves": 30.0})

  def test_a_check_in_the_driveway_is_no_new_drive(self):
    """0x25 of 2026-12-30: ten minutes in park, and three sessions set out to review it."""
    self.enterContext(mock.patch.object(hunt.archive, "root", return_value=self.tmp))
    add = "insert into drives(drive, km) values(?, ?)"
    self.db.execute(add, ("00000001--a", 12.0))
    self.db.execute(add, ("00000002--b", 0.0))
    hunt.drives(self.db, self.said.append)
    self.assertEqual(self.said, ["new drives: 00000001", "  only parked so far: 00000002"])
    self.said.clear()
    hunt.drives(self.db, self.said.append)
    self.assertEqual(self.said, ["new drives: none", "  since somebody last asked. The last that moved: 00000001, 12.0 km"])
    self.said.clear()
    self.db.execute("update drives set km = 3 where drive = '00000002--b'")  # the rest of it has arrived
    alert = json.dumps({"text": "whiskersIce/warning"})
    self.db.execute("insert into events(drive, minute, second, kind, facts) values('00000002--b', 0, 15, 'alert', ?)", (alert,))
    hunt.drives(self.db, self.said.append)
    self.assertEqual(self.said, ["new drives: 00000002", "  whiskersIce/warning: 1 times in 1 of them, 1 at the start"])
    self.said.clear()
    hunt.drives(self.db, self.said.append)
    self.assertEqual(self.said, ["new drives: none", "  since somebody last asked. The last that moved: 00000002, 3.0 km"])

  def test_nags(self):
    for drive in ("00000001--a", "00000002--b", "00000003--c"):
      for minute, kind in ((0, "whiskersIce/warning"), (3, "steerOverride/overrideLateral")):
        self.db.execute("insert into events(drive, minute, second, kind, facts) values(?, ?, 15, 'alert', ?)", (drive, minute, json.dumps({"text": kind})))
    self.assertEqual(hunt.nags(self.db), [("whiskersIce/warning", 3, 3, 3)])
    self.assertEqual(hunt.nags(self.db, "00000002--b"), [("whiskersIce/warning", 1, 1, 1)])


class TestSchema(unittest.TestCase):
  def test_wherever_the_script_is(self):
    """On the 3X it is only two folders below the top. Until 2026-12-29 that alone made every log there unreadable."""
    for place in ("/data/whiskers_pipeline/bundle/signals.py", "/signals.py"):
      with mock.patch.object(signals, "__file__", place), self.assertRaisesRegex(SystemExit, "no message definitions"):
        signals.load_schema()

  def test_beside_openpilots_own(self):
    """Loaded twice, the process ends on the spot. In the test run of 2026-12-30 that took 918 waiting tests with it."""
    own, ours = "from openpilot.cereal import log", "from openpilot.tools.whiskers.pipeline import signals; mine = signals.load_schema()"
    for script in (f"{own}\n{ours}", f"{ours}\n{own}", f"{ours}\nassert signals.load_schema() is mine"):
      if own in script and importlib.util.find_spec("opendbc") is None:
        continue  # cereal can't be used here
      done = subprocess.run([sys.executable, "-W", "ignore", "-c", script + "\nmine.Event.new_message().to_bytes()"], capture_output=True, text=True)
      self.assertEqual(done.returncode, 0, script + done.stderr[-500:])


class TestProgram(Temporary):
  def test_the_copy_can_do_all_of_an_update(self):
    """What Windows' tasks run is a copy. On 2026-12-29 five files were missing in it that the server needs to read logs."""
    where = archive_service.put_program(self.tmp / "program")
    script = """
import json, sys
from openpilot.tools.whiskers.pipeline import __main__, archive, collect, facts, gate, habits, hosts, store, twin
from openpilot.tools.whiskers.pipeline import archive_service, dashboard
assert len(hosts.bundle()) == 1 + len(hosts.SCHEMA), sorted(hosts.bundle())
from openpilot.whiskers import road_memory
assert twin.ask_maps(None, hosts.REPO) == 0 == road_memory.ask_map(road_memory.Memory(), None, ""), "no maps and no roads, but all of its code"
print(hosts.REPO)
"""
    env = os.environ | {"PYTHONPATH": str(where), "PYTHONUTF8": "1"}
    done = subprocess.run([sys.executable, "-W", "ignore", "-c", script], env=env, cwd=self.tmp, capture_output=True, text=True)
    self.assertEqual(done.returncode, 0, done.stderr)
    self.assertEqual(Path(done.stdout.strip()).resolve(), where.resolve())
    version = (where / "VERSION").read_text()
    (where / "openpilot" / "tools" / "whiskers" / "pipeline" / "old.py").write_text("")
    (where / "openpilot" / "tools" / "whiskers" / "pipeline" / "archive.py").write_text("")
    self.assertEqual((archive_service.put_program(where) / "VERSION").read_text(), version)
    self.assertFalse((where / "openpilot" / "tools" / "whiskers" / "pipeline" / "old.py").exists())
    self.assertTrue((where / "openpilot" / "tools" / "whiskers" / "pipeline" / "archive.py").stat().st_size)


class TestImprove(Temporary):
  def test_backlog_and_attribution(self):
    c = cruising(1200)
    c["curvature"][100:200] = 0.015
    drive(self.tmp / "s" / "00000001--abc", c, 2, modes={"X": False}, context=[[5600, "set.X", True]])
    facts.update(self.db, self.tmp / "s")
    self.assertEqual(improve.backlog(self.db)[0]["kind"], "curve")
    rows = improve.compare(self.db, "X", "curve")
    self.assertEqual([(r["value"], r["times"]) for r in rows], [("False", 1), ("True", 0)])

  def test_the_same_curve_on_two_drives_is_a_spot(self):
    for i, shift in enumerate((0, 20, 4000)):  # meters
      c = cruising() | {"gps_lat": 30 + (np.arange(600) * 1.5 + shift) / 111_000, "gps_lon": np.full(600, -40.0)}
      c["curvature"][100:200] = 0.015
      drive(self.tmp / "s" / f"0000000{i}--abc", c)
    facts.update(self.db, self.tmp / "s")
    self.assertEqual([(x["kind"], x["side"], x["drives"]) for x in improve.spots(self.db)], [("curve", "right", 2)])
    self.assertNotIn("at", improve.spots(self.db)[0])

  def test_places_stay_hidden_under_another_name(self):
    self.db.execute("insert into events(drive,lat,lon) values('x',30.01,-40.01)")
    self.assertEqual(store.query(self.db, "select lat as a, abs(lon) as b, drive from events"), [{"a": None, "b": None, "drive": "x"}])
    self.assertEqual(store.query(self.db, "select lat a from events", places=True), [{"a": 30.01}])

  def test_chance(self):
    self.assertAlmostEqual(improve.chance(5, 5, 10, 10), 1)
    self.assertAlmostEqual(improve.chance(0, 10, 10, 10), 2 / 1024)

  def test_query_cannot_change_anything(self):
    db = store.connect(self.tmp / "drives.db", read_only=True)
    self.addCleanup(db.close)
    with self.assertRaises(store.sqlite3.OperationalError):
      store.query(db, "delete from drives")


class TestGate(Temporary):
  def test_matrix(self):
    for name, check in gate.matrix().items():
      self.assertIn(check["where"], ("pc", "oracle", "wsl", "car"), name)
      self.assertTrue(check["proves"] and check["files"], name)
    picked = gate.chosen(["openpilot/selfdrive/ui/x.py"], gate.matrix())
    self.assertIn("screens", picked)
    self.assertIn("no-comma", picked)
    self.assertNotIn("safety", picked)

  def test_private_things_are_found_and_not_repeated(self):
    lines = ["x = 30.0123, -40.0456", "x = 51.5, -0.12", "v = 1.25", "KMH" + "ABCDEF12345678", "drive to grandma's", "3X costs 12345678901234567"]
    found = gate.private_lines(lines, [(30.0, -40.0)], ["Grandma's"])
    self.assertEqual([f.split(":")[0] for f in found], ["added line 1", "added line 4", "added line 5"])
    self.assertNotIn("30.01", " ".join(found))

  def test_signature_ignores_what_changes(self):
    a = gate.signature("FAIL: test_x (a.B)\nValueError: 12 at 0x7f\nfine\n")
    self.assertEqual(a, gate.signature("noise\nFAIL: test_x (a.B)\nValueError: 99 at 0x11\n"))
    self.assertEqual(gate.triage("FAIL: test_x (a.B)\nFAIL: test_y (a.B)", a)["new"], ["FAIL: test_y (a.B)"])

  def test_the_game_counts_as_running_when_unsure(self):
    with mock.patch.object(gate.sys, "platform", "win32"), mock.patch.object(gate.subprocess, "run", return_value=mock.Mock(returncode=1, stdout="")):
      self.assertTrue(gate.gaming())

  def test_waiting_is_not_ready(self):
    checks = {"a": {"where": "pc", "command": "true", "files": ["*"]}, "b": {"where": "car", "command": "", "files": ["*"]}}
    with (
      mock.patch.object(gate, "matrix", return_value=checks),
      mock.patch.object(gate, "changed", return_value=["x"]),
      mock.patch.object(gate, "EVIDENCE", self.tmp),
      mock.patch.object(gate, "git", return_value="abc"),
      mock.patch.object(gate, "run_here", return_value=(0, "")),
    ):
      report = gate.run(say=lambda _: None)
    self.assertEqual({n: r["state"] for n, r in report["checks"].items()}, {"a": "passed", "b": "waiting"})
    self.assertFalse(report["ready"])

  def test_results_from_the_server(self):
    said = "@@start build\nok\n\n@@end build 0\n@@start a\nfine\n\n@@end a 0\n@@start b\nFAIL: x\n\n@@end b 1\n"
    host = mock.Mock(folder="~/x", run=mock.Mock(return_value=said))
    with mock.patch.object(hosts, "oracle", return_value=host):
      self.assertEqual({n: c for n, (c, _) in gate.run_oracle({"a": "x", "b": "y"}, "z", "c").items()}, {"a": 0, "b": 1})
      self.assertEqual(host.run.call_args.args[1].decode().count("./ci_host.sh"), host.run.call_args.args[1].decode().count("< /dev/null"))
      self.assertIn("build z c ", host.run.call_args.args[1].decode())  # the commit, wherever the branch is by now
      host.run.return_value = "@@start build\nbusy\n@@end build 75\n"
      with self.assertRaises(hosts.Unreachable):
        gate.run_oracle({"a": "x"}, "z", "c")
      host.run.return_value = "@@start build\nerror\n\n@@end build 2\n"
      self.assertEqual({n: c for n, (c, _) in gate.run_oracle({"a": "x"}, "z", "c").items()}, {"a": 1})


class TestAgents(Temporary):
  def setUp(self):
    super().setUp()
    self.enterContext(mock.patch.object(agents, "TASKS", self.tmp / "tasks"))
    self.enterContext(mock.patch.object(agents, "prepare", return_value=self.tmp))
    self.enterContext(mock.patch.object(agents.shutil, "disk_usage", return_value=mock.Mock(free=1e12)))
    self.enterContext(mock.patch.object(agents.shutil, "which", return_value="claude"))
    self.enterContext(mock.patch.object(gate, "changed", return_value=["x"]))
    self.enterContext(mock.patch.object(gate, "git", return_value=""))
    self.push = self.enterContext(mock.patch.object(agents, "push"))

  def go(self, answers, reports, budget=10.0):
    said = [mock.Mock(returncode=0, stderr="", stdout=json.dumps({"result": a, "total_cost_usd": 0.5})) for a in answers]
    with mock.patch.object(agents.subprocess, "run", side_effect=said) as run, mock.patch.object(gate, "run", side_effect=reports):
      return agents.run("fix-it", budget, say=lambda _: None), run

  GOOD = {"checks": {"a": {"state": "passed"}, "drive": {"state": "waiting"}}}
  BAD = {"checks": {"a": {"state": "failed", "signs": ["FAIL: x"]}}}

  def test_through_repair_and_review(self):
    agents.new("fix-it", "goal", ["works"])
    task, run = self.go(["did it", "fixed", "VERDICT: accept"], [self.BAD, self.GOOD])
    self.assertEqual((task["step"], task["repairs"], self.push.call_count), ("done", 1, 2))
    self.assertIn("Not proven yet: drive", agents.report_of(task))
    self.assertIn("FAIL: x", run.call_args_list[1].kwargs["input"])
    self.assertIn("Driver monitoring is off", run.call_args_list[0].kwargs["input"])
    self.assertNotIn("bypassPermissions", run.call_args_list[2].args[0])

  def test_gives_up_after_two_repairs_and_can_go_on(self):
    agents.new("fix-it", "goal", ["works"])
    with self.assertRaises(agents.Refused):
      self.go(["did it", "1", "2"], [self.BAD] * 3)
    self.assertEqual(agents.read("fix-it")["step"], "gate")

  def test_money(self):
    agents.new("fix-it", "goal", ["works"])
    with mock.patch.object(agents, "spent_today", return_value=agents.DAILY), self.assertRaises(agents.Refused):
      self.go([], [])
    self.assertLessEqual(sum(agents.SHARES[s] * n for s, n in (("implement", 1), ("repair", agents.REPAIRS), ("review", 1))), 1.0001)

  def test_needs_a_way_to_tell_that_it_is_done(self):
    for name, accept in (("fix-it", []), ("../x", ["y"])):
      with self.assertRaises(agents.Refused):
        agents.new(name, "goal", accept)


class TestPush(unittest.TestCase):
  def test_never_the_shared_branch_or_private_things(self):
    for branch, problems in (("whiskerspilot", []), ("master", []), ("whiskerspilot-x", ["a position"])):
      with (
        mock.patch.object(gate, "git", return_value=branch) as git,
        mock.patch.object(gate, "guard", return_value=problems),
        self.assertRaises(agents.Refused),
      ):
        agents.push(Path("."))
      self.assertNotIn("push", [c.args[0] for c in git.call_args_list])


class TestFullDisk(unittest.TestCase):
  """This computer's disk is full in the middle of a file: what was there stays, and the next round goes on."""

  NAME = "00000001--0123456789"

  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder = Path(folder.name)

  def host(self, record):
    return SimpleNamespace(name="3x", run=lambda *_, **__: f"@@ {self.NAME}\n{json.dumps(record)}\n")

  @staticmethod
  def full(path, data):
    with open(path, "wb") as f:
      f.write(data[: len(data) // 2])
    raise OSError(28, "No space left on device")

  def test_record(self):
    file = self.folder / f"{self.NAME}.json"
    self.assertEqual(collect.records(self.host({"marks": [1]}), self.folder), 1)
    with mock.patch.object(Path, "write_bytes", self.full), self.assertRaises(OSError):
      collect.records(self.host({"marks": [1, 2]}), self.folder)
    self.assertEqual(json.loads(file.read_text()), {"marks": [1]})
    self.assertEqual([p.name for p in self.folder.iterdir()], [file.name])
    self.assertEqual(collect.records(self.host({"marks": [1, 2]}), self.folder), 1)
    self.assertEqual(json.loads(file.read_text()), {"marks": [1, 2]})
    collect.records(self.host({"marks": []}), self.folder)  # fewer than here
    self.assertEqual(json.loads(file.read_text()), {"marks": [1, 2]})

  def test_record_that_was_cut_off_before(self):
    file = self.folder / f"{self.NAME}.json"
    for cut in ('{"marks": [1, ', "", "[]"):
      file.write_text(cut)
      self.assertEqual(collect.records(self.host({"marks": []}), self.folder), 1)
      self.assertEqual(json.loads(file.read_text()), {"marks": []})

  def test_signals(self):
    file, old, new = self.folder / self.NAME / "3.json", b'{"log": "short"}', b'{"log": "full"}'
    file.parent.mkdir()
    file.write_bytes(old)
    file.with_suffix(".npz").write_bytes(b"old arrays")

    def tar(names):
      out = io.BytesIO()
      with tarfile.open(fileobj=out, mode="w") as t:
        for name in names.decode().splitlines():
          data = new if name.endswith(".json") else b"new arrays"
          info = tarfile.TarInfo(name)
          info.size = len(data)
          t.addfile(info, io.BytesIO(data))
      return out.getvalue()

    host = SimpleNamespace(folder="/x", run=lambda *_, **__: f"{len(new)} {self.NAME}/3.json\n", raw=lambda _, names, timeout: tar(names))
    with mock.patch.object(Path, "write_bytes", self.full), self.assertRaises(OSError):
      collect.fetch(host, self.folder)
    self.assertEqual((file.read_bytes(), file.with_suffix(".npz").read_bytes(), len(list(file.parent.iterdir()))), (old, b"old arrays", 2))
    self.assertEqual(collect.fetch(host, self.folder), 1)
    self.assertEqual((file.read_bytes(), file.with_suffix(".npz").read_bytes()), (new, b"new arrays"))

  def test_the_rest_goes_on(self):
    said = []
    with (
      mock.patch.object(collect.hosts, "HOME", self.folder),
      mock.patch.object(collect.hosts, "oracle", lambda: self.host({})),
      mock.patch.object(collect, "install", mock.Mock(side_effect=OSError(28, "No space left on device"))),
      mock.patch.object(Path, "write_bytes", self.full),
    ):
      result = collect.collect(use_3x=False, say=said.append)
    self.assertIn("No space", result["hosts"]["oracle"]["error"])
    self.assertEqual((len(said), list(self.folder.iterdir())), (2, []))


class TestCiHost(unittest.TestCase):
  def test_script_parses(self):
    try:
      p = subprocess.run(["bash", "-n"], input=(hosts.HERE / "ci_host.sh").read_bytes().replace(b"\r\n", b"\n"), capture_output=True)
    except OSError:
      self.skipTest("no bash")
    self.assertEqual((p.returncode, p.stderr), (0, b""))


if __name__ == "__main__":
  unittest.main()
