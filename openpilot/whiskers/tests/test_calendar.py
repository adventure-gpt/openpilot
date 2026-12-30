"""The next appointment as a suggestion: reading a calendar feed, its repeats and time zones, and when it is fetched."""
from __future__ import annotations

import os
import threading
import time
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import requests

import openpilot.cereal.messaging as messaging
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.navigation import destinations, geocode
from openpilot.whiskers import appointments
from openpilot.whiskers.appointments import CalendarError, Watcher, occurrences, parse, upcoming
from openpilot.whiskers.navweb import NavServer, get_token

NY = ZoneInfo("America/New_York")
URL = "https://calendar.example.com/private-abc123/basic.ics"


def calendar(*events: str) -> str:
  return "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n" + ''.join(f"BEGIN:VEVENT\r\n{e}\r\nEND:VEVENT\r\n" for e in events) + "END:VCALENDAR\r\n"


def event(start: str, location: str = "Boston Public Library", uid: str = "1", more: str = "") -> str:
  lines = [f"UID:{uid}", f"DTSTART{start}", f"LOCATION:{location}", "SUMMARY:Dentist, very private"] + ([more] if more else [])
  return '\r\n'.join(lines)


def local(*args) -> datetime:
  return datetime(*args, tzinfo=NY)


def days(feed: str, first: datetime, last: datetime) -> list[tuple]:
  return [(m.month, m.day, m.hour) for m in occurrences(parse(feed)[0], first, last)]


class TestFeed(unittest.TestCase):
  def test_times_and_text(self):
    feed = calendar(event(";TZID=America/New_York:20260105T090000", "700 Boylston St\\, Boston\\, MA"),
                    event(":20260105T140000Z", uid="2"),
                    event(";TZID=\"Eastern Standard Time\":20260105T090000", uid="3"),
                    event(";VALUE=DATE:20260105", uid="4"),
                    "UID:5\r\nDTSTART:20260105T100000\r\nLOCATION:A very long\r\n  folded line\r\nBEGIN:VALARM\r\nLOCATION:not this\r\nEND:VALARM")
    events = parse(feed)
    self.assertEqual(len(events), 4)  # all day is no appointment
    self.assertEqual(events[0].location, "700 Boylston St, Boston, MA")
    self.assertEqual(events[0].start, events[1].start)
    self.assertEqual(events[0].start, events[2].start)
    self.assertEqual(events[3].location, "A very long folded line")
    self.assertIsNotNone(events[3].start.tzinfo)

  def test_not_a_calendar(self):
    for feed in ("<html>sign in</html>", ""):
      with self.assertRaises(CalendarError):
        parse(feed)
    self.assertEqual(parse(calendar("UID:1\r\nDTSTART:nonsense\r\nLOCATION:x")), [])

  def test_weekly_keeps_its_time_of_day_across_the_clock_change(self):
    feed = calendar(event(";TZID=America/New_York:20260302T090000", more="RRULE:FREQ=WEEKLY"))
    starts = occurrences(parse(feed)[0], local(2026, 3, 1), local(2026, 3, 17))
    self.assertEqual([(s.day, s.hour, s.tzname()) for s in starts], [(2, 9, 'EST'), (9, 9, 'EDT'), (16, 9, 'EDT')])

  def test_byday_interval_until_and_exdate(self):
    feed = calendar(event(";TZID=America/New_York:20260105T090000",
                          more="RRULE:FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,WE;UNTIL=20260204T140000Z\r\nEXDATE;TZID=America/New_York:20260119T090000"))
    self.assertEqual(days(feed, local(2026, 1, 1), local(2026, 3, 1)), [(1, 5, 9), (1, 7, 9), (1, 21, 9), (2, 2, 9), (2, 4, 9)])

  def test_count_counts_from_the_beginning_and_includes_the_excluded(self):
    feed = calendar(event(";TZID=America/New_York:20260105T090000", more="RRULE:FREQ=DAILY;COUNT=5\r\nEXDATE;TZID=America/New_York:20260106T090000"))
    self.assertEqual(days(feed, local(2026, 1, 1), local(2026, 2, 1)), [(1, 5, 9), (1, 7, 9), (1, 8, 9), (1, 9, 9)])
    self.assertEqual(days(feed, local(2026, 1, 9), local(2026, 1, 20)), [(1, 9, 9)])
    every_other = calendar(event(":20260101T120000Z", more="RRULE:FREQ=DAILY;INTERVAL=3;UNTIL=20260110"))
    self.assertEqual([m.day for m in occurrences(parse(every_other)[0], datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 2, 1, tzinfo=UTC))],
                     [1, 4, 7, 10])

  def test_an_old_daily_event_is_still_found_today(self):
    feed = calendar(event(";TZID=America/New_York:20100101T080000", more="RRULE:FREQ=DAILY"))
    self.assertEqual(days(feed, local(2026, 6, 1, 7), local(2026, 6, 1, 10)), [(6, 1, 8)])

  def test_moved_and_cancelled_repeats(self):
    master = event(";TZID=America/New_York:20260105T090000", "Office", more="RRULE:FREQ=DAILY")
    moved = event(";TZID=America/New_York:20260106T100000", "Library", more="RECURRENCE-ID;TZID=America/New_York:20260106T090000")
    status = "RECURRENCE-ID;TZID=America/New_York:20260107T090000\r\nSTATUS:CANCELLED"  # codespell:ignore cancelled
    gone = event(";TZID=America/New_York:20260107T090000", "Office", more=status)
    events = parse(calendar(master, moved, gone))
    self.assertEqual([(s.hour, where) for s, where in upcoming(events, local(2026, 1, 6, 8))], [(10, "Library")])
    self.assertEqual(upcoming(events, local(2026, 1, 7, 8)), [])

  def test_the_window(self):
    events = parse(calendar(event(";TZID=America/New_York:20260105T120000")))
    for now, seen in ((local(2026, 1, 5, 8, 59), False), (local(2026, 1, 5, 9), True), (local(2026, 1, 5, 12, 14), True),
                      (local(2026, 1, 5, 12, 16), False)):
      self.assertEqual(bool(upcoming(events, now)), seen, now)
    self.assertEqual(upcoming(parse(calendar(event(":20260105T170000Z", location=""))), local(2026, 1, 5, 11)), [])


def library(url, params):
  if 'photon' not in url:
    return [] if 'nominatim' in url else {'features': []}
  return {'features': [{'geometry': {'coordinates': [-71.0781, 42.3493]},
                        'properties': {'name': 'Boston Public Library', 'countrycode': 'US', 'city': 'Boston'}}]}


class TestWatcher(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.params = Params()
    self.now = datetime.now(UTC).replace(microsecond=0)
    start = self.now + timedelta(hours=1)
    self.feed = calendar(event(f":{start.strftime('%Y%m%dT%H%M%SZ')}"),
                         event(f":{(self.now + timedelta(minutes=30)).strftime('%Y%m%dT%H%M%SZ')}", "https://zoom.us/j/1", uid="2"))
    self.fetch = MagicMock(return_value=self.feed)
    self.enterContext(patch.object(appointments, 'fetch', self.fetch))
    self.enterContext(patch.object(geocode, '_get', library))

  def test_off_while_empty(self):
    watcher = Watcher(self.params)
    watcher.step(True, self.now, 0)
    self.fetch.assert_not_called()
    self.assertIsNone(self.params.get("WhiskersCalendarNext"))
    self.assertEqual(destinations.recents(self.params), [])

  def test_only_while_parked_and_at_most_every_quarter_hour(self):
    self.params.put("WhiskersCalendarUrl", URL, block=True)
    watcher = Watcher(self.params)
    watcher.step(False, self.now, 0)
    self.fetch.assert_not_called()
    for clock in (1, 60, 600, 899):
      watcher.step(True, self.now, clock)
    self.assertEqual(self.fetch.call_count, 1)
    watcher.step(True, self.now, 902)
    self.assertEqual(self.fetch.call_count, 2)

  def test_the_suggestion_keeps_no_event_title(self):
    self.params.put("WhiskersCalendarUrl", URL, block=True)
    with patch.object(appointments, 'cloudlog') as log:
      Watcher(self.params).step(True, self.now, 0)
    stored = self.params.get("WhiskersCalendarNext")
    self.assertEqual((stored['place_name'], stored['latitude']), ("Boston Public Library", 42.3493))
    self.assertTrue(stored['place_details'].startswith("From your calendar, "))
    self.assertNotIn("Dentist", str(stored) + str(log.mock_calls))

  def test_the_time_is_that_of_the_place_and_not_of_the_device(self):
    """The device's clock is UTC. An appointment without a time zone is local as well"""
    self.addCleanup(time.tzset)
    self.enterContext(patch.dict(os.environ, {"TZ": "UTC"}))
    time.tzset()
    self.params.put("WhiskersCalendarUrl", URL, block=True)
    self.params.put("WhiskersTimeZone", "America/New_York", block=True)
    for start in (":20260105T140000Z", ";TZID=America/New_York:20260105T090000", ":20260105T090000"):
      self.fetch.return_value = calendar(event(start))
      Watcher(self.params).step(True, datetime(2026, 1, 5, 13, tzinfo=UTC), 0)
      stored = self.params.get("WhiskersCalendarNext")
      self.assertEqual(stored['place_details'], "From your calendar, 9:00 AM", start)
      self.assertEqual(stored['start'], datetime(2026, 1, 5, 14, tzinfo=UTC).timestamp(), start)

  def test_in_recent_destinations_but_never_saved_there(self):
    self.params.put("WhiskersCalendarUrl", URL, block=True)
    Watcher(self.params).step(True, self.now, 0)
    self.assertEqual(destinations.recents(self.params)[0]['place_name'], "Boston Public Library")
    destinations.set_destination(self.params, {'latitude': 1, 'longitude': 2, 'place_name': 'Other'})
    self.assertEqual([r['place_name'] for r in self.params.get("NavRecents")], ['Other'])
    self.assertEqual([r['place_name'] for r in destinations.recents(self.params)], ['Boston Public Library', 'Other'])

  def test_it_goes_away(self):
    self.params.put("WhiskersCalendarUrl", URL, block=True)
    watcher = Watcher(self.params)
    watcher.step(True, self.now, 0)
    self.assertIsNotNone(appointments.suggestion(self.params, self.now.timestamp()))
    self.assertIsNone(appointments.suggestion(self.params, self.now.timestamp() + 2 * 3600))  # stale: the watcher may not be running
    watcher.step(True, self.now + timedelta(hours=2), 120)
    self.assertIsNone(self.params.get("WhiskersCalendarNext"))
    watcher.step(True, self.now, 200)
    self.params.remove("WhiskersCalendarUrl")
    self.assertIsNone(appointments.suggestion(self.params))
    watcher.step(True, self.now, 210)
    self.assertIsNone(self.params.get("WhiskersCalendarNext"))

  def test_a_failed_fetch_keeps_what_was_read(self):
    self.params.put("WhiskersCalendarUrl", URL, block=True)
    watcher = Watcher(self.params)
    watcher.step(True, self.now, 0)
    self.fetch.side_effect = CalendarError("that server can't be reached")
    watcher.step(True, self.now, 1000)
    self.assertIsNotNone(self.params.get("WhiskersCalendarNext"))

  def test_parked(self):
    def sm(speed, gear, alive=True):
      message = messaging.new_message('carState', valid=True)
      message.carState.vEgo, message.carState.gearShifter = speed, gear
      fake = MagicMock(alive={'carState': alive}, valid={'carState': True})
      fake.__getitem__.return_value = message.carState.as_reader()
      return fake
    self.assertTrue(appointments.parked(sm(0.0, 'park')))
    self.assertFalse(appointments.parked(sm(0.0, 'drive')))
    self.assertFalse(appointments.parked(sm(5.0, 'park')))
    self.assertFalse(appointments.parked(sm(0.0, 'park', alive=False)))


class TestFetching(unittest.TestCase):
  def test_https_and_public_only(self):
    with patch.object(appointments, 'public_host', return_value=True):
      self.assertEqual(appointments._secure_url("webcal://p1.example.com/x"), "https://p1.example.com/x")
      for url in ("http://example.com/x", "file:///data/params", "ftp://example.com/x", "nonsense"):
        with self.assertRaises(CalendarError, msg=url):
          appointments.fetch(url)
    with patch.object(appointments, 'public_host', return_value=False), self.assertRaises(CalendarError):
      appointments.fetch("https://192.168.1.1/calendar.ics")

  def test_errors_never_name_the_address(self):
    with patch.object(appointments, 'public_host', return_value=True):
      with patch('requests.get', side_effect=requests.ConnectionError(URL)), self.assertRaises(CalendarError) as caught:
        appointments.fetch(URL)
    self.assertNotIn("private", str(caught.exception))


class TestCalendarOnThePage(OpenpilotTestCase):
  def test_saved_after_a_look_and_removed(self):
    params = Params()
    server = NavServer(('127.0.0.1', 0), params)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    self.addCleanup(server.server_close)
    self.addCleanup(server.shutdown)
    url = f"http://127.0.0.1:{server.server_port}"
    headers = {'X-Nav-Token': get_token(params), 'Accept': 'application/json'}

    def post(address):
      return requests.post(url + '/api/calendar', json={'url': address}, headers=headers, timeout=5)

    with patch.object(appointments, 'fetch', side_effect=CalendarError("the server answered 404")):
      response = post(URL)
      self.assertEqual(response.status_code, 400)
      self.assertIn("404", response.json()['message'])
      self.assertIsNone(params.get("WhiskersCalendarUrl"))
    with patch.object(appointments, 'fetch', return_value=calendar(event(":20260105T170000Z"))):
      response = post(URL)
      self.assertEqual(response.json()['message'], "Calendar saved (1 events).")
      self.assertNotIn("private", response.text)
    seen = requests.get(url + '/api/share', headers=headers, timeout=5)
    self.assertTrue(seen.json()['calendar'])
    self.assertNotIn("private-abc", seen.text + requests.get(url + '/api/status', headers=headers, timeout=5).text)
    self.assertEqual(post("").json()['message'], "Calendar removed.")
    self.assertIsNone(params.get("WhiskersCalendarUrl"))


if __name__ == "__main__":
  unittest.main()
