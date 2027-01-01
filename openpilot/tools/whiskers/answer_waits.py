#!/usr/bin/env python3
"""Why did the power steering let go of the angle? How long panda's 0 waited after each real 0x366, from a recorded drive:
  answer_waits.py RLOG... (in order)   or   answer_waits.py --result FILE (WhiskersSpasResult)
What is counted and what isn't: whiskers/answer_wait.py"""
import argparse
import json
import math

from openpilot.whiskers.answer_wait import WAITED, AnswerWait


def chance(rates: list[float], hits: int) -> float:
  """that so many or more of these happen, each by its own rate"""
  p = [1.0]
  for r in rates:
    p = [(p[i] if i < len(p) else 0.0) * (1 - r) + (p[i - 1] * r if i else 0.0) for i in range(len(p) + 1)]
  return sum(p[hits:])


def verdict(spells: list[dict]) -> str:
  """Did it leave after answers that had waited, more often than by chance? By the last two answers of each spell that it ended by itself"""
  left = [s for s in spells if "to" in s and not s["canceled"] and s["answers"]]
  if not left:
    return "The power steering never let go by itself."
  hits = sum(any(w is None or w > WAITED for w in s["last"][-2:]) for s in left)
  rates = [1 - (1 - min(1.0, (s["waited"] + s["none"]) / (s["answers"] + s["none"]))) ** min(2, len(s["last"])) for s in left]
  p = chance(rates, hits)
  text = f"It let go by itself {len(left)} times, {hits} of them right after an answer that had waited. By chance that many or more: {p:.1%}."
  if p < 0.02:
    return text + " That points to the real speed being heard (guess a)."
  if math.prod(1 - r for r in rates) > 0.5 and hits == 0:
    return text + " Waiting is not why: the wheels' speed (guess b), or the time on the bus that isn't measured."
  return text + " That doesn't tell the two guesses apart."


def from_rlogs(paths: list[str]) -> list[dict]:
  from openpilot.tools.lib.logreader import LogReader
  waits, start = AnswerWait(), None
  for path in paths:
    for m in LogReader(path):
      if m.which() == "can":
        start = m.logMonoTime if start is None else start
        waits.see([(c.address, c.dat, c.src) for c in m.can], (m.logMonoTime - start) / 1e9)
  return waits.result()


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("rlogs", nargs="*")
  parser.add_argument("--result")
  args = parser.parse_args()
  if args.result:
    with open(args.result) as f:
      spells = json.load(f).get("zeroWaits") or []
  else:
    spells = from_rlogs(args.rlogs)
  for s in spells:
    print(json.dumps(s))
  print(verdict(spells))


if __name__ == "__main__":
  main()
