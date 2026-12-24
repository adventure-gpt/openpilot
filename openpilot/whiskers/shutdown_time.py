"""How long the 3X stays on after parking (WhiskersPilot): WhiskersShutdownHours, for system/hardware/power_monitoring.py.

Only the time limit changes. The low voltage cutoff and the battery budget there are untouched and always win. While a copy to the operator's
computer or own cloud is running, the limit is upstream's 30 hours, so a short setting doesn't cut it off. A note that is left over by mistake
can therefore keep the device on no longer than upstream would.

The idea is FrogPilot's DeviceShutdown (MIT); the code is this fork's.
"""
from __future__ import annotations

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import features

PC_COPY_MARKER = "/dev/shm/whiskers_pc_copy"  # written by tools/whiskers/dashcam_server.py: the monotonic clock at its last request
PC_COPY_STALE = 120.0  # seconds without a request after which the computer's copy is over
READ_EVERY = 1.0


def pc_copying(now: float) -> bool:
  try:
    with open(PC_COPY_MARKER) as f:
      return 0 <= now - float(f.read()) < PC_COPY_STALE
  except (OSError, ValueError):
    return False


def cloud_copying(params: Params) -> bool:
  status = params.get("WhiskersCloudStatus")
  return features.on(params, "WhiskersCloud") and isinstance(status, dict) and status.get("state") == "uploading"


class ShutdownTime:
  def __init__(self, params: Params):
    self.params = params
    self.read_at = -READ_EVERY
    self.limit: float | None = None  # None: the usual one

  def seconds(self, now: float, usual: float) -> float:
    """The longest time offroad before shutting down. usual: upstream's, which the default of 30 hours keeps."""
    if now - self.read_at >= READ_EVERY:
      self.read_at = now
      try:
        hours = features.value(self.params, "WhiskersShutdownHours")
        short = hours != features.BY_PARAM["WhiskersShutdownHours"].default
        self.limit = float(hours) * 3600 if short and not (pc_copying(now) or cloud_copying(self.params)) else None
      except Exception:
        cloudlog.exception("shutdown time failed, the usual one is used")
        self.limit = None
    return usual if self.limit is None else self.limit
