"""The engineering projects of the Hardware page: that what is written there by hand holds together, and that a changed document is noticed."""

import json
import subprocess
import unittest
from unittest import mock

from openpilot.tools.whiskers.pipeline.ops import hardware

DATA = json.loads(hardware.FILE.read_text(encoding="utf-8"))


def total(*parts, of="expected"):
  return round(sum((line[of] or 0) * line["qty"] for p in parts for line in DATA["parts"][p]["lines"]))


class TestHardware(unittest.TestCase):
  def test_sums_are_those_of_the_documents(self):
    for parts, low, expected, high in ((["case"], 35, 35, 35), (["jetson"], 438, 455, 589), (["c1"], 52, 57, 146), (["full"], 4868, 5791, 8739),
                                       (["fenders"], 1228, 1278, 1540), (["board"], 262, 430, 987)):  # fmt: skip
      self.assertEqual([total(*parts, of=k) for k in ("low", "expected", "high")], [low, expected, high], parts)
    # each step of the cheap cameras with those before it, the Jetson and a bought disk
    self.assertEqual([total("jetson", "disk", *c) for c in (["c1"], ["c1", "c3"], ["c1", "c3", "c4"])], [602, 716, 1131])

  def test_everything_that_is_named_is_there(self):
    parts, projects, sources = DATA["parts"], {p["id"] for p in DATA["projects"]}, DATA["sources"]
    for name, p in parts.items():
      self.assertIn(p["project"], projects, name)
      for other in [x for need in p.get("needs", []) for x in need.split("|")] + p.get("instead", []):
        self.assertIn(other, parts, name)
      for line in p["lines"]:
        self.assertTrue(line["low"] is None or line["low"] <= line["expected"] <= line["high"], line["item"])
        self.assertTrue(line.get("link", "https://").startswith("https://"), line["item"])
    for p in DATA["projects"]:
      self.assertTrue(p["sources"] and set(p["sources"]) <= set(sources) and {*p["parts"], *p["more"]} <= set(parts), p["id"])
      for t in p["tables"]:
        self.assertEqual({len(r) for r in t["rows"]}, {len(t["head"])}, f"{p['id']}: {t['title']}")
        self.assertLess(t.get("pick", 0), len(t["rows"]))
    self.assertEqual({p for _, chosen in DATA["sets"] for p in chosen} | {DATA["next"]["part"]} <= set(parts), True)
    self.assertLessEqual({t[2] for some in DATA["free"].values() for t in some}, projects)
    for c in DATA["coverage"].values():
      self.assertEqual(({len(r) for r in c["seen"]}, len(c["seen"])), ({60}, 60))

  def test_a_changed_document_is_noticed(self):
    blobs = {f"refs/remotes/origin/{s['branch']}:{s['path']}": s["blob"] for s in DATA["sources"].values()}
    same = lambda *words: blobs[words[-1]] + "\n"  # noqa: E731
    self.assertEqual(hardware.newer(same), [])
    gone = mock.Mock(side_effect=subprocess.CalledProcessError(1, "git"))
    self.assertEqual(hardware.newer(lambda *words: gone() if "COMPUTE" in words[-1] else same(*words)), [])  # its branch is gone: nothing is claimed
    self.assertEqual(hardware.newer(lambda *words: "f" * 40 if "COMPUTE" in words[-1] else same(*words)), ["compute"])

  def test_listing(self):
    with mock.patch.object(hardware, "read_json", side_effect=[{"parts": {}}, {"documents": ["aeb"]}]):
      self.assertEqual(hardware.listing(), {"parts": {}, "newer": ["aeb"]})
    with mock.patch.object(hardware, "read_json", side_effect=[{"parts": {}}, {}]):
      self.assertEqual(hardware.listing()["newer"], [])


if __name__ == "__main__":
  unittest.main()
