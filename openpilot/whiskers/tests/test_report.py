"""The drive's summary, spoken notes, kept moments, the blind comparison, and the desktop's report, take-over cases and clips, with real messages."""
import json
import os
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

import openpilot.cereal.messaging as messaging
from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.system.loggerd import deleter
from openpilot.tools.lib.logreader import save_log
from openpilot.tools.whiskers import clip, drive_files, report, takeovers
from openpilot.tools.whiskers.fake_drives import write_video
from openpilot.whiskers import blind_test, bookmark_notes, drive_records, drive_summary, retention
from openpilot.whiskers.drive_extras import Extras
from openpilot.whiskers.tests.test_dm_off import sonata_cp
from openpilot.whiskers.tests.test_researchd import DRIVE, ResearcherTest

A = "00000001--aaaaaaaaaa"
MONO = 5_000_000_000_000  # ns


def event(service: str, t: float, **fields):
  msg = messaging.new_message(service, valid=True)
  msg.logMonoTime = MONO + int(t * 1e9)
  target = getattr(msg, service)
  for name, value in fields.items():
    setattr(target, name, value)
  return msg.as_reader()


def car(t: float, v: float = 20.0, a: float = 0.0, **fields):
  return event("carState", t, vEgo=v, aEgo=a, **fields)


def selfdrive(t: float, enabled: bool = True, **fields):
  return event("selfdriveState", t, enabled=enabled, **fields)


def radar(t: float, distance: float, closing: float = 0.0, lead_speed: float = 20.0):
  msg = messaging.new_message("radarState", valid=True)
  msg.logMonoTime = MONO + int(t * 1e9)
  msg.radarState.leadOne.present = True
  msg.radarState.leadOne.dRel, msg.radarState.leadOne.vRel, msg.radarState.leadOne.vLead = distance, -closing, lead_speed
  return msg.as_reader()


def drive_messages(seconds: int = 120, engaged: bool = True, brake_at: float | None = 60.0) -> list:
  """At 20 m/s, 10 times a second. A brake press at brake_at ends openpilot for good."""
  found = []
  for i in range(seconds * 10):
    t = i / 10
    braking = brake_at is not None and brake_at <= t < brake_at + 3
    on = engaged and (brake_at is None or t < brake_at)
    found.append(selfdrive(t - 0.01, on))
    found.append(car(t, a=-4.0 if braking else 0.0, brakePressed=braking))
  return sorted(found, key=lambda m: m.logMonoTime)


class TestSummary(OpenpilotTestCase):
  def test_counts(self):
    summary = drive_summary.Summary()
    for msg in drive_messages():
      summary.message(msg)
    found = summary.as_dict()
    assert found["seconds"] == 120 and abs(found["meters"] - 2400) < 10
    assert 55 <= found["engagedSeconds"] <= 61
    assert found["takeovers"] == {"brake": 1, "steering": 0, "gas": 0, "alert": 0}
    assert found["hardBraking"] == {"openpilot": 0, "driver": 1}, "the driver's foot was on it"
    assert summary.long_enough and [kind for _, kind in summary.events] == ["brake"]

  def test_steering_warnings_stops_and_margins(self):
    summary = drive_summary.Summary()
    summary.message(selfdrive(0.0))
    for i in range(20):
      summary.message(car(i / 10, steeringPressed=5 <= i < 15))
    assert summary.takeovers["steering"] == 1
    for t in (3.0, 3.1):
      summary.message(selfdrive(t, alertType="fcw/permanent", alertStatus="critical"))
    assert summary.warnings == {"fcw": 1} and summary.takeovers["alert"] == 0, "the steering take-over was just before it"
    summary.message(selfdrive(9.0, alertType="steerSaturated/warning", alertStatus="userPrompt"))
    for i in range(30, 50):
      summary.message(car(i / 10, v=0.0 if i > 40 else 10.0))
    assert summary.stops == 1
    summary.message(car(6.0, v=20.0))
    for i in range(20):
      summary.message(radar(6 + i / 10, 24.0, closing=4.0))
    assert summary.as_dict()["minTimeGap"] == 1.2 and summary.as_dict()["minTimeToCollision"] == 6.0

  def test_hands_off_the_brake_while_off_is_not_a_takeover(self):
    summary = drive_summary.Summary()
    for msg in drive_messages(engaged=False, brake_at=10.0):
      summary.message(msg)
    assert not summary.events and summary.engaged_seconds == 0

  def test_lines(self):
    summary = drive_summary.Summary()
    for msg in drive_messages():
      summary.message(msg)
    said = drive_summary.lines(summary.as_dict() | {"notes": 1, "momentsKept": 2}, False)
    assert said[0] == "2 min, 1.5 mi, WhiskersPilot drove 50%"
    assert "You took over once: brake 1" in said and "1 spoken note, 2 moments kept" in said
    assert "2.4 km" in drive_summary.lines(summary.as_dict(), True)[0]
    assert drive_summary.lines({"seconds": "x"}, False) == []

  def test_nonsense_param(self):
    params = Params()
    assert drive_summary.read(params) is None
    for value in ([1], {"seconds": "a", "meters": 3}, {}):
      params.put(drive_summary.PARAM, value, block=True)
      assert drive_summary.read(params) is None
    params.put(drive_summary.PARAM, {"seconds": 100, "meters": 900}, block=True)
    drive_summary.dismiss(params)
    assert drive_summary.read(params)["dismissed"]


class TestResearcherExtras(ResearcherTest):
  def drive(self, messages: list) -> None:
    for start in range(0, len(messages), 20):  # as they arrive, a tenth of a second at a time
      chunk = messages[start:start + 20]
      states = [m for m in chunk if m.which() == "carState"]
      self.researcher.extra_messages(states, [m for m in chunk if m.which() == "selfdriveState"], self.now)
      self.step()

  def test_summary_by_default(self):
    self.start()
    self.drive(drive_messages())
    self.researcher.save(self.now)
    last = drive_summary.read(Params())
    assert last["drive"] == DRIVE and last["takeovers"]["brake"] == 1 and "blind" not in last
    assert drive_records.read(DRIVE)["summary"]["takeovers"]["brake"] == 1

  def test_short_drive_leaves_the_last_one(self):
    Params().put(drive_summary.PARAM, {"seconds": 900, "meters": 9000}, block=True)
    self.start()
    self.drive(drive_messages(seconds=20, brake_at=None))
    self.researcher.save(self.now)
    assert drive_summary.read(Params())["seconds"] == 900

  def test_everything_off(self):
    params = Params()
    for name in ("WhiskersDriveSummary", "WhiskersAutoClip"):
      params.put_bool(name, False, block=True)
    self.start()
    self.drive(drive_messages())
    self.researcher.mark("hardBraking", self.now)
    self.researcher.bookmark(self.now)
    self.researcher.save(self.now)
    record = drive_records.read(DRIVE)
    assert drive_summary.read(params) is None and not {"summary", "notes", "blindTest"} & set(record)
    assert drive_records.auto_kept(DRIVE) == set() and not list(drive_records.folder().glob("*.note-*"))

  def test_hard_moments_are_kept(self):
    self.start()
    self.researcher.mark("bookmark", self.now)
    assert drive_records.auto_kept(DRIVE) == set(), "bookmarks are already held"
    self.researcher.mark("hardBraking", self.now, value=5.0)
    self.researcher.mark("jolt", self.now + 10)
    assert drive_records.auto_kept(DRIVE) == {0}
    assert [m["kind"] for m in self.researcher.record.marks][-1] == "jolt", "the record has it, though the message has no word for it"

  def test_wrenching_the_wheel(self):
    self.start()
    for torque, kinds in ((200.0, []), (500.0, ["strongTakeover"])):
      messages = [selfdrive(0.0)] + [car(i / 10, steeringPressed=True, steeringTorque=torque) for i in range(10)]
      self.drive(messages)
      assert [m["kind"] for m in self.researcher.record.marks] == kinds, torque

  def test_critical_alert(self):
    self.start()
    self.drive([selfdrive(0.0, alertStatus="critical", alertType="steerSaturated/warning"), car(0.0)])
    assert [m["kind"] for m in self.researcher.record.marks] == ["takeControl"]

  def test_a_jolt(self):
    extras, marks = Extras(Params()), []
    extras.accelerometer([(9.81, 0.0, 0.0)] * 300, marks.append)
    extras.accelerometer([(20.0, 0.0, 0.0)] * 20, marks.append)  # up and down: a pothole
    assert not marks
    extras.accelerometer([(9.81, 9.0, 0.0)] * 5, marks.append)
    assert marks and set(marks) == {"jolt"}

  def test_a_broken_part_stays_alone(self):
    self.start()
    self.researcher.extras.summary.message = mock.Mock(side_effect=ZeroDivisionError)
    self.drive(drive_messages(seconds=5, brake_at=None))
    assert "the drive's summary" in self.researcher.extras.failed
    self.researcher.save(self.now)
    assert drive_records.read(DRIVE)["drive"] == DRIVE


def audio(seconds: float, rate: int = 16000):
  msg = messaging.new_message("rawAudioData", valid=True)
  msg.rawAudioData.data = b"\x10\x00" * int(seconds * rate)
  msg.rawAudioData.sampleRate = rate
  return msg.as_reader().rawAudioData


class TestNotes(OpenpilotTestCase):
  def test_twenty_seconds(self):
    recorder = bookmark_notes.Recorder()
    assert recorder.start(A, 75.2, 100.0) and not recorder.start(A, 76.0, 101.0), "one at a time"
    for _ in range(30):
      recorder.feed([audio(1.0)], 101.0)
    assert not recorder.recording and recorder.notes == [{"file": f"{A}.note-75.wav", "seconds": 20.0}]
    with wave.open(str(drive_records.folder() / f"{A}.note-75.wav")) as f:
      assert (f.getframerate(), f.getnchannels(), f.getnframes()) == (16000, 1, 320000)

  def test_the_drive_ends_first(self):
    recorder = bookmark_notes.Recorder()
    recorder.start(A, 5, 100.0)
    recorder.feed([audio(3.0)], 101.0)
    recorder.finish()
    with wave.open(str(drive_records.folder() / f"{A}.note-5.wav")) as f:
      assert f.getnframes() == 48000

  def test_power_loss_leaves_something_that_plays(self):
    recorder = bookmark_notes.Recorder()
    recorder.start(A, 5, 100.0)
    recorder.feed([audio(3.0)], 101.0)
    with wave.open(str(drive_records.folder() / f"{A}.note-5.wav")) as f:
      assert len(f.readframes(f.getnframes())) == 96000

  def test_silence_and_full_disk(self):
    recorder = bookmark_notes.Recorder()
    recorder.start(A, 5, 100.0)
    recorder.feed([], 130.0)  # micd says nothing
    assert not recorder.recording and not recorder.notes
    recorder.start(A, 9, 200.0)
    with mock.patch("builtins.open", side_effect=OSError("no space")):
      recorder.feed([audio(1.0)], 201.0)
    assert not recorder.recording and not recorder.notes
    with mock.patch.object(bookmark_notes.shutil, "disk_usage", return_value=mock.Mock(free=10)):
      assert not recorder.start(A, 12, 300.0)

  def test_not_a_drive(self):
    assert not bookmark_notes.Recorder().start("../../etc", 1, 1.0) and not bookmark_notes.Recorder().start("", 1, 1.0)

  def test_oldest_notes_go_first(self):
    drive_records.folder().mkdir(parents=True, exist_ok=True)
    for i in range(3):
      path = drive_records.folder() / f"{A}.note-{i}.wav"
      path.write_bytes(bytes(1000))
      os.utime(path, (1000 + i, 1000 + i))
    bookmark_notes.prune(drive_records.folder(), 2500)
    assert sorted(p.name for p in drive_records.folder().glob("*.wav")) == [f"{A}.note-1.wav", f"{A}.note-2.wav"]

  def test_the_line_on_the_screen(self):
    notice = bookmark_notes.ListeningNotice()

    def update(tapped: bool):
      return notice.update(mock.Mock(updated={"userBookmark": tapped}), None, False, "", False)
    assert update(False) is None
    assert update(True).alert_text_1 == "Listening for Your Note"
    shown = 1
    while update(shown == 100) is not None:  # a second tap doesn't make it longer
      shown += 1
    assert shown == 2000


class TestAutoKeep(OpenpilotTestCase):
  def minutes(self, drive: str, count: int) -> list[str]:
    folders = []
    for minute in range(count):
      folder = Path(Paths.log_root()) / f"{drive}--{minute}"
      folder.mkdir(parents=True, exist_ok=True)
      (folder / "qlog.zst").write_bytes(b"x" * 100)
      folders.append(folder.name)
    return folders

  def order(self, folders: list[str], **limits):
    with mock.patch.multiple(retention, RECENT=0, **limits):
      order = retention.Order(folders, retention.Records())
      return [order.rank(folder) for folder in folders]

  def test_around_the_moment_after_everything_else_and_below_what_the_driver_kept(self):
    folders = self.minutes(A, 6)
    drive_records.auto_keep(A, 2)
    ordinary, auto = retention.ORDINARY, retention.AUTO
    assert self.order(folders) == [ordinary, auto, auto, auto, ordinary, ordinary]
    assert retention.AUTO < retention.KEPT < retention.EVIDENCE
    Params().put_bool("WhiskersAutoClip", False, block=True)
    assert self.order(folders) == [ordinary] * 6

  def test_bounded_newest_first(self):
    folders = self.minutes(A, 12)
    for minute in (1, 5, 9):
      drive_records.auto_keep(A, minute)
    assert [i for i, rank in enumerate(self.order(folders, AUTO_MINUTES=4)) if rank == retention.AUTO] == [6, 8, 9, 10]
    assert [i for i, rank in enumerate(self.order(folders, AUTO_BYTES=250)) if rank == retention.AUTO] == [9, 10]

  def test_nonsense_file(self):
    folders = self.minutes(A, 2)
    drive_records.folder().mkdir(parents=True, exist_ok=True)
    (drive_records.folder() / f"{A}.auto").write_bytes(b"\xff\x00 nine\n-3\n")
    assert self.order(folders) == [retention.ORDINARY] * 2

  def test_the_deleter_takes_ordinary_minutes_first(self):
    self.minutes(A, 8)
    drive_records.auto_keep(A, 1)
    with mock.patch.object(retention, "RECENT", 0), mock.patch.object(deleter, "records", retention.Records()), \
         mock.patch.object(deleter, "get_available_bytes", return_value=0), mock.patch.object(deleter, "get_available_percent", return_value=0):
      gone = [Path(deleter.deleter_step()[1]).name.rsplit("--", 1)[1] for _ in range(8)]
    assert gone == ["3", "4", "5", "6", "7", "0", "1", "2"]


class TestBlind(OpenpilotTestCase):
  def setup_method(self):
    self.params = Params()
    CP = sonata_cp()
    CP.openpilotLongitudinalControl = True
    self.params.put("CarParamsPersistent", CP.to_bytes(), block=True)

  def test_off_by_default(self):
    blind_test.start_drive(self.params)
    assert blind_test.active(self.params) is None and self.params.get("WhiskersSmoothStops") is None
    blind_test.restore(self.params)
    assert self.params.get("WhiskersSmoothStops") is None

  def test_the_setting_comes_back(self):
    self.params.put("WhiskersBlindTest", "stops", block=True)
    for own in (None, False, True):
      self.params.remove("WhiskersSmoothStops")
      if own is not None:
        self.params.put_bool("WhiskersSmoothStops", own, block=True)
      for pick in (0, 1):
        blind_test.start_drive(self.params, lambda n, pick=pick: pick)
        assert self.params.get("WhiskersSmoothStops") is bool(pick)
        blind_test.restore(self.params)
        assert self.params.get("WhiskersSmoothStops") is own
        assert blind_test.state(self.params)["pending"]["value"] is bool(pick)

  def test_power_loss_and_a_change_by_hand(self):
    self.params.put("WhiskersBlindTest", "stops", block=True)
    blind_test.start_drive(self.params, lambda n: 1)
    blind_test.start_drive(self.params, lambda n: 1)  # the drive never ended: the driver's own setting isn't lost
    blind_test.restore(self.params)
    assert self.params.get("WhiskersSmoothStops") is None
    blind_test.start_drive(self.params, lambda n: 1)
    self.params.put_bool("WhiskersSmoothStops", False, block=True)
    blind_test.restore(self.params)
    assert self.params.get("WhiskersSmoothStops") is False and "pending" not in blind_test.state(self.params), "that drive doesn't count"

  def test_only_when_the_two_differ(self):
    self.params.put("WhiskersBlindTest", "gap", block=True)
    assert "Relaxed" in blind_test.why_not(self.params, "gap")
    blind_test.start_drive(self.params)
    assert blind_test.active(self.params) is None
    self.params.put("LongitudinalPersonality", blind_test.RELAXED, block=True)
    blind_test.start_drive(self.params)
    assert blind_test.active(self.params)["param"] == "WhiskersLongFollow"
    blind_test.restore(self.params)
    CP = sonata_cp()
    CP.openpilotLongitudinalControl = False
    self.params.put("CarParamsPersistent", CP.to_bytes(), block=True)
    blind_test.start_drive(self.params)
    assert blind_test.active(self.params) is None

  def test_distance_only_counts_drives_that_stay_relaxed(self):
    self.params.put("WhiskersBlindTest", "gap", block=True)
    self.params.put("LongitudinalPersonality", blind_test.RELAXED, block=True)
    for personality, counts in (("relaxed", True), ("standard", False)):
      blind_test.start_drive(self.params, lambda n: 1)
      Extras(self.params).messages([], [selfdrive(0.0, personality=personality)], lambda kind: None)
      blind_test.restore(self.params)
      assert ("pending" in blind_test.state(self.params)) is counts and self.params.get("WhiskersLongFollow") is None
    blind_test.start_drive(self.params, lambda n: 1)
    self.params.put("LongitudinalPersonality", 1, block=True)  # changed, and the drive ended
    blind_test.restore(self.params)
    assert "pending" not in blind_test.state(self.params)

  def test_nonsense_state(self):
    for value in ([], {"active": 3, "results": "x", "pending": []}, {"active": {"param": "OpenpilotEnabledToggle", "value": True}}):
      self.params.put("WhiskersBlindTestState", value, block=True)
      blind_test.restore(self.params)
      assert blind_test.active(self.params) is None and not blind_test.rate(self.params, True)
      assert blind_test.ratings(self.params, "stops") == []
    assert self.params.get("OpenpilotEnabledToggle") is None

  def test_result_only_after_ten_and_honest(self):
    self.params.put("WhiskersBlindTest", "stops", block=True)

    def drive(on: bool, good: bool) -> list[str]:
      blind_test.start_drive(self.params, lambda n: int(on))
      blind_test.restore(self.params)
      assert blind_test.rate(self.params, good)
      return blind_test.result(self.params, "stops")
    for i in range(9):
      said = drive(i % 2 == 0, i % 2 == 0)
      assert said == [f"{i + 1} of 10 rated drives before the result shows."]
    said = drive(False, False)
    assert said[0] == "Thumbs up after 10 drives: Standard 0 of 5, Smoother 5 of 5"
    assert said[1] == "That is more than luck usually gives (p = 0.01)."
    assert drive(True, False)[0] == said[0], "a changing count would give away the last drive"
    self.params.put("WhiskersBlindTestState", {"results": {"stops": [[i % 2 == 0, i % 4 < 2] for i in range(10)]}}, block=True)
    assert "can easily be chance" in blind_test.result(self.params, "stops")[1]

  def test_fisher(self):
    assert abs(blind_test.fisher(0, 5, 5, 5) - 2 / 252) < 1e-9
    assert blind_test.fisher(3, 5, 3, 5) == 1.0

  def test_the_summary_carries_the_question_and_not_the_answer(self):
    self.params.put("WhiskersBlindTest", "stops", block=True)
    self.params.put_bool("WhiskersDriveSummary", False, block=True)
    blind_test.start_drive(self.params, lambda n: 1)
    extras = Extras(self.params)
    for msg in drive_messages():
      extras.messages([msg] if msg.which() == "carState" else [], [msg] if msg.which() == "selfdriveState" else [], lambda kind: None)
    extras.save(A, None)
    last = drive_summary.read(self.params)
    assert last["blind"] == "stops" and last["blindId"] == blind_test.active(self.params)["id"]
    assert extras.record()["blindTest"] == "stops" and "value" not in json.dumps(extras.record())


class DesktopTest(OpenpilotTestCase):
  def setup_method(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.lab = Path(folder.name)
    self.drives, self.records = self.lab / "drives", self.lab / "drives_records"

  def make_drive(self, name: str = A, minutes: int = 2, video: bool = True) -> None:
    """Two minutes with a brake take-over at 1:30, a place, a mark in the record."""
    for minute in range(minutes):
      folder = self.drives / f"{name}--{minute}"
      folder.mkdir(parents=True)
      messages = drive_messages(seconds=60, brake_at=30.0 if minute == 1 else None)
      shifted = []
      for msg in messages:
        builder = msg.as_builder()
        builder.logMonoTime = msg.logMonoTime + minute * 60_000_000_000
        shifted.append(builder.as_reader())
      for i in range(1200):
        idx = messaging.new_message("qNarrowRoadEncodeIdx", valid=True)
        idx.logMonoTime = MONO + minute * 60_000_000_000 + i * 50_000_000
        idx.qNarrowRoadEncodeIdx.segmentNum, idx.qNarrowRoadEncodeIdx.segmentId = minute, i
        shifted.append(idx.as_reader())
      gps = messaging.new_message("gpsLocationExternal", valid=True)
      gps.logMonoTime = MONO + minute * 60_000_000_000
      gps.gpsLocationExternal.latitude, gps.gpsLocationExternal.longitude = 32.73141, -117.14657  # Balboa Park
      shifted = sorted([gps.as_reader(), *shifted], key=lambda m: m.logMonoTime)
      for log in ("rlog.zst", "qlog.zst"):
        save_log(str(folder / log), shifted)
      if video:
        write_video(folder / "qcamera.ts", 60)
    self.records.mkdir(parents=True, exist_ok=True)
    record = {"format": 1, "drive": name, "started": "2026-12-20T17:00:00+00:00", "blindTest": "stops",
              "mode": {"features": json.dumps({"WhiskersSmoothStops": True, "WhiskersStopAhead": True}), "openpilotLongitudinal": True},
              "state": {"commit": "abc1234", "forkVersion": "test"}, "marks": [{"kind": "bookmark", "seconds": 20.0, "segment": 0}]}
    (self.records / f"{name}.json").write_text(json.dumps(record))


class TestReport(DesktopTest):
  def page(self, *args: str) -> str:
    assert report.main(["--drives", str(self.drives), "--out", str(self.lab / "out"), *args]) == 0
    return (self.lab / "out" / f"{A}.html").read_text(encoding="utf-8")

  def test_a_page(self):
    self.make_drive()
    page = self.page()
    pictures = ("data:video/mp4;base64,",) if drive_files.ffmpeg() else ()
    for expected in ("You braked", "Bookmark", "WhiskersPilot drove", "abc1234", "WhiskersStopAhead", *pictures):
      assert expected in page, expected
    assert "hidden (blind comparison)" in page and "32.73141" not in page and "<svg" in page
    assert A in (self.lab / "out" / "index.html").read_text(encoding="utf-8")
    assert "32.73141" in self.page("--places") and "hidden (blind comparison)" not in self.page("--unblind")

  def test_what_the_lab_found(self):
    self.make_drive(minutes=1, video=False)
    assert "Stop signs" not in self.page("--new") and "bigger model" not in self.page()
    folder = self.drives / f"{A}--0"
    (folder / "signs.json").write_text(json.dumps({"version": 1, "approaches": [
      {"label": "stop sign", "first": 12.0, "first_distance": 61.4, "speed_mph": 31.0, "verdict": "ignored by the <model>"}]}))
    (folder / "big_model.json").write_text(json.dumps({"version": 1, "moments": [{"text": "At 0:40, 45 mph: the big model sees a stopped car ahead"}]}))
    page = self.page("--new")  # new findings are a reason to make the page again
    assert "Stop signs and red lights (1)" in page and "first seen at 61 m, 31 mph: ignored by the &lt;model&gt;" in page
    assert "saw it differently (1)" in page and "sees a stopped car ahead" in page
    (folder / "signs.json").write_text("{cut off")
    assert "Stop signs and red lights (0)" in self.page()

  def test_without_video_or_with_nonsense(self):
    self.make_drive(video=False)
    (self.drives / f"{A}--1" / "qlog.zst").write_bytes(b"not a log")
    (self.drives / "00000009--eeeeeeeeee--0").mkdir(parents=True)
    (self.drives / "notes.txt").write_text("hello")
    (self.records / f"{A}.json").write_text("{cut off")
    page = self.page()
    assert "WhiskersPilot drove" in page and "<video" not in page

  def test_nothing_there(self):
    assert report.main(["--drives", str(self.lab / "none"), "--out", str(self.lab / "out")]) == 0

  def test_dashcam_layout(self):
    folder = self.lab / "videos" / f"2026-12-20 17.00 ({A})"
    folder.mkdir(parents=True)
    save_log(str(folder / "000.qlog.zst"), drive_messages(seconds=30, brake_at=None))
    (folder / "000.ts").write_bytes(b"x")
    (folder / "record.json").write_text(json.dumps({"started": "then"}))
    drive = drive_files.find(self.lab / "videos")[A]
    assert drive.record == {"started": "then"} and drive.minutes[0].qlog and drive.minutes[0].videos["small"]

  def test_transcribing_without_a_model(self):
    with mock.patch.dict("sys.modules", {"faster_whisper": None}):
      assert report.transcribe([], "small.en", False) == {}


class TestTakeovers(DesktopTest):
  def test_classes(self):
    latest = {"carState": car(0).carState, "radarState": radar(0, 30, lead_speed=0.0).radarState}
    assert takeovers.classify(latest, "brake") == "stopped car"
    latest = {"carState": car(0, v=8.0, leftBlinker=True).carState}
    assert takeovers.classify(latest, "steering") == "turn"
    assert takeovers.classify({"carState": car(0).carState}, "steering") == "lane"
    model = messaging.new_message("modelV2")
    model.modelV2.action.shouldStop = True
    assert takeovers.classify({"carState": car(0).carState, "modelV2": model.modelV2}, "brake") == "light"
    assert takeovers.classify({}, "brake") == "unknown"

  @unittest.skipIf(drive_files.ffmpeg() is None, "no complete ffmpeg")
  def test_cases_and_table(self):
    self.make_drive()
    cases = self.lab / "cases"
    assert takeovers.main(["make", "--drives", str(self.drives), "--cases", str(cases)]) == 0
    found = takeovers.all_cases(cases)
    assert len(found) == 1
    name, case = next(iter(found.items()))
    assert case["driver"] == "brake" and abs(case["moment"] - 15.0) < 0.2 and (cases / name / "qcamera.ts").stat().st_size > 0
    messages = drive_files.messages(cases / name / "rlog.zst")
    assert (messages[-1].logMonoTime - messages[0].logMonoTime) / 1e9 <= 20.1
    assert takeovers.main(["make", "--drives", str(self.drives), "--cases", str(cases)]) == 0 and len(takeovers.all_cases(cases)) == 1
    assert "none run yet" in takeovers.table(cases)
    (cases / "results").mkdir()
    (cases / "results" / "abc.json").write_text(json.dumps({"results": [{"id": name, "in_time": False}]}))
    (cases / "results" / "def.json").write_text(json.dumps({"results": [{"id": name, "in_time": True}]}))
    table = takeovers.table(cases)
    assert "abc" in table and "NO" in table and "in time" in table and "1/1" in table

  def test_never_into_the_repository(self):
    with self.assertRaises(SystemExit):
      takeovers.main(["list", "--cases", str(takeovers.REPOSITORY / "cases")])


class TestClip(DesktopTest):
  @unittest.skipIf(drive_files.ffmpeg() is None, "no complete ffmpeg")
  def test_a_clip(self):
    self.make_drive(video=False)
    for minute in range(2):
      folder = self.drives / f"{A}--{minute}"
      write_video(folder / "qcamera.ts", 60)
    drive = drive_files.find(self.drives)[A]
    out = clip.make(drive, 50, 70, self.lab / "clips" / "x.mp4", drive_files.ffmpeg())
    note = out.with_suffix(".txt").read_text()
    assert out.stat().st_size > 1000 and clip.sha256(out) in note and "small recording" in note and "32.73" not in note
    assert "From 0:00:50.00 to 0:01:10.00" in note

  def test_ffmpeg_never_listens_for_keys(self):
    """Started by a script, it read the rest of that script as keys: a c hung the tests on 2026-12-28, a q makes a short clip and says it went well."""
    commands = [clip.command("ffmpeg", [("road", "a.ts")], 1.0, 2.0, Path("x.mp4"))]
    ended = mock.Mock(returncode=1, stderr=b"")
    with mock.patch("subprocess.run", return_value=ended) as run:
      takeovers.cut_video("ffmpeg", Path("a.ts"), 1, 2, None)
      report.media("ffmpeg", Path("a.ts"), 1.0, True)
      commands += [c.args[0] for c in run.call_args_list]
    assert len(commands) == 3 and all("-nostdin" in c for c in commands)

  def test_the_text_in_the_picture(self):
    data = clip.Telemetry(speed=[(10.0, 20.0)], places=[(10.0, 32.73141, -117.14657)], wall=None)
    text = clip.subtitles(data, 10.0, 12.0, False, False)
    assert "45 mph" in text and "clock not set, 0:10" in text and "32.73" not in text
    assert "72 km/h" in clip.subtitles(data, 10.0, 11.0, True, True) and "32.73141" in clip.subtitles(data, 10.0, 11.0, True, True)

  def test_bad_requests(self):
    self.make_drive(video=False)
    drive = drive_files.find(self.drives)[A]
    for start, end in ((500, 600), (10, 10)):
      with self.assertRaises(SystemExit):
        clip.make(drive, start, end, self.lab / "x.mp4", "ffmpeg")
    with self.assertRaises(SystemExit):
      clip.make(drive, 0, 30, self.lab / "x.mp4", "ffmpeg")  # no video
    assert clip.seconds("1:02:03") == 3723 and [m["kind"] for m in clip.marks(drive)] == ["bookmark"]
