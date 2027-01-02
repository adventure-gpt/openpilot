"""The health page (whiskers/health.py): its lines, its API, and that the package leaves out what it says it leaves out."""
import base64
import datetime
import gzip
import io
import json
import os
import sqlite3
import struct
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import requests

from openpilot.cereal import messaging
from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.navigation.tile_sources import media_dir
from openpilot.whiskers import drive_records, health
from openpilot.whiskers.navweb import NavServer, get_token
from openpilot.whiskers.tests.test_dm_off import sonata_cp

VIN = "KMHL14JA5LA000000"
SECRETS = {
  "mapbox": "pk.eyJ1IjoicGxhbnRlZCJ9.PLANTEDsignature00", "cloud token": "PlantedCloudToken-0123456789abcdefghij", "cloud url": "http://cloud.planted.example:8443",
  "web token": "plantedWebToken1", "place": "17 Planted Home Lane", "coordinate": "40.123456", "vin": VIN, "wifi": "PlantedCoffeeWifi",
  "wifi password": "hunter2-planted", "address": "100.101.102.103", "email": "planted@example.org", "serial": "abc123planted",
  "unknown key": "Zx9PlantedKeyNobodyListed0123456789", "github": "planted-user",
}


def sm(missing: str = "", used: int = 30, status: str = "ok"):
  device = messaging.new_message("deviceState", valid=True)
  device.deviceState.memoryUsagePercent, device.deviceState.maxTempC = used, 55.
  device.deviceState.thermalStatus, device.deviceState.cpuUsagePercent = status, [10, 20]
  manager = messaging.new_message("managerState", valid=True)
  processes = manager.managerState.init("processes", 2)
  for i, name in enumerate(("ui", "modeld")):
    processes[i].name, processes[i].shouldBeRunning, processes[i].running = name, True, name != missing

  class State(dict):
    seen = {"deviceState": True, "managerState": True, "gpsLocation": False, "gpsLocationExternal": False}
    alive = seen
  return State(deviceState=device.deviceState.as_reader(), managerState=manager.managerState.as_reader())


def write_log(records: list[dict]) -> None:
  folder = Path(Paths.swaglog_root())
  folder.mkdir(parents=True, exist_ok=True)
  data = "".join(json.dumps(r) + "\n" for r in records)
  (folder / "swaglog.0000000001").write_text(data + '{"levelnum": 40, "msg": "cut off by the po')


def record(msg: str, daemon: str, level: int = 40, **extra) -> dict:
  return {"levelnum": level, "level": "ERROR", "msg": msg, "ctx": {"daemon": daemon}, "created": time.time(), "filename": "x.py", "lineno": 3, **extra}  # noqa: TID251


def write_map(path: Path, about: dict) -> None:
  """A PMTiles file with no tiles in it: a header, an empty directory and what it says about itself."""
  directory, metadata = gzip.compress(bytes([0])), gzip.compress(json.dumps(about).encode())
  after = 127 + len(directory)
  header = b"PMTiles\x03" + struct.pack("<8Q", 127, len(directory), after, len(metadata), after, 0, after, 0)
  header = header.ljust(97, b"\0") + bytes([2, 2, 1, 0, 15])
  path.write_bytes(header.ljust(127, b"\0") + directory + metadata)


def write_details(path: Path, made: str) -> None:
  path.unlink(missing_ok=True)
  db = sqlite3.connect(path)
  with db:
    db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    db.executemany("INSERT INTO meta VALUES (?, ?)", [("format", "1"), ("bounds", "0,0,1,1"), ("made", made)])
  db.close()


class TestLines(OpenpilotTestCase):
  def lines(self, state=None) -> dict[str, tuple[str, str]]:
    return {line["name"]: (line["state"], line["text"]) for line in health.lines(Params(), state or sm())}

  def test_a_new_device(self):
    lines = self.lines()
    assert len(lines) == 13 and all(state in ("green", "amber", "red") and text.endswith(".") for state, text in lines.values()), lines
    assert lines["Errors"][0] == lines["Processes"][0] == lines["Temperature"][0] == "green"
    assert "Never copied" in lines["Copies"][1] and lines["Map"][0] == lines["Limits and signs"][0] == "amber"

  def test_trouble(self):
    lines = self.lines(sm(missing="modeld", used=95, status="critical"))
    assert lines["Processes"] == ("red", "Not running: modeld.") and lines["Memory"][0] == lines["Temperature"][0] == "red"
    write_log([record("boom", "modeld")])
    assert self.lines()["Errors"][0] == "amber"

  def test_what_the_last_drive_left(self):
    params = Params()
    drive_records.write("00000001--aaaaaaaaaa", {"radarPoints": 14})
    (drive_records.folder() / "last_pc_copy").write_text(str(int(time.time()) - 7200))  # noqa: TID251
    params.put("WhiskersGpsAid", {"firstFixSeconds": 25, "fixAt": time.time() - 3600, "aided": True}, block=True)  # noqa: TID251
    lines = self.lines()
    assert "14 objects" in lines["Radar"][1] and lines["Copies"][0] == "green" and "2 hours ago" in lines["Copies"][1]
    assert "25 seconds" in lines["GPS"][1] and "orbit data" in lines["GPS"][1]

  def test_how_old_the_map_is(self):
    folder = media_dir()
    folder.mkdir(parents=True, exist_ok=True)
    today = datetime.datetime.now(datetime.UTC).date()
    for days, color in ((0, "green"), (180, "green"), (181, "amber"), (365, "amber"), (366, "red")):
      day = (today - datetime.timedelta(days)).isoformat()
      write_map(folder / "a.pmtiles", {"planetiler:osm:osmosisreplicationtime": f"{day}T04:00:00Z"})
      write_details(folder / "a.details.sqlite", day)
      lines = self.lines()
      for name in ("Map", "Limits and signs"):
        state, text = lines[name]
        assert state == color and str((today - datetime.timedelta(days)).year) in text, (days, name, state, text)
        assert ("Make a new one" in text) == (color != "green") and "a." + "pmtiles" not in text

    # a file that was only just copied, and says nothing about its age, isn't taken to be new
    write_map(folder / "a.pmtiles", {"planetiler:buildtime": f"{today.isoformat()}T04:00:00Z"})  # the tool's age, not the map's
    write_details(folder / "a.details.sqlite", "")
    lines = self.lines()
    assert all(lines[n][0] == "amber" and "doesn't say how old" in lines[n][1] for n in ("Map", "Limits and signs")), lines

    # of several details files the oldest
    write_details(folder / "a.details.sqlite", today.isoformat())
    write_details(folder / "b.details.sqlite", "2000-01-01")
    assert self.lines()["Limits and signs"][0] == "red"
    Params().put_bool("WhiskersMapInfo", False, block=True)
    assert self.lines()["Limits and signs"] == ("green", "Road details from the map are turned off.")

  def test_the_archive_on_the_computer(self):
    folder = drive_records.folder()
    folder.mkdir(parents=True, exist_ok=True)
    now = time.time()  # noqa: TID251
    (folder / "last_pc_copy").write_text(str(int(now)))
    (folder / "archive.json").write_text(json.dumps({"text": "71 of 2,000 GB free.", "problem": False, "at": now - 7200}))
    state, text = self.lines()["Copies"]
    assert state == "green" and text.endswith("The archive on your computer, 2 hours ago: 71 of 2,000 GB free."), text
    (folder / "archive.json").write_text(json.dumps({"text": "It is full.", "problem": True, "at": now}))
    state, text = self.lines()["Copies"]
    assert state == "amber" and text.endswith("The archive on your computer, just now: It is full."), text
    for nothing in ("{}", "[]", "{", '{"text": 5}', '{"text": "x", "problem": true, "at": null}'):
      (folder / "archive.json").write_text(nothing)
      assert "archive" not in self.lines()["Copies"][1] and self.lines()["Copies"][0] == "green"

  def test_bad_input_and_stale_messages(self):
    params = Params()
    Path(params.get_param_path("WhiskersGpsAid")).write_bytes(b"{")
    (Path(params.get_param_path("GitCommit"))).write_bytes(b"\xff")
    state = sm()
    state.seen = dict.fromkeys(state.seen, False)
    lines = {line["name"]: line["state"] for line in health.lines(params, state)}
    assert lines["Temperature"] == lines["Memory"] == lines["Processes"] == "amber"


class TestPackage(OpenpilotTestCase):
  def plant(self) -> Params:
    params = Params()
    params.put("MapboxToken", SECRETS["mapbox"], block=True)
    params.put("WhiskersCloudToken", SECRETS["cloud token"], block=True)
    params.put("WhiskersCloudUrl", SECRETS["cloud url"], block=True)
    params.put("NavWebToken", SECRETS["web token"], block=True)
    place = {"place_name": SECRETS["place"], "latitude": 40.123456, "longitude": -105.123456}
    for key, value in (("NavFavorites", {"home": place}), ("NavRecents", [place]), ("NavDestination", place)):
      params.put(key, value, block=True)
    params.put("HardwareSerial", SECRETS["serial"], block=True)
    params.put("GithubUsername", SECRETS["github"], block=True)
    params.put("NavTilesPath", f"/data/media/0/navigation/{SECRETS['place']}.pmtiles", block=True)
    CP = sonata_cp()
    CP.carVin = VIN
    params.put("CarParamsPersistent", CP.to_bytes(), block=True)
    params.put_bool("IsMetric", True, block=True)
    everything = " ".join(SECRETS.values())
    write_log([
      record(f"routing to {SECRETS['place']} failed", "navd", exc_info=f"Traceback\n  x\nRoutingError: no road to {SECRETS['place']}"),
      record(f"Turn right onto Planted Street near {SECRETS['coordinate']}", "ui"),
      record(f"connect ssid={SECRETS['wifi']} password={SECRETS['wifi password']} vin {VIN} from {SECRETS['address']} {SECRETS['email']}", "hardwared"),
      record(f"everything: {everything}", "modeld", exc_info=f"ValueError: {everything}"),
      record("fine", "modeld", level=20),
    ])
    drive_records.write("00000001--aaaaaaaaaa", {"drive": "00000001--aaaaaaaaaa", "state": {"commit": "a" * 40, "car": "HYUNDAI_SONATA"},
                                                  "marks": [{"detail": everything}], "radarPoints": 3, "notListed": SECRETS["place"]})
    return params

  def test_no_secrets(self):
    params = self.plant()
    wifi = Path(Paths.comma_home()) / "wifi"
    wifi.mkdir(parents=True)
    (wifi / "a.nmconnection").write_text(f"[wifi]\nssid={SECRETS['wifi']}\n[wifi-security]\npsk={SECRETS['wifi password']}\n")
    with patch.object(health, "WIFI_FILES", wifi):
      data, files = health.package(params, health.lines(params, sm()))
    with zipfile.ZipFile(io.BytesIO(data)) as z:
      assert sorted(z.namelist()) == sorted(f["name"] for f in files) == ["health.json", "problems.txt", "records.json", "settings.json", "versions.json"]
      contents = {name: z.read(name).decode() for name in z.namelist()}
    for name, content in contents.items():
      for what, secret in SECRETS.items():
        assert secret not in content, f"{what} is in {name}: {content}"
      assert "Planted" not in content.replace("<left out>", ""), name
    # and what it is for is still there
    assert "IsMetric" in contents["settings.json"] and "a" * 40 in contents["records.json"] and "HYUNDAI_SONATA" in contents["records.json"]
    assert "RoutingError" in contents["problems.txt"] and "connect" in contents["problems.txt"] and "fine" not in contents["problems.txt"]


class TestApi(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.params = Params()
    self.server = NavServer(('127.0.0.1', 0), self.params)
    threading.Thread(target=self.server.serve_forever, daemon=True).start()
    self.addCleanup(self.server.server_close)
    self.addCleanup(self.server.shutdown)
    self.url = f"http://127.0.0.1:{self.server.server_port}"
    self.headers = {'X-Nav-Token': get_token(self.params)}
    self.enterContext(patch.object(health, "live", lambda: sm()))

  def test_page_and_token(self):
    page = requests.get(self.url + "/health", timeout=5)
    assert page.status_code == 200 and "Health" in page.text and self.server.token not in page.text
    assert 'href="/health"' in requests.get(self.url, timeout=5).text
    assert requests.get(self.url + "/api/health", timeout=5).status_code == 401
    assert requests.post(self.url + "/api/health/package", json={"make": True}, timeout=5).status_code == 401
    assert len(requests.get(self.url + "/api/health", headers=self.headers, timeout=5).json()["lines"]) == 13
    made = requests.post(self.url + "/api/health/package", json={"make": True}, headers=self.headers, timeout=10).json()
    assert len(made["files"]) == 5 and made["leftOut"] and zipfile.is_zipfile(io.BytesIO(base64.b64decode(made["zip"])))

  def test_off(self):
    self.params.put_bool("WhiskersHealthPage", False, block=True)
    answer = requests.get(self.url + "/api/health", headers=self.headers, timeout=5)
    assert answer.status_code == 404 and "turned off" in answer.json()["error"]
    assert requests.post(self.url + "/api/health/package", json={"make": True}, headers=self.headers, timeout=5).status_code == 404


if __name__ == "__main__":
  os.environ.setdefault("CI", "1")
  unittest.main()
