"""One page about the drives, what they show, what was learned and what the branches' checks said. Local, without coordinates."""

from __future__ import annotations

import html
import json

from openpilot.tools.whiskers.pipeline import agents, archive, gate, habits, improve, store

STYLE = """body{font:15px system-ui;margin:2rem auto;max-width:70rem;padding:0 1rem;color-scheme:light dark}table{border-collapse:collapse;width:100%}
td,th{text-align:left;padding:.35rem .6rem;border-bottom:1px solid #8884;vertical-align:top}div{overflow-x:auto}"""


def table(title: str, rows: list[dict]) -> str:
  if not rows:
    return f"<h2>{html.escape(title)}</h2><p>Nothing yet.</p>"
  head = "".join(f"<th>{html.escape(str(k)).replace('_', ' ')}</th>" for k in rows[0])
  body = "".join(
    "<tr>" + "".join(f"<td>{html.escape('' if v is None else ', '.join(map(str, v)) if isinstance(v, list) else str(v))}</td>" for v in r.values()) + "</tr>"
    for r in rows
  )
  return f"<h2>{html.escape(title)}</h2><div><table><tr>{head}</tr>{body}</table></div>"


def page(db) -> str:
  drives = store.query(
    db,
    """select d.drive, datetime(started,'unixepoch','localtime') started, minutes, km, engaged_km, log, version, coalesce(l.driver,'not labeled') driver
                              from drives d left join labels l on l.drive=d.drive order by d.drive desc limit 100""",
  )
  checks = []
  for path in sorted(gate.EVIDENCE.glob("*/*/result.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:12]:
    r = json.loads(path.read_text(encoding="utf-8"))
    states = {s: [n for n, c in r["checks"].items() if c["state"] == s] for s in ("passed", "failed", "waiting")}
    checks.append({"branch": r["branch"], "commit": r["commit"][:9], **states})
  tasks = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(agents.TASKS.glob("*.json"))]
  try:
    where = f"Archive: {archive.root()}. {archive.health()['text']}"
  except archive.NotReady as e:
    where = f"Archive: {e}"
  common = [{"drives": line} for line in habits.lines(habits.from_store(db))]
  return (
    f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'><title>Drives and pipeline</title><style>{STYLE}</style>"
    + f"<h1>Drives and pipeline</h1><p>{html.escape(where)}</p>"
    + table("What to look at next", improve.backlog(db))
    + table("The same place on several drives", improve.spots(db))
    + table("Drives that come back", common)
    + table("Checks", checks)
    + table("Tasks", [{"task": t["name"], "step": t["step"], "goal": t["goal"], "dollars": round(sum(d for _, d in t["spent"]), 2)} for t in tasks])
    + table("Drives", drives)
  )
