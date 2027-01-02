"""The agents page from the internet: nothing without signing in, nothing for other websites, and only this project's sessions."""

import gzip
import http.client
import io
import json
import socket
import socketserver
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from openpilot.tools.whiskers.cloud import account as accounts
from openpilot.tools.whiskers.cloud import passkey
from openpilot.tools.whiskers.pipeline.ops import improvements, public, server, sources
from openpilot.tools.whiskers.pipeline.ops.redact import Redactor
from openpilot.whiskers.tests.test_cloud_login import FAST, Authenticator, needs_cryptography
from openpilot.whiskers.tests.test_ops_improvements import CLIP, FILM, made_up

HOST = "pc.example.ts.net:8443"
NAME, PASSWORD, ORIGIN = "someone@example.com", "correct horse battery", f"https://{HOST}"
OURS, THEIRS = "aaaaaaaa-0000-4000-8000-000000000001", "aaaaaaaa-0000-4000-8000-000000000002"
DATA = ("/api/hardware", "/api/goals", "/api/improvements", "/media/a-1-1-0123456789.mp4",
        "/api/overview", "/api/plans", "/api/search?q=tulip", f"/api/chat?id=claude:{OURS}", "/api/plan?name=x", "/api/log?run=a/b&check=c", "/api/account")


class TestPublic(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)  # Windows: a list may still be being made from it
    self.addCleanup(folder.cleanup)
    self.tmp = Path(folder.name)
    self.enterContext(mock.patch.object(accounts, "SCRYPT", FAST))
    self.enterContext(mock.patch.object(improvements, "FOLDER", made_up(self.tmp / "improvements")))
    self.enterContext(mock.patch.object(server.gate, "EVIDENCE", self.tmp / "evidence"))
    for session, project in ((OURS, "C--x-Documents-WhiskersPilot"), (THEIRS, "C--x-Documents-worldGame")):
      path = self.tmp / "claude" / "projects" / project / f"{session}.jsonl"
      path.parent.mkdir(parents=True)
      said = f"a tulip in {project}, and {PASSWORD}"
      path.write_text(json.dumps({"type": "user", "timestamp": "2026-12-28T00:00:00Z", "message": {"role": "user", "content": said}}) + "\n")
      plan = self.tmp / "claude" / "plans" / f"{session}-drafts" / "a.md"
      plan.parent.mkdir(parents=True)
      plan.write_text(f"# tulip plan of {project}\n")
    self.enterContext(mock.patch.multiple(server.progress, look=mock.Mock(return_value={}), tests=dict, device=dict, fetch=mock.Mock()))
    ops = server.Ops(sources.Sources(self.tmp / "claude", self.tmp / "dsh", Redactor(), chosen=self.tmp / "chosen.json"), port=0)
    ops.branches, ops.gaming = (list), (lambda: False)
    for path in (self.tmp / "claude" / "projects").glob("*/*.jsonl"):
      ops.sources.looked_through(path)
    self.account = public.AgentsAccount(self.tmp / "account")
    self.account.path.parent.mkdir()
    self.account.set_password(PASSWORD, NAME)
    self.ops, self.inside = ops, server.LocalServer(("127.0.0.1", 0), server.BaseHTTPRequestHandler)
    ops.port = self.inside.server_port
    self.inside.RequestHandlerClass = server.handler(ops)
    self.serve(self.inside)
    self.enterContext(mock.patch.object(public, "STATUS", self.tmp / "status.json"))
    self.http = self.door(ops.port)
    self.cookie = self.csrf = ""

  def serve(self, http):
    threading.Thread(target=http.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    self.addCleanup(http.server_close)
    self.addCleanup(http.shutdown)
    return http

  def door(self, port):
    door = public.PublicServer(public.Reader(port), HOST, self.account, port=0)
    door.quiet = True
    return self.serve(door)

  def ask(self, path, body=None, method=None, **headers):
    c = http.client.HTTPConnection("127.0.0.1", self.http.server_port, timeout=20)
    self.addCleanup(c.close)
    base = {"Host": HOST, "X-Forwarded-For": "203.0.113.9"} | ({"Cookie": self.cookie} if self.cookie else {})
    if body is not None:
      base |= {"Origin": ORIGIN, "X-Whiskers": "1", "X-CSRF": self.csrf}
    named = {k.replace("_", "-"): v for k, v in headers.items()}
    headers = {k: v for k, v in (base | named).items() if v is not None}
    c.request(method or ("GET" if body is None else "POST"), path, None if body is None else json.dumps(body), headers)
    r = c.getresponse()
    raw = r.read()
    self.answer = r
    return r.status, gzip.decompress(raw) if r.headers.get("Content-Encoding") == "gzip" else raw

  def sign_in(self, password=PASSWORD, **headers):
    status, _ = self.ask("/api/login", {"name": NAME, "password": password}, **headers)
    if status == 200:
      self.cookie = self.answer.headers["Set-Cookie"].split(";")[0]
      self.csrf = json.loads(self.ask("/api/session")[1])["csrf"]
    return status

  def test_nothing_without_signing_in(self):
    for path in DATA:
      with self.subTest(path):
        status, body = self.ask(path)
        self.assertEqual(status, 401)
        self.assertNotIn(b"tulip", body)
        self.assertEqual(self.ask(path, Cookie=f"{public.COOKIE}={'x' * 43}")[0], 401)
        self.assertEqual(self.ask(path, {})[0], 401)
    self.assertEqual((self.ask("/")[0], self.answer.headers["Location"]), (303, "/login"))
    for path in ("/nothing", "/../account.json", "/account.json", "/index.html", "/ops/public.py", "//etc/passwd"):
      self.assertIn(self.ask(path)[0], (401, 404), path)
    self.assertEqual(json.loads(self.ask("/api/session")[1]).keys(), {"signedIn", "passkeys"})

  def test_clips_are_only_for_who_is_signed_in(self):
    self.assertEqual((self.ask("/api/improvements")[0], self.ask(f"/media/{CLIP}")[0]), (401, 401))
    self.assertEqual(self.ask(f"/media/{CLIP}", Range="bytes=0-1")[0], 401)
    self.sign_in()
    self.assertEqual(len(json.loads(self.ask("/api/improvements")[1])["items"]), 3)
    self.assertEqual(self.ask(f"/media/{CLIP}"), (200, FILM))
    self.assertTrue(self.answer.headers["Cache-Control"].startswith("private"))
    self.assertEqual(self.ask(f"/media/{CLIP}", Range="bytes=0-1"), (206, FILM[:2]))
    self.assertEqual(self.answer.headers["Content-Range"], f"bytes 0-1/{len(FILM)}")
    self.assertEqual(self.ask(f"/media/{CLIP}", Sec_Fetch_Site="cross-site")[0], 403)
    for name in ("../improvements.json", "..%2Fimprovements.json", "nothing-0123456789.mp4", ""):
      self.assertEqual(self.ask(f"/media/{name}")[0], 404, name)

  def test_clips_dont_wait_for_the_reader(self):
    self.sign_in()
    with mock.patch.object(public.Reader, "ask", side_effect=AssertionError("asked the reader")):
      self.assertEqual((self.ask("/api/improvements")[0], self.ask(f"/media/{CLIP}")[0]), (200, 200))

  def test_what_everybody_gets_is_only_the_look(self):
    for path in public.LOOKS:
      with self.subTest(path):
        status, body = self.ask(path)
        self.assertEqual(status, 200)
        self.assertTrue(body)
        self.assertNotIn(NAME.encode(), body)
    guide = self.ask("/eps-box")
    self.assertIn(b"EPS box wiring guide", guide[1])
    self.assertIn(b"i.VERSION", guide[1])  # the guide's own script, not the page's version
    self.assertIn("script-src 'unsafe-inline'", self.answer.headers["Content-Security-Policy"])
    self.assertIn(f"/ops.css?v={server.web_version()}".encode(), self.ask("/login")[1])
    self.assertIn(b"const VERSION", self.ask("/ops.js")[1])
    manifest = json.loads(self.ask("/manifest.webmanifest")[1])
    self.assertEqual((manifest["display"], manifest["start_url"]), ("standalone", "/"))
    for icon in manifest["icons"]:
      self.assertEqual(self.ask(icon["src"])[0], 200)

  def test_signed_in_it_is_the_page_and_the_cookie_is_strict(self):
    self.assertEqual(self.sign_in(), 200)
    self.assertEqual(self.sign_in(), 200)
    status, _ = self.ask("/api/login", {"name": NAME, "password": PASSWORD})
    for word in ("Secure", "HttpOnly", "SameSite=Strict", "Path=/", "__Host-"):
      self.assertIn(word, self.answer.headers["Set-Cookie"])
    status, body = self.ask("/")
    self.assertEqual(status, 200)
    self.assertIn(b'name="place" content="phone"', body)
    for name, value in (("Cache-Control", "no-store"), ("X-Robots-Tag", "noindex, nofollow"), ("Connection", "close")):
      self.assertEqual(self.answer.headers[name], value)
    self.assertIn("frame-ancestors 'none'", self.answer.headers["Content-Security-Policy"])

  def test_only_this_project(self):
    self.sign_in()
    got = json.loads(self.ask("/api/overview")[1])
    self.assertEqual([s["id"] for s in got["sessions"]], [f"claude:{OURS}"])
    self.assertNotIn("dsh", got)
    self.assertEqual(json.loads(self.ask(f"/api/overview?have={got['tag']}")[1]).keys(), {"at", "age", "same"})
    self.assertEqual(self.ask(f"/api/chat?id=claude:{OURS}")[0], 200)
    for path in (f"/api/chat?id=claude:{THEIRS}", f"/api/chat?id=claude:{THEIRS}/{OURS}", "/api/chat", "/api/chat?id=dsh:x",
                 f"/api/search?q=tulip&id=claude:{THEIRS}",
                 f"/api/plan?name={THEIRS}-drafts/a.md", "/api/plan?name=../../account/account.json", "/api/log?run=../../account&check=account"):  # fmt: skip
      with self.subTest(path):
        self.assertEqual(self.ask(path), (404, b"{}"))
    for path in ("/api/search?q=tulip&all=1", "/api/plans?all=1"):
      body = self.ask(path)[1].decode()
      self.assertIn("WhiskersPilot", body)
      self.assertNotIn("worldGame", body)
    (self.tmp / "chosen.json").write_text(json.dumps({"public_all": True}))
    self.http.reader.renew()
    self.assertEqual(len(json.loads(self.ask("/api/overview")[1])["sessions"]), 2)

  def test_the_password_itself_is_never_shown(self):
    self.sign_in()
    body = self.ask(f"/api/chat?id=claude:{OURS}")[1]
    self.assertIn(b"tulip", body)
    self.assertNotIn(PASSWORD.encode(), body)

  def test_not_for_other_websites(self):
    self.sign_in()
    for site in ("cross-site", "same-site"):  # same-site is also another port of this computer
      self.assertEqual(self.ask("/api/overview", Sec_Fetch_Site=site)[0], 403)
    self.assertEqual(self.ask("/api/overview", Sec_Fetch_Site="same-origin")[0], 200)
    for host in ("127.0.0.1", "evil.example:8443"):
      self.assertEqual(self.ask("/api/overview", Host=host)[0], 421)
    self.assertEqual(self.ask("/api/overview", Host="pc.example.ts.net")[0], 200)  # the same site on 443
    for headers in ({"Origin": "https://evil.example.ts.net"}, {"Origin": None}, {"X_Whiskers": None}, {"X_CSRF": "wrong"}, {"X_CSRF": "\xc3\xa9"}):
      with self.subTest(headers):
        self.assertEqual(self.ask("/api/account/logout-all", {}, **headers)[0], 403)
    self.assertEqual(self.ask("/api/overview")[0], 200)

  def test_it_changes_nothing_but_the_sign_in(self):
    self.sign_in()
    for path in (*DATA, "/", "/api/anything"):
      self.assertEqual(self.ask(path, {})[0], 404, path)
    for method in ("PUT", "DELETE", "PATCH", "OPTIONS"):
      self.assertEqual(self.ask("/api/overview", method=method)[0], 501)
    self.assertEqual(self.ask("/api/login", {"name": ["x"], "password": 3})[0], 400)
    self.assertEqual(self.ask("/api/login", {}, Content_Length="70000")[0], 400)

  def test_a_refusal_arrives(self):
    with socket.create_connection(("127.0.0.1", self.http.server_port), timeout=20) as c:
      c.sendall(f"POST /api/login HTTP/1.1\r\nHost: {HOST}\r\nContent-Length: 70000\r\n\r\n".encode())
      time.sleep(0.2)  # what is asked can come after its head
      c.sendall(b"x" * 100)
      time.sleep(0.2)
      self.assertTrue(c.recv(100).startswith(b"HTTP/1.0 400"))

  def test_guessing_is_slowed_down(self):
    self.assertEqual([self.sign_in("wrong password x") for _ in range(6)], [401] * 5 + [429])
    self.assertEqual(self.sign_in(), 429)
    self.assertEqual(self.sign_in(X_Forwarded_For="198.51.100.7"), 200)  # who is somewhere else isn't locked out by that

  def test_signing_out(self):
    self.sign_in()
    self.assertEqual(self.ask("/api/logout", {})[0], 200)
    self.assertEqual(self.ask("/api/overview")[0], 401)
    self.sign_in()
    old = self.cookie
    self.sign_in()
    self.ask("/api/account/logout-all", {})
    self.assertEqual(self.ask("/api/overview", Cookie=old)[0], 401)

  @needs_cryptography
  def test_a_passkey_belongs_to_this_port(self):
    self.sign_in()
    phone, name = Authenticator(), HOST.partition(":")[0]
    options = json.loads(self.ask("/api/account/passkeys/options", {})[1])
    self.assertEqual(options["rp"], {"id": name, "name": "Whiskers Agents"})
    self.assertEqual(self.ask("/api/account/passkeys/add", phone.create(options, origin=f"https://{name}", host=name))[0], 400)
    options = json.loads(self.ask("/api/account/passkeys/options", {})[1])
    self.assertEqual(self.ask("/api/account/passkeys/add", phone.create(options, origin=ORIGIN, host=name))[0], 200)
    for origin, expected in ((f"https://{name}", 401), (ORIGIN, 200)):
      self.cookie = ""
      options = json.loads(self.ask("/api/login/passkey/options", {})[1])
      self.assertEqual(options["rpId"], name)
      self.assertEqual(self.ask("/api/login/passkey", phone.get(options, origin=origin, host=name))[0], expected)
    self.cookie = self.answer.headers["Set-Cookie"].split(";")[0]
    self.assertEqual(self.ask("/api/overview")[0], 200)
    self.csrf = json.loads(self.ask("/api/session")[1])["csrf"]
    key = {"id": passkey.b64(phone.id)}
    renamed = json.loads(self.ask("/api/account/passkeys/rename", key | {"title": " My phone "})[1])["passkeys"]
    self.assertEqual([p["title"] for p in renamed], ["My phone"])
    self.assertEqual(self.ask("/api/account/passkeys/rename", key)[0], 400)  # without a name it is no way to remove it
    with mock.patch.object(public, "now", return_value=public.now() + 700):
      self.assertEqual(self.ask("/api/account/passkeys/rename", key | {"title": "x"})[0], 403)
    self.assertEqual(self.ask("/api/account/passkeys/remove", key)[0], 200)
    self.assertEqual(self.ask("/api/overview")[0], 401)  # and what it signed in is signed out

  def test_a_new_passkey_needs_a_fresh_sign_in(self):
    self.sign_in()
    with mock.patch.object(public, "now", return_value=public.now() + 700):
      status, body = self.ask("/api/account/passkeys/options", {})
    self.assertEqual((status, json.loads(body)["again"]), (403, True))

  def test_off_until_turned_on(self):
    with mock.patch.object(public, "CHOSEN", self.tmp / "on.json"), mock.patch.object(public, "FOLDER", self.tmp / "nobody"):
      (self.tmp / "nobody").mkdir()
      self.assertEqual(public.host(), "")
      (self.tmp / "on.json").write_text(json.dumps({"public_host": HOST}))
      self.assertEqual(public.host(), "")  # nobody could sign in
      public.FOLDER = self.tmp / "account"
      self.assertEqual(public.host(), HOST)

  def test_health_tells_everybody_only_ok(self):
    (self.tmp / "status.json").write_text(json.dumps({"events": [{"at": 1, "text": "door: ended"}]}))
    self.assertEqual(self.ask("/health"), (200, b"ok"))
    self.assertEqual(self.ask("/health", Host="evil.example")[0], 421)
    status, body = self.ask("/api/health")
    self.assertEqual(status, 401)
    self.assertNotIn(b"door", body)
    self.sign_in()
    said = json.loads(self.ask("/api/health")[1])
    self.assertEqual(said["kept"]["events"][0]["text"], "door: ended")

  def test_the_computers_own_page_gives_the_door_only_what_may_leave(self):
    self.http.reader.port = self.ops.port
    self.assertEqual(self.http.reader.ask("/api/overview", {})[0], 200)
    self.assertEqual(self.http.reader.ask("/api/chat", {"id": f"claude:{THEIRS}"})[0], 404)
    self.assertEqual(self.http.reader.ask("/../api/overview", {})[0], 404)

  # *** a computer that is busy ***

  def stuck(self):
    """A reader that takes every question and never answers."""
    self.release = threading.Event()

    class Silent(socketserver.BaseRequestHandler):
      def handle(handler):
        self.release.wait(30)

    class Taking(socketserver.ThreadingTCPServer):
      daemon_threads, block_on_close = True, False

    server_ = self.serve(Taking(("127.0.0.1", 0), Silent))
    self.addCleanup(self.release.set)
    return server_.server_address[1]

  def quick(self, path, *more, within=1.0, **headers):
    began = time.monotonic()
    answer = self.ask(path, *more, **headers)
    self.assertLess(time.monotonic() - began, within, path)
    return answer

  def test_while_the_reader_is_stuck_the_page_still_comes(self):
    self.sign_in()
    before = json.loads(self.ask("/api/overview")[1])
    had = self.http.reader.last
    self.http = self.door(self.stuck())
    self.http.reader.last, self.http.reader.tag = had | {"at": had["at"] - 100}, "x"
    for path in ("/login", "/health", "/", "/ops.js", "/api/session", "/api/account"):
      self.assertEqual(self.quick(path)[0], 200)
    status, body = self.quick("/api/overview", within=public.MOMENT + 1)
    now = json.loads(body)
    self.assertEqual((status, now["sessions"]), (200, before["sessions"]))
    self.assertGreaterEqual(now["age"], 100)  # and it says how old that is

  def test_waiting_for_conversations_leaves_room_for_the_rest(self):
    self.sign_in()
    self.http.reader.port = self.stuck()
    waiting = [threading.Thread(target=self.ask, args=(f"/api/chat?id=claude:{OURS}",), daemon=True) for _ in range(public.READING + 4)]
    for t in waiting:
      t.start()
    time.sleep(0.3)
    for _ in range(3):
      self.assertEqual(self.quick("/health")[0], 200)
      self.assertEqual(self.quick("/api/session")[0], 200)
    self.release.set()
    for t in waiting:
      t.join(20)
      self.assertFalse(t.is_alive())

  def test_without_the_reader_it_says_so(self):
    with socket.socket() as s:
      s.bind(("127.0.0.1", 0))
      nobody = s.getsockname()[1]
    self.enterContext(mock.patch.object(public, "FIRST", 0.3))
    self.http = self.door(nobody)
    self.sign_in()
    for path in ("/api/overview", f"/api/chat?id=claude:{OURS}"):
      status, body = self.quick(path, within=4)  # Windows tries a closed port for two seconds
      self.assertEqual(status, 503)
      self.assertIn("Your PC is just starting this page", json.loads(body)["error"])

  def test_who_makes_the_list_makes_nobody_else_wait(self):
    hold, made = threading.Event(), []

    def make():
      made.append(1)
      if len(made) > 1:
        hold.wait(20)
      return len(made)

    kept = server.Kept(make, -1)  # too old at once
    self.assertEqual(kept(), 1)
    began = time.monotonic()
    self.assertEqual([kept() for _ in range(5)], [1] * 5)  # also who came first after it was too old
    self.assertLess(time.monotonic() - began, 1)
    self.assertIsNotNone(kept.began)
    kept.at -= 100  # one that nobody wanted for long gets a moment, but once, not for everybody who asks
    self.enterContext(mock.patch.object(server, "MOMENT", 0.3))
    began = time.monotonic()
    self.assertEqual([kept() for _ in range(5)], [1] * 5)
    self.assertLess(time.monotonic() - began, 1.2)
    hold.set()
    end = time.monotonic() + 20
    while kept.began and time.monotonic() < end:
      time.sleep(0.01)
    self.assertEqual((kept.value, kept.busy()), (2, 0))

  def test_a_list_that_cant_be_read_leaves_the_last_one(self):
    answers = [1, OSError("private"), 3]

    def make():
      if isinstance(value := answers.pop(0), Exception):
        raise value
      return value

    kept, said = server.Kept(make, -1), io.StringIO()
    with mock.patch.object(server.sys, "stderr", said):
      self.assertEqual(kept(), 1)
      for wanted in (1, 3):
        kept.begin()
        end = time.monotonic() + 20
        while kept.began and time.monotonic() < end:
          time.sleep(0.01)
        self.assertEqual(kept.value, wanted)
    self.assertEqual(said.getvalue(), "couldn't read make: OSError\n")

  def test_the_first_list_isnt_waited_for_without_end(self):
    self.enterContext(mock.patch.object(server, "FIRST", 0.2))
    hold = threading.Event()
    self.addCleanup(hold.set)
    self.ops.sessions = server.Kept(lambda: hold.wait(20) and [], 2.5)
    c = http.client.HTTPConnection("127.0.0.1", self.ops.port, timeout=10)
    self.addCleanup(c.close)
    c.request("GET", "/api/overview")
    r = c.getresponse()
    self.assertEqual((r.status, json.loads(r.read())), (503, {"error": "This page is just starting. It goes on by itself."}))

  def test_an_older_list_is_no_other_list(self):
    """Otherwise a phone gets all of it again each time, for nothing."""
    answer = {"at": 1.0, "age": 0, "sessions": []}
    reader = public.Reader(1)
    tags = []
    for age in (0, 7):
      with mock.patch.object(reader, "ask", return_value=(200, json.dumps(answer | {"age": age}).encode())):
        reader.renew()
      tags.append(reader.tag)
    self.assertEqual(tags[0], tags[1])

  def test_one_port_for_one_program(self):
    with self.assertRaises(OSError):
      public.PublicServer(public.Reader(1), HOST, self.account, port=self.http.server_port)


if __name__ == "__main__":
  unittest.main()
