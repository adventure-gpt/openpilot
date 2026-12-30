#!/usr/bin/env python3
# ruff: noqa: E501
"""The agents page in every state, on phones and computers.  python agents_walk.py OUT ENGINE SCREEN[,SCREEN...] [PART...]   serve_agents.py has to be running.
What it shows is private: OUT is a folder outside of the repository."""
from __future__ import annotations

import sys
import time
import urllib.request
from pathlib import Path

from cloud_walk import Walk
from kit import SCREENS, Notes, held, launch, tab_through, until
from playwright.sync_api import sync_playwright

OWNER, PASSWORD = "someone.with.a.long.name@example.com", "correct horse battery"  # serve_agents.py's made-up account
ROWS = "document.querySelectorAll('.row').length > 0"


def control(path: str) -> None:
  urllib.request.urlopen(f"http://127.0.0.1:9540/{path}", timeout=20).read()


class AgentsWalk(Walk):
  def __init__(self, look, engine):
    super().__init__(look, engine)
    self.site = "https://localhost:9545"

  def login(self) -> None:
    page, look = self.page, self.look
    self.go("login", "#submit:enabled")
    self.both("login")
    if not self.phone:
      look.notes.looked[-1]["tab"] = tab_through(page)
    page.fill("#name", OWNER)
    page.fill("#password", "x" * 60)
    page.click("#reveal")
    page.click("#submit")
    page.wait_for_selector("#problem:not(:empty)")
    look.take("login-wrong")
    page.context.set_offline(True)
    page.click("#submit")
    page.wait_for_timeout(1200)
    look.take("login-offline")
    page.context.set_offline(False)
    self.sign_in()

  def sign_in(self) -> None:
    self.go("login", "#submit:enabled")
    self.page.fill("#name", OWNER)
    self.page.fill("#password", PASSWORD)
    self.page.click("#submit")
    self.page.wait_for_selector(".row", timeout=60000)

  def sessions(self) -> None:
    page, look = self.page, self.look
    self.go("", "main", 0.2)
    look.take("sessions-loading")
    page.wait_for_selector(".row", timeout=60000)
    page.wait_for_timeout(600)
    self.both("sessions")
    if not self.phone:
      look.notes.looked[-1]["tab"] = tab_through(page, 60)
    page.fill("#search input", "zzzz nothing has this")
    page.wait_for_timeout(500)
    look.take("sessions-no-match")
    page.fill("#search input", "")
    page.evaluate("document.querySelector('#list').scrollTo(0, 1e6); window.scrollTo(0, 1e6)")
    page.wait_for_timeout(300)
    look.take("sessions-end")

  def chat(self) -> None:
    page, look = self.page, self.look
    self.go("", ".row", 0.6)
    names = page.evaluate("[...document.querySelectorAll('.row')].map((r) => r.getAttribute('href'))")
    for i, address in enumerate(names[:3]):
      page.evaluate(f"location.hash = {address[1:]!r}")
      page.wait_for_selector("#detail h2, #detail h1, #chat", timeout=30000)
      page.wait_for_timeout(1800)
      look.take(f"chat-{i + 1}")
      page.evaluate("(document.querySelector('#chat') || document.scrollingElement).scrollTo(0, 0); window.scrollTo(0, 0)")
      page.wait_for_timeout(500)
      look.take(f"chat-{i + 1}-top")
      high = page.evaluate("(() => { const c = document.querySelector('#detail .scroll'); return c ? Math.round(Math.min(innerHeight, c.getBoundingClientRect().bottom) - c.getBoundingClientRect().top) : 0; })()")
      print(f"{self.engine} {look.screen.name} chat {i + 1}: {high} of {look.screen.height} px to read")
      more = page.locator("#more")
      if more.count() and more.is_visible():
        more.click()
        page.wait_for_timeout(400)
        look.take(f"chat-{i + 1}-more")
        more.click()
    page.evaluate("location.hash = '#/sessions/session/there-is-no-such'")
    page.wait_for_timeout(1500)
    look.take("chat-gone")

  def others(self) -> None:
    page, look = self.page, self.look
    for name in ("branches", "tests", "plans"):
      self.go(f"#/{name}", "main", 2.5)
      self.both(name)
      row = page.locator("#list .row").first
      if row.count():
        row.click()
        page.wait_for_timeout(1800)
        look.take(f"{name}-one")

  def search(self) -> None:
    page, look = self.page, self.look
    self.go("", ".row", 0.6)
    page.fill("#search input", "safe area")
    page.keyboard.press("Enter")
    page.wait_for_timeout(400)
    look.take("search-going")
    until(page, "!document.querySelector('#list .skeleton')", 60)
    page.wait_for_timeout(700)
    look.take("search")
    self.go("#/search=qqqqzzzz%20nothing", "main", 1)
    until(page, "!document.querySelector('#list .skeleton')", 60)
    look.take("search-nothing")

  def account(self) -> None:
    self.go("account", "h1", 1.2)
    self.both("account")

  def away(self) -> None:
    """The PC is off: for everybody, so this runs alone."""
    page, look = self.page, self.look
    self.go("", ".row", 2)
    control("down")
    try:
      page.wait_for_timeout(9000)
      look.take("pc-off")
      if self.engine != "webkit":
        page.reload(wait_until="commit")
        page.wait_for_timeout(9000)
        look.take("pc-off-reopened")
    finally:
      control("up")
    page.wait_for_timeout(9000)
    look.take("pc-on-again")

  def busy(self) -> None:
    """The PC is there, but has no time: the last list, and no chat. Alone as well."""
    page, look = self.page, self.look
    self.go("", ".row", 2)
    first = page.locator(".row").first.get_attribute("href")
    control("busy")
    try:
      page.wait_for_timeout(9000)
      look.take("busy")
      page.evaluate(f"location.hash = {(first or '#')[1:]!r}")
      page.wait_for_timeout(4000)
      look.take("busy-chat")
    finally:
      control("up")
    page.wait_for_timeout(9000)
    look.take("busy-no-more")


  def raw(self) -> None:
    """Whether anything that programs write to each other is on the page: in the list, and in whole chats with every step unfolded."""
    page, look = self.page, self.look
    self.go("", ".row", 1)
    find = r"(() => { const t = document.querySelector('main').innerText; return (t.match(/<\/?(?:task|cross|system|command|local|tool)[^\n]{0,60}|\{\"[^\n]{0,60}/g) || []).slice(0, 6); })()"
    print("raw, list:", page.evaluate(find))
    for address in page.evaluate("[...document.querySelectorAll('.row')].map((r) => r.getAttribute('href'))")[:3]:
      page.evaluate(f"location.hash = {address[1:]!r}")
      page.wait_for_selector("#chat", timeout=30000)
      page.wait_for_timeout(1500)
      page.evaluate("document.querySelectorAll('#chat details').forEach((d) => { d.open = true; })")
      page.wait_for_timeout(500)
      print("raw, chat:", page.evaluate(find), "|", page.evaluate("document.querySelector('#chat').innerText.split('\\n').filter((x) => /another-session|Walk the page|TaskUpdate|SendMessage|fix is pushed/.test(x)).map((x) => x.slice(0, 110))"))
      look.take("raw-" + str(abs(hash(address)) % 1000))


PARTS = ("login", "sessions", "chat", "others", "search", "account")


def main() -> int:
  out, engine, screens, wanted = Path(sys.argv[1]), sys.argv[2], sys.argv[3].split(","), sys.argv[4:] or PARTS
  notes = Notes(out, "agents")
  begin = time.monotonic()
  with sync_playwright() as play:
    browser = launch(play, engine)
    for name in screens:
      with held(browser, engine, SCREENS[name], notes) as look:
        walk = AgentsWalk(look, engine)
        if "login" not in wanted:
          walk.sign_in()
          look.said.clear()
        for part in wanted:
          walk.step(part, getattr(walk, part))
        for trouble in walk.trouble:
          print(engine, name, "NOT REACHED", trouble)
    browser.close()
  notes.site = f"agents-{engine}-{'-'.join(screens)}-{'-'.join(wanted) if len(wanted) < 4 else 'all'}"
  notes.save()
  print(f"{engine} {screens}: {len(notes.looked)} pictures in {time.monotonic() - begin:.0f} s")
  return 0


if __name__ == "__main__":
  sys.exit(main())
