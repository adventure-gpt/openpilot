"""Rain and ice, as far as the car knows: the wipers and the outside temperature (WhiskersPilot).

It only says something: "leave more room" once the wipers have run for a while, and "ice possible" near freezing. Each once a drive, and again only
after the reason has been gone for a long time. It changes nothing about the driving.
"""
from __future__ import annotations

import time
from collections.abc import Callable

from openpilot.selfdrive.selfdrived.events import Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert

WIPING_SECONDS = 60.0  # of wiping before it counts as rain: washing the windshield and a single wipe take much less
WIPING_PAUSE = 20.0  # s without wiping that don't end a spell of rain
FREEZING = 3.0  # degrees C. Bridges and shade freeze before the air at the sensor does
NOT_FREEZING = 5.0  # degrees C, above which the cold is over
COLD_SECONDS = 10.0  # s it has to stay cold, so one odd reading says nothing
AGAIN_AFTER = 30 * 60.0  # s without the reason before the same thing is said again
SHOW_SECONDS = 5.0  # on the screen
GIVE_UP_SECONDS = 60.0  # if other alerts keep covering it this long, it is old news


class Once:
  """One thing to say: due once, then not again until its reason has been gone for long."""

  def __init__(self, alert_type: str):
    self.alert_type = alert_type
    self.said = False
    self.gone_since: float | None = None
    self.due_since: float | None = None
    self.shown = 0.0

  def update(self, now: float, dt: float, happening: bool, gone: bool, shown: str) -> bool:
    """Whether to say it now. happening: the reason is there. gone: it surely isn't; neither means that the car doesn't say."""
    if gone:
      self.gone_since = now if self.gone_since is None else self.gone_since
      if now - self.gone_since >= AGAIN_AFTER:
        self.said = False
    else:
      self.gone_since = None
    if happening and not self.said:
      self.said, self.due_since, self.shown = True, now, 0.0
    if self.due_since is not None:
      if shown == self.alert_type:
        self.shown += dt
      if gone or self.shown >= SHOW_SECONDS or now - self.due_since >= GIVE_UP_SECONDS:
        self.due_since = None
    return self.due_since is not None


class RainIce:
  def __init__(self, clock: Callable[[], float] = time.monotonic):
    self.clock = clock
    self.last: float | None = None
    self.wiping_since: float | None = None
    self.wiped_at: float | None = None
    self.cold_since: float | None = None
    self.rain = Once("whiskersRain/warning")
    self.ice = Once("whiskersIce/warning")

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    now = self.clock()
    dt, self.last = 0.0 if self.last is None else min(now - self.last, 1.0), now
    state = sm['whiskersCarState']
    known = sm.alive['whiskersCarState'] and sm.valid['whiskersCarState']

    wipers = str(state.wipers) if known else "unknown"
    if wipers in ("intermittent", "low", "high"):
      self.wiping_since = now if self.wiping_since is None else self.wiping_since
      self.wiped_at = now
    elif self.wiped_at is None or now - self.wiped_at > WIPING_PAUSE:
      self.wiping_since = None
    raining = self.wiping_since is not None and self.wiped_at - self.wiping_since >= WIPING_SECONDS
    dry = wipers == "off" and self.wiping_since is None

    temperature = state.outsideTemp if known and state.outsideTempValid else None
    if temperature is not None and temperature <= FREEZING:
      self.cold_since = now if self.cold_since is None else self.cold_since
    else:
      self.cold_since = None
    cold = self.cold_since is not None and now - self.cold_since >= COLD_SECONDS
    warm = temperature is not None and temperature > NOT_FREEZING

    ice = self.ice.update(now, dt, cold, warm, shown)
    rain = self.rain.update(now, dt, raining, dry, shown)
    if ice:
      return alert(self.ice.alert_type, "Ice Possible")
    if rain:
      return alert(self.rain.alert_type, "Rain: Leave More Room")
    return None


def alert(alert_type: str, text: str) -> Alert:
  """A small line at the bottom without a sound, under every alert of openpilot's own."""
  a = Alert(text, "", AlertStatus.normal, AlertSize.small, Priority.LOWER, VisualAlert.none, AudibleAlert.none, .2)
  a.alert_type = alert_type
  return a
