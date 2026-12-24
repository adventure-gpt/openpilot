"""system/networkd.py: a phone's Wi-Fi hotspot is a data plan, so it counts as metered unless Settings, Network says otherwise."""
import socket
import time
from types import SimpleNamespace
from unittest import TestCase, mock

from openpilot.system import networkd
from openpilot.system.networkd import ACK, REQUEST, Dhcp, Networkd

ANDROID = {43: b"ANDROID_METERED"}


def answer(ip: str, xid: bytes, options: dict[int, bytes]) -> bytes:
  """What a router says to a request for an address, with its IP and UDP headers."""
  options = {53: bytes([ACK]), 1: b"\xff\xff\xff\x00", 54: b"\x01\x01\x01\x01", 51: (3600).to_bytes(4, "big"), **options}
  bootp = b"\x02\x01\x06\x00" + xid + bytes(8) + socket.inet_aton(ip) + bytes(216) + b"\x63\x82\x53\x63"
  return b"\x45" + bytes(27) + bootp + b"".join(bytes([k, len(v)]) + v for k, v in options.items()) + b"\xff"


def lease(ip: str, options: dict[int, bytes]) -> Dhcp:
  """A lease as that router gave it."""
  dhcp = object.__new__(Dhcp)
  dhcp.iface, dhcp.bound, dhcp.expires, dhcp.phone, dhcp.started = "wlan0", "", 0., False, time.monotonic()
  dhcp.ask(REQUEST, {50: socket.inet_aton(ip)}, xid=b"\x01\x02\x03\x04")
  dhcp.sock = SimpleNamespace(recvfrom=lambda size: (answer(ip, dhcp.xid, options), ("wlan0", 0x0800, 0, 1, bytes(6))))

  def apply(ip, opts):
    dhcp.bound = ip
  with mock.patch.object(dhcp, "apply", apply):
    dhcp.receive()
  assert dhcp.bound == ip
  return dhcp


class FakeSupplicant:
  def __init__(self, id_str: str | None):
    self.id_str, self.unread, self.asked = id_str, [], []

  def status(self) -> dict[str, str]:
    return {"wpa_state": "COMPLETED", "id": "3", "ssid": "Example", "mode": "station"} | ({"id_str": self.id_str} if self.id_str else {})

  def request(self, cmd: str) -> str:
    self.asked.append(cmd)
    if cmd.startswith("SET_NETWORK 3 id_str "):
      self.id_str = cmd.split('"')[1]
    return "OK\n"


class TestPhoneHotspot(TestCase):
  def test_which_ones(self):
    for ip, options, phone in (("192.168.1.20", {}, False), ("172.20.11.4", {}, False), ("10.0.0.2", {43: b"\x01\x04abcd"}, False),
                               ("192.168.43.77", ANDROID, True), ("10.121.7.33", ANDROID, True), ("172.20.10.2", {}, True)):
      assert lease(ip, options).phone is phone, (ip, options)

  def metered(self, dhcp: Dhcp, chosen: str | None) -> tuple[int, list[str]]:
    daemon = object.__new__(Networkd)
    daemon.ctrl = FakeSupplicant(chosen)
    daemon.saved, daemon.network, daemon.leases = {}, "3", {networkd.IFACE: dhcp}
    daemon.hotspot = daemon.dnsmasq = daemon.attempt = None
    daemon.last_scan = daemon.no_address_since = time.monotonic()
    daemon.enable_at, daemon.clients, daemon.only_looked, daemon.temporary = float("inf"), {}, False, None
    with mock.patch.object(networkd, "log"):
      daemon.wifi()
      daemon.wifi()
    return daemon.metered, daemon.ctrl.asked

  def test_metered_unless_chosen(self):
    phone, home = lease("172.20.10.2", {}), lease("192.168.1.20", {})
    marked = ['SET_NETWORK 3 id_str "1"']  # where hardware.py reads it, and only once
    assert self.metered(phone, None) == (1, marked) and self.metered(phone, "0") == (1, marked)
    assert self.metered(phone, "2") == (2, []), "marked as unmetered"
    assert self.metered(phone, "1") == (1, []) and self.metered(home, None) == (0, [])
