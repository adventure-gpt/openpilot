# ruff: noqa: E501
"""Browsers, screens and notes for looking at every dashboard. Pictures and notes go to a folder outside of the repository: real ones show where somebody was."""
from __future__ import annotations

import contextlib
import ctypes
import json
import os
import re
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from playwright.sync_api import Browser, BrowserContext, Page, Playwright
from playwright.sync_api import Error as BrowserError

HERE = Path(__file__).parent
AUDIT = (HERE / "audit.js").read_text(encoding="utf-8").split("\n", 2)[2]
HOST = "whiskers-cloud.example"
SAFARI = "Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Mobile/15E148 Safari/604.1"


@dataclass(frozen=True)
class Screen:
  name: str
  width: int
  height: int
  touch: bool = True
  top: int = 0  # what the clock and the island take, in an app on the Home Screen
  bottom: int = 0  # the home bar
  side: int = 0  # the island, held sideways
  app: bool = False


SCREENS = {s.name: s for s in (
  Screen("320", 320, 568), Screen("375", 375, 667), Screen("390", 390, 844), Screen("414", 414, 896), Screen("430", 430, 932),
  Screen("app393", 393, 852, top=59, bottom=34, app=True), Screen("app375", 375, 667, top=20, app=True),
  Screen("land844", 844, 390), Screen("appland852", 852, 393, bottom=21, side=59, app=True), Screen("appland812", 812, 375, bottom=21, side=50, app=True),
  Screen("768", 768, 1024), Screen("1100", 1100, 720, touch=False), Screen("1280", 1280, 720, touch=False), Screen("1440", 1440, 900, touch=False), Screen("1920", 1920, 969, touch=False))}
PHONES, DESKS = ("320", "375", "390", "414", "430"), ("1280", "1440")


@dataclass
class Notes:
  """Everything that was looked at, and what was wrong with it."""
  out: Path
  site: str
  looked: list = field(default_factory=list)
  events: list = field(default_factory=list)

  def save(self) -> None:
    (self.out / f"notes-{self.site}.json").write_text(json.dumps(self.looked, indent=1, ensure_ascii=False), encoding="utf-8")


class Memory(ctypes.Structure):
  _fields_ = [("size", ctypes.c_ulong), ("load", ctypes.c_ulong), *((name, ctypes.c_ulonglong) for name in ("all", "free", "page_all", "page_free", "own", "own_free", "more"))]


def free_memory() -> int:
  """In megabytes."""
  if os.name == "nt":
    state = Memory(size=ctypes.sizeof(Memory))
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state))  # type: ignore[attr-defined]
    return state.free >> 20
  return int(re.search(r"MemAvailable: +(\d+)", Path("/proc/meminfo").read_text())[1]) >> 10  # type: ignore[index]


def wait_for_room(megabytes: int = 1400, seconds: float = 60) -> None:
  """A page that crashes because the computer is out of memory looks like a fault of the page, so a browser starts only when there is room."""
  end = time.monotonic() + seconds
  while (free := free_memory()) < megabytes:
    if time.monotonic() > end:
      raise SystemExit(f"only {free} MB of memory is free: nothing was tested")
    time.sleep(3)


def launch(play: Playwright, engine: str, port: int = 9443) -> Browser:
  wait_for_room()
  if engine == "webkit":
    return play.webkit.launch()
  options = {"channel": "chrome" if os.name == "nt" else "chromium"}  # the same engine, where Chrome itself isn't installed
  return play.chromium.launch(args=["--ignore-certificate-errors", f"--host-resolver-rules=MAP {HOST}:443 127.0.0.1:{port}", "--disable-gpu",
                                    "--autoplay-policy=no-user-gesture-required"], **options)


def hold(browser: Browser, engine: str, screen: Screen, signed_in: dict | None = None, **more) -> tuple[BrowserContext, Page]:
  """A device of this size in the hand, with nothing kept on it."""
  look = {"viewport": {"width": screen.width, "height": screen.height}, "device_scale_factor": 2 if screen.touch else 1, "ignore_https_errors": True,
          "is_mobile": screen.touch, "has_touch": screen.touch, "color_scheme": "dark", "locale": "en-US", "timezone_id": "America/New_York", **more}
  if screen.touch and engine == "webkit":
    look["user_agent"] = SAFARI
  context = browser.new_context(**look, **({"storage_state": signed_in} if signed_in else {}))
  context.set_default_timeout(20000)
  if screen.app:
    context.add_init_script("Object.defineProperty(navigator, 'standalone', {value: true})")
  page = context.new_page()
  if engine != "webkit":
    chrome = context.new_cdp_session(page)
    page.cdp = chrome  # type: ignore[attr-defined]
    if screen.app:
      insets = {"top": screen.top, "topMax": screen.top, "bottom": screen.bottom, "bottomMax": screen.bottom, "left": screen.side, "leftMax": screen.side,
                "right": screen.side, "rightMax": screen.side}
      chrome.send("Emulation.setSafeAreaInsetsOverride", {"insets": insets})
      chrome.send("Emulation.setEmulatedMedia", {"features": [{"name": "display-mode", "value": "standalone"}, {"name": "prefers-color-scheme", "value": "dark"}]})
  return context, page


def passkeys(page: Page) -> None:
  page.cdp.send("WebAuthn.enable")
  page.cdp.send("WebAuthn.addVirtualAuthenticator", {"options": {"protocol": "ctap2", "transport": "internal", "hasResidentKey": True, "hasUserVerification": True,
                                                                 "isUserVerified": True, "automaticPresenceSimulation": True}})


class Look:
  """One page on one screen: writes down what the console and the network said, takes pictures, measures."""

  def __init__(self, notes: Notes, page: Page, engine: str, screen: Screen, expected: tuple[str, ...] = ()):
    self.notes, self.page, self.engine, self.screen, self.expected = notes, page, engine, screen, expected
    self.said: list[str] = []
    page.on("pageerror", lambda e: self.said.append(f"script error: {e}"))
    page.on("console", lambda m: self.said.append(f"console {m.type}: {m.text[:200]}") if m.type in ("error", "warning") else None)
    page.on("requestfailed", lambda r: self.said.append(f"request failed: {self.clean(r.url)} {r.failure}") if "ERR_ABORTED" not in str(r.failure) and "ancel" not in str(r.failure) else None)
    page.on("response", lambda r: self.said.append(f"answer {r.status}: {self.clean(r.url)}") if r.status >= 400 else None)

  @staticmethod
  def clean(url: str) -> str:
    return re.sub(r"[?].*|/s/[\w-]{22}", "", url)[-90:]

  def take(self, name: str, whole: bool = False, audit: bool = True, wait: float = 0.35, **more) -> list[dict]:
    page = self.page
    with contextlib.suppress(BrowserError):
      page.evaluate("Promise.race([new Promise((done) => setTimeout(done, 3000)), document.fonts.ready])")
    time.sleep(wait)
    folder = self.notes.out / "shots" / self.notes.site
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}__{self.engine}_{self.screen.name}.png"
    page.screenshot(path=str(path), full_page=whole, scale="css" if self.screen.width >= 1000 else "device")
    found = page.evaluate(AUDIT, {"touch": self.screen.touch, "top": self.screen.top, "bottom": self.screen.bottom}) if audit else []
    said, self.said = [s for s in self.said if not any(re.search(e, s) for e in self.expected)], []
    entry = {"state": name, "engine": self.engine, "screen": self.screen.name, "size": f"{self.screen.width}x{self.screen.height}", "url": self.clean(page.url),
             "picture": str(path.relative_to(self.notes.out)).replace("\\", "/"), "found": found, "said": said, **more}
    self.notes.looked.append(entry)
    return found

  def scroll_end(self) -> None:
    self.page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
    time.sleep(0.2)


def until(page: Page, script: str, seconds: float = 20.0) -> None:
  """Playwright's own way needs eval, which these pages rightly forbid."""
  end = time.monotonic() + seconds
  while not page.evaluate(script):
    if time.monotonic() > end:
      raise TimeoutError(f"never so: {script[:120]}")
    time.sleep(0.1)


def tab_through(page: Page, most: int = 60) -> list[dict]:
  """What the Tab key reaches, in order, and whether an eye sees where it is."""
  steps: list[dict] = []
  page.evaluate("document.activeElement?.blur(); window.scrollTo(0, 0)")
  for _ in range(most):
    page.keyboard.press("Tab")
    step = page.evaluate("""() => { const e = document.activeElement; if (!e || e === document.body) return null;
      const s = getComputedStyle(e), r = e.getBoundingClientRect(), ring = (parseFloat(s.outlineWidth) > 0 && s.outlineStyle !== 'none') || s.boxShadow !== 'none';
      e.dataset.seen = (Number(e.dataset.seen) || 0) + 1;
      return {what: e.tagName.toLowerCase() + ' ' + (e.getAttribute('aria-label') || e.innerText || e.id || '').trim().replace(/\\s+/g, ' ').slice(0, 40), ring, again: Number(e.dataset.seen) > 1,
        inside: r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth, wide: Math.round(r.width), high: Math.round(r.height)}; }""")
    if step is None or step["again"]:
      break
    steps.append(step)
  return steps


@contextlib.contextmanager
def held(browser: Browser, engine: str, screen: Screen, notes: Notes, signed_in: dict | None = None, expected: tuple[str, ...] = (), **more) -> Iterator[Look]:
  context, page = hold(browser, engine, screen, signed_in, **more)
  look = Look(notes, page, engine, screen, expected)
  try:
    yield look
  finally:
    context.close()
