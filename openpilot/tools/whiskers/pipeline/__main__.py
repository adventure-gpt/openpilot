#!/usr/bin/env python3
"""WhiskersPilot's pipeline: real drives in, evidence and better software out. docs/whiskerspilot/PIPELINE.md is the guide.

python -m openpilot.tools.whiskers.pipeline update              new drives: signals, facts, common drives, archive. The scheduled job does this
... drives | events [KIND] | query "select ..." [--places] [--csv | --json]
... habits [--driver NAME] [--places] | next                    the drives that come back, and where one probably goes now
... place NAME NUMBER | label DRIVE NAME | style NAME            names for places and drivers. Said by people, never guessed
... private NAME [--no]                                          this driver's drives stay here, and out of lists that aren't about them
... device FILE                                                  what was learned, for the 3X's usual routes
... twin | twin routes [--driver NAME] [--json] | twin check     every road as it was really driven: stops, curves, speeds, rough spots. twin.py
... twin page [FILE] | twin device FILE [--unlabeled]            the same as a page, and for the 3X
... archive init FOLDER | run | copies | prune [--really]        the drives on a disk of their own. Nothing there is deleted by itself
... archive keep-all | make-room                                 unless make-room was said: then the oldest full-size videos go
... archive start-with-windows | not-with-windows | status | serve    shows the archive to WhiskersCloud's Archive page: archive_service.py
... dashboard [FILE]                                             one local page about all of this
... backlog | compare SETTING KIND [--least N]
... gate [CHECK...] | guard | task new|run|show ...
... hunt drives | settings | start | collect | report            what would bother the driver: nags in new drives, simulations on GitHub. hunt.py
... dream ...                                                    scores every drive, opens tickets, tries fixes on the recordings. `dream -h`
... ops | ops password | public-on | public-off | status          all agents on one page, here and on a phone: ops/public.py
... ops start-with-windows | not-with-windows                    keeps the page running while somebody is signed in to Windows: ops/keeper.py
... install | uninstall                                          update every 30 minutes (Windows)
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

if __package__ in (None, ""):
  sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from openpilot.tools.whiskers.pipeline import hosts

TASK = "WhiskersPilot pipeline"
SERVICE = ("start-with-windows", "not-with-windows", "status", "serve")  # of the archive
PAGE = ("run", "password", "public-on", "public-off", "status", "sign-out", "start-with-windows", "not-with-windows")
NEEDS_NUMPY = {"update", "habits", "next", "device", "style", "place", "dashboard", "spots", "backlog", "ops", "dream", "twin"}


def with_numpy() -> int | None:
  """Runs itself again where numpy is. None if it is here."""
  try:
    import cryptography  # noqa: F401
    import numpy  # noqa: F401
    import zstandard  # noqa: F401

    return None
  except ImportError:
    env = os.environ | {"PYTHONPATH": str(hosts.REPO), "PYTHONUTF8": "1"}
    return subprocess.run(
      [
        "uv",
        "run",
        "-q",
        "--no-project",
        "--python",
        "3.12",
        "--with",
        "numpy",
        "--with",
        "zstandard",
        "--with",
        "cryptography",
        "python",
        "-W",
        "ignore",
        "-m",
        "openpilot.tools.whiskers.pipeline",
        *sys.argv[1:],
      ],
      env=env,
      creationflags=hosts.NO_WINDOW if sys.stdout is None else 0,
    ).returncode


def update(db, use_3x: bool) -> None:
  from openpilot.tools.whiskers.pipeline import archive, collect, facts, gate, habits, twin

  def look() -> None:
    print(f"{facts.update(db, collect.SIGNALS)} drives looked at, {habits.learn(db, collect.SIGNALS)} new trips")
    try:
      print(f"{twin.learn(collect.SIGNALS)} new drives in the memory of roads")
    except Exception as e:  # nothing else has to wait for it
      print(f"the memory of roads: {type(e).__name__}")

  collect.collect(use_3x=False, jobs=2)
  look()
  try:
    archive.root()
    if gate.gaming():
      print("archive: waiting, the game is running")
    else:
      # Bryan, 2026-12-30: the 3X's cellular service is usable for uploads too: don't wait for Wi-Fi
      print("archive:", json.dumps(archive.run(minutes=60, db=db, paid=True)))
  except archive.NotReady as e:
    print(f"archive: {e}")
  if use_3x:  # last: reading an afternoon's logs there takes most of an hour, and the 3X may not stay on Wi-Fi that long
    collect.collect(server=False)
    look()


def schedule(on: bool) -> int:
  if sys.platform != "win32":
    raise SystemExit("only on Windows")
  if not on:
    return subprocess.run(["schtasks", "/delete", "/tn", TASK, "/f"]).returncode
  from openpilot.tools.whiskers.pipeline import archive_service

  program = archive_service.put_program()
  runner, python = hosts.HOME / "update.pyw", Path(sys.base_prefix)  # sys.executable may be one of uv's, which is gone when this ends
  runner.parent.mkdir(parents=True, exist_ok=True)
  runner.write_text(
    f'''import subprocess, sys
with open(r"{hosts.HOME / 'update.log'}", "w", encoding="utf-8") as log:
  sys.exit(subprocess.run([r"{python / 'python.exe'}", "-m", "openpilot.tools.whiskers.pipeline", "update"],
                          cwd=r"{program}", stdin=subprocess.DEVNULL,
                          stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS, timeout=7200).returncode)
''',
    encoding="utf-8",
  )
  return subprocess.run(
    ["schtasks", "/create", "/tn", TASK, "/sc", "minute", "/mo", "30", "/f", "/tr", f'"{python / "pythonw.exe"}" "{runner}"']
  ).returncode


def twin_command(db, args) -> int:
  from openpilot.tools.whiskers.pipeline import collect, twin

  target = args.file.resolve() if args.file else None
  if target is not None and hosts.REPO in target.parents:
    print("not into the repository: it says where the car goes")
    return 1
  if args.action == "learn":
    print(f"{twin.learn(collect.SIGNALS, args.everything)} new drives")
  elif args.action == "check":
    print(json.dumps({"each_drive_from_the_others": twin.check(collect.SIGNALS), "a_made_up_commute": twin.commute(collect.SIGNALS)}, indent=1))
  elif args.action == "device":
    if target is None:
      print("twin device FILE")
      return 1
    memory, about = twin.for_device(db, twin.read(), args.unlabeled)
    print(json.dumps(about | {"bytes": memory.save(target)}))
    if about["without_a_label"] and not args.unlabeled:
      print("Drives without a label are left out: they could be anybody's. `pipeline label DRIVE NAME`, or --unlabeled")
  else:
    memory = twin.visible(db, twin.read(), args.driver)
    if args.action == "show":
      print("\n".join(twin.summary(memory)))
      return 0
    found = twin.routes(db, memory, args.driver)
    if args.action == "routes":
      print(json.dumps(found, indent=1) if args.json else "\n".join(twin.lines(found)) or "no ways yet")
    else:
      from openpilot.tools.whiskers.pipeline import twin_page

      target = target or hosts.HOME / "roads.html"
      target.write_text(twin_page.page(found, twin.summary(memory)), encoding="utf-8")
      print(target)
  return 0


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, prog="pipeline")
  sub = p.add_subparsers(dest="command", required=True)

  def add(name: str, *arguments, **options):
    parser = sub.add_parser(name)
    for a in arguments:
      parser.add_argument(*a[0], **a[1]) if isinstance(a, tuple) else parser.add_argument(a)
    for flag, default in options.items():
      parser.add_argument(
        f"--{flag.replace('_', '-')}",
        **({"action": "store_true"} if default is False else {"default": default, "type": type(default) if default is not None else str}),
      )

  add("update", no_3x=False)
  add("drives", csv=False, json=False)
  add("events", (["kind"], {"nargs": "?"}), limit=50, csv=False, json=False, places=False)
  add("query", "sql", csv=False, json=False, places=False)
  add("habits", driver=None, places=False)
  add("next")
  add("place", "name", ("number".split(), {"type": int}))
  add("label", "drive", "driver", note="")
  add("style", "driver")
  add("private", (["driver"], {"nargs": "?"}), no=False)
  add("twin", (["action"], {"nargs": "?", "default": "show", "choices": ["show", "learn", "routes", "check", "page", "device"]}),
      (["file"], {"nargs": "?", "type": Path}), driver=None, json=False, unlabeled=False, everything=False)
  add("device", "file")
  add("archive", (["action"], {"choices": ["init", "run", "copies", "prune", "keep-all", "make-room", *SERVICE]}),
      (["folder"], {"nargs": "?", "type": Path}), small=False, really=False, free_gb=200, minutes=0.0, cellular=False)
  add("backlog", json=False)
  add("spots")
  add("dashboard", (["file"], {"nargs": "?", "type": Path, "default": hosts.HOME / "dashboard.html"}))
  add("compare", "setting", "kind", least=0.0)
  add("gate", (["check"], {"nargs": "*"}))
  add("guard")
  add("hunt", (["action"], {"choices": ["drives", "settings", "start", "collect", "report"]}))
  add(
    "ops",
    (["action"], {"nargs": "?", "default": "run", "choices": PAGE}),
    port=8377,
    from_cloud=False,
  )
  add("install")
  add("uninstall")
  add("dream", (["what"], {"nargs": argparse.REMAINDER}))
  add(
    "task",
    (["action"], {"choices": ["new", "run", "show"]}),
    "name",
    (["goal"], {"nargs": "?", "default": ""}),
    (["--accept"], {"action": "append", "default": []}),
    evidence="",
    budget=10.0,
  )
  # what comes after "dream" is its own, also -h
  args = argparse.Namespace(command="dream", what=sys.argv[2:]) if sys.argv[1:2] == ["dream"] else p.parse_args()

  if args.command in NEEDS_NUMPY and (code := with_numpy()) is not None:
    return code
  if args.command == "dream":
    from openpilot.tools.whiskers.pipeline.dream import commands

    return commands.main(args.what)
  from openpilot.tools.whiskers.pipeline import agents, archive, gate, improve, store

  form = "csv" if getattr(args, "csv", False) else "json" if getattr(args, "json", False) else "text"
  match args.command:
    case "gate":
      return 0 if gate.run(only=args.check or None)["ready"] else 1
    case "ops":
      from openpilot.tools.whiskers.pipeline.ops import keeper, public, server

      if args.action.endswith("-with-windows"):
        return keeper.install() if args.action.startswith("start") else keeper.uninstall()
      if args.action != "run":
        code = public.command(args.action, args.from_cloud)
        return keeper.report() if args.action == "status" else code
      if args.port != server.PORT:  # to try something, next to the one that runs: only the computer's own page
        server.serve(args.port)
        return 0
      return keeper.run()
    case "guard":
      problems = gate.guard()
      print("\n".join(problems) or "nothing private")
      return bool(problems)
    case "hunt":
      from openpilot.tools.whiskers.pipeline import hunt

      if args.action in ("drives", "settings", "start"):
        getattr(hunt, args.action)(store.connect(read_only=args.action != "drives"))
      else:
        getattr(hunt, args.action)()
      return 0
    case "install" | "uninstall":
      return schedule(args.command == "install")
    case "task":
      try:
        if args.action == "new":
          agents.new(args.name, args.goal, args.accept, args.evidence)
        elif args.action == "run":
          agents.run(args.name, args.budget)
        else:
          print(agents.report_of(agents.read(args.name)))
      except agents.Refused as e:
        print(e)
        return 1
      return 0
    case "archive" if args.action in SERVICE:
      from openpilot.tools.whiskers.pipeline import archive_service

      return {"start-with-windows": archive_service.install, "not-with-windows": archive_service.uninstall,
              "status": archive_service.status, "serve": archive_service.serve}[args.action]()  # fmt: skip
  db = store.connect()
  match args.command:
    case "update":
      update(db, not args.no_3x)
    case "drives":
      print(
        store.as_text(
          store.query(
            db,
            """select d.drive, datetime(started,'unixepoch','localtime') started, minutes, km, engaged_km, log, version, l.driver
                                             from drives d left join labels l on l.drive=d.drive order by d.drive""",
          ),
          form,
        )
      )
    case "events":
      where = "where kind=:kind" if args.kind else ""
      sql = f"select drive,minute,second,length,kind,who,severity,facts{',lat,lon' if args.places else ''} from events {where} order by drive desc, t limit :n"
      print(store.as_text(store.query(db, sql, args.places, {"kind": args.kind, "n": args.limit}), form))
    case "query":
      print(store.as_text(store.query(store.connect(read_only=True), args.sql, args.places), form))
    case "habits":
      from openpilot.tools.whiskers.pipeline import habits

      print("\n".join(habits.lines(habits.from_store(db, args.driver), args.places)))
    case "next":
      from openpilot.tools.whiskers.pipeline import habits

      last = db.execute("select line from trips order by stop desc limit 1").fetchone()
      if last is None:
        print("no trips yet")
        return 1
      known = habits.from_store(db)
      now = datetime.now()
      guesses = habits.likely_next(known, json.loads(last["line"])[-1], now)
      print("\n".join(f"{known['places'][i]['name']}: {chance:.0%}" for i, chance in guesses) or "nothing learned from where the car stands")
    case "place":
      from openpilot.tools.whiskers.pipeline import habits

      places = habits.from_store(db)["places"]
      if not 1 <= args.number <= len(places):
        print(f"there are places 1 to {len(places)}")
        return 1
      with db:
        db.execute("insert or replace into names values(?,?,?)", (args.name, *places[args.number - 1]["at"]))
    case "label":
      found = [r[0] for r in db.execute("select drive from drives where drive like ?", (f"{args.drive}%",))]
      if len(found) != 1:
        print(f"{len(found)} drives begin with {args.drive}")
        return 1
      with db:
        db.execute("insert or replace into labels values(?,?,?)", (found[0], args.driver.strip().lower(), args.note))
    case "style":
      from openpilot.tools.whiskers.pipeline import habits

      print(json.dumps(habits.style(db, args.driver.strip().lower()), indent=1))
    case "private":
      from openpilot.tools.whiskers.pipeline import habits

      if args.driver:
        name = args.driver.strip().lower()
        with db:
          db.execute("delete from private where driver=?" if args.no else "insert or ignore into private values(?)", (name,))
      print(", ".join(sorted(habits.private(db))) or "nobody")
    case "twin":
      return twin_command(db, args)
    case "device":
      from openpilot.tools.whiskers.pipeline import habits

      target = Path(args.file).resolve()
      if hosts.REPO in target.parents:
        print("not into the repository: it has places in it")
        return 1
      target.write_text(json.dumps(habits.for_device(habits.from_store(db)), separators=(",", ":")), encoding="utf-8")
    case "archive":
      try:
        if args.action == "init":
          archive.init(args.folder or p.error("archive init FOLDER"), args.small)
        elif args.action == "run":
          print(json.dumps(archive.run(minutes=args.minutes, db=db, paid=args.cellular), indent=1))
          print(archive.health()["text"])
        elif args.action == "copies":
          print(json.dumps(archive.copies(args.minutes, gate.gaming), indent=1))
        elif args.action in ("keep-all", "make-room"):
          archive.keep_all(args.action == "keep-all")
          print(archive.health()["text"])
        else:
          chosen = archive.prune(db, args.free_gb * archive.GB, args.really)
          print(f"{len(chosen)} files {'removed' if args.really else 'would go. Add --really'}")
      except archive.NotReady as e:
        print(e)
        return 1
    case "spots":
      print(store.as_text(improve.spots(db), "text"))
    case "dashboard":
      from openpilot.tools.whiskers.pipeline import dashboard

      args.file.write_text(dashboard.page(db), encoding="utf-8")
      print(args.file)
    case "backlog":
      print(store.as_text(improve.backlog(db), form))
    case "compare":
      print(store.as_text(improve.compare(db, args.setting, args.kind, args.least), "text"))
  return 0


if __name__ == "__main__":
  sys.exit(main())
