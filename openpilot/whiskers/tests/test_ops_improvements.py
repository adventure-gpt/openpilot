"""The Improvements page's list and clips, with made-up ones."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from openpilot.tools.whiskers.pipeline.ops import improvements

CLIP, OTHER, POSTER, FILM = "a-1-1-0123456789.mp4", "a-1-2-0123456789.mp4", "a-1-1-abcdef0123.webp", bytes(range(200))


def made_up(folder: Path) -> Path:
  """Three improvements: one with clips, one in the car and one that has lost its clip."""
  (folder / "media").mkdir(parents=True)
  for name in (CLIP, OTHER, POSTER):
    (folder / "media" / name).write_bytes(FILM)
  shape = {"width": 640, "height": 400, "seconds": 9.5, "caption": "It <b>rolls</b> through.", "when": "Dec 29, drive 14, 2:12 to 2:27", "poster": POSTER}
  clips = [shape | {"kind": "REAL DRIVE", "role": "You", "src": CLIP}, shape | {"kind": "SIM", "role": "Before", "version": "0123456ab", "src": OTHER},
           shape | {"kind": "REAL DRIVE + SIM", "wide": True, "role": "After", "version": "123456abc", "src": CLIP}]  # fmt: skip
  gone = shape | {"kind": "SIM", "role": "Gone", "src": "gone-1-1-0123456789.mp4"}
  text = {"what": "It stopped at a corner.", "result": "0 mph before, 6 now.", "proof": "On a recorded drive."}
  screen = {k: v for k, v in shape.items() if k != "seconds"} | {"kind": "SCREEN", "role": "New"}
  sign = {"commits": ["123456abc"], "beware": "It may stop there.", "topic": "stops", "short": "6 mph, not 0."}
  corner = [{"title": "The same corner", "clips": [*clips, gone]}, {"title": "The screen", "clips": [screen]}]
  items = [
    text | sign | {"id": "a", "title": "No stop for nothing", "groups": corner},
    text | {"id": "c", "title": "In the car", "commits": ["0123456ab"], "topic": "screens", "short": "New.", "beware": "It waits for nobody.", "always": True,
            "switch": "WhiskersNew", "groups": []},
    text | {"id": "b", "title": "Nothing to see", "commits": ["abcdef012"], "topic": "night", "short": "Numbers.",
            "groups": [{"title": "Lost", "clips": [gone]}]},
  ]
  asked = [{"n": 3, "said": "It stopped for nothing.", "answer": "", "items": ["a"]},
           {"n": 0, "said": "Roads like this are fine.", "answer": "Kept as it is.", "items": []}]
  (folder / "improvements.json").write_text(json.dumps({"items": items, "asked": asked}), encoding="utf-8")
  now, some = time.time(), [{"commit": "123456abc", "at": 1798000000, "text": "Rolls through the corner"}]  # noqa: TID251 - the page says how old it is
  car, after = {"commit": "0123456ab", "at": now - 7200}, {"commit": "123456abc", "tests": None}
  later = {"name": "home8", "commit": "abcdef012", "tests": None, "said": "not ready", "changes": 1}
  later["undescribed"] = [{"commit": "abcdef012", "text": "It parks"}]
  state = {
    "at": now, "car": car | {"tests": {"state": "passed", "link": "https://x"}, "asked": now - 60, "trial": True, "drove": "fedcba987"},
    "next": after, "cloud": None,
    "status": {"a": "next", "c": "car", "b": "testing"},
    "builds": [after | {"name": "home7", "said": "", "changes": 1, "undescribed": []}, later], "comes": {"a": "home7"},
    "since": {"a": now - 600, "c": now - 7200, "b": now - 60}, "driven": ["c"],
    "goals": [{"id": "g", "title": "Drives by itself", "done": "in your car",
               "counts": {"driven": 1, "car": 0, "off": 0, "next": 1, "testing": 0, "none": 1},
               "pieces": [{"text": "Turns", "stage": "driven", "items": ["c"], "waits": False},
                          {"text": "Stops", "stage": "next", "items": ["a"], "waits": False},
                          {"text": "A camera", "stage": "none", "items": [], "waits": True}]}],
    "mismatch": ["The 3X has another one."], "undescribed": [], "overtaken": ["c"], "set": {"WhiskersNew": "on"},
    "switched": {"WhiskersNew": "off"}, "filmed": {"0123456ab": "car", "123456abc": "newer"}, "versions": [car | {"changes": some}],
    "branches": [{"name": "whiskerspilot-idea", "commit": "abcdef012", "at": int(now - 60), "tests": None, "changes": some}],
    "found": [{"what": "It nods at the end", "state": "open, longfix", "status": "open"}], "problems": [],
  }  # fmt: skip
  (folder / improvements.STATE).write_text(json.dumps(state), encoding="utf-8")
  return folder


class TestImprovements(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder = made_up(Path(folder.name) / "i")
    self.enterContext(mock.patch.object(improvements, "FOLDER", self.folder))

  def test_a_clip_that_is_gone_isnt_listed(self):
    items = improvements.listing()["items"]
    self.assertEqual([[c["role"] for g in i["groups"] for c in g["clips"]] for i in items], [["You", "Before", "After", "New"], [], []])

  def test_where_each_one_is_comes_from_the_state(self):
    got = improvements.listing()
    self.assertEqual([(i["status"], i["switched"]) for i in got["items"]], [("next", ""), ("car", "on"), ("testing", "")])
    self.assertEqual([c["beside"] for c in got["items"][0]["groups"][0]["clips"]], ["", "car", "newer"])
    (self.folder / improvements.STATE).unlink()  # nothing is known: then nothing is said to be in the car
    got = improvements.listing()
    self.assertEqual(([i["status"] for i in got["items"]], got["car"], got["versions"]), (["testing"] * 3, None, []))

  def test_without_a_folder_it_is_empty(self):
    with mock.patch.object(improvements, "FOLDER", self.folder / "nowhere"):
      self.assertEqual(improvements.listing()["items"], [])

  def test_parts_as_an_iphone_asks_for_them(self):
    size = len(FILM)
    for wanted, status, first, last in ((None, 200, 0, size), ("bytes=0-1", 206, 0, 2), ("bytes=150-", 206, 150, size), ("bytes=-20", 206, size - 20, size),
                                        ("bytes=10-9999", 206, 10, size), ("bytes=0-1,5-6", 200, 0, size), ("bytes=-", 200, 0, size)):  # fmt: skip
      with self.subTest(wanted):
        got, body, kind, more = improvements.media(CLIP, wanted)
        self.assertEqual((got, body, kind), (status, FILM[first:last], "video/mp4"))
        self.assertEqual(more.get("Content-Range"), f"bytes {first}-{last - 1}/{size}" if status == 206 else None)
    self.assertEqual(improvements.media(CLIP, f"bytes={size}-")[0], 416)

  def test_nothing_else_of_the_folder(self):
    (self.folder / "media" / "secret.txt").write_text("x")
    for name in ("../improvements.json", "secret.txt", "", "/etc/passwd", f"{CLIP}/..", f"..\\media\\{CLIP}", f"{CLIP}\n"):
      self.assertIsNone(improvements.media(name, None), name)


if __name__ == "__main__":
  unittest.main()
