"""Says before a turn that the usual steering torque can't finish it, when it won't be steered by angle (WhiskersPilot): WhiskersTooTight, for selfdrived.

spas_steering.py steers tight turns by angle, which has no such limit. But it may be off, refused by the power steering, above its speed, or a hand or a fault
has ended it in the turn. Then torque has to do it. openpilot's "Take Control" comes when the motor already gives all it has and the car is running wide. This
looks at the next 4 s of the driving model's path instead. TightTurnWarning in tight_turn.py does it by the map, but only on a route.

The limits come from 118 recorded minutes with the steering on. Of 12 turns that took over 0.8 of what torque can do, 10 were over it in the path before, 9 of
them by 1.4 s or more. If torque had steered everywhere it would have spoken 30 times, 19 of them where over 0.7 was needed. Above 38 mph, where torque always
steers, 0.8 came six times and was never needed, 0.9 once.

It says something and changes nothing about the driving.
"""
from __future__ import annotations

import math

from opendbc.car.structs import car
from opendbc.car.vehicle_model import VehicleModel
from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived.events import ET, Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert
from openpilot.whiskers.path_load import path_load

ALERT_TYPE = f"whiskersTooTight/{ET.WARNING}"
TOO_TIGHT, TOO_TIGHT_FAST = 0.8, 0.9  # of what torque can do
FAST = 17.0              # m/s, 38 mph
OVER_BELOW = 0.5         # the turn is over...
OVER_AFTER = 1.0         # ...after so many s
SURE = 3                 # of the model's messages in a row, 0.15 s
TORQUE_FOR = 0.6         # s that torque has to steer without a hand: angle steering may just be about to begin
CHIME_SECONDS = 0.3      # shown for so long, soundd plays it to its end
SHOW_SECONDS = 2.0       # at least, if no hand comes
AGAIN_AFTER = 5.0        # s between two chimes


class TooTight:
  def __init__(self):
    self.VM: VehicleModel | None = None
    self.capacity = 1.0
    self.load = 0.0
    self.sure = 0                 # of the model's messages
    self.easy = math.inf          # s since the path needed much
    self.by_torque = 0.0          # s that torque steers, without a hand
    self.show = 0.0               # s still to show it
    self.since_chime = math.inf   # s
    self.heard = CHIME_SECONDS    # s of the chime under way

  def read_settings(self, params: Params) -> None:
    data = params.get("CarParams") if self.VM is None else None
    if data:
      CP = messaging.log_from_bytes(data, car.CarParams)
      if CP.lateralTuning.which() == "torque":
        self.VM, self.capacity = VehicleModel(CP), max(CP.lateralTuning.torque.latAccelFactor, 1.0)

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    self.show = max(self.show - DT_CTRL, 0.0)
    self.since_chime += DT_CTRL
    self.easy += DT_CTRL
    known = self.VM is not None and sm.alive['modelV2'] and sm.valid['modelV2']
    by_angle = sm['whiskersCarState'].steersByAngle and sm.alive['whiskersCarState']
    torque_alone = known and engaged and not by_angle and not CS.steeringPressed and not CS.brakePressed and not CS.standstill
    self.by_torque = self.by_torque + DT_CTRL if torque_alone else 0.0
    if not known:
      self.sure = 0
    elif sm.updated['modelV2']:
      self.load = path_load(sm['modelV2'], self.VM, self.capacity)
      self.sure = self.sure + 1 if self.load > (TOO_TIGHT_FAST if CS.vEgo > FAST else TOO_TIGHT) else 0
      self.easy = 0.0 if self.load > OVER_BELOW else self.easy
    if self.by_torque < TORQUE_FOR or self.easy > OVER_AFTER:
      self.show = 0.0
      return None
    if self.sure >= SURE:
      if self.show <= 0.0 and self.since_chime > AGAIN_AFTER:
        self.heard = 0.0
      self.show = SHOW_SECONDS
    if self.show <= 0.0:
      return None
    chime = self.heard < CHIME_SECONDS
    if chime and shown == ALERT_TYPE:
      self.heard += DT_CTRL
      self.since_chime = 0.0
    alert = Alert("Steer This Turn", "Too Tight for the Steering Motor", AlertStatus.userPrompt, AlertSize.mid, Priority.LOWER, VisualAlert.steerRequired,
                  AudibleAlert.prompt if chime else AudibleAlert.none, .2)
    alert.alert_type, alert.event_type = ALERT_TYPE, ET.WARNING
    return alert
