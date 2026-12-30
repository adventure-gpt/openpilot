#!/usr/bin/env python3
# ruff: noqa: E501
"""What the other walks leave out.  python extras_walk.py OUT ENGINE SCREENS PARTS...      needs serve.py and serve_agents.py

  empty      every page of a WhiskersCloud without drives (its own server, 9445)
  passkeys   adding, naming, using and removing a passkey there, with a made-up authenticator (Chrome only), a changed password, and too many tries
  agents_passkeys   the same on the agents page
  names      a drive whose name is as long as the page allows, on its page and in the editor
  measured   axe-core over every page: contrast, names, roles. AXE=path of axe.min.js
"""
import json
import os
import sys
import time
from pathlib import Path

from cloud_walk import FILM, LONG, OWNER, PASSWORD, Walk
from kit import SCREENS, Notes, held, launch, passkeys
from playwright.sync_api import sync_playwright

RULES = """axe.run(document, {runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa', 'best-practice']}).then((r) => r.violations.map((v) => [v.id, v.impact, v.nodes.length,
  v.nodes.slice(0, 3).map((n) => [n.target.join(' ').slice(0, 80), (n.any[0]?.message || n.failureSummary || '').slice(0, 170)])]))"""


class Extras(Walk):
  def sign_in_here(self, password: str = PASSWORD) -> None:
    self.go("login", "#submit:enabled")
    self.page.fill("#name", OWNER)
    self.page.fill("#password", password)
    self.page.click("#submit")
    self.page.wait_for_url(lambda url: "login" not in url)  # not a heading: the sign-in page has one too
    self.page.wait_for_timeout(1200)

  def answer(self, text: str, typed: str | None = None) -> None:
    box = self.page.locator("dialog[open]")
    if typed is not None:
      box.locator("input").first.fill(typed)
    box.get_by_role("button", name=text, exact=True).click()

  def empty(self) -> None:
    self.site = "https://localhost:9445"
    self.sign_in_here()
    for name in ("", "archive", "links", "formats", "edit", "status", "account"):
      self.step(f"empty-{name or 'drives'}", lambda name=name: (self.go(f"#/{name}", more=1.5), self.both(f"empty-{name or 'drives'}")))

  def passkeys(self, prefix: str = "", site: str = "https://localhost:9445", home: str = "#/account") -> None:
    page, look = self.page, self.look
    self.site = site
    passkeys(page)
    self.sign_in_here()
    self.go(home, "text=Add a passkey", 1.0)
    look.take(prefix + "passkey-none")
    self.press("Add a passkey")
    page.wait_for_selector("text=Remove")
    page.wait_for_timeout(500)
    look.take(prefix + "passkey-added")
    self.press("Add a passkey")
    page.wait_for_timeout(1500)
    look.take(prefix + "passkey-twice")
    if page.get_by_role("button", name="Rename").count():
      new = "The phone in my left pocket, not the old one with the cracked screen"
      self.press("Rename")
      page.wait_for_selector("dialog[open], #keys input")  # WhiskersCloud asks in a dialog, the agents page in the row
      look.take(prefix + "passkey-rename")
      if page.locator("#keys input").count():
        page.fill("#keys input", new)
        self.press("Save")
      else:
        page.locator("dialog[open] input").press_sequentially(new)  # a finger types; fill() ignores the most it takes
        look.take(prefix + "passkey-rename-full")
        self.answer("Save")
      page.wait_for_timeout(900)
      look.take(prefix + "passkey-long-name")
    self.press("Sign out")
    page.wait_for_selector("#submit:enabled")
    look.take(prefix + "passkey-sign-in-offered")
    page.get_by_role("button", name="Sign in with a passkey").click()
    page.wait_for_url(lambda url: "login" not in url)
    page.wait_for_timeout(1500)
    look.take(prefix + "passkey-signed-in")
    self.go(home, "text=Remove", 1.0)
    self.press("Remove")
    page.wait_for_timeout(900)
    look.take(prefix + "passkey-remove")
    if page.locator("dialog[open]").count():
      self.answer("Remove it")
    elif page.get_by_role("button", name="Keep").count():
      self.press("Remove")
    page.wait_for_timeout(1500)
    look.take(prefix + "passkey-removed")

  def names(self) -> None:
    self.sign_in_here()
    for name, where in (("drive", f"#/drive/{LONG}"), ("editor", f"#/edit/cloud/{LONG}")):
      self.go(where, "main h1", 1.8)
      self.look.take(f"long-name-{name}")
      print(self.look.screen.name, name, self.page.evaluate("""() => { const h = document.querySelector('main h1'), r = h.getBoundingClientRect(), page = document.scrollingElement;
        const buttons = [...document.querySelectorAll('.crumbs a, .crumbs button')].map((b) => b.getBoundingClientRect()).filter((b) => b.width);
        return {heading: [r.left, r.right, r.height].map(Math.round), page: [page.scrollWidth, innerWidth], cut: h.scrollWidth > h.clientWidth || h.scrollHeight > h.clientHeight + 2, title: h.title.length,
          buttons_end: Math.round(Math.max(0, ...buttons.map((b) => b.right)))}; }"""), flush=True)

  def agents_passkeys(self) -> None:
    self.passkeys("agents-", "https://localhost:9545", "account")

  def measured(self) -> None:
    page, code = self.page, Path(os.environ["AXE"]).read_text(encoding="utf-8")
    places = [("login", f"{self.site}/login")]
    places += [(n or "drives", f"{self.site}/#/{n}") for n in ("", f"drive/{FILM}", "archive", "links", "formats", "formats/new", f"edit/cloud/{FILM}", "status", "account")]
    signed_in = False
    for name, address in places:
      if name != "login" and not signed_in:
        self.sign_in_here()
        signed_in = True
      page.goto("about:blank")
      page.goto(address, wait_until="commit")
      page.wait_for_selector("main h1, main h2, #submit")
      page.wait_for_timeout(1800)
      if (name == "login") != bool(page.locator("#submit").count()):
        raise RuntimeError(f"{name} shows another page: {page.url}")
      page.evaluate(code)
      found = page.evaluate(RULES)
      heading = page.evaluate("[...document.querySelectorAll('h1, h2')].map((h) => h.textContent.trim()).filter(Boolean).slice(0, 2).join(' / ')")
      self.look.notes.looked.append({"state": f"axe-{name}", "engine": self.engine, "screen": self.look.screen.name, "url": page.url, "heading": heading, "axe": found, "found": [], "said": []})
      print(self.look.screen.name, name, f"[{heading[:50]}]", json.dumps(found, ensure_ascii=False)[:900], flush=True)


def main() -> int:
  out, engine, screens, wanted = Path(sys.argv[1]), sys.argv[2], sys.argv[3].split(","), sys.argv[4:]
  notes, begin = Notes(out, "extras"), time.monotonic()
  with sync_playwright() as play:
    browser = launch(play, engine)
    for name in screens:
      for part in wanted:
        with held(browser, engine, SCREENS[name], notes) as look:
          walk = Extras(look, engine)
          walk.step(part, getattr(walk, part))
          for trouble in walk.trouble:
            print(engine, name, "NOT REACHED", trouble)
    browser.close()
  notes.site = f"extras-{engine}-{'-'.join(screens)}-{'-'.join(wanted)}"
  notes.save()
  print(f"{engine} {screens} {wanted}: {len(notes.looked)} looks in {time.monotonic() - begin:.0f} s")
  return 0


if __name__ == "__main__":
  sys.exit(main())
