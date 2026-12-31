"""The engineering projects of the Hardware page: that what is written there by hand holds together, and that a changed document is noticed."""

import json
import re
import subprocess
import unittest
from unittest import mock

from openpilot.tools.whiskers.pipeline.ops import hardware

DATA = json.loads(hardware.FILE.read_text(encoding="utf-8"))
COMPUTERS, SENSORS = (json.loads(hardware.MORE[k].read_text(encoding="utf-8")) for k in ("computers", "sensors"))
VERDICTS = {"first pick", "good", "possible", "only with others", "no"}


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

  def test_the_disk_holds_what_is_written(self):
    tables = {t["title"]: t["rows"] for t in next(p for p in DATA["projects"] if p["id"] == "storage")["tables"]}
    room = [int(r[1].strip("*").split()[0]) for r in tables["How the 1,000 GB are split"]]
    self.assertEqual((sum(room), room[-1]), (1000, 750))
    numbers = lambda text: [float(n) for n in re.findall(r"[\d.]+", text)]  # noqa: E731
    for (_, rate, hours, _), (_, speed, yearly, years) in zip(
      tables["What 750 GB of recordings hold"], tables["Speed and wear against what we need"][:3], strict=True
    ):
      for gb, h, mbs, tb, y in zip(numbers(rate), reversed(numbers(hours)), numbers(speed), numbers(yearly), reversed(numbers(years)), strict=True):
        self.assertAlmostEqual(750 / gb, h, delta=0.6)
        self.assertAlmostEqual(gb / 3.6, mbs, delta=0.5)
        self.assertAlmostEqual(gb * 1.25 * 365 / 1000, tb, delta=0.5)
        self.assertAlmostEqual(300 / (gb * 1.25 * 365 / 1000), y, delta=1)

  def test_computers(self):
    options = COMPUTERS["options"]
    self.assertGreater(len(options), 40)
    self.assertEqual(len({o["id"] for o in options}), len(options))
    self.assertEqual({o["tier"] for o in options}, {t["id"] for t in COMPUTERS["tiers"]})
    for o in options:
      with self.subTest(o["id"]):
        self.assertIn(o["verdict"], VERDICTS)
        self.assertTrue(o["name"] and o["why"] and o["model"]["text"] and o["available"])
        self.assertTrue(o["price"] is None or (o["price"] == sorted(o["price"]) and o["price"][0] >= 0 and len(o["price"]) == 3))
        self.assertIn(o["model"]["kind"], ("measured", "estimate") if o["model"]["ms"] is not None else ("unknown", "cannot"))
        self.assertTrue((o.get("url") or "https://").startswith("https://"))
        self.assertTrue(all(isinstance(o.get(k) or [], list) for k in ("good", "bad", "unchecked")))
    by = {o["id"]: o for o in options}  # the page's two places for a price agree
    prices = {p: [total(p, of=k) for k in ("low", "expected", "high")] for p in ("jetson", "sealed")}
    self.assertEqual((by["orinnano"]["price"], by["orinnano"]["verdict"]), (prices["jetson"], "first pick"))
    self.assertEqual([by["j3011s"]["price"][0], by["j3011s"]["price"][1], by["j3011i"]["price"][2]], prices["sealed"])
    self.assertTrue(COMPUTERS["weather"] and COMPUTERS["unchecked"])

  def test_sensors(self):
    grades, projects = {"good", "fair", "poor", "blind", "unknown", "none"}, {p["id"]: p for p in DATA["projects"]}
    for s in SENSORS["sensors"]:
      self.assertIn(s["verdict"], VERDICTS)
      self.assertTrue(s["price"] is None or (s["price"] == sorted(s["price"]) and len(s["price"]) == 3), s["id"])
      self.assertTrue(s["name"] and s["why"] and s["url"].startswith("https://"), s["id"])
    for p in SENSORS["performance"]:
      self.assertLessEqual({c["id"] for c in SENSORS["conditions"]}, set(p))
      self.assertTrue(all(p[c["id"]]["grade"] in grades and p[c["id"]]["why"] for c in SENSORS["conditions"]), p["sensor"])
    rows = {m["project"]: m for m in SENSORS["matrix"]} | {n: p["conditions"] for n, p in projects.items() if "conditions" in p}
    self.assertEqual(set(projects) - set(rows), {"plan"})  # that one is paper
    for name, row in rows.items():
      self.assertTrue(all(row[c]["grade"] in grades and row[c]["text"] for c in ("night", "rain", "snow", "fog", "heat", "power", "space", "order")), name)
    for p in SENSORS["projects"]:  # the sums are those of the document. Its cameras are the project that is here already
      if p["id"] != "weather-cameras":
        self.assertEqual([total(*projects[p["id"]]["parts"], of=k) for k in ("low", "expected", "high")], p["total"], p["id"])

  def test_the_two_scripts_share_no_name(self):  # the second one would not run at all, and the whole page stay empty
    top = re.compile(r"^(?:async )?(?:const|let|function|class) (\w+)", re.M)
    names = [set(top.findall(hardware.FILE.with_name(f).read_text(encoding="utf-8"))) for f in ("hardware.js", "ops.js")]
    self.assertTrue(names[0] and names[1])
    self.assertEqual(names[0] & names[1], set())

  def test_a_changed_document_is_noticed(self):
    blobs = {f"refs/remotes/origin/{s['branch']}:{s['path']}": s["blob"] for s in DATA["sources"].values()}
    same = lambda *words: blobs[words[-1]] + "\n"  # noqa: E731
    self.assertEqual(hardware.newer(same), [])
    gone = mock.Mock(side_effect=subprocess.CalledProcessError(1, "git"))
    self.assertEqual(hardware.newer(lambda *words: gone() if "COMPUTE.md" in words[-1] else same(*words)), [])  # its branch is gone: nothing is claimed
    self.assertEqual(hardware.newer(lambda *words: "f" * 40 if "COMPUTE.md" in words[-1] else same(*words)), ["compute"])

  def test_listing(self):
    with mock.patch.object(hardware, "read_json", side_effect=[{"parts": {}}, {"options": []}, {"sensors": []}, {"documents": ["aeb"]}]):
      self.assertEqual(hardware.listing(), {"parts": {}, "computers": {"options": []}, "sensors": {"sensors": []}, "newer": ["aeb"]})
    with mock.patch.object(hardware, "read_json", side_effect=[{"parts": {}}, {}, {}, {}]):
      self.assertEqual(hardware.listing()["newer"], [])


if __name__ == "__main__":
  unittest.main()
