"""Spoken directions: what voiced.py says on simulated approaches, and when it says nothing."""
import time

import openpilot.cereal.messaging as messaging
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.navigation import destinations
from openpilot.whiskers.voice_phrases import PHRASES, TONES
from openpilot.whiskers.voiced import (SERVICES, Ahead, Announcer, Maneuver, Voiced, clip_for, expand, how_far_clips, load_durations, speech_message,
                                       speech_text)

DURATIONS = load_durations()
CITY, ARTERIAL, HIGHWAY = 11.0, 17.0, 31.0  # m/s
DT = 0.2


def drive(announcer: Announcer, maneuvers: list[tuple[float, str, str]], speed: float, *, start: float = 0.0, motorway=False, metric=False,
          off_route=False, length: float | None = None, t: float = 100.0) -> list[tuple[float, float, list[str]]]:
  """Drives past maneuvers at the given positions (m from the start). Returns (time, m to the next maneuver, what was said)."""
  end = maneuvers[-1][0]
  said, position = [], start
  while position < (length or end + 20):
    ahead = [(at - position, kind, modifier) for at, kind, modifier in maneuvers if at - position > -10]
    route = Ahead(tuple(Maneuver(*m) for m in ahead[:2]), end - position)
    if (clips := announcer.update(t, route, speed, motorway, metric, off_route)) is not None:
      said.append((t, ahead[0][0], clips))
    position += speed * DT
    t += DT
  return said


def new_announcer() -> Announcer:
  announcer = Announcer(DURATIONS)
  announcer.reset("there")
  return announcer


class TestSentences(OpenpilotTestCase):
  def check_timing(self, said, speed):
    """Every sentence ends before its turn, and none starts while another is being said."""
    busy = 0.0
    for t, distance, clips in said:
      length = sum(DURATIONS[c] for c in clips)
      assert length <= distance / speed + 0.01 or clips[0] == "arrived", (clips, distance, length)
      assert t >= busy, "two sentences at once"
      busy = t + length

  def test_city_twice(self):
    said = drive(new_announcer(), [(800, "turn", "left"), (2000, "arrive", "right")], CITY)
    self.check_timing(said, CITY)
    first = [clips for _, _, clips in said if "turn_left" in clips]
    assert first == [["in_500_feet", "turn_left"], ["turn_left"]], first
    assert said[0][1] < 200 and [d for _, d, clips in said if clips == ["turn_left"]][0] <= 4 * CITY + 3

  def test_arterial_three_times(self):
    said = drive(new_announcer(), [(1500, "turn", "right"), (3000, "arrive", "")], ARTERIAL)
    self.check_timing(said, ARTERIAL)
    assert [clips for _, _, clips in said if "turn_right" in clips] == [["in_quarter_mile", "turn_right"], ["in_500_feet", "turn_right"], ["turn_right"]]

  def test_highway(self):
    said = drive(new_announcer(), [(6000, "off ramp", "slight right"), (8000, "arrive", "")], HIGHWAY, motorway=True)
    self.check_timing(said, HIGHWAY)
    exits = [(clips, d) for _, d, clips in said if "exit_right" in clips]
    assert [c for c, _ in exits] == [["in_2_miles", "exit_right"], ["in_half_mile", "exit_right"], ["exit_right"]], exits
    assert 2800 < exits[0][1] < 3400 and 600 < exits[1][1] < 900

  def test_metric(self):
    said = drive(new_announcer(), [(6000, "turn", "left"), (8000, "arrive", "")], HIGHWAY, motorway=True, metric=True)
    assert [clips[0] for _, _, clips in said if "turn_left" in clips] == ["in_2_kilometers", "in_500_meters", "turn_left"]

  def test_two_quick_turns(self):
    said = drive(new_announcer(), [(600, "turn", "left"), (660, "turn", "right"), (1600, "arrive", "")], CITY)
    self.check_timing(said, CITY)
    clips = [c for _, _, c in said]
    assert clips[0] == ["in_500_feet", "turn_left", "then", "turn_right"], clips
    assert ["turn_left", "then", "turn_right"] in clips and clips.count(["turn_right"]) <= 1
    assert not any(c[0].startswith("in_") and c[1] == "turn_right" for c in clips), "the second one was announced already"

  def test_roundabout_exit_and_then(self):
    announcer = new_announcer()
    said = announcer.update(1.0, Ahead((Maneuver(140, "roundabout", "right", exit=2),), 900), CITY, False, False, False)
    assert said == ["in_500_feet", "at_roundabout", "take_2"]
    assert expand(clip_for(Maneuver(0, "rotary", "", exit=0))) == ["roundabout"]
    assert expand(clip_for(Maneuver(0, "rotary", "", exit=12))) == ["roundabout"]

  def test_joining_a_route_close_to_a_turn(self):
    said = drive(new_announcer(), [(800, "turn", "left"), (2000, "arrive", "")], CITY, start=700)
    assert said[0][2] == ["in_300_feet", "turn_left"]
    self.check_timing(said, CITY)

  def test_too_late_is_not_said(self):
    announcer = new_announcer()
    assert announcer.update(1.0, Ahead((Maneuver(5.0, "turn", "left"),), 900), HIGHWAY, False, False, False) is None

  def test_slowing_down_does_not_repeat(self):
    announcer = new_announcer()
    said = [announcer.update(t, Ahead((Maneuver(d, "turn", "left"),), d + 500), v, False, False, False) for t, d, v in
            ((1, 150, 12.0), (10, 120, 8.0), (20, 90, 2.0), (30, 90, 0.0), (40, 90, 3.0), (50, 25, 3.0), (60, 20, 0.0))]
    assert [s for s in said if s] == [["in_500_feet", "turn_left"], ["turn_left"]]

  def test_arrival_once_then_silence(self):
    announcer = new_announcer()
    said = drive(announcer, [(500, "arrive", "left")], CITY, length=800)
    assert [c for _, _, c in said] == [["in_500_feet", "arrive_left"], ["arrived", "destination_left"]]
    assert drive(announcer, [(500, "turn", "left")], CITY, t=1000) == [], "silent after arrival"

  def test_off_route(self):
    assert drive(new_announcer(), [(800, "turn", "left")], CITY, off_route=True) == []

  def test_reroute(self):
    announcer = new_announcer()
    announcer.route_changed(1.0, 1)
    assert drive(announcer, [(800, "turn", "left"), (900, "arrive", "")], CITY, start=0, length=400, t=2) == []
    announcer.route_changed(100.0, 2)
    said = drive(announcer, [(800, "turn", "right"), (900, "arrive", "")], CITY, start=400, t=101)
    assert said[0][2] == ["recalculating"] and any(c[1:2] == ["turn_right"] for _, _, c in said)

  def test_flapping_route_is_quiet(self):
    announcer = new_announcer()
    for i, route_id in enumerate((1, 2, 1, 2)):
      announcer.route_changed(float(i), route_id)
    ahead = Ahead((Maneuver(140, "turn", "left"),), 900)
    assert announcer.update(5.0, ahead, CITY, False, False, False) is None
    assert announcer.update(60.0, ahead, CITY, False, False, False) is not None

  def test_same_route_sent_again(self):
    announcer = new_announcer()
    for t in (1.0, 11.0, 21.0):
      announcer.route_changed(t, 7)
    assert announcer.update(30.0, Ahead((Maneuver(140, "turn", "left"),), 900), CITY, False, False, False) == ["in_500_feet", "turn_left"]

  def test_maneuvers(self):
    for kind, modifier, clip in (("turn", "slight left", "bear_left"), ("turn", "sharp right", "sharp_right"), ("turn", "uturn", "uturn"),
                                 ("fork", "slight right", "keep_right"), ("merge", "straight", "merge"), ("on ramp", "left", "ramp_left"),
                                 ("end of road", "left", "turn_left"), ("turn", "straight", "straight"), ("continue", "left", "turn_left"),
                                 ("something new", "right", "turn_right"), ("new name", "straight", None), ("depart", "left", None),
                                 ("continue", "", None), ("something new", "", None), ("", "", None), ("turn", "sideways", None),
                                 ("exit roundabout", "right", None), ("fork", "straight", None)):
      assert clip_for(Maneuver(100, kind, modifier)) == clip, (kind, modifier)
      if clip:
        assert all(c in DURATIONS for c in expand(clip)), clip

  def test_missing_recording(self):
    announcer = Announcer({k: v for k, v in DURATIONS.items() if k != "turn_left"})
    assert drive(announcer, [(800, "turn", "left")], CITY) == [], "half a direction is not said"

  def test_how_far(self):
    assert how_far_clips(19312, 1500, False) == ["n_12", "miles", "to_go", "about", "n_20", "n_5", "minutes"]
    assert speech_text(how_far_clips(19312, 1500, False)) == "12 miles to go, about 25 minutes."
    assert speech_text(how_far_clips(300, 20, True)) == "Less than 1 kilometer to go, about 1 minute."
    assert speech_text(how_far_clips(247 * 1609.344, 3 * 3600, False)) == "247 miles to go, about 3 hours."
    assert speech_text(["in_500_feet", "turn_left", "then", "turn_right"]) == "In five hundred feet, turn left. Then, turn right."
    for clips in (how_far_clips(1e7, 1e6, False), how_far_clips(0, 0, True)):
      assert all(clip in DURATIONS for clip in clips), clips

  def test_every_phrase_has_a_recording(self):
    assert set(DURATIONS) == set(PHRASES) | set(TONES)


class TestProcess(OpenpilotTestCase):
  """With real messages and real params."""

  def setUp(self):
    super().setUp()
    self.params = Params()
    self.params.put_bool("NavigationEnabled", True, block=True)
    self.params.put_bool("WhiskersSpokenDirections", True, block=True)
    destinations.set_destination(self.params, destinations.make_place(32.7317, -117.1465, "Balboa Park", "San Diego"))
    self.sm = messaging.SubMaster(SERVICES)
    self.voiced = Voiced(self.sm, self.params)

  def feed(self, now: float, distance: float, speed: float = CITY, *, off_route=False, alert=None, kind=("turn", "left"), exit_number=0,
           valid=True, route=None):
    ni = messaging.new_message('navInstruction', valid=valid)
    ni.navInstruction.maneuverDistance = distance
    ni.navInstruction.distanceRemaining = distance + 1000
    ni.navInstruction.timeRemaining = 600
    ni.navInstruction.allManeuvers = [{'distance': distance, 'type': kind[0], 'modifier': kind[1]},
                                      {'distance': distance + 900, 'type': 'arrive', 'modifier': 'right'}]
    nav = messaging.new_message('whiskersNavState', valid=True)
    nav.whiskersNavState.offRoute = off_route
    nav.whiskersNavState.roundaboutExit = exit_number
    car = messaging.new_message('carState', valid=True)
    car.carState.vEgo = speed
    state = messaging.new_message('selfdriveState', valid=True)
    if alert:
      state.selfdriveState.alertSound = alert
    messages = [ni, nav, car, state]
    if route is not None:
      msg = messaging.new_message('navRoute', valid=True)
      msg.navRoute.coordinates = [{'longitude': lon, 'latitude': lat} for lon, lat in route]
      messages.append(msg)
    self.sm.update_msgs(now, [m.as_reader() for m in messages])
    return self.voiced.update(now)

  def test_off_by_default(self):
    self.params.remove("WhiskersSpokenDirections")
    self.voiced = Voiced(self.sm, self.params)
    now = time.monotonic()
    assert self.feed(now, 140) is None and self.feed(now + 5, 40) is None
    assert self.command(now + 10, "bookmarked")[1] == ["heard", "bookmarked"], "voice commands are still answered"

  def test_says_the_turn(self):
    assert self.feed(time.monotonic(), 140) == (1, ["in_500_feet", "turn_left"])

  def test_setting_off_and_on(self):
    now = time.monotonic()
    assert self.feed(now, 140) is not None
    self.params.put_bool("WhiskersSpokenDirections", False, block=True)
    assert self.feed(now + 0.6, 135) == (0, []), "stops what is being said"
    assert self.feed(now + 5, 40) is None
    self.params.put_bool("WhiskersSpokenDirections", True, block=True)
    assert self.feed(now + 6, 40)[1] == ["turn_left"]

  def test_navigation_off(self):
    self.params.put_bool("NavigationEnabled", False, block=True)
    assert self.feed(time.monotonic(), 140) is None

  def test_no_destination_or_bad_input(self):
    now = time.monotonic()
    assert self.feed(now, 140, valid=False) is None
    self.params.remove("NavDestination")
    assert self.feed(now + 1, 140) is None

  def test_stale(self):
    now = time.monotonic()
    self.params.put_bool("WhiskersSpokenDirections", False, block=True)
    self.feed(now, 140)
    self.params.put_bool("WhiskersSpokenDirections", True, block=True)
    self.sm.update_msgs(now + 60, [])
    assert self.voiced.update(now + 60) is None, "an old instruction says nothing"

  def test_off_route_and_roundabout(self):
    now = time.monotonic()
    assert self.feed(now, 140, off_route=True) is None
    assert self.feed(now + 1, 140, kind=("roundabout", "right"), exit_number=3)[1] == ["in_500_feet", "at_roundabout", "take_3"]

  def test_waits_for_an_alert(self):
    now = time.monotonic()
    assert self.feed(now, 140, alert="prompt") is None
    assert self.feed(now + 1, 140)[1] == ["in_500_feet", "turn_left"]

  def test_reroute_says_recalculating(self):
    now = time.monotonic()
    a, b = [(-117.17, 32.74), (-117.16, 32.74)], [(-117.17, 32.74), (-117.16, 32.75)]
    assert self.feed(now, 3000, route=a) is None
    assert self.feed(now + 1, 3000, route=a) is None
    assert self.feed(now + 2, 3000, route=b)[1] == ["recalculating"]

  def command(self, now: float, reply: str):
    self.params.put("WhiskersVoiceHeard", {"reply": reply, "at": now}, block=True)
    return self.voiced.update(now)

  def test_answers_and_mute(self):
    now = time.monotonic()
    self.feed(now, 3000)
    assert self.command(now + 1, "going_home")[1] == ["heard", "going_home"]
    assert self.command(now + 2, "how_far")[1][:2] == ["heard", "n_2"]  # 4000 m are two miles
    assert self.command(now + 10, "muted")[1] == ["heard", "muted"]
    assert self.voiced.update(now + 10.2) is None, "the answer to mute is heard out"
    assert self.feed(now + 20, 140) is None
    assert self.command(now + 21, "unmuted")[1] == ["heard", "unmuted"]
    assert self.feed(now + 30, 140)[1] == ["in_500_feet", "turn_left"]

  def test_answers_without_directions(self):
    self.params.put_bool("WhiskersSpokenDirections", False, block=True)
    now = time.monotonic()
    assert self.command(now, "bookmarked")[1] == ["heard", "bookmarked"]

  def test_old_and_bad_commands(self):
    now = time.monotonic()
    self.params.put("WhiskersVoiceHeard", {"reply": "going_home", "at": now - 100}, block=True)
    assert self.voiced.update(now) is None
    self.params.put("WhiskersVoiceHeard", {"reply": "../../etc", "at": now + 1}, block=True)
    assert self.voiced.update(now + 1) is None

  def test_message(self):
    msg = speech_message(3, ["heard", "going_home"])
    assert msg.whiskersSpeech.id == 3 and list(msg.whiskersSpeech.clips) == ["heard", "going_home"] and msg.whiskersSpeech.text == "Going home."
