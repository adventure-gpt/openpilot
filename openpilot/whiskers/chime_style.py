"""What turning WhiskersPilot on and off sounds like (WhiskersPilot): WhiskersChimeStyle, for selfdrive/ui/soundd.py.

Current is upstream's own pair, Soft the pair from tools/whiskers/make_chimes.py, Off is none. Only the engage and disengage chimes: every warning,
prompt and refusal is a different alert and never comes past here. Off is for what the driver does. When WhiskersPilot ends by itself and that has
only this chime ("Speed too low"), it still sounds. Whatever is missing or wrong, the usual sound plays.
"""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from openpilot.cereal import log
from openpilot.common.basedir import BASEDIR
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import features

AudibleAlert = log.SelfdriveState.AudibleAlert
CHIMES_DIR = Path(BASEDIR) / "openpilot/selfdrive/assets/whiskers/chimes"
SAMPLE_RATE = 48000
ALWAYS = "whiskersTurnTaken"  # how alertType begins for a chime that no setting silences: WhiskersPilot steers again, and nobody pressed anything
BY_THE_DRIVER = "/userDisable"  # how alertType ends then, ET.USER_DISABLE. events.py itself is too much to import for soundd

# keys for soundd's loaded_sounds, far from the alerts (0 and up) and from soundd's own (-1, -2)
SOFT_ENGAGE, SOFT_DISENGAGE = -101, -102
FILES = {SOFT_ENGAGE: "soft_engage.wav", SOFT_DISENGAGE: "soft_disengage.wav"}
SOUNDS = {"soft": {AudibleAlert.engage: SOFT_ENGAGE, AudibleAlert.disengage: SOFT_DISENGAGE}}


def load() -> dict[int, np.ndarray]:
  """The sounds that can be played. One that can't be read is left out."""
  sounds = {}
  for sound, name in FILES.items():
    try:
      with wave.open(str(CHIMES_DIR / name), "rb") as f:
        if (f.getnchannels(), f.getsampwidth(), f.getframerate()) != (1, 2, SAMPLE_RATE) or not f.getnframes():
          raise ValueError("not 48 kHz mono 16 bit, or empty")
        sounds[sound] = np.frombuffer(f.readframes(f.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    except (OSError, EOFError, ValueError, wave.Error):
      cloudlog.exception(f"chimes: can't read {name}, the usual one is used")
  return sounds


def choose(alert: int, alert_type: str, loaded: dict[int, np.ndarray]) -> tuple[int, bool]:
  """(which of the loaded sounds this alert plays, whether it stays silent). Read when the sound starts."""
  if alert not in (AudibleAlert.engage, AudibleAlert.disengage):
    return alert, False
  try:
    style = features.value(Params(), "WhiskersChimeStyle")
    if style == "off":
      return alert, (alert == AudibleAlert.engage and not alert_type.startswith(ALWAYS)) or alert_type.endswith(BY_THE_DRIVER)
    sound = SOUNDS.get(style, {}).get(alert, alert)
    return (sound if sound in loaded else alert), False
  except Exception:
    cloudlog.exception("chime style failed, the usual one is used")
    return alert, False
