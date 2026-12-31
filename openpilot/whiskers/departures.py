"""A quiet chime when the light turns green or the car ahead leaves, while the car stands (WhiskersPilot).

Both only tell the driver, once per stop. Neither says anything while the driver is on the gas, in park, reverse or neutral, or without current
data. Two things tell that the light is green: the sign camera, which has seen this one red while the car stood, and the driving model's plan, which
wanted to stand and now wants to go. The plan alone hardly ever does: at a real light it says "stop" until the driver presses the gas.
"""
from __future__ import annotations

from opendbc.car.structs import car
from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived.events import ET, Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert

GearShifter = car.CarState.GearShifter
FORWARD = (GearShifter.drive, GearShifter.sport, GearShifter.low, GearShifter.eco, GearShifter.manumatic, GearShifter.brake)

SHOW_SECONDS = 3.0

# the car ahead
BEHIND = 15.0        # m, the farthest a car can be and count as the one we stand behind
GONE = 4.0           # m farther than it stood
MOVING = 0.5         # m/s
LEAD_HELD = 0.5      # s
LEAD_WAIT = 2.0      # s standing before it counts

# the light
LIGHT_WAIT = 4.0     # s standing before it counts: at a stop sign the model wants to go almost at once
SAW_STOP = 2.0       # s the model has to have wanted to stand, with nobody ahead
AFTER_LEAD = 1.0     # s after a car ahead was last seen
STOP_WITHIN = 6.0    # m: a plan that goes no farther in its 10 s is a stop
GO_BEYOND = 15.0     # m: one that goes this far is a go
GO_HELD = 1.0        # s
NEAR_LIGHT = (-4.0, 30.0)  # m to the line of the light we stand at, as the sign camera tells it
SAW_RED = 1.0        # s that it has to have been red for us, while the car stood...
SAW_GREEN = 0.3      # ...and then green: two looks of the sign camera


def _chime(name: str, text: str, sound=AudibleAlert.preAlert) -> Alert:
  # not ET.WARNING: those are cleared while openpilot isn't engaged
  alert = Alert(text, "", AlertStatus.normal, AlertSize.small, Priority.LOWER, VisualAlert.none, sound, .2)
  alert.alert_type, alert.event_type = f"{name}/{ET.PERMANENT}", ET.PERMANENT
  return alert


LEFT = _chime("leadDeparture", "Car Ahead Has Left")
GREEN = _chime("greenLight", "Light May Be Green")
WAITING = _chime("waitingForGas", "Stopped: Press the Gas to Go", AudibleAlert.none)


class _AtAStop:
  """What both share: how long the car has stood, and saying it once."""
  def __init__(self):
    self._new_stop()

  def _new_stop(self) -> None:
    self.standing = 0.0
    self.said = False
    self.saying = 0.0   # s the chime has left on the screen

  def _stands(self, CS) -> bool:
    """Whether there is anything to watch for. A new stop begins once the car has moved or left a forward gear."""
    if not CS.canValid or not CS.standstill or CS.gearShifter not in FORWARD:
      self._new_stop()
      return False
    self.standing += DT_CTRL
    if CS.gasPressed:  # the driver is on the way already
      self.said, self.saying = True, 0.0
    return True

  def _say(self, alert: Alert) -> Alert | None:
    if self.saying <= 0.0:
      return None
    self.saying -= DT_CTRL
    return alert

  def _now(self) -> None:
    self.said, self.saying = True, SHOW_SECONDS


class LeadDeparture(_AtAStop):
  def _new_stop(self) -> None:
    super()._new_stop()
    self.gap: float | None = None  # m, the closest the car ahead has stood
    self.gone = 0.0

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    if not self._stands(CS):
      return None
    if not self.said and sm.alive['radarState'] and sm.valid['radarState']:
      lead = sm['radarState'].leadOne
      if not lead.present:
        self.gone = 0.0
      elif lead.vLead < MOVING:
        self.gap = lead.dRel if self.gap is None else min(self.gap, lead.dRel)
        self.gone = 0.0
      elif self.standing >= LEAD_WAIT and self.gap is not None and self.gap <= BEHIND and lead.dRel - self.gap >= GONE:
        self.gone += DT_CTRL
        if self.gone >= LEAD_HELD:
          self._now()
    else:
      self.gone = 0.0
    return self._say(LEFT)


class GreenLight(_AtAStop):
  def _new_stop(self) -> None:
    super()._new_stop()
    self.stop_seen = self.go = 0.0
    self.since_lead = AFTER_LEAD
    self.red: dict[int, float] = {}  # s that each light has been red for us
    self.green = 0.0

  def _turned_green(self, sm) -> bool:
    """Whether the sign camera saw the light that we stand at turn green, and sees no other one that is red for us"""
    if not sm.alive['whiskersRoadSigns'] or not sm.valid['whiskersRoadSigns']:
      self.green = 0.0
      return False
    lights = [s for s in sm['whiskersRoadSigns'].stops if str(s.kind) == "signal" and s.camera and NEAR_LIGHT[0] < s.distance < NEAR_LIGHT[1]]
    red = [s.id for s in lights if str(s.lamp) == "red" and str(s.action) == "stop"]
    for light in red:
      self.red[light] = self.red.get(light, 0.0) + DT_CTRL
    green = not red and any(str(s.lamp) == "green" and self.red.get(s.id, 0.0) >= SAW_RED for s in lights)
    self.green = self.green + DT_CTRL if green else 0.0
    return self.green >= SAW_GREEN

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    if not self._stands(CS):
      return None
    ready = all(sm.alive[s] and sm.valid[s] for s in ('modelV2', 'radarState'))
    model = sm['modelV2']
    x = model.position.x
    if not ready or not len(x):
      self.stop_seen = self.go = 0.0
      return self._say(GREEN)
    turned_green = self._turned_green(sm)
    lead = sm['radarState'].leadOne.present or (len(model.leadsV3) > 0 and model.leadsV3[0].prob > 0.5 and model.leadsV3[0].x[0] < 30.0)
    self.since_lead = 0.0 if lead else self.since_lead + DT_CTRL
    if self.since_lead < AFTER_LEAD:  # behind a car, the other chime is the one to hear
      self.stop_seen = self.go = 0.0
    elif not self.said:
      if turned_green:
        self._now()
      elif model.action.shouldStop or x[-1] < STOP_WITHIN:
        self.stop_seen += DT_CTRL
        self.go = 0.0
      elif x[-1] > GO_BEYOND and self.stop_seen >= SAW_STOP and self.standing >= LIGHT_WAIT:
        self.go += DT_CTRL
        if self.go >= GO_HELD:
          self._now()
      else:
        self.go = 0.0
    return self._say(GREEN)


class WaitingForGas:
  """Says why the car stays where it is after a complete stop (approach.py). No sound: the green light chime has one."""

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    if not sm.alive['whiskersSpeedPlan'] or not sm.valid['whiskersSpeedPlan'] or not sm['whiskersSpeedPlan'].approach.holding or CS.gasPressed:
      return None
    return WAITING
