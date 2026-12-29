#!/usr/bin/env python3
# ruff: noqa: E501
"""Goes through every state of WhiskersCloud on one browser and screen after the other: takes a picture of each, measures it, and writes down what the console said.

  python cloud_walk.py OUT ENGINE SCREEN[,SCREEN...] [PART...]      engine: chrome or webkit. serve.py has to be running
"""
from __future__ import annotations

import sys
import time
import urllib.request
from pathlib import Path

from kit import HOST, PHONES, SCREENS, Look, Notes, held, launch, tab_through, until
from playwright.sync_api import sync_playwright

OWNER, PASSWORD = "someone.with.a.long.name@example.com", "correct horse battery"  # serve.py's made-up account
MARKED, FILM, LONG = "0000000a--bbbbbbbbbb", "0000000b--dddddddddd", "0000000c--cccccccccc"
GONE = "00000099--cccccccccc"


def control(path: str) -> str:
  return urllib.request.urlopen(f"http://127.0.0.1:9440/{path}", timeout=20).read().decode()


class Walk:
  def __init__(self, look: Look, engine: str):
    self.look, self.page, self.engine = look, look.page, engine
    self.site = f"https://{HOST}" if engine != "webkit" else "https://localhost:9444"
    self.phone = look.screen.touch
    self.trouble: list[str] = []

  def go(self, where: str, wait_for: str = "main h1, main h2", more: float = 0.6) -> None:
    self.page.goto("about:blank")
    self.page.goto(f"{self.site}/{where}", wait_until="commit")
    self.page.wait_for_selector(wait_for)
    self.page.wait_for_timeout(int(more * 1000))

  def step(self, name: str, act) -> None:
    """One state that can't be reached is written down, and the others still get their picture."""
    try:
      act()
    except Exception as e:
      self.trouble.append(f"{name}: {str(e).splitlines()[0][:200]}")
      try:
        self.look.take(f"{name}-NOT-REACHED", trouble=str(e).splitlines()[0][:200])
      except Exception as no_picture:
        self.trouble.append(f"{name}: no picture either, {str(no_picture).splitlines()[0][:100]}")

  def press(self, text: str, inside: str = "main", exact: bool = True) -> None:
    button = self.page.locator(inside).get_by_role("button", name=text, exact=exact).first
    if self.phone:  # as a finger does: up to where nothing lies over it. The middle of the screen can be under a picture that stays in place
      button.evaluate("""(b) => { for (const at of [0.5, 0.68, 0.6, 0.75, 0.4, 0.3]) { b.scrollIntoView({block: 'start', behavior: 'instant'}); scrollBy({top: b.getBoundingClientRect().top - innerHeight * at, behavior: 'instant'});
        const r = b.getBoundingClientRect(), on = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2); if (b.contains(on)) return; } }""")
    button.click()

  def both(self, name: str) -> None:
    """The first screen, and the whole page."""
    self.look.take(name)
    self.look.take(name + "-whole", whole=True, audit=False)

  # *** signing in ***

  def login(self) -> None:
    page, look = self.page, self.look
    self.go("login", "#submit:enabled")
    self.both("login")
    if not self.phone:
      look.notes.looked[-1]["tab"] = tab_through(page)
    page.fill("#name", OWNER)
    page.fill("#password", "x" * 60)
    self.page.click("#reveal")
    look.take("login-long-password-shown")
    page.click("#submit")
    page.wait_for_selector("#problem:not(:empty)")
    look.take("login-wrong")
    page.evaluate("document.getElementById('problem').textContent = ''")
    page.context.set_offline(True)
    page.click("#submit")
    page.wait_for_selector("#problem:not(:empty)")
    look.take("login-offline")
    page.context.set_offline(False)
    self.sign_in()

  def sign_in(self) -> None:
    self.go("login", "#submit:enabled")
    self.page.fill("#name", OWNER)
    self.page.fill("#password", PASSWORD)
    self.page.click("#submit")
    self.page.wait_for_selector(".drive")

  # *** the drives ***

  def drives(self) -> None:
    page, look = self.page, self.look
    self.go("", ".drive")
    self.both("drives")
    if not self.phone:
      look.notes.looked[-1]["tab"] = tab_through(page, 80)
    else:
      look.scroll_end()
      look.take("drives-end")
    search = page.locator("input[type=search]").first
    search.fill("hard braking")
    look.take("drives-search")
    search.fill("nothing like this at all, whatever it may be called")
    look.take("drives-no-match")
    search.fill("")
    self.press("Kept")
    look.take("drives-kept")
    self.press("All")
    page.evaluate("document.querySelectorAll('details').forEach((d) => { d.open = true; })")
    if not self.phone:
      page.click("[data-view=list]")
      look.take("drives-list")
      page.click("[data-view=cards]")

  def slow(self) -> None:
    control("slow?path=/api/drives")
    try:
      self.page.evaluate("caches.keys().then((k) => Promise.all(k.map((n) => caches.delete(n))))")
      self.page.goto("about:blank")
      self.page.goto(f"{self.site}/", wait_until="commit")
      self.page.wait_for_timeout(1500)
      self.look.take("drives-loading")
    finally:
      control("up")

  def update(self) -> None:
    """A new version while the app is known already: who is told, where, and whether Reload brings it."""
    page, look = self.page, self.look
    shells = "caches.keys().then((all) => all.filter((n) => n.includes('shell')).join())"
    said = "[...document.querySelectorAll('.bar')].filter((b) => b.innerText.includes('New version')).length"
    for _ in range(2):
      self.go("", ".drive", 1.5)
    before = page.evaluate(shells)
    control("update")
    self.go("", ".drive", 5)
    print(self.engine, look.screen.name, "drives after an update:", page.evaluate(said), before, "->", page.evaluate(shells), flush=True)
    look.take("update-drives")
    for where, wait in (("links", ".link, main h1"), ("status", "main h1"), ("account", "main h1"), ("archive", "main h1"), (f"drive/{MARKED}", ".stage"), ("formats/new", "main h1"), (f"edit/cloud/{MARKED}", "main h1"), ("", ".drive")):
      page.evaluate(f"location.hash = '#/{where}'")
      page.wait_for_selector(wait)
      page.wait_for_timeout(900)
      print("   told at", where or "drives", page.evaluate(said), flush=True)
      if where in ("status", "formats/new"):
        look.take("update-" + where.replace("/", "-"))
    if page.evaluate(said):
      page.locator(".bar", has_text="New version").get_by_role("button", name="Reload").click()
      page.wait_for_timeout(500)
      page.wait_for_selector(".drive")
      page.wait_for_timeout(2500)
      print("   after Reload:", page.evaluate(said), page.evaluate(shells), flush=True)
      look.take("update-reloaded")

  def drive(self) -> None:
    page, look = self.page, self.look
    self.go(f"#/drive/{MARKED}", ".stage", 1.5)
    self.both("drive-marked")
    if not self.phone:
      look.notes.looked[-1]["tab"] = tab_through(page, 80)
    page.evaluate("document.querySelectorAll('details').forEach((d) => { d.open = true; })")
    look.take("drive-marked-open", whole=True)
    self.go(f"#/drive/{LONG}", ".stage", 1.5)
    self.both("drive-long-name")
    self.go(f"#/drive/{FILM}", ".stage", 1.5)
    self.both("drive-film")
    page.click(".tool[aria-label=Play]")
    until(page, "[...document.querySelectorAll('video')].some((v) => v.currentTime > 0.5)")
    look.take("drive-playing")
    for layout in ("pip", "side", "grid", "single"):
      button = page.locator(f"[data-layout={layout}].tool")
      if button.count():
        button.first.click()
        if layout == "pip":
          page.evaluate("[...document.querySelectorAll('.cameras .chip')].forEach((c) => { if (c.getAttribute('aria-pressed') !== 'true') c.click(); })")
        page.wait_for_timeout(1500)
        page.evaluate("document.querySelector('.player, .stage').scrollIntoView({block: 'start'}); window.scrollBy(0, -70)")
        look.take(f"drive-cameras-{layout}")
    page.evaluate("window.scrollTo(0, 0)")

  def dialogs(self) -> None:
    page, look = self.page, self.look
    self.go(f"#/drive/{LONG}", ".stage", 1.0)
    page.click("[aria-label='Name and note']")
    look.take("dialog-name")
    page.keyboard.press("Escape")
    self.press("Save video")
    page.wait_for_selector("dialog[open]")
    look.take("dialog-save")
    page.keyboard.press("Escape")
    self.press("Delete")
    page.wait_for_selector("dialog[open]")
    look.take("dialog-delete")
    page.keyboard.press("Escape")
    if not self.phone:
      page.keyboard.press("?")
      page.wait_for_selector("dialog[open]")
      look.take("dialog-shortcuts")
      page.keyboard.press("Escape")
    self.go(f"#/drive/{GONE}")
    look.take("drive-gone")

  def status(self) -> None:
    self.go("#/status")
    self.both("status")
    self.look.scroll_end()
    self.look.take("status-end")
    self.go("#/account")
    self.both("account")

  # *** the archive ***

  def archive(self) -> None:
    page, look = self.page, self.look
    self.go("#/archive", ".drive", 1.0)
    self.both("archive")
    self.go(f"#/archive/{FILM}", ".stage", 2.0)
    self.both("archive-drive")
    page.click(".tool[aria-label=Play]")
    until(page, "[...document.querySelectorAll('video')].some((v) => v.currentTime > 0.5)")
    look.take("archive-playing")
    self.go("#/archive/00000002--aaaaaaaaaa", ".stage", 2.0)
    self.both("archive-being-copied")

  def archive_away(self) -> None:
    look = self.look
    control("pc-off")
    try:
      self.go("#/archive", "main h1", 2.5)
      self.both("archive-off")
      self.go(f"#/archive/{FILM}", "main h1", 2.5)
      self.both("archive-off-drive")
      self.go("#/status", "main h1", 1.5)
      look.take("status-pc-off", whole=True)
    finally:
      control("pc-on")

  # *** without a connection ***

  def offline(self) -> None:
    page, look = self.page, self.look
    self.go("", ".drive", 2.0)
    self.go(f"#/drive/{MARKED}", ".stage", 1.0)
    if self.engine != "webkit":
      page.evaluate("navigator.serviceWorker.ready.then(() => 0)")
      page.wait_for_timeout(1500)
    page.context.set_offline(True)
    try:
      page.evaluate("location.hash = '#/'")
      page.wait_for_timeout(1500)
      look.take("offline-drives")
      if self.engine != "webkit":
        page.reload()
        page.wait_for_selector(".drive")
        page.wait_for_timeout(1000)
        look.take("offline-reopened")
      for where, name in ((f"#/drive/{MARKED}", "offline-drive"), ("#/drive/00000003--aaaaaaaaaa", "offline-never-seen"), ("#/status", "offline-status"), ("#/account", "offline-account"),
                          ("#/links", "offline-links"), ("#/formats", "offline-formats"), (f"#/edit/cloud/{FILM}", "offline-editor")):
        page.evaluate(f"location.hash = '{where}'")
        page.wait_for_timeout(1500)
        look.take(name)
    finally:
      page.context.set_offline(False)


PARTS = ("login", "drives", "drive", "dialogs", "status", "archive", "offline")  # slow, update and archive_away change the server for everybody: run them alone


def main() -> int:
  out, engine, screens, wanted = Path(sys.argv[1]), sys.argv[2], sys.argv[3].split(","), sys.argv[4:] or PARTS
  notes = Notes(out, "cloud")
  begin = time.monotonic()
  with sync_playwright() as play:
    browser = launch(play, engine)
    for name in screens:
      with held(browser, engine, SCREENS[name], notes) as look:
        walk = Walk(look, engine)
        if "login" not in wanted:
          walk.sign_in()
          look.said.clear()
        for part in wanted:
          walk.step(part, getattr(walk, part))
        for trouble in walk.trouble:
          print(engine, name, "NOT REACHED", trouble)
    browser.close()
  notes.site = f"cloud-{engine}-{'-'.join(screens)}-{'-'.join(wanted) if len(wanted) < 4 else 'all'}"
  notes.save()
  print(f"{engine} {screens}: {len(notes.looked)} pictures in {time.monotonic() - begin:.0f} s")
  return 0


if __name__ == "__main__":
  assert PHONES
  sys.exit(main())
