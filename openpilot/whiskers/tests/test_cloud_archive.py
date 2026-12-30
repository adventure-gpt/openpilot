"""WhiskersCloud's Archive page: the archive on the operator's PC, through the server, also while the PC is off, slow, broken or somebody else's.

TestServer has a stand-in for the PC that misbehaves on request, and only needs what the server itself needs, so it also runs on the server box with its
Python 3.8. TestArchive has the real service of pipeline/archive_service.py on the other end, which needs a newer Python.
"""
from __future__ import annotations

import contextlib
import hashlib
import http.client
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

try:
  from openpilot.tools.whiskers.cloud import desktop, media, server, store, story
  from openpilot.whiskers.tests import cloud_media as made
except ImportError:  # on the server box
  import cloud_media as made  # ty: ignore[import-not-found]
  import desktop  # ty: ignore[import-not-found]
  import media  # ty: ignore[import-not-found]
  import server  # ty: ignore[import-not-found]
  import store  # ty: ignore[import-not-found]
  import story  # ty: ignore[import-not-found]
try:
  from openpilot.tools.whiskers.pipeline import archive, archive_service
except (ImportError, SyntaxError):
  archive_service = None  # type: ignore[assignment]

HERE, ONLY_THERE, HALF = "00000003--cccccccccc", "00000001--aaaaaaaaaa", "00000002--bbbbbbbbbb"
VIEWER, SECRET = "v" * 43, "s" * 43
LIST = {"free": 5_000, "total": 9_000, "preparing": 0, "drives": [
  {"drive": HERE, "time": 3000.0, "size": 10, "seconds": 60, "counts": {"qcamera.ts": 1}},
  {"drive": ONLY_THERE, "time": 1000.0, "size": 20, "seconds": 60, "counts": {}},
  {"drive": "../../etc", "time": 1.0, "size": 1, "counts": {}}]}


class PretendPC(ThreadingHTTPServer):
  daemon_threads = True

  def __init__(self):
    super().__init__(("127.0.0.1", 0), PretendHandler)
    self.does, self.asked, self.connections, self.wait = "", [], 0, threading.Event()

  def process_request(self, request, client_address):
    self.connections += 1
    super().process_request(request, client_address)


class PretendHandler(BaseHTTPRequestHandler):
  protocol_version = "HTTP/1.1"

  def log_message(self, format, *args):  # noqa: A002
    pass

  def say(self, status: int, body: bytes, kind: str = "application/json", **headers):
    self.send_response(status)
    for name, value in {"Content-Type": kind, "Content-Length": str(len(body)), **{k.replace("_", "-"): v for k, v in headers.items()}}.items():
      self.send_header(name, value)
    self.end_headers()
    if self.command != "HEAD":
      self.wfile.write(body)

  def do_GET(self):
    pc = self.server
    pc.asked.append((self.command, self.path, dict(self.headers)))
    if pc.does == "waits":
      pc.wait.wait(20)
    if pc.does == "refuses" or self.headers.get("Authorization") != f"Bearer {SECRET}":
      return self.say(401, b"{}")
    if pc.does == "disk":
      return self.say(503, b'{"error": "no disk", "why": "disk"}')
    if pc.does == "prepares":
      return self.say(409, json.dumps({"error": "getting ready", "preparing": 3, "of": 7, "path": "C:\\private"}).encode())
    if pc.does == "nonsense":
      return self.say(200, b"<html>", "text/html")
    if pc.does == "can't read it":
      return self.say(500, json.dumps({"error": "This part of the video couldn't be made.", "unmade": True, "path": "C:\\private"}).encode())
    if pc.does == "fails":
      return self.say(500, b'{"error": "secret details"}')
    if pc.does == "breaks":
      self.send_response(200)
      self.send_header("Content-Length", "1000")
      self.end_headers()
      self.wfile.write(b"x" * 500)
      self.close_connection = True
      return None
    if self.path == "/api/drives":
      return self.say(200, json.dumps(LIST).encode())
    if self.path.startswith("/api/drives/"):
      return self.say(200, json.dumps({**LIST["drives"][0], "drive": self.path.split("/")[-1]}).encode())
    wanted = re.fullmatch(r"bytes=(\d+)-(\d+)", self.headers.get("Range", ""))
    body = bytes(range(200))
    if wanted:
      a, b = int(wanted[1]), int(wanted[2])
      return self.say(206, body[a:b + 1], "video/mp4", Content_Range=f"bytes {a}-{b}/200", Accept_Ranges="bytes", Set_Cookie="evil=1", X_Path="C:\\private")
    return self.say(200, body, "text/evil" if self.path.startswith("/files/") else "video/mp4", ETag='"abc"')

  do_HEAD = do_GET


class ArchiveTest(unittest.TestCase):
  """The server, with nothing set up yet."""

  def setUp(self):
    folder = tempfile.TemporaryDirectory(**({"ignore_cleanup_errors": True} if sys.version_info >= (3, 10) else {}))
    self.addCleanup(folder.cleanup)
    self.root = Path(folder.name) / "cloud"
    self.store = store.Store(self.root, store.GB, 0, free_space=lambda: 100 * store.GB)
    self.server = self.run_server(server.Server("127.0.0.1", 0, self.store, {"device": "d" * 43, "viewer": VIEWER}))
    self.server.quiet = True

  def run_server(self, web):
    threading.Thread(target=web.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    self.addCleanup(web.server_close)
    self.addCleanup(web.shutdown)
    return web

  def connect(self, port: int, token: str = SECRET) -> None:
    store.write_json(self.root / "desktop.json", {"address": "127.0.0.1", "port": port, "token": token})

  def request(self, method: str, path: str, body: bytes | None = None, headers: dict | None = None):
    connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=60)
    self.addCleanup(connection.close)
    connection.request(method, path, body, {"Authorization": f"Bearer {VIEWER}", **(headers or {})})
    answer = connection.getresponse()
    return answer.status, answer.read(), answer

  def json(self, path: str, method: str = "GET", body: dict | None = None):
    status, data, _ = self.request(method, path, None if body is None else json.dumps(body).encode(), {"X-Whiskers": "1"} if method == "POST" else None)
    return status, json.loads(data)

  def put(self, drive: str, title: str = "", **files: bytes) -> None:
    """Into the cloud. The name of a file is written with __ for a slash and _ for a dot."""
    about = {}
    for name, data in files.items():
      rel = name.lstrip("m").replace("__", "/").replace("_", ".")
      path = self.store.drives / drive / "files" / rel
      path.parent.mkdir(parents=True, exist_ok=True)
      path.write_bytes(data)
      about[rel] = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    store.write_json(self.store.drives / drive / "meta.json", {"time": 3333.0, "title": title, "files": about, "durations": {}})


class TestServer(ArchiveTest):
  def setUp(self):
    super().setUp()
    self.pc = self.run_server(PretendPC())
    self.connect(self.pc.server_address[1])

  def test_not_set_up(self):
    (self.root / "desktop.json").unlink()
    self.assertEqual(self.json("/api/session")[1], {"public": False, "archive": False})
    status, said = self.json("/archive/api/drives")
    self.assertEqual((status, said["set"], said["available"], said["drives"]), (200, False, False, []))
    status, said = self.json(f"/archive/api/drives/{HERE}")
    self.assertEqual((status, said["pc"]), (424, "unset"))
    self.assertEqual(self.pc.asked, [])

  def test_list_with_what_the_cloud_knows(self):
    self.put(HERE, "To the lake", m0__qcamera_ts=b"1", m0__fcamera_hevc=b"2", m1__qcamera_ts=b"3")
    self.assertTrue(self.json("/api/session")[1]["archive"])
    status, said = self.json("/archive/api/drives")
    self.assertEqual((status, said["available"], said["free"]), (200, True, 5_000))
    first, second = said["drives"]  # and not the one that isn't a drive
    self.assertEqual((first["drive"], first["title"], first["cloud"], first["lacks"], first["time"]), (HERE, "To the lake", True, 2, 3333.0))
    self.assertEqual((second["drive"], second["title"], second["cloud"], second["lacks"]), (ONLY_THERE, "", False, 0))
    self.assertTrue(self.json(f"/api/drives/{HERE}")[1]["archived"])

  def test_how_the_archive_is_doing(self):
    """In the PC's own words on the Status page, and for the 3X's Health page, also after the PC was turned off."""
    device = {"Authorization": f"Bearer {'d' * 43}"}
    self.assertEqual(json.loads(self.request("GET", "/api/device/index", headers=device)[1])["archive"], {})
    before = self.json("/api/health")[1]["problems"]
    self.assertFalse(any("Archive" in p for p in before))
    for health, expected in (({"problem": False, "text": "71 of 2,000 GB free."}, []),
                             ({"problem": True, "text": "It is full. " + "x" * 1000}, ["Archive on your PC: It is full. " + "x" * 388]),
                             ({"problem": True, "text": ["<b>"]}, []), ("nonsense", []), (None, [])):  # fmt: skip
      with mock.patch.dict(LIST, health=health):
        self.assertEqual(self.json("/archive/api/drives")[0], 200)
      self.connect(1)
      self.server.desktop.drives()
      said = self.json("/api/health")[1]
      self.assertEqual([p for p in said["problems"] if p not in before], expected)
      told = json.loads(self.request("GET", "/api/device/index", headers=device)[1])["archive"]
      self.assertEqual(told, said["archive"])
      self.assertEqual(sorted(told), ["at", "problem", "text"] if isinstance(health, dict) and isinstance(health["text"], str) else [])
      self.connect(self.pc.server_address[1])
    (self.root / "desktop.json").unlink()  # not set up anymore
    self.assertEqual(self.json("/api/health")[1]["archive"], {})

  def test_while_the_pc_is_off_the_last_list_stays(self):
    self.assertTrue(self.json("/archive/api/drives")[1]["available"])
    self.connect(1)  # nobody listens there
    for path in ("/archive/api/drives", "/archive/api/drives?known=1"):
      status, said = self.json(path)
      self.assertEqual((status, said["available"], len(said["drives"])), (200, False, 2))
      self.assertGreater(said["at"], 0)
    self.assertEqual(self.json("/archive/api/drives")[1]["why"], "stopped")
    self.assertEqual(len(desktop.Desktop(self.root).known()["drives"]), 2)  # also after a restart
    status, said = self.json(f"/archive/play/{HERE}/road/sd.json")
    self.assertEqual((status, said["pc"]), (424, "stopped"))
    self.assertNotIn("127.0.0.1", json.dumps(said))
    self.connect(self.pc.server_address[1])
    self.assertTrue(self.json("/archive/api/drives")[1]["available"])  # by itself, without a restart

  def test_a_pc_that_is_gone_costs_its_seconds_only_once(self):
    tries = []

    def gone(connection):
      tries.append(connection.timeout)
      raise TimeoutError if sys.version_info >= (3, 10) else __import__("socket").timeout
    with mock.patch.object(http.client.HTTPConnection, "connect", gone):
      desk = self.server.desktop
      for _ in range(5):
        with self.assertRaises(desktop.Away) as caught, desk.open("/api/drives"):
          pass
        self.assertEqual(caught.exception.why, "off")
      self.assertEqual(tries, [desktop.CONNECT])
      self.assertEqual(desk.drives()["why"], "off")  # somebody who opens the page wants to know it now
      self.assertEqual(len(tries), 2)

  def test_what_goes_wrong_is_said_and_never_looks_like_the_cloud_itself(self):
    paths = (f"/archive/api/drives/{HERE}", f"/archive/play/{HERE}/road/sd.json", f"/archive/save/{HERE}.mp4", f"/archive/api/story/{HERE}")
    for does, why in (("refuses", "refused"), ("disk", "disk"), ("nonsense", None), ("fails", "broken")):
      self.pc.does = does
      for path in paths if does != "nonsense" else paths[:1]:
        status, body, _ = self.request("GET", path)
        self.assertEqual(status, 424, (does, path))  # not 401, at which the browser signs out, nor 502 to 504, which it takes for no connection
        self.assertEqual(json.loads(body).get("pc"), why or "broken")
        self.assertNotIn(b"secret details", body)
      self.assertFalse(self.json("/archive/api/drives")[1]["available"])
    self.pc.does = "prepares"
    status, said = self.json(paths[1])
    self.assertEqual((status, said), (409, {"error": "getting ready", "preparing": 3, "of": 7}))
    self.pc.does = "can't read it"  # that isn't a PC that doesn't answer: the page must not go on asking
    self.assertEqual(self.json(paths[1]), (500, {"error": "This part of the video couldn't be made.", "unmade": True}))

  def test_a_connection_that_breaks_is_not_a_whole_file(self):
    self.pc.does = "breaks"
    with self.assertRaises(http.client.IncompleteRead):
      self.request("GET", f"/archive/save/{HERE}.mp4")

  def test_the_cloud_goes_on_while_the_pc_hangs(self):
    self.put(HERE, m0__qcamera_ts=b"1")
    self.server.desktop.room = threading.BoundedSemaphore(3)
    self.pc.does = "waits"
    self.addCleanup(self.pc.wait.set)
    waiting = [threading.Thread(target=lambda: self.request("GET", f"/archive/play/{HERE}/road/sd.json"), daemon=True) for _ in range(3)]
    for thread in waiting:
      thread.start()
    end = time.monotonic() + 10
    while len(self.pc.asked) < 3 and time.monotonic() < end:
      time.sleep(0.02)
    began = time.monotonic()
    self.assertEqual(self.json("/api/drives")[0], 200)
    self.assertEqual(self.json(f"/api/drives/{HERE}")[0], 200)
    self.assertEqual(self.json("/archive/api/drives?known=1")[0], 200)
    self.assertLess(time.monotonic() - began, 3)
    real = self.server.desktop.room.acquire
    with mock.patch.object(self.server.desktop.room, "acquire", lambda timeout: real(timeout=0.05)):
      self.assertEqual(self.json(f"/archive/api/drives/{HERE}")[1]["pc"], "busy")

  def test_an_answer_that_never_comes(self):
    self.pc.does = "waits"
    self.addCleanup(self.pc.wait.set)
    with mock.patch.object(desktop, "ANSWER", 0.3):
      began = time.monotonic()
      self.assertEqual(self.json(f"/archive/api/drives/{HERE}")[1]["pc"], "slow")  # it took the call, so it is on
      self.assertEqual(self.json("/archive/api/drives")[1]["why"], "slow")
      self.assertLess(time.monotonic() - began, 5)

  def test_ranges_and_headers_that_go_on(self):
    status, body, answer = self.request("GET", f"/archive/save/{HERE}.mp4?view=wide&quality=hd&from=1.5&to=20&download=1", headers={"Range": "bytes=10-19"})
    self.assertEqual((status, body, answer.headers["Content-Range"]), (206, bytes(range(10, 20)), "bytes 10-19/200"))
    self.assertEqual((answer.headers["Accept-Ranges"], answer.headers["Content-Type"]), ("bytes", "video/mp4"))
    self.assertEqual([answer.headers[h] for h in ("Set-Cookie", "X-Path")], [None, None])
    self.assertEqual(answer.headers["Content-Security-Policy"], server.CSP)
    self.assertEqual(self.pc.asked[-1][1], f"/save/{HERE}.mp4?from=1.5&to=20&view=wide&quality=hd&download=1")
    status, body, answer = self.request("GET", f"/archive/files/{HERE}/0/fcamera.hevc")
    self.assertEqual((status, len(body), answer.headers["Content-Type"], answer.headers["ETag"]), (200, 200, "application/octet-stream", '"abc"'))
    status, body, answer = self.request("HEAD", f"/archive/files/{HERE}/0/fcamera.hevc")
    self.assertEqual((status, body, answer.headers["Content-Length"]), (200, b"", "200"))
    self.assertEqual(self.request("GET", f"/archive/report/{HERE}")[2].headers["Content-Security-Policy"], server.REPORT_CSP)

  def test_nothing_else_can_be_asked_of_the_pc(self):
    for path in ("/archive", "/archive/", "/archive/api/status", "/archive/api/drives/..", "/archive/files/../../x", f"/archive/files/{HERE}/../../x",
                 f"/archive/files/{HERE}/%2e%2e/%2e%2e/x", f"/archive/files/{HERE}/0/..%5c..%5cx", f"/archive/files/{HERE}/0/fcamera.hevc.partial",
                 f"/archive/files/{HERE}/sha256.json", f"/archive/files/{HERE}/C:/Windows/win.ini", f"/archive/video/{HERE}/0.mp4", "/archive//api/drives",
                 f"/archive/play/{HERE}/road/sd.json/x", f"/archive/play/{HERE}/0/small/0-5.m4s%0d%0aX:%20y", f"/archive/thumb/{HERE}.jpg/../x",
                 f"/archive/files/{HERE}/%D9%A3/qcamera.ts", "/archive/api/settings", "/archive/api/account"):
      status, _, _ = self.request("GET", path)
      self.assertIn(status, (400, 404), path)
    with self.assertRaises(store.Refused):
      desktop.path_of(f"/files/{HERE}/\u0663/qcamera.ts", {})  # a three, but not one of ours
    self.assertEqual(self.pc.asked, [])
    for query in ("t=-1", "t=1&e=x", "view=roof", "quality=best", "from=1e9", "au=zz", "to=1%0d%0a"):
      self.assertEqual(self.request("GET", f"/archive/save/{HERE}.mp4?{query}")[0], 400, query)
    self.assertEqual(self.request("GET", f"/archive/save/{HERE}.mp4?token=x&url=http://example.com&view=road")[0], 200)
    self.assertEqual([path for _, path, _ in self.pc.asked], [f"/save/{HERE}.mp4?view=road"])

  def test_only_reading(self):
    self.put(HERE, m0__qcamera_ts=b"1")
    self.json("/archive/api/drives")
    before = len(self.pc.asked)
    for method, path in (("POST", f"/archive/api/drives/{HERE}/delete"), ("POST", f"/archive/api/drives/{HERE}/keep"), ("POST", "/archive/x"),
                         ("PUT", f"/archive/files/{HERE}/0/qcamera.ts"), ("DELETE", f"/archive/files/{HERE}/0/qcamera.ts")):
      self.assertIn(self.request(method, path, b"{}", {"X-Whiskers": "1"})[0], (404, 405, 501), path)
    self.assertEqual(self.request("POST", f"/archive/api/drives/{HERE}/about", b"{}")[0], 403)  # as from another website
    self.assertEqual(self.store.names(), [HERE])
    self.assertEqual(len(self.pc.asked), before)

  def test_a_name_outlives_the_cloud_s_copy(self):
    self.put(HERE, m0__qcamera_ts=b"1")
    self.assertEqual(self.json(f"/archive/api/drives/{HERE}/about", "POST", {"title": "x"})[0], 404)  # the archive isn't known yet
    self.json("/archive/api/drives")
    self.assertEqual(self.json(f"/api/drives/{HERE}/about", "POST", {"title": "To the lake", "note": "Rain"})[0], 200)
    self.assertEqual(self.json(f"/archive/api/drives/{ONLY_THERE}/about", "POST", {"title": "Old one"})[0], 200)
    self.store.remove(HERE, "pruned")
    lines = {d["drive"]: d for d in self.json("/archive/api/drives")[1]["drives"]}
    self.assertEqual((lines[HERE]["title"], lines[HERE]["note"], lines[HERE]["cloud"]), ("To the lake", "Rain", False))
    self.assertEqual(lines[ONLY_THERE]["title"], "Old one")
    self.assertEqual(self.json(f"/archive/api/drives/{HERE}")[1]["title"], "To the lake")
    self.assertEqual(self.json(f"/archive/api/drives/{ONLY_THERE}/about", "POST", {"title": ""})[0], 200)
    self.assertNotIn(ONLY_THERE, self.server.desktop.titles())

  def test_pictures_stay_when_the_pc_goes(self):
    first = self.request("GET", f"/archive/thumb/{HERE}.jpg")
    self.connect(1)
    second = self.request("GET", f"/archive/thumb/{HERE}.jpg")
    self.assertEqual((first[0], first[1]), (second[0], second[1]))
    self.assertEqual(self.request("GET", f"/archive/thumb/{ONLY_THERE}.jpg")[0], 424)
    self.store.clean()
    self.assertEqual(self.request("GET", f"/archive/thumb/{HERE}.jpg")[0], 200)

  def test_connections_are_used_again(self):
    desk = self.server.desktop

    def ask():
      self.assertEqual(self.request("GET", f"/archive/save/{HERE}.mp4")[0], 200)
      end = time.monotonic() + 10
      while not desk._spare and time.monotonic() < end:  # it is put back just after the answer
        time.sleep(0.01)
    for _ in range(6):
      ask()
    self.assertEqual(self.pc.connections, 1)
    desk._spare = [(-1e9, where, connection) for _, where, connection in desk._spare]  # it waited too long
    ask()
    self.assertEqual(self.pc.connections, 2)
    desk._spare[0][2].sock.close()  # the PC was restarted: that is no reason to say that it is gone
    ask()

  def test_the_token_stays_between_the_two(self):
    self.server.quiet = False
    seen = io.StringIO()
    with contextlib.redirect_stderr(seen):
      answers = [self.request("GET", path) for path in ("/archive/api/drives", "/api/session", f"/archive/api/drives/{HERE}", f"/archive/save/{HERE}.mp4",
                                                       "/api/health", "/api/storage", "/api/events", "/api/drives", "/", "/app.js", "/player.js")]
      self.pc.does = "refuses"
      answers.append(self.request("GET", f"/archive/save/{HERE}.mp4"))
      self.assertEqual(self.request("GET", "/files/../desktop.json")[0], 400)
    for _, body, answer in answers:
      self.assertNotIn(SECRET.encode(), body + str(answer.headers).encode())
    self.assertNotIn(SECRET, seen.getvalue())
    self.assertNotIn(VIEWER, "".join(str(asked) for asked in self.pc.asked))  # nor does the PC get to see the viewer's
    with contextlib.suppress(OSError):
      target = self.store.back_up()
      import tarfile
      with tarfile.open(target) as tar:
        self.assertNotIn("desktop.json", tar.getnames())


@unittest.skipIf(archive_service is None, "needs a newer Python than the server's")
class TestArchive(ArchiveTest):
  """The real service on the other end, with an archive as archive.py makes it."""

  def setUp(self):
    super().setUp()
    self.disk, self.cache = self.root.parent / "disk", self.root.parent / "archive-cache"
    self.disk.mkdir()
    (self.disk / archive.MARKER).write_text("x")
    self.said: list = []
    self.known: dict = {}
    self.playing = False
    self.fill(HERE, minutes=2)
    self.pc = self.start()

  def where(self) -> Path:
    if not (self.disk / archive.MARKER).is_file():
      raise archive.NotReady("not there")
    return self.disk

  def start(self, **how):
    shelf = archive_service.Shelf(self.cache, self.where, lambda: self.known)
    web = archive_service.ArchiveServer("127.0.0.1", 0, shelf, SECRET, how.get("clients", {"127.0.0.1"}), self.said.append, lambda: self.playing)
    web.start()
    self.addCleanup(web.end)
    self.connect(web.server_address[1])
    return web

  def file(self, name: str, data: bytes, compared: bool = True) -> None:
    """name as archive.py's: <drive>/files/<minute>/<file> or <drive>/view/<minute>/<copy>."""
    path = self.disk / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if compared:
      drive, rest = name.split("/", 1)
      archive.compared(self.disk, {drive: {rest[6:] if rest.startswith("files/") else rest: hashlib.sha256(data).hexdigest()}})

  def fill(self, drive: str, minutes: int = 1, copies: bool = True, originals: bool = True) -> None:
    record = {"drive": drive, "started": "2026-12-20T17:00:00+00:00", "seconds": 60 * minutes, "marks": [{"kind": "bookmark", "segment": 0, "seconds": 5.0}],
              "summary": {"meters": 1000, "engagedMeters": 900}}
    self.file(f"{drive}/files/record.json", json.dumps(record).encode())
    for m in range(minutes):
      self.file(f"{drive}/files/{m}/qcamera.ts", made.qcamera(m, frames=1200))
      for name in ("fcamera", "ecamera", "dcamera") if originals else ():
        self.file(f"{drive}/files/{m}/{name}.hevc", made.hevc(size=200 + len(name) + ord(name[0])))
      for view in ("road", "wide", "cabin") if copies else ():
        for size in ("hd", "sd") if view != "road" else ("hd",):
          self.file(f"{drive}/view/{m}/{view}.{size}.h264", made.h264(size=300))

  def lines(self) -> dict:
    status, said = self.json("/archive/api/drives")
    self.assertEqual((status, said["available"]), (200, True), said)
    return {d["drive"]: d for d in said["drives"]}

  def patiently(self, path: str):
    for _ in range(200):
      status, body, answer = self.request("GET", path)
      if status != 409:
        return status, body, answer
      time.sleep(0.05)
    raise AssertionError(f"{path} is never ready")

  def ask_pc(self, path: str, token: str | None = SECRET, method: str = "GET", headers: dict | None = None):
    connection = http.client.HTTPConnection("127.0.0.1", self.pc.server_address[1], timeout=30)
    self.addCleanup(connection.close)
    connection.putrequest(method, path, skip_host=False)
    for name, value in {**({"Authorization": f"Bearer {token}"} if token else {}), **(headers or {})}.items():
      connection.putheader(name, value)
    connection.endheaders()
    answer = connection.getresponse()
    return answer.status, answer.read(), answer

  # *** what is there ***

  def test_list(self):
    self.known = {HERE: {"started": 1_798_000_000.0, "km": 5.0, "engaged_km": 1.0, "driver": "robin"}}
    self.pc.shelf._known = (0.0, {})  # the helper may have asked already, and that counts for half a minute
    self.put(HERE, "Named in the cloud", m0__qcamera_ts=b"1", m1__qcamera_ts=b"1", m2__qcamera_ts=b"1", m0__rlog_zst=b"1")
    line = self.lines()[HERE]
    self.assertRegex(self.json("/archive/api/drives")[1]["health"]["text"], r"^[\d,]+ of [\d,]+ GB free\. ")
    archive.write(self.disk / "room.json", {"full": "video", "asked": store.now(), "deleted": {"files": 1200, "bytes": 5, "last": 1_798_000_000}})
    health = self.json("/archive/api/drives")[1]["health"]
    self.assertTrue(health["problem"])
    self.assertIn("New full-size videos aren't saved. Logs still are. The oldest full-size videos make room: 1,200 went so far, the last on", health["text"])
    self.assertIn(f"Archive on your PC: {health['text']}", self.json("/api/health")[1]["problems"])
    self.assertEqual({k: line[k] for k in ("title", "minutes", "originals", "marks", "meters", "engagedMeters", "driver", "cloud", "lacks", "copying")},
                     {"title": "Named in the cloud", "minutes": 2, "originals": 6, "marks": 1, "meters": 1000, "engagedMeters": 900, "driver": "robin",
                      "cloud": True, "lacks": 2, "copying": False})
    self.assertAlmostEqual(line["seconds"], 120, delta=0.2)
    self.assertEqual((line["checked"], line["all"]), (19, 19))
    self.assertEqual(line["size"], sum(p.stat().st_size for p in (self.disk / HERE).rglob("*") if p.is_file() and p.name != "sha256.json"))

  def test_what_is_only_partly_copied(self):
    self.fill(HALF, minutes=1, copies=False, originals=False)
    self.file(f"{HALF}/files/0/fcamera.hevc.partial", b"half", compared=False)
    self.file(f"{HALF}/files/0/notes.txt", b"private", compared=False)
    line = self.lines()[HALF]
    self.assertEqual((line["copying"], line["originals"], line["all"]), (True, 0, 2))
    self.assertEqual(self.request("GET", f"/archive/files/{HALF}/0/fcamera.hevc")[0], 404)
    self.assertEqual(self.request("GET", f"/archive/files/{HALF}/0/notes.txt")[0], 404)
    self.assertEqual(self.ask_pc(f"/files/{HALF}/0/fcamera.hevc.partial")[0], 404)
    self.assertEqual(self.patiently(f"/archive/play/{HALF}/road/sd.json")[0], 200)  # what is there already plays
    self.assertEqual(json.loads(self.patiently(f"/archive/play/{HALF}/wide/hd.json")[1])["pieces"], [])
    with mock.patch.object(archive_service, "now", lambda: store.now() + 3600):  # nobody goes on with it
      self.assertFalse(self.lines()[HALF]["copying"])
    (self.disk / HALF / "files" / "0" / "fcamera.hevc.partial").unlink()
    self.file(f"{HALF}/files/0/fcamera.hevc", made.hevc())
    line = self.lines()[HALF]
    self.assertEqual((line["copying"], line["originals"]), (False, 1))

  def test_details_with_the_hashes(self):
    status, said = self.json(f"/archive/api/drives/{HERE}")
    self.assertEqual(status, 200)
    data = (self.disk / HERE / "files" / "1" / "ecamera.hevc").read_bytes()
    self.assertEqual(said["hashes"]["1/ecamera.hevc"], hashlib.sha256(data).hexdigest())
    self.assertEqual(said["files"]["1/ecamera.hevc"], len(data))
    self.assertEqual(said["views"]["cabin"], {"original": 2, "hd": 2, "sd": 2, "any": 2})
    self.assertEqual(sorted(said["durations"]), ["0", "1"])
    self.assertNotIn(str(self.disk), json.dumps(said))
    self.assertEqual(self.request("GET", f"/archive/api/drives/{ONLY_THERE}")[0], 404)

  def test_nothing_in_the_archive_changes(self):
    before = {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in self.disk.rglob("*")}
    self.lines()
    for path in (f"/archive/play/{HERE}/cabin/original.json", f"/archive/api/story/{HERE}", f"/archive/save/{HERE}.mp4", f"/archive/files/{HERE}/record.json"):
      self.assertEqual(self.patiently(path)[0], 200)
    self.assertEqual({p: (p.stat().st_size, p.stat().st_mtime_ns) for p in self.disk.rglob("*")}, before)

  # *** playing ***

  def test_every_camera_in_every_quality(self):
    for view in media.VIEWS:
      for quality in ("sd", "hd", "original"):
        status, body, _ = self.patiently(f"/archive/play/{HERE}/{view}/{quality}.json")
        stream = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual([m[0] for m in stream["minutes"]], [0, 1], (view, quality))
        self.assertEqual(stream["headers"][0]["codec"].startswith("hvc1"), quality == "original")
        header = self.request("GET", f"/archive/play/{HERE}/{stream['headers'][0]['url']}")
        self.assertEqual((header[0], [kind for kind, _ in made.boxes(header[1])]), (200, ["ftyp", "moov"]))
        for piece in (stream["pieces"][0], stream["pieces"][-1]):
          status, body, answer = self.request("GET", f"/archive/play/{HERE}/{piece[2]}")
          self.assertEqual((status, [kind for kind, _ in made.boxes(body)], answer.headers["Content-Type"]), (200, ["moof", "mdat"], "video/iso.segment"))
      status, body, answer = self.request("GET", f"/archive/play/{HERE}/{view}/master.m3u8")
      self.assertEqual((status, answer.headers["Content-Type"]), (200, "application/vnd.apple.mpegurl"))
      playlist = self.request("GET", f"/archive/play/{HERE}/{view}/hd.m3u8")[1].decode()
      self.assertTrue(all(not line.startswith("/") for line in playlist.splitlines()))  # or it would ask the cloud instead of the archive

  def test_the_same_as_the_cloud_plays(self):
    shutil.copytree(self.disk / HERE, self.store.drives / HERE)
    store.write_json(self.store.drives / HERE / "meta.json", {"time": 1.0, "files": {}, "durations": {}})
    there, here = json.loads(self.patiently(f"/archive/play/{HERE}/wide/hd.json")[1]), self.json(f"/play/{HERE}/wide/hd.json")[1]
    self.assertEqual(there, here)
    self.assertEqual(self.request("GET", f"/archive/play/{HERE}/{there['pieces'][3][2]}")[1], self.request("GET", f"/play/{HERE}/{here['pieces'][3][2]}")[1])

  def test_seeking_in_a_whole_drive_and_in_a_file(self):
    url = f"/archive/save/{HERE}.mp4?view=cabin&quality=original"
    status, whole, answer = self.patiently(url)
    self.assertEqual((status, answer.headers["Accept-Ranges"]), (200, "bytes"))
    self.assertEqual([kind for kind, _ in made.boxes(whole)], ["ftyp", "moov", "mdat"])
    size = len(whole)
    for start, end in ((0, 99), (size // 2, size // 2 + 70_000), (size - 5, size - 1)):
      status, part, answer = self.request("GET", url, headers={"Range": f"bytes={start}-{end}"})
      self.assertEqual((status, part == whole[start:end + 1], answer.headers["Content-Range"]), (206, True, f"bytes {start}-{end}/{size}"))
    self.assertEqual(self.request("GET", url, headers={"Range": f"bytes={size}-"})[0], 416)
    data = (self.disk / HERE / "files" / "0" / "dcamera.hevc").read_bytes()
    status, part, answer = self.request("GET", f"/archive/files/{HERE}/0/dcamera.hevc", headers={"Range": "bytes=-500"})
    self.assertEqual((status, part), (206, data[-500:]))
    self.assertEqual(answer.headers["ETag"], f'"{hashlib.sha256(data).hexdigest()}"')
    self.assertIn("attachment", answer.headers["Content-Disposition"])

  def test_a_video_that_nobody_has_looked_through(self):
    self.playing = True  # so that it isn't done already
    self.fill(HALF, minutes=3, copies=False)
    real, slow = media.index_raw, threading.Semaphore(0)

    def index_raw(path, hevc):
      slow.acquire(timeout=10)
      return real(path, hevc)
    with mock.patch.object(media, "index_raw", index_raw), mock.patch.object(archive_service, "PATIENCE", 0.1):
      def left(wanted: int) -> None:
        end = time.monotonic() + 30
        while (said := self.json(f"/archive/play/{HALF}/wide/original.json"))[1].get("preparing", 0) > wanted and time.monotonic() < end:
          pass
        self.assertEqual((said[0], said[1].get("preparing"), said[1].get("of")), (409, wanted, 6))
      left(3)  # the small videos are quick, and the originals wait for this test
      slow.release()
      left(2)
      slow.release(5)
      status, body, _ = self.patiently(f"/archive/play/{HALF}/wide/original.json")
    self.assertEqual((status, len(json.loads(body)["minutes"])), (200, 3))

  def test_everything_is_looked_through_in_the_background_but_not_beside_a_game(self):
    helper, reels = self.pc.helper, self.pc.media
    reels.drives = self.pc.shelf.ready()
    every = [(HERE, m, source) for source in media.SOURCES for m in reels.minutes(HERE, source)]
    self.assertEqual(len(every), 18)
    end = time.monotonic() + 40
    while (reels.lacking(every) or helper.finished.get(HERE) is None) and time.monotonic() < end:
      time.sleep(0.05)
    self.assertEqual(reels.lacking(every), [])
    self.playing = True
    helper.looked = 0.0
    self.fill(HALF)
    with reels.changed:
      reels.changed.notify_all()
    time.sleep(0.7)
    self.assertTrue(helper.paused)
    self.assertEqual(len(reels.lacking([(HALF, 0, "small")])), 1)

  def test_story(self):
    zstandard = None
    with contextlib.suppress(ImportError):
      import zstandard
    if zstandard is None:
      self.skipTest("no zstandard")
    packed = zstandard.ZstdCompressor().compress(b"log" * 100_000)
    self.assertEqual(story.unzstd_package(packed), b"log" * 100_000)
    self.assertEqual(story.unzstd_package(packed + zstandard.ZstdCompressor().compress(b"more")), b"log" * 100_000 + b"more")
    self.assertTrue((b"log" * 100_000).startswith(story.unzstd_package(packed[:-9])))
    self.assertEqual(story.unzstd_package(b"not zstd at all"), b"")
    self.file(f"{HERE}/files/0/qlog.zst", packed)
    self.assertEqual(self.patiently(f"/archive/api/story/{HERE}")[:2], (200, b'{"speed": [], "places": [], "engaged": [], "known": []}'))

  # *** who may ask, and for what ***

  def test_only_with_the_token_and_only_from_the_server(self):
    for path in ("/api/drives", f"/files/{HERE}/record.json", f"/play/{HERE}/road/sd.json", "/", "/api/session"):
      for token in (None, "", "x" * 43, SECRET[:-1], VIEWER):
        self.assertEqual(self.ask_pc(path, token)[0], 401, (path, token))
    self.assertEqual(self.ask_pc(f"/api/drives?token={SECRET}", None)[0], 401)
    basic = __import__("base64").b64encode(f"x:{SECRET}".encode()).decode()
    self.assertEqual(self.ask_pc("/api/drives", None, headers={"Authorization": f"Basic {basic}"})[0], 401)
    self.assertEqual(self.ask_pc("/api/drives")[0], 200)
    for method in ("POST", "PUT", "DELETE"):
      self.assertIn(self.ask_pc(f"/api/drives/{HERE}/delete", method=method)[0], (405, 501))
    self.pc = self.start(clients={"100.64.0.9"})
    self.assertEqual(self.ask_pc("/api/drives")[0], 403)
    self.assertFalse(self.json("/archive/api/drives")[1]["available"])
    self.assertEqual(self.json("/archive/api/drives")[1]["why"], "refused")
    self.connect(self.pc.server_address[1], "y" * 43)
    self.assertEqual(self.json("/archive/api/drives")[1]["why"], "refused")
    self.assertNotIn(SECRET, "".join(self.said))

  def test_no_way_out_of_the_archive(self):
    (self.root.parent / "secret.txt").write_text("secret")
    for path in ("/files/../../secret.txt", f"/files/{HERE}/../../../secret.txt", f"/files/{HERE}/0/../../../../secret.txt",
                 f"/files/{HERE}/0/..%2f..%2fsecret.txt",
                 f"/files/{HERE}/0/..\\..\\..\\..\\secret.txt", f"/files/{HERE}/C:/secret.txt", f"/files/{HERE}//etc/passwd", f"/files/{HERE}/sha256.json",
                 "/files/../pruned.json",
                 f"/files/{HERE}/0/fcamera.hevc:stream", f"/files/{HERE}/0/fcamera.hevc::$DATA", "/files/CON--1/record.json",
                 f"/files/{HERE}/0/qcamera.ts%00.txt",
                 "/api/settings", "/api/trash", "/api/events", "/api/storage", "/api/health", "/app.js", "/web/app.js", f"/video/{HERE}/0.mp4"):
      status, body, _ = self.ask_pc(path)
      self.assertIn(status, (400, 404), path)
      self.assertNotIn(b"secret", body, path)

  def test_the_disk_goes_and_comes_back(self):
    self.lines()
    (self.disk / archive.MARKER).rename(self.disk / "x")
    said = self.json("/archive/api/drives")[1]
    self.assertEqual((said["available"], said["why"], len(said["drives"])), (False, "disk", 1))
    self.assertEqual(self.json(f"/archive/play/{HERE}/road/sd.json")[1]["pc"], "disk")
    (self.disk / "x").rename(self.disk / archive.MARKER)
    self.assertIn(HERE, self.lines())

  def test_the_service_stops_and_starts(self):
    self.assertIn(HERE, self.lines())
    self.pc.end()
    said = self.json("/archive/api/drives")[1]
    self.assertEqual((said["available"], [d["drive"] for d in said["drives"]]), (False, [HERE]))
    self.pc = self.start()
    self.assertIn(HERE, self.lines())

  def test_copying_goes_on_while_somebody_looks(self):
    """On Windows a file that is open can't be replaced or deleted."""
    stop, seen = threading.Event(), []

    def look():
      while not stop.is_set():
        seen.append(len(archive_service.facts(self.disk / HERE / "sha256.json", {})))
    reader = threading.Thread(target=look, daemon=True)
    reader.start()
    try:
      for i in range(30):
        archive.compared(self.disk, {HERE: {f"{i}/rlog.zst": "0" * 64}})
    finally:
      stop.set()
      reader.join()
    self.assertGreaterEqual(min(seen), 19)  # and whoever looks at the wrong moment doesn't see an empty list
    self.assertIn("29/rlog.zst", json.loads((self.disk / HERE / "sha256.json").read_text()))

  # *** running it ***

  def test_settings_and_log(self):
    config = self.root.parent / "config" / "archive-service.json"
    with mock.patch.object(archive_service, "CONFIG", config):
      made_ = archive_service.settings()
      self.assertGreaterEqual(len(made_["token"]), 40)
      self.assertEqual(archive_service.settings(), made_)
      if os.name == "posix":
        self.assertEqual(config.stat().st_mode & 0o777, 0o600)
    log = archive_service.Log(self.root.parent / "log" / "x.log", most=2_000)
    for i in range(100):
      print(f"line {i}", file=log)
    kept = log.path.read_text().splitlines()
    self.assertTrue(kept[-1].endswith("line 99"))
    self.assertLess(log.path.stat().st_size, 2_100)

  def test_listens_only_on_tailscale(self):
    self.assertFalse(archive_service.mine("100.64.0.1"))
    self.assertTrue(archive_service.mine("127.0.0.1"))
    with self.assertRaises(SystemExit):  # an address that is this computer's, but not Tailscale's
      archive_service.own_address("127.0.0.1")
    with mock.patch.object(archive_service.subprocess, "run", side_effect=FileNotFoundError):
      self.assertIsNone(archive_service.own_address("100.64.0.1"))

  def test_only_one_runs(self):
    lock = self.root.parent / "x.lock"
    with archive_service.only_one(lock) as first, archive_service.only_one(lock) as second:
      self.assertEqual((first, second), (True, False))
    with archive_service.only_one(lock) as again:
      self.assertTrue(again)


if __name__ == "__main__":
  unittest.main()
