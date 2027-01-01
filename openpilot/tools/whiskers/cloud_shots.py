#!/usr/bin/env python3
"""Pictures of WhiskersCloud, and a walk through everything it does: the viewer, signing in from the internet with a password and with passkeys, and the
web app on an iPhone's Home Screen, also when the connection goes away, a computer's window with its mouse and keyboard, the archive on the operator's
PC, also when that is off, and links and video formats, as their owner and as a visitor see them. The real server and the PC's real service, with
made-up drives. Chrome plays the phone that keeps the passkey, and nothing outside this computer is asked.

  python openpilot/tools/whiskers/cloud_shots.py out/               # needs ffmpeg, openssl and Chrome or Chromium, or CHROME=/path/to/one
  python openpilot/tools/whiskers/cloud_shots.py out/ app           # only that part: viewer, account, app, desktop, archive, away or sharing

Fails if a page scrolls sideways, has a script error or something too small for a thumb, doesn't say what it should, or loses what was typed or chosen.
"""
from __future__ import annotations

import hashlib
import http.client
import itertools
import json
import math
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from unittest.mock import patch

from openpilot.tools.whiskers import fake_drives
from openpilot.tools.whiskers.browser import COMPUTER, PHONE, READY, SIDEWAYS, SMALL, Page, chrome, find_browser, running, shoot
from openpilot.tools.whiskers.cloud import account, cut, desktop, server, store
from openpilot.tools.whiskers.pipeline import archive_service
from openpilot.tools.whiskers.pipeline.archive import MARKER
from openpilot.whiskers.tests import cloud_media as made

DEVICE, VIEWER = "d" * 43, "v" * 43
HOST, OWNER, PASSWORD, NEW_PASSWORD = "whiskers-cloud.example", "someone.with.a.long.name@example.com", "correct horse battery", "a new long password"
SITE = f"https://{HOST}"
MARKED, OLDEST = "0000000a--bbbbbbbbbb", "00000001--aaaaaaaaaa"
LONG_NAME = "The long way home from the coast with a stop at the store and then the scenic road"[:80]
FFMPEG = made.complete() or fake_drives.FFMPEG  # links and formats take more than openpilot's own can do
TALK = "0000000b--dddddddddd"  # three cameras that look different, and sound
SMALL_ONLY = "0000000c--dddddddddd"  # the same, as the 3X sends it first: only the small video of the road
LONG = "0000000d--dddddddddd"  # ten minutes of that
DROVE = ((12, 48.5), (55, 72))  # where WhiskersPilot was on in it, by its logs. The long one has its first minute ten times
# where the driver touched the wheel and the pedals in it: a brake that ends the first stretch, and a nudge and the gas during the others
PRESSED = {"left": ((30, 30.6),), "right": ((60, 60.6),), "gas": ((58, 59),), "brake": ((48.7, 49.3),)}
ONLY_THERE, COMING, SECRET = "00000000--eeeeeeeeee", "00000002--aaaaaaaaaa", "s" * 43  # in the archive on the PC
KINDS = ("bookmark", "hardBraking", "strongTakeover", "jolt", "takeControl", "factoryWarning", "factoryBraking", "factoryAebLost", "openpilotWarning")
#         days ago, hour, minutes besides the last 20 seconds, look, miles, share by WhiskersPilot, marks, kept
DRIVES = ((1, 17.7, 23, "dusk", 14.2, 0.94, ("bookmark",), True), (1, 8.1, 26, "rain", 13.9, 0.71, ("hardBraking", "takeControl", "takeControl"), False),
          (2, 21.3, 11, "night", 5.3, 1.0, (), False), (4, 13.5, 64, "day", 61.8, 0.97, ("bookmark", "bookmark", "factoryBraking"), True),
          (4, 9.2, 8, "day", 3.1, 0.0, (), False), (6, 18.0, 27, "dusk", 14.4, 0.89, ("jolt",), False), (9, 22.6, 8, "night", None, 0, (), False),
          (12, 12.2, 41, "rain", 33.0, 0.83, ("factoryWarning",), False))
STATUS = {"free": 84_675_137_536, "version": "1.0.1", "branch": "whiskerspilot", "waiting": 3}
NOTCH = {"top": 59, "bottom": 34}
IPHONE, IPHONE_SE = (393, 852), (375, 667)
# what a browser leaves of the usual screens, with the fewest cards next to each other and the smallest width of the video there
WINDOWS = ((1440, 789, 4, 740), (1920, 969, 5, 1020), (2560, 1329, 6, 1480))
KEYS = {"Space": (" ", 32), "ArrowRight": ("ArrowRight", 39), "ArrowDown": ("ArrowDown", 40), "Enter": ("Enter", 13)}
FORMATS = """(() => {  // the names of the formats next to the layouts that can really be seen there
  const row = document.querySelector('.layouts'), box = row.getBoundingClientRect(), all = [...row.querySelectorAll('.as-format')];
  return all.filter((b) => { const r = b.querySelector('.sketch > span').getBoundingClientRect();
    return r.width > 10 && r.height > 10 && r.left >= box.left - 1 && r.right <= box.right + 1; }).map((b) => b.getAttribute('aria-label')); })()"""
KEPT = """navigator.serviceWorker.ready.then(() => caches.keys()).then(async (all) => {
  for (const name of all) if (name.includes('shell') && await (await caches.open(name)).match('/app.js')) return true;
  return false; })"""
INSETS = """(() => { const e = document.createElement('i');
  e.style.cssText = 'position:fixed;padding:env(safe-area-inset-top) 0 env(safe-area-inset-bottom)';
  document.body.append(e);
  const style = getComputedStyle(e), found = [parseFloat(style.paddingTop), parseFloat(style.paddingBottom)];
  e.remove();
  return found; })()"""
VIDEOS = """[...document.querySelectorAll('.stage video')].map((v) => { const q = v.getVideoPlaybackQuality(), b = v.buffered;
  const has = [...Array(b.length).keys()].map((i) => b.start(i).toFixed(1) + '-' + b.end(i).toFixed(1)).join(' ');
  return `${v.parentNode.dataset.view} at ${v.currentTime.toFixed(2)}, ready ${v.readyState}, ${v.paused ? 'paused' : 'playing'}, ` +
    `${v.seeking ? 'seeking, ' : ''}has ${has}, ${q.totalVideoFrames} pictures, ${q.droppedVideoFrames} dropped ${v.error?.message ?? ''}`;
  }).join('; ')"""
ON_TOP = """(() => { const r = document.querySelector('.stage').getBoundingClientRect();
  return document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)?.closest('button')?.className === 'big'; })()"""  # what a finger would hit
# Chrome with the manners of an iPhone: it says it is Apple's, plays HLS itself, as Chrome can by now, and allows sound only to a video whose play() was
# called in a press. Not Apple's own player, but the same code of ours, and a Mac isn't always to be had
AS_APPLE = """if (location.protocol.startsWith('http') && !window.refused_) {
  Object.defineProperty(navigator, 'vendor', {get: () => 'Apple Computer, Inc.'});
  Object.defineProperty(navigator, 'maxTouchPoints', {get: () => 5});
  window.refused_ = 0;
  let pressed = false;
  const allowed = new WeakSet(), play = HTMLMediaElement.prototype.play;
  addEventListener('click', (e) => { if (e.isTrusted) { pressed = true; setTimeout(() => { pressed = false; }, 0); } }, true);
  HTMLMediaElement.prototype.play = function () {
    if (pressed) allowed.add(this);
    if (this.muted || allowed.has(this)) return play.call(this);
    refused_++;
    return Promise.reject(new DOMException('not in a press', 'NotAllowedError'));
  };
}"""
DRAWN = """(() => { const c = document.querySelector('canvas.film'), d = c.getContext('2d').getImageData(0, c.height >> 1, c.width, 1).data;
  return d.some((x, i) => i % 4 === 0 && x > 40); })()"""  # whether there are pictures on the editor's line
INSIDE = """(() => { const r = document.querySelector('.cinema .stage').getBoundingClientRect();
  return [...document.querySelectorAll('.cinema video')].map((v) => v.getBoundingClientRect())
    .every((v) => v.height > 40 && v.top >= r.top - 1 && v.bottom <= r.bottom + 1 && v.left >= r.left - 1 && v.right <= r.right + 1); })()"""
EVEN = """[...document.querySelectorAll('.link .actions, .format .actions, .columns .actions, dialog.ready .actions')].every((row) => {
  if (!row.checkVisibility()) return true;
  const rows = {}, r = row.getBoundingClientRect();
  for (const b of row.children) if (b.checkVisibility()) (rows[Math.round(b.getBoundingClientRect().top)] ||= []).push(b.getBoundingClientRect());
  const all_ = Object.values(rows);
  return all_.length < 2 || all_.every((all) => all.at(-1).right > r.right - 2 && all[0].left < r.left + 2); })"""  # no button alone beside nothing
PLACE = "Number(document.querySelector('.timeline').getAttribute('aria-valuenow'))"
COVERED = """(() => { const box = (s) => document.querySelector(s).getBoundingClientRect(), tab = box('#tabs a'), wrong = [];
  if (box('.brand').top < TOP) wrong.push('the brand is under the clock');
  if (tab.bottom > innerHeight - BOTTOM + 0.5) wrong.push('the tabs are under the home bar');
  if (tab.height < 48) wrong.push('the tabs are too low');
  const shown = [...document.querySelectorAll('main *')].filter((e) => e.checkVisibility()).map((e) => e.getBoundingClientRect()).filter((r) => r.height);
  if (Math.max(...shown.map((r) => r.bottom)) > box('#tabs').top) wrong.push('the end of the page is under the tabs');
  return wrong; })()"""


# *** made-up drives, sent as the 3X sends them ***

def record(drive: str) -> dict:
  """What researchd writes next to a drive, with every kind of mark that it knows."""
  marks = [{"kind": kind, "segment": 0, "seconds": 5.0 + 6 * i} for i, kind in enumerate(KINDS)]
  marks[1]["value"] = 5.2
  marks += [{"kind": "modeChanged", "segment": 1, "seconds": 62.0, "detail": "WhiskersSmoothStops: True to False"},
            {"kind": "recordingIncomplete", "segment": 1, "seconds": 70.0, "detail": "ecamera.hevc, rlog.zst"}]
  names = ("WhiskersMapCurves", "WhiskersSmoothStops", "WhiskersLongFollow", "WhiskersStopAhead", "WhiskersGreenLight", "WhiskersRainIce", "WhiskersFastGPS",
           "WhiskersNightScreen", "WhiskersCloud", "WhiskersVoiceCommands", "WhiskersSetSpeedButtons", "WhiskersBlindTest")
  features = json.dumps({**{name: i % 4 != 3 for i, name in enumerate(names)}, "WhiskersCloudVideo": "auto"})
  track = [[32.73 + 0.0003 * i + 0.002 * math.sin(i / 9), -117.165 + 0.0004 * i * math.sin(i / 25)] for i in range(120)]
  return {"format": 1, "drive": drive, "started": "2026-12-20T17:00:00+00:00", "seconds": 80, "marks": marks, "track": track,
          "mode": {"preset": "", "openpilotLongitudinal": True, "driverMonitoring": False, "personality": "standard", "features": features, "oldDEPRECATED": 1},
          "state": {"car": "HYUNDAI_SONATA", "forkVersion": "0.1.0", "commit": "0123456789abcdef"},
          "summary": {"seconds": 80, "meters": 1610, "engagedMeters": 1290, "stops": 1}}


def make_videos(folder: Path) -> dict:
  """20 seconds of each kind of day, and a whole minute."""
  folder.mkdir(parents=True, exist_ok=True)
  wanted = {**{look: (folder / f"{look}.ts", 20, look) for look in fake_drives.LOOKS}, "minute": (folder / "minute.ts", 60, "dusk")}
  with ThreadPoolExecutor(3) as pool:
    list(pool.map(lambda v: v[0].exists() or fake_drives.write_video(*v), wanted.values()))
  raw = folder / "minute.h264"
  if not raw.exists():  # openpilot's ffmpeg has no writer for h264, and as raw video the same bytes come out
    subprocess.run([fake_drives.FFMPEG, "-v", "error", "-i", str(wanted["minute"][0]), "-an", "-c", "copy", "-f", "rawvideo", str(raw)], check=True)
  return {"raw": raw.read_bytes(), **{name: path.read_bytes() for name, (path, _, _) in wanted.items()}}


def fill_cloud(web: server.Server, videos: dict) -> None:
  def send(method: str, path: str, body: bytes) -> None:
    connection = http.client.HTTPConnection("127.0.0.1", web.server_address[1], timeout=60)
    connection.request(method, "/api/device/" + path, body, {"Authorization": f"Bearer {DEVICE}"})
    answer = connection.getresponse()
    assert answer.status == 200, (path, answer.status, answer.read())
    connection.close()

  def upload(drive: str, rel: str, data: bytes, when: float, keep: bool = False) -> None:
    sha = hashlib.sha256(data).hexdigest()
    send("PUT", f"upload/{drive}/{rel}?size={len(data)}&sha256={sha}&time={when}{'&keep=1' if keep else ''}", data)

  now = time.time()  # noqa: TID251
  midnight = time.mktime((*time.localtime(now)[:3], 0, 0, 0, 0, 0, -1))
  for i, (days, hour, minutes, look, miles, by, kinds, keep) in enumerate(reversed(DRIVES), 1):
    drive, when = f"{i:08x}--{'a' * 10}", midnight - days * 86400 + hour * 3600
    about = {"seconds": minutes * 60 + 20, "marks": [{"kind": kind, "segment": 1, "seconds": 90.0 + 30 * n} for n, kind in enumerate(kinds)]}
    if miles is not None:
      about["summary"] = {"seconds": about["seconds"], "meters": miles * 1609.344, "engagedMeters": by * miles * 1609.344}
    upload(drive, "record.json", json.dumps(about).encode(), when, keep)
    for minute in (0, minutes):
      upload(drive, f"{minute}/qcamera.ts", videos[look], when)
  when = min(midnight + 12 * 3600, now - 900)
  upload(MARKED, "record.json", json.dumps(record(MARKED)).encode(), when)
  upload(MARKED, "report.html", b"<!doctype html><style>body{background:#0b1226;color:#fff;font:16px sans-serif}</style><h1>Two minutes</h1>", when)
  upload(MARKED, "0/qcamera.ts", videos["minute"], when)
  upload(MARKED, "1/qcamera.ts", videos["dusk"], when)
  upload(MARKED, "0/qlog.zst", b"log" * 200_000, when)
  for view in ("wide", "cabin"):  # the compressed copies that encode.py makes
    folder = web.store.drives / MARKED / "view" / "0"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{view}.hd.h264").write_bytes(videos["raw"])
  send("POST", "status", json.dumps(STATUS).encode())
  for angle in range(3):
    send("POST", "settings", json.dumps({"settings": {"WhiskersTightTurnAngle": angle}}).encode())


def fill_archive(disk: Path, videos: dict) -> None:
  """As archive.py leaves it: one drive that the cloud has too, one that it has no more, and one that is still being copied."""
  def put(name: str, data: bytes) -> None:
    (disk / name).parent.mkdir(parents=True, exist_ok=True)
    (disk / name).write_bytes(data)
  put(MARKER, b"")
  now = time.time()  # noqa: TID251
  for drive, days, look, miles in ((MARKED, 0, "dusk", 1.0), (ONLY_THERE, 40, "rain", 23.4), (COMING, 9, "night", 5.3)):
    about = {**record(drive), "started": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(now - days * 86400 - 900))}
    about["summary"] = {"seconds": 80, "meters": miles * 1609.344, "engagedMeters": 0.9 * miles * 1609.344, "stops": 1}
    put(f"{drive}/files/record.json", json.dumps(about).encode())
    put(f"{drive}/files/0/qcamera.ts", videos["minute"])
    put(f"{drive}/files/1/qcamera.ts", videos[look])
  put(f"{MARKED}/files/report.html", b"<!doctype html><style>body{background:#0b1226;color:#fff}</style><h1>Two minutes</h1>")
  for view in ("road", "wide", "cabin"):
    for size in ("hd", "sd")[:1 if view == "road" else 2]:
      put(f"{MARKED}/view/0/{view}.{size}.h264", videos["raw"])
  # which this Chrome can't play. Its pictures name a header that isn't there, or a newer ffmpeg makes a black video of them
  put(f"{ONLY_THERE}/files/0/ecamera.hevc", made.hevc().replace(bytes([38, 1, 0xAF]), bytes([38, 1, 0x97])))
  put(f"{COMING}/files/1/fcamera.hevc.partial", b"half")
  for drive in (MARKED, ONLY_THERE, COMING):
    rels = [p.relative_to(disk / drive).as_posix() for p in (disk / drive).rglob("*") if p.is_file() and p.suffix != ".partial"]
    hashes = {rel.replace("files/", "", 1): hashlib.sha256((disk / drive / rel).read_bytes()).hexdigest() for rel in rels}
    put(f"{drive}/sha256.json", json.dumps(hashes).encode())


def make_film(folder: Path, videos: Path) -> Path:
  """A drive of a minute and a half with three cameras that can be told apart, and with sound that comes and goes.
  videos: where make_videos() has put its own."""
  if folder.is_dir():
    return folder
  new = folder.with_name("film-new")

  def one(minute: int, seconds: int, view: str, look: str) -> None:
    source, shown = ["-i", str(videos / f"{look}.ts")], "loop=loop=-1:size=400,setpts=N/20/TB"
    encode = ["-vf", shown, "-t", str(seconds), "-c:v", "libx264", "-preset", "veryfast", "-bf", "0", "-sc_threshold", "0", "-r", "20", "-threads", "2"]
    copies = new / "view" / str(minute)
    copies.mkdir(parents=True, exist_ok=True)
    for name, height in (("hd", 802), ("sd", 400))[:1 if view == "road" else 2]:  # as encode.py makes them
      made.ffmpeg(FFMPEG, *source, "-an", "-vf", f"{shown},scale={cut.COPIES[name][0]}:{height},setsar=1,format=yuv420p", "-t", str(seconds), "-r", "20",
                  *cut.copy_options(name), "-threads", "2", "-f", "h264", str(copies / f"{view}.{name}.h264"))
    if view != "road":
      return
    small = new / "files" / str(minute) / "qcamera.ts"
    small.parent.mkdir(parents=True, exist_ok=True)
    talk = "0.6*sin(2*PI*(180+60*sin(t*3))*t)*abs(sin(t*2.1))*between(mod(t,18),2,13)"
    made.ffmpeg(FFMPEG, *source, "-f", "lavfi", "-i", f"aevalsrc='{talk}':s=16000:d={seconds}", "-map", "0:v", "-map", "1:a", *encode, "-g", "15",
                "-c:a", "aac", "-b:a", "32k", "-output_ts_offset", str(60 * minute + 5), "-muxdelay", "0", "-muxpreload", "0", "-f", "mpegts", str(small))
  shutil.rmtree(new, ignore_errors=True)
  jobs = [(minute, seconds, *camera) for minute, seconds in ((0, 60), (1, 30)) for camera in (("road", "dusk"), ("wide", "day"), ("cabin", "night"))]
  with ThreadPoolExecutor(3) as pool:
    list(pool.map(lambda job: one(*job), jobs))
  (new / "files" / "record.json").write_text(json.dumps({**record(TALK), "seconds": 90}))
  for minute, seconds in ((0, 60), (1, 30)):
    presses = {kind: [(a + 5, b + 5) for a, b in held] for kind, held in PRESSED.items()}
    (new / "files" / str(minute) / "qlog.bz2").write_bytes(made.qlog([(a + 5, b + 5) for a, b in DROVE], 60 * minute + 5, seconds, presses=presses))
  new.rename(folder)
  return folder


def put_film(film: Path, data: store.Store | None = None, disk: Path | None = None) -> None:
  """Into the cloud, or into the archive."""
  if data is not None:
    shutil.copytree(film, data.drives / TALK)
    rels = [p.relative_to(film / "files").as_posix() for p in (film / "files").rglob("*") if p.is_file()]
    files = {rel: {"size": (film / "files" / rel).stat().st_size, "sha256": ""} for rel in rels}
    store.write_json(data.drives / TALK / "meta.json", {"time": time.time() - 7200, "title": "Coffee run", "files": files,  # noqa: TID251
                                                        "durations": {"0": 60.0, "1": 30.0}})
  if disk is not None:
    shutil.copytree(film, disk / TALK)
    hashes = {p.relative_to(film).as_posix().replace("files/", "", 1): hashlib.sha256(p.read_bytes()).hexdigest() for p in film.rglob("*") if p.is_file()}
    (disk / TALK / "sha256.json").write_text(json.dumps(hashes))


def put_small(film: Path, data: store.Store) -> None:
  shutil.copytree(film / "files", data.drives / SMALL_ONLY / "files")
  rels = [p.relative_to(film / "files").as_posix() for p in (film / "files").rglob("*") if p.is_file()]
  files = {rel: {"size": (film / "files" / rel).stat().st_size, "sha256": ""} for rel in rels}
  store.write_json(data.drives / SMALL_ONLY / "meta.json", {"time": time.time() - 3600, "title": "Just now", "files": files,  # noqa: TID251
                                                            "durations": {"0": 60.0, "1": 30.0}})


def put_long(film: Path, data: store.Store) -> None:
  """Ten minutes, with a mark at 5:00."""
  names = [p.relative_to(film) for p in film.rglob("*") if p.is_file() and p.parent.name == "0"]
  for minute in range(10):
    for name in names:
      target = data.drives / LONG / name.parent.parent / str(minute) / name.name
      target.parent.mkdir(parents=True, exist_ok=True)
      shutil.copyfile(film / name, target)
  about = {**record(LONG), "seconds": 600, "marks": [{"kind": "bookmark", "segment": 5, "seconds": 300.0}]}
  (data.drives / LONG / "files" / "record.json").write_text(json.dumps(about))
  folder = data.drives / LONG / "files"
  files = {p.relative_to(folder).as_posix(): {"size": p.stat().st_size, "sha256": ""} for p in folder.rglob("*") if p.is_file()}
  store.write_json(data.drives / LONG / "meta.json", {"time": time.time() - 3 * 86400, "title": "To the lake", "files": files,  # noqa: TID251
                                                      "durations": {str(minute): 60.0 for minute in range(10)}})


def the_pc(folder: Path, data: store.Store, port: int = 0) -> archive_service.ArchiveServer:
  shelf = archive_service.Shelf(folder / "archive-cache", lambda: folder / "disk", lambda: {ONLY_THERE: {"driver": "robin"}})
  pc = archive_service.ArchiveServer("127.0.0.1", port, shelf, SECRET, {"127.0.0.1"}, lambda _: None, lambda: False, FFMPEG)
  store.write_json(data.root / desktop.CONFIG, {"address": "127.0.0.1", "port": pc.server_address[1], "token": SECRET})
  pc.start()
  return pc


class PublicServer(server.PublicServer):
  """The one for the internet, with a certificate that only this browser accepts. Tailscale does that part on the real one. down: as with no signal.
  slow: the path of a file that takes a while."""
  quiet, down, slow = True, False, ""

  def process_request(self, request, client_address):
    if self.down:
      return self.shutdown_request(request)
    return super().process_request(request, client_address)


def public_server(folder: Path, data: store.Store) -> PublicServer:
  certificate, key = folder / "certificate.pem", folder / "key.pem"
  subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "2", "-subj", f"/CN={HOST}",
                  "-addext", f"subjectAltName=DNS:{HOST}", "-keyout", str(key), "-out", str(certificate)], check=True, capture_output=True)
  owner = account.Account(folder)
  owner.set_password(PASSWORD, OWNER)
  web = PublicServer(0, data, {"device": DEVICE, "viewer": VIEWER}, HOST, owner)

  class Handler(web.RequestHandlerClass):
    def do_GET(self) -> None:
      if self.path == self.server.slow:
        time.sleep(1.5)
      super().do_GET()
  web.RequestHandlerClass = Handler
  context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
  context.load_cert_chain(certificate, key)
  web.socket = context.wrap_socket(web.socket, server_side=True, do_handshake_on_connect=False)  # in the connection's own thread
  return web


def private_server(data: store.Store) -> server.Server:
  web = server.Server("127.0.0.1", 0, data, {"device": DEVICE, "viewer": VIEWER})
  web.quiet = True
  return web


# *** what somebody does ***

def login(password: str) -> str:
  return f"document.getElementById('name').value = {json.dumps(OWNER)}; document.getElementById('password').value = {json.dumps(password)}; " + \
         "document.getElementById('submit').click()"


def press(text: str, inside: str = "") -> str:
  return f"[...document.querySelectorAll({json.dumps(inside + ' button')})].find((b) => b.innerText.trim() === {json.dumps(text)}).click()"


def change_password(current: str, new: str) -> str:
  return f"current.value = {json.dumps(current)}; fresh.value = {json.dumps(new)}; " + press("Change password")


def answer(text: str, typed: str = "") -> str:
  """For the question that is on the page."""
  return (f"document.querySelector('dialog input').value = {json.dumps(typed)}; " if typed else "") + press(text, "dialog")


def with_passkeys(page: Page) -> None:
  page.call("Network.enable")
  page.call("Network.setExtraHTTPHeaders", headers={"X-Forwarded-For": "203.0.113.5"})  # as Tailscale does
  page.call("WebAuthn.enable")
  page.call("WebAuthn.addVirtualAuthenticator", options={"protocol": "ctap2", "transport": "internal", "hasResidentKey": True, "hasUserVerification": True,
                                                         "isUserVerified": True, "automaticPresenceSimulation": True})


def internet(program: str, web: PublicServer):
  return chrome(program, f"--host-resolver-rules=MAP {HOST}:443 127.0.0.1:{web.server_address[1]}", "--ignore-certificate-errors")


class Part:
  def __init__(self, program: str, out: Path, videos: dict):
    self.program, self.out, self.videos = program, out, videos
    self.failed: list[str] = []

  def expect(self, right: bool, what: str) -> None:
    if not right:
      self.failed.append(what)

  def until(self, page: Page, script: str, what: str, seconds: float = 15.0) -> None:
    end = time.monotonic() + seconds
    while not page.run(script):
      if time.monotonic() > end:
        return self.failed.append(what + (": " + str(page.run(VIDEOS)) if "video" in script else ""))
      time.sleep(0.1)

  def cameras(self, page: Page, shot, name: str = "cameras") -> None:
    """Every layout, with all cameras on the same time."""
    for layout, views in (("pip", 3), ("side", 3), ("grid", 3), ("single", 1)):
      page.run(f"document.querySelector('[data-layout={layout}].tool').click()")
      if layout == "pip":
        page.run("[...document.querySelectorAll('.cameras .chip')].forEach((c) => { if (c.getAttribute('aria-pressed') !== 'true') c.click(); })")
      self.expect(page.run("document.querySelectorAll('.stage video').length") == views, f"{layout} doesn't show {views} cameras")
      if views == 3:  # the first time in the second minute, of which only the road was filmed
        self.until(page, "[...document.querySelectorAll('.stage video')].every((v) => v.readyState > 0 && !v.error)",
                   f"a camera of {layout} breaks where it has nothing", 10)
        page.run("document.querySelector('.tool[aria-label^=Play]')?.click(); " +
                 "[...document.querySelectorAll('.row')].find((r) => r.innerText.includes('Hard braking')).click()")
        self.until(page, "(() => { const t = [...document.querySelectorAll('.stage video')].map((v) => v.currentTime); " +
                         "return t.every((x) => x > 8.5 && Math.abs(x - t[0]) < 0.2); })()",
                   f"the cameras of {layout} aren't on the same time", 20)
        shot(f"{name}_{layout}", "", "Hard braking", PHONE)
        page.run("window.scrollTo(0, 0)")
        if layout == "pip":
          page.run("document.querySelector('.tile-view:not(.lead) video').click()")
          self.expect(page.run("document.querySelector('.lead').dataset.view") != "road", "pressing a small camera doesn't make it the large one")
          page.run("document.querySelector('.tile-view[data-view=road] video').click()")


class Viewer(Part):
  """Over Tailscale, with its token: every page and what can be done on it."""

  def run(self, folder: Path) -> None:
    webs = [private_server(store.Store(folder / name, store.GB, 0)) for name in ("cloud", "empty")]
    with chrome(self.program) as port, running(webs[0]) as full, running(webs[1]) as empty:
      fill_cloud(webs[0], self.videos)
      page = Page(port)
      shot = partial(shoot, page, self.out, self.failed, thumbs=True)
      page.show(f"{full}/?token={VIEWER}", PHONE, False)  # sets the cookie
      page.wait_for("9 drives")
      for width in (SMALL, PHONE, COMPUTER):
        shot("drives", full, "9 drives", width)
        shot("drive", f"{full}/#/drive/{MARKED}", "Part of the recording is missing", width, False,
             "document.querySelectorAll('details').forEach((d) => { d.open = true; })", "Smooth stops")
        self.expect(not re.search(r"\{\s*\"|DEPRECATED|undefined|NaN|\bnull\b", page.run("document.body.innerText")), f"drive at {width}: raw data on the page")
        shot("status", f"{full}/#/status", "Settings backups", width)
      search = "const s = document.querySelector('input[type=search]'); s.value = %s; s.dispatchEvent(new Event('input'))"
      shot("drives_search", full, "9 drives", PHONE, False, search % '"braked by itself"', "61.8 mi")
      self.expect(page.run("document.querySelectorAll('.drive').length") == 2, "the search for an event doesn't find the two drives that have it")
      shot("drives_no_match", full, "9 drives", PHONE, False, search % '"nothing like this"', "No drive matches")
      shot("drives_kept", full, "9 drives", COMPUTER, False, press("Kept"), "61.8 mi")
      self.expect(page.run("document.querySelectorAll('.drive').length") == 2, "Kept doesn't show the two kept drives")
      page.run("const o = document.querySelector('select'); o.value = 'longest'; o.dispatchEvent(new Event('change'))")
      self.expect(page.run("document.querySelector('.drive').innerText.includes('61.8 mi')") is True, "the longest drive isn't the first")

      page.show(f"{full}/#/drive/{MARKED}", PHONE, False)
      page.wait_for("Hard braking")
      self.until(page, ON_TOP, "the large Play button isn't on top of the picture", 5)
      page.run("document.querySelector('.tool[aria-label=Play]').click()")
      self.until(page, "document.querySelector('video').currentTime > 0.3", "the video doesn't play")
      shot("drive_playing", "", "Hard braking", PHONE)
      page.run("[...document.querySelectorAll('.row')].find((r) => r.innerText.includes('A setting changed')).click()")  # at 1:02, so from 0:59
      self.expect(page.run(PLACE) in (58, 59, 60), "a mark doesn't go to a little before it")
      page.run("window.jumps = []; { const v = document.querySelector('video'); let last = null; " +
               "const each = (now, m) => { if (last !== null) jumps.push(now - last); last = now; v.requestVideoFrameCallback(each); }; " +
               "v.requestVideoFrameCallback(each); }")
      self.until(page, f"{PLACE} >= 62", "a mark at the end of a minute doesn't go on into the next one", 30)
      self.expect(page.run("Math.max(...jumps.slice(3))") < 400, "the picture stands still where a minute ends")
      page.run("document.querySelector('.keep').click()")
      self.until(page, "document.querySelector('.keep').innerText === 'Kept'", "Keep doesn't show")
      self.expect(page.run(PLACE) >= 62, "Keep restarts the video")
      self.cameras(page, shot)
      page.run("document.querySelector('[aria-label=\"Name and note\"]').click()")
      page.run("document.getElementById('title').value = 'To the lake'; document.getElementById('note').value = 'Rain at the end'")
      shot("drive_name", "", "Name and note", PHONE)
      page.run(press("Save", "dialog"))
      self.expect(page.wait_for("Rain at the end") and page.run("document.querySelector('h1').textContent") == "To the lake", "the name isn't shown")
      page.run(press("Save video"))
      shot("drive_save", "", "Around this moment", PHONE)
      self.expect(page.run("document.querySelector('dialog a').href.includes('from=')") is True, "a clip has no beginning")
      page.run(press("Cancel", "dialog"))
      page.run(press("Delete"))
      shot("drive_delete", "", "Delete this drive?", PHONE)
      page.run(answer("Delete"))
      self.expect(page.wait_for("8 drives"), "a deleted drive is still listed")
      self.expect(MARKED not in webs[0].store.names(), "Delete doesn't delete")
      shot("gone", f"{full}/#/drive/00000099--cccccccccc", "That isn't here")
      shot("status_deleted", f"{full}/#/status", "Recently deleted")
      page.run(press("Restore"))
      self.until(page, "!document.body.innerText.includes('Recently deleted')", "a restored drive is still listed as deleted")
      self.expect(webs[0].store.meta(MARKED).get("title") == "To the lake", "Restore doesn't bring the drive back")
      page.show(f"{empty}/?token={VIEWER}", PHONE, False)
      page.wait_for("No drives yet")
      for width in (SMALL, PHONE, COMPUTER):
        shot("empty", empty, "Your Own Cloud", width)
      shot("empty_status", f"{empty}/#/status", "Not heard from yet")



class Account(Part):
  """From the internet: every page and message of the account, in the order in which somebody gets to see them."""

  def run(self, folder: Path) -> None:
    data = store.Store(folder, store.GB, 0)
    web, filling = public_server(folder, data), private_server(data)
    with running(filling):
      fill_cloud(filling, self.videos)
    with running(web), internet(self.program, web) as port:
      page = Page(port)
      with_passkeys(page)

      def shot(name: str, url: str, text: str, width: int = PHONE, then: str = "", then_text: str = "") -> None:
        shoot(page, self.out, self.failed, name, url and SITE + url, text, width, False, then, then_text, thumbs=True)

      web.slow = "/login.js"
      page.show(f"{SITE}/login", PHONE, False)
      page.wait_for("Password")
      self.expect(page.run("typeof attempt") == "undefined", "the script of the sign-in page isn't late, so this proves nothing")
      page.run(login("not this one"))
      self.until(page, "typeof attempt === 'function'", "pressing Sign in before the page is complete breaks it")
      self.expect(page.run("document.getElementById('password').value") == "not this one", "what is typed before the page is complete is lost")
      web.slow = ""
      for width in (SMALL, PHONE, COMPUTER):
        shot("login", "/", "or with your password", width)
      shot("login_wrong", "/", "or with your password", PHONE, login("not this one"), "Wrong email or password.")
      page.run(login(PASSWORD))
      self.expect(page.wait_for("9 drives"), "the password doesn't sign in")
      shot("signed_in", "/", "Account", COMPUTER)
      shot("account_empty", "/#/account", "Add a passkey")
      shot("account_passkey_added", "", "Add a passkey", PHONE, press("Add a passkey"), "Not used yet")
      shot("account_passkey_twice", "", "Add a passkey", PHONE, press("Add a passkey"), "This device has a passkey already.")
      shot("account_password_wrong", "", "Change password", PHONE, change_password("not this one", NEW_PASSWORD), "The current password is wrong.")
      shot("account_password_changed", "", "Change password", PHONE, change_password(PASSWORD, NEW_PASSWORD), "Every other device is signed out.")
      shot("signed_out", "", "Sign out", PHONE, press("Sign out"), "or with your password")
      self.expect(page.run("caches.has('whiskers-data')") is False, "signing out leaves drives on the device")
      page.run(press("Sign in with a passkey"))
      self.expect(page.wait_for("9 drives"), "the passkey doesn't sign in")
      page.show(f"{SITE}/#/account", SMALL, False)
      page.wait_for("Last used")
      shot("account_rename", "", "Rename", SMALL, press("Rename"), "Name of this passkey")
      page.run(answer("Save", "The phone in my left pocket, not the old one"))
      for width in (SMALL, COMPUTER):
        shot("account", "" if width == SMALL else "/#/account", "left pocket", width)
      shot("login_again", "/login?again", "Sign in again to change passkeys")
      page.show(f"{SITE}/#/account", PHONE, False)
      page.wait_for("left pocket")
      shot("account_remove", "", "Remove", PHONE, press("Remove"), "Remove this passkey?")
      page.run(answer("Remove it"))  # which signs out what it signed in
      shot("account_passkey_removed", "", "or with your password")
      page.call("Network.clearBrowserCookies")
      page.show(f"{SITE}/login", PHONE, False)
      page.wait_for("or with your password")
      for _ in range(account.Limiter.PER_CLIENT):
        page.run(login("not this one"))
        page.wait_for("Wrong email or password.")
        page.run("document.getElementById('problem').textContent = ''")
      shot("login_too_many", "", "Password", PHONE, login(NEW_PASSWORD), "Too many tries. Wait 1 min, or use a passkey.")


class App(Part):
  """On an iPhone's Home Screen: no browser around it, the clock above and the home bar below it, and a connection that comes and goes."""

  def new_version(self, page: Page, web: PublicServer) -> None:
    """The pages that were kept come once more after an update. Somebody who was here before gets a line about it, and one tap brings the new ones."""
    line, first = "document.getElementById('notice').innerText.includes('New version')", web.RequestHandlerClass
    asked: list[str] = []
    self.expect(not page.run(line), "the first visit speaks of a new version")

    def serve(name: str) -> None:
      class Next(first):  # type: ignore[misc, valid-type]
        def send_page(self, page_):
          asked.append(page_[0])
          if page_[0] != "app.js":
            return super().send_page(page_)
          self.reply(200, (server.WEB / "app.js").read_bytes() + f"\nwindow.version_ = '{name}';\n".encode(), page_[1], {"Cache-Control": "private, no-cache"})
      asked.clear()
      web.RequestHandlerClass, web.web_version = Next, name * 12

    def told(what: str) -> None:
      if not page.wait_for("New version", 40):
        names = page.run("caches.keys().then((all) => all.join(' '))")
        self.failed.append(f"{what}: asked for sw.js {asked.count('sw.js')} times, for {len(asked)} files, keeps {names}, runs {page.run('window.version_')}")

    def reload(name: str) -> None:
      page.run("[...document.querySelectorAll('#notice button')].find((b) => b.innerText === 'Reload').click()")
      time.sleep(1.5)
      self.until(page, f"window.version_ === '{name}' && document.body.innerText.includes('9 drives')", "Reload doesn't bring the new version", 20)
      time.sleep(1)
      self.expect(not page.run(line), "the new version speaks of a new version")

    serve("b")
    page.show_as_is(f"{SITE}/?updated#/")
    told("a new version comes without a word")
    self.expect(page.run("window.version_ === undefined"), "the page changed by itself")
    self.look(page, "app_new_version", "Reload to use it.")
    for place in (f"#/drive/{MARKED}", f"#/edit/cloud/{MARKED}", "#/formats/new"):
      page.run(f"location.hash = '{place}'")
      time.sleep(0.8)
      self.expect(not page.run(line), f"the line about a new version is in the way at {place.split('/')[1]}")
    page.run("location.hash = '#/'")
    self.until(page, line, "the line about a new version doesn't come back")
    reload("b")
    serve("c")  # and on a phone so slow that the new version is there before the page's last script has run
    slow = page.call("Page.addScriptToEvaluateOnNewDocument", source="""if (window.ServiceWorkerContainer) {
      const at_once = ServiceWorkerContainer.prototype.register;
      ServiceWorkerContainer.prototype.register = function (...all) {
        for (window.held_ = performance.now() + 8000; performance.now() < window.held_;);
        return at_once.apply(this, all);
      };
    }""")["identifier"]
    page.show_as_is(f"{SITE}/?slow#/")
    time.sleep(1.5)
    page.call("ServiceWorker.enable")
    page.call("ServiceWorker.updateRegistration", scopeURL=f"{SITE}/")
    time.sleep(4)
    early = asked.count("sw.js")
    told("a slow phone doesn't notice a new version")
    self.expect(early > 0 and page.run("window.held_ > 0"), f"the slow phone wasn't slow: sw.js {early} times until then, so this proves nothing")
    page.call("Page.removeScriptToEvaluateOnNewDocument", identifier=slow)
    page.call("ServiceWorker.disable")
    reload("c")
    serve("d")  # and in one that was left open for days
    page.run("awake = 0; document.dispatchEvent(new Event('visibilitychange'))")
    told("an app that was left open doesn't notice a new version")
    serve("e")  # and once more before anybody has pressed Reload
    page.run("awake = 0; document.dispatchEvent(new Event('visibilitychange'))")
    self.until(page, "caches.has('whiskers-shell-eeeeeeeeeeee')", "the second new version isn't fetched", 40)
    time.sleep(2)
    told("the line goes away with the second new version")
    reload("e")
    serve("f")  # a page that is new already, while the kept ones are still old
    page.call("Network.setBypassServiceWorker", bypass=True)
    page.show_as_is(f"{SITE}/?fresh#/")
    self.until(page, "window.version_ === 'f'", "the page doesn't come past the kept ones", 20)
    self.until(page, "caches.keys().then((all) => all.includes('whiskers-shell-ffffffffffff') && !all.includes('whiskers-shell-eeeeeeeeeeee'))",
               "a new page doesn't bring its version", 40)
    time.sleep(2)
    self.expect(not page.run(line), "a page that is new speaks of a new version")
    page.call("Network.setBypassServiceWorker", bypass=False)

  def run(self, folder: Path) -> None:
    data = store.Store(folder, store.GB, 0)
    web, filling = public_server(folder, data), private_server(data)
    with running(filling):
      fill_cloud(filling, self.videos)
    with running(web), internet(self.program, web) as port:
      page = Page(port)
      with_passkeys(page)
      page.call("Page.addScriptToEvaluateOnNewDocument", source="Object.defineProperty(navigator, 'standalone', {value: true})")
      for (width, height), notch in ((IPHONE, NOTCH), (IPHONE_SE, {"top": 20, "bottom": 0})):
        self.screen(page, width, height, notch)
        page.show_as_is(f"{SITE}/login" if notch is NOTCH else f"{SITE}/login?again")
        self.look(page, f"app_login_{width}", "or with your password", tabs=False)
      self.screen(page, *IPHONE, NOTCH)
      problems = page.call("Page.getInstallabilityErrors")["installabilityErrors"]
      problems = [p for p in problems if p["errorId"] != "not-from-secure-origin"]  # that is this test's certificate
      self.expect(not problems, f"can't be installed: {problems}")
      manifest = page.call("Page.getAppManifest")
      self.expect(bool(manifest.get("data")) and not manifest["errors"], f"the manifest: {manifest['errors']}")

      page.show_as_is(f"{SITE}/login")
      page.wait_for("or with your password")
      page.run(login(PASSWORD))
      self.look(page, "app_drives", "9 drives")
      self.until(page, KEPT, "the app isn't kept for offline")
      self.new_version(page, web)
      page.show_as_is(f"{SITE}/#/drive/{MARKED}")
      self.look(page, "app_drive", "Hard braking")
      page.show_as_is(f"{SITE}/#/status")
      self.look(page, "app_status", "On your Home Screen")
      page.show_as_is(f"{SITE}/#/account")
      page.wait_for("Add a passkey")
      page.run(press("Add a passkey"))
      self.look(page, "app_account", "Not used yet")

      web.down = True
      page.run(change_password(PASSWORD, NEW_PASSWORD))
      self.look(page, "app_offline_account", "What you typed is still here.")
      self.expect(page.run("fresh.value") == NEW_PASSWORD, "the typed password is lost without a connection")
      page.show_as_is(f"{SITE}/")
      self.look(page, "app_offline_drives", "This is from")
      self.expect(page.run("document.querySelectorAll('.drive').length") == 9, "the drives aren't there without a connection")
      page.show_as_is(f"{SITE}/#/drive/{MARKED}")
      page.wait_for("Hard braking")
      page.run("document.querySelector('.keep').click()")
      self.look(page, "app_offline_kept", "1 change will be sent")
      self.expect(page.run("!document.querySelector('iframe') && document.body.innerText.includes('The report needs a connection')"),
                  "without a connection the report is a broken page")
      page.run("connection(true)")
      self.expect(page.run("document.querySelectorAll('iframe').length") == 1, "the report doesn't come back with the connection")
      page.show_as_is(f"{SITE}/#/drive/00000003--aaaaaaaaaa")
      self.look(page, "app_offline_never_seen", "There is no copy of this page")
      page.show_as_is(f"{SITE}/")  # closed and opened again
      self.expect(page.wait_for("1 change will be sent"), "what was chosen without a connection is forgotten")
      self.expect(not data.meta(MARKED)["keep"], "kept too early?")
      web.down = False
      page.run(press("Try now"))
      self.until(page, "!document.querySelector('.bar') && localStorage.getItem('whiskers-line') === '[]'",
                 "the change isn't sent when the connection is back", 25)
      self.expect(data.meta(MARKED)["keep"] is True, "the drive isn't kept on the server")

      with patch.object(web.store, "remove", side_effect=OSError("on purpose")), patch.object(sys, "excepthook"):
        page.show_as_is(f"{SITE}/#/drive/{OLDEST}")
        page.wait_for("All drives")
        self.until(page, "document.querySelector('.actions .danger') !== null", "no Delete")
        page.run(press("Delete"))
        page.wait_for("Delete this drive?")
        page.run(answer("Delete"))
        self.look(page, "app_failed", "didn't go through")
      page.run(press("Try again"))
      self.until(page, "!document.querySelector('.bar')", "trying again doesn't help")
      for _ in range(50):
        if OLDEST not in data.names():
          break
        time.sleep(0.1)
      self.expect(OLDEST not in data.names(), "trying again doesn't delete")

      page.show_as_is(f"{SITE}/#/account")
      page.wait_for("Sign out everywhere")
      page.run(press("Sign out"))
      page.wait_for("or with your password")
      web.down = True
      page.run(login(PASSWORD))
      self.look(page, "app_offline_login", "What you typed is still here", tabs=False)
      self.expect(page.run("document.getElementById('password').value") == PASSWORD, "the login's password is lost without a connection")
      page.show_as_is(f"{SITE}/")
      self.look(page, "app_offline_signed_out", "No connection", tabs=False)
      web.down = False
      self.until(page, "document.getElementById('passkeys')?.hidden === false", "the sign-in page doesn't come when the connection is back", 40)
      page.run(press("Sign in with a passkey"))
      self.expect(page.wait_for("8 drives"), "the passkey doesn't sign in on the Home Screen")

  @staticmethod
  def screen(page: Page, width: int, height: int, notch: dict) -> None:
    page.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=2, mobile=True)
    page.call("Emulation.setTouchEmulationEnabled", enabled=True)
    page.call("Emulation.setSafeAreaInsetsOverride", insets={**notch, "topMax": notch["top"], "bottomMax": notch["bottom"]})

  def look(self, page: Page, name: str, text: str, tabs: bool = True) -> None:
    """The screen as it is, at the top and at the end of the page. Nothing may be under the clock, the home bar or the tabs."""
    self.expect(page.wait_for(text), f"{name} doesn't say {text!r}")
    page.run(READY)
    notch = page.run(INSETS)
    self.expect(notch[0] > 0, f"{name}: the notch isn't there, so this proves nothing")
    time.sleep(0.5)
    page.screen(self.out / f"{name}.png")
    if tabs and notch[0] > 0:
      page.run("window.scrollTo(0, document.documentElement.scrollHeight)")
      time.sleep(0.3)
      if page.run("document.documentElement.scrollHeight > innerHeight + 40"):
        page.screen(self.out / f"{name}_end.png")
      found = page.run(COVERED.replace("TOP", str(notch[0])).replace("BOTTOM", str(notch[1])))
      self.failed += [f"{name}: {problem}" for problem in found]
      page.run("window.scrollTo(0, 0)")
    self.failed += [f"{name}: script error: {error}" for error in page.errors]
    page.errors.clear()


class Desktop(Part):
  """A computer: the window is used, the whole player is in it, and everything goes with a mouse and with the keyboard."""

  def run(self, folder: Path) -> None:
    data = store.Store(folder, store.GB, 0)
    web, filling = public_server(folder, data), private_server(data)
    with running(filling):
      fill_cloud(filling, self.videos)
    with running(web), internet(self.program, web) as port:
      page = Page(port)
      with_passkeys(page)
      page.call("Emulation.setFocusEmulationEnabled", enabled=True)
      for width, height, *_ in WINDOWS:
        page.size(width, height)
        page.show_as_is(f"{SITE}/login")
        self.look(page, f"desktop_login_{width}", "or with your password")
      page.run(login(PASSWORD))
      page.wait_for("9 drives")
      page.show_as_is(f"{SITE}/#/account")
      page.wait_for("Add a passkey")
      page.run(press("Add a passkey"))
      page.wait_for("Not used yet")
      data.change(OLDEST, title=LONG_NAME)
      for width, height, cards, video in WINDOWS:
        page.size(width, height)
        page.show_as_is(f"{SITE}/")
        self.look(page, f"desktop_drives_{width}", "9 drives")
        across = page.run("(() => { const all = [...document.querySelectorAll('.drive')].map((d) => d.getBoundingClientRect()); " +
                          "return all.filter((r) => r.top === all[0].top).length; })()")
        self.expect(across >= cards, f"only {across} cards next to each other at {width}")
        page.run("document.querySelector('[data-view=list]').click()")
        self.look(page, f"desktop_list_{width}", "9 drives")
        page.run("document.querySelector('[data-view=cards]').click()")
        page.show_as_is(f"{SITE}/#/drive/{MARKED}")
        self.look(page, f"desktop_drive_{width}", "Hard braking")
        wide, end = page.run("[document.querySelector('.stage').clientWidth, document.querySelector('.player').getBoundingClientRect().bottom]")
        self.expect(wide >= video, f"the video is only {wide} wide at {width}")
        self.expect(end <= height, f"the controls of the player are below the window at {width}")
        seen = page.run(FORMATS)
        self.expect(seen == ["All cameras", "Upright for phones"], f"the formats next to the layouts aren't to be seen at {width}: {seen}")
        page.show_as_is(f"{SITE}/#/drive/{OLDEST}")
        self.look(page, f"desktop_long_name_{width}", LONG_NAME)
        self.expect(page.run("(() => { const h = document.querySelector('.crumbs .heading').getBoundingClientRect(), " +
                             "a = document.querySelector('.columns .actions').getBoundingClientRect(); " +
                             "const d = document.querySelector('.crumbs .soft'); " +
                             "return h.right <= a.left && h.height < 60 && d.scrollWidth <= d.clientWidth; })()"),
                    f"a long name runs into the buttons or takes the date's room at {width}")
        for name, text in (("status", "Settings backups"), ("account", "Sign out everywhere")):
          page.show_as_is(f"{SITE}/#/{name}")
          self.look(page, f"desktop_{name}_{width}", text)
      self.keyboard(page)
      self.mouse(page)

  def look(self, page: Page, name: str, text: str) -> None:
    self.expect(page.wait_for(text), f"{name} doesn't say {text!r}")
    page.run(READY)
    time.sleep(0.4)
    page.screen(self.out / f"{name}.png")
    if page.run("document.documentElement.scrollHeight > innerHeight + 100"):
      page.run("window.scrollTo(0, document.documentElement.scrollHeight)")
      time.sleep(0.3)
      page.screen(self.out / f"{name}_end.png")
      page.run("window.scrollTo(0, 0)")
    self.expect(not (wide := page.run(SIDEWAYS)), f"{name} scrolls sideways: {wide}")
    self.failed += [f"{name}: script error: {error}" for error in page.errors]
    page.errors.clear()

  @staticmethod
  def key(page: Page, name: str, shift: bool = False) -> None:
    key, code = KEYS.get(name, (name, ord(name[0].upper())))
    about = {"key": key, "code": name, "windowsVirtualKeyCode": code, "modifiers": 8 if shift else 0}
    page.call("Input.dispatchKeyEvent", type="keyDown", **about, **({"text": "\r" if name == "Enter" else key} if len(key) == 1 or name == "Enter" else {}))
    page.call("Input.dispatchKeyEvent", type="keyUp", **about)

  def keyboard(self, page: Page) -> None:
    page.size(*WINDOWS[0][:2])
    page.show_as_is(f"{SITE}/")
    page.wait_for("9 drives")
    at = "[...document.querySelectorAll('.drive')].indexOf(document.activeElement)"
    self.key(page, "/")
    self.expect(page.run("document.activeElement.type") == "search", "/ doesn't go to the search")
    for name, wanted in (("ArrowDown", 0), ("ArrowRight", 1), ("ArrowDown", 5)):
      self.key(page, name)
      self.expect(page.run(at) == wanted, f"{name} goes to card {page.run(at)}, not {wanted}")
    self.look(page, "desktop_keyboard", "9 drives")
    self.key(page, "Enter")
    self.until(page, "location.hash.startsWith('#/drive/')", "Enter doesn't open the drive")

    page.show_as_is(f"{SITE}/#/drive/{MARKED}")
    self.until(page, "document.querySelector('video')?.readyState > 1 && document.querySelector('.beside > *') !== null", "the drive doesn't come")
    self.key(page, "Space")
    self.until(page, "!document.querySelector('video').paused && document.querySelector('video').currentTime > 0.2", "Space doesn't play")
    self.key(page, "k")
    self.expect(page.run("document.querySelector('video').paused") is True, "K doesn't pause")
    before = page.run(PLACE)
    self.key(page, "l")
    self.expect(9 <= page.run(PLACE) - before <= 11, "L doesn't go 10 seconds on")
    self.key(page, "n")
    self.until(page, "document.querySelector('.row[aria-current]') !== null", "N doesn't go to a mark")
    self.look(page, "desktop_mark", "Hard braking")
    self.key(page, "m")
    self.until(page, "document.querySelector('video').muted === false", "M doesn't turn the sound on")
    self.key(page, "s")
    self.until(page, "document.querySelector('.keep').innerText === 'Kept'", "S doesn't keep")
    self.key(page, "?")
    self.look(page, "desktop_shortcuts", "Previous or next mark")
    self.expect(page.run("(() => { const d = document.querySelector('dialog.help'); return d.scrollTop === 0 && d.scrollHeight <= d.clientHeight + 1; })()"),
                "the shortcuts aren't all in view")
    page.run(press("Close", "dialog"))
    self.key(page, "N", shift=True)
    self.until(page, f"location.hash.startsWith('#/drive/') && !location.hash.endsWith('{MARKED}')", "Shift+N doesn't go to the next drive")

  def mouse(self, page: Page) -> None:
    page.show_as_is(f"{SITE}/#/drive/{MARKED}")
    self.until(page, "document.querySelector('video')?.readyState > 1", "the drive doesn't come")
    left, top, width = page.run("(() => { const r = document.querySelector('.timeline').getBoundingClientRect(); return [r.left, r.top + 26, r.width]; })()")
    where = {"x": left + width * 11 / 80, "y": top}  # on the hard braking, at 11 seconds
    page.call("Input.dispatchMouseEvent", type="mouseMoved", **where)
    self.look(page, "desktop_timeline", "0:11  Hard braking")
    for kind in ("mousePressed", "mouseReleased"):
      page.call("Input.dispatchMouseEvent", type=kind, button="left", clickCount=1, **where)
    self.until(page, "document.querySelector('.row[aria-current]')?.innerText.includes('Hard braking')", "a click on a mark doesn't go there")


class Archive(App):
  """The archive on the PC, while that is on: the list, every camera and layout, saving, names."""

  def run(self, folder: Path) -> None:
    data = store.Store(folder / "cloud", store.GB, 0)
    web, filling = public_server(folder / "cloud", data), private_server(data)
    with running(filling):
      fill_cloud(filling, self.videos)
    fill_archive(folder / "disk", self.videos)
    pc = the_pc(folder, data)
    with running(web), internet(self.program, web) as port:
      page = Page(port)
      with_passkeys(page)
      page.call("Emulation.setFocusEmulationEnabled", enabled=True)
      page.call("Page.addScriptToEvaluateOnNewDocument", source="Object.defineProperty(navigator, 'standalone', {value: true})")
      self.screen(page, *IPHONE, NOTCH)
      page.show_as_is(f"{SITE}/login")
      page.wait_for("or with your password")
      page.run(login(PASSWORD))
      self.expect(page.wait_for("9 drives"), "the password doesn't sign in")
      try:
        self.walk(page, web, data, pc, folder)
      finally:
        pc.end()

  def walk(self, page: Page, web: PublicServer, data: store.Store, pc: archive_service.ArchiveServer, folder: Path) -> None:
    self.on_the_phone(page)
    self.watch(page, data)

  @staticmethod
  def no_notch(page: Page) -> None:
    page.call("Emulation.setSafeAreaInsetsOverride", insets={"top": 0, "topMax": 0, "bottom": 0, "bottomMax": 0})

  def shot(self, page: Page, name: str, url: str, text: str, width: int = PHONE, then: str = "", then_text: str = "") -> None:
    shoot(page, self.out, self.failed, name, url and SITE + url, text, width, False, then, then_text, thumbs=True)
    self.expect(not re.search(r"undefined|NaN|\bnull\b|server said", page.run("document.body.innerText")), f"{name} at {width}: raw data on the page")

  def on_the_phone(self, page: Page) -> None:
    self.expect(page.run("[...document.querySelectorAll('#tabs a')].filter((a) => a.checkVisibility()).length") == 5, "a tab is missing")
    page.run("document.getElementById('archive').click()")
    self.look(page, "archive_app_drives", "Your PC is on")
    said = page.run("document.body.innerText")
    self.expect(all(t in said for t in ("3 drives", "Only on the PC", "Being copied", "Robin")), f"the archive's list doesn't say everything: {said}")
    self.until(page, "[...document.querySelectorAll('.drive img')].every((i) => i.complete && i.naturalWidth > 0)", "the drives have no pictures", 30)
    page.run(press("Only on the PC"))
    self.expect(page.run("[...document.querySelectorAll('.drive')].map((d) => d.hash)") == [f"#/archive/{ONLY_THERE}"], "the filter shows something else")
    page.run(press("All"))
    page.run("const s = document.querySelector('input[type=search]'); s.value = 'robin'; s.dispatchEvent(new Event('input'))")
    self.expect(page.run("document.querySelectorAll('.drive').length") == 1, "the search doesn't find the driver")
    page.run("s.value = ''; s.dispatchEvent(new Event('input')); document.querySelector('[href=\"#/archive/" + MARKED + "\"]').click()"
             .replace('" + MARKED + "', MARKED))
    self.look(page, "archive_app_drive", "Hard braking")
    self.expect(page.run("[...document.querySelectorAll('main button')].every((b) => !['Keep', 'Kept', 'Delete'].includes(b.innerText.trim()))"),
                "the archive offers to keep or delete")
    self.no_notch(page)
    for width in (SMALL, PHONE, COMPUTER):
      self.shot(page, "archive", "/#/archive", "3 drives", width)
      self.shot(page, "archive_drive", f"/#/archive/{MARKED}", "Part of the recording is missing", width,
                "document.querySelectorAll('details').forEach((d) => { d.open = true; })", "Smooth stops")

  def watch(self, page: Page, data: store.Store) -> None:
    page.show(f"{SITE}/#/archive/{MARKED}", PHONE, False)
    page.wait_for("Hard braking")
    self.until(page, ON_TOP, "the large Play button isn't on top of the picture", 5)
    page.run("document.querySelector('.tool[aria-label=Play]').click()")
    self.until(page, "document.querySelector('video').currentTime > 0.3", "a drive of the archive doesn't play")
    page.run("[...document.querySelectorAll('.row')].find((r) => r.innerText.includes('A setting changed')).click()")
    self.until(page, f"{PLACE} >= 62", "a mark at the end of a minute doesn't go on into the next one", 30)
    self.cameras(page, partial(self.shot, page), "archive_cameras")
    asked = page.run("performance.getEntriesByType('resource').map((e) => new URL(e.name).pathname).filter((p) => /[/](play|strip|story)[/]/.test(p))")
    self.expect(bool(asked) and all(p.startswith("/archive/") for p in asked), "a drive of the archive plays from the cloud")
    page.run(press("Save video"))
    self.until(page, "document.querySelector('dialog a')?.getAttribute('href')?.startsWith('/archive/save/')", "Save video has no address")
    self.shot(page, "archive_save", "", "About ")
    status = page.run("fetch(document.querySelector('dialog a').href, {headers: {Range: 'bytes=0-11'}}).then((r) => r.status)")
    self.expect(status == 206, f"Save video doesn't work: {status}")
    page.run(press("Cancel", "dialog"))
    page.run("document.querySelector('[aria-label=\"Name and note\"]').click()")
    page.run("document.getElementById('title').value = 'To the lake'; document.getElementById('note').value = 'Rain at the end'")
    page.run(press("Save", "dialog"))
    self.expect(page.wait_for("Rain at the end") and data.meta(MARKED).get("title") == "To the lake", "a name given in the archive isn't the cloud's too")
    page.run("[...document.querySelectorAll('main a')].find((a) => a.innerText.trim() === 'In the cloud').click()")
    self.expect(page.wait_for("Also on your PC") and page.run("document.querySelector('h1').textContent") == "To the lake",
                "no way from the archive to the cloud")
    page.show(f"{SITE}/#/archive/{ONLY_THERE}", PHONE, False)
    page.wait_for("Hard braking")
    page.run("[...document.querySelectorAll('.cameras .chip')].find((c) => c.innerText.trim() === 'Wide').click()")
    self.expect(page.wait_for("this browser can't play that"), "nothing says why a camera has no picture")
    self.expect(page.run("!document.querySelector('.stage .big').checkVisibility()"), "Play lies over the words that say why there is no picture")
    self.shot(page, "archive_only_original", "", "Hard braking")
    page.run("[...document.querySelectorAll('.cameras .chip')].find((c) => c.innerText.trim() === 'Road').click()")
    self.until(page, "document.querySelector('.stage .big').checkVisibility()", "Play doesn't come back with a camera that has a picture")
    self.shot(page, "archive_status", "/#/status", "Archive on your PC")


class ArchiveAway(Archive):
  """The same on a computer's window, and what is left of it on a phone while the PC is off, until it is on again."""

  def walk(self, page: Page, web: PublicServer, data: store.Store, pc: archive_service.ArchiveServer, folder: Path) -> None:
    self.on_a_computer(page)
    page.call("Emulation.setTouchEmulationEnabled", enabled=True)
    page.show_as_is(f"{SITE}/#/archive/{MARKED}")  # so that this one was seen before
    page.wait_for("Hard braking")
    pc.end()
    self.away(page, web)
    again = the_pc(folder, data, pc.server_address[1])
    self.back(page)
    again.end()
    self.never_seen(page, web, data)

  def away(self, page: Page, web: PublicServer) -> None:
    gone = desktop.Away("off")
    with patch.object(web.desktop, "open", side_effect=gone):
      for width in (SMALL, PHONE, COMPUTER):
        self.shot(page, "archive_off", "/#/archive", "Your PC is off", width)
      self.expect(page.run("document.querySelectorAll('.drive').length") == 3, "the list is gone with the PC")
      self.expect(not page.run("document.body.innerText.includes('No connection')"), "a PC that is off looks like no connection")
      self.shot(page, "archive_off_drive", f"/#/archive/{ONLY_THERE}", "Only on your PC")
      self.shot(page, "archive_off_seen", f"/#/archive/{MARKED}", "Its videos play when it is back.")
      self.shot(page, "archive_off_status", "/#/status", "Your PC is off")
      page.run("caches.delete('whiskers-data')")
      page.show(f"{SITE}/#/archive", PHONE, False)
      page.wait_for("Your PC is off")
      page.show(f"{SITE}/#/archive/{COMING}", PHONE, False)
      self.expect(page.wait_for("Watch the cloud's copy"), "nothing leads from the archive to the cloud's copy")
      self.screen(page, *IPHONE, NOTCH)
      page.show_as_is(f"{SITE}/#/archive")
      self.look(page, "archive_app_off", "Your PC is off")
      self.no_notch(page)
    page.show(f"{SITE}/#/archive", PHONE, False)
    self.expect(page.wait_for("Not running on your PC"), "a service that doesn't run isn't told from a PC that is off")
    page.show(f"{SITE}/", PHONE, False)
    page.wait_for("9 drives")
    page.show(f"{SITE}/#/drive/{MARKED}", PHONE, False)
    page.wait_for("Hard braking")
    page.run("document.querySelector('.tool[aria-label=Play]').click()")
    self.until(page, "document.querySelector('video').currentTime > 0.3", "without the PC the cloud's drives don't play")

  def back(self, page: Page) -> None:
    page.show(f"{SITE}/#/archive", PHONE, False)
    self.expect(page.wait_for("Your PC is on"), "the archive doesn't come back with the PC")

  def on_a_computer(self, page: Page) -> None:
    page.call("Emulation.setTouchEmulationEnabled", enabled=False)
    self.no_notch(page)
    for width, height, _, video in WINDOWS[:2]:
      page.size(width, height)
      page.show_as_is(f"{SITE}/#/archive")
      Desktop.look(self, page, f"archive_desktop_{width}", "Your PC is on")  # type: ignore[arg-type]
      page.show_as_is(f"{SITE}/#/archive/{MARKED}")
      Desktop.look(self, page, f"archive_desktop_drive_{width}", "Hard braking")  # type: ignore[arg-type]
      wide, end = page.run("[document.querySelector('.stage').clientWidth, document.querySelector('.player').getBoundingClientRect().bottom]")
      self.expect(wide >= video and end <= height, f"the player doesn't fit at {width}")
    self.until(page, "document.querySelector('.beside > *') !== null", "no way to the next drive of the archive")
    Desktop.key(page, "s")  # keeps a drive in the cloud, and does nothing here
    Desktop.key(page, "N", shift=True)
    self.until(page, f"location.hash.startsWith('#/archive/') && !location.hash.endsWith('{MARKED}')", "Shift+N leaves the archive or does nothing")

  def never_seen(self, page: Page, web: PublicServer, data: store.Store) -> None:
    (data.root / desktop.KNOWN).unlink()
    web.desktop = desktop.Desktop(data.root)
    page.run("caches.delete('whiskers-data')")
    for width in (SMALL, PHONE, COMPUTER):
      self.shot(page, "archive_never_seen", "/#/archive", "The archive shows up here by itself", width)


class Sharing(Archive):
  """Links and video formats: the editor on a phone and on a computer, what is behind a link of the cloud and of the archive, and the ways a link ends."""
  LINE = "document.querySelector('.trim') && [...document.querySelectorAll('.trim input')].map((i) => i.value).join(' ')"
  part: list = []  # of the drive, that the last link shows
  READY_BOARD = "Boolean(document.querySelector('.board video')?.readyState > 2 && document.querySelector('.summary .large'))"

  def walk(self, page: Page, web: PublicServer, data: store.Store, pc: archive_service.ArchiveServer, folder: Path) -> None:
    film = make_film(folder / "film", Path(self.out) / "videos")
    put_film(film, data, folder / "disk")
    put_small(film, data)
    put_long(film, data)
    stop = threading.Event()
    threading.Thread(target=web.shares.run, args=(stop,), daemon=True).start()
    try:
      self.formats(page)
      self.own_format(page)
      self.first_one(page)
      self.cuts(page)
      self.past_the_end(page)
      self.as_apple(page)
      cloud = self.edit(page, "cloud")
      self.watched(page, cloud, "link_cloud", {"road", "cabin"})
      self.missing(page, data, film)
      archive = self.edit(page, "archive")
      self.watched(page, archive, "link_archive", {"road", "cabin"})
      pc.end()
      page.show_as_is(archive)
      self.look(page, "link_archive_away", "isn't on right now", tabs=False)
      page.show_as_is(cloud)
      page.wait_for("Dusk")
      self.play(page, "without the PC, a link into the cloud doesn't play")
      self.list_and_end(page, cloud)
    finally:
      stop.set()

  def play(self, page: Page, what: str) -> None:
    self.until(page, ON_TOP, "the large Play button isn't on top of the picture", 5)
    page.call("Runtime.evaluate", expression="document.querySelector('.stage .big').click()", userGesture=True)  # with sound it needs a real press
    self.until(page, "document.querySelector('.stage video').currentTime > 0.4", what, 40)

  def formats(self, page: Page) -> None:
    page.show_as_is(f"{SITE}/#/formats")
    self.look(page, "formats", "Upright for phones")
    self.expect(page.run(EVEN), "the buttons of a format leave a gap on a phone")
    self.expect(page.run("(() => { const [a, b] = [...document.querySelector('.between').children].map((e) => e.getBoundingClientRect()); " +
                         "return Math.abs(a.top + a.height / 2 - b.top - b.height / 2) < 6; })()"), "New format isn't beside the two pages of Share")
    page.show_as_is(f"{SITE}/#/formats/new")
    self.expect(page.wait_for("A real sample of 3 seconds", 40), "a new format shows no sample")
    page.run(press("Side by side"))
    self.until(page, "document.querySelectorAll('.board video').length === 2", "the preview doesn't follow the arrangement")
    page.run(press("Upright, 9:16"))
    time.sleep(0.6)
    page.run("window.scrollTo(0, 700)")
    left = page.run("document.querySelector('.saving').getBoundingClientRect().top - document.querySelector('.try').getBoundingClientRect().bottom")
    self.expect(left >= 290, f"only {left:.0f} pixels are left for the choices of an upright format")
    page.screen(self.out / "format_upright.png")
    page.run(press("As recorded"))
    page.run("window.scrollTo(0, document.documentElement.scrollHeight)")
    page.run(press("Save format"))
    self.expect(page.wait_for("Give the format a name"), "a format without a name is saved")
    self.until(page, "(() => { const r = document.querySelector('.editing .problem').getBoundingClientRect(), n = document.activeElement; " +
                     "return n.id === 'format-name' && n.getBoundingClientRect().top > document.querySelector('.try').getBoundingClientRect().bottom && " +
                     "r.height > 0 && r.bottom < document.querySelector('.saving').getBoundingClientRect().top; })()",
               "the name that is missing isn't in view", 5)
    page.screen(self.out / "format_without_name.png")
    page.run("const n = document.querySelector('input[placeholder^=For]'); n.value = 'Both roads'; n.dispatchEvent(new Event('input', {bubbles: true}))")
    self.expect(not page.run("document.querySelector('.editing .problem').innerText"), "the message about the name stays")
    self.look(page, "format_new", "A real sample of 3 seconds")
    page.run(press("Save format"))
    self.expect(page.wait_for("Used first"), "saving a format doesn't lead back to the list")
    self.expect("Both roads" in page.run("document.body.innerText"), "the new format isn't in the list")

  def own_format(self, page: Page) -> None:
    """A format of one's own: what the preview shows while it is made, changing, duplicating and deleting it, and choosing it in the player."""
    sample = "(() => { const v = document.querySelector('.sample.on video'); return Boolean(v && !v.paused && v.muted && v.currentTime > 0.3); })()"
    page.show_as_is(f"{SITE}/#/formats/new")
    self.until(page, sample, "the sample of a new format doesn't play by itself, or not without sound", 40)
    page.run(press("Picture in picture"))
    self.expect(page.run("document.querySelector('.try .stage').checkVisibility()"), "after a change there is no picture until the next sample")
    self.until(page, "document.querySelectorAll('.board video').length === 3 && [...document.querySelectorAll('.board video')].every((v) => v.readyState > 1)",
               "the preview of picture in picture doesn't show three cameras")  # the newest drive has only the road, so it has to take another one
    self.until(page, sample, "the sample of picture in picture doesn't play by itself, or not without sound", 40)
    self.look(page, "format_pip", "A real sample of 3 seconds")
    page.run("const name = document.querySelector('#format-name'); name.value = 'Cabin small'; name.dispatchEvent(new Event('input', {bubbles: true}))")
    page.run(press("Save format"))
    self.expect(page.wait_for("Used first") and "Cabin small" in page.run("document.body.innerText"), "the format isn't saved")
    one = "[...document.querySelectorAll('.format')].find((f) => f.querySelector('h2').innerText.startsWith('NAME'))"
    page.run(f"[...{one.replace('NAME', 'Cabin small')}.querySelectorAll('a')].find((a) => a.innerText.trim() === 'Edit').click()")
    self.until(page, "document.getElementById('format-name')?.value === 'Cabin small'", "a format can't be opened again")
    page.run(press("Top left"))
    self.until(page, sample, "after a change there is no new sample", 40)
    page.run(press("Save changes"))
    self.until(page, "document.querySelectorAll('.format').length > 5", "changing a format doesn't lead back to the list")
    page.run(f"[...{one.replace('NAME', 'Cabin small')}.querySelectorAll('a')].find((a) => a.innerText.trim() === 'Duplicate').click()")
    self.until(page, "document.getElementById('format-name')?.value === 'Cabin small 2'", "a format can't be duplicated")
    self.expect(page.run("[...document.querySelectorAll('.corners .choice')].find((b) => b.getAttribute('aria-pressed') === 'true').innerText") == "Top left",
                "the duplicate isn't like the one it was made from")
    page.run(press("Save format"))
    self.until(page, f"Boolean({one.replace('NAME', 'Cabin small 2')})", "the duplicate isn't in the list")
    page.run(f"{one.replace('NAME', 'Cabin small 2')}.querySelector('.danger').click()")
    page.run(answer("Delete"))
    self.until(page, f"!{one.replace('NAME', 'Cabin small 2')} && Boolean({one.replace('NAME', 'Cabin small')})",
               "the duplicate can't be deleted, or both are gone")
    page.show_as_is(f"{SITE}/#/drive/{TALK}")
    layout = "[...document.querySelectorAll('.layouts .as-format')].find((b) => b.innerText.trim() === 'Cabin small')"
    self.until(page, f"Boolean({layout})", "the player doesn't offer the format next to the layouts")
    self.expect(page.run("[...document.querySelectorAll('.viewing select option')].map((o) => o.text).join()") == "Auto,Data saver,HD,Original",
                "there is something else than qualities among the qualities")
    page.run("performance.clearResourceTimings()")
    page.run(f"{layout}.click()")
    self.until(page, "document.querySelectorAll('.player .stage video').length === 3 && " +
                     "[...document.querySelectorAll('.player .stage video')].every((v) => v.readyState > 1)",
               "the player doesn't show the cameras of a format", 10)
    self.expect(page.run("(() => { const box = (v) => document.querySelector(`.player .tile-view[data-view=${v}]`).getBoundingClientRect(); " +
                         "const r = box('road'), w = box('wide'); return w.width < r.width / 2 && w.left - r.left < 40 && w.top - r.top < 40; })()"),
                "the player doesn't arrange a format as it was made")
    page.run("document.querySelector('.player .tool[aria-label=Play]')?.click()")
    self.until(page, "[...document.querySelectorAll('.player video')].every((v) => v.currentTime > 0.4)", "the player doesn't play a format", 20)
    self.expect(page.run("performance.getEntriesByType('resource').filter((e) => e.name.includes('/cut/')).length") == 0,
                "a video is made anew only because another layout was chosen")
    self.look(page, "player_format", "Coffee run")
    self.expect(page.run(EVEN), "the buttons of a drive leave a gap on a phone")
    self.no_notch(page)
    name = f"(() => {{ const n = {layout}.querySelector(':scope > span:last-child'); return n.clientWidth > 50 && n.scrollWidth <= n.clientWidth; }})()"
    for width, height, *_ in WINDOWS[:2]:
      page.size(width, height)
      time.sleep(0.8)
      page.screen(self.out / f"player_format_{width}.png")
      seen, end = page.run(FORMATS), page.run("document.querySelector('.player').getBoundingClientRect().bottom")
      self.expect("Both roads" in seen and "Cabin small" in seen and page.run(name), f"one's own formats aren't to be seen at {width}: {seen}")
      self.expect(end <= height, f"with one's own formats the player doesn't fit at {width}")
      self.expect(page.run("document.querySelectorAll('.controls select[aria-label=Quality]').length") == 1, f"the quality isn't beside the sound at {width}")
    self.screen(page, *IPHONE, NOTCH)
    page.show_as_is(f"{SITE}/#/drive/{SMALL_ONLY}")
    self.until(page, f"{layout}?.title.includes('without Wide and Cabin')", "the player doesn't say which cameras a format lacks")
    page.run(f"{layout}.click()")
    self.expect(page.wait_for("so the format shows the rest"), "a format that lacks cameras says nothing when it is chosen")
    self.until(page, "document.querySelectorAll('.player .stage video').length === 1 && document.querySelector('.player .stage video').readyState > 1",
               "a format doesn't show the only camera there is", 10)
    page.run("document.querySelector('.layouts [data-layout=single]').click()")

  def as_apple(self, page: Page) -> None:
    """The result with its sound after one press, and the sample without any, in a browser that is as strict about sound as an iPhone."""
    script = page.call("Page.addScriptToEvaluateOnNewDocument", source=AS_APPLE)["identifier"]
    page.show_as_is(f"{SITE}/?apple#/edit/cloud/{TALK}")
    page.wait_for("about ")
    if page.run("APPLE && IPHONE"):
      x, y = page.run("(() => { const b = [...document.querySelectorAll('.crumbs button')].find((b) => b.innerText.trim() === 'Result'); " +
                      "const r = b.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
      for kind in ("mousePressed", "mouseReleased"):
        page.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)
      self.until(page, "(() => { const v = document.querySelector('.cinema video'); return v && !v.paused && !v.muted && v.currentTime > 1; })()",
                 "the result doesn't play with sound after one press, where only the press itself allows it", 40)
      page.show_as_is(f"{SITE}/?apple2#/formats/new")
      self.until(page, "document.querySelector('.board video')?.readyState > 1", "the preview of a format shows nothing with Apple's player", 30)
      page.run(press("Picture in picture"))
      self.until(page, "(() => { const v = document.querySelector('.sample.on video'); return v && !v.paused && v.muted && v.currentTime > 0.3; })()",
                 "the sample doesn't play by itself with Apple's player", 40)
      self.expect(page.run("refused_") == 0, "something was started that an iPhone refuses")
    else:
      print("this Chrome can't play HLS, so it can't stand in for an iPhone", flush=True)
    page.call("Page.removeScriptToEvaluateOnNewDocument", identifier=script)
    page.show_as_is(f"{SITE}/?chrome#/formats")
    self.expect(not page.run("APPLE"), "the browser still says that it is Apple's")

  PICKED = "document.querySelector('.pick[aria-pressed=true] > span:last-child')?.firstChild.textContent"

  def first_one(self, page: Page) -> None:
    """The format that is used first is where the editor begins, also for a drive whose editor was open before. What was really changed there stays."""
    page.show_as_is(f"{SITE}/#/edit/cloud/{TALK}")
    self.until(page, f"{self.PICKED} === 'Standard'", "the editor doesn't begin with the format that is used first")
    page.wait_for("about ")
    page.show_as_is(f"{SITE}/#/formats")
    page.wait_for("Cabin small")
    first = ("[...[...document.querySelectorAll('.format')].find((f) => f.innerText.includes('NAME')).querySelectorAll('button')]" +
             ".find((b) => b.innerText.trim() === 'Use first').click()")
    page.run(first.replace("NAME", "Cabin small"))
    self.until(page, "document.querySelector('.format:has(em)')?.innerText.includes('Cabin small')", "another format can't be used first")
    page.show_as_is(f"{SITE}/#/edit/cloud/{TALK}")
    self.until(page, f"{self.PICKED} === 'Cabin small'", "who had only looked into the editor doesn't get the format that is used first now")
    self.until(page, "document.querySelectorAll('.board video').length === 3", "the editor doesn't show the cameras of the format that is used first")
    page.run("[...document.querySelectorAll('.pick')].find((b) => b.innerText.startsWith('Small file')).click(); " +
             "const end = document.querySelectorAll('.trim input')[1]; end.value = '0:20'; end.dispatchEvent(new Event('change', {bubbles: true}))")
    page.show_as_is(f"{SITE}/#/edit/cloud/{TALK}")
    self.until(page, f"{self.PICKED} === 'Small file' && document.querySelectorAll('.trim input')[1].value === '0:20.0'",
               "what was chosen in the editor is gone after a reload")
    page.show_as_is(f"{SITE}/#/formats")
    page.wait_for("Cabin small")
    page.run(first.replace("NAME", "Best quality"))
    self.until(page, "document.querySelector('.format:has(em)')?.innerText.includes('Best quality')", "a third format can't be used first")
    page.show_as_is(f"{SITE}/#/edit/cloud/{TALK}")
    self.until(page, f"{self.PICKED} === 'Best quality' && document.querySelectorAll('.trim input')[1].value === '0:20.0'",
               "a format that is used first since then isn't, or the part that was chosen is gone")
    page.show_as_is(f"{SITE}/#/formats")
    page.wait_for("Cabin small")
    page.run(first.replace("NAME", "Cabin small"))
    self.until(page, "document.querySelector('.format:has(em)')?.innerText.includes('Cabin small')", "the format can't be used first again")

  def cuts(self, page: Page) -> None:
    """A video of several parts of a drive: where it begins by itself, cutting out and bringing back, over the gap while it plays, a format with cuts of its
    own, and the link to it. Pictures and sound of the line are asked for again when they didn't come."""
    part = ("(() => { const n = (s) => s.split(':').reduce((t, x) => 60 * t + Number(x), 0), r = [...document.querySelectorAll('.parts-list .plain span')]; " +
            "return r.map((s) => s.innerText.split(' to ').map(n)); })()")
    at = "document.querySelector('.at').textContent.split(':').reduce((t, x) => 60 * t + Number(x), 0)"
    does = "[...document.querySelectorAll('.tool')].find((b) => b.dataset.says && {}.includes(b.innerText.trim()))"
    cutting = does.format('["Cut out", "Bring back", "Add part"]')
    page.call("Network.setBlockedURLs", urls=["*/wave/*", "*/strip/*"])
    page.show_as_is(f"{SITE}/#/edit/cloud/{LONG}")
    self.until(page, f"{self.LINE} === '4:50.0 5:20.0'", "a new video doesn't begin at the first mark", 20)
    self.expect(page.wait_for("about ") and not page.run("document.querySelector('.privacy').innerText.includes('two minutes')"),
                "in the middle of a drive it warns about where the car is parked")
    time.sleep(1)
    self.expect(not page.run(DRAWN), "the test doesn't hold back the pictures of the line")
    page.call("Network.setBlockedURLs", urls=[])
    self.until(page, DRAWN, "the pictures of the line aren't asked for again", 25)
    page.run("{ const end = document.querySelectorAll('.trim input')[1]; end.value = '9:30'; end.dispatchEvent(new Event('change', {bubbles: true})); }")
    self.until(page, "document.querySelector('.privacy').innerText.includes('last two minutes')", "nothing warns that it goes on to where the car is parked")
    page.run("{ const end = document.querySelectorAll('.trim input')[1]; end.value = '5:20'; end.dispatchEvent(new Event('change', {bubbles: true})); }")
    page.run("document.activeElement.blur()")
    self.until(page, f"{self.LINE} === '4:50.0 5:20.0'", "the end can't be typed")
    page.run("document.querySelector('.tool[title^=\"To the\"]').click()")
    for _ in range(10):
      Desktop.key(page, "ArrowRight")
    page.run(f"{cutting}.click()")
    self.until(page, f"{part}.length === 2", "nothing can be cut out")
    (_, gap), (goes_on, _) = page.run(part)
    self.expect(299 <= gap <= 301 and 1 <= goes_on - gap <= 5.1, f"it cuts out something else: {gap} to {goes_on}")
    self.until(page, f"{cutting}.innerText.trim() === 'Bring back'", "what was cut out can't be brought back")
    page.run(f"{cutting}.click()")
    self.until(page, f"{part}.length === 0 && {self.LINE} === '4:50.0 5:20.0'", "what was cut out doesn't come back")
    page.run("document.querySelector('.tool[aria-label^=Undo]').click()")
    self.until(page, f"{part}.length === 2", "bringing back can't be undone")
    for width in (SMALL, IPHONE[0]):
      self.screen(page, width, IPHONE[1], NOTCH)
      self.look(page, f"editor_cuts_{width}", "in 2 parts")
    # it plays over the gap
    page.run(f"window.went = []; new MutationObserver(() => window.went.push({at})).observe(document.querySelector('.at'), " +
             "{childList: true, characterData: true, subtree: true})")
    page.run("document.querySelector('.tool[title^=\"To the\"]').click()")
    for _ in range(8):
      Desktop.key(page, "ArrowRight")
    page.run("document.querySelector('.tool[aria-label=Play]').click()")
    self.until(page, f"{at} > {goes_on + 1}", "it doesn't go on after what was cut out", 20)
    page.run("document.querySelector('.tool[aria-label^=Pause]')?.click()")
    between = page.run(f"went.filter((s) => s > {gap + 0.1} && s < {goes_on - 0.1}).length")
    self.expect(between == 0, f"it plays what was cut out: {between} pictures")
    # another format with cuts of its own
    page.run("[...document.querySelectorAll('details.fold')].forEach((d) => { d.open = true; }); " +
             "[...document.querySelectorAll('.link-form .choices .choice')].find((b) => b.innerText.trim() === 'Small file').click()")
    page.run(press("Own cuts", ".link-form"))
    self.until(page, "document.querySelector('.whose')?.checkVisibility()", "a format can't have cuts of its own")
    page.run("document.querySelector('.parts-list .tool').click()")
    self.until(page, f"{part}.length === 0", "a part can't be left out")
    page.run("document.querySelector('.whose button').click()")
    self.until(page, f"{part}.length === 2", "the cuts of one format change the other")
    self.look(page, "editor_own_cuts", "in 2 parts")
    page.show_as_is(f"{SITE}/#/edit/cloud/{LONG}")
    self.until(page, f"{part}.length === 2 && document.querySelector('.whose').checkVisibility()", "the cuts are gone after a reload")
    page.wait_for("in 2 parts")
    length = 30 - (goes_on - gap)
    page.run("document.getElementById('link-title').value = 'Without the middle'")
    several = page.run(part)
    page.run(press("Create link"))
    self.until(page, "document.querySelector('dialog.ready') !== null", "there is no link to several parts")
    address = page.run("document.querySelector('dialog.ready input').value")
    page.run(press("Done", "dialog"))
    self.expect(page.wait_for("2 parts from"), "the list of links doesn't say that something was left out")
    page.show_as_is(address)
    page.wait_for("Without the middle")
    said = "(() => { const [a, b] = document.querySelector('.cinema .time').innerText.split(' / ')[1].split(':'); return 60 * a + Number(b); })()"
    self.until(page, f"Math.abs({said} - {length}) < 1.1", "a link to several parts isn't as long as they are")
    began = time.monotonic()
    self.play(page, "a link to several parts doesn't play")
    self.expect(time.monotonic() - began < 8, f"a link that was made just now takes {time.monotonic() - began:.0f} s to begin")
    self.expect(page.run("(() => { const t = [...document.querySelectorAll('.cinema video')].map((v) => v.currentTime); " +
                         "return (t.length === 3 || !about.videos[0].tracks?.length) && t.every((x) => Math.abs(x - t[0]) < 0.4); })()"),
                "a link whose video isn't made yet doesn't show its cameras, or not on the same time")
    page.screen(self.out / "link_cameras.png")
    every = "[...document.querySelectorAll('.cinema video')]"
    if page.run(f"{every}.length") == 3:  # else the whole video was there already
      self.until(page, f"{every}.every((v) => !v.seeking && v.readyState > 2)", "the three cameras of a link don't all play")
      page.run(f"(() => {{ const [first, side] = {every}; window.jumps_ = -1; side.addEventListener('seeking', () => jumps_++); " +
               "side.currentTime = first.currentTime + 1.2; })()")  # as when a jump took less time than expected
      time.sleep(3.5)
      jumps, apart = page.run(f"[jumps_, Math.max(...{every}.map((v) => v.currentTime)) - Math.min(...{every}.map((v) => v.currentTime))]")
      self.expect(jumps == 0 and apart < 0.3, f"a camera that is ahead doesn't wait for the others: {jumps} more jumps, {apart:.2f} s apart")
    page.run("document.querySelector('.cinema .controls .tool[aria-label=Pause]')?.click()")
    self.drove(page, "link_several", several, tuple((60 * m + a, 60 * m + b) for m in range(10) for a, b in ((12, 48.5), (55, 60))))
    page.run("[...document.querySelectorAll('.watch .choice')].find((b) => b.innerText.startsWith('Small file')).click()")
    self.until(page, f"Math.abs({said} - {320 - goes_on}) < 1.1", "the other format of the link doesn't have its own cuts")
    self.look(page, "link_parts", "can be watched until", tabs=False)
    # the server hasn't begun with the link's own video, as it makes another one: then it says 0 of 0, and the page asks again every four seconds
    page.run("window.asked_ = 0; window.ask_ = ask; window.unmade = (a) => Object.assign(a.videos[0], {made: 0, of: 0, tracks: " +
             "[['road', [0, 0, 1, 1]], ['wide', [0.79, 0.79, 0.19, 0.19]], ['cabin', [0.02, 0.79, 0.19, 0.19]]].map(([view, at]) => ({view, at}))}); " +
             "window.ask = async (...all) => { const said = await ask_(...all); " +
             "if (all[0].endsWith('/about.json') && said.ok) { asked_++; unmade(said.answer); } return said; }; " +
             "unmade(about); chosen = 0; watch();")
    three = "document.querySelectorAll('.cinema video').length === 3"
    self.until(page, three, "a link whose video the server hasn't begun with doesn't show its cameras")
    self.until(page, "asked_ > 1", "the page of a link doesn't ask whether its video is made")
    self.expect(page.run(three), "a link whose video the server hasn't begun with gives up its cameras, as if the video were made")
    self.no_notch(page)
    page.size(*WINDOWS[0][:2])
    time.sleep(0.6)
    page.screen(self.out / "link_unmade_1440.png")
    self.expect(page.run(INSIDE), "on a computer a link whose video isn't made yet cuts off its cameras")
    self.screen(page, *IPHONE, NOTCH)
    page.show_as_is(f"{SITE}/#/links")
    page.wait_for("Without the middle")
    page.run("document.querySelector('.link .danger').click()")
    page.run(answer("End link"))
    self.until(page, "document.querySelectorAll('.link').length === 0", "the link to several parts doesn't leave the list")

  def missing(self, page: Page, data: store.Store, film: Path) -> None:
    """A drive of which only the road has arrived: every place says so, and the link gets the other cameras with one press when they are here."""
    page.show_as_is(f"{SITE}/#/edit/cloud/{SMALL_ONLY}")
    self.until(page, f"{self.PICKED} === 'Cabin small'", "the editor of a drive with one camera doesn't begin with the format that is used first")
    self.expect(page.wait_for("No video from Wide and Cabin here"), "the editor leaves cameras out without a word")
    self.expect(page.run("document.querySelector('.pick[aria-pressed=true]').innerText.includes('without Wide and Cabin')"), "the chosen format doesn't say it")
    page.run("document.querySelector('.editing').scrollIntoView({block: 'start', behavior: 'instant'})")
    self.look(page, "editor_missing", "No video from Wide and Cabin here")
    page.run("document.getElementById('link-title').value = 'Just now'")
    page.run(press("Create link"))
    self.until(page, "document.querySelector('dialog.ready') !== null", "there is no link to a drive with one camera")
    address = page.run("document.querySelector('dialog.ready input').value")
    page.run(press("Done", "dialog"))
    self.expect(page.wait_for("Without Wide and Cabin."), "the list of links doesn't say what is missing")
    self.look(page, "links_missing", "it can be added here")
    shutil.copytree(film / "view", data.drives / SMALL_ONLY / "view")  # now they have come
    page.show_as_is(f"{SITE}/#/links")
    self.until(page, "[...document.querySelectorAll('.link button')].some((b) => b.innerText.trim() === 'Add Wide and Cabin')",
               "nothing says that the cameras have come", 45)
    self.look(page, "links_arrived", "is here now")
    page.run(press("Add Wide and Cabin"))
    self.expect(page.wait_for("The cabin camera shows who is in the car"), "nothing asks before the cabin gets into a link that was sent")
    page.run(answer("Add"))
    self.until(page, "document.querySelector('.link') && ![...document.querySelectorAll('.link')].some((l) => l.innerText.includes('Without Wide'))",
               "the cameras can't be added")
    page.show_as_is(address)
    page.wait_for("Just now")
    self.play(page, "the link doesn't play with its new cameras")
    self.expect(self.corner(page), "the small camera isn't in the picture")
    page.screen(self.out / "link_with_cameras.png")

  @staticmethod
  def corner(page: Page) -> bool:
    """Whether the small picture at the top left, of the day, is brighter than the dusk of the road next to it. Before the video is made, each camera plays
    in its place."""
    return page.run("(() => { const all = [...document.querySelectorAll('.stage video')], box = (v) => v.getBoundingClientRect(); " +
                    "if (all.length === 3) return box(all[1]).left - box(all[0]).left < 40 && box(all[1]).top - box(all[0]).top < 40 && " +
                    "all[1].readyState > 1; " +
                    "const v = document.querySelector('.stage video'), c = document.createElement('canvas'), g = c.getContext('2d'); c.width = 64; " +
                    "c.height = 40; g.drawImage(v, 0, 0, 64, 40); const at = (x, y) => [...g.getImageData(x, y, 4, 2).data].filter((_, i) => i % 4 === 2)" +
                    ".reduce((a, b) => a + b, 0) / 8; return at(6, 4) > at(30, 4) + 40; })()")

  def moments(self, page: Page, name: str) -> None:
    """Going to another moment with a finger, a mouse and keys, before Play, while it plays and while it is paused. The line and the picture never disagree,
    and all of the video can still be reached after its end was looked at."""
    total = page.run("Number(document.querySelector('.cinema .timeline').getAttribute('aria-valuemax'))")

    def place(part: float) -> list:
      return page.run("(() => { const r = document.querySelector('.cinema .timeline').getBoundingClientRect(); " +
                      f"return [r.left + r.width * {part}, r.top + r.height / 2]; }})()")

    def drag(a: float, b: float, finger: bool, down: int = 0) -> None:
      page.run("document.querySelector('.cinema .timeline').scrollIntoView({block: 'center', behavior: 'instant'})")
      (x, y), (to, _) = place(a), place(b)
      points = [(x + (to - x) * i / 8, y + down * i / 8) for i in range(9)]
      for i, (px, py) in enumerate(points):
        if finger:
          page.call("Input.dispatchTouchEvent", type="touchMove" if i else "touchStart", touchPoints=[{"x": px, "y": py}])
        else:
          page.call("Input.dispatchMouseEvent", type="mouseMoved" if i else "mousePressed", x=px, y=py, button="left", buttons=1, clickCount=1)
      if finger:
        page.call("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
      else:
        page.call("Input.dispatchMouseEvent", type="mouseReleased", x=points[-1][0], y=points[-1][1], button="left", clickCount=1)

    def at(part: float, what: str, playing: bool = False, more: float = 0.35) -> None:
      low, high = part * total - 0.35, part * total + (4 if playing else more)
      self.until(page, "(() => { const v = document.querySelector('.cinema video'); return v.readyState > 1 && !v.seeking && " +
                       f"v.paused === {json.dumps(not playing)} && " +
                       f"v.currentTime >= {low} && v.currentTime <= {high} && Math.abs({PLACE} - v.currentTime) < 1.1; " + "})()", f"{name}: {what}", 25)

    def key(which: str) -> None:
      page.run("document.querySelector('.cinema .timeline').focus()")
      page.call("Input.dispatchKeyEvent", type="keyDown", key=which)
      page.call("Input.dispatchKeyEvent", type="keyUp", key=which)
    toggle = "document.querySelector('.cinema .controls .tool').click()"
    for finger in (True, False):
      who = "a finger" if finger else "a mouse"
      page.call("Emulation.setTouchEmulationEnabled", enabled=finger)
      drag(0.05, 0.5, finger)
      at(0.5, f"{who} doesn't get to the middle while nothing plays")
      drag(0.5, 0.9, finger, 90)
      at(0.9, f"{who} that goes down a little while it moves loses the line")
      drag(0.3, 0.31, finger, 120)
      at(0.31, f"{who} that goes almost straight down leaves the line where the video isn't")
      page.call("Runtime.evaluate", expression=toggle, userGesture=True)
      at(0.31, f"it doesn't play from where {who} went", True)
      drag(0.4, 0.1, finger)
      at(0.1, f"{who} can't go back while it plays, or it stops playing", True)
      page.run(toggle)
      drag(0.2, 0.6, finger)
      at(0.6, f"{who} can't move the line again after it was paused")
      drag(0.6, 1.0, finger)
      at(1, f"{who} doesn't get to the end")
      drag(1.0, 0.0, finger)
      at(0, f"{who} doesn't get back to the beginning")
    key("End")
    at(1, "the key End doesn't go to the end")
    whole = page.run("document.querySelector('.cinema video').duration")
    self.expect(abs(whole - total) < 1, f"{name}: the video is only {whole} s long after its end was looked at")
    key("Home")
    at(0, "the key Home doesn't go to the beginning")
    key("ArrowRight")
    at(5 / total, "an arrow doesn't go five seconds on")
    drag(0.1, 0.8, False)
    at(0.8, "after the keys the mouse can't move the line")
    self.expect(page.run("getSelection().toString()") == "", f"{name}: dragging marks text")
    if page.run("floats"):
      self.expect(page.run("document.querySelector('.cinema .tool:has(.i-float)') !== null"), f"{name}: nothing lets the video float in a small window")
      page.call("Runtime.evaluate", expression="document.querySelector('.cinema .tool:has(.i-float)').click()", userGesture=True)
      self.until(page, "document.pictureInPictureElement === document.querySelector('.cinema video')", f"{name}: the video doesn't float in a small window", 10)
      page.call("Runtime.evaluate", expression="document.querySelector('.cinema .tool:has(.i-float)').click()", userGesture=True)
      self.until(page, "document.pictureInPictureElement === null", f"{name}: the small window doesn't go away again", 10)
    page.call("Emulation.setTouchEmulationEnabled", enabled=True)

  def drove(self, page: Page, name: str, parts: list, on: tuple = DROVE) -> None:
    """Where WhiskersPilot was on, on the line of a video of these parts of a drive: at the right places to a fraction of a second, told in words as well,
    at the position, under the mouse and to a screen reader."""
    right: list = []
    length = 0.0
    for first, last in parts:
      for a, b in on:
        begin, end = max(a, first) - first + length, min(b, last) - first + length
        if end > begin and right and begin - right[-1][1] < 0.15:
          right[-1][1] = end
        elif end > begin:
          right.append([begin, end])
      length += last - first
    bars = ("(() => { const r = document.querySelector('.cinema .timeline').getBoundingClientRect(); " +
            "return [...document.querySelectorAll('.cinema .bars:not(.past) .engaged')].map((b) => b.getBoundingClientRect()).map((b) => " +
            f"[{length} * (b.left - r.left) / r.width, {length} * (b.right - r.left) / r.width]); }})()")
    self.until(page, f"{bars}.length === {len(right)}", f"{name}: the line doesn't show {len(right)} stretches with WhiskersPilot on", 15)
    found = page.run(bars)
    close = length / page.run("document.querySelector('.cinema .timeline').clientWidth") * 1.5 + 0.2  # a pixel and a half
    self.expect(len(found) == len(right) and all(abs(x - y) < close for one, other in zip(found, right, strict=False) for x, y in zip(one, other, strict=True)),
                f"{name}: the line shows WhiskersPilot on at {found}, and it was {right}")
    said = page.run("document.querySelector('.cinema .legend').innerText")
    minutes, seconds = said.partition("on, ")[2].partition(" of ")[0].split(":")
    self.expect(abs(60 * int(minutes) + int(seconds) - sum(b - a for a, b in right)) < 1.3, f"{name}: under the line it says {said!r}, and it was {right}")
    page.run("document.querySelector('.cinema .timeline').scrollIntoView({block: 'center', behavior: 'instant'})")
    edges = [0, *(t for stretch in right for t in stretch), length]
    for i, (a, b) in enumerate(itertools.pairwise(edges)):
      if b - a < 1.2:
        continue
      word = "WhiskersPilot on" if i % 2 else "WhiskersPilot off"
      x, y = page.run("(() => { const r = document.querySelector('.cinema .timeline').getBoundingClientRect(); " +
                      f"return [r.left + r.width * {(a + b) / 2 / length}, r.top + r.height / 2]; }})()")
      page.call("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
      tip = page.run("(() => { const b = document.querySelector('.cinema .bubble'), r = b.getBoundingClientRect(); " +
                     "return [b.checkVisibility() && b.innerText, r.left >= 0 && r.right <= innerWidth]; })()")
      self.expect(tip[0] and tip[0].endswith(word) and tip[1], f"{name}: the mouse at {(a + b) / 2:.1f} s says {tip}, not {word!r}")
      for kind in ("mousePressed", "mouseReleased"):
        page.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)
      self.until(page, f"document.querySelector('.cinema .by-now').innerText.trim() === '{word}' && " +
                       f"document.querySelector('.cinema .timeline').getAttribute('aria-valuetext').endsWith(', {word}')",
                 f"{name}: at {(a + b) / 2:.1f} s it doesn't say {word!r}", 10)
    self.expect(page.run("document.getElementById(document.querySelector('.cinema .timeline').getAttribute('aria-describedby'))?.innerText") == said,
                f"{name}: a screen reader isn't told what the line shows")
    page.screen(self.out / f"{name}_drove.png")
    page.call("Input.dispatchMouseEvent", type="mouseMoved", x=2, y=2)
    self.expect(page.run("document.querySelector('.cinema .bubble').hidden"), f"{name}: what the mouse showed stays when it has left")

  def header(self, page: Page) -> None:
    """The name and all five pages next to each other: a tablet held upright, and phones held sideways with their notch at the side."""
    for width, height, side in ((760, 1000, 0), (768, 1024, 0), (812, 375, 50), (852, 393, 59), (874, 402, 62), (959, 700, 0), (960, 700, 0), (1024, 768, 0)):
      self.screen(page, width, height, {"top": 0, "bottom": 0, "left": side, "leftMax": side, "right": side, "rightMax": side})
      time.sleep(0.4)
      tabs, gap, notch = page.run("(() => { const all = [...document.querySelectorAll('.tabs a')].filter((a) => a.offsetWidth); " +
                                  "return [all.length, all[0].querySelector('.icon, svg, img').getBoundingClientRect().left - " +
                                  "document.querySelector('.top .brand').getBoundingClientRect().right, " +
                                  "document.querySelector('.top .brand').getBoundingClientRect().left]; })()")
      self.expect(tabs == 5 and notch >= side, f"the header at {width}: {tabs} pages, begins at {notch:.0f}, so this proves nothing")
      self.expect(gap >= 16, f"the header at {width} with {side} at the side: only {gap:.0f} pixels between the name and the pages")
      self.expect(page.run(EVEN), f"the buttons of a link leave a gap at {width}")
      if width in (768, 812):
        page.screen(self.out / f"header_{width}.png")
    self.screen(page, *IPHONE, {**NOTCH, "left": 0, "leftMax": 0, "right": 0, "rightMax": 0})

  def sizes(self, page: Page, name: str, text: str) -> None:
    """The page that is open, on other phones and held sideways: all of the picture is in view and large enough, and nothing is wider than the screen."""
    for width, height in ((375, 667), (414, 896), (430, 932), (852, 393)):
      flat = width > height
      self.screen(page, width, height, {"top": 0 if flat else 20, "bottom": 21 if flat else 34})
      page.run("window.scrollTo(0, 0)")
      self.expect(page.wait_for(text), f"{name} at {width} doesn't say {text!r}")
      time.sleep(0.6)
      page.run("document.querySelector('.stage')?.scrollIntoView({block: 'center'})")
      page.screen(self.out / f"{name}_{width}x{height}.png")
      self.expect(not (wide := page.run(SIDEWAYS)), f"{name} scrolls sideways at {width}: {wide}")
      if flat:  # the menu and the header's line go away with the page
        self.expect(page.run("(() => { const box = (q) => document.querySelector(q)?.getBoundingClientRect(); " +
                             "const a = box('.tabs'), b = box('.crumbs, .watch h1'); " +
                             "return getComputedStyle(document.querySelector('.top')).position !== 'static' && " +
                             "!(a && b && a.bottom > b.top && a.top < b.bottom && a.right > b.left && a.left < b.right); })()"),
                    f"{name} at {width} x {height}: the menu or the header lies over the page")
      if flat and name == "editor":  # cutting needs both: the picture and the line
        page.run("document.querySelector('.showing').scrollIntoView()")
        time.sleep(0.3)
        page.screen(self.out / f"{name}_{width}x{height}_line.png")
        places = page.run("['.stage', '.line'].map((s) => document.querySelector(s).getBoundingClientRect()).map((r) => [r.top, r.bottom])")
        self.expect(all(top >= 0 and bottom <= height - 21 for top, bottom in places), f"the picture and the line aren't in view together: {places}")
      tall = page.run("(() => { const r = document.querySelector('.stage')?.getBoundingClientRect(); return r ? [r.height, r.top, r.bottom] : null; })()")
      if tall:
        self.expect(tall[0] >= (180 if flat else 200), f"{name} at {width} x {height}: the picture is only {tall[0]:.0f} high")
        self.expect(tall[1] >= 0 and tall[2] <= height, f"{name} at {width} x {height}: the picture isn't all in view: {tall}")
    self.screen(page, *IPHONE, NOTCH)
    page.run("window.scrollTo(0, 0)")

  def past_the_end(self, page: Page) -> None:
    """In the second minute of this drive only the road was filmed."""
    page.show_as_is(f"{SITE}/#/edit/cloud/{MARKED}?at=70")
    self.until(page, self.READY_BOARD, "the editor doesn't open in the second minute", 30)
    page.run("[...document.querySelectorAll('.pick')].find((b) => b.innerText.startsWith('All cameras')).click()")
    self.until(page, "(() => { const all = [...document.querySelectorAll('.stage video')]; " +
                     "return all.length === 3 && all.every((v) => v.readyState > 0 && !v.error); })()", "a camera of the editor breaks where it has nothing")
    page.run("const from = document.querySelector('.trim input'); from.value = '1:02'; from.dispatchEvent(new Event('change', {bubbles: true}))")
    self.expect(page.wait_for("no video from: Wide, Cabin"), "the editor doesn't say which cameras are missing")
    self.look(page, "editor_past_the_end", "Create link")
    page.run("const start = document.querySelector('.trim input'); start.value = '0:05'; start.dispatchEvent(new Event('change', {bubbles: true}))")
    self.until(page, "[...document.querySelectorAll('.stage video')].every((v) => v.readyState > 2 && v.videoWidth > 0)",
               "the cameras don't come back in the first minute")

  def edit(self, page: Page, source: str) -> str:
    """A link to half a minute, upright with two cameras and with a silent part. Its address."""
    page.show_as_is(f"{SITE}/#/edit/{source}/{TALK}?at=50")
    self.until(page, self.READY_BOARD, f"the editor shows nothing of the {source}", 30)
    page.run("[...document.querySelectorAll('.pick')].find((b) => b.innerText.startsWith('Upright')).click()")
    self.until(page, "[...document.querySelectorAll('.board video')].filter((v) => v.readyState > 2).length === 2", "the editor doesn't show both cameras")
    before = page.run(self.LINE)
    # on a phone the video stays at the top while the page moves, so what is under it can't be reached
    self.expect(page.run("document.querySelector('.line').getBoundingClientRect().top + 60 < document.getElementById('tabs').getBoundingClientRect().top"),
                "the line isn't in view when the editor opens")
    x, y = page.run("(() => { const under = document.querySelector('.line').getBoundingClientRect().bottom + 12 - " +
                    "document.getElementById('tabs').getBoundingClientRect().top; window.scrollBy({top: Math.max(0, under), behavior: 'instant'}); " +
                    "const g = document.querySelector('.grip.from').getBoundingClientRect(), l = document.querySelector('.line').getBoundingClientRect();" +
                    "return [(Math.max(g.left, l.left) + g.right) / 2, g.top + g.height / 2]; })()")
    for kind, points in (("touchStart", [x]), *(("touchMove", [x + 6 * i]) for i in range(1, 6)), ("touchEnd", [])):
      page.call("Input.dispatchTouchEvent", type=kind, touchPoints=[{"x": px, "y": y} for px in points])
    self.until(page, f"{self.LINE} !== {json.dumps(before)}", "the start can't be dragged with a finger")
    page.run("[...document.querySelectorAll('.tool')].find((b) => b.innerText.trim() === 'Mute part').click()")
    self.until(page, "document.querySelectorAll('.parts > *').length === 1", "no part gets muted")
    page.run("window.scrollTo(0, 0)")
    self.part = [[sum(60 ** i * float(x) for i, x in enumerate(reversed(t.split(":")))) for t in page.run(self.LINE).split()]]
    self.look(page, f"editor_{source}", "Create link")
    if source == "cloud":
      self.sizes(page, "editor", "Create link")
    page.call("Runtime.evaluate", expression=press("Result"), userGesture=True)
    self.expect(page.wait_for("This is exactly what gets sent", 90), "the result doesn't get finished")
    self.until(page, "document.querySelector('.cinema video').currentTime > 0.4", "the result doesn't play", 20)
    at, _, all_ = page.run("document.querySelector('.cinema .time').innerText").partition(" / ")
    self.expect(at.rjust(6) <= all_.rjust(6), f"the result is further than its end: {at} of {all_}")
    self.look(page, f"editor_{source}_result", "This is exactly what gets sent")
    if source == "cloud":
      page.run("document.querySelector('.cinema .controls .tool[aria-label=Pause]')?.click()")
      self.moments(page, "the result")
      self.drove(page, "result", self.part)
      page.run("document.getElementById('link-engaged').click()")
      self.expect(page.run("document.querySelectorAll('.cinema .bars > *').length === 0 && document.querySelector('.cinema .legend').hidden"),
                  "the result shows where WhiskersPilot was on although the link won't")
      page.run("document.getElementById('link-engaged').click()")
      self.expect(page.run("document.querySelectorAll('.cinema .touch').length === 0"), "the result shows touches that the link won't")
      page.run("document.getElementById('link-touches').click()")
      self.until(page, "document.querySelectorAll('.cinema .timeline .touch').length > 0 && " +
                 "/(Wheel nudged (left|right)|Gas|Brake) \\d/.test(document.querySelector('.cinema .legend').innerText)",
                 "the result doesn't show where the wheel and the pedals were touched", 10)
      page.screen(self.out / "result_touches.png")
      page.run("document.getElementById('link-touches').click()")
    page.run("document.getElementById('link-title').value = 'Dusk on the highway'")
    page.run(press("Create link"))
    self.until(page, "document.querySelector('dialog.ready') !== null", "there is no link")
    if not page.run("document.querySelector('dialog.ready') !== null"):
      raise RuntimeError(f"no link: {page.run('document.querySelector(\".link-form .problem\").innerText')}")
    self.look(page, f"editor_{source}_ready", "Your link is ready", tabs=False)
    self.expect(page.run(EVEN), "the buttons below a new link leave a gap on a phone")
    address = page.run("document.querySelector('dialog.ready input').value")
    self.expect(bool(re.fullmatch(re.escape(SITE) + r"/s/[A-Za-z0-9_-]{22}", address)), "that is no address for a link")
    self.no_notch(page)
    page.call("Emulation.setTouchEmulationEnabled", enabled=False)
    for width, height, *_ in WINDOWS[:2]:
      page.size(width, height)
      page.show_as_is(f"{SITE}/#/edit/{source}/{TALK}?at=50")
      self.until(page, self.READY_BOARD, "the editor shows nothing on a computer", 30)
      Desktop.look(self, page, f"editor_{source}_{width}", "Create link")  # type: ignore[arg-type]
      self.expect(page.run("document.querySelector('.line').getBoundingClientRect().bottom") <= height, f"the line is below the window at {width}")
    self.screen(page, *IPHONE, NOTCH)
    return address

  def watched(self, page: Page, address: str, name: str, cameras: set[str]) -> None:
    """As somebody without an account sees it."""
    cookies = page.call("Network.getAllCookies")["cookies"]
    page.call("Network.clearBrowserCookies")
    page.show_as_is(address)
    self.expect(page.wait_for("Dusk on the highway"), "the link shows nothing without an account")
    page.run("document.querySelector('.stage .big').click()")  # a script's press, after which Chrome refuses to play sound
    self.until(page, "document.querySelector('.stage .big').getAttribute('aria-label') === 'Play'", "Play looks pressed although the browser refused")
    self.play(page, f"{name} doesn't play")
    self.expect(page.run("(() => { const v = document.querySelector('.stage video'); return v.videoWidth === 720 && v.videoHeight === 1280; })()"),
                "that isn't the chosen format")
    self.look(page, name, "can be watched until", tabs=False)
    page.run("document.querySelector('.cinema .controls .tool[aria-label=Pause]')?.click()")
    self.moments(page, name)
    self.drove(page, name, self.part)
    if name == "link_cloud":
      self.sizes(page, name, "can be watched until")
      flat = {"latency": 0, "downloadThroughput": -1, "uploadThroughput": -1}
      page.call("Network.emulateNetworkConditions", offline=True, **flat)
      page.run("begin()")
      self.look(page, "link_offline", "No connection", tabs=False)
      self.expect(page.run("document.querySelector('.nothing img').naturalWidth > 0"), "the page without a connection has a broken picture")
      page.call("Network.emulateNetworkConditions", offline=False, **flat)
      page.run("begin()")
      self.expect(page.wait_for("can be watched until"), "the link doesn't come back with the connection")
    self.until(page, "document.querySelector('a[download]') !== null", "the finished video can't be saved")
    self.expect(TALK not in page.run("document.documentElement.outerHTML"), "the page of a link tells the name of the drive")
    self.no_notch(page)
    page.call("Emulation.setTouchEmulationEnabled", enabled=False)
    page.size(*WINDOWS[0][:2])
    Desktop.look(self, page, f"{name}_{WINDOWS[0][0]}", "Dusk on the highway")  # type: ignore[arg-type]
    self.expect(page.run("document.querySelector('.player').getBoundingClientRect().bottom <= innerHeight"), "the controls of a link are below the window")
    self.drove(page, f"{name}_{WINDOWS[0][0]}", self.part)
    self.screen(page, *IPHONE, NOTCH)
    page.call("Network.setCookies", cookies=[{k: c[k] for k in ("name", "value", "domain", "path", "secure", "httpOnly") if k in c} for c in cookies])

  def edit_link(self, page: Page, address: str) -> None:
    """A link that was sent gets another end, and shows the touches. Its address stays."""
    page.show_as_is(f"{SITE}/#/links")
    page.wait_for("Opened")
    card = f"[...document.querySelectorAll('.link')].find((l) => l.querySelector('a[href={json.dumps(address)}]'))"
    page.run(f"[...{card}.querySelectorAll('button')].find((b) => b.innerText.trim() === 'Edit').click()")
    self.until(page, "document.querySelector('dialog #change-touches') !== null", "a link can't be edited")
    self.look(page, "link_edit", "Change the part, cameras or sound", tabs=False)
    page.run("document.querySelector('dialog a.button').click()")
    self.until(page, self.READY_BOARD, "the editor doesn't open on a link", 30)
    self.until(page, "document.getElementById('link-title')?.value === 'Dusk on the highway' && document.body.innerText.includes('Save changes')",
               "the editor doesn't begin with what the link says")
    before = page.run(self.LINE)
    page.run("(() => { const end = document.querySelector('.trim input[aria-label=End]'), [m, s] = end.value.split(':'); " +
             "end.value = String(60 * m + Number(s) - 3); end.dispatchEvent(new Event('change')); })()")
    self.until(page, f"{self.LINE} !== {json.dumps(before)}", "the end of a link's part can't be changed")
    page.run("document.getElementById('link-touches').click()")
    self.look(page, "link_editor", "Save changes")
    page.run(press("Save changes"))
    self.until(page, "location.hash === '#/links'", "a changed link isn't saved", 30)
    page.show_as_is(address)
    page.wait_for("Dusk")
    self.until(page, "document.querySelectorAll('.cinema .timeline .touch').length > 0", "the edited link doesn't show the touches", 30)
    self.look(page, "link_touches", "Dusk", tabs=False)
    # at each touch the picture says what it was, and which way the wheel went
    marks = page.run("[...document.querySelectorAll('.cinema .timeline .touch')].map((m) => [m.className, m.getBoundingClientRect().left + 2])")
    y = page.run("(() => { const r = document.querySelector('.cinema .timeline').getBoundingClientRect(); return r.top + r.height / 2; })()")
    for kind, x in marks:
      for press_ in ("mousePressed", "mouseReleased"):
        page.call("Input.dispatchMouseEvent", type=press_, x=x, y=y, button="left", clickCount=1)
      word = {"left": "Wheel nudge left", "right": "Wheel nudge right", "gas": "Gas", "brake": "Brake"}[kind.split()[-1]]
      self.until(page, f"document.querySelector('.cinema .flashed.shown')?.innerText.includes('{word}')",
                 f"the picture doesn't say {word!r} at that moment", 10)
      page.screen(self.out / f"link_flash_{kind.split()[-1]}.png")

  def list_and_end(self, page: Page, cloud: str) -> None:
    page.show_as_is(f"{SITE}/#/links")
    self.look(page, "links", "Opened 1 time")
    self.expect(page.run(EVEN), "the buttons of a link leave a gap on a phone")
    self.expect(page.run("!document.querySelector('.about-link').innerText.includes('.0')"), "a link's times have tenths that say nothing")
    self.sizes(page, "links", "Opened 1 time")
    self.header(page)
    self.no_notch(page)
    for width in (SMALL, COMPUTER):
      self.shot(page, "links", "/#/links", "Opened 1 time", width)
      self.shot(page, "formats", "/#/formats", "Both roads", width)
      self.shot(page, "format_edit", "/#/formats/new", "Save format", width)
    self.screen(page, *IPHONE, NOTCH)
    page.show_as_is(f"{SITE}/#/links")
    page.wait_for("Opened 1 time")
    ours = "[...document.querySelectorAll('.link')].find((l) => l.innerText.includes('Cloud') && !l.innerText.includes('Just now'))"
    page.run(f"[...{ours}.querySelectorAll('button')].find((b) => b.innerText.trim() === 'Edit').click()")
    self.until(page, "document.getElementById('change-engaged')?.checked === true", "a link doesn't say that it shows where WhiskersPilot was on")
    page.run("document.getElementById('change-engaged').click()")
    self.look(page, "link_change", "They see where WhiskersPilot was on", tabs=False)
    page.run(press("Save", "dialog"))
    self.until(page, "document.querySelector('dialog[open]') === null", "a link can't be changed")
    page.show_as_is(cloud)
    page.wait_for("Dusk")
    self.until(page, "document.querySelector('.cinema .time')?.innerText.length > 5", "a changed link doesn't open")
    self.expect(page.run("document.querySelectorAll('.cinema .bars > *').length === 0 && document.querySelector('.cinema .legend').hidden && " +
                         "!('engaged' in about.videos[0])"), "a link still tells where WhiskersPilot was on after that was turned off")
    self.edit_link(page, cloud)
    page.show_as_is(f"{SITE}/#/links")
    page.wait_for("Opened 1 time")
    page.run("[...document.querySelectorAll('.link')].find((l) => l.innerText.includes('Cloud') && !l.innerText.includes('Just now'))" +
             ".querySelector('.danger').click()")
    self.look(page, "link_end", "stops working", tabs=False)
    page.run(answer("End link"))
    self.until(page, "document.querySelectorAll('.link').length === 2", "the link doesn't leave the list")
    page.show_as_is(cloud)
    self.look(page, "link_ended", "doesn't work anymore", tabs=False)


PARTS = {"viewer": Viewer, "account": Account, "app": App, "desktop": Desktop, "archive": Archive, "away": ArchiveAway, "sharing": Sharing}


def main() -> int:
  out = Path(sys.argv[1] if len(sys.argv) > 1 else "cloud_shots")
  wanted = sys.argv[2:] or list(PARTS)
  if set(wanted) - set(PARTS):
    raise SystemExit(f"parts: {', '.join(PARTS)}")
  out.mkdir(parents=True, exist_ok=True)
  program = find_browser()
  if program is None:
    print("no Chrome or Chromium here: set CHROME to one")
    return 2
  videos = make_videos(out / "videos")
  os.environ["PATH"] = str(Path(FFMPEG).parent) + os.pathsep + os.environ.get("PATH", "")  # the server takes the first one there is

  def run(name: str) -> list[str]:
    part = PARTS[name](program, out, videos)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
      try:
        part.run(Path(folder))
      except Exception as error:
        part.failed.append(f"{name} stopped: {error!r}")
    return part.failed
  loud = sys.excepthook  # but not about a browser that left in the middle
  quiet = patch.object(sys, "excepthook", lambda kind, *rest: None if issubclass(kind, ssl.SSLError) else loud(kind, *rest))
  with quiet, ThreadPoolExecutor(len(PARTS)) as pool:
    failed = [problem for problems in pool.map(run, wanted) for problem in problems]
  print(f"{len(list(out.glob('*.png')))} pictures in {out}")
  print("\n".join(failed) or "everything works and fits, without script errors")
  return 1 if failed else 0


if __name__ == "__main__":
  sys.exit(main())
