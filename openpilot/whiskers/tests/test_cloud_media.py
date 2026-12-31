"""The videos of WhiskersCloud: one timeline without gaps, for every camera, out of files of one minute. Only the standard library, as the server itself."""
# ruff: noqa: B905, RUF007 - also runs on the server's Python 3.8
from __future__ import annotations

import bz2
import contextlib
import http.client
import json
import re
import shutil
import signal
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

try:
  from openpilot.tools.whiskers.cloud import cut, encode, media, server, store, story
  from openpilot.whiskers.tests import cloud_media as made
except ImportError:  # on the server box
  import cloud_media as made  # ty: ignore[import-not-found]
  import cut  # ty: ignore[import-not-found]
  import encode  # ty: ignore[import-not-found]
  import media  # ty: ignore[import-not-found]
  import server  # ty: ignore[import-not-found]
  import store  # ty: ignore[import-not-found]
  import story  # ty: ignore[import-not-found]

DRIVE = "00000001--aaaaaaaaaa"
CLOCK = media.CLOCK


class Pieces(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.root = Path(folder.name)
    self.media = media.Media(self.root)

  def put(self, rel: str, data: bytes) -> None:
    path = self.root / "drives" / DRIVE / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)

  def record(self, minutes=(0, 1, 2), **how) -> None:
    for m in minutes:
      self.put(f"files/{m}/qcamera.ts", made.qcamera(m, **how))

  def fetch(self, piece: list) -> bytes:
    url = urlsplit(piece[2])
    query = parse_qs(url.query)
    minute, source, name = url.path.split("/")
    a, b = media.PIECE_NAME.fullmatch(name).groups()
    return self.media.piece(DRIVE, int(minute), source, int(a), int(b), int(query["t"][0]), int(query["e"][0]), bytes.fromhex(query.get("au", [""])[0]))

  def parsed(self, data: bytes) -> dict:
    """track -> (start, durations, sizes, content)"""
    kinds = [k for k, _ in made.boxes(data)]
    self.assertEqual(kinds, ["moof", "mdat"])
    found = {}
    for traf in made.find(data, "moof", "traf"):
      track = struct.unpack(">II", made.find(traf, "tfhd")[0])[1]
      start = struct.unpack(">IQ", made.find(traf, "tfdt")[0])[1]
      run = made.find(traf, "trun")[0]
      flags, count, offset = struct.unpack_from(">IIi", run)
      width = 3 if flags & 0x400 else 2
      rows = [struct.unpack_from(f">{width}I", run, 12 + 4 * width * i) for i in range(count)]
      content, at = [], offset
      for row in rows:
        content.append(data[at:at + row[1]])
        at += row[1]
      found[track] = (start, [r[0] for r in rows], [r[2] == media.KEY for r in rows if width == 3], content)
    return found

  def test_one_timeline_without_a_gap(self):
    self.record()
    stream = self.media.stream(DRIVE, "road", "sd")
    self.assertAlmostEqual(stream["seconds"], 180, places=2)
    self.assertEqual([m[0] for m in stream["minutes"]], [0, 1, 2])
    at, heard, seen = 0, None, []
    for piece in stream["pieces"]:
      self.assertLessEqual(piece[1], 6.8)
      tracks = self.parsed(self.fetch(piece))
      start, durations, keys, content = tracks[1]
      self.assertEqual(start, at)  # exactly where the last one ended, also from minute to minute
      self.assertTrue(keys[0])
      self.assertAlmostEqual(piece[0], start / CLOCK, places=4)
      at += sum(durations)
      seen += content
      start, durations, _, content = tracks[2]
      if heard is not None:
        self.assertLessEqual(abs(start - heard), 1100)  # samples: less than one packet is missing where a minute ends
      heard = start + sum(durations)
    self.assertEqual(at, 180 * CLOCK)
    expected = [made.picture(i, i % 15 == 0, 300, m) for m in range(3) for i in range(1200)]
    self.assertEqual(seen, [struct.pack(">I", len(p)) + p for p in expected])  # every picture as it was recorded, once

  def test_header(self):
    self.record((0,))
    stream = self.media.stream(DRIVE, "road", "sd")
    self.assertEqual((stream["headers"][0]["codec"], stream["headers"][0]["width"], stream["headers"][0]["height"], stream["sound"]),
                     ("avc1.640015", 526, 330, "mp4a.40.2"))
    head = self.media.header(DRIVE, 0, "small", self.media.sound(DRIVE))
    self.assertEqual([k for k, _ in made.boxes(head)], ["ftyp", "moov"])
    self.assertEqual(len(made.find(head, "moov", "trak")), 2)
    self.assertIn(made.SPS, head)
    self.assertEqual(len(made.find(self.media.header(DRIVE, 0, "small", b""), "moov", "trak")), 1)

  def test_missing_minutes_are_skipped_but_known(self):
    self.record((0, 1, 4))
    stream = self.media.stream(DRIVE, "road", "sd")
    self.assertAlmostEqual(stream["seconds"], 180, places=2)
    self.assertEqual([(m[0], round(m[1]), round(m[2])) for m in stream["minutes"]], [(0, 0, 0), (1, 60, 60), (4, 240, 120)])

  def test_a_damaged_minute_does_not_stop_the_others(self):
    self.record()
    self.put("files/1/qcamera.ts", b"G" + b"\0" * 5000)
    self.assertEqual([m[0] for m in self.media.stream(DRIVE, "road", "sd")["minutes"]], [0, 2])
    data = made.qcamera(1)
    self.put("files/1/qcamera.ts", data[:len(data) // 2 + 77])  # the power went
    minutes = self.media.stream(DRIVE, "road", "sd")["minutes"]
    self.assertEqual([m[0] for m in minutes], [0, 1, 2])
    self.assertLess(minutes[1][3], 32)
    for piece in self.media.stream(DRIVE, "road", "sd")["pieces"]:
      self.parsed(self.fetch(piece))
    for junk in (b"", b"\x47" * 188, bytes(range(256)) * 50):
      self.put("files/3/qcamera.ts", junk)
      self.media.stream(DRIVE, "road", "sd")

  def test_the_clock_may_wrap(self):
    self.record((0, 1), start=(1 << 33) / CLOCK - 30)
    stream = self.media.stream(DRIVE, "road", "sd")
    self.assertAlmostEqual(stream["seconds"], 120, places=2)

  def test_without_sound_and_with_sound_missing_in_one_minute(self):
    self.record((0, 1), sound=False)
    self.assertEqual(self.media.stream(DRIVE, "road", "sd")["sound"], "")
    self.put("files/0/qcamera.ts", made.qcamera(0))
    stream = self.media.stream(DRIVE, "road", "sd")
    tracks = [self.parsed(self.fetch(p)) for p in stream["pieces"]]
    self.assertTrue(all(2 in t for t in tracks))  # silence, or a player would wait for it
    self.assertEqual(set(tracks[-1][2][3]), {media.silence(self.media.sound(DRIVE))})

  def test_every_camera_on_the_same_timeline(self):
    self.record((0, 1))
    for m in (0, 1):
      self.put(f"files/{m}/fcamera.hevc", made.hevc())
      self.put(f"files/{m}/ecamera.hevc", made.hevc())
      self.put(f"view/{m}/wide.hd.h264", made.h264())
    road, small = self.media.stream(DRIVE, "road", "original"), self.media.stream(DRIVE, "road", "sd")
    wide = self.media.stream(DRIVE, "wide", "hd")
    for other in (road, wide):
      self.assertEqual([m[:4] for m in other["minutes"]], [m[:4] for m in small["minutes"]])
    self.assertEqual(road["headers"][0]["codec"], "hvc1.1.6.L63.90")
    self.assertEqual([p[:2] for p in wide["pieces"]], [p[:2] for p in small["pieces"]])  # so that a player can go from one to the other
    pictures = [c for p in road["pieces"] for c in self.parsed(self.fetch(p))[1][3]]
    self.assertEqual(len(pictures), 2400)
    self.assertEqual(pictures[0][4:7], bytes([38, 1, 0xAF]))
    self.assertEqual(self.media.stream(DRIVE, "cabin", "hd")["pieces"], [])
    self.assertEqual(self.media.views(DRIVE),
                     {"road": {"original": 2, "hd": 0, "sd": 2, "any": 2}, "wide": {"original": 2, "hd": 2, "sd": 0, "any": 2},
                      "cabin": {"original": 0, "hd": 0, "sd": 0, "any": 0}})

  def test_hd_falls_back_to_the_small_video_where_there_is_no_copy(self):
    self.record((0, 1))
    self.put("view/1/road.hd.h264", made.h264())
    stream = self.media.stream(DRIVE, "road", "hd")
    self.assertEqual([m[4] for m in stream["minutes"]], ["small", "road-hd"])
    self.assertAlmostEqual(stream["seconds"], 120, places=2)

  def test_playlists(self):
    self.record((0, 1))
    text = self.media.playlist(self.media.stream(DRIVE, "road", "sd"), "../")
    lengths = [float(x) for x in re.findall(r"#EXTINF:([\d.]+),", text)]
    self.assertAlmostEqual(sum(lengths), 120, places=2)
    self.assertLessEqual(max(lengths), int(re.search(r"TARGETDURATION:(\d+)", text)[1]))
    self.assertEqual(text.count("#EXT-X-MAP"), 1)
    self.assertNotIn("DISCONTINUITY", text)
    self.assertTrue(text.endswith("#EXT-X-ENDLIST\n"))
    self.assertEqual(self.media.master(DRIVE, "road").count("STREAM-INF"), 1)
    for m in (0, 1):
      self.put(f"view/{m}/road.hd.h264", made.h264(size=3000))
    self.assertEqual(self.media.master(DRIVE, "road").count("STREAM-INF"), 1 + 1)

  def test_a_whole_drive_as_one_file(self):
    self.record((0, 1, 3))
    whole = self.media.whole(DRIVE, "road", "sd")
    data = b"".join(whole.read(0, whole.size))
    self.assertEqual(len(data), whole.size)
    self.assertEqual([k for k, _ in made.boxes(data)], ["ftyp", "moov", "mdat"])
    self.assertAlmostEqual(whole.seconds, 180, places=2)
    for start, end in ((0, 10), (len(whole.head) - 3, len(whole.head) + 3), (whole.size // 3, whole.size // 2), (whole.size - 1, whole.size)):
      self.assertEqual(b"".join(whole.read(start, end)), data[start:end])
    stbl = made.find(data, "moov", "trak", "mdia", "minf", "stbl")[0]
    first = struct.unpack_from(">IIQ", made.find(stbl, "co64")[0])[2]
    self.assertEqual(data[first + 4:first + 304], made.picture(0, True)[:300])
    self.assertEqual(struct.unpack_from(">III", made.find(stbl, "stsz")[0])[2], 3600)

  def test_a_whole_drive_is_put_in_order_once(self):
    self.record((0, 1))
    whole = self.media.whole(DRIVE, "road", "sd")
    self.assertIs(self.media.whole(DRIVE, "road", "sd"), whole)
    self.assertIsNot(self.media.whole(DRIVE, "road", "sd", 10, 50), whole)
    self.record((0, 1, 2))  # another minute has arrived
    self.assertGreater(self.media.whole(DRIVE, "road", "sd").seconds, whole.seconds + 50)
    for start in (0, 30, 60):
      self.media.whole(DRIVE, "road", "sd", start, 100)
    self.assertLessEqual(len(self.media._wholes), 2)

  def test_a_clip(self):
    self.record((0, 1))
    clip = self.media.whole(DRIVE, "road", "sd", 50, 75)
    self.assertAlmostEqual(clip.seconds, 25, delta=0.8)
    self.assertEqual(len(b"".join(clip.read(0, clip.size))), clip.size)
    with self.assertRaises(media.Bad):
      self.media.whole(DRIVE, "road", "sd", 500, 600)

  @unittest.skipIf(shutil.which("ffprobe") is None, "no ffprobe")
  def test_another_program_reads_it_too(self):
    self.record((0, 1), frames=100)
    whole, stream = self.media.whole(DRIVE, "road", "sd"), self.media.stream(DRIVE, "road", "sd")
    (self.root / "whole.mp4").write_bytes(b"".join(whole.read(0, whole.size)))
    (self.root / "pieces.mp4").write_bytes(self.media.header(DRIVE, 0, "small", self.media.sound(DRIVE)) + b"".join(self.fetch(p) for p in stream["pieces"]))
    for name in ("whole.mp4", "pieces.mp4"):
      out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "packet=codec_type,pts_time,size", "-of", "json", str(self.root / name)],
                           capture_output=True, check=True)
      packets = json.loads(out.stdout)["packets"]
      video = [float(p["pts_time"]) for p in packets if p["codec_type"] == "video"]
      self.assertEqual(len(video), 200)
      self.assertTrue(all(b > a for a, b in zip(video, video[1:])))
      self.assertTrue(any(p["codec_type"] == "audio" for p in packets))


class OverHttp(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.store = store.Store(Path(folder.name), 10**9, 0)
    self.server = server.Server("127.0.0.1", 0, self.store, {"device": "d" * 43, "viewer": "v" * 43, "archive": "a" * 43})
    self.server.quiet = True
    threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    self.addCleanup(self.server.server_close)
    self.addCleanup(self.server.shutdown)
    for m in (0, 1):
      path = self.store.drives / DRIVE / "files" / str(m) / "qcamera.ts"
      path.parent.mkdir(parents=True)
      path.write_bytes(made.qcamera(m, frames=200))
    store.write_json(self.store.drives / DRIVE / "meta.json", {"added": 1, "keep": False, "files": {}, "durations": {}})

  def get(self, path: str, token: str = "v" * 43, method: str = "GET", **headers):
    connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=30)
    self.addCleanup(connection.close)
    connection.request(method, path, headers={"Authorization": f"Bearer {token}", **headers})
    response = connection.getresponse()
    return response.status, response.read(), response

  def test_everything_in_the_playlist_is_there(self):
    base = f"/play/{DRIVE}/"
    status, body, _ = self.get(base + "road/sd.json")
    stream = json.loads(body)
    self.assertEqual(status, 200)
    for url in [h["url"] for h in stream["headers"]] + [p[2] for p in stream["pieces"]]:
      status, body, response = self.get(base + url)
      self.assertEqual((status, body[4:8] in (b"ftyp", b"moof")), (200, True), url)
      self.assertIn("immutable", response.headers["Cache-Control"])
    status, body, response = self.get(base + "road/sd.m3u8")
    self.assertEqual((status, response.headers["Content-Type"]), (200, "application/vnd.apple.mpegurl"))
    for url in re.findall(r'^\.\./(\S+)$', body.decode(), re.MULTILINE):
      self.assertEqual(self.get(base + url)[0], 200)
    self.assertEqual(self.get(base + "road/master.m3u8")[0], 200)
    self.assertEqual(json.loads(self.get(base + "cabin/hd.json")[1])["pieces"], [])

  def test_wrong_requests(self):
    base = f"/play/{DRIVE}/"
    for path in ("road/best.json", "sky/sd.json", "0/small/0-120.m4s", "0/small/5-3.m4s?t=0&e=900000", "0/small/0-99999.m4s?t=0&e=900000",
                 "0/small/0-9.m4s?t=-1&e=900000",
                 "0/../0-9.m4s?t=0&e=900000", "7/small/0-9.m4s?t=0&e=900000", "0/small/init.mp4?au=zz", "0/small/init.mp4?au=ffff",
                 "0/small/0-9.m4s?t=0&e=900000&au=ff", "0/small/x", "x/small/init.mp4"):
      self.assertIn(self.get(base + path)[0], (400, 404), path)
    self.assertEqual(self.get("/play/00000009--zzzzzzzzzz/road/sd.json")[0], 404)
    for query in ("from=5&to=2", "from=x", "from=nan", "view=sky", "quality=best", "from=1000&to=1001"):
      self.assertIn(self.get(f"/save/{DRIVE}.mp4?{query}")[0], (400, 404), query)
    self.assertEqual(self.get(base + "road/sd.json", "d" * 43)[0], 403)
    self.assertEqual(self.get(base + "road/sd.json", "x")[0], 401)
    self.assertEqual(self.server.failures, 0)

  def test_ranges_of_the_whole_drive(self):
    path = f"/save/{DRIVE}.mp4"
    status, data, response = self.get(path)
    self.assertEqual((status, response.headers["Content-Type"], len(data)), (200, "video/mp4", int(response.headers["Content-Length"])))
    status, part, response = self.get(path, Range="bytes=1000-20999")
    self.assertEqual((status, part, response.headers["Content-Range"]), (206, data[1000:21000], f"bytes 1000-20999/{len(data)}"))
    self.assertEqual(self.get(path, method="HEAD")[1], b"")
    self.assertEqual(self.get(path, Range="bytes=99999999999-")[0], 416)
    self.assertIn(f'filename="{DRIVE}--road--2-5s.mp4"', self.get(path + "?download=1&from=2&to=5")[2].headers["Content-Disposition"])

  def test_the_archive_only_reads_what_is_kept(self):
    for path in (f"/save/{DRIVE}.mp4", f"/files/{DRIVE}/0/qcamera.ts"):
      self.assertEqual(self.get(path, "a" * 43)[0], 403)
    self.store.set_keep(DRIVE, True)
    self.assertEqual(self.get(f"/save/{DRIVE}.mp4", "a" * 43)[0], 200)
    for path in ("/", "/api/drives", f"/play/{DRIVE}/road/sd.json", "/api/device/index", "/api/settings"):
      self.assertEqual(self.get(path, "a" * 43)[0], 403, path)
    self.assertEqual(self.get("/api/archive/index")[0], 403)


@unittest.skipIf(shutil.which("ffmpeg") is None, "no ffmpeg")
class Copies(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.root = Path(folder.name)
    self.files = self.root / "drives" / DRIVE / "files" / "0"
    self.files.mkdir(parents=True)
    frames = b"".join(bytes([8 * n % 256]) * (640 * 400 * 3 // 2) for n in range(12))
    done = subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", "640x400", "-r", "20", "-i", "pipe:0", "-c:v", "libx265",
                           "-x265-params",
                           "log-level=none:bframes=0", "-f", "hevc", str(self.root / "v.hevc")], input=frames, capture_output=True)
    if done.returncode:
      self.skipTest("this ffmpeg can't make HEVC")
    self.encoder = encode.Encoder(self.root, 0, load=lambda: 0.0)

  def finish(self) -> None:
    for thread in list(self.encoder.running.values()):
      thread.join(60)

  def test_a_copy_has_every_picture(self):
    for name in ("fcamera.hevc", "dcamera.hevc"):
      shutil.copy(self.root / "v.hevc", self.files / name)
    self.assertTrue(self.encoder.step())
    self.finish()
    view = self.root / "drives" / DRIVE / "view" / "0"
    self.assertEqual(sorted(p.name for p in view.iterdir()), ["cabin.hd.h264", "cabin.sd.h264", "road.hd.h264"])
    for path in view.iterdir():
      self.assertEqual(len(media.index_raw(path, False)["sizes"]), 12)
    self.assertFalse(self.encoder.step())
    self.assertEqual(json.loads((self.root / encode.STATE).read_text())["state"], "done")

  def test_what_cannot_be_compressed_is_tried_once(self):
    (self.files / "fcamera.hevc").write_bytes(b"not a video" * 100)
    self.encoder.step()
    self.finish()
    self.assertTrue((self.root / "drives" / DRIVE / "view" / "0" / "road.failed").is_file())
    self.assertFalse(self.encoder.step())
    self.assertTrue((self.files / "fcamera.hevc").is_file())

  def test_it_waits_for_others_and_not_for_itself(self):
    stat = self.root / "stat"

    def ticks(user: int, nice: int, idle: int) -> None:
      stat.write_text(f"cpu  {user} {nice} 0 {idle} 0 0 0 0 0 0\n" + "".join(f"cpu{i} 1 1 1 1 1 1 1 1 0 0\n" for i in range(4)) + "intr 1\n")
    ticks(0, 0, 0)
    others = encode.Others(stat, every=0)
    ticks(100, 200, 100)  # one of four processors, while ffmpeg has two
    self.assertAlmostEqual(others(), 1.0)
    ticks(400, 200, 200)  # and now three, without ffmpeg
    self.assertAlmostEqual(others(), 3.0)
    stat.unlink()
    self.assertAlmostEqual(others(), 3.0)

  @unittest.skipUnless(hasattr(signal, "SIGSTOP"), "only on the server's system")
  def test_the_copies_stand_still_while_somebody_watches(self):
    """A video in a format is made while it is watched. That is slower than it plays, as soon as copies are made at the same time."""
    with subprocess.Popen(["sleep", "30"]) as process, contextlib.ExitStack() as leaving:
      leaving.callback(process.kill)  # before it is waited for: one that stands still never ends

      def stands(still: bool) -> bool:  # on a busy machine it takes a moment
        for _ in range(200):
          if (Path(f"/proc/{process.pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "T") == still:
            return True
          time.sleep(0.01)
        return False
      self.encoder.processes.add(process)
      self.encoder.give_way()
      self.assertTrue(stands(False))
      self.encoder.kitchen.turn(cut.NOW)
      self.encoder.kitchen.running = 0
      self.encoder.give_way()
      self.assertEqual((stands(True), self.encoder.busy()), (True, True))
      self.encoder.kitchen.watching -= encode.REST
      self.encoder.give_way()
      self.assertEqual((stands(False), self.encoder.busy()), (True, False))
      self.encoder.kitchen.turn(cut.LATER)  # a link's video, for which nobody waits
      self.encoder.give_way()
      time.sleep(0.1)  # long enough to be stopped, if that were still to come
      self.assertTrue(stands(False))

  def test_it_waits_while_others_work_or_the_disk_is_full(self):
    shutil.copy(self.root / "v.hevc", self.files / "fcamera.hevc")
    for encoder, state in ((encode.Encoder(self.root, 0, load=lambda: 3.5), "waiting for the machine"),
                           (encode.Encoder(self.root, 1 << 60, load=lambda: 0.0), "waiting for room")):
      self.assertTrue(encoder.step())
      self.assertEqual(encoder.running, {})
      self.assertEqual(json.loads((self.root / encode.STATE).read_text())["state"], state)


class Touched(unittest.TestCase):
  """Which presses count as the driver taking hold while WhiskersPilot was driving."""

  def one(self, kind: str, *stretches: list, engaged: tuple = ([10, 20],)) -> list:
    return [t[:2] for t in story.touched({kind: list(stretches)}, list(engaged))]

  def test_only_while_it_was_driving(self):
    self.assertEqual(self.one("gas", [5, 6], [12, 13], [25, 26]), [[12, 13]])
    self.assertEqual(self.one("brake", [9, 15]), [])  # held before it was switched on

  def test_the_brake_that_ends_it_counts(self):
    self.assertEqual(self.one("brake", [20.3, 22]), [[20.3, 22]])
    self.assertEqual(self.one("brake", [20.8, 22]), [])

  def test_a_tap_is_seen_and_a_brush_of_the_wheel_is_not(self):
    self.assertEqual(self.one("gas", [12, 12]), [[12, 12.1]])
    self.assertEqual(self.one("steering", [12, 12.1]), [])
    self.assertEqual(self.one("steering", [12, 12.3]), [[12, 12.3]])
    self.assertEqual(self.one("steering", [9, 10.5]), [[10, 10.5]])

  def test_close_ones_are_one(self):
    self.assertEqual(self.one("gas", [12, 13], [13.5, 14], [16, 17]), [[12, 14], [16, 17]])


class Log(unittest.TestCase):
  """What story.py reads, against cereal's own definitions. Not on the server box, which has no Cap'n Proto."""

  def setUp(self):
    try:
      from openpilot.cereal import log, messaging
    except ImportError:
      self.skipTest("no cereal here")
    self.log, self.messaging = log, messaging

  def test_a_log(self):
    parts = []
    for i in range(100):
      t = int((100 + i / 10) * 1e9)
      for kind in ("carState", "selfdriveState", "gpsLocationExternal", "deviceState"):
        msg = self.messaging.new_message(kind, valid=True)
        msg.logMonoTime = t
        if kind == "carState":
          msg.carState.vEgo = i / 4
        elif kind == "selfdriveState":
          msg.selfdriveState.enabled = 30 <= i < 60
        elif kind == "gpsLocationExternal":
          msg.gpsLocationExternal.latitude, msg.gpsLocationExternal.longitude, msg.gpsLocationExternal.hasFix = 40 + i / 1000, -75.5, i >= 20
        parts.append(msg.to_bytes())
    with tempfile.TemporaryDirectory() as folder:
      path = Path(folder) / "qlog"
      path.write_bytes(b"".join(parts) + parts[0][:9])  # and one that was cut off
      found = story.read_minute(path)
      import zstandard
      path = Path(folder) / "qlog.zst"
      path.write_bytes(zstandard.compress(b"".join(parts), 10))
      if shutil.which("ldconfig"):
        self.assertEqual(story.read_minute(path), found)
    self.assertEqual(found["engaged"], [[100.0, False], [103.0, True], [106.0, False]])
    self.assertEqual(found["speed"][:2], [[100.0, 0.0], [100.5, 1.2]])
    self.assertEqual(found["places"][0], [102.0, 40.02, -75.5])
    times = [p[0] for p in found["places"]]
    self.assertTrue(all(0.89 < b - a < 1.01 for a, b in zip(times, times[1:])), times)  # about one a second, though a GPS isn't exactly on it
    self.assertGreater(times[-1], 109)

  def test_the_made_up_logs_of_the_other_tests_are_what_cereal_writes(self):
    data = bz2.decompress(made.qlog([[101, 102.5]], 100, 4))
    with self.log.Event.from_bytes(data[:48]) as first:
      self.assertEqual((first.which(), first.logMonoTime), ("selfdriveState", 100_000_000_000))
    said = [m.selfdriveState.enabled for m in self.log.Event.read_multiple_bytes(data)]
    self.assertEqual(said, [10 <= i < 25 for i in range(40)])

  def test_the_wheel_and_pedals_are_where_cereal_puts_them(self):
    """A real CarState with each one pressed by itself."""
    for kind, field in (("gas", "gasPressed"), ("brake", "brakePressed"), ("steering", "steeringPressed")):
      parts = []
      for i in range(30):
        for which in ("selfdriveState", "carState"):
          msg = self.messaging.new_message(which, valid=True)
          msg.logMonoTime = int((100 + i / 10) * 1e9)
          if which == "selfdriveState":
            msg.selfdriveState.enabled = True
          else:
            setattr(msg.carState, field, 10 <= i < 20)
          parts.append(msg.to_bytes())
      with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "qlog"
        path.write_bytes(b"".join(parts))
        self.assertEqual(story.read_minute(path)["pressed"], {**{k: [] for k in story.TOUCHES}, kind: [[101.0, 101.9]]}, kind)

  def test_junk(self):
    for junk in (b"", b"\xff" * 1000, bytes(1000), bytes(range(256)) * 20):
      self.assertEqual(list(story.events(junk, {story.CAR_STATE})), [])


if __name__ == "__main__":
  unittest.main()
