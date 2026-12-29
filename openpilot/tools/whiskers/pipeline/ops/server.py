"""The page about all agents, on this computer only: http://127.0.0.1:8377

  python -m openpilot.tools.whiskers.pipeline ops

It answers only GET, has no button that changes anything, listens only on this computer, and refuses requests that another website makes through the browser.
For a phone there is public.py, behind a sign-in.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from openpilot.tools.whiskers.pipeline import gate, hosts
from openpilot.tools.whiskers.pipeline.ops.sources import Sources

PORT = 8377
WEB = Path(__file__).resolve().parent / "web"
CLOUD = WEB.parents[2] / "cloud" / "web" / "assets"  # the same look
FILES = {"/": WEB / "index.html", "/ops.js": WEB / "ops.js", "/ops.css": WEB / "ops.css",
         "/badge.webp": CLOUD / "badge.webp", "/inter.woff2": CLOUD / "inter.woff2",
         "/icon.png": WEB / "icon-192.png",
         "/manifest.webmanifest": WEB / "manifest.webmanifest",
         **{f"/icon-{n}.png": WEB / f"icon-{n}.png" for n in (180, 192, 512)}}  # fmt: skip
KINDS = {".webmanifest": "application/manifest+json",
         ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".webp": "image/webp", ".png": "image/png", ".woff2": "font/woff2"}
HEADERS = {
  "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; manifest-src 'self'; worker-src 'self'; " +
  "img-src 'self' data:; font-src 'self'; base-uri 'none'; " +
  "form-action 'none'; frame-ancestors 'none'",
  "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
  "Cache-Control": "no-store", "Cross-Origin-Resource-Policy": "same-origin",
}  # fmt: skip
LOW_DISK = 20e9
LOG_END = 200_000
RUNS = 60


def web_version() -> str:
  """Changes with the page, so an open tab notices that it is an old one, and no cache can hand out old files under a new address."""
  shared = [CLOUD.parent / "common.js", CLOUD.parent / "login.js"]  # what WhiskersCloud's sign-in shares with public.py's
  texts = [p for p in sorted(WEB.iterdir()) if p.suffix != ".png"]
  return hashlib.sha256(b"".join(p.read_bytes() for p in texts + shared)).hexdigest()[:12]


def program_version() -> str:
  return hashlib.sha256(b"".join(p.read_bytes() for p in sorted(WEB.parent.glob("*.py")))).hexdigest()[:12]


class Kept:
  """The last answer, made again when it is older than so many seconds."""

  def __init__(self, make, seconds: float):
    self.make, self.seconds, self.at, self.value = make, seconds, float("-inf"), None
    self.lock = threading.Lock()

  def __call__(self):
    with self.lock:
      if time.monotonic() - self.at > self.seconds:
        self.value, self.at = self.make(), time.monotonic()
      return self.value


def branches(repo: Path = hosts.REPO) -> list[dict]:
  fields = (
    "%(refname:short)%09%(objectname:short=9)%09%(committerdate:unix)%09%(ahead-behind:origin/whiskerspilot)%09%(upstream:track)%09%(worktreepath)%09%(subject)"
  )
  try:
    text = gate.git("for-each-ref", "--sort=-committerdate", f"--format={fields}", "refs/heads/whiskerspilot*", cwd=repo)
    remote = gate.git("remote", "get-url", "origin", cwd=repo)
  except (subprocess.CalledProcessError, OSError):
    return []
  m = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?$", remote)
  out = []
  for line in text.splitlines():
    name, commit, at, counts, track, tree, subject = line.split("\t", 6)
    ahead, _, behind = counts.partition(" ")
    pushed = "gone" not in track and "ahead" not in track
    out.append({"name": name, "commit": commit, "at": int(at), "ahead": int(ahead or 0), "behind": int(behind or 0), "pushed": pushed,
      "tree": Path(tree).name if tree else "",
                "subject": subject, "link": f"https://github.com/{m[1]}/compare/whiskerspilot...{name}" if m and name != "whiskerspilot" else ""})  # fmt: skip
  return out


def results() -> list[dict]:
  """Every gate, the newest first. A folder without a result is one that still runs, or was cut off."""
  found = []
  for folder in sorted(gate.EVIDENCE.glob("*/*/"), key=lambda p: p.stat().st_mtime, reverse=True)[:RUNS]:
    run = {"id": f"{folder.parent.name}/{folder.name}", "branch": folder.parent.name, "commit": folder.name[:9], "at": folder.stat().st_mtime, "ready": False,
           "finished": False, "checks": {}}  # fmt: skip
    logs = {p.stem for p in folder.glob("*.log")}
    try:
      r = json.loads((folder / "result.json").read_text(encoding="utf-8"))
      run |= {"branch": r["branch"], "at": r["at"], "ready": r["ready"], "finished": True}
      run["checks"] = {n: {"state": c["state"], "why": c.get("why") or "; ".join(c.get("new", [])[:3]), "seconds": c.get("seconds"), "log": n in logs}
                       for n, c in r["checks"].items()}  # fmt: skip
    except (OSError, ValueError, KeyError, TypeError):
      run["checks"] = {n: {"state": "unknown", "why": "", "seconds": None, "log": True} for n in sorted(logs)}
    found.append(run)
  return sorted(found, key=lambda r: -r["at"])


def log_file(run: str, check: str) -> Path | None:
  """Only a log that is there by listing, so no way out of the folder."""
  return next((p for p in gate.EVIDENCE.glob("*/*/*.log") if f"{p.parent.parent.name}/{p.parent.name}" == run and p.stem == check), None)


class Ops:
  def __init__(self, sources: Sources | None = None, port: int = PORT):
    self.sources = sources or Sources(notes=hosts.HOME / "ops-looked-through.json")
    self.port = port
    self.sessions = Kept(self.sources.sessions, 2.5)
    self.branches = Kept(branches, 45)
    self.results = Kept(results, 10)
    self.gaming = Kept(gate.gaming, 30)
    self.plans = Kept(self.sources.plans, 10)
    self.program = program_version()
    self.changed = Kept(lambda: program_version() != self.program, 10)

  def alerts(self, tests: list[dict]) -> list[dict]:
    """What needs a person and isn't a session: those have their own place on the page."""
    text = self.sources.redact
    out = [
      {"kind": "failed", "text": f"{t['branch']}: {n} failed. {text(c['why'])}", "page": "tests"}
      for t in tests
      if t["newest"]
      for n, c in t["checks"].items()
      if c["state"] == "failed"
    ]
    if (free := shutil.disk_usage(Path.home()).free) < LOW_DISK:
      out.append({"kind": "failed", "text": f"Only {free / 1e9:.0f} GB left on this computer's disk.", "page": ""})
    if self.changed():
      out.append({"kind": "limit", "text": "This page's program was updated. Stop it and start it again: pipeline ops", "page": ""})
    return out

  def tests(self) -> list[dict]:
    """newest: a run of the newest commit of a branch that is still there. Anything else says little about now."""
    heads, text, seen, out = {b["name"]: b["commit"] for b in self.branches()}, self.sources.redact, set(), []
    for t in self.results():
      newest = t["branch"] not in seen and bool(t["commit"]) and heads.get(t["branch"], "").startswith(t["commit"][:9])
      seen |= {t["branch"]} if t["finished"] else set()
      out.append(t | {"newest": newest, "checks": {n: c | {"why": text(c["why"])} for n, c in t["checks"].items()}})
    return out

  def overview(self) -> dict:
    tests, text = self.tests(), self.sources.redact
    known = {b["name"] for b in self.branches()}  # a session's branch is a guess from the folders it used
    sessions = [s | {"tree": next((n for n in (s["tree"], f"whiskerspilot-{s['tree']}") if n in known), "")} for s in self.sessions()]
    return {
      "at": time.time(),  # noqa: TID251 - a date
      "version": web_version(), "sessions": sessions, "alerts": self.alerts(tests), "gaming": self.gaming(), "dsh": "http://127.0.0.1:3088/",
      "branches": [b | {"subject": text(b["subject"])} for b in self.branches()], "tests": tests,
    }  # fmt: skip

  def log(self, run: str, check: str) -> dict | None:
    if (path := log_file(run, check)) is None:
      return None
    size = path.stat().st_size
    with open(path, "rb") as f:
      f.seek(max(size - LOG_END, 0))
      raw = f.read()
    return {"text": self.sources.redact(raw.decode("utf-8", "replace")), "whole": size <= LOG_END}

  def search(self, words: str, which: str | None, everything: bool = False) -> dict:
    """In one conversation, or in conversations, plans, branches, tests and their logs: of this project, or of all."""
    found = self.sources.search(words, which, everything=everything)
    wanted = words.lower().strip()
    if which or len(wanted) < 2:
      return found
    plans = [p for p in self.sources.plans(wanted) if everything or p["ours"]][:20]
    more = [{"kind": "plan", "id": p["name"], "name": p["title"], "at": p["updated"], "text": p["text"], "session": p["session"]} for p in plans]
    for b in self.branches():
      if wanted in (line := self.sources.redact(f"{b['name']} {b['subject']} {b['tree']}")).lower():
        more.append({"kind": "branch", "id": b["name"], "name": b["name"], "at": b["at"], "text": line})
    for t in self.tests()[:20]:
      for name, c in t["checks"].items():
        text = (self.log(t["id"], name) or {"text": ""})["text"] if c["log"] else ""
        line = next((x for x in (f"{name} {c['state']} {c['why']}", *text.splitlines()) if wanted in x.lower()), None)
        if line is not None:
          more.append({"kind": "test", "id": t["id"], "check": name, "name": f"{t['branch']}, {name}", "at": t["at"], "text": line[:300]})
    return found | {"hits": more + found["hits"]}

  def answer(self, path: str, q: dict[str, str]):
    def number(name: str) -> int | None:
      return int(q[name]) if q.get(name, "").isdigit() else None

    match path:
      case "/api/overview":
        return self.overview()
      case "/api/chat":
        chat = self.sources.chat(q.get("id", ""), number("before"), number("after"))
        return chat and chat | {
          "agents": self.sources.agents(q["id"].split(":", 1)[1]) if q["id"].startswith("claude:") and "/" not in q["id"] and "after" not in q else []
        }
      case "/api/search":
        return self.search(q.get("q", "")[:200], q.get("id") or None, q.get("all") == "1")
      case "/api/plans":
        return self.plans()
      case "/api/log":
        return self.log(q.get("run", ""), q.get("check", ""))
      case "/api/plan":
        text = self.sources.plan(q.get("name", ""))
        return None if text is None else {"text": text}
    return None


def handler(ops: Ops) -> type[BaseHTTPRequestHandler]:
  allowed = {f"127.0.0.1:{ops.port}", f"localhost:{ops.port}"}

  class Handler(BaseHTTPRequestHandler):
    server_version, sys_version = "ops", ""

    def do_GET(self) -> None:
      # another website could reach this port through the browser, or by giving its own name this address
      if self.headers.get("Host") not in allowed or self.headers.get("Sec-Fetch-Site", "none") not in ("none", "same-origin"):
        return self.reply(HTTPStatus.FORBIDDEN, b"no", "text/plain")
      url = urlsplit(self.path)
      if (file := FILES.get(url.path)) and file.is_file():
        body = file.read_bytes()
        if url.path == "/":
          body = body.replace(b"VERSION", web_version().encode())
        return self.reply(HTTPStatus.OK, body, KINDS[file.suffix] + ("; charset=utf-8" if file.parent == WEB else ""))
      try:
        value = ops.answer(url.path, {k: v[0] for k, v in parse_qs(url.query).items()})
      except Exception as e:  # nothing of the content in the answer
        return self.reply(HTTPStatus.INTERNAL_SERVER_ERROR, json.dumps({"error": type(e).__name__}).encode(), "application/json")
      if value is None:
        return self.reply(HTTPStatus.NOT_FOUND, b"{}", "application/json")
      self.reply(HTTPStatus.OK, json.dumps(value).encode(), "application/json")

    def reply(self, status: HTTPStatus, body: bytes, kind: str) -> None:
      self.send_response(status)
      for name, value in {**HEADERS, "Content-Type": kind, "Content-Length": str(len(body))}.items():
        self.send_header(name, value)
      self.end_headers()
      try:
        self.wfile.write(body)
      except ConnectionError:
        pass

    def log_message(self, *args) -> None:  # searches would end up in a log
      pass

  return Handler


def serve(port: int = PORT) -> None:
  from openpilot.tools.whiskers.pipeline.ops import public

  ops = Ops(port=port)
  server = ThreadingHTTPServer(("127.0.0.1", port), handler(ops))

  def begin() -> None:  # the list first: somebody waits for that
    ops.overview()
    ops.sources.look_through()

  threading.Thread(target=begin, daemon=True).start()
  server.daemon_threads = True
  print(f"http://127.0.0.1:{port}", flush=True)
  if (outside := public.start(ops)) is not None:
    print(f"https://{outside.host}, for who signs in", flush=True)
  try:
    server.serve_forever()
  except KeyboardInterrupt:
    pass
