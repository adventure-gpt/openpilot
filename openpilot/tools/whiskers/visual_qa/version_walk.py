#!/usr/bin/env python3
# ruff: noqa: E501
"""Whether the app says that there is a newer version, and only then.  python version_walk.py OUT ENGINE SCREEN NEWEST-WEB-FOLDER [LIVE-WEB-FOLDER]

first: a first visit and another one, nothing is newer.  again: the server changes while the app is closed.  open: it changes while the app is left open and hidden for a while.
deploy: from the files that are in use now to the newest, in a browser that has the old ones. Acts on the whole server: run it alone.
"""
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from cloud_walk import FILM, MARKED, Walk, control
from kit import SCREENS, Notes, held, launch

LINE = "[...document.querySelectorAll('.bar')].filter((b) => b.innerText.includes('New version')).length"
PAGE = "document.documentElement.dataset.version || 'older than the line'"
SHELL = "caches.keys().then((all) => all.filter((n) => n.includes('shell')).map((n) => n.replace('whiskers-shell-', '')).join())"


class Version(Walk):
  wrong = 0

  def state(self) -> tuple[int, str, str]:
    return tuple(self.page.evaluate(code) for code in (LINE, PAGE, SHELL))

  def appears(self, seconds: float) -> float | None:
    since = time.monotonic()
    while time.monotonic() - since < seconds:
      if self.page.evaluate(LINE):
        return time.monotonic() - since
      self.page.wait_for_timeout(100)
    return None

  def says(self, what: str, good: bool) -> None:
    Version.wrong += not good
    print(f"{'ok   ' if good else 'WRONG'} {self.engine}: {what}; line, page, kept: {self.state()}", flush=True)

  def opened(self) -> None:
    self.page.goto("about:blank")
    self.go("", ".drive", 0)

  def reload(self, what: str) -> None:
    old = self.page.evaluate(PAGE)
    self.page.locator(".bar", has_text="New version").get_by_role("button", name="Reload").click()
    self.page.wait_for_timeout(700)
    self.page.wait_for_selector(".drive")
    self.says(what + ", after Reload: the newer page, no line within 5 s", self.appears(5) is None and self.page.evaluate(PAGE) != old)

  def first(self) -> None:
    self.sign_in()
    self.says("a first visit, no line within 8 s", self.appears(8) is None)
    self.opened()
    self.says("the second visit, no line within 6 s", self.appears(6) is None)
    self.look.take("version-first")

  def again(self) -> None:
    for n in range(4 if self.look.screen.name == "390" else 1):
      self.opened()
      self.page.wait_for_timeout(1500)
      self.page.goto("about:blank")
      control("update")
      self.go("", ".drive", 0)
      after = self.appears(20)
      self.says(f"changed while closed, time {n + 1}: the line after {after and round(after, 1)} s", after is not None)
      if after is None:
        return
      if not n:
        self.look.take("version-again")
        for where, there in (("archive", ".drive"), ("status", "main h1"), ("account", "main h1"), ("links", "main h1"), (f"drive/{MARKED}", ".stage"), (f"archive/{FILM}", ".stage"), (f"edit/cloud/{FILM}", ".try"),
                             ("formats/new", ".saving"), ("", ".drive")):
          wanted = 0 if "/" in where else 1  # not beside a video, and not where something is being made
          self.page.evaluate(f"location.hash = '#/{where}'")
          self.page.wait_for_selector(there)
          self.page.wait_for_timeout(1200)
          self.says(f"at {where or 'drives'} the line is {'there' if wanted else 'not there'}", self.page.evaluate(LINE) == wanted)
          self.look.take("version-at-" + (where.split("/")[0] + ("-one" if "/" in where else "") or "drives"))
      self.reload(f"time {n + 1}")

  def slow(self) -> None:
    """A phone that is busy: the worker says its version before the page listens."""
    chrome = self.page.context.new_cdp_session(self.page)
    for times in (6, 15):
      self.opened()
      self.page.wait_for_timeout(1500)
      self.page.goto("about:blank")
      control("update")
      chrome.send("Emulation.setCPUThrottlingRate", {"rate": times})
      self.go("", ".drive", 0)
      after = self.appears(40)
      self.says(f"{times} times slower: the line after {after and round(after, 1)} s", after is not None)
      chrome.send("Emulation.setCPUThrottlingRate", {"rate": 1})
      if after is not None:
        self.reload(f"{times} times slower")

  def open(self) -> None:
    self.opened()
    self.page.wait_for_timeout(1000)
    control("update")
    print(f"      left open and in sight for 21 s, nothing was touched: line {self.appears(21) is not None}", flush=True)
    hide = "(hidden) => { Object.defineProperty(document, 'hidden', {configurable: true, get: () => hidden}); Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => hidden ? 'hidden' : 'visible'}); document.dispatchEvent(new Event('visibilitychange')); }"
    self.page.evaluate(hide, True)
    self.page.wait_for_timeout(1000)
    self.page.evaluate(hide, False)
    after = self.appears(20)
    self.says(f"left open, hidden and shown again: the line after {after and round(after, 1)} s", after is not None)
    self.look.take("version-left-open")
    if after is not None:
      self.reload("left open")

  def deploy(self, newest: str, live: str) -> None:
    control("pages?path=" + live)
    self.sign_in()
    for _ in range(2):
      self.opened()
      self.page.wait_for_timeout(1500)
    self.says("the version that is in use now", self.state()[1] == "older than the line")
    self.page.goto("about:blank")
    control("pages?path=" + newest)
    self.go("", ".drive", 0)
    kept, since = self.state()[2], time.monotonic()
    while self.state()[2] == kept and time.monotonic() - since < 60:
      self.page.wait_for_timeout(200)
    print(f"      the first opening after the deploy shows {self.state()[1]!r}, the newest files are kept after {time.monotonic() - since:.1f} s", flush=True)
    self.opened()
    self.says("the second opening: the newest page, no line within 6 s", self.appears(6) is None and self.state()[1] != "older than the line")
    self.look.take("version-deployed")
    self.page.goto("about:blank")
    control("update")
    self.go("", ".drive", 0)
    after = self.appears(20)
    self.says(f"the update after that: the line after {after and round(after, 1)} s", after is not None)
    if after is not None:
      self.reload("the update after that")


def main() -> int:
  out, engine, screen, newest, live = sys.argv[1], sys.argv[2], SCREENS[sys.argv[3]], sys.argv[4], sys.argv[5:]
  notes = Notes(Path(out), "cloud")
  with sync_playwright() as play:
    browser = launch(play, engine)
    control("pages?path=" + newest)
    with held(browser, engine, screen, notes) as look:
      walk = Version(look, engine)
      walk.first()
      walk.again()
      if screen.name == "390":
        walk.open()
        if engine == "chrome":
          walk.slow()
    if live:
      with held(browser, engine, screen, notes) as look:
        Version(look, engine).deploy(newest, live[0])
    browser.close()
  notes.site = f"cloud-{engine}-{screen.name}-version"  # the pictures are with the others, the notes have their own file
  notes.save()
  print(engine, "WRONG:" if Version.wrong else "all right,", Version.wrong, "wrong")
  return 1 if Version.wrong else 0


if __name__ == "__main__":
  sys.exit(main())
