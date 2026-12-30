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
from functools import lru_cache
from pathlib import Path

from openpilot.tools.whiskers.pipeline import gate, hosts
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
    elif "state" in head and len(cells) >= len(head) and not set(cells[0]) <= set("-: "):
      out.append(dict(zip(head, cells, strict=False)))
  return out


def place(commits: list[str], car: str, following_: str, has: Callable[[str], frozenset[str]]) -> str:
  """Of several, all have to be there."""
  if not commits:
    return "open"
  return "car" if car and all(c in has(car) for c in commits) else "next" if following_ and all(c in has(following_) for c in commits) else "testing"


def found(text: str, known: Callable[[str], str], where: Callable[[list[str]], str]) -> list[dict]:
  out = []
  for r in rows(text):
    what, state = r.get("what he would notice") or r.get("finding") or "", r["state"]
    commits = [c for s in SHA.findall(state) if (c := known(s))]
    mended = re.match(r"\W*(fixed|mended)", state, re.IGNORECASE)  # else a commit there is only where it was looked for
    fine = re.match(r"(done|all right|no change|tell the operator)", state, re.IGNORECASE)
    if what:
      out.append({"what": re.sub(r"[*`]", "", what), "state": re.sub(r"[*`]", "", state), "status": "" if fine else where(commits if mended else [])})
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


def readable(text: Callable[[str], str], known: Callable[[str], str]) -> Callable[[str], str]:
  """Takes secrets out, but leaves the names of our own commits, which are public. A commit that a person typed once was hidden everywhere after that."""

  def clean(raw: str) -> str:
    names: list[str] = []

    def keep(m: re.Match) -> str:
      if not known(m[0]) or len(names) >= 6000:
        return m[0]
      names.append(m[0])
      return chr(0xE000 + len(names) - 1)  # a letter that nobody uses

    out = text(SHA.sub(keep, re.sub("[\ue000-\uf8ff]", "", raw)))
    return re.sub("[\ue000-\uf8ff]", lambda m: names[ord(m[0]) - 0xE000], out)

  return clean


def switched(text: str) -> dict[str, str]:
  """Of apply.sh: which switches a drive is made with. Only on and off, a number says nothing to a reader."""
  return {n: "on" if v == "True" else "off" for n, v in re.findall(r'"(\w+)":\s*\(?(True|False)\b', text)}


def beside(version: str, car: str, has: Callable[[str], frozenset[str]]) -> str:
  """Of what a clip was filmed with: whether it is what drives now."""
  return "car" if version == car else "older" if version in has(car) else "newer" if car in has(version) else "other"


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
  installed, named = releases(read(LOG), known)
  car = installed[-1]["commit"] if installed else ""
  after = following(car, named, has) if car else ""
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
      status[i["id"]] = place(came, car, after, has)
  used = {c["version"] for i in items for g in i.get("groups", []) for c in g.get("clips", []) if c.get("version")}
  filmed = {v: beside(c, car, has) for v in used if car and (c := known(v))}
  versions = []
  for n, v in enumerate(installed):
    before = installed[n - 1]["commit"] if n else ""
    if before and before != v["commit"]:
      versions.append(v | {"commit": v["commit"][:9], "changes": changes([v["commit"], f"^{before}"], text, cwd)})
  mended = lambda commits: place(commits, car, after, has)  # noqa: E731
  value = {
    "at": time.time(),  # noqa: TID251
    "car": {"commit": car[:9], "at": installed[-1]["at"], "tests": runs.get(car)} if car else None,
    "next": {"commit": after[:9], "tests": runs.get(after), "changes": changes([after, f"^{car}"], text, cwd)} if after else None,
    "cloud": {"commit": live[:9]} if live else None,
    "status": status, "switched": switched(read(SETTINGS)), "filmed": filmed, "versions": versions[::-1],
    "branches": branches(car, after, runs, text, cwd) if car else [],
    "found": [f | {k: text(f[k]) for k in ("what", "state")} for path in FOUND.values() for f in found(read(path), known, mended)],
    "problems": problems,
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
