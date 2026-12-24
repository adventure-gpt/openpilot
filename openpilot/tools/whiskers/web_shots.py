#!/usr/bin/env python3
"""Pictures of the pages that people open in a browser: the phone page with a route and the trip preview, the health page, and WhiskersCloud:
its viewer, and signing in from the internet with a password and with passkeys. Real servers with made-up data, at the width of a small phone, a
usual one and a computer, light and dark. Chrome plays the phone that keeps the passkey, and nothing outside this computer is asked.

  python openpilot/tools/whiskers/web_shots.py out/     # needs Chrome or Chromium, or CHROME=/path/to/one

Fails if a page scrolls sideways, has a script error, or doesn't say what it should.
"""
from __future__ import annotations

import base64
import contextlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Generator
from functools import partial
from pathlib import Path
from unittest.mock import patch

import requests
import websocket

from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.selfdrive.navigation import destinations, trip_preview
from openpilot.tools.whiskers import fake_drives
from openpilot.tools.whiskers.cloud import account, server, store
from openpilot.tools.whiskers.ui_shots import example_trip
from openpilot.whiskers import cloud, drive_records
from openpilot.whiskers.features import FEATURES
from openpilot.whiskers.navweb import NavServer, get_token

BROWSERS = ("google-chrome", "chromium", "chromium-browser", "chrome-headless-shell")
DEVICE, VIEWER = "d" * 43, "v" * 43
MARKED, PLAIN = "00000002--bbbbbbbbbb", "00000001--aaaaaaaaaa"
CLOUD_HOST, OWNER, PASSWORD = "whiskers-cloud.example", "someone.with.a.long.name@example.com", "correct horse battery"
SMALL, PHONE, COMPUTER = 320, 390, 1280
PICTURE = 6000  # the most of a page that goes into one picture
SIDEWAYS = """(() => { const width = document.documentElement.clientWidth, wide = [];
  if (document.documentElement.scrollWidth > width)
    for (const e of document.querySelectorAll('body *')) if (e.getBoundingClientRect().right > width + 1) wide.push(e.tagName + '.' + e.className);
  if (document.documentElement.scrollWidth > width && !wide.length) wide.push('some text');
  return wide.slice(0, 5); })()"""


class Page:
  """One tab, over Chrome's DevTools protocol."""

  def __init__(self, port: int):
    target = requests.put(f"http://127.0.0.1:{port}/json/new?about:blank", timeout=10).json()
    self.socket = websocket.create_connection(target["webSocketDebuggerUrl"], timeout=30, suppress_origin=True)
    self.number = 0
    self.errors: list[str] = []
    self.call("Page.enable")
    self.call("Runtime.enable")

  def call(self, method: str, **params) -> dict:
    self.number += 1
    self.socket.send(json.dumps({"id": self.number, "method": method, "params": params}))
    while True:
      answer = json.loads(self.socket.recv())
      if answer.get("method") == "Runtime.exceptionThrown":
        details = answer["params"]["exceptionDetails"]
        self.errors.append(details.get("exception", {}).get("description") or details["text"])
      if answer.get("id") == self.number:
        if "error" in answer:
          raise RuntimeError(f"{method}: {answer['error']}")
        return answer["result"]

  def run(self, script: str):
    return self.call("Runtime.evaluate", expression=script, returnByValue=True, awaitPromise=True)["result"].get("value")

  def size(self, width: int, height: int = 800) -> None:
    self.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=False)

  def show(self, url: str, width: int, dark: bool) -> None:
    self.size(width)
    self.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-color-scheme", "value": "dark" if dark else "light"}])
    self.call("Page.navigate", url="about:blank")  # or a new #address alone wouldn't load the page again
    self.call("Page.navigate", url=url)

  def wait_for(self, text: str, seconds: float = 8.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
      if text in (self.run("document.body ? document.body.innerText : ''") or ""):
        return True
      time.sleep(0.1)
    return False

  def picture(self, path: Path) -> None:
    """The whole page, in several pictures if it is very long."""
    width, height = self.run("innerWidth"), 0
    while height != (height := self.run("document.documentElement.scrollHeight")):  # while it is still being laid out
      time.sleep(0.1)
    self.size(width, min(height, PICTURE))  # what is far below the window, a frame for one, isn't always drawn
    time.sleep(0.2)
    for i, top in enumerate(range(0, height, PICTURE)):
      clip = {"x": 0, "y": top, "width": width, "height": min(PICTURE, height - top), "scale": 1}
      data = self.call("Page.captureScreenshot", captureBeyondViewport=True, clip=clip)["data"]
      (path.with_stem(f"{path.stem}_part{i + 1}") if i else path).write_bytes(base64.b64decode(data))
    self.size(width)


@contextlib.contextmanager
def chrome(program: str, *options: str) -> Generator[int]:
  """Its debugging port."""
  with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
    process = subprocess.Popen([program, "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars", "--remote-debugging-port=0",
                                f"--user-data-dir={profile}", *options, "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
      ready = Path(profile) / "DevToolsActivePort"
      end = time.monotonic() + 30
      while not (ready.is_file() and ready.read_text().strip()):
        if process.poll() is not None or time.monotonic() > end:
          raise RuntimeError(f"{program} didn't start")
        time.sleep(0.1)
      yield int(ready.read_text().split()[0])
    finally:
      process.terminate()
      process.wait(10)


@contextlib.contextmanager
def running(web) -> Generator[str]:
  threading.Thread(target=web.serve_forever, daemon=True).start()
  try:
    yield f"http://127.0.0.1:{web.server_address[1]}"
  finally:
    web.shutdown()
    web.server_close()


def record(drive: str) -> dict:
  """What researchd writes next to a drive, with every kind of mark that it knows."""
  kinds = ("bookmark", "hardBraking", "strongTakeover", "jolt", "takeControl", "factoryWarning", "factoryBraking", "factoryAebLost", "openpilotWarning")
  marks = [{"kind": kind, "segment": 0, "seconds": 5.0 + 6 * i} for i, kind in enumerate(kinds)]
  marks[1]["value"] = 5.2
  marks += [{"kind": "modeChanged", "segment": 1, "seconds": 62.0, "detail": "WhiskersSmoothStops: True to False"},
            {"kind": "recordingIncomplete", "segment": 1, "seconds": 70.0, "detail": "ecamera.hevc, rlog.zst"}]
  features = json.dumps({f.param: True for f in FEATURES})
  return {"format": 1, "drive": drive, "started": "2026-12-20T17:00:00+00:00", "seconds": 80, "marks": marks,
          "track": [[32.73 + 0.0004 * i, -117.165 + 0.0006 * (i % 9)] for i in range(40)],
          "mode": {"preset": "", "openpilotLongitudinal": True, "driverMonitoring": False, "personality": "standard", "features": features},
          "state": {"car": "HYUNDAI_SONATA", "forkVersion": "0.1.0", "commit": "0123456789abcdef"},
          "summary": {"seconds": 80, "meters": 1610, "engagedMeters": 1290}}


def fill_cloud(params: Params, url: str) -> None:
  """Two drives, sent by the device's own uploader."""
  root = Path(Paths.log_root())
  root.mkdir(parents=True, exist_ok=True)
  minute, rest = root / "minute.ts", root / "rest.ts"
  fake_drives.write_video(minute, 60, "dusk")
  fake_drives.cut_video(minute, rest, 20)
  fake_drives.write_drive(root, PLAIN, [(rest, 20)], ended=1_797_000_000, full=False)
  fake_drives.write_drive(root, MARKED, [(minute, 60), (rest, 20)], ended=1_797_100_000, full=False)
  minute.unlink()
  rest.unlink()
  drive_records.write(MARKED, record(MARKED))
  (drive_records.folder() / f"{MARKED}.report.html").write_text("<!doctype html><style>body{background:#0b1226;color:#fff}</style><h1>Two minutes</h1>")
  for key, value in (("IsOffroad", True), ("WhiskersCloud", True), ("WhiskersCloudUrl", url), ("WhiskersCloudToken", DEVICE), ("WhiskersCloudVideo", "small")):
    params.put(key, value, block=True)
  conditions = cloud.Conditions(params, time.monotonic)
  with patch.object(conditions, "poll", lambda: None), patch.object(conditions, "why_not", lambda: ""):
    cloud.Cloud(cloud.Uploader(params, conditions, time.monotonic), time.monotonic).step()


def public_server(folder: Path, data: store.Store, keys: dict) -> server.PublicServer:
  """The one for the internet, with a certificate that only this browser accepts. Tailscale does that part on the real one."""
  certificate, key = folder / "certificate.pem", folder / "key.pem"
  subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "2", "-subj", f"/CN={CLOUD_HOST}",
                  "-addext", f"subjectAltName=DNS:{CLOUD_HOST}", "-keyout", key, "-out", certificate], check=True, capture_output=True)
  owner = account.Account(folder)
  owner.set_password(PASSWORD, OWNER)
  web = server.PublicServer(0, data, keys, CLOUD_HOST, owner)
  context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
  context.load_cert_chain(certificate, key)
  web.socket = context.wrap_socket(web.socket, server_side=True, do_handshake_on_connect=False)  # in the connection's own thread
  web.quiet = True
  return web


def shoot(page: Page, out: Path, failed: list[str], name: str, url: str, text: str, width: int = PHONE, dark: bool = False, then: str = "",
          then_text: str = "") -> None:
  """A picture of a page that says text. An empty url: what is there already. then: a script to run on it first, after which it says then_text."""
  if url:
    page.show(url, width, dark)
  else:
    page.size(width)
  problems = [] if page.wait_for(text) else [f"doesn't say {text!r}"]
  if then:
    page.run(then)
    if not page.wait_for(then_text):
      problems.append(f"doesn't say {then_text!r}")
  page.run("document.fonts.ready.then(() => 0)")
  if wide := page.run(SIDEWAYS):
    problems.append(f"scrolls sideways: {', '.join(wide)}")
  problems += [f"script error: {error}" for error in page.errors]
  page.errors.clear()
  page.picture(out / f"{name}_{width}{'_dark' if dark else ''}.png")
  failed.extend(f"{name} at {width}: {problem}" for problem in problems)


def signing_in(program: str, web: server.PublicServer, shot_in) -> None:
  """Every page and message of the account, in the order in which somebody gets to see them."""
  site = f"https://{CLOUD_HOST}"
  with running(web), chrome(program, f"--host-resolver-rules=MAP {CLOUD_HOST}:443 127.0.0.1:{web.server_address[1]}", "--ignore-certificate-errors") as port:
    page = Page(port)
    page.call("Network.enable")
    page.call("Network.setExtraHTTPHeaders", headers={"X-Forwarded-For": "203.0.113.5"})  # as Tailscale does

    def shot(name: str, url: str, text: str, width: int = PHONE, then: str = "", then_text: str = "") -> None:
      shot_in(page, name, url and site + url, text, width, False, then, then_text)

    def login(password: str) -> str:
      return f"document.getElementById('name').value = {json.dumps(OWNER)}; document.getElementById('password').value = {json.dumps(password)}; " + \
             "document.getElementById('submit').click()"

    def press(text: str) -> str:
      return f"[...document.querySelectorAll('button')].find((b) => b.innerText === {json.dumps(text)}).click()"

    def fill(current: str, new: str) -> str:
      return f"current.value = {json.dumps(current)}; fresh.value = {json.dumps(new)}; " + press("Change password")

    for width in (SMALL, PHONE, COMPUTER):
      shot("login", "/", "or with your password", width)
    shot("login_wrong", "/", "Password", PHONE, login("not this one"), "Wrong email or password.")
    page.run(login(PASSWORD))
    for width in (SMALL, PHONE, COMPUTER):
      shot("signed_in_drives", "" if width == SMALL else "/", "Account", width)
    shot("signed_in_drive", f"/#/drive/{MARKED}", "Drive report")
    shot("account_empty", "/#/account", "Add a passkey")
    page.call("WebAuthn.enable")
    page.call("WebAuthn.addVirtualAuthenticator", options={"protocol": "ctap2", "transport": "internal", "hasResidentKey": True, "hasUserVerification": True,
                                                           "isUserVerified": True, "automaticPresenceSimulation": True})
    shot("account_passkey_added", "", "Add a passkey", PHONE, press("Add a passkey"), "Not used yet")
    shot("account_passkey_twice", "", "Add a passkey", PHONE, press("Add a passkey"), "This device has a passkey already.")
    shot("account_password_wrong", "", "Change password", PHONE, fill("not this one", "a new long password"), "The current password is wrong.")
    shot("account_password_changed", "", "Change password", PHONE, fill(PASSWORD, "a new long password"), "Every other device is signed out.")
    shot("signed_out", "", "Sign out", PHONE, press("Sign out"), "or with your password")
    page.run(press("Sign in with a passkey"))
    shot("signed_in_with_passkey", "", "2 drives")
    page.show(f"{site}/#/account", SMALL, False)
    page.wait_for("Last used")
    page.run("window.prompt = () => 'The phone in my left pocket, not the old one'; " + press("Rename"))
    for width in (SMALL, COMPUTER):
      shot("account", "" if width == SMALL else "/#/account", "left pocket", width)
    shot("login_again", "/login?again", "Sign in again to change passkeys")
    page.show(f"{site}/#/account", PHONE, False)
    page.wait_for("left pocket")
    page.run("window.confirm = () => true; " + press("Remove"))  # which signs out what it signed in
    shot("account_passkey_removed", "", "or with your password")
    page.call("Network.clearBrowserCookies")
    page.show(f"{site}/login", PHONE, False)
    page.wait_for("or with your password")
    for _ in range(account.Limiter.PER_CLIENT):
      page.run(login("not this one"))
      page.wait_for("Wrong email or password.")
      page.run("document.getElementById('problem').textContent = ''")
    shot("login_too_many", "", "Password", PHONE, login(PASSWORD), "Too many tries. Wait 1 min, or use a passkey.")


def main() -> int:
  out = Path(sys.argv[1] if len(sys.argv) > 1 else "web_shots")
  out.mkdir(parents=True, exist_ok=True)
  program = os.environ.get("CHROME") or next(filter(None, map(shutil.which, BROWSERS)), None)
  if program is None:
    print("no Chrome or Chromium here: set CHROME to one")
    return 2
  failed: list[str] = []

  with OpenpilotPrefix(), tempfile.TemporaryDirectory() as folder, chrome(program) as port:
    params = Params()
    page = Page(port)

    shot = partial(shoot, page, out, failed)

    with running(NavServer(("127.0.0.1", 0), params)) as phone:
      signed_in = f"{phone}/#{get_token(params)}"
      shot("phone_not_paired", phone, "Not connected")
      shot("phone_navigation_off", signed_in, "Where to?")
      for i, name in enumerate(("San Diego Zoo", "A Place with a Name That Goes On and On, Longer than Any Line", "Balboa Park")):
        destinations.set_destination(params, destinations.make_place(32.73 + i / 50, -117.14, name, "2920 Zoo Drive, San Diego, California"))
      destinations.set_favorite(params, "home", destinations.make_place(32.75, -117.17, "Home", ""))
      shot("phone_navigation_off_with_destination", signed_in, "Navigation is turned off on the device")
      params.put_bool("NavigationEnabled", True, block=True)
      trip, _ = example_trip(params, Path(folder))
      with patch.object(trip_preview, "preview", lambda *a, **kw: trip):
        for width, dark in ((SMALL, False), (PHONE, True)):
          params.put_bool("IsOffroad", dark, block=True)  # some settings are only for a parked car
          shot("phone_waiting", signed_in, "The route starts when the car is on", width, dark)
          shot("phone_preview", signed_in.replace("/#", "/?preview#"), "Road Closed on University Ave", width, dark)
          shot("phone_settings", signed_in, "Balboa Park", width, dark,
               "document.querySelectorAll('details').forEach(d => { d.open = true; })", "Larger Text While Driving")
          shot("phone_health", f"{phone}/health", "Storage", width, dark)

    data, nothing = (store.Store(Path(folder) / name, store.GB, 0) for name in ("cloud", "empty"))
    keys = {"device": DEVICE, "viewer": VIEWER}
    servers = [server.Server("127.0.0.1", 0, where, keys) for where in (data, nothing)]
    for quiet in servers:
      quiet.quiet = True
    with running(servers[0]) as full, running(servers[1]) as empty:
      fill_cloud(params, full)
      page.show(f"{full}/?token={VIEWER}", PHONE, False)  # sets the cookie
      page.wait_for("2 drives")
      for width in (SMALL, PHONE, COMPUTER):
        shot("cloud_drives", full, "2 drives", width)
        shot("cloud_drive", f"{full}/#/drive/{MARKED}", "Part of the recording is missing", width, False,
             "document.querySelector('details').open = true", "Driven")
        if re.search(r"\{\s*\"|DEPRECATED", page.run("document.body.innerText")):
          failed.append(f"cloud_drive at {width}: raw data on the page")
      shot("cloud_gone", f"{full}/#/drive/00000009--cccccccccc", "That isn't here")
      page.show(f"{empty}/?token={VIEWER}", PHONE, False)
      page.wait_for("No drives yet")
      shot("cloud_empty", empty, "Your Own Cloud")
      signing_in(program, public_server(Path(folder), data, keys), lambda page, *arguments: shoot(page, out, failed, *arguments))

  print(f"{len(list(out.glob('*.png')))} pictures in {out}")
  print("\n".join(failed) or "every page fits, without script errors")
  return 1 if failed else 0


if __name__ == "__main__":
  sys.exit(main())
