#!/usr/bin/env python3
"""WhiskersSim's commands. docs/whiskerspilot/WORLD-SIM.md is the guide.

  list                                      the scenarios it comes with
  run "stop sign" "red light"               some of them; --video writes a film of each
  run --speed 45mph --add "car ahead=80 speed=0"                one of your own, on a generated road
  run --drive 00000007 --at 12:20 --add "car ahead=60 speed=0"  the same on a recorded drive
  suite                                     all of them, with a summary and a page
  sweep "stopped car 45 mph" ahead=60,90,120 speed=35mph,45mph  every combination
  edge "stopped car 45 mph" ahead=20..140   the smallest value that passes
  windows                                   good places in the recorded drives to put something in
  events                                    scenarios from what happened on the drives, by the pipeline's list
  check                                     how near the simulator comes to what the car really did
  faster                                    real approaches to standing cars, played at twice the speed
  show FILE.npz                             one run in rows
  report FOLDER                             the page again, also of a suite that several computers shared
  compare A B                               two folders of results, for instance of two branches

Everything runs in openpilot's own environment on Linux. list, show, report and compare also work elsewhere with just Python and numpy.
"""
from __future__ import annotations

import os

for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS"):  # before numpy is loaded: a run is one of several, and shares the computer
  os.environ.setdefault(name, "1")

import argparse
import itertools
import json
import sys
import time
from dataclasses import replace
from pathlib import Path

from openpilot.tools.whiskers.worldsim import scenario as sc

HOME = Path(os.environ.get("WHISKERS_SIM", Path.home() / "whiskers-lab" / "worldsim"))
DRIVES = Path(os.environ.get("WHISKERS_SIM_DATA", HOME / "drives"))


def _runs(p: argparse.ArgumentParser, one: bool = False) -> None:
  p.add_argument("--data", type=Path, default=DRIVES, help="folder with recorded drives, full video and rlogs")
  p.add_argument("--out", type=Path, help=f"where results go (default: a new folder in {HOME / 'runs'})")
  p.add_argument("--model", default="auto", help="auto: the route model while a route is on, as in the car, and the standard one otherwise. " +
                 "Or always one: stock, knav, knav-steer, knav-memory, a path to an ONNX file, or perfect: perfect sight without pictures")
  p.add_argument("--route", action=argparse.BooleanOptionalAction, default=None, help="whether a route is on. Without this only where a drive had one")
  p.add_argument("--sign-network", metavar="FILE",
                 help="another network for the sign camera, if the version has one. For a recorded drive take one that never saw that drive. " +
                 "perfect: recognizes every drawn sign and light, for the code that decides. blind: doesn't look, only the map's stops are known")
  p.add_argument("--device", choices=("auto", "cpu"), default="auto", help="auto uses a graphics card if onnxruntime can")
  p.add_argument("--jobs", type=int, default=1, help="how many runs at once")
  p.add_argument("--threads", type=int, default=2, help="processor threads for the driving model, for each run")
  p.add_argument("--video", action="store_true", help="write a film of each run")
  p.add_argument("--set", action="append", default=[], metavar="Setting=1", help="a WhiskersPilot setting for these runs")
  p.add_argument("--disturb", type=float, help="how much this car differs from the usual one: 1 is the spread seen between cars")
  p.add_argument("--seeds", type=int, default=1, help="how many differently disturbed cars")
  p.add_argument("--radar", nargs="?", type=float, const=sc.RADAR, metavar="METERS",
                 help="the car's radar, or its own camera, reports cars up to this far away, exactly (150 if you don't say)")
  p.add_argument("--real-radar", action="store_const", const=True, help="--radar, but as untidy as the Sonata's: late, noisy, and with bridges and signs")
  p.add_argument("--no-map", dest="map", action="store_false", default=None, help="without a map of the road, as where none was downloaded")
  p.add_argument("--share", metavar="1/3", help="only the first third of the scenarios, for several computers")
  p.add_argument("--world-model", type=Path, metavar="FOLDER", help="dream the pictures with comma's world model (see the guide)")
  if one:
    for name, text in (("drive", "a recorded drive"), ("at", "where in it: minute:second or seconds"), ("road", "straight, curves, ... or 300:0,200:-250"),
                       ("look", "day, dusk, night, fog, snowfall (lines in sight), snowy (the same without flakes) or snow (road covered)"),
                       ("lanes", "ours+oncoming, as 2+0"),
                       ("grip", "m/s^2 that the tires can give: wet 5, packed snow 2.5"),
                       ("cold", "degrees C outside, as the car reports it. Snow without it is driven as on a warm day"),
                       ("wipers", "off, intermittent, low or high"),
                       ("lane-width", "3.6 m if you don't say"),
                       ("shoulder", "m of pavement beside the outer lines, 1.6 if you don't say"), ("speed", "at the start, as 45mph"),
                       ("set-speed", "what cruise control is set to"),
                       ("seconds", "how long"), ("offset", "m to the right of the lane's middle at the start"),
                       ("heading", "degrees to the right at the start"),
                       ("wheel", "recorded: the wheel follows the recorded path"),
                       ("personality", "aggressive, standard or relaxed"), ("name", "what to call it")):
      p.add_argument(f"--{name}", help=text)
    p.add_argument("--add", action="append", metavar="THING", help='what is there, as "car ahead=80 speed=0"')
    p.add_argument("--expect", action="append", help="more to ask for: keeps-speed, changes-lane, gentle, stops-behind")
    p.add_argument("--without", action="store_true", help="run it a second time with nothing added, to see what the added things changed")


OWN = ("drive", "at", "road", "look", "lanes", "lane_width", "shoulder", "grip", "cold", "wipers", "speed", "set_speed", "seconds", "offset",
       "heading", "wheel", "personality", "name", "add", "expect")


def suites(paths: list[Path] | None = None) -> dict[str, sc.Scenario]:
  out: dict[str, sc.Scenario] = {}
  for path in paths or [sc.BUILT_IN]:
    out |= {s.name: s for s in sc.load(path)}
  return out


def pick(names: list[str], known: dict[str, sc.Scenario]) -> list[sc.Scenario]:
  out = []
  for name in names:
    hits = [known[name]] if name in known else [s for n, s in known.items() if name.lower() in n.lower()]
    if not hits:
      raise SystemExit(f"no scenario called {name!r}. `list` shows them")
    out += [h for h in hits if h not in out]
  return out


def chosen(args) -> list[sc.Scenario]:
  own = {k: v for k in OWN if (v := getattr(args, k, None)) is not None}
  if args.names:
    scenarios = pick(args.names, suites(args.suite))
    extra = [sc.Thing.read(t) for t in own.pop("add", [])]
    out = []
    for s in scenarios:
      changed = replace(s, **{k: sc._typed(k, v) for k, v in own.items()})
      out.append(replace(changed, things=(*changed.things, *extra)))
  else:
    own.setdefault("name", " + ".join(own.get("add", [])) or "nothing added")
    if own.get("drive"):
      own["name"] += f" on {own['drive'][:8]} {own.get('at', '')}".rstrip()
    out = [sc.make(**own)]
  if args.without:
    out += [replace(s, name=f"{s.name}, without", things=tuple(t for t in s.things if t.kind in ("signal", "gas"))) for s in out if s.things]
  return out


def shared(scenarios: list[sc.Scenario], share: str | None) -> list[sc.Scenario]:
  if not share:
    return scenarios
  part, _, parts = share.partition("/")
  if not (part.isdigit() and parts.isdigit() and 0 < int(part) <= int(parts)):
    raise SystemExit("--share looks like 1/3")
  return scenarios[int(part) - 1::int(parts)]


def adjusted(scenarios: list[sc.Scenario], args) -> list[sc.Scenario]:
  settings = tuple(tuple(s.partition("=")[::2]) for s in args.set)
  out = []
  for s in scenarios:
    s = replace(s, settings=(*s.settings, *settings))
    s = replace(s, **{k: v for k in ("disturb", "radar", "map", "route", "real_radar") if (v := getattr(args, k)) is not None})
    out += [replace(s, seed=s.seed + k, name=s.name + (f" #{k + 1}" if args.seeds > 1 else "")) for k in range(args.seeds)]
  return out


def options_of(args, out: Path):
  from openpilot.tools.whiskers.worldsim.runner import Options
  dream = None
  if args.world_model is not None:
    from openpilot.tools.whiskers.worldsim.dream import Dreamer
    dream = Dreamer(args.world_model)
  return Options(data=args.data, cache=HOME / "cache", model=args.model, device=args.device, threads=args.threads, video=args.video, out=out, world_model=dream,
                 sign_network=args.sign_network)


def go(scenarios: list[sc.Scenario], args, label: str) -> int:
  from openpilot.tools.whiskers.worldsim import pool, report
  from openpilot.tools.whiskers.worldsim.judge import summary
  out = args.out or HOME / "runs" / f"{time.strftime('%Y-%m-%d_%H%M%S')}-{label}"
  out.mkdir(parents=True, exist_ok=True)
  scenarios = adjusted(shared(scenarios, args.share), args)
  if not scenarios:
    print("nothing in this share")
    return 0
  options = options_of(args, out)
  results = pool.run_all(scenarios, options, 1 if options.world_model else args.jobs)
  total = summary(results)
  broken = f", {total['broken']} DIDN'T RUN" if total["broken"] else ""
  print(f"\n{total['pass']} pass, {total['fail']} fail, {total['doubtful']} doubtful{broken}; {total['km']} km, {total['collisions']} collisions, "
        + (f"{total['km_per_incident']} km per incident" if total["incidents"] else "no incident"))
  (out / "results.json").write_text(json.dumps({"schema": "whiskers-sim/1", "summary": total, "runs": results}, indent=1), encoding="utf-8")
  print(report.write(out))
  return 1 if total["broken"] else 0


def combinations(texts: list[str]) -> list[dict[str, str]]:
  axes = []
  for text in texts:
    key, eq, values = text.partition("=")
    if not eq:
      raise SystemExit(f"{text!r} should look like ahead=60,90,120")
    axes.append([(key, v) for v in values.split(",")])
  return [dict(c) for c in itertools.product(*axes)]


def edge(scenario: sc.Scenario, text: str, args, options) -> None:
  """The smallest value that passes, by halving. What is easier with a larger value: more distance, a later cut-in."""
  from openpilot.tools.whiskers.worldsim import pool
  key, _, values = text.partition("=")
  if values.count("..") != 1:
    raise ValueError(f"{text!r} should look like ahead=20..140")
  low, high = (sc.number(v) for v in values.split(".."))

  def passes(value: float) -> bool:
    r = pool.run_all(adjusted([scenario.with_values({key: f"{value:g}"})], args), options, args.jobs)
    if any(x["verdict"] == "broken" for x in r):
      raise RuntimeError(f"{scenario.name} with {key}={value:g} didn't run")
    return all(x["verdict"] == "pass" for x in r)
  if not passes(high):
    print(f"\n{scenario.name}: even {key}={high:g} doesn't pass")
    return
  if passes(low):
    print(f"\n{scenario.name}: {key}={low:g} already passes")
    return
  while high - low > max(0.03 * high, 0.5):
    middle = (low + high) / 2
    low, high = (low, middle) if passes(middle) else (middle, high)
  print(f"\n{scenario.name}: passes from {key}={high:.1f}, not at {low:.1f}")


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(prog="python -m openpilot.tools.whiskers.worldsim", description=__doc__,
                                   formatter_class=argparse.RawDescriptionHelpFormatter)
  commands = parser.add_subparsers(dest="command", required=True)
  p = commands.add_parser("list")
  p.add_argument("--suite", type=Path, action="append", help="a suite file of your own")
  p = commands.add_parser("run")
  p.add_argument("names", nargs="*")
  p.add_argument("--suite", type=Path, action="append")
  _runs(p, one=True)
  p = commands.add_parser("suite")
  p.add_argument("files", nargs="*", type=Path)
  _runs(p)
  for name in ("sweep", "edge"):
    p = commands.add_parser(name)
    p.add_argument("what", nargs="+", metavar="scenario or key=values", help="set.WhiskersLaneGuard=0,1 changes a setting")
    p.add_argument("--suite", type=Path, action="append")
    _runs(p)
  p = commands.add_parser("windows")
  p.add_argument("--data", type=Path, default=DRIVES)
  p.add_argument("--drive", default="")
  p.add_argument("--seconds", type=float, default=15.0)
  p.add_argument("--least-speed", default="25mph")
  p.add_argument("--jobs", type=int, default=2)
  p = commands.add_parser("events")
  p.add_argument("--db", type=Path, default=Path.home() / "whiskers-lab" / "pipeline" / "drives.db")
  p.add_argument("--data", type=Path, default=DRIVES)
  p.add_argument("--kinds", default="")
  p.add_argument("--write", type=Path, help="the suite file to write (it names your drives: keep it private)")
  p = commands.add_parser("check")
  p.add_argument("--drive", default="")
  p.add_argument("--seconds", type=float, default=12.0)
  p.add_argument("--every", type=float, default=20.0, help="s to leave out between two stretches")
  p.add_argument("--most", type=int, default=20)
  _runs(p)
  p = commands.add_parser("faster")
  p.add_argument("--data", type=Path, default=DRIVES)
  p.add_argument("--drive", default="")
  p.add_argument("--times", type=int, nargs="+", default=[1, 2], help="1 is as it was driven")
  p.add_argument("--model", default="stock")
  p.add_argument("--device", default="auto")
  p = commands.add_parser("compare")
  p.add_argument("a", type=Path)
  p.add_argument("b", type=Path)
  p = commands.add_parser("show")
  p.add_argument("trace", type=Path)
  p.add_argument("--every", type=float, default=0.5)
  p = commands.add_parser("report")
  p.add_argument("folder", type=Path)
  args = parser.parse_args(argv)
  try:
    return act(args)
  except ValueError as e:
    raise SystemExit(str(e)) from e


def act(args) -> int:
  if args.command == "list":
    for s in suites(args.suite).values():
      print(f"{s.name:34} {'; '.join(t.text() for t in s.things) or s.road}")
    return 0
  if args.command == "run":
    return go(chosen(args), args, "run")
  if args.command == "suite":
    return go(list(suites(args.files).values()), args, args.files[0].stem if args.files else "suite")
  if args.command in ("sweep", "edge"):
    changes = [w for w in args.what if "=" in w]
    bases = pick([w for w in args.what if "=" not in w], suites(args.suite))
    if not bases or not changes:
      raise ValueError(f"{args.command} needs a scenario and what to change, like ahead=60,90,120")
    if args.command == "edge":
      if len(changes) != 1:
        raise ValueError("edge looks for one value at a time, like ahead=20..140")
      options = options_of(args, args.out or HOME / "runs" / f"{time.strftime('%Y-%m-%d_%H%M%S')}-edge")
      options.out.mkdir(parents=True, exist_ok=True)
      for base in shared(bases, args.share):
        edge(base, changes[0], args, options)
      return 0
    return go([base.with_values(c) for base in bases for c in combinations(changes)], args, "sweep")
  if args.command == "windows":
    from openpilot.tools.whiskers.worldsim.pool import read_logs
    from openpilot.tools.whiskers.worldsim.recorded import drives_in, windows
    read_logs(args.data, HOME / "cache", args.drive, args.jobs)
    for drive, minutes in drives_in(args.data).items():
      if drive.startswith(args.drive):
        for w in windows(args.data, drive, minutes, HOME / "cache", args.seconds, sc.number(args.least_speed)):
          print(f"--drive {drive[:8]} --at {w['minute']}:{w['second']:04.1f}   {w['mph']:.0f} mph (least {w['least_mph']:.0f}), "
                + f"turns {w['turned_deg']:.0f} deg")
    return 0
  if args.command == "events":
    from openpilot.tools.whiskers.worldsim import seeds
    return seeds.main(args.db, args.data, [k for k in args.kinds.split(",") if k], args.write, HOME / "cache")
  if args.command == "check":
    from openpilot.tools.whiskers.worldsim import fidelity, pool
    pool.read_logs(args.data, HOME / "cache", args.drive, args.jobs)
    found = fidelity.stretches(args.data, HOME / "cache", args.seconds, args.drive, args.every)
    some = [found[i] for i in sorted({round(k * (len(found) - 1) / max(args.most - 1, 1)) for k in range(min(args.most, len(found)))})]
    args.out = args.out or HOME / "runs" / f"{time.strftime('%Y-%m-%d_%H%M%S')}-check"
    done = go(some, args, "check")
    print(fidelity.summary(json.loads((args.out / "results.json").read_text(encoding="utf-8"))["runs"]))
    return done
  if args.command == "faster":
    from openpilot.tools.whiskers.worldsim import faster, stack
    if min(args.times) < 1:
      raise ValueError("--times are whole numbers from 1: every picture, every second one")
    return faster.main(args.data, HOME / "cache", args.drive, stack.load_model(args.model, device=args.device), tuple(args.times))
  from openpilot.tools.whiskers.worldsim import report
  if args.command == "show":
    print(report.table(args.trace, args.every))
    return 0
  if args.command == "compare":
    print(report.compare(args.a, args.b))
    return 0
  print(report.write(args.folder))
  return 0


if __name__ == "__main__":
  sys.exit(main())
