"""What is written down about a drive, and that every mode records everything."""
import itertools
import os
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import openpilot.cereal.messaging as messaging
from opendbc.car.car_helpers import interfaces
from opendbc.car.hyundai.values import CAR as HYUNDAI, HyundaiFlags
from opendbc.car.structs import car
from openpilot.cereal import log
from openpilot.cereal.services import SERVICE_LIST
from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.navigation.tight_turns import DEFAULT_LIMIT
from openpilot.selfdrive.pandad import can_list_to_can_capnp
from openpilot.system.manager.process_config import managed_processes
from openpilot.tools.lib.logreader import LogReader
from openpilot.whiskers import drive_records, factory_aeb, research_modes, researchd
from openpilot.whiskers.policy import COMMA_ACCOUNT, COMMA_DRIVES, COMMA_REMOTE, COMMA_USES

DRIVE = "00000001--0123456789"
FCA11_ON, FCA11_WARNS = bytes.fromhex("00004900a07ffe29"), bytes.fromhex("0f004900008a1c8e")  # from a public log of a Sonata
FCA11_BRAKES = bytes([0x0F, 80, 0x59]) + FCA11_WARNS[3:]
FCA11_OFF = bytes([0, 0, 0x44, 0, 0, 0, 0, 0])
FCA11 = factory_aeb.FCA11
START = 1000.0


def sonata(longitudinal: bool = False, flags: int = 0) -> car.CarParams:
  CP = interfaces[HYUNDAI.HYUNDAI_SONATA].get_non_essential_params(HYUNDAI.HYUNDAI_SONATA)
  builder = CP.as_builder() if hasattr(CP, "as_builder") else CP
  builder.openpilotLongitudinalControl = longitudinal
  builder.flags = builder.flags | flags
  return builder


class FakeSM(dict):
  """A SubMaster that has heard what it is given."""

  def __init__(self, **messages):
    super().__init__(messages)
    self.seen = {service: service in messages for service in ("pandaStates", "extrinsicsCalibration", "whiskersModelState")}


class ResearcherTest(OpenpilotTestCase):
  def setup_method(self):
    os.environ.pop("WHISKERS_DM", None)
    self.params = Params()
    self.now = START
    self.sm = FakeSM()

  def start(self, longitudinal: bool = False, flags: int = 0) -> researchd.Researcher:
    self.params.put("CarParams", sonata(longitudinal, flags).to_bytes(), block=True)
    self.params.put("CurrentRoute", DRIVE, block=True)
    self.researcher = researchd.Researcher(self.params, self.now)
    self.minute(0)
    self.step()
    return self.researcher

  def minute(self, number: int, without: tuple = ()) -> None:
    folder = Path(Paths.log_root()) / f"{DRIVE}--{number}"
    folder.mkdir(parents=True, exist_ok=True)
    for name in researchd.FILES:
      if name not in without:
        (folder / name).write_bytes(b"test")

  def step(self, seconds: float = 0.1, frames=()) -> None:
    for _ in range(max(1, round(seconds * researchd.RATE))):
      self.now += 1 / researchd.RATE
      self.researcher.can([(0, list(frames))], self.now)
      self.researcher.step(self.sm, self.now)

  def sent(self, service: str) -> list:
    return [getattr(msg, service) for name, msg in self.researcher.outbox if name == service]

  def marks(self) -> list[tuple[str, int]]:
    return [(mark["kind"], mark["segment"]) for mark in self.researcher.record.marks]


class TestMode(ResearcherTest):
  def test_every_setting_is_there(self):
    """Each setting, changed by itself, changes the mode and nothing else in it."""
    self.params.put("WhiskersDrivingModel", "stock", block=True)  # shadow driver monitoring needs it
    settings = {"WhiskersDriverMonitoring": {"driverMonitoring"}, "WhiskersShadowDm": {"shadowDriverMonitoring"}, "AlwaysOnDM": {"alwaysOnDriverMonitoring"},
                "WhiskersCommaServers": {"commaServersWanted"},
                "AlphaLongitudinalEnabled": {"openpilotLongitudinalWanted"}, "WhiskersStrongBraking": {"strongBraking"},
                "WhiskersAutoLaneChange": {"autoLaneChange"}, "WhiskersRouteLaneChange": {"routeLaneChange"}, "WhiskersTurnSignals": {"turnSignals"},
                "NavigationEnabled": {"navigation"}, "OpenpilotEnabledToggle": {"openpilotEnabled"},
                "WhiskersRadarOnCameraSide": {"radarOnCameraSide"}, "RecordFront": {"recordCabin"}, "RecordAudio": {"recordAudio"},
                "LongitudinalManeuverMode": {"maneuver"}, "JoystickDebugMode": {"maneuver"}, "WhiskersBrakeTest": {"maneuver"},
                "WhiskersSteeringLotTest": {"maneuver"}}

    def mode() -> dict:
      msg = messaging.new_message("whiskersDriveMode")
      researchd.fill_mode(msg.whiskersDriveMode.mode, self.params, None)
      return msg.whiskersDriveMode.mode.to_dict()
    before = mode()
    for key, fields in settings.items():
      self.params.put_bool(key, not self.params.get_bool(key), block=True)
      after = mode()
      assert {field for field in before if before[field] != after[field]} == fields, key
      self.params.put_bool(key, not self.params.get_bool(key), block=True)
    self.params.put("WhiskersDrivingModel", "knav", block=True)
    assert mode()["drivingModel"] == "knav"
    self.params.put("LongitudinalPersonality", int(log.LongitudinalPersonality.relaxed), block=True)
    assert mode()["personality"] == "relaxed"
    assert mode()["tightTurnAngle"] == DEFAULT_LIMIT
    for limit in (180, 0):
      self.params.put("WhiskersTightTurnAngle", limit, block=True)
      assert mode()["tightTurnAngle"] == limit

  def test_defaults(self):
    """What this build does without any setting: no driver monitoring, no comma, its own gas and brake."""
    for key in self.params.all_keys():  # as manager does
      if (default := self.params.get_default_value(key)) is not None:
        self.params.put(key, default, block=True)
    self.start(longitudinal=True)
    mode = self.sent("whiskersDriveMode")[-1].mode
    assert not mode.driverMonitoring and not mode.shadowDriverMonitoring and not mode.commaServers and not mode.commaServersWanted
    assert mode.openpilotLongitudinal and mode.openpilotLongitudinalWanted and mode.preset == ""
    assert not drive_records.may_go_to_comma(f"{DRIVE}--0") and not drive_records.kept()

  def test_state(self):
    self.params.put("GitCommit", "abc", block=True)
    self.params.put("GitBranch", "whiskerspilot", block=True)
    pandas = messaging.new_message("pandaStates", 1).pandaStates
    pandas[0].pandaType, pandas[0].harnessStatus, pandas[0].safetyModel, pandas[0].safetyParam = "tres", "normal", "hyundai", 4
    pandas[0].faults = ["relayMalfunction"]
    calibration = messaging.new_message("extrinsicsCalibration").extrinsicsCalibration
    calibration.calStatus, calibration.calPerc, calibration.rpyCalib = "calibrated", 100, [0.0, 0.02, -0.01]
    model = messaging.new_message("whiskersModelState").whiskersModelState
    model.activeModel, model.routeConditioned = "nav", True
    self.sm = FakeSM(pandaStates=pandas, extrinsicsCalibration=calibration, whiskersModelState=model)
    self.start(longitudinal=True, flags=int(HyundaiFlags.KEEP_RADAR))
    state = self.sent("whiskersDriveMode")[-1].state
    assert (state.commit, state.branch, state.car) == ("abc", "whiskerspilot", "HYUNDAI_SONATA")
    assert (state.pandaType, state.harness, state.safetyModel, state.safetyParam) == ("tres", "normal", "hyundai", 4)
    assert list(state.pandaFaults) == ["relayMalfunction"]
    assert (state.calibration, state.calibrationPercent, len(state.calibrationRpy)) == ("calibrated", 100, 3)
    assert (state.activeModel, state.routeFollowed, state.radarKept) == ("nav", True, True)

  def test_record(self):
    self.start()
    record = drive_records.read(DRIVE)
    message = self.sent("whiskersDriveMode")[-1]
    assert message.drive == record["drive"] == DRIVE
    assert record["mode"] == message.mode.to_dict() and record["state"]["car"] == "HYUNDAI_SONATA" and record["history"] == []

  def test_change_on_the_way(self):
    self.start()
    self.step(5)
    self.params.put_bool("WhiskersStrongBraking", True, block=True)
    self.step(1)
    record = drive_records.read(DRIVE)
    assert record["mode"]["strongBraking"] and record["modeChanges"] == 1
    assert [entry[1:] for entry in record["history"]] == [["mode.strongBraking", False, True]]
    assert self.marks() == [("modeChanged", 0)] and self.sent("whiskersDriveMode")[-1].modeChanges == 1

  def test_the_car_comes_later(self):
    """It is recognized a few seconds after the start. That isn't a change of mode."""
    self.params.put("CurrentRoute", DRIVE, block=True)
    self.researcher = researchd.Researcher(self.params, self.now)
    self.step(5)
    assert self.sent("whiskersDriveMode") and not self.sent("whiskersFactoryAeb")
    self.params.put("CarParams", sonata(longitudinal=True).to_bytes(), block=True)
    self.step(2)
    assert self.researcher.record.mode["openpilotLongitudinal"] and self.researcher.record.mode_changes == 0 and not self.marks()

  def test_another_car(self):
    CP = car.CarParams.new_message(carFingerprint="TOYOTA_COROLLA_TSS2", brand="toyota")
    self.params.put("CarParams", CP.to_bytes(), block=True)
    self.params.put("CurrentRoute", DRIVE, block=True)
    self.researcher = researchd.Researcher(self.params, self.now)
    self.step(2, [(FCA11, FCA11_ON, 0)])
    assert self.researcher.record.mode is not None and not self.sent("whiskersFactoryAeb")

  def test_full_storage(self):
    with mock.patch.object(drive_records, "write", side_effect=OSError(28, "No space left on device")):
      self.start()
      self.step(2)
    assert self.sent("whiskersDriveMode"), "the logs have it anyway"

  def test_trouble_is_seen(self):
    """Driving goes on without this process, so it has to say it by itself."""
    self.start()
    for _ in range(3):
      self.researcher.trouble(KeyError("some setting"))
    assert "some setting" in self.params.get("Offroad_WhiskersRecording")["extra"] and len(self.researcher.troubles) == 1

  def test_research_drives_are_kept(self):
    research_modes.choose(self.params, "aeb")
    self.start()
    assert drive_records.kept() == {DRIVE} and drive_records.read(DRIVE)["mode"]["preset"] == "aeb"


class TestComma(ResearcherTest):
  """Which drives may go to comma's servers."""

  def _comma(self, on: bool, uses: tuple[str, ...] = COMMA_USES) -> None:
    for key in ("WhiskersDriverMonitoring", "WhiskersCommaServers", *uses):
      self.params.put_bool(key, on, block=True)
    self.params.put("WhiskersCommaActive", " ".join(uses) if on else "", block=True)

  def test_with_comma(self):
    self._comma(True)
    self.start()
    assert drive_records.may_go_to_comma(f"{DRIVE}--0") and drive_records.read(DRIVE)["mode"]["commaServers"]
    drive_records.allow_comma(DRIVE, False)
    self.step(3)
    assert not drive_records.may_go_to_comma(f"{DRIVE}--0"), "withheld stays withheld"

  def test_with_everything_but_uploads(self):
    """Connected to comma, but not for drives: what is recorded can't be uploaded later either."""
    self._comma(True, (COMMA_REMOTE, COMMA_ACCOUNT))
    self.start()
    mode = drive_records.read(DRIVE)["mode"]
    assert mode["commaServers"] and mode["commaUses"].split() == sorted((COMMA_REMOTE, COMMA_ACCOUNT))
    self._comma(True)
    self.step(3)
    assert not drive_records.may_go_to_comma(f"{DRIVE}--0")

  def test_turned_on_on_the_way(self):
    self.start()
    self._comma(True)
    self.step(3)
    assert not drive_records.may_go_to_comma(f"{DRIVE}--0")

  def test_turned_on_before_the_drive_has_a_name(self):
    self.researcher = researchd.Researcher(self.params, self.now)
    self._comma(True)
    self.params.put("CurrentRoute", DRIVE, block=True)
    self.step(3)
    assert self.researcher.record.drive == DRIVE and not drive_records.may_go_to_comma(f"{DRIVE}--0")


class TestMarks(ResearcherTest):
  def test_factory_braking(self):
    self.start()
    self.step(1, [(FCA11, FCA11_ON, 0)])
    self.step(1, [(FCA11, FCA11_WARNS, 0)])
    self.step(1, [(FCA11, FCA11_BRAKES, 0)])
    self.step(1, [(FCA11, FCA11_ON, 0)])
    assert self.marks() == [("factoryWarning", 0), ("factoryBraking", 0)]
    assert self.researcher.record.marks[1]["value"] > 0

  def test_two_sources_one_mark(self):
    self.start()
    event = SimpleNamespace(aEgo=-6.0, vEgo=10.0, stockAeb=True, stockFcw=False)
    for _ in range(10):
      self.researcher.car_states([event] * 10, self.now)
      self.step(0.1, [(FCA11, FCA11_BRAKES, 0)])
      self.researcher.events(["stockAeb", "fcw"], self.now)
    assert sorted(self.marks()) == [("factoryBraking", 0), ("hardBraking", 0), ("openpilotWarning", 0)]

  def test_strongest_of_a_moment(self):
    """The car's own flag comes before the message that says how hard."""
    self.start()
    self.researcher.events(["stockAeb"], self.now)
    self.step(1, [(FCA11, FCA11_BRAKES, 0)])
    self.step(1, [(FCA11, bytes([0x0F, 20, 0x59]) + FCA11_WARNS[3:], 0)])
    mark, = self.researcher.record.marks
    assert mark["value"] == round(0.8 * 9.81, 2)

  def test_a_second_moment_is_a_second_mark(self):
    self.start()
    for _ in range(2):
      self.researcher.bookmark(self.now)
      self.step(researchd.HOLD_SECONDS + 1)
    assert self.marks() == [("bookmark", 0)] * 2

  def test_hard_braking(self):
    self.start()

    def drive(accel, speed, frames):
      self.researcher.car_states([SimpleNamespace(aEgo=accel, vEgo=speed, stockAeb=False, stockFcw=False)] * frames, self.now)
    drive(-3.4, 20.0, 500)  # WhiskersPilot's usual limit
    drive(-8.0, 20.0, researchd.HARD_BRAKING_FRAMES - 1)  # a bump
    drive(0.0, 20.0, 1)
    drive(-8.0, 0.0, 500)  # the jolt of a stop
    assert not self.marks()
    drive(-6.0, 20.0, researchd.HARD_BRAKING_FRAMES)
    assert self.marks() == [("hardBraking", 0)]

  def test_factory_aeb_lost(self):
    for longitudinal, flags, expected in ((False, 0, True), (True, 0, False), (True, int(HyundaiFlags.KEEP_RADAR), True)):
      with self.subTest(longitudinal=longitudinal, flags=flags):
        self.start(longitudinal, flags)
        self.step(2, [(FCA11, FCA11_ON, 0)])
        self.step(1, [])  # shorter than the limit
        self.step(1, [(FCA11, FCA11_ON, 0)])
        assert not self.marks()
        self.step(5, [])
        assert self.marks() == ([("factoryAebLost", 0)] if expected else [])

  def test_minutes(self):
    """Marks belong to the minute they happen in, and a minute without all its files is one too."""
    self.start()
    self.minute(1, without=("ecamera.hevc",))
    self.step(researchd.CHECK_AFTER + 2)
    self.researcher.bookmark(self.now)
    self.minute(2)
    self.step(researchd.CHECK_AFTER + 2)
    assert self.marks() == [("bookmark", 1), ("recordingIncomplete", 1)]
    assert drive_records.read(DRIVE)["missing"] == {"1": ["ecamera.hevc"]}
    assert self.researcher.minutes.current == 2

  def test_missing_cabin_video(self):
    self.params.put_bool("RecordFront", True, block=True)
    self.start()
    self.minute(1)
    with mock.patch.object(researchd, "PC", False):
      self.step(researchd.CHECK_AFTER + 2)
    assert drive_records.read(DRIVE)["missing"] == {"0": ["dcamera.hevc"]}
    assert "dcamera.hevc" in self.params.get("Offroad_WhiskersRecording")["extra"]
    researchd.Researcher(self.params, self.now)
    assert self.params.get("Offroad_WhiskersRecording") is None, "the next drive has its own"

  def test_marks_are_limited(self):
    self.start()
    for _ in range(researchd.MAX_MARKS + 10):
      self.now += 10
      self.researcher.bookmark(self.now)
    assert len(self.researcher.record.marks) == researchd.MAX_MARKS


class TestFactoryAeb(OpenpilotTestCase):
  def _state(self, frames, CP=None, seconds: float = 0.0) -> tuple[str, dict]:
    aeb = factory_aeb.FactoryAeb(CP or sonata(), START)
    aeb.update([(0, frames)], START)
    msg = messaging.new_message("whiskersFactoryAeb")
    aeb.fill(msg.whiskersFactoryAeb, START + seconds)
    return str(msg.whiskersFactoryAeb.state), msg.whiskersFactoryAeb.to_dict()

  def test_states(self):
    assert self._state([])[0] == "unknown"
    assert self._state([], seconds=2)[0] == "silent"
    assert self._state([(FCA11, FCA11_ON, 0)])[0] == "on"
    assert self._state([(FCA11, FCA11_ON, 0)], seconds=2)[0] == "silent"
    assert self._state([(FCA11, FCA11_OFF, 0)])[0] == "off"

  def test_only_from_the_radar(self):
    """WhiskersPilot sends the same message itself, and that says nothing about the car's AEB."""
    state, message = self._state([(FCA11, FCA11_ON, factory_aeb.SENT)])
    assert state == "unknown" and message["sentByOpenpilot"] and message["frames"] == 0
    state, message = self._state([(FCA11, FCA11_ON, 0), (FCA11, FCA11_ON, 130)])
    assert state == "on" and not message["sentByOpenpilot"], "130 is what panda passed on to the camera"
    behind_camera = sonata(True, int(HyundaiFlags.CAMERA_SCC))
    assert self._state([(FCA11, FCA11_ON, 0)], behind_camera)[0] == "unknown"
    assert self._state([(FCA11, FCA11_ON, 2)], behind_camera)[0] == "on"

  def test_short_things_are_not_missed(self):
    """FCA11 comes five times per message of ours."""
    _, message = self._state([(FCA11, dat, 0) for dat in (FCA11_ON, FCA11_BRAKES, FCA11_ON)])
    assert message["braking"] and abs(message["deceleration"] - 0.8 * 9.81) < 0.01 and message["warning"] > 0 and message["frames"] == 3

  def test_starts_over(self):
    aeb = factory_aeb.FactoryAeb(sonata(), START)
    aeb.update([(0, [(FCA11, FCA11_BRAKES, 0)])], START)
    for braking in (True, False):
      msg = messaging.new_message("whiskersFactoryAeb")
      aeb.fill(msg.whiskersFactoryAeb, START)
      assert msg.whiskersFactoryAeb.braking == braking


class TestEveryModeRecordsEverything(OpenpilotTestCase):
  RECORDERS = {"loggerd", "encoderd", "logmessaged", "proclogd", "journald", "researchd", "deleter"}
  SETTINGS = ("WhiskersDriverMonitoring", "WhiskersShadowDm", "AlphaLongitudinalEnabled", COMMA_DRIVES, "WhiskersCommaServers",
              "NavigationEnabled", "RecordFront")

  def test_the_same_recorders_run(self):
    os.environ.pop("WHISKERS_DM", None)
    params, CP = Params(), sonata()
    params.put("WhiskersDrivingModel", "stock", block=True)
    params.put("WhiskersCommaActive", " ".join(COMMA_USES), block=True)
    recorders = {name for name in self.RECORDERS if managed_processes[name].enabled}
    assert {"loggerd", "encoderd", "researchd", "deleter"} <= recorders
    assert not params.get_bool("DisableLogging")
    mode: dict[str, bool] = {}
    for values in itertools.product((False, True), repeat=len(self.SETTINGS)):
      before, mode = mode, dict(zip(self.SETTINGS, values, strict=True))
      for key, value in mode.items():
        if before.get(key) != value:
          params.put_bool(key, value, block=True)
      running = {p.name for p in managed_processes.values() if p.should_run(True, params, CP)}
      assert recorders <= running, mode
      assert ("dmonitoringmodeld" in running) == (mode["WhiskersDriverMonitoring"] or mode["WhiskersShadowDm"]), mode

  def test_nothing_that_matters_is_left_out(self):
    """Every message goes into the rlog, except for what this list says."""
    left_out = {name for name, service in SERVICE_LIST.items() if not service.should_log}
    assert not left_out & {"can", "sendcan", "carState", "carControl", "carOutput", "controlsState", "selfdriveState", "onroadEvents", "longitudinalPlan",
                           "driverStateV2", "driverMonitoringState", "modelV2", "radarState", "liveTracks", "pandaStates", "navInstruction", "navRoute",
                           "userBookmark", "whiskersDriveMode", "whiskersFactoryAeb", "whiskersMark", "whiskersShadowDriverState",
                           "whiskersShadowMonitoringState", "whiskersModelState"}
    in_qlog = {name for name, service in SERVICE_LIST.items() if service.should_log and service.decimation is not None}
    assert {"whiskersDriveMode", "whiskersFactoryAeb", "whiskersMark"} <= in_qlog
    assert not {"whiskersShadowDriverState", "whiskersShadowMonitoringState"} & in_qlog

  def test_through_loggerd(self):
    """The real processes: what is on the car's buses and on ours comes back out of the log, next to the mode it was driven in."""
    params = Params()
    params.put("CarParams", sonata().to_bytes(), block=True)
    params.put_bool("WhiskersDriverMonitoring", True, block=True)
    private = {"NavFavorites": {"home": {"name": "private"}}, "NavRecents": [{"name": "private"}], "MapboxToken": "private", "AssistNowToken": "private",
               "NavTilesUrl": "https://example.com/?key=private", "NavWebToken": "private"}
    for key, value in private.items():
      params.put(key, value, block=True)
    services = ["can", "sendcan", "carState", "driverStateV2", "driverMonitoringState", "whiskersShadowDriverState", "userBookmark"]
    pm = messaging.PubMaster(services)
    buses = (0, 1, 2, 128, 129, 130, 192)
    frames = [(address, bytes([bus, address & 0xff]), bus) for bus in buses for address in (0x38D, 0x421, 0x420, 0x500, 0x602)]
    with mock.patch.dict(os.environ, {}):
      os.environ.pop("WHISKERS_DM", None)
      managed_processes["loggerd"].start()
      managed_processes["researchd"].start()
      try:
        for service in services:
          assert pm.wait_for_readers_to_update(service, timeout=10, dt=0.01), service
        count = 250
        for i in range(count):
          pm.send("can", can_list_to_can_capnp([*frames, (FCA11, FCA11_ON, 0)]))
          for service in services[1:-1]:
            pm.send(service, messaging.new_message(service, 1) if service == "sendcan" else messaging.new_message(service))
          if i == 200:
            pm.send("userBookmark", messaging.new_message("userBookmark"))
          time.sleep(0.01)
        time.sleep(0.5)
      finally:
        managed_processes["researchd"].stop()
        managed_processes["loggerd"].stop()

    drive, = drive_records.recorded()
    folder = drive_records.segments(drive)[0]
    rlog = list(LogReader(str(folder / "rlog.zst")))
    kinds = [msg.which() for msg in rlog]
    settings = {entry.key: bytes(entry.value) for entry in rlog[0].initData.params.entries}
    assert settings["WhiskersDriverMonitoring"] == b"1", "every setting is in the log"
    assert {key: settings[key] for key in private} == dict.fromkeys(private, b""), "but no addresses and keys, since comma may get it"
    for service in services[:-1]:
      assert kinds.count(service) == count, service
    logged = {(frame.address, bytes(frame.dat), frame.src) for msg in rlog if msg.which() == "can" for frame in msg.can}
    assert set(frames) <= logged
    modes = [msg.whiskersDriveMode for msg in rlog if msg.which() == "whiskersDriveMode"]
    assert modes[-1].drive == drive and modes[-1].mode.driverMonitoring and modes[-1].state.car == "HYUNDAI_SONATA"
    states = {str(msg.whiskersFactoryAeb.state) for msg in rlog if msg.which() == "whiskersFactoryAeb"}
    assert "on" in states
    assert ("bookmark", 0) in {(str(msg.whiskersMark.kind), msg.whiskersMark.segment) for msg in rlog if msg.which() == "whiskersMark"}

    qlog = [msg.which() for msg in LogReader(str(folder / "qlog.zst"))]
    assert "whiskersDriveMode" in qlog and "whiskersMark" in qlog and "whiskersShadowDriverState" not in qlog
    record = drive_records.read(drive)
    assert record["mode"] == modes[-1].mode.to_dict()
    assert "bookmark" in [mark["kind"] for mark in record["marks"]]
