"""Many runs at once, each with settings of its own, and one that breaks doesn't stop the others."""
from __future__ import annotations

import multiprocessing
import sys
import traceback
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from openpilot.tools.whiskers.worldsim.scenario import Scenario

_state: dict[str, Any] = {}


@contextmanager
def isolated():
  """A Params folder that is gone afterwards: never this computer's own settings."""
  from openpilot.common.prefix import OpenpilotPrefix
  with OpenpilotPrefix(shared_download_cache=True):
    yield


def _work(scenario: Scenario, options) -> dict:
  from openpilot.tools.whiskers.worldsim import runner
  from openpilot.tools.whiskers.worldsim.space import cv2
  from openpilot.tools.whiskers.worldsim.stack import load_model
  if cv2 is not None:
    cv2.setNumThreads(1)
  if _state.get("model_name") != options.model:
    _state["model_name"], _state["model"] = options.model, load_model(options.model, options.threads, options.device)
  try:
    with isolated():
      return runner.run(scenario, _state["model"], options).result
  except Exception as e:
    traceback.print_exc()
    broken = {"schema": "whiskers-sim/1", "name": scenario.name, "verdict": "doubtful", "why": [f"didn't run: {e}"], "metrics": {}, "events": [],
              "scenario": runner.described(scenario), "broken": True}
    return broken


def run_all(scenarios: list[Scenario], options, jobs: int = 1, say=print) -> list[dict]:
  """The results, in the scenarios' order."""
  results: dict[int, dict] = {}

  def done(i: int, r: dict) -> None:
    results[i] = r
    if say is not None:
      say(line(r))
      sys.stdout.flush()
  if jobs <= 1 or len(scenarios) == 1:
    for i, s in enumerate(scenarios):
      done(i, _work(s, options))
  else:
    with ProcessPoolExecutor(jobs, mp_context=multiprocessing.get_context("spawn")) as pool:
      waiting = {pool.submit(_work, s, options): i for i, s in enumerate(scenarios)}
      for future in as_completed(waiting):
        done(waiting[future], future.result())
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
  with ProcessPoolExecutor(max(jobs, 1), mp_context=multiprocessing.get_context("spawn")) as pool:
    for problem in pool.map(_read, minutes, chunksize=2):
      if problem:
        print(f"left out {problem}")


def line(r: dict) -> str:
  m = r["metrics"]
  extra = []
  if m.get("closest_m") is not None:
    extra.append(f"closest {m['closest_m']:.1f} m")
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
