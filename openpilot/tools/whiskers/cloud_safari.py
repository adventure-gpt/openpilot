#!/usr/bin/env python3
"""Plays a made-up drive of WhiskersCloud in Apple's own player, on a Mac: in Safari, or in Safari of a simulated iPhone. .github/workflows/cloud-safari.yml

  python cloud_safari.py make drive/                  three minutes of every camera, with ffmpeg
  python cloud_safari.py check drive/ out/            in Safari
  python cloud_safari.py check drive/ out/ iphone     in the iPhone simulator
  python cloud_safari.py check drive/ out/ links      only the links and the editor
  python cloud_safari.py check drive/ out/ moving     only going to another moment, the result and a format's sample

The same drive is played from the cloud and from an archive as on the operator's PC. Fails if a video stands still where a minute ends, the cameras
aren't on the same time, or jumping doesn't work. Before that, links to a part of it are opened as a visitor does, and the editor shows two cameras.
Only the standard library. The links' videos are finished by "make", so a Mac needs no ffmpeg.
"""
from __future__ import annotations

import base64
import http.client
import http.server
import itertools
import json
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).parent
sys.path[:0] = [str(HERE / "cloud"), str(HERE.parents[2])]
DRIVE, MINUTES, VIEWER = "00000001--aaaaaaaaaa", 3, "v" * 44
DRIVER = 5555
# a simulated iPhone doesn't get the driver's tap, and there a script may only start a video without sound
QUIETLY = ("HTMLMediaElement.prototype.start_ ||= HTMLMediaElement.prototype.play; " +
           "HTMLMediaElement.prototype.play = function () { this.muted = true; return this.start_(); };")
TAPS = "window.taps = 0; document.addEventListener('click', (e) => { if (e.isTrusted) taps++; }, true);"
WATCH = """window.taps = 0; window.plays = [];
document.addEventListener('click', (e) => { if (e.isTrusted) taps++; }, true);
window.seen = [...document.querySelectorAll('.stage video')].map((v) => { const log = {view: v.parentNode.dataset.view, frames: [],
    waits: 0, looks: []};
  // Safari at times says nothing about the pictures of one of several videos, so of such a one the corner with the time is looked at.
  // Not of the others: that takes a slow Mac so long that the videos stop
  const c = Object.assign(document.createElement('canvas'), {width: 96, height: 32}), g = c.getContext('2d', {willReadFrequently: true}); let last = 0;
  setInterval(() => { if (!v.videoWidth || log.frames.length) return; g.drawImage(v, 0, 0, v.videoWidth * 0.2, v.videoHeight * 0.12, 0, 0, 96, 32);
    let h = 0; for (const x of new Uint32Array(g.getImageData(0, 0, 96, 32).data.buffer)) h = (h * 31 + x) | 0;
    if (h !== last) { last = h; log.looks.push([performance.now(), v.currentTime]); } }, 50);
  v.addEventListener('waiting', () => log.waits++);
  const start = v.play.bind(v);
  v.play = () => { const p = start(); p.then(() => plays.push(log.view + ' plays'), (e) => plays.push(log.view + ' ' + e.name + ': ' + e.message)); return p; };
  const each = (now, m) => { log.frames.push([now, m.mediaTime]); v.requestVideoFrameCallback(each); }; v.requestVideoFrameCallback(each); return log; });"""


DROVE = ((20, 57), (62, 100))  # where WhiskersPilot was on, in seconds of the drive. The links show 54 to 66
DROVEN = """(() => { const r = document.querySelector('.cinema .timeline').getBoundingClientRect(), right = [[0, 3], [8, 12]];
  const found = [...document.querySelectorAll('.cinema .bars:not(.past) .engaged')].map((b) => b.getBoundingClientRect())
    .map((b) => [12 * (b.left - r.left) / r.width, 12 * (b.right - r.left) / r.width]);
  return found.length === 2 && found.every((f, i) => f.every((t, k) => Math.abs(t - right[i][k]) < 0.25))
    && /^WhiskersPilot on, 0:0[67] of 0:1[12]$/.test(document.querySelector('.cinema .legend').innerText.trim()); })()"""


def make(folder: Path) -> None:
  import cut  # ty: ignore[import-not-found]
  from openpilot.whiskers.tests import cloud_media
  drive = folder / "drives" / DRIVE
  jobs = []

  def ffmpeg(*args) -> None:
    jobs.append(subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-y", *map(str, args)]))
  for m in range(MINUTES):
    (drive / "files" / str(m)).mkdir(parents=True, exist_ok=True)
    (drive / "view" / str(m)).mkdir(parents=True, exist_ok=True)

    def source(size: str, m=m) -> list:
      return ["-f", "lavfi", "-i", f"testsrc2=size={size}:rate=20:duration=60,setpts=N/20/TB,hue=h={90 * m}"]
    ffmpeg(*source("526x330"), "-f", "lavfi", "-i", f"sine=frequency={300 + 100 * m}:sample_rate=16000:duration=60", "-c:v", "libx264", "-preset", "veryfast",
           "-bf", "0", "-g", "15",
           "-b:v", "300k", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "32k", "-ac", "1", "-muxdelay", "0", "-output_ts_offset", 1000 + 60 * m, "-f",
           "mpegts",
           drive / "files" / str(m) / "qcamera.ts")
    for view in ("road", "wide", "cabin"):
      for name, size in (("hd", "1280x802"), ("sd", "640x400")):
        if view != "road" or name == "hd":
          ffmpeg(*source(size), *cut.copy_options(name), "-pix_fmt", "yuv420p", "-f", "h264",  # as encode.py makes them
                 drive / "view" / str(m) / f"{view}.{name}.h264")
    ffmpeg(*source("1928x1208"), "-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=none:bframes=0:keyint=30:min-keyint=30:scenecut=0",
           "-pix_fmt", "yuv420p",
           "-f", "hevc", drive / "files" / str(m) / "ecamera.hevc")
  if any(job.wait() for job in jobs):
    raise SystemExit("ffmpeg failed")
  for m in range(MINUTES):
    (drive / "files" / str(m) / "qlog.bz2").write_bytes(cloud_media.qlog([(1000 + a, 1000 + b) for a, b in DROVE], 1000 + 60 * m, 60))
  meta = {"added": 1_800_000_000, "time": 1_800_000_000, "keep": False, "durations": {str(m): 60 for m in range(MINUTES)},
          "files": {p.relative_to(drive / "files").as_posix(): {"size": p.stat().st_size, "sha256": "0" * 64} for p in (drive / "files").rglob("*")
                    if p.is_file()}}
  (drive / "files" / "record.json").write_text(json.dumps({"marks": [{"kind": "bookmark", "seconds": 118.0}]}))
  (drive / "meta.json").write_text(json.dumps(meta))
  make_links(folder)


def make_links(folder: Path) -> None:
  """Two links to twelve seconds over the end of a minute, with their finished videos: two cameras with sound that is silent in the middle, and none at all."""
  import server  # ty: ignore[import-not-found]
  import store  # ty: ignore[import-not-found]
  web = server.Server("127.0.0.1", 0, store.Store(folder, 25 * store.GB, 0), {"device": "d" * 44, "viewer": VIEWER, "archive": "a" * 44})
  stop, links = threading.Event(), {}
  threading.Thread(target=web.shares.run, args=(stop,), daemon=True).start()
  for name, sound in (("sound", True), ("silent", False)):
    recipe = {"layout": "stack", "cameras": ["road", "cabin"], "width": 720, "height": 1280, "quality": 25, "sound": sound, "start": 54, "end": 66,
              "muted": [[58, 61]] if sound else []}
    fields = {"source": "cloud", "drive": DRIVE, "title": f"A link, {name}", "videos": [{"name": "Upright", "recipe": recipe}]}
    links[name] = "/s/" + web.shares.create(fields)["token"]
  end = time.monotonic() + 300
  while not all(v["made"] == v["of"] > 0 for s in web.shares.list() for v in s["videos"]):
    if time.monotonic() > end:
      raise SystemExit(f"the links' videos don't get finished: {web.shares.list()}")
    time.sleep(1)
  while len(list((folder / "shares").glob("*/poster.jpg"))) < len(links) and time.monotonic() < end:
    time.sleep(1)
  stop.set()
  web.server_close()
  (folder / "links.json").write_text(json.dumps(links))


class Browser:
  def __init__(self, iphone: bool):
    self.iphone = iphone
    wanted = {"browserName": "Safari"}
    if iphone:
      wanted |= {"platformName": "iOS", "safari:useSimulator": True, "safari:deviceUDID": self.start_iphone()}
    self.driver = subprocess.Popen(["safaridriver", "-p", str(DRIVER)])
    self.session, unopened = "", 0
    for i in range(60):  # the driver itself takes minutes on a Mac that is busy with a simulator
      time.sleep(3)
      try:
        self.session = self.ask("POST", "/session", {"capabilities": {"alwaysMatch": wanted}}, 400)["sessionId"]
        break
      except (OSError, RuntimeError) as e:
        print(f"no browser yet: {e}", flush=True)
        unopened += not isinstance(e, ConnectionRefusedError)  # the driver answers, but its Safari doesn't: that has a few tries of its own
        if i == 59 or self.driver.poll() is not None or unopened > 5:
          raise

  @staticmethod
  def start_iphone() -> str:
    """The newest simulated iPhone, started and with Safari open: safaridriver itself doesn't wait long enough for a slow machine."""
    found = json.loads(subprocess.check_output(["xcrun", "simctl", "list", "devices", "available", "--json"]))["devices"]
    phones = [(tuple(map(int, system.rsplit("iOS-", 1)[1].split("-"))), d["name"], d["udid"]) for system, all_ in found.items() if "iOS-" in system
              for d in all_ if d["name"].startswith("iPhone")]
    system, name, udid = max(phones)
    print(f"starting {name} with iOS {'.'.join(map(str, system))}", flush=True)
    began = time.monotonic()
    subprocess.run(["xcrun", "simctl", "bootstatus", udid, "-b"], check=True, timeout=600, stdout=subprocess.DEVNULL)
    subprocess.Popen(["open", "-g", "-a", "Simulator", "--args", "-CurrentDeviceUDID", udid])  # safaridriver waits for its window too
    for _ in range(3):
      try:
        if subprocess.run(["xcrun", "simctl", "launch", udid, "com.apple.mobilesafari"], timeout=120, check=False).returncode == 0:
          break
      except subprocess.TimeoutExpired:
        print("Safari doesn't start yet", flush=True)
      time.sleep(10)
    time.sleep(10)
    print(f"it took {time.monotonic() - began:.0f} s", flush=True)
    return udid

  def ask(self, method: str, path: str, body: dict | None = None, patience: float = 90):
    connection = http.client.HTTPConnection("127.0.0.1", DRIVER, timeout=patience)
    connection.request(method, path, None if body is None else json.dumps(body), {"Content-Type": "application/json"})
    answer = json.loads(connection.getresponse().read())["value"]
    if isinstance(answer, dict) and "error" in answer:
      raise RuntimeError(f"{answer['error']}: {answer.get('message', '')[:300]}")
    return answer

  def call(self, method: str, path: str, body: dict | None = None):
    return self.ask(method, f"/session/{self.session}{path}", body)

  def run(self, script: str):
    return self.call("POST", "/execute/sync", {"script": script, "args": []})

  def value(self, expression: str):
    return self.run(f"return {expression};")

  def until(self, expression: str, seconds: float = 30) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
      if self.value(expression):
        return True
      time.sleep(0.2)
    return False

  def press(self, selector: str) -> None:
    """A real press: only that may start a video. On a small phone the bar at the bottom covers what is under it, so it is brought to the middle first."""
    self.run(f"document.querySelector({json.dumps(selector)}).scrollIntoView({{block: 'center', behavior: 'instant'}});")
    found = self.call("POST", "/element", {"using": "css selector", "value": selector})
    self.call("POST", f"/element/{next(iter(found.values()))}/click", {})

  def start(self, selector: str) -> str:
    """Presses Play and says how: a simulated iPhone doesn't always get the driver's tap. The videos are muted, so a script may start them too."""
    self.press(selector)
    if self.until("taps > 0", 10):
      return "a tap"
    found = self.call("POST", "/element", {"using": "css selector", "value": selector})
    self.call("POST", "/actions", {"actions": [{"type": "pointer", "id": "finger", "parameters": {"pointerType": "touch"}, "actions": [
      {"type": "pointerMove", "duration": 0, "origin": found, "x": 0, "y": 0}, {"type": "pointerDown", "button": 0}, {"type": "pause", "duration": 80},
      {"type": "pointerUp", "button": 0}]}]})
    if self.until("taps > 0", 10):
      return "a finger"
    self.run(f"document.querySelector({json.dumps(selector)}).click();")
    return "a script, as no tap arrived"

  def drag(self, selector: str, a: float, b: float, end: str = "pointerup") -> None:
    """Over a line, from one part of its width to another. A simulated iPhone doesn't get the driver's fingers, so there the page is told of one."""
    x, y, w = self.value(f"(() => {{ const e = document.querySelector({json.dumps(selector)}); e.scrollIntoView({{block: 'center', behavior: 'instant'}}); " +
                         "const r = e.getBoundingClientRect(); return [r.left, r.top + r.height / 2, r.width]; })()")
    points = [round(x + w * (a + (b - a) * i / 8)) for i in range(9)]
    if not self.iphone and end == "pointerup":
      steps = [{"type": "pointerMove", "duration": 30, "origin": "viewport", "x": px, "y": round(y)} for px in points]
      self.call("POST", "/actions", {"actions": [{"type": "pointer", "id": "mouse", "parameters": {"pointerType": "mouse"}, "actions": [
        steps[0], {"type": "pointerDown", "button": 0}, *steps[1:], {"type": "pointerUp", "button": 0}]}]})
      return
    self.run(f"const e = document.querySelector({json.dumps(selector)}); e.setPointerCapture = e.releasePointerCapture = () => {{}}; " +
             "const say = (kind, x) => e.dispatchEvent(new PointerEvent(kind, {pointerId: 7, pointerType: 'touch', isPrimary: true, bubbles: true, " +
             f"cancelable: true, clientX: x, clientY: {y}}})); const all = {json.dumps(points)}; say('pointerdown', all[0]); " +
             f"for (const x of all.slice(1)) say('pointermove', x); say({json.dumps(end)}, all[8]);")

  def picture(self, path: Path) -> None:
    path.write_bytes(base64.b64decode(self.call("GET", "/screenshot")))
    if not self.iphone:  # Safari's own pictures leave the text out on GitHub's Macs with macOS 26: what is really on the screen
      try:
        subprocess.run(["screencapture", "-x", str(path.with_name(path.stem + "_screen.png"))], check=False, timeout=30)
      except (OSError, subprocess.TimeoutExpired) as e:
        print(f"no picture of the screen: {e}", flush=True)

  def close(self) -> None:
    try:
      self.call("DELETE", "")
    except (OSError, RuntimeError):
      pass
    self.driver.terminate()


def serve(folder: Path) -> str:
  """The cloud with the drive, and next to it the PC's service, for which the same folder is the archive."""
  import server  # ty: ignore[import-not-found]
  import store  # ty: ignore[import-not-found]
  from openpilot.tools.whiskers.pipeline import archive_service
  shelf = archive_service.Shelf(folder / "archive-cache", lambda: folder / "drives", dict)
  pc = archive_service.ArchiveServer("127.0.0.1", 0, shelf, "p" * 43, {"127.0.0.1"}, lambda _: None, lambda: False)
  pc.start()
  store.write_json(folder / "desktop.json", {"address": "127.0.0.1", "port": pc.server_address[1], "token": "p" * 43})
  data = store.Store(folder, 25 * store.GB, 0)
  web = server.Server("127.0.0.1", 0, data, {"device": "d" * 44, "viewer": VIEWER, "archive": "a" * 44})
  threading.Thread(target=web.serve_forever, daemon=True).start()
  return f"http://127.0.0.1:{web.server_address[1]}"


def not_ours(browser: Browser, out: Path) -> None:
  """A page with nothing but a line of text and a button: if they are missing in its picture too, it is the picture and not our page."""
  class Words(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
      self.send_response(200)
      self.send_header("Content-Type", "text/html")
      self.end_headers()
      self.wfile.write(b"<!doctype html><title>Words</title><body style='background: #246'><h1 style='color: white'>Words on a page that isn't ours</h1>" +
                       b"<button>A button</button>")

    def log_message(self, *_):
      pass
  words = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Words)
  threading.Thread(target=words.serve_forever, daemon=True).start()
  browser.call("POST", "/url", {"url": f"http://127.0.0.1:{words.server_address[1]}/"})
  browser.until("document.querySelector('button') !== null", 30)
  time.sleep(1)
  browser.picture(out / "not_ours.png")
  words.shutdown()


def plain(browser: Browser, site: str) -> None:
  """Whether this browser plays a video at all, without our player: if Apple's own example doesn't play either, it isn't the player's fault."""
  class Empty(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
      self.send_response(200)
      self.send_header("Content-Type", "text/html")
      self.end_headers()
      self.wfile.write(b"<!doctype html><title>plain</title><p>plain")

    def log_message(self, *_):
      pass
  empty = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Empty)
  threading.Thread(target=empty.serve_forever, daemon=True).start()
  for name, url in (("Apple's example", "https://devstreaming-cdn.apple.com/videos/streaming/examples/bipbop_4x3/bipbop_4x3_variant.m3u8"),
                    ("our playlist", f"{site}/play/{DRIVE}/road/sd.m3u8"), ("our MP4", f"{site}/save/{DRIVE}.mp4?view=road&quality=sd")):
    browser.call("POST", "/url", {"url": f"http://127.0.0.1:{empty.server_address[1]}/"})
    browser.run("const v = document.createElement('video'); v.muted = true; v.setAttribute('playsinline', ''); v.width = 300; document.body.append(v); " +
                f"window.plain = {{v, said: 'nothing'}}; v.src = {json.dumps(url)}; " +
                "v.play().then(() => plain.said = 'plays', (e) => plain.said = e.name + ': ' + e.message);")
    began = time.monotonic()
    plays = browser.until("plain.v.currentTime > 1", 40)
    print(f"plain video, {name}: {'plays' if plays else 'does NOT play'} after {time.monotonic() - began:.0f} s, " + str(browser.value(
      "JSON.stringify([plain.said, plain.v.readyState, plain.v.networkState, plain.v.paused, plain.v.currentTime, plain.v.error && plain.v.error.message])")),
      flush=True)
  empty.shutdown()


def links(browser: Browser, site: str, folder: Path, out: Path, iphone: bool) -> list[str]:
  """What a visitor gets, and the editor. A simulated iPhone doesn't get the taps, and a script may only start a video without sound there."""
  failed = []

  def need(right, what: str) -> bool:
    if not right:
      failed.append(what)
      print(f"FAILED: {what}", flush=True)
    return bool(right)
  fits = "document.documentElement.scrollWidth <= innerWidth"
  state = ("JSON.stringify([...document.querySelectorAll('video')].map((v) => " +
           "[v.src.slice(-60), v.readyState, v.networkState, v.paused, v.currentTime, v.duration, v.videoWidth, v.videoHeight, v.error && v.error.message]))")
  for name, address in json.loads((folder / "links.json").read_text()).items():
    print(f"--- link, {name}", flush=True)
    browser.call("POST", "/url", {"url": site + address})
    if not need(browser.until("document.querySelector('.stage video') !== null"), f"link, {name}: the page doesn't come"):
      browser.picture(out / f"link_{name}_failed.png")
      continue
    need(browser.until("(() => { const v = document.querySelector('.stage video'), p = v.poster; return p.includes('poster.jpg'); })()", 20),
         f"link, {name}: there is no picture before Play")
    need(browser.until("document.querySelector('a[download]') !== null", 10), f"link, {name}: the finished video can't be saved")
    need(browser.value(fits), f"link, {name}: the page is wider than the screen")
    need(browser.value(DROVEN), f"link, {name}: the line doesn't show where WhiskersPilot was on")
    browser.picture(out / f"link_{name}_before.png")
    if iphone:
      browser.run(QUIETLY)
    browser.run(TAPS +
                "window.waits = 0; document.querySelector('.stage video').addEventListener('waiting', () => waits++);")
    began = time.monotonic()
    how = browser.start(".stage .big")
    if not need(browser.until("document.querySelector('.stage video').currentTime > 1", 60), f"link, {name}: doesn't play: {browser.value(state)}"):
      browser.picture(out / f"link_{name}_failed.png")
      continue
    print(f"started by {how}, one second in after {time.monotonic() - began:.1f} s", flush=True)
    need(browser.value("(() => { const v = document.querySelector('.stage video'); return v.videoWidth === 720 && v.videoHeight === 1280; })()"),
         f"link, {name}: it has another size: {browser.value(state)}")
    # Safari's own list of a video's sound tracks: a video without sound must not have one
    tracks = browser.value("document.querySelector('.stage video').audioTracks?.length ?? -1")
    print(f"sound tracks: {tracks}", flush=True)
    need(tracks < 0 or tracks == (1 if name == "sound" else 0), f"link, {name}: {tracks} sound tracks")
    need(browser.until("document.querySelector('.by-now').innerText.trim() === 'WhiskersPilot off'", 40), f"link, {name}: doesn't say when it went off")
    need(browser.until("document.querySelector('.stage video').currentTime > 7", 40), f"link, {name}: stops where the minute ends: {browser.value(state)}")
    need(browser.until("document.querySelector('.by-now').innerText.trim() === 'WhiskersPilot on'", 40), f"link, {name}: doesn't say when it was on again")
    browser.picture(out / f"link_{name}.png")
    need(browser.until("(() => { const v = document.querySelector('.stage video'); return v.ended || v.currentTime > 11.7; })()", 40),
         f"link, {name}: doesn't get to its end: {browser.value(state)}")
    print(f"at the end: waits {browser.value('waits')}, {browser.value(state)}", flush=True)
  # Nobody presses Play from here on. An iPhone may load nothing of a video that never played, so feed.js starts each for one picture, never with sound.
  resting = "[...document.querySelectorAll('.board video')].every((v) => v.readyState > 1 && v.paused && !v.seeking)"
  listen = ("window.loud = window.starts = 0; for (const name of ['play', 'playing', 'timeupdate', 'volumechange']) document.addEventListener(name, (e) => " +
            "{ const v = e.target; if (!v.closest?.('.board')) return; if (name === 'play') starts++; if (!v.paused && !v.muted) loud++; }, true);")
  if iphone:
    print("--- editor, in turn without that and with it: only told, as the first video takes a simulator up to a minute either way", flush=True)
    for i, peeks in enumerate((False, True, False, True)):
      browser.call("POST", "/url", {"url": f"{site}/?turn{i}#/links"})
      browser.until("document.querySelectorAll('.link').length === 2")
      browser.run(("" if peeks else "Feed.prototype.peek = () => {}; ") + f"location.hash = '#/edit/cloud/{DRIVE}?at=60';")
      began = time.monotonic()
      came = browser.until("document.querySelector('.board video')?.readyState > 1", 60)
      print(f"{'with' if peeks else 'without'}: {'a picture' if came else 'nothing'} after {time.monotonic() - began:.1f} s", flush=True)
  print("--- editor", flush=True)
  browser.call("POST", "/url", {"url": f"{site}/?with#/edit/cloud/{DRIVE}?at=60"})
  browser.run(listen)
  began = time.monotonic()
  if need(browser.until("document.querySelector('.board video')?.readyState > 1 && document.querySelector('.summary .large') !== null", 90),
          f"the editor shows nothing: {browser.value(state)}"):
    print(f"a picture after {time.monotonic() - began:.1f} s", flush=True)
    need(browser.until(resting, 60), f"the editor doesn't come to rest: {browser.value(state)}")
    before = browser.value("document.querySelector('.board video').currentTime")
    browser.run("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'l', bubbles: true}));")  # ten seconds on
    need(browser.until(f"Math.abs(document.querySelector('.board video').currentTime - {before} - 10) < 0.2 && {resting}", 60),
         f"looking elsewhere shows nothing, from {before}: {browser.value(state)}")
    browser.run("[...document.querySelectorAll('.pick')].find((b) => b.innerText.startsWith('Upright')).click();")
    need(browser.until("[...document.querySelectorAll('.board video')].filter((v) => v.readyState > 1).length === 2", 60),
         f"the editor doesn't show both cameras: {browser.value(state)}")
    need(browser.until(resting, 60), f"with two cameras it doesn't come to rest: {browser.value(state)}")
    need(browser.value("loud") == 0, "something plays with sound in the editor before anybody pressed Play")
    print(f"started by itself {browser.value('starts')} times, with sound {browser.value('loud')} times", flush=True)
    need(browser.value(fits), "the editor is wider than the screen")
    browser.picture(out / "editor.png")
    browser.run("document.querySelector('.line').scrollIntoView({block: 'center', behavior: 'instant'});")
    browser.picture(out / "editor_line.png")
  browser.call("POST", "/url", {"url": f"{site}/#/links"})
  need(browser.until("document.querySelectorAll('.link').length === 2"), "the list doesn't show both links")
  need(browser.value(fits), "the list of links is wider than the screen")
  browser.picture(out / "links.png")
  browser.call("POST", "/url", {"url": f"{site}/#/formats"})
  need(browser.until("document.body.innerText.includes('Upright for phones')"), "the video formats don't come")
  need(browser.value(fits), "the page of the formats is wider than the screen")
  browser.picture(out / "formats.png")
  print("--- a new format", flush=True)
  browser.call("POST", "/url", {"url": f"{site}/?new#/formats/new"})
  browser.run(listen)
  need(browser.until("document.querySelector('.board video')?.readyState > 1", 90), f"a new format shows nothing: {browser.value(state)}")
  need(browser.until(resting, 60) and browser.value("loud") == 0, f"a new format plays by itself: {browser.value(state)}")
  browser.picture(out / "format_new.png")
  return failed


def moving(browser: Browser, site: str, folder: Path, out: Path) -> list[str]:
  """Going to another moment in a link, before Play too, the editor's result, and a format's sample, which plays without a press."""
  failed: list[str] = []

  def need(right, what: str) -> None:
    print(("ok: " if right else "FAILED: ") + what, flush=True)
    if not right:
      failed.append(what)
  told = ("(() => { const v = document.querySelector('.cinema video'), s = document.querySelector('.cinema .timeline'); " +
          "return v && JSON.stringify({t: v.currentTime, " +
          "ready: v.readyState, paused: v.paused, muted: v.muted, seeking: v.seeking, bar: Number(s.getAttribute('aria-valuenow')), " +
          "play: document.querySelector('.cinema .big').getAttribute('aria-label'), error: v.error && v.error.message}); })()")
  video, line = "document.querySelector('.cinema video')", ".cinema .timeline"
  bar = f"Number(document.querySelector('{line}').getAttribute('aria-valuenow'))"

  def at(low: float, high: float, more: str = "true", seconds: float = 40) -> bool:
    """Whether the picture gets there, and the line under it says the same."""
    return browser.until(f"(() => {{ const v = {video}; return v.readyState > 1 && !v.seeking && v.currentTime >= {low} && v.currentTime <= {high} && " +
                         f"Math.abs({bar} - v.currentTime) < 1.1 && ({more}); }})()", seconds)

  def key(name: str) -> None:
    browser.run(f"const s = document.querySelector('{line}'); s.focus(); " +
                f"s.dispatchEvent(new KeyboardEvent('keydown', {{key: {json.dumps(name)}, bubbles: true, cancelable: true}}));")
  still, runs = "v.paused", "!v.paused"
  print("--- going to another moment in a link of 12 seconds", flush=True)
  address = json.loads((folder / "links.json").read_text())["sound"]
  browser.call("POST", "/url", {"url": f"{site}{address}?moving"})
  browser.until(f"{video} !== null && {bar} === 0 && document.querySelector('.cinema .time').innerText.includes('0:12')")
  if browser.iphone:
    browser.run(QUIETLY)
  browser.drag(line, 0.02, 0.5)
  need(at(5.7, 6.3, still), f"before Play, half of it shows the picture that is there: {browser.value(told)}")
  browser.picture(out / "moving_before_play.png")
  browser.run("window.taps = 0; document.addEventListener('click', (e) => { if (e.isTrusted) taps++; }, true);")
  print("started by", browser.start(".stage .big"), flush=True)
  need(at(6.3, 11.9, runs), f"Play goes on from there: {browser.value(told)}")
  browser.drag(line, 0.6, 0.2)
  need(at(2.4, 5, runs), f"while it plays, back to a fifth: {browser.value(told)}")
  browser.run("document.querySelector('.cinema .controls .tool').click();")
  need(browser.until(f"{video}.paused", 10), f"it can be paused: {browser.value(told)}")
  browser.drag(line, 0.3, 0.75)
  need(at(8.7, 9.3, still), f"while it is paused, to three quarters: {browser.value(told)}")
  browser.drag(line, 0.3, 0.4, "pointercancel")
  need(at(0, 12, still, 15), f"a finger that the browser takes away leaves the line and the picture at the same moment: {browser.value(told)}")
  key("End")
  need(at(11.5, 12.1, still), f"the key End: {browser.value(told)}")
  key("Home")
  need(at(0, 0.2, still), f"the key Home: {browser.value(told)}")
  key("ArrowRight")
  need(at(4.8, 5.2, still), f"an arrow: {browser.value(told)}")
  browser.picture(out / "moving_after.png")

  print("--- a link with three cameras whose video isn't made yet", flush=True)
  videos = [{"name": "All cameras", "recipe": {"layout": "pip", "cameras": ["road", "wide", "cabin"], "width": 1280, "height": 800, "quality": 24,
                                                "sound": True, "start": 20, "end": 50, "then": [[70, 170]], "muted": []}}]
  browser.call("POST", "/url", {"url": f"{site}/?maker"})
  browser.until("document.body.innerText.includes('Drives')")
  browser.run("window.link_ = null; fetch('/api/shares', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Whiskers': '1'}, body: " +
              json.dumps(json.dumps({"source": "cloud", "drive": DRIVE, "title": "Three cameras", "videos": videos})) +
              "}).then((r) => r.json()).then((said) => { link_ = said.share ? said.share.token : JSON.stringify(said); });")
  browser.until("window.link_ !== null", 60)
  browser.call("POST", "/url", {"url": f"{site}/s/{browser.value('link_')}"})
  every = "[...document.querySelectorAll('.cinema video')]"
  need(browser.until(f"{every}.length === 3", 60), f"it is there at once, camera by camera: {browser.value(every + '.length')} videos")
  if browser.iphone:
    browser.run(QUIETLY)
  browser.run(TAPS)
  times = f"JSON.stringify({every}.map((v) => [v.currentTime, v.readyState, v.paused]))"
  print("started by", browser.start(".stage .big"), flush=True)
  need(browser.until(f"{every}.length === 3 && {every}.every((v) => v.readyState > 1 && v.currentTime > 3)", 60), f"all three play: {browser.value(times)}")
  apart = max((browser.value(f"Math.max(...{every}.map((v) => v.currentTime)) - Math.min(...{every}.map((v) => v.currentTime))"), time.sleep(0.5))[0]
              for _ in range(6))
  need(apart < 0.5, f"and stay together: {apart:.2f} s apart at most")
  browser.drag(line, 0.1, 0.5)
  need(browser.until(f"{every}.every((v) => v.readyState > 1 && !v.seeking && v.currentTime > 60 && v.currentTime < 80)", 60),
       f"all three go to another moment, over what was cut out: {browser.value(times)}")
  browser.picture(out / "moving_cameras.png")

  print("--- the result in the editor", flush=True)
  browser.call("POST", "/url", {"url": f"{site}/?result#/edit/cloud/{DRIVE}?at=60"})
  browser.until("document.querySelector('.summary .large') !== null", 90)
  browser.run("window.taps = 0; document.addEventListener('click', (e) => { if (e.isTrusted) taps++; }, true); " +
              "[...document.querySelectorAll('.crumbs button')].find((b) => b.innerText === 'Result').id = 'result';")
  browser.press("#result")
  if browser.until("taps > 0", 10):
    need(browser.until(f"{video}?.currentTime > 1", 90), f"the result plays after one press: {browser.value(told)}")
  else:
    print("no press arrived, so this can't be judged here", flush=True)
  browser.picture(out / "moving_result.png")

  print("--- a format's sample", flush=True)
  browser.call("POST", "/url", {"url": f"{site}/?sample#/formats/new"})
  browser.until("document.querySelector('.board video')?.readyState > 1", 90)
  browser.run("window.seeks = {}; document.addEventListener('seeking', (e) => { const v = e.target; if (v.closest('.board')) { const k = v.src.slice(-40); " +
              "(seeks[k] ||= []).push([Math.round(performance.now()), v.currentTime]); } }, true); " +
              "[...document.querySelectorAll('.choices.pictures .choice')][1].click();")
  need(browser.until("document.querySelectorAll('.board video').length === 3 && " +
                     "[...document.querySelectorAll('.board video')].every((v) => v.readyState > 1)", 90),
       "all three cameras of the arrangement have a picture")
  browser.picture(out / "moving_format.png")
  need(browser.until("(() => { const v = document.querySelector('.sample video'); return v && !v.paused && v.muted && v.currentTime > 0.3; })()", 60),
       f"the sample plays by itself, without sound: {browser.value(told)}")
  time.sleep(1)
  browser.run("window.seeks = {};")
  time.sleep(4)
  said = browser.value("JSON.stringify(seeks)")
  need(browser.value("Object.values(seeks).every((s) => s.length < 3)"), f"the cameras rest while nobody does anything: {said}")
  browser.picture(out / "moving_sample.png")
  return failed


def judge(pictures: list, lead: list) -> tuple[str, str]:
  """What there is to say about a camera's pictures over the end of the second minute, each with when it was seen and its time in the drive,
  and what is wrong with them."""
  gaps = [(b[0] - a[0], a[1] < 121 and b[1] > 119.5) for a, b in itertools.pairwise(pictures)]
  gap, elsewhere = max((g for g, end in gaps if end), default=1e9), max((g for g, end in gaps if not end), default=0)
  jump = max((b[1] - a[1] for a, b in itertools.pairwise(pictures)), default=1e9)
  off = sorted(abs(t - n[1] - (when - n[0]) / 1000) for when, t in pictures for n in [min(lead, key=lambda f, when=when: abs(f[0] - when))]) if lead else []
  crossed = bool(pictures) and pictures[0][1] < 120 < pictures[-1][1]
  middle = off[len(off) // 2] if off else None
  if not pictures:
    return "0 pictures", "shows nothing"
  trouble = "isn't smooth or not in step" if not crossed or gap > max(250, 1.5 * elsewhere) or (middle is not None and middle > 0.25) else ""
  if not trouble and elsewhere > 500:
    trouble = "can't be judged: this machine is too slow for it"
  return (f"{len(pictures)} pictures, longest gap {gap:.0f} ms at the end of the minute and {elsewhere:.0f} ms elsewhere, largest step {1000 * jump:.0f} ms, " +
          f"off by {-1 if middle is None else 1000 * middle:.0f} ms, over the end of a minute: {crossed}", trouble)


def check(folder: Path, out: Path, iphone: bool, only: str = "") -> int:
  out.mkdir(parents=True, exist_ok=True)
  site, failed = serve(folder), []
  browser = Browser(iphone)
  try:
    browser.call("POST", "/url", {"url": f"{site}/?token={VIEWER}"})
    browser.until("document.body.innerText.includes('Drives')")
    print("agent:", browser.value("navigator.userAgent"), "vendor:", browser.value("navigator.vendor"), flush=True)
    print("HEVC:", browser.value("document.createElement('video').canPlayType('video/mp4; codecs=\"hvc1.1.6.L150.B0\"')"), flush=True)
    browser.picture(out / "app.png")
    not_ours(browser, out)
    if only != "moving":
      failed += links(browser, site, folder, out, iphone)
    failed += moving(browser, site, folder, out)
    if not only:
      plain(browser, site)
    for name, layout, views, quality in () if only else (("single", "single", ["road"], "auto"), ("grid", "grid", ["road", "wide", "cabin"], "auto"),
                                         ("pip", "pip", ["road", "cabin"], "sd"),
                                         ("original", "single", ["wide"], "original"),
                                         ("archive_grid", "grid", ["road", "wide", "cabin"], "auto"),
                                         ("archive_original", "single", ["wide"], "original")):
      print(f"--- {name}", flush=True)
      browser.run(f"localStorage.setItem('whiskers-player', {json.dumps(json.dumps({'layout': layout, 'views': views, 'quality': quality, 'muted': True}))});")
      browser.call("POST", "/url", {"url": f"{site}/?{name}#/{'archive' if name.startswith('archive') else 'drive'}/{DRIVE}"})
      if not browser.until(f"document.querySelectorAll('.stage video').length === {len(views)}"):
        failed.append(f"{name}: the page doesn't come")
        continue
      if not browser.until("[...document.querySelectorAll('.stage video')].every((v) => v.readyState > 0)"):
        failed.append(f"{name}: not every camera loads")
      browser.run(WATCH)
      if not browser.until("!document.querySelector('.stage').classList.contains('busy')", 20):
        failed.append(f"{name}: it looks as if it is loading before anybody plays it")
      if not browser.value("(() => { const s = document.querySelector('.stage'); s.scrollIntoView({block: 'center', behavior: 'instant'}); " +
                           "const r = s.getBoundingClientRect(); " +
                           "return document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)?.closest('button')?.className === 'big'; })()"):
        failed.append(f"{name}: the large Play button isn't on top of the picture")
      browser.picture(out / f"{name}_before.png")
      began = time.monotonic()
      print("started by", browser.start(".controls .tool"), flush=True)
      if not browser.until("seen[0].frames.length > 0 || seen[0].looks.length > 3", 45 if iphone else 30):
        failed.append(f"{name}: doesn't play: " + str(browser.value(
          "JSON.stringify([taps, plays, [...document.querySelectorAll('video')].map((v) => " +
          "[v.src, v.readyState, v.networkState, v.paused, v.currentTime, v.error && v.error.message])])")))
        browser.picture(out / f"{name}_failed.png")
        continue
      print(f"first picture after {time.monotonic() - began:.2f} s, {browser.value('plays.join()')}", flush=True)
      time.sleep(2)
      browser.run("window.first = seen[0].frames.length + seen[0].looks.length; " +  # to 1:55
                  "[...document.querySelectorAll('.row')].find((r) => r.innerText.includes('Bookmark')).click();")
      if not browser.until("Number(document.querySelector('.timeline').getAttribute('aria-valuenow')) >= 116 && " +
                           "seen[0].frames.length + seen[0].looks.length > first + 5"):
        failed.append(f"{name}: jumping doesn't work")
      browser.run("window.from = seen.map((s) => s.frames.length); window.fromLook = seen.map((s) => s.looks.length)")
      time.sleep(14)  # a picture of the screen stops the video for half a second, so that comes after
      logs = browser.value("seen.map((s, i) => ({view: s.view, waits: s.waits, before: from[i], frames: s.frames.slice(from[i]), " +
                           "looks: s.looks.slice(fromLook[i])}))")
      browser.picture(out / f"{name}.png")
      for log in logs:
        silent = not log["frames"] and not log["before"]
        what, trouble = judge(log["looks"] if silent else log["frames"], logs[0]["frames"] or logs[0]["looks"])
        print(f"{log['view']}: {what}, waits {log['waits']}{', looked at, as the browser told nothing' if silent else ''}", flush=True)
        if trouble:
          failed.append(f"{name}: {log['view']} {trouble}")
  finally:
    browser.close()
  print("\n".join(failed) or "everything plays")
  return 1 if failed else 0


if __name__ == "__main__":
  if len(sys.argv) < 3 or sys.argv[1] not in ("make", "check"):
    raise SystemExit(__doc__)
  if sys.argv[1] == "make":
    shutil.rmtree(sys.argv[2], ignore_errors=True)
    make(Path(sys.argv[2]))
  else:
    sys.exit(check(Path(sys.argv[2]), Path(sys.argv[3]), "iphone" in sys.argv[4:], next((w for w in ("links", "moving") if w in sys.argv[4:]), "")))
