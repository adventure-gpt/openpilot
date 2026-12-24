#!/usr/bin/env python3
"""WhiskersCloud: the operator's own place for drives, reachable only over Tailscale. docs/whiskerspilot/CLOUD.md

It listens on the machine's Tailscale address and nowhere else, and every request needs a token: one for the device, which only uploads, and
one for looking, keeping and deleting. Only the standard library, and Python 3.8. cloud_deploy.py installs it.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

try:
  from openpilot.tools.whiskers.cloud.store import GB, Refused, Store, check_drive, now, read_json
except ImportError:  # on the server, where this folder is all there is
  from store import GB, Refused, Store, check_drive, now, read_json  # ty: ignore[import-not-found]

WEB = Path(__file__).with_name("web")
PAGES = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
         "/style.css": ("style.css", "text/css; charset=utf-8")}
TAILNET = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))
CSP = "default-src 'self'; img-src 'self' data:; frame-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
# a report is a page that the device made. It may look like anything, but not run or load anything
REPORT_CSP = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; frame-ancestors 'self'"
BODY_LIMIT = 8 * 1024 * 1024  # per request: a file comes in pieces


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
  missing = [name for name in ("device", "viewer") if len(str(tokens.get(name, ""))) < 32]
  if missing:
    for name in missing:
      tokens[name] = secrets.token_urlsafe(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    with os.fdopen(os.open(str(path) + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
      json.dump(tokens, f)
    os.replace(str(path) + ".new", path)
  return tokens


def same(a: str, b: str) -> bool:
  return hmac.compare_digest(a.encode(), b.encode())


class Videos:
  """MP4 copies and thumbnails, made with ffmpeg when first asked for: one at a time, and behind everything else on the machine."""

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
        subprocess.run(command, check=True, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
                      ["-i", str(source), "-ss", f"{seek:.1f}", "-frames:v", "1", "-vf", "scale=320:-2,format=yuvj420p", "-f", "image2", "-update", "1"])


def summary(store: Store, drive: str) -> dict:
  meta = store.meta(drive)
  files = meta.get("files", {})
  durations = meta.get("durations", {})
  record = read_json(store.drives / drive / "files" / "record.json", {})
  minutes = {int(rel.split("/")[0]) for rel in files if "/" in rel}
  seconds = max((int(m) * 60 + d for m, d in durations.items()), default=0.0) or float(record.get("seconds") or 0)
  marks = [m for m in record.get("marks", []) if isinstance(m, dict)] if isinstance(record.get("marks"), list) else []
  return {"drive": drive, "time": meta.get("time"), "added": meta.get("added"), "seconds": round(seconds, 1), "minutes": len(minutes),
          "size": sum(f["size"] for f in files.values()), "keep": bool(meta.get("keep")), "video": bool(durations),
          "report": "report.html" in files or "report.json" in files, "marks": len(marks)}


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
      sys.stderr.write(f"{self.address_string()} {self.command} {urlsplit(self.path).path} {args[1] if len(args) > 1 else ''}\n")  # no query: tokens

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
      for role in ("device", "viewer"):
        if same(token, tokens[role]):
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
    """With ranges, which a phone's video player needs."""
    try:
      f = open(path, "rb")
    except OSError:
      raise Refused(404, "not here") from None
    with f:
      size = os.fstat(f.fileno()).st_size
      start, end, status = 0, size - 1, 200
      wanted = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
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
      f.seek(start)
      left = end - start + 1
      while left and self.command != "HEAD":
        block = f.read(min(left, 1 << 16))
        if not block:
          break
        self.wfile.write(block)
        left -= len(block)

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
      url = urlsplit(self.path)
      path, query = unquote(url.path), {k: v[-1] for k, v in parse_qs(url.query).items()}
      if method == "GET" and path == "/" and "token" in query and same(query["token"], self.app.tokens["viewer"]):
        # the link for a new phone: it becomes a cookie, so that the token isn't left in the address bar
        cookie = f"whiskers={self.app.cookie}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Strict"
        return self.reply(303, headers={"Location": "/", "Set-Cookie": cookie})
      role = self.role()
      if role is None:
        self.close_connection = True
        return self.reply(401, b'{"error": "a token is needed"}', headers={"WWW-Authenticate": 'Basic realm="WhiskersCloud", charset="UTF-8"'})
      if path.startswith("/api/device/"):
        if role != "device":
          raise Refused(403, "only for the device")
        self.device_request(method, path[len("/api/device/"):], query)
      else:
        if role != "viewer":
          raise Refused(403, "the device's token only uploads")
        self.viewer_request(method, path, query)
    except Refused as e:
      # take what was sent: answering over an unread body makes the sender see a broken connection instead of the answer
      while 0 < self.body_left <= BODY_LIMIT and self.read_body(1 << 16):
        pass
      self.close_connection = self.close_connection or self.body_left > 0
      self.json({"error": str(e), **e.extra}, e.status)
    except (ConnectionError, socket.timeout):  # noqa: UP041, two classes before Python 3.10
      self.close_connection = True
    except Exception:
      sys.excepthook(*sys.exc_info())
      self.close_connection = True
      try:
        self.json({"error": "the server failed"}, 500)
      except OSError:
        pass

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
        store.seen({k: status[k] for k in ("free", "total", "version", "branch", "waiting", "name") if isinstance(status.get(k), (str, int, float))})
      except (ValueError, TypeError, AttributeError) as e:
        raise Refused(400, "not a status") from e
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

  def viewer_request(self, method: str, path: str, query: dict):
    store = self.app.store
    parts = path.strip("/").split("/")
    if method == "POST":
      # another website in the same browser could send the password or cookie along, but not this header
      if self.headers.get("X-Whiskers") != "1":
        raise Refused(403, "not from this viewer")
      if len(parts) == 4 and parts[:2] == ["api", "drives"] and parts[3] in ("keep", "delete"):
        drive = check_drive(parts[2])
        try:
          body = json.loads(self.body(4096) or b"{}")
          keep = bool(body.get("keep", True))
        except (ValueError, AttributeError) as e:
          raise Refused(400, "not understood") from e
        if not store.meta(drive):
          raise Refused(404, "no such drive")
        if parts[3] == "keep":
          store.set_keep(drive, keep)
        else:
          store.remove(drive, "deleted")
        return self.json({})
      raise Refused(404, "no such thing")
    if method != "GET":
      raise Refused(405, "not here")
    if path in PAGES:
      file, kind = PAGES[path]
      return self.send_file(WEB / file, kind)
    if path == "/api/drives":
      drives = [summary(store, d) for d in store.names()]
      drives.sort(key=lambda d: (d["time"] or d["added"] or 0, d["drive"]), reverse=True)
      versions = store.settings_versions()
      return self.json({"drives": drives, "device": store.device(), "used": store.used(), "quota": store.quota, "free": store.free_space(),
                        "floor": store.floor, "settings": [int(v) / 1000 for v in versions], "now": now()})
    if len(parts) == 3 and parts[:2] == ["api", "drives"]:
      drive = check_drive(parts[2])
      meta = store.meta(drive)
      if not meta:
        raise Refused(404, "no such drive")
      files = store.drives / drive / "files"
      report = read_json(files / "report.json", {})
      return self.json({**summary(store, drive), "durations": meta.get("durations", {}), "record": read_json(files / "record.json", {}),
                        "files": {rel: f["size"] for rel, f in meta.get("files", {}).items()}, "reportData": report})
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


class Server(ThreadingHTTPServer):
  daemon_threads = True
  quiet = False

  def __init__(self, address: str, port: int, store: Store, tokens: dict):
    if ":" in address:
      self.address_family = socket.AF_INET6
    super().__init__((address, port), Handler)
    self.store, self.tokens, self.videos = store, tokens, Videos(store)
    self.cookie = hmac.new(tokens["viewer"].encode(), b"cookie", hashlib.sha256).hexdigest()

  def handle_error(self, request, client_address):
    if not isinstance(sys.exc_info()[1], (ConnectionError, socket.timeout)):  # phones drop connections all the time
      super().handle_error(request, client_address)


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--data", type=Path, default=Path(os.environ.get("STATE_DIRECTORY", "/var/lib/whiskers-cloud")))
  parser.add_argument("--tokens", type=Path, help="default: tokens.json in the data folder")
  parser.add_argument("--address", default="auto", help="this machine's Tailscale address")
  parser.add_argument("--port", type=int, default=8321)
  parser.add_argument("--quota-gb", type=float, default=25.0)
  parser.add_argument("--floor-gb", type=float, default=10.0)
  args = parser.parse_args()
  address = tailnet_address(find_tailnet_address() if args.address == "auto" else args.address)
  args.data.mkdir(parents=True, exist_ok=True, mode=0o700)
  tokens = make_tokens(args.tokens or args.data / "tokens.json")
  store = Store(args.data, int(args.quota_gb * GB), int(args.floor_gb * GB))
  store.clean()
  server = Server(address, args.port, store, tokens)

  def tidy():
    while not stop.wait(3600):
      store.clean()
  stop = threading.Event()
  threading.Thread(target=tidy, daemon=True).start()
  print(f"WhiskersCloud on {address}:{args.port}", flush=True)
  try:
    server.serve_forever()
  finally:
    stop.set()


if __name__ == "__main__":
  main()
