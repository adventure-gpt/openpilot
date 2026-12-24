"""Driving without knowing which version: one of two comfort settings for each drive, and a mark at the end (WhiskersPilot, WhiskersBlindTest).

manager picks before the driving processes start, keeps what the driver's own setting was, and puts it back when the drive ends, or at the next
start if power was lost. The home screen asks for a thumb up or down. The result is only shown after every ten rated drives, so that a changing
count can't give away which one the last drive was, and it says whether the difference could be chance.

Only for comfort. Nothing about safety is ever picked at random, and the logs and the drive's record hold what was really set.
"""
from __future__ import annotations

import math
import secrets
from dataclasses import dataclass

from opendbc.car.structs import car
from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import features

SETTING, STATE = "WhiskersBlindTest", "WhiskersBlindTestState"
BLOCK = 10     # rated drives between two looks at the result
EACH = 3       # of each version, before a comparison says anything
RELAXED = 2    # LongitudinalPersonality: the only one WhiskersLongFollow changes


@dataclass(frozen=True)
class Test:
  param: str
  title: str
  names: tuple[str, str]  # with the setting off, and on


TESTS = {"gap": Test("WhiskersLongFollow", "Following Distance", ("1.45 s", "1.75 s")),
         "stops": Test("WhiskersSmoothStops", "Stops", ("Standard", "Smoother"))}


def state(params: Params) -> dict:
  try:
    found = params.get(STATE)
  except Exception:
    cloudlog.exception("couldn't read the blind comparison")
    return {}
  return found if isinstance(found, dict) else {}


def _save(params: Params, value: dict) -> None:
  params.put(STATE, value, block=True)


def active(params: Params) -> dict | None:
  """The comparison running on this drive."""
  found = state(params).get("active")
  return found if isinstance(found, dict) and found.get("kind") in TESTS and "id" in found else None


def why_not(params: Params, kind: str) -> str:
  """Why the two would feel the same, and there is nothing to compare."""
  data = params.get("CarParamsPersistent")
  if data is None:
    return "The car isn't known yet."
  CP = messaging.log_from_bytes(data, car.CarParams)
  if not CP.openpilotLongitudinalControl:
    return "It needs WhiskersPilot's gas and brake."
  if kind == "gap" and params.get("LongitudinalPersonality", return_default=True) != RELAXED:
    return "The following distance only differs with the Relaxed personality."
  return ""


def start_drive(params: Params, pick=secrets.randbelow) -> None:
  try:
    restore(params)
    value = state(params)
    value.pop("pending", None)  # nobody rated it
    kind = features.value(params, SETTING)
    if kind in TESTS and not why_not(params, kind):
      test, on = TESTS[kind], bool(pick(2))
      value["active"] = {"id": secrets.token_hex(4), "kind": kind, "param": test.param, "saved": params.get(test.param), "value": on}
      _save(params, value)  # first, so that a power cut can't lose what the driver had
      params.put_bool(test.param, on, block=True)
    else:
      _save(params, value)
  except Exception:
    cloudlog.exception("the blind comparison couldn't start")


def spoil(params: Params) -> None:
  """The two didn't differ for part of this drive, as when the personality was changed on the way: it isn't rated."""
  value = state(params)
  if isinstance(value.get("active"), dict) and not value["active"].get("spoiled"):
    value["active"]["spoiled"] = True
    _save(params, value)


def restore(params: Params) -> None:
  """The drive is over: the driver's own setting comes back, and the drive waits for its mark."""
  try:
    value = state(params)
    drive = value.pop("active", None)
    if not isinstance(drive, dict):
      return
    param = drive.get("param")
    if param not in {test.param for test in TESTS.values()}:
      _save(params, value)
      return
    now = params.get(param)
    if now == drive.get("value"):
      if drive.get("saved") is None:
        params.remove(param)
      else:
        params.put_bool(param, bool(drive["saved"]), block=True)
      spoiled = drive.get("spoiled") or (drive.get("kind") == "gap" and params.get("LongitudinalPersonality", return_default=True) != RELAXED)
      if not spoiled:
        value["pending"] = {key: drive.get(key) for key in ("id", "kind", "value")}
    # else it was changed by hand, or never set: it stays, and the drive doesn't count
    _save(params, value)
  except Exception:
    cloudlog.exception("the blind comparison couldn't put the setting back")


def rate(params: Params, good: bool) -> bool:
  value = state(params)
  drive = value.pop("pending", None)
  if not isinstance(drive, dict) or drive.get("kind") not in TESTS:
    return False
  results = value.get("results") if isinstance(value.get("results"), dict) else {}
  results.setdefault(drive["kind"], []).append([bool(drive.get("value")), bool(good)])
  value["results"] = results
  _save(params, value)
  return True


def ratings(params: Params, kind: str) -> list[tuple[bool, bool]]:
  results = state(params).get("results")
  found = results.get(kind, []) if isinstance(results, dict) else []
  return [(bool(r[0]), bool(r[1])) for r in found if isinstance(r, list) and len(r) == 2]


def fisher(good_a: int, a: int, good_b: int, b: int) -> float:
  """The chance of a difference at least this lopsided if the version made none: Fisher's exact test, two-sided."""
  total, good = a + b, good_a + good_b
  def chance(x: int) -> float:
    return math.comb(a, x) * math.comb(b, good - x) / math.comb(total, good)
  seen = chance(good_a)
  return min(1.0, sum(p for x in range(max(0, good - b), min(a, good) + 1) if (p := chance(x)) <= seen * (1 + 1e-9)))


def result(params: Params, kind: str) -> list[str]:
  """What can be said so far, in plain words."""
  found = ratings(params, kind)
  counted = len(found) - len(found) % BLOCK
  if kind not in TESTS:
    return []
  if not counted:
    return [f"{len(found)} of {BLOCK} rated drives before the result shows."]
  test = TESTS[kind]
  groups = [[good for on, good in found[:counted] if on == version] for version in (False, True)]
  lines = [f"Thumbs up after {counted} drives: " + ", ".join(f"{name} {sum(g)} of {len(g)}" for name, g in zip(test.names, groups, strict=True))]
  if min(len(g) for g in groups) < EACH:
    lines.append("Too few drives with one of them to say anything yet.")
  else:
    p = fisher(sum(groups[0]), len(groups[0]), sum(groups[1]), len(groups[1]))
    lines.append(f"That is more than luck usually gives (p = {p:.2f})." if p < 0.05 else
                 f"That can easily be chance (p = {p:.2f}): it doesn't tell them apart.")
  if len(found) > counted:
    lines.append(f"Next look after {counted + BLOCK} rated drives.")
  return lines
