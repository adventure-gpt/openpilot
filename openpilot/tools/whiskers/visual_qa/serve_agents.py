#!/usr/bin/env python3
"""The agents page as a phone gets it, on this computer: with its real server code and this computer's own sessions, and a sign-in made up for this run.

  python serve_agents.py CHECKOUT FOLDER [--port 9545]     https://localhost:9545   control: 9540 /down /up

It only reads the sessions, as the page does. What is on it is private: pictures of it stay out of the repository.
"""
from __future__ import annotations

import argparse
import json
import ssl
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("checkout", type=Path)
  parser.add_argument("folder", type=Path)
  parser.add_argument("--port", type=int, default=9545)
  parser.add_argument("--certificate", type=Path, required=True, help="a folder with certificate.pem and key.pem for localhost, as serve.py makes them")
  parser.add_argument("--repository", type=Path, help="the repository whose branches are listed, if CHECKOUT is only an export")
  args = parser.parse_args()
  sys.path.insert(0, str(args.checkout.resolve()))
  from openpilot.tools.whiskers.pipeline.ops import public, server
  if args.repository:
    server.branches.__defaults__ = (args.repository.resolve(),)
  args.folder.mkdir(parents=True, exist_ok=True)
  account = public.AgentsAccount(args.folder)
  if "password" not in account.load():
    account.set_password("correct horse battery", "someone.with.a.long.name@example.com")
  ops = server.Ops()
  ops.sources._notes = args.folder / "told.json"  # not the live page's
  state = {"down": False}
  context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
  context.load_cert_chain(args.certificate / "certificate.pem", args.certificate / "key.pem")

  class Door(public.PublicServer):
    quiet = True

    def process_request(self, request, client_address):
      if state["down"]:
        return self.shutdown_request(request)
      return super().process_request(request, client_address)

    def finish_request(self, request, client_address):
      request.settimeout(20)
      try:
        with context.wrap_socket(request, server_side=True) as inside:
          super().finish_request(inside, client_address)
      except (ssl.SSLError, OSError):
        pass

  door = Door(ops, f"localhost:{args.port}", account, port=args.port)
  threading.Thread(target=door.serve_forever, daemon=True).start()

  class Control(BaseHTTPRequestHandler):
    def do_GET(self):
      state["down"] = self.path == "/down" or (state["down"] and self.path != "/up")
      body = json.dumps(state).encode()
      self.send_response(200)
      self.send_header("Content-Length", str(len(body)))
      self.end_headers()
      self.wfile.write(body)

    def log_message(self, *args):
      pass
  print("ready", flush=True)
  ThreadingHTTPServer(("127.0.0.1", args.port - 5), Control).serve_forever()


if __name__ == "__main__":
  main()
