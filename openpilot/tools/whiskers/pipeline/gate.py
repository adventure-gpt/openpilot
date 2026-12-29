"""Runs the checks of matrix.toml that a branch's changes call for, wherever they can run right now, and keeps the evidence.

passed, failed, or waiting with the reason. Only a branch with everything passed is ready, and even then a person decides about merging: this never
merges, deploys or pushes to whiskerspilot.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shlex
import subprocess
import sys
import time
import tomllib
from pathlib import Path

from openpilot.tools.whiskers.pipeline import hosts, store

BASE = "origin/whiskerspilot"
EVIDENCE = hosts.HOME / "evidence"
GAME = "larp"
TIMEOUT = {"pc": 600, "oracle": 7200}
BRANCH = re.compile(r"[A-Za-z0-9._/-]+")


def git(*args: str, cwd: Path = hosts.REPO) -> str:
  return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=True).stdout.strip()


def matrix() -> dict[str, dict]:
  return tomllib.loads((hosts.HERE / "matrix.toml").read_text(encoding="utf-8"))


def changed(cwd: Path = hosts.REPO, base: str = BASE) -> list[str]:
  """Against where the branch began, with what isn't committed yet."""
  start = git("merge-base", base, "HEAD", cwd=cwd)
  return sorted({*git("diff", "--name-only", start, cwd=cwd).splitlines(), *git("ls-files", "--others", "--exclude-standard", cwd=cwd).splitlines()})


def chosen(files: list[str], checks: dict[str, dict]) -> dict[str, list[str]]:
  found = {name: [f for f in files if any(fnmatch.fnmatch(f, pattern) for pattern in check["files"])] for name, check in checks.items()}
  return {name: hit for name, hit in found.items() if hit}


def gaming() -> bool:
  """Whether Bryan's game runs. If that can't be found out, it does."""
  if sys.platform != "win32":
    return False
  p = subprocess.run(["tasklist", "/fi", f"imagename eq {GAME}.exe", "/nh"], capture_output=True, text=True, creationflags=hosts.NO_WINDOW)
  return p.returncode != 0 or GAME in p.stdout.lower()


def why_waiting(check: dict, cwd: Path) -> str:
  if check["where"] == "car":
    return "needs a drive"
  if check["where"] == "wsl":
    return "the game is running" if gaming() else "start it in WSL: heavy, and not started by itself"
  if check["where"] == "oracle":
    if git("status", "--porcelain", "--untracked-files=no", cwd=cwd):
      return "there are changes that aren't committed"
    branch = git("branch", "--show-current", cwd=cwd)
    if subprocess.run(["git", "diff", "--quiet", "HEAD", f"origin/{branch}"], cwd=cwd, capture_output=True).returncode:
      return "the branch isn't pushed"
    if hosts.oracle() is None:
      return "this computer doesn't know the server"
  return ""


def run_here(check: dict, files: list[str], cwd: Path) -> tuple[int, str]:
  present = [f for f in files if (cwd / f).is_file() and any(fnmatch.fnmatch(f, p) for p in check.get("only", ["*"]))]
  command: list[str] = []
  for word in shlex.split(check["command"]):
    command += (
      present
      if word == "{files}"
      else [sys.executable]
      if word == "{python}"
      else ["uv", "run", "-q", "--no-project", "--python", "3.12", *(x for p in hosts.PACKAGES for x in ("--with", p))]
      if word == "{uv}"
      else [word]
    )
  if "{files}" in check["command"] and not present:
    return 0, "no such files left"
  env = os.environ | {"PYTHONPATH": os.pathsep.join((str(cwd), str(cwd / "opendbc_repo"))), "PYTHONUTF8": "1"}
  try:
    p = subprocess.run(command, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=TIMEOUT["pc"], creationflags=hosts.NO_WINDOW)
  except subprocess.TimeoutExpired:
    return 124, "timeout"
  return p.returncode, p.stdout.decode(errors="replace")


def run_oracle(commands: dict[str, str], branch: str, commit: str) -> dict[str, tuple[int, str]]:
  """Builds the branch there once, then every command. One branch at a time: they share a checkout."""
  host = hosts.oracle()
  assert host is not None and BRANCH.fullmatch(branch)
  host.put({"ci_host.sh": (hosts.HERE / "ci_host.sh").read_bytes().replace(b"\r\n", b"\n")})
  # the script itself arrives on standard input: without /dev/null a check that reads there, as ffmpeg does, takes the rest of it
  script = [
    f"cd {host.folder}; exec 9>ci.lock; flock -w 5400 9 || {{ echo '@@start build'; echo busy; echo '@@end build 75'; exit; }}",
    f"echo '@@start build'; ./ci_host.sh build {branch} {commit} < /dev/null 2>&1 | tail -40; code=${{PIPESTATUS[0]}}",
    "echo; echo \"@@end build $code\"; [ $code = 0 ] || exit 0",
    f"[ \"$(sudo cat ci/rootfs/openpilot/.built)\" = {commit} ] || {{ echo '@@start build'; echo built another commit; echo '@@end build 1'; exit 0; }}",
  ]
  for name, command in commands.items():
    script.append(
      f"echo '@@start {name}'; ./ci_host.sh run bash -c {shlex.quote(command)} < /dev/null > .out 2>&1; "
      + f"code=$?; tail -c 60000 .out; echo; echo \"@@end {name} $code\""
    )
  text = host.run("bash -s", "\n".join(script).encode(), timeout=TIMEOUT["oracle"], check=False)
  found = {m[1]: (int(m[3]), m[2]) for m in re.finditer(r"@@start (\S+)\n(.*?)\n@@end \1 (\d+)", text, re.S)}
  build = found.pop("build", (1, text[-3000:]))
  if build[0] == 75:  # nothing about this branch
    raise hosts.Unreachable("the server is busy with another run")
  return found if build[0] == 0 else dict.fromkeys(commands, (1, "the build failed\n" + build[1]))


SIGNS = re.compile(
  r"^(FAILED.*|(?:FAIL|ERROR): .*|\w*(?:Error|Exception)\b.*|.*: error: .*|.*\.py:\d+:\d+: [A-Z]+\d+ .*|the build failed|timeout|DIFFERENT FROM UPSTREAM.*)$",
  re.M,
)


def signature(output: str) -> list[str]:
  """What a failure is about, without what changes from run to run, so that two of them can be compared."""
  return sorted({re.sub(r"0x[0-9a-f]+|\d+", "#", m[1].strip())[:160] for m in SIGNS.finditer(output)})[:20]


def triage(output: str, before: list[str] | None) -> dict:
  signs = signature(output)
  return {"signs": signs, "new": signs if before is None else [s for s in signs if s not in before], "compared": before is not None}


def run(cwd: Path = hosts.REPO, only: list[str] | None = None, say=print) -> dict:
  checks, files = matrix(), changed(cwd)
  branch, commit = git("branch", "--show-current", cwd=cwd), git("rev-parse", "HEAD", cwd=cwd)
  folder = EVIDENCE / branch.replace("/", "_") / commit[:12]
  folder.mkdir(parents=True, exist_ok=True)
  results: dict[str, dict] = {}
  remote = {}
  outputs: dict[str, tuple[int, str]] = {}
  for name, hit in chosen(files, checks).items():
    if only and name not in only:
      continue
    if why := why_waiting(checks[name], cwd):
      results[name] = {"state": "waiting", "why": why}
    elif checks[name]["where"] == "oracle":
      remote[name] = checks[name]["command"]
    else:
      start = time.monotonic()
      outputs[name] = run_here(checks[name], hit, cwd)
      results[name] = {"seconds": round(time.monotonic() - start)}
  if remote:
    try:
      outputs |= run_oracle(remote, branch, commit)
    except (hosts.Unreachable, RuntimeError) as e:
      results |= {name: {"state": "waiting", "why": str(e)} for name in remote if name not in outputs}
    results |= {name: {"state": "waiting", "why": "no result came back"} for name in remote if name not in outputs and name not in results}
  for name, (code, output) in outputs.items():
    (folder / f"{name}.log").write_text(output, encoding="utf-8")
    results[name] = results.get(name, {}) | {"state": "passed" if code == 0 else "failed"}
    if code:
      results[name] |= triage(output, known_failures(name))
  report = {
    "branch": branch,
    "commit": commit,
    "dirty": bool(git("status", "--porcelain", cwd=cwd)),
    "at": time.time(),  # noqa: TID251 - a date
    "checks": results,
    "ready": bool(results) and not only and all(r["state"] == "passed" for r in results.values()),
  }
  (folder / "result.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
  for name, r in sorted(results.items()):
    say(f"{r['state']:8}{name}" + (f": {r['why']}" if "why" in r else "") + (f": {'; '.join(r['new'][:4]) or 'nothing new'}" if r["state"] == "failed" else ""))
  say(f"{'ready for a person to decide' if report['ready'] else 'not ready'}. Evidence: {folder}")
  return report


def known_failures(name: str) -> list[str] | None:
  """What the same check said about whiskerspilot itself, if it ran there."""
  for path in sorted((EVIDENCE / "whiskerspilot").glob("*/result.json"), key=lambda p: p.stat().st_mtime, reverse=True):
    result = json.loads(path.read_text(encoding="utf-8"))["checks"].get(name)
    if result and result["state"] != "waiting":
      return result.get("signs", [])
  return None


# *** nothing private in a public repository ***

VIN = re.compile(r"\b(?=[A-HJ-NPR-Z0-9]*\d)(?=[A-HJ-NPR-Z0-9]*[A-HJ-NPR-Z])[A-HJ-NPR-Z0-9]{17}\b")
IMEI = re.compile(r"\b(?:35|86|01)\d{13}\b")
NUMBER = re.compile(r"-?\d{1,3}\.\d{2,}")


def private_lines(lines: list[str], regions: list[tuple[float, float]], words: list[str]) -> list[str]:
  """Why a line must not be published. Never quotes what it found."""
  found = []
  for i, line in enumerate(lines, 1):
    numbers = [float(x) for x in NUMBER.findall(line)]
    if any(abs(a - lat) < 0.5 and abs(b - lon) < 0.5 for lat, lon in regions for a in numbers for b in numbers):
      found.append(f"added line {i}: a position near your drives")
    if VIN.search(line) or IMEI.search(line):
      found.append(f"added line {i}: looks like a VIN or an IMEI")
    if any(re.search(rf"\b{re.escape(word)}\b", line, re.I) for word in words):
      found.append(f"added line {i}: the name of a place or a driver")
  return found


def guard(cwd: Path = hosts.REPO) -> list[str]:
  added = [
    line[1:] for line in git("diff", git("merge-base", BASE, "HEAD", cwd=cwd), cwd=cwd).splitlines() if line.startswith("+") and not line.startswith("+++")
  ]
  for name in git("ls-files", "--others", "--exclude-standard", cwd=cwd).splitlines():
    added += (cwd / name).read_text(encoding="utf-8", errors="replace").splitlines()
  regions, words = [], []
  if (hosts.HOME / "drives.db").is_file():
    db = store.connect(read_only=True)
    regions = sorted({(round(p[0], 1), round(p[1], 1)) for (line,) in db.execute("select line from trips") for p in json.loads(line)})
    words = [n for (n,) in db.execute("select name from names union select driver from labels") if n and len(n) > 4]
  return private_lines(added, regions, words)
