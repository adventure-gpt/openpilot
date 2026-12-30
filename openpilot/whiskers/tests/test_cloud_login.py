"""Signing in to WhiskersCloud from the internet: password, passkeys, sessions, and that nothing gets around them.

The passkeys are W3C's own test vectors and a pretend authenticator. These also run on the server box, with its older Python and cryptography.
"""
from __future__ import annotations

import hashlib
import http.client
import io
import json
import os
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

try:
  from openpilot.tools.whiskers.cloud import account, passkey, server, store
except ImportError:  # on the server box
  import account  # ty: ignore[import-not-found]
  import passkey  # ty: ignore[import-not-found]
  import server  # ty: ignore[import-not-found]
  import store  # ty: ignore[import-not-found]

if passkey.AVAILABLE:
  from cryptography.hazmat.backends import default_backend
  from cryptography.hazmat.primitives import hashes
  from cryptography.hazmat.primitives.asymmetric import ec

HOST, NAME, PASSWORD = "cloud.example.ts.net", "Someone@Example.com", "correct horse battery"
ORIGIN = f"https://{HOST}"
DEVICE, VIEWER = "d" * 43, "v" * 43
DRIVE = "00000001--aaaaaaaaaa"
FAST = {"n": 1 << 4, "r": 8, "p": 1}
VECTORS = json.loads(Path(__file__).with_name("webauthn_vectors.json").read_text())
needs_cryptography = unittest.skipUnless(passkey.AVAILABLE, "no cryptography")


def encode(value) -> bytes:
  """CBOR, for the pretend authenticator."""
  def head(kind: int, n: int) -> bytes:
    return bytes([kind << 5 | n]) if n < 24 else bytes([kind << 5 | 24, n]) if n < 256 else bytes([kind << 5 | 25]) + struct.pack(">H", n)
  if isinstance(value, int):
    return head(0, value) if value >= 0 else head(1, -1 - value)
  if isinstance(value, bytes):
    return head(2, len(value)) + value
  if isinstance(value, str):
    return head(3, len(value)) + value.encode()
  return head(5, len(value)) + b"".join(encode(k) + encode(v) for k, v in value.items())


class Authenticator:
  def __init__(self):
    self.key = ec.generate_private_key(ec.SECP256R1(), default_backend())
    self.id, self.count, self.flags = os.urandom(16), 0, 0x05

  def client(self, kind: str, options: dict, origin: str, **extra) -> bytes:
    return json.dumps({"type": kind, "challenge": options["challenge"], "origin": origin, "crossOrigin": False, **extra}).encode()

  def data(self, host: str, more: bytes = b"", flags: int = 0) -> bytes:
    return hashlib.sha256(host.encode()).digest() + struct.pack(">BI", self.flags | flags, self.count) + more

  def create(self, options: dict, origin: str = ORIGIN, host: str = HOST, **extra) -> dict:
    self.handle = options["user"]["id"]
    n = self.key.public_key().public_numbers()
    cose = {1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")}
    data = self.data(host, bytes(16) + struct.pack(">H", len(self.id)) + self.id + encode(cose), 0x40)
    return {"clientDataJSON": passkey.b64(self.client("webauthn.create", options, origin, **extra)),
            "attestationObject": passkey.b64(encode({"fmt": "none", "attStmt": {}, "authData": data})), "title": "Phone"}

  def get(self, options: dict, origin: str = ORIGIN, host: str = HOST, kind: str = "webauthn.get", **extra) -> dict:
    self.count += 1
    client, data = self.client(kind, options, origin, **extra), self.data(host)
    signature = self.key.sign(data + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
    return {"id": passkey.b64(self.id), "clientDataJSON": passkey.b64(client), "authenticatorData": passkey.b64(data),
            "signature": passkey.b64(signature), "userHandle": self.handle}


class LoginTest(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.root = Path(folder.name)
    patch = mock.patch.object(account, "SCRYPT", FAST)
    patch.start()
    self.addCleanup(patch.stop)
    self.store = store.Store(self.root, 10_000_000, 0, free_space=lambda: 100 * store.GB)
    self.account = account.Account(self.root)
    self.account.set_password(PASSWORD, NAME)
    tokens = {"device": DEVICE, "viewer": VIEWER}
    self.private = server.Server("127.0.0.1", 0, self.store, tokens)
    self.public = server.PublicServer(0, self.store, tokens, HOST, self.account)
    for running in (self.private, self.public):
      running.quiet = True
      threading.Thread(target=running.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
      self.addCleanup(running.server_close)
      self.addCleanup(running.shutdown)

  def ask(self, method: str, path: str, body=None, cookie: str | None = None, csrf: str | None = None, headers: dict | None = None, to=None):
    connection = http.client.HTTPConnection("127.0.0.1", (to or self.public).server_address[1], timeout=30)
    self.addCleanup(connection.close)
    sent = {"Host": HOST, "X-Forwarded-For": "203.0.113.5"}
    if method == "POST":
      sent.update({"Origin": ORIGIN, "X-Whiskers": "1"})
    if cookie:
      sent["Cookie"] = cookie
    if csrf:
      sent["X-CSRF"] = csrf
    sent.update(headers or {})
    connection.request(method, path, body if isinstance(body, bytes) else json.dumps(body or {}) if method == "POST" else None,
                       {k: v for k, v in sent.items() if v is not None})
    response = connection.getresponse()
    data = response.read()
    return response.status, json.loads(data) if response.headers["Content-Type"] == "application/json" and data else data, response.headers

  def login(self, password: str = PASSWORD, name: str = NAME, **kwargs):
    return self.ask("POST", "/api/login", {"name": name, "password": password}, **kwargs)

  def test_a_new_server_with_the_old_ones_backup(self):
    self.drive()
    backup = self.store.back_up().read_bytes()
    with tempfile.TemporaryDirectory() as folder:
      new = store.Store(Path(folder), 10_000_000, 0, free_space=lambda: 100 * store.GB)
      self.assertEqual(self.login(to=self.other(new))[0], 401)  # nobody can sign in to an empty one
      self.assertTrue(new.restore_state(io.BytesIO(backup))["account"])
      public = self.other(new)
      status, _, headers = self.login(to=public)
      self.assertEqual(status, 200)
      cookie = headers["Set-Cookie"].split(";")[0]
      status, said, _ = self.ask("GET", "/api/drives", cookie=cookie, to=public)
      self.assertEqual((status, [d["drive"] for d in said["drives"]]), (200, [DRIVE]))
      self.assertEqual(self.login("not the password", to=public)[0], 401)

  def other(self, new) -> server.PublicServer:
    """Another server, with that folder and tokens of its own."""
    running = server.PublicServer(0, new, {"device": "e" * 43, "viewer": "w" * 43}, HOST, account.Account(new.root))
    running.quiet = True
    threading.Thread(target=running.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    self.addCleanup(running.server_close)
    self.addCleanup(running.shutdown)
    return running

  def signed_in(self):
    status, _, headers = self.login()
    self.assertEqual(status, 200)
    return self.after(headers)

  def after(self, headers):
    cookie = headers["Set-Cookie"].split(";")[0]
    return cookie, self.ask("GET", "/api/session", cookie=cookie)[1]["csrf"]

  def drive(self):
    data = b'{"seconds": 5}'
    url = f"/api/device/upload/{DRIVE}/record.json?size={len(data)}&sha256={hashlib.sha256(data).hexdigest()}"
    self.assertEqual(self.ask("PUT", url, data, headers={"Authorization": f"Bearer {DEVICE}"}, to=self.private)[0], 200)
    return data, url

  # *** what is behind the door ***

  def test_nothing_without_signing_in(self):
    _, url = self.drive()
    status, _, headers = self.ask("GET", "/")
    self.assertEqual((status, headers["Location"]), (303, "/login"))
    paths = ("/app.js", "/index.html", "/api/drives", f"/api/drives/{DRIVE}", f"/files/{DRIVE}/record.json", f"/video/{DRIVE}/0.mp4", f"/thumb/{DRIVE}.jpg",
             f"/report/{DRIVE}", "/api/settings", "/api/settings/1", "/api/account", "/api/device/index", url, "/web/", "/files/", "/account.json",
             "//api/drives", "/login/../api/drives", "/login%2f..%2fapi%2fdrives", "/style.css/../account.json", "/?token=" + VIEWER)
    for path in paths:
      status, answer, _ = self.ask("GET", path)
      self.assertIn(status, (303, 401), path)
      self.assertNotIn(DRIVE, str(answer))
    for path in ("/login", "/login.js", "/style.css", "/common.js", "/sw.js", "/manifest.webmanifest", "/assets/icon-cloud-180.png",
                 "/apple-touch-icon.png", "/apple-touch-icon-precomposed.png", "/favicon.ico"):
      self.assertEqual(self.ask("GET", path)[0], 200)
    for path in (f"/api/drives/{DRIVE}/delete", "/api/account/password", "/api/account/passkeys/options", "/api/logout"):
      self.assertEqual(self.ask("POST", path)[0], 401, path)
    self.assertEqual(self.store.names(), [DRIVE])

  def test_no_token_or_header_opens_it(self):
    old = f"whiskers={self.private.cookie}"
    for headers in ({"Authorization": f"Bearer {VIEWER}"}, {"Authorization": f"Bearer {DEVICE}"}, {"Cookie": old}, {"Cookie": f"{server.COOKIE}={'a' * 43}"},
                    {"Tailscale-User-Login": NAME}, {"X-Forwarded-For": "127.0.0.1"}, {"X-Original-URL": "/login"}):
      self.assertEqual(self.ask("GET", "/api/drives", headers=headers)[0], 401, headers)

  def test_the_device_uploads_with_its_token_only_over_tailscale(self):
    data, url = self.drive()
    self.assertEqual(self.store.file(DRIVE, "record.json").read_bytes(), data)
    self.assertEqual(self.ask("PUT", url, data, headers={"Authorization": f"Bearer {DEVICE}"})[0], 405)
    cookie, _ = self.signed_in()
    self.assertEqual(self.ask("GET", "/api/device/index", cookie=cookie)[0], 404)
    self.assertEqual(self.ask("GET", "/api/device/index", headers={"Authorization": f"Bearer {DEVICE}"}, to=self.private)[0], 200)

  def test_signed_in_it_is_the_viewer(self):
    data, _ = self.drive()
    cookie, csrf = self.signed_in()
    self.assertIn(b"app.js", self.ask("GET", "/", cookie=cookie)[1])
    self.assertEqual([d["drive"] for d in self.ask("GET", "/api/drives", cookie=cookie)[1]["drives"]], [DRIVE])
    status, part, _ = self.ask("GET", f"/files/{DRIVE}/record.json", cookie=cookie, headers={"Range": "bytes=2-8"})
    self.assertEqual((status, part), (206, data[2:9]))
    self.assertEqual(self.ask("GET", "/files/../account.json", cookie=cookie)[0], 400)
    self.assertEqual(self.ask("POST", f"/api/drives/{DRIVE}/delete", cookie=cookie, csrf=csrf)[0], 200)
    self.assertEqual(self.store.names(), [])

  # *** password and session ***

  def test_password(self):
    self.assertEqual(self.login(name=NAME.lower())[0], 200)  # a phone's keyboard decides how it begins
    wrong = [self.login("wrong password")[:2], self.login(name="other@example.com")[:2], self.login(PASSWORD + " ")[:2]]
    self.assertEqual(wrong, [(401, {"error": "Wrong email or password."})] * 3)
    self.assertEqual(self.ask("POST", "/api/login", {"name": NAME, "password": ["x"]})[0], 400)
    for body in (b"[]", b"no", b"[" * 60000):
      self.assertEqual(self.ask("POST", "/api/login", body)[0], 400)
    self.assertEqual(self.ask("POST", "/api/login", b"x" * 70000)[0], 413)
    saved = self.account.path.read_text() + self.account.sessions_path.read_text()
    self.assertNotIn(PASSWORD, saved)

  def test_the_real_hash_is_a_slow_one(self):
    with mock.patch.object(account, "SCRYPT", {"n": 1 << 15, "r": 8, "p": 3}):
      one, two = account.hash_password(PASSWORD), account.hash_password(PASSWORD)
    self.assertNotEqual((one["salt"], one["hash"]), (two["salt"], two["hash"]))
    self.assertEqual(account.scrypt(PASSWORD, bytes.fromhex(one["salt"]), one).hex(), one["hash"])

  def test_without_an_account_nobody_gets_in(self):
    self.account.path.unlink()
    self.assertEqual(self.login()[0], 401)
    self.assertEqual(self.login("", "")[0], 401)

  def test_cookie(self):
    headers = self.login()[2]
    cookie = headers["Set-Cookie"]
    self.assertTrue(cookie.startswith("__Host-"))
    for part in ("; Secure", "; HttpOnly", "; SameSite=Strict", "; Path=/;"):
      self.assertIn(part, cookie)
    self.assertNotIn(cookie.split(";")[0].split("=")[1], self.account.sessions_path.read_text())
    self.assertIn("max-age", headers["Strict-Transport-Security"])
    self.assertEqual(headers["Connection"], "close")

  def test_sessions_end(self):
    cookie, csrf = self.signed_in()
    other, _ = self.signed_in()
    status, _, headers = self.ask("POST", "/api/logout", cookie=cookie, csrf=csrf)
    self.assertEqual((status, "Max-Age=0" in headers["Set-Cookie"]), (200, True))
    self.assertEqual(self.ask("GET", "/api/drives", cookie=cookie)[0], 401)
    self.assertEqual(self.ask("GET", "/api/drives", cookie=other)[0], 200)
    now = store.now()
    with mock.patch.object(account, "now", lambda: now + account.SESSION_IDLE + 1):
      self.assertEqual(self.ask("GET", "/api/drives", cookie=other)[0], 401)
    self.account.sign_out(None)
    self.assertEqual(self.ask("GET", "/api/drives", cookie=other)[0], 401)

  def test_other_sites_cannot_do_anything(self):
    self.drive()
    cookie, csrf = self.signed_in()
    path = f"/api/drives/{DRIVE}/delete"
    self.assertEqual(self.ask("POST", path, cookie=cookie)[0], 403)
    self.assertEqual(self.ask("POST", path, cookie=cookie, csrf=self.signed_in()[1])[0], 403)  # another session's
    for headers in ({"Origin": "https://evil.example"}, {"Origin": None}, {"Origin": "null"}, {"Origin": f"http://{HOST}"}, {"X-Whiskers": None}):
      self.assertEqual(self.ask("POST", path, cookie=cookie, csrf=csrf, headers=headers)[0], 403, headers)
      self.assertEqual(self.login(headers=headers)[0], 403, headers)
    self.assertEqual(self.ask("GET", "/login", headers={"Host": "evil.example"})[0], 421)
    self.assertEqual(self.store.names(), [DRIVE])

  def test_no_request_hides_in_another(self):
    hidden = b"0\r\n\r\nGET /login HTTP/1.1\r\nHost: " + HOST.encode() + b"\r\n\r\n"
    for to in (self.public, self.private):
      status, _, headers = self.ask("POST", "/api/login", hidden, headers={"Transfer-Encoding": "chunked", "Content-Length": None}, to=to)
      self.assertEqual((status, headers["Connection"]), (411, "close"))

  def test_too_many_tries(self):
    for _ in range(account.Limiter.PER_CLIENT):
      self.assertEqual(self.login("wrong password")[0], 401)
    status, answer, _ = self.login()
    self.assertEqual((status, answer["wait"] > 0), (429, True))
    self.assertEqual(self.login(headers={"X-Forwarded-For": "1.2.3.4, 203.0.113.5"})[0], 429)
    self.assertEqual(self.login(headers={"X-Forwarded-For": "203.0.113.6"})[0], 200)

  def test_limits(self):
    clock = [0.0]
    limiter = account.Limiter(lambda: clock[0])
    for i in range(5):
      limiter.attempt(f"2001:db8:0:1::{i}")  # all one home
    with self.assertRaises(store.Refused):
      limiter.attempt("2001:db8:0:1::99")
    clock[0] = 61
    limiter.attempt("2001:db8:0:1::99")
    clock[0] = 122
    with self.assertRaises(store.Refused):  # twice as long now
      limiter.attempt("2001:db8:0:1::99")
    for i in range(44):
      limiter.attempt(f"198.51.100.{i}")
    with self.assertRaises(store.Refused):
      limiter.attempt("192.0.2.1")
    clock[0] = 4000
    limiter.attempt("192.0.2.1")

  def test_changing_the_password_signs_the_others_out(self):
    cookie, csrf = self.signed_in()
    change = {"current": PASSWORD, "new": "another good password"}
    self.assertEqual(self.ask("POST", "/api/account/password", {**change, "current": "wrong"}, cookie, csrf)[0], 403)
    self.assertEqual(self.ask("POST", "/api/account/password", {**change, "new": "short"}, cookie, csrf)[0], 400)
    status, _, headers = self.ask("POST", "/api/account/password", change, cookie, csrf)
    self.assertEqual(status, 200)
    self.assertEqual(self.ask("GET", "/api/drives", cookie=cookie)[0], 401)
    self.assertEqual(self.ask("GET", "/api/drives", cookie=headers["Set-Cookie"].split(";")[0])[0], 200)
    self.assertEqual([self.login()[0], self.login(change["new"])[0]], [401, 200])

  # *** passkeys ***

  def enroll(self):
    cookie, csrf = self.signed_in()
    device = Authenticator()
    options = self.ask("POST", "/api/account/passkeys/options", {}, cookie, csrf)[1]
    self.assertEqual((options["rp"]["id"], options["user"]["name"], options["authenticatorSelection"]["userVerification"]), (HOST, NAME, "required"))
    status, answer, _ = self.ask("POST", "/api/account/passkeys/add", device.create(options), cookie, csrf)
    self.assertEqual((status, [p["title"] for p in answer["passkeys"]]), (200, ["Phone"]))
    return device, cookie, csrf

  def options(self) -> dict:
    return self.ask("POST", "/api/login/passkey/options")[1]

  def use(self, answer: dict):
    return self.ask("POST", "/api/login/passkey", answer)

  @needs_cryptography
  def test_a_passkey_signs_in(self):
    device, *_ = self.enroll()
    status, _, headers = self.use(device.get(self.options()))
    self.assertEqual(status, 200)
    self.assertEqual(self.ask("GET", "/api/drives", cookie=headers["Set-Cookie"].split(";")[0])[0], 200)
    for _ in range(6):
      self.login("wrong password")
    self.assertEqual(self.login()[0], 429)
    self.assertEqual(self.use(device.get(self.options()))[0], 200)  # guessing passwords doesn't shut out the passkey

  @needs_cryptography
  def test_wrong_passkey_answers(self):
    device, *_ = self.enroll()
    good = device.get(self.options())
    self.assertEqual(self.use(good)[0], 200)
    self.assertEqual(self.use(good)[0], 401)  # again
    stranger = Authenticator()
    stranger.id, stranger.handle, stranger.count = device.id, device.handle, 100
    self.assertEqual(self.use(stranger.get(self.options()))[0], 401)
    unknown = Authenticator()
    unknown.handle = device.handle
    self.assertEqual(self.use(unknown.get(self.options()))[0], 401)
    for wrong in ({"origin": "https://evil.example"}, {"host": "evil.example"}, {"kind": "webauthn.create"}, {"crossOrigin": True}):
      self.assertEqual(self.use(device.get(self.options(), **wrong))[0], 401, wrong)
    self.assertEqual(self.use(device.get({"challenge": passkey.b64(os.urandom(56))}))[0], 401)
    late, now = self.options(), store.now()
    with mock.patch.object(account, "now", lambda: now + account.CHALLENGE_LIFE + 5):
      self.assertEqual(self.use(device.get(late))[0], 401)
    device.flags = 0x01  # touched, but nobody was recognized
    self.assertEqual(self.use(device.get(self.options()))[0], 401)
    device.flags, device.count = 0x05, 0  # a copy that is behind
    self.assertEqual(self.use(device.get(self.options()))[0], 401)
    device.count = 1000
    changed = device.get(self.options())
    changed["authenticatorData"] = passkey.b64(passkey.unb64(changed["authenticatorData"])[:-1] + b"\xff")
    self.assertEqual(self.use(changed)[0], 401)
    for broken in ({}, {"id": 5}, {**good, "signature": "*"}, {**good, "clientDataJSON": "AAAA"}, {**good, "authenticatorData": ""}):
      self.assertEqual(self.use(broken)[0], 401)
    self.assertEqual(self.use(device.get(self.options()))[0], 200)

  @needs_cryptography
  def test_passkeys_are_only_added_by_who_just_signed_in(self):
    cookie, csrf = self.signed_in()
    options = self.ask("POST", "/api/account/passkeys/options", {}, cookie, csrf)[1]
    other = self.signed_in()
    self.assertEqual(self.ask("POST", "/api/account/passkeys/add", Authenticator().create(options), *other)[0], 400)  # another session's challenge
    self.assertEqual(self.ask("POST", "/api/account/passkeys/add", Authenticator().create(options, origin="https://evil.example"), cookie, csrf)[0], 400)
    now = store.now()
    with mock.patch.object(server, "now", lambda: now + server.FRESH + 5):
      status, answer, _ = self.ask("POST", "/api/account/passkeys/options", {}, cookie, csrf)
    self.assertEqual((status, answer["again"]), (403, True))

  @needs_cryptography
  def test_several_passkeys_rename_and_remove(self):
    first, cookie, csrf = self.enroll()
    second, *_ = self.enroll_another(cookie, csrf)
    ids = [passkey.b64(d.id) for d in (first, second)]
    answer = self.ask("POST", "/api/account/passkeys/rename", {"id": ids[1], "title": "Laptop"}, cookie, csrf)[1]
    self.assertEqual([p["title"] for p in answer["passkeys"]], ["Phone", "Laptop"])
    self.assertEqual(set(answer["passkeys"][0]), {"id", "title", "added", "used"})
    lost = self.use(first.get(self.options()))[2]["Set-Cookie"].split(";")[0]
    self.assertEqual(self.ask("POST", "/api/account/passkeys/remove", {"id": ids[0]}, cookie, csrf)[0], 200)
    self.assertEqual(self.ask("GET", "/api/drives", cookie=lost)[0], 401)  # where it was used
    self.assertEqual(self.use(first.get(self.options()))[0], 401)
    self.assertEqual(self.use(second.get(self.options()))[0], 200)
    self.account.set_password("another good password")
    self.assertEqual(len(self.account.passkeys()), 1)

  def enroll_another(self, cookie, csrf):
    device = Authenticator()
    options = self.ask("POST", "/api/account/passkeys/options", {}, cookie, csrf)[1]
    self.assertEqual(self.ask("POST", "/api/account/passkeys/add", device.create(options), cookie, csrf)[0], 200)
    return device, cookie, csrf

  @needs_cryptography
  def test_w3c_vectors(self):
    for name, vector in VECTORS.items():
      if name == "source":
        continue
      create, get = ({k: bytes.fromhex(v) for k, v in vector[part].items()} for part in ("create", "get"))
      if name == "cross_origin":
        with self.assertRaisesRegex(passkey.Bad, "another site"):
          passkey.client_data(create["clientDataJSON"], "webauthn.create", "https://example.org")
        continue
      self.assertEqual(passkey.client_data(create["clientDataJSON"], "webauthn.create", "https://example.org"), create["challenge"])
      self.assertEqual(passkey.client_data(get["clientDataJSON"], "webauthn.get", "https://example.org"), get["challenge"])
      # some of them are from an authenticator that recognized nobody. This server refuses those, so the rest is checked without that
      given = [passkey.cbor(create["attestationObject"])[0]["authData"], get["authenticatorData"]]
      if not all(data[32] & passkey.VERIFIED for data in given):
        with self.assertRaisesRegex(passkey.Bad, "recognized"):
          passkey.register(create["clientDataJSON"], create["attestationObject"], "example.org")
          passkey.authenticate({"key": "", "count": 0}, get["clientDataJSON"], get["authenticatorData"], get["signature"], "example.org")
      with mock.patch.object(passkey, "VERIFIED", passkey.PRESENT):
        made = passkey.register(create["clientDataJSON"], create["attestationObject"], "example.org")
        passkey.authenticate(made, get["clientDataJSON"], get["authenticatorData"], get["signature"], "example.org")
        with self.assertRaisesRegex(passkey.Bad, "signature"):
          passkey.authenticate(made, get["clientDataJSON"] + b" ", get["authenticatorData"], get["signature"], "example.org")

  @needs_cryptography
  def test_unsound_keys_and_cbor(self):
    for cose in ({}, {1: 2, 3: -7, -1: 1, -2: bytes(32), -3: b"\1" * 32}, {1: 3, 3: -257, -1: b"\1" * 64, -2: b"\3"}, {1: 2, 3: -7, -1: 1, -2: 5, -3: 5}):
      with self.assertRaises(passkey.Bad):
        passkey.public_key(cose)
    for data in (b"", b"\x9f", b"\x5a\xff\xff\xff\xff", b"\x9b" + b"\xff" * 8, b"\x81" * 50, b"\xa2\x01\x01\x01\x01", b"\xa1\x81\x01\x01", b"\x61\xff"):
      with self.assertRaises(passkey.Bad):
        passkey.cbor(data)


if __name__ == "__main__":
  unittest.main()
