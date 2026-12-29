"""pipeline dream ...: the flywheel's commands. docs/whiskerspilot/DREAM-DRIVE.md is the guide.

run [--no-3x] [--no-trials] [--minutes 300]   one turn now: new drives in, scored, tickets, trials of the watched candidates, a report
every-night [--at 02:30] [--no-3x]            the same by itself (Windows). It waits while the game runs. not-every-night ends it
score [DRIVE] | drives | tickets | ticket ID  what is known
rate DRIVE MINUTE:SECOND SAID [--by NAME]     say how a moment was, for the comfort profile
state ID open|parked                          leave a ticket, or open it again
trial BRANCH [--ticket KEY] [--set NAME=1]    try a version or a setting on the recorded drives. --on server|laptop|desktop
trials | show TRIAL                           what came out
watch BRANCH [--set NAME=1] | unwatch BRANCH  candidates that every turn tries. --fix-budget 10: and one fix by Claude, in dollars. 0 is off
fix TICKET --budget 10                        Claude writes a fix on a branch of its own, and it is tried. It costs money
approve TRIAL | withdraw TRIAL                a person's yes to the exact commit that won
install TRIAL                                 a person's, with the car parked. Nothing else ever installs
profile | serve | status
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from openpilot.tools.whiskers.pipeline import gate, hosts
from openpilot.tools.whiskers.pipeline.dream import HOME, approve, book, moments, profile, runner, score, tickets, trial, wheel

TASK = "WhiskersPilot Dream Drive"


def settings_of(given: list[str]) -> dict:
  out: dict = {}
  for text in given:
    name, sep, value = text.partition("=")
    if not sep or not name.isidentifier():
      raise SystemExit("--set NAME=VALUE")
    out[name] = value == "1" if value in ("0", "1") else value
  return out


def schedule(at: str | None, use_3x: bool = True) -> int:
  """A Windows task, with no administrator's rights. It runs with low priority, also later if the computer slept at that time."""
  if sys.platform != "win32":
    raise SystemExit("only on Windows")
  if at is None:
    return subprocess.run(["schtasks", "/delete", "/tn", TASK, "/f"]).returncode
  datetime.strptime(at, "%H:%M")
  runner_file, python = HOME / "every-night.pyw", Path(sys.base_prefix)
  runner_file.parent.mkdir(parents=True, exist_ok=True)
  runner_file.write_text(
    f"""import os, subprocess, sys
with open(r"{HOME / 'every-night.log'}", "w", encoding="utf-8") as log:
  command = [r"{python / 'python.exe'}", "-W", "ignore", "-m", "openpilot.tools.whiskers.pipeline", "dream", "run", "--wait"{"" if use_3x else ', "--no-3x"'}]
  sys.exit(subprocess.run(command, cwd=r"{hosts.REPO}", stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                          env=os.environ | {{"PYTHONPATH": r"{hosts.REPO}", "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1", "DREAM_UNATTENDED": "1"}},
                          creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS).returncode)
""",
    encoding="utf-8",
  )
  script = f"""$ErrorActionPreference = 'Stop'
$a = New-ScheduledTaskAction -Execute '{python / "pythonw.exe"}' -Argument '"{runner_file}"'
$t = New-ScheduledTaskTrigger -Daily -At '{at}'
$s = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 9) -StartWhenAvailable
Register-ScheduledTask -TaskName '{TASK}' -Action $a -Trigger $t -Settings $s -Force | Out-Null"""
  return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script]).returncode


def drive_named(db, start: str) -> dict:
  found = book.rows(db, "select * from drives where drive like ?", f"{start}%")
  if not found and start.isdigit():
    found = book.rows(db, "select * from drives where drive like ?", f"{int(start):08x}--%")
  if len(found) != 1:
    raise SystemExit(f"{len(found)} drives begin with {start}")
  return found[0]


def show_ticket(db, ident: int) -> None:
  found = book.rows(db, "select * from tickets where id=?", ident)
  if not found:
    raise SystemExit(f"no ticket {ident}")
  t = found[0]
  print(
    f"#{t['id']} {t['title']} ({t['state']})\n  key {t['key']}, opened by the {t['source']}, "
    + ("a replay can judge a fix" if t["facts"]["replay_can_judge"] else "only new drives can judge a fix")
  )
  for m in tickets.of(db, t["key"])[:20]:
    print(f"  {m['drive'][:8]} {m['minute']}:{m['second']:04.1f}  severity {m['severity']}  {moments.say(m['facts'])}")


def rate(db, args) -> None:
  drive = drive_named(db, args.drive)["drive"]
  minute, _, second = args.time.partition(":")
  found = book.rows(db, "select * from moments where drive=? and minute=? order by abs(second-?) limit 1", drive, int(minute), float(second or 0))
  if not found or abs(found[0]["second"] - float(second or 0)) > 10:
    raise SystemExit("no moment within ten seconds of that")
  from openpilot.tools.whiskers.pipeline.dream.server import Dream

  m = found[0]
  rated = Dream(db).change("/api/rate", {"moment": m["id"], "said": args.said, "by": args.by, "note": args.note})
  print(f"{moments.KINDS[m['kind']][1]} at {minute}:{m['second']:04.1f}: {rated['ratings'][-1]['said']}")


def install(db, ident: int) -> int:
  try:
    return 0 if approve.install(db, ident) else 1
  except approve.Refused as e:
    print(e)
    return 1


def approve_here(db, ident: int, note: str) -> int:
  try:
    approve.person_here()
    print("\n".join(trial.report(db, ident)[:30]))
    commit = approve.trial_of(db, ident)["after"]["commit"]
    by, typed = input("\nYour name: "), input(f"Type {commit[:7]} if you want exactly this in the car: ")
    approve.approve(db, ident, typed, by, note or input("Note: "))
  except approve.Refused as e:
    print(e)
    return 1
  print(f"Approved. Nothing was installed. With the car parked: pipeline dream install {ident}")
  return 0


def status(db) -> None:
  known, last = wheel.candidates(), book.rows(db, "select * from runs order by id desc limit 1")
  print(
    f"last turn: {datetime.fromtimestamp(last[0]['at']):%Y-%m-%d %H:%M}, {last[0]['seconds'] / 60:.0f} min, {last[0]['note'] or 'without problems'}"
    if last
    else "no turn yet"
  )
  if sys.platform == "win32":
    there = subprocess.run(["schtasks", "/query", "/tn", TASK], capture_output=True, creationflags=hosts.NO_WINDOW).returncode == 0
    print("every night: " + ("on" if there else "off (pipeline dream every-night)"))
  print("tried on every new drive: " + (", ".join(c["ref"] for c in known["watch"]) or "nothing"))
  print(f"fixes by Claude: {'up to $' + format(known['fix_budget'], 'g') + ' a turn' if known['fix_budget'] else 'only when somebody asks'}")
  for p in runner.places():
    try:
      s = runner.ready(p)
      print(f"{p.name}: ready, {'graphics card' if p.gpu else 'processor'}, built version {s['base'][:9]}")
    except (hosts.Unreachable, RuntimeError) as e:
      print(f"{p.name}: {e}")


def main(argv: list[str]) -> int:
  p = argparse.ArgumentParser(prog="pipeline dream", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  sub = p.add_subparsers(dest="command", required=True)
  c = sub.add_parser("run")
  c.add_argument("--no-3x", action="store_true", help="don't ask the 3X for new drives")
  c.add_argument("--no-collect", action="store_true", help="only what is here already")
  c.add_argument("--no-trials", action="store_true")
  c.add_argument("--minutes", type=float, default=300)
  c.add_argument("--wait", action="store_true", help="until the game is closed, up to six hours")
  c.add_argument("--on")
  c = sub.add_parser("every-night")
  c.add_argument("--at", default="02:30")
  c.add_argument("--no-3x", action="store_true", help="only drives that the server has, so the 3X isn't asked")
  for name in ("not-every-night", "drives", "tickets", "trials", "profile", "status"):
    sub.add_parser(name)
  sub.add_parser("score").add_argument("drive", nargs="?")
  sub.add_parser("ticket").add_argument("id", type=int)
  c = sub.add_parser("state")
  c.add_argument("id", type=int)
  c.add_argument("state", choices=("open", "parked"))
  c.add_argument("--note", default="")
  c = sub.add_parser("rate")
  c.add_argument("drive")
  c.add_argument("time", help="MINUTE:SECOND of the drive")
  c.add_argument("said", help="one of: " + ", ".join(profile.SAID))
  c.add_argument("--by", default="")
  c.add_argument("--note", default="")
  for name in ("trial", "watch"):
    c = sub.add_parser(name)
    c.add_argument("ref", nargs="?" if name == "watch" else None, help="branch or commit")
    c.add_argument("--ticket", action="append", help="only for these, by key or number")
    c.add_argument("--set", action="append", default=[], metavar="NAME=VALUE", help="a setting for the candidate")
    if name == "watch":
      c.add_argument("--fix-budget", type=float, help="dollars that a turn may spend on one fix by Claude. 0 is off")
    else:
      c.add_argument("--against", help="another version than the one in the car")
      c.add_argument("--on", help="server, laptop or desktop")
      c.add_argument("--minutes", type=float)
      c.add_argument("--moments", type=int, default=trial.WORST, help="of each ticket")
      c.add_argument("--drive", action="append")
  sub.add_parser("unwatch").add_argument("ref")
  c = sub.add_parser("fix")
  c.add_argument("ticket", type=int)
  c.add_argument("--budget", type=float, required=True, help="dollars")
  for name in ("show", "withdraw", "install"):
    sub.add_parser(name).add_argument("trial", type=int)
  c = sub.add_parser("approve")
  c.add_argument("trial", type=int)
  c.add_argument("--note", default="")
  sub.add_parser("serve").add_argument("--port", type=int, default=8380)
  args = p.parse_args(argv)

  if args.command in ("every-night", "not-every-night"):
    return schedule(args.at, not args.no_3x) if args.command == "every-night" else schedule(None)
  db = book.connect()

  def keys(given: list[str] | None) -> list[str] | None:
    return [db.execute("select key from tickets where id=?", (int(g),)).fetchone()["key"] if g.isdigit() else g for g in given] if given else None

  match args.command:
    case "run":
      if args.wait and not wheel.wait_for_game(time.monotonic() + 6 * 3600):
        print("the game ran the whole time, so nothing was done")
        book.note_run(db, "turn", book.now(), False, "the game ran the whole time")
        return 1
      end = time.monotonic() + (6 * 3600 if args.wait else 0)
      while True:
        try:
          wheel.turn(db, not args.no_3x, not args.no_collect, not args.no_trials, args.minutes, args.on)
          break
        except wheel.Busy as e:  # a trial that somebody started
          if time.monotonic() >= end:
            print(e)
            return 1
          time.sleep(60)
    case "score":
      if args.drive:
        d = drive_named(db, args.drive)
        print(d["drive"], "\n" + "\n".join(score.lines(d["card"])))
      else:
        print("\n".join(score.lines(book.together(db))))
    case "drives":
      for d in book.rows(db, "select * from drives order by drive"):
        print(f"{d['drive']}  {d['engaged_km']:6.1f} of {d['km']:6.1f} km  {d['version'][:9]:9}  {d['driver'] or 'not labeled':12}  {wheel.points(d['total'])}")
    case "tickets":
      for t in tickets.listing(db):
        print(f"#{t['id']:<3} {t['state']:9} {t['facts']['moments']:3} moments, {t['facts']['drives']} drives  {t['title']}  [{t['key']}]")
    case "ticket":
      show_ticket(db, args.id)
    case "state":
      tickets.set_state(db, args.id, args.state, args.note)
    case "rate":
      rate(db, args)
    case "trial":
      try:
        with wheel.Lock():
          made = trial.run(
            db, args.ref, keys(args.ticket), settings_of(args.set), args.against, args.on, worst=args.moments, drives=args.drive, minutes=args.minutes
          )
      except (ValueError, RuntimeError, hosts.Unreachable, wheel.Busy) as e:
        print(f"not tried: {e}")
        return 1
      print("\n".join(trial.report(db, made["id"])))
      return 0 if made["verdict"] == "win" else 3
    case "trials":
      for t in book.rows(db, "select * from trials order by id"):
        yes, chosen = ", approved" if approve.approved(db, t["id"]) else "", json.dumps(t["after"]["params"]) if t["after"]["params"] else ""
        print(f"{t['id']:<3} {datetime.fromtimestamp(t['at']):%m-%d %H:%M}  {t['verdict']:10}{yes}  {t['name']} {t['after']['commit'][:9]} {chosen}")
    case "show":
      print("\n".join(trial.report(db, args.trial)))
    case "watch":
      known = wheel.candidates()
      if args.fix_budget is not None:
        known["fix_budget"] = max(args.fix_budget, 0.0)
      if args.ref:
        runner.commit_of(args.ref)
        new = {"ref": args.ref, "params": settings_of(args.set), "tickets": keys(args.ticket)}
        known["watch"] = [w for w in known["watch"] if (w["ref"], w.get("params")) != (new["ref"], new["params"])] + [new]
      wheel.keep(known)
      print(json.dumps(known, indent=1))
    case "unwatch":
      known = wheel.candidates()
      wheel.keep(known | {"watch": [w for w in known["watch"] if w["ref"] != args.ref]})
    case "fix":
      from openpilot.tools.whiskers.pipeline import agents

      try:
        with wheel.Lock():
          made = wheel.fix(db, args.ticket, args.budget)
        print("\n".join(trial.report(db, made["id"])))
      except (wheel.Busy, agents.Refused, ValueError, RuntimeError, hosts.Unreachable) as e:
        print(e)
        return 1
    case "approve":
      return approve_here(db, args.trial, args.note)
    case "withdraw":
      approve.withdraw(db, args.trial, "somebody at the terminal")
    case "install":
      return install(db, args.trial)
    case "profile":
      print("\n".join(profile.lines(profile.learn(db))))
    case "serve":
      from openpilot.tools.whiskers.pipeline.dream import server

      server.serve(args.port)
    case "status":
      status(db)
      if gate.gaming():
        print("the game is running")
  return 0
