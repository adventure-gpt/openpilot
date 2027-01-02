"""Commands for the EPS speed box: what goes onto the bus, when it may not, and what its answer says. The frames are checked against the box's own code"""
import itertools
import time
import unittest
from types import SimpleNamespace

from opendbc.can import CANPacker
from opendbc.car.can_definitions import CanData
from opendbc.car.car_helpers import interfaces
from opendbc.car.hyundai.values import SPAS_CAPS, HyundaiSafetyFlags
from opendbc.car.structs import CarParams
from opendbc.safety.tests.libsafety import libsafety_py
from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.pandad import can_list_to_can_capnp
from openpilot.whiskers import box_cmd
from openpilot.whiskers.box_cmd import ANSWER, CARRIER, COMMAND, SENT, BoxSender, frames, listen, parse
from openpilot.whiskers.tests.test_spas_steering import SONATA, params_of_car

USUAL = CanData(CARRIER, b"\x01\x00", 0)
OTHER = CanData(0x340, bytes(8), 0)
LEVEL_3 = ["09e6", "1127", "1903", "21cf"]  # ticket 7
# what the firmware (remote.h, v4) answered to LEVEL_3 and to "sim today 45"
DONE = ["e027040300030000", "e12703003e000010", "e227e803d2043702", "e32700ff00000000"]
SIM = ["e057042d00030001", "e15700003e2d0010", "e257e803d2043702", "e35700ff00000000"]


def car(gear="park", standstill=True):
  return SimpleNamespace(gearShifter=gear, standstill=standstill)


class TestWords(unittest.TestCase):
  def test_as_over_usb(self):
    for words, (op, value) in {"status": (1, 0), "level 0": (2, 0), "level 5": (2, 5), "vs 1": (3, 1), "cap 65": (4, 65), "sim today 45": (5, 45),
                               "sim box 80": (6, 80), "sim off": (7, 0)}.items():
      assert parse(words.split()) == (op, value), words
    for words in ("", "level", "level 6", "level -1", "level 3.5", "level x", "level ²", "level 1 2", "vs 2", "cap 66", "sim 45", "sim box", "sim box 81",
                  "sim off 1", "status 1", "bench", "freeze", "help"):
      with self.assertRaises(ValueError, msg=words):
        parse(words.split())

  def test_frames_are_the_ones_the_box_knows(self):
    assert [f.hex() for f in frames(*parse(["level", "3"]), 7)] == LEVEL_3
    assert [f.hex() for f in frames(*parse(["sim", "today", "45"]), 7)] == ["09e6", "1157", "192d", "21c5"]
    for op, value, ticket in itertools.product(range(1, 8), (0, 1, 80), range(1, 16)):
      assert all(f[0] & 7 == 1 for f in frames(op, value, ticket)), "the bits that other computers read stay as they are"


class TestSender(OpenpilotTestCase):
  def sender(self, command=None, **state):
    sender, params = BoxSender(), Params()
    sender.update(car(**state), False, [])
    params.put(COMMAND, command or {"op": 2, "value": 3, "ticket": 7, "at": time.monotonic()}, block=True)
    sender.poll(params)
    return sender

  def test_in_place_of_the_usual_ones(self):
    sender = self.sender()
    assert Params().get(COMMAND) is None, "only once"
    said = []
    for i in range(6):
      assert sender.update(car(), False, [OTHER]) == [OTHER]  # most steps have no such message, and none is added
      sends = sender.update(car(), False, [OTHER, USUAL if i % 2 else tuple(USUAL)])  # the packer makes plain tuples
      assert len(sends) == 2 and sends[0] == OTHER and sends[1][0] == CARRIER and sends[1][2] == 0
      said.append(bytes(sends[1][1]).hex())
    assert said == [*LEVEL_3, "0100", "0100"]

  def test_only_parked(self):
    for state in ({"gear": "drive"}, {"gear": "unknown"}, {"standstill": False}):
      sender = self.sender(**state)
      assert sender.update(car(), False, [USUAL]) == [USUAL] and Params().get(COMMAND) is not None, state
      sender = self.sender()
      sender.update(car(), False, [USUAL])
      assert sender.update(car(**state), False, [USUAL]) == [USUAL]  # in the middle of it
      assert sender.update(car(), False, [USUAL]) == [USUAL], "and it doesn't go on later"
    sender = self.sender()
    assert sender.update(car(), True, [USUAL]) == [USUAL], "engaged"

  def test_old_or_wrong(self):
    now = time.monotonic()
    good = {"op": 2, "value": 3, "ticket": 7, "at": now}
    for command in (good | {"at": now - 60}, good | {"at": now + 60}, good | {"value": 300}, good | {"op": "x"}, {"op": 2}):
      sender = self.sender(command)
      assert sender.update(car(), False, [USUAL]) == [USUAL] and Params().get(COMMAND) is None, command

  def test_panda_as_it_is_lets_them_through(self):
    panda = libsafety_py.libsafety
    for param in (SONATA | HyundaiSafetyFlags.SPAS_TEST | SPAS_CAPS[45], SONATA):
      panda.set_safety_hooks(CarParams.SafetyModel.hyundai, param)
      panda.init_tests()
      for command in range(1, 8):
        assert all(panda.safety_tx_hook(libsafety_py.make_CANPacket(CARRIER, 0, f)) for f in frames(command, 65, 9))
      assert not panda.safety_tx_hook(libsafety_py.make_CANPacket(ANSWER, 0, bytes(8))), "why the commands don't have an address of their own"


class TestListen(unittest.TestCase):
  def heard(self, messages, op=2, value=3):
    given, now = iter([[m] for m in messages]), itertools.count(0, 0.1)
    return listen(lambda: next(given, []), op, value, 7, clock=lambda: next(now))

  def test_answers(self):
    sent = [(CARRIER, bytes.fromhex(f), SENT) for f in LEVEL_3]
    done, text = self.heard([*sent, *[(ANSWER, bytes.fromhex(p), 0) for p in DONE]])
    assert done and text.startswith("done\nv4 | CONNECTED | reason - | level 3 vs 0 cap 62 km/h | sim off\n"), text
    assert "to EPS 1234 us, to car 567 us, lost 0" in text, text
    done, text = self.heard([(ANSWER, bytes.fromhex(p), 0) for p in SIM], 5, 45)
    assert done and "sim today 45 km/h" in text
    for said in range(1, 6):
      done, text = self.heard([(ANSWER, bytes.fromhex(p), 0) for p in [DONE[0][:8] + f"{said:02x}" + DONE[0][10:], *DONE[1:]]])
      assert not done and text.startswith("no: "), text
    faults = [*DONE[:3], "e32700750203920f"]  # of a fault: 5 -> 7, lamp 2, three times, 3986 ms
    _, text = self.heard([(ANSWER, bytes.fromhex(p), 0) for p in faults])
    assert "EPS left 5 3 times since power-up, the last time 5 -> 7 lamp 2, first 0 was 3986 ms before" in text, text

  def test_no_answer(self):
    sent = [(CARRIER, bytes.fromhex(f), SENT) for f in LEVEL_3]
    usual = (CARRIER, b"\x01\x00", SENT)
    assert "didn't get onto the bus" in self.heard([usual] * 5)[1]
    assert "didn't get onto the bus" in self.heard([*sent[:2], usual, *sent[2:]])[1], "not in a row"
    assert "didn't answer" in self.heard([usual, *sent, usual])[1]
    assert "only a part" in self.heard([*sent, (ANSWER, bytes.fromhex(DONE[0]), 0)])[1]
    other = [(ANSWER, bytes([p[0], 0x28]) + p[2:], 0) for p in map(bytes.fromhex, DONE)]  # to another command
    assert "didn't answer" in self.heard([*sent, *other])[1]


class TestCard(OpenpilotTestCase):
  def test_the_real_card(self):
    """A command in the param, CAN in, sendcan out: the same number of messages, and never outside of Park"""
    from openpilot.selfdrive.car.card import Car as Card
    Params().put_bool("OpenpilotEnabledToggle", True, block=True)
    packer, CP = CANPacker("hyundai_can_generated"), params_of_car()
    interface = interfaces[CP.carFingerprint]
    card = Card(CI=interface(CP), RI=interface.RadarInterface(CP))
    card.initialized_prev = True
    pm, sent = messaging.PubMaster(['can', 'carControl']), messaging.sub_sock('sendcan', conflate=False)
    said: dict[str, list[str]] = {"park": [], "drive": []}
    for i in range(800):
      gear = "park" if i < 400 else "drive"
      if i in (50, 450):
        Params().put(COMMAND, {"op": 2, "value": 3, "ticket": 7, "at": time.monotonic()}, block=True)
      msgs = [packer.make_can_msg("LVR12", 0, {"CF_Lvr_Gear": 0 if gear == "park" else 5}), packer.make_can_msg("WHL_SPD11", 0, {}),
              packer.make_can_msg("TCS13", 0, {})]
      pm.send('can', can_list_to_can_capnp(msgs))
      pm.send('carControl', messaging.new_message('carControl', valid=True))
      time.sleep(0.002)
      CS, RD = card.state_update()
      CS.canValid = True
      card.state_publish(CS, RD)
      card.controls_update(CS, card.sm['carControl'])
      card.box.poll(card.params)
      said[gear] += [m.dat.hex() for event in messaging.drain_sock(sent) for m in event.sendcan if m.address == CARRIER]
    assert [f for f in said["park"] if f != "0100"] == LEVEL_3 and len(said["park"]) == len(said["drive"]) == 8, said
    assert set(said["drive"]) == {"0100"}, said


class TestCommandLine(OpenpilotTestCase):
  def test_wrong_words_send_nothing(self):
    assert box_cmd.main(["level", "9"]) == 2 and Params().get(COMMAND) is None


if __name__ == "__main__":
  unittest.main()
