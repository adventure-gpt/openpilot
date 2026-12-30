"""Says in the cold that the driving model sees no lane lines, as on a road covered with snow (WhiskersPilot).

Without lines the model has no lane to hold. On a simulated road covered with snow it left the lane in every bend, by 1.6 to 3.3 m and already at 25 mph,
and nothing told the driver. On real roads without snow it is nearly always sure of a line: in 132 engaged minutes above 24 mph this would never have
spoken, below that seven times, on streets without paint. The model holds those by their edges, so it is for the cold and from 24 mph up only. It says
something and changes nothing about the driving.
"""
from __future__ import annotations

from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived.events import Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert

ALERT_TYPE = "whiskersLinesHidden/warning"
SURE = 0.3               # of 1. Below it for both lines of the lane there is nothing to hold on to
HIDDEN_SECONDS = 4.0     # more of them without a line than with one: crossings and worn paint are over sooner
FAST = 10.7              # m/s, 24 mph
COLD = 3.0               # degrees C, as in rain_ice.py
SHOW_SECONDS = 5.0       # on the screen
AGAIN_AFTER = 120.0      # s, while they are still hidden
GIVE_UP_SECONDS = 20.0   # if other alerts cover it this long, it waits for the next time


class LinesHidden:
  def __init__(self):
    self.hidden = 0.0                    # s without lines, less the ones with
    self.none = False                    # in the newest picture
    self.wait = 0.0                      # s until it may be said again
    self.showing: float | None = None    # s on the screen so far
    self.due = 0.0

  def look(self, sm, v_ego: float, engaged: bool) -> bool | None:
    """Whether there are no lines. None: it doesn't matter now, or nobody knows."""
    if not engaged or v_ego < FAST or not all(sm.alive[s] and sm.valid[s] for s in ('modelV2', 'whiskersCarState')):
      return None
    car = sm['whiskersCarState']
    if not car.outsideTempValid or car.outsideTemp > COLD:
      return None
    if sm.updated['modelV2']:
      model = sm['modelV2']
      if model.meta.laneChangeState != 'off' or len(model.laneLineProbs) != 4:
        return None
      self.none = max(model.laneLineProbs[1], model.laneLineProbs[2]) < SURE
    return self.none

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    none = self.look(sm, CS.vEgo, engaged)
    if none is None:
      self.hidden = 0.0
    else:
      self.hidden = min(max(self.hidden + (DT_CTRL if none else -DT_CTRL), 0.0), 2 * HIDDEN_SECONDS)
    self.wait = max(self.wait - DT_CTRL, 0.0)
    if self.showing is None and self.hidden >= HIDDEN_SECONDS and self.wait <= 0:
      self.showing, self.due = 0.0, 0.0
    if self.showing is None:
      return None
    self.due += DT_CTRL
    if shown == ALERT_TYPE:
      self.showing += DT_CTRL
    if none is None or self.showing >= SHOW_SECONDS or self.due >= GIVE_UP_SECONDS:
      self.showing, self.wait = None, AGAIN_AFTER
      return None
    alert = Alert("No Lane Lines: Steer Yourself", "", AlertStatus.userPrompt, AlertSize.small, Priority.LOWER, VisualAlert.none, AudibleAlert.prompt, .2)
    alert.alert_type = ALERT_TYPE
    return alert
