#!/usr/bin/env python3
# ruff: noqa: E501
"""Links, formats and the editor of WhiskersCloud, in every state, and what somebody with a link sees.

  python share_walk.py OUT ENGINE SCREEN[,SCREEN...] [PART...]      serve.py has to be running. Each run makes links and formats of its own, and ends them
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from cloud_walk import FILM, LONG, Walk, control
from kit import SCREENS, Look, Notes, held, hold, launch, tab_through, until
from playwright.sync_api import sync_playwright

TITLE = "Averyveryverylongunbrokentitlewithoutanyspacesatallinit and then a few ordinary words"  # 80 and more: the field has to stop it
SECRET = "blue heron 42"


def look_at(page) -> str:
  return str(page.evaluate("[...document.querySelectorAll('video')].map((v) => `${v.videoWidth}x${v.videoHeight} at ${v.currentTime.toFixed(1)} s${v.paused ? ', paused' : ''}`)"))


class ShareWalk(Walk):
  links: dict[str, str] = {}

  def api(self, method: str, path: str, body=None):
    return self.page.evaluate("""async ([method, path, body]) => { const s = await (await fetch('/api/session')).json();
      const r = await fetch(path, {method, headers: {'X-Whiskers': '1', 'X-CSRF': s.csrf || ''}, body: body === null ? undefined : JSON.stringify(body)});
      return {status: r.status, answer: await r.json().catch(() => null)}; }""", [method, path, body])

  def make(self, name: str, **more) -> str:
    f = self.api("GET", "/api/formats")["answer"]["formats"]
    recipe = {k: v for k, v in f[0].items() if k in ("layout", "cameras", "width", "height", "fps", "codec", "quality", "kbps", "fit", "corner", "inset", "sound")}
    videos = more.pop("videos", None) or [{"name": f[0]["name"], "recipe": {**recipe, "start": 5, "end": 20, "muted": []}}]
    body = {"source": "cloud", "drive": FILM, "title": name, "expires": 86400, "password": "", "download": True, "videos": videos, **more}
    got = self.api("POST", "/api/shares", body)
    if got["status"] != 200:
      raise RuntimeError(f"no link: {got}")
    self.links[name] = got["answer"]["share"]["token"]
    return got["answer"]["share"]["token"]

  # *** the owner's side ***

  def links_page(self) -> None:
    page, look = self.page, self.look
    self.go("#/links", "main h1", 1.2)
    self.both("links-first")
    self.make("Merge onto the highway")
    self.make(TITLE[:80], password=SECRET, download=False, expires=0)
    self.make("", source="archive")
    page.wait_for_timeout(5000)
    self.go("#/links", ".link", 1.5)
    self.both("links")
    if not self.phone:
      look.notes.looked[-1]["tab"] = tab_through(page, 80)
    self.press("Change")
    page.wait_for_selector("dialog[open]")
    look.take("link-change")
    page.select_option("#change-secret", "new")
    page.fill("#change-password", "ab")
    page.locator("dialog").get_by_role("button", name="Save").click()
    page.wait_for_timeout(500)
    look.take("link-change-refused")
    page.keyboard.press("Escape")
    self.press("Copy link")
    page.wait_for_timeout(300)
    look.take("link-copied")
    self.press("End link")
    page.wait_for_selector("dialog[open]")
    look.take("link-end")
    page.locator("dialog").get_by_role("button", name="End link").click()
    page.wait_for_timeout(1200)
    page.evaluate("document.querySelectorAll('details').forEach((d) => { d.open = true; })")
    look.take("links-one-ended", whole=True)

  def editor(self) -> None:
    page, look = self.page, self.look
    self.go("#/edit", ".drive", 1.0)
    self.both("edit-choose")
    page.locator("input[type=search]").fill("no such drive")
    look.take("edit-choose-none")
    self.go(f"#/edit/cloud/{FILM}", ".film-line", 3.0)
    self.both("editor")
    if not self.phone:
      look.notes.looked[-1]["tab"] = tab_through(page, 90)
      page.evaluate("window.scrollTo(0, 0)")
    line = page.locator(".film-line .line").bounding_box()
    assert line
    grip = page.locator(".grip.to").bounding_box()
    assert grip
    y = grip["y"] + grip["height"] / 2
    page.mouse.move(grip["x"] + grip["width"] / 2, y)
    page.mouse.down()
    page.mouse.move(line["x"] + line["width"] * 0.45, y, steps=8)
    look.take("editor-dragging")
    page.mouse.up()
    page.mouse.click(line["x"] + line["width"] * 0.25, line["y"] + line["height"] * 0.5)
    page.locator("button[title^='Mute a part']").click()
    page.wait_for_timeout(800)
    look.take("editor-muted")
    page.locator("main").get_by_role("button", name="All cameras").first.click()
    page.wait_for_timeout(2000)
    look.take("editor-all-cameras", whole=True)
    page.locator("main").get_by_role("button", name="Upright for phones").first.click()
    page.wait_for_timeout(2000)
    look.take("editor-upright")
    page.evaluate("document.querySelectorAll('details').forEach((d) => { d.open = true; })")
    look.take("editor-open", whole=True)
    self.press("Result")
    page.wait_for_timeout(400)
    look.take("editor-result-making")
    until(page, "document.querySelector('.progress')?.innerText.includes('exactly')", 60)
    look.take("editor-result")
    self.press("Edit")
    page.locator("main").get_by_role("button", name="Stacked").first.click()
    page.locator("main").get_by_role("button", name="Small on large").first.click()
    page.wait_for_timeout(600)
    self.press("Save as a format")
    page.wait_for_selector("dialog[open]")
    look.take("editor-save-format")
    page.keyboard.press("Escape")

  def editor_long(self) -> None:
    self.go(f"#/edit/cloud/{LONG}", ".film-line", 3.0)
    self.both("editor-long-drive")

  def make_link(self) -> None:
    page, look = self.page, self.look
    self.go(f"#/edit/cloud/{FILM}", ".film-line", 2.0)
    page.fill("#link-title", TITLE)
    page.fill("#link-password", "ab")
    page.locator("#link-title").scroll_into_view_if_needed()
    self.press("Create link")
    page.wait_for_timeout(900)
    look.take("create-refused")
    page.fill("#link-password", SECRET)
    self.press("Create link")
    page.wait_for_selector("dialog.ready", timeout=30000)
    look.take("create-ready")
    page.locator("dialog").get_by_role("button", name="Done").click()
    page.wait_for_selector(".link")

  def formats(self) -> None:
    page, look = self.page, self.look
    self.go("#/formats", ".format", 1.0)
    self.both("formats")
    if not self.phone:
      look.notes.looked[-1]["tab"] = tab_through(page, 80)
    self.go("#/formats/new", "#format-name", 3.5)
    self.both("format-new")
    self.press("Save format")
    page.wait_for_timeout(700)
    look.take("format-no-name")
    name = f"{self.engine} {look.screen.name} " + "W" * 40
    page.fill("#format-name", name)
    self.press("Small on large")
    self.press("Upright, 9:16")
    page.wait_for_timeout(4000)
    look.take("format-upright", whole=True)
    self.press("Side by side")
    self.press("Two side by side")
    self.press("HEVC")
    page.wait_for_timeout(5000)
    look.take("format-hevc", whole=True)
    self.press("H.264")
    self.press("Own size")
    self.press("Fixed data rate")
    page.wait_for_timeout(2500)
    look.take("format-own-size", whole=True)
    page.locator("main").get_by_role("link", name="Cancel").click()
    page.wait_for_selector("dialog[open]")
    look.take("format-leave")
    page.locator("dialog").get_by_role("button", name="Cancel").click()
    self.press("Save format")
    page.wait_for_selector(".format", timeout=20000)
    page.wait_for_timeout(800)
    look.take("formats-long-name", whole=True)
    mine = page.locator(".format").filter(has_text=f"{self.engine} {look.screen.name}").first
    mine.get_by_role("button", name="Delete").click()
    page.wait_for_selector("dialog[open]")
    look.take("format-delete")
    page.locator("dialog").get_by_role("button", name="Delete").click()
    page.wait_for_timeout(800)
    self.go("#/formats/there-is-no-such")
    look.take("format-gone")

  # *** who has the link: another browser, not signed in ***

  def visitor(self) -> None:
    look, page = self.look, self.page
    plain = self.make("Merge onto the highway")
    locked = self.make("Deer at dusk, second driveway on the left after the old mill", password=SECRET)
    ended = self.make("Ended")
    expired = self.make("Expired")
    archive = self.make("From the archive", source="archive")
    f = {x["id"]: x for x in self.api("GET", "/api/formats")["answer"]["formats"]}
    keep = ("layout", "cameras", "width", "height", "fps", "codec", "quality", "kbps", "fit", "corner", "inset", "sound")
    many = self.make("Three formats", videos=[{"name": f[i]["name"], "recipe": {**{k: v for k, v in f[i].items() if k in keep}, "start": 5, "end": 12, "muted": []}}
                                              for i in ("standard", "all-cameras", "upright") if i in f])
    ids = json.loads(control("state"))["shares"]
    self.api("POST", f"/api/shares/{next(i for i, t in ids.items() if t == ended)}/end", {})
    control(f"expire?id={expired}")
    context, window = hold(page.context.browser, look.engine, look.screen)  # a device that has never been here, with its notch
    context.set_default_timeout(20000)
    other = Look(look.notes, window, look.engine, look.screen)
    view = other.page

    def opened(token: str, name: str, wait_for: str, more: int = 1500) -> None:
      view.goto("about:blank")
      view.goto(f"{self.site}/s/{token}", wait_until="commit")
      view.wait_for_selector(wait_for)
      view.wait_for_timeout(more)
      other.take(name)
    try:
      opened(plain, "visitor", ".stage")
      if not self.phone:
        look.notes.looked[-1]["tab"] = tab_through(view, 40)
      view.click(".tool[aria-label=Play]")
      until(view, "[...document.querySelectorAll('video')].some((v) => v.currentTime > 0.5)")
      other.take("visitor-playing", whole=True)
      opened(many, "visitor-formats", ".stage", 6000)
      if view.locator(".choice", has_text="Upright").count():
        view.locator(".choice", has_text="Upright").click()
        view.wait_for_timeout(2500)
        other.take("visitor-upright", whole=True)
        self.plays_upright(other)
      opened(locked, "visitor-password", "#secret")
      view.fill("#secret", "not the one")
      view.click("button[type=submit]")
      view.wait_for_selector(".problem:not(:empty)")
      other.take("visitor-password-wrong")
      view.fill("#secret", SECRET)
      view.click("button[type=submit]")
      view.wait_for_selector(".stage")
      view.wait_for_timeout(1500)
      other.take("visitor-unlocked")
      opened(ended, "visitor-ended", "h1")
      opened(expired, "visitor-expired", "h1")
      opened("A" * 22, "visitor-never-was", "h1")
      opened(archive, "visitor-archive", ".stage")
      context.set_offline(True)
      view.wait_for_timeout(300)
      view.evaluate("begin()")
      view.wait_for_timeout(1000)
      other.take("visitor-offline")
      context.set_offline(False)
    finally:
      context.close()

  def plays_upright(self, other: Look) -> None:
    view = other.page
    view.click(".tool[aria-label=Play]")
    until(view, "[...document.querySelectorAll('video')].some((v) => v.currentTime > 0.5)")
    other.take("visitor-upright-playing")
    print(look_at(view))

  def upright(self) -> None:
    """Only this: somebody changes the format, before and while it plays."""
    f = {x["id"]: x for x in self.api("GET", "/api/formats")["answer"]["formats"]}
    keep = ("layout", "cameras", "width", "height", "fps", "codec", "quality", "kbps", "fit", "corner", "inset", "sound")
    token = self.make("Three formats", videos=[{"name": f[i]["name"], "recipe": {**{k: v for k, v in f[i].items() if k in keep}, "start": 5, "end": 12, "muted": []}}
                                               for i in ("standard", "all-cameras", "upright")])
    context, view = hold(self.page.context.browser, self.look.engine, self.look.screen)
    other = Look(self.look.notes, view, self.look.engine, self.look.screen)
    try:
      view.goto(f"{self.site}/s/{token}", wait_until="commit")
      view.wait_for_selector(".stage")
      view.locator(".choice", has_text="Upright").click()
      view.wait_for_timeout(1000)
      self.plays_upright(other)
      view.locator(".choice", has_text="All cameras").click()  # while it plays
      view.wait_for_timeout(3000)
      other.take("visitor-changed-while-playing")
      print(look_at(view))
    finally:
      context.close()

  def visitor_away(self) -> None:
    token = self.make("From the archive", source="archive")
    control("pc-off")
    try:
      self.page.goto(f"{self.site}/s/{token}", wait_until="commit")
      self.page.wait_for_selector("h1")
      self.page.wait_for_timeout(1500)
      self.look.take("visitor-pc-off")
      self.go("#/links", ".link", 1.5)
      self.look.take("links-pc-off")
      self.go(f"#/edit/archive/{FILM}", "main h1", 3)
      self.look.take("editor-pc-off")
    finally:
      control("pc-on")

  def clean(self) -> None:
    self.go("#/links", "main h1", 0.3)
    for name, token in json.loads(control("state"))["shares"].items():
      if token in self.links.values():
        self.api("POST", f"/api/shares/{name}/end", {})
        self.api("POST", f"/api/shares/{name}/forget", {})


PARTS = ("links_page", "editor", "editor_long", "make_link", "formats", "visitor")


def main() -> int:
  out, engine, screens, wanted = Path(sys.argv[1]), sys.argv[2], sys.argv[3].split(","), sys.argv[4:] or PARTS
  notes = Notes(out, "share")
  begin = time.monotonic()
  with sync_playwright() as play:
    browser = launch(play, engine)
    for name in screens:
      with held(browser, engine, SCREENS[name], notes) as look:
        walk = ShareWalk(look, engine)
        walk.links = {}
        walk.sign_in()
        look.said.clear()
        for part in wanted:
          walk.step(part, getattr(walk, part))
          look.page.keyboard.press("Escape")
        walk.step("clean", walk.clean)
        for trouble in walk.trouble:
          print(engine, name, "NOT REACHED", trouble)
    browser.close()
  notes.site = f"share-{engine}-{'-'.join(screens)}-{'-'.join(wanted) if len(wanted) < 4 else 'all'}"
  notes.save()
  print(f"{engine} {screens}: {len(notes.looked)} pictures in {time.monotonic() - begin:.0f} s")
  return 0


if __name__ == "__main__":
  sys.exit(main())
