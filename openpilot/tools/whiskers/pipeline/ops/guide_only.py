"""The only thing on the internet: the EPS box guide and its files.

Everything else the agents page serves (the dashboard, its API, sign-in) stays
on the tailnet.  This is a small front door: it forwards /eps-box,
/eps-box-3d/... and /health to the door on 127.0.0.1:8378 and answers 404 to
everything else.  It listens on its own port so Tailscale Funnel can point at
it without exposing the door.
"""
import http.client
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

PORT = 8379
DOOR = 8378
ALLOWED = ("/eps-box", "/eps-box-3d/", "/health")
RELAY = ("Content-Type", "Content-Length", "Content-Encoding", "Content-Security-Policy",
         "Cache-Control", "ETag", "Last-Modified", "Accept-Ranges", "Content-Range",
         "Vary", "X-Content-Type-Options", "Cross-Origin-Opener-Policy", "Cross-Origin-Embedder-Policy")


class Handler(BaseHTTPRequestHandler):
  protocol_version = "HTTP/1.1"
  server_version = "guide"
  sys_version = ""

  def log_message(self, *args) -> None:
    pass

  def do_GET(self) -> None:
    self.answer(body=True)

  def do_HEAD(self) -> None:
    self.answer(body=False)

  def answer(self, body: bool) -> None:
    path = urlsplit(self.path).path
    if path == "/":
      self.send_response(302)
      self.send_header("Location", "/eps-box")
      self.send_header("Content-Length", "0")
      self.end_headers()
      return
    if not (path == "/eps-box" or path == "/health" or path.startswith("/eps-box-3d/")):
      self.send_response(404)
      self.send_header("Content-Type", "text/plain; charset=utf-8")
      self.send_header("Content-Length", "10")
      self.end_headers()
      if body:
        self.wfile.write(b"not here\n\n")
      return
    try:
      conn = http.client.HTTPConnection("127.0.0.1", DOOR, timeout=30)
      headers = {"Host": self.headers.get("Host", ""), "Accept-Encoding": self.headers.get("Accept-Encoding", "")}
      for name in ("Range", "If-Modified-Since", "If-None-Match"):
        if self.headers.get(name):
          headers[name] = self.headers[name]
      conn.request("GET", self.path, headers=headers)
      reply = conn.getresponse()
      data = reply.read()
    except OSError:
      self.send_response(502)
      self.send_header("Content-Type", "text/plain; charset=utf-8")
      self.send_header("Content-Length", "13")
      self.end_headers()
      if body:
        self.wfile.write(b"guide is off\n")
      return
    self.send_response(reply.status)
    for name, value in reply.getheaders():
      if name in RELAY or name.lower() in ("content-type", "content-length", "content-encoding", "content-security-policy",
                                           "cache-control", "etag", "last-modified", "accept-ranges", "content-range",
                                           "vary", "x-content-type-options", "cross-origin-opener-policy", "cross-origin-embedder-policy"):
        self.send_header(name, value)
    if not any(name.lower() == "content-length" for name, _ in reply.getheaders()):
      self.send_header("Content-Length", str(len(data)))
    self.end_headers()
    if body:
      self.wfile.write(data)
    conn.close()


def serve() -> None:
  ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()


if __name__ == "__main__":
  serve()
