#!/usr/bin/env python3
"""Render WhiskersPilot's 3X screens headlessly to PNGs, and check their layout. Also the UI smoke test (openpilot/whiskers/tests/test_ui.py).

  python openpilot/tools/whiskers/ui_shots.py out/              fails at the end if a text is clipped, covered or out of its box (layout_check.py)
  python openpilot/tools/whiskers/ui_shots.py out/ --report     only writes what it found to out/layout.txt
  python openpilot/tools/whiskers/ui_shots.py out/ --part road  one of PARTS alone, in this process
"""
import argparse
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("RAYLIB_BACKEND", "headless")
os.environ.update(BIG="1", OFFSCREEN="1", SCALE="1")

import numpy as np

from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix
import itertools


def use_metric(on: bool) -> None:
  """In the settings too: ui_state reads them again every few seconds."""
  from openpilot.selfdrive.ui.ui_state import ui_state
  Params().put_bool("IsMetric", on, block=True)
  ui_state.is_metric = on


def scroll_to(scroller, item, above: float = 60.0) -> None:
  """So that a row is near the top of its list, once it has been drawn."""
  scroller.scroll_panel.set_offset(min(0.0, scroller.scroll_panel.offset - (item.rect.y - scroller.rect.y) + above))


def calibration(status: str, percent: int) -> bytes:
  from openpilot.cereal import messaging
  msg = messaging.new_message('extrinsicsCalibration', valid=True)
  msg.extrinsicsCalibration.calStatus = status
  msg.extrinsicsCalibration.calPerc = percent
  msg.extrinsicsCalibration.rpyCalib = [0.0, 0.021, -0.012]
  return msg.to_bytes()


def check_research(params: Params, whiskers, shot) -> None:
  """The Research tab: its modes, and every way to and from comma's servers."""
  from openpilot.selfdrive.ui.whiskers.research import offer_restart
  from openpilot.selfdrive.ui.whiskers.settings import WhiskersTab
  from openpilot.system.ui.lib.application import gui_app
  from openpilot.system.ui.widgets import DialogResult
  from openpilot.system.ui.widgets.confirm_dialog import ConfirmDialog
  from openpilot.whiskers import comma_servers, drive_records, policy
  from openpilot.whiskers.research_modes import current
  research, driving = whiskers.tabs[WhiskersTab.RESEARCH], whiskers.tabs[WhiskersTab.DRIVING]

  def answer(yes: bool) -> None:
    dialog = gui_app.get_active_widget()
    assert isinstance(dialog, ConfirmDialog), "nobody asked"
    (dialog._confirm_button_callback if yes else dialog._cancel_button_callback)()

  def use(title: str) -> None:
    research._on_preset()
    dialog = gui_app.get_active_widget()
    dialog.selection = title
    dialog._set_result(DialogResult.CONFIRM)

  def settings() -> tuple[bool, bool]:
    return params.get_bool("WhiskersCommaServers"), params.get_bool("WhiskersDriverMonitoring")

  whiskers.set_tab(WhiskersTab.RESEARCH)
  shot("settings_research")
  for item in (research._preset, research._comma, research._shadow):
    item._set_description_visible(True)
  shot("settings_research_details")
  for item in (research._preset, research._comma, research._shadow):
    item._set_description_visible(False)
  research._on_preset()
  shot("research_modes")
  gui_app.pop_widget()

  research._on_comma(True)
  shot("research_comma")
  answer(False)
  assert settings() == (False, False) and not research._comma.action_item.get_state()
  params.put_bool("WhiskersCloud", True, block=True)
  research._on_comma(True)
  answer(True)
  assert settings() == (True, True) and not params.get_bool("WhiskersCloud"), "drives go to one place"
  assert policy.comma_uses_chosen(params) == {policy.COMMA_DRIVES, policy.COMMA_REMOTE, policy.COMMA_ACCOUNT}
  shot("settings_research_connected")
  for chosen in (policy.COMMA_DRIVES, policy.COMMA_REMOTE, policy.COMMA_ACCOUNT):
    research._on_use(chosen, False)
  assert not policy.comma_uses_chosen(params), "the main switch alone is for nothing"
  shot("settings_research_nothing")
  research._on_use(policy.COMMA_ACCOUNT, True)
  shot("settings_research_restart")
  for item in research._uses.values():
    item._set_description_visible(True)
  research._scroller.scroll_panel.set_offset(-500)
  shot("settings_research_uses")
  for item in research._uses.values():
    item._set_description_visible(False)
  research._scroller.scroll_panel.set_offset(0)
  offer_restart(params)
  shot("research_restart")
  answer(False)
  comma_servers.apply_setting(params)  # as after one
  research.show_event()
  assert policy.comma_uses_allowed(params) == {policy.COMMA_ACCOUNT} and not research._waiting
  shot("settings_research_comma")
  driving._on_dm(False)
  shot("research_monitoring_off")
  answer(False)
  assert settings() == (True, True)
  driving._on_dm(False)
  answer(True)
  assert settings() == (False, False) and not policy.comma_servers_allowed(params), "driver monitoring off, comma off"
  assert params.get_bool("WhiskersCloud"), "and the drives go to WhiskersCloud again"
  params.put_bool("WhiskersDriverMonitoring", True, block=True)  # already on, it asks something else
  research._on_comma(True)
  shot("research_comma_monitoring_on")
  answer(True)
  assert settings() == (True, True)
  research._on_comma(False)
  assert settings() == (False, False) and params.get_bool("WhiskersCloud"), "back to WhiskersCloud, without driver monitoring"
  params.remove(comma_servers.ACTIVE)  # as manager does

  use("Comma Connect")
  assert settings() == (True, True) and policy.comma_uses_chosen(params) == set(policy.COMMA_USES) and not params.get_bool("WhiskersCloud")
  answer(False)  # to the restart
  use("Factory AEB")
  assert settings() == (False, False) and current(params) == "aeb" and params.get_bool("WhiskersCloud")
  drive_records.write("00000001--0123456789", {"mode": {}, "missing": {"3": ["rlog.zst"]}})
  research.show_event()
  research._on_last()
  assert drive_records.kept() == {"00000001--0123456789"}
  shot("settings_research_drive")
  scroll_to(research._scroller, research._last)
  shot("settings_research_drive", 12)  # the switches have come to rest
  use("Everyday")
  drive_records.keep("00000001--0123456789", False)
  (drive_records.folder() / "00000001--0123456789.json").unlink()


def check_brake_test(params: Params, developer, shot) -> None:
  """The one-stop brake test's switch: what it needs, that it asks first, and that no other test mode is on with it."""
  from openpilot.selfdrive.ui.ui_state import ui_state
  from openpilot.system.ui.lib.application import gui_app
  from openpilot.system.ui.widgets.confirm_dialog import ConfirmDialog
  toggle = developer._brake_test_toggle
  others = {"JoystickDebugMode": developer._on_joystick_debug_mode, "LongitudinalManeuverMode": developer._on_long_maneuver_mode,
            "LateralManeuverMode": developer._on_lat_maneuver_mode}

  def usable() -> bool:
    developer._update_toggles()
    return toggle.action_item.enabled

  def shot_below(name: str) -> None:
    """Scrolled so that the end of the description shows: what is missing, or the last result."""
    developer._scroller.scroll_panel.set_offset(0)
    shot(name)  # the row gets its height when it is drawn
    bottom = developer._scroller.rect.y + developer._scroller.rect.height
    developer._scroller.scroll_panel.set_offset(min(0.0, bottom - (toggle.rect.y + toggle.rect.height) - 20))
    shot(name)
    developer._scroller.scroll_panel.set_offset(0)

  def answer(yes: bool) -> None:
    dialog = gui_app.get_active_widget()
    assert isinstance(dialog, ConfirmDialog), "nobody asked"
    (dialog._confirm_button_callback if yes else dialog._cancel_button_callback)()

  params.put_bool("AlphaLongitudinalEnabled", False, block=True)
  ui_state.update_params()
  assert not usable() and "Not available yet" in toggle.description
  params.put_bool("AlphaLongitudinalEnabled", True, block=True)
  params.put_bool("WhiskersStrongBraking", False, block=True)
  ui_state.update_params()
  assert not usable() and "Turn on Stronger Emergency Braking first" in toggle.description
  toggle._set_description_visible(True)
  shot_below("settings_brake_test_missing")
  params.put_bool("WhiskersStrongBraking", True, block=True)
  assert usable() and "Turn on Stronger" not in toggle.description
  with patch.object(ui_state, "CP", None), patch.object(ui_state, "update_params"):
    assert not usable() and "Not available yet" in toggle.description
  with patch.object(ui_state, "is_offroad", lambda: False):
    assert not usable(), "only while parked"

  assert usable()
  others["LongitudinalManeuverMode"](True)
  developer._on_brake_test(True)
  shot("brake_test_confirm")
  answer(False)
  assert not params.get_bool("WhiskersBrakeTest") and params.get_bool("LongitudinalManeuverMode") and not toggle.action_item.get_state()
  for key, turn in others.items():
    turn(True)
    developer._on_brake_test(True)
    answer(True)
    assert params.get_bool("WhiskersBrakeTest") and not any(params.get_bool(other) for other in others), key
    turn(True)
    assert params.get_bool(key) and not params.get_bool("WhiskersBrakeTest"), key
    turn(False)
  developer._on_brake_test(True)
  answer(True)
  params.put("WhiskersBrakeTestResult", {"asked": 6.0, "braked": 5.8, "stopped": True}, block=True)
  developer._update_toggles()
  assert toggle.action_item.get_state() and "the car braked at 5.8" in toggle.description and "Keep Stronger" in toggle.description
  shot_below("settings_brake_test")
  developer._on_brake_test(False)
  assert not params.get_bool("WhiskersBrakeTest")
  params.put("WhiskersBrakeTestResult", {"asked": "?"}, block=True)  # a damaged result is left out
  assert usable() and "Last test" not in toggle.description
  toggle._set_description_visible(False)


def example_trip(params: Params, folder: Path):
  """A made-up trip with everything a preview can say, over a small street grid: (the preview, the grid's map file)."""
  from openpilot.selfdrive.navigation import trip_preview
  from openpilot.selfdrive.navigation.route import METERS_PER_DEGREE
  from openpilot.tools.whiskers.small_map import write_map
  from openpilot.whiskers.roadinfo import Item

  def at(east: float, north: float) -> list[float]:
    return [-117.165 + east / (METERS_PER_DEGREE * np.cos(np.radians(32.73))), 32.73 + north / METERS_PER_DEGREE]

  def line(*corners) -> np.ndarray:
    return np.concatenate([np.linspace(at(*a), at(*b), 40) for a, b in itertools.pairwise(corners)])

  roads = [(line((x, -600), (x, 2600)), {"kind": "minor_road", "kind_detail": "residential"}) for x in range(-400, 3700, 400)]
  roads += [(line((-600, y), (3800, y)), {"kind": "minor_road", "kind_detail": "residential"}) for y in range(-400, 2500, 400)]
  roads += [(line((-600, 800), (3800, 800)), {"kind": "major_road", "kind_detail": "primary"})]
  map_file = folder / "grid.pmtiles"
  write_map(map_file, roads)

  fast, other = line((0, 0), (0, 800), (3200, 800), (3200, 2000)), line((0, 0), (1600, 0), (1600, 2000), (3200, 2000))
  first = trip_preview.Option("Your usual way", 8300.0, 840.0, "West University Avenue, 6th Avenue", True, False, fast, None,
                              tight_turns=[(800.0, tuple(at(0, 800))), (4000.0, tuple(at(3200, 800)))],
                              road=[Item("closure", "Road Closed", True, "Example DOT", "a", 2600.0, position=tuple(at(1800, 800)), road="University Ave"),
                                    Item("weather", "Dense Fog Advisory", True, "National Weather Service", "b", 0.0, position=tuple(at(0, 0))),
                                    Item("roadwork", "Roadwork", False, "Example DOT", "c", 5100.0, position=tuple(at(3200, 1600)), road="I-5"),
                                    Item("weather", "Wind Advisory", False, "National Weather Service", "d", 0.0),
                                    Item("roadwork", "Roadwork", False, "Example DOT", "e", 6500.0, road="Robinson Avenue")])
  second = trip_preview.Option("Fastest", 8900.0, 780.0, "Park Boulevard", False, False, other, [])  # [] as next to a usual way
  return trip_preview.Preview("Balboa Park Visitors Center and Gardens", [first, second], "ok", (38.0, "Light Rain and Patchy Fog")), map_file


def check_preview(params: Params, folder: Path, shot, out: Path) -> None:
  """The trip preview on the 3X: with problems, without, with the services off and when it fails. And the phone page's."""
  from openpilot.selfdrive.navigation import trip_preview
  from openpilot.selfdrive.navigation.tile_sources import open_tiles
  from openpilot.selfdrive.ui.whiskers.trip_preview import PreviewDialog
  from openpilot.system.ui.lib.application import gui_app
  trip, map_file = example_trip(params, folder)
  clear = trip_preview.Preview("Balboa Park", [trip_preview.Option("Fastest", 8900.0, 780.0, "Park Boulevard", False, False, trip.options[1].line, None)],
                               "ok", (64.0, "Sunny"))
  off = trip_preview.Preview("Balboa Park", clear.options, "off")

  def failing(*args):
    raise trip_preview.PreviewError("No route: no answer from the route server")

  def opened():
    params.put("NavTilesPath", str(map_file), block=True)
    return open_tiles(params)

  before = params.get("NavTilesPath")
  for name, preview_fn, metric in (("preview_problems", lambda *a: trip, False), ("preview_other_way", lambda *a: trip, False),
                                   ("preview_clear", lambda *a: clear, True), ("preview_off", lambda *a: off, False), ("preview_failed", failing, False)):
    use_metric(metric)
    dialog = PreviewDialog(params, preview_fn, opened)
    gui_app.push_widget(dialog)
    dialog.thread.join(10)
    time.sleep(0.5)  # the roads load on a thread of their own
    if name == "preview_other_way":
      dialog.select(1)
    shot(name)
    if name == "preview_other_way":
      dialog.use()
      assert params.get("NavDestination")["via"] == [], "the other way was chosen"
    else:
      gui_app.pop_widget()
  use_metric(False)
  params.put("NavTilesPath", before, block=True)
  check_phone_preview(params, trip, out)


def check_phone_preview(params: Params, trip, out: Path) -> None:
  """A picture of the phone page with the preview open, from a headless browser. CI's machines have one."""
  import shutil
  import subprocess
  import threading
  from openpilot.selfdrive.navigation import trip_preview
  from openpilot.whiskers.navweb import NavServer
  browser = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
  if browser is None:
    print("no browser: the phone page isn't pictured")
    return
  server = NavServer(("127.0.0.1", 0), params)
  threading.Thread(target=server.serve_forever, daemon=True).start()
  try:
    with patch.object(trip_preview, "preview", lambda *a, **kw: trip), tempfile.TemporaryDirectory() as profile:
      for name, height, scheme in (("phone_preview", 1900, []), ("phone_preview_dark", 1900, ["--force-dark-mode"])):
        url = f"http://127.0.0.1:{server.server_port}/?preview#{server.token}"
        subprocess.run([browser, "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars", f"--user-data-dir={profile}",
                        f"--window-size=430,{height}", "--virtual-time-budget=10000", "--timeout=15000", *scheme,
                        f"--screenshot={out.resolve() / f'{name}.png'}", url], check=True, timeout=90)
  finally:
    server.shutdown()
    server.server_close()


def check_road_notice(selfdrive, shot) -> None:
  """The notice that selfdrived sends about the road ahead, and the line in the navigation panel."""
  from openpilot.cereal import messaging
  from openpilot.selfdrive.ui.ui_state import ui_state
  from openpilot.whiskers.road_notices import RoadNotices
  pm = messaging.PubMaster(["navInstruction", "whiskersRoadConditions"])
  sm = messaging.SubMaster(["whiskersRoadConditions"])
  for name, notice, navigating in (("onroad_road_closed", ("closure", 3700.0, "Road Closed on West University Avenue", True), True),
                                   ("onroad_road_weather", ("weather", 0.0, "Winter Weather Advisory", True), True),
                                   ("onroad_roadwork_no_navigation", ("roadwork", 1500.0, "Roadwork on I-8", False), False)):
    for _ in range(3):
      instruction = messaging.new_message("navInstruction", valid=navigating)
      ni = instruction.navInstruction
      ni.maneuverType, ni.maneuverModifier, ni.maneuverPrimaryText = "turn", "right", "West University Avenue"
      ni.maneuverDistance, ni.distanceRemaining, ni.timeRemaining = 640.0, 5200.0, 610.0
      road = messaging.new_message("whiskersRoadConditions", valid=True)
      road.whiskersRoadConditions.notices = [{"kind": notice[0], "distance": notice[1], "title": notice[2], "severe": notice[3], "id": name}]
      pm.send("navInstruction", instruction)
      pm.send("whiskersRoadConditions", road)
      ui_state.update()
      sm.update(100)
    alert = RoadNotices().update(sm, messaging.new_message("carState").carState, True, "", False)
    assert alert is not None, name
    msg = messaging.new_message("selfdriveState", valid=True)
    ss = msg.selfdriveState
    ss.state, ss.enabled, ss.active = "enabled", True, True
    ss.alertText1, ss.alertText2, ss.alertSize, ss.alertStatus = alert.alert_text_1, alert.alert_text_2, alert.alert_size, alert.alert_status
    selfdrive.send("selfdriveState", msg)
    shot(name)  # the alert renderer makes a long text smaller rather than cutting it off


def check_features(params: Params, whiskers, shot) -> None:
  """Every switch from whiskers/features.py: it is in its tab, shows what is set, sets what it shows, and its texts fit."""
  from openpilot.selfdrive.ui.whiskers.settings import WhiskersTab
  from openpilot.whiskers.features import Place, of, value
  for place in Place:
    tab = whiskers.tabs[WhiskersTab[place.name]]
    whiskers.set_tab(WhiskersTab[place.name])
    items = tab._features.items
    assert list(items) == [feature.param for feature in of(place)]
    for feature in of(place):
      item, before = items[feature.param], value(params, feature.param)
      if feature.waits_for:
        assert not item.action_item.enabled and not item.action_item.get_state(), feature.param
        continue
      if feature.choices:
        assert feature.choices[item.action_item.selected_button][0] == before == feature.default, feature.param
        for index, (choice, _) in enumerate(feature.choices):
          item.action_item.callback(index)
          assert value(params, feature.param) == choice
      else:
        assert item.action_item.get_state() == before == feature.default, feature.param
        for state in (not before, before):
          item.action_item.toggle._callback(state)
          assert params.get_bool(feature.param) == state
      params.put(feature.param, before, block=True)
    tab._features.refresh()
    shot(f"features_{place}")  # the rows get their width when they are drawn, and the height of a description depends on it
    for item in items.values():
      item._set_description_visible(True)
    rows, top, bottom = list(items.values()), whiskers.rect.y + whiskers.HEADER_HEIGHT, whiskers.rect.y + whiskers.rect.height
    shot(f"features_{place}_0")  # for the heights
    scroll_to(tab._scroller, rows[0], 0)  # other rows can come before them
    seen: set[str] = set()
    for page in range(len(rows)):  # one screen after the other, with every description open
      shot(f"features_{place}_{page}")
      whole = {param for param, item in items.items() if top - 1 <= item.rect.y and item.rect.y + item.rect.height <= bottom + 1}
      seen |= whole
      if rows[-1].rect.y + rows[-1].rect.height <= bottom + 1:
        break
      following = next((item for param, item in items.items() if param not in seen), None)
      assert following is not None and whole, f"{place}: a row is higher than the screen"
      scroll_to(tab._scroller, following, 0)
    assert seen == set(items), f"{place}: never shown as a whole: {set(items) - seen}"
    for item in rows:
      item._set_description_visible(False)
    tab._scroller.scroll_panel.set_offset(0)


def check_esim(layout, shot, wait_for) -> None:
  """The eSIM page with a made-up SIM chip. What its buttons do is tested in openpilot/whiskers/tests/esim_page.py."""
  from openpilot.common.tests.test_qrcode import LPA, make
  from openpilot.selfdrive.ui.layouts.main import MainState
  from openpilot.selfdrive.ui.layouts.settings.settings import PanelType
  from openpilot.selfdrive.ui.whiskers.esim import EsimPanel
  from openpilot.system.ui.lib.application import gui_app
  from openpilot.system.ui.widgets.network import PanelType as NetworkPanel
  from openpilot.tools.whiskers.fake_esim import HOME, NEW, TRAVEL, WEBBING, FakeCamera, FakeSim, installed
  network = layout._layouts[MainState.SETTINGS]._panels[PanelType.NETWORK].instance

  def open_page(sim: FakeSim) -> EsimPanel:
    layout.open_settings(PanelType.NETWORK)
    network._set_current_panel(NetworkPanel.WIFI)
    network._esim_panel = EsimPanel()  # with a CellularManager that hasn't seen another chip
    network._set_current_panel(NetworkPanel.ESIM)
    wait_for("the SIM chip", lambda: network._esim_panel._manager.is_euicc is not None)
    return network._esim_panel

  with installed(FakeSim(WEBBING)) as sim:  # as a 3X comes
    open_page(sim)
    shot("esim_new_device")
  with installed(FakeSim(euicc=False)) as sim:
    open_page(sim)
    shot("esim_other_sim_card")
  with installed(FakeSim(WEBBING, HOME, TRAVEL, offers={LPA: NEW})) as sim:
    sim.switch_profile(HOME.iccid)
    page = open_page(sim)
    shot("esim")
    page._on_delete(page._manager.profiles[2])
    shot("esim_delete")
    gui_app.pop_widget()
    page._type_code()
    shot("esim_type")
    gui_app.pop_widget()

    camera, code = FakeCamera(), make(LPA, box=5)[1]
    page._on_scan()
    scan = gui_app.get_active_widget()
    shot("esim_scan_starting")
    scan._read("https://example.com")  # what it says about any other code
    scan._last_scan = time.monotonic() + 60  # only look, for the picture
    wait_for("the camera", lambda: camera.show(code) or scan._camera.frame is not None)
    shot("esim_scan_other_code")
    scan._message_until = 0.
    shot("esim_scan")
    scan._last_scan = 0.
    wait_for("the code", lambda: camera.show(code) or gui_app.get_active_widget() is not scan)
    shot("esim_install")
    sim.free.clear()
    gui_app.get_active_widget()._confirm_button_callback()
    shot("esim_installing")
    sim.free.set()
    wait_for("the installation", lambda: gui_app.get_active_widget() is not layout)
    shot("esim_installed")
    gui_app.get_active_widget()._cancel_button_callback()
    shot("esim_four")
    sim.error = RuntimeError("This eSIM profile is already installed on another device. Please use a new QR code.")
    page._add(LPA)
    wait_for("the error", lambda: gui_app.get_active_widget() is not layout)
    shot("esim_error")
    gui_app.pop_widget()
    layout._set_mode_for_state()


# each on its own, so that they can run at the same time
PARTS = ("home", "settings", "tests", "places", "start", "road", "screens", "states", "comma", "preview")


def main(out: Path, map_file: Path, part: str) -> list[str]:
  import raylib_nb as rl
  from opendbc.car.structs import car
  from openpilot.cereal import custom, messaging
  from openpilot.common.version import terms_version, training_version
  from openpilot.selfdrive.navigation import destinations
  from openpilot.selfdrive.navigation.geocode import GeocodeError, Place
  from openpilot.tools.whiskers import state_shots
  params = Params()
  for key in params.all_keys():  # as manager does
    if (default := params.get_default_value(key)) is not None:
      params.put(key, default, block=True)
  for key, value in (("HasAcceptedTerms", terms_version), ("CompletedTrainingVersion", training_version), ("DongleId", "UnregisteredDevice"),
                     ("UpdaterCurrentDescription", "1.0.1 / whiskerspilot / abc1234 / Dec 21")):
    params.put(key, value, block=True)
  params.put_bool("NavigationEnabled", True, block=True)
  if part == "comma":  # before the screens are made: they ask once
    state_shots.connect(params)

  from openpilot.selfdrive.selfdrived.alertmanager import set_offroad_alert
  from openpilot.selfdrive.selfdrived.events import Priority, brake_test_alert
  from openpilot.selfdrive.ui import UI_BORDER_SIZE
  from openpilot.selfdrive.ui.layouts import sidebar
  from openpilot.selfdrive.ui.layouts.home import HomeLayoutState
  from openpilot.selfdrive.ui.layouts.main import MainLayout, MainState
  from openpilot.selfdrive.ui.layouts.onboarding import OnboardingWindow
  from openpilot.selfdrive.ui.layouts.settings.settings import PanelType
  from openpilot.selfdrive.ui.onroad.alert_renderer import ALERT_FONT_BIG, ALERT_FONT_SMALL, ALERT_MARGIN, ALERT_PADDING
  from openpilot.selfdrive.ui.onroad.augmented_road_view import BORDER_COLORS, ENGAGED_LINE_WIDTH
  from openpilot.selfdrive.ui.ui_state import UIStatus, device, ui_state
  from openpilot.selfdrive.ui.whiskers.destination import PhoneDialog, ResultsDialog, open_search
  from openpilot.selfdrive.ui.whiskers import setup_card
  from openpilot.selfdrive.ui.whiskers.onroad import PANEL_FRACTION
  from openpilot.selfdrive.ui.whiskers.settings import WhiskersTab
  from openpilot.system.ui.lib.application import FontWeight, gui_app
  from openpilot.system.ui.lib.text_measure import measure_text_cached
  from openpilot.system.ui.spinner import Spinner
  from openpilot.system.ui.widgets.confirm_dialog import ConfirmDialog
  from openpilot.tools.whiskers import fake_drives, screen_shots
  from openpilot.tools.whiskers.car_info_shots import check_car_info
  from openpilot.tools.whiskers.layout_check import LayoutCheck
  from openpilot.whiskers import theme
  from openpilot.whiskers.setup_status import State, Step
  rl.set_config_flags(rl.ConfigFlags.FLAG_WINDOW_HIDDEN)
  gui_app.init_window("whiskers ui shots", fps=20)
  checker = LayoutCheck(gui_app.width, gui_app.height, out / "layout.txt")
  checker.install()  # every shot() is also a check of its layout
  layout = MainLayout()
  home, drives = layout._home_layout, layout._drives_layout
  settings = layout._layouts[MainState.SETTINGS]
  whiskers = settings._panels[PanelType.WHISKERS].instance
  pm, selfdrive = messaging.PubMaster(["deviceState", "pandaStates"]), messaging.PubMaster(["selfdriveState"])
  now = SimpleNamespace(panda="tres", harness="notConnected", started=False, network="wifi", strength="good", metered=False, hot=False, ping=None)
  device.set_override_interactive_timeout(99999)
  device.set_override_interactive_timeout = lambda timeout: None  # the eSIM page and the player start the 30 seconds again, which end in a later step
  frames = gui_app.render()

  def shot(name: str, count: int = 4, each=None, save: bool = True):
    for _ in range(count):
      if each is not None:
        each()  # before each frame
      device_state, panda_states = messaging.new_message("deviceState", valid=True), messaging.new_message("pandaStates", 1, valid=True)
      ds = device_state.deviceState
      ds.networkType, ds.networkStrength, ds.networkMetered = now.network, now.strength, now.metered
      ds.thermalStatus = "overheated" if now.hot else "ok"
      ds.lastAthenaPingTime = 0 if now.ping is None else int((time.monotonic() - now.ping) * 1e9)  # seconds ago
      ds.started = panda_states.pandaStates[0].ignitionLine = now.started
      pm.send("deviceState", device_state)
      if now.panda:  # without one, pandad sends nothing
        panda_states.pandaStates[0].pandaType, panda_states.pandaStates[0].harnessStatus = now.panda, now.harness
        pm.send("pandaStates", panda_states)
      next(frames)
      ui_state.update()
    from PIL import Image
    checker.check(name)
    screen = np.asarray(rl.cpu.screen())[::-1, :, :3]
    if save:
      assert screen.std() > 5, f"{name} is blank"
      Image.fromarray(screen).save(out / f"{name}.png", compress_level=1)
    return screen

  def drive_off():
    """The car is switched on and pulls away. Until it does, the driving screen asks where to go: those pictures are part_start's."""
    now.started, car_pm = True, messaging.PubMaster(["carState"])

    def roll(speed: float) -> None:
      msg = messaging.new_message("carState", valid=True)
      msg.carState.vEgo, msg.carState.gearShifter = speed, "drive"
      car_pm.send("carState", msg)
    shot("pulling_away", 8, lambda: roll(6.0), False)
    shot("at_a_light", 2, lambda: roll(0.0), False)
    assert layout._drive_start.driving, "the car pulled away, and the screen still asks where to go"

  def wait_for(what: str, condition):
    deadline = time.monotonic() + 20
    while not condition():
      assert time.monotonic() < deadline, f"still waiting for {what}"
      next(frames)
      ui_state.update()
      time.sleep(0.01)

  def check_metrics(*expected: str):
    """What the sidebar says, from top to bottom, and that it fits: between the network's name and the home or flag button, and in its frames."""
    metrics = layout._sidebar._metrics
    assert tuple(f"{m.label} {m.value}" for m in metrics) == expected, metrics
    top, bottom = sidebar.METRICS_Y, sidebar.METRICS_Y + len(metrics) * (sidebar.METRIC_HEIGHT + sidebar.METRIC_GAP) - sidebar.METRIC_GAP
    network = measure_text_cached(layout._sidebar._font_regular, "Wi-Fi", sidebar.FONT_SIZE)
    assert top - (247 + network.y) >= 20 and sidebar.HOME_BTN.y - bottom >= 20 and sidebar.METRIC_GAP >= 20, "the sidebar is cramped"
    for text in " ".join(expected).split():
      size = measure_text_cached(layout._sidebar._font_bold, text, sidebar.FONT_SIZE)
      assert size.x <= sidebar.METRIC_WIDTH - 22 - 20 and 2 * size.y <= sidebar.METRIC_HEIGHT - 20, f"{text} doesn't fit in its frame"

  def check_border(name: str, state: str, camera_width: int):
    """The border around the camera says who drives, and it goes around the camera only when the navigation is beside it."""
    msg = messaging.new_message("selfdriveState", valid=True)
    msg.selfdriveState.state, msg.selfdriveState.enabled = state, state != "disabled"
    selfdrive.send("selfdriveState", msg)
    screen = shot(name).astype(int)
    height, camera = gui_app.height, layout._layouts[MainState.ONROAD]._content_rect
    assert abs(camera.x + camera.width + UI_BORDER_SIZE - camera_width) <= 1, f"{name}: {camera.width}"
    inside, outside = UI_BORDER_SIZE - ENGAGED_LINE_WIDTH // 2, 5  # on the engaged line, and where only the other states have color
    if state == "enabled":
      left, right = (np.array([c.r, c.g, c.b]) for c in theme.ENGAGED_LINE)
      expected = {"left": left, "top": (left + right) / 2, "right": right, "bottom": (left + right) / 2}
      edge = np.zeros(3)
    else:
      c = BORDER_COLORS[UIStatus.OVERRIDE if state == "overriding" else UIStatus.DISENGAGED]
      expected = dict.fromkeys(("left", "top", "right", "bottom"), edge := np.array([c.r, c.g, c.b]))
    for distance, colors in ((inside, expected), (outside, dict.fromkeys(expected, edge))):
      points = {"left": (height // 2, distance), "top": (distance, camera_width // 2), "right": (height // 2, camera_width - 1 - distance),
                "bottom": (height - 1 - distance, camera_width // 2)}
      for side, point in points.items():
        assert np.abs(screen[point] - colors[side]).max() <= 6, f"{name}: {screen[point]} instead of {colors[side]} at the {side}, {distance} px in"

  def check_voice_answer():
    """The answer to a voice command, beside the map and on the whole screen."""
    from openpilot.whiskers.voiced import speech_message
    speech = messaging.PubMaster(["whiskersSpeech"])
    selfdrive.send("selfdriveState", messaging.new_message("selfdriveState", valid=True))  # an alert would cover it
    params.put_bool("WhiskersVoiceCommands", True, block=True)
    for i, (name, clips) in enumerate((("navigation", ["heard", "n_1", "n_2", "miles", "to_go", "about", "n_20", "n_5", "minutes"]),
                                       ("wide", ["heard", "going_home"]))):
      if name == "wide":
        destinations.clear_destination(params)
        ui_state.update_params()
      shot(f"onroad_voice_{name}", 30)  # the overlays read their settings once a second
      speech.send("whiskersSpeech", speech_message(i + 1, clips))
      shot(f"onroad_voice_{name}", 4)
    params.put_bool("WhiskersVoiceCommands", False, block=True)
    destinations.set_destination(params, destinations.make_place(32.7317, -117.1465, "Balboa Park", "San Diego"))
    ui_state.update_params()

  def check_tight_turn():
    """The warning that selfdrived sends, and the note next to the maneuver, with everything that can be around them."""
    from openpilot.selfdrive.ui.onroad import alert_renderer
    from openpilot.whiskers.tight_turn import ALERT_TYPE, TightTurnWarning
    nav = messaging.PubMaster(["navInstruction", "whiskersNavState", "carState"])
    sm = messaging.SubMaster(["whiskersNavState"])
    camera = layout._layouts[MainState.ONROAD]._content_rect
    room = camera.width - 2 * (alert_renderer.ALERT_MARGIN + alert_renderer.ALERT_PADDING)
    distance = 185.0
    for name, lanes, metric in (("onroad_tight_turn", 0, False), ("onroad_tight_turn_lanes", 4, True), ("onroad_no_tight_turn", 4, False)):
      for _ in range(3):  # a reader misses what was sent before it noticed the new publisher
        instruction = messaging.new_message("navInstruction", valid=True)
        ni = instruction.navInstruction
        ni.maneuverType, ni.maneuverModifier, ni.maneuverPrimaryText, ni.maneuverSecondaryText = "turn", "right", "West University Avenue", "toward Downtown"
        ni.maneuverDistance, ni.distanceRemaining, ni.timeRemaining = distance, 5200., 610.
        for lane in ni.init("lanes", lanes):
          lane.directions, lane.active, lane.activeDirection = ["right"], True, "right"
        state = messaging.new_message("whiskersNavState", valid=True)
        state.whiskersNavState = {"steeringAngleLimit": 90., "turns": [{"start": distance - 11, "end": distance + 11, "radius": 11.5, "heading": 90.,
                                                                        "steeringAngle": 213., "tight": name != "onroad_no_tight_turn"}]}
        nav.send("navInstruction", instruction)
        nav.send("whiskersNavState", state)
        nav.send("carState", messaging.new_message("carState", valid=True))
        ui_state.update()
        sm.update(100)
      warning = TightTurnWarning()
      alert = warning.update(sm, messaging.new_message("carState", valid=True).carState, True, "", metric)
      assert (alert is None) == (name == "onroad_no_tight_turn")
      msg = messaging.new_message("selfdriveState", valid=True)
      ss = msg.selfdriveState
      ss.state, ss.enabled, ss.active = "enabled", True, True
      if alert is not None:
        assert alert.alert_type == ALERT_TYPE
        ss.alertText1, ss.alertText2, ss.alertSize, ss.alertStatus = alert.alert_text_1, alert.alert_text_2, alert.alert_size, alert.alert_status
        for text, font, size in ((alert.alert_text_1, FontWeight.BOLD, alert_renderer.ALERT_FONT_BIG),
                                 (alert.alert_text_2, FontWeight.NORMAL, alert_renderer.ALERT_FONT_SMALL)):
          assert measure_text_cached(gui_app.font(font), text, size).x <= room, f"cut off beside the navigation: {text}"
      selfdrive.send("selfdriveState", msg)
      use_metric(metric)
      shot(name)
      panel = layout._layouts[MainState.ONROAD].navigation
      assert panel.routing and bool(panel._turn_note()) == (alert is not None), name
    use_metric(False)

  def check_attention(suffix: str):
    """"Are You There?", the stop when nobody answers and the two chimes at a stop, as selfdrived sends them."""
    from openpilot.whiskers import attention, departures, steering_only, tight_turn, trip_goes_on, turn_taken
    alerts = {"ask": attention.ASK, "again": attention.ASK_AGAIN, "unanswered": attention.UNANSWERED, "stopping": attention.STOPPING,
              "stopped": attention.STOPPED, "held": attention.HELD, "green_light": departures.GREEN, "car_left": departures.LEFT,
              "turn_taken": turn_taken.TurnTaken().heard, "press_gas": tight_turn.press_gas(1)}
    for button in (True, False):
      trip = trip_goes_on.TripGoesOn()
      trip.goes_on, trip.button = True, button
      alerts[f"trip_goes_on_{'button' if button else 'settings'}"] = trip.update(None, None, False, "", False)
    for (text, _), alert in steering_only.SteeringOnly().alerts.items():
      alerts["steering_only" if text == steering_only.STEERING else "speed_control_off"] = alert
    for name, alert in alerts.items():
      msg = messaging.new_message("selfdriveState", valid=True)
      ss = msg.selfdriveState
      ss.state, ss.enabled, ss.active = "enabled", True, True
      ss.alertText1, ss.alertText2, ss.alertSize, ss.alertStatus = alert.alert_text_1, alert.alert_text_2, alert.alert_size, alert.alert_status
      selfdrive.send("selfdriveState", msg)
      shot(f"attention_{name}{suffix}")
    selfdrive.send("selfdriveState", messaging.new_message("selfdriveState", valid=True))

  def check_signal_pause(name: str, camera_width: int, paused: bool):
    """The turn signal has paused the steering: a gray outline and a badge, and neither when controlsd steers."""
    car_pm = messaging.PubMaster(["carState", "carControl"])
    params.put("WhiskersSignalPause", 25, block=True)
    for _ in range(25):  # the overlays look at the settings once a second
      state = messaging.new_message("selfdriveState", valid=True)
      state.selfdriveState.state, state.selfdriveState.enabled, state.selfdriveState.active = "enabled", True, True
      selfdrive.send("selfdriveState", state)
      cs = messaging.new_message("carState", valid=True)
      cs.carState.leftBlinker, cs.carState.vEgo = True, 6.0
      car_pm.send("carState", cs)
      cc = messaging.new_message("carControl", valid=True)
      cc.carControl.enabled, cc.carControl.latActive = True, not paused
      car_pm.send("carControl", cc)
      screen = shot(name, 1).astype(int)
    camera = layout._layouts[MainState.ONROAD]._content_rect
    assert abs(camera.x + camera.width + UI_BORDER_SIZE - camera_width) <= 1, f"{name}: {camera.width}"
    assert layout._layouts[MainState.ONROAD].overlays.signal_pause.paused == paused, name
    gray = BORDER_COLORS[UIStatus.OVERRIDE]
    edge = screen[gui_app.height // 2, UI_BORDER_SIZE - ENGAGED_LINE_WIDTH // 2]
    assert (np.abs(edge - np.array([gray.r, gray.g, gray.b])).max() <= 6) == paused, f"{name}: {edge}"
    params.remove("WhiskersSignalPause")

  def check_speed_test(suffix: str):
    """The question before the speed test, while the car stands, before and after the tap."""
    from openpilot.system.ui.lib.application import MousePos
    car_pm = messaging.PubMaster(["carState"])
    for param in ("WhiskersSpasSpeedOne", "WhiskersSpasSpeedAsks"):
      params.put_bool(param, True, block=True)
    view = layout._layouts[MainState.ONROAD]

    def stand() -> None:
      calm = messaging.new_message("selfdriveState", valid=True)  # without news from it, the screen says that the system doesn't respond
      selfdrive.send("selfdriveState", calm)
      msg = messaging.new_message("carState", valid=True)
      msg.carState.standstill = True
      car_pm.send("carState", msg)
    for name, yes in (("onroad_speed_test", True), ("onroad_speed_test_on", False)):
      shot(f"{name}{suffix}", 25, stand)  # the overlays look at the settings once a second
      box = view.overlays.speed_test.shown
      assert box is not None, f"{name}{suffix}: the question isn't there"
      view._handle_mouse_press(MousePos(box.x + box.width / 2, box.y + box.height / 2))
      assert params.get_bool("WhiskersSpasSpeedToday") == yes, f"{name}{suffix}: the tap didn't count"
    for param in ("WhiskersSpasSpeedOne", "WhiskersSpasSpeedAsks", "WhiskersSpasSpeedToday"):
      params.remove(param)

  def check_stop_ahead(suffix: str, kinds: tuple[str, ...] = ("stopSign", "signal"), metric: bool = False, warn: bool = False):
    """The next stop on the map at the right edge, and the warning for a stop sign with it."""
    road = messaging.PubMaster(["whiskersMapInfo", "carState"])
    use_metric(metric)
    for kind in kinds:
      msg = messaging.new_message("selfdriveState", valid=True)
      ss = msg.selfdriveState
      ss.state, ss.enabled, ss.active = "enabled", True, True
      if warn:
        ss.alertText1, ss.alertText2, ss.alertSize, ss.alertStatus = "Stop Sign Ahead", "In 200 ft", "mid", "userPrompt"
      selfdrive.send("selfdriveState", msg)
      for _ in range(8):  # also for the overlays to read their settings, and for a reader that joined late
        info = messaging.new_message("whiskersMapInfo", valid=True)
        info.whiskersMapInfo.stops = [{"distance": 64., "kind": kind, "facesUs": True}]
        road.send("whiskersMapInfo", info)
        road.send("carState", messaging.new_message("carState", valid=True))
        next(frames)
        ui_state.update()
      info = messaging.new_message("whiskersMapInfo", valid=True)
      info.whiskersMapInfo.stops = [{"distance": 64., "kind": kind, "facesUs": True}]
      road.send("whiskersMapInfo", info)
      name = f"onroad_{kind}_ahead{suffix}"
      plain = shot(name, 2).copy()
      camera = layout._layouts[MainState.ONROAD]._content_rect
      x, y = int(camera.x + camera.width - 60 - 100), int(camera.y + 273 + 20)
      assert warn or np.abs(plain[y:y + 124, x - 62:x + 62].astype(int) - plain[y:y + 124, x - 62:x + 62].mean((0, 1))).max() > 60, f"{name}: no symbol"
    empty = messaging.new_message("whiskersMapInfo", valid=True)
    road.send("whiskersMapInfo", empty)
    use_metric(False)

  def check_known_road(suffix: str = "", metric: bool = False):
    """The sign on a road that the car remembers, below the next stop."""
    road = messaging.PubMaster(["whiskersMapInfo", "whiskersRoadMemory", "carState"])
    use_metric(metric)
    seen = {"passes": 6, "times": 6, "days": 5, "learned": True}
    for name, ahead in (("curve", {"curves": [{"start": 90., "tight": 120., "end": 260., "radius": 80., "heading": 70., "speed": 12.5, "seen": seen}]}),
                        ("rough", {"spots": [{"start": 90., "end": 110., "kind": "rough", "seen": seen, "size": 5.}]}), ("nothing", {}), ("alert", {})):
      for _ in range(9):
        state = messaging.new_message("selfdriveState", valid=True)
        if name == "alert":
          state.selfdriveState.alertText1, state.selfdriveState.alertSize, state.selfdriveState.alertStatus = "Stop Sign Ahead", "mid", "userPrompt"
        selfdrive.send("selfdriveState", state)
        info = messaging.new_message("whiskersMapInfo", valid=True)
        info.whiskersMapInfo.usualStops = [{"distance": 180., "kind": "stopSign", "facesUs": True, "basis": "learned"}]
        road.send("whiskersMapInfo", info)
        cs = messaging.new_message("carState", valid=True)
        cs.carState.vEgo = 18.0
        road.send("carState", cs)
        msg = messaging.new_message("whiskersRoadMemory", valid=True)
        msg.whiskersRoadMemory.here = seen
        for field, value in ahead.items():
          setattr(msg.whiskersRoadMemory, field, value)
        road.send("whiskersRoadMemory", msg)
        next(frames)
        ui_state.update()
      picture = shot(f"onroad_known_road_{name}{suffix}", 2)
      camera = layout._layouts[MainState.ONROAD]._content_rect
      x, y = int(camera.x + camera.width - 60 - 320), int(camera.y + 489)
      place = picture[y + 12:y + 62, x + 10:x + 310].astype(int)
      assert (np.abs(place - place.mean((0, 1))).max() > 60) == (name != "alert"), f"{name}: the sign"
    selfdrive.send("selfdriveState", messaging.new_message("selfdriveState", valid=True))
    road.send("whiskersRoadMemory", messaging.new_message("whiskersRoadMemory", valid=False))
    road.send("whiskersMapInfo", messaging.new_message("whiskersMapInfo", valid=True))
    use_metric(False)

  def check_last_drive():
    """The card about the last drive: the summary, the mark for a blind comparison, and its result."""
    from openpilot.whiskers import blind_test, drive_summary
    card = home._drive_card
    summary = {"format": 1, "seconds": 2280, "meters": 30400, "engagedSeconds": 1900, "engagedMeters": 24600, "stops": 7, "minTimeGap": 1.2,
               "takeovers": {"brake": 3, "steering": 2, "gas": 0, "alert": 1}, "hardBraking": {"openpilot": 1, "driver": 2},
               "warnings": {"fcw": 1, "steerSaturated": 3}, "notes": 2, "momentsKept": 4}
    params.put(drive_summary.PARAM, summary, block=True)
    shot_home("home_last_drive")
    assert card.shown and card._lines and not card._ask
    params.put("WhiskersBlindTest", "stops", block=True)
    params.put(drive_summary.PARAM, summary | {"blind": "stops", "blindId": "shot"}, block=True)
    params.put(blind_test.STATE, {"pending": {"id": "shot", "kind": "stops", "value": True},
                                  "results": {"stops": [[i % 2 == 0, i % 3 > 0] for i in range(9)]}}, block=True)
    shot_home("home_last_drive_rating")
    assert card._ask == "stops"
    card._rate(True)
    shot("home_last_drive_result")
    assert card._thanks and not card._ask and len(blind_test.ratings(params, "stops")) == 10
    card._on_done()
    shot_home("home_last_drive_done")
    assert not card.shown and drive_summary.read(params)["dismissed"]
    params.remove("WhiskersBlindTest")
    params.remove(blind_test.STATE)
    params.remove(drive_summary.PARAM)

  def check_listening():
    """What selfdrived shows while a spoken note is recorded."""
    from openpilot.whiskers.bookmark_notes import ListeningNotice
    alert = ListeningNotice().update(type("SM", (), {"updated": {"userBookmark": True}})(), None, True, "", False)
    msg = messaging.new_message("selfdriveState", valid=True)
    ss = msg.selfdriveState
    ss.state, ss.enabled, ss.active = "enabled", True, True
    ss.alertText1, ss.alertText2, ss.alertSize, ss.alertStatus = alert.alert_text_1, alert.alert_text_2, alert.alert_size, alert.alert_status
    selfdrive.send("selfdriveState", msg)
    shot("onroad_listening_for_note")

  out.mkdir(parents=True, exist_ok=True)
  data = {"car": "Hyundai Sonata Hybrid", "percent": 58, "name": "san-diego", "error": "RuntimeError"}
  for reason in setup_card.DETAILS:
    lines = setup_card.detail_lines(Step("car", State.TODO, reason, data), setup_card.STEPS_WIDTH)
    assert len(lines) <= 2, f"cut off on the setup card: {lines}"
  # setup, from a new device to a finished one
  def shot_home(name: str):
    shot(name, 3)
    home._refresh()
    shot(name)

  def finished_setup():
    """Parked in the car, with everything set up, as on most days."""
    now.harness = "normal"
    CP = car.CarParams(brand="hyundai", carFingerprint="HYUNDAI_SONATA", openpilotLongitudinalControl=True, alphaLongitudinalAvailable=True)
    params.put("CarParamsPersistent", CP.to_bytes(), block=True)
    params.put("CalibrationParams", calibration("calibrated", 100), block=True)
    params.put("WhiskersModelStatus", {"mode": "auto", "knav_available": True, "knav_error": "", "initial_model": "stock"}, block=True)
    params.put("NavTilesPath", str(map_file), block=True)
    ui_state.update_params()
    shot("settled", 2, save=False)  # the first thing that is drawn is the home screen, with the sidebar beside it
    home._refresh()

  def part_home():
    """Setup, from a new device to a finished one, and the start after a failure."""
    shot_home("home_setup_new")
    assert home._setup_card.rect.width > home._navigation_card.rect.width > 0, "setup comes first, and navigation is still there"
    check_metrics("TEMP GOOD", "PANDA OK", "NO HARNESS", "COMMA OFF")  # on the desk
    now.harness = "normal"
    params.put("CalibrationParams", calibration("uncalibrated", 58), block=True)
    CP = car.CarParams(brand="hyundai", carFingerprint="HYUNDAI_SONATA", openpilotLongitudinalControl=True, alphaLongitudinalAvailable=True)
    params.put("CarParamsPersistent", CP.to_bytes(), block=True)
    ui_state.update_params()
    params.put("UpdateAvailable", True, block=True)
    home._refresh()
    home._set_state(HomeLayoutState.HOME)
    shot_home("home_setup_calibrating")
    check_metrics("TEMP GOOD", "PANDA OK", "VEHICLE ONLINE", "COMMA OFF")
    now.panda = None
    time.sleep(1.1)  # pandaStates counts as gone after a second
    shot_home("home_no_panda")
    check_metrics("TEMP GOOD", "NO PANDA", "NO HARNESS", "COMMA OFF")  # and not the harness of the last message
    assert home._setup_card.status.car.reason == "recognized_unplugged"
    now.panda = "tres"
    params.remove("UpdateAvailable")
    params.put("CalibrationParams", calibration("calibrated", 100), block=True)
    params.put("WhiskersModelStatus", {"mode": "auto", "knav_available": True, "knav_error": "", "initial_model": "stock"}, block=True)
    shot_home("home_setup_no_map")
    assert home._setup_card.status.shown
    destinations.set_favorite(params, "home", destinations.make_place(32.7317, -117.1465, "Balboa Park", "San Diego"))
    shot_home("home_setup_places")  # two rows of buttons on the small card
    destinations.set_favorite(params, "home", None)
    home._setup_card._on_later()
    shot("home_later")
    assert not home._setup_card.status.shown and home._navigation_card.rect.width > home._drives_card.rect.width, "navigation comes first after setup"
    params.remove("WhiskersSetupLater")
    layout.open_settings(PanelType.WHISKERS)
    whiskers.set_tab(WhiskersTab.SETUP)
    shot("settings_setup")
    layout._set_mode_for_state()
    params.put("NavTilesPath", str(map_file), block=True)
    shot_home("home")

    from openpilot.whiskers import safe_start
    params.put("WhiskersSettingsAside", {"WhiskersSmoothStops": "MA=="}, block=True)
    safe_start.show_alert(params, 3)
    home._refresh()
    shot("home_safe_start")
    assert home.offroad_alert.restore_btn.is_visible, "no way back to the settings"
    home.offroad_alert.restore_btn._click_callback()
    assert params.get("WhiskersSmoothStops") is False and params.get("Offroad_WhiskersSafeStart") is None
    params.put_bool("WhiskersSmoothStops", True, block=True)
    home._refresh()
    assert not home.offroad_alert.restore_btn.is_visible
    home._set_state(HomeLayoutState.HOME)

  def part_settings():
    """Every page of the settings, with every switch."""
    finished_setup()
    for panel in PanelType:
      if panel in settings._panels:
        layout.open_settings(panel)
        whiskers.set_tab(WhiskersTab.DRIVING)
        shot(f"settings_{panel.name.lower()}")
    buttons = [info.button_rect for info in settings._panels.values()]
    assert len(buttons) == 6 and all(b.height >= 100 and b.y + b.height <= gui_app.height - 60 for b in buttons), "the settings list is cramped"
    assert whiskers.tabs_width() <= whiskers.rect.width - 40, "the tabs don't fit"
    check_features(params, whiskers, shot)
    layout.open_settings(PanelType.WHISKERS)
    whiskers.set_tab(WhiskersTab.DRIVING)
    for item in whiskers.tabs[WhiskersTab.DRIVING]._lane_changes.values():
      item._set_description_visible(True)
    shot("settings_lane_changes")
    driving = whiskers.tabs[WhiskersTab.DRIVING]
    for item in driving._lane_changes.values():
      item._set_description_visible(False)
    driving._scroller.scroll_panel.set_offset(0)
    driving._model._set_description_visible(True)
    shot("settings_driving_model")
    driving._on_model()
    shot("settings_model_choices")
    gui_app.pop_widget()
    driving._shown_mode = "knav_memory"  # the longest name in the row
    shot("settings_driving_model_newer")
    driving._shown_mode = driving._mode()
    driving._model._set_description_visible(False)
    driving._tight_turns._set_description_visible(True)
    driving._scroller.scroll_panel.set_offset(-640)
    shot("settings_tight_turns")
    for index, limit in enumerate(driving.TURN_LIMITS):
      driving._tight_turns.action_item.callback(index)
      assert params.get("WhiskersTightTurnAngle") == limit and driving._turn_limit() == index
    params.put("WhiskersTightTurnAngle", 110, block=True)  # over SSH
    assert driving.TURN_LIMITS[driving._turn_limit()] == 90
    params.put("WhiskersTightTurnAngle", 90, block=True)
    driving._tight_turns._set_description_visible(False)
    layout.open_settings(PanelType.WHISKERS)
    whiskers.set_tab(WhiskersTab.NAVIGATION)
    shot("settings_navigation_empty")
    navigation = whiskers.tabs[WhiskersTab.NAVIGATION]
    navigation._server._set_description_visible(True)
    shot("settings_route_server")
    scroll_to(navigation._scroller, navigation._server)
    shot("settings_route_server")
    navigation._server.callback()
    shot("route_server_keyboard")
    gui_app.pop_widget()
    navigation._server._set_description_visible(False)
    navigation._scroller.scroll_panel.set_offset(0)
    navigation._voice_model.item._set_description_visible(True)
    navigation._scroller.scroll_panel.set_offset(-3000)  # the end of the list, where the voice recognizer is
    shot("settings_voice_recognizer", 30)
    navigation._voice_model.item._set_description_visible(False)
    navigation._scroller.scroll_panel.set_offset(0)

  def part_tests():
    """What only a few people open: eSIMs, research modes, comma's servers and the brake test."""
    finished_setup()
    check_esim(layout, shot, wait_for)
    layout.open_settings(PanelType.WHISKERS)
    check_research(params, whiskers, shot)
    layout.open_settings(PanelType.DEVELOPER)
    check_brake_test(params, settings._panels[PanelType.DEVELOPER].instance, shot)

  def part_places():
    """Finding a place, previewing the trip, and the drives."""
    finished_setup()
    open_search(lambda place: None)
    shot("search_keyboard")
    gui_app.pop_widget()

    def found(query, near, p):
      return [Place("Balboa Park", "San Diego, California", 32.7317, -117.1465, 2900.), Place("Café São Paulo", "Main St, Springfield", 32.74, -117.15, 800.),
              Place("A very long place name that has to be cut off before it runs into the distance on the right side of the row",
                    "An equally long address line that goes on and on past anything reasonable, Some City, Some State", 32.8, -117.2, 41000.)]

    def closest(query, near, p):
      return [Place("Balboa Drive", "San Diego, California", 32.74, -117.16, 1900., "Closest match: the map has no number 1549 here"),
              Place("1549 El Prado", "San Diego, California", 32.7317, -117.1465, 2900.)]

    def failing(query, near, p):
      raise GeocodeError("no answer from Photon; no answer from Nominatim")

    for name, fn in (("search_results", found), ("search_closest", closest), ("search_none", lambda *a: []), ("search_failed", failing)):
      gui_app.push_widget(ResultsDialog("balboa park", lambda place: None, params, fn))
      time.sleep(0.2)
      shot(name)
      gui_app.pop_widget()

    gui_app.push_widget(PhoneDialog(params))
    shot("phone_code")
    gui_app.pop_widget()

    destinations.set_favorite(params, 'home', destinations.make_place(32.7317, -117.1465, "Balboa Park", "San Diego"))
    destinations.set_destination(params, destinations.make_place(32.7317, -117.1465, "Balboa Park", "San Diego"))
    ui_state.update_params()
    layout.open_settings(PanelType.WHISKERS)
    whiskers.set_tab(WhiskersTab.NAVIGATION)
    shot("settings_navigation_set")
    with tempfile.TemporaryDirectory() as folder:
      check_preview(params, Path(folder), shot, out)
    destinations.set_destination(params, destinations.make_place(32.7317, -117.1465, "Balboa Park", "San Diego"))
    layout._set_mode_for_state()
    shot_home("home_destination")
    destinations.clear_destination(params)
    shot_home("home_favorite")

    layout.open_drives()
    wait_for("the empty list", lambda: drives._drives == [])
    shot("drives_none")
    layout._set_mode_for_state()
    fake_drives.add(Path(Paths.log_root()))
    shot_home("home_drives")
    check_last_drive()
    layout.open_drives()
    wait_for("the thumbnails", lambda: drives._drives and len(drives._grid._thumbnails._textures) >= 8)
    shot("drives")
    drives._grid._scroll.set_offset(-460)
    wait_for("the other thumbnails", lambda: len(drives._grid._thumbnails._textures) == len(drives._drives))
    shot("drives_scrolled")
    drives._open(drives._drives[1])
    wait_for("the first picture", lambda: drives._player.playback.frame is not None)
    wait_for("the drive to play", lambda: drives._player.playback.position > 0.5)
    shot("drive_playing")
    drives._player.playback.toggle()
    drives._player.playback.seek(754.)
    wait_for("the picture there", lambda: not drives._player.playback._first)
    shot("drive_paused")
    drives._open(drives._drives[5])  # longer than an hour
    wait_for("the first picture", lambda: drives._player.playback.frame is not None)
    shot("drive_long")
    playback, now.started = drives._player.playback, True
    shot("drive_ends_with_the_road")
    assert layout._current_mode == MainState.ONROAD and drives._player is None, "the car was switched on, and the drive is still on the screen"
    playback._thread.join(3)
    assert not playback._thread.is_alive()
    layout.open_drives()
    assert layout._current_mode == MainState.ONROAD, "the drives aren't for while driving"
    now.started = False
    shot("home_after_the_road")
    assert layout._current_mode == MainState.HOME

    set_offroad_alert("Offroad_ExcessiveActuation", True, extra_text="longitudinal")
    home._refresh()
    shot("home_alert")
    set_offroad_alert("Offroad_ExcessiveActuation", False)

  def part_start():
    """The driving screen before the car is driven, and how it makes room for the road."""
    from openpilot.tools.whiskers.start_shots import check_start
    finished_setup()
    check_start(stage)

  def part_road():
    """The driving screen, with everything that can be on it."""
    finished_setup()
    params.put_bool("RecordAudio", True, block=True)
    drive_off()
    shot("onroad")
    states = {"disabled": "disengaged", "enabled": "engaged", "overriding": "override"}
    for state, name in states.items():
      check_border(f"onroad_{name}", state, gui_app.width)
    check_signal_pause("onroad_signal_pause", gui_app.width, True)
    check_signal_pause("onroad_signal_steering", gui_app.width, False)

    def check_brake_test_alerts(where: str):
      """Every step's alert, readable also beside the map, where a line that doesn't fit is drawn smaller."""
      room = round(gui_app.width * (1 - PANEL_FRACTION)) - 2 * (UI_BORDER_SIZE + ALERT_MARGIN) - 3 * ALERT_PADDING
      for name, state in (("unavailable", {"step": "unavailable", "reason": "strongBrakingOff"}), ("ready", {"step": "ready"}),
                          ("car_ahead", {"step": "ready", "reason": "carAhead"}), ("speedup", {"step": "speedUp"}),
                          ("hold", {"step": "hold", "countdown": 2.4}), ("brake", {"step": "brake"}), ("done", {"step": "done", "braked": 5.84}),
                          ("finished", {"step": "finished", "braked": 4.0}), ("ended", {"step": "ended", "reason": "gas", "braked": 3.1}),
                          ("fault", {"step": "ended", "reason": "fault"})):
        alert = brake_test_alert({"whiskersBrakeTest": custom.WhiskersBrakeTest(**state)}, False, Priority.LOW)
        engaged = state["step"] not in ("unavailable", "ready")
        msg = messaging.new_message("selfdriveState", valid=True)
        msg.selfdriveState = {"state": "enabled" if engaged else "disabled", "enabled": engaged, "alertText1": alert.alert_text_1,
                              "alertText2": alert.alert_text_2, "alertSize": alert.alert_size, "alertStatus": alert.alert_status}
        for text, font, size in ((alert.alert_text_1, FontWeight.BOLD, ALERT_FONT_BIG), (alert.alert_text_2, FontWeight.NORMAL, ALERT_FONT_SMALL)):
          assert measure_text_cached(gui_app.font(font), text, size).x <= room / 0.7, f"{text} is too long to read beside the map"
        selfdrive.send("selfdriveState", msg)
        shot(f"onroad_brake_test_{name}{where}")

    check_brake_test_alerts("")
    destinations.set_destination(params, destinations.make_place(32.7317, -117.1465, "Balboa Park", "San Diego"))
    ui_state.update_params()
    for state, name in states.items():
      check_border(f"onroad_{name}_navigation", state, round(gui_app.width * (1 - PANEL_FRACTION)))
    check_brake_test_alerts("_navigation")
    check_voice_answer()
    check_tight_turn()
    check_attention("_navigation")
    check_signal_pause("onroad_signal_pause_navigation", round(gui_app.width * (1 - PANEL_FRACTION)), True)
    check_road_notice(selfdrive, shot)
    check_stop_ahead("_navigation")
    check_listening()
    check_speed_test("_navigation")
    destinations.clear_destination(params)
    ui_state.update_params()
    check_attention("")
    check_stop_ahead("", ("stopSign", "signal", "yield", "railroad"))
    check_stop_ahead("_metric", ("stopSign",), metric=True)
    check_stop_ahead("_warning", ("stopSign",), warn=True)
    check_known_road()
    check_known_road("_metric", metric=True)
    check_speed_test("")
    check_car_info(params, layout._layouts[MainState.ONROAD], shot, selfdrive)
    layout._sidebar.set_visible(True)
    ui_state.update_params()
    shot("onroad_sidebar")  # with the flag in the place of the home button, and the microphone
    assert ui_state.started and layout._sidebar._recording_audio
    check_metrics("TEMP GOOD", "PANDA OK", "VEHICLE ONLINE", "COMMA OFF")
    now.started = False
    params.put_bool("RecordAudio", False, block=True)


    gui_app.push_widget(ConfirmDialog("Are you sure you want to reset calibration?", "Reset"))
    shot("dialog")
    gui_app.pop_widget()

    params.remove("HasAcceptedTerms")
    gui_app.push_widget(OnboardingWindow())
    shot("terms")
    gui_app.pop_widget()

    spinner = Spinner()
    for name, text in (("loading", "64"), ("loading_text", "Taking a snapshot of your settings")):
      spinner.set_text(text)
      gui_app.push_widget(spinner)
      shot(name)
      gui_app.pop_widget()

  def part_screens():
    """The night screen, the larger text and every alert."""
    finished_setup()
    now.panda = "tres"
    drive_off()
    layout._set_mode_for_state()
    layout._sidebar.set_visible(False)
    shot("onroad_again")
    screen_shots.run(layout, shot, checker)

  def part_states():
    """What isn't there every day: other networks, the cloud's states, a modem in trouble, no navigation."""
    finished_setup()
    state_shots.check_networks(stage)
    state_shots.check_cloud(stage)
    state_shots.check_modem(stage)
    state_shots.check_without_navigation(stage)

  def part_comma():
    """With driver monitoring and comma's servers turned on."""
    finished_setup()
    state_shots.check_comma(stage)

  def part_preview():
    """The drive preview: choosing, both drives, their controls, and what it says when it can't be shown."""
    from openpilot.tools.whiskers.preview_shots import check_drive_preview
    finished_setup()
    check_drive_preview(stage)

  stage = SimpleNamespace(params=params, layout=layout, home=home, settings=settings, whiskers=whiskers, shot=shot, shot_home=shot_home, now=now,
                          wait_for=wait_for, check_metrics=check_metrics, selfdrive=selfdrive, checker=checker, drive_off=drive_off)
  {"home": part_home, "settings": part_settings, "tests": part_tests, "places": part_places, "start": part_start, "road": part_road, "screens": part_screens,
   "states": part_states, "comma": part_comma, "preview": part_preview}[part]()
  checker.uninstall()
  gui_app.close()
  (out / f"layout-{part}.txt").write_text(checker.report())
  return checker.problems


def run_part(out: Path, part: str) -> int:
  """In this process. The settings and the messages are its own."""
  import requests

  def offline(*args, **kwargs):
    raise requests.exceptions.ConnectionError("pictures are made without a network")
  with OpenpilotPrefix(), tempfile.TemporaryDirectory() as folder, patch("openpilot.whiskers.setup_status.model_built", lambda: True), \
       patch.object(requests.Session, "request", offline):
    (map_file := Path(folder) / "san-diego.pmtiles").touch()
    problems = main(out, map_file, part)
  sys.stdout.flush()
  return 1 if problems else 0


def run_all(out: Path) -> int:
  """Every part in a process of its own, as many at once as there are processors for: drawing in software keeps one busy."""
  out.mkdir(parents=True, exist_ok=True)

  def run(part: str) -> tuple[str, subprocess.CompletedProcess, float]:
    began = time.monotonic()
    (out / f"layout-{part}.txt").unlink(missing_ok=True)
    ran = subprocess.run([sys.executable, __file__, str(out), "--part", part], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=550)
    return part, ran, time.monotonic() - began
  problems, reports = 0, []
  with ThreadPoolExecutor(max(1, min(len(PARTS), (os.cpu_count() or 2) // 2))) as pool:
    for part, ran, seconds in pool.map(run, PARTS):
      report = out / f"layout-{part}.txt"
      if ran.returncode not in (0, 1) or not report.is_file():
        problems += 1
        print(f"--- {part} failed after {seconds:.0f} s ---", ran.stdout[-300:], ran.stderr[-1800:], sep="\n", file=sys.stderr)
      if report.is_file():
        text = report.read_text()
        problems += int(text.split()[0])
        reports.append(f"*** {part}, {seconds:.0f} s ***\n{text}")
        report.unlink()
  (out / "layout.txt").write_text(f"{problems} problems\n\n" + "\n".join(reports))
  print((out / "layout.txt").read_text() if problems else f"{len(list(out.glob('*.png')))} pictures, no layout problems", file=sys.stderr)
  return 1 if problems else 0


if __name__ == "__main__":
  parser = argparse.ArgumentParser()
  parser.add_argument("out", type=Path, nargs="?", default=Path("whiskers_ui"))
  parser.add_argument("--report", action="store_true", help="don't fail because of the layout")
  parser.add_argument("--part", choices=PARTS)
  args = parser.parse_args()
  failed = run_part(args.out, args.part) if args.part else run_all(args.out)
  if os.environ.get("GITHUB_JOB") == "screens" and not args.part:  # the driving screen's additions, with a camera. In the tests, test_portsui.py runs it
    subprocess.run([sys.executable, str(Path(__file__).with_name("portsui_shots.py")), str(args.out)], check=True)
  sys.exit(0 if args.report else failed)
