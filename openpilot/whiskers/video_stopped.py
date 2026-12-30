"""Says that the video recording stopped (WhiskersPilot).

On 2026-12-30 the encoder hung 8 s into a drive of 44 minutes, and nothing told the driver. Now it is started again (video_restart.py). It is said once
in a drive, and once more if there is no video for the rest of it. It changes nothing about the driving.
"""
from __future__ import annotations

from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived.events import Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert

ALERT_TYPE = "whiskersVideoStopped/warning"
SHOW_SECONDS = 6.0
GONE_SECONDS = 15.0  # without encoderd. A restart takes 1 to 3

STOPPED = ("Video Recording Stopped", "Starting it again. Driving isn't affected")
GONE = ("No Video for the Rest of This Drive", "The logs go on. Driving isn't affected")


class VideoStopped:
  def __init__(self):
    self.pid = 0           # of the encoderd that was seen first
    self.gone = False
    self.missing = 0.0     # s that it has been gone
    self.to_say: list[tuple[str, str]] = []
    self.said: set[tuple[str, str]] = set()
    self.shown = 0.0       # s

  def say(self, text: tuple[str, str]) -> None:
    if text not in self.said:
      self.said.add(text)
      self.to_say, self.shown = [text], 0.0  # the newer one is the one that is true

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    if sm.updated['managerState']:
      state = next((p for p in sm['managerState'].processes if p.name == "encoderd"), None)
      wanted = state is not None and state.shouldBeRunning  # not at the end of the drive
      self.gone = wanted and not state.running
      if wanted and not self.gone:
        self.pid = self.pid or state.pid
      if self.gone or (wanted and state.pid != self.pid):  # mostly it is back before managerState could say that it was gone
        self.say(STOPPED)
    self.missing = self.missing + DT_CTRL if self.gone else 0.0
    if self.missing > GONE_SECONDS:
      self.say(GONE)

    if shown == ALERT_TYPE:
      self.shown += DT_CTRL
    if self.shown >= SHOW_SECONDS:
      self.to_say = []
    if not self.to_say:
      return None
    alert = Alert(*self.to_say[0], AlertStatus.userPrompt, AlertSize.mid, Priority.LOWER, VisualAlert.none, AudibleAlert.prompt, .2)
    alert.alert_type = ALERT_TYPE
    return alert
