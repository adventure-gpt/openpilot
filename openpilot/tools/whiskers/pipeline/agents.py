"""One task, from its description to a reviewed branch, without anybody watching: worktree, implement, gate, repair, review, report.

  pipeline task new ID "goal" --accept "..." --accept "..."
  pipeline task run ID --budget 10          dollars for the whole task. It costs money, so nothing starts one by itself

Every step's result is on disk, so a run that was interrupted goes on with the step it was in. The reviewer is another agent that can only read, and
sees the change and the task, not the author's opinion of it. The result is a branch and a report. Merging and deploying stay with a person.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from datetime import date
from pathlib import Path

from openpilot.tools.whiskers.pipeline import gate, hosts

TASKS = hosts.HOME / "tasks"
NAME = re.compile(r"[a-z][a-z0-9-]{2,30}")
DAILY = 40.0  # dollars, all tasks together
FREE_GB = 20
REPAIRS = 2
STEP_TIMEOUT = 3 * 3600
SHARES = {"implement": 0.6, "repair": 0.15, "review": 0.1}  # of a task's budget. Two repairs fit
STEPS = ("implement", "gate", "review", "done")


class Refused(Exception):
  pass


def path(name: str) -> Path:
  if not NAME.fullmatch(name):
    raise Refused("a task's name is lower case letters, digits and dashes")
  return TASKS / f"{name}.json"


def read(name: str) -> dict:
  try:
    return json.loads(path(name).read_text(encoding="utf-8"))
  except OSError:
    raise Refused(f"no task {name}") from None


def write(task: dict) -> None:
  TASKS.mkdir(parents=True, exist_ok=True)
  partial = path(task["name"]).with_suffix(".partial")
  partial.write_text(json.dumps(task, indent=1), encoding="utf-8")
  partial.replace(path(task["name"]))


def new(name: str, goal: str, accept: list[str], evidence: str = "", base: str = "") -> dict:
  """base: the commit to begin at, if not the newest whiskerspilot. A fix for what the car does begins at what the car runs."""
  if path(name).exists():
    raise Refused(f"there is a task {name} already")
  if not accept:
    raise Refused("say with --accept how one can tell that it is done")
  task = {"name": name, "goal": goal, "accept": accept, "evidence": evidence, "base": base, "step": "implement", "repairs": 0, "spent": [], "log": []}
  write(task)
  return task


def spent_today() -> float:
  today = date.today().isoformat()
  return sum(dollars for p in TASKS.glob("*.json") for day, dollars in json.loads(p.read_text(encoding="utf-8"))["spent"] if day == today)


def prompt(task: dict, step: str, more: str = "") -> str:
  accept = "\n".join(f"- {a}" for a in task["accept"])
  text = f"{(hosts.HERE / 'LESSONS.md').read_text(encoding='utf-8')}\n# The task\n\n{task['goal']}\n\nIt is done when:\n{accept}\n"
  if task["evidence"]:
    text += f"\nEvidence from real drives:\n{task['evidence']}\n"
  if step == "implement":
    return text + (
      "\nYou are in your own worktree and branch. Read what exists before you write. Implement it with tests and update the guide it belongs to. "
      + "Commit when it is complete. Don't push. End with what you did, what you could not test, and what only a drive can show."
    )
  if step == "repair":
    return text + f"\nIt is implemented, and these checks fail or the reviewer found these problems. Fix the cause, not the check. Commit.\n\n{more}"
  return text + (
    "\nReview the change on this branch: `git diff "
    + (task.get("base") or gate.BASE)
    + "...HEAD`. Look for bugs that hurt while driving, broken settings or defaults, "
    + "privacy, missing tests, and acceptance points that aren't met. Change nothing. Answer with one line for each real problem, "
    + "starting with PROBLEM: and naming the file, and then a last line: VERDICT: accept, or VERDICT: repair."
  )


def worktree(task: dict) -> Path:
  return hosts.REPO.parent / f"WhiskersPilot-{task['name']}"


def prepare(task: dict) -> Path:
  folder, branch = worktree(task), f"whiskerspilot-{task['name']}"
  if not folder.is_dir():
    gate.git("fetch", "-q", "origin", "whiskerspilot")
    base = task.get("base") or gate.BASE
    gate.git("-c", "filter.lfs.smudge=", "-c", "filter.lfs.required=false", "worktree", "add", "--no-track", "-b", branch, str(folder), base)
    gate.git("submodule", "update", "-q", "--init", "--depth", "1", "opendbc_repo", cwd=folder)
  if gate.git("branch", "--show-current", cwd=folder) != branch:
    raise Refused(f"{folder} is on another branch")
  return folder


def claude(task: dict, step: str, budget: float, folder: Path, text: str) -> str:
  """One agent. Its text comes back; what it cost is written down whether it worked or not."""
  dollars = round(min(budget * SHARES[step], DAILY - spent_today()), 2)
  if dollars < 0.05:
    raise Refused(f"today's {DAILY:.0f} dollars are used up")
  exe = shutil.which("claude")
  if exe is None:
    raise Refused("claude isn't installed")
  command = [exe, "-p", "--output-format", "json", "--max-budget-usd", str(dollars)]
  command += (
    ["--allowedTools", "Read,Grep,Glob,Bash(git diff:*),Bash(git log:*),Bash(git show:*)"] if step == "review" else ["--permission-mode", "bypassPermissions"]
  )
  p = subprocess.run(
    command, cwd=folder, input=text, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=STEP_TIMEOUT, creationflags=hosts.NO_WINDOW
  )
  try:
    said = json.loads(p.stdout)
  except ValueError:
    task["spent"].append([date.today().isoformat(), dollars])  # unknown, so all of it
    write(task)
    raise Refused(f"{step}: claude said nothing usable ({p.returncode}): {p.stderr[-300:]}") from None
  task["spent"].append([date.today().isoformat(), float(said.get("total_cost_usd") or 0)])
  answer = str(said.get("result") or "")
  task["log"].append({"step": step, "at": time.time(), "dollars": task["spent"][-1][1], "answer": answer[-6000:]})  # noqa: TID251
  write(task)
  if said.get("is_error") or p.returncode:
    raise Refused(f"{step} ended early ({said.get('subtype', p.returncode)}). Run it again to go on")
  return answer


def push(folder: Path) -> None:
  branch = gate.git("branch", "--show-current", cwd=folder)
  if not branch.startswith("whiskerspilot-"):
    raise Refused(f"never pushes {branch}")
  if problems := gate.guard(folder):
    raise Refused("not pushed, something private is in it: " + "; ".join(problems[:5]))
  gate.git("push", "-q", "-u", "origin", f"{branch}:{branch}", cwd=folder)


def run(name: str, budget: float, say=print) -> dict:
  task = read(name)
  if shutil.disk_usage(hosts.REPO).free < FREE_GB * 1e9:
    raise Refused(f"less than {FREE_GB} GB free on this disk")
  folder = prepare(task)
  while task["step"] != "done":
    say(f"{name}: {task['step']}")
    if task["step"] == "implement":
      claude(task, "implement", budget, folder, prompt(task, "implement"))
      if not gate.changed(folder):
        raise Refused("the agent changed nothing. Its answer is in the task's log")
      if gate.git("status", "--porcelain", cwd=folder):
        raise Refused("the agent left changes that aren't committed. Look at them, commit, and run it again")
      task["step"] = "gate"
    elif task["step"] == "gate":
      push(folder)
      report = gate.run(folder, say=say)
      task["checks"] = {n: r["state"] for n, r in report["checks"].items()}
      failed = {n: r for n, r in report["checks"].items() if r["state"] == "failed"}
      task["step"] = "review"
      if failed:
        repair(task, budget, folder, "\n".join(f"{n}: {'; '.join(r['signs'])}" for n, r in failed.items()))
    elif task["step"] == "review":
      answer = claude(task, "review", budget, folder, prompt(task, "review"))
      task["review"] = [line for line in answer.splitlines() if line.startswith(("PROBLEM:", "VERDICT:"))]
      if re.search(r"^VERDICT: accept", answer, re.M):
        task["step"] = "done"
      else:
        repair(task, budget, folder, "\n".join(task["review"]) or answer[-2000:])
    write(task)
  (TASKS / f"{name}.md").write_text(report_of(task), encoding="utf-8")
  say(report_of(task))
  return task


def repair(task: dict, budget: float, folder: Path, problems: str) -> None:
  if task["repairs"] >= REPAIRS:
    task["step"] = "gate"
    write(task)
    raise Refused(f"still not right after {REPAIRS} repairs, a person has to look:\n{problems}")
  task["repairs"] += 1
  claude(task, "repair", budget, folder, prompt(task, "repair", problems))
  task["step"] = "gate"


def report_of(task: dict) -> str:
  checks = task.get("checks", {})
  waiting = [n for n, s in checks.items() if s == "waiting"]
  return "\n".join(
    [
      f"# {task['name']}",
      "",
      task["goal"],
      "",
      f"Branch `whiskerspilot-{task['name']}`, ${sum(d for _, d in task['spent']):.2f}, {task['repairs']} repairs.",
      "",
      *(f"- {n}: {s}" for n, s in checks.items()),
      "",
      f"Not proven yet: {', '.join(waiting)}." if waiting else "Every check passed.",
      "",
      *task.get("review", []),
    ]
  )
