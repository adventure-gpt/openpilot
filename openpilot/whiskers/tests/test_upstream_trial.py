"""The trial merge with upstream: real git on small stand-in repositories, a stand-in for the GitHub CLI."""
import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from openpilot.common.basedir import BASEDIR
from openpilot.tools.whiskers import upstream_trial as trial

GREEN = dict.fromkeys(trial.STEPS, "success")


class TestMerge(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.root = Path(folder.name)
    self.upstream, self.fork, self.out = self.root / "upstream", self.root / "fork", self.root / "out"
    self.upstream.mkdir()
    self.git(self.upstream, "init", "-q", "-b", "master")
    rules = (Path(BASEDIR) / "openpilot/whiskers/tests/test_comma_servers.py").read_text()
    rules = rules[rules.index("NETWORK = {"):rules.index("class TestNothingNew")]
    self.write(self.upstream, "openpilot/whiskers/tests/test_comma_servers.py", rules + "class TestNothingNew:\n  pass\n")
    self.write(self.upstream, "launch_env.sh", 'export AGNOS_VERSION="20.8"\n')
    self.write(self.upstream, "openpilot/whiskers/policy.py", 'TESTED_AGNOS = ("20.8",)\n')
    self.write(self.upstream, "a.py", "one\n")
    self.commit(self.upstream, "base")
    self.git(self.root, "clone", "-q", str(self.upstream), str(self.fork))
    self.git(self.fork, "config", "user.name", "t")
    self.git(self.fork, "config", "user.email", "t")

  def git(self, cwd, *command):
    who = ["-c", "user.name=t", "-c", "user.email=t", "-c", "commit.gpgsign=false"]
    return subprocess.check_output(["git", *who, *command], cwd=cwd, text=True)

  def write(self, repo, name, text):
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(text)

  def commit(self, repo, message):
    self.git(repo, "add", "-A")
    self.git(repo, "commit", "-q", "-m", message)

  def merge(self):
    return trial.merge(self.fork, "master", self.out, url=str(self.upstream))

  def test_nothing_new(self):
    self.assertEqual(self.merge()["commits"], [])
    text, ok = trial.page(self.out, {})
    self.assertTrue(ok and "Nothing new" in text)

  def test_clean(self):
    self.write(self.upstream, "b.py", "two\n")
    self.commit(self.upstream, "add b")
    before = self.git(self.upstream, "rev-parse", "HEAD")
    r = self.merge()
    self.assertTrue(r["merged"] and len(r["commits"]) == 1 and (self.fork / "b.py").exists())
    self.assertEqual(self.git(self.upstream, "rev-parse", "HEAD"), before, "nothing is pushed")
    text, ok = trial.page(self.out, GREEN)
    self.assertTrue(ok, text)
    self.assertIn("AGNOS stays 20.8", text)
    self.assertFalse(trial.page(self.out, {**GREEN, "tests": "failure"})[1])
    self.assertFalse(trial.page(self.out, {**GREEN, "replay": ""})[1], "a step that didn't run isn't a pass")

  def test_what_needs_a_look(self):
    self.write(self.upstream, "a.py", "theirs\n")
    self.write(self.upstream, "launch_env.sh", 'export AGNOS_VERSION="21"\n')
    self.write(self.upstream, "openpilot/system/new.py", "import requests\nrequests.get('https://api.commadotai.com/')\n")
    self.commit(self.upstream, "a lot")
    self.write(self.fork, "a.py", "ours\n")
    self.commit(self.fork, "ours")
    r = self.merge()
    self.assertEqual(r["conflicts"], ["a.py"])
    self.assertIn("openpilot/system/new.py", r["new_network"])
    text, ok = trial.page(self.out, {})
    self.assertFalse(ok)
    for words in ("1 conflicts", "a.py", "20.8 -> 21", "NOT tested on a 3X", "openpilot/system/new.py", "api.commadotai.com", "Build: skipped"):
      self.assertIn(words, text)

  def test_opendbc(self):
    """Our opendbc is a fork: upstream's new pointer is merged into ours, inside the submodule."""
    dbc = self.root / "dbc"
    dbc.mkdir()
    self.git(dbc, "init", "-q", "-b", "master")
    self.write(dbc, "car.py", "one\n")
    self.commit(dbc, "car")
    add = ("-c", "protocol.file.allow=always", "submodule")
    self.git(self.upstream, *add, "add", "-q", str(dbc), "opendbc_repo")
    self.commit(self.upstream, "opendbc")
    self.git(self.fork, "pull", "-q")
    self.git(self.fork, *add, "update", "-q", "--init")
    self.write(self.fork / "opendbc_repo", "ours.py", "ours\n")
    self.commit(self.fork / "opendbc_repo", "ours")
    self.commit(self.fork, "our opendbc")
    self.write(dbc, "new.py", "new\n")
    self.commit(dbc, "new")
    self.git(self.upstream / "opendbc_repo", "pull", "-q")
    self.commit(self.upstream, "bump opendbc")
    for name in ("user.name", "user.email"):
      self.git(self.fork / "opendbc_repo", "config", name, "t")
    with mock.patch.dict("os.environ", {"UPSTREAM_OPENDBC": str(dbc)}):
      r = self.merge()
    self.assertEqual(r["conflicts"], [])
    self.assertTrue((self.fork / "opendbc_repo/ours.py").exists() and (self.fork / "opendbc_repo/new.py").exists())


class TestPC(unittest.TestCase):
  def test_start_wait_and_print(self):
    calls, states = [], iter(["in_progress", "completed"])

    def gh(*args):
      calls.append(args)
      if args[:2] == ("workflow", "run"):
        return "https://github.com/adventure-gpt/openpilot/actions/runs/123\n"
      if args[:2] == ("run", "view"):
        return json.dumps({"status": next(states), "conclusion": "success", "url": "the run"})
      Path(args[args.index("-D") + 1], "page.md").write_text("# Upstream trial: all good\n")
      return ""

    with mock.patch.object(trial, "gh", gh):
      text, ok = trial.run("whiskerspilot", "master", sleep=lambda _: None)
    self.assertTrue(ok and "all good" in text and "the run" in text)
    self.assertIn("123", calls[-1])

  def test_the_workflow_never_pushes(self):
    text = (Path(BASEDIR) / ".github/workflows/upstream-trial.yml").read_text()
    self.assertIn("contents: read", text)
    self.assertIn("persist-credentials: false", text)
    self.assertIsNone(re.search(r"git .*\bpush\b|contents: write|secrets\.", text))


if __name__ == "__main__":
  unittest.main()
