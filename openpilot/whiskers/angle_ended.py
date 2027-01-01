"""The power steering has ended angle steering with a short fault, and the usual torque has taken over at once (WhiskersPilot), for selfdrived.

On 2027-01-01 (0000004a, 3:20.9), at 29 mph on a straight road, the power steering left the angle by itself and said for 0.05 s that it takes no torque. 0.09 s
after the fault began the usual torque steered. openpilot's "TAKE CONTROL IMMEDIATELY" was on the screen for 2 s, with its alarm, and scared the passenger.

So that alert waits for WAIT seconds, but only if the power steering steered by angle until then, the road is straight, now and for the next second, and no
hand is on the wheel. If torque steers by then, a quiet text says what has happened. If not, the alert comes as before, and it also stays while torque doesn't
steer although it should, after the fault is gone. A second fault soon after the first isn't made milder. Nothing about the steering itself changes: controlsd
lets go for as long as the fault lasts, as always.

Whether torque steers is what the car says (CF_Mdps_ToiActive), not what was asked for. In a bend the driver is told as before, see spas_steering.py.
"""
from __future__ import annotations

import math

from openpilot.cereal import log
from openpilot.common.realtime import DT_CTRL
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.selfdrived.events import ET, Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert

EventName = log.OnroadEvent.EventName

FAULTS = ("steerTempUnavailable", "steerTempUnavailableSilent")
WAIT = 0.25              # s from the fault on. Torque took 0.09 on the road, and what the car says comes up to 0.1 later
RECENT = 0.3             # s since it steered by angle
STRAIGHT = 0.5           # m/s^2 sideways, as in spas_steering.py
AHEAD = 1.0              # s of the model's path
AGAIN = 10.0             # s after the last one in which a fault isn't made milder
WITHOUT = 2.0            # s for which the alert stays without torque. Before that spas_steering.py makes a permanent fault of it
SHOW = 3.0               # s


def quiet_alert() -> Alert:
  alert = Alert("Usual Steering Took Over", "Steering by angle has ended for now", AlertStatus.normal, AlertSize.small, Priority.LOWER, VisualAlert.none,
                AudibleAlert.none, .2)
  alert.alert_type, alert.event_type = f"whiskersAngleEnded/{ET.WARNING}", ET.WARNING
  return alert


def is_straight(sm, v: float) -> bool:
  """The car, and the model's path for the next second"""
  if not all(sm.alive[name] and sm.valid[name] for name in ('modelV2', 'controlsState')):
    return False
  model = sm['modelV2']
  ahead = [rate * speed for t, rate, speed in zip(model.orientationRate.t, model.orientationRate.z, model.velocity.x, strict=False) if t <= AHEAD]
  sideways = [*ahead, model.action.desiredCurvature * v ** 2, sm['controlsState'].curvature * v ** 2]
  return len(ahead) > 0 and all(abs(a) < STRAIGHT for a in sideways)


class AngleEnded:
  def __init__(self):
    self.alert = quiet_alert()
    self.since_angle = math.inf  # s since the power steering steered by angle
    self.since_fault = math.inf  # s since the last fault that was looked at here
    self.was_fault = False
    self.waits = self.without = False  # for torque, and: it didn't come
    self.show = 0.0              # s
    self.failed = False

  def update(self, events: list, CS, sm, enabled: bool) -> list:
    """Every step. events: those of the car. Returns the ones that count"""
    if self.failed:
      return events
    try:
      return self._update(events, CS, sm, enabled)
    except Exception:
      cloudlog.exception("angle ended failed, and is off for this drive")
      self.failed, self.show = True, 0.0
      return events

  def _update(self, events: list, CS, sm, enabled: bool) -> list:
    car = sm['whiskersCarState']
    known = sm.alive['whiskersCarState'] and sm.valid['whiskersCarState']
    self.since_angle = 0.0 if known and car.steersByAngle else self.since_angle + DT_CTRL
    off = known and str(car.angleSteering).startswith("off")  # not "for now": angle_off.py says it
    self.show = max(self.show - DT_CTRL, 0.0) if enabled and not off else 0.0
    begins = CS.steerFaultTemporary and not self.was_fault
    self.was_fault = CS.steerFaultTemporary
    if begins:
      again = self.since_fault < AGAIN
      self.waits = known and enabled and self.since_angle < RECENT and not again and not CS.steeringPressed and is_straight(sm, CS.vEgo)
      self.without, self.since_fault, self.show = False, 0.0, 0.0
    else:
      self.since_fault += DT_CTRL
    if not (self.waits or self.without):
      return events
    if not enabled or CS.steeringPressed or CS.steerFaultPermanent:
      self.waits = self.without = False
      return events
    if not CS.steerFaultTemporary and known and car.steersByTorque:
      if self.waits:
        self.show = SHOW
        cloudlog.event("torque took over from angle steering", seconds=self.since_fault)
      self.waits = self.without = False
      return events
    if self.waits and self.since_fault < WAIT:
      return [e for e in events if e.name not in FAULTS]
    self.waits = False
    # the fault is gone and torque still doesn't steer. Not while nobody asks for it, as with the driver's own turn signal on
    self.without = self.since_fault < WITHOUT and (CS.steerFaultTemporary or sm['carControl'].latActive)
    if self.without and not any(e.name in FAULTS for e in events):
      events = [*events, log.OnroadEvent.new_message(name=EventName.steerTempUnavailable, softDisable=True, noEntry=True)]
    return events

  def notice(self) -> Alert | None:
    return self.alert if self.show > 0.0 else None
