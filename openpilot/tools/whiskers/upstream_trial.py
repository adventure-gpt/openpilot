#!/usr/bin/env python3
"""Would today's upstream openpilot still merge, build and pass? A trial on GitHub's runners that never pushes anything (IDEAS.md idea 7).

  python openpilot/tools/whiskers/upstream_trial.py             start it, wait (about ten minutes) and print the page
  python openpilot/tools/whiskers/upstream_trial.py install     do that every night, as a Windows scheduled task
  python openpilot/tools/whiskers/upstream_trial.py uninstall

The trial is .github/workflows/upstream-trial.yml. It runs this file's `merge` and `page` steps. GitHub only runs schedules from the default
branch, which this fork leaves alone, so the clock is on the PC. Needs only Python, git and the GitHub CLI.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = "adventure-gpt/openpilot"
BRANCH = "whiskerspilot"
WORKFLOW = "upstream-trial.yml"
UPSTREAM = "https://github.com/commaai/openpilot.git"
UPSTREAM_OPENDBC = "https://github.com/commaai/opendbc.git"
TASK = "WhiskersPilot upstream trial"
AT = "04:30"
WAIT_MINUTES = 90
NO_WINDOW: int = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # or Windows opens a console for each gh of a program without one
COMMA_HOSTS = re.compile(r"commadotai|comma\.ai|commadist|commadata")
STEPS = ("setup", "build", "tests", "replay", "safety")


def git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
  return subprocess.run(["git", *args], cwd=cwd, check=check, capture_output=True, text=True, encoding="utf-8", errors="replace")


def lines(cwd: Path, *args: str) -> list[str]:
  return git(cwd, *args).stdout.splitlines()


def agnos_version(text: str) -> str:
  found = re.search(r'AGNOS_VERSION="([^"]+)"', text)
  return found[1] if found else "?"


def show(cwd: Path, ref: str, path: str) -> str:
  return git(cwd, "show", f"{ref}:{path}", check=False).stdout


def network_flags(root: Path) -> tuple[list[str], list[str]]:
  """(new files that can use the network, listed files that no longer do), by test_comma_servers.py's own list and rule."""
  source = (root / "openpilot/whiskers/tests/test_comma_servers.py").read_text(encoding="utf-8", errors="replace")
  if "NETWORK = {" not in source or "class TestNothingNew" not in source:
    return ["(the list in test_comma_servers.py wasn't found, so nothing was checked)"], []
  rules: dict = {}
  exec(source[source.index("NETWORK = {"):source.index("class TestNothingNew")], {"re": re}, rules)
  found = set()
  for name in lines(root, "ls-files"):
    path = root / name
    if name.endswith((".py", ".sh", ".cc", ".h", ".c")) and not rules["NOT_ON_THE_DEVICE"].search(name) and path.is_file() and \
       rules["USES_NETWORK"].search(path.read_text(encoding="utf-8", errors="ignore")):
      found.add(name)
  return sorted(found - set(rules["NETWORK"])), sorted(set(rules["NETWORK"]) - found)


def merge_opendbc(root: Path, ours: str, theirs: str) -> list[str] | None:
  """Merge upstream openpilot's opendbc commit into ours, in the submodule. None when done, else what conflicts."""
  sub = root / "opendbc_repo"
  git(root, "submodule", "update", "--init", "--checkout", "opendbc_repo", check=False)
  if not (sub / ".git").exists():
    git(root, "-c", "protocol.file.allow=always", "clone", "-q", git(root, "config", "-f", ".gitmodules", "submodule.opendbc_repo.url").stdout.strip(),
        "opendbc_repo")
  git(sub, "checkout", "-q", "-f", ours)
  git(sub, "fetch", "-q", os.environ.get("UPSTREAM_OPENDBC", UPSTREAM_OPENDBC), theirs)
  if git(sub, "merge", "--no-edit", theirs, check=False).returncode == 0:
    return None
  return lines(sub, "diff", "--name-only", "--diff-filter=U") or ["(the merge failed)"]


def merge(root: Path, ref: str, out: Path, url: str = UPSTREAM) -> dict:
  """Merge upstream's ref into the checkout and commit it there, if it can be. Returns, and saves, what was seen."""
  git(root, "fetch", "-q", url, ref)
  theirs = git(root, "rev-parse", "FETCH_HEAD").stdout.strip()
  ours = git(root, "rev-parse", "HEAD").stdout.strip()
  base = git(root, "merge-base", ours, theirs).stdout.strip()
  result: dict = {
    "ours": ours, "theirs": theirs, "commits": lines(root, "log", "--format=%h %cs %s", f"{base}..{theirs}"), "conflicts": [],
    "agnos_ours": agnos_version(show(root, ours, "launch_env.sh")), "agnos_theirs": agnos_version(show(root, theirs, "launch_env.sh")),
    "agnos_manifest_changed": bool(lines(root, "diff", "--name-only", base, theirs, "--", "openpilot/system/hardware/comma/agnos.json")),
    "tested": sorted(set(re.findall(r'"([\d.]+)"', "".join(re.findall(r"TESTED_AGNOS = \((.*)\)", show(root, ours, "openpilot/whiskers/policy.py")))))),
    "comma_lines": [],
  }
  name = ""
  for line in lines(root, "diff", "--unified=0", base, theirs, "--", ".", ":(exclude)*.po", ":(exclude)*.pot", ":(exclude)*.md"):
    if line.startswith("+++ "):
      name = line[6:]
    elif line.startswith("+") and COMMA_HOSTS.search(line) and "/test" not in name:
      result["comma_lines"].append(f"{name}: {line[1:].strip()[:120]}")

  if result["commits"]:
    # the submodules' commits, as a merge of the three trees would choose them
    pointers = {r: {e.split()[3]: e.split()[2] for e in lines(root, "ls-tree", r) if e.startswith("160000")} for r in (ours, theirs)}
    if git(root, "merge", "--no-commit", "--no-ff", theirs, check=False).returncode != 0 or (root / ".git/MERGE_HEAD").exists():
      unmerged = lines(root, "diff", "--name-only", "--diff-filter=U")
      if "opendbc_repo" in unmerged and pointers[ours].get("opendbc_repo") != pointers[theirs].get("opendbc_repo"):
        inside = merge_opendbc(root, pointers[ours]["opendbc_repo"], pointers[theirs]["opendbc_repo"])
        if inside is None:
          git(root, "add", "opendbc_repo")
          unmerged.remove("opendbc_repo")
        else:
          unmerged += [f"opendbc_repo/{f}" for f in inside]
      result["conflicts"] = unmerged
  result["new_network"], result["gone_network"] = network_flags(root)
  result["merged"] = not result["conflicts"]
  if result["commits"] and result["merged"]:
    git(root, "commit", "-q", "--no-verify", "-m", f"trial merge of {theirs[:9]}, never pushed")
  out.mkdir(parents=True, exist_ok=True)
  (out / "merge.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
  return result


def failures(log: Path) -> list[str]:
  if not log.is_file():
    return []
  text = re.sub(r"\x1b\[[0-9;]*m", "", log.read_text(encoding="utf-8", errors="replace"))
  found = [line.strip(" =") for line in text.splitlines() if re.search(r"\bFAILED\b|\bFAIL:|\*\*\*.*Error|^Error:|error:|failed", line)]
  return list(dict.fromkeys(found))[-15:] or text.splitlines()[-10:]


def page(out: Path, outcomes: dict[str, str]) -> tuple[str, bool]:
  """The one page, and whether all is well."""
  r = json.loads((out / "merge.json").read_text(encoding="utf-8"))
  if not r["commits"]:
    return f"# Upstream trial\n\nNothing new upstream since `{r['theirs'][:9]}`.\n", True
  ran = {step: outcomes.get(step) or "skipped" for step in STEPS}
  ok = r["merged"] and all(v == "success" for v in ran.values()) and not r["new_network"]
  agnos_ok = r["agnos_theirs"] == r["agnos_ours"]
  agnos = f"**AGNOS changes: {r['agnos_ours']} -> {r['agnos_theirs']}**" + \
          (" (tested on a 3X)" if r["agnos_theirs"] in r["tested"] else " (NOT tested on a 3X: the updater will not offer it)")
  text = [f"# Upstream trial: {'all good' if ok else 'needs a look'}", "",
          f"{len(r['commits'])} new upstream commits, up to `{r['theirs'][:9]}`, tried on our `{r['ours'][:9]}`.", "",
          f"- Merge: {'clean' if r['merged'] else str(len(r['conflicts'])) + ' conflicts'}",
          f"- {'AGNOS stays ' + r['agnos_ours'] if agnos_ok else agnos}" + (". The image list (agnos.json) changed" if r["agnos_manifest_changed"] else ""),
          *[f"- {step.capitalize()}: {value}" for step, value in ran.items()]]

  def section(title: str, items: list[str], most: int = 15) -> None:
    if items:
      more = [f"- and {len(items) - most} more"] if len(items) > most else []
      text.extend(["", f"## {title}", "", *[f"- {item}" for item in items[:most]], *more])

  section("Conflicts", r["conflicts"])
  section("New code that can use the network (check against comma's servers)", r["new_network"])
  section("Listed in test_comma_servers.py but no longer using the network", r["gone_network"])
  section("New upstream lines that name comma's servers", r["comma_lines"], 10)
  for step in STEPS:
    if ran[step] == "failure":
      section(f"{step.capitalize()} failed", [f"`{line[:160]}`" for line in failures(out / f"{step}.log")])
  section("New commits", r["commits"], 25)
  return "\n".join(text) + "\n", ok


# *** on the PC ***

def program_dir() -> Path:
  return Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".cache") / "WhiskersPilotUpstream"


def gh(*args: str) -> str:
  return subprocess.run(["gh", *args], check=True, capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW).stdout


def run(branch: str, upstream_ref: str, sleep=time.sleep) -> tuple[str, bool]:
  """Start a trial, wait for it, and fetch its page."""
  started = gh("workflow", "run", WORKFLOW, "-R", REPO, "--ref", branch, "-f", f"upstream_ref={upstream_ref}")
  found = re.search(r"/actions/runs/(\d+)", started)
  if found is None:  # older gh prints nothing: take the newest one
    sleep(10)
    run_id = str(json.loads(gh("run", "list", "-R", REPO, "--workflow", WORKFLOW, "--branch", branch, "-L", "1", "--json", "databaseId"))[0]["databaseId"])
  else:
    run_id = found[1]
  state: dict = {}
  for _ in range(WAIT_MINUTES * 2):
    try:
      state = json.loads(gh("run", "view", run_id, "-R", REPO, "--json", "status,conclusion,url"))
    except subprocess.CalledProcessError:
      pass  # the network comes and goes
    if state.get("status") == "completed":
      break
    sleep(30)
  else:
    return f"The trial (run {run_id}) didn't finish in {WAIT_MINUTES} minutes.\n", False
  with tempfile.TemporaryDirectory() as folder:
    try:
      gh("run", "download", run_id, "-R", REPO, "-n", "upstream-trial", "-D", folder)
      text = (Path(folder) / "page.md").read_text(encoding="utf-8")
    except (subprocess.CalledProcessError, OSError):
      text = "The trial made no page. See the run.\n"
  return f"{text}\n{state['url']}\n", state["conclusion"] == "success"


def install(at: str = AT) -> None:
  if sys.platform != "win32":
    raise SystemExit("this sets up a Windows task, so run it with Windows' own Python")
  program = program_dir()  # its own copy, so that it works whatever the source folder has checked out
  program.mkdir(parents=True, exist_ok=True)
  shutil.copyfile(__file__, program / Path(__file__).name)
  command = f'"{Path(sys.executable).with_name("pythonw.exe")}" "{program / Path(__file__).name}" --background'
  subprocess.run(["schtasks", "/Create", "/F", "/TN", TASK, "/SC", "DAILY", "/ST", at, "/TR", command], check=True)
  print(f"Every night at {at}. The last page is in {program / 'last.md'}")


def uninstall() -> None:
  if sys.platform != "win32":
    raise SystemExit("this removes a Windows task, so run it with Windows' own Python")
  subprocess.run(["schtasks", "/Delete", "/F", "/TN", TASK], check=True)
  shutil.rmtree(program_dir(), ignore_errors=True)


def main() -> int:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--branch", default=BRANCH, help="the branch of the fork that is tried")
  parser.add_argument("--upstream-ref", default="master")
  parser.add_argument("--background", action="store_true", help=argparse.SUPPRESS)
  commands = parser.add_subparsers(dest="command")
  commands.add_parser("install").add_argument("--at", default=AT)
  commands.add_parser("uninstall")
  for name in ("merge", "page"):  # the runner's halves
    step = commands.add_parser(name)
    step.add_argument("--out", type=Path, required=True)
  args = parser.parse_args()

  if args.command == "install":
    install(args.at)
  elif args.command == "uninstall":
    uninstall()
  elif args.command == "merge":
    result = merge(Path.cwd(), args.upstream_ref, args.out)
    with open(os.environ.get("GITHUB_OUTPUT") or os.devnull, "a") as f:
      f.write(f"merged={'true' if result['merged'] and result['commits'] else 'false'}\n")
  elif args.command == "page":
    text, ok = page(args.out, {step: os.environ.get(f"OUTCOME_{step.upper()}", "") for step in STEPS})
    (args.out / "page.md").write_text(text, encoding="utf-8")
    with open(os.environ.get("GITHUB_STEP_SUMMARY") or os.devnull, "a", encoding="utf-8") as f:
      f.write(text)
    print(text)
    return 0 if ok else 1
  else:
    try:
      text, ok = run(args.branch, args.upstream_ref)
    except (OSError, subprocess.CalledProcessError) as e:
      text, ok = f"The trial couldn't be started: {e}\n{getattr(e, 'stderr', '') or ''}", False
    if args.background:
      program_dir().mkdir(parents=True, exist_ok=True)
      (program_dir() / "last.md").write_text(text, encoding="utf-8")
    else:
      print(text)
    return 0 if ok else 1
  return 0


if __name__ == "__main__":
  sys.exit(main())
