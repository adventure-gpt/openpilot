#!/usr/bin/env python3
"""A faster first GPS fix (WhiskersPilot, idea 26).

The 3X's GPS is the one in its Quectel EG25-G modem (Qualcomm), read by qcomgpsd; it has no u-blox chip. Upstream used to hand it Qualcomm's
assistance data ("gpsOneXTRA": where the satellites are, for the next few days) and dropped that when it dropped ModemManager. With
WhiskersFastGps on:

* while parked on Wi-Fi, the file is downloaded from Qualcomm's public server, at most once a day (fetch(), started by upkeep.py)
* before the GPS starts, qcomgpsd hands it to the chip with Quectel's own commands: file upload, then AT+QGPSXTRADATA (inject())

Which commands a firmware takes is only certain on the device, so every step's answer is kept in WhiskersGpsAid. With the setting off, nothing is
downloaded and the chip gets no command from here, except once to switch the assistance off again if it was turned on by us.

How long the first fix took is noted in every case, setting on or off (first_fix()), so that the two can be compared. The receiver keeps its last
position itself; its commands have no way to give it one.

qcomgpsd imports this: nothing here may raise into it, and nothing heavy is imported at the top.
"""
from __future__ import annotations

import fcntl
import os
import sys
import time
from pathlib import Path

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import features
from openpilot.whiskers.cloud_settings import data_folder, write_durably

FEATURE, STATE = "WhiskersFastGps", "WhiskersGpsAid"
FILE = "xtra2.bin"  # the file that Quectel's GNSS application note names for this chip: GPS and GLONASS
URLS = tuple(f"https://xtrapath{n}.izatcloud.net/{FILE}" for n in (1, 2, 3))
SIZES = (5_000, 120_000)  # bytes; around 35 kB
FRESH = 24 * 3600  # download again when it is older
USABLE = 72 * 3600  # never hand older data to the chip
RETRY = 3600
AT_PORT, AT_LOCK = "/dev/modem_at0", "/dev/shm/modem.lock"  # as qcomgpsd
WAITS = 10  # s without a byte until the modem gives up on a file
QUIET = WAITS + 3.0


def folder() -> Path:
  return data_folder() / "whiskers_gps"


def state(params: Params) -> dict:
  saved = params.get(STATE)
  return saved if isinstance(saved, dict) else {}


def note(params: Params, **values) -> None:
  params.put(STATE, state(params) | values, block=True)


def age(now: float | None = None) -> float | None:
  """Seconds since the data was downloaded, None without any."""
  try:
    return (time.time() if now is None else now) - (folder() / FILE).stat().st_mtime  # noqa: TID251
  except OSError:
    return None


def wanted(params: Params, started: bool, now: float | None = None) -> bool:
  """Whether to try a download. Cheap: manager asks every minute."""
  if started or not features.on(params, FEATURE):
    return False
  old = age(now)
  tried = state(params).get("tried", 0)
  return (old is None or old > FRESH) and (time.time() if now is None else now) - tried > RETRY  # noqa: TID251


def on_wifi() -> bool:
  from openpilot.cereal import log
  from openpilot.common.hardware import HARDWARE
  return HARDWARE.get_network_type() in (log.DeviceState.NetworkType.wifi, log.DeviceState.NetworkType.ethernet)


def fetch(params: Params, get=None, wifi=on_wifi) -> bool:
  if not features.on(params, FEATURE) or params.get_bool("NetworkMetered") or not wifi():
    return False
  if get is None:
    import requests
    get = requests.get
  note(params, tried=time.time())  # noqa: TID251
  problem = "no server answered"
  for url in URLS:
    try:
      with get(url, timeout=10, stream=True, headers={"User-Agent": "WhiskersPilot"}) as r:
        r.raise_for_status()
        data = b""
        for chunk in r.iter_content(8192):
          data += chunk
          if len(data) > SIZES[1]:
            break
    except Exception as e:
      problem = f"{type(e).__name__}"
      continue
    if not SIZES[0] <= len(data) <= SIZES[1]:
      problem = f"a file of {len(data)} bytes isn't what was expected"
      continue
    write_durably(folder() / FILE, data)
    note(params, downloaded=time.time(), bytes=len(data), error="")  # noqa: TID251
    return True
  note(params, error=f"download failed: {problem}")
  return False


def let_go(ser, quiet: float = QUIET) -> bool:
  """After an upload that went wrong the modem still waits for the rest of the file, and takes every command from anyone for a part of it, for as long as
  commands come. It gives up when it hears nothing for WAITS seconds. So hold the port and say nothing. Whether the modem said that it gave up."""
  end = time.monotonic() + quiet
  while time.monotonic() < end:
    line = ser.readline().decode("utf-8", errors="replace").strip()
    if line in ("OK", "ERROR") or line.startswith("+CME ERROR"):
      return True
  return False


def free_the_modem(port: str = AT_PORT, lock: str = AT_LOCK, serial=None, quiet: float = QUIET) -> None:
  """For qcomgpsd, when the modem answers nothing: it may be waiting for the rest of a file, whoever began that. Doesn't raise."""
  try:
    if serial is None:
      from openpilot.common.serial import Serial as serial
    with os.fdopen(os.open(lock, os.O_CREAT | os.O_RDWR, 0o666), "r+") as held:
      fcntl.flock(held.fileno(), fcntl.LOCK_EX)
      with serial(port, baudrate=115200, timeout=1) as ser:
        cloudlog.warning(f"the modem didn't answer, it was left alone for a while: {'it was waiting for a file' if let_go(ser, quiet) else 'no change'}")
  except Exception:
    cloudlog.exception("couldn't free the modem")


def upload(data: bytes, name: str, port: str = AT_PORT, lock: str = AT_LOCK, serial=None, timeout: float = 5.0, quiet: float = QUIET) -> None:
  """AT+QFUPL: the modem answers CONNECT, takes exactly that many bytes and answers with their count. The port is held for all of it, and until the
  modem listens to commands again if it goes wrong. On 2026-12-30 it was not: the empty line before CONNECT was taken for no answer, and the modem took
  every command of the next hours for the file. Three starts of the car had no GPS, one of them a drive of 45 minutes."""
  if serial is None:
    from openpilot.common.serial import Serial as serial

  def until(ser, word: str) -> str:
    while True:
      raw = ser.readline()
      if not raw:
        raise TimeoutError(f"no {word} from the modem")
      line = raw.decode("utf-8", errors="replace").strip()  # empty before and after every answer
      if line.startswith(word):
        return line
      if line == "ERROR" or line.startswith("+CME ERROR"):
        raise RuntimeError(line)

  with os.fdopen(os.open(lock, os.O_CREAT | os.O_RDWR, 0o666), "r+") as held:
    fcntl.flock(held.fileno(), fcntl.LOCK_EX)
    with serial(port, baudrate=115200, timeout=timeout) as ser:
      ser.reset_input_buffer()
      try:
        ser.write(f'AT+QFUPL="UFS:{name}",{len(data)},{WAITS}\r'.encode())
        until(ser, "CONNECT")
        ser.write(data)
        took = until(ser, "+QFUPL:")
        until(ser, "OK")
      except RuntimeError:  # the modem's own answer: it listens to commands
        raise
      except Exception:
        let_go(ser, quiet)
        raise
  if took.partition(":")[2].split(",")[0].strip() != str(len(data)):
    raise RuntimeError(f"the modem took {took[:40]} of {len(data)} bytes")


def loaded(answer: str) -> bool:
  """Whether AT+QGPSXTRADATA? says that there is data: "+QGPSXTRADATA: <minutes it is good for>,<from when>"."""
  minutes = answer.partition(":")[2].split(",")[0].strip()
  return answer.startswith("+QGPSXTRADATA:") and minutes.isdigit() and int(minutes) > 0


def inject(params: Params, at_cmd, send=upload, now: float | None = None) -> None:
  """Called by qcomgpsd after it set the time and before it starts the GPS. at_cmd is its own, for single commands. It returns only the lines
  before the modem's OK or ERROR, so whether something worked is asked for afterwards."""
  try:
    if not features.on(params, FEATURE):
      if state(params).get("enabledByUs"):
        at_cmd("AT+QGPSXTRA=0")
        note(params, enabledByUs=False, injected=False)
      return

    note(params, injected=False)
    if "+QGPSXTRA: 1" not in at_cmd("AT+QGPSXTRA?"):
      at_cmd("AT+QGPSXTRA=1")
      took = "+QGPSXTRA: 1" in at_cmd("AT+QGPSXTRA?")
      note(params, enabledByUs=took, error="assistance turned on, it works after the next restart" if took else "the modem refused to turn assistance on")
      return
    old = age(now)
    if old is None or old > USABLE:
      note(params, error="no orbit data that is recent enough" + ("" if old is None else f" ({old / 3600:.0f} hours old)"))
      return
    at_cmd(f'AT+QFDEL="UFS:{FILE}"')  # what is left of an upload that broke off: the modem refuses a name that it has
    send((folder() / FILE).read_bytes(), FILE)
    try:
      at_cmd(f'AT+QGPSXTRADATA="UFS:{FILE}"')
      valid = at_cmd("AT+QGPSXTRADATA?")
    finally:
      at_cmd(f'AT+QFDEL="UFS:{FILE}"')
    if not loaded(valid):
      note(params, error=f"the modem didn't take the data: {valid[:80] or 'no answer'}")
    else:
      note(params, injected=True, error="", validity=valid[:80])
  except Exception as e:
    cloudlog.exception("couldn't hand the GPS its orbit data")
    try:
      note(params, injected=False, error=f"{type(e).__name__}: {e}"[:200])
    except Exception:
      pass


class FirstFix:
  """How long the GPS took, from its start to its first position."""

  def __init__(self, now=time.monotonic):
    self.now, self.began, self.done = now, now(), False

  def update(self, params: Params, has_fix: bool) -> None:
    if self.done or not has_fix:
      return
    self.done = True
    try:
      seconds = round(self.now() - self.began)
      note(params, firstFixSeconds=seconds, fixAt=time.time(), aided=bool(state(params).get("injected")))  # noqa: TID251
      cloudlog.event("whiskers_first_gps_fix", seconds=seconds)
    except Exception:
      cloudlog.exception("couldn't note the first fix")


if __name__ == "__main__":
  if sys.argv[1:] == ["fetch"]:
    os.nice(10)
    fetch(Params())
