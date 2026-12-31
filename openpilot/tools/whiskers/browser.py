"""Chrome for web_shots.py and cloud_shots.py: opens pages, takes pictures of them and looks for what doesn't fit. Only needs Chrome, requests and
websocket-client, not a built openpilot.
"""
from __future__ import annotations

import base64
import contextlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Generator
from pathlib import Path

import requests
import websocket

BROWSERS = ("google-chrome", "chromium", "chromium-browser", "chrome-headless-shell")
SMALL, PHONE, COMPUTER = 320, 390, 1280
PICTURE = 6000  # the most of a page that goes into one picture
SIDEWAYS = """(() => { const width = document.documentElement.clientWidth, wide = [];
  if (document.documentElement.scrollWidth > width)
    for (const e of document.querySelectorAll('body *')) if (e.getBoundingClientRect().right > width + 1) wide.push(e.tagName + '.' + e.className);
  if (document.documentElement.scrollWidth > width && !wide.length) wide.push('some text');
  return wide.slice(0, 5); })()"""

READY = """Promise.race([new Promise((done) => setTimeout(done, 8000)), document.fonts.ready.then(() => Promise.all(
  [...document.images].map((i) => { i.loading = 'eager'; return i.decode().catch(() => 0); })))]).then(() => 0)"""  # fonts and pictures are there
SMALL_TARGETS = """(() => innerWidth >= 760 ? [] : [...document.querySelectorAll('button, a, select, input, summary')].filter((e) => {
  const r = (e.closest('label') || e).getBoundingClientRect(), style = getComputedStyle(e);  // a label is pressed for what is in it
  if (e.checkVisibility && !e.checkVisibility()) return false;  // in something that is folded up
  return e.className !== 'skip' && r.width && r.height && style.visibility !== 'hidden' && (r.height < 43.5 || r.width < 39.5);
}).map((e) => e.tagName + ' ' + (e.innerText || e.id || e.className)).slice(0, 5))()"""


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

  def show_as_is(self, url: str) -> None:
    """Without changing the size of the screen."""
    self.call("Page.navigate", url="about:blank")
    self.call("Page.navigate", url=url)

  def screen(self, path: Path) -> None:
    """What is on the screen, not the whole page."""
    path.write_bytes(base64.b64decode(self.call("Page.captureScreenshot")["data"]))

  def wait_for(self, text: str, seconds: float = 20.0) -> bool:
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
    if width < 1100:  # what is far below the window, a frame for one, isn't always drawn. On a computer the height of the window decides how large things are
      self.size(width, min(height, PICTURE))
    time.sleep(0.2)
    for i, top in enumerate(range(0, height, PICTURE)):
      clip = {"x": 0, "y": top, "width": width, "height": min(PICTURE, height - top), "scale": 1}
      data = self.call("Page.captureScreenshot", captureBeyondViewport=True, clip=clip)["data"]
      (path.with_stem(f"{path.stem}_part{i + 1}") if i else path).write_bytes(base64.b64decode(data))
    self.size(width)


def phone_page_faults(page: Page) -> Generator[str]:
  """What a finger and a bad connection meet on the phone page, which is open with a destination, a favorite and recent places. It asks the 3X
  every 2 s: a button that is made again in that moment loses the tap that is on it, and questions without an answer must not pile up."""
  page.run("window.kept = [...document.querySelectorAll('#favorites button, #recents button')]")
  time.sleep(4.5)
  if not page.run("kept.length > 1 && kept.every((b) => b.isConnected)"):
    yield "the phone page makes Home, Work and the recent places again while a finger may be on them"
  page.run("""(() => { const ask = window.fetch; window.open_ = 0; window.most = 0; window.answers = false;
    window.fetch = (path, options = {}) => answers ? ask(path, options) : new Promise((_, no) => {
      most = Math.max(most, ++open_);
      options.signal?.addEventListener('abort', () => { open_--; no(new Error('aborted')); }); }); })()""")
  said = page.wait_for("Can't reach the device", 14)
  if (most := page.run("most")) > 1:
    yield f"the phone page has {most} questions open when nothing answers"
  if not said:
    yield "the phone page doesn't say that the device can't be reached"
  page.run("answers = true")
  end = time.monotonic() + 14
  while not page.run("document.getElementById('error').hidden") and time.monotonic() < end:
    time.sleep(0.2)
  if not page.run("document.getElementById('error').hidden"):
    yield "the phone page doesn't find the device again"
  # an answer from before the tap arrives after the tap's own
  page.run("""(() => { const ask = window.fetch; window.late = 0;
    window.fetch = async (path, options = {}) => { const answer = await ask(path, options);
      if (path === '/api/status') { late++; await new Promise((done) => setTimeout(done, 1500)); late--; }
      return answer; }; })()""")
  end = time.monotonic() + 8
  while not page.run("late > 0") and time.monotonic() < end:
    time.sleep(0.02)
  page.run("document.getElementById('clear').click()")
  time.sleep(0.8)
  seen = [page.run("document.getElementById('actions').hidden") for _ in range(12) if not time.sleep(0.1)]
  if not all(seen):
    yield "a destination that was cleared on the phone page comes back for a moment"


@contextlib.contextmanager
def chrome(program: str, *options: str) -> Generator[int]:
  """Its debugging port."""
  with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
    process = subprocess.Popen([program, "--headless=new", "--mute-audio", "--no-sandbox", "--disable-gpu", "--hide-scrollbars", "--remote-debugging-port=0",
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
      try:
        process.wait(10)
      except subprocess.TimeoutExpired:  # on a computer with a lot to do
        process.kill()
        process.wait(30)


@contextlib.contextmanager
def running(web) -> Generator[str]:
  threading.Thread(target=web.serve_forever, daemon=True).start()
  try:
    yield f"http://127.0.0.1:{web.server_address[1]}"
  finally:
    web.shutdown()
    web.server_close()


def shoot(page: Page, out: Path, failed: list[str], name: str, url: str, text: str, width: int = PHONE, dark: bool = False, then: str = "",
          then_text: str = "", thumbs: bool = False) -> None:
  """A picture of a page that says text. An empty url: what is there already. then: a script to run on it first, after which it says then_text. thumbs:
  what can be pressed has to be large enough for one."""
  if url:
    page.show(url, width, dark)
  else:
    page.size(width)
  problems = [] if page.wait_for(text) else [f"doesn't say {text!r}"]
  if then:
    page.run(then)
    if not page.wait_for(then_text):
      problems.append(f"doesn't say {then_text!r}")
  page.run(READY)
  if wide := page.run(SIDEWAYS):
    problems.append(f"scrolls sideways: {', '.join(wide)}")
  if thumbs and (small := page.run(SMALL_TARGETS)):
    problems.append(f"too small to press: {', '.join(small)}")
  problems += [f"script error: {error}" for error in page.errors]
  page.errors.clear()
  page.picture(out / f"{name}_{width}{'_dark' if dark else ''}.png")
  failed.extend(f"{name} at {width}: {problem}" for problem in problems)


def find_browser() -> str | None:
  return os.environ.get("CHROME") or next(filter(None, map(shutil.which, BROWSERS)), None)
