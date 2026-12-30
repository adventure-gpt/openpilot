"""Reads the Sonata's own emergency braking (AEB) from its CAN messages (WhiskersPilot).

Only reads: for the logs (researchd.py) and for tools/whiskers/aeb_check.py. FCA11 comes from the radar and is what its AEB asks for, TCS13 is
what the brakes say back. What else is known about them is in docs/whiskerspilot/AEB.md.
"""
from __future__ import annotations

from collections.abc import Iterable
from functools import cache

from opendbc.can.dbc import DBC
from opendbc.car.hyundai.values import HyundaiFlags

SCC11, SCC12, FCA11, FCA12, TCS13, ESP12 = 0x420, 0x421, 0x38D, 0x483, 0x394, 0x220
CAR, CAMERA, SENT = 0, 2, 128  # bus numbers in the log; what WhiskersPilot sent comes back as 128
STATUS_ON = 2  # FCA_Status
GRAVITY = 9.81
SILENT_AFTER = 1.0  # seconds. FCA11 comes 50 times a second


@cache
def signals(addr: int):
  return next(m.sigs for m in DBC("hyundai_can_generated").msgs.values() if m.address == addr)


def value(addr: int, name: str, dat: bytes) -> int:
  """As it is in the message, without scale and offset."""
  s = signals(addr)[name]
  return (int.from_bytes(dat, "little") >> s.lsb) & ((1 << s.size) - 1)


def physical(addr: int, name: str, dat: bytes) -> float:
  s = signals(addr)[name]
  return value(addr, name, dat) * s.factor + s.offset


def understood(CP) -> bool:
  """Not HyundaiFlags.USE_FCA: that is missing when the radar was silent while the car was being recognized, which is worth knowing too."""
  return CP.brand == "hyundai" and not CP.flags & HyundaiFlags.CANFD


def switched_off(CP) -> bool:
  """WhiskersPilot keeps the car's own emergency braking off for as long as the car is on, engaged or not: it silences the radar that sends it, see
  disable_ecu in opendbc's Hyundai interface. Not with a radar gateway, or with the radar on the camera's side of the harness (AEB.md)."""
  return understood(CP) and CP.openpilotLongitudinalControl and not CP.flags & (HyundaiFlags.CAMERA_SCC | HyundaiFlags.KEEP_RADAR)


class FactoryAeb:
  """The state of the car's AEB. Feed it every frame; fill() writes a whiskersFactoryAeb message and starts over with what only lasts a moment."""

  def __init__(self, CP, now: float):
    radar = CAMERA if CP.flags & HyundaiFlags.CAMERA_SCC else CAR
    self.watched = {(FCA11, radar), (SCC11, radar), (SCC12, radar), (TCS13, CAR), (ESP12, CAR)}
    self.last = {addr: bytes(8) for addr in (SCC11, SCC12, FCA11, TCS13, ESP12)}
    self.heard_at = now
    self.heard = False
    self._start_over()

  def _start_over(self) -> None:
    self.frames = self.warning = self.fault = self.brakes_state = 0
    self.deceleration = self.pressure = 0.0
    self.braking = self.acknowledged = self.sent = False

  def update(self, packets: Iterable, now: float) -> None:
    """packets: from can_capnp_to_list, each a time and the frames, which are an address, data and a bus."""
    for _, frames in packets:
      for addr, dat, src in frames:
        if (addr, src) in self.watched:
          self.last[addr] = dat
          if addr == FCA11:
            self.heard, self.heard_at = True, now
            self.frames += 1
            self.warning = max(self.warning, value(FCA11, "CF_VSM_Warn", dat))
            self.fault = max(self.fault, value(FCA11, "FCA_Failinfo", dat))
            if value(FCA11, "FCA_CmdAct", dat) or value(FCA11, "CF_VSM_DecCmdAct", dat):
              self.braking = True
              self.deceleration = max(self.deceleration, physical(FCA11, "CR_VSM_DecCmd", dat) * GRAVITY)
          elif addr == TCS13:
            self.acknowledged |= bool(value(TCS13, "FCA_ACK", dat))
            self.brakes_state = max(self.brakes_state, value(TCS13, "ACCEnable", dat))
          elif addr == ESP12:
            self.pressure = max(self.pressure, physical(ESP12, "CYL_PRES", dat))
        elif addr == FCA11 and src >= SENT:
          self.sent |= src == SENT  # what panda passes on to the camera side comes back as 130

  def state(self, now: float) -> str:
    if now - self.heard_at > SILENT_AFTER:
      return "silent"
    if not self.heard:
      return "unknown"
    if self.fault or self.brakes_state:
      return "fault"
    return "on" if value(FCA11, "FCA_Status", self.last[FCA11]) == STATUS_ON else "off"

  def fill(self, msg, now: float) -> None:
    fca11, scc11, scc12 = self.last[FCA11], self.last[SCC11], self.last[SCC12]
    msg.state = self.state(now)
    msg.status = value(FCA11, "FCA_Status", fca11)
    msg.failInfo = self.fault
    msg.driverSetting = value(FCA11, "FCA_DrvSetStatus", fca11)
    msg.warning = self.warning
    msg.braking = self.braking
    msg.deceleration = self.deceleration
    msg.acknowledged = self.acknowledged
    msg.brakesState = self.brakes_state
    msg.equipped = bool(value(TCS13, "AEB_EQUIP", self.last[TCS13]))
    msg.timeToCollision = physical(FCA11, "FCA_TimetoCollision", fca11) / 1000
    msg.relativeSpeed = physical(FCA11, "FCA_RelativeVelocity", fca11)
    msg.cruiseMode = value(SCC12, "ACCMode", scc12)
    msg.cruiseAccel = physical(SCC12, "aReqRaw", scc12)
    msg.leadSeen = bool(value(SCC11, "ACC_ObjStatus", scc11))
    msg.leadDistance = physical(SCC11, "ACC_ObjDist", scc11)
    msg.leadSpeed = physical(SCC11, "ACC_ObjRelSpd", scc11)
    msg.brakePressure = self.pressure
    msg.accel = physical(ESP12, "LONG_ACCEL", self.last[ESP12])
    msg.sentByOpenpilot = self.sent
    msg.frames = self.frames
    self._start_over()
