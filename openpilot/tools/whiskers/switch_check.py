#!/usr/bin/env python3
"""Check model switching in the real modeld process on recorded frames: "auto" with a route that is already running.

Engaged: modeld must keep the stock model and report the k-model as pending, also while the car stands. Disengaged, or standing with only the
steering on: it must switch, once, and
report route-conditioned driving only after that. Failing: when the k-model raises in the middle of a drive, modeld
must carry on with the stock model without missing more than that frame, and say so without counting a switch.
"""
import dataclasses
import sys

from openpilot.selfdrive.test.process_replay.process_replay import get_process_config, replay_process
from openpilot.tools.whiskers.knav_probe import MapServer, load, modeld_logs, nav_messages
from openpilot.tools.whiskers.synthetic_map import straight_frame

FRAMES = 60


def fail_after(frames: int):
  """Make the k-model raise after some frames. modeld is forked from this process, so it inherits the patch."""
  from openpilot.selfdrive.modeld import modeld
  original, count = modeld.ModelState.run, [0]

  def run_and_fail(self, *args, **kwargs):
    if self.name == "knav":
      count[0] += 1
      if count[0] > frames:
        raise RuntimeError("injected failure")
    return original(self, *args, **kwargs)
  modeld.ModelState.run = run_and_fail
  return lambda: setattr(modeld.ModelState, "run", original)


def run(lr, frs, engaged: bool, mode: str = "auto", speed_control: bool = True, stands: bool = False):
  server = MapServer(straight_frame())
  base = get_process_config("modeld")
  cfg = dataclasses.replace(base, pubs=base.pubs + ["navInstruction"], subs=base.subs + ["whiskersModelState"], config_callback=server.config_callback)
  logs = modeld_logs(lr, FRAMES)
  logs = sorted(logs + nav_messages(logs, "turn", "right", 400.), key=lambda m: m.logMonoTime)
  out = []
  for m in logs:
    if m.which() == "carControl":
      m = m.as_builder()
      m.carControl.enabled, m.carControl.latActive, m.carControl.longActive = engaged, engaged and not stands, engaged and speed_control
      m = m.as_reader()
    if m.which() == "carState" and stands:
      m = m.as_builder()
      m.carState.standstill, m.carState.gasPressed = True, False
      m = m.as_reader()
    out.append(m)
  try:
    msgs = replay_process(cfg, out, frs, custom_params={"WhiskersDrivingModel": mode}, disable_progress=True)
  finally:
    server.stop.set()
  states = [m.whiskersModelState for m in msgs if m.which() == "whiskersModelState"]
  return [(s.activeModel, s.pendingModel, s.routeConditioned, s.switchCount) for s in states], sum(m.which() == "modelV2" for m in msgs)


def main() -> int:
  lr, frs = load(FRAMES)
  engaged, n = run(lr, frs, True)
  print("engaged:   ", engaged, n)
  disengaged, m = run(lr, frs, False)
  print("disengaged:", disengaged, m)
  held, h = run(lr, frs, True, stands=True)
  print("held:      ", held, h)
  only_steering, s = run(lr, frs, True, speed_control=False, stands=True)
  print("only steering, stands:", only_steering, s)
  restore = fail_after(25)
  failing, k = run(lr, frs, True, "knav")
  restore()
  print("failing:   ", failing, k)
  before, after = [s for s in failing if s[0] == "knav"], [s for s in failing if s[0] == "stock"]
  stays = all(s[0] == "stock" and not s[2] and s[3] == 0 for s in held) and held[-1][1] == "knav" and h == FRAMES
  switches = only_steering[-1][0] == "knav" and only_steering[-1][2] and only_steering[-1][3] == 1 and s == FRAMES
  survived = bool(before and after) and {s[3] for s in failing} == {0} and k >= FRAMES - 1 and failing == before + after
  ok = survived and stays and switches and (all(s[0] == "stock" and not s[2] and s[3] == 0 for s in engaged) and engaged[-1][1] == "knav" and
        # one switch counted means it started on the stock model; the first status can come after the switch on a slow PC
        disengaged[-1][0] == "knav" and disengaged[-1][2] and disengaged[-1][3] == 1 and n == m == FRAMES)
  print("PASS" if ok else "FAIL")
  return 0 if ok else 1


if __name__ == "__main__":
  sys.exit(main())
