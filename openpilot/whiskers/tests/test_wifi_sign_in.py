"""system/networkd.py: a Wi-Fi that needs a sign-in, or has no internet, must not take the internet away from cellular. And the message about it."""
import contextlib
import ctypes
import os
import re
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import TestCase, mock, skipUnless

from openpilot.system import networkd
from openpilot.system.networkd import NOTHING, SIGN_IN, Dhcp, Internet, Networkd

INTERNET, HERE, CELLULAR = "198.51.100.1", "10.0.0.1", "10.1.0.1"
OK, PAGE = b"HTTP/1.1 204 No Content\r\n\r\n", b"HTTP/1.0 200 OK\r\n\r\n<html>Welcome"
PORTAL = b"HTTP/1.1 302 Found\r\nLocation: http://10.0.0.1/login\r\n\r\n"


class World:
  """A DNS server and a web server. Over the Wi-Fi they say what `web` and `names` are, over cellular all is well. None: no answer"""
  def __init__(self, address: str = "", web: bytes | None = OK, names: bool = True):
    self.web, self.names, self.asked, self.closed = web, names, [], False
    self.dns = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    self.http = socket.socket()
    self.http.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    self.dns.bind((address, 0 if address else 53))
    self.http.bind((address, 0 if address else 80))
    self.http.listen()
    for work in (self.answer_names, self.answer_pages):
      threading.Thread(target=self.forever, args=(work,), daemon=True).start()

  def forever(self, work):
    while not self.closed:
      with contextlib.suppress(OSError):
        work()

  def answer_names(self):
    q, who = self.dns.recvfrom(512)
    if self.names:
      alias = b"\xc0\x0c" + struct.pack("!HHIH", 5, 1, 60, 6) + b"\x03www\xc0\x0c"  # first another name, as such services have
      self.dns.sendto(q[:2] + b"\x81\x80\0\1\0\2\0\0\0\0" + q[12:] + alias + b"\x03www\xc0\x0c" + struct.pack("!HHIH", 1, 1, 60, 4) +
                      socket.inet_aton(INTERNET), who)

  def answer_pages(self):
    sock, who = self.http.accept()
    with sock:
      said = OK if who[0].startswith("10.1.") else self.web
      self.asked.append((who[0], sock.recv(1000)))
      if said is not None:
        sock.sendall(said)
      else:
        time.sleep(0.5)

  def close(self):
    self.closed = True
    self.dns.close()
    self.http.close()


class TestCheck(TestCase):
  """What check_internet() makes of the answers"""
  def check(self, **how) -> str:
    world = World("127.0.0.1", **how)
    self.addCleanup(world.close)
    ports = {53: world.dns.getsockname()[1], 80: world.http.getsockname()[1]}

    class Local(socket.socket):
      def setsockopt(self, *args):  # it takes root and a wlan0
        assert args == (socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b"wlan0")

      def connect(self, address):
        assert address in ((HERE, 53), (INTERNET, 80)), address
        super().connect(("127.0.0.1", ports[address[1]]))
    with mock.patch.object(networkd.socket, "socket", Local), mock.patch.object(networkd, "CHECK_TIMEOUT", 0.3):
      said = networkd.check_internet("wlan0", [HERE], "connectivitycheck.gstatic.com")
    assert all(b"\r\nHost: connectivitycheck.gstatic.com\r\n" in page for _, page in world.asked)
    return said

  def test_answers(self):
    assert self.check() == ""
    for page in (PORTAL, PAGE, b"HTTP/1.1 511 Network Authentication Required\r\n\r\n", b"HTTP/1.1 402 \r\n\r\n", b"HTTP/1.1 2040\r\n\r\n",
                 b"hello, dear guest"):
      assert self.check(web=page) == SIGN_IN, page
    assert self.check(web=None) == NOTHING and self.check(web=b"") == NOTHING and self.check(names=False) == NOTHING

  def test_a_broken_name_server(self):
    for reply in (b"", b"\0" * 5, b"\0" * 12, b"\0\0\x81\x80\0\1\xff\xff" + bytes(40), b"\xff" * 300):
      sock = mock.MagicMock()
      sock.__enter__.return_value = sock
      sock.send.side_effect = lambda q, reply=reply, sock=sock: setattr(sock.recv, "return_value", q[:2] + reply[2:])
      with mock.patch.object(networkd, "on_iface", return_value=sock):
        assert networkd.check_internet("wlan0", [HERE, HERE], "a.b") == NOTHING, reply


class TestDecision(TestCase):
  def setUp(self):
    self.now, self.asked = 1000.0, []
    self.internet = Internet()
    off = Path(tempfile.mkdtemp()) / "off"
    for patch in (mock.patch.object(networkd.time, "monotonic", lambda: self.now), mock.patch.object(networkd, "log"),
                  mock.patch.object(networkd, "WIFI_CHECK", off)):
      patch.start()
      self.addCleanup(patch.stop)
    self.off = off

  def live(self, seconds: float, answers) -> list[str]:
    """A step every second. answers: by host, or for all of them. The state after each"""
    states = []

    def check(iface, dns, host):
      self.asked.append((self.now, host))
      return answers[host] if isinstance(answers, dict) else answers
    with mock.patch.object(networkd, "check_internet", check):
      for _ in range(round(seconds)):
        self.internet.step("wlan0", [HERE])
        if self.internet.thread is not None:
          self.internet.thread.join()
        states.append(self.internet.state)
        self.now += 1
    return states

  def test_a_portal_and_the_way_back(self):
    states = self.live(30, SIGN_IN)
    assert states.index(SIGN_IN) <= 4 and set(states[4:]) == {SIGN_IN}
    states = self.live(60, "")
    assert "" in states[:20] and set(states[20:]) == {""}, "signed in"

  def test_one_bad_answer_changes_nothing(self):
    self.live(5, "")
    self.internet.answers, self.internet.next = [NOTHING], 0.0
    assert set(self.live(120, "")) == {""}

  def test_one_service_is_blocked(self):
    first, second = networkd.CHECKS
    assert set(self.live(600, {first: SIGN_IN, second: ""})) == {""}
    assert self.asked[-1][1] == second

  def test_it_asks_seldom(self):
    self.live(3600, "")
    assert len(self.asked) <= 61
    self.asked.clear()
    self.live(3600, NOTHING)
    assert len(self.asked) <= 3600 / 15 + 3

  def test_the_setting(self):
    self.live(30, SIGN_IN)
    self.off.write_bytes(b"0")
    assert self.live(20, SIGN_IN)[-1] == ""
    self.asked.clear()
    self.live(20, SIGN_IN)
    assert self.asked == []
    self.off.write_bytes(b"1")
    assert self.live(20, SIGN_IN)[-1] == SIGN_IN

  def test_a_slow_answer_holds_nobody_up(self):
    go = threading.Event()
    with mock.patch.object(networkd, "check_internet", lambda *_: go.wait(5) and ""):
      for _ in range(50):
        self.internet.step("wlan0", [HERE])
      thread = self.internet.thread
      assert thread is not None and thread.is_alive() and self.internet.state == ""
      go.set()
      thread.join()

  def test_told(self):
    """What selfdrived and the screen get"""
    with tempfile.TemporaryDirectory() as folder, mock.patch.object(networkd, "WIFI_INTERNET", Path(folder) / "wifi_internet"):
      daemon = object.__new__(Networkd)
      daemon.told_internet = ""
      dhcp: Any = SimpleNamespace(bound="10.0.0.2", router=HERE, default_metric="600", internet=SimpleNamespace(state=SIGN_IN))
      daemon.leases = {"wlan0": dhcp}
      daemon.tell_internet()
      assert networkd.WIFI_INTERNET.read_text() == "sign-in" == daemon.wifi_internet()
      dhcp.default_metric = "2000"
      daemon.tell_internet()
      assert networkd.WIFI_INTERNET.read_text() == "sign-in other"
      daemon.leases = {}
      daemon.tell_internet()
      assert networkd.WIFI_INTERNET.read_text() == "" == daemon.wifi_internet()


class TestMessage(TestCase):
  def drive(self, source, seconds: float, state: str, folder: str) -> tuple[float, str]:
    from openpilot.whiskers import wifi_sign_in
    file, on, text, shown = Path(folder) / "wifi_internet", 0, "", ""
    file.write_text(state)
    with mock.patch.object(wifi_sign_in, "WIFI_INTERNET", file):
      source.read_settings(mock.Mock())
      for _ in range(round(seconds * 100)):
        alert = source.update(None, None, False, shown, False)
        shown = alert.alert_type if alert is not None else ""
        on += bool(shown)
        text = alert.alert_text_1 + ". " + alert.alert_text_2 if alert is not None else text
    return on / 100, text

  def test_once_and_plain(self):
    from openpilot.whiskers.wifi_sign_in import WifiSignIn
    with tempfile.TemporaryDirectory() as folder:
      for state, said in (("sign-in other", "Wi-Fi Needs a Sign-In. Using cellular until then"), ("sign-in", "Wi-Fi Needs a Sign-In. No internet until then")):
        source = WifiSignIn()
        assert self.drive(source, 10, "", folder)[0] == 0 and self.drive(source, 10, "nothing other", folder)[0] == 0
        on, text = self.drive(source, 30, state, folder)
        assert abs(on - 6) < 0.1 and text == said
        assert self.drive(source, 60, state, folder)[0] == 0, "once in a drive"

  def test_without_networkd(self):
    from openpilot.whiskers import wifi_sign_in
    with mock.patch.object(wifi_sign_in, "WIFI_INTERNET", Path("/nowhere/wifi_internet")):
      source = wifi_sign_in.WifiSignIn()
      source.read_settings(mock.Mock())
      assert source.update(None, None, False, "", False) is None


# *** the real thing: Linux's own routes, with a restaurant's Wi-Fi on one side and cellular on the other ***

def ip(*args: str):
  subprocess.run(["ip", *args], check=True, capture_output=True, text=True)


def new_network(user: bool):
  if ctypes.CDLL(None, use_errno=True).unshare(0x40000000 | (0x10000000 if user else 0)):  # CLONE_NEWNET, CLONE_NEWUSER
    raise OSError(ctypes.get_errno(), "no network of our own")


def the_others(ready: int, go: int, modes: int):
  """The process at the other end of both cables"""
  os.write(ready, b"1")
  os.read(go, 1)
  for link, address in (("w0", HERE), ("p0", CELLULAR)):
    ip("addr", "add", f"{address}/24", "dev", link)
    ip("link", "set", link, "up")
  ip("link", "set", "lo", "up")
  ip("addr", "add", f"{INTERNET}/32", "dev", "lo")
  world = World()
  os.write(ready, b"2")
  while mode := os.read(modes, 1):
    world.web, world.names = {b"p": (PORTAL, True), b"i": (OK, True), b"n": (None, False)}[mode]


def way_out() -> str:
  """Our own address in what every other program does: a plain connection to the internet"""
  with socket.create_connection((INTERNET, 80), 2) as sock:
    return sock.getsockname()[0]


def scenario():
  if os.getuid():
    uid, gid = os.getuid(), os.getgid()
    new_network(user=True)
    Path("/proc/self/setgroups").write_text("deny")
    Path("/proc/self/uid_map").write_text(f"0 {uid} 1")
    Path("/proc/self/gid_map").write_text(f"0 {gid} 1")
  else:
    new_network(user=False)
  (ready, ready_), (go, go_), (modes, modes_) = os.pipe(), os.pipe(), os.pipe()
  if not (pid := os.fork()):
    os.close(modes_)
    new_network(user=False)
    the_others(ready_, go, modes)
    os._exit(0)
  os.read(ready, 1)
  for link, other in (("wlan0", "w0"), ("ppp0", "p0")):
    ip("link", "add", link, "type", "veth", "peer", "name", other)
    ip("link", "set", other, "netns", str(pid))
    ip("link", "set", link, "up")
  os.write(go_, b"1")
  os.read(ready, 1)
  ip("addr", "add", "10.1.0.2/24", "dev", "ppp0")
  print("SUPPORTED", flush=True)

  names: list[list[str]] = []
  for name, value in (("set_dns", lambda iface, servers: names.append(servers)), ("CHECK_TIMEOUT", 0.4), ("CHECK_PERIOD", 0.3), ("CHECK_AGAIN", 0.2),
                      ("CONFIRM", 0.05), ("WIFI_CHECK", Path("/nowhere"))):
    setattr(networkd, name, value)

  def cellular(on: bool):
    ip("route", *(("add", "default", "via", CELLULAR) if on else ("del", "default")), "dev", "ppp0", "metric", "1000")

  with mock.patch.object(Path, "read_text", return_value="02:00:00:00:00:02"):  # /sys is still the computer's
    dhcp = Dhcp("wlan0", "")
  setattr(dhcp, "ask", lambda *_, **__: setattr(dhcp, "next_send", float("inf")))  # noqa: B010  # the address comes from here, not from a router
  dhcp.next_send, dhcp.expires = float("inf"), float("inf")
  lease = {1: b"\xff\xff\xff\0", 3: socket.inet_aton(HERE), 6: socket.inet_aton(HERE)}

  def until(what: str, mode: bytes | None, address: str, state: str):
    if mode:
      os.write(modes_, mode)
    end = time.monotonic() + 8
    while True:
      dhcp.step()
      out = way_out()
      if (out, dhcp.internet.state) == (address, state) and names[-1] == ([HERE] if address == "10.0.0.2" else []):
        break
      assert time.monotonic() < end, f"{what}: {out} {dhcp.internet.state!r} {names[-1]} {subprocess.check_output(['ip', 'route'], text=True)}"
      time.sleep(0.02)
    routes = re.findall(r"^default .*dev wlan0.*metric (\d+)", subprocess.check_output(["ip", "route"], text=True), flags=re.M)
    assert routes == ["600" if address == "10.0.0.2" else "2000"], (what, routes)
    print("ok:", what, flush=True)

  os.write(modes_, b"p")
  cellular(True)
  assert way_out() == "10.1.0.2"
  dhcp.apply("10.0.0.2", lease)
  assert way_out() == "10.0.0.2", "as before: every Wi-Fi goes first"
  until("a portal: cellular is used", None, "10.1.0.2", SIGN_IN)
  dhcp.apply("10.0.0.2", lease)
  until("the lease is renewed: still cellular", None, "10.1.0.2", SIGN_IN)
  cellular(False)
  until("no cellular: the Wi-Fi is better than nothing", None, "10.0.0.2", SIGN_IN)
  cellular(True)
  until("cellular is back", None, "10.1.0.2", SIGN_IN)
  until("signed in: Wi-Fi again", b"i", "10.0.0.2", "")
  until("the Wi-Fi's own internet fails", b"n", "10.1.0.2", NOTHING)
  until("and works again", b"i", "10.0.0.2", "")
  until("the sign-in has run out", b"p", "10.1.0.2", SIGN_IN)
  networkd.WIFI_CHECK = Path(sys.argv[2])
  until("turned off in Settings", None, "10.0.0.2", "")
  os.close(modes_)
  print("DONE", flush=True)


class TestRoutes(TestCase):
  @skipUnless(sys.platform == "linux", "Linux's routes")
  def test_which_way_it_goes(self):
    with tempfile.NamedTemporaryFile() as off:
      off.write(b"0")
      off.flush()
      command = [sys.executable, "-m", "openpilot.whiskers.tests.test_wifi_sign_in", "scenario", off.name]
      p = subprocess.run(command, capture_output=True, text=True, timeout=100)
    if "SUPPORTED" not in p.stdout:
      self.skipTest(f"no networks of our own on this computer: {p.stderr[-200:]}")
    print(p.stdout)
    self.assertIn("DONE", p.stdout, p.stderr[-3000:])


if __name__ == "__main__":
  scenario()
