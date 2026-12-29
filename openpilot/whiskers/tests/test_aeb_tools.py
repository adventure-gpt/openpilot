"""The tools that look at the Sonata's emergency braking in logs, and read its radar's settings."""
import unittest
from unittest import mock

from opendbc.car.hyundai.values import HyundaiFlags, HyundaiSafetyFlags
from opendbc.car.structs import car
from opendbc.car.uds import MessageTimeoutError, NegativeResponseError
from openpilot.cereal import messaging
from openpilot.tools.whiskers import aeb_check, radar_read
from openpilot.whiskers.factory_aeb import switched_off

FCA11_ON, FCA11_WARNS = bytes.fromhex("00004900a07ffe29"), bytes.fromhex("0f004900008a1c8e")  # from a public log of a Sonata
FCA11_BRAKES = bytes([0x0F, 0, 0x59]) + FCA11_WARNS[3:]
OFF_BY_OPENPILOT = bytes([0, 0, 0x44, 0, 0, 0, 0, 0])
FCA11, SCC12, TCS13, INTERCEPTOR = 0x38D, 0x421, 0x394, 0x2AB


def log(can, seconds=10, long=True, param=0):
  msgs = []
  CP = car.CarParams.new_message(carFingerprint="HYUNDAI_SONATA", brand="hyundai", openpilotLongitudinalControl=long)
  CP.safetyConfigs = [car.CarParams.SafetyConfig.new_message(safetyModel="hyundai", safetyParam=param)]
  m = messaging.new_message("carParams")
  m.carParams = CP
  m.logMonoTime = 0
  msgs.append(m.as_reader())
  for i in range(seconds * 50):
    now = [c for c in can(i * 0.02) if c is not None]
    m = messaging.new_message("can", len(now))
    m.logMonoTime = 1 + i * 20_000_000
    for x, (addr, dat, src) in zip(m.can, now, strict=True):
      x.address, x.dat, x.src = addr, dat, src
    msgs.append(m.as_reader())
  return msgs


class TestSwitchedOff(unittest.TestCase):
  def test_when_the_screen_says_so(self):
    for brand, long, flags, off in (("hyundai", True, 0, True), ("hyundai", False, 0, False), ("hyundai", True, HyundaiFlags.KEEP_RADAR, False),
                                    ("hyundai", True, HyundaiFlags.CAMERA_SCC, False), ("hyundai", True, HyundaiFlags.CANFD, False),
                                    ("toyota", True, 0, False)):
      CP = car.CarParams.new_message(brand=brand, openpilotLongitudinalControl=long, flags=int(flags))
      assert switched_off(CP) is off, (brand, long, flags)


class TestAebCheck(unittest.TestCase):
  def check(self, can, **kwargs):
    with mock.patch.object(aeb_check, "LogReader", return_value=log(can, **kwargs)):
      report = aeb_check.check("drive")
    aeb_check.text(report)
    return report

  def test_factory_and_interceptor(self):
    scc = (SCC12, bytes(8), 0)
    r = self.check(lambda t: [(FCA11, FCA11_ON, 0), (TCS13, bytes(8), 0), scc], long=False)
    self.assertTrue(r.verdict().startswith("ON"), r.verdict())
    r = self.check(lambda t: [(FCA11, FCA11_ON, 0), (TCS13, bytes(8), 0), (SCC12, bytes(8), 128), (INTERCEPTOR, bytes(8), 0)],
                   param=int(HyundaiSafetyFlags.LONG | HyundaiSafetyFlags.RADAR_INTERCEPTOR))
    self.assertTrue(r.verdict().startswith("ON"), r.verdict())
    self.assertEqual((r.wiring, r.garbled, r.events), ("behind a gateway", 0, []))

  def test_radar_on_the_camera_side(self):
    r = self.check(lambda t: [(FCA11, FCA11_ON, 2), (SCC12, bytes(8), 2), (SCC12, bytes(8), 128)])
    self.assertTrue(r.verdict().startswith("ON"), r.verdict())

  def test_radar_turned_off(self):
    self.assertTrue(self.check(lambda t: [(FCA11, OFF_BY_OPENPILOT, 128)]).verdict().startswith("OFF"))
    self.assertTrue(self.check(lambda t: [(TCS13, bytes(8), 0)]).verdict().startswith("UNKNOWN"))

  def test_problems(self):
    on, ours = (FCA11, FCA11_ON, 0), (SCC12, bytes(8), 128)
    fault = bytearray(8)
    fault[5] = 0x18  # ACCEnable 3
    for what, can in {
      "against the radar's": lambda t: [on, (FCA11, OFF_BY_OPENPILOT, 128)],
      "doesn't say it is on": lambda t: [(FCA11, OFF_BY_OPENPILOT, 0)],
      "times a second": lambda t: [on if t < 5 else None],
      "while WhiskersPilot sends its own": lambda t: [on, ours, (SCC12, bytes(8), 0)],
      "cruise fault": lambda t: [on, (TCS13, bytes(fault), 0)],
    }.items():
      verdict = self.check(lambda t, can=can: can(t) + [(TCS13, bytes(8), 0)]).verdict()
      self.assertTrue(verdict.startswith("PROBLEM") and what in verdict, verdict)

  def test_radar_points(self):
    points, on = (0x500, bytes(8), 1), (FCA11, FCA11_ON, 0)
    for can, words in ((lambda t: [on], "reports objects: no"), (lambda t: [on, points], "reports objects: yes, 50"),
                       (lambda t: [on, (0x500, bytes(8), 0)], "reports objects: no"),
                       (lambda t: [on, (0x5ED, bytes(8), 1)], "that setting is off in the radar")):
      self.assertIn(words, aeb_check.text(self.check(can)))

  def test_events_and_garbled_messages(self):
    r = self.check(lambda t: [(FCA11, FCA11_ON if t < 5 else FCA11_WARNS if t < 6 else FCA11_BRAKES if t < 7 else FCA11_ON, 0),
                              (INTERCEPTOR, bytes([0xFF]) + bytes(7) if t in (1.0, 6.5) else bytes(8), 0)])
    self.assertEqual([(round(t, 1), what) for t, what in r.events], [(5.0, "warns"), (6.0, "BRAKES")])
    self.assertEqual(r.garbled, 1)


class TestRadarRead(unittest.TestCase):
  def test_reads_and_never_writes(self):
    uds = mock.Mock(spec=["read_data_by_identifier"])

    def read(data_id):
      if data_id == 0x142:
        return b"\x00\x01"
      raise NegativeResponseError("refused", 0x22, 0x33 if data_id == 0x143 else 0x31)
    uds.read_data_by_identifier.side_effect = read
    found, refused = radar_read.read_all(uds, range(0x100, 0x200))
    self.assertEqual(found, {"0x0142": "0001"})
    self.assertEqual(list(refused), ["0x0143"])

  def test_silent_radar(self):
    uds = mock.Mock(spec=["read_data_by_identifier"])
    uds.read_data_by_identifier.side_effect = MessageTimeoutError("no answer")
    with self.assertRaises(SystemExit):
      radar_read.read_all(uds, range(0x100, 0x200))
    self.assertEqual(uds.read_data_by_identifier.call_count, 5)


if __name__ == "__main__":
  unittest.main()
