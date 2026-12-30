#!/usr/bin/env python3
"""A faster first GPS fix (WhiskersPilot, idea 26).

The 3X's GPS is the one in its Quectel EG25-G modem (Qualcomm), read by qcomgpsd; it has no u-blox chip. Upstream used to hand it Qualcomm's
assistance data ("gpsOneXTRA": where the satellites are, for the next few days) and dropped that when it dropped ModemManager. With
WhiskersFastGps on:

* while parked on Wi-Fi, the file is downloaded from Qualcomm's public server, at most once a day (fetch(), started by upkeep.py)
* right after that, still parked, the chip gets it with Quectel's own commands: file upload, then AT+QGPSXTRADATA (load()). It keeps it for a week

When the car starts, nothing is sent (at_start()): until 2026-12-30 the upload came then, went wrong, and cost three drives their GPS.

Tried on the 3X's own modem that day: it says OK to every file, but takes only the third kind (xtra3), and says ERROR for up to 2 s while it reads one.
So what counts is the date that it gives afterwards. Qualcomm's servers answer the same name with different kinds, so the kind is looked at, too.
With the setting off, nothing is downloaded and the chip gets no command from here, except once to switch the assistance off again if we turned it on.

How long the first fix took is noted in every case, setting on or off (first_fix()), so that the two can be compared. The receiver keeps its last
position itself; its commands have no way to give it one.

qcomgpsd imports this: nothing here may raise into it, and nothing heavy is imported at the top.
"""
from __future__ import annotations

import datetime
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
FILE = "xtra3.bin"  # here and in the modem
URLS = tuple(f"https://xtrapath{n}.izatcloud.net/{name}.bin" for name in ("xtra3gr", "xtra3grcej") for n in (1, 2, 3))
KIND = 3  # the only one that the 3X's modem takes, although Quectel's application note names xtra2.bin
SIZES = (5_000, 120_000)  # bytes; 23 to 48 kB
FRESH = 24 * 3600  # download again when it is older
READS = 6.0  # s until the modem has read a file. It took less than 2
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
  old, saved = age(now), state(params)
  missing = old is None or old > FRESH or saved.get("loaded", 0) < saved.get("downloaded", 0)
  return missing and (time.time() if now is None else now) - saved.get("tried", 0) > RETRY  # noqa: TID251


def on_wifi() -> bool:
  from openpilot.cereal import log
  from openpilot.common.hardware import HARDWARE
  return HARDWARE.get_network_type() in (log.DeviceState.NetworkType.wifi, log.DeviceState.NetworkType.ethernet)


def kind(data: bytes) -> int:
  """1, 2 or 3, as in the names xtra.bin, xtra2.bin and xtra3gr.bin."""
  return data[6] if len(data) > 6 and data[:1] == b"\x01" else 0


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
    if kind(data) != KIND:
      problem = f"a file of kind {kind(data)}, the modem takes only {KIND}"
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


def good_until(answer: str) -> float:
  """What AT+QGPSXTRADATA? says: "+QGPSXTRADATA: <minutes it is good for>,"<from when, UTC>"". 0 if it says nothing."""
  try:
    minutes, _, begins = answer.partition(":")[2].partition(",")
    begins = datetime.datetime.strptime(begins.strip().strip('"'), "%Y/%m/%d,%H:%M:%S").replace(tzinfo=datetime.UTC)
    return begins.timestamp() + int(minutes) * 60
  except ValueError:
    return 0.0


def load(params: Params, at_cmd=None, send=upload, now: float | None = None, sleep=time.sleep) -> bool:
  """Hands the file to the modem, which keeps it. Only while parked. at_cmd is qcomgpsd's. It returns only the lines before the modem's OK or ERROR,
  so whether something worked is asked for afterwards. Doesn't raise."""
  now = time.time() if now is None else now  # noqa: TID251
  try:
    if at_cmd is None:
      from openpilot.system.qcomgpsd.qcomgpsd import at_cmd
    data = (folder() / FILE).read_bytes()
    if not params.get_bool("IsOffroad"):
      note(params, error="the car was started, next time")
      return False
    if "+QGPSXTRA: 1" not in at_cmd("AT+QGPSXTRA?"):
      at_cmd("AT+QGPSXTRA=1")
      took = "+QGPSXTRA: 1" in at_cmd("AT+QGPSXTRA?")
      note(params, enabledByUs=took, error="assistance turned on, it works after the next restart" if took else "the modem refused to turn assistance on")
      return False
    at_cmd(f"AT+QGPSXTRATIME=0,\"{datetime.datetime.fromtimestamp(now, datetime.UTC):%Y/%m/%d,%H:%M:%S}\",1,1,1000")
    at_cmd(f'AT+QFDEL="UFS:{FILE}"')  # what is left of an upload that broke off: the modem refuses a name that it has
    send(data, FILE)
    try:
      at_cmd(f'AT+QGPSXTRADATA="UFS:{FILE}"')
      answer = at_cmd("AT+QGPSXTRADATA?")
      for _ in range(round(READS / 0.5)):
        if answer:
          break
        sleep(0.5)
        answer = at_cmd("AT+QGPSXTRADATA?")
    finally:
      at_cmd(f'AT+QFDEL="UFS:{FILE}"')
    if (until := good_until(answer)) < now + FRESH:
      note(params, error=f"the modem didn't take the data: {answer[:80] or 'no answer'}")
      return False
    note(params, loaded=now, goodUntil=until, error="")
    return True
  except Exception as e:
    cloudlog.exception("couldn't hand the GPS its orbit data")
    try:
      note(params, error=f"{type(e).__name__}: {e}"[:200])
    except Exception:
      pass
    return False


def at_start(params: Params, at_cmd, now: float | None = None) -> None:
  """Called by qcomgpsd before it starts the GPS, which waits for nothing here: with the setting on, the modem isn't even asked. Doesn't raise."""
  try:
    saved = state(params)
    if features.on(params, FEATURE):
      note(params, injected=saved.get("goodUntil", 0) > (time.time() if now is None else now))  # noqa: TID251
    elif saved.get("enabledByUs"):
      at_cmd("AT+QGPSXTRA=0")
      note(params, enabledByUs=False, injected=False)
  except Exception:
    cloudlog.exception("couldn't look after the GPS's orbit data")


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
    if fetch(Params()):
      load(Params())
