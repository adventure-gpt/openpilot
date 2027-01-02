"""The EPS box guide on :8443, for everyone; everything else only on the tailnet.

Tailscale Funnel points this port at this front door.  A request from the
tailnet (X-Forwarded-For is a 100.64/10 or fd7a::/48 address) goes straight
through to the door on 127.0.0.1:8378, so the dashboard keeps its old address
on :8443 for the tailnet.  From the internet only /eps-box, its files under
/eps-box-3d/ and /health are answered; everything else is 404.
"""
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

PORT = 8379
DOOR = 8378
ALLOWED = ("/eps-box", "/eps-box-3d/", "/health")
RELAY = ("Content-Type", "Content-Length", "Content-Encoding", "Content-Security-Policy",
         "Cache-Control", "ETag", "Last-Modified", "Accept-Ranges", "Content-Range",
         "Vary", "X-Content-Type-Options", "Cross-Origin-Opener-Policy", "Cross-Origin-Embedder-Policy",
         "Set-Cookie", "Location")
SKIP = ("connection", "proxy-connection", "keep-alive", "transfer-encoding", "upgrade", "te", "trailer")


def tailnet(request_headers) -> bool:
  """Whether Tailscale says this came from the tailnet rather than the internet."""
  last = request_headers.get("X-Forwarded-For", "").split(",")[-1].strip().lower()
  return last.startswith("100.") or last.startswith("fd7a:")


class Handler(BaseHTTPRequestHandler):
  protocol_version = "HTTP/1.1"
  server_version = "guide"
  sys_version = ""

  def log_message(self, *args) -> None:
    pass

  def do_GET(self) -> None:
    self.answer()

  def do_HEAD(self) -> None:
    self.answer()

  def do_POST(self) -> None:
    self.answer()

  def answer(self) -> None:
    path = urlsplit(self.path).path
    from_tailnet = tailnet(self.headers)
    if not from_tailnet:
      if path == "/" and self.command in ("GET", "HEAD"):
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
        if self.command != "HEAD":
          self.wfile.write(b"not here\n\n")
        return
    length = int(self.headers.get("Content-Length", "0") or "0")
    body = self.rfile.read(length) if length else None
    headers = {k: v for k, v in self.headers.items() if k.lower() not in SKIP}
    try:
      conn = http.client.HTTPConnection("127.0.0.1", DOOR, timeout=30)
      conn.request(self.command, self.path, body=body, headers=headers)
      reply = conn.getresponse()
      data = reply.read()
    except OSError:
      self.send_response(502)
      self.send_header("Content-Type", "text/plain; charset=utf-8")
      self.send_header("Content-Length", "13")
      self.end_headers()
      if self.command != "HEAD":
        self.wfile.write(b"guide is off\n")
      return
    self.send_response(reply.status)
    for name, value in reply.getheaders():
      if name.lower() not in SKIP:
        self.send_header(name, value)
    self.end_headers()
    if self.command != "HEAD":
      self.wfile.write(data)
    conn.close()


def serve() -> None:
  ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()


if __name__ == "__main__":
  serve()
