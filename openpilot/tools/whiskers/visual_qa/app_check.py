#!/usr/bin/env python3
"""What a phone needs to put a page on its Home Screen, checked without a browser.  python app_check.py https://host/ [page]

The manifest, every icon and launch picture with its real size, the tags that iPhones read, and the headers.
"""
import json
import re
import ssl
import struct
import sys
import urllib.error
import urllib.request

LAUNCH = {"375x667": 2, "375x812": 3, "390x844": 3, "393x852": 3, "402x874": 3, "414x896": 2, "428x926": 3, "430x932": 3, "440x956": 3}


def get(url: str) -> tuple[int, dict, bytes]:
  own = ssl._create_unverified_context() if "//localhost" in url else None
  try:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "app-check"}), timeout=40, context=own) as answer:
      return answer.status, {k.lower(): v for k, v in answer.headers.items()}, answer.read()
  except urllib.error.HTTPError as e:
    return e.code, {k.lower(): v for k, v in e.headers.items()}, b""


def size(data: bytes) -> str:
  return "{}x{}".format(*struct.unpack(">II", data[16:24])) if data[:8] == b"\x89PNG\r\n\x1a\n" else f"{len(data)} bytes, not a PNG"


def attribute(tag: str, name: str) -> str:
  found = re.search(rf'\b{name}="([^"]*)"', tag)
  return found[1] if found else ""


def main() -> int:
  site, page = sys.argv[1].rstrip("/"), sys.argv[2] if len(sys.argv) > 2 else "login"
  bad = 0

  def say(good: bool, text: str) -> None:
    nonlocal bad
    bad += not good
    print("pass" if good else "FAIL", text)
  status, headers, body = get(f"{site}/{page}")
  html = body.decode("utf-8", "replace")
  metas = {attribute(t, "name"): attribute(t, "content") for t in re.findall(r"<meta\b[^>]*>", html)}
  links = [(attribute(t, "rel"), attribute(t, "href"), attribute(t, "media")) for t in re.findall(r"<link\b[^>]*>", html)]
  say(status == 200, f"/{page} answers {status}")
  for name in ("content-security-policy", "strict-transport-security", "x-content-type-options", "referrer-policy"):
    say(name in headers, f"header {name}: {headers.get(name, 'missing')[:110]}")
  view = metas.get("viewport", "")
  say("viewport-fit=cover" in view, f"viewport: {view or 'missing'}")
  say(not re.search(r"user-scalable=no|maximum-scale=1(\.0)?\b", view), "the page can be zoomed")
  for name in ("apple-mobile-web-app-title", "apple-mobile-web-app-status-bar-style", "theme-color", "description"):
    say(name in metas, f"{name}: {metas.get(name, 'missing')}")
  touch = [href for rel, href, _ in links if rel == "apple-touch-icon"]
  say(bool(touch), "apple-touch-icon is named")
  for href in touch:
    status, _, data = get(site + href)
    say(status == 200 and size(data) == "180x180", f"apple-touch-icon {href}: {status}, {size(data)}")
  launch = {}
  for _, href, media in (link for link in links if link[0] == "apple-touch-startup-image"):
    if m := re.search(r"device-width: ?(\d+)px.*?device-height: ?(\d+)px.*?ratio: ?(\d)", media):
      launch[f"{m[1]}x{m[2]}", int(m[3])] = href
  for device, ratio in LAUNCH.items():
    wide, high = (int(n) * ratio for n in device.split("x"))
    if (device, ratio) not in launch:
      say(False, f"launch picture for {device}: none")
      continue
    status, _, data = get(site + launch[device, ratio])
    say(status == 200 and size(data) == f"{wide}x{high}", f"launch picture for {device}: {status}, {size(data)}, should be {wide}x{high}")
  manifests = [href for rel, href, _ in links if rel == "manifest"]
  say(bool(manifests), "a manifest is named")
  for href in manifests:
    status, headers, body = get(site + href)
    manifest = json.loads(body or b"{}")
    say(status == 200 and "json" in headers.get("content-type", ""), f"manifest {href}: {status}, {headers.get('content-type')}")
    say(manifest.get("display") == "standalone" and bool(manifest.get("start_url")) and bool(manifest.get("id")),
        f"manifest: {[manifest.get(k) for k in ('name', 'short_name', 'display', 'start_url', 'id')]}")
    purposes: set[str] = set()
    for icon in manifest.get("icons", []):
      status, _, data = get(site + icon["src"])
      purposes |= set(icon.get("purpose", "any").split())
      say(status == 200 and size(data) == icon["sizes"], f"icon {icon['src']}: {status}, {size(data)}, purpose {icon.get('purpose', 'any')}")
    say("maskable" in purposes, f"icon purposes: {sorted(purposes)}")
  print(f"{bad} checks failed" if bad else "all passed")
  return 0


if __name__ == "__main__":
  sys.exit(main())
