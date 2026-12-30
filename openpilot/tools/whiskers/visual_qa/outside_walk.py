#!/usr/bin/env python3
# ruff: noqa: E501
"""What somebody without an account sees at the real address: signing in, a link that never was, and the way in without a session. Only reads, types nothing.
python outside_walk.py OUT ENGINE SCREEN[,SCREEN...] https://address"""
import sys
import time
from pathlib import Path

from kit import SCREENS, Notes, held, launch
from playwright.sync_api import sync_playwright


def main() -> int:
  out, engine, screens, site = Path(sys.argv[1]), sys.argv[2], sys.argv[3].split(","), sys.argv[4].rstrip("/")
  notes = Notes(out, "outside")
  begin, bad = time.monotonic(), 0
  with sync_playwright() as play:
    browser = launch(play, engine)
    for name in screens:
      with held(browser, engine, SCREENS[name], notes) as look:
        page, broken = look.page, []
        page.on("response", lambda r, broken=broken: broken.append(f"{r.status} {r.url}") if r.status >= 400 else None)
        page.on("requestfailed", lambda r, broken=broken: broken.append(f"failed {r.url}"))
        page.on("pageerror", lambda e, broken=broken: broken.append(f"error {e}"))
        for state, path, wanted, expected in (("login", "/", "#submit", 0), ("login-again", "/login?again", "#submit", 0), ("link-never-was", "/s/this-link-never-was", "h1", 1)):
          broken.clear()
          at = time.monotonic()
          page.goto(site + path, wait_until="load")
          page.wait_for_selector(wanted)
          took = time.monotonic() - at
          page.wait_for_timeout(900)
          look.take(state)
          wide = page.evaluate("document.scrollingElement.scrollWidth - innerWidth")
          pictures = page.evaluate("[...document.images].filter((i) => i.complete && !i.naturalWidth).length")
          words = page.evaluate("[...document.querySelectorAll('h1')].map((h) => h.innerText).join(' / ')")
          good = wide <= 0 and not pictures and len([b for b in broken if "/s/" in b or "about.json" in b]) >= expected and not [b for b in broken if "/s/" not in b]
          bad += not good
          print(f"{'ok ' if good else 'BAD'} {engine} {name} {state}: {took:.1f} s, [{words!r}], {wide} px too wide, {pictures} pictures missing, {[b.replace(site, '') for b in broken][:3]}", flush=True)
    browser.close()
  notes.site = f"outside-{engine}-{'-'.join(screens)}"
  notes.save()
  print(f"{engine}: {len(notes.looked)} pictures in {time.monotonic() - begin:.0f} s, {bad} bad")
  return 1 if bad else 0


if __name__ == "__main__":
  sys.exit(main())
