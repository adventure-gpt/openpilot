"""What is in the car, what comes next and what is being worked on, for the Improvements page. Read from the release's own log, git, GitHub and the hunt's
lists, over and over by itself. Until 2026-12-29 somebody typed it in, and after each installation it was wrong until somebody did it again.

An improvement only says which commit it came with. Where that commit is says the rest: in the car's version, in one of the next ones, or in none yet.
What is in the car the 3X says itself (threex.py). Whatever doesn't fit together is written on the page: another version than the log says, work that has no
entry yet, and words that a drive has overtaken.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import sqlite3
import subprocess
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from functools import cache
from pathlib import Path

from openpilot.tools.whiskers.pipeline import gate, hosts
from openpilot.tools.whiskers.pipeline.ops import goals, hardware, threex
from openpilot.tools.whiskers.pipeline.ops.improvements import FOLDER, STATE
from openpilot.tools.whiskers.pipeline.ops.sources import REPO, read_json

RELEASE = hosts.LAB / "release"
LOG = RELEASE / "MATRIX.md"
FOUND = {"driving": RELEASE / "HUNT.md", "pipeline": hosts.LAB / "pipeline" / "hunt" / "FINDINGS.md"}
DRIVES = hosts.HOME / "drives.db"  # the archive's, with the distance of every recording
DRIVE = 1  # km
OWNER = "adventure-gpt/openpilot"
BEGAN = "2026-12-20"  # nothing of ours is older
SETTINGS = RELEASE / "settings" / "apply.sh"  # what is switched on for a drive
MEANT_OFF = {"quiet-directions"}  # what got better there is that it is off
OFF_FOR_GOOD = {"steer-after-brake"}  # the driver never wants it again: a version without its switch must not show it as there
DAYS = 4  # a branch that nobody touched for longer isn't being worked on
SHA = re.compile(r"(?<![0-9A-Za-z-])(?:\d{9}|(?=[0-9a-f]*[a-f])(?=[0-9a-f]*\d)[0-9a-f]{9,40})(?![0-9A-Za-z-])")  # GitHub's runs have eleven digits
STAMP = re.compile(r"^(?:- |## )(?:(\d{4}-\d\d-\d\d)[ T])?(\d\d):(\d\d)(?::\d\d)?Z")
INSTALLED = re.compile(r"^(?:- |## ).{0,40}Z:? INSTALLED(?: on the 3X[^:]{0,60}:)?(?: whiskerspilot-[\w-]+)? ([0-9a-f]{9,40})\b")  # as the release writes it
# nothing one would notice
DULL = re.compile(r"(docs?|tests?|lint|status|[A-Z-]+\.md:.*|sim_drive:.*|release manifest|merge|revert \"|.{0,30}: (spelling|lint)|spelling)\b", re.I)
ROAD = re.compile(r"^(?:origin/)?whiskerspilot(?:-home\d*[a-z]?(?:-spas)?|-release|-morning|-longfix-0x[0-9a-f]+-build)?$")  # branches of versions for driving
HOME = re.compile(r"whiskerspilot-(home(\d+)([a-z]?))$")
READY = re.compile(r"[^.;]{0,60}?\b(NOT READY|NOT FOR A BUILD|READY)\b")
UNDRIVEN = re.compile(r"\b(?:not|never)(?: been)? driven\b", re.IGNORECASE)
ORDINARY = re.compile(rf"{SHA.pattern}|(?P<time>\b\d\d?:\d\dZ|\b\d\d?-hour)\b")
SAID = re.compile(r"MENDED|FIXED|OPEN|Mended in")  # where a row without a cell for it says its state
FINE = re.compile(r"\W*(done|good|enough|all right|no change|nothing to do|tell the operator)\b", re.IGNORECASE)
MENDED = re.compile(r"^\W*(?:fixed|mended)|\bMend(?=:? [0-9a-f]{9})", re.IGNORECASE)
OPEN = re.compile(r"\W*(open|better|not solved|small|wish)\b|.*\b(is|not) (open|solved)\b", re.IGNORECASE)
NOT_YET = re.compile(r",? (?:but )?not (?:ready )?(?:in|for) the car(?: yet)?\b(?=[:.,;]|$)", re.IGNORECASE)  # it was so when it was written
CLOUD = re.compile(r"\blive\b[^.|]*?\bas\b\W+([0-9a-f]{9,40})")


def git(*words: str, cwd: Path = REPO) -> str:
  return gate.git(*words, cwd=cwd)


class History:
  """All of our commits and branches, read with two commands. Asked one by one, 79 times, git took more than a minute while the PC was busy."""

  def __init__(self, cwd: Path = REPO):
    self.parents: dict[str, list[str]] = {}
    self.at: dict[str, int] = {}
    self.words: dict[str, str] = {}
    for line in git("log", "--all", f"--since={BEGAN}", "--format=%H%x09%P%x09%ct%x09%s", cwd=cwd).splitlines():  # the newest first
      commit, parents, at, words = line.split("\t", 3)
      self.parents[commit], self.at[commit], self.words[commit] = parents.split(), int(at), words
    self.short = {c[:9]: c for c in self.parents}
    self.place = {c: n for n, c in enumerate(self.parents)}
    self.heads: list[tuple[str, str, int]] = []  # (name, commit, time), the newest first
    for line in git("for-each-ref", "--sort=-committerdate", "--format=%(refname:short)%09%(objectname)%09%(committerdate:unix)", "refs/heads",
                    "refs/remotes/origin", cwd=cwd).splitlines():  # fmt: skip
      name, commit, at = line.split("\t")
      self.heads.append((name, commit, int(at or 0)))
    # what each one is called, if that says something. A merge has the words of its branch
    self.called = {c: w for c, w in self.words.items() if len(self.parents[c]) < 2 and len(w) > 20 and not DULL.match(w)}
    self.kept: dict[str, frozenset[str]] = {}

  def known(self, s: str) -> str:
    return c if (c := self.short.get(s[:9], "")).startswith(s) else ""  # a number of another kind can look like one

  def inside(self, version: str) -> frozenset[str]:
    """All of our commits that a version has."""
    if version not in self.kept:
      seen, todo = set(), [version]
      while todo:
        if (c := todo.pop()) not in seen and c in self.parents:
          seen.add(c)
          todo += self.parents[c]
      self.kept[version] = frozenset(seen)
    return self.kept[version]

  def steps(self, version: str) -> set[str]:
    """What the branch itself was, one after the other, without what was merged into it."""
    seen: set[str] = set()
    while version in self.parents and version not in seen:
      seen.add(version)
      version = next(iter(self.parents[version]), "")
    return seen

  def between(self, version: str, *without: str) -> list[str]:
    """What it has and the others don't, the newest first."""
    return sorted(self.inside(version).difference(*map(self.inside, without)), key=self.place.__getitem__)


def dated(text: str, day: datetime.date) -> list[tuple[float, str]]:
  """The log's lines with their time. Most only say the hour: past midnight that is smaller than before.
  Many write at once, so shortly after midnight there may still be a line from before it."""
  out, last, now = [], 0, 0.0
  for line in text.splitlines():
    if m := STAMP.match(line):
      minutes = int(m[2]) * 60 + int(m[3])
      if not m[1] and out and last < 2 * 60 and minutes >= 22 * 60:  # a late one from yesterday
        late = datetime.datetime.combine(day, datetime.time(int(m[2]), int(m[3])), datetime.UTC) - datetime.timedelta(days=1)
        out.append((late.timestamp(), line))
        continue
      if m[1]:
        day = datetime.date.fromisoformat(m[1])
      elif minutes < last - 12 * 60:
        day += datetime.timedelta(days=1)
      last = minutes
      now = datetime.datetime.combine(day, datetime.time(int(m[2]), int(m[3])), datetime.UTC).timestamp()
    out.append((now, line))
  return out


def releases(text: str, known: Callable[[str], str]) -> tuple[list[dict], list[str]]:
  """What was installed when, the oldest first, and which commits the log names since then."""
  first = re.search(r"\d{4}-\d\d-\d\d", text)
  installed: list[dict] = []
  named: list[str] = []
  for at, line in dated(text, datetime.date.fromisoformat(first[0]) if first else datetime.date(2026, 12, 29)):
    commits = [c for s in SHA.findall(line) if (c := known(s))]
    if (m := INSTALLED.search(line)) and (c := known(m[1])):
      installed.append({"commit": c, "at": at})
      named = []
    named += commits
  return installed, named


def refused(text: str, known: Callable[[str], str]) -> set[str]:
  """What the log says never to install: the commits right after those words, not the good one that the line may go on to name."""
  said = re.findall(r"NEVER INSTALL\b([^.:;(]*)", text) + re.findall(r"(\S+) is NEVER\b", text)
  return {c for some in said for s in SHA.findall(some) if (c := known(s))}


def said_of(commit: str, text: str) -> str:
  """What the log says last about whether a version is ready. Nothing, if it doesn't."""
  said = ""
  for line in text.splitlines():
    for m in re.finditer(rf"\b{commit[:9]}[0-9a-f]*", line):
      if after := READY.match(line, m.end()):
        said = "ready" if after[1] == "READY" else "not ready"
  return said


def homes(road: str, bad: set[str], git_: History) -> list[tuple[str, str]]:
  """The versions that wait, in the order in which they go in: after home6 comes 7, then 9b, then 10. They are known from their branches, before the log
  names them. Of 9 and 9b the second takes the place of the first."""
  found_: dict[int, tuple[str, int, str, str]] = {}
  for name, commit, at in git_.heads:
    if (m := HOME.search(name)) and commit != road and commit not in bad and road in git_.inside(commit):
      found_[int(m[2])] = max(found_.get(int(m[2]), ("", 0, "", "")), (m[3], at, m[1], commit))
  return [(name, commit) for _, (_, _, name, commit) in sorted(found_.items())]


def in_order(log: str, road: str, bad: set[str], git_: History) -> list[tuple[str, str]]:
  """The release writes "INSTALL ORDER ... 1. home7 528deb1e0, 2. ...". That counts, and what was built after it comes behind."""
  waiting = homes(road, bad, git_)
  if not (lines := re.findall(r"INSTALL ORDER\b(.*)", log)):
    return waiting
  named = dict.fromkeys(c for s in SHA.findall(lines[-1]) if (c := git_.known(s)) and c != road and c not in bad and road in git_.inside(c))
  if not named:  # all of them are in the car
    return waiting
  heads = {commit: name for name, commit, _ in git_.heads if name.startswith("origin/whiskerspilot-")}
  out = [(heads.get(c, "").removeprefix("origin/").removeprefix("whiskerspilot-"), c) for c in named]
  return out + [w for w in waiting if not any(w[1] in git_.inside(c) for c in named)]


def only_for_a_test(commit: str, git_: History) -> bool:
  """A version that isn't one for driving: no branch of those has it as a step of its own. That its work was merged into one doesn't make it one."""
  return not any(ROAD.match(name) and commit in git_.steps(head) for name, head, _ in git_.heads)


def undescribed(version: str, before: str, told: set[str], text: Callable[[str], str], git_: History) -> list[dict]:
  """The work in a version that no entry speaks of. A branch that was merged is one piece of work, whatever is in it."""
  out, commit, old = [], version, git_.inside(before)
  while commit in git_.parents and commit not in old:
    parents, subject, own = git_.parents[commit], git_.words[commit], {commit}
    if len(parents) > 1:
      own = set(git_.between(commit, parents[0]))
      subject = re.sub(r"^Merge (?:[\w-]+ )?(?:[0-9a-f]{9,40})?:?\s*", "", subject)
    if not own & told and (says := [c for c in own if c in git_.called]):
      out.append({"commit": commit[:9], "text": text(subject or git_.called[says[0]])})
    commit = parents[0] if parents else ""
  return out


def fetch(cwd: Path = REPO) -> None:
  """Some sessions build in a folder of their own, so their branches are only on GitHub."""
  what = "+refs/heads/whiskerspilot*:refs/remotes/origin/whiskerspilot*"
  subprocess.run(["git", "fetch", "-q", "--no-tags", "--no-write-fetch-head", "--recurse-submodules=no", "origin", what], cwd=cwd, capture_output=True,
                 timeout=60, check=False, stdin=subprocess.DEVNULL, creationflags=hosts.NO_WINDOW)  # fmt: skip


def following(car: str, named: list[str], has: Callable[[str], frozenset[str]]) -> str:
  """The version that is meant to be next: of those the log names, the one that is built on the car's and has most of the others in it."""
  later = [c for c in dict.fromkeys(named) if c != car and car in has(c)]
  return max(later, key=lambda c: (sum(o in has(c) for o in later), named[::-1].index(c) * -1), default="")


def changes(version: str, without: list[str], text: Callable[[str], str], git_: History) -> list[dict]:
  return [{"commit": c[:9], "at": git_.at[c], "text": text(git_.words[c])} for c in git_.between(version, *without)
          if len(git_.parents[c]) < 2 and not DULL.match(git_.words[c])]  # fmt: skip


def gh(*words: str) -> str:
  return subprocess.run(["gh", *words], capture_output=True, text=True, encoding="utf-8", timeout=60, check=True, stdin=subprocess.DEVNULL,
                        creationflags=hosts.NO_WINDOW).stdout  # fmt: skip


WHOLE: dict[int, bool] = {}  # of the runs that are finished: whether all tests were in it


def whole(run: dict) -> bool:
  """Whether a run has all of our tests. One that somebody started for simulations or for a single test says nothing about the rest, passed or failed."""
  number = run["databaseId"]
  if run["event"] != "workflow_dispatch":
    return True
  if number not in WHOLE:
    try:
      jobs = gh("api", f"repos/{OWNER}/actions/runs/{number}/jobs?per_page=100", "--jq", ".jobs[].name").splitlines()
    except (subprocess.SubprocessError, OSError):
      return False  # nothing is claimed, and it is asked again
    every = {f"tests {n}" for n in range(4)} <= set(jobs)
    if run["status"] != "completed":  # they are only listed once it is built
      return every
    WHOLE[number] = every
  return WHOLE[number]


def tests() -> dict[str, dict]:
  """How each commit's tests on GitHub went: the newest run that is finished, or else the one that runs."""
  asked = json.loads(gh("run", "list", "-R", OWNER, "-L", "100", "--json", "headSha,status,conclusion,workflowName,databaseId,event"))
  runs = [r for r in asked if r["workflowName"] == "whiskers-ci" and r["conclusion"] != "cancelled"]  # codespell:ignore cancelled
  with ThreadPoolExecutor(8) as several:
    counts = list(several.map(whole, runs))
  out: dict[str, dict] = {}
  for r, all_of_them in zip(runs, counts, strict=True):
    if all_of_them:
      state = "running" if r["status"] != "completed" else "passed" if r["conclusion"] == "success" else "failed"
      new = {"state": state, "link": f"https://github.com/{OWNER}/actions/runs/{r['databaseId']}"}
      if out.get(r["headSha"], {"state": "running"})["state"] == "running" and (state != "running" or r["headSha"] not in out):
        out[r["headSha"]] = new
  return out


def rows(text: str) -> list[dict]:
  """Of every table that has a state for each thing."""
  out, head = [], []
  for line in text.splitlines():
    cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.startswith("|") else []
    if not cells:
      head = []
    elif not head:
      head = [c.lower() for c in cells]
    elif "state" in head and not set(cells[0]) <= set("-: "):
      row = dict(zip(head, cells, strict=False))
      if len(cells) < len(head):  # in a hurry the state is written into another cell
        said = " ".join(cells[1:])
        row["state"] = said[m.start() :] if (m := SAID.search(said)) else cells[-1]
      out.append(row)
  return out


def place(commits: list[str], steps: list[tuple[str, str]], has: Callable[[str], frozenset[str]]) -> tuple[str, str]:
  """The first version that has all of them, as (status, its name). steps are the versions in the order in which they are in the car."""
  if not commits:
    return "open", ""
  return next(((status, version) for status, version in steps if version and all(c in has(version) for c in commits)), ("testing", ""))


def found(text: str, known: Callable[[str], str], where: Callable[[list[str]], str]) -> list[dict]:
  """Without a status: a check that found nothing, or a row that doesn't say."""
  out: list[dict] = []
  last = ""
  for r in rows(text):
    what, state = (re.sub(r"[*`]", "", t) for t in (r.get("what he would notice") or r.get("finding") or "", r["state"]))
    if not what or what.startswith("No new drives"):
      continue
    commits = [c for s in SHA.findall(state) if (c := known(s))]
    if what.startswith("Checked") or "nothing to mend" in what or FINE.match(state):
      status = ""
    elif MENDED.search(state):  # else a commit there is only where it was looked for. The first is the mend, others are what it was built on or what has it
      status = where(commits[:1]) if commits else last if "same commit" in state else ""
      last = status
    else:
      status = "open" if OPEN.match(state) else ""
    out.append({"what": what, "state": NOT_YET.sub("", state) if status == "car" else state, "status": status})
  return out


def branches(have: list[str], runs: dict[str, dict], text: Callable[[str], str], git_: History) -> list[dict]:
  """What is built, or half built, and in none of the versions."""
  out = []
  since = time.time() - DAYS * 86400  # noqa: TID251 - the calendar's time, as git has it
  for name, head, at in git_.heads:
    if at >= since and name.startswith("whiskerspilot-") and (mine := changes(head, have, text, git_)):
      out.append({"name": name, "commit": head[:9], "at": at, "tests": runs.get(head), "changes": mine})
  return out


def switched(text: str) -> dict[str, str]:
  """Of apply.sh: which switches a drive is made with. Only on and off, a number says nothing to a reader."""
  return {n: "on" if v == "True" else "off" for n, v in re.findall(r'"(\w+)":\s*\(?(True|False)\b', text)}


def beside(version: str, car: str, has: Callable[[str], frozenset[str]]) -> str:
  """Of what a clip was filmed with: whether it is what drives now."""
  return "car" if version == car else "older" if version in has(car) else "newer" if car in has(version) else "other"


def readable(text: Callable[[str], str], known: Callable[[str], str]) -> Callable[[str], str]:
  """Hides what may be a secret, but no commit of ours and no time: to that rule they look like passwords."""

  def hidden(whole: str) -> str:
    out, end = "", 0
    for m in ORDINARY.finditer(whole):
      if m["time"] or known(m[0]):
        out += text(whole[end : m.start()]) + m[0]
        end = m.end()
    return out + text(whole[end:])

  return hidden


def settings() -> list[str]:
  return sorted({i["switch"] for i in read_json(FOLDER / "improvements.json").get("items", []) if isinstance(i, dict) and i.get("switch")})


def device() -> dict:
  return threex.look(settings())


def timeline(installed: list[dict], had: list[dict], known: Callable[[str], str]) -> list[dict]:
  """What was in the car when. The 3X knows its own times: somebody writes the log's line afterwards, once 45 minutes later."""
  own = [h | {"commit": c} for h in had if (c := known(h["commit"]))]
  same = lambda a, b: a["commit"] == b["commit"] and abs(a["at"] - b["at"]) < 6 * 3600  # noqa: E731
  return sorted([*own, *(v for v in installed if not any(same(v, h) for h in own))], key=lambda v: v["at"])


def on_the_road(file: Path) -> set[str]:
  """The versions that somebody drove with, as each recording names its own. Ten minutes in the driveway are no drive, so the distance counts."""
  with closing(sqlite3.connect(f"{file.resolve().as_uri()}?mode=ro", uri=True, timeout=10)) as db:
    return {version for version, in db.execute("select distinct version from drives where km >= ?", (DRIVE,)) if version}


def look(runs: dict[str, dict], text: Callable[[str], str] = str, cwd: Path = REPO, threex_: dict | None = None) -> dict:
  """Everything the page has to know, from what is there at this moment."""
  problems: list[str] = []

  def read(path: Path) -> str:
    try:
      return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
      problems.append(path.name)
      return ""

  git_ = History(cwd)
  known, has, called = git_.known, git_.inside, git_.called
  text = readable(text, known)

  @cache
  def holds(version: str) -> frozenset[str]:
    """Also what was taken over one by one: such a copy has the same words and another number."""
    there = {called[c] for c in has(version) if c in called}
    return has(version) | {c for c, s in called.items() if s in there}

  log, answer, now, wrong = read(LOG), threex_ or {}, time.time(), []  # noqa: TID251
  written, named = releases(log, known)
  installed = timeline(written, answer.get("had", []), known)
  # the 3X knows best what is on it. Only an installation that the log has since its last answer is newer
  on_it, last = known(answer.get("head", "")), written[-1] if written else None
  newer = bool(last and last["at"] > answer.get("at", 0))
  car = on_it if on_it and not newer else last["commit"] if last else ""
  if answer.get("head") and not on_it and not newer:
    wrong.append(f"The 3X has {answer['head'][:9]}, a version that isn't known here. Below is what the release's log says.")
  elif on_it and last and on_it != last["commit"] and not newer:
    wrong.append(f"The 3X has {on_it[:9]}, but the last installation in the release's log is {last['commit'][:9]}. This page goes by the 3X.")
  elif on_it and last and on_it != last["commit"]:
    wrong.append(f"The release's log has {last['commit'][:9]} as installed. The 3X hasn't confirmed it yet: its last answer was {on_it[:9]}.")
  if on_it and answer.get("running") not in (None, answer["head"]):
    wrong.append(f"The 3X still runs {answer['running'][:9]} until it restarts.")
  when = next((v["at"] for v in reversed(installed) if v["commit"] == car), None)
  trial = {car: only_for_a_test(car, git_)} if car else {}
  for n, v in enumerate(reversed(installed)):  # back to the last one for driving, however many tests came after it. Long ago the branches had other names
    if n >= 4 and not all(trial.values()):
      break
    trial[v["commit"]] = only_for_a_test(v["commit"], git_)
  road = car if car and not trial[car] else next((v["commit"] for v in reversed(installed) if not trial.get(v["commit"])), "")
  never = refused(log, known)
  waiting = [w for w in in_order(log, road, never, git_) if w[1] != car] if road else []  # a test version can be the one that the order names
  # the log also names work that is only offered for a next version. That is none yet
  if not waiting and road and (one := following(road, [c for c in named if c not in never and not only_for_a_test(c, git_)], has)):
    waiting = [("", one)]
  # a version whose tests failed is passed over for the one after it. When there is none it stays, and says so: they are often only run again
  good = [c for _, c in waiting if (runs.get(c) or {}).get("state") != "failed"] or [c for _, c in waiting]
  after = good[0] if good else ""
  steps = [("car", car), ("back", road if road != car else ""), *(("next", c) for c in good)]
  listed = read_json(FOLDER / "improvements.json")
  items, small = [i for i in listed.get("items", []) if isinstance(i, dict)], listed.get("small", [])
  live = known(m[-1]) if (m := CLOUD.findall(read(RELEASE / "handoff" / "whiskerspilot-cloudshare.md"))) else ""
  status, comes = {}, {}
  names = {c: name or c[:9] for name, c in waiting}
  for i in items:
    came = [known(c) or c for c in i.get("commits", [])]
    if i.get("where") == "later" or not came:
      status[i["id"]] = "later" if i.get("where") == "later" else "open"
    elif i.get("where") == "cloud":
      status[i["id"]] = "live" if live and all(c in has(live) for c in came) else "testing"
    elif i.get("where") == "pc":  # a tool runs from where it was written
      status[i["id"]] = "live" if all(map(known, i["commits"])) else "testing"
    else:
      status[i["id"]], version = place(came, steps, holds)
      if status[i["id"]] == "next":
        comes[i["id"]] = names[version]
  used = {c["version"] for i in items for g in i.get("groups", []) for c in g.get("clips", []) if c.get("version")}
  filmed = {v: beside(c, road, has) for v in used if road and (c := known(v))}
  versions, before, earlier = [], "", ""
  for v in installed:
    if before and before != v["commit"]:
      # a test version says nothing about what a version for driving brings after it
      versions.append(v | {"commit": v["commit"][:9], "trial": trial.get(v["commit"], False), "changes": changes(v["commit"], [before], text, git_)})
    if not trial.get(v["commit"]):
      earlier, before = before if before != v["commit"] else earlier, v["commit"]
  told = {known(c) for i in items for c in i.get("commits", [])} | {known(c) for c in small}
  told |= {c for c, words in called.items() if words in {called[t] for t in told if t in called}}
  builds, base = [], road
  for name, c in waiting:
    builds.append({"name": name, "commit": c[:9], "tests": runs.get(c), "said": said_of(c, log), "changes": len(changes(c, [base], text, git_)),
                   "undescribed": undescribed(c, base, told, text, git_)})  # fmt: skip
    base = c
  here = undescribed(road, earlier, told, text, git_) if road and earlier else []
  # words that a drive has overtaken
  try:
    drove = {c for v in on_the_road(DRIVES) if (c := known(v))}
  except (OSError, sqlite3.Error):  # then nothing counts as driven, and the page says what it couldn't read
    drove = set()
    problems.append(DRIVES.name)
  came = {i["id"]: [known(c) or c for c in i.get("commits", [])] for i in items}
  driven = {i for i, some in came.items() if status[i] in ("car", "back") and any(place(some, [("car", d)], holds)[0] == "car" for d in drove)}
  overtaken = [i["id"] for i in items if i["id"] in driven and UNDRIVEN.search(i.get("proof", ""))]
  # when something last happened to it: it was built, or it came into the car
  since = {}
  for i, some in came.items():
    built = max((git_.at.get(c, 0) for c in some), default=0)
    first = next((n for n, v in enumerate(installed) if place(some, [("car", v["commit"])], holds)[0] == "car"), 0) if status[i] in ("car", "back") else 0
    since[i] = installed[first]["at"] if first else built  # what the oldest known version had came before it, nobody knows when
  is_set = {i["id"]: answer.get("set", {}).get(i.get("switch", "")) for i in items if status[i["id"]] == "car"}
  off = {i for i, value in is_set.items() if value == "off" or (i in OFF_FOR_GOOD and value != "on")} - MEANT_OFF
  wrong += [f"Switched on on the 3X, though you want it off for good: {i['title']}." for i in items if i["id"] in OFF_FOR_GOOD and is_set.get(i["id"]) == "on"]
  parts = {p["id"]: p["status"] for p in read_json(hardware.FILE).get("projects", [])}
  mended = lambda commits: place(commits, steps, holds)[0]  # noqa: E731
  # that a version was made for driving doesn't say that anybody drove it: only a recording does
  ours = (v["commit"] for v in reversed(installed) if v["commit"] in drove and not only_for_a_test(v["commit"], git_))
  last_driven = next(ours, "") if trial.get(car) else ""
  value = {
    "at": now,
    "car": {"commit": car[:9], "at": when or now, "tests": runs.get(car), "trial": trial.get(car, False), "drove": last_driven[:9], "driven": car in drove,
            "asked": answer.get("at"), "silent": answer.get("silent")} if car else None,
    "next": {"commit": after[:9], "tests": runs.get(after)} if after else None,
    "builds": builds, "comes": comes, "mismatch": wrong, "undescribed": here, "overtaken": overtaken,
    "since": since, "driven": sorted(driven), "goals": goals.look(items, status, driven, parts, off), "off": sorted(off),
    "cloud": {"commit": live[:9]} if live else None,
    "status": status, "switched": switched(read(SETTINGS)), "set": answer.get("set", {}), "filmed": filmed, "versions": versions[::-1],
    "branches": branches([v for v in (car, road, *(c for _, c in waiting)) if v], runs, text, git_) if car else [],
    "found": [f | {k: text(f[k]) for k in ("what", "state")} for path in FOUND.values() for f in found(read(path), known, mended)],
    "problems": problems, "documents": hardware.newer(lambda *words: git(*words, cwd=cwd)),
  }  # fmt: skip
  if FOLDER.is_dir():  # public.py reads it from there: it doesn't wait for whoever makes this
    new = FOLDER / f"{STATE}.new"
    new.write_text(json.dumps(value), encoding="utf-8")
    for left in range(9, -1, -1):  # Windows refuses it while somebody reads the old one, which takes a moment
      try:
        os.replace(new, FOLDER / STATE)
        break
      except PermissionError:
        if not left:
          raise
        time.sleep(0.1)
  return value
