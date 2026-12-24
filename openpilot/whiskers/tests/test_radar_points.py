"""The radar's object reports: reading the setting, upstream's script that changes it, the simulated radar, and Early Slowdown."""
import dataclasses
import itertools
import json
import runpy
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from openpilot.common.basedir import BASEDIR
from openpilot.common.realtime import DT_MDL
from openpilot.tools.whiskers import radar_read
from openpilot.tools.whiskers.lead_scenarios import CARD_KPH, CARD_SURE, SETUPS, Scenario, _card, load_card, ncap_points, simulate, sonata, SETUP_NAMES, TYPICAL
from openpilot.tools.whiskers.sonata_car import Radar
from openpilot.whiskers.early_slowdown import COOLDOWN, GENTLE, HINT, JERK, PATIENCE, EarlySlowdown, EarlySlowdownSource

SONATA = b"DN8_ SCC FHCUP      1.00 1.00 99110-L0000\x19\x08)\x15T    "
OFF, ON, OTHER = "000000010000", "000000010001", "000000020000"


def settings(value: str, firmware: bytes = SONATA) -> dict[str, str]:
  return {"0xf100": firmware.hex(), "0x0142": value}


class FakeRadar:
  def __init__(self, value: str):
    self.values = {int(k, 16): bytes.fromhex(v) for k, v in settings(value).items()}
    self.written: list[tuple[int, bytes]] = []

  def diagnostic_session_control(self, session):
    assert session == radar_read.SESSION

  def read_data_by_identifier(self, i):
    return self.values[i]

  def write_data_by_identifier(self, i, value):
    self.written.append((i, value))
    self.values[i] = value


class TestSetting(unittest.TestCase):
  def test_judge(self):
    for found, may, words in ((settings(OFF), True, "OFF"), (settings(ON), False, "ON"), (settings(OTHER), False, "couldn't bring it back"),
                              (settings(OFF, b"DN8_ something new"), False, "doesn't know this radar"), ({"0xf100": SONATA.hex()}, False, "UNKNOWN")):
      result, text = radar_read.judge(found)
      self.assertEqual(result, may, text)
      self.assertIn(words, text)

  def run_script(self, radar: FakeRadar, *args: str) -> None:
    not_running = subprocess.CalledProcessError(1, "pidof")
    with mock.patch("opendbc.car.uds.UdsClient", lambda *_, **__: radar), mock.patch("panda.python.Panda"), mock.patch("builtins.input", lambda _: "OK"), \
         mock.patch("subprocess.check_output", side_effect=not_running), mock.patch("sys.argv", ["script", *args]), mock.patch("builtins.print"):
      try:
        runpy.run_path(str(radar_read.SCRIPT), run_name="__main__")
      except SystemExit:
        pass

  def test_upstream_script_does_what_day_zero_says(self):
    """An upstream sync that moves or changes the script has to be noticed"""
    radar = FakeRadar(OFF)
    self.run_script(radar)
    self.assertEqual(radar.written, [(0x142, bytes.fromhex(ON))])
    self.run_script(radar, "--default")
    self.assertEqual(radar.values[0x142].hex(), OFF)

  def test_upstream_script_overwrites_a_value_it_does_not_expect(self):
    """Why radar_read has to be asked first: it writes, and only then says "aborted". Its --default doesn't bring the old value back."""
    radar = FakeRadar(OTHER)
    self.run_script(radar)
    self.assertEqual(radar.values[0x142].hex(), ON)
    self.run_script(radar, "--default")
    self.assertNotEqual(radar.values[0x142].hex(), OTHER)

  def test_original_values_are_kept(self):
    with tempfile.TemporaryDirectory() as d:
      first = Path(d) / "radar_settings.json"
      self.assertEqual(radar_read.free_name(first), first)
      first.write_text(json.dumps({}))
      second = radar_read.free_name(first)
      self.assertEqual(second.name, "radar_settings-2.json")
      second.touch()
      self.assertEqual(radar_read.free_name(first).name, "radar_settings-3.json")
    self.assertEqual(radar_read.changes(settings(OFF), settings(ON)), [f"0x0142: {OFF} -> {ON}"])
    self.assertEqual(radar_read.changes(settings(OFF), settings(OFF)), [])


class TestSimulatedRadar(unittest.TestCase):
  def test_points_on_and_off(self):
    """Without points there is nothing at all on the radar's bus, as in public logs, and the cruise and emergency braking messages are the same"""
    sent = {points: Radar("stock", True, points).send(0.0, 0, 20.0, 60.0, 0.0) for points in (False, True)}
    self.assertEqual({m[0] for m in sent[True] if m[2] == 1}, set(range(0x500, 0x520)))
    self.assertEqual([m for m in sent[True] if m[2] != 1], sent[False])


class TestScorecard(unittest.TestCase):
  def test_ncap_points(self):
    for kph, impact, points in ((80, 0, 1), (80, 9, .75), (80, 19, .5), (50, 29, .25), (50, 31, 0), (40, 9, .5), (30, 9, .25), (30, 11, 0), (20, 1, 0)):
      self.assertEqual(ncap_points(kph, impact / 1.609344), points, (kph, impact))

  def test_reference(self):
    """The committed table is complete, and what this version does. After a deliberate change: lead_scenarios.py --scorecard --compare --save-reference"""
    card = load_card()
    self.assertEqual(len(card), len(SETUPS) + 2)
    for cells in card.values():
      self.assertEqual(len(cells), len(CARD_KPH) * len(CARD_SURE))
    for setup in SETUPS:
      for kph, sure in ((50, 3.0), (80, 4.0)):
        now, then = _card((kph, sure, *setup, TYPICAL)), card[SETUP_NAMES[setup]][f"{kph}, {sure:.0f}"]
        self.assertAlmostEqual(now["impact_mph"], then["impact_mph"], delta=0.5, msg=(setup, kph, sure))


def track(d: float, v_lead: float = 0.0, y: float = 0.0, i: int = 1) -> SimpleNamespace:
  return SimpleNamespace(identifier=i, dRel=d, yRel=y, vLead=v_lead)


def model(prob: float, d: float, v: float = 3.0) -> SimpleNamespace:
  return SimpleNamespace(leadsV3=[SimpleNamespace(prob=prob, x=[d + 1.52], v=[v])], position=SimpleNamespace(x=[], y=[]))


class TestEarlySlowdown(unittest.TestCase):
  def drive(self, frames: int, prob: float = 0.4, v: float = 20.0, gap: float = 100.0, camera_gap: float | None = None, camera_v: float = 3.0, **kw) -> list:
    early, out = EarlySlowdown(), []
    for k in range(frames):
      d = gap - v * k * DT_MDL
      out.append(early.update(v, [track(d, **kw)], model(prob, d if camera_gap is None else camera_gap, camera_v)))
    return out

  def test_both_together(self):
    out = self.drive(40)
    self.assertEqual(out[:19], [None] * 19)  # a second in the path first
    self.assertIsNotNone(out[21])

  def test_radar_alone_never_brakes(self):
    for prob in (0.0, 0.1, HINT - 0.01):
      self.assertEqual(set(self.drive(90, prob)), {None})
    self.assertEqual(EarlySlowdown().update(20.0, [], model(0.4, 50.0)), None)  # nor does the camera's hint alone

  def test_signs_and_bridges(self):
    """Seen in public drives: the radar has something standing under which the car passes, and the camera sees a car driving further ahead"""
    self.assertEqual(set(self.drive(90, camera_gap=57.0, camera_v=17.0)), {None})
    self.assertEqual(set(self.drive(20, camera_gap=20.0)), {None})
    self.assertEqual(set(self.drive(90, y=1.5)), {None})        # beside the path
    self.assertEqual(set(self.drive(90, v_lead=10.0)), {None})  # moving

  def test_sure_camera_takes_over(self):
    self.assertEqual(set(self.drive(90, prob=0.6)), {None})

  def test_false_alarm_is_bounded(self):
    """The camera keeps hinting at a sign that is not a car, all the way"""
    out = [a or 0.0 for a in self.drive(95)]
    self.assertLess(min(out), 0.0)
    self.assertGreaterEqual(min(out), GENTLE)
    self.assertGreaterEqual(min(b - a for a, b in itertools.pairwise(out)), -JERK * DT_MDL - 1e-9)
    braked = [i for i, a in enumerate(out) if a < 0]
    self.assertEqual(len(braked), braked[-1] - braked[0] + 1)  # once, not again
    self.assertLessEqual(len(braked) * DT_MDL, PATIENCE + 2 * DT_MDL)
    self.assertLess(-sum(out) * DT_MDL, 2.0)  # m/s

  def test_in_the_simulator(self):
    s = Scenario("", 22.2, 170., [(0, 0)], detect=22.2 * 5, radar_detect=150.)
    camera = dataclasses.replace(TYPICAL, ramp=3.5)
    without, with_it = (simulate(s, sonata(), camera=camera, early=e) for e in (None, EarlySlowdownSource(sonata(), DT_MDL)))
    self.assertTrue(without.collided)
    self.assertLess(with_it.impact_mph, without.impact_mph)

  def test_gentle(self):
    """About a lift off: never more than 1 m/s^2"""
    self.assertGreaterEqual(GENTLE, -1.0)
    self.assertLessEqual(GENTLE, -0.5)

  def test_quiet_after_an_unconfirmed_one(self):
    """A second sign right behind the first can't slow the car again straight away"""
    early, v, out = EarlySlowdown(), 20.0, []
    for k in range(int(10 / DT_MDL)):
      i, d = (1, 100.0 - v * k * DT_MDL) if k < 80 else (2, 180.0 - v * k * DT_MDL)
      if i == 2 and d < 8.0:
        break
      out.append(early.update(v, [track(d, i=i)], model(0.4, d)))
    self.assertTrue(any(a is not None for a in out[:80]))
    self.assertEqual(set(out[80:]), {None})
    self.assertGreater(COOLDOWN, 10.0)

  def test_only_through_its_setting(self):
    """In the car it is one of plannerd's slowdowns, which are off by default and only lift off: see whiskers/slowdowns.py"""
    users = {str(p.relative_to(BASEDIR)) for p in Path(BASEDIR, "openpilot").rglob("*.py") if "early_slowdown import" in p.read_text(errors="ignore")}
    self.assertEqual(users, {"openpilot/tools/whiskers/radar_check.py", "openpilot/whiskers/tests/test_radar_points.py", "openpilot/whiskers/slowdowns.py",
                             "openpilot/whiskers/tests/test_early_slowdown.py"})


if __name__ == "__main__":
  unittest.main()
