"""The real distance to the car ahead for the car's own display (WhiskersPilot). Setting WhiskersDashDistance, off by default.

openpilot's messages to the car always report something 1 m ahead, because the car's brake controller answers more tightly to a close object.
With the setting, hudControl carries what radarState knows, and the Hyundai port sends it while the car isn't braking much or stopping
(opendbc's hyundaican.create_acc_commands). Never tried in a car. See docs/whiskerspilot/AEB.md.
"""
from __future__ import annotations


def fill(hud, radar_state) -> None:
  """Leaves the message untouched when there is nothing to say, which keeps the port's usual values."""
  lead = radar_state.leadOne
  hud.realLeadData = True
  if lead.present:
    hud.leadDistance, hud.leadRelSpeed = lead.dRel, lead.vRel
