import ctypes
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import opendbc
from openpilot.common.basedir import BASEDIR
from openpilot.tools.whiskers.answer_waits import chance, verdict
from openpilot.whiskers.answer_wait import LAST, AnswerWait, on_the_bus

REAL, ZERO = (0x366, bytes(7), 0), (0x366, bytes(7), 128)
OTHER, OURS = (0x260, bytes(8), 0), (0x420, bytes(8), 128)
FRAME = on_the_bus(8)


def stat(state):
  return (0x381, (state << 7).to_bytes(8, "little"), 0)


def spas(state):
  return (0x390, bytes([state]) + bytes(6), 128)


class TestAnswerWait(unittest.TestCase):
  def see(self, *can):
    w = AnswerWait()
    for i, m in enumerate(can):  # one at a time: a batch may end anywhere
      w.see([m], i * 0.001)
    return w.result()

  def test_a_frame_takes_a_quarter_of_a_ms(self):
    self.assertAlmostEqual(0.24, on_the_bus(8), delta=0.01)

  def test_at_once(self):
    s, = self.see(stat(5), *[ZERO, REAL, OTHER, OURS] * 3, stat(7))
    self.assertEqual((3, 0, 0, 0, 0.0, [0.0] * 3, 7, False), tuple(s[k] for k in ("answers", "none", "waited", "long", "most", "last", "to", "canceled")))

  def test_waited(self):
    s, = self.see(stat(5), ZERO, REAL, REAL, OTHER, OTHER, OURS, ZERO, REAL, *[OTHER] * 5, OURS, OURS, ZERO, stat(7))
    self.assertEqual((3, 2, 1), (s["answers"], s["waited"], s["long"]))
    self.assertEqual([0.0, round(2 * FRAME, 2), round(5 * FRAME, 2)], s["last"])
    self.assertEqual(round(5 * FRAME, 2), s["most"])

  def test_other_buses_dont_count(self):
    s, = self.see(stat(5), REAL, (0x260, bytes(8), 1), (0x260, bytes(8), 2), (0x366, bytes(7), 192), ZERO, stat(7))
    self.assertEqual([0.0], s["last"])

  def test_no_answer(self):
    s, = self.see(stat(5), REAL, OTHER, REAL, ZERO, stat(6))
    self.assertEqual((1, 1, [None, 0.0], 6), (s["answers"], s["none"], s["last"], s["to"]))

  def test_still_on_its_way_when_it_left(self):
    s, = self.see(stat(5), ZERO, REAL, REAL, OTHER, OTHER, stat(7))
    self.assertEqual([0.0, round(3 * FRAME, 2)], s["last"])  # with the message that says so

  def test_only_while_it_steers(self):
    self.assertEqual([], self.see(stat(4), REAL, OTHER, ZERO, stat(7)))
    first, second = self.see(stat(5), ZERO, REAL, stat(7), REAL, OTHER, ZERO, stat(5), *[ZERO, REAL] * 9)
    self.assertEqual((1, 9), (first["answers"], second["answers"]))
    self.assertNotIn("to", second)  # it still steers
    self.assertEqual(LAST, len(self.see(stat(5), *[ZERO, REAL] * 9, stat(7))[0]["last"]))

  def test_who_ended_it(self):
    first, second = self.see(stat(5), spas(5), ZERO, REAL, spas(7), stat(7), stat(5), spas(5), ZERO, REAL, stat(7), spas(7))
    self.assertEqual((True, False), (first["canceled"], second["canceled"]))

  def test_verdict(self):
    def spell(last, waited=14, canceled=False):
      return {"answers": 100, "none": 0, "waited": waited, "last": last, "to": 7, "canceled": canceled}
    self.assertAlmostEqual(0.25, chance([0.5, 0.5], 2))
    self.assertAlmostEqual(0.75, chance([0.5, 0.5], 1))
    self.assertEqual(1.0, chance([0.5], 0))
    self.assertIn("never", verdict([spell([1.0], canceled=True)]))
    self.assertIn("guess a", verdict([spell([0.0, 1.0])] * 4))
    self.assertIn("guess b", verdict([spell([1.0, 0.0, 0.0], waited=5)] * 4))
    self.assertIn("doesn't tell", verdict([spell([0.0, 1.0])]))


C_CODE = """
#include "board/config.h"
#include "board/can.h"
#include "board/drivers/drivers.h"
#include "board/health.h"
#include "opendbc/safety/safety.h"
#include "board/main_definitions.h"
#include "board/drivers/can_common.h"
bool can_init(uint8_t n) { (void)n; return true; }
void can_tx_comms_resume_usb(void) { }
void can_tx_comms_resume_spi(void) { }
void mpu_safety_open(void) { }
void mpu_safety_close(void) { }
bool held[3] = {false};  // each CAN controller holds one message
int handed[3000], cnt = 0;
void refresh_can_tx_slots_available(void) { }
void process_can(uint8_t n) {
  CANPacket_t m;
  if (!held[n] && can_pop(can_queues[BUS_NUM_FROM_CAN_NUM(n)], &m)) { handed[cnt] = (BUS_NUM_FROM_CAN_NUM(n) * 10000) + m.addr; cnt++; held[n] = true; }
}
void sent(int bus) { held[CAN_NUM_FROM_BUS_NUM(bus)] = false; process_can(CAN_NUM_FROM_BUS_NUM(bus)); }
void openpilot(int addr, int bus) { CANPacket_t m = {0}; m.addr = addr; m.bus = bus; can_send(&m, bus, true); }
void answer(int addr, int bus) { CANPacket_t m = {0}; m.addr = addr; m.bus = bus; can_send_first(&m, bus); }
int overflows(void) { return tx_buffer_overflow; }
int empty(int bus) { return can_slots_empty(can_queues[bus]); }
"""


class TestPandaSendsItsAnswerFirst(unittest.TestCase):
  """can_send_first in opendbc with panda's real queue"""
  @classmethod
  def setUpClass(cls):
    cls.dir = tempfile.TemporaryDirectory()
    cls.addClassCleanup(cls.dir.cleanup)
    (Path(cls.dir.name) / "t.c").write_text(C_CODE)

  def setUp(self):
    lib = f"{self.dir.name}/{self._testMethodName}.so"  # a fresh one for each test
    subprocess.run(["gcc", "-shared", "-fPIC", "-std=gnu11", "-fno-builtin", "-w", f"-I{BASEDIR}/panda", f"-I{BASEDIR}/panda/board",
                    f"-I{opendbc.INCLUDE_PATH}", f"{self.dir.name}/t.c", "-o", lib], check=True)
    self.p = ctypes.CDLL(lib)

  def handed(self):
    return list((ctypes.c_int * 3000).in_dll(self.p, "handed"))[:ctypes.c_int.in_dll(self.p, "cnt").value]

  def test_at_once(self):
    self.p.answer(0x366, 0)
    self.assertEqual([0x366], self.handed())

  def test_before_what_waits_and_nothing_is_lost(self):
    ours = [0x340, 0x390, 0x420, 0x421, 0x389]  # five each time, and the queue has 416 places: so it begins at every one of them, also at its end
    for start in range(416):
      before = len(self.handed())
      for a in ours:
        self.p.openpilot(a, 0)
      self.p.answer(0x366, 0)
      for _ in range(7):
        self.p.sent(0)
      self.assertEqual([0x340, 0x366, 0x390, 0x420, 0x421, 0x389], self.handed()[before:], start)
    self.assertEqual(415, self.p.empty(0))
    self.assertEqual(0, self.p.overflows())

  def test_first_place_of_the_queue(self):
    """r_ptr is 0: it goes to the last place"""
    lib = self.p
    lib.openpilot(0x340, 0)  # into the controller
    for _ in range(415):
      lib.openpilot(0x420, 0)
      lib.sent(0)
    lib.openpilot(0x421, 0)
    lib.answer(0x366, 0)
    lib.sent(0)
    lib.sent(0)
    self.assertEqual([0x366, 0x421], self.handed()[-2:])

  def test_full(self):
    self.p.openpilot(0x340, 0)
    for _ in range(414):
      self.p.openpilot(0x420, 0)
    self.assertEqual(1, self.p.empty(0))
    self.p.answer(0x366, 0)      # the last place
    self.assertEqual((0, 0), (self.p.empty(0), self.p.overflows()))
    self.p.answer(0x367, 0)      # none left: dropped and counted, the others stay
    self.assertEqual((0, 1), (self.p.empty(0), self.p.overflows()))
    for _ in range(417):
      self.p.sent(0)
    self.assertEqual([0x340, 0x366] + [0x420] * 414, self.handed())

  def test_its_own_bus(self):
    self.p.openpilot(0x340, 0)
    self.p.openpilot(0x420, 0)
    self.p.openpilot(0x421, 2)
    self.p.openpilot(0x422, 2)
    self.p.answer(0x366, 2)
    self.p.sent(0)
    self.p.sent(2)
    self.assertEqual([0x340, 20000 + 0x421, 0x420, 20000 + 0x366], self.handed())
    self.p.answer(0x366, 3)      # no such bus
    self.assertEqual((4, 0), (len(self.handed()), self.p.overflows()))

  def test_the_firmware_has_it(self):
    """Without drivers.h before safety.h it would silently be the usual can_send"""
    panda = Path(BASEDIR) / "panda"
    seen = set()

    def includes(path):
      for name in re.findall(r'#include "(board/[^"]+)"', path.read_text()):
        if name not in seen and (panda / name).is_file():
          seen.add(name)
          includes(panda / name)
    text = (panda / "board/main.c").read_text()
    before = text[:text.index('#include "opendbc/safety/safety.h"')]
    for name in re.findall(r'#include "(board/[^"]+)"', before):
      seen.add(name)
      includes(panda / name)
    self.assertIn("board/drivers/drivers.h", seen)
    self.assertIn("#define BOARD_DRIVERS_DRIVERS_H", (panda / "board/drivers/drivers.h").read_text())


if __name__ == "__main__":
  unittest.main()
