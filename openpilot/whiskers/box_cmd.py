#!/usr/bin/env python3
"""Commands for the EPS speed box from the 3X, over the car's CAN (WhiskersPilot). Only in Park, standing and not engaged.

  cd /data/openpilot && PYTHONPATH=$PWD /usr/local/venv/bin/python openpilot/whiskers/box_cmd.py status
  ... level 0-5 | vs 0-1 | cap 0-65 | sim today KMH | sim box KMH | sim off

The car has to be switched on, in Park: with the car off there is no CAN for the box to hear. Ends with 0 only if the box itself says it is done.

No message more on the bus, and no change to panda: openpilot sends 0x4A2 (the radar's "I am here", 2 bytes, 01 00) twice a second anyway, and 13 of its 16
bits mean nothing. A command is four of these in a row: 09 E6, 11 what and ticket, 19 value, 21 checksum. card puts them in (BoxSender), nobody else may send.
The DBC names the camera and the brakes as its readers, not the power steering, and the bits that they read stay as they are. The box answers with four
messages of 0x6B0, an address that nothing in this car uses, on the car's side only. Its side: remote.h in the box's firmware, from v4 on.
"""
from __future__ import annotations

import sys
import time

from opendbc.car.can_definitions import CanData

COMMAND = "WhiskersBoxCommand"       # param, {"op", "value", "ticket", "at"}: only card reads it, and only once
CARRIER, ANSWER = 0x4A2, 0x6B0
USUAL, MAGIC = 1, 0xE6
OPS = {"status": 1, "level": 2, "vs": 3, "cap": 4, "sim today": 5, "sim box": 6, "sim off": 7}
MOST = {"level": 5, "vs": 1, "cap": 65, "sim today": 80, "sim box": 80}
FRESH = 5.0                          # s after which a command that nobody took is no longer wanted
WAIT = 20.0                          # s: two for the command, and the box may have to connect first, or to connect again after it has saved
SENT = 128                           # what panda adds to the bus of a message it sent

SAID = ("done", "no: the box doesn't know this command", "no: out of range", "no: angle steering is being asked for right now. Wait until the wheel is let go",
        "no: sim needs the box connected, Park, standing and no angle steering")
STATES = ("WAITING (original wiring)", "TESTING RELAY", "TESTING DROP", "CONNECTED", "LOCKED OUT (original wiring)")
WHYS = ("-", "car silent", "EPS silent", "bus error", "queue too slow", "relay did not pull in", "relay did not drop out",
        "dropped 3 times", "the board stood still")
SIMS = ("off", "today", "box")


def crc(data: bytes) -> int:
  c = 0xFF
  for byte in data:
    c ^= byte
    for _ in range(8):
      c = ((c << 1) ^ 0x1D) & 0xFF if c & 0x80 else (c << 1) & 0xFF
  return c ^ 0xFF


def frames(op: int, value: int, ticket: int) -> list[bytes]:
  said = bytes([MAGIC, op << 4 | ticket, value])
  return [bytes([USUAL | part << 3, byte]) for part, byte in enumerate([*said, crc(said)], 1)]


def parse(words: list[str]) -> tuple[int, int]:
  """What the box takes over USB, in the same words. ValueError for everything else"""
  name, rest = " ".join(words), []
  if name not in ("status", "sim off"):
    name, rest = " ".join(words[:-1]), words[-1:]
    if name not in MOST or not rest or not (rest[0].isascii() and rest[0].isdigit()) or int(rest[0]) > MOST[name]:
      raise ValueError("status | level 0-5 | vs 0-1 | cap 0-65 | sim today 0-80 | sim box 0-80 | sim off   (bench and freeze only over USB)")
  return OPS[name], int(rest[0]) if rest else 0


class BoxSender:
  """In card. poll() in its thread for params, update() in its loop"""
  def __init__(self):
    self.parked = False
    self.parts: list[bytes] = []

  def poll(self, params) -> None:
    if self.parts or not self.parked:
      return
    try:
      command = params.get(COMMAND)
      if command:
        params.remove(COMMAND)
        if 0 <= time.monotonic() - command["at"] < FRESH:
          self.parts = frames(command["op"], command["value"], command["ticket"])
    except Exception:  # card's thread has other things to do, and a wrong command is no command
      params.remove(COMMAND)

  def update(self, CS, engaged: bool, can_sends: list) -> list:
    """The same messages, one of them perhaps with a part of a command in it"""
    self.parked = bool(CS.standstill) and str(CS.gearShifter) == "park" and not engaged
    if not self.parked:
      self.parts = []
    parts = self.parts
    if parts:
      for i, m in enumerate(can_sends):
        if m[0] == CARRIER and m[2] == 0 and len(m[1]) == 2:
          can_sends[i] = CanData(CARRIER, parts.pop(0), 0)
          break
    return can_sends


def describe(pages: dict[int, bytes]) -> str:
  """As the box's own status line. All four pages"""
  a, b, c, d = (pages[i] for i in range(4))

  def word(page: bytes, at: int) -> int:
    return int.from_bytes(page[at:at + 2], "little")

  def name(names: tuple[str, ...], i: int) -> str:
    return names[i] if i < len(names) else f"? ({i})"

  lines = [f"v{a[2]} | {name(STATES, a[5])} | reason {name(WHYS, a[6])} | level {b[2]} vs {b[3]} cap {b[4]} km/h | sim {name(SIMS, a[7])}" +
           (f" {b[5]} km/h" if a[7] else ""),
           f"EPS state {b[6]} lamp {b[7] & 3}" + (", angle steering asked for" if b[7] & 0x20 else "") +
           (", the box changes messages now" if b[7] & 0x40 else "") + " | drop test " +
           (f"{word(c, 2)} us" if b[7] & 0x10 else "not done") + f" | worst delay to EPS {word(c, 4)} us, to car {word(c, 6)} us, lost {d[2]}"]
  if d[5]:
    lines.append(f"EPS left 5 {d[5]} times since power-up, the last time 5 -> {d[3] >> 4} lamp {d[4]}, first 0 was {word(d, 6)} ms before")
  return "\n".join(lines)


def listen(can, op: int, value: int, ticket: int, wait: float = WAIT, clock=time.monotonic) -> tuple[bool, str]:
  """can() gives the next messages, as (address, data, bus)"""
  ours, wanted, pages = bytes([op << 4 | ticket]), frames(op, value, ticket), {}
  end, sent = clock() + wait, 0
  while clock() < end:
    for address, data, bus in can():
      data = bytes(data)
      if address == CARRIER and bus == SENT:
        if sent < 4:
          sent = sent + 1 if data == wanted[sent] else int(data == wanted[0])
      elif address == ANSWER and bus == 0 and len(data) == 8 and data[0] >> 4 == 0xE and data[1:2] == ours:
        pages[data[0] & 0xF] = data
        if all(i in pages for i in range(4)):
          said = pages[0][4]
          return said == 0 and pages[0][3] == value, (SAID[said] if said < len(SAID) else f"no: reason {said}") + "\n" + describe(pages)
  if pages:
    return False, "only a part of the answer came. Ask for the status"
  if sent >= 4:
    return False, "the 3X sent it, but the box didn't answer: no power, not CONNECTED (it may have done it), or firmware before v4. Ask for the status"
  return False, "the command didn't get onto the bus: WhiskersPilot has to control the gas and brakes (0x4A2 is only sent then), and the car has to stay in Park"


def main(words: list[str]) -> int:
  try:
    op, value = parse(words)
  except ValueError as e:
    print(e)
    return 2
  from openpilot.cereal import messaging
  from openpilot.common.params import Params
  states, can = messaging.sub_sock("carState", timeout=3000, conflate=True), messaging.sub_sock("can", timeout=100)
  CS = messaging.recv_one(states)
  if CS is None:
    print("nothing sent: the car is off. Switch it on, in Park")
    return 1
  if not CS.carState.standstill or str(CS.carState.gearShifter) != "park":
    print("nothing sent: only in Park, standing")
    return 1
  messaging.drain_sock(can)
  ticket = int(time.monotonic()) % 15 + 1
  Params().put(COMMAND, {"op": op, "value": value, "ticket": ticket, "at": time.monotonic()}, block=True)
  done, text = listen(lambda: [(m.address, m.dat, m.src) for event in messaging.drain_sock(can, wait_for_one=True) for m in event.can], op, value, ticket)
  print(text)
  return 0 if done else 1


if __name__ == "__main__":
  sys.exit(main(sys.argv[1:]))
