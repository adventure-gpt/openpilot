"""What is in the car, what comes next and what is being worked on, for the Improvements page. Read from the release's own log, git, GitHub and the hunt's
lists, over and over by itself. Until 2026-12-29 somebody typed it in, and after each installation it was wrong until somebody did it again.

An improvement only says which commit it came with. Where that commit is says the rest: in the car's version, in the next one, or in none yet.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import cache, lru_cache
from pathlib import Path

from openpilot.tools.whiskers.pipeline import gate, hosts
from openpilot.tools.whiskers.pipeline.ops import hardware
from openpilot.tools.whiskers.pipeline.ops.improvements import FOLDER, STATE
from openpilot.tools.whiskers.pipeline.ops.sources import REPO, read_json

RELEASE = hosts.LAB / "release"
LOG = RELEASE / "MATRIX.md"
FOUND = {"driving": RELEASE / "HUNT.md", "pipeline": hosts.LAB / "pipeline" / "hunt" / "FINDINGS.md"}
OWNER = "adventure-gpt/openpilot"
BEGAN = "2026-12-20"  # nothing of ours is older
SETTINGS = RELEASE / "settings" / "apply.sh"  # what is switched on for a drive
DAYS = 4  # a branch that nobody touched for longer isn't being worked on
SHA = re.compile(r"(?<![0-9A-Za-z-])(?:\d{9}|(?=[0-9a-f]*[a-f])(?=[0-9a-f]*\d)[0-9a-f]{9,40})(?![0-9A-Za-z-])")  # GitHub's runs have eleven digits
STAMP = re.compile(r"^(?:- |## )(?:(\d{4}-\d\d-\d\d)[ T])?(\d\d):(\d\d)(?::\d\d)?Z")
INSTALLED = re.compile(r"^(?:- |## ).{0,40}Z:? INSTALLED(?: on the 3X[^:]{0,60}:)?(?: whiskerspilot-[\w-]+)? ([0-9a-f]{9,40})\b")  # as the release writes it
DULL = re.compile(r"(docs?|tests?|lint|status|release manifest|merge|revert \"|.{0,30}: (spelling|lint)|spelling)\b", re.IGNORECASE)  # nothing one would notice
ORDINARY = re.compile(rf"{SHA.pattern}|(?P<time>\b\d\d?:\d\dZ|\b\d\d?-hour)\b")
SAID = re.compile(r"MENDED|FIXED|OPEN|Mended in")  # where a row without a cell for it says its state
FINE = re.compile(r"\W*(done|good|enough|all right|no change|nothing to do|tell the operator)\b", re.IGNORECASE)
MENDED = re.compile(r"^\W*(?:fixed|mended)|\bMend(?=:? [0-9a-f]{9})", re.IGNORECASE)
OPEN = re.compile(r"\W*(open|better|not solved|small|wish)\b|.*\b(is|not) (open|solved)\b", re.IGNORECASE)
NOT_YET = re.compile(r",? (?:but )?not (?:ready )?(?:in|for) the car(?: yet)?\b(?=[:.,;]|$)", re.IGNORECASE)  # it was so when it was written
CLOUD = re.compile(r"\blive\b[^.|]*?\bas\b\W+([0-9a-f]{9,40})")


def git(*words: str, cwd: Path = REPO) -> str:
  return gate.git(*words, cwd=cwd)


def commits(cwd: Path = REPO) -> dict[str, str]:
  """The whole name of each of our commits by its first nine letters. Asked for one by one it took git 37 seconds."""
  return {c[:9]: c for c in git("rev-list", "--all", f"--since={BEGAN}", cwd=cwd).split()}


@lru_cache(64)
def inside(version: str, cwd: Path = REPO) -> frozenset[str]:
  """All of our commits that a version has."""
  return frozenset(git("rev-list", f"--since={BEGAN}", version, cwd=cwd).split())


def subjects(cwd: Path = REPO) -> dict[str, str]:
  """What each of our commits is called, if that says something."""
  lines = (line.split("\t", 1) for line in git("log", "--all", "--no-merges", f"--since={BEGAN}", "--format=%H%x09%s", cwd=cwd).splitlines())
  return {c: s for c, s in lines if len(s) > 20 and not DULL.match(s)}


def dated(text: str, day: datetime.date) -> list[tuple[float, str]]:
  """The log's lines with their time. Most only say the hour: past midnight that is smaller than before."""
  out, last, now = [], 0, 0.0
  for line in text.splitlines():
    if m := STAMP.match(line):
      minutes = int(m[2]) * 60 + int(m[3])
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
  return {c for said in re.findall(r"NEVER INSTALL\b([^:;(]*)", text) for s in SHA.findall(said) if (c := known(s))}


def built(car: str, bad: set[str], has: Callable[[str], frozenset[str]], cwd: Path = REPO) -> str:
  """The next version from its branch, which is there before the log names it. Several are built ahead: after home6 comes 7, and 8 only if that one is bad."""
  heads = (line.split() for line in git("for-each-ref", "--format=%(objectname) %(refname:short) %(committerdate:unix)",
                                       "refs/remotes/origin/whiskerspilot-home*", "refs/heads/whiskerspilot-home*", cwd=cwd).splitlines())  # fmt: skip
  numbered = [(int(m[1]), -int(at), c) for c, name, at in heads if (m := re.search(r"whiskerspilot-home(\d+)$", name))]
  return min((v for v in numbered if v[2] != car and v[2] not in bad and car in has(v[2])), default=(0, 0, ""))[2]


def fetch(cwd: Path = REPO) -> None:
  """Some sessions build in a folder of their own, so their branches are only on GitHub."""
  what = "+refs/heads/whiskerspilot*:refs/remotes/origin/whiskerspilot*"
  subprocess.run(["git", "fetch", "-q", "--no-tags", "--no-write-fetch-head", "--recurse-submodules=no", "origin", what], cwd=cwd, capture_output=True,
                 timeout=60, check=False, stdin=subprocess.DEVNULL, creationflags=hosts.NO_WINDOW)  # fmt: skip


def following(car: str, named: list[str], has: Callable[[str], frozenset[str]]) -> str:
  """The version that is meant to be next: of those the log names, the one that is built on the car's and has most of the others in it."""
  later = [c for c in dict.fromkeys(named) if c != car and car in has(c)]
  return max(later, key=lambda c: (sum(o in has(c) for o in later), named[::-1].index(c) * -1), default="")


def changes(span: list[str], text: Callable[[str], str], cwd: Path = REPO) -> list[dict]:
  out = []
  for line in git("log", "--no-merges", f"--since={BEGAN}", "--format=%h%x09%ct%x09%s", "--abbrev=9", *span, cwd=cwd).splitlines():
    name, at, subject = line.split("\t", 2)
    if not DULL.match(subject):
      out.append({"commit": name, "at": int(at), "text": text(subject)})
  return out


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


def place(commits: list[str], car: str, following_: str, has: Callable[[str], frozenset[str]]) -> str:
  """Of several, all have to be there."""
  if not commits:
    return "open"
  return "car" if car and all(c in has(car) for c in commits) else "next" if following_ and all(c in has(following_) for c in commits) else "testing"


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


def branches(car: str, following_: str, runs: dict[str, dict], text: Callable[[str], str], cwd: Path = REPO) -> list[dict]:
  """What is built, or half built, and in neither version."""
  out = []
  since = time.time() - DAYS * 86400  # noqa: TID251 - the calendar's time, as git has it
  for line in git("for-each-ref", "--sort=-committerdate", "--format=%(refname:short)%09%(objectname)%09%(committerdate:unix)",
                  "refs/heads/whiskerspilot-*", cwd=cwd).splitlines():  # fmt: skip
    name, head, at = line.split("\t")
    if int(at) < since:
      break
    if mine := changes([head, *(f"^{v}" for v in (car, following_) if v)], text, cwd):
      out.append({"name": name, "commit": head[:9], "at": int(at), "tests": runs.get(head), "changes": mine})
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


def look(runs: dict[str, dict], text: Callable[[str], str] = str, cwd: Path = REPO) -> dict:
  """Everything the page has to know, from what is there at this moment."""
  problems: list[str] = []

  def read(path: Path) -> str:
    try:
      return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
      problems.append(path.name)
      return ""

  ours = commits(cwd)
  known = lambda s: c if (c := ours.get(s[:9], "")).startswith(s) else ""  # noqa: E731 - a number of another kind can look like one
  has = lambda version: inside(version, cwd)  # noqa: E731
  text = readable(text, known)
  called = subjects(cwd)

  @cache
  def holds(version: str) -> frozenset[str]:
    """Also what was taken over one by one: such a copy has the same words and another number."""
    there = {called[c] for c in has(version) if c in called}
    return has(version) | {c for c, s in called.items() if s in there}

  installed, named = releases(read(LOG), known)
  car = installed[-1]["commit"] if installed else ""
  never = refused(read(LOG), known)
  after = built(car, never | {c for c, r in runs.items() if r["state"] == "failed"}, has, cwd) if car else ""
  if not after:
    after = following(car, [c for c in named if c not in never], has) if car else ""
  items = [i for i in read_json(FOLDER / "improvements.json").get("items", []) if isinstance(i, dict)]
  live = known(m[-1]) if (m := CLOUD.findall(read(RELEASE / "handoff" / "whiskerspilot-cloudshare.md"))) else ""
  status = {}
  for i in items:
    came = [known(c) or c for c in i.get("commits", [])]
    if i.get("where") == "later" or not came:
      status[i["id"]] = "later" if i.get("where") == "later" else "open"
    elif i.get("where") == "cloud":
      status[i["id"]] = "live" if live and all(c in has(live) for c in came) else "testing"
    elif i.get("where") == "pc":  # a tool runs from where it was written
      status[i["id"]] = "live" if all(map(known, i["commits"])) else "testing"
    else:
      status[i["id"]] = place(came, car, after, holds)
  used = {c["version"] for i in items for g in i.get("groups", []) for c in g.get("clips", []) if c.get("version")}
  filmed = {v: beside(c, car, has) for v in used if car and (c := known(v))}
  versions = []
  for n, v in enumerate(installed):
    before = installed[n - 1]["commit"] if n else ""
    if before and before != v["commit"]:
      versions.append(v | {"commit": v["commit"][:9], "changes": changes([v["commit"], f"^{before}"], text, cwd)})
  mended = lambda commits: place(commits, car, after, holds)  # noqa: E731
  value = {
    "at": time.time(),  # noqa: TID251
    "car": {"commit": car[:9], "at": installed[-1]["at"], "tests": runs.get(car)} if car else None,
    "next": {"commit": after[:9], "tests": runs.get(after), "changes": changes([after, f"^{car}"], text, cwd)} if after else None,
    "cloud": {"commit": live[:9]} if live else None,
    "status": status, "switched": switched(read(SETTINGS)), "filmed": filmed, "versions": versions[::-1],
    "branches": branches(car, after, runs, text, cwd) if car else [],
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
