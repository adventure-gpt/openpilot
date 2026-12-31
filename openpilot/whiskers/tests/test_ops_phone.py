r"""The agents page as a phone has it: over HTTPS, signed in, from the Home Screen. In Chromium, and in WebKit, which is what Safari is made of.

  uv run --no-project --with playwright --with zstandard --with numpy --with pycapnp==2.1.0 --with cryptography \
    python -m unittest openpilot.whiskers.tests.test_ops_phone

Needs `playwright install chromium webkit`; what isn't there is skipped. With SHOTS=folder it leaves pictures there. Not a real iPhone: see PIPELINE.md.
"""

import datetime
import ipaddress
import json
import ssl
import threading
import time
import unittest
from unittest import mock

from openpilot.tools.whiskers.cloud import account as accounts
from openpilot.tools.whiskers.cloud import passkey
from openpilot.tools.whiskers.pipeline.ops import public, server
from openpilot.whiskers.tests.test_cloud_login import FAST
from openpilot.whiskers.tests.test_ops_page import ASKS, BUSY, DEEP, NOW, Error, PageCase, row

if passkey.AVAILABLE:
  from cryptography import x509
  from cryptography.hazmat.primitives import hashes, serialization
  from cryptography.hazmat.primitives.asymmetric import ec
  from cryptography.x509.oid import NameOID

NAME, PASSWORD = "someone@example.com", "correct horse battery"
TOP, BOTTOM = 59, 34  # what an iPhone with an island keeps for itself
SMALL = """[...document.querySelectorAll('a, button, input, summary')].filter((b) => b.offsetParent && b.closest('.text') === null && !b.matches('.skip'))
  .map((b) => [b.getBoundingClientRect(), b]).filter(([r]) => r.height && (r.height < 44 || r.width < 40))
  .map(([r, b]) => `${b.tagName} ${b.id} ${b.textContent.slice(0, 30)} ${r.width}x${r.height}`)"""


def certificate(folder):
  key, name = ec.generate_private_key(ec.SECP256R1()), x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
  day = datetime.datetime.now(datetime.UTC)
  names = x509.SubjectAlternativeName([x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))])
  made = x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1).add_extension(names, False)
  made = made.not_valid_before(day - datetime.timedelta(1)).not_valid_after(day + datetime.timedelta(1)).sign(key, hashes.SHA256())
  path = folder / "both.pem"
  path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
                   + made.public_bytes(serialization.Encoding.PEM))  # fmt: skip
  return path


class SecureServer(public.PublicServer):
  """Does the HTTPS that Tailscale does otherwise. In the thread of each connection: a browser opens some that it never uses."""

  def finish_request(self, request, client_address):
    request.settimeout(20)
    try:
      with self.secure.wrap_socket(request, server_side=True) as inside:
        super().finish_request(inside, client_address)
    except (ssl.SSLError, OSError):
      pass


@unittest.skipUnless(passkey.AVAILABLE, "no cryptography")
class TestPhone(PageCase):
  ENGINE = "chromium"

  @classmethod
  def setUpClass(cls):
    super().setUpClass()
    try:  # Chromium runs no service worker behind a certificate it doesn't know, whatever the page's settings are
      cls.phone = getattr(cls.play, cls.ENGINE).launch(args=["--disable-gpu", "--ignore-certificate-errors"] if cls.ENGINE == "chromium" else [])
    except Error as e:
      raise unittest.SkipTest(f"no {cls.ENGINE}") from e
    cls.addClassCleanup(cls.phone.close)

  def setUp(self):
    super().setUp()
    self.enterContext(mock.patch.object(accounts, "SCRYPT", FAST))
    looks = {k: (self.web / f.name if f.parent == public.WEB else f, kind) for k, (f, kind) in public.LOOKS.items()}
    self.enterContext(mock.patch.multiple(public, WEB=self.web, LOOKS=looks))  # the copy, which a test may change
    self.account = public.AgentsAccount(self.tmp / "account")
    (self.tmp / "account").mkdir()
    self.account.set_password(PASSWORD, NAME)
    self.secure = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    self.secure.load_cert_chain(certificate(self.tmp))
    self.port = 0
    self.enterContext(mock.patch.object(public, "STATUS", self.tmp / "status.json"))
    self.begin()
    self.hold({"width": 393, "height": 852})

  def begin(self):
    self.reader = public.Reader(self.http.server_port)
    self.door = SecureServer(self.reader, "x", self.account, port=self.port)
    self.port = self.door.server_port
    self.door.host, self.door.quiet, self.door.secure = f"localhost:{self.port}", True, self.secure
    threading.Thread(target=self.door.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    self.addCleanup(self.stop, self.door)
    self.url = f"https://localhost:{self.port}/"

  def hold(self, size, touch=True):
    """A new phone in the hand: nothing kept, nobody signed in."""
    self.context = self.phone.new_context(viewport=size, device_scale_factor=2, is_mobile=touch, has_touch=touch, ignore_https_errors=True,
      user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) " +
      "Version/26.0 Mobile/15E148 Safari/604.1")  # fmt: skip
    self.addCleanup(self.context.close)
    self.page = self.context.new_page()
    self.page.on("pageerror", lambda e: self.errors.append(str(e)))
    self.page.on("console", lambda m: self.errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)

  def shot(self, name):
    super().shot(f"{self.ENGINE}-{name}")

  def sign_in(self):
    self.page.goto(self.url)
    self.page.wait_for_selector("#submit:enabled")
    self.page.fill("#name", NAME)
    self.page.fill("#password", PASSWORD)
    self.page.click("#submit")
    self.page.wait_for_selector(".row")

  def test_signing_in_reading_and_signing_out(self):
    self.page.goto(self.url)
    self.page.wait_for_selector("#submit:enabled")
    self.assertTrue(self.page.url.endswith("/login"))
    self.assertTrue(self.page.locator("#passkey").is_hidden())  # there is none yet
    self.shot("login")
    self.page.fill("#name", NAME)
    self.page.fill("#password", "wrong password x")
    self.page.click("#submit")
    self.page.wait_for_selector("#problem:has-text('Wrong email or password')")
    self.sign_in()
    self.until("document.querySelector('#status').textContent.startsWith('1 working')")
    names = {n for part in self.parts().values() for n in part}
    self.assertEqual(names, {"asks-now", "assistant-now", "limited-now", "limited-long-ago", "asked-long-ago", "busy", "deep-one"})
    self.assertEqual(self.page.locator("#scope").count(), 0)
    self.shot("sessions")
    for session, source, last in ((ASKS, "claude", "message 119"), (DEEP, "dsh", "deep 199")):
      self.open(session, source)
      self.until(f"!!document.querySelector('#chat')?.textContent.includes('{last}')")
      seen = self.seen()
      self.assertIn(last, seen["texts"][-1])
      self.assertTrue(seen["forward"])
      self.shot(f"chat-{source}")
      self.page.click(".back")
    self.open(BUSY)
    self.say(BUSY, row("assistant", "something new", NOW + 5))
    self.until("document.querySelector('#chat').textContent.includes('something new')", 15)
    self.page.goto(f"{self.url}account")
    self.page.wait_for_selector(f"#who:has-text('{NAME}')")
    self.shot("account")
    self.page.click("#out")
    self.page.wait_for_selector("#submit:enabled")
    self.page.goto(self.url)
    self.page.wait_for_selector("#submit:enabled")
    self.assertTrue(self.page.url.endswith("/login"))

  def test_everything_fits_and_can_be_touched(self):
    run = self.tmp / "evidence" / "whiskerspilot-a-branch-with-a-rather-long-name" / "0123456789ab"
    run.mkdir(parents=True)
    checks = {"lint": {"state": "passed"}, "pipeline": {"state": "failed", "why": "exit 1"},
              "a-check-with-a-long-name": {"state": "waiting", "why": "needs the car, and nobody has driven with it yet"}}  # fmt: skip
    result = {"branch": run.parent.name, "at": NOW - 7200, "ready": False, "checks": checks}
    (run / "result.json").write_text(json.dumps(result), encoding="utf-8")
    for name in ("lint", "pipeline"):
      (run / f"{name}.log").write_text("line\n", encoding="utf-8")
    self.sign_in()
    for width, height in ((320, 568), (393, 852), (440, 956), (667, 375), (844, 390), (852, 393)):
      self.page.set_viewport_size({"width": width, "height": height})
      for place in ("", "#/branches", "#/tests", "#/plans", "#/improvements", "#/hardware", f"#/sessions/session/claude%3A{ASKS}", "account"):
        with self.subTest(width=width, place=place):
          self.page.goto(self.url + place)
          known = {"account": "#who:not(:empty)", "#/tests": ".check a", "#/improvements": ".better", "#/hardware": ".gear"}
          there = "#chat article" if "session/" in place else known.get(place, "#list > *:not(.skeleton):not(.chips)")
          self.page.wait_for_selector(there)
          self.assertFalse(self.page.evaluate("document.documentElement.scrollWidth > innerWidth"))
          self.assertEqual(self.page.evaluate(SMALL), [])
          if place == "#/improvements":  # each word on its line
            self.page.click(".better:has-text('No stop for nothing') summary")
            self.assertFalse(self.page.evaluate("document.documentElement.scrollWidth > innerWidth"))
            self.assertEqual(self.page.evaluate(SMALL), [])
            self.assertLess(max(b["height"] for b in (x.bounding_box() for x in self.page.locator(".choice button").all())), 50)
          if place == "#/hardware":
            for project in ("cameras", "steering", "plan"):
              self.page.click(f"#hw-{project} > summary")
            self.page.click("#gear-bill > summary")
            self.assertFalse(self.page.evaluate("document.documentElement.scrollWidth > innerWidth"))
            beyond = "[...document.querySelectorAll('.gears *')].filter((e) => !e.closest('svg') && e.getBoundingClientRect().right > innerWidth + 1).length"
            self.assertEqual((self.page.evaluate(SMALL), self.page.evaluate(beyond)), ([], 0))
            self.shot(f"hardware-{width}x{height}")
            for view in ("computers", "sensors", "weather", "review"):
              link = self.page.locator(f".views a[href$={view}]")
              if not link.count():  # its data isn't there yet
                continue
              link.click()
              self.page.wait_for_selector(".option, .matrix")
              if view in ("computers", "sensors"):
                self.page.locator(".option summary").nth(1).click()
                for n in (0, 1):
                  self.page.locator(".compare").nth(n).click()
              self.assertFalse(self.page.evaluate("document.documentElement.scrollWidth > innerWidth"), view)
              inner = beyond.replace("!e.closest('svg')", "!e.closest('svg, .wide, .matrix')")
              self.assertEqual((self.page.evaluate(SMALL), self.page.evaluate(inner)), ([], 0), view)
              self.shot(f"hardware-{view}-{width}x{height}")
          if place == "#/tests":
            self.assertEqual(self.page.locator(".check a").count(), 2)
            self.shot(f"tests-{width}x{height}")
          if place != "account" and "session/" not in place and height > 500:  # the field has the whole line
            self.assertGreater(self.page.locator("#search").bounding_box()["width"], width - 40)
          self.assertEqual(self.page.evaluate("[...document.querySelectorAll('input')].filter((i) => parseFloat(getComputedStyle(i).fontSize) < 16).length"), 0)
    self.page.set_viewport_size({"width": 1280, "height": 800})
    self.page.goto(self.url)
    self.page.wait_for_selector(".row")
    self.shot("desktop")

  def test_a_chat_can_be_read_however_the_phone_is_held(self):
    """Also with a long name and a long question. And the account's button stays in the first line."""
    long = "a-session-with-a-name-that-is-much-longer-than-a-phone-is-wide-and-has-no-spaces"
    job = self.claude / "jobs" / "asks-now" / "state.json"
    state = json.loads(job.read_text(encoding="utf-8"))
    job.write_text(json.dumps(state | {"name": long, "needs": "Should it be the first of them, or the second one? " * 8}), encoding="utf-8")
    self.sign_in()
    for width, height in ((320, 568), (393, 852), (667, 375), (844, 390), (852, 393), (768, 1024), (1440, 900)):
      phone = width < 760 or height < 500
      with self.subTest(width=width, height=height):
        self.page.set_viewport_size({"width": width, "height": height})
        self.page.goto(f"{self.url}#/sessions")
        self.page.wait_for_selector(f".row:has-text('{long}')")
        brand, account = (self.page.locator(x).bounding_box() for x in (".brand", "#account"))
        self.assertLess(account["y"], brand["y"] + brand["height"])
        self.assertLessEqual(account["x"] + account["width"], width)
        self.shot(f"list-{width}x{height}")
        self.page.click(f".row:has-text('{long}')")
        self.page.wait_for_selector("#chat article")
        self.until("document.querySelector('#title').textContent.length > 60")
        room, last = self.page.locator("#detail .scroll").bounding_box(), self.page.locator("#chat article").last.bounding_box()
        self.assertGreater(room["height"], 0.7 * height if phone else 300)
        self.assertGreaterEqual(last["y"], room["y"])
        self.assertLessEqual(last["y"] + last["height"], min(height, room["y"] + room["height"]))
        self.shot(f"chat-{width}x{height}")
        self.assertEqual(self.page.locator(".back").is_visible(), phone)
        self.assertEqual(self.page.locator("#more").is_visible(), phone)
        if phone:
          self.assertFalse(self.page.locator("#why").is_visible())
          self.page.click("#more")
          self.assertIn("the second one?", self.page.inner_text("#why"))
          self.page.locator(".tools input").scroll_into_view_if_needed()
          self.shot(f"more-{width}x{height}")
          self.page.fill(".tools input", "message 118")
          self.page.press(".tools input", "Enter")
          self.page.wait_for_selector("#chat .row mark")  # what was found, and not what one searched with
          self.assertFalse(self.page.locator("#why").is_visible())
          self.page.click(".back")
          self.page.wait_for_selector("#list .row")
        self.assertFalse(self.page.evaluate("document.documentElement.scrollWidth > innerWidth"))

  def test_an_app_that_is_there_gets_the_new_version(self):
    self.sign_in()
    if self.ENGINE == "chromium":
      self.until("!!navigator.serviceWorker.controller")
      self.until("caches.match('/').then((kept) => !!kept)")
    self.open(ASKS)
    old = server.web_version()
    (self.web / "ops.js").write_text((self.web / "ops.js").read_text(encoding="utf-8") + '\ndocument.body.dataset.fresh = "yes";\n', encoding="utf-8")
    new = server.web_version()
    self.assertNotEqual(old, new)
    self.until(f"document.body.dataset.fresh === 'yes' && document.querySelector('meta[name=version]').content === '{new}'", 20)
    self.page.wait_for_selector("#chat article")  # the conversation is still open
    self.assertTrue(self.page.locator("#offline").is_hidden())
    if self.ENGINE == "chromium":  # what is kept for the time without a connection is new too, and nothing old is left
      self.until(f"caches.keys().then((all) => all.length === 1 && all[0] === 'agents-{new}')", 20)
      self.until("caches.match('/').then((kept) => !!kept)")
      self.stop(self.door)
      self.page.goto(self.url)
      self.page.wait_for_selector("#offline:has-text('It may be off')")
      self.assertEqual(self.page.evaluate("document.body.dataset.fresh"), "yes")

  def test_while_the_pc_is_off(self):
    self.sign_in()
    if self.ENGINE == "chromium":  # WebKit runs no service worker behind a certificate it doesn't know
      self.until("!!navigator.serviceWorker.controller")
      self.until("caches.match('/').then((kept) => !!kept)")
    kept = self.page.evaluate("""async () => { const out = [];
      for (const n of await caches.keys()) for (const r of await (await caches.open(n)).keys()) out.push(new URL(r.url).pathname); return out; }""")
    self.assertFalse([p for p in kept if p.startswith("/api")], "what is in the sessions must not stay on the phone")
    self.stop(self.door)
    self.until("document.body.classList.contains('offline')", 20)
    self.assertIn("Your PC can't be reached. What you see is from", self.page.inner_text("#offline"))
    if self.ENGINE == "chromium":
      self.page.goto(self.url)
      self.page.wait_for_selector("#offline:has-text('It may be off')")
      self.shot("pc-off")
    self.begin()
    self.page.wait_for_selector(".row", timeout=20000)
    self.until("document.querySelector('#offline').hidden")


  def test_while_the_pc_is_busy(self):
    self.sign_in()
    self.stop(self.http)  # the door is still there
    self.reader.last["at"] -= 240
    self.until("document.querySelector('#offline').textContent.startsWith('Your PC is very busy right now. What you see is from')", 20)
    self.assertFalse(self.page.evaluate("document.querySelector('#offline').hidden"))
    self.assertFalse(self.page.evaluate("document.body.classList.contains('offline')"))
    self.assertEqual(len({n for part in self.parts().values() for n in part}), 7)
    self.shot("pc-busy")
    self.page.goto(self.url)
    self.page.wait_for_selector(".row")  # opens at once, with the last list
    self.start(self.http.server_port)
    self.reader.hurry.set()
    self.until("document.querySelector('#offline').hidden", 20)

  def test_while_the_page_is_starting(self):
    self.sign_in()
    self.stop(self.http)
    self.enterContext(mock.patch.object(public, "FIRST", 0.2))
    self.reader.last = None
    self.page.goto(self.url)
    self.page.wait_for_selector("#offline:has-text('Your PC is just starting this page. It goes on by itself.')", timeout=20000)
    self.shot("pc-starting")
    self.start(self.http.server_port)
    self.reader.hurry.set()
    self.page.wait_for_selector(".row", timeout=20000)

  def test_how_the_connection_was(self):
    now = time.time()  # noqa: TID251 - a date
    status = {"at": now, "since": now - 9000, "parts": {"door": {"running": True, "answers": True, "since": now - 9000, "restarts": 1}},
              "outside": {"at": now - 120, "problem": "", "seconds": 0.31, "good": now - 120},
              "events": [{"at": now - 9000, "text": "door: no answer for 41 s, started again"}]}  # fmt: skip
    (self.tmp / "status.json").write_text(json.dumps(status))
    self.sign_in()
    self.page.goto(f"{self.url}account")
    self.page.wait_for_selector("#health li")
    said = self.page.inner_text("#health")
    for words in ("running on your PC for 3 h", "From the internet it answered 2 min ago, in 0.31 s", "The page: no answer for 41 s, started again"):
      self.assertIn(words, said)
    self.shot("connection")


class TestIPhone(TestPhone):
  ENGINE = "webkit"


class TestHomeScreen(TestPhone):
  """What only Chromium can pretend: the island, the Home Screen, and a phone that makes passkeys."""

  test_signing_in_reading_and_signing_out = test_everything_fits_and_can_be_touched = test_while_the_pc_is_off = None
  test_an_app_that_is_there_gets_the_new_version = test_while_the_pc_is_busy = test_while_the_page_is_starting = test_how_the_connection_was = None
  test_a_chat_can_be_read_however_the_phone_is_held = None

  def test_under_the_island_on_its_side(self):
    chrome = self.context.new_cdp_session(self.page)
    sides = dict.fromkeys(("left", "leftMax", "right", "rightMax"), TOP) | {"bottom": 21, "bottomMax": 21}
    chrome.send("Emulation.setSafeAreaInsetsOverride", {"insets": sides})
    self.page.set_viewport_size({"width": 852, "height": 393})
    self.sign_in()
    edges = """[...document.querySelectorAll('header *, .head *, #list a, #list button, #chat article')].filter((e) => e.offsetParent)
      .map((e) => e.getBoundingClientRect()).filter((r) => r.width && r.height).reduce(([l, r], b) => [Math.min(l, b.left), Math.max(r, b.right)], [999, 0])"""
    for shown in ("sessions", "chat"):
      if shown == "chat":
        self.open(ASKS)
      left, right = self.page.evaluate(edges)
      self.assertGreaterEqual(left, TOP)
      self.assertLessEqual(right, 852 - TOP)
      self.shot(f"island-side-{shown}")
    self.assertGreater(self.page.locator("#detail .scroll").bounding_box()["height"], 280)

  def test_under_the_island(self):
    chrome = self.context.new_cdp_session(self.page)
    chrome.send("Emulation.setSafeAreaInsetsOverride", {"insets": {"top": TOP, "topMax": TOP, "bottom": BOTTOM, "bottomMax": BOTTOM}})
    self.page.add_init_script("""const real = window.matchMedia.bind(window);
      window.matchMedia = (q) => q.includes("standalone") ? {matches: true} : real(q);""")
    self.page.goto(self.url)
    self.page.wait_for_selector("#submit:enabled")
    self.shot("island-login")
    self.sign_in()
    first = """Math.min(...[...document.querySelectorAll('header *, .head *')].filter((e) => e.offsetParent)
      .map((e) => e.getBoundingClientRect()).filter((r) => r.height).map((r) => r.top))"""
    self.assertGreaterEqual(self.page.evaluate(first), TOP)
    tab = self.page.evaluate("Math.max(...[...document.querySelectorAll('nav a')].map((a) => a.getBoundingClientRect().bottom))")
    self.assertLessEqual(tab, 852 - BOTTOM)
    self.shot("island-sessions")
    self.open(ASKS)
    self.assertGreaterEqual(self.page.evaluate(first), TOP)
    end = self.page.evaluate("document.querySelector('#chat article:last-of-type').getBoundingClientRect().bottom")
    self.assertLessEqual(end, 852 - BOTTOM)
    self.shot("island-chat")
    self.page.goto(f"{self.url}account")
    self.page.wait_for_selector("#who:not(:empty)")
    self.assertGreaterEqual(self.page.evaluate(first), TOP)
    self.assertTrue(self.page.locator("#home").is_hidden())  # it is there already

  def test_a_passkey_instead_of_the_password(self):
    chrome = self.context.new_cdp_session(self.page)
    chrome.send("WebAuthn.enable")
    chrome.send("WebAuthn.addVirtualAuthenticator", {"options": {"protocol": "ctap2", "transport": "internal", "hasResidentKey": True,
      "hasUserVerification": True, "isUserVerified": True, "automaticPresenceSimulation": True}})  # fmt: skip
    self.sign_in()
    self.page.click("#account")
    self.page.wait_for_selector("#add:enabled")
    self.page.click("#add")
    self.page.wait_for_selector("#keys li:has-text('iPhone')")
    self.assertIn("Not used yet", self.page.inner_text("#keys"))
    self.page.click("#add:enabled")  # at once, and the phone says that it has one: the options were asked for after the first was saved
    self.page.wait_for_selector("#problem:has-text('This device has a passkey already.')")
    self.assertEqual(self.page.locator("#keys li").count(), 1)
    self.page.click("#keys button:has-text('Rename')")
    self.page.fill("#keys input", "Something else")
    self.page.click("#keys button:has-text('Cancel')")
    self.page.wait_for_selector("#keys li:has-text('iPhone')")
    self.page.click("#keys button:has-text('Rename')")
    self.page.fill("#keys input", "My blue phone")
    self.page.press("#keys input", "Enter")
    self.page.wait_for_selector("#keys strong:has-text('My blue phone')")
    self.shot("passkey")
    self.page.click("#out")
    self.page.wait_for_selector("#passkey:enabled")
    self.page.click("#passkey")
    self.page.wait_for_selector(".row")
    self.page.click("#account")
    self.page.wait_for_selector("#keys li:has-text('Last used just now')")
    self.page.click("#keys button:has-text('Remove')")
    self.page.wait_for_selector("#keys li:has-text('Remove \"My blue phone\"?')")
    self.shot("passkey-remove")
    self.page.click("#keys button:has-text('Keep')")
    self.assertEqual(self.page.locator("#keys li").count(), 1)
    self.page.click("#keys button:has-text('Remove')")
    self.page.wait_for_selector("#keys button:has-text('Keep')")
    self.page.click("#keys button:has-text('Remove')")
    self.page.wait_for_selector("#keys li", state="detached")
    self.page.goto(self.url)
    self.page.wait_for_selector("#submit:enabled")  # what it signed in is signed out


del PageCase  # or its tests would be looked for here too

if __name__ == "__main__":
  unittest.main()
