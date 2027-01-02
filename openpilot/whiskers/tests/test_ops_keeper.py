"""What keeps the agents page running: it starts again what ended or hangs, doesn't blame a busy computer, and repairs only its own way from the internet."""

import json
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from openpilot.tools.whiskers.cloud import passkey
from openpilot.tools.whiskers.pipeline import hosts
from openpilot.tools.whiskers.pipeline.ops import guide_only, keeper, public, server

HOST = "pc.example.ts.net:8443"
GUIDE = f"pc.example.ts.net:{public.GUIDE_PORT}"
PRIVATE = {"pc.example.ts.net:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:3088"}}}}
RIGHT = {"Web": PRIVATE | {GUIDE: {"Handlers": {"/": {"Proxy": f"http://127.0.0.1:{guide_only.PORT}"}}}}, "AllowFunnel": {GUIDE: True}}
ANSWERS = """
import http.server, sys
class H(http.server.BaseHTTPRequestHandler):
  def do_GET(self):
    self.send_response(200); self.end_headers(); self.wfile.write(b'ok')
  def log_message(self, *a): pass
http.server.HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
"""


def free_port():
  with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    return s.getsockname()[1]


class Program:
  """In place of a process."""

  def __init__(self, *args, **more):
    self.code, self.more = None, more

  def poll(self):
    return self.code

  def kill(self):
    self.code = -1

  def wait(self, timeout=None):
    return self.code


class TestKeeper(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.tmp = Path(folder.name)
    self.t, self.host, self.said = 1000.0, "x", b"ok"
    self.enterContext(mock.patch.object(keeper, "say"))

  def fake(self, patience=40.0):
    self.enterContext(mock.patch.object(keeper.subprocess, "Popen", side_effect=Program))
    self.enterContext(mock.patch.object(keeper, "answer", side_effect=lambda *_: self.said))
    self.part = keeper.Part("door", 1, patience, lambda: self.host, ["x"])
    self.keeper = keeper.Keeper([self.part], self.tmp / "status.json", clock=lambda: self.t)
    return self.part

  def go_on(self, seconds, step=keeper.ROUND):
    end = self.t + seconds
    while self.t < end:
      self.t += step
      self.keeper.look()

  def events(self):
    return [e["text"] for e in self.keeper.state["events"]]

  def test_what_ends_is_started_again(self):
    part = self.fake()
    self.go_on(200)
    self.assertEqual((part.starts, part.answered, self.events()), (1, True, []))
    part.process.code = 1
    self.go_on(10)
    self.assertEqual((part.starts, part.answered), (2, True))
    self.assertIn("ended by itself (1)", self.events()[0])

  def test_what_cannot_start_is_not_tried_all_the_time(self):
    part = self.fake()
    with mock.patch.object(keeper.subprocess, "Popen", side_effect=lambda *a, **k: mock.Mock(poll=lambda: 1)):
      self.go_on(600)
    self.assertLess(part.starts, 20)
    self.assertGreater(part.starts, 7)

  def test_what_hangs_is_started_again(self):
    part = self.fake()
    self.go_on(100)
    hung, self.said = part.process, None
    self.go_on(30)
    self.assertIs(part.process, hung)  # not at once
    self.go_on(20)
    self.assertEqual(hung.code, -1)
    self.assertEqual(part.starts, 2)
    self.go_on(60)
    self.assertEqual(part.starts, 2)  # a new one gets the time to start
    self.said = b"ok"
    self.go_on(5)
    self.assertTrue(part.answered)
    self.assertEqual(len(self.events()), 1)

  def test_a_list_that_never_ends(self):
    part = self.fake(180)
    self.said = b'{"busy": 200}'
    self.go_on(100)
    self.assertEqual(part.starts, 1)
    self.said = b'{"busy": 601}'
    self.go_on(10)
    self.assertEqual(part.starts, 2)

  def test_a_computer_that_stood_still_is_not_the_programs_fault(self):
    part = self.fake()
    self.go_on(100)
    self.said = None
    self.t += 3600  # asleep, or so busy that this didn't run either
    self.keeper.look()
    self.go_on(10)
    self.assertEqual(part.starts, 1)

  def test_turned_off_and_on(self):
    part = self.fake()
    self.go_on(20)
    first, self.host = part.process, ""
    self.go_on(10)
    self.assertEqual((first.code, part.process), (-1, None))
    self.host = "y"
    self.go_on(10)
    self.assertTrue(part.answered)
    self.keeper.write()
    self.assertEqual(json.loads((self.tmp / "status.json").read_text())["parts"]["door"]["answers"], True)

  def test_a_real_process(self):
    port = free_port()
    part = keeper.Part("door", port, 40, lambda: "x", [sys.executable, "-c", ANSWERS, str(port)])
    keep = keeper.Keeper([part], self.tmp / "status.json")
    self.addCleanup(keep.stop, part)
    for n in (1, 2):
      end = time.monotonic() + 30
      while not (part.answered and part.starts == n) and time.monotonic() < end:
        keep.look()
        part.wait = 0
        time.sleep(0.05)
      self.assertEqual((part.answered, part.starts), (True, n))
      part.process.kill()
      part.process.wait(10)

  @unittest.skipUnless(sys.platform == "win32", "only Windows leaves them behind like this")
  def test_what_it_started_ends_with_it(self):
    script = "import subprocess, sys, time\nfrom openpilot.tools.whiskers.pipeline.ops import keeper\nkeeper.one_fate()\n" \
             + "print(subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']).pid, flush=True)\ntime.sleep(60)"  # fmt: skip
    first = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, env=os.environ | {"PYTHONPATH": str(hosts.REPO)})
    self.addCleanup(first.stdout.close)
    child = int(first.stdout.readline())
    from openpilot.tools.whiskers.pipeline.ops import sources

    self.assertTrue(sources.alive(child))
    first.kill()
    first.wait(10)
    end = time.monotonic() + 10
    while sources.alive(child) and time.monotonic() < end:
      time.sleep(0.05)
    self.assertFalse(sources.alive(child))

  # *** the way from the internet ***

  def tailscale(self, config, state="Running"):
    self.asked = []

    def run(*arguments):
      self.asked.append(arguments)
      return json.dumps({"BackendState": state} if arguments[0] == "status" else config) if arguments[0] in ("status", "serve") else ""

    self.enterContext(mock.patch.object(public, "tailscale", side_effect=run))

  def test_a_lost_way_is_repaired_and_nothing_else_is_touched(self):
    for config in ({}, {"Web": PRIVATE}, RIGHT | {"AllowFunnel": {}}, RIGHT | {"AllowFunnel": None},
                   RIGHT | {"Web": PRIVATE | {HOST: {"Handlers": {"/": {"Proxy": "http://127.0.0.1:1"}}}}}):  # fmt: skip
      with self.subTest(config):
        self.fake()
        self.tailscale(config)
        self.assertEqual(self.keeper.look_at_tailscale(), "")
        changed = [a for a in self.asked if a[0] not in ("status", "serve")]
        self.assertEqual(changed, [("funnel", "--bg", "--yes", "--https=10000", f"http://127.0.0.1:{guide_only.PORT}")])
    self.assertEqual([public.OUTSIDE, public.GUIDE_PORT, 443], [8443, 10000, 443])  # each on its own port

  def test_a_good_way_is_left_alone_and_tailscale_stays_off(self):
    self.fake()
    self.tailscale(RIGHT)
    self.assertEqual(self.keeper.look_at_tailscale(), "")
    self.assertEqual({a[0] for a in self.asked}, {"status", "serve"})
    self.tailscale({}, "Stopped")
    self.assertIn("isn't connected on this computer (Stopped)", self.keeper.look_at_tailscale())
    self.assertEqual(self.asked, [("status", "--json")])

  def test_it_is_told_once(self):
    self.fake()
    self.tailscale(RIGHT)
    self.enterContext(mock.patch.object(keeper, "ONCE_MORE", 0))
    with mock.patch.object(keeper, "from_outside", side_effect=["No answer in time."] * 6 + [""] * 2):
      self.assertEqual([self.keeper.look_outside(HOST) for _ in range(5)], [False] * 3 + [True] * 2)
    self.assertEqual(self.events(), ["from the internet: No answer in time. On this computer the page answers, so it is the way through the internet.",
                                     "from the internet: it answers again"])  # fmt: skip

  def test_one_lost_try_is_no_news(self):
    self.fake()
    self.tailscale(RIGHT)
    self.enterContext(mock.patch.object(keeper, "ONCE_MORE", 0))
    with mock.patch.object(keeper, "from_outside", side_effect=["No answer in time.", ""]):
      self.assertTrue(self.keeper.look_outside(HOST))
    self.assertEqual(self.events(), [])

  def test_the_game_doesnt_get_in_the_way(self):
    """The door as high as the game, the reader above other programs but below the game."""
    self.assertEqual([p.priority for p in keeper.parts()], ["ABOVE_NORMAL_PRIORITY_CLASS", "HIGH_PRIORITY_CLASS", "HIGH_PRIORITY_CLASS"])
    if sys.platform == "win32":
      self.fake()
      self.part.priority = "HIGH_PRIORITY_CLASS"
      self.keeper.look()
      self.assertTrue(self.part.process.more["creationflags"] & subprocess.HIGH_PRIORITY_CLASS)

  def test_who_ended_it(self):
    part = self.fake()
    self.keeper.look()
    part.process.code = keeper.KILLED
    self.go_on(5)
    self.assertIn("door: was ended by another program, started again", self.events()[0])

  @unittest.skipUnless(passkey.AVAILABLE, "no cryptography")
  def test_from_outside(self):
    from openpilot.whiskers.tests.test_ops_phone import certificate

    pem, port = certificate(self.tmp), free_port()
    inside = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    inside.load_cert_chain(pem)
    answers = [b"HTTP/1.1 200 OK\r\n\r\nok", b"HTTP/1.1 502 Bad Gateway\r\n\r\n", b"HTTP/1.1 200 OK\r\n\r\nok"]
    listener = socket.create_server(("127.0.0.1", port))
    self.addCleanup(listener.close)

    def serve():
      for said in answers:
        raw, _ = listener.accept()
        try:
          with inside.wrap_socket(raw, server_side=True) as s:
            s.recv(4096)
            s.sendall(said)
        except OSError:
          pass

    threading.Thread(target=serve, daemon=True).start()
    trusting = ssl.create_default_context(cafile=str(pem))
    self.enterContext(mock.patch.object(keeper, "public_addresses", return_value=["127.0.0.1"]))
    with mock.patch.object(keeper.ssl, "create_default_context", return_value=trusting):
      self.assertEqual(keeper.from_outside(f"localhost:{port}"), "")
      self.assertIn("Something else answers", keeper.from_outside(f"localhost:{port}"))
    self.assertIn("SSLCertVerificationError", keeper.from_outside(f"localhost:{port}"))
    self.assertIn("No connection", keeper.from_outside(f"localhost:{free_port()}"))
    with mock.patch.object(keeper, "public_addresses", return_value=[]):
      self.assertIn("isn't known", keeper.from_outside(HOST))

  # *** its own copy ***

  def test_only_one(self):
    with keeper.only_one(self.tmp / "lock") as first, keeper.only_one(self.tmp / "lock") as second:
      self.assertEqual((first, second), (True, False))
    with keeper.only_one(self.tmp / "lock") as again:
      self.assertTrue(again)

  def test_the_copy_is_complete(self):
    (self.tmp / "openpilot").mkdir()
    (self.tmp / "openpilot" / "old.py").write_text("")
    keeper.copy_program(self.tmp)
    self.assertFalse((self.tmp / "openpilot" / "old.py").exists())
    script = "from openpilot.tools.whiskers.pipeline.ops import keeper, public, server\nprint(server.__file__, public.Looks().version)\n" \
             + "server.Ops(); assert all(f.is_file() for f in server.FILES.values())"  # fmt: skip
    env = os.environ | {"PYTHONPATH": str(self.tmp), "AGENTS_REPO": str(hosts.REPO)}
    done = subprocess.run([sys.executable, "-W", "ignore", "-c", script], env=env, cwd=self.tmp, capture_output=True, text=True)
    self.assertEqual(done.returncode, 0, done.stderr)
    where, version = done.stdout.rsplit(maxsplit=1)
    self.assertIn(self.tmp.resolve(), Path(where).resolve().parents)
    self.assertEqual(version, server.web_version())

  def test_the_log_does_not_grow_for_ever(self):
    log = keeper.Log(self.tmp / "a.log", "door", most=1000)
    for i in range(100):
      print(f"line {i}", file=log)
    self.assertLess((self.tmp / "a.log").stat().st_size, 1100)
    self.assertRegex((self.tmp / "a.log").read_text().splitlines()[-1], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d door: line 99$")
    self.assertTrue((self.tmp / "a.old.log").is_file())


if __name__ == "__main__":
  unittest.main()
