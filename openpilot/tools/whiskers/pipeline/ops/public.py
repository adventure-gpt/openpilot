"""The agents page for a phone: a door of its own, which opens only for the one person who can sign in.

  pipeline ops password [--from-cloud]   who can sign in. --from-cloud takes the name and the hash of the password from WhiskersCloud
  pipeline ops public-on | public-off    through Tailscale Funnel, on port 8443 of this computer's name. Nothing else of this computer gets out
  pipeline ops status | sign-out         sign-out: everybody, everywhere

Tailscale takes the HTTPS off on this computer, so nobody in between can read along. Password, passkeys and sessions are WhiskersCloud's (cloud/account.py).
Like the page on the computer it only reads; and it only has this project's sessions, unless agents-page.json says {"public_all": true}.

It is a small process of its own, and never waits for the big one that reads the sessions (server.py): the page and the sign-in come from memory, and the list
is the last one there is, with its age. /health says "ok" to anybody, and nothing else. How it is really going is for who is signed in: /api/health.
"""

from __future__ import annotations

import base64
import contextlib
import ctypes
import getpass
import gzip
import hashlib
import hmac
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlencode, urlsplit, parse_qs

from openpilot.tools.whiskers.cloud import passkey
from openpilot.tools.whiskers.cloud.account import FRESH, SESSION_LIFE, Account, Limiter
from openpilot.tools.whiskers.cloud.store import Refused, now, write_json
from openpilot.tools.whiskers.pipeline import hosts
from openpilot.tools.whiskers.pipeline.ops import guide_only, hardware, improvements, server
from openpilot.tools.whiskers.pipeline.ops.sources import CHOSEN, read_json

PORT, OUTSIDE = 8378, 8443  # the dashboard's own tailnet address; 443 is the DeepSeek app's
GUIDE_PORT = 10000  # the only public thing: the EPS box guide and its files (Tailscale Funnel learns 443, 8443 and 10000)
FOLDER = hosts.CONFIG / "agents-page"  # account.json and sessions.json
STATUS = hosts.HOME / "agents-status.json"  # how it is going, by keeper.py
COOKIE = "__Host-agents"
AT_ONCE, READING = 48, 12  # requests, and those of them that may wait for the reader: the others always find room
PATIENCE = 45.0  # seconds for a conversation or a search. The page waits for 60
WATCHED, OFTEN, SELDOM = 90.0, 2.5, 30.0  # while somebody looks at the list it is asked for often, otherwise just enough to have one, and the reader awake
RECENT, MOMENT, FIRST = 6.0, 1.5, 8.0  # an older list gets a moment to be replaced by a new one, but nobody waits longer
IN_MEMORY = 48  # MB that Windows must not put on the disk
FORWARDED = ("/api/chat", "/api/search", "/api/plans", "/api/plan", "/api/log")
WEB, CLOUD = server.WEB, server.CLOUD
HTML, SCRIPT = "text/html; charset=utf-8", "text/javascript; charset=utf-8"
# what the page looks like, and what a phone asks for without the cookie when it puts it on its Home Screen. All of it is in the public repository
LOOKS = {
  "/login": (WEB / "login.html", HTML), "/account": (WEB / "account.html", HTML), "/login.js": (CLOUD.parent / "login.js", SCRIPT),
  "/common.js": (CLOUD.parent / "common.js", SCRIPT), "/account.js": (WEB / "account.js", SCRIPT), "/ops.js": (WEB / "ops.js", SCRIPT),
  "/hardware.js": (WEB / "hardware.js", SCRIPT),
  "/eps-box": (WEB / "eps-box.html", HTML),
  "/sw.js": (WEB / "sw.js", SCRIPT), "/ops.css": (WEB / "ops.css", "text/css; charset=utf-8"),
  "/manifest.webmanifest": (WEB / "manifest.webmanifest", "application/manifest+json"),
  "/badge.webp": (CLOUD / "badge.webp", "image/webp"), "/inter.woff2": (CLOUD / "inter.woff2", "font/woff2"),
  **{f"/{n}": (CLOUD / n, "image/webp") for n in ("driving.webp", "night.webp")},
  **{f"/icon-{n}.png": (WEB / f"icon-{n}.png", "image/png") for n in (180, 192, 512, "maskable-512")}, "/icon.png": (WEB / "icon-192.png", "image/png"),
  **{f"/{p.name}": (p, "image/png") for p in sorted(CLOUD.glob("launch-*.png"))},
  **{f"/eps-box-3d/{p.name}": (p, server.KINDS[p.suffix]) for p in sorted((WEB / "eps-box-3d").glob("*")) if p.is_file()},
}  # fmt: skip


class AgentsAccount(Account):
  site = "Whiskers Agents"


class Looks:
  """The page's files, from memory: when a computer is out of memory, its disk can take longer than a phone waits."""

  def __init__(self):
    self.stamp: list = []
    self.files: dict[str, tuple[bytes, str, dict]] = {}
    self.version = ""
    self.look()

  def look(self) -> None:
    """Whether they are still the same."""
    wanted = {**LOOKS, "/": (WEB / "index.html", HTML)}
    stamp = [(path, s.st_mtime_ns, s.st_size) for path, (file, _) in wanted.items() for s in [file.stat()]]
    if stamp == self.stamp:
      return
    version, files = server.web_version(), {}
    for path, (file, kind) in wanted.items():
      body = file.read_bytes()
      if file.name == "eps-box.html":  # its script calls i.VERSION itself: leave the guide's own text alone
        pass
      elif kind == HTML or file.name == "sw.js":
        body = body.replace(b"VERSION", version.encode()).replace(b'content="computer"', b'content="phone"')
      files[path] = body, kind, {"Cache-Control": "max-age=86400"} if kind.startswith(("image/", "font/")) else {}
    self.files, self.version, self.stamp = files, version, stamp


class Reader:
  """The process that knows the sessions, and the last list it gave."""

  def __init__(self, port: int = server.PORT, looks: Looks | None = None):
    self.port, self.looks = port, looks or Looks()
    self.last: dict | None = None
    self.tag = ""
    self.asked = self.came = float("-inf")
    self.news, self.hurry, self.ended = threading.Condition(), threading.Event(), False
    self.room = threading.BoundedSemaphore(READING)
    self.hidden: set[str] = set()

  def ask(self, path: str, q: dict[str, str], patience: float = PATIENCE) -> tuple[int, bytes]:
    c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=patience)
    try:
      hide = base64.b64encode(json.dumps(sorted(self.hidden)).encode()).decode()
      c.request("GET", f"/phone{path}?{urlencode(q)}", headers={"Host": f"127.0.0.1:{self.port}", "X-Hide": hide})
      answer = c.getresponse()
      return answer.status, answer.read()
    except TimeoutError:
      raise Refused(503, "Your PC is very busy right now. Try this again in a moment.") from None
    except (OSError, http.client.HTTPException):
      raise Refused(503, "Your PC is just starting this page. Try this again in a moment.") from None
    finally:
      c.close()

  def forward(self, path: str, q: dict[str, str]) -> tuple[int, bytes]:
    if not self.room.acquire(timeout=5):
      raise Refused(503, "Your PC is very busy right now. Try this again in a moment.")
    try:
      return self.ask(path, q)
    finally:
      self.room.release()

  def renew(self) -> None:
    status, body = self.ask("/api/overview", {}, 120)
    if status != 200:
      return
    value = json.loads(body) | {"version": self.looks.version}
    value.pop("age", None)  # it goes on getting older here
    # a phone pays for its data: what it has already isn't sent again
    tag = hashlib.sha256(json.dumps({k: v for k, v in value.items() if k != "at"}, sort_keys=True).encode()).hexdigest()[:16]
    with self.news:
      self.last, self.tag, self.came = value, tag, time.monotonic()
      self.news.notify_all()

  def keep_new(self) -> None:
    """For a thread of its own. Only this one ever waits for the list."""
    while not self.ended:
      with contextlib.suppress(Refused, ValueError, OSError):
        self.looks.look()
        self.renew()
      self.hurry.wait(OFTEN if time.monotonic() - self.asked < WATCHED else SELDOM)
      self.hurry.clear()

  def age(self) -> float | None:
    """Of what is in the list, in seconds."""
    return None if self.last is None else max(time.time() - self.last["at"], 0)  # noqa: TID251 - a date

  def overview(self, have: str | None) -> dict:
    self.asked = time.monotonic()
    if self.asked - self.came > RECENT:
      self.hurry.set()
      with self.news:
        self.news.wait_for(lambda: self.came > self.asked, FIRST if self.last is None else MOMENT)
    with self.news:
      value, tag, age = self.last, self.tag, self.age()
    if value is None or age is None:
      raise Refused(503, "Your PC is just starting this page. It goes on by itself.")
    return {"at": value["at"], "age": round(age), **({"same": True} if have == tag else {**value, "tag": tag})}


class Handler(BaseHTTPRequestHandler):
  """For requests from the internet. Tailscale says in X-Forwarded-For who it was."""

  server_version, sys_version = "agents", ""
  timeout = 20
  server: PublicServer

  def do_GET(self) -> None:
    self.handle_request("GET")

  def do_POST(self) -> None:
    self.handle_request("POST")

  def client(self) -> str:
    return self.headers.get("X-Forwarded-For", "?").split(",")[-1].strip()[:45]

  def handle_request(self, method: str) -> None:
    try:
      if method == "POST":  # also of what is refused: an answer before the end of the question may never arrive
        length = self.headers.get("Content-Length", "")
        if not length.isdigit() or int(length) > 65536:
          self.connection.settimeout(1)
          with contextlib.suppress(OSError):
            self.rfile.read1(65536)  # what is here already: closing on top of it can take the answer away again
          raise Refused(400, "not understood")
        self.body = self.rfile.read(int(length))
      self.route(method)
    except Refused as e:
      self.json({"error": str(e), **e.extra}, e.status)
    except (ConnectionError, TimeoutError):
      self.close_connection = True
    except Exception as e:  # nothing of the content in the answer
      self.json({"error": f"The page's program had a problem: {type(e).__name__}"}, 500)

  def route(self, method: str) -> None:
    app, account = self.server, self.server.account
    bare = app.host.rsplit(":", 1)[0]
    # The dashboard may be reached on a tailnet-only port (8445), while the guide is on
    # 443/8443. Same hostname, whatever the port: the Host/Origin fence is about the site,
    # not about one port of it.
    host = self.headers.get("Host", "").lower()
    if host.rsplit(":", 1)[0] != bare:
      raise Refused(421, "not this site")
    url = urlsplit(self.path)
    if url.path == "/agents" or url.path.startswith("/agents/"):
      url = url._replace(path=url.path[len("/agents"):] or "/")
    origin = urlsplit(self.headers.get("Origin", ""))
    if method == "POST" and (origin.scheme != "https" or origin.hostname != bare or self.headers.get("X-Whiskers") != "1"):
      raise Refused(403, "not from this site")
    # a link from another app may open the page, but nothing else may ask for data, also not another port of this computer
    if url.path.startswith("/api/") and self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
      raise Refused(403, "not from this site")
    if method == "GET" and url.path == "/health":  # that this door answers. For everybody, so nothing more
      return self.reply(200, b"ok", "text/plain")
    if method == "GET" and url.path != "/" and url.path in app.reader.looks.files:
      return self.page(url.path)
    if method == "GET" and url.path != "/" and ("/eps-box-3d" + url.path) in app.reader.looks.files:
      return self.page("/eps-box-3d" + url.path)  # the 443 path handler strips its /eps-box-3d prefix

    cookie = re.search(rf"(?:^|;\s*){COOKIE}=([\w-]{{43}})(?:;|$)", self.headers.get("Cookie", ""))
    session = account.session(cookie[1]) if cookie else None
    if method == "GET" and url.path == "/api/session":
      more = {"name": account.load()["name"], "csrf": session["csrf"]} if session else {}
      passkeys = passkey.AVAILABLE and (session is not None or bool(account.passkeys()))  # signing in with one makes sense once there is one
      return self.json({"signedIn": session is not None, "passkeys": passkeys, **more}, packed=False)
    if method == "POST" and url.path in ("/api/login", "/api/login/passkey/options", "/api/login/passkey"):
      return self.sign_in(url.path)
    if session is None:
      if method == "GET" and url.path == "/":
        return self.reply(303, more={"Location": "/login"})
      if not (method == "GET" and url.path.startswith("/api/") and account.check_readonly(self.readonly_key())):
        raise Refused(401, "sign in first")
    if method == "POST":
      if not hmac.compare_digest(self.headers.get("X-CSRF", "").encode(), session["csrf"].encode()):
        raise Refused(403, "not from this site")
      return self.change(url.path, session)
    if url.path == "/":
      return self.page("/")
    if url.path == "/api/account":
      return self.json({"passkeys": account.passkeys()})
    if url.path == "/api/account/readonly":
      return self.json(account.readonly())
    if url.path == "/api/improvements":  # from this computer's disk: the reader has nothing to do with it, and isn't waited for
      return self.json(improvements.listing())
    if url.path == "/api/goals":
      return self.json(improvements.goals())
    if url.path == "/api/hardware":
      return self.json(hardware.listing())
    if url.path.startswith("/media/"):
      if self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
        raise Refused(403, "not from this site")
      if (got := improvements.media(url.path.removeprefix("/media/"), self.headers.get("Range"))) is None:
        raise Refused(404, "no such thing")
      return self.reply(*got)
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    if url.path == "/api/overview":
      return self.json(app.reader.overview(q.get("have")))
    if url.path == "/api/health":
      return self.json({"now": time.time(), "age": app.reader.age(), "kept": read_json(STATUS)})  # noqa: TID251 - a date
    status, body = app.reader.forward(url.path, q) if url.path in FORWARDED else (404, b"{}")
    self.reply(status, body, packed=True)

  def fields(self) -> dict:
    try:
      value = json.loads(self.body)
    except (ValueError, RecursionError) as e:
      raise Refused(400, "not understood") from e
    if not isinstance(value, dict):
      raise Refused(400, "not understood")
    return value

  def readonly_key(self) -> str:
    """A key that may only read: Authorization: Bearer <key>, or ?key=<key>."""
    auth = self.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
      return auth[7:].strip()
    return parse_qs(urlsplit(self.path).query).get("key", [""])[0]

  @staticmethod
  def text(fields: dict, name: str) -> str:
    value = fields.get(name)
    if not isinstance(value, str) or len(value) > 1000 or not value.isprintable():
      raise Refused(400, "not understood")
    return value

  def sign_in(self, path: str) -> None:
    app, account, fields = self.server, self.server.account, self.fields()
    if path == "/api/login/passkey/options":
      return self.json(account.request_options(app.host), packed=False)
    if path == "/api/login/passkey":
      try:
        account.check_passkey(fields, app.host)
      except passkey.Bad as e:
        self.note(f"passkey refused: {e}")
        raise Refused(401, "That passkey didn't work.") from None
      return self.signed_in(f"passkey {fields['id']}")
    name, password = self.text(fields, "name"), self.text(fields, "password")
    app.limiter.attempt(self.client())
    if not account.right(name, password):
      self.note("wrong name or password")
      raise Refused(401, "Wrong email or password.")
    app.limiter.success(self.client())
    app.reader.hidden.add(password)
    self.signed_in("password")

  def signed_in(self, how: str) -> None:
    self.note(f"signed in with a {how.partition(' ')[0]}")
    cookie = f"{COOKIE}={self.server.account.sign_in(how)}; Path=/; Max-Age={SESSION_LIFE}; Secure; HttpOnly; SameSite=Strict"
    self.reply(200, b"{}", more={"Set-Cookie": cookie})

  def change(self, path: str, session: dict) -> None:
    """Only who can sign in. Nothing on this computer besides that can be changed from here."""
    account, host, fields = self.server.account, self.server.host, self.fields()
    if path in ("/api/logout", "/api/account/logout-all"):
      account.sign_out(session["key"] if path == "/api/logout" else None)
      return self.reply(200, b"{}", more={"Clear-Site-Data": '"cache"', "Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0; Secure; HttpOnly; SameSite=Strict"})
    if path == "/api/account/readonly":
      if now() - session["made"] > FRESH:
        raise Refused(403, "Sign in again first.", again=True)
      return self.json(account.set_readonly(bool(fields.get("on", True))))
    if path not in [f"/api/account/passkeys/{what}" for what in ("options", "add", "rename", "remove")]:
      raise Refused(404, "no such thing")
    # whoever finds an unlocked phone shouldn't be able to give themselves a key
    if now() - session["made"] > FRESH:
      raise Refused(403, "Sign in again first.", again=True)
    if path.endswith("options"):
      return self.json(account.creation_options(host, session["key"]), packed=False)
    if path.endswith("add"):
      try:
        account.add_passkey(fields, fields.get("title", ""), host, session["key"])
      except passkey.Bad as e:
        self.note(f"new passkey refused: {e}")
        raise Refused(400, "That passkey couldn't be added.") from None
      self.note("passkey added")
    else:
      account.change_passkey(self.text(fields, "id"), self.text(fields, "title") if path.endswith("rename") else None)
      self.note(f"passkey {path.rsplit('/', 1)[1]}d")
    self.json({"passkeys": account.passkeys()})

  def page(self, path: str) -> None:
    body, kind, more = self.server.reader.looks.files[path]
    if path == "/eps-box":
      more = {**more, "Content-Security-Policy": server.EPS_BOX_CSP}
    self.reply(200, body, kind, more, packed=kind.startswith("text/"))

  def json(self, value, status: int = 200, packed: bool = True) -> None:
    self.reply(status, json.dumps(value).encode(), packed=packed)

  def reply(self, status: int, body: bytes = b"", kind: str = "application/json", more: dict | None = None, packed: bool = False) -> None:
    self.close_connection = True  # Tailscale would send different people's requests over one connection
    headers = {**server.HEADERS, "Strict-Transport-Security": "max-age=31536000", "Cross-Origin-Opener-Policy": "same-origin",
               "X-Robots-Tag": "noindex, nofollow", "Vary": "Accept-Encoding", "Connection": "close", "Content-Type": kind, **(more or {})}  # fmt: skip
    if packed and len(body) > 1000 and "gzip" in self.headers.get("Accept-Encoding", ""):  # never together with a secret of the session
      body, headers["Content-Encoding"] = gzip.compress(body, 5), "gzip"
    self.send_response(HTTPStatus(status))
    for name, value in {**headers, "Content-Length": str(len(body))}.items():
      self.send_header(name, value)
    self.end_headers()
    self.wfile.write(body)

  def note(self, what: str) -> None:
    if not self.server.quiet:
      print(time.strftime("%Y-%m-%d %H:%M:%S"), ascii(self.client())[1:-1], what, file=sys.stderr, flush=True)

  def log_message(self, *args) -> None:  # searches would end up in a log
    pass


class PublicServer(server.LocalServer):
  quiet = False

  def __init__(self, reader: Reader, host: str, account: Account, port: int = PORT):
    self.host, self.account, self.limiter, self.reader = host.lower(), account, Limiter(), reader
    self.room = threading.BoundedSemaphore(AT_ONCE)
    super().__init__(("127.0.0.1", port), Handler)
    threading.Thread(target=reader.keep_new, daemon=True).start()

  def server_close(self) -> None:
    self.reader.ended = True
    self.reader.hurry.set()
    super().server_close()

  def process_request(self, request, client_address) -> None:
    if not self.room.acquire(blocking=False):
      return self.shutdown_request(request)
    try:
      super().process_request(request, client_address)
    except BaseException:
      self.room.release()
      raise

  def process_request_thread(self, request, client_address) -> None:
    try:
      super().process_request_thread(request, client_address)
    finally:
      self.room.release()


def host() -> str:
  """Under which it is to be on the internet. Empty until it was turned on, and until somebody can sign in."""
  return str(read_json(CHOSEN).get("public_host") or "") if "password" in AgentsAccount(FOLDER).load() else ""


def guide_host() -> str:
  """The guide's own public address: a different port from the dashboard's, so nothing public shares a port with it."""
  return f"{host().partition(':')[0]}:{GUIDE_PORT}" if host() else ""


def stay_in_memory(megabytes: int = IN_MEMORY) -> bool:
  """A game takes all the memory there is, and Windows then puts on the disk what was quiet for a while. Not this: it is small, and a phone waits for it."""
  if sys.platform != "win32":
    return False
  kernel = ctypes.windll.kernel32
  kernel.GetCurrentProcess.restype = ctypes.c_void_p
  kernel.SetProcessWorkingSetSizeEx.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_uint32]
  at_least, no_limit = 0x1, 0x8  # QUOTA_LIMITS_HARDWS_MIN_ENABLE, QUOTA_LIMITS_HARDWS_MAX_DISABLE
  return bool(kernel.SetProcessWorkingSetSizeEx(kernel.GetCurrentProcess(), megabytes << 20, megabytes << 22, at_least | no_limit))


def serve() -> None:
  if not (name := host()):
    raise SystemExit("not on the internet: pipeline ops public-on")
  door = PublicServer(Reader(), name, AgentsAccount(FOLDER))
  kept = stay_in_memory()
  print(f"https://{name}, for who signs in{'' if kept else '. Windows may put it on the disk'}", flush=True)
  door.serve_forever()


# *** on this computer ***


def tailscale(*arguments: str) -> str:
  program = shutil.which("tailscale") or r"C:\Program Files\Tailscale\tailscale.exe"
  done = subprocess.run([program, *arguments], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL, creationflags=hosts.NO_WINDOW)
  if done.returncode:
    raise SystemExit(f"tailscale: {(done.stderr or done.stdout).strip()}")
  return done.stdout


def funnel_on() -> None:
  """Only the guide's own port. The dashboard stays private on its own port (tailnet serve)."""
  tailscale("funnel", "--bg", "--yes", f"--https={GUIDE_PORT}", f"http://127.0.0.1:{guide_only.PORT}")


def private_folder() -> Path:
  FOLDER.mkdir(parents=True, exist_ok=True)
  if sys.platform == "win32":  # as others would have it from the folder above
    user = f"{os.environ['USERDOMAIN']}\\{os.environ['USERNAME']}"
    subprocess.run(["icacls", str(FOLDER), "/inheritance:r", "/grant:r", f"{user}:(OI)(CI)F", "SYSTEM:(OI)(CI)F"], check=True, capture_output=True,
                   creationflags=hosts.NO_WINDOW)  # fmt: skip
  else:
    FOLDER.chmod(0o700)
  return FOLDER


def from_cloud() -> dict:
  """The name and the hash of WhiskersCloud's password. Never the password itself: nobody has that."""
  config = json.loads((hosts.CONFIG / "cloud.json").read_text(encoding="utf-8"))
  code = "import json; a = json.load(open('/var/lib/whiskers-cloud/account.json')); print(json.dumps({k: a[k] for k in ('name', 'password')}))"
  command = ["ssh", "-i", str(Path(config["key"]).expanduser()), "-o", "BatchMode=yes", config["ssh"], f'cd / && sudo -n -u whiskerscloud python3 -c "{code}"']
  done = subprocess.run(command, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL, creationflags=hosts.NO_WINDOW)
  if done.returncode:
    raise SystemExit(f"WhiskersCloud's server didn't answer: {done.stderr.strip()[-300:]}")
  return json.loads(done.stdout)


def command(action: str, cloud: bool) -> int:
  account = AgentsAccount(FOLDER)
  match action:
    case "password":
      private_folder()
      if cloud:
        taken = from_cloud()
        with account.changing():
          write_json(account.path, {"handle": os.urandom(32).hex(), "passkeys": [], **account.load(), "name": taken["name"], "password": taken["password"]})
          account._save_sessions({})
      else:
        name, password = input("Email: ").strip(), getpass.getpass("New password: ")
        if getpass.getpass("Again: ") != password:
          raise SystemExit("these aren't the same")
        account.set_password(password, name)
    case "sign-out":
      account.sign_out(None)
    case "public-on":
      if "password" not in account.load():
        raise SystemExit("first: pipeline ops password")
      name = f"{json.loads(tailscale('status', '--json'))['Self']['DNSName'].rstrip('.')}:{OUTSIDE}"
      write_json(CHOSEN, {**read_json(CHOSEN), "public_host": name})
      funnel_on()
    case "public-off":
      tailscale("funnel", f"--https={OUTSIDE}", "off")
      write_json(CHOSEN, {k: v for k, v in read_json(CHOSEN).items() if k != "public_host"})
  saved, name = account.load(), read_json(CHOSEN).get("public_host")
  print(f"address: {f'https://{name}/' if name else 'not on the internet'}\npassword: {'set' if 'password' in saved else 'none'}")
  print(f"passkeys: {', '.join(p['title'] for p in saved.get('passkeys', [])) or 'none'}\nsigned in: {len(account._sessions())}")
  return 0
