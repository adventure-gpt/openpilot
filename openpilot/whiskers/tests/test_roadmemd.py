"""roadmemd: a drive is written down, learned at the next start, and said back, all with real messages. The roads are made up, in the Atlantic."""
import math
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.common.hardware.hw import Paths
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.navigation import map_details as md
from openpilot.selfdrive.navigation import mapinfod, road_ahead
from openpilot.whiskers import road_memory as rm
from openpilot.whiskers import roadmemd
from openpilot.whiskers.tests.test_road_memory import STREET, Way, drive

STOP = 1100.0
REAL_FOLDER = rm.folder


class FakeSM(dict):
  """What a SubMaster has, with real messages."""

  def __init__(self, *names):
    super().__init__()
    self.seen, self.valid, self.updated, self.recv_time, self.logMonoTime, self.alive = ({} for _ in range(6))
    for name in names:
      self.send(name, send=False)

  def send(self, name, valid=True, send=True, **fields):
    msg = messaging.new_message(name, valid=valid)
    for key, value in fields.items():
      setattr(getattr(msg, name), key, value)
    self.put(name, msg, valid, send)

  def put(self, name, msg, valid=True, send=True):
    self[name] = getattr(msg.as_reader(), name)
    self.seen[name], self.valid[name], self.updated[name], self.alive[name] = send, valid, send, send
    self.recv_time[name] = time.monotonic() if send else 0.0
    self.logMonoTime[name] = max(msg.logMonoTime, self.logMonoTime.get(name, 0) + 1)  # a coarse clock gives two messages of a made-up drive one time


def told(arrays, i, sm):
  """What the car's own messages say at row i of a made-up drive."""
  get = {name: float(values[i]) for name, values in arrays.items()}
  sm.send('carState', vEgo=get["v"], aEgo=get["a"], vCruiseCluster=get["set_speed"] * 3.6)
  sm.send('carControl', longActive=bool(get["long_on"]), latActive=bool(get["lat_on"]))
  sm.send('controlsState', curvature=get["curvature"])
  radar = messaging.new_message('radarState', valid=True)
  radar.radarState.leadOne.present, radar.radarState.leadOne.dRel = bool(get["lead"]), 0.0 if math.isnan(get["lead_d"]) else get["lead_d"]
  sm.put('radarState', radar)
  lines = messaging.new_message('drivingModelData', valid=True)
  meta = lines.drivingModelData.laneLineMeta
  meta.leftY, meta.rightY, meta.leftProb, meta.rightProb = get["line_l"], get["line_r"], get["line_l_p"], get["line_r_p"]
  sm.put('drivingModelData', lines)
  if i % 10 == 0 and math.isfinite(get["gps_lat"]):
    before = max(i - 10, 0)
    north = arrays["gps_lat"][i] - arrays["gps_lat"][before]
    east = (arrays["gps_lon"][i] - arrays["gps_lon"][before]) * math.cos(math.radians(get["gps_lat"]))
    sm.send('gpsLocationExternal', hasFix=True, latitude=get["gps_lat"], longitude=get["gps_lon"], speed=get["v"], horizontalAccuracy=3.0,
            bearingDeg=math.degrees(math.atan2(east, north)) % 360, unixTimestampMillis=int(get["gps_time"] * 1000))


class RoadCase(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.home = tempfile.TemporaryDirectory()
    self.addCleanup(self.home.cleanup)
    self.folder = Path(self.home.name) / "roads"
    for target, name, value in ((rm, "folder", lambda: self.folder), (roadmemd, "media_dir", lambda: Path(self.home.name) / "media")):
      patcher = patch.object(target, name, value)
      patcher.start()
      self.addCleanup(patcher.stop)
    self.way = Way(STREET)

  def sm(self):
    return FakeSM(*roadmemd.SERVICES)

  def ride(self, key, day, seed=0, **kwargs):
    """A whole drive through the process' parts: written down row by row."""
    arrays = drive(self.way, day=day, seed=seed, stops=[(STOP, 3.0)], **kwargs)
    recorder, sm = roadmemd.Recorder(key), self.sm()
    for i in range(len(arrays["v"])):
      told(arrays, i, sm)
      recorder.add(roadmemd.row_of(sm, 0.6))
    recorder.save()
    return arrays, recorder


class TestLearning(RoadCase):
  def test_the_rows_are_what_the_computer_would_read(self):
    arrays, recorder = self.ride("one", 20000)
    read = roadmemd.read_drive(recorder.path)
    for name in ("v", "curvature", "line_l", "line_r_p", "long_on", "set_speed", "lead", "shake"):
      np.testing.assert_allclose(read[name], arrays[name], atol=2e-3, err_msg=name)
    there = np.isfinite(arrays["gps_lat"]) & np.isfinite(read["gps_lat"])
    assert there.mean() > 0.98 and np.abs(read["gps_lat"] - arrays["gps_lat"])[there].max() < 1e-9, "a position isn't rounded"
    assert np.nanmax(np.abs(read["gps_time"] - arrays["gps_time"])) < 0.01
    a, b = (sum(len(p) for p in rm.passes_of(x, "x")) for x in (arrays, read))
    assert abs(a - b) <= 1, "the same road from both"

  def test_a_drive_is_learned_when_the_next_begins(self):
    for i, day in enumerate((20000, 20001, 20003)):
      self.ride(f"drive{i}", day, seed=i)
      memory = roadmemd.learn(f"drive{i}")
      assert [p.name for p in self.folder.glob("*.drive*")] == [f"drive{i}.drive"]
      assert len(memory.drives()) == i, "not this one, which is still being driven"
    memory = roadmemd.learn("drive3")
    assert len(memory.drives()) == 3 and sorted(p.name for p in self.folder.iterdir()) == ["roads.npz"]
    stop, = memory.evidence(0).stops
    assert abs(stop.at - STOP) < 8 and stop.always and not stop.sure, "three times is not enough without a sign on the map"
    assert len(roadmemd.learn("drive4").drives()) == 3

  def test_forget_the_last_drive(self):
    self.ride("one", 20000)
    self.ride("two", 20001)
    roadmemd.learn("two")
    rm.forget_last_drive()
    assert roadmemd.learn("three").drives() == {"one"}

  def test_forget_everything_while_driving(self):
    self.ride("one", 20000)
    roadmemd.learn("two")
    _, recorder = self.ride("two", 20001)
    rm.forget()
    recorder.add(roadmemd.row_of(self.sm(), 0.6))
    recorder.save()
    assert recorder.forgotten and recorder.written == 0 and recorder.path.stat().st_size == 0 and not roadmemd.read_memory().drives()
    recorder.add(roadmemd.row_of(self.sm(), 0.6))
    recorder.save()
    assert recorder.written == 1

  def test_a_drive_that_breaks_the_process_is_given_up(self):
    self.ride("one", 20000)
    for tries in range(2):
      with patch.object(rm, "passes_of", side_effect=SystemExit), self.assertRaises(SystemExit):
        roadmemd.learn("two")
      assert len(list(self.folder.iterdir())) == 1, tries
    assert not roadmemd.learn("two").drives() and not list(self.folder.iterdir())

  def test_half_a_row_and_a_drive_that_is_none(self):
    _, recorder = self.ride("one", 20000)
    recorder.path.write_bytes(recorder.path.read_bytes() + b"half")
    (self.folder / "empty.drive").touch()
    (self.folder / "noise.drive").write_bytes(np.random.default_rng(0).bytes(roadmemd.ROW.itemsize * 500))
    assert "one" in roadmemd.learn("two").drives()

  def test_a_memory_that_cannot_be_read_is_set_aside(self):
    self.folder.mkdir()
    roadmemd.roads_file().write_bytes(b"PK not really")
    self.ride("one", 20000)
    assert roadmemd.learn("two").drives() == {"one"}
    assert (self.folder / "roads.unreadable").exists()

  def test_the_computers_file(self):
    self.ride("one", 20000)
    roadmemd.learn("two")
    theirs = rm.Memory()
    theirs.add(rm.passes_of(drive(self.way, day=20005, stops=[(STOP, 3.0)]), "at_the_computer"))
    theirs = theirs.joined(roadmemd.read_memory()).without({"one"}, forget=True)
    theirs.save(self.folder / "from_pc.npz")
    memory = roadmemd.learn("two")
    assert memory.drives() == {"at_the_computer"} and memory.forgotten == {"one"}, "and what it says to forget is forgotten"
    assert sorted(p.name for p in self.folder.iterdir()) == ["roads.npz"]
    self.ride("one", 20000)
    assert roadmemd.learn("two").drives() == {"at_the_computer"}, "also if it comes back"
    (self.folder / "from_pc.npz").write_bytes(b"PK broken")
    assert roadmemd.learn("two").drives() == {"at_the_computer"}

  def test_nothing_is_kept_before_the_first_drive(self):
    assert not roadmemd.learn("one").drives() and not self.folder.exists()

  def test_the_folder_is_not_one_that_is_sent(self):
    recordings = Path(Paths.log_root())
    assert REAL_FOLDER().parent == recordings.parent and recordings not in REAL_FOLDER().parents and "roads" in REAL_FOLDER().name


class TestSaying(RoadCase):
  def follow(self, memory, arrays):
    """(m driven, the message) of every second."""
    roads, sm, said, driven = roadmemd.RoadMemory(memory), self.sm(), [], 0.0
    for i in range(len(arrays["v"])):
      told(arrays, i, sm)
      roads.moved(float(arrays["v"][i]) * rm.DT)
      driven += float(arrays["v"][i]) * rm.DT
      if i % 10 == 0:
        msg = roadmemd.message(roads.update(sm), roads.size)
        said.append((driven, msg.as_reader()))
    return said

  def known(self, times=5):
    memory = rm.Memory()
    for i in range(times):
      arrays = drive(self.way, day=20000 + i, seed=i, stops=[(STOP, 3.0)], curve_speed=14.0, speed=17.0, long_on=0.0)
      memory.add(rm.passes_of(arrays, f"drive{i}"))
    return memory

  def test_what_is_ahead(self):
    said = self.follow(self.known(), drive(self.way, day=20010, seed=50, stops=[(STOP, 3.0)], curve_speed=11.0))
    valid = [(at, m.whiskersRoadMemory) for at, m in said if m.valid]
    assert len(valid) > 0.85 * len(said)
    off = [at + s.distance - STOP for at, m in valid for s in m.stops if 40 < s.distance < 600]
    assert len(off) > 20 and np.abs(off).max() < 12, off
    before = next(m for at, m in valid if at > 700)
    assert before.stops[0].sure and before.stops[0].always and before.stops[0].seen.learned and before.stops[0].seen.passes == 5
    assert before.here.passes == 5 and before.here.days == 5 and before.drives == 5 and 1.9 < before.roadLength < 2.4 and before.until > 300
    curve = next(m for at, m in valid if at > 250).curves[0]
    assert abs(curve.radius - 120) < 15 and curve.heading > 50 and 13 < curve.speed < 15, "to the right, and as people took it"

  def test_never_a_place(self):
    msg = roadmemd.message(self.last_ahead(), {"drives": 5, "km": 2.2})
    sent = msg.whiskersRoadMemory.to_dict()
    assert sent["stops"] and sent["curves"]
    names, numbers = [], []

    def look(x, name=""):
      if isinstance(x, dict):
        for key, value in x.items():
          names.append(key)
          look(value, key)
      elif isinstance(x, list):
        for value in x:
          look(value, name)
      elif isinstance(x, float):
        numbers.append(x)
    look(sent)
    assert not [n for n in names if any(word in n.lower() for word in ("lat", "lon", "place", "address", "name", "date", "key"))], names
    place = self.way.place(700)
    assert not [n for n in numbers if min(abs(n - place[0]), abs(n - place[1])) < 0.02], "nor as a number"

  def last_ahead(self):
    """What the follower says 700 m along the known road."""
    follower, arrays = rm.Follower(self.known()), drive(self.way, day=20010, seed=50, end=700)
    for i in range(10, len(arrays["v"]), 10):
      north, east = (arrays[k][i] - arrays[k][i - 10] for k in ("gps_lat", "gps_lon"))
      follower.move(float(arrays["v"][i - 10:i].sum()) * rm.DT)
      follower.fix(arrays["gps_lat"][i], arrays["gps_lon"][i], math.degrees(math.atan2(east * math.cos(math.radians(30)), north)) % 360, 15.0)
    return follower.look()

  def test_an_unknown_road_is_not_valid(self):
    other = Way(STREET, start=(31.0, -41.0))
    said = self.follow(self.known(1), drive(other, day=20010))
    assert not any(m.valid for _, m in said) and said[-1][1].whiskersRoadMemory.drives == 1

  def test_no_position(self):
    roads, sm = roadmemd.RoadMemory(self.known(1)), self.sm()
    sm.send('carState', vEgo=15.0)
    assert roads.update(sm) is None

  def test_with_a_route(self):
    memory = self.known(1)
    roads, sm = roadmemd.RoadMemory(memory), self.sm()
    sm.send('navRoute', coordinates=[{"latitude": float(a), "longitude": float(b)} for a, b in zip(self.way.lat[::20], self.way.lon[::20], strict=True)])
    away = roads._route(sm)
    assert away(self.way.place(500)) < 3 and 25 < away(self.way.place(500, right=30)) < 35
    sm.recv_time['navRoute'] -= 60
    assert roads._route(sm) is None, "navd is gone"
    sm.send('navRoute', coordinates=[])
    assert roads._route(sm) is None


class TestInTheMapInfo(OpenpilotTestCase):
  """A sure stop goes out as a stop sign that the car has seen itself. The map's own ones are never touched."""

  def sm(self, *stops, valid=True):
    sm = FakeSM('gpsLocation', 'gpsLocationExternal', 'whiskersRoadMemory')
    msg = messaging.new_message('whiskersRoadMemory', valid=valid)
    msg.whiskersRoadMemory.stops = [{"distance": d, "sure": sure, "always": True} for d, sure in stops]
    msg.whiskersRoadMemory.disputed = [80.0]
    sm.put('whiskersRoadMemory', msg, valid)
    return sm

  def ahead(self, *stops):
    return mapinfod.Ahead(13.0, 0.0, 0.0, [road_ahead.Stop(*s) for s in stops], [], False, "", "x", 1000.0)

  def test_added(self):
    for drives in (False, True):
      found = mapinfod.with_learned(self.ahead((300.0, md.STOP, True, md.MAPPED)), self.sm((100.0, True), (200.0, False)), drives)
      usual, mapped = (100, md.STOP, True, md.LEARNED), (300, md.STOP, True, md.MAPPED)
      assert [(round(s.distance), s.kind, s.faces_us, s.basis) for s in found.usual] == [usual]
      assert [(round(s.distance), s.kind, s.faces_us, s.basis) for s in found.stops] == ([usual, mapped] if drives else [mapped])
      info = mapinfod.message(found).whiskersMapInfo
      assert str(info.usualStops[0].basis) == "learned" and str(info.usualStops[0].kind) == "stopSign" and info.speedLimit == 13.0

  def test_the_planner_only_gets_them_if_the_driver_wants_that(self):
    """Whatever brakes for the map's stop signs reads stops. Learning alone must not make the car stop anywhere."""
    for ahead in (None, self.ahead((104.0, md.STOP, False, md.MAPPED)), self.ahead((104.0, md.STOP, False, md.GUESSED))):
      info = mapinfod.message(mapinfod.with_learned(ahead, self.sm((100.0, True)))).whiskersMapInfo
      assert len(info.usualStops) == 1 and not any(s.facesUs or str(s.basis) == "learned" for s in info.stops)
      info = mapinfod.message(mapinfod.with_learned(ahead, self.sm((100.0, True)), True)).whiskersMapInfo
      assert len(info.stops) == 1 and info.stops[0].facesUs

  def test_where_there_is_no_map(self):
    found = mapinfod.with_learned(None, self.sm((100.0, True)))
    msg = mapinfod.message(found)
    info = msg.whiskersMapInfo
    assert msg.valid and len(info.usualStops) == 1 and len(info.stops) == 0 and info.reach == 0.0 and info.speedLimit == 0.0
    assert mapinfod.with_learned(None, self.sm()) is None

  def test_never_at_a_light(self):
    ahead = self.ahead((110.0, md.SIGNAL, True, md.MAPPED))
    assert mapinfod.with_learned(ahead, self.sm((100.0, True))) is ahead

  def test_a_sign_on_the_map_is_never_changed(self):
    """Also one where no drive has ever stopped: whoever rolls through a sign must not teach the car that it isn't one."""
    ahead = self.ahead((80.0, md.STOP, True, md.MAPPED), (400.0, md.STOP, False, md.MAPPED))
    for sm in (self.sm(), self.sm((85.0, False)), self.sm((85.0, True), valid=False)):
      assert mapinfod.with_learned(ahead, sm) is ahead
    found = mapinfod.with_learned(ahead, self.sm((85.0, True)), True)
    assert len(found.stops) == 2 and found.stops[0].faces_us and found.stops[0].distance <= 85.0

  def test_old_news(self):
    sm = self.sm((100.0, True))
    sm.recv_time['whiskersRoadMemory'] -= 10
    assert mapinfod.with_learned(None, sm) is None
    sm.recv_time['whiskersRoadMemory'] += 9
    sm.send('gpsLocationExternal', hasFix=True, latitude=30.0, longitude=-40.0, speed=20.0)
    found = mapinfod.with_learned(None, sm)
    assert 75 < found.usual[0].distance < 85, "a second later it is 20 m nearer"


if __name__ == "__main__":
  unittest.main()
