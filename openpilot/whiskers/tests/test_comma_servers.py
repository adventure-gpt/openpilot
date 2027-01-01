"""This build has no contact with comma's servers, unless they are turned on, and then only drives that may go there do. Most tests have a
control: the same check with comma's services on does find them."""
import asyncio
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

import requests
import websocket

from opendbc.car.structs import car
from openpilot.common.api import Api, CommaServersOff, api_get
from openpilot.common.basedir import BASEDIR
from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params, ParamKeyType
from openpilot.common.test import OpenpilotTestCase
from openpilot.common.version import terms_version
from openpilot.system.athena import athenad, manage_athenad, registration
from openpilot.system.loggerd import deleter, uploader, xattr_cache
from openpilot.system.manager import manager
from openpilot.system.manager.process_config import managed_processes
from openpilot.system.ubloxd import pigeond
from openpilot.system.updated import updated
from openpilot.tools.whiskers import comma_check
from openpilot.whiskers import comma_servers as guard
from openpilot.whiskers import comma_ledger, drive_records, policy
from openpilot.whiskers.recordings import FORWARDED, NeverUpload, marked
from openpilot.whiskers.tests.helpers import comma_servers, goes_onroad

DONGLE_ID = "0123456789abcdef"
COMMA = ("api.commadotai.com", "athena.comma.ai", "ssh.comma.ai", "connect.comma.ai", "installer.comma.ai", "comma.ai", "commadist.azureedge.net",
         "commadataci.blob.core.windows.net", "commadata2.blob.core.windows.net")
OTHERS = ("github.com", "raw.githubusercontent.com", "huggingface.co", "api.mapbox.com", "valhalla1.openstreetmap.de", "photon.komoot.io",
          "online-live1.services.u-blox.com", "notcomma.ai", "comma.ai.example.com", "localhost", "192.168.0.10")


class TestPolicy(OpenpilotTestCase):
  def test_off(self):
    params = Params()
    assert not policy.comma_servers_allowed()
    assert not any(params.get_bool(key) for key in ("WhiskersCommaServers", *policy.COMMA_USES))

  def test_nothing_else_turns_it_on(self):
    params = Params()
    for key in params.all_keys():
      if params.get_type(key) == ParamKeyType.BOOL and key != b"WhiskersCommaServers":
        params.put_bool(key, True, block=True)
    with mock.patch.dict(os.environ, {"WHISKERS_DM": "1"}):
      guard.apply_setting(params)
      assert not policy.comma_servers_allowed()

  def test_the_main_setting_is_for_nothing(self):
    params = Params()
    params.put_bool("WhiskersDriverMonitoring", True, block=True)
    guard.choose(params, True)
    assert not guard.needs_restart(params)
    guard.apply_setting(params)
    assert not policy.comma_servers_allowed() and guard.blocked("api.commadotai.com")

  def test_each_use_by_itself(self):
    params = Params()
    params.put_bool("WhiskersDriverMonitoring", True, block=True)
    for use in policy.COMMA_USES:
      guard.choose(params, True, uses=[use])
      guard.apply_setting(params)
      assert policy.comma_servers_allowed() and [u for u in policy.COMMA_USES if policy.comma_allowed(u)] == [use]
      guard.choose(params, False)
      assert not any(params.get_bool(u) for u in policy.COMMA_USES), "the uses end with the main setting"
      guard.follow_setting(params)

  def test_on_from_the_next_start_and_off_at_once(self):
    params = Params()
    params.put_bool("WhiskersDriverMonitoring", True, block=True)
    guard.choose(params, True, uses=policy.COMMA_USES)
    guard.follow_setting(params)
    assert guard.needs_restart(params) and not policy.comma_servers_allowed(), "not in the middle of a run"
    guard.apply_setting(params)
    assert policy.comma_uses_allowed() == set(policy.COMMA_USES) and not guard.needs_restart(params)
    guard.choose(params, False)
    assert not policy.comma_servers_allowed()
    guard.follow_setting(params)
    guard.choose(params, True, uses=policy.COMMA_USES)
    assert not policy.comma_servers_allowed(), "on again: also from the next start"

  def test_one_use_ends(self):
    """The others go on, and it takes a start to have it back."""
    params = Params()
    params.put_bool("WhiskersDriverMonitoring", True, block=True)
    guard.choose(params, True, uses=policy.COMMA_USES)
    guard.apply_setting(params)
    with mock.patch.object(guard, "stop_leftover_athenad") as stop:
      params.put_bool(policy.COMMA_ACCOUNT, False, block=True)
      guard.follow_setting(params)
      stop.assert_not_called()
      params.put_bool(policy.COMMA_REMOTE, False, block=True)
      guard.follow_setting(params)
      stop.assert_called_once()
    params.put_bool(policy.COMMA_REMOTE, True, block=True)
    assert policy.comma_uses_allowed() == {policy.COMMA_DRIVES, policy.COMMA_GPS} and guard.needs_restart(params)

  def test_connect_switches_modes(self):
    params = Params()
    params.put_bool("WhiskersCloud", True, block=True)
    params.put_bool("WhiskersDriverMonitoring", False, block=True)
    guard.connect(params)
    assert params.get_bool("WhiskersCommaServers") and not params.get_bool("WhiskersCloud")
    assert params.get_bool("WhiskersDriverMonitoring")
    assert all(params.get_bool(use) for use in ("WhiskersCommaDrives", "WhiskersCommaRemote", "WhiskersCommaAccount"))
    guard.disconnect(params)
    assert not params.get_bool("WhiskersCommaServers") and params.get_bool("WhiskersCloud")
    assert not params.get_bool("WhiskersDriverMonitoring")

  def test_not_without_driver_monitoring(self):
    """comma's policy, and there is no way around it."""
    params = Params()
    for key in params.all_keys():
      if params.get_type(key) == ParamKeyType.BOOL and key != b"WhiskersDriverMonitoring":
        params.put_bool(key, True, block=True)
    guard.apply_setting(params)
    assert not policy.comma_uses_chosen() and not policy.comma_servers_allowed()
    params.put_bool("WhiskersDriverMonitoring", True, block=True)
    guard.apply_setting(params)
    assert policy.comma_uses_allowed() == set(policy.COMMA_USES)

  def test_turning_driver_monitoring_off_ends_it(self):
    params = Params()
    params.put_bool("WhiskersDriverMonitoring", True, block=True)
    guard.choose(params, True, uses=policy.COMMA_USES)
    guard.apply_setting(params)
    params.put_bool("WhiskersDriverMonitoring", False, block=True)
    assert not policy.comma_servers_allowed()
    with mock.patch.object(guard, "stop_leftover_athenad") as stop:
      guard.follow_setting(params)
      stop.assert_called_once()
      guard.follow_setting(params)
      stop.assert_called_once()
    assert not policy.comma_uses_active()

  def test_no_drives_if_older_ones_cannot_be_protected(self):
    params = Params()
    params.put_bool("WhiskersDriverMonitoring", True, block=True)
    guard.choose(params, True, uses=policy.COMMA_USES)
    with mock.patch.object(NeverUpload, "step", return_value=False):
      guard.apply_setting(params)
    assert not policy.comma_allowed(policy.COMMA_DRIVES) and policy.comma_allowed(policy.COMMA_REMOTE)

  def test_only_our_branches_are_offered(self):
    assert [b for b in ("whiskerspilot", "whiskerspilot-test", "whiskerspilot2", "master", "release-tizi", "installer") if policy.own_branch(b)] == \
           ["whiskerspilot", "whiskerspilot-test"]


class TestRequests(OpenpilotTestCase):
  """Signing in, registering, connecting, uploading."""

  def setup_method(self):
    self.sent = []

    def send(session, request, **kwargs):
      self.sent.append(request.url)
      raise requests.ConnectionError("test")
    self.enterContext(mock.patch.object(requests.Session, "send", send))
    keys = Path(Paths.persist_root()) / "comma"
    keys.mkdir(parents=True)
    subprocess.check_call(["ssh-keygen", "-q", "-t", "rsa", "-m", "PEM", "-N", "", "-f", keys / "id_rsa"])

  def test_api(self):
    for call in (lambda: api_get("v1/me"), lambda: Api(DONGLE_ID).get("v1/me"), lambda: Api(DONGLE_ID).get_token()):
      with self.assertRaises(CommaServersOff):
        call()
    assert not self.sent
    with comma_servers():
      assert Api(DONGLE_ID).get_token()
      with self.assertRaises(requests.ConnectionError):
        api_get("v1/me")
    assert self.sent == ["https://api.commadotai.com/v1/me"]

  def test_registration(self):
    params = Params()
    with mock.patch.object(registration, "api_get") as request:
      assert registration.register() == registration.UNREGISTERED_DONGLE_ID
      assert params.get("DongleId") is None, "stock openpilot has to be able to register the device after a switch back"
      params.put("DongleId", DONGLE_ID, block=True)
      assert registration.register() == DONGLE_ID, "an ID from before still names the device's own logs"
      assert not registration.is_registered_device()
      request.assert_not_called()

  def test_services_end_at_once(self):
    Params().put("DongleId", DONGLE_ID, block=True)
    with mock.patch.object(athenad, "create_connection") as connect, mock.patch.object(manage_athenad, "Process") as process:
      athenad.main()
      manage_athenad.main()
      uploader.main()
      connect.assert_not_called()
      process.assert_not_called()

  def test_services_never_start(self):
    params = Params()
    params.put("DongleId", DONGLE_ID, block=True)
    CP = car.CarParams.new_message()

    def running(started):
      return {p.name for p in managed_processes.values() if p.enabled and p.should_run(started, params, CP)}
    for started in (False, True):
      assert not running(started) & {"manage_athenad", "uploader", "webrtcd", "stream_encoderd"}
    with comma_servers():
      assert {"manage_athenad", "uploader"} <= running(False)
    for use, own in ((policy.COMMA_DRIVES, {"uploader"}), (policy.COMMA_REMOTE, {"manage_athenad"}), (policy.COMMA_ACCOUNT, set()), (policy.COMMA_GPS, set())):
      with comma_servers(use):
        assert running(False) & {"manage_athenad", "uploader"} == own

  def test_gps_assistance(self):
    def starts_download():
      with mock.patch.object(pigeond, "TTYPigeon") as pigeon, mock.patch.object(pigeond, "init"), mock.patch.object(pigeond.threading, "Thread") as thread:
        pigeon.return_value.receive.return_value = b""
        pigeond.run_receiving(duration=0.01)
        return thread.called
    assert not starts_download()
    with comma_servers(policy.COMMA_GPS):
      assert starts_download()
    with comma_servers(policy.COMMA_DRIVES, policy.COMMA_REMOTE, policy.COMMA_ACCOUNT):
      assert not starts_download()
    Params().put("AssistNowToken", "from u-blox", block=True)
    assert starts_download(), "u-blox's own service still works"


class TestScreen(OpenpilotTestCase):
  def test_nothing_is_fetched(self):
    from openpilot.selfdrive.ui.lib.notifications import Notifications
    from openpilot.selfdrive.ui.lib.prime_state import PrimeState, PrimeType
    params = Params()
    params.put("DongleId", DONGLE_ID, block=True)
    params.put("PrimeType", int(PrimeType.UNPAIRED), block=True)
    params.put("Notifications", [{"id": "1", "dismissed": False}], block=True)

    def nothing() -> None:
      prime, notifications = PrimeState(), Notifications()
      prime.start()
      notifications.start()
      assert prime.get_type() == PrimeType.NONE and prime._thread is None
      assert not notifications.active and notifications._thread is None
      assert params.get("Offroad_Pairing") is None, "no reminder to pair the device"
    nothing()
    with comma_servers(policy.COMMA_DRIVES, policy.COMMA_REMOTE, policy.COMMA_GPS):
      nothing()
    with comma_servers(policy.COMMA_ACCOUNT):
      assert PrimeState().get_type() == PrimeType.UNPAIRED


class TestDriving(OpenpilotTestCase):
  def test_drives_without_registration(self):
    params = Params()
    params.put("HasAcceptedTerms", terms_version, block=True)
    params.put("DongleId", registration.UNREGISTERED_DONGLE_ID, block=True)
    assert goes_onroad()

  def test_with_comma_too(self):
    """Upstream doesn't. A device that comma doesn't know, or that has no connection, is not a reason to stand still."""
    params = Params()
    params.put("HasAcceptedTerms", terms_version, block=True)
    params.put("DongleId", registration.UNREGISTERED_DONGLE_ID, block=True)
    with comma_servers():
      assert goes_onroad()


class TestGuard(OpenpilotTestCase):
  """The backstop in every process the manager starts."""

  def setup_method(self):
    self.looked_up = []

    def lookup(host, *args, **kwargs):
      self.looked_up.append(host)
      raise socket.gaierror(socket.EAI_AGAIN, "test")
    self.enterContext(mock.patch.object(socket, "getaddrinfo", lookup))
    guard.block_comma_hosts()
    guard.block_comma_hosts()  # the manager's children inherit it and install it again

  def _connects(self, connect) -> bool:
    self.looked_up.clear()
    with self.assertRaises((OSError, websocket.WebSocketException)):
      connect()
    return bool(self.looked_up)

  def test_hosts(self):
    for host in COMMA:
      assert guard.blocked(host) and guard.blocked(host.upper() + ".") and guard.blocked(host.encode()), host
    for host in OTHERS:
      assert not guard.blocked(host), host
    assert not guard.blocked(None) and not guard.blocked("")

  def test_every_way_to_connect(self):
    async def open_connection(host):
      await asyncio.open_connection(host, 443)
    ways = (lambda host: socket.create_connection((host, 443)),
            lambda host: requests.get(f"https://{host}/", timeout=5),
            lambda host: urllib.request.urlopen(f"https://{host}/"),
            lambda host: websocket.create_connection(f"wss://{host}/"),
            lambda host: asyncio.run(open_connection(host)))
    for number, way in enumerate(ways):
      assert not self._connects(lambda way=way: way("athena.comma.ai")), number
      assert self._connects(lambda way=way: way("github.com")), number

  def test_operating_system_download_is_opt_in(self):
    assert self._connects(lambda: requests.get("https://commadist.azureedge.net/", timeout=5)) is False
    Params().put_bool("WhiskersOsDownload", True, block=True)
    assert self._connects(lambda: requests.get("https://commadist.azureedge.net/", timeout=5))
    assert not self._connects(lambda: requests.get("https://api.commadotai.com/", timeout=5)), "the option is for that one file server"

  def test_processes_have_it(self):
    from openpilot.system.manager import process
    with mock.patch.object(process, "block_comma_hosts") as block, mock.patch.object(process.importlib, "import_module") as module:
      block.side_effect = lambda: module.assert_not_called()
      process.launcher("openpilot.system.timed", "timed")
      block.assert_called_once()
    with mock.patch.object(manager, "block_comma_hosts") as block:
      manager.manager_init()
      block.assert_called_once()


  def test_does_not_outlive_a_test(self):
    class Test(OpenpilotTestCase):
      def test(self):
        guard.block_comma_hosts()
        assert hasattr(socket.getaddrinfo, "whiskers")
    with mock.patch.object(socket, "getaddrinfo", socket.create_connection):
      assert Test("test").run().wasSuccessful()
      assert not hasattr(socket.getaddrinfo, "whiskers")


class TestLeftoverConnection(OpenpilotTestCase):
  def test_stopped(self):
    """athenad outlives a restart of openpilot on purpose, so one started by stock openpilot could still run."""
    sleep = "import time; time.sleep(60)"
    ours = [subprocess.Popen([sys.executable, "-c", sleep, module]) for module in ("openpilot.system.athena.manage_athenad", "system.athena.manage_athenad")]
    other = subprocess.Popen([sys.executable, "-c", sleep, "notes on openpilot.system.athena.manage_athenad"])
    try:
      time.sleep(0.2)
      Params().put("AthenadPid", ours[0].pid, block=True)
      manager.manager_init()
      assert [p.wait(5) for p in ours] == [-9, -9]
      assert Params().get("AthenadPid") is None
      assert other.poll() is None, "stopped something else"
    finally:
      for p in (*ours, other):
        p.kill()
        p.wait()


class TestRecordings(OpenpilotTestCase):
  """Stock openpilot, installed on this device later, uploads whatever isn't marked."""

  def setup_method(self):
    self.drive = Path(Paths.log_root()) / "00000001--0123456789--0"
    self.boot = Path(Paths.log_root()) / "boot"
    self.logs = Path(Paths.swaglog_root())
    for folder in (self.drive, self.boot, self.logs):
      folder.mkdir(parents=True, exist_ok=True)
    self.files = [self.drive / "qlog.zst", self.drive / "rlog.zst", self.drive / "qcamera.ts", self.boot / "00000001--0123456789.zst"]
    for file in (*self.files, self.logs / "swaglog.1", self.logs / "swaglog.2"):
      file.write_bytes(b"test")

  def _stock_uploads(self) -> list[str]:
    xattr_cache._cached_attributes.clear()  # as after a restart
    with comma_servers():
      return [fn for _, _, fn in uploader.Uploader(DONGLE_ID, Paths.log_root()).list_upload_files(metered=False)]

  def test_marks(self):
    assert sorted(self._stock_uploads()) == sorted(map(str, self.files)), "control: stock openpilot would upload them"
    assert athenad.get_logs_to_send_sorted() == ["swaglog.1"], "control: and forward the logs, up to the current one"
    NeverUpload().step()
    assert not self._stock_uploads()
    assert not athenad.get_logs_to_send_sorted()
    assert FORWARDED == athenad.LOG_ATTR_VALUE_MAX_UNIX_TIME

  def test_later_files(self):
    never_upload = NeverUpload()
    for _ in range(4):
      never_upload.step()
    time.sleep(0.02)  # on the device seconds pass between scans; here all four fit in one tick of a file system's clock
    late = self.drive / "fcamera.hevc"
    late.write_bytes(b"test")
    new = Path(Paths.log_root()) / "00000001--0123456789--1"
    new.mkdir()
    (new / "qlog.zst").write_bytes(b"test")
    never_upload.step()
    assert not self._stock_uploads()
    # and a drive that was deleted in the meantime is no problem
    shutil.rmtree(self.drive)
    never_upload.step()

  def test_the_deleter_does_it(self):
    end = mock.Mock()
    end.is_set.side_effect = [False, True]
    with mock.patch.object(deleter, "deleter_step", return_value=(False, None)):
      deleter.deleter_thread(end)
    assert all(marked(str(file), uploader.UPLOAD_ATTR_VALUE) for file in self.files)


class TestWithComma(OpenpilotTestCase):
  """The setting is on, with driver monitoring. comma gets the drives that were driven that way, and no others."""
  BEFORE, ALLOWED, OTHER = "00000001--0123456789", "00000002--0123456789", "00000003--0123456789"

  def setup_method(self):
    self.params = Params()
    self._record(self.BEFORE)
    self.params.put_bool("WhiskersDriverMonitoring", True, block=True)
    guard.choose(self.params, True, uses=policy.COMMA_USES)
    guard.apply_setting(self.params)
    assert policy.comma_servers_allowed()
    self._record(self.ALLOWED)
    drive_records.allow_comma(self.ALLOWED)
    self._record(self.OTHER)
    xattr_cache._cached_attributes.clear()

  def _record(self, drive: str, lock: bool = False) -> Path:
    folder = Path(Paths.log_root()) / f"{drive}--0"
    folder.mkdir(parents=True)
    for name in ("qlog.zst", "rlog.zst", "qcamera.ts", "fcamera.hevc"):
      (folder / name).write_bytes(name.encode())
    if lock:
      (folder / "rlog.lock").touch()
    return folder

  def _uploads(self) -> set[str]:
    return {key.split("/")[0] for _, key, _ in uploader.Uploader(DONGLE_ID, Paths.log_root()).list_upload_files(metered=False)}

  def _never(self, drive: str) -> bool:
    return all(marked(str(file), uploader.UPLOAD_ATTR_VALUE) for file in (Path(Paths.log_root()) / f"{drive}--0").iterdir())

  def test_uploads(self):
    assert self._uploads() == {f"{self.ALLOWED}--0"}

  def test_marks(self):
    """What may not go there is marked, for a stock openpilot installed later. What is being recorded waits until that is known."""
    self._record("00000004--0123456789", lock=True)
    assert self._never(self.BEFORE), "already when it was turned on"
    NeverUpload().step()
    assert self._never(self.OTHER) and not self._never(self.ALLOWED) and not self._never("00000004--0123456789")

  def test_turned_off_and_on_again(self):
    guard.choose(self.params, False)
    guard.follow_setting(self.params)
    NeverUpload().step()
    assert self._never(self.ALLOWED)
    guard.choose(self.params, True, uses=policy.COMMA_USES)
    guard.apply_setting(self.params)
    xattr_cache._cached_attributes.clear()
    assert not self._uploads(), "what wasn't uploaded by then stays here"

  def test_turned_off_on_the_way(self):
    self.params.put("CurrentRoute", self.ALLOWED, block=True)
    self.params.put_bool("IsOffroad", False, block=True)
    guard.choose(self.params, False)
    guard.follow_setting(self.params)
    assert not drive_records.may_go_to_comma(f"{self.ALLOWED}--0")

  def test_turned_off_after_the_drive(self):
    self.params.put("CurrentRoute", self.ALLOWED, block=True)
    self.params.put_bool("IsOffroad", True, block=True)
    guard.choose(self.params, False)
    guard.follow_setting(self.params)
    assert drive_records.may_go_to_comma(f"{self.ALLOWED}--0"), "all of it was driven with comma"

  def test_only_uploads_turned_off(self):
    """Still connected, but no recording can be listed, cut or fetched, and what wasn't uploaded stays here for good."""
    (Path(Paths.log_root()) / "clips").mkdir()
    (Path(Paths.log_root()) / "clips" / "clip.mp4").touch()
    assert athenad.listDataDirectory()
    self.params.put_bool(policy.COMMA_DRIVES, False, block=True)
    guard.follow_setting(self.params)
    assert policy.comma_allowed(policy.COMMA_REMOTE) and not athenad.listDataDirectory()
    asked = [{"fn": f"{self.ALLOWED}--0/rlog.zst", "url": "https://example.com/x", "headers": {}, "allow_cellular": False}]
    assert athenad.uploadFilesToUrls(asked)["enqueued"] == 0
    with self.assertRaises(AssertionError):
      athenad.VideoClips().getClipChunk("clip.mp4", 0)
    NeverUpload().step()
    assert self._never(self.ALLOWED)

  def test_requests(self):
    """What comma's servers can see and ask for."""
    (Path(Paths.log_root()) / "clips").mkdir()
    (Path(Paths.log_root()) / "clips" / "clip.mp4").touch()
    (Path(Paths.log_root()) / "boot").mkdir(exist_ok=True)
    (Path(Paths.log_root()) / "boot" / "00000001--0123456789.zst").touch()
    listed = athenad.listDataDirectory()
    assert {name.split("/")[0] for name in listed} == {f"{self.ALLOWED}--0", "clips"}
    for name in (f"{self.OTHER}--0/rlog.zst", f"{self.ALLOWED}--0/../{self.OTHER}--0/rlog.zst", f"{self.BEFORE}--0/rlog.zst",
                 f"clips/../{self.OTHER}--0/rlog.zst", "../params/d/DongleId"):
      assert not athenad.on_offer(name), name
      assert athenad.uploadFilesToUrls([{"fn": name, "url": "https://example.com/x", "headers": {}, "allow_cellular": False}])["enqueued"] == 0, name
    with mock.patch.object(athenad, "upload_queue", athenad.queue.PriorityQueue()), mock.patch.object(athenad, "UploadQueueCache"):
      result = athenad.uploadFilesToUrls([{"fn": f"{self.ALLOWED}--0/rlog.zst", "url": "https://example.com/x", "headers": {}, "allow_cellular": False}])
      assert result["enqueued"] == 1

  def test_ledger(self):
    """The local record of what went there."""
    up = uploader.Uploader(DONGLE_ID, Paths.log_root())
    file = Path(Paths.log_root()) / f"{self.ALLOWED}--0" / "qlog.zst"
    with mock.patch.object(up, "do_upload", return_value=mock.Mock(status_code=200, request=mock.Mock(headers={"Content-Length": "8"}))):
      assert up.upload("qlog.zst", f"{self.ALLOWED}--0/qlog.zst", str(file), 1, False)
    comma_ledger.asked("uploadFileToUrl", [{"fn": "a", "url": "https://signed", "headers": {"x-ms-blob-type": "BlockBlob"}}])
    file_entry, request = comma_ledger.entries()
    assert file_entry["file"] == f"{self.ALLOWED}--0/qlog.zst" and file_entry["sha256"] == comma_ledger.digest(file)
    assert (file_entry["status"], file_entry["how"], file_entry["size"]) == (200, "automatic", file.stat().st_size)
    assert request["params"] == [{"fn": "a", "url": "...", "headers": "..."}]


class TestNoConnection(OpenpilotTestCase):
  def test_start_is_not_held_up(self):
    """Upstream waits for its server until it answers. Here comma is an extra."""
    keys = Path(Paths.persist_root()) / "comma"
    keys.mkdir(parents=True)
    subprocess.check_call(["ssh-keygen", "-q", "-t", "rsa", "-m", "PEM", "-N", "", "-f", keys / "id_rsa"])
    with comma_servers(), mock.patch.object(registration, "REGISTRATION_SECONDS", 1), \
         mock.patch.object(registration, "api_get", side_effect=requests.ConnectionError("test")) as request:
      started = time.monotonic()
      assert registration.register() == registration.UNREGISTERED_DONGLE_ID
      assert request.called and time.monotonic() - started < 10
      assert Params().get("DongleId") is None, "the next start tries again"


class TestUpdates(OpenpilotTestCase):
  """Updates come from GitHub. Only one that needs another operating system would need comma's file server."""

  def setup_method(self):
    self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
    self.origin, self.merged, final = self.root / "origin", self.root / "merged", self.root / "final"
    final.mkdir()
    self._git("init", "-q", "-b", "whiskerspilot", str(self.origin), cwd=self.root)
    self._commit("18.3")
    self._git("clone", "-q", str(self.origin), str(self.merged), cwd=self.root)
    hardware = mock.Mock()
    hardware.get_os_version.return_value = "18.3"
    hardware.get_device_type.return_value = "tizi"
    for name, value in (("OVERLAY_MERGED", str(self.merged)), ("FINALIZED", str(final)), ("AGNOS", True), ("HARDWARE", hardware)):
      self.enterContext(mock.patch.object(updated, name, value))
    self.real_agnos_update = updated.handle_agnos_update
    self.flash = self.enterContext(mock.patch.object(updated, "handle_agnos_update"))
    self.finalize = self.enterContext(mock.patch.object(updated, "finalize_update"))
    self.params = Params()
    self.params.put("UpdaterTargetBranch", "whiskerspilot", block=True)
    self.updater = updated.Updater()

  def _git(self, *command, cwd=None):
    subprocess.check_call(["git", "-c", "user.name=t", "-c", "user.email=t", "-c", "commit.gpgsign=false", *command], cwd=cwd or self.origin)

  def _commit(self, os_version: str) -> None:
    text = (Path(BASEDIR) / "launch_env.sh").read_text()
    text, found = re.subn(r'AGNOS_VERSION="[^"]+"', f'AGNOS_VERSION="{os_version}"', text)
    assert found == 1, "launch_env.sh changed, so updated.new_os_version() has to"
    (self.origin / "launch_env.sh").write_text(text)
    (self.origin / "number").write_text(str(time.monotonic()))
    self._git("add", ".")
    self._git("commit", "-q", "-m", "update")

  def _head(self, path: Path) -> str:
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=path, text=True)

  def test_same_operating_system(self):
    self._commit("18.3")
    self.updater.fetch_update()
    assert self._head(self.merged) == self._head(self.origin)
    self.finalize.assert_called_once()
    assert self.params.get("Offroad_WhiskersOsUpdate") is None

  def test_another_operating_system_waits_for_the_operator(self):
    before = self._head(self.merged)
    self._commit("20.8")
    self.updater.fetch_update()
    assert self._head(self.merged) == before
    self.flash.assert_not_called()
    self.finalize.assert_not_called()
    alert = self.params.get("Offroad_WhiskersOsUpdate")
    assert alert["extra"] == "20.8" and "%1" in alert["text"]

    self.params.put_bool("WhiskersOsDownload", True, block=True)
    self.updater.fetch_update()
    assert self._head(self.merged) == self._head(self.origin)
    self.flash.assert_called_once()
    self.finalize.assert_called_once()
    assert self.params.get("Offroad_WhiskersOsUpdate") is None

  def test_the_system_in_this_version_is_listed(self):
    """An upstream merge that names a newer AGNOS fails here: try it on the 3X before adding it to the list."""
    text = (Path(BASEDIR) / "launch_env.sh").read_text()
    assert re.search(r'AGNOS_VERSION="([^"]+)"', text)[1] in policy.TESTED_AGNOS

  def test_untested_operating_system_is_never_offered(self):
    before = self._head(self.merged)
    self._commit("21")
    for allowed in (False, True):
      self.params.put_bool("WhiskersOsDownload", allowed, block=True)
      self.updater.fetch_update()
      assert self._head(self.merged) == before
      self.flash.assert_not_called()
      self.finalize.assert_not_called()
      assert self.params.get("Offroad_WhiskersOsUntested")["extra"] == "21" and self.params.get("Offroad_WhiskersOsUpdate") is None

    self._commit("18.3")  # a later version that doesn't need it
    self.updater.fetch_update()
    assert self._head(self.merged) == self._head(self.origin)
    assert self.params.get("Offroad_WhiskersOsUntested") is None

  def test_a_version_that_would_brake_on_the_radars_reports(self):
    """From before the setting that ignores them, as 80384ce00. Without reports it is an ordinary update"""
    before = self._head(self.merged)
    self.params.put_bool("WhiskersIgnoreRadarPoints", True, block=True)
    keys = self.origin / "openpilot/common/params_keys.h"
    for text in (None, "WhiskersSomethingElse"):  # without the file at all, and without the setting
      if text is not None:
        keys.parent.mkdir(parents=True)
        keys.write_text(text)
      self._commit("18.3")
      self.updater.fetch_update()
      assert self._head(self.merged) == before
      self.finalize.assert_not_called()
      alert = self.params.get("Offroad_WhiskersRadarReports")
      assert alert["extra"] == "whiskerspilot" and "%1" in alert["text"]

    keys.write_text((Path(BASEDIR) / "openpilot/common/params_keys.h").read_text())
    self._commit("18.3")
    self.updater.fetch_update()
    assert self._head(self.merged) == self._head(self.origin)
    assert self.params.get("Offroad_WhiskersRadarReports") is None

    self.params.put_bool("WhiskersIgnoreRadarPoints", False, block=True)
    keys.write_text("")
    self._commit("18.3")
    self.updater.fetch_update()
    assert self._head(self.merged) == self._head(self.origin)

  def test_untested_operating_system_is_not_flashed(self):
    """The second lock, for a check of the new version that was passed by."""
    with mock.patch.object(updated, "run", return_value="21"), mock.patch("openpilot.common.hardware.comma.agnos.flash_agnos_update") as flash, \
         self.assertRaises(RuntimeError):
      self.real_agnos_update()
    flash.assert_not_called()

  def _update_loop(self) -> int:
    """One round of the real loop. Returns how many versions it staged for the next start."""
    self.finalize.reset_mock()
    waits = iter((None, SystemExit))  # it waits once before the first round, and after it

    def sleep(helper, t):
      if (end := next(waits)) is not None:
        raise end
    with mock.patch.object(updated, "init_overlay"), mock.patch.object(updated.WaitTimeHelper, "sleep", sleep), \
         mock.patch.object(updated, "LOCK_FILE", str(self.root / "lock")), mock.patch.object(updated, "STAGING_ROOT", str(self.root)), \
         mock.patch.object(updated, "BASEDIR", str(self.installed)), mock.patch.object(updated.os, "setpgrp"), \
         mock.patch.object(updated.signal, "signal"), self.assertRaises(SystemExit):
      updated.main()
    assert self.params.get("LastUpdateException") is None and self.params.get("UpdaterLastFetchTime") is not None
    return self.finalize.call_count

  def test_installed_version_is_not_staged_again(self):
    """It would come without its build, and the next start would build all of it again. Seen on the 3X."""
    self.installed = self.root / "installed"
    self._git("clone", "-q", str(self.origin), str(self.installed), cwd=self.root)
    assert self._update_loop() == 0
    assert not self.params.get_bool("UpdaterFetchAvailable") and self.params.get("UpdateFailedCount") == 0

    self._commit("18.3")
    assert self._update_loop() == 1
    assert self._head(self.merged) == self._head(self.origin)
    assert self._update_loop() == 1, "fetched but not installed yet, and a restarted updater has thrown the staged one away"

    self._git("branch", "whiskerspilot-test")
    self._git("fetch", "-q", cwd=self.installed)
    self._git("reset", "-q", "--hard", "origin/whiskerspilot", cwd=self.installed)
    assert self._update_loop() == 0
    self.params.put("UpdaterTargetBranch", "whiskerspilot-test", block=True)
    assert self._update_loop() == 1, "another branch, even with the same commit"

  def test_held_update_that_was_withdrawn(self):
    self.installed = self.root / "installed"
    self._git("clone", "-q", str(self.origin), str(self.installed), cwd=self.root)
    self._commit("20.8")
    self._update_loop()
    assert self.params.get("Offroad_WhiskersOsUpdate") is not None
    self._git("reset", "-q", "--hard", "HEAD~1")
    self._update_loop()
    assert self.params.get("Offroad_WhiskersOsUpdate") is None

  def test_branches(self):
    self._git("branch", "release-tizi")
    self._git("branch", "whiskerspilot-test")
    self.updater.check_for_update()
    self.updater.set_params(True, 0, None)
    assert self.params.get("UpdaterAvailableBranches") == "whiskerspilot,whiskerspilot-test"


class TestCommaCheck(unittest.TestCase):
  """The tool that lists a device's connections."""

  def _packet(self, transport: int, segment: bytes, protocol: int = comma_check.IPV4) -> str | None:
    header = b"\x45" + bytes(8) + bytes([transport]) + bytes(10) if protocol == comma_check.IPV4 else b"\x60" + bytes(5) + bytes([transport]) + bytes(33)
    return comma_check.server_name(protocol, header + segment)

  def test_dns(self):
    query = b"\x12\x34\x01\0\0\x01\0\0\0\0\0\0" + b"\x03API\x09commadotai\x03com\0\0\x01\0\x01".replace(b"\x09commadotai", b"\x0acommadotai")
    for protocol in (comma_check.IPV4, comma_check.IPV6):
      assert self._packet(comma_check.UDP, b"\x99\x99\0\x35\0\0\0\0" + query, protocol) == "api.commadotai.com"
      tcp = b"\x99\x99\0\x35" + bytes(8) + b"\x50" + bytes(7) + len(query).to_bytes(2, "big") + query
      assert self._packet(comma_check.TCP, tcp, protocol) == "api.commadotai.com"
    assert self._packet(comma_check.UDP, b"\x99\x99\0\x35\0\0\0\0" + query[:2] + b"\x81" + query[3:]) is None, "an answer"
    assert self._packet(comma_check.UDP, b"\x99\x99\x01\xbb\0\0\0\0" + query) is None, "another port"

  def test_tls(self):
    import ssl
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    connection = ssl.create_default_context().wrap_bio(incoming, outgoing, server_hostname="athena.comma.ai")
    with self.assertRaises(ssl.SSLWantReadError):
      connection.do_handshake()
    hello = outgoing.read()
    tcp = b"\x99\x99\x01\xbb" + bytes(8) + b"\x50" + bytes(7)
    assert self._packet(comma_check.TCP, tcp + hello) == "athena.comma.ai"
    for length in range(len(hello)):  # cut off anywhere it is unknown, not an error
      assert self._packet(comma_check.TCP, tcp + hello[:length]) in (None, "athena.comma.ai"[:max(0, length)]) or length > 60

  def test_names(self):
    assert all(comma_check.is_comma(host) for host in COMMA)
    assert not any(comma_check.is_comma(host) for host in OTHERS if "comma" not in host)


@unittest.skipUnless(os.geteuid() == 0 and shutil.which("unshare") and shutil.which("ip"), "needs root and Linux's network namespaces")
class TestWholeSystem(OpenpilotTestCase):
  def _run(self, *arguments) -> tuple[dict, str]:
    command = ["unshare", "--net", "--mount", sys.executable, os.path.join(BASEDIR, "openpilot/whiskers/tests/sealed_manager.py"), *arguments]
    run = subprocess.run(command, env=os.environ | {"PYTHONPATH": BASEDIR}, capture_output=True, text=True, timeout=150, cwd=BASEDIR)
    assert run.returncode == 0, run.stderr[-3000:]
    return json.loads(run.stdout.splitlines()[-1]), run.stdout + run.stderr

  def test_contacts_nobody_at_comma(self):
    result, output = self._run()
    assert result["servers"] == ["github.com"], "only the check's own lookup"
    assert {"ui", "hardwared", "deleter", "logmessaged"} <= set(result["processes"])
    assert not {"manage_athenad", "uploader"} & set(result["processes"])
    assert "blocked a connection" not in output, "something tried, and only the backstop stopped it"

  def test_turned_on(self):
    result, _ = self._run("comma")
    assert "api.commadotai.com" in result["servers"]
    assert "uploader" in result["processes"]


# Every file on the device that can use the network, and with whom. Anything new, for example from an upstream sync, has to be looked at.
NETWORK = {
  "lfs.py": "model files: Hugging Face, or the fork's own GitHub storage",
  "openpilot/common/api.py": "comma's API: refuses",
  "openpilot/common/esim/lpa.py": "the SIM carrier's server, when an eSIM profile is added or deleted",
  "openpilot/common/hardware/comma/agnos.py": "operating system images: only after an opt-in, or 'Install' on the update screen",
  "openpilot/common/hardware/comma/hardware.py": "no connection: the serial port's error type",
  "openpilot/common/logging_extra.py": "no connection: the computer's name",
  "openpilot/common/swaglog.cc": "no connection: the computer's name",
  "openpilot/common/swaglog.py": "no connection: the computer's name",
  "openpilot/selfdrive/navigation/geocode.py": "place search: Mapbox, Photon, Nominatim",
  "openpilot/selfdrive/navigation/mapbox_tiles.py": "map: Mapbox, where the offline map ends",
  "openpilot/selfdrive/navigation/providers.py": "directions: Mapbox, Valhalla",
  "openpilot/selfdrive/navigation/tiles.py": "map: Mapbox. comma's hosted map goes through api.py, which refuses",
  "openpilot/selfdrive/ui/lib/api_helpers.py": "comma's API: refuses",
  "openpilot/selfdrive/ui/lib/notifications.py": "comma's API: never starts",
  "openpilot/selfdrive/ui/lib/prime_state.py": "comma's API: never starts",
  "openpilot/selfdrive/ui/mici/layouts/settings/firehose.py": "comma's API: never created",
  "openpilot/selfdrive/ui/whiskers/esim_text.py": "no connection: the error types of lpa.py's",
  "openpilot/selfdrive/ui/widgets/ssh_key.py": "GitHub, when an SSH user name is entered",
  "openpilot/system/athena/athenad.py": "comma's remote access: never starts",
  "openpilot/system/athena/registration.py": "comma's API: returns before",
  "openpilot/system/loggerd/uploader.py": "comma's storage: never starts",
  "openpilot/system/logmessaged.py": "no connection: a socket on the device",
  "openpilot/system/ubloxd/pigeond.py": "GPS assistance: u-blox, with a token of your own",
  "openpilot/system/networkd.py": "does the Wi-Fi have internet: an empty page of Google's or Cloudflare's. Else only the local link and the device",
  "openpilot/system/ui/lib/wifi_manager.py": "no connection: talks to networkd over a socket on the device",
  "openpilot/system/ui/mici_setup.py": "the setup screen, before openpilot is installed",
  "openpilot/system/ui/tici_setup.py": "the setup screen, before openpilot is installed",
  "openpilot/system/webrtc/bridge.py": "live video: only started by comma's remote access",
  "openpilot/system/webrtc/helpers.py": "live video: only started by comma's remote access",
  "openpilot/system/webrtc/webrtcd.py": "live video: only started by comma's remote access",
  "openpilot/whiskers/appointments.py": "the calendar address entered on the phone page, if any",
  "openpilot/whiskers/cloud.py": "the operator's own WhiskersCloud: Tailscale addresses only, off by default",
  "openpilot/whiskers/comma_servers.py": "the backstop itself",
  "openpilot/whiskers/drive_guard.py": "no connection: tells systemd over a socket on the device that it is alive",
  "openpilot/whiskers/gps_aid.py": "satellite predictions from Qualcomm's own server, the ones the phone's chip maker gives everyone",
  "openpilot/whiskers/health.py": "no connection: the phone page's status codes",
  "openpilot/whiskers/navpreview.py": "no connection: the phone page's status codes",
  "openpilot/whiskers/navweb.py": "the phone page: serves the local network",
  "openpilot/whiskers/phone_settings.py": "no connection: the phone page's status codes",
  "openpilot/whiskers/roadinfo.py": "weather warnings and roadwork: the US weather service, the US transportation department's list and the states' own feeds",
  "openpilot/whiskers/share.py": "no connection of its own: asks the tailscale0 interface its address",
  "openpilot/whiskers/share_links.py": "a shared map link: Google, Apple, OpenStreetMap or Waze, when it has to be opened",
  "openpilot/whiskers/voice_model.py": "the speech recognizer: Vosk's and PyPI's download servers, when it is asked for, with known checksums",
}
USES_NETWORK = re.compile(r"""
  ^\s*(import|from)\ +(requests|urllib|http|websocket|websockets|aiohttp|aiortc|httpx|socket|smtplib|ftplib|openpilot\.common\.api)\b
  |^from\ openpilot\.common\ import\ .*\bapi\b|\b(curl|wget)\b|<sys/socket|<curl|<websocket""", re.MULTILINE | re.VERBOSE)
NOT_ON_THE_DEVICE = re.compile(r"/tests?/|^openpilot/common/test\.py$|^openpilot/tools/|^tools/|^scripts/|^docs/|^\.github/")


class TestNothingNew(unittest.TestCase):
  def test_network_users_are_known(self):
    files = subprocess.check_output(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=BASEDIR, text=True).splitlines()
    found = {f for f in files if f.endswith((".py", ".sh", ".cc", ".h", ".c")) and not NOT_ON_THE_DEVICE.search(f) and os.path.isfile(os.path.join(BASEDIR, f))
             and USES_NETWORK.search(Path(BASEDIR, f).read_text(errors="ignore"))}
    assert found == set(NETWORK), f"check whether these can reach comma, then update the list: {sorted(found ^ set(NETWORK))}"


if __name__ == "__main__":
  unittest.main()
