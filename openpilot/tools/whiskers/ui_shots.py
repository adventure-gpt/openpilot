#!/usr/bin/env python3
"""Render WhiskersPilot's 3X screens headlessly to PNGs. Also the UI smoke test (openpilot/whiskers/tests/test_ui.py).

  python openpilot/tools/whiskers/ui_shots.py out/
"""
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("RAYLIB_BACKEND", "headless")
os.environ.update(BIG="1", OFFSCREEN="1", SCALE="1")

import numpy as np

from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix


def calibration(status: str, percent: int) -> bytes:
  from openpilot.cereal import messaging
  msg = messaging.new_message('extrinsicsCalibration', valid=True)
  msg.extrinsicsCalibration.calStatus = status
  msg.extrinsicsCalibration.calPerc = percent
  return msg.to_bytes()


def check_research(params: Params, whiskers, shot) -> None:
  """The Research tab: its modes, and every way to and from comma's servers."""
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

  def settings() -> tuple[bool, bool, bool]:
    return params.get_bool("WhiskersCommaServers"), params.get_bool("WhiskersDriverMonitoring"), params.get_bool("WhiskersCommaWithoutDm")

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
  assert settings() == (False, False, False) and not research._comma.action_item.get_state()
  research._on_comma(True)
  answer(True)
  assert settings() == (True, True, False) and not policy.comma_servers_allowed(params)
  answer(False)  # to the restart
  comma_servers.apply_setting(params)  # as after one
  assert policy.comma_servers_allowed(params)
  shot("settings_research_comma")
  driving._on_dm(False)
  shot("research_monitoring_off")
  answer(False)
  assert settings() == (True, True, False)
  driving._on_dm(False)
  answer(True)
  assert settings() == (True, False, False) and not policy.comma_servers_allowed(params), "driver monitoring off, comma off"
  research._on_comma(False)
  assert settings() == (False, False, False)
  params.remove(comma_servers.ACTIVE)  # as manager does

  use("comma Without Driver Monitoring")
  shot("research_risk")
  answer(False)
  assert settings() == (False, False, False) and current(params) == "everyday"
  use("comma Without Driver Monitoring")
  answer(True)
  answer(False)
  assert settings() == (True, False, True)
  use("Factory AEB")
  assert settings() == (False, False, False) and current(params) == "aeb"
  drive_records.write("00000001--0123456789", {"mode": {}, "missing": {"3": ["rlog.zst"]}})
  research.show_event()
  research._on_last()
  assert drive_records.kept() == {"00000001--0123456789"}
  research._scroller.scroll_panel.set_offset(-600)
  shot("settings_research_drive")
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
    rows, bottom = list(items.values()), whiskers.rect.y + whiskers.rect.height
    offset = 0.0
    for page in range(12):  # one screen after the other, with every description open
      tab._scroller.scroll_panel.set_offset(offset)
      shot(f"features_{place}_{page}")
      if page == 0:  # other rows can come before them
        offset -= max(rows[0].rect.y - whiskers.rect.y - whiskers.HEADER_HEIGHT, 0) if rows[0].rect.y > bottom - 200 else 0
      if rows[-1].rect.y + rows[-1].rect.height <= bottom:
        break
      offset -= 700
    else:
      raise AssertionError(f"{place}: the end of the list is never shown")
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


def main(out: Path, map_file: Path) -> None:
  import raylib_nb as rl
  from opendbc.car.structs import car
  from openpilot.cereal import custom, messaging
  from openpilot.common.version import terms_version, training_version
  from openpilot.selfdrive.navigation import destinations
  from openpilot.selfdrive.navigation.geocode import GeocodeError, Place
  params = Params()
  for key, value in (("HasAcceptedTerms", terms_version), ("CompletedTrainingVersion", training_version), ("DongleId", "UnregisteredDevice"),
                     ("UpdaterCurrentDescription", "1.0.1 / whiskerspilot / abc1234 / Dec 21")):
    params.put(key, value, block=True)
  params.put_bool("NavigationEnabled", True, block=True)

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
  from openpilot.tools.whiskers import fake_drives
  from openpilot.whiskers import theme
  from openpilot.whiskers.setup_status import State, Step
  rl.set_config_flags(rl.ConfigFlags.FLAG_WINDOW_HIDDEN)
  gui_app.init_window("whiskers ui shots", fps=20)
  layout = MainLayout()
  home, drives = layout._home_layout, layout._drives_layout
  settings = layout._layouts[MainState.SETTINGS]
  whiskers = settings._panels[PanelType.WHISKERS].instance
  pm, selfdrive = messaging.PubMaster(["deviceState", "pandaStates"]), messaging.PubMaster(["selfdriveState"])
  panda, harness, started = "tres", "notConnected", False
  device.set_override_interactive_timeout(99999)
  frames = gui_app.render()

  def shot(name: str, count: int = 4):
    for _ in range(count):
      device_state, panda_states = messaging.new_message("deviceState", valid=True), messaging.new_message("pandaStates", 1, valid=True)
      device_state.deviceState.networkType, device_state.deviceState.networkStrength = "wifi", "good"
      device_state.deviceState.started = panda_states.pandaStates[0].ignitionLine = started
      pm.send("deviceState", device_state)
      if panda:  # without one, pandad sends nothing
        panda_states.pandaStates[0].pandaType, panda_states.pandaStates[0].harnessStatus = panda, harness
        pm.send("pandaStates", panda_states)
      next(frames)
      ui_state.update()
    from PIL import Image
    screen = np.asarray(rl.cpu.screen())[::-1, :, :3]
    assert screen.std() > 5, f"{name} is blank"
    Image.fromarray(screen).save(out / f"{name}.png", compress_level=1)
    return screen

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
      ui_state.is_metric = metric
      shot(name)
      panel = layout._layouts[MainState.ONROAD].navigation
      assert panel.routing and bool(panel._turn_note()) == (alert is not None), name
    ui_state.is_metric = False

  def check_attention(suffix: str):
    """"Are You There?", the stop when nobody answers and the two chimes at a stop, as selfdrived sends them."""
    from openpilot.whiskers import attention, departures
    for name, alert in (("ask", attention.ASK), ("again", attention.ASK_AGAIN), ("unanswered", attention.UNANSWERED), ("stopping", attention.STOPPING),
                        ("stopped", attention.STOPPED), ("held", attention.HELD), ("green_light", departures.GREEN), ("car_left", departures.LEFT)):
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

  shot_home("home_setup_new")
  assert home._setup_card.rect.width > home._navigation_card.rect.width > 0, "setup comes first, and navigation is still there"
  check_metrics("TEMP GOOD", "PANDA OK", "NO HARNESS", "COMMA OFF")  # on the desk
  harness = "normal"
  params.put("CalibrationParams", calibration("uncalibrated", 58), block=True)
  CP = car.CarParams(brand="hyundai", carFingerprint="HYUNDAI_SONATA", openpilotLongitudinalControl=True, alphaLongitudinalAvailable=True)
  params.put("CarParamsPersistent", CP.to_bytes(), block=True)
  ui_state.update_params()
  params.put("UpdateAvailable", True, block=True)
  home._refresh()
  home._set_state(HomeLayoutState.HOME)
  shot_home("home_setup_calibrating")
  check_metrics("TEMP GOOD", "PANDA OK", "VEHICLE ONLINE", "COMMA OFF")
  panda = None
  time.sleep(1.1)  # pandaStates counts as gone after a second
  shot_home("home_no_panda")
  check_metrics("TEMP GOOD", "NO PANDA", "NO HARNESS", "COMMA OFF")  # and not the harness of the last message
  assert home._setup_card.status.car.reason == "recognized_unplugged"
  panda = "tres"
  params.remove("UpdateAvailable")
  params.put("CalibrationParams", calibration("calibrated", 100), block=True)
  params.put("WhiskersModelStatus", {"mode": "auto", "knav_available": True, "knav_error": "", "initial_model": "stock"}, block=True)
  shot_home("home_setup_no_map")
  assert home._setup_card.status.shown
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

  for panel in PanelType:
    if panel in settings._panels:
      layout.open_settings(panel)
      whiskers.set_tab(WhiskersTab.DRIVING)
      shot(f"settings_{panel.name.lower()}")
  buttons = [info.button_rect for info in settings._panels.values()]
  assert len(buttons) == 6 and all(b.height >= 100 and b.y + b.height <= gui_app.height - 60 for b in buttons), "the settings list is cramped"
  assert whiskers.tabs_width() <= whiskers.rect.width - 40, "the tabs don't fit"
  check_features(params, whiskers, shot)
  check_esim(layout, shot, wait_for)
  layout.open_settings(PanelType.WHISKERS)
  whiskers.set_tab(WhiskersTab.DRIVING)
  for item in whiskers.tabs[WhiskersTab.DRIVING]._lane_changes.values():
    item._set_description_visible(True)
  shot("settings_lane_changes")
  driving = whiskers.tabs[WhiskersTab.DRIVING]
  for item in driving._lane_changes.values():
    item._set_description_visible(False)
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
  check_research(params, whiskers, shot)
  layout.open_settings(PanelType.DEVELOPER)
  check_brake_test(params, settings._panels[PanelType.DEVELOPER].instance, shot)
  layout.open_settings(PanelType.WHISKERS)
  whiskers.set_tab(WhiskersTab.NAVIGATION)
  shot("settings_navigation_empty")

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
    raise GeocodeError("photon: ConnectTimeout; nominatim: ConnectTimeout")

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
  layout.open_settings(PanelType.WHISKERS)
  shot("settings_navigation_set")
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
  playback, started = drives._player.playback, True
  shot("drive_ends_with_the_road")
  assert layout._current_mode == MainState.ONROAD and drives._player is None, "the car was switched on, and the drive is still on the screen"
  playback._thread.join(3)
  assert not playback._thread.is_alive()
  layout.open_drives()
  assert layout._current_mode == MainState.ONROAD, "the drives aren't for while driving"
  started = False
  shot("home_after_the_road")
  assert layout._current_mode == MainState.HOME

  set_offroad_alert("Offroad_ExcessiveActuation", True, extra_text="longitudinal")
  home._refresh()
  shot("home_alert")
  set_offroad_alert("Offroad_ExcessiveActuation", False)

  params.put_bool("RecordAudio", True, block=True)
  started = True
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
  check_tight_turn()
  check_attention("_navigation")
  check_signal_pause("onroad_signal_pause_navigation", round(gui_app.width * (1 - PANEL_FRACTION)), True)
  destinations.clear_destination(params)
  ui_state.update_params()
  check_attention("")
  layout._sidebar.set_visible(True)
  ui_state.update_params()
  shot("onroad_sidebar")  # with the flag in the place of the home button, and the microphone
  assert ui_state.started and layout._sidebar._recording_audio
  check_metrics("TEMP GOOD", "PANDA OK", "VEHICLE ONLINE", "COMMA OFF")
  started = False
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
  gui_app.close()


if __name__ == "__main__":
  with OpenpilotPrefix(), tempfile.TemporaryDirectory() as folder, patch("openpilot.whiskers.setup_status.model_built", lambda: True):
    (map_file := Path(folder) / "san-diego.pmtiles").touch()
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "whiskers_ui"), map_file)
