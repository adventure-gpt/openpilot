"""WhiskersCloud on the device: cloud.py against the real server, which runs here in the test."""
import json
import os
import re
import shutil
import socket
import threading
import time
from pathlib import Path
from unittest import mock

from openpilot.cereal import log, messaging
from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.tools.whiskers.cloud import server, store
from openpilot.whiskers import cloud, cloud_settings, drive_extras, drive_records, processes, researchd
from openpilot.whiskers.recordings import marked

NetworkType = log.DeviceState.NetworkType
OLD, NEW = "00000001--aaaaaaaaaa", "00000002--bbbbbbbbbb"
DEVICE, VIEWER = "d" * 43, "v" * 43
FILES = ("rlog.zst", "qlog.zst", "qcamera.ts", "fcamera.hevc", "ecamera.hevc")
SENT = ("qlog.zst", "qcamera.ts")


def device_state(network=NetworkType.wifi, started: bool = False, metered: bool = False):
  msg = messaging.new_message("deviceState", valid=True)
  msg.deviceState.networkType, msg.deviceState.started, msg.deviceState.networkMetered = network, started, metered
  return msg.deviceState.as_reader()


class CloudTest(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.params = Params()
    self.server_root = Path(Paths.log_root()).parent / "cloud-server"
    self.store = store.Store(self.server_root, store.GB, 0)
    self.server = server.Server("127.0.0.1", 0, self.store, {"device": DEVICE, "viewer": VIEWER})
    self.server.quiet = True
    threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    self.addCleanup(self.server.server_close)
    self.addCleanup(self.server.shutdown)
    self.params.put_bool("WhiskersCloud", True, block=True)
    self.params.put_bool("IsOffroad", True, block=True)
    self.params.put("WhiskersCloudUrl", f"http://127.0.0.1:{self.server.server_address[1]}", block=True)
    self.params.put("WhiskersCloudToken", DEVICE, block=True)
    self.params.put("WhiskersCloudVideo", "small", block=True)  # tests below use explicit quality
    self.now = 1000.0
    self.state = device_state()
    self.conditions = cloud.Conditions(self.params, lambda: self.now)
    self.conditions.poll = lambda: self.conditions.device_state(self.state)
    self.uploader = cloud.Uploader(self.params, self.conditions, lambda: self.now)
    self.loop = cloud.Cloud(self.uploader, lambda: self.now)

  def record(self, drive: str, minutes: int = 2, size: int = 1000) -> None:
    for minute in range(minutes):
      folder = Path(Paths.log_root()) / f"{drive}--{minute}"
      folder.mkdir(parents=True)
      for name in FILES:
        (folder / name).write_bytes(os.urandom(size))
    drive_records.write(drive, {"format": 1, "drive": drive, "started": "2026-07-04T12:00:00+00:00", "marks": []})

  def recorded(self) -> dict[str, bytes]:
    return {str(p): p.read_bytes() for p in Path(Paths.log_root()).rglob("*") if p.is_file()}

  def there(self, drive: str) -> list[str]:
    return sorted(self.store.meta(drive).get("files", {}))

  def state_of(self) -> str:
    return self.params.get("WhiskersCloudStatus")["state"]

  def small(self, minutes: int = 2) -> list[str]:
    return sorted(["record.json", *(f"{m}/{name}" for m in range(minutes) for name in SENT)])

  def test_the_viewer_has_a_name_for_every_mark(self):
    names = re.search(r"const KINDS = \{(.*?)\n\};", (server.WEB / "app.js").read_text(encoding="utf-8"), re.DOTALL)
    assert names and set(re.findall(r"(\w+): \[", names[1])) == researchd.MARK_KINDS | drive_extras.KEEP_KINDS

  # *** when the car was set off and parked ***

  def test_drive_notes(self):
    path = self.server_root.parent / "events.json"
    notes = cloud.DriveNotes(self.params, path, lambda: self.now)
    notes.step()  # nothing noted yet
    assert self.store.car() == []
    first = [{"state": "driving", "why": "gear drive", "at": 100.0}]
    path.write_text(json.dumps(first))
    self.params.put_bool("IsOffroad", False, block=True)  # it goes while the car is driven
    notes.step()
    assert self.store.car() == first
    both = [*first, {"state": "parked", "why": "in Park", "at": 200.0}]
    path.write_text(json.dumps(both))
    notes.step()
    assert self.store.car() == both, "each one counts once"

  def test_drive_notes_wait_for_the_network(self):
    path = self.server_root.parent / "events.json"
    path.write_text(json.dumps([{"state": "driving", "why": "", "at": 100.0}]))
    url = self.params.get("WhiskersCloudUrl")
    self.params.put("WhiskersCloudUrl", "http://127.0.0.1:1", block=True)
    notes = cloud.DriveNotes(self.params, path, lambda: self.now)
    notes.step()
    self.params.put("WhiskersCloudUrl", url, block=True)
    notes.step()
    assert self.store.car() == [], "not again at once"
    self.now += cloud.RETRY[0]
    notes.step()
    assert len(self.store.car()) == 1

  # *** what goes, and in which order ***

  def test_small_files_of_every_drive_and_nothing_else_changes(self):
    self.record(OLD)
    self.record(NEW)
    before = self.recorded()
    self.loop.step()
    for drive in (OLD, NEW):
      assert self.there(drive) == self.small()
      assert self.store.file(drive, "1/qcamera.ts").read_bytes() == (Path(Paths.log_root()) / f"{drive}--1" / "qcamera.ts").read_bytes()
      assert set(json.loads((drive_records.folder() / f"{drive}.cloud").read_text())) == set(self.small())
      assert self.store.meta(drive)["time"] == 1783166400
    assert self.recorded() == before  # nothing deleted, nothing changed
    assert not marked(str(Path(Paths.log_root()) / f"{NEW}--0" / "qlog.zst"), b"1")  # stock openpilot's mark is recordings.py's business
    assert drive_records.recorded() == [OLD, NEW]
    assert self.state_of() == "done" and self.params.get("WhiskersCloudStatus")["waiting"] == 0

  def test_newest_first_and_full_files_after_every_small_one(self):
    self.record(OLD, 1)
    self.record(NEW, 1)
    order = [(item.drive, item.rel) for item in cloud.plan(True, {})]
    assert order[:3] == [(NEW, "record.json"), (NEW, "0/qlog.zst"), (NEW, "0/qcamera.ts")]
    assert order[6:] == [(drive, f"0/{name}") for drive in (NEW, OLD) for name in ("rlog.zst", "fcamera.hevc", "ecamera.hevc")]
    assert all(item.rel.endswith(("json", "qlog.zst", "qcamera.ts")) for item in cloud.plan(False, {}))

  def test_full_files_of_a_recording_standing_still_go_last(self):
    self.record(OLD, 1)
    self.record(NEW, 1)
    for summary, newest in (({"meters": 0}, OLD), ({"meters": 132315}, NEW), ({"meters": None}, NEW), ("spoiled", NEW), (None, NEW)):
      drive_records.write(NEW, {"format": 1, "drive": NEW, "started": "2026-07-04T12:00:00+00:00", "marks": [], "summary": summary})
      order = [item.drive for item in cloud.plan(True, {})]
      assert order == [NEW] * 3 + [OLD] * 3 + [newest] * 3 + [OLD if newest == NEW else NEW] * 3, summary  # the small ones stay as they are

  def test_keeping_goes_both_ways_but_only_when_it_is_chosen(self):
    self.record(OLD, 1)
    self.record(NEW, 1)
    self.loop.step()
    drive_records.keep(OLD)  # on the 3X
    self.store.set_keep(NEW, True)  # in the viewer
    self.now += cloud.AGAIN + 1
    self.loop.step()
    assert drive_records.kept() == {OLD, NEW}
    assert self.store.meta(OLD)["keep"] and self.store.meta(NEW)["keep"]
    drive_records.keep(NEW, False)
    self.store.set_keep(OLD, False)
    for _ in range(2):
      self.now += cloud.AGAIN + 1
      self.loop.step()
    assert drive_records.kept() == {OLD}  # nothing is un-kept from afar, and nothing kept again
    assert self.store.meta(NEW)["keep"] and not self.store.meta(OLD)["keep"]

  def test_what_it_hears_about_the_archive(self):
    self.loop.step()
    note = drive_records.folder() / "archive.json"
    assert json.loads(note.read_text()) == {}  # there is none
    said = {"text": "71 of 2,000 GB free.", "problem": False, "at": 1_798_000_000.0}
    with mock.patch.object(type(self.server.desktop), "health", return_value=said):
      self.now += cloud.AGAIN + 1
      self.loop.step()
    assert json.loads(note.read_text()) == said and drive_records.recorded() == []
    changed = note.stat().st_mtime_ns
    cloud.note_archive({"archive": said})
    for older in ({}, {"archive": None}, {"archive": "x"}):  # a server that doesn't say it
      cloud.note_archive(older)
    assert note.stat().st_mtime_ns == changed

  def test_auto_quality(self):
    self.params.put("WhiskersCloudVideo", "auto", block=True)
    for network, metered, expected in ((NetworkType.wifi, False, True), (NetworkType.ethernet, False, True),
                                       (NetworkType.cell4G, False, False), (NetworkType.wifi, True, False)):
      self.conditions.device_state(device_state(network, metered=metered))
      assert self.conditions.full_quality() is expected, (network, metered)
    self.params.put("WhiskersCloudVideo", "full", block=True)
    assert self.conditions.full_quality()
    self.params.put("WhiskersCloudVideo", "small", block=True)
    assert not self.conditions.full_quality()

  def test_full(self):
    self.params.put("WhiskersCloudVideo", "full", block=True)
    self.record(NEW, 1)
    self.loop.step()
    assert self.there(NEW) == sorted(["record.json", *(f"0/{name}" for name in FILES)])

  def test_only_what_is_new_and_a_changed_report(self):
    self.record(NEW, 1)
    report = drive_records.folder() / f"{NEW}.report.html"
    report.write_text("<p>one</p>")
    self.loop.step()
    assert "report.html" in self.there(NEW)
    assert cloud.plan(False, self.store.index()) == []
    report.write_text("<p>two</p>")  # as long as before
    assert [item.rel for item in cloud.plan(False, self.store.index())] == ["report.html"]
    self.now += cloud.AGAIN
    self.loop.step()
    assert self.store.file(NEW, "report.html").read_text() == "<p>two</p>"

  def test_kept_drives_and_those_deleted_on_the_server(self):
    self.record(OLD, 1)
    self.record(NEW, 1)
    drive_records.keep(OLD)
    self.loop.step()
    assert self.store.meta(OLD)["keep"] and not self.store.meta(NEW)["keep"]
    self.store.remove(NEW, "deleted")
    self.now += cloud.AGAIN
    self.loop.step()
    assert self.store.names() == [OLD]

  def test_the_minute_being_written_waits(self):
    self.record(NEW, 2)
    lock = Path(Paths.log_root()) / f"{NEW}--1" / "rlog.lock"
    lock.touch()
    assert not any(item.rel.startswith("1/") for item in cloud.plan(False, {}))
    os.utime(lock, (1000, 1000))  # left over from a power cut
    assert any(item.rel.startswith("1/") for item in cloud.plan(False, {}))

  # *** stopping and going on ***

  def stops_after(self, checks: int, change) -> None:
    count = [0]

    def poll():
      count[0] += 1
      if count[0] > checks:
        change()
      self.conditions.device_state(self.state)
    self.conditions.poll = poll

  def test_stops_when_the_car_starts_and_goes_on_later(self):
    self.record(NEW, 1, size=3 * cloud.PIECE)
    self.stops_after(40, lambda: self.params.put_bool("IsOffroad", False, block=True))
    self.loop.step()
    assert self.state_of() == "waiting"
    assert self.params.get("WhiskersCloudStatus")["detail"] == "the car is on"
    assert "0/qcamera.ts" not in self.there(NEW)
    for _ in range(100):  # the server notices that the connection was closed
      if not self.store._uploading:
        break
      time.sleep(0.02)
    partial = sum(path.stat().st_size for path in self.store.partial.glob("*.part"))
    assert 0 < partial < 3 * cloud.PIECE
    self.conditions.poll = lambda: self.conditions.device_state(self.state)
    self.params.put_bool("IsOffroad", True, block=True)
    self.loop.step()  # at once, without waiting
    assert self.there(NEW) == self.small(1)

  def test_auto_leaves_the_full_files_for_home(self):
    self.params.put("WhiskersCloudVideo", "auto", block=True)
    self.record(OLD, 1)
    self.record(NEW, 1, size=2 * cloud.PIECE)
    sent = []

    def poll():
      if not sent and "0/rlog.zst" in self.there(NEW):  # the first of the full ones is there: now it leaves the Wi-Fi
        sent.append(self.there(NEW))
        self.state = device_state(NetworkType.cell4G, metered=True)
      self.conditions.device_state(self.state)
    self.conditions.poll = poll
    self.loop.step()
    assert self.state_of() == "waiting" and self.params.get("WhiskersCloudStatus")["detail"] == cloud.FULL_WAITS
    self.record("00000003--cccccccccc", 1)  # what is small still goes, at once
    self.loop.step()
    assert self.there("00000003--cccccccccc") == self.small(1) and self.there(OLD) == self.small(1)
    assert self.state_of() == "done" and self.params.get("WhiskersCloudStatus")["detail"] == cloud.FULL_WAITS
    self.state = device_state(metered=True)  # a phone's Wi-Fi
    self.now += cloud.AGAIN
    self.loop.step()
    assert self.there(NEW) == sent[0]
    self.state = device_state()  # home, and it doesn't wait for its next look
    self.loop.step()
    for drive in (OLD, NEW, "00000003--cccccccccc"):
      assert self.there(drive) == sorted(["record.json", *(f"0/{name}" for name in FILES)])
    assert self.state_of() == "done" and self.params.get("WhiskersCloudStatus")["detail"] == "everything is there"
    self.state = device_state(NetworkType.cell4G, metered=True)
    self.now += cloud.AGAIN
    self.loop.step()
    assert self.params.get("WhiskersCloudStatus")["detail"] == "everything is there"

  def test_offline_backs_off(self):
    self.record(NEW, 1)
    with socket.socket() as unused:
      unused.bind(("127.0.0.1", 0))
      self.params.put("WhiskersCloudUrl", f"127.0.0.1:{unused.getsockname()[1]}", block=True)
    waits = []
    for _ in range(8):
      self.loop.step()
      waits.append(self.loop.next - self.now)
      self.now = self.loop.next
    assert self.state_of() == "error"
    assert waits[:3] == [60, 120, 240] and waits[-1] == cloud.RETRY[1]

  def test_nothing_is_sent_when_it_should_not_be(self):
    self.record(NEW, 1)
    cases = [("off", lambda: self.params.put_bool("WhiskersCloud", False, block=True)),
             ("the car is on", lambda: self.params.put_bool("IsOffroad", False, block=True)),
             ("the car is on", lambda: setattr(self, "state", device_state(started=True))),
             ("waiting for Wi-Fi", lambda: setattr(self, "state", device_state(NetworkType.cell4G))),
             ("waiting for Wi-Fi", lambda: setattr(self, "state", device_state(metered=True))),
             ("no network", lambda: setattr(self, "state", device_state(NetworkType.none))),
             ("no address or token yet", lambda: self.params.remove("WhiskersCloudToken"))]
    with mock.patch.object(cloud.Client, "request", side_effect=AssertionError("nothing may be sent")):
      for why, change in cases:
        with self.subTest(why):
          self.params.put_bool("WhiskersCloud", True, block=True)
          self.params.put_bool("WhiskersCloudCellular", False, block=True)
          self.params.put_bool("IsOffroad", True, block=True)
          self.params.put("WhiskersCloudToken", DEVICE, block=True)
          self.state = device_state()
          change()
          self.loop.step()
          assert self.conditions.why_not() == why

  def test_cellular_when_allowed(self):
    self.record(NEW, 1)
    self.state = device_state(NetworkType.cell4G, metered=True)
    self.params.put_bool("WhiskersCloudCellular", True, block=True)
    self.loop.step()
    assert self.there(NEW) == self.small(1)

  def test_every_network_as_shipped(self):
    """On, over cellular too, and Auto: all of it at home, the small files on anything that may cost money. Only the pairing is not a default."""
    for param in ("WhiskersCloud", "WhiskersCloudCellular", "WhiskersCloudVideo"):
      self.params.remove(param)
    full = sorted(["record.json", *(f"0/{name}" for name in FILES)])
    cases = [(NetworkType.wifi, False, full), (NetworkType.ethernet, False, full), (NetworkType.wifi, True, self.small(1)), (NetworkType.none, False, []),
             *((kind, metered, self.small(1)) for kind in (NetworkType.cell2G, NetworkType.cell3G, NetworkType.cell4G, NetworkType.cell5G)
               for metered in (True, False))]
    for i, (kind, metered, expected) in enumerate(cases):
      with self.subTest(network=str(kind), metered=metered):
        drive = f"{i:08x}--dddddddddd"
        shutil.rmtree(Paths.log_root(), ignore_errors=True)
        self.record(drive, 1)
        self.state = device_state(kind, metered=metered)
        self.now += 2 * cloud.AGAIN
        self.loop.next = 0.0
        self.loop.step()
        self.loop.step()  # the full files come after every small one
        assert self.there(drive) == expected

  def test_stale_state(self):
    self.conditions.device_state(self.state)
    self.conditions.poll = lambda: None
    assert self.conditions.why_not() == ""
    self.now += cloud.STALE_MESSAGE + 1
    assert self.conditions.why_not() == "waiting for the device's state"

  def test_wrong_token(self):
    self.record(NEW, 1)
    self.params.put("WhiskersCloudToken", "x" * 43, block=True)
    self.loop.step()
    assert self.state_of() == "error" and self.store.names() == []
    assert "x" * 43 not in json.dumps(self.params.get("WhiskersCloudStatus"))

  def test_only_tailscale_addresses(self):
    for url in ("http://192.168.1.10:8321", "http://8.8.8.8", "https://8.8.8.8", "ftp://100.64.0.1", "http://"):
      with self.assertRaises(cloud.Failed, msg=url):
        cloud.Client(url, "t")
    cloud.Client("100.101.102.103:8321", "t")
    cloud.Client("http://cloud.example.ts.net:8321", "t", "localhost:1055")
    with self.assertRaises(cloud.Failed):
      cloud.Client("http://api.example.com", "t", "localhost:1055")

  def test_through_a_proxy(self):
    self.record(NEW, 1)
    port = self.server.server_address[1]
    # the server takes the full address in the request line, as an HTTP proxy would pass it on
    self.params.put("WhiskersCloudUrl", "http://cloud:1234", block=True)
    self.params.put("WhiskersCloudProxy", f"127.0.0.1:{port}", block=True)
    self.loop.step()
    assert self.there(NEW) == self.small(1)

  # *** settings ***

  def test_settings_backup_leaves_out_secrets_and_comes_back(self):
    self.params.put("MapboxToken", "pk.secret", block=True)
    self.params.put("NavFavorites", {"home": {"name": "Example", "lat": 40.0, "lon": -105.0}}, block=True)
    self.params.put("WhiskersTightTurnAngle", 135, block=True)
    self.params.put("CalibrationParams", b"\x01\x02\x00\xff", block=True)
    self.loop.step()
    name = self.store.settings_versions()[0]
    saved = self.store.get_settings(name)
    text = json.dumps(saved)
    for secret in ("pk.secret", DEVICE, "CloudToken", "CloudUrl", "Mapbox", "Ssh", "Comma", "DriverMonitoring", "NavFavorites", "Example"):  # no places
      assert secret not in text, secret
    self.params.put("WhiskersTightTurnAngle", 90, block=True)
    self.params.put("CalibrationParams", b"new", block=True)
    changed, failed = cloud_settings.restore(self.params, saved)
    assert changed == ["WhiskersTightTurnAngle"] and failed == []
    assert self.params.get("WhiskersTightTurnAngle") == 135
    assert self.params.get("CalibrationParams") == b"new"  # only if asked for
    assert cloud_settings.restore(self.params, saved, calibration=True)[0] == ["CalibrationParams"]
    assert self.params.get("CalibrationParams") == b"\x01\x02\x00\xff"

  def test_settings_backup_in_commas_mode(self):
    """The cloud is off then because comma gets the drives. A backup that said so would turn it off on a device that isn't with comma."""
    self.params.put_bool("WhiskersCloud", False, block=True)
    assert cloud_settings.backup(self.params)["settings"]["WhiskersCloud"] is False
    self.params.put_bool("WhiskersCommaServers", True, block=True)
    assert "WhiskersCloud" not in cloud_settings.backup(self.params)["settings"]

  def test_restore_writes_only_what_is_listed(self):
    changed, failed = cloud_settings.restore(self.params, {"settings": {"GithubSshKeys": "x", "WhiskersCommaServers": True, "NoSuchSetting": 1,
                                                                       "WhiskersTightTurnAngle": "wrong"}}, calibration=True)
    assert changed == [] and failed == ["WhiskersTightTurnAngle"]
    assert self.params.get("GithubSshKeys") is None

  def test_no_settings_backup_when_off(self):
    self.params.put_bool("WhiskersSettingsBackup", False, block=True)
    self.loop.step()
    assert self.store.settings_versions() == []

  def test_when_the_process_runs(self):
    assert processes.cloud(False, self.params, None)
    self.params.put_bool("WhiskersCloud", False, block=True)
    assert not processes.cloud(False, self.params, None)

  def test_status_for_the_viewer(self):
    self.params.put("Version", "1.0.1", block=True)
    self.loop.step()
    assert self.store.device()["version"] == "1.0.1"
