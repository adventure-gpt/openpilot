"""WhiskersCloud's video formats: exactly the pictures, the cameras and the sound that were chosen, in videos that ffmpeg really made."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

try:
  from openpilot.tools.whiskers.cloud import cut, media, store
  from openpilot.whiskers.tests import cloud_media as made
except ImportError:  # on the server box
  import cloud_media as made  # ty: ignore[import-not-found]
  import cut  # ty: ignore[import-not-found]
  import media  # ty: ignore[import-not-found]
  import store  # ty: ignore[import-not-found]

DRIVE, QUIET_DRIVE = "00000001--aaaaaaaaaa", "00000002--bbbbbbbbbb"
FFMPEG = made.complete()
SMALL = {"width": 320, "height": 200, "quality": 26}


class TestRecipes(unittest.TestCase):
  def refused(self, words: str, **value) -> None:
    with self.assertRaises(store.Refused) as e:
      cut.whole_recipe(value)
    self.assertEqual(e.exception.status, 400)
    self.assertIn(words, str(e.exception))

  def test_defaults_and_a_way_there_and_back(self):
    found = cut.whole_recipe({})
    self.assertEqual((found["cameras"], found["width"], found["height"], found["fps"], found["codec"], found["sound"]), (["road"], 1280, 800, 20, "h264", True))
    self.assertEqual(cut.whole_recipe(found), found)
    self.assertEqual(cut.from_spec(cut.spec_of(found)), found)
    self.assertRegex(cut.spec_of(found), r"\A[\w-]+\Z")

  def test_what_cannot_be_made_is_said_in_words(self):
    self.refused("camera", cameras=[])
    self.refused("camera", cameras=["road", "road"])
    self.refused("camera", cameras=["roof"])
    self.refused("camera", cameras="road")
    self.refused("even number", width=1281)
    self.refused("The width", width=100)
    self.refused("The width", width="1280")
    self.refused("The width", width=float("nan"))
    self.refused("larger than phones", width=2560, height=1600)
    self.refused("Pictures per second", fps=60)
    self.refused("The codec", codec="av1; rm -rf /")
    self.refused("The quality", quality=0)
    self.refused("The data rate", kbps=50)
    self.refused("The layout", layout=["pip"])
    self.refused("The end", start=5, end=5)
    self.refused("muted part", muted=[[3, 3]])
    self.refused("muted part", muted=["all"])
    self.refused("muted", muted=[[i, i + 0.5] for i in range(99)])
    self.refused("The first part needs an end", start=5, then=[[7, 8]])
    for then in ([[7, 7]], ["all"], [[8, 7]], [[7, 7.01]]):
      self.refused("Each part", start=5, end=6, then=then)
    self.refused("at most 40 parts", start=0, end=0.5, then=[[i, i + 0.5] for i in range(1, 41)])
    for spec in ("", "e30x", "bm8", "W10", "!!", "e" * 5000):
      with self.assertRaises(store.Refused):
        cut.from_spec(spec)

  def test_only_what_is_known_gets_into_a_recipe(self):
    found = cut.whole_recipe({"cameras": ["road", "cabin"], "layout": "single", "ffmpeg": "-i /etc/passwd", "sound": 0})
    self.assertEqual(found["cameras"], ["road"])
    self.assertNotIn("ffmpeg", found)
    self.assertIs(found["sound"], False)

  def test_muted_parts_are_joined(self):
    self.assertEqual(cut.part({"muted": [[5, 6], [1, 3], [2, 4]]})["muted"], [[1, 4], [5, 6]])

  def test_parts_are_in_order_and_joined(self):
    found = cut.whole_recipe({"start": 20, "end": 30, "then": [[50, 60], [5, 8], [29, 35], [60, 61]]})
    self.assertEqual((found["start"], found["end"], found["then"]), (5, 8, [[20, 35], [50, 61]]))
    self.assertEqual(cut.parts_of(found), [[5, 8], [20, 35], [50, 61]])
    self.assertEqual(cut.from_spec(cut.spec_of(found)), found)
    for then in ([], None, [[30, 40]], [[22, 25]]):  # one part stays written as it always was, so that nothing that was made before is made again
      self.assertNotIn("then", cut.whole_recipe({"start": 20, "end": 30, "then": then}))
    self.assertEqual(cut.whole_recipe({"start": 20, "end": 30, "then": [[30, 40]]})["end"], 40)
    self.assertEqual(cut.pictures_of(found), cut.pictures_of(cut.whole_recipe({})))
    longest = cut.whole_recipe({"start": 1000.123, "end": 1001.123, "then": [[1000.123 + 20 * i, 1001.123 + 20 * i] for i in range(1, 40)],
                                "muted": [[1000.123 + 20 * i, 1001.123 + 20 * i] for i in range(40)], "layout": "pip", "cameras": ["road", "wide", "cabin"]})
    self.assertLess(len(cut.spec_of(longest)), 3000)  # what the archive's PC takes in an address

  def test_tiles_fill_the_picture_and_are_even(self):
    for layout in cut.LAYOUTS:
      for cameras in (["road"], ["road", "cabin"], ["wide", "road", "cabin"]):
        for width, height in ((1280, 800), (854, 534), (720, 1280), (162, 2558)):
          found = cut.tiles({"layout": layout, "cameras": cameras, "width": width, "height": height, "corner": "top-left", "inset": 33})
          self.assertTrue(all(v % 2 == 0 for t in found for v in t[1:]), found)
          self.assertTrue(all(t[1] >= 0 and t[2] >= 0 and t[1] + t[3] <= width and t[2] + t[4] <= height for t in found), found)
          if layout != "single":
            self.assertEqual([t[0] for t in found], cameras)
          if layout in ("side", "stack", "grid"):
            self.assertEqual(sum(t[3] * t[4] for t in found), width * height)


@unittest.skipUnless(FFMPEG, "no complete ffmpeg")
class CutTest(unittest.TestCase):
  """A drive of two whole minutes and 12 seconds."""

  @classmethod
  def setUpClass(cls):
    cls.folder = tempfile.mkdtemp()
    cls.filmed = Path(cls.folder) / "filmed"
    made.film(FFMPEG, cls.filmed / DRIVE, [60, 60, 12])
    made.film(FFMPEG, cls.filmed / QUIET_DRIVE, [12], sound=False, views=("road",))

  @classmethod
  def tearDownClass(cls):
    shutil.rmtree(cls.folder, ignore_errors=True)

  def setUp(self):
    self.root = Path(tempfile.mkdtemp(dir=self.folder))
    os.makedirs(self.root / "drives")
    for name in (DRIVE, QUIET_DRIVE):
      shutil.copytree(self.filmed / name, self.root / "drives" / name)
    self.media = media.Media(self.root)
    self.kitchen = cut.Kitchen(self.media, FFMPEG)
    self.cutter = cut.Cutter(self.media, self.kitchen)

  def cut(self, drive: str = DRIVE, **value) -> cut.Cut:
    return self.cutter.cut(drive, cut.whole_recipe({**SMALL, **value}))

  def played(self, one: cut.Cut) -> Path:
    """As a player gets it: the header, then every piece."""
    path = self.root / f"{one.version}.mp4"
    path.write_bytes(self.cutter.init(one) + b"".join(self.cutter.fragment(one, n) for n in range(len(one.pieces))))
    return path

  def saved(self, one: cut.Cut) -> Path:
    whole, path = self.cutter.whole(one), self.root / f"{one.version}-saved.mp4"
    path.write_bytes(b"".join(whole.read(0, whole.size)))
    self.assertEqual(path.stat().st_size, whole.size)
    return path


class TestCut(CutTest):
  def test_exactly_the_chosen_pictures_across_a_minute(self):
    """The recordings only have a keyframe every three quarters of a second. What is sent may not begin there."""
    one = self.cut(start=57.35, end=63.1)
    pictures = made.seen(FFMPEG, self.played(one))
    self.assertEqual(pictures, [("road", n) for n in range(1147, 1262)])
    self.assertAlmostEqual(one.length / media.CLOCK, 5.75, places=3)
    self.assertEqual(made.seen(FFMPEG, self.saved(one)), pictures)

  def test_what_was_left_out_is_not_in_it(self):
    one = self.cut(start=2, end=4.2, then=[[58.5, 61], [10.35, 11]])
    for video in (self.played(one), self.saved(one)):
      self.assertEqual(made.seen(FFMPEG, video), [("road", n) for n in (*range(40, 84), *range(207, 220), *range(1170, 1220))])
    self.assertAlmostEqual(one.length / media.CLOCK, 2.2 + 0.65 + 2.5, places=3)
    said = self.cutter.state(one)
    for (a, b), (c, d) in zip([[said["start"], said["end"]], *said["then"]], [[2, 4.2], [10.35, 11], [58.5, 61]]):  # noqa: B905 - Python 3.8
      self.assertAlmostEqual(a, c, places=2)
      self.assertAlmostEqual(b, d, places=2)
    at = 0.0
    for _, begin, starts, length, _ in one.minutes:  # each second of the drive has its place in the video, and the other way round
      self.assertAlmostEqual(starts, at, places=4)
      self.assertTrue(any(a - 0.06 <= begin < b for a, b in ((2, 4.2), (10.35, 11), (58.5, 61))))
      at += length
    self.assertEqual([m[0] for m in one.minutes], [0, 0, 0, 1])
    self.assertEqual([m[:2] for m in self.cutter.stream(one)["minutes"]], [m[:2] for m in one.minutes])
    with self.assertRaisesRegex(store.Refused, "no video from these cameras"):
      self.cut(start=500, end=501, then=[[510, 511]])
    self.assertEqual(len(self.cut(start=2, end=4, then=[[500, 501]]).minutes), 1)

  def test_the_sound_goes_on_where_something_was_left_out(self):
    one = self.cut(start=2, end=4.2, then=[[10.35, 11], [20.01, 22.3], [58.5, 61]])
    due, silence, packets = None, media.silence(one.asc), 0
    for n in range(len(one.pieces)):
      sound, at = one.sound(n)
      minute, _, _, _, begins, _ = one.pieces[n]
      self.assertLess(abs(at / 16000 - begins / media.CLOCK), 0.1)
      about = one.about[one.within[n]]
      if due is not None and (one.within[n] in one.joins or one.within[n] == one.within[n - 1]):  # no gap and no overlap, or players wait or stumble
        self.assertLessEqual(abs(at - due), 2, n)  # each minute of a recording has its own rhythm, and there it was like that before
      for duration, content in sound:
        self.assertLessEqual(abs(duration - 1024), 2)
        t = 60 * minute + at / 16000 - (about[0] + one.shifts[one.within[n]]) / media.CLOCK  # in the drive
        inside = [(a, b) for a, b in cut.parts_of(one.recipe) if t >= a - 0.001 and t + 2048 / 16000 <= b + 0.001]
        last = t > 61 - 0.128
        if not inside and not last:  # a packet that reaches into what was left out
          self.assertEqual(content, silence, t)
        packets += content != silence
        at += duration
      due = at
    self.assertGreater(packets, 95)
    self.played(one)  # so that all of it is made
    loud = made.loudness(FFMPEG, self.saved(one), 0.25)
    self.assertGreater(sorted(loud)[len(loud) // 3], 0.05)
    whole = self.cut(start=2, end=4, then=[[10, 11]], muted=[[1, 5], [9, 12]])
    self.assertEqual((whole.asc, self.cut(start=2, end=4, then=[[10, 11]], muted=[[1, 11]]).asc), (b"", b""))
    self.assertTrue(self.cut(start=2, end=4, then=[[10, 11]], muted=[[1, 5]]).asc)

  def test_a_single_picture_and_the_whole_drive(self):
    self.assertEqual(made.seen(FFMPEG, self.played(self.cut(start=10, end=10.05))), [("road", 200)])
    whole = self.cut()
    self.assertAlmostEqual(whole.length / media.CLOCK, 132, places=2)
    self.assertEqual(sum(b - a for _, a, b, *_ in whole.pieces), 2640)
    ends = [(at, at + length) for *_, at, length in whole.pieces]
    self.assertTrue(all(a[1] == b[0] for a, b in zip(ends, ends[1:])))  # noqa: B905, RUF007 - Python 3.8
    late = self.cut(start=125)
    self.assertEqual(made.seen(FFMPEG, self.played(late)), [("road", n) for n in range(2500, 2640)])

  def test_cameras_and_where_they_are(self):
    one = self.cut(layout="side", cameras=["cabin", "wide"], width=640, height=200, start=30, end=32)
    video = self.played(one)
    self.assertEqual(made.seen(FFMPEG, video, (0, 0, 320, 200)), [("cabin", n) for n in range(600, 640)])
    self.assertEqual(made.seen(FFMPEG, video, (320, 0, 320, 200)), [("wide", n) for n in range(600, 640)])
    inset = self.cut(layout="pip", cameras=["road", "cabin"], width=640, height=400, corner="top-left", inset=40, start=30, end=31)
    video, box = self.played(inset), cut.tiles(inset.pictures)[1][1:]
    self.assertEqual(made.seen(FFMPEG, video, box), [("cabin", n) for n in range(600, 620)])
    self.assertEqual({camera for camera, _ in made.seen(FFMPEG, video, (320, 200, 320, 200))}, {"road"})
    stacked = self.cut(layout="stack", cameras=["road", "wide", "cabin"], width=320, height=600, start=61, end=62)
    video = self.played(stacked)
    self.assertEqual([made.seen(FFMPEG, video, (0, 200 * i, 320, 200))[3] for i in range(3)], [("road", 1223), ("wide", 1223), ("cabin", 1223)])

  def test_a_camera_that_is_not_there(self):
    shutil.rmtree(self.root / "drives" / DRIVE / "view" / "1")
    one = self.cut(layout="side", cameras=["road", "cabin"], width=640, height=200, start=58, end=62)
    self.assertEqual((one.cameras, one.lacking), (["road", "cabin"], []))
    video = self.played(one)
    self.assertEqual([camera for camera, _ in made.seen(FFMPEG, video, (320, 0, 320, 200))], ["cabin"] * 40 + [None] * 40)
    self.assertEqual(made.seen(FFMPEG, video, (0, 0, 320, 200)), [("road", n) for n in range(1160, 1240)])
    alone = self.cut(layout="side", cameras=["road", "cabin"], width=640, height=200, start=70, end=71)
    self.assertEqual((alone.cameras, alone.lacking, alone.pictures["layout"]), (["road"], ["cabin"], "single"))
    with self.assertRaisesRegex(store.Refused, "no video from these cameras"):
      self.cut(cameras=["cabin"], start=70, end=71)

  def test_sound(self):
    video = self.played(self.cut(start=58, end=62))
    self.assertTrue(all(v > 0.05 for v in made.loudness(FFMPEG, video)[1:-1]), made.loudness(FFMPEG, video))
    for silent in ({"sound": False}, {"muted": [[50, 70]]}):
      one = self.cut(start=58, end=62, **silent)
      self.assertEqual(self.cutter.stream(one)["sound"], "")
      self.assertEqual(made.tracks(self.played(one).read_bytes()), ["vide"])
      self.assertEqual(made.tracks(self.saved(one).read_bytes()), ["vide"])
    self.assertEqual(made.tracks(self.saved(self.cut(start=58, end=62)).read_bytes()), ["vide", "soun"])

  def test_muted_parts_are_not_in_the_file(self):
    one = self.cut(start=57, end=63, muted=[[59, 61]])
    begin = one.sound(0)[1] / 16000  # the sound can start a packet after the picture
    self.assertLess(begin, 0.13)
    for video in (self.played(one), self.saved(one)):
      loud = made.loudness(FFMPEG, video, 0.05)
      for i, v in enumerate(loud[4:-4], 4):
        a, b = 57 + begin + 0.05 * i, 57 + begin + 0.05 * (i + 1)
        if a >= 59 and b <= 61:
          self.assertLess(v, 0.001, (a, loud))
        elif b < 58.8 or a > 61.2:
          self.assertGreater(v, 0.05, (a, loud))
    kept = 0
    for n in range(len(one.pieces)):  # a packet holds 2048 samples from its time on
      packets, at = one.sound(n)
      for duration, content in packets:
        if 59 - 0.128 < 57 + at / 16000 < 61 - 0.0001:
          self.assertEqual(content, media.silence(one.asc))
        kept += content != media.silence(one.asc)
        at += duration
    self.assertGreater(kept, 55)

  def test_a_drive_without_sound(self):
    one = self.cut(QUIET_DRIVE, start=1, end=3)
    state = self.cutter.state(one)
    self.assertEqual((state["sound"], state["hasSound"]), (False, False))
    self.assertEqual(made.tracks(self.played(one).read_bytes()), ["vide"])

  def test_every_kind_of_format(self):
    for value in ({"fps": 10}, {"fps": 5}, {"codec": "hevc"}, {"kbps": 400}, {"fit": "fit", "width": 300, "height": 300},
                  {"fit": "fill", "width": 300, "height": 300}):
      with self.subTest(value):
        one = self.cut(start=58.5, end=61, **value)
        video, step = self.played(one), 20 // value.get("fps", 20)
        head = self.cutter.header(one)
        self.assertEqual((head["width"], head["height"]), (one.pictures["width"], one.pictures["height"]))
        self.assertTrue(head["codec"].startswith("hvc1" if value.get("codec") else "avc1"))
        self.assertAlmostEqual(sum(sum(one.due(n)) for n in range(len(one.pieces))) / media.CLOCK, 2.5, places=3)
        if "fit" not in value:
          self.assertEqual([n for _, n in made.seen(FFMPEG, video)], [*range(1170, 1200, step), *range(1200, 1220, step)])
        elif value["fit"] == "fit":
          self.assertEqual({c for c, _ in made.seen(FFMPEG, video, (0, 0, 300, 50))}, {None})
          self.assertEqual({c for c, _ in made.seen(FFMPEG, video, (0, 58, 300, 184))}, {"road"})
        else:
          self.assertEqual({c for c, _ in made.seen(FFMPEG, video, (0, 0, 300, 300))}, {"road"})

  def test_moving_an_end_makes_only_what_is_new(self):
    self.played(self.cut(start=20, end=40))
    before = self.cutter.made
    one = self.cut(start=20, end=41.4, muted=[[20, 22]])
    self.played(one)
    self.assertEqual(self.cutter.made - before, 1)

  def test_how_far_it_is(self):
    one = self.cut(start=20, end=40, sound=False)
    self.assertEqual({k: self.cutter.state(one)[k] for k in ("made", "of", "measured", "sound", "hasSound")},
                     {"made": 0, "of": 8, "measured": False, "sound": False, "hasSound": True})
    with self.assertRaises(store.Refused) as e:
      self.cutter.whole(one)
    self.assertEqual((e.exception.status, e.exception.extra), (409, {"preparing": 8, "of": 8}))
    waiting = threading.Event()
    for _ in range(300):
      if self.cutter.state(one, make=True)["made"] == 8:
        break
      waiting.wait(0.1)
    state = self.cutter.state(one)
    self.assertEqual((state["made"], state["measured"]), (8, True))
    self.assertAlmostEqual(self.cutter.whole(one).size, state["size"], delta=state["size"] / 4)

  def test_a_still_is_the_picture_of_the_video(self):
    one = self.cut(layout="side", cameras=["road", "wide"], width=640, height=200, start=58, end=62)
    still = self.cutter.still(one, 2.5, 640)
    self.assertEqual(made.seen(FFMPEG, still, (0, 0, 320, 200)), [("road", 1210)])
    self.assertEqual(made.seen(FFMPEG, still, (320, 0, 320, 200)), [("wide", 1210)])

  def test_what_goes_wrong_is_said_and_can_be_tried_again(self):
    one = self.cut(start=20, end=22)
    right, self.kitchen.ffmpeg = self.kitchen.ffmpeg, str(self.root / "nothing")
    with self.assertRaisesRegex(store.Refused, "couldn't be made"):
      self.cutter.fragment(one, 0)
    self.kitchen.ffmpeg = right
    self.assertGreater(len(self.cutter.fragment(one, 0)), 1000)
    self.assertEqual(list((self.root / "encoding").iterdir()), [])

  def test_a_camera_that_cannot_be_read_is_not_black(self):
    """Newer versions of ffmpeg make a video of the other cameras then, or a black one."""
    take = self.kitchen.take

    def unreadable(drive, minute, source, a, b, target):
      told = take(drive, minute, source, a, b, target)
      if source.startswith("wide"):
        target.write_bytes(made.h264(80).replace(made.START + made.PPS, b""))
      return told
    self.kitchen.take = unreadable
    for cameras in (["wide"], ["road", "wide"]):
      with self.assertRaisesRegex(store.Refused, "couldn't be made"):
        self.cutter.fragment(self.cut(layout="side", cameras=cameras, width=640, height=200, start=20, end=22), 0)
    self.assertGreater(len(self.cutter.fragment(self.cut(start=20, end=22), 0)), 1000)

  def test_two_at_once_make_it_once(self):
    one, ran, run = self.cut(start=20, end=22), [], self.kitchen.run
    self.cutter.header(one)
    self.kitchen.run = lambda *what: (ran.append(1), run(*what))
    threads = [threading.Thread(target=self.cutter.fragment, args=(one, 0)) for _ in range(6)]
    for t in threads:
      t.start()
    for t in threads:
      t.join()
    self.assertEqual(len(ran), 1)

  def test_who_waits_comes_first(self):
    order, gate, kitchen = [], threading.Event(), cut.Kitchen(self.media, FFMPEG, lambda: 1)

    def job(name: str, level: int, wait: bool = False):
      def make():
        order.append(name)
        if wait:
          gate.wait(10)
      kitchen.once(self.root / name, level, make)
    threads = []
    for i, (name, level) in enumerate((("first", 2), ("later", cut.LATER), ("soon", cut.SOON), ("now", cut.NOW))):
      threads.append(threading.Thread(target=job, args=(name, level, name == "first")))
      threads[-1].start()
      while len(kitchen.waiting) < i or (not i and not order):
        threading.Event().wait(0.01)
    gate.set()
    for t in threads:
      t.join()
    self.assertEqual(order, ["first", "now", "soon", "later"])

  def test_room(self):
    one = self.cut(start=20, end=40)
    for n in range(len(one.pieces)):
      self.cutter.fragment(one, n)
      os.utime(self.cutter.place(one, n), (1000 + n, 1000 + n))
    sizes = [self.cutter.place(one, n).stat().st_size for n in range(len(one.pieces))]
    cut.trim(self.media.cache, sum(sizes[-3:]))
    self.assertEqual([self.cutter.place(one, n).is_file() for n in range(len(one.pieces))], [False] * 5 + [True] * 3)


@unittest.skipUnless(FFMPEG, "no complete ffmpeg")
class TestFromTheOriginals(unittest.TestCase):
  def test_a_large_picture_is_made_from_the_original(self):
    with tempfile.TemporaryDirectory(**({"ignore_cleanup_errors": True} if sys.version_info >= (3, 10) else {})) as folder:
      root = Path(folder)
      made.film(FFMPEG, root / "drives" / DRIVE, [6], views=("wide",), originals=("wide",))
      videos = media.Media(root)
      kitchen = cut.Kitchen(videos, FFMPEG)
      self.assertEqual([cut.recording(kitchen.media, DRIVE, 0, "wide", w) for w in (320, 640, 1280, 1920)], ["wide-sd", "wide-sd", "wide-hd", "wide-original"])
      cutter = cut.Cutter(videos, kitchen)
      one = cutter.cut(DRIVE, cut.whole_recipe({"cameras": ["wide"], "width": 1600, "height": 1000, "start": 1.8, "end": 2.6}))
      path = root / "it.mp4"
      path.write_bytes(cutter.init(one) + cutter.fragment(one, 0))
      self.assertEqual(made.seen(FFMPEG, path), [("wide", n) for n in range(36, 52)])


@unittest.skipUnless(FFMPEG, "no complete ffmpeg")
class TestCopies(unittest.TestCase):
  """What is there already isn't made again. The copies are smaller here than the real ones, but made in the same way."""
  HD, PIP = {"width": 480, "height": 300, "quality": 24}, {"width": 480, "height": 300, "layout": "pip", "cameras": ["road", "cabin"]}

  @classmethod
  def setUpClass(cls):
    folder = tempfile.TemporaryDirectory()
    cls.addClassCleanup(folder.cleanup)
    for patch in (mock.patch.dict(cut.COPIES, {"hd": (480, 25), "sd": (352, 26)}), mock.patch.object(cut, "SHAPE", (480, 300))):
      patch.start()
      cls.addClassCleanup(patch.stop)
    cls.filmed = Path(folder.name)
    made.film(FFMPEG, cls.filmed / DRIVE, [60, 9], originals=("wide",), copies={name: cut.copy_options(name) for name in cut.COPIES})
    made.film(FFMPEG, cls.filmed / QUIET_DRIVE, [12])  # by another program

  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.root = Path(folder.name)
    shutil.copytree(self.filmed, self.root / "drives")
    self.media = media.Media(self.root)
    self.kitchen = cut.Kitchen(self.media, FFMPEG)
    self.cutter = cut.Cutter(self.media, self.kitchen)
    self.ran: list = []
    run = self.kitchen.run
    self.kitchen.run = lambda arguments, folder: (self.ran.append(arguments), run(arguments, folder))[1]

  def cut(self, drive: str = DRIVE, **value) -> cut.Cut:
    return self.cutter.cut(drive, cut.whole_recipe(value))

  def played(self, one: cut.Cut) -> list:
    path = self.root / "played.mp4"
    path.write_bytes(self.cutter.init(one) + b"".join(self.cutter.fragment(one, n) for n in range(len(one.pieces))))
    whole = self.cutter.whole(one)
    self.assertEqual(made.seen(FFMPEG, path), made.seen(FFMPEG, self.file(b"".join(whole.read(0, whole.size)))))
    return made.seen(FFMPEG, path)

  def file(self, data: bytes) -> Path:
    path = self.root / "file.mp4"
    path.write_bytes(data)
    return path

  def test_pictures_of_a_copy_stay_as_they_are(self):
    one = self.cut(**self.HD, start=50.5, end=64)
    self.assertEqual(self.played(one), [("road", n) for n in range(1010, 1280)])
    self.assertEqual(len(self.ran), 2)  # to try whether it fits, and the ten pictures up to the first keyframe
    self.assertIn("10", self.ran[1][self.ran[1].index("-frames:v") + 1])
    n, (minute, a, b, *_) = next((n, p) for n, p in enumerate(one.pieces) if p[0] == 0 and p[1] == 1080)
    index = self.media.playable(DRIVE, minute, "road-hd")
    self.assertEqual(cut.read_piece(self.cutter.place(one, n))[1], b"".join(self.media.content(DRIVE, minute, "road-hd", index, a, b)))

  def test_nothing_before_the_start_is_in_it(self):
    one = self.cut(**self.HD, start=50.5, end=52, sound=False)
    about, content = cut.read_piece(self.cutter.make(one, 0))
    self.assertEqual((len(about["sizes"]), about["keys"][0], sum(about["sizes"])), (30, 0, len(content)))
    self.assertEqual(self.played(one)[0], ("road", 1010))

  def test_parts_of_a_drive_take_hardly_any_work(self):
    one = self.cut(**self.HD, start=3, end=9.5, then=[[20, 31], [40.2, 62]])
    self.assertEqual(self.played(one), [("road", n) for n in [*range(60, 190), *range(400, 620), *range(804, 1240)]])
    self.assertLessEqual(len(self.ran), 3)

  def test_formats_that_a_copy_fits_share_their_pieces(self):
    one, other = (self.cut(**{**self.HD, "quality": q}, start=3, end=20, sound=False) for q in (24, 20))
    small = self.cut(**{**self.HD, "quality": 30})
    self.assertEqual(self.cutter.place(one, 2), self.cutter.place(other, 2))
    self.assertEqual(small.head, {})  # who wants a small file gets one
    for value in ({"kbps": 500}, {"fps": 10}, {"codec": "hevc"}, {"height": 270}, {"cameras": ["road", "cabin"], "layout": "side"}):
      self.assertEqual(self.cut(**{**self.HD, **value}).head, {}, value)
    state = self.cutter.state(one)
    self.assertTrue(state["measured"])
    self.played(one)
    self.assertAlmostEqual(self.cutter.whole(one).size, state["size"], delta=state["size"] / 4)

  def test_what_is_only_copied_does_not_wait_for_what_is_encoded(self):
    one, other = self.cut(**self.HD, start=50.5, end=64), self.cut(**self.PIP, start=50, end=59)
    self.kitchen.at_once, self.kitchen.running = lambda: 1, 1  # a large piece is being made all the time
    began = time.monotonic()
    self.assertEqual(len(self.played(one)), 270)
    self.assertLess(time.monotonic() - began, 8)
    self.assertEqual((self.kitchen.running, self.kitchen.waiting), (1, []))
    late = threading.Thread(target=self.cutter.make, args=(other, 0), daemon=True)  # and this one has to wait for its turn
    late.start()
    late.join(1.5)
    self.assertTrue(late.is_alive())
    with self.kitchen.changed:
      self.kitchen.running = 0
      self.kitchen.changed.notify_all()
    late.join(30)
    self.assertFalse(late.is_alive())

  def test_copies_from_another_program_are_not_mixed_with_what_is_made_here(self):
    one = self.cut(QUIET_DRIVE, **self.HD, start=1.5, end=6)
    self.assertEqual((one.head, len(self.ran)), ({}, 1))
    self.assertEqual(self.played(one), [("road", n) for n in range(30, 120)])
    self.assertEqual(self.cut(QUIET_DRIVE, **self.HD, start=2.5, end=6).head, {})

  def test_a_minute_whose_copy_is_not_made_yet(self):
    shutil.rmtree(self.root / "drives" / DRIVE / "view" / "1")
    one = self.cut(**self.HD, cameras=["wide"], start=55, end=63)
    self.assertEqual(sorted(one.made_of), ["wide-hd", "wide-original"])
    self.assertEqual(self.played(one), [("wide", n) for n in range(1100, 1260)])

  def test_an_arrangement_can_be_watched_before_it_is_made(self):
    one = self.cut(**self.PIP, start=50.5, end=64, muted=[[52, 53]])
    state = self.cutter.state(one)
    self.assertEqual([t["view"] for t in state["tracks"]], ["road", "cabin"])
    self.assertEqual((state["tracks"][0]["at"], state["made"]), ([0, 0, 1, 1], 0))
    x, y, width, _ = state["tracks"][1]["at"]
    self.assertTrue(x > 0.6 and y > 0.6 and 0.2 < width < 0.3)
    road, cabin = (self.cutter.track(one, c) for c in ("road", "cabin"))
    self.assertEqual((road.length, cabin.length), (one.length, one.length))
    self.assertEqual((bool(road.asc), bool(cabin.asc)), (True, False))
    self.assertEqual((cabin.pictures["width"], road.recipe["muted"]), (352, [[52, 53]]))
    self.assertEqual(self.played(road), [("road", n) for n in range(1010, 1280)])
    self.assertEqual(self.played(cabin), [("cabin", n) for n in range(1010, 1280)])
    self.assertEqual(self.cutter.state(one)["made"], 0)  # nothing of the arrangement itself had to be made for that
    self.played(one)
    self.assertEqual(self.cutter.state(one)["tracks"], [])
    with self.assertRaises(store.Refused):
      self.cutter.track(one, "wide")

  def test_an_arrangement_that_lacks_something_has_to_be_made(self):
    self.assertEqual(self.cutter.tracks(self.cut(**self.HD)), [])
    for name in ("cabin.hd.h264", "cabin.sd.h264"):
      (self.root / "drives" / DRIVE / "view" / "1" / name).unlink()
    self.assertEqual(self.cutter.tracks(self.cut(**self.PIP, start=50, end=64)), [])
    self.assertEqual(len(self.cutter.tracks(self.cut(**self.PIP, start=50, end=59))), 2)

  def test_what_a_format_cuts_off(self):
    self.assertFalse(cut.hides(cut.recipe(self.PIP)))
    stacked = cut.recipe({"layout": "stack", "cameras": ["road", "cabin"], "width": 360, "height": 640})
    self.assertTrue(cut.hides(stacked))
    self.assertFalse(cut.hides({**stacked, "fit": "fit"}))


@unittest.skipUnless(FFMPEG and hasattr(cut.socket, "AF_UNIX"), "no ffmpeg or no such sockets")
class TestFarKitchen(CutTest):
  def test_another_process_makes_it(self):
    path = self.root / cut.SOCKET
    far = cut.Cutter(self.media, cut.Far(self.media, path))
    value = cut.whole_recipe({**SMALL, "start": 58, "end": 62})
    with self.assertRaises(store.Refused) as e:
      far.fragment(far.cut(DRIVE, value), 0)
    self.assertEqual(e.exception.status, 500)
    offer = cut.serve(self.kitchen, path)
    threading.Thread(target=offer.serve_forever, daemon=True).start()
    self.addCleanup(offer.server_close)
    self.addCleanup(offer.shutdown)
    one = far.cut(DRIVE, value)
    video = self.root / "far.mp4"
    video.write_bytes(far.init(one) + b"".join(far.fragment(one, n) for n in range(len(one.pieces))))
    self.assertEqual(made.seen(FFMPEG, video), [("road", n) for n in range(1160, 1240)])
    self.assertGreater(far.still(one, 1).stat().st_size, 500)
    with self.assertRaises(store.Refused) as e:
      far.kitchen.ask("piece", 0, drive="../../etc", pictures=one.pictures, minute=0, a=0, b=60, there="r")
    self.assertEqual(e.exception.status, 400)

  def test_it_also_joins_copies(self):
    with mock.patch.dict(cut.COPIES, {"hd": (480, 25), "sd": (352, 26)}), mock.patch.object(cut, "SHAPE", (480, 300)):
      shutil.rmtree(self.root / "drives" / QUIET_DRIVE)
      made.film(FFMPEG, self.root / "drives" / QUIET_DRIVE, [12], copies={name: cut.copy_options(name) for name in cut.COPIES}, views=("road",))
      path = self.root / cut.SOCKET
      far, value = cut.Cutter(self.media, cut.Far(self.media, path)), cut.whole_recipe({"width": 480, "height": 300, "start": 1.5, "end": 9})
      self.assertEqual(far.cut(QUIET_DRIVE, value).head, {})  # nobody can try whether it fits
      far._cuts.clear()
      offer = cut.serve(self.kitchen, path)
      threading.Thread(target=offer.serve_forever, daemon=True).start()
      self.addCleanup(offer.server_close)
      self.addCleanup(offer.shutdown)
      one = far.cut(QUIET_DRIVE, value)
      self.assertTrue(one.head)
      video = self.root / "far.mp4"
      video.write_bytes(far.init(one) + b"".join(far.fragment(one, n) for n in range(len(one.pieces))))
      self.assertEqual(made.seen(FFMPEG, video), [("road", n) for n in range(30, 180)])
      for wrong in ({"source": "../x"}, {"drive": "x"}, {"pictures": {**one.pictures, "copy": "../../etc"}}):
        with self.assertRaises(store.Refused) as e:
          far.kitchen.ask("match", 0, **{"drive": QUIET_DRIVE, "pictures": one.pictures, "minute": 0, "source": "road-hd", **wrong})
        self.assertEqual(e.exception.status, 400)


del CutTest  # only what is built on it has tests
if __name__ == "__main__":
  unittest.main()
