#!/usr/bin/env python3
# ruff: noqa: E501
"""The agents page as a phone gets it, on this computer: with its real server code and this computer's own sessions, and a sign-in made up for this run.

  python serve_agents.py CHECKOUT FOLDER [--port 9545]     https://localhost:9545   control: 9540 /down /busy /up

It only reads the sessions, as the page does. What is on it is private: pictures of it stay out of the repository.
With --made-up it shows sessions that this script writes into FOLDER, with everything that is hard to lay out, so it can run on any computer.
"""
from __future__ import annotations

import argparse
import json
import ssl
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


NOW = time.time()  # noqa: TID251 - the page compares with the real time
WORDS = "Checks how the page looks when an agent has a lot to say about one small thing, and then a little more. "
TALK = (
  "Here is what I found:\n\n## The short version\n- **It works** on a phone, and `openpilot/tools/whiskers/a_rather_long_file_name_that_does_not_break.py` too\n- " + WORDS +
  "\n\n| Check | Before | After |\n|---|---|---|\n| Longest title on one line | 1592 px | 1280 px |\n| Time to open | 27.0 s | 0.4 s |\n",
  "```python\nfor drive in sorted(archive.drives(), key=lambda d: d.begin, reverse=True):  # a line that is much wider than any phone\n  print(drive)\n```\n\nAnd one word: " + "x" * 90,
  WORDS * 6,
)


RAW = (  # what the program writes for itself, and nobody wants to read
  '<task-notification>\n<task-id>b1234</task-id>\n<status>completed</status>\n<summary>Background command "Walk the page" completed (exit code 0)</summary>\n</task-notification>',
  'Another Claude session sent a message:\n<cross-session-message from="uds:\\\\.\\pipe\\LOCAL\\cc-msg-1234" from-name="another-session" from-mode="bypass">\nThe fix is pushed, please look at it again.\n</cross-session-message>',
  '<system-reminder>\nThis is only for the program.\n</system-reminder>',
)
TOOLS = (("SendMessage", {"to": "another-session", "summary": "asks for another look", "message": WORDS * 3}), ("TaskUpdate", {"taskId": "3", "status": "completed"}))


def made_up(folder: Path) -> tuple[Path, Path]:
  """Sessions of Claude, as files like the real ones."""
  import shutil
  claude, project = folder / "claude", "C--x-Documents-WhiskersPilot"
  shutil.rmtree(claude, ignore_errors=True)  # made by this script, and only that
  for name in (f"projects/{project}", "jobs", "sessions", "plans"):
    (claude / name).mkdir(parents=True)

  def iso(at: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(at))
  states = [("needs-an-answer", "blocked", "Should I merge both branches and install them, or wait until the car is parked?", 0.1),
            ("a-session-with-a-name-that-is-much-longer-than-a-phone-is-wide-and-has-no-spaces", "blocked", WORDS * 3, 0.2),
            ("limited", "blocked", "rate limited — wait and retry · You've hit your weekly limit · resets Dec 29, 2am (America/New_York)", 0.1),
            *((f"working-{i}", "working", "", 0) for i in range(6)), *((f"done-{i}", "done", "", 0.3 + i / 3) for i in range(30))]
  for n, (name, state, needs, days) in enumerate(states):
    session, at, rows = f"aaaaaaaa-0000-4000-8000-{n:012d}", NOW - days * 86400, []
    for i in range(60):
      kind, text = ("user", "And on a phone?") if i % 6 == 0 else ("assistant", TALK[i % 3])
      content: list[dict] = [{"type": "text", "text": text}]
      if kind == "assistant" and i % 2:
        content.append({"type": "tool_use", "id": f"t{i}", "name": "Bash", "input": {"command": "python -m unittest " + "openpilot.whiskers.tests " * 6, "description": WORDS}})
      if i in (51, 53):  # near the end, where a chat opens
        content.append({"type": "tool_use", "id": f"u{i}", "name": TOOLS[i == 53][0], "input": TOOLS[i == 53][1]})
      rows.append({"type": kind, "timestamp": iso(at - (60 - i) * 60), "message": {"role": kind, "content": content}})
      if i in (55, 57, 58):
        origin = {55: {"origin": {"kind": "task-notification"}}, 57: {"origin": {"kind": "peer"}, "isMeta": True}}.get(i, {})  # as real rows have it
        rows.append({"type": "user", "timestamp": iso(at - (60 - i) * 60 + 5), "message": {"role": "user", "content": RAW[(55, 57, 58).index(i)]}, **origin})
    (claude / "projects" / project / f"{session}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    (claude / "jobs" / name).mkdir()
    (claude / "jobs" / name / "state.json").write_text(json.dumps({"sessionId": session, "name": name, "state": state, "needs": needs, "updatedAt": iso(at)}))
    if state == "working":
      (claude / "sessions" / f"{n}.json").write_text(json.dumps({"pid": 1, "sessionId": session, "status": "busy", "name": name}))
  (claude / "plans" / "aaaaaaaa-0000-4000-8000-000000000003-drafts").mkdir()
  (claude / "plans" / "aaaaaaaa-0000-4000-8000-000000000003-drafts" / "a.md").write_text("# A plan about WhiskersPilot with a title that needs two lines on a phone\n\n" + TALK[0])
  return claude, folder / "none"


def made_up_branches() -> list[dict]:
  return [{"name": f"whiskerspilot-{n}", "commit": f"{i:09x}", "at": int(NOW - i * 9000), "ahead": 130 - i, "behind": i, "pushed": i % 3 > 0, "tree": f"WhiskersPilot-{n}" if i % 2 else "",
           "subject": WORDS, "link": "https://example.com/compare"} for i, n in enumerate(("release", "a-branch-with-quite-a-long-name", "maps", "cloud", "lanes", "radar", "chimes"))]


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("checkout", type=Path)
  parser.add_argument("folder", type=Path)
  parser.add_argument("--port", type=int, default=9545)
  parser.add_argument("--certificate", type=Path, required=True, help="a folder with certificate.pem and key.pem for localhost, as serve.py makes them")
  parser.add_argument("--made-up", action="store_true")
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
  if args.made_up:
    from openpilot.tools.whiskers.pipeline.ops import redact, sources
    sources.alive = lambda pid: pid == 1
    claude, other = made_up(args.folder)
    (args.folder / "chosen.json").write_text("{}")
    ops = server.Ops(sources.Sources(claude, other, redact.Redactor(), chosen=args.folder / "chosen.json"), port=0)
    ops.branches = made_up_branches
  else:
    ops = server.Ops()
    ops.sources._notes = args.folder / "told.json"  # not the live page's
  state = {"down": False, "busy": False}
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

  # two programs, as on the real computer: one that reads the sessions, and one that anybody can reach, which asks the first
  inside_port = args.port - 4
  ops.port = inside_port
  threading.Thread(target=server.LocalServer(("127.0.0.1", inside_port), server.handler(ops)).serve_forever, daemon=True).start()
  threading.Thread(target=lambda: (ops.overview(), ops.sources.look_through()), daemon=True).start()

  class Reader(public.Reader):
    def ask(self, *asked, **more):
      if state["busy"]:
        raise public.Refused(503, "Your PC is very busy right now. Try this again in a moment.")
      return super().ask(*asked, **more)

    def age(self):
      age = super().age()
      return age if age is None or not state["busy"] else age + 600

  door = Door(Reader(inside_port), f"localhost:{args.port}", account, port=args.port)
  threading.Thread(target=door.serve_forever, daemon=True).start()

  class Control(BaseHTTPRequestHandler):
    def do_GET(self):
      if self.path in ("/down", "/busy"):
        state[self.path[1:]] = True
      elif self.path == "/up":
        state.update(down=False, busy=False)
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
