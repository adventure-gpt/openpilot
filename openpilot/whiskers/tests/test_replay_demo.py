"""The replay demo (tools/whiskers/replay_demo.py): what it chooses from its flags, what it says is made up, and how it judges a screen."""
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from openpilot.selfdrive.navigation.route import RouteTracker
from openpilot.tools.whiskers import demo_checks as checks
from openpilot.tools.whiskers import demo_inputs as inputs
from openpilot.tools.whiskers import replay_demo
import itertools


class TestFlags(unittest.TestCase):
  def test_navigation_flags(self):
    assert replay_demo.parse(["out"]).navigation is None
    assert inputs.variants(replay_demo.parse(["out"]).navigation) == ("off", "on")
    assert inputs.variants(replay_demo.parse(["out", "--navigation"]).navigation) == ("on",)
    assert inputs.variants(replay_demo.parse(["out", "--no-navigation"]).navigation) == ("off",)

  def test_defaults(self):
    args = replay_demo.parse([])
    assert (args.state, args.longitudinal, args.infer, args.drive, args.live_routing) == ("engaged", True, True, None, False)
    args = replay_demo.parse(["--no-infer", "--no-longitudinal", "--state", "recorded", "--destination", "32.7,-117.2"])
    assert (args.infer, args.longitudinal, args.state, args.destination) == (False, False, "recorded", (32.7, -117.2))

  def test_settings(self):
    assert inputs.settings([]) == {"WhiskersNightScreen": False}, "the road has to be seen"
    assert inputs.settings(["WhiskersNightScreen=on", "Other=off"]) == {"WhiskersNightScreen": True, "Other": False}
    assert replay_demo.parse(["--setting", "A=on", "--setting", "B=0"]).setting == ["A=on", "B=0"]
    for wrong in ("WhiskersNightScreen", "=on", "A=maybe"):
      with self.assertRaises(ValueError):
        inputs.settings([wrong])

  def test_model_output_has_to_be_there(self):
    assert inputs.model_coverage(range(1200), set(range(1, 1200)))["ok"], "modeld has nothing for the sample's first frame"
    missing = inputs.model_coverage(range(1200), {})
    assert not missing["ok"] and missing["detail"] == "0 of 1200 frames"
    assert not inputs.model_coverage(range(200, 300), set(range(250)))["ok"]

  def test_engagement(self):
    assert inputs.engagement("recorded") is None
    assert inputs.engagement("engaged") == inputs.Engagement("enabled", True, True)
    assert inputs.engagement("disengaged") == inputs.Engagement("disabled", False, True)
    assert inputs.engagement("override") == inputs.Engagement("overriding", True, True)
    with self.assertRaises(ValueError):
      inputs.engagement("asleep")


class TestSelection(unittest.TestCase):
  def test_window(self):
    assert inputs.frame_range(1200, 0, None) == range(1200)
    assert inputs.frame_range(1200, 10, 5) == range(200, 300)
    assert inputs.frame_range(1200, 59, 30) == range(1180, 1200)
    for start, seconds in ((-1, None), (60, None), (0, 0)):
      with self.assertRaises(ValueError):
        inputs.frame_range(1200, start, seconds)

  def test_moments(self):
    everything = inputs.moments(None, range(1200))
    assert [name for _, name in everything] == ["following", "braking", "curve", "stopped", "leaving"]
    assert inputs.moments(None, range(400, 700)) == [(440, "braking"), (580, "curve")]
    assert inputs.moments(["3", "9:stop"], range(1200)) == [(60, "at_3s"), (180, "stop")]
    assert inputs.moments(None, range(10, 20)) == [(15, "middle")]

  def test_every_video_frame_gets_a_time(self):
    # the sample drive: no camera message for the video's first frame
    assert inputs.frame_times({1: 10.05, 2: 10.1, 3: 10.15}, 4) == [10.0, 10.05, 10.1, 10.15]
    times = inputs.frame_times({0: 5.0, 2: 5.1, 9: 9.9}, 3)
    assert [round(t, 2) for t in times] == [5.0, 5.05, 5.1], "a hole is filled, and nothing past the video counts"
    assert len(inputs.frame_times({0: 1.0, 1: 1.05}, 1200)) == 2, "a log that ends before its video"
    with self.assertRaises(ValueError):
      inputs.frame_times({1500: 1.0}, 1200)

  def test_every_service_is_there_at_the_first_picture(self):
    messages = [(-0.1, "carState", b"a"), (0.4, "deviceState", b"b"), (0.9, "deviceState", b"c")]
    timeline = inputs.Timeline(inputs.from_the_start(messages))
    assert (timeline.at("carState", 0.0), timeline.at("deviceState", 0.0), timeline.at("deviceState", 1.0)) == (b"a", b"b", b"c")
    assert len(inputs.from_the_start(messages)) == 4, "only what came late is repeated"

  def test_timeline_gives_the_latest_and_new_once(self):
    timeline = inputs.Timeline([(2.0, "gps", b"b"), (1.0, "gps", b"a"), (1.5, "car", b"c")])
    assert timeline.services == ["car", "gps"]
    assert timeline.at("gps", 0.5) is None and timeline.at("nothing", 1) is None
    assert timeline.at("gps", 1.2, only_new=True) == b"a"
    assert timeline.at("gps", 1.9, only_new=True) is None, "already sent"
    assert timeline.at("gps", 1.9) == b"a", "a message that stays is sent again"
    assert timeline.at("gps", 2.0, only_new=True) == b"b"

  def test_speed_text_matches_the_hud(self):
    assert inputs.speed_text(22.35) == "50" and inputs.speed_text(-0.1) == "0" and inputs.speed_text(20, metric=True) == "72"

  def test_stored_route(self):
    route = inputs.stored_route()
    assert route["provider"] == "valhalla" and "OpenStreetMap" in route["about"]
    assert tuple(route["destination"]) == inputs.SAMPLE_DESTINATION
    first, second = route["steps"][:2]
    assert 700 < first["distance"] < 900 and second["maneuver"]["type"] == "turn" and second["maneuver"]["modifier"] == "right"
    assert second["name"] == "Dove Street" and first["bannerInstructions"][0]["primary"]["text"] == "Dove Street"


class TestFetch(unittest.TestCase):
  def response(self, content: bytes, length: int):
    body = io.BytesIO(content)
    body.headers = {"Content-Length": str(length)}
    return body

  def test_downloads_once(self):
    asked = []
    def opener(url, timeout):
      asked.append(url)
      return self.response(b"data", 4)
    with tempfile.TemporaryDirectory() as folder:
      drive = inputs.fetch(Path(folder), "https://host/drive", opener=opener)
      assert [u.rsplit("/", 1)[1] for u in asked] == list(inputs.DRIVE_FILES)
      inputs.check_drive(drive)
      inputs.fetch(Path(folder), "https://host/drive", opener=opener)
      assert len(asked) == len(inputs.DRIVE_FILES), "kept, not downloaded again"

  def test_a_cut_off_download_is_not_kept(self):
    with tempfile.TemporaryDirectory() as folder:
      with self.assertRaises(OSError):
        inputs.fetch(Path(folder), "https://host", files=("rlog.zst",), opener=lambda url, timeout: self.response(b"da", 4))
      assert not list(Path(folder).iterdir())
      with self.assertRaises(SystemExit):
        inputs.check_drive(Path(folder))


class TestHonesty(unittest.TestCase):
  def test_the_caption_says_what_is_made_up(self):
    first, second = inputs.caption("on", engagement_choice="engaged", inferred=True, longitudinal=True, sample=True)
    assert "k-model run on this footage" in first
    assert "Simulated: WhiskersPilot engaged, WhiskersPilot longitudinal." in second and "Not a WhiskersPilot road test" in second
    assert "did not see them" in inputs.caption("on", engagement_choice="recorded", inferred=False, longitudinal=False, sample=True)[0]
    assert "Simulated:" not in inputs.caption("off", engagement_choice="recorded", inferred=True, longitudinal=False, sample=False)[1]
    assert "stock model" in inputs.caption("off", engagement_choice="engaged", inferred=True, longitudinal=True, sample=True)[0]


def box(text, x=10., y=10., width=100., height=50., color=(255, 255, 255, 255), clip=None):
  return checks.TextBox(text, x, y, width, height, color, clip)


class TestChecks(unittest.TestCase):
  def test_clipping(self):
    screen = (1000, 500)
    assert not checks.clipped(box("a"), screen)
    assert checks.clipped(box("a", x=950), screen)
    assert checks.clipped(box("a", clip=(0, 0, 60, 500)), screen)
    assert not checks.clipped(box("a", y=-4), screen), "the line's empty padding doesn't count"
    assert checks.clipped(box("a", y=-30), screen)
    assert not checks.clipped(box("   ", x=990), screen)

  def test_overlap(self):
    a, b = box("one"), box("two", x=60)
    assert checks.overlaps([a, b]) == [(a, b)]
    assert not checks.overlaps([a, box("two", x=112)])
    assert not checks.overlaps([a, box("one", x=12)]), "a shadow is not an overlap"
    assert not checks.overlaps([a, box("two", y=58)]), "lines of a paragraph touch in their padding only"

  def test_contrast(self):
    dark = np.zeros((100, 200, 3), dtype=np.uint8)
    light = np.full((100, 200, 3), 240, dtype=np.uint8)
    assert checks.contrast(box("a"), dark) > 15
    assert checks.contrast(box("a"), light) < 1.5
    assert checks.contrast(box("mph", color=(255, 255, 255, 200)), dark) > 7, "translucent text on the night sky reads fine"
    half = dark.copy()
    half[:, 60:] = 200  # a number over a bright sky at one side
    assert checks.contrast(box("a"), half) < 3
    assert checks.contrast(box("a", x=500), dark) is None

  def test_map_is_where_the_car_is(self):
    north = np.array([(-117.17, 32.74 + i * 0.001) for i in range(11)])  # about 1.1 km
    tracker = RouteTracker(north)
    assert checks.map_in_place(tracker, -117.17, 32.741), "no progress yet: the map goes by the fix"
    tracker.project(-117.17, 32.749)
    assert checks.map_in_place(tracker, -117.17, 32.749)
    tracker.project(-117.17, 32.741)  # the picture goes back in time; the progress does not
    assert not checks.map_in_place(tracker, -117.17, 32.741)
    fresh = RouteTracker(north)
    fresh.project(-117.17, 32.741)
    assert checks.map_in_place(fresh, -117.17, 32.741)
    assert checks.map_in_place(tracker, -117.16, 32.741), "off the route it goes by the fix"

  def test_an_edged_text_is_one_text(self):
    edge = [box("46", x=x, y=y, color=(0, 0, 0, 90)) for x, y in ((7, 10), (13, 10), (10, 7), (10, 14))]
    sky = np.full((100, 200, 3), 200, dtype=np.uint8)
    assert [f.kind for f in checks.check_texts([box("46")], (200, 100), "here", sky)] == ["contrast"]
    assert not checks.check_texts([*edge, box("46")], (200, 100), "here", sky), "readable on its edge, and the edge itself is not read"
    white = np.full((100, 200, 3), 240, dtype=np.uint8)
    found = checks.check_texts([*edge, box("46")], (200, 100), "here", white)
    assert [f.kind for f in found] == ["contrast"], "still too faint, and said once"

  def test_findings_and_verdict(self):
    screen = np.zeros((100, 200, 3), dtype=np.uint8)
    found = checks.check_texts([box("Turn right onto Do...", x=150)], (200, 100), "here", screen)
    assert {f.kind for f in found} == {"clipped", "shortened"}
    same = [checks.Finding("contrast", "note", f"on at {t} s: '{t}' has 2.{t}:1 against its background") for t in range(5)]
    assert [n for _, n in checks.dedupe(same)] == [5]
    assert checks.verdict(checks.dedupe(same)) == "PASS"
    assert checks.verdict(checks.dedupe(found)) == "FAIL"
    text = checks.report_markdown({"verdict": "PASS", "inputs": {"drive": "x"}, "checks": [{"variant": "on", "check": "c", "ok": True, "detail": "d"}],
                                   "findings": [], "model": {"m": 1}})
    assert "| on | c | ok: d |" in text and "None." in text


def model_output(left: float, acceleration: float) -> bytes:
  from openpilot.cereal import log
  event = log.Event.new_message()
  event.init("modelV2")
  event.modelV2.position.y = [left] * 33
  event.modelV2.action.desiredAcceleration = acceleration
  return event.to_bytes()


class TestModelNumbers(unittest.TestCase):
  def test_compares_the_two_models_and_the_car(self):
    states = []
    models = {"off": ({0: model_output(0., -1.), 160: model_output(0., -1.)}, states),
              "on": ({0: model_output(.5, 0.), 160: model_output(1.5, .5)}, states)}
    stats = replay_demo.model_stats(models, 200, [(160, "following"), (999, "never")], {160: -0.25})
    assert stats["plan's lateral difference at 3 s, with vs. without route (m)"] == "mean 1.00, max 1.50"
    assert stats["planned acceleration difference, with vs. without route (m/s²)"] == "mean 1.25, max 1.50"
    assert stats["acceleration at 8 s, following (m/s²)"] == "planned without route -1.00, planned with route +0.50, the car did -0.25"
    assert not any("never" in name for name in stats)


class TestRecordedModel(unittest.TestCase):
  """--no-infer: the car's own model output, by the video's frame numbers."""

  def message(self, service: str, **fields):
    from openpilot.cereal import log
    event = log.Event.new_message()
    part = event.init(service)
    for name, value in fields.items():
      setattr(part, name, value)
    return event.as_reader()

  def test_camera_frame_ids_become_video_frames(self):
    raw = [self.message("narrowRoadEncodeIdx", frameId=1202, segmentId=0), self.message("narrowRoadEncodeIdx", frameId=1203, segmentId=1),
           self.message("modelV2", frameId=1203), self.message("modelV2", frameId=9999)]
    models, states = replay_demo.recorded_model(replay_demo.Drive(Path("."), raw, raw, 0., [0., .05]))
    assert list(models) == [1]
    from openpilot.cereal import log
    with log.Event.from_bytes(models[1]) as event:
      assert event.modelV2.frameId == 1
    with log.Event.from_bytes(states[0][2]) as event:
      assert event.whiskersModelState.activeModel == "stock" and not event.whiskersModelState.routeConditioned


class TestStalledModel(unittest.TestCase):
  def run_apart(self, script: str, **kwargs):
    with mock.patch.object(replay_demo, "child_environment", return_value=dict(os.environ)):
      replay_demo.run_apart([sys.executable, "-c", script], **kwargs)

  def test_tries_again_until_it_works(self):
    with tempfile.TemporaryDirectory() as folder:
      mark = Path(folder) / "tried"
      script = f"import pathlib, sys; p = pathlib.Path({str(mark)!r}); seen = p.exists(); p.touch(); sys.exit(0 if seen else 3)"
      self.run_apart(script, timeout=30, tries=2)

  def test_gives_up_on_one_that_hangs(self):
    with self.assertRaises(SystemExit):
      self.run_apart("import time; time.sleep(30)", timeout=1, tries=2)

  def test_each_frame_puts_the_watchdog_off(self):
    reader = mock.Mock(**{"get.return_value": "picture"})
    with mock.patch.object(replay_demo.faulthandler, "dump_traceback_later") as later:
      replay_demo.watch_frames(reader, 1200)
      assert [reader.get(1), reader.get(2)] == ["picture", "picture"]
    assert later.call_count == 2 and later.call_args.kwargs == {"exit": True}


class TestSideBySide(unittest.TestCase):
  def test_second_variant_goes_under_the_first(self):
    written = []
    video = mock.Mock(**{"wait.return_value": 0})
    video.stdin.write.side_effect = written.append
    screen = np.zeros((1192, 2160, 3), dtype=np.uint8)
    with tempfile.TemporaryDirectory() as folder, mock.patch.object(replay_demo, "encoder", return_value=video) as encoder:
      first = replay_demo.Stacked(f"{folder}/frames", None, Path("side.mp4"))
      first.add(7, screen + 200)
      first.close()
      second = replay_demo.Stacked(None, f"{folder}/frames", Path("side.mp4"))
      second.add(7, screen)
      second.close()
    width, height = encoder.call_args.args[1:3]
    assert (width, height) == (1440, 1588) and encoder.call_count == 1
    both = np.frombuffer(written[0], dtype=np.uint8).reshape((height, width, 3))
    assert both[:790].mean() > 190 and both[-790:].mean() < 10, "the first on top"


class TestRouteWithNavd(unittest.TestCase):
  """The stored route through navd's own engine, on a car that drives along it."""

  def test_instructions_count_down_to_dove_street(self):
    from openpilot.cereal import messaging
    from openpilot.common.prefix import OpenpilotPrefix
    from openpilot.selfdrive.navigation.route import cumulative_distance
    # along the street, curve and all: a car that cuts across it is off the route, and navd rightly starts over
    way = np.concatenate([step["geometry"]["coordinates"] for step in inputs.stored_route()["steps"]])  # longitude, latitude
    along = cumulative_distance(way)
    messages = []
    for i in range(61):
      msg = messaging.new_message("gpsLocationExternal", valid=True)
      g = msg.gpsLocationExternal
      g.hasFix, g.speed, g.bearingDeg = True, 10., 66.
      g.longitude, g.latitude = (float(np.interp(10. * i, along, way[:, axis])) for axis in (0, 1))  # at 10 m/s
      msg.logMonoTime = int((100 + i) * 1e9)
      messages.append(msg.as_reader())
    drive = replay_demo.Drive(Path("."), [], messages, 100., [i / inputs.FPS for i in range(1200)])
    with OpenpilotPrefix(), mock.patch("openpilot.selfdrive.navigation.providers.requests", None):  # no routing server is asked
      sent = replay_demo.plan_route(drive, inputs.SAMPLE_DESTINATION, inputs.stored_route(), "valhalla", 59.)
    instructions = [replay_demo.read_event(d).navInstruction for _, s, d in sent if s == "navInstruction"]
    distances = [i.maneuverDistance for i in instructions]
    assert len(instructions) == 60 and distances[0] > 800 and distances[-1] < distances[0] - 500
    assert all(b <= a + 1 for a, b in itertools.pairwise(distances)), "it only counts down"
    assert (instructions[-1].maneuverType, instructions[-1].maneuverModifier, instructions[-1].maneuverPrimaryText) == ("turn", "right", "Dove Street")
    routes = [replay_demo.read_event(d).navRoute for _, s, d in sent if s == "navRoute"]
    assert routes and len(routes[0].coordinates) > 3


if __name__ == "__main__":
  unittest.main()
