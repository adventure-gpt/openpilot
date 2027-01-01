"""A 2020 Sonata for the closed-loop simulator, in place of upstream's Honda.

It speaks the Sonata's CAN messages at the rates seen in public logs, so WhiskersPilot's own Hyundai code reads and drives it.
Everything WhiskersPilot sends goes through panda's real safety code first (libsafety, set up from CarParams as pandad does),
and only what panda lets out reaches the simulated brakes, steering and radar. The brakes answer with the delay and lag
measured on nine public Sonatas.

The radar sends SCC (cruise) and FCA (emergency braking), as the real one does. How it is wired:
* stock: WhiskersPilot turns it off over diagnostics and it goes quiet,
* gateway: behind the radar gateway's own C code (radar_gateway/gateway.h), which holds back its SCC and nothing else,
* camera: on the camera side of the harness, where panda does the same.
When it decides to brake is made up: enough to see how WhiskersPilot behaves while the car brakes by itself, not how the
real system acts.

Next to those, a Sonata's radar can report every object it sees on bus 1. In public logs 13 of 40 cars of this model do, and the others'
bus 1 has none of these messages (docs/whiskerspilot/RADAR.md). Both kinds are here. The car ahead is reported perfectly, up to 150 m: a real radar
often finds a standing car later than that. It also reports standing things that aren't in the way, bridges and signs and parked cars: the scenarios
with clutter have them, and there the camera sees nothing.

The car's own camera always sends its list of the cars ahead on bus 1, as in all public logs of this model. WhiskersPilot reads it only with the
setting WhiskersFactoryCameraLead.
"""
import math
import os
import time
import traceback
from collections import Counter, deque
from collections.abc import Sequence

from opendbc.can.dbc import DBC
from opendbc.can.packer import CANPacker
from opendbc.car.honda.values import CruiseButtons
from opendbc.car.hyundai.values import Buttons, CarControllerParams
from opendbc.car.structs import CarParams, car
from opendbc.safety.tests.libsafety import libsafety_py
from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.selfdrive.pandad.pandad_api_impl import can_list_to_can_capnp
from openpilot.tools.whiskers.radar_gateway.gateway import CAR, RADAR, Gateway
from openpilot.tools.whiskers.sonata_model import KINDS, Brakes, FactoryCamera, fitted

LAT_ACCEL_FACTOR = 2.96  # m/s^2 at full torque, opendbc's measured value for this car
REPLY = 0.005            # s from the car's messages to the answer at panda, about what it is on the 3X
BRAKE_DELAY = 0.1        # s. With the world's lag, the best fit to 101 braking episodes
BRAKE_JERK = 5.0         # m/s^3; WhiskersPilot asks for more while braking harder than usual, but that is unproven on the car
G = 9.81
SCC12, LKAS11, FCA11, RADAR_UDS = 0x421, 0x340, 0x38D, 0x7D0
SAS11, MDPS11, SPAS11, EMS_366 = 0x2B0, 0x381, 0x390, 0x366
RADAR_WIRING = ("stock", "gateway", "camera")
MESSAGES = {m.address: m for m in DBC("hyundai_can_generated").msgs.values()}


def decode(addr: int, dat: bytes, *signals: str) -> list[float]:
  raw = int.from_bytes(dat, "little")
  sigs = [MESSAGES[addr].sigs[s] for s in signals]
  return [((raw >> s.lsb) & ((1 << s.size) - 1)) * s.factor + s.offset for s in sigs]


def with_checksum(addr: int, dat: bytes) -> bytes:
  """The checksums panda verifies, as the car's own computers send them"""
  d = bytearray(dat)
  if addr == 0x386:  # WHL_SPD11: the number of ones, without the counter and checksum bits
    ones = sum((b & (0xFF if i % 2 == 0 else 0x3F)).bit_count() for i, b in enumerate(d))
    checksum = (ones ^ 9) & 0xF
    d[5], d[7] = d[5] & 0x3F | (checksum & 3) << 6, d[7] & 0x3F | (checksum >> 2) << 6
  elif addr in (0x260, 0x394, SCC12):  # EMS16, TCS13, SCC12: a sum of half bytes
    at, mask = {0x260: (7, 0xF0), 0x394: (6, 0xF0), SCC12: (7, 0x0F)}[addr]
    d[at] &= mask
    checksum = -sum((b >> 4) + (b & 0xF) for i, b in enumerate(d) if not (addr == 0x394 and i == 7)) % 16
    d[at] |= checksum if mask == 0xF0 else checksum << 4
  elif addr == FCA11:
    d[7] = -sum((b >> 4) + (b & 0xF) for b in d[:7]) % 16
  return bytes(d)


class Panda:
  """panda's safety code, in the modes pandad would choose"""

  def __init__(self):
    self.safety = libsafety_py.libsafety
    self.params = Params()
    self.CP: car.CarParams | None = None
    self.model, self.param = CarParams.SafetyModel.elm327, 1  # for diagnostics, before the car is known
    self.safety.set_safety_hooks(self.model, self.param)
    self.safety.init_tests()
    self.sent, self.blocked, self.last_tick = Counter(), Counter(), 0.0
    self.blocked_by_gas = 0
    self.ever_malfunctioned = False
    self.own: list[tuple[int, bytes, int]] = []  # what it has answered by itself, as openpilot sees it

  def set_time(self, frame: int, late: float = 0.0) -> None:
    """In the car's time, 10 ms per step: the simulation often runs slower than the clock"""
    self.safety.set_timer(int(frame * 1e4 + late * 1e6) & 0xFFFFFFFF)

  def tick(self, now: float) -> None:
    if now - self.last_tick < 1.0:
      return
    self.last_tick = now
    self.safety.safety_tick()
    if self.CP is None and self.params.get_bool("FirmwareQueryDone") and self.params.get_bool("ControlsReady"):
      self.CP = messaging.log_from_bytes(self.params.get("CarParams"), car.CarParams)
      config = self.CP.safetyConfigs[0]
      self.model, self.param = config.safetyModel.raw, config.safetyParam
      self.safety.set_safety_hooks(self.model, self.param)

  def receive(self, msgs: list[tuple[int, bytes, int]]) -> list[tuple[int, bytes, int]]:
    """Returns what the car side hears: its own messages, and what panda forwards from the camera side"""
    out, self.own = [], []
    for addr, dat, bus in msgs:
      forward = self.safety.safety_fwd_hook(bus, addr) if self.CP is not None else 2 - bus if bus != 1 else -1  # a closed relay is a wire
      self.safety.safety_rx_hook(libsafety_py.make_CANPacket(addr, bus, dat))
      answer = libsafety_py.make_CANPacket(0, 0, bytes(8))
      if self.safety.take_own_sent(answer):
        self.own.append((answer[0].addr, bytes(answer[0].data[0:len(dat)]), bus + 128))
        self.sent[hex(answer[0].addr)] += 1
      if bus == 0 or forward == 0:
        out.append((addr, dat, bus))
    self.ever_malfunctioned |= self.safety.get_relay_malfunction()
    return out

  def send(self, addr: int, dat: bytes, bus: int) -> bool:
    allowed = bool(self.safety.safety_tx_hook(libsafety_py.make_CANPacket(addr, bus, dat)))
    if not allowed and addr == SCC12 and self.safety.get_gas_pressed_prev():
      self.blocked_by_gas += 1  # panda feels the driver's foot a moment before WhiskersPilot does, on every drive
    elif self.CP is not None:
      (self.sent if allowed else self.blocked)[hex(addr)] += 1
    return allowed


class Radar:
  """SCC and FCA from the front radar"""

  def __init__(self, wiring: str, aeb: bool, points: bool):
    assert wiring in RADAR_WIRING
    self.wiring, self.aeb, self.points = wiring, aeb, points
    self.gateway = Gateway(time.monotonic())
    self.packer = CANPacker("hyundai_can_generated")
    self.tracks = CANPacker("hyundai_kia_mando_front_radar_generated")
    self.quiet_until = -math.inf
    self.reply: list[tuple[int, bytes, int]] = []
    self.braking = self.warning = False

  def hear(self, now: float, addr: int, dat: bytes) -> None:
    """A message from WhiskersPilot, on the car's wires"""
    if self.wiring == "camera" or (self.wiring == "gateway" and self.gateway.forward(CAR, addr, now) != RADAR):
      return  # panda doesn't forward what it sends
    if addr == RADAR_UDS:
      if dat[1:3] == b"\x10\x03":  # extended diagnostics
        self.reply.append((RADAR_UDS + 8, bytes.fromhex("065003003201f400"), 0))
      elif dat[1:4] == b"\x28\x83\x01":  # stop sending
        self.quiet_until = now + 5.0
      elif dat[1:3] == b"\x3e\x80" and now < self.quiet_until:  # tester present
        self.quiet_until = now + 5.0

  def decide(self, v: float, gap: float, v_lead: float) -> None:
    closing = v - v_lead
    needed = closing ** 2 / (2 * max(gap - 0.5, 0.1)) if closing > 1.0 else 0.0
    self.warning = needed > 4.0 or self.braking
    if self.aeb and needed > 7.0:
      self.braking = True
    elif closing <= 0.0:
      self.braking = False

  def send(self, now: float, frame: int, v: float, gap: float, v_lead: float, clutter: Sequence[tuple[float, float]] = ()) -> list[tuple[int, bytes, int]]:
    """clutter: standing things, (distance, side with left positive). Only the reports have them: the car's own cruise and emergency braking know better"""
    reply, self.reply = self.reply, []
    seen = gap < 150.0
    msgs = []
    if self.points and frame % 5 == 0:  # these stay on when the radar is told to be quiet, as in public logs
      tracks: list[dict[str, float]] = [{}] * 32
      if seen:
        tracks[0] = {"STATE": 3, "LONG_DIST": gap, "REL_SPEED": v_lead - v}
      for i, (d, side) in enumerate(clutter[:31], 1):
        # RadarInterface takes half of the sine for the side, as upstream has always done
        tracks[i] = {"STATE": 3, "LONG_DIST": math.hypot(d, 2 * side), "AZIMUTH": -math.degrees(math.atan2(2 * side, d)), "REL_SPEED": -v}
      for i, track in enumerate(tracks):
        msgs.append(self.tracks.make_can_msg(f"RADAR_TRACK_{0x500 + i:x}", 1, track))
    if now < self.quiet_until:
      self.braking = self.warning = False
      return reply + msgs

    self.decide(v, gap if seen else math.inf, v_lead)
    if frame % 2 == 0:
      count = frame // 2
      out = [self.packer.make_can_msg("SCC11", 0, {"MainMode_ACC": 1, "AliveCounterACC": count % 16, "ObjValid": seen, "ACC_ObjStatus": seen,
                                                       "ACC_ObjDist": min(gap, 204.6) if seen else 0, "ACC_ObjRelSpd": v_lead - v if seen else 0}),
             self.packer.make_can_msg("SCC12", 0, {"CR_VSM_Alive": count % 15}), self.packer.make_can_msg("SCC14", 0, {"ACCMode": 4})]
      if count % 10 == 0:
        out.append(self.packer.make_can_msg("SCC13", 0, {"SCCDrvModeRValue": 2, "SCC_Equip": 1}))
      out.append(self.packer.make_can_msg("FCA11", 0, {
        "CR_FCA_Alive": count % 15, "PAINT1_Status": 1, "FCA_DrvSetStatus": 1, "FCA_Status": 2, "CF_VSM_Warn": 2 if self.braking else int(self.warning),
        "CF_VSM_Prefill": self.warning, "FCA_CmdAct": self.braking, "CF_VSM_DecCmdAct": self.braking, "CR_VSM_DecCmd": 1.0 if self.braking else 0.0}))
      if count % 10 == 0:
        out.append(self.packer.make_can_msg("FCA12", 0, {"FCA_DrvSetState": 2, "FCA_USM": 3}))
      if self.wiring == "gateway":
        out = [m for m in out if self.gateway.pass_on(RADAR, m[0], m[1], now) == CAR]
        if self.gateway.hello_due(now):
          out.append(self.gateway.hello(now))
      elif self.wiring == "camera":
        out = [(addr, dat, 2) for addr, dat, _ in out]
      msgs += [(addr, with_checksum(addr, dat), bus) for addr, dat, bus in out]
    return reply + msgs


class FactoryCameraList:
  """The list of the car's own camera, with the car ahead in it"""

  def __init__(self):
    self.camera = FactoryCamera(3 * 0.01)
    self.packer = CANPacker("hyundai_camera_objects_generated")

  def send(self, frame: int, gap: float, v_lead: float) -> list[tuple[int, bytes, int]]:
    if frame % 3 != 0:
      return []
    ahead = self.camera.see(gap, v_lead)
    empty = {"LAT_DIST": 0.0, "ABS_SPEED": -100.0, "LAT_SPEED": 0.0, "COUNTER": frame // 3 % 4}
    first = empty if ahead is None else empty | {"OBJECT_ID": 1, "CLASS": 2, "LONG_DIST": ahead[0], "ABS_SPEED": ahead[1]}
    return [self.packer.make_can_msg(f"CAMERA_OBJECT_{i}", 1, empty if i else first) for i in range(10)]


class SonataCar:
  """Takes the place of upstream's SimulatedCar in the simulator bridge"""

  def __init__(self, world, radar_wiring: str = "stock", aeb: bool = True, radar_points: bool = True, car_model: str = "simple",
               seed: int | None = None):
    assert car_model in KINDS
    self.world = world
    self.brakes = self.steering = None
    if car_model == "fitted":  # see sonata_model.py. The pauses above 90 degrees are WhiskersPilot's own, and panda's
      longitudinal, self.steering = fitted(seed)
      self.brakes = Brakes(longitudinal, 0.01)
      self.torques: deque[float] = deque([0.0] * (round(self.steering.delay * 100) + 1), maxlen=round(self.steering.delay * 100) + 1)
      world.steer_lag = self.steering.tau
    self.target = 0.0
    self.pm = messaging.PubMaster(['can', 'pandaStates'])
    self.sm = messaging.SubMaster(['carControl', 'controlsState', 'carParams', 'selfdriveState'])  # the bridge reads these
    self.sendcan = messaging.sub_sock('sendcan', conflate=False)
    self.packer = CANPacker("hyundai_can_generated")
    self.panda, self.radar = Panda(), Radar(radar_wiring, aeb, radar_points)
    self.factory_camera = FactoryCameraList()
    self.params, self.obd_multiplexing = Params(), False
    self.frame = 0
    self.pressed_at = -math.inf
    self.requests: deque[float] = deque([0.0] * round(BRAKE_DELAY * 100), maxlen=round(BRAKE_DELAY * 100))
    self.accel_request = self.accel_limited = self.torque = 0.0
    self.spas_state = 1
    # whether the power steering takes angles: "no", as on every try while driving so far, "yes" while it hears 0 km/h, or "drops" it after 3 s each time,
    # or "fails" in the middle of a turn, with the wheel at 30 degrees, and takes none after that. Or it "faults" after 3 s, once: no torque for 0.05 s
    # either, as on 2027-01-01 (0000004a). "failfault": as "fails", with the lamp, and with that fault 0.01 s later
    # "returns": it lets go after 3 s, once, without a fault. "stays": the same with the lamp and a fault of 1.5 s
    self.takes_angles = os.getenv("SIM_TAKES_ANGLES", "no")
    self.spas_angle, self.heard_zero, self.angle_frames, self.angle_run = 0.0, -100, 0, 0
    self.fault_frames = self.lamp = 0
    self.fault_stays = False
    self.fails_at = float(os.getenv("SIM_FAILS_AT", "30"))  # degrees
    self.takes_torque_from = 0        # the frame: after an angle it was 0.02 to 0.06 s on five occasions of 2026-12-31
    self.scc_at = -math.inf
    self.hardest_request = 0.0
    self.aeb_frames = 0
    self.brakes_hear_aeb = False

  # what the car does with WhiskersPilot's messages

  def _receive(self, now: float) -> None:
    for event in messaging.drain_sock(self.sendcan):
      for m in event.sendcan:
        addr, dat = m.address, bytes(m.dat)
        if not self.panda.send(addr, dat, m.src) or m.src != 0:
          continue
        self.radar.hear(now, addr, dat)
        if addr == SCC12:
          accel, mode = decode(addr, dat, "aReqValue", "ACCMode")
          self.accel_request, self.scc_at = accel if mode == 1 else 0.0, now
          self.hardest_request = min(self.hardest_request, self.accel_request)
        elif addr == LKAS11:
          torque, active = decode(addr, dat, "CR_Lkas_StrToqReq", "CF_Lkas_ActToi")
          self.torque = torque / CarControllerParams(self.panda.CP).STEER_MAX if active else 0.0
          self.spas_state = 6 if active else self.spas_state
        elif addr == EMS_366:
          self.heard_zero = self.frame
        elif addr == SPAS11:  # without angles it gets ready (3) and never goes on to 4, as on every try while driving, 2026-12-31
          asked = dat[0] & 0xF
          self.spas_angle = int.from_bytes(dat[1:3], "little", signed=True) / 10
          self.spas_state = {0: 2, 1: 2, 2: 2, 3: 3}.get(asked, self.spas_state)
          if self.takes_angles not in ("no", "failed") and (asked == 7 or (asked in (4, 5) and self.spas_state in (asked - 1, 5) and self.hears_zero)):
            self.spas_state = asked
    self.takes_torque_from = self.frame + 6 if self.spas_state == 5 else self.takes_torque_from
    self.angle_run = self.angle_run + 1 if self.spas_state == 5 else 0
    self.angle_frames += self.spas_state == 5
    if self.spas_state == 5 and (not self.hears_zero or (self.takes_angles == "drops" and self.angle_run > 300)):
      self.spas_state = 7  # as on 2026-12-31
    if self.spas_state == 5 and self.takes_angles == "fails" and abs(self.spas_angle) > self.fails_at:
      self.spas_state, self.takes_angles = 7, "failed"
    if self.angle_run > 300 and self.takes_angles in ("returns", "stays"):
      self.fault_stays = self.takes_angles == "stays"
      self.spas_state, self.takes_angles, self.fault_frames = 7, "yes", 150 if self.fault_stays else 0
      self.lamp = 2 if self.fault_stays else 0
    self.fault_frames = max(self.fault_frames - 1, 0)
    if self.spas_state == 5 and self.takes_angles == "failfault" and abs(self.spas_angle) > self.fails_at:
      self.spas_state, self.takes_angles, self.fault_frames = 7, "failed", 6  # shown from the next frame on
      self.lamp = 2                  # with the 7
    self.lamp = self.lamp if self.fault_frames else 0
    if self.has_fault:
      self.takes_torque_from = self.frame + 3
    if self.takes_angles == "faults" and self.angle_run > 300:
      self.spas_state, self.takes_angles, self.fault_frames = 7, "yes", 5
    request = self.accel_request if now - self.scc_at < 0.2 else 0.0
    self.accel_limited += min(max(request - self.accel_limited, -BRAKE_JERK * 0.01), 3.0 * 0.01)
    self.requests.append(self.accel_limited)
    if self.brakes is not None:
      self.target, self.world.accel_lag = self.brakes.step(self.accel_limited, self.world.v)
      self.torques.append(self.torque)

  @property
  def has_fault(self) -> bool:
    return 0 < self.fault_frames < (1000 if self.fault_stays else 6)

  @property
  def hears_zero(self) -> bool:
    return self.world.v < 0.3 or self.frame - self.heard_zero < 5

  @property
  def accel(self) -> float:
    """What the brakes and engine are told to do, m/s^2"""
    asked = self.requests[0] if self.brakes is None else self.target
    return min(asked, -G) if self.brakes_hear_aeb else asked

  def steering_angle(self, v: float) -> float:
    """Where the torque turns the wheel in the end, degrees, left positive. The world adds the lag"""
    if self.spas_state == 5:
      return self.spas_angle
    torque = self.torque if self.steering is None else self.torques[0]
    torque = torque if self.frame >= self.takes_torque_from else 0.0
    lat_accel = torque * LAT_ACCEL_FACTOR if self.steering is None else self.steering.lat_accel(torque, v)
    curvature = lat_accel / max(v, 5.0) ** 2
    return math.degrees(self.world.VM.get_steer_from_curvature(curvature, max(v, 5.0), 0.0))

  # what the car says

  def _messages(self, state, now: float) -> list[tuple[int, bytes, int]]:
    f, v = self.frame, state.speed
    kph = v * 3.6
    braking = state.user_brake > 0 or self.world.brake_pressed  # the bridge's other thread clears both pedals at every step, and a press may not flicker
    if state.cruise_button and self.panda.CP is not None and now - self.pressed_at > 0.7:  # one that panda misses would be a mismatch for the whole drive
      self.pressed_at, self.button = now, {CruiseButtons.CANCEL: Buttons.CANCEL, CruiseButtons.RES_ACCEL: Buttons.RES_ACCEL}.get(state.cruise_button,
                                                                                                                              Buttons.SET_DECEL)
    button = self.button if now - self.pressed_at < 0.2 else Buttons.NONE
    out = [("TCS11", 0, {}), ("SAS11", 0, {"SAS_Angle": state.steering_angle}), ("LVR12", 0, {"CF_Lvr_Gear": 0 if self.world.parked else 5}),
           ("MDPS12", 0, {"CR_Mdps_StrColTq": state.user_torque / 100, "CR_Mdps_OutTq": self.torque * 38,
                          "CF_Mdps_ToiActive": self.torque != 0 and not self.has_fault,
                          "CF_Mdps_ToiUnavail": self.has_fault}),
           ("EMS16", 0, {"CF_Ems_AclAct": state.user_gas > 0 or self.world.gas_pressed, "AliveCounter": f % 4}), ("LKAS11", 2, {"CF_Lkas_MsgCount": f % 16})]
    if f % 2 == 0:
      n = f // 2
      out += [("WHL_SPD11", 0, {f"WHL_SPD_{w}": kph for w in ("FL", "FR", "RL", "RR")} |
               {"WHL_SPD_AliveCounter_LSB": n % 16 & 3, "WHL_SPD_AliveCounter_MSB": n % 16 >> 2}),
              ("TCS13", 0, {"AliveCounterTCS": n % 8, "DriverOverride": 2 if braking else 0, "StandStill": v < 0.1, "ACC_EQUIP": 1,
                            "ACC_REQ": self.accel_request != 0}),
              ("CLU11", 0, {"CF_Clu_CruiseSwState": button, "CF_Clu_SPEED_UNIT": 1, "CF_Clu_Vanz": v * 2.237, "CF_Clu_AliveCnt1": n % 16})]
    if f % 5 == 0:
      out += [("LCA11", 0, {"CF_Lca_Stat": 2 if v > 8 else 1}), ("LFAHDA_MFC", 2, {})]
    if f % 10 == 0:
      out += [("CGW1", 0, {"CF_Gway_DrvSeatBeltSw": 1, "CF_Gway_TurnSigLh": state.left_blinker, "CF_Gway_TurnSigRh": state.right_blinker}),
              ("CLU15", 0, {"CF_Clu_VehicleSpeed": kph}), ("TCS15", 0, {})]
    if f % 20 == 0:
      out += [("CGW2", 0, {})]
    msgs = [(addr, with_checksum(addr, dat) if bus == 0 else dat, bus) for addr, dat, bus in (self.packer.make_can_msg(*m) for m in out)]
    # as the 2020 Sonata sends them, and as panda wants them for angle steering: SAS11 has 6 bytes, not the 5 of the DBC. Without them it allows no controls
    msgs = [(addr, dat.ljust(6, b"\0") if addr == SAS11 else dat, bus) for addr, dat, bus in msgs]
    msgs.append((EMS_366, bytes([0x11, 0xA6, 0x0C, 0x11, 0x0E, min(int(kph), 255), 1]), 0))  # panda wants it, too
    if f % 2 == 0:
      msgs.append((MDPS11, bytes([(self.spas_state & 1) << 7 | self.lamp, self.spas_state >> 1, 0x40, 0, 0, 0, 0, 0]), 0))
    has_lead = math.isfinite(self.world.visible_gap)
    msgs += self.radar.send(now, f, v, self.world.visible_gap, self.world.lead_v if has_lead else 0.0, self.world.radar_clutter)
    msgs += self.factory_camera.send(f, self.world.visible_gap, self.world.lead_v if has_lead else 0.0)
    return msgs

  def _send_panda_state(self, state) -> None:
    if self.params.get_bool("ObdMultiplexingEnabled") != self.obd_multiplexing:
      self.obd_multiplexing = not self.obd_multiplexing
      self.params.put_bool("ObdMultiplexingChanged", True, block=True)
    dat = messaging.new_message('pandaStates', 1, valid=True)
    safety = self.panda.safety
    dat.pandaStates[0] = {
      'ignitionLine': state.ignition, 'pandaType': "tres", 'controlsAllowed': bool(safety.get_controls_allowed()),
      'safetyModel': self.panda.model, 'safetyParam': self.panda.param, 'safetyTxBlocked': sum(self.panda.blocked.values()),
      'faults': ['relayMalfunction'] if safety.get_relay_malfunction() else [],
      'safetyRxChecksInvalid': self.panda.CP is not None and self.frame > 1000 and not safety.safety_config_valid(),
      'alternativeExperience': self.panda.CP.alternativeExperience if self.panda.CP is not None else 0,
    }
    self.pm.send('pandaStates', dat)

  def update(self, state) -> None:
    try:
      now = time.monotonic()
      self.panda.set_time(self.frame, REPLY)  # what comes now answers the car's messages of the step before
      self.panda.tick(now)
      self._receive(now)
      self.panda.set_time(self.frame + 1)
      if state.valid:
        msgs = self._messages(state, now)
        for addr, dat, _ in self.panda.receive(msgs):
          if addr == FCA11:
            self.brakes_hear_aeb = bool(decode(addr, dat, "FCA_CmdAct")[0])
        self.heard_zero = self.frame if any(addr == EMS_366 for addr, _, _ in self.panda.own) else self.heard_zero
        self.pm.send('can', can_list_to_can_capnp(msgs + self.panda.own))
      self.aeb_frames += self.brakes_hear_aeb
      if self.frame % 10 == 0:
        self._send_panda_state(state)
      self.frame += 1
    except Exception:
      traceback.print_exc()
      raise

  def report(self) -> dict:
    return {"safety_param": self.panda.param, "hardest_request": round(self.hardest_request, 2), "sent": sum(self.panda.sent.values()),
            "blocked": {address: n for address, n in self.panda.blocked.items() if address != hex(EMS_366)},
            "false_speeds": {"sent": self.panda.sent[hex(EMS_366)], "blocked": self.panda.blocked[hex(EMS_366)]},  # panda stops those that are late
            "steered_by_angle_s": round(self.angle_frames / 100, 1),
            "blocked_by_gas": self.panda.blocked_by_gas, "relay_malfunction": self.panda.ever_malfunctioned,
            "radar_quiet": time.monotonic() < self.radar.quiet_until, "aeb_braked_s": round(self.aeb_frames / 100, 2)}
