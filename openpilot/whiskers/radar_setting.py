"""Asks the front radar once whether it reports the objects it sees (WhiskersPilot). It only reads.

With the param WhiskersReadRadar set, card asks at the next start of a drive, in the moment before openpilot turns the radar off anyway, and writes
the answer to WhiskersRadarSetting. Nobody has to stop WhiskersPilot or type anything in the car. The param is cleared first, so a start that goes wrong
isn't repeated. From the PC:

  python openpilot/tools/whiskers/radar_points.py ask       (then start the car once)
  python openpilot/tools/whiskers/radar_points.py answer

It is left out where the radar stays on next to WhiskersPilot: a diagnostic session might interrupt the emergency braking that is being kept.

With the setting WhiskersIgnoreRadarPoints, WhiskersPilot drives as if the radar reported no objects. They are in the recordings all the same. For
the first drives after radar_points.py has switched them on: otherwise upstream follows and brakes on them from the next start, with no way to tell it
not to but the radar's own setting.
"""
import datetime

from opendbc.car.hyundai.values import HyundaiFlags
from opendbc.car.isotp_parallel_query import IsoTpParallelQuery
from openpilot.common.swaglog import cloudlog

ASK, ANSWER = "WhiskersReadRadar", "WhiskersRadarSetting"
IGNORE = "WhiskersIgnoreRadarPoints"
RADAR = 0x7D0
SESSION = 0x07  # the one upstream's hyundai_enable_radar_points.py reads this radar with
FIRMWARE, POINTS = 0xF100, 0x0142
TIMEOUT = 0.2   # s


def ignore_points(CP) -> None:
  """Call it before the RadarInterface is made, and before the car's camera takes the radar's place"""
  if CP.brand == "hyundai":
    CP.radarUnavailable = True


def may_ask(CP) -> bool:
  """Only where openpilot is about to silence this radar"""
  return CP.brand == "hyundai" and CP.openpilotLongitudinalControl and not CP.flags & (HyundaiFlags.CANFD | HyundaiFlags.CAMERA_SCC | HyundaiFlags.KEEP_RADAR)


def _request(can_recv, can_send, request: bytes, response: bytes) -> bytes | None:
  return IsoTpParallelQuery(can_send, can_recv, 0, [RADAR], [request], [response]).get_data(TIMEOUT, total_timeout=1.0).get((RADAR, None))


def read(can_recv, can_send) -> dict[str, str]:
  """The two values that answered, in hex, by identifier. Same names as in the file that tools/whiskers/radar_read.py writes"""
  found = {}
  try:
    if _request(can_recv, can_send, bytes([0x10, SESSION]), bytes([0x50, SESSION])) is not None:
      for data_id in (FIRMWARE, POINTS):
        value = _request(can_recv, can_send, b"\x22" + data_id.to_bytes(2, "big"), b"\x62" + data_id.to_bytes(2, "big"))
        if value is not None:
          found[f"{data_id:#06x}"] = value.hex()
  finally:
    _request(can_recv, can_send, b"\x10\x01", b"\x50\x01")  # back to normal
  return found


def read_once(params, CP, can_recv, can_send) -> None:
  params.put_bool(ASK, False, block=True)
  answer: dict = {"at": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")}
  if may_ask(CP):
    try:
      answer["found"] = read(can_recv, can_send)
    except Exception:
      cloudlog.exception("reading the radar's setting failed")
      answer["why"] = "it failed, see the log"
  else:
    answer["why"] = "not on this car, or its radar stays on"
  cloudlog.event("whiskers_radar_setting", answer=answer)
  params.put(ANSWER, answer, block=True)
