#!/usr/bin/env python3
"""Check model switching in the real modeld process on recorded frames: "auto" with a route that is already running.

Engaged: modeld must keep the stock model and report the k-model as pending. Disengaged: it must switch, once, and
report route-conditioned driving only after that.
"""
import dataclasses
import sys

from openpilot.selfdrive.test.process_replay.process_replay import get_process_config, replay_process
from openpilot.tools.whiskers.knav_probe import MapServer, load, modeld_logs, nav_messages
from openpilot.tools.whiskers.synthetic_map import straight_frame

FRAMES = 60


def run(lr, frs, engaged: bool):
  server = MapServer(straight_frame())
  base = get_process_config("modeld")
  cfg = dataclasses.replace(base, pubs=base.pubs + ["navInstruction"], subs=base.subs + ["whiskersModelState"], config_callback=server.config_callback)
  logs = modeld_logs(lr, FRAMES)
  logs = sorted(logs + nav_messages(logs, "turn", "right", 400.), key=lambda m: m.logMonoTime)
  out = []
  for m in logs:
    if m.which() == "carControl":
      m = m.as_builder()
      m.carControl.enabled = engaged
      m = m.as_reader()
    out.append(m)
  try:
    msgs = replay_process(cfg, out, frs, custom_params={"WhiskersDrivingModel": "auto"}, disable_progress=True)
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
  ok = (all(s[0] == "stock" and not s[2] and s[3] == 0 for s in engaged) and engaged[-1][1] == "knav" and
        # one switch counted means it started on the stock model; the first status can come after the switch on a slow PC
        disengaged[-1][0] == "knav" and disengaged[-1][2] and disengaged[-1][3] == 1 and n == m == FRAMES)
  print("PASS" if ok else "FAIL")
  return 0 if ok else 1


if __name__ == "__main__":
  sys.exit(main())
