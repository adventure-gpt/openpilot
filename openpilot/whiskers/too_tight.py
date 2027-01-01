"""Says before a turn that the steering can't finish it (WhiskersPilot): WhiskersTooTight, for selfdrived.

spas_steering.py steers tight turns by angle, since home28 with all of the wheel's range. So by angle it speaks when the wheel isn't where the path wants it
(angleOffPath), and before a turn of which the model's path already shows over 300 degrees. In 98 recorded tight turns, simulated with motors of 105 degrees per
second and up, angleOffPath alone came before every one that ended over 1 m off. Until home27 it spoke from 150 on, because angle steering ended at 200: now
that would be 88 of 93 turns that it holds, and 300 is 36.

Angle steering may also be off, refused by the power steering, above its speed, or a hand or a fault has ended it in the turn. Then torque has to do it.
openpilot's "Take Control" comes when the motor already gives all it has and the car is running wide. This looks at the next 4 s of the driving model's path
instead. TightTurnWarning in tight_turn.py does it by the map, but only on a route.

Until home35 it spoke from 0.8 of what torque can do. Torque does such bends: on 0000004f it said so four times, and torque then made all four. The path shows
them about a quarter tighter than they are driven, as the car slows down more than the model plans. Replayed over 435 recorded minutes with the steering on:

  limit                            spoke   and torque made it, without a hand   before the 16 bends beyond torque   s before, median
  0.8, 0.9 above 38 mph            79      26                                   12                                  3.7
  0.95                             39      8                                    10                                  1.8
  0.95, or 0.85 for a second       45      10                                   10                                  2.3

The two that it misses now took 1.10 and 1.11 of torque, the other four began with his hand on the wheel or at 7 to 9 mph.
For those there is still "Take Control".

Not below SLOWEST: there is time to steer, and at 00000051 4:22 it came while the car rolled up to a line with 1.5 mph.

It always goes by what steers at that moment. When angle steering takes the bend after all, the alert ends at once.

It says something and changes nothing about the driving.
"""
from __future__ import annotations

import math

from opendbc.car.structs import car
from opendbc.car.vehicle_model import VehicleModel
from openpilot.cereal import messaging
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived.events import ET, Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert
from openpilot.whiskers.path_load import path_angle, path_load

ALERT_TYPE = f"whiskersTooTight/{ET.WARNING}"
TOO_TIGHT = 0.95         # of what torque can do
NEARLY = 0.85            # the same, if the path goes on needing it...
NEARLY_FOR = 20          # ...for so many of the model's messages in a row, 1 s
ANGLE_TOO_TIGHT = 300.0  # degrees at the wheel, while it steers by angle
ANGLE_OVER_BELOW = 100.0
OVER_BELOW = 0.5         # the turn is over...
OVER_AFTER = 1.0         # ...after so many s
SURE = 3                 # of the model's messages in a row, 0.15 s
TORQUE_FOR = 0.6         # s that torque has to steer without a hand: angle steering may just be about to begin
SLOWEST = 5 * CV.MPH_TO_MS
CHIME_SECONDS = 0.3      # shown for so long, soundd plays it to its end
SHOW_SECONDS = 2.0       # at least, if no hand comes
AGAIN_AFTER = 5.0        # s between two chimes


class TooTight:
  def __init__(self):
    self.VM: VehicleModel | None = None
    self.capacity = 1.0
    self.load = 0.0
    self.sure = self.nearly = 0   # of the model's messages
    self.easy = math.inf          # s since the path needed much
    self.by_torque = 0.0          # s that torque steers, without a hand
    self.angle = 0.0              # degrees at the wheel that the path needs
    self.angle_sure = 0           # of the model's messages
    self.was_by_angle = False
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
    nobody_else = known and engaged and not CS.steeringPressed and not CS.brakePressed and not CS.standstill
    self.by_torque = self.by_torque + DT_CTRL if nobody_else and not by_angle else 0.0
    if by_angle and not self.was_by_angle:
      self.show = 0.0             # it was said of torque
    self.was_by_angle = by_angle
    off_path = by_angle and sm['whiskersCarState'].angleOffPath
    if not known:
      self.sure = self.nearly = self.angle_sure = 0
    elif sm.updated['modelV2']:
      self.load = path_load(sm['modelV2'], self.VM, self.capacity)
      self.sure = self.sure + 1 if self.load > TOO_TIGHT else 0
      self.nearly = self.nearly + 1 if self.load > NEARLY else 0
      self.angle = path_angle(sm['modelV2'], self.VM)
      self.angle_sure = self.angle_sure + 1 if self.angle > ANGLE_TOO_TIGHT else 0
      hard = self.angle > ANGLE_OVER_BELOW if by_angle else self.load > OVER_BELOW
      self.easy = 0.0 if hard else self.easy
    if off_path:
      self.easy = 0.0
    if not (nobody_else if by_angle else self.by_torque >= TORQUE_FOR) or self.easy > OVER_AFTER or CS.vEgo < SLOWEST:
      self.show = 0.0
      return None
    if off_path or (self.angle_sure >= SURE if by_angle else self.sure >= SURE or self.nearly >= NEARLY_FOR):
      if self.show <= 0.0 and self.since_chime > AGAIN_AFTER:
        self.heard = 0.0
      self.show = SHOW_SECONDS
    if self.show <= 0.0:
      return None
    chime = self.heard < CHIME_SECONDS
    if chime and shown == ALERT_TYPE:
      self.heard += DT_CTRL
      self.since_chime = 0.0
    # a car that can steer by angle, but doesn't now, perhaps could make it that way
    without_angle = not by_angle and str(sm['whiskersCarState'].angleSteering) != "unknown" and self.angle <= ANGLE_TOO_TIGHT
    why = "Too Tight Without Angle Steering" if without_angle else "Too Tight for the Steering Motor"
    alert = Alert("Steer This Turn", why, AlertStatus.userPrompt, AlertSize.mid, Priority.LOWER, VisualAlert.steerRequired,
                  AudibleAlert.prompt if chime else AudibleAlert.none, .2)
    alert.alert_type, alert.event_type = ALERT_TYPE, ET.WARNING
    return alert
