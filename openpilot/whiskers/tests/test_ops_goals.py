"""How far the big things are."""

import unittest

from openpilot.tools.whiskers.pipeline.ops import goals


def look(status=None, driven=(), parts=None, items=(), off=()):
  return {g["id"]: g for g in goals.look(list(items), status or {}, set(driven), parts or {}, set(off))}


def stages(goal):
  return {p["text"]: p["stage"] for p in goal["pieces"]}


class TestGoals(unittest.TestCase):
  def test_nothing_is_done_unless_the_state_says_so(self):
    for g in look().values():
      self.assertEqual(g["counts"]["none"], len(g["pieces"]))

  def test_a_piece_is_as_far_as_its_last_part(self):
    text = "Your signal at a stop means turn"
    for ten, stage in (("testing", "testing"), ("next", "next"), ("back", "next"), ("car", "car"), ("open", "none")):
      self.assertEqual(stages(look({"signal-stop": "car", "signal-ten": ten})["route"])[text], stage)
    both = {"signal-stop": "car", "signal-ten": "car"}
    self.assertEqual(stages(look(both, ["signal-stop"])["route"])[text], "car")
    self.assertEqual(stages(look(both, both)["route"])[text], "driven")

  def test_what_is_switched_off_doesnt_count_as_there(self):
    got = look({"gas-turn": "car"}, ["gas-turn"], off=["gas-turn"])["route"]
    self.assertEqual((stages(got)["Turns when you press the gas"], got["counts"]["car"] + got["counts"]["driven"]), ("off", 0))

  def test_what_was_given_up_is_part_of_no_goal(self):
    given_up = {"id": "steer-after-brake", "title": "Steering after you brake", "topic": "turns"}
    self.assertEqual(look({"steer-after-brake": "car"}, items=[given_up]), look())

  def test_the_version_for_the_lot_is_no_measurement(self):
    text = "Test of the full strength, standing still"
    self.assertEqual(stages(look({"lot-test": "car"})["steering"])[text], "next")
    self.assertEqual(stages(look({"lot-test": "car"}, ["lot-test"])["steering"])[text], "driven")

  def test_a_plan_is_no_part(self):
    got = look(parts={"plan": "done", "cameras": "hold", "compute": "ordered"})["hardware"]
    self.assertEqual((stages(got)["Side and rear cameras"], stages(got)["Computer under the seat"], got["counts"]["car"]), ("none", "testing", 1))
    self.assertEqual([p["text"] for p in got["pieces"] if p["waits"]], ["Side and rear cameras"])

  def test_new_work_joins_its_goal_by_itself(self):
    new = {"id": "brand-new", "title": "Brand new", "topic": "route"}
    before, after = look()["route"], look({"brand-new": "testing"}, items=[new, new | {"id": "places"}, new | {"id": "mapbox"}])["route"]
    self.assertEqual(len(after["pieces"]), len(before["pieces"]) + 1)
    self.assertEqual(after["pieces"][0], {"text": "Brand new", "stage": "testing", "items": ["brand-new"], "waits": False})


if __name__ == "__main__":
  unittest.main()
