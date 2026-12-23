"""What the car reports that upstream's CarState leaves out (WhiskersPilot)."""
from opendbc.car import Bus
from opendbc.car.hyundai.values import HyundaiFlags

LCA_WATCHING = 2  # LCA11.CF_Lca_Stat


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
