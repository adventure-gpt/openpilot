"""Looks for what would bother the driver before the driver does: `pipeline hunt drives | settings | start | collect | report`.

drives   what the screen and the speaker said in the newest drives, and which of it is a nag: the same thing at every start, or again and again.
         And how many of the screen's frames came late.
settings which features have been driven with by now, although Settings still calls them new.
start    the next simulations of hunt.toml on GitHub, for the version in the car and the next one, with the settings that the car has. At most two at once.
collect  fetches what is finished.
report   what got worse from the car's version to the next one, and what passed but wouldn't feel good. A simulator's "pass" only means that nothing was hit.

The list of runs, the results and FINDINGS.md are in whiskers-lab/pipeline/hunt, outside the repository. Nothing here changes a branch or installs anything.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
import tomllib
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path

from openpilot.tools.whiskers.pipeline import archive, hosts
from openpilot.tools.whiskers.pipeline.archive import read, write
from openpilot.whiskers import features

HOME = hosts.HOME / "hunt"
LEDGER = HOME / "runs.json"
LIST = Path(__file__).with_name("hunt.toml")
FORK = "adventure-gpt/openpilot"
SIMULATOR = "whiskerspilot-pipeline"  # the branch whose simulator drives them all, or a difference could be the simulator's
FILES = ("openpilot/tools/whiskers/worldsim", "openpilot/tools/whiskers/lab/driver.py")  # what whiskers-ci.yml takes from there
AT_ONCE = 2
SHARES = (1, 2, 3)
GIVE_UP = 4 * 3600.0  # s
STALE = 900.0  # s, longer than any start or collect takes

# what a passenger notices although nothing was hit. (what to say, the metric, from where on, whether more is worse)
FEEL = (
  ("nods at the end of the stop", "left_at_stop", 1.0, True),  # m/s^2. The operator's own stops: 0.94 in the middle
  ("uneven", "jerk_95", 1.5, True),  # m/s^3
  ("brakes hard", "hardest_brake", 3.0, True),  # m/s^2
  ("fast through the bend", "side_accel_most", 2.5, True),
  ("close to the line", "line_least_m", 0.25, False),
)
CHANGES_LANE = ("lane change", "starts at the line")  # there the line is crossed, or close, by design

ORDINARY = {  # said because the driver did something, or on the screen only
  "steerOverride", "gasPressedOverride", "buttonEnable", "pedalPressed", "buttonCancel", "reverseGear", "preLaneChangeLeft", "preLaneChangeRight",
  "laneChange", "personalityChanged", "userBookmark", "preEnableStandstill", "startupMaster", "startup", "calibrationIncomplete",
}  # fmt: skip
START = 90.0  # s that count as the start of a drive
LATE_FRAME = 60.0  # ms. At 20 pictures a second one is 50 ms, a late one 67
DRIVEN = 25.0  # km with WhiskersPilot driving
MOVED = 0.1    # km. Less is a check in the driveway, not a drive

# The simulator starts from a version's defaults, as on a new device. On 2026-12-30 the car had 27 other settings, and all that had been compared until then
# was a car that nobody drives. So whatever the car has and a version's defaults don't is passed on.
OF_THE_DRIVING = (features.Place.DRIVING, features.Place.ALERTS)  # these tabs in Settings
ALSO = ("WhiskersIgnoreRadarPoints", "WhiskersLaneEnds", "WhiskersLimitPress", "WhiskersAutoSetSpeed", "WhiskersLimitOver", "WhiskersSignalAtStop",
        "WhiskersLimoStop", "WhiskersLowSpeedTorqueRate")  # not in this branch's list yet
IN_THE_CAR = "car-settings.json"
# The car's own radar, as untidy as it is. It has a standing car first from 62 to 164 m on, by chance: no --radar here, which would cut the good half off (at
# 65 mph the end of a queue was hit at 22 mph with 110 m, at 4 mph without that)
RADAR = "--real-radar"


def batches() -> list[dict]:
  return tomllib.loads(LIST.read_text(encoding="utf-8"))["batch"]


def candidates() -> list[str]:
  return tomllib.loads(LIST.read_text(encoding="utf-8"))["next"]


def run(*command: str, timeout: float = 60) -> str:
  done = subprocess.run(command, cwd=hosts.REPO, capture_output=True, text=True, encoding="utf-8", timeout=timeout, creationflags=hosts.NO_WINDOW)
  if done.returncode:
    raise RuntimeError(f"{' '.join(command[:3])}: {done.stderr.strip()[-300:]}")
  return done.stdout.strip()

INSTALLED = "whiskerspilot-release"  # to be moved to what is on the 3X after each install. The newest drive may be older, or newer if that was forgotten


def versions(db) -> dict[str, str]:
  """The version in the car, and the one that comes next."""
  run("git", "fetch", "-q", "origin")
  row = db.execute("select version from drives where version != '' order by drive desc limit 1").fetchone()
  known = []
  for ref in (f"origin/{INSTALLED}", row[0] if row else ""):
    try:
      commit = run("git", "rev-parse", f"{ref}^{{commit}}") if ref else ""
      known += [(int(run("git", "log", "-1", "--format=%ct", commit)), commit)] if commit else []
    except RuntimeError:
      continue
  found = {"car": max(known, key=lambda k: k[0])[1]} if known else {}  # the branch was forgotten for five installs on 2026-12-31
  for branch in candidates():
    try:
      head = run("git", "rev-parse", f"origin/{branch}^{{commit}}")
    except RuntimeError:
      continue
    try:
      if "car" in found:
        run("git", "merge-base", "--is-ancestor", head, found["car"])
        continue  # already in the car
    except RuntimeError:
      pass
    return found | {"next": head}
  return found


def car_settings() -> dict[str, str]:
  """The settings about driving as the car has them: read while it is parked, otherwise as they were then. Nothing private is among them."""
  kept = HOME / IN_THE_CAR
  host = hosts.threex()
  if host is not None:
    names = " ".join(sorted({f.param for f in features.FEATURES if f.place in OF_THE_DRIVING} | set(ALSO)))
    try:
      said = host.run('cd /data/params/d && [ "$(cat IsOffroad)" = 1 ] && ' +
                      f'for k in {names}; do [ -f $k ] && printf "%s=%s\n" $k "$(cat $k)"; done; true', timeout=30)
      found = dict(line.split("=", 1) for line in said.splitlines() if "=" in line)
      if found:
        write(kept, found)
    except (hosts.Unreachable, RuntimeError):
      pass
  return read(kept, {})


KEY = re.compile(r'\{"(\w+)",\s*\{[^,]*,\s*\w+(?:,\s*"([^"]*)")?\s*\}\}')


def differing(commit: str, car: dict[str, str]) -> str:
  """The words for the simulator that make this version drive with the car's settings. One that the version doesn't know is left out."""
  if not car:
    return ""
  try:
    known = dict(KEY.findall(run("git", "show", f"{commit}:openpilot/common/params_keys.h")))
  except RuntimeError:
    return ""
  return " ".join(f"--set {name}={value}" for name, value in sorted(car.items()) if name in known and value != known[name] and re.fullmatch(r"[\w.-]+", value))


def words(batch: dict, commit: str, car: dict[str, str]) -> str:
  """What this batch is with the car's settings, and with its radar unless the batch is about the radar."""
  radar = RADAR if car and car.get("WhiskersIgnoreRadarPoints", "0") != "1" and "radar" not in batch["sim"] else ""
  return " ".join(w for w in (batch["sim"], radar, differing(commit, car)) if w)


# WhiskersSim draws the road, says itself what mapinfod would say, and has no screen
NOT_IN_THE_SIMULATOR = re.compile("|".join((
  r"docs/", r"[^/]*\.md$", r"openpilot/selfdrive/ui/", r"openpilot/(.*/)?tests/",
  r"openpilot/selfdrive/navigation/(navd|mapinfod|road_ahead|map_details|destinations|unfinished_trip)\.py$")))


def twin(commit: str, ledger: list[dict]) -> str:
  """The commit that was driven already and drives the same, as after taking a version back or a change to the screen. Otherwise the commit itself."""
  def files(c: str) -> str:
    try:
      return "\n".join(line for line in run("git", "ls-tree", "-r", c).splitlines() if not NOT_IN_THE_SIMULATOR.match(line.partition("\t")[2]))
    except RuntimeError:  # not here, or no longer
      return c
  mine = files(commit)
  return next((c for c in dict.fromkeys(r["commit"] for r in ledger) if files(c) == mine), commit)


def simulator() -> str:
  """Changes with the simulator's own files. On 2026-12-31 its car learned to pull like the real one and its rules got stricter, and the runs from before
  would have been compared with the next version's."""
  return hashlib.sha256(run("git", "ls-tree", f"origin/{SIMULATOR}", *FILES).encode()).hexdigest()[:8]


def due(ledger: list[dict], wanted: dict[str, str], todo: list[dict], car: dict[str, str], drives_them: str = "") -> list[tuple[dict, str, str]]:
  """(batch, commit, its words) that nobody has driven yet, batch by batch, so that a comparison is complete as early as possible.
  Versions are only compared in one simulator, so one that is driven anew takes the other with it. Alone, a run from any simulator counts: on 2026-12-31
  the car's version drove the first two batches three times in five hours, and the ones at night and in snow waited."""
  marks: dict[tuple, set[str]] = defaultdict(set)
  for r in ledger:
    if r["state"] != "failed" or r.get("tries", 1) >= 2:
      marks[r["batch"], r["sim"], r["commit"]].add(r.get("simulator", ""))
  todo_now = []
  for b in todo:
    versions_of = [(c, words(b, c, car)) for c in dict.fromkeys(wanted.values())]
    there = [marks[b["name"], sim, c] for c, sim in versions_of]
    if there and not set.intersection(*there):
      todo_now += [(b, c, sim) for (c, sim), driven_in in zip(versions_of, there, strict=True) if drives_them not in driven_in]
  return todo_now


@contextmanager
def alone():
  """One at a time. Two that started the same run within a second had GitHub cancel the first, and each wrote its own list."""
  HOME.mkdir(parents=True, exist_ok=True)
  lock = HOME / "lock"
  try:
    if time.time() - lock.stat().st_mtime > STALE:  # noqa: TID251 - the file's time is the clock's
      lock.unlink()  # left by one that was ended
  except OSError:
    pass
  try:
    os.close(os.open(lock, os.O_CREAT | os.O_EXCL))
  except OSError:
    yield False
    return
  try:
    yield True
  finally:
    lock.unlink(missing_ok=True)


def start(db, say=print, most: int = AT_ONCE) -> int:
  with alone() as free:
    if free:
      return _start(db, say, most)
  say("somebody else is at it")
  return 0


def _start(db, say, most: int) -> int:
  ledger = read(LEDGER, [])
  free = most - sum(r["state"] == "running" for r in ledger)
  if free <= 0:
    say("enough is running already")
    return 0
  car = car_settings()
  wanted = {which: twin(c, ledger) for which, c in versions(db).items()}  # fetches
  drives_them = simulator()
  going = due(ledger, wanted, batches(), car, drives_them)
  for batch, commit, sim in going[:free]:
    url = run("gh", "workflow", "run", "whiskers-ci.yml", "-R", FORK, "--ref", SIMULATOR, "-f", f"worldsim={sim}", "-f", f"worldsim_ref={commit}",
              "-f", "lint=false", "-f", "tests=test_worldsim")
    number = re.search(r"/runs/(\d+)", url)
    if number is None:
      raise RuntimeError(f"GitHub didn't say which run it is: {url[:200]}")
    tries = 1 + sum((r["batch"], r["commit"], r["sim"], r.get("simulator", "")) == (batch["name"], commit, sim, drives_them) for r in ledger)
    ledger.append({"batch": batch["name"], "sim": sim, "commit": commit, "run": int(number[1]), "state": "running", "began": time.time(),  # noqa: TID251
                   "tries": tries, "as_the_car": bool(car), "simulator": drives_them})
    write(LEDGER, ledger)
    say(f"started: {batch['name']} with {commit[:9]}, run {number[1]}")
  if not going:
    say("everything in hunt.toml has been driven with these versions")
  return min(free, len(going))


def folder(entry: dict) -> Path:
  mark = "-" + hashlib.sha256(entry["sim"].encode()).hexdigest()[:6] if entry.get("as_the_car") else ""
  mark += "-" + entry["simulator"] if entry.get("simulator") else ""
  return HOME / "results" / entry["batch"] / (entry["commit"][:9] + mark)


def collect(say=print) -> list[dict]:
  """The runs that are finished now. One without results counts as failed, and is tried once more."""
  with alone() as free:
    if free:
      return _collect(say)
  say("somebody else is at it")
  return []


def _collect(say) -> list[dict]:
  ledger, finished = read(LEDGER, []), []
  for entry in ledger:
    if entry["state"] != "running":
      continue
    try:
      seen = json.loads(run("gh", "run", "view", str(entry["run"]), "-R", FORK, "--json", "status,conclusion"))
      if seen["status"] != "completed":
        if time.time() - entry["began"] > GIVE_UP:  # noqa: TID251
          entry["state"] = "failed"
        continue
      into = folder(entry)
      for share in SHARES:
        if not (into / f"worldsim-{share}" / "results.json").is_file():
          run("gh", "run", "download", str(entry["run"]), "-R", FORK, "-n", f"worldsim-{share}", "-D", str(into / f"worldsim-{share}"), timeout=300)
      entry["state"] = "done"
      finished.append(entry)
    except (RuntimeError, subprocess.TimeoutExpired) as e:
      say(f"{entry['batch']} {entry['commit'][:9]}: {e}")
      if "no artifact" in str(e) or "no valid artifacts" in str(e):
        entry["state"] = "failed"
  write(LEDGER, ledger)
  for entry in finished:
    say(f"finished: {entry['batch']} with {entry['commit'][:9]}, {len(results(folder(entry)))} drives")
  return finished


def left_at_stop(trace: Path) -> float | None:
  """m/s^2 of braking that were left just before the car stood, which is what makes heads nod. None if it never stopped. The largest jerk of a run is
  this too, but it depends on the simulator's step."""
  import numpy as np
  with np.load(trace, allow_pickle=True) as z:
    t, v, a = z["t"], z["v"], z["a"]
  stands = np.flatnonzero((v[1:] < 0.1) & (v[:-1] >= 0.1)) + 1
  if not len(stands):
    return None
  before = (t >= t[stands[0]] - 0.6) & (t < t[stands[0]] - 0.05)
  return round(float(-a[before].mean()), 2) if before.any() else None


def results(where: Path) -> dict[str, dict]:
  found = {}
  for path in sorted(where.glob("*/results.json")):
    for r in json.loads(path.read_text(encoding="utf-8"))["runs"]:
      trace = path.parent / (r.get("trace") or "none")
      if trace.is_file():
        r["metrics"]["left_at_stop"] = left_at_stop(trace)
      found[r["name"]] = r
  return found


def feel(drive: dict) -> list[str]:
  """What a passenger would have noticed."""
  notes = []
  for words, metric, limit, more in FEEL:
    value = drive["metrics"].get(metric)
    if value is None or (metric == "line_least_m" and drive["name"].startswith(CHANGES_LANE)):
      continue
    if value > limit if more else value < limit:
      notes.append(f"{words} ({value:g})")
  return notes


def judge(car: dict[str, dict], following: dict[str, dict]) -> dict[str, list[str]]:
  """By how much it matters: what the next version makes worse, what both do badly, and what it mends."""
  order = {"fail": 0, "doubtful": 1, "pass": 2}
  said: dict[str, list[str]] = {"worse": [], "both": [], "better": []}
  for name, now in sorted(car.items()):
    then = following.get(name)
    if then is None or "broken" in (now["verdict"], then["verdict"]):
      continue
    step = order[then["verdict"]] - order[now["verdict"]]
    before, after = feel(now), feel(then)
    what = "; ".join([*(then["why"] if then["verdict"] == "fail" else []), *after])
    if step < 0 or (step == 0 and len(after) > len(before)):
      said["worse"].append(f"{name}: {what}")
    elif step > 0 or len(after) < len(before):
      said["better"].append(f"{name}: was {'; '.join([*(now['why'] if now['verdict'] == 'fail' else []), *before])}")
    elif what:
      said["both"].append(f"{name}: {what}")
  return said


def report(say=print) -> None:
  done: dict[str, list[dict]] = defaultdict(list)
  for entry in read(LEDGER, []):
    if entry["state"] == "done":
      done[entry["batch"]].append(entry)
  for name, entries in done.items():
    # never one with the car's settings against one without, nor two simulators against each other
    entries = [e for e in entries if all(e.get(k) == entries[-1].get(k) for k in ("as_the_car", "simulator"))]
    one, two = entries[-2:] if len(entries) > 1 else (entries[-1], entries[-1])
    a, b = results(folder(one)), results(folder(two))
    say(f"\n{name}: {one['commit'][:9]}" + (f" against {two['commit'][:9]}" if one is not two else " alone") + f", {len(b)} drives")
    for title, lines in judge(a, b).items():
      for line in lines:
        say(f"  {title:6} {line}")


def nags(db, since: str = "") -> list[tuple[str, int, int, int]]:
  """(what was said, in how many drives, how often, how often at a start), the most frequent first. Only from drives after this one."""
  said: dict[str, list[tuple[str, float]]] = defaultdict(list)
  for drive, minute, second, facts in db.execute("select drive, minute, second, facts from events where kind='alert' and drive > ?", (since,)):
    kind = json.loads(facts).get("text", "")
    if kind and kind.split("/")[0] not in ORDINARY:
      said[kind].append((drive, minute * 60 + (second or 0)))
  return sorted(((kind, len({d for d, _ in at}), len(at), sum(t < START for _, t in at)) for kind, at in said.items()), key=lambda v: (-v[1], -v[2]))


def driven_with(db) -> dict[str, float]:
  """km that WhiskersPilot drove with each feature on, whatever its choice was."""
  km: dict[str, float] = defaultdict(float)
  for param, value, distance in db.execute("select name, value, engaged_km from settings join drives using(drive) where engaged_km > 0"):
    if param in features.BY_PARAM and value not in ("False", "0", ""):
      km[param] += distance
  return dict(km)


def settings(db, say=print) -> list[str]:
  km = driven_with(db)
  ready = [f.param for f in features.FEATURES if f.untried and not f.waits_for and km.get(f.param, 0) >= DRIVEN]
  for param in ready:
    say(f"{features.BY_PARAM[param].title}: on for {km[param]:.0f} km. Set untried=False for {param} in whiskers/features.py if the logs show it at work")
  if ready:  # on 2026-12-30, 34 had been on for 25 km or more, and the logs showed 5 of them at work
    say("On isn't at work: whiskersSpeedPlan.slowedBy, whiskersRoadSigns.looking and the like say which of them did something")
  if not ready:
    say("Settings says it right")
  return ready


def screen(folder: Path, most: int = 6) -> dict | None:
  """How smooth the 3X's screen was, from a few minutes of a drive in the archive. A frame that needs too long comes 17 ms late, which looks jerky."""
  import numpy as np

  from openpilot.tools.whiskers.pipeline import signals
  minutes = {int(p.parent.name): p for p in folder.glob("files/*/rlog*") if p.parent.name.isdigit() and not p.name.endswith((".partial", ".lock"))}
  numbers = sorted(minutes)[1:] or sorted(minutes)  # the first has the start
  schema, late, work = signals.load_schema(), {}, []
  for k in sorted({numbers[i * len(numbers) // most] for i in range(most)}) if numbers else []:
    try:
      frames = [(m.uiDebug.frameTimeMillis, m.uiDebug.cpuTimeMillis) for m in schema.Event.read_multiple_bytes(signals.decompress(minutes[k])[0])
                if m.which() == "uiDebug"]
    except Exception:  # cut off: the next one
      continue
    if len(frames) > 100:
      late[k] = round(100 * float(np.mean([f[0] > LATE_FRAME for f in frames])), 1)
      work.append(float(np.median([f[1] for f in frames])))
  if not late:
    return None
  return {"late": round(sum(late.values()) / len(late), 1), "worst": max(late, key=late.__getitem__), "minutes": late,
          "work": round(sum(work) / len(work), 1)}


def drives(db, say=print) -> None:
  HOME.mkdir(parents=True, exist_ok=True)
  before = read(HOME / "seen.json", {})
  known, waiting = before.get("drive", ""), set(before.get("parked", []))
  newest = (db.execute("select max(drive) from drives").fetchone() or ("",))[0] or ""
  new = [(name, km or 0.0) for name, km in db.execute("select drive, km from drives order by drive") if name > known or name in waiting]
  fresh = [name[:8] for name, km in new if km >= MOVED]
  parked = [name for name, km in new if km < MOVED]  # asked about again: the minutes in which it drives off may still be on their way
  say(f"new drives: {', '.join(fresh) or 'none'}")
  # every session asks here, and only the first hears of a drive: on 2026-12-31 the others took "none" for a day without driving
  if not fresh and (last := db.execute("select drive, km from drives where km >= ? order by drive desc limit 1", (MOVED,)).fetchone()):
    say(f"  since somebody last asked. The last that moved: {last[0][:8]}, {last[1]:.1f} km")
  if still := [name[:8] for name in parked if name > known]:
    say(f"  only parked so far: {', '.join(still)}")
  for kind, count, times, early in nags(db, min(known, fresh[0])) if fresh else []:
    say(f"  {kind}: {times} times in {count} of them" + (f", {early} at the start" if early else ""))
  seen = read(HOME / "screen.json", {})
  try:
    folders = {name: next(archive.root().glob(f"{name}--*"), None) for name in fresh}
  except archive.NotReady as e:
    folders = {}
    say(f"  the screen wasn't looked at: {e}")
  for name, folder in folders.items():
    if folder is not None and (found := screen(folder)):
      seen[name] = found
      worst = found["worst"]
      say(f"  screen in {name}: {found['late']:g} % of the frames late, {found['minutes'][worst]:g} % in minute {worst}, {found['work']:g} ms of work each")
  write(HOME / "screen.json", seen)
  write(HOME / "seen.json", {"drive": newest, "parked": parked[-20:]})
