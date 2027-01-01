"""What the Improvements page finds out by itself: with a made-up repository, release log and hunt's list."""

import datetime
import json
import re
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from openpilot.tools.whiskers.pipeline import hosts
from openpilot.tools.whiskers.pipeline.ops import improvements, progress, threex
from openpilot.tools.whiskers.pipeline.ops.redact import Redactor

NAMES = {"GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "a@example.com", "GIT_COMMITTER_NAME": "a", "GIT_COMMITTER_EMAIL": "a@example.com"}


class TestProgress(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    self.addCleanup(folder.cleanup)
    self.tmp = Path(folder.name)
    self.repo, self.list, self.release = self.tmp / "repo", self.tmp / "improvements", self.tmp / "release"
    for d in (self.repo, self.list, self.release / "handoff", self.release / "settings"):
      d.mkdir(parents=True)
    self.git("init", "-q", "-b", "whiskerspilot-release")
    self.old, self.car, self.next = (self.commit(t) for t in ("Base", "Stops at signs", "Radar is used"))
    self.git("checkout", "-q", "-b", "whiskerspilot-idea", self.car)
    self.idea = self.commit("An idea with my-secret-word")
    self.commit("docs: words")
    self.log(f"- 2026-12-29 13:28Z: INSTALLED on the 3X at Bryan's order (parked): whiskerspilot-release {self.old[:9]}, opendbc 5e330d123",
             f"- 23:55Z INSTALLED {self.car[:9]} (every file verified)", "- 00:36Z: NEXT INSTALL = 0123456ab",
             f"- 01:10Z: whiskerspilot-morning = {self.next[:9]}, CI 52668486629 running. To be INSTALLED after {self.car[:9]}")  # fmt: skip
    (self.release / "settings" / "apply.sh").write_text('TABLE = {"WhiskersTry": (True, False), "WhiskersGo": (1, 1)}\nBOTH = {"WhiskersVoice": False}')
    hunt = ["| # | What he would notice | State |", "|---|---|---|", f"| 1 | **It hits** the car | OPEN, seen with {self.car[:9]} |"]
    hunt += [f"| 2 | A chime | FIXED: `{self.next[:9]}` |", "| 3 | Nothing | all right |"]
    (self.release / "HUNT.md").write_text("\n".join(hunt))
    places = {"LOG": self.release / "MATRIX.md", "SETTINGS": self.release / "settings" / "apply.sh", "FOUND": {"driving": self.release / "HUNT.md"}}
    places["DRIVES"] = self.tmp / "drives.db"
    self.recorded()
    self.enterContext(mock.patch.multiple(progress, FOLDER=self.list, RELEASE=self.release, BEGAN="2000-01-01", **places))
    self.enterContext(mock.patch.object(improvements, "FOLDER", self.list))

  def git(self, *words):
    with mock.patch.dict("os.environ", NAMES):
      return subprocess.run(["git", *words], cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

  def commit(self, text):
    self.git("commit", "-q", "--allow-empty", "-m", text)
    return self.git("rev-parse", "HEAD")

  def recorded(self, *drives):
    """What the archive has: (version, km)."""
    with closing(sqlite3.connect(self.tmp / "drives.db")) as db, db:
      db.execute("create table if not exists drives(drive text primary key, minutes int, km real, version text)")
      db.execute("delete from drives")
      db.executemany("insert into drives values (?, 10, ?, ?)", [(f"{n:08x}--a", km, version[:9]) for n, (version, km) in enumerate(drives)])

  def log(self, *lines):
    (self.release / "MATRIX.md").write_text("\n".join(["# Release", *lines]), encoding="utf-8")

  def items(self, *items):
    (self.list / "improvements.json").write_text(json.dumps({"items": [{"groups": [], **i} for i in items]}), encoding="utf-8")

  def look(self):
    return progress.look({self.next: {"state": "running", "link": "x"}}, lambda t: t.replace("my-secret-word", "***"), self.repo)

  def test_an_installation_moves_the_improvements(self):
    clip = {"kind": "SIM", "role": "After", "caption": "", "when": "", "version": self.car[:9]}
    self.items({"id": "sign", "commits": [self.car[:9]], "groups": [{"title": "", "clips": [clip]}]},
               {"id": "radar", "commits": [self.car[:9], self.next[:9]], "switch": "WhiskersTry"},
               {"id": "idea", "commits": [self.idea[:9]]}, {"id": "creep", "commits": []}, {"id": "box", "commits": [], "where": "later"},
               {"id": "tool", "commits": [self.idea[:9]], "where": "pc"}, {"id": "gone", "commits": ["fedcba987"]})  # fmt: skip
    got = self.look()
    self.assertEqual((got["car"]["commit"], got["next"]["commit"], got["next"]["tests"]["state"]), (self.car[:9], self.next[:9], "running"))
    self.assertEqual([(b["commit"], b["changes"]) for b in got["builds"]], [(self.next[:9], 1)])
    self.assertEqual((got["mismatch"], got["undescribed"]), ([], []))
    self.assertEqual([(v["commit"], [c["text"] for c in v["changes"]]) for v in got["versions"]], [(self.car[:9], ["Stops at signs"])])
    self.assertEqual(got["status"], {"sign": "car", "radar": "next", "idea": "testing", "creep": "open", "box": "later", "tool": "live", "gone": "testing"})
    self.assertEqual(got["filmed"], {self.car[:9]: "car"})
    self.assertEqual([(b["name"], [c["text"] for c in b["changes"]]) for b in got["branches"]], [("whiskerspilot-idea", ["An idea with ***"])])
    listing = improvements.listing()
    self.assertEqual({i["id"]: i["status"] for i in listing["items"]}, got["status"])
    self.assertEqual([i["switched"] for i in listing["items"]][:2], ["", "on"])
    # nothing but the release's own line in its log
    with open(self.release / "MATRIX.md", "a", encoding="utf-8") as f:
      f.write(f"\n- 03:29Z INSTALLED {self.next[:9]} (all files verified)\n")
    got = self.look()
    self.assertEqual((got["car"]["commit"], got["next"], got["status"]["radar"], got["filmed"]), (self.next[:9], None, "car", {self.car[:9]: "older"}))

  def test_somebody_reads_the_old_state(self):
    replace, tries = progress.os.replace, []
    def busy(*names):
      tries.append(names)
      if len(tries) < 3:
        raise PermissionError
      replace(*names)

    with mock.patch.object(progress.os, "replace", busy):
      self.look()
    self.assertEqual(json.loads((self.list / improvements.STATE).read_text())["car"]["commit"], self.car[:9])

  def test_a_finished_run_counts_more_than_a_new_one(self):
    runs = [("running", ""), ("completed", "cancelled"), ("completed", "success"), ("completed", "failure")]  # codespell:ignore cancelled
    rows = [{"headSha": "a", "status": s, "conclusion": c, "workflowName": "whiskers-ci", "databaseId": n, "event": "push"} for n, (s, c) in enumerate(runs)]
    with mock.patch.object(progress.subprocess, "run", return_value=mock.Mock(stdout=json.dumps([*rows, rows[0] | {"headSha": "b"}]))):
      got = progress.tests()
    self.assertEqual([(k, v["state"], v["link"][-1]) for k, v in got.items()], [("a", "passed", "2"), ("b", "running", "0")])

  def test_simulations_are_not_the_tests(self):
    """On 2026-12-30 "Its tests passed" stood beside a commit of which only simulations had run."""
    jobs = {1: ["build", "tests 0", "worldsim 1"], 2: ["lint", "build", *(f"tests {n}" for n in range(4))], 3: ["build"], 4: None}
    row = {"status": "completed", "conclusion": "success", "workflowName": "whiskers-ci", "event": "workflow_dispatch"}
    runs = [row | {"headSha": "a", "databaseId": 1}, row | {"headSha": "a", "databaseId": 2, "conclusion": "failure"},
            row | {"headSha": "b", "databaseId": 3, "status": "in_progress", "conclusion": ""}, row | {"headSha": "c", "databaseId": 4}]  # fmt: skip
    asked = []

    def gh(*words):
      if words[0] == "run":
        return json.dumps(runs)
      asked.append(number := int(words[1].split("/")[-2]))
      if jobs[number] is None:
        raise progress.subprocess.TimeoutExpired("gh", 60)
      return "\n".join(jobs[number])

    with mock.patch.object(progress, "gh", gh), mock.patch.object(progress, "WHOLE", {}):
      self.assertEqual({k: (v["state"], v["link"][-1]) for k, v in progress.tests().items()}, {"a": ("failed", "2")})
      jobs[3] = jobs[2]  # by now it is built
      self.assertEqual({k: v["state"] for k, v in progress.tests().items()}, {"a": "failed", "b": "running"})
    self.assertEqual(sorted(asked), [1, 2, 3, 3, 4, 4])  # what is finished is asked for once

  def test_the_next_version_is_known_from_its_branch(self):
    self.log(f"- 23:55Z INSTALLED {self.car[:9]} (every file verified)")
    self.assertIsNone(self.look()["next"])
    homes = []
    for n in (9, 10):  # nine comes before ten
      self.git("checkout", "-q", "-B", f"whiskerspilot-home{n}", self.car)
      homes.append(self.commit(f"Version {n} stops softly"))
    self.git("branch", "whiskerspilot-home11", self.old)  # isn't built on what the car has
    self.assertEqual(self.look()["next"]["commit"], homes[0][:9])
    failed = progress.look({homes[0]: {"state": "failed", "link": "x"}}, str, self.repo)
    self.assertEqual(failed["next"]["commit"], homes[1][:9])
    self.items({"id": "soft", "commits": [homes[0][:9]]})
    both = progress.look({c: {"state": "failed", "link": "x"} for c in homes}, str, self.repo)  # never nothing while a version waits
    self.assertEqual((both["next"]["commit"], both["next"]["tests"]["state"], both["status"]["soft"]), (homes[0][:9], "failed", "next"))
    self.log(f"- 23:55Z INSTALLED {self.car[:9]} (every file verified)", f"- 01:10Z: {self.next[:9]} is good",
             f"- 01:20Z: NEVER INSTALL {homes[0][:9]}, {homes[1][:9]} or older: it is too fast. {self.next[:9]} instead")  # fmt: skip
    self.assertEqual(self.look()["next"]["commit"], self.next[:9])

  def on_it(self, commit, at, **more):
    """What the 3X answers, some seconds after a version came onto it."""
    before = [{"commit": self.car, "at": 1000.0}]
    return {"head": commit, "running": commit, "at": at + 60, "had": before if commit == self.car else [*before, {"commit": commit, "at": at}], **more}

  def seen(self, answer):
    return progress.look({}, str, self.repo, answer)

  def test_the_3x_knows_best_what_is_on_it(self):
    self.git("checkout", "-q", "-b", "whiskerspilot-lot-test", self.old)
    trial = self.commit("Steering force goes up in steps on an empty lot")
    self.git("checkout", "-q", "-b", "whiskerspilot-home7", self.car)
    home = self.commit("The car stops softly at the end")
    self.items({"id": "sign", "commits": [self.car[:9]], "proof": "Not driven yet."}, {"id": "lot", "commits": [trial[:9]]},
               {"id": "soft", "commits": [home[:9]]})  # fmt: skip
    self.log(f"- 2026-12-29 23:55Z INSTALLED {self.car[:9]} (every file verified)")
    was = progress.releases((self.release / "MATRIX.md").read_text(encoding="utf-8"), lambda s: self.car if self.car.startswith(s) else "")[0][0]["at"]
    self.recorded((self.car, 43.2))
    got = self.seen(self.on_it(self.car, was))
    self.assertEqual((got["car"]["trial"], got["mismatch"], got["overtaken"]), (False, [], ["sign"]))  # it was driven, the words say it wasn't
    # a test version without a line in the log: the 3X is believed, and the next ones still follow the last version for driving
    got = self.seen(self.on_it(trial, was + 7200))
    self.assertEqual((got["car"]["commit"], got["car"]["trial"], got["car"]["drove"], got["next"]["commit"]), (trial[:9], True, self.car[:9], home[:9]))
    self.assertEqual((got["status"], got["comes"]), ({"sign": "back", "lot": "car", "soft": "next"}, {"soft": "home7"}))
    self.assertIn(f"The 3X has {trial[:9]}, but the last installation in the release's log is {self.car[:9]}", got["mismatch"][0])
    self.assertEqual([v["commit"] for v in got["versions"]], [trial[:9]])
    # the log is newer than its last answer
    got = self.seen(self.on_it(self.old, was - 7200))
    self.assertEqual(got["car"]["commit"], self.car[:9])
    self.assertIn("hasn't confirmed it yet", got["mismatch"][0])
    self.assertIn("a version that isn't known here", self.seen(self.on_it("f" * 40, was + 7200))["mismatch"][0])
    self.assertIn("until it restarts", self.seen(self.on_it(self.car, was, running="e" * 40))["mismatch"][0])

  def test_off_for_good(self):
    """2026-12-31: the engine pushed against the driver's brake with it. A version without the switch has no value to read."""
    self.log(f"- 2026-12-29 21:55Z INSTALLED {self.car[:9]}")
    self.items({"id": "steer-after-brake", "title": "Steering after you brake", "commits": [self.car[:9]], "switch": "WhiskersSteer"})
    for is_set, off in (({}, ["steer-after-brake"]), ({"WhiskersSteer": "off"}, ["steer-after-brake"]), ({"WhiskersSteer": "on"}, [])):
      got = self.seen(self.on_it(self.car, 1798600000.0) | {"set": is_set})
      self.assertEqual((got["off"], any("off for good" in m for m in got["mismatch"])), (off, not off))

  def test_only_what_moved_was_a_drive(self):
    """2026-12-31: four recordings of ten minutes in the driveway made 28 improvements count as driven that never were on a road."""
    self.log(f"- 2026-12-29 21:55Z INSTALLED {self.car[:9]}", f"- 23:55Z INSTALLED {self.next[:9]}")
    self.items({"id": "sign", "commits": [self.car[:9]], "proof": "Not driven yet."}, {"id": "radar", "commits": [self.next[:9]], "proof": "Never driven."})
    look = lambda: self.seen(self.on_it(self.next, 1798600000.0))  # noqa: E731
    self.recorded((self.car, 43.2), (self.next, 0.0), (self.next, 0.4), (self.next, None), ("f" * 9, 80.0))
    got = look()
    self.assertEqual((got["driven"], got["overtaken"], got["status"]), (["sign"], ["sign"], {"sign": "car", "radar": "car"}))
    self.assertNotIn("drives.db", got["problems"])
    self.recorded((self.car, 43.2), (self.next, 1.0))
    self.assertEqual(look()["driven"], ["radar", "sign"])
    # what nobody can look up doesn't count, and the page says so. Looking makes no empty archive
    (self.tmp / "drives.db").unlink()
    got = look()
    self.assertEqual((got["driven"], got["overtaken"]), ([], []))
    self.assertIn("drives.db", got["problems"])
    self.assertFalse((self.tmp / "drives.db").exists())

  def test_work_that_the_log_names_is_no_next_version(self):
    """2026-12-31: right after home16 went in, a branch that was only offered for home17 stood there as the next version."""
    self.git("checkout", "-q", "-b", "whiskerspilot-longfix-signal-exit16", self.next)
    offered = self.commit("Slows down for the exit once the signal is on")
    self.items()
    self.log(f"- 23:55Z INSTALLED {self.next[:9]}", f"- 23:57Z longfix: signal-exit16 {offered[:9]} on home16, NOT READY")
    got = self.look()
    self.assertEqual((got["car"]["commit"], got["next"], got["builds"]), (self.next[:9], None, []))
    # once it is part of a version, that one is next
    self.git("checkout", "-q", "-b", "whiskerspilot-home17", self.next)
    self.git("merge", "-q", "--no-ff", "-m", "Merge signal-exit16", offered)
    home = self.git("rev-parse", "HEAD")
    self.git("update-ref", "refs/remotes/origin/whiskerspilot-home17", home)
    self.assertEqual([(b["name"], b["commit"]) for b in self.look()["builds"]], [("home17", home[:9])])

  def test_a_branch_tried_in_the_car_is_not_for_driving(self):
    """2026-12-30: the sign camera's branch was on the 3X for one start of the engine. Nothing in its name said so, and the next version went blank."""
    self.git("checkout", "-q", "-b", "whiskerspilot-signsroute", self.car)
    tried = self.commit("The sign camera works with a route")
    self.git("checkout", "-q", "-b", "whiskerspilot-home13", self.car)
    home = self.commit("Room for cars from a ramp")
    self.git("update-ref", "refs/remotes/origin/whiskerspilot-home13", home)
    self.log(f"- 2026-12-29 23:55Z INSTALLED {self.car[:9]} (every file verified)", f"- 23:57Z home13 {home[:9]} is NOT READY",
             f"- 23:58Z INSTALL ORDER, only when green: home13 {home[:9]}.")  # fmt: skip
    self.items()
    got = self.seen(self.on_it(tried, 1798600000.0))
    self.assertEqual((got["car"]["trial"], got["car"]["drove"], got["next"]["commit"]), (True, "", home[:9]))  # nothing says it was driven
    self.assertEqual([(b["name"], b["said"]) for b in got["builds"]], [("home13", "not ready")])
    # merged into the next version it is still only what was tried
    self.git("merge", "-q", "--no-ff", "-m", "Merge signsroute", tried)
    got = self.seen(self.on_it(tried, 1798600000.0))
    self.assertEqual((got["car"]["trial"], got["next"]["commit"]), (True, home[:9]))
    # back on the version from before
    got = self.seen(self.on_it(self.car, 1798600000.0))
    self.assertEqual((got["car"]["commit"], got["car"]["trial"], got["next"]["commit"]), (self.car[:9], False, home[:9]))

  def test_what_is_in_the_car_is_not_the_next_one(self):
    """2026-12-31: the order named a version, it was installed, and because it counted as a test it was still shown as the next one."""
    self.git("checkout", "-q", "-b", "whiskerspilot-some-build", self.car)
    put_on = self.commit("Build after a drive")
    self.log(f"- 2026-12-29 20:00Z INSTALLED {self.car[:9]}", f"- 21:00Z INSTALL ORDER: 1. {put_on[:9]}", f"- 22:00Z INSTALLED {put_on[:9]}")
    self.items()
    self.recorded((self.car, 43.2))
    got = self.look()
    self.assertEqual((got["car"]["commit"], got["car"]["driven"]), (put_on[:9], False))
    self.assertNotIn(put_on[:9], [b["commit"] for b in got["builds"]])
    self.assertNotEqual((got["next"] or {}).get("commit"), put_on[:9])
    self.recorded((put_on, 2.0))
    self.assertTrue(self.look()["car"]["driven"])

  def test_the_builds_of_2026_12_31_are_for_driving(self):
    """home17 with angle steering, and the build after drive 0x3a: Bryan's usual versions, without a home of their own."""
    for branch, trial in (("home17-spas", False), ("longfix-0x3a-build", False), ("longfix-0x3a-fixes", True), ("spas-speed-test", True)):
      with self.subTest(branch):
        self.git("checkout", "-q", "-b", f"whiskerspilot-{branch}", self.car)
        put_on = self.commit(f"Build {branch}")
        self.log(f"- 2026-12-29 20:00Z INSTALLED {self.car[:9]}", f"- 21:00Z INSTALLED {put_on[:9]}")
        self.items()
        self.recorded((self.car, 43.2))
        got = self.look()["car"]
        self.assertEqual((got["commit"], got["trial"], got["drove"]), (put_on[:9], trial, self.car[:9] if trial else ""))

  def test_many_tests_in_a_row(self):
    """2026-12-31: five test versions after home17, and the first of them was shown as the one for driving."""
    self.git("checkout", "-q", "-b", "whiskerspilot-spas", self.car)
    tried = [self.commit(f"Test {n}") for n in range(6)]
    self.log(f"- 2026-12-29 20:00Z INSTALLED {self.car[:9]}", *(f"- 21:{n}0Z INSTALLED {c[:9]}" for n, c in enumerate(tried)))
    self.items()
    got = self.look()
    self.assertEqual((got["car"]["commit"], got["car"]["trial"], got["car"]["drove"]), (tried[-1][:9], True, ""))
    self.recorded((self.car, 43.2))
    self.assertEqual(self.look()["car"]["drove"], self.car[:9])
    self.assertTrue(all(v["trial"] for v in got["versions"]), got["versions"])

  def test_the_next_ones_in_the_order_of_the_release(self):
    self.log(f"- 23:55Z INSTALLED {self.car[:9]} (every file verified)")
    self.items({"id": "soft", "commits": []})
    self.git("checkout", "-q", self.car)
    made = {}
    for name in ("home7", "home9", "home9b", "defaults10"):
      self.git("checkout", "-q", "-b", f"whiskerspilot-{name}")
      made[name] = self.commit(f"The work that came with {name}")
      self.git("update-ref", f"refs/remotes/origin/whiskerspilot-{name}", made[name])
    self.assertEqual([b["name"] for b in self.look()["builds"]], ["home7", "home9b"])
    order = f"- 23:59Z INSTALL ORDER: 1. home7 {made['home7'][:9]}, 2. home9b {made['home9b'][:9]}, 3. defaults10 {made['defaults10'][:9]}."
    ready = f"- 23:59Z **home7 {made['home7'][:9]} READY**, home9b {made['home9b'][:9]}, NOT READY"
    self.log(f"- 23:55Z INSTALLED {self.car[:9]} (every file verified)", order, ready)
    got = self.look()["builds"]
    self.assertEqual([(b["name"], b["said"]) for b in got], [("home7", "ready"), ("home9b", "not ready"), ("defaults10", "")])
    self.assertEqual([u["text"] for u in got[0]["undescribed"]], ["The work that came with home7"])  # nobody has written about it yet

  def test_a_merged_branch_is_one_piece_of_work(self):
    self.git("checkout", "-q", "-b", "whiskerspilot-part", self.car)
    part = [self.commit(f"The car waits for the light, part {n}") for n in (1, 2)]
    self.git("checkout", "-q", "-b", "whiskerspilot-home7", self.car)
    self.git("merge", "-q", "--no-ff", "-m", f"Merge part {part[1][:9]}: it waits for the light", "whiskerspilot-part")
    self.log(f"- 23:55Z INSTALLED {self.car[:9]} (every file verified)")
    self.items({"id": "x", "commits": []})
    self.assertEqual([u["text"] for u in self.look()["builds"][0]["undescribed"]], ["it waits for the light"])
    self.items({"id": "x", "commits": [part[0][:9]]})
    self.assertEqual(self.look()["builds"][0]["undescribed"], [])

  def test_what_the_3x_answers(self):
    said = "\n".join(["head " + "a" * 40, "moved 5000", "running " + "a" * 40, "parked 1", "set WhiskersGo 1", "set WhiskersNew "])
    got = threex.understood(said)
    self.assertEqual((got["head"], got["parked"], got["set"]), ("a" * 40, True, {"WhiskersGo": "on"}))
    host = mock.Mock()
    with mock.patch.multiple(threex, FOLDER=self.list, ANSWER=self.list / "threex.json"), mock.patch.object(hosts, "threex", return_value=host):
      host.run.return_value = said
      self.assertEqual([h["commit"] for h in threex.look(["WhiskersGo", "no; reboot"])["had"]], ["a" * 40])
      self.assertNotIn("reboot", host.run.call_args[0][0])
      host.run.return_value = said.replace("a" * 40, "b" * 40)
      self.assertEqual([h["commit"][0] for h in threex.look([])["had"]], ["a", "b"])
      host.run.side_effect = hosts.Unreachable("off")
      self.assertEqual((threex.look([])["head"][0], threex.look([])["silent"] > 0), ("b", True))  # what it said last

  def test_our_commits_can_be_read(self):
    redact = Redactor()
    redact.learn(f"password hunter-77x {self.car[:9]}")
    redact.remember(self.car[:9])
    text = f"MENDED in {self.car[:9]} for the 2-hour drive, not in 123456abc, password: hunter-77x"
    self.assertNotIn(self.car[:9], redact(text))
    known = lambda s: s if s == self.car[:9] else ""  # noqa: E731
    clean = progress.readable(redact, known)(text)
    self.assertIn(f"MENDED in {self.car[:9]} for the 2-hour drive", clean)
    self.assertNotIn("hunter", clean)

  def test_a_late_line_around_new_year(self):
    text = "- 2026-12-31 22:00Z a\n- 23:58Z b\n- 00:01Z c\n- 23:59Z late\n- 00:02Z d\n- 12:30Z e\n- 23:50Z f\n- 00:03Z g"
    days = [f"{datetime.datetime.fromtimestamp(at, datetime.UTC):%m-%d %H:%M}" for at, _ in progress.dated(text, datetime.date(2026, 12, 31))]
    self.assertEqual(days, ["12-31 22:00", "12-31 23:58", "01-01 00:01", "12-31 23:59", "01-01 00:02", "01-01 12:30", "01-01 23:50", "01-02 00:03"])

  def test_the_day_goes_on_after_midnight(self):
    known = lambda s: s if s in (self.old[:9], self.car[:9]) else ""  # noqa: E731
    installed, _ = progress.releases((self.release / "MATRIX.md").read_text(encoding="utf-8"), known)
    self.assertEqual(installed[1]["at"] - installed[0]["at"], (10 * 60 + 27) * 60)
    late, _ = progress.releases(f"- 2026-12-29 23:00Z x\n- 00:10Z INSTALLED {self.car[:9]} ok", known)
    self.assertEqual(progress.datetime.datetime.fromtimestamp(late[0]["at"], progress.datetime.UTC).isoformat(), "2026-12-30T00:10:00+00:00")

  def test_a_commit_in_an_open_fault_doesnt_mend_it(self):
    found = {f["what"]: f["status"] for f in self.look()["found"]}
    self.assertEqual(found, {"It hits the car": "open", "A chime": "next", "Nothing": ""})

  def test_a_copy_of_a_commit_counts(self):
    words = "The camera pauses instead of giving up"
    self.git("checkout", "-q", "whiskerspilot-idea")
    first = self.commit(words)
    self.items({"id": "camera", "commits": [first[:9]]})
    self.assertEqual(self.look()["status"], {"camera": "testing"})
    self.git("checkout", "-q", self.next)
    copied = self.commit(words)
    self.log(f"- 2026-12-30 00:55Z INSTALLED {copied[:9]} (every file verified)")
    self.assertEqual(self.look()["status"], {"camera": "car"})

  def test_faults_as_they_are_written_in_a_hurry(self):
    car, later = self.car[:9], self.next[:9]
    (self.release / "HUNT.md").write_text("\n".join([
      "| # | What he would notice | Evidence | Owner | State |", "|---|---|---|---|---|",
      f"| 1 | It lags | seen in {car}, **MENDED** in {later} (= {car} and more) |",
      "| 2 | Another | a log | me | MENDED in the same commit |",
      f"| 3 | A chime | a log | me | MENDED, not in the car: {car}, tests green at 12:44Z after the 2-hour drive |",
      "| 4 | It hits | a run. **OPEN** |",
      "| 5 | Checked, good: heat | logs | me | small |", "| 6 | No new drives, newest 17 | | | |"]), encoding="utf-8")  # fmt: skip
    odd = lambda t: re.sub(r"\S*(?:\d\S*[a-z]|[a-z]\S*\d)\S*", "***", t, flags=re.IGNORECASE)  # noqa: E731
    found = progress.look({}, odd, self.repo)["found"]
    status = {"It lags": "next", "Another": "next", "A chime": "car", "It hits": "open", "Checked, good: heat": ""}
    self.assertEqual({f["what"]: f["status"] for f in found}, status)
    self.assertEqual(found[2]["state"], f"MENDED: {car}, tests green at 12:44Z after the 2-hour drive")

  def test_without_the_log_it_says_so_and_claims_nothing(self):
    (self.release / "MATRIX.md").unlink()
    self.items({"id": "sign", "commits": [self.car[:9]]})
    got = self.look()
    self.assertEqual((got["car"], got["next"], got["status"], got["branches"]), (None, None, {"sign": "testing"}, []))
    self.assertIn("MATRIX.md", got["problems"])


if __name__ == "__main__":
  unittest.main()
