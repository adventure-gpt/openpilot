"""Run the real manager for a while where nothing can leave the computer, and print every server that anything on it tries to reach.

  sudo unshare --net --mount python openpilot/whiskers/tests/sealed_manager.py [comma]

The network holds one DNS server, which answers every question with this computer itself. The device has everything comma's services wait
for: an ID it registered with earlier, its key, a prime subscription and a file to upload. "comma" turns them on with the device's own setting,
to show that the setting works, and that the same setup does find them.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ.update(RAYLIB_BACKEND="headless", BIG="1", OFFSCREEN="1", NOBOARD="1")
SECONDS = 15


def seal() -> None:
  subprocess.check_call(["ip", "link", "set", "lo", "up"])
  with tempfile.NamedTemporaryFile("w") as resolver:
    resolver.write("nameserver 127.0.0.1\noptions timeout:1 attempts:1\n")
    resolver.flush()
    subprocess.check_call(["mount", "--bind", resolver.name, os.path.realpath("/etc/resolv.conf")])


def answer_dns() -> None:
  server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
  server.bind(("127.0.0.1", 53))
  while True:
    query, client = server.recvfrom(4096)
    end = query.index(b"\0", 12) + 5
    ipv4 = query[end - 4:end - 2] == b"\0\x01"
    answer = b"\xc0\x0c\0\x01\0\x01\0\0\0\x01\0\x04\x7f\0\0\x01" if ipv4 else b""
    server.sendto(query[:2] + b"\x81\x80\0\x01" + (b"\0\x01" if ipv4 else b"\0\0") + b"\0\0\0\0" + query[12:end] + answer, client)


def prepare(comma: bool) -> None:
  from openpilot.common.hardware.hw import Paths
  from openpilot.common.params import Params
  from openpilot.common.version import terms_version
  from openpilot.whiskers import comma_servers, policy
  params = Params()
  if comma:
    params.put_bool("WhiskersDriverMonitoring", True, block=True)
    comma_servers.choose(params, True, uses=policy.COMMA_USES)
  params.put("DongleId", "0123456789abcdef", block=True)
  params.put("HasAcceptedTerms", terms_version, block=True)
  params.put("PrimeType", 1, block=True)
  keys = Path(Paths.persist_root()) / "comma"
  keys.mkdir(parents=True)
  subprocess.check_call(["ssh-keygen", "-q", "-t", "rsa", "-m", "PEM", "-N", "", "-f", keys / "id_rsa"])
  boot = Path(Paths.log_root()) / "boot"
  boot.mkdir(parents=True)
  (boot / "00000000--0123456789").write_bytes(b"log")


def main(comma: bool) -> None:
  from openpilot.common.params import Params
  from openpilot.common.prefix import OpenpilotPrefix
  from openpilot.system.manager import manager
  from openpilot.tools.whiskers.comma_check import Watch

  seal()
  threading.Thread(target=answer_dns, daemon=True).start()
  watch = Watch()
  watching = True

  def follow() -> None:
    while watching:
      watch.step()
  follower = threading.Thread(target=follow)
  follower.start()

  lookup = socket.getaddrinfo
  with OpenpilotPrefix():
    prepare(comma)
    manager.manager_init()
    threading.Timer(SECONDS, lambda: Params().put_bool("DoReboot", True)).start()  # ends the loop, nothing more
    try:
      manager.manager_thread()
      ran = [process.name for process in manager.managed_processes.values() if process.proc is not None]
    finally:
      manager.manager_cleanup()
  lookup("github.com", 443)  # still watching?
  time.sleep(1)
  watching = False
  follower.join()
  print(json.dumps({"processes": ran, "servers": sorted(watch.names)}))


if __name__ == "__main__":
  main("comma" in sys.argv[1:])
