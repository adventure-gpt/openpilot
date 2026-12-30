"""The outside cameras' plan: the scoring program is right where the answer is known, and the numbers in CAMERAS.md are its own."""
import csv
import re
import unittest
from pathlib import Path

import numpy as np

from openpilot.tools.whiskers import camera_layout as layout
from openpilot.tools.whiskers.camera_layout import FISHEYE, NARROW, NOSE, SIDE, TAIL, WIDE, Cam

DOCS = Path(__file__).parents[3] / "docs/whiskerspilot"


def point(x, y, z=0.8):
  return np.array([[x, y, z]], float)


class TestView(unittest.TestCase):
  def test_edges_of_the_picture(self):
    cam = Cam("test", 0, 0, 10, 0, 0, WIDE)  # high above the car, so nothing is in the way
    for degrees, inside in ((49, True), (51, False), (-49, True), (-51, False), (180, False)):
      a = np.radians(degrees)
      self.assertEqual(layout.sees(cam, point(20 * np.cos(a), 20 * np.sin(a), 10))[0], inside, degrees)

  def test_left_right_and_tilt(self):
    left = Cam("test", 0, 0, 10, 90, 0, NARROW)
    self.assertTrue(layout.sees(left, point(0, 20, 10))[0])
    self.assertFalse(layout.sees(left, point(0, -20, 10))[0])
    down = Cam("test", 0, 0, 10, 0, -45, NARROW)
    self.assertTrue(layout.sees(down, point(10, 0, 0))[0])
    self.assertFalse(layout.sees(down, point(10, 0, 20))[0])

  def test_fisheye_sees_a_little_behind_itself(self):
    cam = Cam("test", 0, 0, 10, 0, 0, FISHEYE)
    self.assertTrue(layout.sees(cam, point(-1, 20, 10))[0])
    self.assertFalse(layout.sees(cam, point(-5, 20, 10))[0])

  def test_the_car_hides_its_other_side(self):
    right = Cam("test", 0, -SIDE - 0.1, 0.6, 90, 0, FISHEYE)
    self.assertFalse(layout.sees(right, point(0, 3, 0.6))[0])
    self.assertTrue(layout.sees(Cam("test", 0, SIDE + 0.1, 0.6, 90, 0, FISHEYE), point(0, 3, 0.6))[0])

  def test_pixels_on_a_car_behind(self):
    # 1.8 m at 60 m is 1.72 degrees; a 60 degree lens has 29 pixels a degree in its center
    self.assertAlmostEqual(NARROW.px_per_deg, 29.0, delta=0.1)
    self.assertGreater(layout.reach(layout.REAR_GLASS[0], -1, 1, 45), 60)
    self.assertLess(layout.reach(layout.REAR_GLASS[0], -1, 1, 55), 60)

  def test_no_camera_is_inside_the_car(self):
    """It would see nothing, and the arrangement would look bad for no reason."""
    cams = layout.DEVICE + layout.ROOF + [c for block in layout.BLOCKS.values() for c in block]
    for cam in cams:
      for x0, x1, half, z0, z1 in layout.BODY:
        self.assertFalse(x0 <= cam.x <= x1 and abs(cam.y) <= half and z0 <= cam.z <= z1, cam.name)


class TestScores(unittest.TestCase):
  def test_left_and_right_are_the_same(self):
    for key, (_, cams) in layout.LAYOUTS.items():
      a, b = (layout.share(cams + layout.DEVICE, f"blind {side}") for side in "LR")
      self.assertAlmostEqual(a, b, delta=0.01, msg=key)

  def test_a_camera_more_is_never_worse(self):
    a, b = (layout.scores(layout.LAYOUTS[k][1]) for k in "GH")
    self.assertGreaterEqual(layout.total(b), layout.total(a))

  def test_nose_and_tail(self):
    self.assertEqual(layout.sticks_out(layout.GRILLE[0], NOSE, 1), 0.0)
    self.assertEqual(layout.sticks_out(layout.TRUNK[0], TAIL, -1), 0.0)
    self.assertEqual(layout.sticks_out(layout.TRUNK[0], NOSE, 1), 9.9)

  def test_recommendation(self):
    self.assertEqual(layout.best_share(["A", "B", "C", "E", "F", "G"], 300)["G"], 1.0)
    best = layout.search(5)[5][0][1]
    self.assertEqual(set(best), {"grille", "trunk", "mirror down", "rear glass"})


class TestDocument(unittest.TestCase):
  text = (DOCS / "CAMERAS.md").read_text(encoding="utf-8")

  def test_table_is_the_programs(self):
    for key, (_, cams) in layout.LAYOUTS.items():
      s = layout.scores(cams)
      out = ["never" if s[k] > 9 else f"{s[k]:.1f} m" for k in ("front_out_m", "rear_out_m")]
      shares = [f"{s[k]:.0%}" for k in ("ring", "ring2", "blind", "blind2", "near")]
      wanted = [str(len(cams)), *shares, f"{s['behind_m']:.0f} m", *out, f"{layout.total(s):.0f}"]
      row = re.search(rf"^\| \**{key}\** \|.*\|$", self.text, re.M)
      assert row is not None, key
      cells = [c.strip(" *") for c in row[0].strip("|").split("|")]
      self.assertEqual(cells[2:], wanted, key)

  def test_costs_are_the_parts_lists(self):
    sums: dict[str, list[float]] = {}
    with open(DOCS / "cameras/parts.csv", encoding="utf-8", newline="") as f:
      for r in csv.DictReader(f):
        prices = [float(r[k]) for k in ("low", "expected", "high")]
        self.assertEqual(prices, sorted(prices), r["item"])
        self.assertTrue(r["source"] or r["basis"].startswith("estimate"), r["item"])
        sums[r["step"]] = [a + int(r["qty"]) * b for a, b in zip(sums.get(r["step"], [0, 0, 0]), prices, strict=True)]
    both = [a + b for a, b in zip(sums["1"], sums["2"], strict=True)]
    for prices in (*sums.values(), both, [sum(x) for x in zip(*sums.values(), strict=True)]):
      self.assertRegex(self.text, r"\| " + r" \| ".join(rf"\**\${p:,.0f}\**" for p in prices) + r" \|")

  def test_cheap_way(self):
    """Its parts list, added up step by step, and its coverage are what the page says."""
    so_far = {}
    prices = [0.0, 0.0, 0.0]
    with open(DOCS / "cameras/parts-cheap.csv", encoding="utf-8", newline="") as f:
      for r in csv.DictReader(f):
        row = [float(r[k]) for k in ("low", "expected", "high")]
        self.assertEqual(row, sorted(row), r["item"])
        self.assertTrue(r["source"] or r["basis"].startswith("estimate"), r["item"])
        prices = [a + int(r["qty"]) * b for a, b in zip(prices, row, strict=True)]
        so_far[r["step"]] = prices
    for step, total in so_far.items():
      found = re.search(rf"^\| \**{step}\** \|.*\|$", self.text, re.M)
      assert found is not None, step
      cells = [c.strip(" *") for c in found[0].strip("|").split("|")]
      self.assertEqual(cells[-3:], [f"${p:,.0f}" for p in total], step)
    for key, (_, cams) in layout.CHEAP.items():
      s = layout.scores(cams)
      wanted = f"| {key} | " + " | ".join([*(f"{s[k]:.0%}" for k in ("blind", "blind2", "near")), f"{s['behind_m']:.0f} m", f"{layout.total(s):.0f}"]) + " |"
      self.assertIn(wanted, self.text)

  def test_comma_cameras(self):
    """The comparison with comma's own cameras has the program's numbers, and the USB rows are the cheap way's."""
    rows = {key: layout.scores(cams, device) for key, (_, cams, device) in layout.COMMA.items()}
    rows |= {key: layout.scores(layout.CHEAP[cheap][1]) for key, cheap in (("B, one", "C1"), ("C, three", "C3"), ("C, five", "C4"))}
    for key, s in rows.items():
      row = re.search(rf"^\| \**{key}\** \|.*\|$", self.text, re.M)
      assert row is not None, key
      cells = [c.strip(" *") for c in row[0].strip("|").split("|")]
      shares = [f"{s[k]:.0%}" for k in ("ring", "blind", "blind2", "near")]
      self.assertEqual(cells[2:7] + cells[8:], [*shares, f"{s['behind_m']:.0f} m", f"{layout.total(s):.0f}"], key)

  def test_links(self):
    for page in ("CAMERAS.md", "CAMERAS-C1-TEST.md", "HARDWARE-METHOD.md", "cameras/BOARD.md"):
      for target in re.findall(r"\]\((?!http)([^)#]+)\)", (DOCS / page).read_text(encoding="utf-8")):
        self.assertTrue(((DOCS / page).parent / target).is_file(), f"{page}: {target}")


if __name__ == "__main__":
  unittest.main()
