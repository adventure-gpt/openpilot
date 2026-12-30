"""What the Improvements page finds out by itself: with a made-up repository, release log and hunt's list."""

import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from openpilot.tools.whiskers.pipeline.ops import improvements, progress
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
    self.enterContext(mock.patch.multiple(progress, FOLDER=self.list, RELEASE=self.release, BEGAN="2000-01-01", **places))
    self.enterContext(mock.patch.object(improvements, "FOLDER", self.list))
    progress.inside.cache_clear()

  def git(self, *words):
    with mock.patch.dict("os.environ", NAMES):
      return subprocess.run(["git", *words], cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

  def commit(self, text):
    self.git("commit", "-q", "--allow-empty", "-m", text)
    return self.git("rev-parse", "HEAD")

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
    self.assertEqual([c["text"] for c in got["next"]["changes"]], ["Radar is used"])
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
    self.log(f"- 23:55Z INSTALLED {self.car[:9]} (every file verified)", f"- 01:10Z: {self.next[:9]} is good",
             f"- 01:20Z: NEVER INSTALL {homes[0][:9]}, {homes[1][:9]} or older: it is too fast. {self.next[:9]} instead")  # fmt: skip
    self.assertEqual(self.look()["next"]["commit"], self.next[:9])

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
