"""The page about all agents, on this computer only: http://127.0.0.1:8377

  python -m openpilot.tools.whiskers.pipeline ops

It answers only GET, has no button that changes anything, listens only on this computer, and refuses requests that another website makes through the browser.
For a phone there is public.py, behind a sign-in. That is a process of its own, which asks this one: reading what the agents left can take a minute on a busy
computer, and a phone doesn't wait that long. keeper.py starts both.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
import subprocess
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from openpilot.tools.whiskers.pipeline import archive, gate, hosts
from openpilot.tools.whiskers.pipeline.ops import hardware, improvements, progress
from openpilot.tools.whiskers.pipeline.ops.sources import REPO, Sources, excerpt, read_json

PORT = 8377
WEB = Path(__file__).resolve().parent / "web"
CLOUD = WEB.parents[2] / "cloud" / "web" / "assets"  # the same look
FILES = {"/": WEB / "index.html", "/ops.js": WEB / "ops.js", "/hardware.js": WEB / "hardware.js", "/ops.css": WEB / "ops.css",
         "/eps-box": WEB / "eps-box.html",
         "/badge.webp": CLOUD / "badge.webp", "/inter.woff2": CLOUD / "inter.woff2",
         "/icon.png": WEB / "icon-192.png",
         "/manifest.webmanifest": WEB / "manifest.webmanifest",
         **{f"/icon-{n}.png": WEB / f"icon-{n}.png" for n in (180, 192, 512)},
         **{f"/eps-box-3d/{p.name}": p for p in sorted((WEB / "eps-box-3d").glob("*")) if p.is_file()}}  # fmt: skip
# The EPS box wiring guide is a 3D page of its own with its script and style inline and one web font, so it gets a policy of its own.
# It is the only page allowed to run its own script and style, and the only thing it may reach is that font.
EPS_BOX_CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline' https://fonts.googleapis.com; img-src data:; "
               "font-src https://fonts.gstatic.com; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")  # fmt: skip
KINDS = {".webmanifest": "application/manifest+json",
         ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".webp": "image/webp", ".png": "image/png", ".woff2": "font/woff2",
         ".3mf": "model/3mf", ".stl": "model/stl", ".zip": "application/zip"}
HEADERS = {
  "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; manifest-src 'self'; worker-src 'self'; " +
  "img-src 'self' data:; media-src 'self'; font-src 'self'; base-uri 'none'; " +
  "form-action 'none'; frame-ancestors 'none'",
  "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
  "Cache-Control": "no-store", "Cross-Origin-Resource-Policy": "same-origin",
}  # fmt: skip
LOW_DISK = 40e9  # on 2026-12-30 it lost 44 GB in 6.5 hours
QUIET = 2 * 3600.0  # s without a new file in the archive
LOG_END = 200_000
RUNS = 60
FIRST, MOMENT, STALE = 8.0, 1.0, 10.0  # seconds: for the first answer of all, and for one that is late by more than STALE


_version: tuple[list, str] = [], ""


def web_version() -> str:
  """Changes with the page, so an open tab notices that it is an old one, and no cache can hand out old files under a new address."""
  shared = [CLOUD.parent / "common.js", CLOUD.parent / "login.js"]  # what WhiskersCloud's sign-in shares with public.py's
  texts = [p for p in sorted(WEB.iterdir()) if p.suffix != ".png" and p.is_file()]
  global _version
  stamp = [(str(p), s.st_mtime_ns, s.st_size) for p in texts + shared for s in [p.stat()]]
  if _version[0] != stamp:  # each list asks for this
    _version = stamp, hashlib.sha256(b"".join(p.read_bytes() for p in texts + shared)).hexdigest()[:12]
  return _version[1]


def program_version() -> str:
  return hashlib.sha256(b"".join(p.read_bytes() for p in sorted(WEB.parent.glob("*.py")))).hexdigest()[:12]


class LocalServer(ThreadingHTTPServer):
  daemon_threads = True
  request_queue_size = 64
  # on Windows that would let a second program take the same port, and each request would go to one of the two
  allow_reuse_address = sys.platform != "win32"

  def handle_error(self, request, client_address) -> None:
    if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):  # browsers and phones drop connections all the time
      super().handle_error(request, client_address)


class Busy(Exception):
  """There is no answer yet, and it would take too long to wait for it."""


class Kept:
  """The last answer. When it is older than so many seconds a thread of its own makes a new one, and nobody waits for that: on 2026-12-29 one took more
  than a minute, and with a game running whoever asked at the wrong moment was the one who waited. Only the very first is waited for, and one that nobody
  wanted for a while gets a moment to be replaced."""

  def __init__(self, make, seconds: float):
    self.make, self.seconds, self.at, self.value = make, seconds, float("-inf"), None
    self.began: float | None = None  # when the one that is being made was begun
    self.error: Exception | None = None  # of the last try
    self.waited = False  # somebody gave this one its moment already
    self.news = threading.Condition()

  def begin(self) -> None:
    """A new one, if it is time for that."""
    with self.news:
      if self.began is None and self.age() > self.seconds:
        self.began, self.waited = time.monotonic(), False
        threading.Thread(target=self._renew, daemon=True).start()

  def _renew(self) -> None:
    value, error = None, None
    try:
      value = self.make()
    except Exception as e:  # the last answer stays. Nothing of the content in the log
      error = e
      print(f"couldn't read {getattr(self.make, '__name__', 'something')}: {type(e).__name__}", file=sys.stderr, flush=True)
    with self.news:
      if error is None:
        self.value, self.at = value, time.monotonic()
      self.error, self.began = error, None
      self.news.notify_all()

  def __call__(self):
    self.begin()
    with self.news:
      first = self.at == float("-inf")
      if first or (self.age() > self.seconds + STALE and not self.waited):
        if not self.news.wait_for(lambda: self.began is None, FIRST if first else MOMENT):
          self.waited = True
      if self.at == float("-inf"):
        raise self.error or Busy
      return self.value

  def age(self) -> float:
    return time.monotonic() - self.at

  def busy(self) -> float:
    """For how many seconds it has been made now."""
    return 0.0 if (began := self.began) is None else time.monotonic() - began


def branches(repo: Path = REPO) -> list[dict]:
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


def archive_trouble(now: float | None = None, where: Path | None = None, ran: Path | None = None) -> str:
  """Whether the archive has stood still for QUIET though recordings wait, or nobody has looked for new ones. A parked car with everything saved is fine."""
  now = time.time() if now is None else now  # noqa: TID251
  try:
    where = where or archive.root()
    copied = max((p.stat().st_mtime for p in where.glob("0*--*/files/*")), default=0.0)
  except (archive.NotReady, OSError):
    return "The archive's disk isn't connected."
  waits, looked = (read_json(p) for p in (where / "room.json", ran or hosts.HOME / "collected.json"))
  waits, looked = (x if isinstance(x, int | float) else 0.0 for x in (waits.get("waits"), looked.get("at")))
  if now - max(copied, looked) > QUIET:
    return f"The PC hasn't looked for new recordings for {(now - max(copied, looked)) / 3600:.0f} hours." if looked else ""
  if waits >= 1e8 and now - copied > QUIET:
    return f"Nothing was copied to the archive for {(now - copied) / 3600:.0f} hours, and {waits / 1e9:.1f} GB are only on the 3X."
  return ""


class Ops:
  def __init__(self, sources: Sources | None = None, port: int = PORT):
    self.sources = sources or Sources(notes=hosts.HOME / "ops-looked-through.json")
    self.port = port
    self.sessions = Kept(self.sources.sessions, 2.5)
    self.branches = Kept(branches, 45)
    self.results = Kept(results, 10)
    self.gaming = Kept(gate.gaming, 30)
    self.plans = Kept(self.sources.plans, 10)
    self.runs = Kept(progress.tests, 240)
    self.threex = Kept(progress.device, 200)
    self.progress = Kept(self.versions, 120)  # for the Improvements page. It reads the file, nobody waits for this
    self.archive = Kept(archive_trouble, 60)
    self.program = program_version()
    self.changed = Kept(lambda: program_version() != self.program, 10)

  def versions(self) -> dict:
    try:
      runs = self.runs()
    except Exception:  # GitHub can't be asked: everything else is known without it
      runs = {}
    try:
      progress.fetch()
    except Exception:  # without a connection the branches of this PC still count
      pass
    return progress.look(runs, self.sources.redact, threex_=self.threex())

  @property
  def kept(self) -> list[Kept]:
    return [k for k in vars(self).values() if isinstance(k, Kept)]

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
    if trouble := self.archive():
      out.append({"kind": "failed", "text": trouble, "page": ""})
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
    for k in self.kept:  # side by side, not one after the other
      k.begin()
    tests, text = self.tests(), self.sources.redact
    known = {b["name"] for b in self.branches()}  # a session's branch is a guess from the folders it used
    sessions = [s | {"tree": next((n for n in (s["tree"], f"whiskerspilot-{s['tree']}") if n in known), "")} for s in self.sessions()]
    age = self.sessions.age()
    return {
      "at": time.time() - age, "age": round(age),  # noqa: TID251 - when that was so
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
          more.append({"kind": "test", "id": t["id"], "check": name, "name": f"{t['branch']}, {name}", "at": t["at"],
                       "text": excerpt(line, line.lower().find(wanted))})  # fmt: skip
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
      case "/api/improvements":
        return improvements.listing()
      case "/api/goals":
        return improvements.goals()
      case "/api/hardware":
        return hardware.listing()
      case "/api/log":
        return self.log(q.get("run", ""), q.get("check", ""))
      case "/api/plan":
        text = self.sources.plan(q.get("name", ""))
        return None if text is None else {"text": text}
    return None


class View:
  """What of the page may leave this computer. It is asked for under /phone, by public.py."""

  def __init__(self, ops: Ops):
    self.ops = ops

  @property
  def everything(self) -> bool:
    return read_json(self.ops.sources.chosen).get("public_all") is True

  def mine(self, session: str) -> bool:
    session = session.partition("/")[0]
    return self.everything or any(s["ours"] for s in self.ops.sessions() if s["id"] == session) or self.ops.sources.ours(session)

  def answer(self, path: str, q: dict[str, str]):
    everything = self.everything
    if everything and path != "/api/overview":
      return self.ops.answer(path, q)
    match path:
      case "/api/overview":
        value = {k: v for k, v in self.ops.overview().items() if k != "dsh"}
        return value | {"sessions": [s for s in value["sessions"] if everything or s["ours"]], "only": not everything}
      case "/api/chat":
        return self.ops.answer(path, q) if self.mine(q.get("id", "")) else None
      case "/api/search":
        if q.get("id") and not self.mine(q["id"]):
          return None
        return self.ops.answer(path, {k: v for k, v in q.items() if k != "all"})
      case "/api/plans":
        return [p for p in self.ops.plans() if p["ours"]]
      case "/api/plan":
        return self.ops.answer(path, q) if any(p["ours"] and p["name"] == q.get("name") for p in self.ops.plans()) else None
      case "/api/log":
        return self.ops.answer(path, q)
    return None


def handler(ops: Ops) -> type[BaseHTTPRequestHandler]:
  allowed, view = {f"127.0.0.1:{ops.port}", f"localhost:{ops.port}"}, View(ops)

  class Handler(BaseHTTPRequestHandler):
    server_version, sys_version = "ops", ""
    timeout = 20  # a browser that opens a connection and says nothing

    def do_GET(self) -> None:
      # another website could reach this port through the browser, or by giving its own name this address
      if self.headers.get("Host") not in allowed or self.headers.get("Sec-Fetch-Site", "none") not in ("none", "same-origin"):
        return self.reply(HTTPStatus.FORBIDDEN, b"no", "text/plain")
      url = urlsplit(self.path)
      if (file := FILES.get(url.path)) and file.is_file():
        body = file.read_bytes()
        if url.path == "/":
          body = body.replace(b"VERSION", web_version().encode())
        # The guide is the one page whose script is its own; the rest of the page keeps the strict policy in HEADERS
        more = {"Content-Security-Policy": EPS_BOX_CSP} if url.path == "/eps-box" else None
        return self.reply(HTTPStatus.OK, body, KINDS[file.suffix] + ("; charset=utf-8" if file.parent == WEB else ""), more)
      if url.path == "/health":  # for keeper.py: that it answers at all, and that nothing in it is stuck
        ops.progress.begin()  # keeper.py asks all day, so that what is on the Improvements page is never old
        return self.reply(HTTPStatus.OK, json.dumps({"busy": round(max(k.busy() for k in ops.kept), 1)}).encode(), "application/json")
      if url.path.startswith("/media/"):
        if (got := improvements.media(url.path.removeprefix("/media/"), self.headers.get("Range"))) is None:
          return self.reply(HTTPStatus.NOT_FOUND, b"{}", "application/json")
        status, body, kind, more = got
        return self.reply(HTTPStatus(status), body, kind, more)
      q = {k: v[0] for k, v in parse_qs(url.query).items()}
      try:
        if url.path.startswith("/phone/"):
          for word in json.loads(base64.b64decode(self.headers.get("X-Hide", "")) or b"[]"):  # wherever it was once typed into a conversation, it isn't shown
            ops.sources.redact.remember(str(word))
          value = view.answer(url.path.removeprefix("/phone"), q)
        else:
          value = ops.answer(url.path, q)
      except Busy:
        return self.reply(HTTPStatus.SERVICE_UNAVAILABLE, b'{"error": "This page is just starting. It goes on by itself."}', "application/json")
      except Exception as e:  # nothing of the content in the answer
        return self.reply(HTTPStatus.INTERNAL_SERVER_ERROR, json.dumps({"error": type(e).__name__}).encode(), "application/json")
      if value is None:
        return self.reply(HTTPStatus.NOT_FOUND, b"{}", "application/json")
      self.reply(HTTPStatus.OK, json.dumps(value).encode(), "application/json")

    def reply(self, status: HTTPStatus, body: bytes, kind: str, more: dict[str, str] | None = None) -> None:
      self.send_response(status)
      for name, value in {**HEADERS, "Content-Type": kind, "Content-Length": str(len(body)), **(more or {})}.items():
        self.send_header(name, value)
      try:
        self.end_headers()  # the first that is sent
        self.wfile.write(body)
      except ConnectionError:
        pass

    def log_message(self, *args) -> None:  # searches would end up in a log
      pass

  return Handler


def serve(port: int = PORT) -> None:
  ops = Ops(port=port)
  server = LocalServer(("127.0.0.1", port), handler(ops))

  def begin() -> None:  # the list first: somebody waits for that
    ops.overview()
    ops.sources.look_through()

  threading.Thread(target=begin, daemon=True).start()
  print(f"http://127.0.0.1:{port}", flush=True)
  try:
    server.serve_forever()
  except KeyboardInterrupt:
    pass
