"""The page about all agents, on this computer only: http://127.0.0.1:8377

  python -m openpilot.tools.whiskers.pipeline ops

It answers only GET, has no button that changes anything, listens only on this computer, and refuses requests that another website makes through the browser.
It isn't meant for the internet: conversations hold more than redact.py can know about. docs/whiskerspilot/PIPELINE.md says what that would take.
"""

from __future__ import annotations

import json
import mimetypes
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
FILES = {"/": "index.html", "/ops.js": "ops.js", "/ops.css": "ops.css"}
HEADERS = {
  "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; " +
  "form-action 'none'; frame-ancestors 'none'",
  "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store", "Cross-Origin-Resource-Policy": "same-origin",
}  # fmt: skip
LOW_DISK = 20e9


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
  """The newest gate of each branch."""
  found: dict[str, dict] = {}
  for path in sorted(gate.EVIDENCE.glob("*/*/result.json"), key=lambda p: p.stat().st_mtime, reverse=True):
    try:
      r = json.loads(path.read_text(encoding="utf-8"))
      checks = {n: {"state": c["state"], "why": c.get("why") or "; ".join(c.get("new", [])[:3])} for n, c in r["checks"].items()}
      found.setdefault(r["branch"], {"branch": r["branch"], "commit": r["commit"][:9], "at": r["at"], "ready": r["ready"], "checks": checks})
    except (OSError, ValueError, KeyError, TypeError):
      continue
  return list(found.values())


class Ops:
  def __init__(self, sources: Sources | None = None, port: int = PORT):
    self.sources = sources or Sources(notes=hosts.HOME / "ops-looked-through.json")
    self.port = port
    self.sessions = Kept(self.sources.sessions, 2.5)
    self.branches = Kept(branches, 45)
    self.results = Kept(results, 10)
    self.gaming = Kept(gate.gaming, 30)

  def alerts(self, sessions: list[dict], tests: list[dict], heads: dict[str, str]) -> list[dict]:
    now = time.time()  # noqa: TID251
    out = [
      {"kind": s["state"], "text": f"{s['name']}: {s['why']}", "session": s["id"]}
      for s in sessions
      if s["state"] in ("blocked", "failed") and now - s["updated"] < 2 * 86400
    ]
    out += [{"kind": "failed", "text": f"{s['name']}: {s['why']}", "session": s["id"]} for s in sessions if s["state"] in ("working", "idle") and s["why"]]
    text = self.sources.redact
    out += [
      {"kind": "failed", "text": f"{t['branch']}: {n} failed. {text(c['why'])}", "session": ""}
      for t in tests
      for n, c in t["checks"].items()
      if c["state"] == "failed" and heads.get(t["branch"], t["commit"]) == t["commit"]
    ]  # a newer commit may have fixed it
    if (free := shutil.disk_usage(Path.home()).free) < LOW_DISK:
      out.append({"kind": "failed", "text": f"Only {free / 1e9:.0f} GB left on this computer's disk.", "session": ""})
    return out

  def overview(self) -> dict:
    sessions, tests, trees = self.sessions(), self.results(), self.branches()
    text = self.sources.redact
    return {
      "at": time.time(),  # noqa: TID251 - a date
      "sessions": sessions, "alerts": self.alerts(sessions, tests, {b["name"]: b["commit"] for b in trees}),
        "gaming": self.gaming(), "dsh": "http://127.0.0.1:3088/",
      "branches": [b | {"subject": text(b["subject"])} for b in trees],
      "tests": [t | {"checks": {n: c | {"why": text(c["why"])} for n, c in t["checks"].items()}} for t in tests],
    }  # fmt: skip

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
        return self.sources.search(q.get("q", "")[:200], q.get("id") or None)
      case "/api/plans":
        return self.sources.plans()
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
      if name := FILES.get(url.path):
        return self.reply(HTTPStatus.OK, (WEB / name).read_bytes(), f"{mimetypes.guess_type(name)[0]}; charset=utf-8")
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
  ops = Ops(port=port)
  server = ThreadingHTTPServer(("127.0.0.1", port), handler(ops))
  threading.Thread(target=ops.sources.look_through, daemon=True).start()
  server.daemon_threads = True
  print(f"http://127.0.0.1:{port}", flush=True)
  try:
    server.serve_forever()
  except KeyboardInterrupt:
    pass
