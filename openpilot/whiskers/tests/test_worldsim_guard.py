#!/usr/bin/env python3
"""guard.py: WhiskersSim's job in CI goes red on what is new, and stays green on what is known."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from openpilot.tools.whiskers.worldsim import guard


def run(name, verdict="pass", why=(), events=(), **metrics):
  return {"name": name, "verdict": verdict, "why": list(why), "events": list(events), "metrics": metrics}


HIT = run("stopped car", "fail", ["hit suv 170 at 18 mph", "braking fully by 2.8 s would have prevented it, it did from 3.5 s"],
          [{"kind": "collision", "mph": 18.0}])
NEAR = run("cyclist", "fail", ["passed cyclist 80 with 0.5 m to spare at 28 mph"], beside_least_m=0.53)
RUNS = {r["name"]: r for r in (run("quiet"), HIT, NEAR)}


class TestGuard(unittest.TestCase):
  def bad(self, *changed, drop=()):
    runs = copy.deepcopy(RUNS) | {r["name"]: r for r in changed}
    for name in drop:
      del runs[name]
    return guard.compare(guard.baseline_of(RUNS, "test"), runs)[0]

  def test_known_failures_stay_green(self):
    self.assertEqual(self.bad(), [])
    # another explanation and another car's name are the same failure
    self.assertEqual(self.bad(run("stopped car", "fail", ["hit suv 90 at 19 mph", "with this car's usual braking nothing could have prevented it"],
                                  [{"kind": "collision", "mph": 19.0}])), [])

  def test_what_goes_red(self):
    for changed in (run("quiet", "fail", ["ran the stop sign at 34 mph"]), run("quiet", "doubtful", ["in doubt: too short"]),
                    run("quiet", "broken", ["didn't run: x"]), run("a new scene", "fail", ["left the road at 3.0 s"]),
                    run("cyclist", "fail", ["passed cyclist 80 with 0.5 m to spare at 28 mph", "left the road at 3.0 s"], beside_least_m=0.53),
                    run("cyclist", "fail", ["passed cyclist 80 with 0.3 m to spare at 28 mph"], beside_least_m=0.3),
                    run("stopped car", "fail", HIT["why"], [{"kind": "collision", "mph": 31.0}])):
      with self.subTest(changed=changed):
        self.assertEqual(len(self.bad(changed)), 1)
    self.assertEqual(len(self.bad(drop=["quiet"])), 1)

  def test_mended_is_only_said(self):
    bad, said = guard.compare(guard.baseline_of(RUNS, "test"), RUNS | {"cyclist": run("cyclist"), "another": run("another")})
    self.assertEqual(bad, [])
    self.assertEqual(len(said), 2)

  def test_the_command(self):
    folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
    (folder / "w1").mkdir()
    results = folder / "w1" / "results.json"
    results.write_text(json.dumps({"runs": list(RUNS.values())}), encoding="utf-8")
    baseline = ["--baseline", str(folder / "baseline.json")]
    self.assertEqual(guard.main([str(folder), *baseline, "--write", "test"]), 0)
    self.assertEqual(guard.main([str(folder), *baseline]), 0)
    results.write_text(json.dumps({"runs": [*RUNS.values(), run("new", "fail", ["x"])]}), encoding="utf-8")
    self.assertEqual(guard.main([str(folder), *baseline]), 1)
    self.assertEqual(guard.main([str(folder / "nothing"), *baseline]), 1)

  def test_the_committed_baseline(self):
    known = json.loads(guard.BASELINE.read_text(encoding="utf-8"))
    self.assertTrue(set(known["known"]) <= set(known["scenes"]))


if __name__ == "__main__":
  unittest.main()
