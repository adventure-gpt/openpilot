"""A late deviceState or managerState alone doesn't switch WhiskersPilot off (WhiskersPilot).

On 2027-01-01 (00000051, 4:53 and 5:14) the 3X's own disk stood still for 7 and 8 s. hardwared waited for it, deviceState was missing for that long, and
selfdrived switched off: "Communication Issue Between Processes". Everything that drives the car went on without a gap.

Nothing in the control loop reads these two: temperatures, free space, and which processes run. So for PATIENCE seconds after the last of them only a text
says so (LateStatus). After that openpilot's own rule applies, as it does at once to every other service, to a message that says it isn't valid, and to one
that never came.
"""
from __future__ import annotations

from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived.events import Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert

SERVICES = ("deviceState", "managerState")
PATIENCE = 12.0      # s since the last message. The stalls took 6.8 and 8.4. openpilot calls them missing after 5
ALERT_TYPE = "whiskersLateStatus/warning"


def waits_for(sm) -> set[str]:
  """Those of SERVICES that are late, and not for too long yet"""
  return {s for s in SERVICES if s in sm.data and sm.seen[s] and sm.valid[s] and not sm.all_checks([s])
          and (sm.frame - sm.recv_frame[s]) * DT_CTRL < PATIENCE}


def needed(sm) -> list[str]:
  """The services that have to be on time now"""
  late = waits_for(sm)
  return [s for s in sm.data if s not in late]


class LateStatus:
  """For notices.py"""
  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    if not engaged or all(sm.alive[s] for s in waits_for(sm)):  # after it is back its average rate stays low for a moment, which is no news
      return None
    alert = Alert("3X Status Is Late", "Still driving. Be ready to take over", AlertStatus.normal, AlertSize.small, Priority.LOWER,
                  VisualAlert.none, AudibleAlert.none, .2)
    alert.alert_type = ALERT_TYPE
    return alert
