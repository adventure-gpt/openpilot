"""WhiskersCloud's server: tokens, names, resuming, hashes, room, restarts. It runs here on the loopback address, which only tests may use.

Only the standard library, as the server itself: these also run on the server box, whose Python is older than the device's.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import http.client
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

try:
  from openpilot.tools.whiskers.cloud import server, store
except ImportError:  # on the server box
  import server  # ty: ignore[import-not-found]
  import store  # ty: ignore[import-not-found]

OLD, MIDDLE, NEW = "00000001--aaaaaaaaaa", "00000002--bbbbbbbbbb", "00000003--cccccccccc"
DEVICE, VIEWER = "d" * 43, "v" * 43


def sha(data: bytes) -> str:
  return hashlib.sha256(data).hexdigest()


class ServerTest(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.root = Path(folder.name)
    self.free = 100 * store.GB
    self.start()

  def start(self, quota: int = 10_000_000, floor: int = 0) -> None:
    self.store = store.Store(self.root, quota, floor, free_space=lambda: self.free)
    self.server = server.Server("127.0.0.1", 0, self.store, {"device": DEVICE, "viewer": VIEWER})
    self.server.quiet = True
    thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    self.addCleanup(self.stop, self.server)

  def stop(self, running) -> None:
    running.shutdown()
    running.server_close()

  def request(self, method: str, path: str, token: str | None = VIEWER, body: bytes | None = None, headers: dict | None = None):
    connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=60)  # a busy machine takes its time with a video
    self.addCleanup(connection.close)
    headers = dict(headers or {})
    if token:
      headers["Authorization"] = f"Bearer {token}"
    connection.request(method, path, body, headers)
    response = connection.getresponse()
    return response.status, response.read(), response

  def json(self, *args, **kwargs):
    status, body, _ = self.request(*args, **kwargs)
    return status, json.loads(body)

  def url(self, drive: str, rel: str, data: bytes, **query) -> str:
    extra = "".join(f"&{k}={v}" for k, v in query.items())
    return f"/api/device/upload/{drive}/{rel}?size={len(data)}&sha256={sha(data)}{extra}"

  def upload(self, drive: str, rel: str, data: bytes, offset: int = 0, piece: int | None = None, **query):
    end = len(data) if piece is None else offset + piece
    return self.json("PUT", self.url(drive, rel, data, **query), DEVICE, data[offset:end], {"X-Offset": str(offset)})

  def stored(self, drive: str, rel: str) -> bytes:
    return self.store.file(drive, rel).read_bytes()

  # *** who gets in ***

  def test_every_request_needs_a_token(self):
    for path in ("/", "/app.js", "/player.js", "/editor.js", "/links.js", "/formats.js", "/api/drives", f"/api/drives/{OLD}", f"/files/{OLD}/record.json",
                 "/api/device/index", "/api/shares", "/api/formats", f"/cut/{OLD}/e30/video.json", f"/wave/{OLD}/0.json"):
      for token in (None, "wrong", DEVICE[:-1]):
        self.assertEqual(self.request("GET", path, token)[0], 401, path)
    for path in ("/style.css", "/kit.js", "/feed.js", "/share.js"):  # what the page of a link is made of says nothing about anybody
      self.assertEqual(self.request("GET", path, None)[0], 200, path)

  def test_the_device_only_uploads_and_the_viewer_only_reads(self):
    self.upload(OLD, "record.json", b"{}")
    for path in ("/", "/api/drives", f"/files/{OLD}/record.json", "/api/settings"):
      self.assertEqual(self.request("GET", path, DEVICE)[0], 403, path)
    self.assertEqual(self.request("GET", "/api/device/index", VIEWER)[0], 403)
    self.assertEqual(self.request("PUT", self.url(NEW, "record.json", b"{}"), VIEWER, b"{}")[0], 403)
    self.assertEqual(self.request("POST", f"/api/drives/{OLD}/delete", DEVICE, headers={"X-Whiskers": "1"})[0], 403)

  def test_a_browser_gives_the_viewer_token_as_password_or_gets_a_cookie_from_a_link(self):
    basic = "Basic " + base64.b64encode(f"whiskers:{VIEWER}".encode()).decode()
    self.assertEqual(self.request("GET", "/", None, headers={"Authorization": basic})[0], 200)
    status, _, response = self.request("GET", "/api/drives", None)
    self.assertIn("Basic", response.headers["WWW-Authenticate"])
    status, _, response = self.request("GET", f"/?token={VIEWER}", None)
    cookie = response.headers["Set-Cookie"]
    self.assertEqual((status, response.headers["Location"]), (303, "/"))
    self.assertIn("HttpOnly", cookie)
    self.assertIn("SameSite=Strict", cookie)
    self.assertNotIn(VIEWER, cookie)
    self.assertEqual(self.request("GET", "/api/drives", None, headers={"Cookie": cookie.split(";")[0]})[0], 200)
    self.assertEqual(self.request("GET", "/?token=wrong", None)[0], 401)
    self.assertEqual(self.request("GET", f"/api/drives?token={VIEWER}", None)[0], 401)

  def test_another_website_cannot_delete(self):
    self.upload(OLD, "record.json", b"{}")
    self.assertEqual(self.request("POST", f"/api/drives/{OLD}/delete")[0], 403)
    self.assertEqual(self.store.names(), [OLD])

  def test_only_tailscale_addresses(self):
    self.assertEqual(server.tailnet_address("100.100.1.2"), "100.100.1.2")
    self.assertEqual(server.tailnet_address("fd7a:115c:a1e0::1"), "fd7a:115c:a1e0::1")
    for address in ("0.0.0.0", "::", "127.0.0.1", "10.0.0.5", "192.168.1.10", "8.8.8.8", "100.128.0.1", "localhost", ""):
      with self.assertRaises(SystemExit, msg=address):
        server.tailnet_address(address)

  def test_tokens_are_made_once_and_kept_private(self):
    path = self.root / "conf" / "tokens.json"
    tokens = server.make_tokens(path)
    self.assertNotEqual(tokens["device"], tokens["viewer"])
    self.assertGreaterEqual(len(tokens["device"]), 40)
    self.assertEqual(server.make_tokens(path), tokens)
    if os.name == "posix":
      self.assertEqual(path.stat().st_mode & 0o777, 0o600)

  # *** names ***

  def test_nothing_outside_the_drives_can_be_named(self):
    bad = ["..", "../..", "record.json/../../x", "%2e%2e/%2e%2e/etc/passwd", "0/../../meta.json", "meta.json", "0/meta.json", "-1/qlog.zst",
           "0/qlog.zst/x", "00/qlog.zst", "/etc/passwd", "0\\qlog.zst", ""]
    for rel in bad:
      status = self.request("PUT", self.url(OLD, rel, b"x"), DEVICE, b"x", {"X-Offset": "0"})[0]
      self.assertIn(status, (400, 404), rel)
    for drive in ("..", "%2e%2e", "a", "x--y%2f..", "..--.."):
      self.assertIn(self.request("PUT", self.url(drive, "record.json", b"x"), DEVICE, b"x")[0], (400, 404), drive)
      self.assertIn(self.request("GET", f"/files/{drive}/record.json")[0], (400, 404), drive)
    self.assertEqual(self.request("GET", f"/files/{OLD}/..%2fmeta.json")[0], 400)
    self.assertEqual([p.name for p in self.root.iterdir()
                      if p.name not in ("drives", "partial", "cache", "settings", "trash", "shares", "device.json", "events.jsonl")], [])
    self.assertEqual(list(self.store.drives.iterdir()), [])

  def test_size_limits(self):
    url = f"/api/device/upload/{OLD}/record.json?size={3 * store.MB}&sha256={'0' * 64}"
    self.assertEqual(self.request("PUT", url, DEVICE, b"x", {"X-Offset": "0"})[0], 413)
    # only announced: the server answers and closes without taking it in
    url = f"/api/device/upload/{OLD}/0/rlog.zst?size={server.BODY_LIMIT * 2}&sha256={'0' * 64}"
    self.assertEqual(self.request("PUT", url, DEVICE, headers={"X-Offset": "0", "Content-Length": str(server.BODY_LIMIT + 1)})[0], 413)

  # *** resuming ***

  def test_a_file_in_pieces_and_after_a_restart(self):
    data = os.urandom(200_000)
    self.assertEqual(self.upload(OLD, "0/qlog.zst", data, piece=70_000), (200, {"done": False, "offset": 70_000}))
    self.stop(self.server)
    self.start()
    self.assertEqual(self.json("GET", self.url(OLD, "0/qlog.zst", data), DEVICE), (200, {"done": False, "offset": 70_000}))
    self.assertEqual(self.upload(OLD, "0/qlog.zst", data, offset=5)[0], 409)  # not where it stopped
    self.assertEqual(self.upload(OLD, "0/qlog.zst", data, offset=70_000), (200, {"done": True, "offset": len(data)}))
    self.assertEqual(self.stored(OLD, "0/qlog.zst"), data)
    self.assertEqual(self.json("GET", "/api/device/index", DEVICE)[1]["drives"], {OLD: {"0/qlog.zst": [len(data), sha(data)]}})
    self.assertEqual(self.json("GET", self.url(OLD, "0/qlog.zst", data), DEVICE)[1], {"done": True, "offset": len(data)})
    self.assertEqual(self.upload(OLD, "0/qlog.zst", data)[0], 409)

  def test_a_connection_that_breaks_keeps_what_arrived(self):
    data = os.urandom(300_000)
    connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
    connection.putrequest("PUT", self.url(OLD, "0/qlog.zst", data))
    for name, value in (("Authorization", f"Bearer {DEVICE}"), ("Content-Length", str(len(data))), ("X-Offset", "0")):
      connection.putheader(name, value)
    connection.endheaders()
    connection.send(data[:150_000])
    connection.close()
    for _ in range(100):
      offset = self.json("GET", self.url(OLD, "0/qlog.zst", data), DEVICE)[1]["offset"]
      if offset == 150_000:
        break
      threading.Event().wait(0.02)
    self.assertEqual(offset, 150_000)
    self.assertEqual(self.store.names(), [])  # nothing shows until it is complete
    status, answer = self.upload(OLD, "0/qlog.zst", data, offset=offset)
    for _ in range(100):
      if status != 503:  # the server may not have noticed yet that the first connection is gone
        break
      threading.Event().wait(0.02)
      status, answer = self.upload(OLD, "0/qlog.zst", data, offset=offset)
    self.assertEqual((status, answer["done"]), (200, True))
    self.assertEqual(self.stored(OLD, "0/qlog.zst"), data)

  def test_a_wrong_hash_is_thrown_away(self):
    data = b"the right content"
    url = self.url(OLD, "record.json", data)
    status, _ = self.json("PUT", url, DEVICE, b"the wrong content", {"X-Offset": "0"})
    self.assertEqual(status, 422)
    self.assertEqual(self.json("GET", url, DEVICE)[1], {"done": False, "offset": 0})
    self.assertEqual(self.store.names(), [])
    self.assertEqual(self.upload(OLD, "record.json", data)[1]["done"], True)

  def test_a_changed_file_replaces_the_old_one_and_its_leftovers(self):
    first, second, third = b"a" * 1000, b"b" * 2000, b"c" * 3000
    self.upload(OLD, "record.json", first)
    self.upload(OLD, "record.json", second, piece=10)
    self.upload(OLD, "record.json", third)
    self.assertEqual(self.stored(OLD, "record.json"), third)
    self.assertEqual(list(self.store.partial.iterdir()), [])

  def test_old_leftovers_are_cleaned(self):
    self.upload(OLD, "record.json", b"abc", piece=1)
    for path in self.store.partial.iterdir():
      os.utime(path, (1000, 1000))
    self.store.clean()
    self.assertEqual(list(self.store.partial.iterdir()), [])

  # *** room ***

  def fill(self, drive: str, when: float, size: int = 3_000_000, **query):
    return self.upload(drive, "0/qlog.zst", bytes([len(drive)]) * size, time=when, **query)

  def test_the_quota_takes_the_oldest_first_but_no_kept_drive(self):
    self.fill(OLD, 1000, keep=1)
    self.fill(MIDDLE, 2000)
    self.fill(NEW, 3000)
    self.assertEqual(self.fill("00000004--dddddddddd", 4000)[1]["done"], True)
    self.assertEqual(self.store.names(), [OLD, NEW, "00000004--dddddddddd"])
    index = self.json("GET", "/api/device/index", DEVICE)[1]
    self.assertEqual(index["gone"], {MIDDLE: "pruned"})
    self.assertEqual(self.fill(MIDDLE, 2000)[0], 410)  # and it doesn't come back
    self.assertLessEqual(self.store.used(), self.store.quota)

  def test_full_logs_and_videos_go_before_whole_drives(self):
    self.upload(OLD, "0/qlog.zst", b"q" * 1_000_000, time=1000)
    self.upload(OLD, "0/fcamera.hevc", b"f" * 5_000_000, time=1000)
    self.fill(MIDDLE, 2000, size=2_000_000)
    self.assertEqual(self.fill(NEW, 3000, size=4_000_000)[1]["done"], True)
    index = self.json("GET", "/api/device/index", DEVICE)[1]
    self.assertEqual(sorted(self.store.meta(OLD)["files"]), ["0/qlog.zst"])
    self.assertEqual(sorted(index["drives"][OLD]), ["0/fcamera.hevc", "0/qlog.zst"])  # it isn't sent again
    self.assertEqual((index["stripped"], index["gone"], self.store.names()), ([], {}, [OLD, MIDDLE, NEW]))

  def test_an_older_drive_never_pushes_out_a_newer_one(self):
    for i, drive in enumerate((MIDDLE, NEW, "00000004--dddddddddd")):
      self.fill(drive, 2000 + i)
    status = self.fill(OLD, 1000)[0]
    self.assertEqual(status, 507)
    self.assertEqual(len(self.store.names()), 3)

  def test_the_free_space_floor(self):
    self.stop(self.server)
    self.start(floor=1_000_000_000)
    self.fill(OLD, 1000, size=1000)
    self.free = 1_000_000_500
    self.assertEqual(self.fill(MIDDLE, 2000, size=1000)[1]["done"], True)
    self.assertEqual(self.store.names(), [OLD, MIDDLE])  # half of it is there for small files
    self.free = 500_000_500
    self.assertEqual(self.fill(NEW, 3000, size=1000)[1]["done"], True)
    self.assertEqual(self.store.names(), [MIDDLE, NEW])

  def test_nothing_is_deleted_when_it_would_not_help(self):
    """Something else filled the server's disk: that is no reason to throw the drives away."""
    self.fill(OLD, 1000, size=1000)
    self.free = -1_000_000_000
    self.assertEqual(self.fill(MIDDLE, 2000, size=1000)[0], 507)
    self.assertEqual(self.store.names(), [OLD])

  def test_what_is_under_way_counts(self):
    self.upload(OLD, "0/qlog.zst", b"x" * 6_000_000, piece=10, time=1000)
    self.assertGreaterEqual(self.store.used(), 6_000_000)
    self.assertEqual(self.upload(MIDDLE, "0/qlog.zst", b"y" * 6_000_000, time=2000)[0], 507)

  # *** looking ***

  def test_listing_keep_delete(self):
    record = {"format": 1, "seconds": 130, "marks": [{"kind": "bookmark", "segment": 1, "seconds": 70.0}]}
    self.upload(OLD, "record.json", json.dumps(record).encode(), time=1000)
    self.upload(OLD, "1/qlog.zst", b"log", time=1000)
    self.upload(NEW, "0/qlog.zst", b"log", time=3000)
    answer = self.json("GET", "/api/drives")[1]
    self.assertEqual([d["drive"] for d in answer["drives"]], [NEW, OLD])
    old = answer["drives"][1]
    self.assertEqual((old["seconds"], old["minutes"], old["marks"], old["keep"], old["report"]), (130, 1, 1, False, False))
    self.assertEqual(self.json("GET", f"/api/drives/{OLD}")[1]["record"], record)
    post = {"X-Whiskers": "1"}
    self.assertEqual(self.request("POST", f"/api/drives/{OLD}/keep", body=b'{"keep": true}', headers=post)[0], 200)
    self.assertTrue(self.store.meta(OLD)["keep"])
    self.assertEqual(self.request("POST", f"/api/drives/{OLD}/delete", headers=post)[0], 200)
    self.assertEqual(self.request("GET", f"/api/drives/{OLD}")[0], 404)
    self.assertEqual(self.json("GET", "/api/device/index", DEVICE)[1]["gone"], {OLD: "deleted"})
    self.assertEqual(self.upload(OLD, "1/qlog.zst", b"log")[0], 410)

  def test_downloads_and_ranges(self):
    data = bytes(range(256)) * 100
    self.upload(OLD, "2/rlog.zst", data)
    status, body, response = self.request("GET", f"/files/{OLD}/2/rlog.zst")
    self.assertEqual((status, body), (200, data))
    self.assertIn(f'filename="{OLD}--2--rlog.zst"', response.headers["Content-Disposition"])
    for asked, expected in (("bytes=10-19", data[10:20]), ("bytes=25590-", data[25590:]), ("bytes=-5", data[-5:])):
      status, body, response = self.request("GET", f"/files/{OLD}/2/rlog.zst", headers={"Range": asked})
      self.assertEqual((status, body), (206, expected), asked)
    self.assertEqual(self.request("GET", f"/files/{OLD}/2/rlog.zst", headers={"Range": "bytes=999999-"})[0], 416)

  def test_pages_are_strict_and_a_report_cannot_run_anything(self):
    status, _, response = self.request("GET", "/")
    self.assertEqual(status, 200)
    self.assertIn("default-src 'self'", response.headers["Content-Security-Policy"])
    self.assertNotIn("unsafe", response.headers["Content-Security-Policy"])
    self.upload(OLD, "report.html", b"<script>alert(1)</script>")
    status, _, response = self.request("GET", f"/report/{OLD}")
    self.assertEqual(status, 200)
    self.assertTrue(response.headers["Content-Security-Policy"].startswith("sandbox; default-src 'none'"))
    for path in server.WEB.glob("*.*"):
      text = path.read_text(encoding="utf-8")
      self.assertNotIn("http://", text.replace("http://www.w3.org/2000/svg", ""))
      self.assertNotIn("https://", text)

  def picture(self, path: str) -> tuple[int, int]:
    """The size of a PNG for a Home Screen. It must not be see-through anywhere: phones make that black."""
    data = (server.WEB / path[1:]).read_bytes()
    self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n", path)
    self.assertIn(data[25], (2, 3), f"{path} has an alpha channel")
    self.assertNotIn(b"tRNS", data, path)
    width, height = struct.unpack(">II", data[16:24])
    return width, height

  def test_the_web_app_has_all_its_parts(self):
    manifest = json.loads((server.WEB / "manifest.webmanifest").read_text(encoding="utf-8"))
    self.assertEqual((manifest["id"], manifest["start_url"], manifest["scope"], manifest["display"]), ("/", "/", "/", "standalone"))
    wanted = [icon["src"] for icon in manifest["icons"]]
    self.assertEqual({(icon["purpose"], icon["sizes"]) for icon in manifest["icons"]},
                     {(purpose, size) for purpose in ("any", "maskable") for size in ("192x192", "512x512")})
    self.assertEqual(len(set(wanted)), 4, "a maskable icon needs more room around it than the other one: Android cuts it down to a circle")
    for icon in manifest["icons"]:
      self.assertEqual(icon["sizes"], "{}x{}".format(*self.picture(icon["src"])))
    wanted += re.findall(r'(?:href|src)="(/[^"#]+)"', (server.WEB / "share.html").read_text(encoding="utf-8").replace("/fresh/__VERSION__/", "/"))
    for page in ("index.html", "login.html"):
      text = (server.WEB / page).read_text(encoding="utf-8")
      self.assertEqual(self.picture(re.findall(r'rel="apple-touch-icon" sizes="180x180" href="(.*?)"', text)[0]), (180, 180))
      for needed in ("viewport-fit=cover", 'rel="manifest"', 'rel="apple-touch-icon"', 'name="apple-mobile-web-app-capable"'):
        self.assertIn(needed, text)
      launch = r"device-width: (\d+)px\) and \(device-height: (\d+)px\) and \(-webkit-device-pixel-ratio: (\d)\).*?href=\"(.*?)\""
      self.assertGreater(len(re.findall(launch, text)), 10)
      for width, height, scale, href in re.findall(launch, text):
        self.assertEqual(self.picture(href), (int(width) * int(scale), int(height) * int(scale)), href)  # an iPhone ignores one of another size
      wanted += re.findall(r'(?:href|src)="(/[^"#]+)"', text)
    wanted += re.findall(r'"(/[\w./-]+)"', (server.WEB / "sw.js").read_text(encoding="utf-8").split("const PICTURES")[0])
    for path in set(wanted):
      self.assertIn(path, {**server.PAGES, **server.SIGN_IN_PAGES}, path)
      if path in server.PAGES:
        self.assertEqual(self.request("GET", path)[0], 200, path)
    _, body, response = self.request("GET", "/sw.js", headers={"Accept-Encoding": "gzip"})
    self.assertIn(self.server.web_version.encode(), gzip.decompress(body))
    self.assertNotIn(b"__VERSION__", gzip.decompress(body))
    self.assertIn(f'data-version="{self.server.web_version}"', self.request("GET", "/")[1].decode())  # the same one, or it always seems to be old
    self.assertIn("javascript", response.headers["Content-Type"])

  def test_the_list_says_how_far_and_what_happened(self):
    record = {"summary": {"meters": 1610, "engagedMeters": 1290}, "marks": [{"kind": "jolt"}, {"kind": "jolt"}, {"kind": "bookmark"}]}
    self.upload(OLD, "record.json", json.dumps(record).encode(), time=1000)
    self.upload(NEW, "record.json", b'{"summary": [], "marks": 5}', time=3000)
    new, old = self.json("GET", "/api/drives")[1]["drives"]
    self.assertEqual((old["meters"], old["engagedMeters"], old["kinds"]), (1610, 1290, {"jolt": 2, "bookmark": 1}))
    self.assertNotIn("meters", new)

  def test_settings_keep_the_newest_versions(self):
    for i in range(store.SETTINGS_KEPT + 3):
      backup = json.dumps({"settings": {"WhiskersTightTurnAngle": i}}).encode()
      self.assertEqual(self.request("POST", "/api/device/settings", DEVICE, backup)[0], 200)
    self.request("POST", "/api/device/settings", DEVICE, backup)  # the same again isn't a new version
    versions = self.json("GET", "/api/settings")[1]["versions"]
    self.assertEqual(len(versions), store.SETTINGS_KEPT)
    self.assertEqual(self.json("GET", f"/api/settings/{versions[0]}")[1]["settings"]["WhiskersTightTurnAngle"], store.SETTINGS_KEPT + 2)
    self.assertEqual(self.request("GET", "/api/settings/..%2f..%2fdevice")[0], 404)
    self.assertEqual(self.request("POST", "/api/device/settings", DEVICE, b"[]")[0], 400)

  def test_status(self):
    self.assertEqual(self.request("POST", "/api/device/status", DEVICE, json.dumps({"free": 5, "version": "1.0", "evil": "x"}).encode())[0], 200)
    device = self.json("GET", "/api/drives")[1]["device"]
    self.assertEqual((device["free"], device["version"]), (5, "1.0"))
    self.assertNotIn("evil", device)
    self.assertGreater(device["seen"], 0)

  @unittest.skipIf(shutil.which("ffmpeg") is None, "no ffmpeg")
  def test_video_and_thumbnail(self):
    video = self.root / "v.ts"
    frames = b"".join(bytes([4 * n % 256]) * (526 * 330 * 3) for n in range(60))  # raw: not every ffmpeg can make up its own pictures
    subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "526x330", "-r", "20", "-i", "pipe:0", "-c:v", "libx264",
                    "-bf", "0", "-g", "15", "-pix_fmt", "yuv420p", "-output_ts_offset", "1000", "-f", "mpegts", str(video)], input=frames, check=True)
    self.upload(OLD, "0/qcamera.ts", video.read_bytes(), time=1000)
    self.assertAlmostEqual(self.store.meta(OLD)["durations"]["0"], 3.0, delta=0.2)
    status, body, response = self.request("GET", f"/video/{OLD}/0.mp4")
    self.assertEqual((status, response.headers["Content-Type"], body[4:8]), (200, "video/mp4", b"ftyp"))
    status, body, _ = self.request("GET", f"/thumb/{OLD}.jpg")
    self.assertEqual((status, body[:2]), (200, b"\xff\xd8"))
    self.assertEqual(self.request("GET", f"/video/{OLD}/1.mp4")[0], 404)
    self.upload(NEW, "0/qcamera.ts", b"not a video" * 100)
    self.assertEqual(self.request("GET", f"/video/{NEW}/0.mp4")[0], 500)
    self.assertFalse(list(self.store.cache.rglob(".*")))

  def test_without_ffmpeg(self):
    self.upload(OLD, "0/qcamera.ts", b"x" * 1000)
    with mock.patch.object(self.server.videos, "ffmpeg", None):
      self.assertEqual(self.request("GET", f"/video/{OLD}/0.mp4")[0], 501)


if __name__ == "__main__":
  unittest.main()
