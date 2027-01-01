"""WhiskersCloud's links and video formats, asked for as a stranger on the internet would, with videos that ffmpeg really made.

These also run on the server box with its Python 3.8, except for TestArchiveLinks: the PC's service needs a newer one.
"""
from __future__ import annotations

import contextlib
import functools
import http.client
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

try:
  from openpilot.tools.whiskers.cloud import account, cut, desktop, formats, media, server, shares, store, story
  from openpilot.whiskers.tests import cloud_media as made
except ImportError:  # on the server box
  import account  # ty: ignore[import-not-found]
  import cloud_media as made  # ty: ignore[import-not-found]
  import cut  # ty: ignore[import-not-found]
  import desktop  # ty: ignore[import-not-found]
  import formats  # ty: ignore[import-not-found]
  import media  # ty: ignore[import-not-found]
  import server  # ty: ignore[import-not-found]
  import shares  # ty: ignore[import-not-found]
  import store  # ty: ignore[import-not-found]
  import story  # ty: ignore[import-not-found]
try:
  from openpilot.tools.whiskers.pipeline import archive, archive_service
except (ImportError, SyntaxError):
  archive_service = None  # type: ignore[assignment]

FFMPEG, NODE = made.complete(), shutil.which("node")
DRIVE, OTHER = "00000001--aaaaaaaaaa", "00000002--bbbbbbbbbb"
HOST, NAME, PASSWORD = "cloud.example.ts.net", "someone@example.com", "correct horse battery"
SITE = f"https://{HOST}"
DEVICE, VIEWER, SECRET = "d" * 43, "v" * 43, "s" * 43
DAY = 86400
SMALL = {"width": 320, "height": 200, "quality": 26}
WEB = Path(server.__file__).with_name("web")


def filmed(where: Path, seconds: tuple = (8, 6), **how) -> None:
  made.film(FFMPEG, where, list(seconds), **how)


class Doors(unittest.TestCase):
  """The server as it is on the internet and on the tailnet, with one drive of two short minutes and three cameras."""
  film: Path

  @classmethod
  def setUpClass(cls):
    if FFMPEG is None:
      raise unittest.SkipTest("no complete ffmpeg")
    path = mock.patch.dict(os.environ, {"PATH": str(Path(FFMPEG).parent) + os.pathsep + os.environ.get("PATH", "")})  # the servers take the first one
    path.start()
    cls.addClassCleanup(path.stop)
    folder = tempfile.TemporaryDirectory(**({"ignore_cleanup_errors": True} if sys.version_info >= (3, 10) else {}))
    cls.addClassCleanup(folder.cleanup)
    cls.film = Path(folder.name)
    filmed(cls.film)

  def setUp(self):
    folder = tempfile.TemporaryDirectory(**({"ignore_cleanup_errors": True} if sys.version_info >= (3, 10) else {}))
    self.addCleanup(folder.cleanup)
    patch = mock.patch.object(account, "SCRYPT", {"n": 1 << 4, "r": 8, "p": 1})
    patch.start()
    self.addCleanup(patch.stop)
    self.root = Path(folder.name) / "cloud"
    self.heard: list = []  # every answer that a stranger got
    self.open()

  def open(self) -> None:
    self.store = store.Store(self.root, store.GB, 0, free_space=lambda: 100 * store.GB)
    if not self.store.meta(DRIVE):
      self.put(DRIVE)
    self.account = account.Account(self.root)
    self.account.set_password(PASSWORD, NAME)
    tokens = {"device": DEVICE, "viewer": VIEWER}
    self.private = server.Server("127.0.0.1", 0, self.store, tokens, kitchen=cut.Kitchen(media.Media(self.root), FFMPEG))
    self.public = server.PublicServer(0, self.store, tokens, HOST, self.account, self.private)
    self.shares = self.private.shares
    for running in (self.private, self.public):
      running.quiet = True
      threading.Thread(target=running.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
      self.addCleanup(running.server_close)
      self.addCleanup(running.shutdown)

  def put(self, drive: str) -> None:
    folder = self.store.drives / drive
    shutil.copytree(self.film, folder)
    files = {p.relative_to(folder / "files").as_posix(): {"size": p.stat().st_size, "sha256": ""} for p in (folder / "files").rglob("*.*")}
    store.write_json(folder / "meta.json", {"time": 1_766_000_000.0, "title": "Home to work", "files": files, "durations": {"0": 8.0, "1": 6.0}})

  # *** asking ***

  def ask(self, method: str, path: str, body=None, headers: dict | None = None, to=None):
    connection = http.client.HTTPConnection("127.0.0.1", (to or self.public).server_address[1], timeout=60)
    self.addCleanup(connection.close)
    connection.request(method, path, None if body is None else json.dumps(body).encode(), headers or {})
    answer = connection.getresponse()
    return answer.status, answer.read(), answer.headers

  def owner(self, path: str, body=None, right: int = 200):
    status, data, _ = self.ask("GET" if body is None else "POST", path, body, {"Authorization": f"Bearer {VIEWER}", "X-Whiskers": "1"}, self.private)
    self.assertEqual(status, right, data[:300])
    return json.loads(data)

  def stranger(self, path: str, body=None, cookie: str = "", headers: dict | None = None):
    """Somebody on the internet, who isn't signed in. What they get is kept, to look for what they shouldn't."""
    sent = {"Host": HOST, "X-Forwarded-For": "203.0.113.5", **({"Cookie": cookie} if cookie else {}),
            **({"X-Whiskers": "1", "Origin": SITE} if body is not None else {})}
    status, data, answered = self.ask("GET" if body is None else "POST", path, body, {**sent, **(headers or {})})
    self.heard.append((path, data, str(answered)))
    return status, data, answered

  def link(self, extra: tuple = (), **fields) -> dict:
    recipe = {**SMALL, "start": 1, "end": 5, **fields.pop("recipe", {})}
    videos = [{"name": "Standard", "recipe": recipe}, *({"name": f"Other {i}", "own": "own" in e, "recipe": {**SMALL, **e}} for i, e in enumerate(extra))]
    return self.owner("/api/shares", {"source": "cloud", "drive": DRIVE, "videos": videos, **fields})["share"]

  def finish(self) -> None:
    """What the thread in the background does."""
    for name, share in list(self.shares.shares.items()):
      if not self.shares.ended(share):
        self.shares.make(name, share, threading.Event())

  def play(self, token: str, n: int = 0, cookie: str = "") -> tuple:
    """The video as the page's player puts it together, and what the server said of it."""
    status, data, _ = self.stranger(f"/s/{token}/{n}/video.json", cookie=cookie)
    self.assertEqual(status, 200, data)
    said = json.loads(data)
    parts = [said["headers"][0]["url"], *(p[2] for p in said["pieces"])]
    whole = b""
    for part in parts:
      status, data, _ = self.stranger(f"/s/{token}/{n}/{part}", cookie=cookie)
      self.assertEqual(status, 200, part)
      whole += data
    return self.file("played.mp4", whole), said

  def file(self, name: str, data: bytes) -> Path:
    path = self.root.parent / name
    path.write_bytes(data)
    return path

  def numbers(self, video: Path, box: tuple | None = None) -> list:
    return made.seen(FFMPEG, video, box)

  @staticmethod
  def tracks(video: Path) -> list:
    said = subprocess.run([FFMPEG, "-hide_banner", "-i", str(video)], stderr=subprocess.PIPE, check=False).stderr.decode(errors="replace")
    return [kind.lower() for kind in re.findall(r"Stream #0:\d+.*?: (Video|Audio):", said)]

  def gone(self, token: str, *what: str) -> None:
    for path in what or ("about.json", "0/video.json", "0/video.m3u8", "0/init.mp4", "0/0.m4s", "0/video.mp4", "poster.jpg"):
      status, data, _ = self.stranger(f"/s/{token}/{path}")
      self.assertEqual((status, json.loads(data)["error"]), (404, shares.GONE), path)


class TestFormats(Doors):
  def test_what_there_is_at_first(self):
    said = self.owner("/api/formats")
    self.assertEqual([f["name"] for f in said["formats"]], [f["name"] for f in formats.FIRST])
    self.assertEqual((said["favorite"], said["missing"]), ("standard", 0))
    self.assertFalse((self.root / "formats.json").exists(), "nothing is written before somebody changes something")
    for f in said["formats"]:
      self.assertGreater(f["rate"], 100_000, f["name"])

  def test_make_change_and_remove(self):
    fields = {"name": "  My   cabin ", "cameras": ["cabin"], "width": 640, "height": 400, "fps": 10, "sound": False}
    made_ = self.owner("/api/formats", fields)
    mine = next(f for f in made_["formats"] if f["id"] == made_["saved"])
    self.assertEqual((mine["name"], mine["cameras"], mine["fps"], mine["sound"], mine["codec"]), ("My cabin", ["cabin"], 10, False, "h264"))
    changed = self.owner(f"/api/formats/{mine['id']}", {**mine, "name": "Cabin", "codec": "hevc"})
    self.assertEqual([f["codec"] for f in changed["formats"] if f["name"] == "Cabin"], ["hevc"])
    self.assertEqual(self.owner(f"/api/formats/{mine['id']}/favorite", {})["favorite"], mine["id"])
    self.open()  # as after a restart
    self.assertEqual(self.owner("/api/formats")["favorite"], mine["id"])
    left = self.owner(f"/api/formats/{mine['id']}/remove", {})
    self.assertNotIn(mine["id"], [f["id"] for f in left["formats"]])
    self.assertEqual(left["favorite"], left["formats"][0]["id"])
    self.owner(f"/api/formats/{mine['id']}", mine, right=404)

  def test_first_ones_can_be_brought_back_and_the_last_one_stays(self):
    for f in formats.FIRST[1:]:
      self.owner(f"/api/formats/{f['id']}/remove", {})
    self.owner(f"/api/formats/{formats.FIRST[0]['id']}/remove", {}, right=409)
    self.assertEqual(self.owner("/api/formats")["missing"], len(formats.FIRST) - 1)
    self.assertEqual({f["name"] for f in self.owner("/api/formats/restore", {})["formats"]}, {f["name"] for f in formats.FIRST})

  def test_what_is_wrong_is_said_in_a_sentence(self):
    for fields, right, words in (({"name": ""}, 400, "name"), ({"name": "standard"}, 409, "already"), ({"name": "x", "width": 1281}, 400, "even"),
                                 ({"name": "x", "cameras": []}, 400, "camera"), ({"name": "x", "width": 2560, "height": 2560}, 400, "larger")):
      said = self.owner("/api/formats", fields, right=right)
      self.assertIn(words, said["error"])
      self.assertRegex(said["error"], r"^[A-Z].*[.!]$")  # the pages show it as it is
    self.assertEqual(len(self.owner("/api/formats")["formats"]), len(formats.FIRST))

  def test_a_damaged_file_costs_only_what_is_damaged(self):
    broken = {"id": "b", "name": "Bad", "width": 7}
    store.write_json(self.root / "formats.json", {"formats": [{"id": "a", "name": "Good", **SMALL}, broken, 5], "favorite": "b"})
    said = self.owner("/api/formats")
    self.assertEqual(([f["name"] for f in said["formats"]], said["favorite"]), (["Good"], "a"))
    for text in ("[]", '{"formats": 3}', "{"):
      (self.root / "formats.json").write_text(text)
      self.assertTrue(self.owner("/api/formats")["formats"])

  @unittest.skipUnless(NODE, "no Node.js")
  def test_the_pages_draw_the_same_arrangement(self):
    """formats.js shows where each camera goes before anything is made. It has to be where cut.py puts it."""
    names = ("width", "height", "inset", "corner", "quality", "fps", "codec")
    looks = ((1280, 800, 28, "bottom-right", 24, 20, "h264"), (720, 1280, 45, "top-left", 30, 10, "hevc"), (854, 534, 15, "bottom-left", 18, 5, "h264"),
             (162, 2558, 33, "top-right", 36, 20, "hevc"))
    cases = [cut.recipe({"layout": layout, "cameras": cameras, **dict(zip(names, look))}) for layout in cut.LAYOUTS  # noqa: B905 - Python 3.8
             for cameras in (["road"], ["cabin", "road"], ["wide", "road", "cabin"]) for look in looks]
    source = (WEB / "formats.js").read_text(encoding="utf-8")
    parts = [re.search(rf"^{start}.*?^{end}", source, re.M | re.S).group(0) for start, end in
             ((r"const even = ", r"(?=const recipeOf)"), (r"function tilesOf", r"\}"), (r"function rateOf", r"\}"))]
    script = "\n".join(parts) + "\nconst all = JSON.parse(require('fs').readFileSync(0)); console.log(JSON.stringify(all.map((f) => [tilesOf(f), rateOf(f)])));"
    found = json.loads(subprocess.run([NODE, "-e", script], input=json.dumps(cases).encode(), stdout=subprocess.PIPE, check=True).stdout)
    for value, (tiles, rate) in zip(cases, found):  # noqa: B905 - Python 3.8
      self.assertEqual([tuple(t) for t in tiles], [tuple(t) for t in cut.tiles(value)], value)
      self.assertAlmostEqual(rate, cut.data_rate({**value, "sound": False}), delta=2, msg=str(value))


class TestLinks(Doors):
  def test_from_the_owner_to_a_stranger(self):
    share = self.link(title="A quiet street", recipe={"layout": "side", "cameras": ["road", "cabin"], "width": 640, "height": 200})
    self.assertRegex(share["token"], r"\A[\w-]{22}\Z")
    status, page, headers = self.stranger(f"/s/{share['token']}")
    self.assertEqual((status, headers["Cache-Control"]), (200, "private, no-store"))
    self.assertIn(b"<title>A quiet street</title>", page)
    self.assertIn(f'content="{SITE}/s/{share["token"]}/poster.jpg"'.encode(), page)
    about = json.loads(self.stranger(f"/s/{share['token']}/about.json")[1])
    self.assertEqual((about["title"], about["seconds"], about["sound"], about["away"], about["locked"]), ("A quiet street", 4, True, "", False))
    before, said = self.play(share["token"])  # while nothing is finished yet
    self.finish()
    after, _ = self.play(share["token"])
    self.assertEqual(before.read_bytes(), after.read_bytes(), "what is made on demand and what is kept is the same video")
    self.assertAlmostEqual(said["seconds"], 4, delta=0.01)
    # exactly the pictures 20 to 99, of both cameras
    self.assertEqual(self.numbers(after, (0, 0, 320, 200)), [("road", n) for n in range(20, 100)])
    self.assertEqual(self.numbers(after, (320, 0, 320, 200)), [("cabin", n) for n in range(20, 100)])
    status, whole, headers = self.stranger(f"/s/{share['token']}/0/video.mp4")
    self.assertEqual(status, 200)
    self.assertEqual(headers["Content-Disposition"], 'attachment; filename="A quiet street.mp4"')
    saved = self.file("saved.mp4", whole)
    self.assertEqual(self.numbers(saved, (0, 0, 320, 200)), [("road", n) for n in range(20, 100)])
    self.assertEqual(self.tracks(saved), ["video", "audio"])
    status, poster, headers = self.stranger(f"/s/{share['token']}/poster.jpg")
    self.assertEqual((status, poster[:2], headers["Content-Type"]), (200, b"\xff\xd8", "image/jpeg"))

  def test_over_the_edge_of_a_minute(self):
    share = self.link(recipe={"start": 6, "end": 63})
    video, said = self.play(share["token"])
    self.assertEqual(self.numbers(video), [("road", n) for n in (*range(120, 160), *range(1200, 1260))])
    self.assertAlmostEqual(said["seconds"], 5, delta=0.01)  # what wasn't recorded takes no time

  def test_apple_s_player_gets_the_same(self):
    share = self.link()
    status, text, headers = self.stranger(f"/s/{share['token']}/0/video.m3u8")
    self.assertEqual((status, headers["Content-Type"]), (200, "application/vnd.apple.mpegurl"))
    lines = text.decode().splitlines()
    self.assertEqual((lines[0], lines[-1]), ("#EXTM3U", "#EXT-X-ENDLIST"))
    for part in [re.search(r'URI="([^"]+)"', text.decode()).group(1), *(line for line in lines if line and line[0] != "#")]:
      self.assertRegex(part, r"\A(init\.mp4|\d+\.m4s)\Z")
      self.assertEqual(self.stranger(f"/s/{share['token']}/0/{part}")[0], 200)

  def test_nothing_around_it_can_be_asked_for(self):
    self.put(OTHER)
    share, other = self.link(), self.link(drive=OTHER, recipe={"cameras": ["cabin"]})
    token = share["token"]
    pieces = json.loads(self.stranger(f"/s/{token}/0/video.json")[1])["pieces"]
    self.gone(token, "1/video.json", "9/init.mp4", f"0/{len(pieces)}.m4s", "0/99999.m4s", "0/-1.m4s", "0/state.json", "0/still.jpg", "0/about.json",
              "0/plan.json", "0", "0/video.json/x", "00/video.json", "%D9%A0/video.json", "..", "0/..%2f..%2f..%2fshares.json", "../../api/drives",
              f"%2e%2e/{other['token']}/0/video.json", "open", "api/drives")
    plain = self.stranger(f"/s/{token}/0/0.m4s")[1]
    for query in ("?start=0&end=60", "?view=cabin", "?cameras=cabin", "?v=000000000000", f"?drive={OTHER}", "?make=1", "?token=" + VIEWER):
      self.assertEqual(self.stranger(f"/s/{token}/0/0.m4s{query}")[1], plain, query)
    # and the drive itself is behind the sign-in, however it is asked for
    spec = cut.spec_of(cut.whole_recipe(SMALL))
    for path in (f"/cut/{DRIVE}/{spec}/video.json", f"/cut/{DRIVE}/{spec}/0.m4s", f"/play/{DRIVE}/cabin/hd.json", f"/files/{DRIVE}/0/qcamera.ts",
                 "/api/drives", "/api/shares", "/api/formats", f"/strip/{DRIVE}/0.jpg", f"/wave/{DRIVE}/0.json", f"/save/{DRIVE}.mp4",
                 f"/thumb/{DRIVE}.jpg", "/archive/api/drives"):
      self.assertEqual(self.stranger(path, cookie=f"whiskers-share={'0' * 64}")[0], 401, path)
    for path in ("/api/shares", f"/api/shares/{share['id']}/end", "/api/formats"):
      self.assertIn(self.stranger(path, {})[0], (401, 403), path)
    self.assertIsNone(self.owner("/api/shares")["shares"][0]["ended"])

  def test_another_format_never_brings_in_another_camera_or_sound(self):
    share = self.link(recipe={"cameras": ["road"], "sound": False},
                      extra=({"layout": "side", "cameras": ["cabin", "road"], "sound": True, "start": 0, "end": 60}, {"cameras": ["cabin"], "sound": True}))
    self.assertEqual([(v["cameras"], v["layout"]) for v in share["videos"]], [(["road"], "single")] * 3)
    self.finish()
    for n in range(3):
      video, _ = self.play(share["token"], n)
      self.assertEqual(self.numbers(video), [("road", i) for i in range(20, 100)])
      self.assertEqual(self.tracks(self.file("whole.mp4", self.stranger(f"/s/{share['token']}/{n}/video.mp4")[1])), ["video"])

  def test_what_was_left_out_is_not_in_it(self):
    share = self.link(recipe={"start": 1, "end": 2, "then": [[6, 7], [3, 4.5]]}, extra=({}, {"start": 2, "end": 3, "then": [[8, 9]]}))
    self.assertEqual((share["start"], share["end"], share["then"], share["seconds"]), (1, 2, [[3, 4.5], [6, 7]], 3.5))
    self.finish()
    numbers = [("road", i) for i in (*range(20, 40), *range(60, 90), *range(120, 140))]
    for n in range(2):  # the second one shows the same parts, as its own ones were left out
      video, stream = self.play(share["token"], n)
      self.assertEqual(self.numbers(video), numbers)
      self.assertEqual(stream["minutes"], [[0, 0, 0, stream["seconds"], "cut"]])  # and nobody is told that something is missing, or where
    self.assertEqual(self.numbers(self.file("whole.mp4", self.stranger(f"/s/{share['token']}/0/video.mp4")[1])), numbers)
    for path, data, _ in self.heard:
      self.assertNotIn(b'"then"', data, path)

  def test_parts_of_its_own_for_another_format(self):
    share = self.link(recipe={"start": 1, "end": 5}, extra=({"start": 2, "end": 3, "then": [[61, 61.5]], "cameras": ["cabin"], "own": True}, {}))
    self.assertEqual([(v.get("seconds"), v.get("parts")) for v in share["videos"]], [(None, None), (1.5, 2), (None, None)])
    self.finish()
    want = [[("road", i) for i in r] for r in (range(20, 100), (*range(40, 60), *range(1220, 1230)), range(20, 100))]
    for n in range(3):
      self.assertEqual(self.numbers(self.play(share["token"], n)[0]), want[n])
    about = json.loads(self.stranger(f"/s/{share['token']}/about.json")[1])
    self.assertEqual([v.get("seconds") for v in about["videos"]], [None, 1.5, None])
    self.owner(f"/api/shares/{share['id']}/again", {"sound": False})  # made again, each one keeps its parts
    self.finish()
    for n in range(3):
      self.assertEqual(self.numbers(self.play(share["token"], n)[0]), want[n])

  def test_sound(self):
    on, off = self.link(), self.link(recipe={"sound": False})
    muted, partly = self.link(recipe={"muted": [[0, 60]]}), self.link(recipe={"muted": [[2, 3.5]]})
    self.finish()
    files = {name: self.file(f"{name}.mp4", self.stranger(f"/s/{share['token']}/0/video.mp4")[1]) for name, share in
             (("on", on), ("off", off), ("muted", muted), ("partly", partly))}
    self.assertEqual({name: self.tracks(path) for name, path in files.items()},
                     {"on": ["video", "audio"], "off": ["video"], "muted": ["video"], "partly": ["video", "audio"]})
    self.assertEqual([share["sound"] for share in (on, off, muted, partly)], [True, False, False, True])
    self.assertTrue(all(share["hasSound"] for share in (on, off, muted)))
    self.assertGreater(min(made.loudness(FFMPEG, files["on"])[1:-1]), 0.05)
    loud = made.loudness(FFMPEG, files["partly"])  # a value for each quarter of a second, and the link begins at second 1
    self.assertLess(max(loud[5:9]), 0.001)
    self.assertGreater(min(loud[1:3] + loud[12:14]), 0.05)

  def test_ending_it_works_at_once(self):
    share = self.link()
    self.finish()
    self.assertEqual(self.stranger(f"/s/{share['token']}/0/0.m4s")[0], 200)
    self.owner(f"/api/shares/{share['id']}/end", {})
    self.gone(share["token"])
    status, page, _ = self.stranger(f"/s/{share['token']}")
    self.assertEqual(status, 404)
    self.assertNotIn(b"og:", page)
    self.assertFalse((self.root / "shares" / share["id"]).exists())
    listed = self.owner("/api/shares")["shares"][0]
    self.assertEqual((listed["ended"]["why"], "token" in listed), ("ended", False))
    self.owner(f"/api/shares/{share['id']}", {"expires": DAY}, right=409)  # it doesn't come back to life
    self.owner(f"/api/shares/{share['id']}/forget", {})
    self.assertEqual(self.owner("/api/shares")["shares"], [])

  def test_ending_it_breaks_off_a_download(self):
    share = self.link(recipe={"end": 7})
    self.finish()
    whole = self.shares.whole(share["id"], self.shares.shares[share["id"]], 0)
    reading = whole.read(0, whole.size)
    next(iter(reading))
    self.shares.end(share["id"])
    with self.assertRaises((store.Refused, OSError)):
      for _ in reading:
        pass

  def test_its_time_is_over(self):
    share = self.link(expires=DAY)
    self.finish()
    late = store.now() + DAY + 1
    with mock.patch.object(shares, "now", return_value=late - 60):
      self.assertEqual(self.stranger(f"/s/{share['token']}/0/0.m4s")[0], 200)
    with mock.patch.object(shares, "now", return_value=late):
      self.gone(share["token"])  # before anything has tidied up
      self.shares.tidy()
      self.assertFalse((self.root / "shares" / share["id"]).exists())
      self.assertEqual(self.shares.list()[0]["ended"]["why"], "expired")
    with mock.patch.object(shares, "now", return_value=late + shares.REMEMBERED + 1):
      self.shares.tidy()
    self.assertEqual(self.shares.list(), [])

  def test_a_longer_time_and_another_title(self):
    share = self.link(expires=DAY)
    self.owner(f"/api/shares/{share['id']}", {"expires": 0, "title": " New\n name <b> ", "download": False})
    with mock.patch.object(shares, "now", return_value=store.now() + 900 * DAY):
      status, page, _ = self.stranger(f"/s/{share['token']}")
    self.assertEqual(status, 200)
    self.assertIn(b"<title>New name &lt;b&gt;</title>", page)
    self.finish()
    status, data, _ = self.stranger(f"/s/{share['token']}/0/video.mp4")
    self.assertEqual((status, json.loads(data)["error"]), (403, "This video can only be watched."))
    for fields in ({"expires": -1}, {"expires": "soon"}, {"expires": True}, {"password": "short"}, {"password": 5}):
      self.owner(f"/api/shares/{share['id']}", fields, right=400)

  def test_password(self):
    share, other = self.link(title="Secret title", password="let me see"), self.link(password="let me see")
    self.finish()
    path = f"/s/{share['token']}"
    status, page, _ = self.stranger(path)
    self.assertEqual(status, 200)
    self.assertNotIn(b"Secret title", page)
    self.assertNotIn(b"og:", page)
    self.assertEqual(json.loads(self.stranger(path + "/about.json")[1]), {"locked": True})
    inside = ("/0/video.json", "/0/video.m3u8", "/0/init.mp4", "/0/0.m4s", "/0/video.mp4", "/poster.jpg")
    for what in inside:
      self.assertEqual(self.stranger(path + what)[0], 403, what)
    status, _, headers = self.stranger(path + "/open", {"password": "let me in"})
    self.assertEqual((status, headers["Set-Cookie"]), (403, None))
    status, _, headers = self.stranger(path + "/open", {"password": "let me see"})
    self.assertEqual(status, 200)
    given = headers["Set-Cookie"]
    for part in (f"Path={path}", "HttpOnly", "Secure", "SameSite=Lax"):
      self.assertIn(part, given)
    cookie = given.split(";")[0]
    for what in inside:
      self.assertEqual(self.stranger(path + what, cookie=cookie)[0], 200, what)
      self.assertEqual(self.stranger(f"/s/{other['token']}{what}", cookie=cookie)[0], 403, "a key for one link only")
    self.owner(f"/api/shares/{share['id']}", {"password": "another one"})
    self.assertEqual(self.stranger(path + "/0/0.m4s", cookie=cookie)[0], 403)
    self.owner(f"/api/shares/{share['id']}", {"password": ""})
    self.assertEqual(self.stranger(path + "/0/0.m4s")[0], 200)
    self.assertNotIn("let me see", (self.root / "shares.json").read_text())

  def test_guessing_passwords_is_slowed_down_and_needs_the_page(self):
    share = self.link(password="let me see")
    path = f"/s/{share['token']}/open"
    self.assertEqual(self.stranger(path, {"password": "let me see"}, headers={"X-Whiskers": "0"})[0], 403)
    found = [self.stranger(path, {"password": f"guess number {i}"})[0] for i in range(30)]
    self.assertEqual(set(found), {403, 429})
    self.assertEqual(self.stranger(path, {"password": "let me see"})[0], 429)

  def test_what_a_stranger_gets_says_nothing_else(self):
    share = self.link(title="Look", recipe={"cameras": ["cabin"], "start": 61, "end": 64})
    self.play(share["token"])
    self.finish()
    self.play(share["token"])
    for path in ("", "/about.json", "/0/video.json", "/0/video.m3u8", "/0/video.mp4", "/poster.jpg", "/1/video.json", "/nothing"):
      self.stranger(f"/s/{share['token']}{path}")
    self.stranger("/s/" + "x" * 22)
    self.stranger("/s/x")
    known = self.shares.shares[share["id"]]
    hidden = [DRIVE, "aaaaaaaaaa", "Home to work", share["id"], known["secret"], str(self.root), self.root.parent.name, NAME, VIEWER, DEVICE, "qcamera",
              "cabin", "1766000000", "Python"]
    for path, data, headers in self.heard:
      for text in hidden:
        self.assertNotIn(text.encode(), data, f"{text} in {path}")
        self.assertNotIn(text, headers, f"{text} in the headers of {path}")
    said = json.loads(self.stranger(f"/s/{share['token']}/0/video.json")[1])
    self.assertEqual(said["minutes"], [[0, 0, 0, said["seconds"], "cut"]])  # not when in the drive it was

  def test_all_that_is_wrong_looks_the_same(self):
    share = self.link()
    self.owner(f"/api/shares/{share['id']}/end", {})
    pages = [self.stranger(path) for path in (f"/s/{share['token']}", "/s/" + "x" * 22, "/s/short", "/s/%C3%A9")]
    self.assertEqual({(status, data) for status, data, _ in pages}, {(404, pages[0][1])})

  def test_the_log_has_no_links(self):
    share = self.link()
    self.public.quiet = self.private.quiet = False
    said = io.StringIO()
    with contextlib.redirect_stderr(said):
      self.stranger(f"/s/{share['token']}/0/0.m4s")
      self.stranger(f"/s/{share['token']}")
      self.ask("GET", f"/s/{share['token']}/about.json", to=self.private)
      time.sleep(0.05)
    self.assertIn("/s/...", said.getvalue())
    self.assertNotIn(share["token"], said.getvalue())
    self.assertNotIn(share["token"], (self.root / "events.jsonl").read_text())

  def test_a_camera_that_has_not_come_yet(self):
    """The 3X sends the small video of the road first. A format with more cameras shows what there is and says so, and the rest only comes when its owner
    wants it: a cabin that turns up by itself in a link that was already sent would be a bad surprise."""
    drive, away = self.store.drives / DRIVE, self.root.parent / "away"
    late = [p for p in drive.rglob("*") if p.is_file() and re.match(r"wide|cabin|ecamera|dcamera", p.name)]
    self.assertTrue(late)

    def move(there: bool, files=late) -> None:
      for path in files:
        kept = away / path.relative_to(drive)
        kept.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path if there else kept), str(kept if there else path))
      self.private.cutter._cuts.clear()
    move(True)
    format_ = {"layout": "pip", "cameras": ["road", "wide", "cabin"], "width": 640, "height": 400, "inset": 30, "corner": "bottom-right"}
    share = self.link(recipe=format_, extra=({"layout": "side", "cameras": ["cabin", "road"], "width": 640, "height": 200},))
    self.assertEqual([(v["name"], v["cameras"], v["layout"], v["lacking"]) for v in share["videos"]],
                     [("Standard", ["road"], "single", ["wide", "cabin"]), ("Other 0", ["road"], "single", ["cabin"])])
    about = json.loads(self.stranger(f"/s/{share['token']}/about.json")[1])
    self.assertEqual([v["name"] for v in about["videos"]], ["Road", "Road"])  # and not a name that promises more
    self.assertEqual(self.owner("/api/shares")["shares"][0]["come"], [])
    # one from before a link remembered that. Its format is chosen once more while they still aren't there: it knows it now, and its finished video stays
    old = self.link(recipe={**format_, "layout": "single", "cameras": ["road"], "start": 1.234, "end": 63}, title="Sent long ago")
    self.finish()
    folder = self.root / "shares" / old["id"]
    files = {p: p.stat().st_mtime_ns for p in folder.rglob("*") if p.is_file()}
    self.assertNotIn("lacking", old["videos"][0])
    whole = {**SMALL, **format_}
    told = self.owner(f"/api/shares/{old['id']}/again", {"videos": [{"name": "Small cabin", "recipe": whole}]})["share"]
    self.assertEqual((told["token"], told["videos"][0]["lacking"], told["videos"][0]["made"]), (old["token"], ["wide", "cabin"], told["videos"][0]["of"]))
    self.assertEqual({p: p.stat().st_mtime_ns for p in folder.rglob("*") if p.is_file()}, files)
    self.assertEqual(self.stranger(f"/s/{old['token']}/0/video.mp4")[0], 200)
    # they arrive a minute at a time: nothing is offered that would only be there for a moment of the link
    first = [p for p in late if p.parent.name == "0"]
    self.assertTrue(0 < len(first) < len(late))
    move(False, first)
    self.assertEqual({s["id"]: s["come"] for s in self.owner("/api/shares")["shares"]}, {old["id"]: [], share["id"]: ["wide", "cabin"]})
    move(True, first)
    self.owner(f"/api/shares/{old['id']}/end", {})
    self.owner(f"/api/shares/{old['id']}/forget", {})
    move(False)
    before, _ = self.play(share["token"])
    self.assertEqual(self.numbers(before), [("road", n) for n in range(20, 100)])
    small = made.seen(FFMPEG, before, (440, 268, 192, 120))
    self.assertNotIn("wide", [camera for camera, _ in small])
    told = self.owner("/api/shares")["shares"][0]
    self.assertEqual((told["come"], told["videos"][0]["lacking"]), (["wide", "cabin"], ["wide", "cabin"]))
    self.assertEqual(self.stranger(f"/api/shares/{share['id']}/again", {})[0], 401)
    fresh = self.owner(f"/api/shares/{share['id']}/again", {})["share"]
    self.assertEqual((fresh["token"], fresh["start"], fresh["end"]), (share["token"], share["start"], share["end"]))
    self.assertEqual([(v["name"], v["cameras"], v["layout"], v.get("lacking")) for v in fresh["videos"]],
                     [("Standard", ["road", "wide", "cabin"], "pip", None), ("Other 0", ["cabin", "road"], "side", None)])
    self.finish()
    after, _ = self.play(share["token"], 1)
    self.assertEqual(self.numbers(after, (0, 0, 320, 200)), [("cabin", n) for n in range(20, 100)])
    self.assertEqual(self.stranger(f"/s/{share['token']}/0/video.mp4")[0], 200)
    self.assertEqual([v["name"] for v in json.loads(self.stranger(f"/s/{share['token']}/about.json")[1])["videos"]], ["Standard", "Other 0"])
    self.assertNotIn("come", self.owner("/api/shares")["shares"][0])

  def test_another_format_for_a_link_that_was_sent(self):
    share = self.link(recipe={"sound": False, "muted": [[2, 3]]}, title="Sent", password="a long secret")
    record = self.shares.shares[share["id"]]
    other = {**SMALL, "layout": "side", "cameras": ["cabin", "road"], "width": 640, "sound": True, "start": 0, "end": 60, "muted": []}
    fragment, changed = self.private.cutter.fragment, []

    def one(*args, **kwargs):  # in the middle of making the old one
      if not changed:
        changed.append(self.owner(f"/api/shares/{share['id']}/again", {"videos": [{"name": "Cabin first", "recipe": other}]})["share"])
      return fragment(*args, **kwargs)
    with mock.patch.object(self.private.cutter, "fragment", one):
      self.assertTrue(self.shares.make(share["id"], record, threading.Event()), "it goes on with the new one")
    self.finish()
    told = self.owner("/api/shares")["shares"][0]
    self.assertEqual([told[k] for k in ("token", "title", "password", "start", "end", "muted", "sound", "views")],
                     [share["token"], "Sent", True, share["start"], share["end"], [[2, 3]], False, 0])
    self.assertEqual((told["videos"][0]["name"], told["cameras"], told["videos"][0]["made"]), ("Cabin first", ["cabin", "road"], told["videos"][0]["of"]))
    _, _, headers = self.stranger(f"/s/{share['token']}/open", {"password": "a long secret"})
    cookie = headers["Set-Cookie"].partition(";")[0]
    video, _ = self.play(share["token"], cookie=cookie)
    self.assertEqual(self.numbers(video, (0, 0, 320, 200)), [("cabin", n) for n in range(20, 100)])
    self.assertEqual(self.tracks(video), ["video"])  # who left the sound out doesn't get it back with another format
    self.assertEqual(self.stranger(f"/api/shares/{share['id']}/again", {"sound": True})[0], 401)
    told = self.owner(f"/api/shares/{share['id']}/again", {"sound": True})["share"]  # but when its owner asks for it
    self.assertEqual([told[k] for k in ("token", "sound", "muted", "start", "end")], [share["token"], True, [[2, 3]], share["start"], share["end"]])
    self.finish()
    video, _ = self.play(share["token"], cookie=cookie)
    self.assertEqual((sorted(self.tracks(video)), self.numbers(video, (0, 0, 320, 200))), (["audio", "video"], [("cabin", n) for n in range(20, 100)]))
    for wrong in ([], "all", [{}], [{"recipe": other}] * 5, [{"recipe": {**other, "layout": "circle"}}]):
      self.owner(f"/api/shares/{share['id']}/again", {"videos": wrong}, 400)
    self.owner("/api/shares/000000000000/again", {}, 404)
    self.owner(f"/api/drives/{DRIVE}/delete", {})
    self.owner(f"/api/shares/{share['id']}/again", {}, 409)
    self.assertEqual(self.stranger(f"/s/{share['token']}/0/video.mp4", cookie=cookie)[0], 200)  # what there is of it stays
    self.owner(f"/api/shares/{share['id']}/end", {})
    self.owner(f"/api/shares/{share['id']}/again", {}, 409)

  def test_its_page_has_this_version_s_files(self):
    """The app's service worker answers for the plain names, with the files of the version that the app has."""
    page = self.stranger(f"/s/{self.link()['token']}")[1].decode()
    wanted = re.findall(r'(?:src|href)="(/[^"]+\.(?:js|css))"', page)
    self.assertEqual(len(wanted), 5)
    for path in wanted:
      self.assertTrue(path.startswith(f"/fresh/{self.private.web_version}/"), path)
      status, data, _ = self.stranger(path)
      self.assertEqual((status, data), (200, (WEB / path.rpartition("/")[2]).read_bytes()), path)
    for path in ("/fresh/0a/app.js", "/fresh/0a/editor.js", "/fresh/0a/index.html", "/fresh/0a/../app.js", "/fresh/x/feed.js"):
      self.assertIn(self.stranger(path)[0], (401, 404), path)

  def test_it_outlives_the_drive(self):
    share, late = self.link(), self.link(recipe={"width": 322})
    self.shares.make(share["id"], self.shares.shares[share["id"]], threading.Event())
    before = self.play(share["token"])[0].read_bytes()
    self.owner(f"/api/drives/{DRIVE}/delete", {})
    self.private.cutter._cuts.clear()
    self.assertEqual(self.play(share["token"])[0].read_bytes(), before)
    self.assertEqual(self.stranger(f"/s/{share['token']}/0/video.mp4")[0], 200)
    self.finish()
    self.gone(late["token"], "0/video.json")  # that one wasn't made in time, and its owner is told why
    told = {s["id"]: s for s in self.owner("/api/shares")["shares"]}
    self.assertIn("deleted before", told[late["id"]]["videos"][0]["problem"])

  def test_the_server_stops_in_the_middle(self):
    share = self.link(recipe={"end": 7})
    enough, fragment, made_ = threading.Event(), self.private.cutter.fragment, []

    def one(*args, **kwargs):
      made_.append(args[1])
      if len(made_) == 1:
        enough.set()
      return fragment(*args, **kwargs)
    with mock.patch.object(self.private.cutter, "fragment", one):
      self.shares.make(share["id"], self.shares.shares[share["id"]], enough)
    self.assertEqual(len(made_), 1)
    self.open()
    with mock.patch.object(self.private.cutter, "fragment", side_effect=self.private.cutter.fragment) as again:
      self.finish()
    self.assertEqual([call[0][1] for call in again.call_args_list], [1, 2])  # not the first one again
    self.assertEqual(self.numbers(self.play(share["token"])[0]), [("road", n) for n in range(20, 140)])

  def test_views_count_once_per_visitor(self):
    share = self.link()
    for _ in range(3):
      self.stranger(f"/s/{share['token']}/0/video.json")
    self.stranger(f"/s/{share['token']}/0/video.json", headers={"X-Forwarded-For": "198.51.100.7"})
    self.stranger(f"/s/{share['token']}")  # an app that shows a preview of the link hasn't watched it
    self.assertEqual(self.owner("/api/shares")["shares"][0]["views"], 2)

  def test_room(self):
    with mock.patch.object(shares, "ROOM", 1000):
      said = self.owner("/api/shares", {"source": "cloud", "drive": DRIVE, "videos": [{"recipe": {**SMALL, "start": 0, "end": 5}}]}, right=507)
    self.assertIn("no room", said["error"])
    share = self.link()
    self.finish()
    size = store.tree_size(self.root / "shares" / share["id"])
    self.assertGreater(size, 1000)
    self.assertGreaterEqual(self.store.used(), size)
    self.assertGreaterEqual(self.owner("/api/storage")["shares"], size)
    self.store.clean()  # retention never takes what a link shows
    self.assertEqual(self.stranger(f"/s/{share['token']}/0/0.m4s")[0], 200)

  def test_what_cannot_be_shared(self):
    recipe = {**SMALL, "start": 0, "end": 5}
    for fields, right in (({"drive": OTHER}, 404), ({"drive": "../.."}, 400), ({"source": "ftp"}, 400), ({"videos": []}, 400),
                          ({"videos": [{"recipe": recipe}] * 5}, 400), ({"videos": [{"recipe": {**recipe, "start": 20, "end": 30}}]}, 404),
                          ({"videos": [{"recipe": None}]}, 400), ({"videos": "all"}, 400), ({"expires": 1e12}, 400), ({"password": "abc"}, 400),
                          ({"source": "archive"}, 404)):
      said = self.owner("/api/shares", {"source": "cloud", "drive": DRIVE, "videos": [{"recipe": recipe}], **fields}, right=right)
      self.assertTrue(said["error"], fields)
    self.assertEqual(self.owner("/api/shares")["shares"], [])
    self.assertEqual(list((self.root / "shares").iterdir()), [])

  def test_a_damaged_list_and_folders_that_belong_to_nobody(self):
    share = self.link()
    (self.root / "shares" / "nobody").mkdir()
    self.shares.tidy()
    self.assertEqual([p.name for p in (self.root / "shares").iterdir()], [share["id"]])
    kept = json.loads((self.root / "shares.json").read_text())
    kept["shares"].update(bad={"token": "short"}, worse=5)
    store.write_json(self.root / "shares.json", kept)
    self.open()
    self.assertEqual([s["id"] for s in self.owner("/api/shares")["shares"]], [share["id"]])

  def test_who_may_make_one(self):
    fields = {"source": "cloud", "drive": DRIVE, "videos": [{"recipe": {**SMALL, "end": 3}}]}
    for headers in ({}, {"Authorization": f"Bearer {DEVICE}", "X-Whiskers": "1"}, {"Authorization": f"Bearer {VIEWER}"}):
      self.assertIn(self.ask("POST", "/api/shares", fields, headers, self.private)[0], (401, 403))
    self.assertEqual(self.owner("/api/shares")["shares"], [])

  def test_one_that_is_made_while_another_ones_video_is_made(self):
    stop, seen, second = threading.Event(), [], []

    def make(name: str, share: dict, stop: threading.Event) -> bool:
      if not seen:
        second.append(self.link()["id"])
      seen.append(name)
      return False
    first = self.link()["id"]
    with mock.patch.object(self.shares, "make", make):
      thread = threading.Thread(target=self.shares.run, args=(stop,), daemon=True)
      thread.start()
      end = time.monotonic() + 10
      while (not second or second[0] not in seen) and time.monotonic() < end:
        time.sleep(0.02)
      stop.set()
      self.shares.go_on()
      thread.join(10)
    self.assertEqual(seen[0], first)
    self.assertIn(second[0], seen, "it waits for minutes")

  def test_the_loudness_for_the_line(self):
    said = self.owner(f"/wave/{DRIVE}/0.json")
    self.assertTrue(said["sound"])
    self.assertAlmostEqual(len(said["loud"]), 80, delta=2)
    self.assertGreater(min(said["loud"][2:-2]), 5)
    self.owner(f"/wave/{DRIVE}/7.json", right=404)


class TestCamerasOfALink(Doors):
  """An arrangement that isn't made yet is watched camera by camera."""
  PIP = {"width": 480, "height": 300, "layout": "pip", "cameras": ["road", "cabin"]}

  @classmethod
  def setUpClass(cls):
    for patch in (mock.patch.dict(cut.COPIES, {"hd": (480, 25), "sd": (352, 26)}), mock.patch.object(cut, "SHAPE", (480, 300))):
      patch.start()
      cls.addClassCleanup(patch.stop)
    with mock.patch.object(made, "film", functools.partial(made.film, copies={name: cut.copy_options(name) for name in cut.COPIES})):
      super().setUpClass()

  def test_it_can_be_watched_at_once(self):
    token = self.link(recipe=self.PIP)["token"]
    about = json.loads(self.stranger(f"/s/{token}/about.json")[1])["videos"][0]
    self.assertEqual(([t["view"] for t in about["tracks"]], about["fit"]), (["road", "cabin"], "fill"))
    for camera, sound in (("road", True), ("cabin", False)):
      stream = json.loads(self.stranger(f"/s/{token}/0/{camera}/video.json")[1])
      self.assertEqual((stream["seconds"], bool(stream["sound"]), stream["minutes"]), (4, sound, [[0, 0, 0, 4, "cut"]]))
      parts = [self.stranger(f"/s/{token}/0/{camera}/{name}") for name in ("init.mp4", *(p[2] for p in stream["pieces"]))]
      self.assertEqual({status for status, *_ in parts}, {200})
      self.assertEqual(made.seen(FFMPEG, self.file("one.mp4", b"".join(data for _, data, _ in parts))), [(camera, n) for n in range(20, 100)])
      self.assertIn(b"EXTM3U", self.stranger(f"/s/{token}/0/{camera}/video.m3u8")[1])
    self.assertNotIn(DRIVE.encode(), b"".join(data for _, data, _ in self.heard))
    self.finish()
    self.assertNotIn("tracks", json.loads(self.stranger(f"/s/{token}/about.json")[1])["videos"][0])

  def test_nothing_that_the_link_does_not_show(self):
    token = self.link(recipe=self.PIP)["token"]
    for path in ("0/wide/video.json", "0/wide/0.m4s", "0/roof/video.json", "0/cabin/video.mp4", "0/cabin/9.m4s", "0/cabin/state.json", "1/cabin/video.json",
                 "0/cabin/x/video.json"):
      self.assertIn(self.stranger(f"/s/{token}/{path}")[0], (403, 404), path)
    # this format cuts off the sides of both cameras, and what it hides must not be found another way
    token = self.link(recipe={**self.PIP, "layout": "stack", "width": 360, "height": 640})["token"]
    self.assertEqual(json.loads(self.stranger(f"/s/{token}/about.json")[1])["videos"][0]["tracks"], [])
    for path in ("0/road/video.json", "0/cabin/0.m4s", "0/cabin/init.mp4"):
      self.assertEqual(self.stranger(f"/s/{token}/{path}")[0], 404, path)
    alone = self.link(recipe={**self.PIP, "layout": "single", "cameras": ["cabin"]})["token"]
    self.assertEqual(self.stranger(f"/s/{alone}/0/cabin/video.json")[0], 404)

  def test_a_password_covers_the_cameras_too(self):
    token = self.link(recipe=self.PIP, password="a long password")["token"]
    for path in ("0/cabin/video.json", "0/cabin/0.m4s", "0/cabin/init.mp4"):
      self.assertEqual(self.stranger(f"/s/{token}/{path}")[0], 403, path)

  def test_when_the_link_has_ended(self):
    share = self.link(recipe=self.PIP)
    self.owner(f"/api/shares/{share['id']}/end", {})
    self.assertEqual(self.stranger(f"/s/{share['token']}/0/cabin/video.json")[0], 404)

  def test_the_picture_for_chats_is_from_the_middle(self):
    share = self.link(recipe={"start": 1, "end": 7, "width": 320, "height": 200})
    self.finish()
    self.assertEqual(self.numbers(self.shares.folder / share["id"] / "poster.jpg"), [("road", 80)])


def drove(files: Path, stretches: list, minutes: tuple = (0, 1), presses: dict | None = None) -> None:
  """Writes the logs of a drive that was engaged in these stretches, in seconds of the drive. The videos' own clock is five seconds ahead."""
  for minute in minutes:
    later = None if presses is None else {kind: [[a + 5, b + 5] for a, b in held] for kind, held in presses.items()}
    (files / str(minute) / "qlog.bz2").write_bytes(made.qlog([[a + 5, b + 5] for a, b in stretches], 60 * minute + 5, (8, 6)[minute], presses=later))


class TestEngaged(Doors):
  """Where WhiskersPilot was on, on the line below a link's video."""
  ON = [[2, 4], [6.5, 61], [64, 70]]

  def setUp(self):
    super().setUp()
    drove(self.store.drives / DRIVE / "files", self.ON)

  def about(self, token: str, n: int = 0) -> dict:
    return json.loads(self.stranger(f"/s/{token}/about.json")[1])["videos"][n]

  def same(self, found: list, right: list) -> None:
    self.assertEqual(len(found), len(right), found)
    for one, other in zip(found, right):  # noqa: B905 - Python 3.8
      self.assertAlmostEqual(one[0], other[0], delta=0.11)
      self.assertAlmostEqual(one[1], other[1], delta=0.11)

  def test_in_the_video_s_own_time(self):
    for part, right in (({"start": 1, "end": 5}, [[1, 3]]), ({"start": 2.5, "end": 3.5}, [[0, 1]]), ({"start": 4.5, "end": 6}, []),
                        ({"start": 5, "end": 63}, [[1.5, 4]]),  # over the end of a minute it is one stretch
                        ({"start": 1, "end": 3, "then": [[6, 8]]}, [[1, 2], [2.5, 4]]), ({"start": 3, "end": 3.9, "then": [[7, 8]]}, [[0, 1.9]]),
                        ({"start": 0, "end": 0}, [[2, 4], [6.5, 9], [12, 14]])):
      with self.subTest(part):
        said = self.about(self.link(recipe=part)["token"])
        self.same(said["engaged"], right)
        self.assertEqual(said["unsure"], [])
    self.assertNotIn(DRIVE.encode(), b"".join(data for _, data, _ in self.heard))

  def test_each_format_has_its_own_parts(self):
    token = self.link(({"start": 6, "end": 8, "own": True},))["token"]
    self.same(self.about(token)["engaged"], [[1, 3]])
    self.same(self.about(token, 1)["engaged"], [[0.5, 2]])

  def test_what_nobody_recorded_is_not_called_off(self):
    (self.store.drives / DRIVE / "files" / "1" / "qlog.bz2").unlink()
    share = self.link(recipe={"start": 5, "end": 63})
    said = self.about(share["token"])
    self.same(said["engaged"], [[1.5, 3]])
    self.same(said["unsure"], [[3, 6]])
    drove(self.store.drives / DRIVE / "files", self.ON)  # the log comes later than the video
    self.private.cutter._cuts.clear()
    said = self.about(share["token"])
    self.same(said["engaged"], [[1.5, 4]])
    self.assertEqual(said["unsure"], [])
    for minute in "01":
      (self.store.drives / DRIVE / "files" / minute / "qlog.bz2").write_bytes(b"junk")
    said = self.about(self.link(recipe={"start": 2, "end": 7})["token"])
    self.assertEqual(said["engaged"], [])
    self.same(said["unsure"], [[0, 5]])

  def test_its_owner_can_leave_it_out(self):
    share = self.link(engaged=False)
    self.assertEqual((share["engaged"], "engaged" in self.about(share["token"]), "unsure" in self.about(share["token"])), (False, False, False))
    self.assertTrue(self.owner(f"/api/shares/{share['id']}", {"engaged": True})["share"]["engaged"])
    self.same(self.about(share["token"])["engaged"], [[1, 3]])
    self.owner(f"/api/shares/{share['id']}", {"title": "Something else"})
    self.assertIn("engaged", self.about(share["token"]))
    del self.shares.shares[share["id"]]["engaged"]  # one from before this could be chosen
    self.same(self.about(share["token"])["engaged"], [[1, 3]])

  def test_a_finished_one_keeps_it_when_the_drive_is_deleted(self):
    share, before = self.link(), None
    for _ in range(2):
      self.finish()
      before = before or self.shares.shares[share["id"]]["videos"][0]["engaged"]
    self.owner(f"/api/drives/{DRIVE}/delete", {})
    self.private.cutter._cuts.clear()
    self.assertEqual(self.about(share["token"])["engaged"], before["engaged"])
    self.assertEqual(json.loads((self.root / shares.FILE).read_text())["shares"][share["id"]]["videos"][0]["engaged"], before)

  def test_another_part_of_the_drive_has_its_own(self):
    share = self.link()
    self.finish()
    self.same(self.about(share["token"])["engaged"], [[1, 3]])
    with mock.patch.object(self.private.cutter, "engaged", return_value={"engaged": [[0, 9]], "unsure": []}):
      self.owner(f"/api/shares/{share['id']}/again", {"videos": [{"name": "Wide", "recipe": {**SMALL, "cameras": ["wide"]}}]})
      self.assertEqual(self.about(share["token"])["engaged"], [[0, 9]])  # what was known of the old video isn't said of the new one

  def test_the_editor_s_result_says_the_same(self):
    spec = cut.spec_of(cut.whole_recipe({**SMALL, "start": 1, "end": 5}))
    said = self.owner(f"/cut/{DRIVE}/{spec}/state.json")
    self.same(said["engaged"], [[1, 3]])
    self.assertEqual(said["unsure"], [])


class TestWhatCounts(unittest.TestCase):
  """Which presses of the wheel and the pedals are the driver stepping in: those while WhiskersPilot was on."""

  def test_only_while_it_was_on(self):
    on = [[10, 20], [30, 40]]
    self.assertEqual(story.touched("gas", [[5, 6], [12, 13], [25, 26]], on), [[12, 13]])
    self.assertEqual(story.touched("left", [[9, 11], [19.5, 22], [22, 23]], on), [[10, 11], [19.5, 20]])
    self.assertEqual(story.touched("gas", [[9, 11]], on), [], "engaging with the foot on the gas is not stepping in")

  def test_the_brake_that_ends_it_counts_and_is_cut_short(self):
    self.assertEqual(story.touched("brake", [[20.3, 35]], [[10, 20]]), [[20.3, 22]])
    self.assertEqual(story.touched("brake", [[21, 22]], [[10, 20]]), [])

  def test_close_ones_are_one_and_a_press_over_a_minute_is_not_two(self):
    self.assertEqual(story.touched("right", [[11, 11.5], [12, 12.5], [15, 16]], [[10, 20]]), [[11, 12.5], [15, 16]])
    self.assertEqual(story.touched("gas", [[59.5, 60.0], [60.0, 61]], [[50, 70]]), [[59.5, 61]])


class TestTouches(Doors):
  ON = [[1, 7], [7.6, 64]]  # the first minute has 8 s of video, the second begins at 60
  PRESSES = {"gas": [[2, 2.5]], "brake": [[7.0, 7.5]], "left": [[3.5, 4]], "right": [[61, 61.5]]}
  RIGHT = [[1, 1.5, "gas"], [2.5, 3, "left"]]  # of the part from 1 to 5

  def setUp(self):
    super().setUp()
    drove(self.store.drives / DRIVE / "files", self.ON, presses=self.PRESSES)

  def about(self, token: str) -> dict:
    return json.loads(self.stranger(f"/s/{token}/about.json")[1])["videos"][0]

  def same(self, found: list, right: list) -> None:
    self.assertEqual([t[2] for t in found], [t[2] for t in right], found)
    for one, other in zip(found, right):  # noqa: B905 - Python 3.8
      self.assertAlmostEqual(one[0], other[0], delta=0.11)
      self.assertAlmostEqual(one[1], other[1], delta=0.11)

  def test_not_told_unless_chosen(self):
    share = self.link()
    self.assertEqual((share["touches"], "touches" in self.about(share["token"])), (False, False))

  def test_in_the_video_s_own_time(self):
    share = self.link(touches=True)
    self.assertTrue(share["touches"])
    self.same(self.about(share["token"])["touches"], self.RIGHT)
    # the brake that ends it is there, and nothing from outside the part
    later = self.link(recipe={"start": 6, "end": 63}, touches=True)
    self.same(self.about(later["token"])["touches"], [[1, 1.5, "brake"], [3, 3.5, "right"]])

  def test_without_where_it_was_on(self):
    share = self.link(touches=True, engaged=False)
    said = self.about(share["token"])
    self.assertNotIn("engaged", said)
    self.same(said["touches"], self.RIGHT)

  def test_turned_on_and_off_later_and_kept_without_the_drive(self):
    share = self.link()
    self.finish()
    self.owner(f"/api/shares/{share['id']}", {"touches": True})
    self.same(self.about(share["token"])["touches"], self.RIGHT)
    self.finish()
    self.owner(f"/api/drives/{DRIVE}/delete", {})
    self.private.cutter._cuts.clear()
    self.same(self.about(share["token"])["touches"], self.RIGHT)
    self.owner(f"/api/shares/{share['id']}", {"touches": False})
    self.assertNotIn("touches", self.about(share["token"]))

  def test_what_was_kept_before_there_were_touches_is_looked_at_again(self):
    share = self.link(touches=True)
    self.finish()
    self.about(share["token"])
    video = self.shares.shares[share["id"]]["videos"][0]
    for kept in ({k: v for k, v in video["engaged"].items() if k != "touches"}, {**video["engaged"], "touches": [[1, 1.5, "steering"]]}):
      video["engaged"] = kept
      self.private.cutter._cuts.clear()  # as after a restart
      self.same(self.about(share["token"])["touches"], self.RIGHT)


class TestEditing(Doors):
  """Its owner changes a link that was made: every part of it, at the same address."""

  def edit(self, share: dict, right: int = 200, recipe: dict | None = None, **fields):
    if recipe is not None:
      fields["videos"] = [{"name": "Standard", "recipe": {**SMALL, **recipe}}]
    answer = self.owner(f"/api/shares/{share['id']}/edit", fields, right=right)
    return answer.get("share", answer)

  def made_of(self, share: dict) -> dict:
    return {p.name: p.stat().st_mtime_ns for p in (self.shares.folder / share["id"] / "0").glob("*.m4s")}

  def test_another_part_is_made_again_at_the_same_address(self):
    share = self.link()
    self.finish()
    before = self.numbers(self.play(share["token"])[0])
    changed = self.edit(share, recipe={"start": 2, "end": 4}, title="Shorter")
    self.assertEqual((changed["token"], changed["title"], changed["start"], changed["end"]), (share["token"], "Shorter", 2, 4))
    self.assertLess(changed["seconds"], share["seconds"])
    after = self.numbers(self.play(share["token"])[0])
    self.assertLess(len(after), len(before))
    self.assertNotEqual(after[0], before[0])
    self.finish()
    self.assertEqual(self.numbers(self.play(share["token"])[0]), after)

  def test_cameras_sound_and_several_parts(self):
    share = self.link()
    changed = self.edit(share, recipe={"start": 1, "end": 3, "then": [[5, 6]], "cameras": ["wide"], "sound": False})
    self.assertEqual((changed["cameras"], changed["sound"], changed["then"]), (["wide"], False, [[5, 6]]))
    self.assertEqual(changed["videos"][0]["recipe"]["cameras"], ["wide"])
    self.assertEqual(self.tracks(self.play(share["token"])[0]), ["video"])

  def test_settings_alone_and_an_unchanged_video_keep_the_files(self):
    share = self.link()
    self.finish()
    kept, recipe = self.made_of(share), share["videos"][0]["recipe"]
    self.assertTrue(kept)
    changed = self.edit(share, title="New", password="secret one", expires=3600, download=False, touches=True, engaged=False)
    self.assertEqual((changed["title"], changed["password"], changed["download"], changed["touches"], changed["engaged"]), ("New", True, False, True, False))
    self.assertEqual(self.made_of(share), kept)
    changed = self.edit(share, videos=[{"name": "Renamed", "recipe": recipe}])
    self.assertEqual((changed["videos"][0]["name"], self.made_of(share)), ("Renamed", kept))
    self.assertEqual(self.stranger(f"/s/{share['token']}/about.json")[1].count(b'"locked": true') +
                     self.stranger(f"/s/{share['token']}/about.json")[1].count(b'"locked":true'), 1)
    self.edit(share, password="")
    self.assertFalse(json.loads(self.stranger(f"/s/{share['token']}/about.json")[1]).get("locked"))

  def test_it_outlasts_a_restart(self):
    share = self.link()
    self.edit(share, recipe={"start": 2, "end": 4}, touches=True)
    saved = json.loads((self.root / shares.FILE).read_text())["shares"][share["id"]]
    self.assertEqual((saved["videos"][0]["recipe"]["start"], saved["videos"][0]["recipe"]["end"], saved["touches"]), (2, 4, True))

  def test_what_is_wrong_changes_nothing(self):
    share = self.link()
    before = json.loads((self.root / shares.FILE).read_text())
    self.edit(share, right=400, recipe={"start": 2, "end": 4}, title="No", password="abc")
    self.edit(share, right=400, title="No", videos=[])
    self.edit(share, right=400, title="No", recipe={"start": 2, "end": 4, "cameras": ["nothing"]})
    self.assertEqual(json.loads((self.root / shares.FILE).read_text()), before)

  def test_a_deleted_drive_and_an_ended_link(self):
    share = self.link()
    self.finish()
    self.owner(f"/api/drives/{DRIVE}/delete", {})
    self.edit(share, right=409, recipe={"start": 2, "end": 4})
    self.assertEqual(self.edit(share, title="Still")["title"], "Still")
    self.owner(f"/api/shares/{share['id']}/end", {})
    self.edit(share, right=409, title="Late")

  def test_only_its_owner(self):
    share = self.link()
    status, _, _ = self.stranger(f"/api/shares/{share['id']}/edit", {"title": "Mine now"})
    self.assertIn(status, (401, 403, 404))
    self.assertEqual(self.owner("/api/shares")["shares"][0]["title"], share["title"])

  def test_a_piece_of_the_old_video_does_not_stay(self):
    """One that was being made while the part was changed."""
    share = self.link()
    make = self.private.cutter.fragment

    def meanwhile(one, which, *more):
      data = make(one, which, *more)
      self.private.cutter.fragment = make
      self.edit(share, recipe={"start": 2, "end": 3})
      return data
    self.private.cutter.fragment = meanwhile
    name = share["id"]
    self.shares.cook(name, self.shares.shares[name], 0, threading.Event())
    self.assertEqual(list((self.shares.folder / name).rglob("*.m4s")), [])


@unittest.skipIf(archive_service is None or FFMPEG is None, "the PC's service needs a newer Python, and ffmpeg")
class TestArchiveLinks(Doors):
  """A drive that is only on the operator's PC, with the service that really runs there."""

  def setUp(self):
    super().setUp()
    self.disk = self.root.parent / "disk"
    self.disk.mkdir()
    (self.disk / archive.MARKER).write_text("x")
    shutil.copytree(self.film, self.disk / OTHER)
    record = self.disk / OTHER / "files" / "record.json"
    record.write_text(json.dumps({"drive": OTHER, "started": "2026-12-20T17:00:00+00:00", "seconds": 66}))
    files = self.disk / OTHER / "files"
    archive.compared(self.disk, {OTHER: {p.relative_to(files).as_posix(): "0" * 64 for p in files.rglob("*.*")}})
    self.pc = self.start()

  def start(self):
    shelf = archive_service.Shelf(self.root.parent / "archive-cache", lambda: self.disk, dict)
    pc = archive_service.ArchiveServer("127.0.0.1", 0, shelf, SECRET, {"127.0.0.1"}, lambda text: None, lambda: False)
    pc.start()
    self.addCleanup(pc.end)
    store.write_json(self.root / "desktop.json", {"address": "127.0.0.1", "port": pc.server_address[1], "token": SECRET})
    self.owner("/archive/api/drives")
    return pc

  def shared(self, drive: str = OTHER, **recipe) -> dict:
    videos = [{"name": "Standard", "recipe": {**SMALL, "start": 1, "end": 5, **recipe}}]
    fields = {"source": "archive", "drive": drive, "title": "From home", "videos": videos}
    for _ in range(100):
      status, data, _ = self.ask("POST", "/api/shares", fields, {"Authorization": f"Bearer {VIEWER}", "X-Whiskers": "1"}, self.private)
      if status != 409:
        break
      time.sleep(0.05)  # the PC looks through a drive that nobody has opened yet
    self.assertEqual(status, 200, data)
    return json.loads(data)["share"]

  def test_it_plays_from_the_pc(self):
    share = self.shared(layout="stack", cameras=["cabin", "road"], width=320, height=400)
    video, _ = self.play(share["token"])
    self.assertEqual(self.numbers(video, (0, 0, 320, 200)), [("cabin", n) for n in range(20, 100)])
    self.assertEqual(self.numbers(video, (0, 200, 320, 200)), [("road", n) for n in range(20, 100)])
    self.finish()
    self.assertEqual([p.name for p in (self.root / "shares" / share["id"]).iterdir()], ["poster.jpg"])  # the video itself stays on the PC
    status, whole, headers = self.stranger(f"/s/{share['token']}/0/video.mp4")
    self.assertEqual((status, headers["Content-Disposition"]), (200, 'attachment; filename="From home.mp4"'))
    self.assertEqual(self.numbers(self.file("saved.mp4", whole), (0, 0, 320, 200))[0], ("cabin", 20))
    status, part, headers = self.stranger(f"/s/{share['token']}/0/video.mp4", headers={"Range": "bytes=100-199"})
    self.assertEqual((status, part), (206, whole[100:200]))

  def test_where_whiskerspilot_was_on(self):
    drove(self.disk / OTHER / "files", [[2, 4], [6.5, 61]])
    share = self.shared(start=3, end=7)
    said = json.loads(self.stranger(f"/s/{share['token']}/about.json")[1])["videos"][0]
    self.assertEqual([[round(t, 1) for t in stretch] for stretch in said["engaged"]], [[0, 1], [3.5, 4]])
    self.assertEqual(said["unsure"], [])
    self.owner(f"/api/shares/{share['id']}", {"engaged": False})
    self.assertNotIn("engaged", json.loads(self.stranger(f"/s/{share['token']}/about.json")[1])["videos"][0])

  def test_a_drive_that_nobody_has_seen_in_the_list_yet(self):
    new = "00000003--cccccccccc"
    shutil.copytree(self.film, self.disk / new)
    files = self.disk / new / "files"
    archive.compared(self.disk, {new: {p.relative_to(files).as_posix(): "0" * 64 for p in files.rglob("*.*")}})
    self.play(self.shared(drive=new)["token"])
    self.pc.end()
    fields = {"source": "archive", "drive": "00000004--dddddddddd", "title": "", "videos": [{"name": "", "recipe": {**SMALL, "start": 1, "end": 5}}]}
    self.assertIn("isn't on", self.owner("/api/shares", fields, 424)["error"])

  def test_it_can_be_saved_when_the_pc_has_all_of_it(self):
    share = self.shared()

    def standing() -> dict:
      return json.loads(self.stranger(f"/s/{share['token']}/about.json")[1])["videos"][0]
    self.assertGreater(standing()["of"], 0)
    end = time.monotonic() + 120
    while True:  # it goes on because somebody has the page open
      status, now = self.stranger(f"/s/{share['token']}/0/video.mp4")[0], standing()
      if status == 200 or time.monotonic() > end:
        break
      self.assertEqual(status, 409)
      time.sleep(0.1)
    self.assertEqual((status, now["made"]), (200, now["of"]))

  def test_while_the_pc_is_off(self):
    share = self.shared()
    self.finish()
    self.play(share["token"])
    self.pc.end()
    about = json.loads(self.stranger(f"/s/{share['token']}/about.json")[1])
    self.assertEqual((about["title"], about["away"]), ("From home", shares.AWAY))
    self.assertEqual(self.stranger(f"/s/{share['token']}")[0], 200)
    self.assertEqual(self.stranger(f"/s/{share['token']}/poster.jpg")[0], 200)  # so the page isn't empty
    for what in ("video.json", "video.m3u8", "0.m4s", "init.mp4", "video.mp4"):
      status, data, _ = self.stranger(f"/s/{share['token']}/0/{what}")
      self.assertEqual((status, json.loads(data)["error"]), (424, shares.AWAY), what)
    drives = json.loads(self.ask("GET", "/api/drives", headers={"Authorization": f"Bearer {VIEWER}"}, to=self.private)[1])["drives"]
    self.assertTrue(drives, "the cloud's own goes on")
    self.owner("/api/shares")  # and so does the list
    self.pc = self.start()
    for _ in range(100):
      if not json.loads(self.stranger(f"/s/{share['token']}/about.json")[1])["away"]:
        break
      time.sleep(0.1)
    self.play(share["token"])

  def test_a_pc_that_is_only_slow_is_not_away(self):
    share = self.shared()
    self.finish()
    ask = self.shares.desktop.json
    for why, away in (("broken", ""), ("busy", ""), ("off", shares.AWAY)):
      with mock.patch.object(self.shares.desktop, "json", side_effect=desktop.Away(why)):
        about = json.loads(self.stranger(f"/s/{share['token']}/about.json")[1])
        said = json.loads(self.stranger(f"/s/{share['token']}/0/video.json")[1])
      self.assertEqual(about["away"], away, why)
      self.assertEqual((said["error"], said["state"]), (shares.AWAY, "away") if away else (shares.BUSY, "busy"))
    self.assertEqual(ask, self.shares.desktop.json)
    self.play(share["token"])

  def test_parts_need_a_service_that_knows_them(self):
    self.assertEqual(self.shared(start=1, end=2, then=[[3, 4]])["seconds"], 2)
    ask = self.shares.desktop.json
    old = lambda path: {k: v for k, v in ask(path).items() if k != "then"}  # noqa: E731 - the service from before
    with mock.patch.object(self.shares.desktop, "json", side_effect=old):
      videos = [{"name": "", "recipe": {**SMALL, "start": 1, "end": 2, "then": [[3, 4]]}}]
      self.assertIn("Set it up once more", self.owner("/api/shares", {"source": "archive", "drive": OTHER, "videos": videos}, 424)["error"])

  def test_it_says_nothing_about_the_pc(self):
    share = self.shared()
    self.play(share["token"])
    self.stranger(f"/s/{share['token']}/0/video.mp4")
    self.gone(share["token"], "0/999.m4s", "0/state.json", "1/0.m4s")
    self.pc.end()
    for what in ("", "/about.json", "/0/video.json", "/0/0.m4s"):
      self.stranger(f"/s/{share['token']}{what}")
    hidden = [OTHER, "bbbbbbbbbb", str(self.disk), "archive", "Archive", "127.0.0.1", str(self.pc.server_address[1]), SECRET, "your PC", "Your PC", share["id"],
              self.root.parent.name]
    for path, data, headers in self.heard:
      for text in hidden:
        self.assertNotIn(text.encode(), data, f"{text} in {path}")
        self.assertNotIn(text, headers, f"{text} in the headers of {path}")

  def test_ending_it(self):
    share = self.shared()
    self.assertEqual(self.stranger(f"/s/{share['token']}/0/0.m4s")[0], 200)
    self.owner(f"/api/shares/{share['id']}/end", {})
    self.gone(share["token"])

  def test_formats_and_loudness_through_the_cloud(self):
    spec = cut.spec_of(cut.whole_recipe({**SMALL, "cameras": ["wide"]}))
    until = time.monotonic() + 120  # a busy computer needs seconds only to start ffmpeg
    while True:
      status, data, _ = self.ask("GET", f"/archive/cut/{OTHER}/{spec}/state.json?make=1", headers={"Authorization": f"Bearer {VIEWER}"}, to=self.private)
      if status == 200 and json.loads(data)["made"] == json.loads(data)["of"]:
        break
      self.assertLess(time.monotonic(), until, data)
      time.sleep(0.1)
    self.assertEqual(json.loads(data)["cameras"], ["wide"])
    status, whole, _ = self.ask("GET", f"/archive/cut/{OTHER}/{spec}/video.mp4", headers={"Authorization": f"Bearer {VIEWER}"}, to=self.private)
    self.assertEqual(status, 200, whole[:200])
    self.assertEqual(self.numbers(self.file("wide.mp4", whole)), [("wide", n) for n in (*range(160), *range(1200, 1320))])
    self.assertTrue(self.owner(f"/archive/wave/{OTHER}/0.json")["sound"])


if __name__ == "__main__":
  unittest.main()
