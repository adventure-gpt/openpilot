"""How loud the engage and disengage chimes are (WhiskersPilot): WhiskersChimeVolume, for selfdrive/ui/soundd.py.

Only these two sounds, and no warning or prompt changes. Which sounds they are, or none, is chime_style.py's.
"""
from __future__ import annotations

from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import features

AudibleAlert = log.SelfdriveState.AudibleAlert
QUIET = 0.4  # of the usual loudness, about 8 dB less

# choice: (engage, disengage)
GAINS = {"normal": (1.0, 1.0), "quiet": (QUIET, QUIET), "off_only": (0.0, 1.0)}


def gain(alert: int) -> float:
  """What to multiply this alert's volume with. Read when the sound starts."""
  if alert not in (AudibleAlert.engage, AudibleAlert.disengage):
    return 1.0
  try:
    engage, disengage = GAINS[str(features.value(Params(), "WhiskersChimeVolume"))]
  except Exception:
    cloudlog.exception("chime volume failed, the usual one is used")
    return 1.0
  return engage if alert == AudibleAlert.engage else disengage
