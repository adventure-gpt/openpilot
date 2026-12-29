"""Who uses the cars that the Sonata's own camera sees (WhiskersPilot). Apart from camera_slowdown.py, because card and radard need it too."""
from openpilot.common.params import Params
from openpilot.whiskers import features


def only_for_slowdown(params: Params) -> bool:
  """Whether they are wanted for camera_slowdown.py alone. Then radard gets none of them, and with them WhiskersSecondWitness none either"""
  return features.on(params, "WhiskersCameraSlowdown") and not any(features.on(params, param) for param in ("WhiskersFactoryCameraLead", "WhiskersRadarLead"))
