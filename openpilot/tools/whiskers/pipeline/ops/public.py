"""The agents page for a phone: a door of its own, which opens only for the one person who can sign in.

  pipeline ops password [--from-cloud]   who can sign in. --from-cloud takes the name and the hash of the password from WhiskersCloud
  pipeline ops public-on | public-off    through Tailscale Funnel, on port 8443 of this computer's name. Nothing else of this computer gets out
  pipeline ops status | sign-out         sign-out: everybody, everywhere

Tailscale takes the HTTPS off on this computer, so nobody in between can read along. Password, passkeys and sessions are WhiskersCloud's (cloud/account.py).
Like the page on the computer it only reads; and it only has this project's sessions, unless agents-page.json says {"public_all": true}.
"""

from __future__ import annotations

import contextlib
import getpass
import gzip
import hashlib
import hmac
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from openpilot.tools.whiskers.cloud import passkey
from openpilot.tools.whiskers.cloud.account import FRESH, SESSION_LIFE, Account, Limiter
from openpilot.tools.whiskers.cloud.store import Refused, now, write_json
from openpilot.tools.whiskers.pipeline import hosts
from openpilot.tools.whiskers.pipeline.ops import server
from openpilot.tools.whiskers.pipeline.ops.sources import CHOSEN, read_json

PORT, OUTSIDE = 8378, 8443  # 443 of this computer's name may already lead to something else that is private
FOLDER = hosts.CONFIG / "agents-page"  # account.json and sessions.json
COOKIE = "__Host-agents"
AT_ONCE = 48
WEB, CLOUD = server.WEB, server.CLOUD
HTML, SCRIPT = "text/html; charset=utf-8", "text/javascript; charset=utf-8"
# what the page looks like, and what a phone asks for without the cookie when it puts it on its Home Screen. All of it is in the public repository
LOOKS = {
  "/login": (WEB / "login.html", HTML), "/account": (WEB / "account.html", HTML), "/login.js": (CLOUD.parent / "login.js", SCRIPT),
  "/common.js": (CLOUD.parent / "common.js", SCRIPT), "/account.js": (WEB / "account.js", SCRIPT), "/ops.js": (WEB / "ops.js", SCRIPT),
  "/sw.js": (WEB / "sw.js", SCRIPT), "/ops.css": (WEB / "ops.css", "text/css; charset=utf-8"),
  "/manifest.webmanifest": (WEB / "manifest.webmanifest", "application/manifest+json"),
  "/badge.webp": (CLOUD / "badge.webp", "image/webp"), "/inter.woff2": (CLOUD / "inter.woff2", "font/woff2"),
  **{f"/{n}": (CLOUD / n, "image/webp") for n in ("driving.webp", "night.webp")},
  **{f"/icon-{n}.png": (WEB / f"icon-{n}.png", "image/png") for n in (180, 192, 512)}, "/icon.png": (WEB / "icon-192.png", "image/png"),
  **{f"/{p.name}": (p, "image/png") for p in sorted(CLOUD.glob("launch-*.png"))},
}  # fmt: skip


class AgentsAccount(Account):
  site = "Whiskers Agents"


class View:
  """What of the page may leave this computer."""

  def __init__(self, ops: server.Ops, everything: bool = False):
    self.ops, self.everything = ops, everything

  def mine(self, session: str) -> bool:
    session = session.partition("/")[0]
    return self.everything or any(s["ours"] for s in self.ops.sessions() if s["id"] == session) or self.ops.sources.ours(session)

  def answer(self, path: str, q: dict[str, str]):
    if self.everything and path != "/api/overview":
      return self.ops.answer(path, q)
    match path:
      case "/api/overview":
        value = {k: v for k, v in self.ops.overview().items() if k not in ("at", "dsh")}
        value["sessions"] = [s for s in value["sessions"] if self.everything or s["ours"]]
        value["only"] = not self.everything
        # a phone pays for its data: what it has already isn't sent again
        tag = hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:16]
        at = time.time()  # noqa: TID251 - a date
        return {"at": at, "same": True} if q.get("have") == tag else {**value, "at": at, "tag": tag}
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
    if self.headers.get("Host", "").lower() != app.host:
      raise Refused(421, "not this site")
    url = urlsplit(self.path)
    if method == "POST" and (self.headers.get("Origin") != f"https://{app.host}" or self.headers.get("X-Whiskers") != "1"):
      raise Refused(403, "not from this site")
    # a link from another app may open the page, but nothing else may ask for data, also not another port of this computer
    if url.path.startswith("/api/") and self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
      raise Refused(403, "not from this site")
    if method == "GET" and url.path in LOOKS:
      return self.page(*LOOKS[url.path])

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
      raise Refused(401, "sign in first")
    if method == "POST":
      if not hmac.compare_digest(self.headers.get("X-CSRF", "").encode(), session["csrf"].encode()):
        raise Refused(403, "not from this site")
      return self.change(url.path, session)
    if url.path == "/":
      return self.page(WEB / "index.html", HTML)
    if url.path == "/api/account":
      return self.json({"passkeys": account.passkeys()})
    value = app.view.answer(url.path, {k: v[0] for k, v in parse_qs(url.query).items()})
    self.json({} if value is None else value, 404 if value is None else 200)

  def fields(self) -> dict:
    try:
      value = json.loads(self.body)
    except (ValueError, RecursionError) as e:
      raise Refused(400, "not understood") from e
    if not isinstance(value, dict):
      raise Refused(400, "not understood")
    return value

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
    app.view.ops.sources.redact.remember(password)  # wherever it was once typed into a conversation, it isn't shown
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
    if path not in ("/api/account/passkeys/options", "/api/account/passkeys/add", "/api/account/passkeys/remove"):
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
      account.change_passkey(self.text(fields, "id"), None)
      self.note("passkey removed")
    self.json({"passkeys": account.passkeys()})

  def page(self, file: Path, kind: str) -> None:
    body = file.read_bytes()
    if kind == HTML or file.name == "sw.js":
      body = body.replace(b"VERSION", server.web_version().encode()).replace(b'content="computer"', b'content="phone"')
    self.reply(200, body, kind, {"Cache-Control": "max-age=86400"} if kind.startswith(("image/", "font/")) else {}, packed=kind.startswith("text/"))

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


class PublicServer(ThreadingHTTPServer):
  daemon_threads = True
  request_queue_size = 64
  quiet = False

  def __init__(self, ops: server.Ops, host: str, account: Account, port: int = PORT, everything: bool = False):
    super().__init__(("127.0.0.1", port), Handler)
    self.host, self.account, self.limiter, self.view = host.lower(), account, Limiter(), View(ops, everything)
    self.room = threading.BoundedSemaphore(AT_ONCE)

  def handle_error(self, request, client_address) -> None:
    if not isinstance(sys.exc_info()[1], (ConnectionError, socket.timeout)):  # phones drop connections all the time
      super().handle_error(request, client_address)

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


def start(ops: server.Ops) -> PublicServer | None:
  """If somebody can sign in, and it was turned on."""
  settings, account = read_json(CHOSEN), AgentsAccount(FOLDER)
  if not (host := settings.get("public_host")) or "password" not in account.load():
    return None
  outside = PublicServer(ops, str(host), account, everything=settings.get("public_all") is True)
  threading.Thread(target=outside.serve_forever, daemon=True).start()
  return outside


# *** on this computer ***


def tailscale(*arguments: str) -> str:
  program = shutil.which("tailscale") or r"C:\Program Files\Tailscale\tailscale.exe"
  done = subprocess.run([program, *arguments], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL, creationflags=hosts.NO_WINDOW)
  if done.returncode:
    raise SystemExit(f"tailscale: {(done.stderr or done.stdout).strip()}")
  return done.stdout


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
      host = f"{json.loads(tailscale('status', '--json'))['Self']['DNSName'].rstrip('.')}:{OUTSIDE}"
      write_json(CHOSEN, {**read_json(CHOSEN), "public_host": host})
      tailscale("funnel", "--bg", "--yes", f"--https={OUTSIDE}", f"http://127.0.0.1:{PORT}")
    case "public-off":
      tailscale("funnel", f"--https={OUTSIDE}", "off")
      write_json(CHOSEN, {k: v for k, v in read_json(CHOSEN).items() if k != "public_host"})
  saved, host = account.load(), read_json(CHOSEN).get("public_host")
  print(f"address: {f'https://{host}/' if host else 'not on the internet'}\npassword: {'set' if 'password' in saved else 'none'}")
  print(f"passkeys: {', '.join(p['title'] for p in saved.get('passkeys', [])) or 'none'}\nsigned in: {len(account._sessions())}")
  if action in ("public-on", "public-off"):
    print("Start the page again for this: pipeline ops")
  return 0
