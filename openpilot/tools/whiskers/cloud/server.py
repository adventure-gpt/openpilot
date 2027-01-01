#!/usr/bin/env python3
"""WhiskersCloud: the operator's own place for drives. docs/whiskerspilot/CLOUD.md

It listens on the machine's Tailscale address, where every request needs a token: one for the device, which only uploads, one for looking,
keeping and deleting, and one for the PC that saves the kept drives (keep_sync.py), which only reads those. With --public-host it also listens on the
machine itself, for Tailscale Funnel to bring in requests from the internet over
HTTPS. There no token counts and nothing can be uploaded: only signing in with the password or a passkey (account.py) gets anywhere.
Python 3.8 and the standard library; passkeys need python3-cryptography. cloud_deploy.py installs it.
"""
from __future__ import annotations

import argparse
import array
import base64
import gzip
import hashlib
import hmac
import html
import http.client
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import threading
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

try:
  from openpilot.tools.whiskers.cloud import cut, media, passkey
  from openpilot.tools.whiskers.cloud.account import FRESH, SESSION_LIFE, Account, Limiter
  from openpilot.tools.whiskers.cloud.desktop import KINDS, PASSED, Desktop, path_of
  from openpilot.tools.whiskers.cloud.formats import Formats
  from openpilot.tools.whiskers.cloud.shares import GONE, TOKEN, Shares, unnamed
  from openpilot.tools.whiskers.cloud.store import CHECK_EVERY, GB, Refused, Store, check_drive, now, read_json, tree_size, write_json
  from openpilot.tools.whiskers.cloud.story import Stories
except ImportError:  # on the server, where this folder is all there is
  import cut  # ty: ignore[import-not-found]
  import media  # ty: ignore[import-not-found]
  import passkey  # ty: ignore[import-not-found]
  from account import FRESH, SESSION_LIFE, Account, Limiter  # ty: ignore[import-not-found]
  from desktop import KINDS, PASSED, Desktop, path_of  # ty: ignore[import-not-found]
  from formats import Formats  # ty: ignore[import-not-found]
  from shares import GONE, TOKEN, Shares, unnamed  # ty: ignore[import-not-found]
  from store import CHECK_EVERY, GB, Refused, Store, check_drive, now, read_json, tree_size, write_json  # ty: ignore[import-not-found]
  from story import Stories  # ty: ignore[import-not-found]

WEB = Path(__file__).with_name("web")
HTML, SCRIPT, STYLE = "text/html; charset=utf-8", "text/javascript; charset=utf-8", "text/css; charset=utf-8"
ASSET_KINDS = {".png": "image/png", ".webp": "image/webp", ".woff2": "font/woff2"}
# what the pages look like, and what a phone asks for without the cookie when it puts them on its Home Screen. Nothing in it is anybody's
LOOKS = {"/style.css": ("style.css", STYLE), "/common.js": ("common.js", SCRIPT), "/sw.js": ("sw.js", SCRIPT),
         "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
         **{f"/assets/{p.name}": (f"assets/{p.name}", ASSET_KINDS[p.suffix]) for p in sorted((WEB / "assets").glob("*")) if p.suffix in ASSET_KINDS},
         # where phones look for a picture of a site when somebody sends its address on. They ask without being signed in, and must not hear "sign in" then
         **{f"/apple-touch-icon{more}.png": ("assets/icon-cloud-180.png", ASSET_KINDS[".png"]) for more in ("", "-precomposed")},
         "/favicon.ico": ("assets/icon-cloud-192.png", ASSET_KINDS[".png"])}
# what somebody who only has a link gets as well
WATCHING = {f"/{name}": (name, SCRIPT) for name in ("kit.js", "feed.js", "share.js")}
PAGES = {"/": ("index.html", HTML), **{f"/{name}": (name, SCRIPT) for name in ("app.js", "player.js", "formats.js", "editor.js", "links.js")},
         **WATCHING, **LOOKS}
SIGN_IN_PAGES = {"/login": ("login.html", HTML), "/login.js": ("login.js", SCRIPT), **WATCHING, **LOOKS}
SHARE_PAGE = "share.html"
# The page of a link asks for its own files here. Under their plain names the web app's service worker would answer whoever has the app, with the files of
# the version that the app has, and that can be an older one
OWN_FILE = re.compile(r"/fresh/[0-9a-f]+(/[a-z]+\.(?:js|css))")
COOKIE = "__Host-whiskers"  # browsers take this name only over HTTPS, for this very site
PUBLIC_AT_ONCE = 64
TAILNET = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))
CSP = "default-src 'self'; img-src 'self' data:; media-src 'self' blob:; frame-src 'self'; " + \
      "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
# a report is a page that the device made. It may look like anything, but not run or load anything
REPORT_CSP = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; frame-ancestors 'self'"
BODY_LIMIT = 8 * 1024 * 1024  # per request: a file comes in pieces
FOR_EVER = "max-age=31536000, immutable"  # what has the file's size and place in its address
SECRET_PART = re.compile(r"/s/[^/]+")
NO_STORE = {"Cache-Control": "private, no-store"}  # of links: they have to end at once
STRIP = 12  # pictures of a minute, for looking for a place: one every five seconds
GENTLY: int = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)  # on Windows, where the archive is


def tailnet_address(value: str, allow_loopback: bool = False) -> str:
  """The address to listen on, or an error. Never every address, and never one that the internet can reach."""
  try:
    address = ipaddress.ip_address(value)
  except ValueError:
    raise SystemExit(f"{value!r} is not an address: give this machine's Tailscale address (tailscale ip -4)") from None
  if any(address.version == net.version and address in net for net in TAILNET) or (allow_loopback and address.is_loopback):
    return str(address)
  raise SystemExit(f"refusing to listen on {value}: only a Tailscale address")


def find_tailnet_address() -> str:
  try:
    return subprocess.check_output(["tailscale", "ip", "-4"], timeout=20).decode().split()[0]
  except (OSError, subprocess.SubprocessError, IndexError) as e:
    raise SystemExit(f"Tailscale has no address yet: {e}") from e


def make_tokens(path: Path) -> dict:
  """Made here, on the server, and only readable by its owner."""
  tokens = read_json(path, {})
  missing = [name for name in ("device", "viewer", "archive") if len(str(tokens.get(name, ""))) < 32]
  if missing:
    for name in missing:
      tokens[name] = secrets.token_urlsafe(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    with os.fdopen(os.open(str(path) + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
      json.dump(tokens, f)
    os.replace(str(path) + ".new", path)
  return tokens


def web_version() -> str:
  """Changes with any of the pages' files. The service worker carries it, so that phones notice a new version."""
  digest = hashlib.sha256()
  for file, _ in sorted({*PAGES.values(), *SIGN_IN_PAGES.values(), (SHARE_PAGE, HTML)}):
    digest.update((WEB / file).read_bytes())
  return digest.hexdigest()[:12]


def same(a: str, b: str) -> bool:
  return hmac.compare_digest(a.encode(), b.encode())


class Videos:
  """Pictures, and MP4s of a minute, made with ffmpeg when first asked for: one at a time, and behind everything else on the machine."""

  def __init__(self, store: Store):
    self.store = store
    self.lock = threading.Lock()
    self.ffmpeg = shutil.which("ffmpeg")

  def _make(self, target: Path, args: list) -> Path:
    if self.ffmpeg is None:
      raise Refused(501, "no ffmpeg on the server")
    with self.lock:
      if target.is_file():
        return target
      self.store.trim_cache()
      target.parent.mkdir(parents=True, exist_ok=True)
      new = target.with_name("." + target.name)
      gently = []
      if os.name == "posix":  # elsewhere only tests run it, and another system's "nice" may starve it for minutes
        gently = [*(["nice", "-n", "19"] if shutil.which("nice") else []), *(["ionice", "-c", "3"] if shutil.which("ionice") else [])]
      command = [*gently, self.ffmpeg, "-nostdin", "-v", "error", "-y", *args, str(new)]
      try:
        subprocess.run(command, check=True, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=GENTLY)
        if not new.stat().st_size:
          raise OSError("ffmpeg made nothing")
        os.replace(new, target)
      except (OSError, subprocess.SubprocessError) as e:
        try:
          new.unlink()
        except OSError:
          pass
        raise Refused(500, "ffmpeg couldn't read this video") from e
      return target

  def mp4(self, drive: str, minute: str) -> Path:
    source = self.store.file(drive, f"{minute}/qcamera.ts")
    return self._make(self.store.cache / drive / f"{minute}.mp4", ["-i", str(source), "-c", "copy", "-movflags", "+faststart", "-f", "mp4"])

  def thumbnail(self, drive: str) -> Path:
    durations = self.store.meta(drive).get("durations", {})
    minutes = sorted((int(m) for m, d in durations.items() if d > 0))
    if not minutes:
      raise Refused(404, "no video")
    minute = minutes[min(1, len(minutes) - 1)]  # the second minute, if there is one: by then the car is on the road
    seek = min(5.0, durations[str(minute)] / 2)
    source = self.store.file(drive, f"{minute}/qcamera.ts")
    # -ss after -i: seeking in a transport stream before opening it can end up behind the last keyframe, with no picture at all
    return self._make(self.store.cache / drive / "thumb.jpg",
                      ["-i", str(source), "-ss", f"{seek:.1f}", "-frames:v", "1", "-vf", "scale='min(640,iw)':-2,format=yuvj420p", "-f", "image2",
                       "-update", "1"])

  def strip(self, drive: str, minute: str) -> Path:
    """A row of small pictures. A minute that is shorter ends in black."""
    source = self.store.file(drive, f"{minute}/qcamera.ts")
    return self._make(self.store.cache / drive / "strip" / f"{minute}.jpg",
                      ["-skip_frame", "nokey", "-i", str(source), "-an", "-vf",
                       f"fps=1/{60 // STRIP}:round=up:start_time=0,scale=160:100,format=yuvj420p,tile={STRIP}x1",
                       "-frames:v", "1", "-q:v", "6", "-f", "image2", "-update", "1"])

  def wave(self, drive: str, minute: str) -> dict:
    """How loud each tenth of a second of a minute is, from 0 to 100. sound says whether anything was recorded at all, even silence."""
    source, target = self.store.file(drive, f"{minute}/qcamera.ts"), self.store.cache / drive / "wave" / f"{minute}.json"
    known = read_json(target, {})
    if not known:
      try:
        heard = bool(media.index_ts(source)["sound"])
      except (media.Bad, OSError, IndexError, struct.error):
        heard = False
      loud: list = []
      if heard:
        plain = self._make(target.with_suffix(".pcm"), ["-i", str(source), "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le"])
        values = array.array("h", plain.read_bytes()[:2 * 8000 * 600])
        plain.unlink()
        loud = [round(100 * max(map(abs, values[i:i + 800])) / 32768) for i in range(0, len(values), 800)]
      known = {"sound": heard, "loud": loud}
      write_json(target, known)
    return known


def summary(store: Store, drive: str) -> dict:
  meta = store.meta(drive)
  files = meta.get("files", {})
  durations = meta.get("durations", {})
  record = read_json(store.drives / drive / "files" / "record.json", {})
  minutes = {int(rel.split("/")[0]) for rel in files if "/" in rel}
  seconds = max((int(m) * 60 + d for m, d in durations.items()), default=0.0) or float(record.get("seconds") or 0)
  marks = [m for m in record.get("marks", []) if isinstance(m, dict)] if isinstance(record.get("marks"), list) else []
  driven = record.get("summary") if isinstance(record.get("summary"), dict) else {}
  return {"drive": drive, "time": meta.get("time"), "added": meta.get("added"), "seconds": round(seconds, 1), "minutes": len(minutes),
          "size": sum(f["size"] for f in files.values()), "keep": bool(meta.get("keep")), "video": bool(durations),
          "title": meta.get("title", ""), "note": meta.get("note", ""), "saved": store.safe(meta), "stripped": bool(meta.get("stripped")),
          "saving": bool(meta.get("archived")), "originals": sum(rel.endswith(".hevc") for rel in files),
          "report": "report.html" in files or "report.json" in files, "marks": len(marks),
          "kinds": dict(Counter(str(m.get("kind")) for m in marks)),
          **{key: driven[key] for key in ("meters", "engagedMeters") if isinstance(driven.get(key), (int, float))}}


class Handler(BaseHTTPRequestHandler):
  protocol_version = "HTTP/1.1"
  server_version = "WhiskersCloud"
  sys_version = ""
  timeout = 60

  @property
  def app(self) -> Server:
    return self.server  # type: ignore[return-value]

  def log_message(self, format, *args):  # noqa: A002
    if not self.app.quiet:
      path = SECRET_PART.sub("/s/...", urlsplit(self.path).path)  # and no query: both can have what opens something
      sys.stderr.write(f"{self.client()} {self.command} {ascii(path)[1:-1]} {SECRET_PART.sub('/s/...', str(args[1])) if len(args) > 1 else ''}\n")

  def client(self) -> str:
    return str(self.client_address[0])

  # *** who is asking ***

  def role(self) -> str | None:
    tokens, given = self.app.tokens, []
    header = self.headers.get("Authorization", "")
    if header.startswith("Bearer "):
      given.append(header[7:].strip())
    elif header.startswith("Basic "):  # a browser asking for a password: the viewer token
      try:
        given.append(base64.b64decode(header[6:]).decode().partition(":")[2])
      except (ValueError, UnicodeDecodeError):
        pass
    cookie = re.search(r"(?:^|;\s*)whiskers=([0-9a-f]{64})", self.headers.get("Cookie", ""))
    for token in given:
      for role in ("device", "viewer", "archive"):
        if tokens.get(role) and same(token, tokens[role]):
          return role
    return "viewer" if cookie and same(cookie[1], self.app.cookie) else None

  # *** answering ***

  def reply(self, status: int, body: bytes = b"", kind: str = "application/json", headers: dict | None = None, csp: str = CSP):
    self.send_response(status)
    self.send_header("Content-Type", kind)
    self.send_header("Content-Length", str(len(body)))
    self.security(csp)
    for name, value in (headers or {}).items():
      self.send_header(name, value)
    self.end_headers()
    if self.command != "HEAD":
      self.wfile.write(body)

  def security(self, csp: str = CSP):
    self.send_header("Content-Security-Policy", csp)
    self.send_header("X-Content-Type-Options", "nosniff")
    self.send_header("Referrer-Policy", "no-referrer")
    if self.close_connection:
      self.send_header("Connection", "close")

  def json(self, value, status: int = 200):
    body = json.dumps(value).encode()
    headers = {"Cache-Control": "no-store"}
    if len(body) > 4096 and "gzip" in self.headers.get("Accept-Encoding", ""):
      body, headers["Content-Encoding"] = gzip.compress(body, 5), "gzip"
    self.reply(status, body, headers=headers)

  def send_file(self, path: Path, kind: str, name: str | None = None, csp: str = CSP, cache: str = "no-cache"):
    try:
      f = open(path, "rb")
    except OSError:
      raise Refused(404, "not here") from None

    def read(start: int, end: int):
      f.seek(start)
      while start < end:
        block = f.read(min(end - start, 1 << 16))
        if not block:
          break
        start += len(block)
        yield block
    with f:
      self.send_parts(os.fstat(f.fileno()).st_size, read, kind, name, csp, cache)

  def send_parts(self, size: int, read, kind: str, name: str | None = None, csp: str = CSP, cache: str = "no-cache"):
    """With ranges, which a phone's video player needs. read(start, end) gives the bytes in pieces."""
    start, end, status = 0, size - 1, 200
    wanted = re.fullmatch(r"bytes=(\d{0,18})-(\d{0,18})", self.headers.get("Range", ""))
    if wanted and (wanted[1] or wanted[2]):
      if wanted[1]:
        start, end = int(wanted[1]), min(int(wanted[2]) if wanted[2] else size - 1, size - 1)
      else:
        start = max(0, size - int(wanted[2]))
      if start >= size or end < start:
        return self.reply(416, headers={"Content-Range": f"bytes */{size}"})
      status = 206
    self.send_response(status)
    self.send_header("Content-Type", kind)
    self.send_header("Content-Length", str(end - start + 1))
    self.send_header("Accept-Ranges", "bytes")
    self.send_header("Cache-Control", f"private, {cache}")
    if status == 206:
      self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
    if name:
      self.send_header("Content-Disposition", f'attachment; filename="{name}"')
    self.security(csp)
    self.end_headers()
    left = end - start + 1
    if self.command != "HEAD":
      try:
        for block in read(start, end + 1):
          self.wfile.write(block)
          left -= len(block)
      except (Refused, media.Bad, OSError) as e:
        self.close_connection = True  # the length was promised already: only a broken connection says that something is missing
        if not isinstance(e, (ConnectionError, socket.timeout)):
          self.log_message("%s %s", self.path, f"broke off: {e}")
        return
      if left:
        self.close_connection = True

  def send_page(self, page: tuple):
    """One of the viewer's own files, small where the browser can unpack it: a phone may be on a slow connection."""
    file, kind = page
    if file.startswith("assets/"):
      return self.send_file(WEB / file, kind, cache="max-age=86400")
    body, headers = (WEB / file).read_bytes(), {"Cache-Control": "private, no-cache", "Vary": "Accept-Encoding"}
    if file in ("sw.js", "index.html"):  # both say it, so that a page can tell whether it is an old one
      body = body.replace(b"__VERSION__", self.app.web_version.encode())
    if "gzip" in self.headers.get("Accept-Encoding", ""):
      body, headers["Content-Encoding"] = gzip.compress(body, 6), "gzip"
    self.reply(200, body, kind, headers)

  # *** requests ***

  def do_GET(self):
    self.handle_request("GET")

  def do_HEAD(self):
    self.handle_request("GET")

  def do_PUT(self):
    self.handle_request("PUT")

  def do_POST(self):
    self.handle_request("POST")

  def handle_request(self, method: str):
    self.body_left = int(self.headers.get("Content-Length") or 0) if (self.headers.get("Content-Length") or "0").isdigit() else 0
    try:
      if self.headers.get("Transfer-Encoding"):  # its body would be taken for the next request
        self.close_connection = True
        self.connection.settimeout(0.5)
        try:
          self.rfile.read1(1 << 16)  # what came along with it, or closing would cut off the answer
        except socket.timeout:  # noqa: UP041
          pass
        raise Refused(411, "a length is needed")
      url = urlsplit(self.path)
      path, query = unquote(url.path), {k: v[-1] for k, v in parse_qs(url.query).items()}
      fresh = OWN_FILE.fullmatch(path)
      self.answer(method, fresh[1] if fresh else path, query)
      if 0 < self.body_left <= 1 << 16:  # nobody wanted it, but closing over an unread body can cut off the answer
        self.read_body(self.body_left)
    except (Refused, media.Bad) as error:
      e = error if isinstance(error, Refused) else Refused(404, str(error))
      # take what was sent: answering over an unread body makes the sender see a broken connection instead of the answer
      while 0 < self.body_left <= BODY_LIMIT and self.read_body(1 << 16):
        pass
      self.close_connection = self.close_connection or self.body_left > 0
      self.json({"error": str(e), **e.extra}, e.status)
    except (ConnectionError, socket.timeout):  # noqa: UP041, two classes before Python 3.10
      self.close_connection = True
    except Exception:
      self.app.failures += 1
      sys.excepthook(*sys.exc_info())
      self.close_connection = True
      try:
        self.json({"error": "the server failed"}, 500)
      except OSError:
        pass

  def answer(self, method: str, path: str, query: dict):
    if method == "GET" and path == "/" and "token" in query and same(query["token"], self.app.tokens["viewer"]):
      # the link for a new phone: it becomes a cookie, so that the token isn't left in the address bar
      cookie = f"whiskers={self.app.cookie}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Strict"
      return self.reply(303, headers={"Location": "/", "Set-Cookie": cookie})
    if method == "GET" and (path in WATCHING or path in LOOKS):
      return self.send_page(LOOKS.get(path) or WATCHING[path])
    if path.startswith("/s/"):
      return self.share_request(method, path, query)
    role = self.role()
    if role is None:
      self.close_connection = True
      return self.reply(401, b'{"error": "a token is needed"}', headers={"WWW-Authenticate": 'Basic realm="WhiskersCloud", charset="UTF-8"'})
    if path.startswith("/api/device/"):
      if role != "device":
        raise Refused(403, "only for the device")
      self.device_request(method, path[len("/api/device/"):], query)
    elif role == "archive":
      self.archive_request(method, path)
    elif path.startswith("/api/archive/"):
      raise Refused(403, "only for the PC that saves the kept drives")
    else:
      if role != "viewer":
        raise Refused(403, "the device's token only uploads")
      self.viewer_request(method, path, query)

  def read_body(self, n: int) -> bytes:
    data = self.rfile.read(min(n, self.body_left))
    self.body_left -= len(data)
    return data

  def body(self, limit: int) -> bytes:
    if self.body_left > limit:
      raise Refused(413, "too large")
    return self.read_body(self.body_left)

  def device_request(self, method: str, path: str, query: dict):
    store = self.app.store
    if method == "GET" and path == "index":
      store.seen()
      return self.json(store.index())
    if method == "POST" and path == "status":
      try:
        status = json.loads(self.body(65536))
        if isinstance(status.get("kept"), list):
          store.device_keeps([str(d) for d in status["kept"][:5000]])
        store.seen({k: status[k] for k in ("free", "total", "version", "branch", "waiting", "name") if isinstance(status.get(k), (str, int, float))})
      except (ValueError, TypeError, AttributeError) as e:
        raise Refused(400, "not a status") from e
      return self.json({})
    if method == "POST" and path == "drive":
      try:
        store.car_said([{"state": e["state"], "why": str(e.get("why", ""))[:80], "at": float(e["at"])} for e in json.loads(self.body(65536))[-50:]
                        if e["state"] in ("driving", "parked")])
      except (ValueError, TypeError, KeyError, AttributeError) as e:
        raise Refused(400, "not understood") from e
      store.seen()
      return self.json({})
    if method == "POST" and path == "settings":
      store.seen()
      return self.json({"version": store.add_settings(self.body(4 * 1024 * 1024))})
    if path.startswith("upload/") and method in ("GET", "PUT"):
      drive, _, rel = path[len("upload/"):].partition("/")
      try:
        size, sha = int(query["size"]), query["sha256"]
        offset = int(self.headers.get("X-Offset") or 0)
        when = float(query["time"]) if query.get("time") else None
      except (KeyError, ValueError) as e:
        raise Refused(400, "size and sha256 are needed") from e
      store.seen()
      if method == "GET":
        return self.json(store.offset(drive, rel, size, sha))
      if self.body_left > BODY_LIMIT:
        raise Refused(413, "send it in smaller pieces")
      if when is not None and not 0 < when < 1e11:
        raise Refused(400, "not a time")
      result = store.receive(drive, rel, size, sha, offset, self.body_left, self.read_body, when, query.get("keep") == "1")
      if self.body_left:  # the connection broke in the middle
        self.close_connection = True
      return self.json(result)
    raise Refused(404, "no such thing")

  def archive_request(self, method: str, path: str):
    """The PC may read the kept drives and the backups, and say what it has."""
    store, parts = self.app.store, path.strip("/").split("/")
    if method == "GET" and path == "/api/archive/car":
      return self.json({"events": store.car()})
    if method == "GET" and path == "/api/archive/index":
      return self.json({"drives": store.archive(), "backups": [[p.name, p.stat().st_size] for p in store.backups()]})
    if method == "POST" and path == "/api/archive/saved":
      try:
        body = json.loads(self.body(2 * 1024 * 1024))
        drive, files = check_drive(body["drive"]), {str(rel): str(sha) for rel, sha in body["files"].items()}
      except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise Refused(400, "not understood") from e
      store.archived(drive, files)
      return self.json({"safe": store.safe(store.meta(drive))})
    if method == "POST" and path == "/api/archive/status":
      try:
        said = json.loads(self.body(65536))
        store.pc_said({k: said[k] for k in ("free", "used", "problem", "folder", "name", "waiting", "paused") if isinstance(said.get(k), (str, int, float))})
      except (ValueError, TypeError, AttributeError) as e:
        raise Refused(400, "not understood") from e
      return self.json({})
    if method == "GET" and len(parts) == 2 and parts[0] == "backup":
      found = next((p for p in store.backups() if p.name == parts[1]), None)
      if found is None:
        raise Refused(404, "not here")
      return self.send_file(found, "application/gzip")
    if method == "GET" and len(parts) >= 2 and parts[0] in ("files", "save"):
      drive = check_drive(parts[1][:-4] if parts[0] == "save" and parts[1].endswith(".mp4") else parts[1])
      if not store.meta(drive).get("keep"):
        raise Refused(403, "this drive isn't kept")
      if parts[0] == "save":
        return self.whole(drive, {})
      return self.send_file(store.file(drive, "/".join(parts[2:])), "application/octet-stream")
    raise Refused(403, "this token only saves kept drives")

  def whole(self, drive: str, query: dict):
    """A drive or a part of it as one MP4, for downloading it, and for browsers that can't play it in pieces."""
    view, quality = query.get("view", "road"), query.get("quality", "sd")
    if view not in media.VIEWS or quality not in media.QUALITIES[view]:
      raise Refused(400, "no such view")
    try:
      begin, end = float(query.get("from", 0)), float(query.get("to", 1e6))
    except ValueError:
      raise Refused(400, "not a time") from None
    if not 0 <= begin < end <= 1e6:
      raise Refused(400, "not a time")
    video = self.app.media.whole(drive, view, quality, begin, end)
    part = "" if (begin, end) == (0, 1e6) else f"--{int(begin)}-{int(end)}s"
    name = f"{drive}--{view}{part}.mp4" if query.get("download") else None
    self.send_parts(video.size, video.read, "video/mp4", name)

  def play(self, method: str, parts: list, query: dict):
    """/play/<drive>/<view>/<quality>.json or .m3u8, /play/<drive>/<minute>/<source>/<piece>"""
    videos, drive = self.app.media, check_drive(parts[1])
    if not self.app.store.meta(drive):
      raise Refused(404, "no such drive")
    if len(parts) == 4 and parts[2] in media.VIEWS:
      view, (quality, _, kind) = parts[2], parts[3].partition(".")
      if parts[3] == "master.m3u8":
        return self.playlist(videos.master(drive, view))
      if quality not in media.QUALITIES[view] or kind not in ("json", "m3u8"):
        raise Refused(404, "no such thing")
      stream = videos.stream(drive, view, quality)
      return self.json(stream) if kind == "json" else self.playlist(videos.playlist(stream, "../"))
    if len(parts) == 5 and re.fullmatch(r"(0|[1-9]\d{0,3})", parts[2]) and parts[3] in media.SOURCES:
      minute, source = int(parts[2]), parts[3]
      try:
        asc = bytes.fromhex(query.get("au", ""))
        if len(asc) not in (0, 2, 5):
          raise ValueError
        if parts[4] == "init.mp4":
          return self.reply(200, videos.header(drive, minute, source, asc), "video/mp4", {"Cache-Control": f"private, {FOR_EVER}"})
        name = media.PIECE_NAME.fullmatch(parts[4])
        at, length = int(query["t"]), int(query["e"])
        if name is None or not 0 <= at < 1 << 40 or not 0 < length < 600 * media.CLOCK:
          raise ValueError
      except (KeyError, ValueError):
        raise Refused(400, "no such piece") from None
      body = videos.piece(drive, minute, source, int(name[1]), int(name[2]), at, length, asc)
      return self.reply(200, body, "video/iso.segment", {"Cache-Control": f"private, {FOR_EVER}"})
    raise Refused(404, "no such thing")

  def playlist(self, text: str, cache: str = "no-cache"):
    self.reply(200, text.encode(), "application/vnd.apple.mpegurl", {"Cache-Control": f"private, {cache}"})

  def cut_request(self, parts: list, query: dict):
    """/cut/<drive>/<recipe>/...: a drive, or a part of it, in a video format (cut.py). With a camera before the name of the file: that one alone."""
    drive, what, cutter = check_drive(parts[1]), parts[-1], self.app.cutter
    if not self.app.store.meta(drive):
      raise Refused(404, "no such drive")
    one = cutter.cut(drive, cut.from_spec(parts[2]))
    if len(parts) == 5:
      one = cutter.track(one, parts[3])
    number, for_ever = re.fullmatch(r"(\d{1,5})\.m4s", what, re.ASCII), {"Cache-Control": f"private, {FOR_EVER}"}
    if (number or what == "init.mp4") and query.get("v", one.version) != one.version:
      raise Refused(404, "This drive has changed.")  # the player asks what there is now
    if number:
      return self.reply(200, cutter.fragment(one, int(number[1]), ahead=2), "video/iso.segment", for_ever)
    if what == "init.mp4":
      return self.reply(200, cutter.init(one), "video/mp4", for_ever)
    if what == "video.json":
      return self.json(cutter.stream(one))
    if what == "video.m3u8":
      return self.playlist(self.app.media.playlist(cutter.stream(one)))
    if what == "state.json":
      return self.json(cutter.state(one, query.get("make") == "1"))
    if what == "video.mp4":
      file = cutter.whole(one)
      return self.send_parts(file.size, file.read, "video/mp4", f"{drive}--{int(one.minutes[0][1])}s.mp4" if query.get("download") else None)
    if what == "still.jpg":
      try:
        at, width = float(query.get("at", 0)), int(query.get("w", 1280))
        if not 0 <= at <= 1e6 or not 64 <= width <= 2560:
          raise ValueError
      except ValueError:
        raise Refused(400, "not a time") from None
      return self.send_file(cutter.still(one, at, width), "image/jpeg", cache="max-age=3600")
    raise Refused(404, "no such thing")

  def said(self) -> dict:
    try:
      value = json.loads(self.body(65536) or b"{}")
    except (ValueError, RecursionError) as e:
      raise Refused(400, "not understood") from e
    if not isinstance(value, dict):
      raise Refused(400, "not understood")
    return value

  def made_here(self, parts: list):
    """Changes to the formats and the links."""
    fields, formats, shares = self.said(), self.app.formats, self.app.shares
    which, what = (parts[2] if len(parts) > 2 else ""), "/".join(parts[3:])
    if parts[1] == "formats":
      made = None
      if len(parts) == 2:
        made = formats.save(fields)
      elif which == "restore" and not what:
        formats.restore()
      elif not what:
        made = formats.save(fields, which)
      elif what == "remove":
        formats.remove(which)
      elif what == "favorite":
        formats.favor(which)
      else:
        raise Refused(404, "no such thing")
      return self.json({**formats.list(), "saved": made})
    if len(parts) == 2:
      return self.json({"share": shares.create(fields), "site": self.app.site})
    if not what:
      return self.json({"share": shares.change(which, fields), "site": self.app.site})
    if what == "edit":
      return self.json({"share": shares.edit(which, fields), "site": self.app.site})
    if what == "again":
      return self.json({"share": shares.again(which, fields), "site": self.app.site})
    if what == "end":
      shares.end(which)
    elif what == "forget":
      shares.forget(which)
    else:
      raise Refused(404, "no such thing")
    return self.json({})

  # *** links, for people without an account ***

  def share_request(self, method: str, path: str, query: dict):
    """/s/<token>: the page; below it, what the page asks for. The token is all that counts here: who is signed in doesn't, and nothing else can be
    reached this way."""
    shares, (token, *what) = self.app.shares, path.split("/")[2:]
    page = method == "GET" and what in ([], [""])
    try:
      if not TOKEN.fullmatch(token):
        raise Refused(404, GONE)
      name, share = shares.find(token)
    except Refused:
      if page:
        return self.share_page(None, "")
      raise
    if method == "POST":
      if self.headers.get("X-Whiskers") != "1":
        raise Refused(403, "not from this viewer")
      if what != ["open"]:
        raise Refused(404, GONE)
      key = shares.unlock(name, share, str(self.said().get("password", ""))[:200], self.client())
      cookie = f"whiskers-share={key}; Path=/s/{token}; Max-Age=2592000; HttpOnly; SameSite=Lax{self.app.secure}"
      return self.reply(200, b"{}", headers={**NO_STORE, "Set-Cookie": cookie})
    if method != "GET":
      raise Refused(405, "not here")
    if page:
      return self.share_page(share, token)
    given = re.search(r"(?:^|;\s*)whiskers-share=([0-9a-f]{64})(?:;|$)", self.headers.get("Cookie", ""))
    if share["password"] is not None and not (given and same(given[1], shares.key(share))):
      if what == ["about.json"]:
        return self.json({"locked": True})
      raise Refused(403, "This video has a password.", locked=True)
    self.shared(name, share, what, query)

  def share_page(self, share: dict | None, token: str):
    """Its title and picture are in the page itself, for the apps that show a preview of a link. With a password there are none."""
    title, more = "Shared video", ""
    if share is not None and share["password"] is None:
      title = share["title"] or title
      first, place = share["videos"][0]["recipe"], f"{self.app.site}/s/{token}"
      more = "".join(f'<meta property="og:{name}" content="{html.escape(str(value))}">\n' for name, value in (
        ("type", "video.other"), ("site_name", "WhiskersCloud"), ("title", title), ("url", place), ("image", f"{place}/poster.jpg"),
        ("image:width", first["width"]), ("image:height", first["height"])) if self.app.site or name not in ("url", "image")) + \
        '<meta name="twitter:card" content="summary_large_image">\n'
    text = (WEB / SHARE_PAGE).read_text(encoding="utf-8").replace("__VERSION__", self.app.web_version)
    text = text.replace("__TITLE__", html.escape(title)).replace("__MORE__", more)
    self.reply(200 if share is not None else 404, text.encode(), HTML, {**NO_STORE, "X-Robots-Tag": "noindex, nofollow"} if not self.app.secure else NO_STORE)

  def shared(self, name: str, share: dict, what: list, query: dict):
    shares, archive = self.app.shares, share["source"] == "archive"
    if what == ["about.json"]:
      away, videos = shares.standing(name, share)
      return self.json({"locked": False, "title": share["title"], "seconds": share["seconds"], "sound": share["sound"], "download": share["download"],
                        "expires": share["expires"], "now": now(), "away": away, "videos": videos})
    if what == ["poster.jpg"]:
      return self.send_file(shares.folder / name / "poster.jpg", "image/jpeg", cache="no-store")
    if len(what) not in (2, 3) or not re.fullmatch(r"\d", what[0], re.ASCII) or int(what[0]) >= len(share["videos"]):
      raise Refused(404, GONE)
    n, file, camera = int(what[0]), what[-1], what[1] if len(what) == 3 else ""
    number = re.fullmatch(r"(\d{1,5})\.m4s", file, re.ASCII)
    if file in ("video.json", "video.m3u8"):
      stream = shares.watched(name, share, n).stream if not camera else shares.track_stream(share, n, camera)
      shares.visited(name, self.client())
      return self.json(stream) if file == "video.json" else self.playlist(self.app.media.playlist(stream), "no-store")
    if file == "video.mp4" and not camera:
      if not share["download"]:
        raise Refused(403, "This video can only be watched.")
      called = (re.sub(r"[^A-Za-z0-9 _-]", "", share["title"]).strip()[:60] or "Shared video") + ".mp4"
      if archive:
        return self.pass_on(shares.there(share, n, file), called)
      whole = shares.whole(name, share, n)
      return self.send_parts(whole.size, whole.read, "video/mp4", called, cache="no-store")
    if not number and file != "init.mp4":
      raise Refused(404, GONE)
    if camera:
      shares.may_see(share, n, camera)
    if archive:
      return self.pass_on(shares.there(share, n, f"{camera}/{file}" if camera else file), "")
    if camera:
      body = shares.track_piece(share, n, camera, int(number[1]) if number else None)
      return self.reply(200, body, "video/iso.segment" if number else "video/mp4", NO_STORE)
    if number:
      return self.reply(200, shares.piece(name, share, n, int(number[1])), "video/iso.segment", NO_STORE)
    self.reply(200, shares.init(name, share, n), "video/mp4", NO_STORE)

  def viewer_request(self, method: str, path: str, query: dict):
    store = self.app.store
    parts = path.strip("/").split("/")
    if method == "GET" and path == "/api/session":
      return self.json({"public": False, "archive": bool(self.app.desktop.config())})
    if parts[0] == "archive":
      return self.desktop_request(method, path[len("/archive"):], query)
    if method == "POST":
      # another website in the same browser could send the password or cookie along, but not this header
      if self.headers.get("X-Whiskers") != "1":
        raise Refused(403, "not from this viewer")
      if len(parts) == 4 and parts[:2] == ["api", "drives"] and parts[3] in ("keep", "delete", "restore", "about"):
        drive = check_drive(parts[2])
        keep, about = self.said_about()
        if parts[3] == "restore":
          store.restore(drive)
          return self.json({})
        if not store.meta(drive):
          raise Refused(404, "no such drive")
        if parts[3] == "keep":
          store.set_keep(drive, keep)
        elif parts[3] == "about":
          store.change(drive, **about)
          if self.app.desktop.config():
            self.app.desktop.name(drive, about)  # for when this server has given the drive up
        else:
          store.remove(drive, "deleted")
        return self.json({})
      if parts[:2] in (["api", "formats"], ["api", "shares"]):
        return self.made_here(parts)
      raise Refused(404, "no such thing")
    if method != "GET":
      raise Refused(405, "not here")
    if path in PAGES:
      return self.send_page(PAGES[path])
    if path == "/api/drives":
      drives = [summary(store, d) for d in store.names()]
      drives.sort(key=lambda d: (d["time"] or d["added"] or 0, d["drive"]), reverse=True)
      versions = store.settings_versions()
      return self.json({"drives": drives, "device": store.device(), "used": store.used(), "quota": store.quota, "free": store.free_space(),
                        "floor": store.floor, "settings": [int(v) / 1000 for v in versions], "now": now(), "pc": store.pc(),
                        "encoder": read_json(store.root / "encoder.json", {}), "trash": len(store.trashed()), "arriving": store.arriving()})
    if path == "/api/formats":
      return self.json(self.app.formats.list())
    if path == "/api/shares":
      return self.json({"shares": self.app.shares.list(), "site": self.app.site, "now": now(), "used": tree_size(store.shares)})
    if path == "/api/storage":
      return self.json(self.storage())
    if path == "/api/events":
      return self.json({"events": store.events(200)})
    if path == "/api/trash":
      return self.json({"drives": [{"drive": name, "time": m.get("time"), "added": m.get("added"), "title": m.get("title", ""), "deleted": m.get("deleted"),
                                    "size": tree_size(store.trash / name), "seconds": sum(m.get("durations", {}).values())} for name, m in store.trashed()]})
    if path == "/api/health":
      return self.json(self.health())
    if len(parts) == 3 and parts[:2] == ["api", "story"]:
      if not store.meta(check_drive(parts[2])):
        raise Refused(404, "no such drive")
      return self.json(self.app.stories.story(parts[2]))
    if parts[0] == "play" and len(parts) in (4, 5):
      return self.play(method, parts, query)
    if len(parts) in (4, 5) and parts[0] == "cut":
      return self.cut_request(parts, query)
    if len(parts) == 2 and parts[0] == "save" and parts[1].endswith(".mp4"):
      drive = check_drive(parts[1][:-4])
      if not store.meta(drive):
        raise Refused(404, "no such drive")
      return self.whole(drive, query)
    if len(parts) == 3 and parts[0] == "strip" and re.fullmatch(r"(0|[1-9]\d{0,3})\.jpg", parts[2]):
      return self.send_file(self.app.videos.strip(check_drive(parts[1]), parts[2][:-4]), "image/jpeg", cache="max-age=86400")
    if len(parts) == 3 and parts[0] == "wave" and re.fullmatch(r"(0|[1-9]\d{0,3})\.json", parts[2]):
      return self.json(self.app.videos.wave(check_drive(parts[1]), parts[2][:-5]))
    if len(parts) == 3 and parts[:2] == ["api", "drives"]:
      drive = check_drive(parts[2])
      meta = store.meta(drive)
      if not meta:
        raise Refused(404, "no such drive")
      files = store.drives / drive / "files"
      report = read_json(files / "report.json", {})
      return self.json({**summary(store, drive), "durations": meta.get("durations", {}), "record": read_json(files / "record.json", {}),
                        "files": {rel: f["size"] for rel, f in meta.get("files", {}).items()}, "reportData": report,
                        "views": self.app.media.views(drive), "archived": drive in self.app.desktop.names()})
    if len(parts) >= 3 and parts[0] == "files":
      drive, rel = parts[1], "/".join(parts[2:])
      return self.send_file(store.file(drive, rel), "application/octet-stream", f"{drive}--{rel.replace('/', '--')}")
    if len(parts) == 3 and parts[0] == "video" and re.fullmatch(r"(0|[1-9]\d{0,3})\.mp4", parts[2]):
      return self.send_file(self.app.videos.mp4(check_drive(parts[1]), parts[2][:-4]), "video/mp4", cache="max-age=3600")
    if len(parts) == 2 and parts[0] == "thumb" and parts[1].endswith(".jpg"):
      return self.send_file(self.app.videos.thumbnail(check_drive(parts[1][:-4])), "image/jpeg", cache="max-age=3600")
    if len(parts) == 2 and parts[0] == "report":
      return self.send_file(store.file(parts[1], "report.html"), "text/html; charset=utf-8", csp=REPORT_CSP)
    if path == "/api/settings":
      return self.json({"versions": store.settings_versions()})
    if len(parts) == 3 and parts[:2] == ["api", "settings"]:
      return self.json(store.get_settings(parts[2]))
    raise Refused(404, "no such thing")

  def said_about(self) -> tuple:
    try:
      body = json.loads(self.body(16384) or b"{}")
      return bool(body.get("keep", True)), {name: " ".join(str(body[name]).split())[:limit] for name, limit in (("title", 80), ("note", 500)) if name in body}
    except (ValueError, AttributeError, RecursionError) as e:
      raise Refused(400, "not understood") from e

  # *** the archive on the PC ***

  def desktop_request(self, method: str, path: str, query: dict):
    """/archive/... is what /... is for the drives here. A PC that can't answer is 424, with the reason in words, and never one of this server's errors."""
    store, desk, parts = self.app.store, self.app.desktop, path.strip("/").split("/")
    if method == "POST":
      if self.headers.get("X-Whiskers") != "1":
        raise Refused(403, "not from this viewer")
      if len(parts) != 4 or parts[:2] != ["api", "drives"] or parts[3] != "about":
        raise Refused(404, "the archive is only for reading")
      drive, (_, about) = check_drive(parts[2]), self.said_about()
      if drive not in desk.names():
        raise Refused(404, "no such drive")
      desk.name(drive, about)
      if store.meta(drive):
        store.change(drive, **about)
      return self.json({})
    if method != "GET":
      raise Refused(405, "not here")
    if path == "/api/drives":
      found, titles = desk.drives(query.get("known") == "1"), desk.titles()
      for line in found["drives"]:
        self.as_known_here(line, titles)
      found["drives"].sort(key=lambda d: (d.get("time") or d.get("added") or 0, d["drive"]), reverse=True)
      return self.json({**found, "now": now()})
    asked = path_of(path, query)
    if parts[:2] == ["api", "drives"]:
      found = desk.json(asked)
      self.as_known_here(found, desk.titles())
      return self.json(found)
    if parts[0] == "thumb":
      kept = store.cache / "archive" / parts[1]
      if not kept.is_file():
        with desk.open(asked) as answer:
          if answer.status != 200:
            raise Refused(404, "no picture")
          body = answer.read(BODY_LIMIT)
        kept.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        new = kept.with_name(f".{kept.name}.{threading.get_ident()}")
        new.write_bytes(body)
        os.replace(new, kept)
      return self.send_file(kept, "image/jpeg", cache="max-age=86400")
    self.pass_on(asked)

  def as_known_here(self, line: dict, titles: dict):
    """A drive of the archive, with its name and with what this server has of it."""
    drive, meta = line["drive"], self.app.store.meta(line["drive"])
    about = {name: (meta or titles.get(drive, {})).get(name) or "" for name in ("title", "note")}
    line.update(about, cloud=bool(meta), lacks=self.app.desktop.lacks(line, meta.get("files", {})))
    if meta:
      line["time"] = meta.get("time") or line.get("time")
      if about != {name: titles.get(drive, {}).get(name, "") for name in ("title", "note")}:
        self.app.desktop.name(drive, about)

  def pass_on(self, asked: str, link: str | None = None):
    """What the PC answers, as it comes, with the range that the browser wants. link: for whoever has a link, under this name if it is to be saved. They get
    the video and nothing that says where it is from."""
    try:
      self._pass_on(asked, link)
    except Refused as e:
      raise e if link is None else unnamed(e) from None

  def _pass_on(self, asked: str, link: str | None):
    sent = {"Range": self.headers["Range"]} if self.headers.get("Range") else {}
    if "gzip" in self.headers.get("Accept-Encoding", "") and link is None:
      sent["Accept-Encoding"] = "gzip"
    with self.app.desktop.open(asked, self.command, sent) as answer:
      if answer.status not in (200, 206, 416):
        self.app.desktop.said(answer)  # raises what it says
        raise Refused(424, "Your PC gave a strange answer.")
      kind, length = answer.headers.get("Content-Type", ""), answer.headers.get("Content-Length", "")
      if not length.isdigit():
        raise Refused(424, "Your PC gave a strange answer.")
      self.send_response(answer.status)
      self.send_header("Content-Type", kind if kind in KINDS else "application/octet-stream")
      for name in PASSED if link is None else PASSED[:3]:
        if answer.headers.get(name):
          self.send_header(name, answer.headers[name])
      if link is not None:
        self.send_header("Cache-Control", NO_STORE["Cache-Control"])
      if link:
        self.send_header("Content-Disposition", f'attachment; filename="{link}"')
      self.security(REPORT_CSP if asked.startswith("/report/") else CSP)
      self.end_headers()
      left = 0 if self.command == "HEAD" else int(length)
      try:
        while True:
          block = answer.read(1 << 16)
          if not block:
            break
          self.wfile.write(block)
          left -= len(block)
      except (OSError, http.client.HTTPException):
        left = 1
      if left:  # the length was promised already: only a broken connection says that something is missing
        self.close_connection = True

  # *** how it is ***

  def storage(self) -> dict:
    """What fills the room."""
    store = self.app.store
    found = dict.fromkeys(("small", "originals", "logs", "copies", "other"), 0)
    found["shares"] = tree_size(store.shares)
    kept = 0
    for drive in store.names():
      meta, size = store.meta(drive), 0
      for rel, f in meta.get("files", {}).items():
        name = rel.rsplit("/", 1)[-1]
        kind = "small" if name == "qcamera.ts" else "originals" if name.endswith(".hevc") else "logs" if "log" in name else "other"
        found[kind] += f["size"]
        size += f["size"]
      copies = tree_size(store.drives / drive / "view")
      found["copies"] += copies
      kept += size + copies if meta.get("keep") else 0
    return {**found, "trash": tree_size(store.trash), "cache": tree_size(store.cache), "kept": kept, "used": store.used(), "quota": store.quota,
            "free": store.free_space(), "floor": store.floor}

  def health(self) -> dict:
    """Everything that should make somebody look, in words."""
    store, problems = self.app.store, []
    device, pc, encoder, check = store.device(), store.pc(), read_json(store.root / "encoder.json", {}), store.last_check()
    if store.free_space() < store.floor:
      problems.append("The server's disk is nearly full.")
    if encoder and now() - encoder.get("at", 0) > 3600:
      problems.append("Nothing makes the compressed copies at the moment.")
    if check.get("bad"):
      problems.append(f"{check['bad']} damaged files. The 3X sends them again if it still has them.")
    newest = store.backups()[:1]
    if not newest or now() - newest[0].stat().st_mtime > 3 * 86400:
      problems.append("There is no recent backup of the account and the drive list.")
    if self.app.videos.ffmpeg is None:
      problems.append("The server has no ffmpeg: no pictures and no compressed copies.")
    kept = [store.meta(d) for d in store.names() if store.meta(d).get("keep")]
    unsafe = sum(not store.safe(m) for m in kept)
    if unsafe and pc and now() - pc.get("seen", 0) > 3 * 86400:
      problems.append(f"{unsafe} kept drives aren't on the PC yet, and it hasn't been here for days.")
    if pc.get("problem"):
      problems.append(f"PC: {pc['problem']}")
    return {"ok": not problems, "problems": problems, "started": self.app.started, "version": self.app.web_version, "received": store.received,
            "failures": self.app.failures, "device": device.get("seen"), "pc": pc.get("seen"), "encoder": encoder, "check": check,
            "backup": newest[0].stat().st_mtime if newest else None, "kept": len(kept), "unsafe": unsafe, "now": now()}


class PublicHandler(Handler):
  """For requests from the internet. Tailscale has taken off the HTTPS and says in X-Forwarded-For who it was."""
  timeout = 20

  @property
  def app(self) -> PublicServer:
    return self.server  # type: ignore[return-value]

  def client(self) -> str:
    return self.headers.get("X-Forwarded-For", "?").split(",")[-1].strip()[:45] if hasattr(self, "headers") else "?"

  def security(self, csp: str = CSP):
    self.close_connection = True  # Tailscale would send different people's requests over one connection
    super().security(csp)
    self.send_header("Strict-Transport-Security", "max-age=31536000")
    self.send_header("Cross-Origin-Opener-Policy", "same-origin")
    self.send_header("Cross-Origin-Resource-Policy", "same-origin")
    self.send_header("X-Robots-Tag", "noindex, nofollow")

  def signed_in(self, how: str):
    cookie = f"{COOKIE}={self.app.account.sign_in(how)}; Path=/; Max-Age={SESSION_LIFE}; Secure; HttpOnly; SameSite=Strict"
    self.reply(200, b"{}", headers={"Cache-Control": "no-store", "Set-Cookie": cookie})

  def fields(self) -> dict:
    try:
      value = json.loads(self.body(65536))
    except (ValueError, RecursionError) as e:
      raise Refused(400, "not understood") from e
    if not isinstance(value, dict):
      raise Refused(400, "not understood")
    return value

  def text(self, fields: dict, name: str) -> str:
    value = fields.get(name)
    if not isinstance(value, str) or len(value) > 1000 or not value.isprintable():
      raise Refused(400, "not understood")
    return value

  def answer(self, method: str, path: str, query: dict):
    self.close_connection = True
    app, account = self.app, self.app.account
    if self.headers.get("Host", "").lower() not in (app.host, f"{app.host}:443"):
      raise Refused(421, "not this site")
    if method not in ("GET", "POST"):
      raise Refused(405, "not here")
    if method == "POST" and (self.headers.get("Origin") != f"https://{app.host}" or self.headers.get("X-Whiskers") != "1"):
      raise Refused(403, "not from this site")
    if method == "GET" and path in SIGN_IN_PAGES:
      return self.send_page(SIGN_IN_PAGES[path])
    if path.startswith("/s/"):
      self.connection.settimeout(60)  # a paused video
      return self.share_request(method, path, query)

    cookie = re.search(rf"(?:^|;\s*){COOKIE}=([\w-]{{43}})(?:;|$)", self.headers.get("Cookie", ""))
    session = account.session(cookie[1]) if cookie else None
    if method == "GET" and path == "/api/session":
      if session is None:
        return self.json({"public": True, "signedIn": False, "passkeys": passkey.AVAILABLE})
      return self.json({"public": True, "signedIn": True, "name": account.load()["name"], "csrf": session["csrf"], "passkeys": passkey.AVAILABLE,
                        "archive": bool(app.desktop.config())})
    if method == "POST" and path in ("/api/login", "/api/login/passkey/options", "/api/login/passkey"):
      return self.sign_in(path)
    if session is None:
      if method == "GET" and path == "/":
        return self.reply(303, headers={"Location": "/login", "Cache-Control": "no-store"})
      raise Refused(401, "sign in first")
    self.connection.settimeout(60)  # a paused video
    if method == "POST" and not same(self.headers.get("X-CSRF", ""), session["csrf"]):
      raise Refused(403, "not from this site")
    if path == "/api/logout" or path.startswith("/api/account"):
      return self.account_request(method, path, session)
    self.viewer_request(method, path, query)

  def sign_in(self, path: str):
    app, account = self.app, self.app.account
    fields = self.fields()
    if path == "/api/login/passkey/options":
      return self.json(account.request_options(app.host))
    if path == "/api/login/passkey":
      try:
        account.check_passkey(fields, app.host)
      except passkey.Bad as e:
        self.note(f"passkey refused: {e}")
        raise Refused(401, "That passkey didn't work.") from None
      self.note("signed in with a passkey")
      return self.signed_in(f"passkey {fields['id']}")
    name, password = self.text(fields, "name"), self.text(fields, "password")
    app.limiter.attempt(self.client())
    if not account.right(name, password):
      self.note("wrong name or password")
      raise Refused(401, "Wrong email or password.")
    app.limiter.success(self.client())
    self.note("signed in with the password")
    return self.signed_in("password")

  def note(self, what: str):
    if not self.app.quiet:
      sys.stderr.write(f"{ascii(self.client())[1:-1]} {what}\n")

  def account_request(self, method: str, path: str, session: dict):
    account, host = self.app.account, self.app.host
    if method == "GET" and path == "/api/account":
      return self.json({"passkeys": account.passkeys()})
    if method != "POST":
      raise Refused(404, "no such thing")
    if path in ("/api/logout", "/api/account/logout-all"):
      account.sign_out(session["key"] if path == "/api/logout" else None)
      return self.reply(200, b"{}", headers={"Cache-Control": "no-store", "Clear-Site-Data": '"cache"',
                                            "Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0; Secure; HttpOnly; SameSite=Strict"})
    fields = self.fields()
    if path == "/api/account/password":
      self.app.limiter.attempt(self.client())
      if not account.right(account.load()["name"], self.text(fields, "current")):
        raise Refused(403, "The current password is wrong.")
      self.app.limiter.success(self.client())
      account.set_password(self.text(fields, "new"))
      self.note("password changed")
      return self.signed_in("password")
    # whoever finds an unlocked phone shouldn't be able to give themselves a key
    if now() - session["made"] > FRESH:
      raise Refused(403, "Sign in again first.", again=True)
    if path == "/api/account/passkeys/options":
      if not passkey.AVAILABLE:
        raise Refused(501, "The server has no python3-cryptography.")
      return self.json(account.creation_options(host, session["key"]))
    if path == "/api/account/passkeys/add":
      try:
        account.add_passkey(fields, fields.get("title", ""), host, session["key"])
      except passkey.Bad as e:
        self.note(f"new passkey refused: {e}")
        raise Refused(400, "That passkey couldn't be added.") from None
      self.note("passkey added")
    elif path in ("/api/account/passkeys/rename", "/api/account/passkeys/remove"):
      account.change_passkey(self.text(fields, "id"), self.text(fields, "title") if path.endswith("rename") else None)
      self.note("passkey changed")
    else:
      raise Refused(404, "no such thing")
    return self.json({"passkeys": account.passkeys()})


class Server(ThreadingHTTPServer):
  request_queue_size = 64  # a browser asks for a page and all its parts at once, and five would make the others wait a second
  daemon_threads = True
  quiet = False
  site, secure = "", ""  # where links are opened, and what their cookies need there

  def __init__(self, address: str, port: int, store: Store, tokens: dict, handler=Handler, inside: Server | None = None, kitchen: cut.Kitchen | None = None):
    if ":" in address:
      self.address_family = socket.AF_INET6
    super().__init__((address, port), handler)
    self.store, self.tokens = store, tokens
    if inside is None:
      self.videos, self.media, self.desktop, self.formats = Videos(store), media.Media(store.root), Desktop(store.root), Formats(store.root)
      self.stories = Stories(self.media)
      self.cutter = cut.Cutter(self.media, kitchen or cut.Kitchen(self.media), stories=self.stories)
      self.shares = Shares(store, self.cutter, self.desktop)
    else:  # the same caches, and one ffmpeg for both doors
      for name in ("videos", "media", "stories", "desktop", "formats", "cutter", "shares"):
        setattr(self, name, getattr(inside, name))
    self.started, self.failures = now(), 0
    self.web_version = web_version()
    self.cookie = hmac.new(tokens["viewer"].encode(), b"cookie", hashlib.sha256).hexdigest()

  def handle_error(self, request, client_address):
    if not isinstance(sys.exc_info()[1], (ConnectionError, socket.timeout)):  # phones drop connections all the time
      super().handle_error(request, client_address)


class PublicServer(Server):
  """A server of its own, so that nothing from the internet can take the device's place in line."""

  def __init__(self, port: int, store: Store, tokens: dict, host: str, account: Account, inside: Server | None = None):
    super().__init__("127.0.0.1", port, store, tokens, PublicHandler, inside)
    self.host, self.account, self.limiter = host.lower(), account, Limiter()
    self.site, self.secure = f"https://{self.host}", "; Secure"
    if inside is not None:
      inside.site = self.site  # a link is always the public address, wherever it was made
    self.room = threading.BoundedSemaphore(PUBLIC_AT_ONCE)

  def process_request(self, request, client_address):
    if not self.room.acquire(blocking=False):
      return self.shutdown_request(request)
    try:
      super().process_request(request, client_address)
    except BaseException:
      self.room.release()
      raise

  def process_request_thread(self, request, client_address):
    try:
      super().process_request_thread(request, client_address)
    finally:
      self.room.release()


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--data", type=Path, default=Path(os.environ.get("STATE_DIRECTORY", "/var/lib/whiskers-cloud")))
  parser.add_argument("--tokens", type=Path, help="default: tokens.json in the data folder")
  parser.add_argument("--address", default="auto", help="this machine's Tailscale address")
  parser.add_argument("--port", type=int, default=8321)
  parser.add_argument("--public-host", help="the name under which Tailscale Funnel offers this on the internet. Without it there is no such door")
  parser.add_argument("--public-port", type=int, default=8322, help="where Funnel finds it on this machine")
  parser.add_argument("--quota-gb", type=float, default=25.0)
  parser.add_argument("--floor-gb", type=float, default=10.0)
  args = parser.parse_args()
  if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(line_buffering=True)  # Python 3.8 keeps it to itself for a long time when it goes to the journal
  address = tailnet_address(find_tailnet_address() if args.address == "auto" else args.address)
  args.data.mkdir(parents=True, exist_ok=True, mode=0o700)
  tokens = make_tokens(args.tokens or args.data / "tokens.json")
  store = Store(args.data, int(args.quota_gb * GB), int(args.floor_gb * GB))
  server = Server(address, args.port, store, tokens, kitchen=cut.Far(media.Media(args.data), args.data / cut.SOCKET))

  def tidy():
    while True:
      for task in (server.shares.tidy, store.clean, back_up, check):
        try:
          task()
        except Exception:  # the next one is still worth it, and so is the next hour
          server.failures += 1
          sys.excepthook(*sys.exc_info())
      if stop.wait(3600):
        return

  def back_up():
    if store.backup_due():
      store.back_up()

  def check():
    if now() - store.last_check().get("at", 0) > CHECK_EVERY and not stop.wait(600):  # not while everything starts
      store.check_files(stop)
  stop = threading.Event()
  threading.Thread(target=tidy, daemon=True).start()
  threading.Thread(target=server.shares.run, args=(stop,), daemon=True).start()
  print(f"WhiskersCloud on {address}:{args.port}", flush=True)
  if args.public_host:
    public = PublicServer(args.public_port, store, tokens, args.public_host, Account(args.data), server)
    threading.Thread(target=public.serve_forever, daemon=True).start()
    print(f"https://{args.public_host} is answered on 127.0.0.1:{args.public_port}", flush=True)
  try:
    server.serve_forever()
  finally:
    stop.set()


if __name__ == "__main__":
  main()
