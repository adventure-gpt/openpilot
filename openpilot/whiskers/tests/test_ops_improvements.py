"""The Improvements page's list and clips, with made-up ones."""

import json
import tempfile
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
  clips = [shape | {"kind": "REAL DRIVE", "role": "You", "src": CLIP}, shape | {"kind": "SIM", "role": "Before", "version": "in your car now", "src": OTHER},
           shape | {"kind": "SIM", "role": "After", "version": "next version", "src": CLIP}]  # fmt: skip
  gone = shape | {"kind": "SIM", "role": "Gone", "src": "gone-1-1-0123456789.mp4"}
  text = {"what": "It stopped at a corner.", "result": "0 mph before, 6 now.", "proof": "On a recorded drive."}
  screen = {k: v for k, v in shape.items() if k != "seconds"} | {"kind": "SCREEN", "role": "New"}
  corner = [{"title": "The same corner", "clips": [*clips, gone]}, {"title": "The screen", "clips": [screen]}]
  items = [
    text | {"id": "a", "title": "No stop for nothing", "status": "next", "topic": "stops", "short": "6 mph, not 0.", "groups": corner},
    text | {"id": "c", "title": "In the car", "status": "car", "topic": "screens", "short": "New.", "switch": "Starts off", "groups": []},
    text | {"id": "b", "title": "Nothing to see", "status": "testing", "topic": "night", "short": "Numbers.", "groups": [{"title": "Lost", "clips": [gone]}]},
  ]
  versions = [{"status": "car", "commit": "0123456ab", "text": "Not driven yet."}, {"status": "next", "commit": "123456abc", "text": "Waits."}]
  value = {"updated": 1798000000, "warning": "Be ready to brake.", "versions": versions, "items": items}
  (folder / "improvements.json").write_text(json.dumps(value), encoding="utf-8")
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
