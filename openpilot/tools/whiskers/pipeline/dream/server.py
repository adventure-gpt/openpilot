"""The flywheel's page, on this computer only: http://127.0.0.1:8380

  python -m openpilot.tools.whiskers.pipeline dream serve

It shows the drives' scores, the tickets with video and signals, the trials and the comfort profile, and takes ratings, a ticket's state and an approval.
There is no way to the car in it: installing is a command for a person at a terminal (approve.py). It refuses what another website sends through the browser.
"""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from openpilot.tools.whiskers.pipeline import gate
from openpilot.tools.whiskers.pipeline.dream import approve, book, evidence, moments, profile, score, tickets, trial, wheel
from openpilot.tools.whiskers.pipeline.facts import DT

PORT = 8380
WEB = Path(__file__).resolve().parent / "web"
LOOK = WEB.parents[2] / "cloud" / "web" / "assets"
FILES = {"/": WEB / "index.html", "/dream.js": WEB / "dream.js", "/dream.css": WEB / "dream.css", "/badge.webp": LOOK / "badge.webp",
         "/inter.woff2": LOOK / "inter.woff2", "/icon.png": WEB.parents[1] / "ops" / "web" / "icon-192.png"}  # fmt: skip
KINDS = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".webp": "image/webp",
         ".png": "image/png", ".woff2": "font/woff2", ".mp4": "video/mp4"}  # fmt: skip
HEADERS = {
  "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; media-src 'self'; img-src 'self' data:; "
  + "font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
  "Cache-Control": "no-store",
  "Cross-Origin-Resource-Policy": "same-origin",
}
# what somebody can say about a moment, by its kind
ABOUT = {
  "stopping": ("late_brake", "rolled_stop", "ran_stop", "hard_brake", "false_brake", "light_doubt"),
  "curves": ("curve_fast",),
  "gap": ("close_following", "closing_fast"),
  "starting": ("slow_go", "under_speed", "gas_help"),
}
LONGEST = 20_000  # bytes of a request


class Wrong(Exception):
  pass


class Dream:
  def __init__(self, db: sqlite3.Connection | None = None, port: int = PORT):
    self.db, self.port, self.lock = db or book.connect(), port, threading.Lock()
    self.key = secrets.token_urlsafe(24)  # in the page, so that only the page can change something

  # *** to read ***
  def moment(self, m: dict) -> dict:
    about = next((a for a, kinds in ABOUT.items() if m["kind"] in kinds), None)
    said = book.rows(self.db, "select id, about, said, by, note from ratings where drive=? and abs(t-?)<0.3 order by id", m["drive"], m["t"])
    choices = [*(profile.TASTES[about].ratings if about else ()), *(() if about else ("wrong",)), "not a problem"]
    keep = ("id", "drive", "minute", "second", "t", "length", "kind", "part", "severity", "who", "facts")
    return {k: m[k] for k in keep} | {
      "words": moments.KINDS[m["kind"]][1],
      "said": moments.say(m["facts"]),
      "about": about,
      "choices": choices,
      "ratings": said,
    }

  def one(self, table: str, ident: str) -> dict | None:
    found = book.rows(self.db, f"select * from {table} where id=?", int(ident)) if ident.isdigit() else []
    return found[0] if found else None

  def overview(self) -> dict:
    listed = tickets.listing(self.db, everything=True)
    trials = book.rows(self.db, "select id, at, name, verdict, before, after, tickets, result from trials order by id desc limit 60")
    known = wheel.candidates()
    try:
      installed = trial.installed(self.db)
    except ValueError:
      installed = ""
    return {
      "together": self.card(book.together(self.db)),
      "drives": book.rows(self.db, "select drive, started, km, engaged_km, version, branch, total, driver, map from drives order by drive desc"),
      "tickets": [{k: t[k] for k in ("id", "key", "kind", "part", "title", "state", "priority", "facts", "note", "source")} for t in listed],
      "trials": [{k: t[k] for k in ("id", "at", "name", "verdict", "tickets")} | {"commit": t["after"]["commit"],
                  "approved": approve.approved(self.db, t["id"]),
                  "gains": [k for k, x in t["result"].get("tickets", {}).items() if x["verdict"] in ("win", "mixed")]} for t in trials],
      "runs": book.rows(self.db, "select at, what, seconds, ok, note from runs order by id desc limit 5"),
      "watch": known["watch"],
      "installed": installed,
      "gaming": gate.gaming(),
    }  # fmt: skip

  def card(self, c: dict) -> dict:
    measures = {
      n: {"words": m.words, "unit": m.unit, "part": m.part, "digits": m.digits, "good": m.good, "bad": m.bad, "base": m.base} | c["measures"][n]
      for n, m in score.MEASURES.items()
    }
    return {"total": c["total"], "parts": c["parts"], "measures": measures, "weights": score.WEIGHTS}

  def ticket(self, ident: str) -> dict | None:
    t = self.one("tickets", ident)
    return t and t | {"moments": [self.moment(m) for m in tickets.of(self.db, t["key"])[:60]], "states": tickets.STATES, "judged_by": tickets.who_judges(t)}

  def drive(self, name: str) -> dict | None:
    found = book.rows(self.db, "select * from drives where drive=?", name)
    if not found:
      return None
    listed = book.rows(self.db, "select * from moments where drive=? order by t", name)
    return found[0] | {"card": self.card(found[0]["card"]), "moments": [self.moment(m) for m in listed]}

  def around(self, ident: str) -> dict | None:
    m = self.one("moments", ident)
    if m is None:
      return None
    out = self.moment(m) | {"signals": evidence.around(m["drive"], m["t"]), "trials": [], "clip_start": min(evidence.BEFORE, 60 * m["minute"] + m["second"])}
    signals = out["signals"]
    if signals is not None and (first := self.first_slot(m["drive"])) is not None:
      for t in book.rows(self.db, "select id, name, verdict, folder from trials order by id desc limit 8"):
        if (trace := trial.trace_around(Path(t["folder"]), m["drive"], first + round(m["t"] / DT))) is not None:
          out["trials"].append({"id": t["id"], "name": t["name"], "verdict": t["verdict"]} | trace)
        if len(out["trials"]) >= 2:
          break
    return out

  def first_slot(self, drive: str) -> int | None:
    folder = evidence.hosts.HOME / "signals" / drive
    firsts = []
    for path in folder.glob("*.json"):
      try:
        firsts.append(json.loads(path.read_text(encoding="utf-8"))["first"])
      except (OSError, ValueError, KeyError):
        continue
    return min(firsts) // 100_000_000 if firsts else None

  def trial(self, ident: str) -> dict | None:
    t = self.one("trials", ident)
    if t is None:
      return None
    names = {k: tickets.SPLIT[k][1] for k in t["result"].get("tickets", {}) if k in tickets.SPLIT}
    words = {n: {"words": m.words, "unit": m.unit, "digits": m.digits, "part": m.part} for n, m in score.MEASURES.items()}
    said = book.rows(self.db, "select at, by, said, note from approvals where trial=? order by id desc", t["id"])
    for x in t["result"].get("tickets", {}).values():
      for m in x["moments"]:
        row = self.db.execute(
          "select id from moments where drive=? and kind=? and minute=? and abs(second-?)<0.2", (m["drive"], m["kind"], m["minute"], m["second"])
        )
        found = row.fetchone()
        m["id"] = found["id"] if found else None
    can = t["verdict"] in ("win", "mixed")
    return t | {"names": names, "words": words, "approvals": said, "approved": approve.approved(self.db, t["id"]), "can_approve": can,
                "gate": approve.gate_of(t["after"]["commit"]) if can else ""}  # fmt: skip

  def comfort(self) -> dict:
    try:
      learned = json.loads((evidence.HOME / "profile.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
      learned = {}
    return {
      "profiles": learned,
      "tastes": {k: {"words": t.words, "unit": t.unit, "usual": t.usual} for k, t in profile.TASTES.items()},
      "enough": profile.ENOUGH,
      "drives": profile.DRIVES,
    }

  def answer(self, path: str, q: dict[str, str]):
    match path:
      case "/api/overview":
        return self.overview()
      case "/api/ticket":
        return self.ticket(q.get("id", ""))
      case "/api/drive":
        return self.drive(q.get("drive", ""))
      case "/api/moment":
        return self.around(q.get("id", ""))
      case "/api/trial":
        return self.trial(q.get("id", ""))
      case "/api/comfort":
        return self.comfort()
    return None

  def clip(self, ident: str) -> Path | None:
    m = self.one("moments", ident)
    return m and evidence.clip(m["drive"], m["minute"], m["second"])

  # *** to say something ***
  def change(self, path: str, said: dict) -> dict:
    def text(name: str, longest: int = 500) -> str:
      value = said.get(name, "")
      if not isinstance(value, str):
        raise Wrong(f"{name} has to be text")
      return value.strip()[:longest]

    match path:
      case "/api/rate":
        m = self.one("moments", str(said.get("moment", "")))
        if m is None:
          raise Wrong("that moment isn't there anymore")
        shown = self.moment(m)
        if text("said") not in shown["choices"]:
          raise Wrong("one of: " + ", ".join(shown["choices"]))
        with self.db:
          self.db.execute("delete from ratings where drive=? and abs(t-?)<0.3 and by=?", (m["drive"], m["t"], text("by", 40).lower()))
          self.db.execute(
            "insert into ratings(at,drive,t,about,said,by,note) values(?,?,?,?,?,?,?)",
            (book.now(), m["drive"], m["t"], shown["about"] or m["kind"], text("said"), text("by", 40).lower(), text("note")),
          )
        tickets.update(self.db)
        profile.learn(self.db)
        return self.moment(m)
      case "/api/ticket-state":
        if text("state") not in ("open", "parked"):  # the others follow from what happens
          raise Wrong("a ticket can be opened again or parked here")
        if (t := self.one("tickets", str(said.get("id", "")))) is None:
          raise Wrong("no such ticket")
        tickets.set_state(self.db, t["id"], text("state"), text("note"))
        return {"ok": True}
      case "/api/approve":
        approve.approve(self.db, int(said.get("trial") or 0), text("typed", 40), text("by", 60), text("note"))
        return {"ok": True}
      case "/api/withdraw":
        approve.withdraw(self.db, int(said.get("trial") or 0), text("by", 60))
        return {"ok": True}
    raise Wrong("no such thing to do")


def handler(dream: Dream) -> type[BaseHTTPRequestHandler]:
  allowed = {f"127.0.0.1:{dream.port}", f"localhost:{dream.port}"}

  class Handler(BaseHTTPRequestHandler):
    server_version, sys_version = "dream", ""

    def mine(self, changes: bool = False) -> bool:
      # another website could reach this port through the browser, or by giving its own name this address
      if self.headers.get("Host") not in allowed or self.headers.get("Sec-Fetch-Site", "none") not in ("none", "same-origin"):
        return False
      if not changes:
        return True
      origin = self.headers.get("Origin", "")
      return origin.removeprefix("http://") in allowed and secrets.compare_digest(self.headers.get("X-Dream", ""), dream.key)

    def do_GET(self) -> None:
      if not self.mine():
        return self.reply(HTTPStatus.FORBIDDEN, b"no", "text/plain")
      url = urlsplit(self.path)
      q = {k: v[0] for k, v in parse_qs(url.query).items()}
      if (file := FILES.get(url.path)) and file.is_file():
        body = file.read_bytes()
        return self.reply(HTTPStatus.OK, body.replace(b"PAGE_KEY", dream.key.encode()) if url.path == "/" else body, KINDS[file.suffix])
      try:
        with dream.lock:
          if url.path == "/clip":
            path = dream.clip(q.get("id", ""))
          else:
            value = dream.answer(url.path, q)
        if url.path == "/clip":
          return self.video(path)
      except Exception as e:  # nothing of the content in the answer
        return self.reply(HTTPStatus.INTERNAL_SERVER_ERROR, json.dumps({"error": type(e).__name__}).encode(), "application/json")
      if value is None:
        return self.reply(HTTPStatus.NOT_FOUND, b"{}", "application/json")
      self.reply(HTTPStatus.OK, json.dumps(value).encode(), "application/json")

    def do_POST(self) -> None:
      if not self.mine(changes=True):
        length = self.headers.get("Content-Length") or "0"
        if length.isdecimal() and int(length) <= LONGEST:
          self.rfile.read(int(length))  # unread, Windows breaks the connection before the answer is there
        return self.reply(HTTPStatus.FORBIDDEN, b"no", "text/plain")
      try:
        size = int(self.headers.get("Content-Length") or 0)
        if size > LONGEST:
          raise Wrong("too long")
        said = json.loads(self.rfile.read(size))
        if not isinstance(said, dict):
          raise Wrong("not a request")
        with dream.lock:
          value = dream.change(urlsplit(self.path).path, said)
      except (Wrong, approve.Refused, ValueError) as e:
        return self.reply(HTTPStatus.BAD_REQUEST, json.dumps({"error": str(e)}).encode(), "application/json")
      except Exception as e:
        return self.reply(HTTPStatus.INTERNAL_SERVER_ERROR, json.dumps({"error": type(e).__name__}).encode(), "application/json")
      self.reply(HTTPStatus.OK, json.dumps(value).encode(), "application/json")

    def video(self, path: Path | None) -> None:
      """With ranges, or a browser can't jump in it."""
      if path is None:
        return self.reply(HTTPStatus.NOT_FOUND, b"", "text/plain")
      data = path.read_bytes()
      m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
      if not m or not any(m.groups()):
        return self.reply(HTTPStatus.OK, data, KINDS[".mp4"], {"Accept-Ranges": "bytes"})
      a = int(m[1]) if m[1] else max(len(data) - int(m[2]), 0)
      b = min(int(m[2]), len(data) - 1) if m[1] and m[2] else len(data) - 1
      if a > b:
        return self.reply(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE, b"", "text/plain", {"Content-Range": f"bytes */{len(data)}"})
      self.reply(HTTPStatus.PARTIAL_CONTENT, data[a : b + 1], KINDS[".mp4"], {"Accept-Ranges": "bytes", "Content-Range": f"bytes {a}-{b}/{len(data)}"})

    def reply(self, status: HTTPStatus, body: bytes, kind: str, more: dict[str, str] | None = None) -> None:
      self.send_response(status)
      for name, value in {**HEADERS, "Content-Type": kind, "Content-Length": str(len(body)), **(more or {})}.items():
        self.send_header(name, value)
      self.end_headers()
      try:
        self.wfile.write(body)
      except ConnectionError:
        pass

    def log_message(self, *args) -> None:
      pass

  return Handler


def serve(port: int = PORT) -> None:
  server = ThreadingHTTPServer(("127.0.0.1", port), handler(Dream(port=port)))
  server.daemon_threads = True
  print(f"http://127.0.0.1:{port}", flush=True)
  try:
    server.serve_forever()
  except KeyboardInterrupt:
    pass
