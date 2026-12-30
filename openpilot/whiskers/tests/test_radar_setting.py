"""Reading the radar's setting for object reports at a start, and changing it with a way back. The radar here answers like the real one, over ISO-TP."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from opendbc.car import structs
from opendbc.car.can_definitions import CanData
from opendbc.car.car_helpers import interfaces
from opendbc.car.hyundai.values import CAR, HyundaiFlags, use_camera_objects
from opendbc.car.uds import MessageTimeoutError, NegativeResponseError
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.tools.whiskers import radar_points
from openpilot.tools.whiskers.lead_scenarios import sonata
from openpilot.tools.whiskers.radar_points import Refused, change, standing
from openpilot.tools.whiskers.radar_read import judge
from openpilot.whiskers import radar_setting

SONATA = b"DN8_ SCC F-CUP      1.00 1.00 99110-L0000\x19\x08)\x15T    "
OFF, ON, OTHER = bytes.fromhex("000000010000"), bytes.fromhex("000000010001"), bytes.fromhex("000000020000")


class CanRadar:
  """The radar's diagnostics as CAN frames"""

  def __init__(self, value: bytes = OFF, answers: bool = True):
    self.values, self.answers = {0xF100: SONATA, 0x0142: value}, answers
    self.session, self.asked, self.waiting, self.out = 1, [], b"", []

  def send(self, msgs) -> None:
    for addr, dat, bus in msgs:
      assert (addr, bus) == (0x7D0, 0)
      if dat[0] >> 4 == 3:  # go on
        self.out += [bytes([0x20 | (i + 1) & 0xF]) + self.waiting[6 + 7 * i:13 + 7 * i] for i in range((len(self.waiting) - 6 + 6) // 7)]
      elif self.answers:
        request = bytes(dat[1:1 + dat[0]])
        self.asked.append(request)
        self.reply(self.answer(request))

  def answer(self, request: bytes) -> bytes:
    if request[0] == 0x10:
      self.session = request[1]
      return bytes([0x50, request[1], 0, 50, 1, 0xF4])
    data_id = int.from_bytes(request[1:3], "big")
    if request[0] == 0x22 and self.session == 7 and data_id in self.values:
      return b"\x62" + request[1:3] + self.values[data_id]
    return bytes([0x7F, request[0], 0x31])

  def reply(self, data: bytes) -> None:
    if len(data) < 8:
      self.out.append(bytes([len(data)]) + data)
    else:
      self.waiting = data
      self.out.append(bytes([0x10 | len(data) >> 8, len(data) & 0xFF]) + data[:6])

  def recv(self, wait_for_one: bool = False):
    out, self.out = self.out, []
    return [[CanData(0x7D8, dat.ljust(8, b"\x00"), 0) for dat in out]]


class TestReadOnce(OpenpilotTestCase):
  def read(self, radar: CanRadar, CP=None) -> dict:
    params = Params()
    params.put_bool(radar_setting.ASK, True, block=True)
    radar_setting.read_once(params, CP or sonata(), radar.recv, radar.send)
    self.assertFalse(params.get_bool(radar_setting.ASK), "only once")
    return params.get(radar_setting.ANSWER)

  def test_answers(self):
    for value, may in ((OFF, True), (ON, False), (OTHER, False)):
      radar = CanRadar(value)
      found = self.read(radar)["found"]
      self.assertEqual(found, {"0xf100": SONATA.hex(), "0x0142": value.hex()})
      self.assertEqual(judge(found)[0], may)
      self.assertEqual({request[0] for request in radar.asked}, {0x10, 0x22}, "it only reads")
      self.assertEqual(radar.session, 1, "and leaves the radar as it was")

  def test_silent_radar(self):
    self.assertEqual(self.read(CanRadar(answers=False))["found"], {})

  def test_a_failure_does_not_stop_the_start(self):
    radar = CanRadar()
    with mock.patch.object(radar, "send", side_effect=RuntimeError):
      self.assertIn("failed", self.read(radar)["why"])

  def test_never_where_the_radar_stays_on(self):
    for flag in (HyundaiFlags.KEEP_RADAR, HyundaiFlags.CAMERA_SCC):
      CP, radar = sonata(), CanRadar()
      CP.flags |= flag.value
      self.assertIn("why", self.read(radar, CP))
      self.assertEqual(radar.asked, [])
    CP = sonata()
    CP.openpilotLongitudinalControl = False
    self.assertFalse(radar_setting.may_ask(CP))
    self.assertEqual(CP.carFingerprint, CAR.HYUNDAI_SONATA)


class TestIgnore(unittest.TestCase):
  def test_the_reports_reach_nobody(self):
    """And then the car's own camera may take their place, which it doesn't next to a radar that is listened to"""
    for ignore in (False, True):
      CP = sonata()
      CP.radarUnavailable = False
      if ignore:
        radar_setting.ignore_points(CP)
      points = [(0, [CanData(0x500 + i, bytes([0, 0, 0x40, 0x10, 0, 0, 0, 0]), 1) for i in range(32)])]
      radar = interfaces[CP.carFingerprint].RadarInterface(CP)
      self.assertEqual(radar.rcp is None, ignore)
      if ignore:
        for _ in range(20):
          seen = radar.update(points)
          self.assertFalse(seen is not None and len(seen.points))
      self.assertEqual(use_camera_objects(CP), ignore)

  def test_other_brands_are_left_alone(self):
    CP = structs.CarParams(brand="toyota", radarUnavailable=False)
    radar_setting.ignore_points(CP)
    self.assertFalse(CP.radarUnavailable)


class Uds:
  """The radar for the tool that changes it. keeps: what it has after a write, by what was written"""

  def __init__(self, value: bytes = OFF, firmware: bytes = SONATA, keeps=None, refuses: bool = False, silent: int = 0):
    self.values, self.keeps, self.refuses = {0xF100: firmware, 0x0142: value}, keeps or {}, refuses
    self.silent, self.busy = silent, 0  # so many requests after a write get no answer
    self.written: list[bytes] = []

  def diagnostic_session_control(self, session):
    assert session == 7
    if self.busy:
      self.busy -= 1
      raise MessageTimeoutError("timeout waiting for response")

  def read_data_by_identifier(self, i):
    return self.values[i]

  def write_data_by_identifier(self, i, value):
    assert i == 0x0142
    self.written.append(value)
    if self.refuses:
      raise NegativeResponseError("no", 0x2E, 0x33)
    self.values[i] = self.keeps.get(value, value)
    self.busy = self.silent


def saved(value: bytes = OFF, firmware: bytes = SONATA) -> dict[str, str]:
  return {"0xf100": firmware.hex(), "0x0142": value.hex()}


class TestChange(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.enterContext(mock.patch.object(radar_points, "READ_BACK_PAUSE", 0))

  def test_it_is_silent_while_it_stores_the_value(self):
    """As in the car on 2026-12-30: the write was taken, the first question after it got no answer, and the change was undone for nothing"""
    uds = Uds(silent=5)
    self.assertIn("done", change(uds, "on", saved()))
    self.assertEqual((uds.written, uds.values[0x0142]), ([ON], ON))
    self.assertIn("done", change(uds, "restore", saved()))
    self.assertEqual(uds.values[0x0142], OFF)

    uds = Uds()
    uds.busy = 1  # before the write, as with the ignition off: nothing is changed
    with self.assertRaisesRegex(Refused, "doesn't answer"):
      change(uds, "on", saved())
    self.assertEqual(uds.written, [])

    uds = Uds(silent=1000)  # for good: nobody knows what it has, so the change is undone and it says so
    with self.assertRaisesRegex(SystemExit, "PROBLEM.*unknown"):
      change(uds, "on", saved())
    self.assertEqual(uds.written, [ON, OFF])

  def test_on_and_back(self):
    uds = Uds()
    self.assertIn("done", change(uds, "on", saved()))
    self.assertEqual(uds.values[0x0142], ON)
    self.assertIn("done", change(uds, "restore", saved()))
    self.assertEqual(uds.values[0x0142], OFF)
    self.assertIn("nothing to do", change(uds, "restore", saved()))
    self.assertEqual(uds.written, [ON, OFF])

  def test_writes_nothing_unless_all_is_known(self):
    for name, uds, original in (("another value", Uds(OTHER), saved(OTHER)), ("already on", Uds(ON), saved(OFF)), ("unknown radar", Uds(firmware=b"new"),
                                saved(firmware=b"new")), ("another radar's values", Uds(), saved(firmware=b"other")), ("nothing saved", Uds(), {})):
      for action in ("on", "restore") if name in ("another radar's values", "nothing saved") else ("on",):
        with self.assertRaises(Refused, msg=name):
          change(uds, action, original)
        self.assertEqual(uds.written, [], name)

  def test_a_value_that_does_not_stick(self):
    uds = Uds(keeps={ON: OTHER})
    with self.assertRaisesRegex(Refused, "is back"):
      change(uds, "on", saved())
    self.assertEqual((uds.written, uds.values[0x0142]), ([ON, OFF], OFF))

    uds = Uds(refuses=True)
    with self.assertRaisesRegex(Refused, "is back"):
      change(uds, "on", saved())

    uds = Uds(keeps={ON: OTHER, OFF: OTHER})  # and can't be brought back
    with self.assertRaisesRegex(SystemExit, "PROBLEM"):
      change(uds, "on", saved())

  def test_only_while_it_stands(self):
    wheels, stopped, engine = (0x386, bytes(8), 0), (0x316, bytes(8), 0), (0x316, bytes([0, 0, 0x20, 0x0B, 0, 0, 0, 0]), 0)
    standing([wheels, stopped])
    # the 2020 Sonata: 0 with the engine off, 914 rpm at idle, as recorded in the car
    standing([wheels, (0x366, bytes(8), 0)])
    with self.assertRaisesRegex(Refused, "engine runs"):
      standing([wheels, (0x366, bytes.fromhex("0e480e0e0c0001"), 0)])
    with self.assertRaisesRegex(Refused, "engine runs"):  # either of them is enough
      standing([wheels, stopped, (0x366, bytes.fromhex("0e480e0e0c0001"), 0)])
    # the wheels' top bits are a counter and a checksum
    standing([(0x386, bytes([0, 0x40, 0, 0x80, 0, 0xC0, 0, 0x40]), 0), stopped])
    for messages in ([], [wheels], [stopped], [wheels, engine], [(0x386, bytes([0, 0, 40, 0, 0, 0, 0, 0]), 0), stopped]):
      with self.assertRaises(Refused):
        standing(messages)

  def test_on_does_not_change_the_driving(self):
    """WhiskersPilot is told to ignore the reports before the radar is told to send them, and only when it may be"""
    stands, runs = [(0x386, bytes(8), 0), (0x316, bytes(8), 0)], [(0x386, bytes(8), 0), (0x316, bytes([0, 0, 0x20, 0x0B, 0, 0, 0, 0]), 0)]
    for action, messages, ignored in (("on", runs, False), ("restore", stands, False), ("on", stands, True)):
      Params().remove(radar_setting.IGNORE)
      uds, panda, ignored_at_write = Uds(OFF if action == "on" else ON), mock.MagicMock(), []

      def write(i, value, before=ignored_at_write, to_radar=uds.write_data_by_identifier):
        before.append(Params().get_bool(radar_setting.IGNORE))
        to_radar(i, value)
      uds.write_data_by_identifier = write
      panda.Panda.return_value.__enter__.return_value.can_recv.return_value = messages
      with tempfile.TemporaryDirectory() as folder, mock.patch.dict("sys.modules", panda=panda), mock.patch("opendbc.car.uds.UdsClient", return_value=uds), \
           mock.patch.object(radar_points, "ORIGINAL", Path(folder) / "original.json"), mock.patch.object(radar_points.subprocess, "run"), \
           mock.patch.object(radar_points.time, "sleep"), mock.patch("builtins.print"):
        radar_points.ORIGINAL.write_text(json.dumps({"found": saved()}))
        if messages is runs:
          with self.assertRaises(Refused):
            radar_points.on_the_car(action, 0)
        else:
          radar_points.on_the_car(action, 0)
      self.assertEqual(ignored_at_write, [] if messages is runs else [ignored])
      self.assertEqual(Params().get_bool(radar_setting.IGNORE), ignored)

  def test_needs_the_word(self):
    for action in ("on", "restore"):
      with mock.patch("sys.argv", ["radar_points.py", action]), mock.patch.object(radar_points, "on_the_car", side_effect=AssertionError), \
           mock.patch("sys.stderr"), self.assertRaises(SystemExit):
        radar_points.main()


if __name__ == "__main__":
  unittest.main()
