"""The agents page from the internet: nothing without signing in, nothing for other websites, and only this project's sessions."""

import gzip
import http.client
import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from openpilot.tools.whiskers.cloud import account as accounts
from openpilot.tools.whiskers.cloud import passkey
from openpilot.tools.whiskers.pipeline.ops import public, server, sources
from openpilot.tools.whiskers.pipeline.ops.redact import Redactor
from openpilot.whiskers.tests.test_cloud_login import FAST, Authenticator, needs_cryptography

HOST = "pc.example.ts.net:8443"
NAME, PASSWORD, ORIGIN = "someone@example.com", "correct horse battery", f"https://{HOST}"
OURS, THEIRS = "aaaaaaaa-0000-4000-8000-000000000001", "aaaaaaaa-0000-4000-8000-000000000002"
DATA = ("/api/overview", "/api/plans", "/api/search?q=tulip", f"/api/chat?id=claude:{OURS}", "/api/plan?name=x", "/api/log?run=a/b&check=c", "/api/account")


class TestPublic(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.tmp = Path(folder.name)
    self.enterContext(mock.patch.object(accounts, "SCRYPT", FAST))
    self.enterContext(mock.patch.object(server.gate, "EVIDENCE", self.tmp / "evidence"))
    for session, project in ((OURS, "C--x-Documents-WhiskersPilot"), (THEIRS, "C--x-Documents-worldGame")):
      path = self.tmp / "claude" / "projects" / project / f"{session}.jsonl"
      path.parent.mkdir(parents=True)
      said = f"a tulip in {project}, and {PASSWORD}"
      path.write_text(json.dumps({"type": "user", "timestamp": "2026-12-28T00:00:00Z", "message": {"role": "user", "content": said}}) + "\n")
      plan = self.tmp / "claude" / "plans" / f"{session}-drafts" / "a.md"
      plan.parent.mkdir(parents=True)
      plan.write_text(f"# tulip plan of {project}\n")
    ops = server.Ops(sources.Sources(self.tmp / "claude", self.tmp / "dsh", Redactor(), chosen=self.tmp / "chosen.json"), port=0)
    ops.branches, ops.gaming = (list), (lambda: False)
    for path in (self.tmp / "claude" / "projects").glob("*/*.jsonl"):
      ops.sources.looked_through(path)
    self.account = public.AgentsAccount(self.tmp / "account")
    self.account.path.parent.mkdir()
    self.account.set_password(PASSWORD, NAME)
    self.http = public.PublicServer(ops, HOST, self.account, port=0)
    self.http.quiet = True
    threading.Thread(target=self.http.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    self.addCleanup(self.http.server_close)
    self.addCleanup(self.http.shutdown)
    self.cookie = self.csrf = ""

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

  def test_what_everybody_gets_is_only_the_look(self):
    for path in public.LOOKS:
      with self.subTest(path):
        status, body = self.ask(path)
        self.assertEqual(status, 200)
        self.assertTrue(body)
        self.assertNotIn(NAME.encode(), body)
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
    self.assertEqual(json.loads(self.ask(f"/api/overview?have={got['tag']}")[1]).keys(), {"at", "same"})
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
    self.http.view.everything = True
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
    for host in ("pc.example.ts.net", "127.0.0.1", "evil.example:8443"):
      self.assertEqual(self.ask("/api/overview", Host=host)[0], 421)
    for headers in ({"Origin": "https://pc.example.ts.net"}, {"Origin": None}, {"X_Whiskers": None}, {"X_CSRF": "wrong"}, {"X_CSRF": "\xc3\xa9"}):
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
    self.assertEqual(self.ask("/api/account/passkeys/remove", {"id": passkey.b64(phone.id)})[0], 200)
    self.assertEqual(self.ask("/api/overview")[0], 401)  # and what it signed in is signed out

  def test_a_new_passkey_needs_a_fresh_sign_in(self):
    self.sign_in()
    with mock.patch.object(public, "now", return_value=public.now() + 700):
      status, body = self.ask("/api/account/passkeys/options", {})
    self.assertEqual((status, json.loads(body)["again"]), (403, True))

  def test_off_until_turned_on(self):
    with mock.patch.object(public, "CHOSEN", self.tmp / "on.json"), mock.patch.object(public, "FOLDER", self.tmp / "nobody"):
      (self.tmp / "nobody").mkdir()
      self.assertIsNone(public.start(self.http.view.ops))
      (self.tmp / "on.json").write_text(json.dumps({"public_host": HOST}))
      self.assertIsNone(public.start(self.http.view.ops))  # nobody could sign in


if __name__ == "__main__":
  unittest.main()
