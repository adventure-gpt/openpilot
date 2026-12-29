#!/usr/bin/env python3
# ruff: noqa: E501
"""Whether WhiskersCloud's header fits at every width, not only at the ones the walks use.  python header_sweep.py chrome|webkit

For each width: the gap between the name and the first page's icon, whether all pages are inside the window, and whether each can be hit where it is seen.
The notches are those of iPhones held sideways, in the app from the Home Screen, and the narrowest of those is 812 wide; WebKit here has no way to pretend one.
"""
import sys
from pathlib import Path
from tempfile import mkdtemp

from playwright.sync_api import sync_playwright

from cloud_walk import Walk
from kit import SCREENS, Notes, held, launch

LOOK = """() => {
  const box = (e) => e.getBoundingClientRect(), brand = box(document.querySelector(".top .brand")), pages = [...document.querySelectorAll(".tabs a")].filter((a) => a.checkVisibility()), first = box(pages[0].querySelector("svg"));
  const words = pages.flatMap((a) => [...a.children].map(box)).sort((a, b) => a.left - b.left);
  return {top: box(document.querySelector(".tabs")).top < 100, pages: pages.length, gap: Math.round(first.left - brand.right), low: Math.round(Math.min(...pages.map((a) => box(a).height))),
    inside: pages.every((a) => box(a).left >= 0 && box(a).right <= innerWidth), sideways: document.documentElement.scrollWidth > innerWidth,
    hit: pages.every((a) => { const s = box(a.querySelector("svg")); return a.contains(document.elementFromPoint(s.left + s.width / 2, s.top + s.height / 2)); })};
}"""


def main() -> int:
  engine, wrong = sys.argv[1], 0
  with sync_playwright() as play:
    browser = launch(play, engine)
    with held(browser, engine, SCREENS["land844"], Notes(Path(mkdtemp()), "header")) as look:
      walk = Walk(look, engine)
      walk.sign_in()
      page = look.page
      chrome = page.context.new_cdp_session(page) if engine == "chrome" else None
      for notch in (0, 44, 47, 50, 59, 62) if chrome else (0,):
        bad, least = [], {}
        for wide in range(320 if not notch else 800, 1101, 4):
          page.set_viewport_size({"width": wide, "height": 800 if wide < 660 else 393})
          if chrome:
            chrome.send("Emulation.setSafeAreaInsetsOverride", {"insets": {"top": 0, "left": notch, "right": notch, "bottom": 21 if notch else 0}})
          page.evaluate("() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))")
          now = page.evaluate(LOOK)
          if now["top"]:
            least[now["gap"]] = min(wide, least.get(now["gap"], wide))
          if (now["top"] and now["gap"] < 8) or not now["inside"] or not now["hit"] or now["sideways"] or now["pages"] != 5:
            bad.append(wide)
        wrong += len(bad)
        print(f"{engine}, notch {notch}: pages at the top from {min(least.values(), default=None)} px, smallest gap {min(least, default=None)} px at {least[min(least)] if least else None}; " + (f"WRONG from {bad[0]} to {bad[-1]}: {len(bad)} widths" if bad else "fits everywhere"))
    browser.close()
  return 1 if wrong else 0


if __name__ == "__main__":
  sys.exit(main())
