"""The next calendar appointment with a place, offered as a destination (WhiskersPilot, IDEAS.md idea 10).

The phone page takes a calendar's private iCal address (WhiskersCalendarUrl; nothing happens while it is empty). The
device reads it at most every 15 minutes, and only while parked. The next event within 3 hours that has a location the
search knows for sure becomes WhiskersCalendarNext, which the phone page and the recent destinations show.

Neither the address nor anything from an event is ever logged, and event titles are not kept at all.
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

import requests

import openpilot.cereal.messaging as messaging
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation.providers import USER_AGENT, param_str
from openpilot.whiskers.drives import apply_time_zone
from openpilot.whiskers.share_links import public_host

FETCH_EVERY = 15 * 60
RECHECK_EVERY = 60
AHEAD = timedelta(hours=3)
BEHIND = timedelta(minutes=15)  # running late: still where one is going
MAX_FEED = 8 * 1024 * 1024
FETCH_TIME = 30.0
MAX_REDIRECTS = 4
MAX_STEPS = 366 * 25  # days walked to count a COUNT rule
WEEKDAYS = ('MO', 'TU', 'WE', 'TH', 'FR', 'SA', 'SU')
ONLINE = re.compile(r'https?://|\b(?:zoom|teams|webex|google meet|meet\.google|phone|call|online|virtual)\b', re.IGNORECASE)
# Outlook names time zones its own way
WINDOWS_ZONES = {'Eastern Standard Time': 'America/New_York', 'Central Standard Time': 'America/Chicago', 'Mountain Standard Time': 'America/Denver',
                 'US Mountain Standard Time': 'America/Phoenix', 'Pacific Standard Time': 'America/Los_Angeles', 'Alaskan Standard Time': 'America/Anchorage',
                 'Hawaiian Standard Time': 'Pacific/Honolulu', 'Atlantic Standard Time': 'America/Halifax', 'GMT Standard Time': 'Europe/London',
                 'W. Europe Standard Time': 'Europe/Berlin', 'Romance Standard Time': 'Europe/Paris', 'UTC': 'UTC'}


class CalendarError(Exception):
  pass


@dataclass(frozen=True)
class Event:
  start: datetime  # with its own time zone, so that a repeat keeps its time of day
  location: str
  uid: str = ''
  rule: tuple[tuple[str, str], ...] = ()
  excluded: frozenset = frozenset()  # instants (UTC) and dates that don't happen
  replaces: datetime | None = None   # RECURRENCE-ID: the repeat this one stands in for
  canceled: bool = False


def _zone(name: str) -> tzinfo | None:
  name = name.strip('"')
  try:
    return ZoneInfo(WINDOWS_ZONES.get(name, name))
  except Exception:
    return None


def _when(value: str, tzid: str = '') -> datetime | date | None:
  """An iCalendar date or time. Without a zone it is the device's local time."""
  try:
    if len(value) == 8:
      return datetime.strptime(value, '%Y%m%d').date()
    utc = value.endswith('Z')
    moment = datetime.strptime(value.rstrip('Z'), '%Y%m%dT%H%M%S')
  except ValueError:
    return None
  if utc:
    return moment.replace(tzinfo=UTC)
  zone = _zone(tzid) if tzid else None
  return moment.replace(tzinfo=zone) if zone else moment.astimezone()


def _text(value: str) -> str:
  return ' '.join(re.sub(r'\\(.)', lambda m: ' ' if m[1] in 'nN' else m[1], value).split())


def _property(line: str) -> tuple[str, dict, str]:
  match = re.match(r'([A-Za-z0-9-]+)((?:;[A-Za-z0-9-]+=(?:"[^"]*"|[^;:"]*))*):(.*)$', line)
  if match is None:
    return '', {}, ''
  parameters = {k.upper(): v.strip('"') for k, v in re.findall(r';([A-Za-z0-9-]+)=("[^"]*"|[^;:"]*)', match[2])}
  return match[1].upper(), parameters, match[3]


def parse(feed: str) -> list[Event]:
  """The timed events of an iCalendar feed. All-day events are no appointment to drive to."""
  if 'BEGIN:VCALENDAR' not in feed[:2000]:
    raise CalendarError("that address doesn't give a calendar")
  lines = re.sub(r'\r?\n[ \t]', '', feed).splitlines()  # long lines are folded
  events: list[Event] = []
  event: dict[str, Any] | None = None
  excluded: list = []
  nested = 0
  for line in lines:
    if line == 'BEGIN:VEVENT':
      event, excluded, nested = {}, [], 0
    elif event is None:
      continue
    elif line.startswith('BEGIN:'):
      nested += 1  # an alarm inside the event
    elif line == 'END:VEVENT':
      start = event.get('DTSTART')
      if isinstance(start, datetime):
        rule = tuple(tuple(part.upper().split('=', 1)) for part in event.get('RRULE', '').split(';') if '=' in part)
        replaces = event.get('RECURRENCE-ID')
        events.append(Event(start, event.get('LOCATION', ''), event.get('UID', ''), rule, frozenset(excluded),
                            replaces if isinstance(replaces, datetime) else None, event.get('STATUS') == 'CANCELLED'))  # codespell:ignore cancelled
      event = None
    elif line.startswith('END:'):
      nested = max(0, nested - 1)
    elif not nested:
      name, parameters, value = _property(line)
      if name in ('DTSTART', 'RECURRENCE-ID'):
        event[name] = _when(value, parameters.get('TZID', ''))
      elif name == 'EXDATE':
        times = (_when(v, parameters.get('TZID', '')) for v in value.split(','))
        excluded += [t.astimezone(UTC) if isinstance(t, datetime) else t for t in times if t is not None]
      elif name == 'LOCATION':
        event[name] = _text(value)
      elif name in ('UID', 'RRULE', 'STATUS'):
        event[name] = value.strip()
  return events


def occurrences(event: Event, first: datetime, last: datetime) -> list[datetime]:
  """When the event starts between first and last. Daily and weekly repeats; a rarer one only counts the first time."""
  rule = dict(event.rule)
  frequency = rule.get('FREQ', '')
  if frequency not in ('DAILY', 'WEEKLY'):
    return [event.start] if first <= event.start <= last else []
  try:
    interval = max(1, int(rule.get('INTERVAL', 1)))
    count = int(rule['COUNT']) if 'COUNT' in rule else None
  except ValueError:
    return []
  until = _when(rule['UNTIL'], getattr(event.start.tzinfo, 'key', '')) if 'UNTIL' in rule else None
  zone, start_day, clock = event.start.tzinfo, event.start.date(), event.start.time()
  days = {WEEKDAYS.index(d[-2:]) for d in rule.get('BYDAY', '').split(',') if d[-2:] in WEEKDAYS}
  if frequency == 'WEEKLY' and not days:
    days = {start_day.weekday()}
  week_start = WEEKDAYS.index(rule.get('WKST', 'MO')) if rule.get('WKST', 'MO') in WEEKDAYS else 0
  first_week = start_day - timedelta((start_day.weekday() - week_start) % 7)

  def repeats(day: date) -> bool:
    if frequency == 'DAILY':
      return (day - start_day).days % interval == 0 and (not days or day.weekday() in days)
    return day.weekday() in days and ((day - first_week).days // 7) % interval == 0

  # a COUNT has to be counted from the beginning; otherwise only the days around the window matter
  lo, hi = (first.astimezone(zone) - timedelta(1)).date(), (last.astimezone(zone) + timedelta(1)).date()
  day = start_day if count is not None else max(start_day, lo)
  found, counted, steps = [], 0, 0
  while day <= hi and steps < MAX_STEPS:
    steps += 1
    if day == start_day or repeats(day):
      counted += 1
      if count is not None and counted > count:
        break
      moment = datetime.combine(day, clock, zone)
      if (isinstance(until, datetime) and moment > until) or (type(until) is date and day > until):
        break
      if first <= moment <= last and moment.astimezone(UTC) not in event.excluded and day not in event.excluded:
        found.append(moment)
    day += timedelta(1)
  return found


def upcoming(events: list[Event], now: datetime) -> list[tuple[datetime, str]]:
  """(start, location) of what begins from a little before now to three hours ahead, soonest first."""
  replaced = {(e.uid, e.replaces.astimezone(UTC)) for e in events if e.replaces is not None}
  found = []
  for event in events:
    if event.canceled or not event.location:
      continue
    for moment in occurrences(event, now - BEHIND, now + AHEAD):
      if event.replaces is None and event.rule and (event.uid, moment.astimezone(UTC)) in replaced:
        continue
      found.append((moment, event.location))
  return sorted(found, key=lambda x: x[0])


def _secure_url(url: str) -> str:
  url = 'https://' + url.split('://', 1)[1] if url.lower().startswith('webcal://') else url
  parts = urlsplit(url)
  if parts.scheme != 'https' or not parts.hostname:
    raise CalendarError("the address has to start with https:// or webcal://")
  if not public_host(parts.hostname):
    raise CalendarError("that server can't be reached")
  return url


def fetch(url: str) -> str:
  """The feed. https only, never into a private network, with limits on size and time. Errors never name the address."""
  deadline = time.monotonic() + FETCH_TIME
  for _ in range(MAX_REDIRECTS + 1):
    url = _secure_url(url)
    try:
      with requests.get(url, allow_redirects=False, stream=True, timeout=10, headers={'User-Agent': USER_AGENT}) as response:
        if response.status_code in (301, 302, 303, 307, 308):
          url = urljoin(url, response.headers.get('Location', ''))
          continue
        if response.status_code != 200:
          raise CalendarError(f"the server answered {response.status_code}")
        feed = bytearray()
        for chunk in response.iter_content(64 * 1024):
          feed += chunk
          if len(feed) > MAX_FEED or time.monotonic() > deadline:
            raise CalendarError("the calendar is too big")
        return feed.decode('utf-8', 'replace')
    except requests.RequestException:
      raise CalendarError("that server can't be reached") from None
  raise CalendarError("the address keeps redirecting")


def set_url(params: Params, url: str) -> str:
  """Save the calendar's address after reading it once; an empty one turns the feature off."""
  if not url:
    params.remove("WhiskersCalendarUrl")
    params.remove("WhiskersCalendarNext")
    return "Calendar removed."
  if len(url) > 2000:
    raise CalendarError("that address is too long")
  events = parse(fetch(url))
  params.put("WhiskersCalendarUrl", url, block=True)
  params.remove("WhiskersCalendarNext")
  return f"Calendar saved ({len(events)} events)."


def suggestion(params: Params, now: float | None = None) -> dict | None:
  """The stored suggestion, while it is still ahead and the calendar is still set."""
  value = params.get("WhiskersCalendarNext")
  if not isinstance(value, dict) or not param_str(params, "WhiskersCalendarUrl"):
    return None
  try:
    return value if (datetime.now(UTC).timestamp() if now is None else now) < value['start'] + BEHIND.total_seconds() else None
  except (KeyError, TypeError):
    return None


def parked(sm) -> bool:
  """Standing with the car on, in park. With the car off, IsOffroad says so."""
  if not (sm.alive['carState'] and sm.valid['carState']):
    return False
  car_state = sm['carState']
  return car_state.vEgo < 0.5 and car_state.gearShifter == 'park'


class Watcher:
  """Keeps WhiskersCalendarNext up to date. One step() a few times a minute."""

  def __init__(self, params: Params, search_fn=None):
    self.params = params
    self.url = ''
    self.events: list[Event] = []
    self.fetched: float | None = None
    self.checked: float | None = None
    self.places: dict[str, dict | None] = {}  # location text: the place, kept in memory only
    self._search = search_fn

  def _locate(self, location: str) -> dict | None:
    from openpilot.selfdrive.navigation import destinations
    from openpilot.whiskers import share
    if location not in self.places:
      result = share.find(location, self.params, destinations.last_position(self.params), *([self._search] if self._search else []))
      if result.place is None and result.message.startswith("Nothing sent: the search"):
        return None  # offline: try again
      self.places[location] = result.place
    return self.places[location]

  def step(self, is_parked: bool, now: datetime | None = None, clock: float | None = None) -> None:
    now = now or datetime.now(UTC)
    clock = time.monotonic() if clock is None else clock
    url = param_str(self.params, "WhiskersCalendarUrl") or ''
    if url != self.url:
      self.url, self.events, self.fetched, self.checked, self.places = url, [], None, None, {}
      self.params.remove("WhiskersCalendarNext")
    if not url:
      return
    apply_time_zone(self.params)  # the device's own clock is UTC
    if is_parked and (self.fetched is None or clock - self.fetched >= FETCH_EVERY):
      self.fetched, self.checked = clock, None
      try:
        self.events = parse(fetch(url))
      except CalendarError as e:
        cloudlog.warning(f"calendar: {e}")  # our own words, never the address or the feed
    if self.checked is not None and clock - self.checked < RECHECK_EVERY:
      return
    self.checked = clock
    for start, location in upcoming(self.events, now):
      if ONLINE.search(location) or (place := self._locate(location)) is None:
        continue
      local = start.astimezone()
      self.params.put("WhiskersCalendarNext", {
        'latitude': place['latitude'], 'longitude': place['longitude'], 'place_name': place['place_name'],
        'place_details': f"From your calendar, {local.strftime('%I:%M %p').lstrip('0')}", 'start': start.timestamp()}, block=True)
      return
    self.params.remove("WhiskersCalendarNext")


def run(params: Params, stop: threading.Event) -> None:
  sm = messaging.SubMaster(['carState'])
  watcher = Watcher(params)
  while not stop.is_set():
    try:
      sm.update(0)
      watcher.step(params.get_bool("IsOffroad") or parked(sm))
    except Exception:
      cloudlog.error("calendar: a check failed")  # no traceback: it could hold event text
    stop.wait(5)
