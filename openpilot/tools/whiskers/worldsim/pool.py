"""Many runs at once, each with settings of its own, and one that breaks doesn't stop the others."""
from __future__ import annotations

import ctypes
import multiprocessing
import signal
import sys
import traceback
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from openpilot.tools.whiskers.worldsim.scenario import Scenario

_state: dict[str, Any] = {}
_defaults: dict[str, bytes] = {}


def _with_parent() -> None:
  """A worker ends when the command does, however that ended. Otherwise each would keep its driving model and go on with nobody to take the result."""
  if sys.platform == "linux":
    ctypes.CDLL(None).prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG


@contextmanager
def isolated():
  """A Params folder that is gone afterwards: never this computer's own settings, but this version's defaults, as on a device that was just set up."""
  from openpilot.common.params import Params
  from openpilot.common.prefix import OpenpilotPrefix
  with OpenpilotPrefix(shared_download_cache=True):
    params = Params()
    folder = Path(params.get_param_path())
    if not _defaults:  # as manager does. Nothing starts here that would use a cloud or navigation setting
      for key in params.all_keys():
        default = params.get_default_value(key)
        if default is not None:
          params.put(key, default, block=True)
          name = key.decode() if isinstance(key, bytes) else key
          _defaults[name] = (folder / name).read_bytes()
    else:  # a hundred settings, each flushed to the disk, take longer than some runs
      for name, value in _defaults.items():
        (folder / name).write_bytes(value)
    yield


def _work(scenario: Scenario, options) -> dict:
  from openpilot.tools.whiskers.worldsim import runner
  from openpilot.tools.whiskers.worldsim.space import cv2
  from openpilot.tools.whiskers.worldsim.stack import load_model
  if cv2 is not None:
    cv2.setNumThreads(1)
  try:
    name = runner.model_for(scenario, options)
    if name not in _state:  # a suite needs two at most
      _state[name] = load_model(name, options.threads, options.device)
    with isolated():
      return runner.run(scenario, _state[name], options).result
  except Exception as e:
    traceback.print_exc()
    broken = {"schema": "whiskers-sim/1", "name": scenario.name, "verdict": "broken", "why": [f"didn't run: {e}"], "metrics": {}, "events": [],
              "scenario": runner.described(scenario), "again": not isinstance(e, (ValueError, FileNotFoundError))}
    return broken


def run_all(scenarios: list[Scenario], options, jobs: int = 1, say=print) -> list[dict]:
  """The results, in the scenarios' order. What broke for a reason outside the scenario, as a graphics driver that gave up, gets a second try in a
  process of its own: in the old one the driving model stays broken."""
  results: dict[int, dict] = {}

  def done(i: int, r: dict, last: bool) -> None:
    results[i] = r
    if say is not None:
      say(line(r) if last or not r.get("again") else f"once more {r['name']}: {r['why'][0][:120]}")
      sys.stdout.flush()

  def in_processes(which: list[int], last: bool) -> None:
    with ProcessPoolExecutor(min(max(jobs, 1), len(which)), mp_context=multiprocessing.get_context("spawn"), initializer=_with_parent) as pool:
      waiting = {pool.submit(_work, scenarios[i], options): i for i in which}
      for future in as_completed(waiting):
        done(waiting[future], future.result(), last)
  can_try_again = getattr(options, "world_model", None) is None  # that one lives in this process
  if jobs <= 1 or len(scenarios) == 1:
    for i, s in enumerate(scenarios):
      done(i, _work(s, options), not can_try_again)
  else:
    in_processes(list(range(len(scenarios))), False)
  again = [i for i, r in results.items() if r.get("again")]
  if again and can_try_again:
    in_processes(again, True)
  return [results[i] for i in range(len(scenarios))]


def _read(where: tuple) -> str:
  from openpilot.tools.whiskers.worldsim.recorded import folder_of, read_minute
  data, drive, minute, cache = where
  try:
    read_minute(folder_of(data, drive, minute), cache)
    return ""
  except (ValueError, OSError) as e:
    return f"{drive[:8]} minute {minute}: {e}"


def read_logs(data: Path, cache: Path, drive: str, jobs: int) -> None:
  """All logs into the cache, several at once: each takes seconds the first time."""
  from openpilot.tools.whiskers.worldsim.recorded import drives_in
  minutes = [(data, d, m, cache) for d, some in drives_in(data).items() if d.startswith(drive) for m in some]
  with ProcessPoolExecutor(max(jobs, 1), mp_context=multiprocessing.get_context("spawn"), initializer=_with_parent) as pool:
    for problem in pool.map(_read, minutes, chunksize=2):
      if problem:
        print(f"left out {problem}")


def line(r: dict) -> str:
  m = r["metrics"]
  extra = []
  if m.get("closest_m") is not None:
    extra.append(f"closest {m['closest_m']:.1f} m")
  if m.get("beside_least_m") is not None:
    extra.append(f"passes with {m['beside_least_m']:.2f} m")
  if m.get("hardest_brake") is not None and m["hardest_brake"] > 0.5:
    extra.append(f"brakes {m['hardest_brake']:.1f}")
  extra += [f"{s['kind']}: {s['result']}" for s in m.get("stops", [])]
  seen = m.get("seen")
  if seen:
    extra.append(f"seen from {seen['first_m']:.0f} m" if seen["first_m"] is not None else "never seen")
  took = f"  ({r['took_s']['all']:.0f} s)" if "took_s" in r else ""
  return f"{r['verdict']:8} {r['name']:42} {'; '.join([*r['why'], *extra])}{took}"


def cache_of(out: Path) -> Path:
  return out / "cache"
