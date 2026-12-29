"""The radar gateway: emergency braking always passes, and exactly one SCC reaches the car."""
import random
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from opendbc.can import CANPacker
from opendbc.car.hyundai.interface import RADAR_INTERCEPTOR_ADDR
from opendbc.car.hyundai.radar_lead import RadarLead
from opendbc.car.hyundai.values import HyundaiFlags, use_radar_lead
from openpilot.tools.whiskers.lead_scenarios import sonata
from openpilot.tools.whiskers.radar_gateway.gateway import CAR, DROP, HEADER, RADAR, Gateway

SCC = (0x420, 0x421, 0x50A, 0x389)
SCC12, FCA11 = 0x421, 0x38D
HOLD = 0.15


class TestRadarGateway(unittest.TestCase):
  def test_without_openpilot_it_is_a_wire(self):
    g = Gateway()
    for i, addr in enumerate(range(0x800)):
      self.assertEqual(g.forward(RADAR, addr, i * 1e-3), CAR, hex(addr))
      if addr not in SCC:
        self.assertEqual(g.forward(CAR, addr, i * 1e-3), RADAR, hex(addr))

  def test_only_scc_is_held_back(self):
    g = Gateway()
    for addr in range(0x800):
      g.forward(CAR, SCC12, 1.0)
      self.assertEqual(g.forward(RADAR, addr, 1.01), DROP if addr in SCC else CAR, hex(addr))
      # a 29 bit address that ends the same is another message
      self.assertEqual(g.forward(RADAR, addr, 1.01, extended=True), CAR)

  def test_the_radar_never_hears_openpilots_scc(self):
    g = Gateway()
    for addr in SCC:
      self.assertEqual(g.forward(CAR, addr, 0.0), DROP)

  def test_hands_back_when_openpilot_stops(self):
    g = Gateway()
    g.forward(CAR, SCC12, 1.0)
    self.assertEqual(g.forward(RADAR, SCC12, 1.0 + HOLD), DROP)
    self.assertEqual(g.forward(RADAR, SCC12, 1.0 + HOLD + 1e-5), CAR)
    # and stays that way until WhiskersPilot is back
    self.assertEqual(g.forward(RADAR, SCC12, 5.0), CAR)
    g.forward(CAR, SCC12, 6.0)
    self.assertEqual(g.forward(RADAR, SCC12, 6.0), DROP)

  def test_only_scc12_counts_as_openpilot(self):
    g = Gateway()
    for addr in (0x420, 0x50A, 0x389):
      g.forward(CAR, addr, 1.0)
    self.assertEqual(g.forward(RADAR, SCC12, 1.0), CAR)

  def test_clock_wrap(self):
    wrap = 2 ** 32 / 1e6
    g = Gateway(wrap - 1)
    g.forward(CAR, SCC12, wrap - 0.05)
    self.assertEqual(g.forward(RADAR, SCC12, wrap + 0.05), DROP)
    self.assertEqual(g.forward(RADAR, SCC12, wrap + 0.2), CAR)
    # an old message must not look new one wrap later: the tick has forgotten it
    g.forward(CAR, SCC12, wrap + 1.0)
    g.hello_due(wrap + 2.0)
    self.assertEqual(g.forward(RADAR, SCC12, 2 * wrap + 1.0), CAR)

  def test_other_buses(self):
    g = Gateway()
    for bus in (1, 3, -1):
      self.assertEqual(g.forward(bus, FCA11, 0.0), DROP)

  def test_hello(self):
    g = Gateway()
    self.assertEqual(g.hello(0.0), (RADAR_INTERCEPTOR_ADDR, bytes(8), CAR))
    self.assertFalse(any(g.hello_due(i * 1e-3) for i in range(1000)))  # not without the radar's emergency braking, nor in a parked car
    sent = 0
    for ms in range(1000, 2000):
      if ms % 20 == 0:
        g.forward(RADAR, FCA11, ms * 1e-3)
      sent += g.hello_due(ms * 1e-3)
    self.assertIn(sent, (49, 50))
    self.assertFalse(any(g.hello_due(2.2 + i * 1e-3) for i in range(1000)))  # the radar went off

  def test_passes_on_the_radars_lead(self):
    """From the radar's SCC11, through the gateway, to a radar point in WhiskersPilot. The bits that other forks take for emergency braking stay zero"""
    packer = CANPacker("hyundai_can_generated")
    for d, side, v in ((60.0, 0.0, -20.0), (12.3, -1.5, 0.4), (150.0, 3.0, 5.0)):
      for held_back in (False, True):
        g, CP = Gateway(), sonata()
        CP.flags |= HyundaiFlags.KEEP_RADAR.value
        self.assertTrue(use_radar_lead(CP))
        radar, points = RadarLead(CP), None
        for i in range(10):
          now = 1.0 + i * 0.02
          if held_back:
            g.forward(CAR, SCC12, now)
          scc11 = packer.make_can_msg("SCC11", 0, {"MainMode_ACC": 1, "VSetDis": 45, "TauGapSet": 4, "DriverAlertDisplay": 3, "ObjValid": 1, "ACC_ObjStatus": 2,
                                                   "ACC_ObjDist": d, "ACC_ObjLatPos": -side, "ACC_ObjRelSpd": v})
          self.assertEqual(g.pass_on(RADAR, *scc11[:2], now), DROP if held_back else CAR)
          hello = g.hello(now)
          self.assertEqual((hello[1][:2], hello[1][2] & 0xF8, hello[1][7]), (bytes(2), 0, 0))
          radar.update([(round(now * 1e9), [hello])])
        points = radar.current()
        for value, expected in zip((points.dRel, points.yRel, points.vRel), (d, side, v), strict=True):
          self.assertAlmostEqual(value, expected, delta=0.051)

    self.assertEqual(g.hello(now + HOLD + 0.01)[1], bytes(8))  # not an old one
    g.pass_on(CAR, 0x420, bytes([255] * 8), now + 1.0)  # WhiskersPilot's own SCC11 isn't the radar's
    self.assertEqual(g.hello(now + 1.0)[1], bytes(8))

  def test_random_drives(self):
    """Whatever comes when: all FCA passes, and the car hears SCC from one side at a time without a long gap"""
    rng = random.Random(1)
    for _ in range(20):
      g, last_openpilot, heard, gaps = Gateway(), -10.0, [], []
      alive = False
      for ms in range(10_000):
        now = ms * 1e-3 + 1
        if rng.random() < 0.001:
          alive = not alive
        if alive and ms % 20 == 0:
          g.forward(CAR, SCC12, now)
          last_openpilot = now
          heard.append((now, "openpilot"))
        if ms % 20 == 7:
          self.assertEqual(g.forward(RADAR, FCA11, now), CAR)
          passed = g.forward(RADAR, SCC12, now) == CAR
          self.assertEqual(passed, now - last_openpilot > HOLD + 1e-9)
          if passed:
            heard.append((now, "radar"))
        gaps.append(now - heard[-1][0] if heard else 0.0)
      self.assertLess(max(gaps), HOLD + 0.03)

  @unittest.skipUnless(shutil.which("arm-none-eabi-gcc"), "needs the ARM compiler")
  def test_firmware_builds(self):
    """It uses panda's drivers, so an upstream sync can break it"""
    with tempfile.TemporaryDirectory() as folder:
      result = subprocess.run([HEADER.with_name("build.sh"), folder], capture_output=True, text=True)
      self.assertEqual(result.returncode, 0, result.stderr)
      size = (Path(folder) / "gateway.bin.signed").stat().st_size
      self.assertTrue(20_000 < size < 7 * 128 * 1024, size)


if __name__ == "__main__":
  unittest.main()
