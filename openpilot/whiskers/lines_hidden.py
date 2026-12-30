"""Says in the cold that the driving model hardly sees the lane's lines, as on a road covered with snow (WhiskersPilot).

Without lines the model has only wheel tracks to go by. On a simulated road covered with snow it drove 0.3 to 0.8 m left of the lane's middle, up to 1.0 m
and onto the line in the middle of the road, and nothing told the driver. It was 0.3 to 0.4 sure of the lines then, and 0.9 and more on a wet road in
falling snow that shows them. On real roads without snow it is more than 0.86 sure for 90% of the time, but not always: worn paint, wide crossings and
streets without any are there in summer too.

So how sure it has to be depends on the weather. With the wipers on near freezing, or not long ago, there may be snow on the road: little is enough to say
it. In the cold alone the lines have to be gone. 132 recorded engaged minutes above 24 mph, all without snow, would have had it 5 times with the first rule
and never with the second.
It says something and changes nothing about the driving. The numbers come from drawings of snow and drives without it: look again after a drive in snow.
"""
from __future__ import annotations

import math

from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived.events import Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert

ALERT_TYPE = "whiskersLinesHidden/warning"
SURE_IN_SNOW = 0.5       # of 1, the surer of the lane's two lines
SURE_IN_THE_COLD = 0.3
AVERAGED = 4.0           # s, and at least so long since it steers at this speed
FAST = 10.7              # m/s, 24 mph. Slower, it is a parking lot, a turn or a street without paint
COLD = 3.0               # degrees C, as in rain_ice.py
WIPED_WITHIN = 1800.0    # s, as SLIPPERY_FOR in approach.py
SHOW_SECONDS = 5.0       # on the screen
AGAIN_AFTER = 300.0      # s, while they are still hard to see
GIVE_UP_SECONDS = 20.0   # if other alerts cover it this long, it waits for the next time


class LinesHidden:
  def __init__(self):
    self.sure = 1.0                      # averaged
    self.newest = 1.0
    self.steers = 0.0                    # s that it matters
    self.since_wiped = math.inf          # s
    self.wait = 0.0                      # s until it may be said again
    self.showing: float | None = None    # s on the screen so far
    self.due = 0.0

  def look(self, sm, v_ego: float, engaged: bool) -> float | None:
    """How sure the model has to be of a line now. None: it doesn't matter, or nobody knows."""
    known = sm.alive['whiskersCarState'] and sm.valid['whiskersCarState']
    car = sm['whiskersCarState']
    self.since_wiped = 0.0 if known and str(car.wipers) in ("intermittent", "low", "high") else self.since_wiped + DT_CTRL
    if not engaged or v_ego < FAST or not known or not car.outsideTempValid or car.outsideTemp > COLD:
      return None
    if not (sm.alive['modelV2'] and sm.valid['modelV2']):
      return None
    if sm.updated['modelV2']:
      model = sm['modelV2']
      if model.meta.laneChangeState != 'off' or len(model.laneLineProbs) != 4:
        return None
      self.newest = max(model.laneLineProbs[1], model.laneLineProbs[2])
    return SURE_IN_SNOW if self.since_wiped < WIPED_WITHIN else SURE_IN_THE_COLD

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    enough = self.look(sm, CS.vEgo, engaged)
    if enough is None:
      self.sure = self.newest = 1.0
      self.steers = 0.0
    else:
      self.sure += (self.newest - self.sure) * DT_CTRL / AVERAGED
      self.steers += DT_CTRL
    self.wait = max(self.wait - DT_CTRL, 0.0)
    if self.showing is None and enough is not None and self.sure < enough and self.steers >= AVERAGED and self.wait <= 0:
      self.showing, self.due = 0.0, 0.0
    if self.showing is None:
      return None
    self.due += DT_CTRL
    if shown == ALERT_TYPE:
      self.showing += DT_CTRL
    if enough is None or self.showing >= SHOW_SECONDS or self.due >= GIVE_UP_SECONDS:
      self.showing, self.wait = None, AGAIN_AFTER
      return None
    alert = Alert("Lane Lines Hard to See: Hold the Wheel", "", AlertStatus.userPrompt, AlertSize.small, Priority.LOWER, VisualAlert.none,
                  AudibleAlert.prompt, .2)
    alert.alert_type = ALERT_TYPE
    return alert
