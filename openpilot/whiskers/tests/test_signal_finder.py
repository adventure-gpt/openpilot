"""The turn-signal CAN finder: a planted stalk bit leads, the lamp report coincides, everything else stays out."""
import random
import unittest

from opendbc.can.dbc import DBC
from opendbc.can.packer import CANPacker
from openpilot.cereal import messaging
from openpilot.tools.whiskers.signal_finder import bit_changes, name, related

STALK = 0x2f0  # an address the Sonata doesn't use


def parked_drive(signals: int = 6):
  """Six left signals of three flashes each, ten seconds apart, among counters and noise. The stalk moves 0.2 s before."""
  packer, rng = CANPacker("hyundai_can_generated"), random.Random(3)
  for i in range(int((signals * 10 + 5) * 50)):
    t = i / 50
    since = (t - 5) % 10 if t >= 5 else 100
    lamp = since < 3 and since % 1 < 0.5
    stalk = t >= 4.8 and (t - 4.8) % 10 < 3
    msg = messaging.new_message('can', 3)
    for m, (address, dat) in zip(msg.can, (packer.make_can_msg("CGW1", 0, {"CF_Gway_TurnSigLh": lamp})[:2],
                                           (STALK, bytes([0, 4 * stalk, i % 256])),
                                           (0x2f1, bytes([rng.randrange(256) if i % 40 == 0 else 7]))), strict=True):
      m.address, m.dat, m.src = address, dat, 0
    msg.logMonoTime = int(t * 1e9)
    yield msg.as_reader()
    state = messaging.new_message('carState')
    state.carState.leftBlinker = lamp
    state.logMonoTime = int(t * 1e9)
    yield state.as_reader()


class TestSignalFinder(unittest.TestCase):
  def test_finds_the_stalk_and_the_lamp(self):
    changes, lamps, _ = bit_changes(parked_drive())
    assert len(lamps["left"]) == 6 and not lamps["right"]
    found = related(changes, lamps["left"])
    by_bit = {bit: (share, lead) for share, lead, bit in found}
    share, lead = by_bit.pop((0, STALK, 10))
    assert share == 1.0 and -0.25 < lead < -0.15
    dbc = DBC("hyundai_can_generated")
    names = {name(*bit, dbc): lead for bit, (_, lead) in by_bit.items()}
    assert set(names) == {"CGW1.CF_Gway_TurnSigLh"}, names
    assert abs(names["CGW1.CF_Gway_TurnSigLh"]) < 0.05


if __name__ == "__main__":
  unittest.main()
