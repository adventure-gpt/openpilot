"""A SIM chip with made-up eSIMs, and a camera with a code in front of it: for the eSIM page's tests and pictures, without a 3X or a carrier."""
import threading
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest import mock

import numpy as np

from openpilot.cereal.visionipc import VisionStreamType
from openpilot.common.esim.base import WEBBING_ICCID_PREFIX, LPABase, LPAError, Profile

WEBBING = Profile(WEBBING_ICCID_PREFIX + "0000000000017", "", True, "Webbing")  # what a 3X comes with
TRAVEL = Profile("89000000000000000025", "", False, "Example Travel")
HOME = Profile("89000000000000000033", "Home Plan", False, "Example Mobile")
NEW = Profile("89000000000000000041", "", False, "Example Wireless")

WIDTH, HEIGHT = 1928, 1208  # the 3X's cabin camera


class FakeSim(LPABase):
  """Does what common/esim/lpa.py does, to a list."""

  def __init__(self, *profiles: Profile, euicc: bool = True, offers: dict[str, Profile] | None = None):
    self.profiles = [replace(p) for p in profiles]
    self.euicc = euicc
    self.offers = offers or {}  # activation code: what the carrier's server gives for it
    self.error: Exception | None = None  # of the next thing that is asked for
    self.silent = False
    self.connected = True
    self.modem: dict | None = {}  # what its modem says differently, and None if it says nothing
    self.done: list[tuple[str, ...]] = []  # every change, in order
    self.notified = 0
    self.free = threading.Event()  # cleared, it is as slow as the real one
    self.free.set()

  def _change(self, *what: str) -> None:
    assert self.free.wait(20)
    if self.error is not None:
      error, self.error = self.error, None
      raise error
    self.done.append(what)

  def _find(self, iccid: str) -> Profile:
    found = next((p for p in self.profiles if p.iccid == iccid), None)
    if found is None:
      raise LPAError(f"profile {iccid} not found")
    return found

  def is_euicc(self) -> bool:
    if self.silent:
      raise TimeoutError("AT command timed out")
    return self.euicc

  def list_profiles(self) -> list[Profile]:
    return [replace(p) for p in self.profiles]

  def get_active_profile(self) -> Profile | None:
    return next((replace(p) for p in self.profiles if p.enabled), None)

  def switch_profile(self, iccid: str) -> None:
    self._change("switch", iccid)
    self._find(iccid)
    for p in self.profiles:
      p.enabled = p.iccid == iccid

  def delete_profile(self, iccid: str) -> None:
    if self._find(iccid).is_comma:
      raise LPAError("refusing to delete a comma profile")
    self._change("delete", iccid)
    self.profiles = [p for p in self.profiles if p.iccid != iccid]

  def nickname_profile(self, iccid: str, nickname: str) -> None:
    self._change("rename", iccid, nickname)
    self._find(iccid).nickname = nickname

  def download_profile(self, qr: str, nickname: str | None = None) -> None:
    self._change("download", qr)
    self.profiles.append(replace(self.offers[qr], nickname=nickname or ""))

  def process_notifications(self) -> None:
    self.notified += 1

  def modem_state(self) -> dict:
    """What AGNOS's modem.py writes down, for the eSIM that is in use."""
    if self.modem is None:
      return {}
    active = self.get_active_profile()
    if not self.euicc:  # an ordinary SIM card
      active = HOME
    state = {"iccid": active.iccid if active else "", "imei": "490154203237518", "signal_quality": 0, "network_type": "unknown", "operator": "",
             "registration": "not_registered", "state": "SEARCHING", "connected": False, "ip_address": ""}
    if self.connected and active is not None and not active.is_comma:
      state |= {"signal_quality": 71, "network_type": "lte", "operator": active.provider, "registration": "home", "state": "CONNECTED", "connected": True,
                "ip_address": "10.0.0.2"}
    return state | self.modem


@contextmanager
def installed(sim: FakeSim):
  """In place of this device's own, for every CellularManager that hasn't asked for it yet."""
  hardware = SimpleNamespace(get_sim_lpa=lambda: sim, get_modem_state=sim.modem_state)
  # the real chip needs a second of peace after each change
  with mock.patch("openpilot.system.ui.lib.cellular_manager.HARDWARE", hardware), \
       mock.patch("openpilot.common.esim.esim.time", SimpleNamespace(sleep=lambda seconds: None)):
    yield sim


class FakeCamera:
  """camerad's cabin camera, showing whatever it is given."""

  def __init__(self):
    from msgq.visionipc import VisionIpcServer
    from openpilot.system.camerad.cameras.nv12_info import get_nv12_info
    self._stride, self._y_height, _, self._size = get_nv12_info(WIDTH, HEIGHT)
    self._server = VisionIpcServer("camerad")
    self._server.create_buffers_with_sizes(VisionStreamType.VISION_STREAM_CABIN, 4, WIDTH, HEIGHT, self._size, self._stride, self._stride * self._y_height)
    self._server.start_listener()
    self._frame = 0

  def show(self, code: np.ndarray | None) -> None:
    """One picture. The code is gray values, for example from openpilot.common.tests.test_qrcode.render."""
    picture = np.full(self._size, 128, np.uint8)
    y = picture[:self._stride * self._y_height].reshape(self._y_height, self._stride)
    y[:HEIGHT, :WIDTH] = np.linspace(50, 95, WIDTH, dtype=np.uint8)
    if code is not None:
      top, left = (HEIGHT - code.shape[0]) // 2 + 40, (WIDTH - code.shape[1]) // 2 - 90
      y[top:top + code.shape[0], left:left + code.shape[1]] = code // 255 * 190 + 30
    self._frame += 1
    self._server.send(VisionStreamType.VISION_STREAM_CABIN, picture.tobytes(), self._frame, self._frame * 50_000_000, self._frame * 50_000_000)
