"""What the car reports that upstream's CarState leaves out (WhiskersPilot).

Wipers, lights, outside temperature, tire pressures and the car's own speed limit, for the classic-CAN Hyundais (the 2020 Sonata is one). It only
listens: its own parser reads the CAN that card already receives, so the car port stays as upstream, and every message is optional. A car without one
of them is never "CAN invalid"; the value just stays unknown. Which messages, and how sure each is: docs/whiskerspilot/CAR-INFO.md.
"""
import math

from opendbc.can import CANParser
from opendbc.car import Bus
from opendbc.car.hyundai.values import HyundaiFlags

from openpilot.common.constants import CV
from openpilot.common.swaglog import cloudlog

LCA_WATCHING = 2  # LCA11.CF_Lca_Stat
LIGHT_SWITCH = {0: "off", 1: "parking", 2: "low", 3: "auto"}  # CGW1.CF_Gway_LightSwState, turned through in our car on 2026-12-29

MESSAGES = ("CLU11", "CGW1", "CGW2", "DATC11", "TPMS11", "Navi_HU")
MAX_AGE = {"CLU11": 1.0, "CGW1": 2.0, "CGW2": 2.0, "DATC11": 5.0, "TPMS11": 3.0, "Navi_HU": 3.0}  # s. Older than this counts as not said
SWEEP_HOLD = 10.0  # s the wipers count as running after they last left their rest, longer than a slow interval's pause

TEMPERATURE_RANGE = (-40.0, 60.0)  # degrees C. The raw value 0 decodes to -41 and 0xFF to 86.5: both mean there is none
PRESSURE_RANGE = (0.0, 500.0)  # kPa, both ends excluded
KPA_PER_PSI = 6.894757
TIRE_UNIT_PSI = 0  # TPMS11.UNIT. Every public Sonata sends this one; the scale of the others is unknown, so no pressure is read with them
TIRES = ("FL", "FR", "RL", "RR")
LIMIT_RANGE_KPH = (5, 150)
LIMIT_RANGE_MPH = (5, 90)


def has_blind_spot_sensors(CP) -> bool:
  """Whether WhiskersPilot reads this car's blind spot sensors. Each brand has its own flag for it; this fork is for a Hyundai."""
  return CP.brand == "hyundai" and bool(CP.flags & HyundaiFlags.HAS_BSM)


def blind_spots_watched(CI) -> bool:
  """Whether the blind spot sensors are working right now. CarState only has their warnings, so sensors that are off, blocked
  or not running yet look the same as an empty lane. In public logs of two Sonatas CF_Lca_Stat is 2 from about 21 mph on and 1
  below about 17 mph; what it is with the system switched off in the car's menu is on the day-zero list."""
  if not has_blind_spot_sensors(CI.CP):
    return False
  if CI.CP.flags & HyundaiFlags.CANFD:
    return True  # no known status
  return CI.can_parsers[Bus.pt].vl["LCA11"]["CF_Lca_Stat"] == LCA_WATCHING


class CarSignals:
  """card gives it every batch of CAN frames, and asks it to fill in whiskersCarState."""

  def __init__(self, CI):
    self.parser: CANParser | None = None
    self.now = 0
    self.swept_at: int | None = None
    self.parked = False  # the wipers have been seen at rest, so leaving it means something
    try:
      if CI.CP.brand == "hyundai" and not CI.CP.flags & HyundaiFlags.CANFD:
        pt = CI.can_parsers[Bus.pt]
        self.parser = CANParser(pt.dbc_name, [(name, math.nan) for name in MESSAGES], pt.bus)
    except Exception:
      cloudlog.exception("the car's extra signals are not read")

  def update(self, can_list) -> None:
    if self.parser is None or not can_list:
      return
    try:
      self.parser.update(can_list)
      self.now = can_list[-1][0]
      for position in self.parser.vl_all["CGW2"]["CF_Gway_WiperParkPosition"]:
        if position:
          self.parked = True
        elif self.parked:
          self.swept_at = self.now
    except Exception:
      self._fail()

  def fill(self, state) -> None:
    """Into a new cereal WhiskersCarState. What isn't known stays at its default."""
    if self.parser is None:
      return
    try:
      state.wipers = self.wipers()
      state.headlights = self.headlights()
      state.lightSwitch = self.light_switch()
      state.darkOutside = self.dark_outside()
      temperature = self.outside_temperature()
      if temperature is not None:
        state.outsideTempValid, state.outsideTemp = True, temperature
      state.tirePressures = self.tire_pressures()
      state.tireLow = self.tires_low()
      state.dashSpeedLimit = self.speed_limit()
    except Exception:
      self._fail()

  def _fail(self) -> None:
    cloudlog.exception("reading the car's extra signals failed, and is off for this drive")
    self.parser = None

  def _get(self, message: str) -> dict | None:
    """The message's values, if it has arrived lately."""
    stamp = max(self.parser.ts_nanos[message].values())
    if stamp == 0 or self.now - stamp > MAX_AGE[message] * 1e9:
      return None
    return self.parser.vl[message]

  def wipers(self) -> str:
    switches = self._get("CGW1")
    if switches is None:
      return "unknown"
    for signal, name in (("CF_Gway_WiperHighSw", "high"), ("CF_Gway_WiperLowSw", "low"), ("CF_Gway_WiperIntSw", "intermittent")):
      if switches[signal]:
        return name
    # in auto, or for a single wipe, only the arm's own position says whether it is wiping
    if self._get("CGW2") is not None and self.parked:
      return "intermittent" if self.swept_at is not None and self.now - self.swept_at <= SWEEP_HOLD * 1e9 else "off"
    return "unknown" if switches["CF_Gway_WiperAutoSw"] else "off"

  def headlights(self) -> str:
    switches = self._get("CGW1")
    if switches is None:
      return "unknown"
    return "on" if switches["CF_Gway_HeadLampLow"] or switches["CF_Gway_HeadLampHigh"] else "off"

  def light_switch(self) -> str:
    switches = self._get("CGW1")
    return "unknown" if switches is None else LIGHT_SWITCH.get(int(switches["CF_Gway_LightSwState"]), "unknown")

  def dark_outside(self) -> bool:
    body = self._get("CGW2")
    return body is not None and bool(body["CF_Gway_AutoLightValue"])

  def outside_temperature(self) -> float | None:
    climate = self._get("DATC11")
    if climate is None:
      return None
    value = climate["CR_Datc_OutTempC"]
    return value if TEMPERATURE_RANGE[0] <= value <= TEMPERATURE_RANGE[1] else None

  def tire_pressures(self) -> list[float]:
    """kPa, 0 for a wheel without a reading, empty if there is none at all."""
    tires = self._get("TPMS11")
    if tires is None or tires["UNIT"] != TIRE_UNIT_PSI:
      return []
    pressures = [tires[f"PRESSURE_{wheel}"] for wheel in TIRES]
    pressures = [0.0 if raw >= 255 else raw * KPA_PER_PSI for raw in pressures]
    pressures = [kpa if PRESSURE_RANGE[0] < kpa < PRESSURE_RANGE[1] else 0.0 for kpa in pressures]
    return pressures if any(pressures) else []

  def tires_low(self) -> list[bool]:
    tires = self._get("TPMS11")
    return [] if tires is None else [bool(tires[f"POS_{wheel}_W_LAMP"]) for wheel in TIRES]

  def speed_limit(self) -> float:
    """m/s, 0 if the car's navigation has none. In the unit that the cluster is set to."""
    navigation, cluster = self._get("Navi_HU"), self._get("CLU11")
    if navigation is None or cluster is None:
      return 0.0
    metric = cluster["CF_Clu_SPEED_UNIT"] == 0
    value = navigation["SpeedLim_Nav_Clu"]
    low, high = LIMIT_RANGE_KPH if metric else LIMIT_RANGE_MPH
    if not low <= value <= high:  # 0 and 255 are what cars without a limit send
      return 0.0
    return value * (CV.KPH_TO_MS if metric else CV.MPH_TO_MS)
