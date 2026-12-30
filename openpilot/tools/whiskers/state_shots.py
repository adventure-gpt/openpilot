"""The states that aren't there every day, as pictures and through the layout check (WhiskersPilot). Part of ui_shots.py.

Other networks, what WhiskersCloud is doing, a modem in trouble, no navigation, and the whole interface with driver monitoring and comma's servers on.
Everything is made up here: nothing is asked of a SIM chip, a carrier, comma or anybody else.
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from openpilot.common.params import Params

SUMMARY = {"format": 1, "drive": "00000001--0123456789", "seconds": 2280, "meters": 30400, "engagedSeconds": 1900, "engagedMeters": 24600, "stops": 7,
           "minTimeGap": 1.2, "takeovers": {"brake": 3, "steering": 2, "gas": 0, "alert": 1}, "hardBraking": {"openpilot": 1, "driver": 2},
           "warnings": {"fcw": 1, "steerSaturated": 3}, "notes": 2, "momentsKept": 4}
CLOUD = {"WhiskersCloudUrl": "http://100.64.0.1:8321", "WhiskersCloudToken": "x" * 43}


def pages(stage, name: str, layout, descriptions: bool) -> None:
  """A page of settings from its top to its end."""
  scroller = layout._scroller
  items = [item for item in scroller._items if item.is_visible]
  for item in items:
    if hasattr(item, "_set_description_visible"):
      item._set_description_visible(descriptions)
  scroller.scroll_panel.set_offset(0)
  stage.shot(name)
  for page in range(1, 21):  # Driving is the longest list: more than 12 pages with its descriptions on 2026-12-29
    if items[-1].rect.y + items[-1].rect.height <= scroller.rect.y + scroller.rect.height + 1:
      break
    scroller.scroll_panel.set_offset(scroller.scroll_panel.offset - (scroller.rect.height - 200))
    stage.shot(f"{name}_{page}")
  else:
    raise AssertionError(f"{name}: the end of the list is never shown")
  for item in items:
    if hasattr(item, "_set_description_visible"):
      item._set_description_visible(False)
  scroller.scroll_panel.set_offset(0)


def standard_pages(stage, prefix: str) -> None:
  """The pages that come from openpilot, all of each, without and with their descriptions."""
  from openpilot.selfdrive.ui.layouts.settings.settings import PanelType
  for panel in (PanelType.DEVICE, PanelType.TOGGLES, PanelType.SOFTWARE, PanelType.DEVELOPER):
    stage.layout.open_settings(panel)
    stage.shot(f"{prefix}{panel.name.lower()}")
    for descriptions, suffix in ((False, ""), (True, "_details")):
      pages(stage, f"{prefix}{panel.name.lower()}{suffix}", stage.settings._panels[panel].instance, descriptions)


def check_networks(stage) -> None:
  """The network's name and strength, and a device that is too hot."""
  now, shot = stage.now, stage.shot
  for name, network, strength, metered in (("lte", "cell4G", "moderate", True), ("5g", "cell5G", "great", True), ("3g", "cell3G", "poor", True),
                                           ("ethernet", "ethernet", "unknown", False), ("no_network", "none", "unknown", False)):
    now.network, now.strength, now.metered = network, strength, metered
    now.hot = network == "none"
    shot(f"home_{name}")
    assert stage.layout._sidebar._net_strength == {"moderate": 3, "great": 5, "poor": 2, "unknown": 0}[strength], name
  stage.check_metrics("TEMP HIGH", "PANDA OK", "VEHICLE ONLINE", "COMMA OFF")
  now.network, now.strength, now.metered, now.hot = "wifi", "good", False, False
  standard_pages(stage, "page_")
  check_wifi_list(stage)
  stage.layout._set_mode_for_state()


def check_wifi_list(stage) -> None:
  """A Wi-Fi with a sign-in page, and one without internet."""
  from openpilot.selfdrive.ui.layouts.settings.settings import PanelType
  from openpilot.system import networkd
  from openpilot.system.ui.widgets.network import PanelType as NetworkPanel
  stage.layout.open_settings(PanelType.NETWORK)
  network = stage.settings._panels[PanelType.NETWORK].instance
  network._set_current_panel(NetworkPanel.WIFI)
  manager = network._wifi_manager
  long = "The Guests of the Old Mill Diner"  # 32 letters, the longest there can be
  found = [["1", "-45", "[ESS]", long], ["2", "-60", "[WPA2-PSK-CCMP][ESS]", "Home"], ["3", "-75", "[ESS]", "Library"]]
  before = manager._state
  with patch.object(manager, "process_callbacks", lambda: None):  # there is no networkd here
    for name, internet in (("sign_in", networkd.SIGN_IN), ("no_internet", networkd.NOTHING), ("well", "")):
      manager._update({**before, "ssid": long, "connected": True, "ip": "10.0.0.2", "networks": found, "saved": [long, "Home"], "internet": internet})
      stage.shot(f"wifi_{name}")
  manager._update(before)


def check_cloud(stage) -> None:
  """What WhiskersCloud is doing, on its switch and on the home screen."""
  from openpilot.selfdrive.ui.layouts.settings.settings import PanelType
  from openpilot.selfdrive.ui.whiskers.settings import WhiskersTab
  from openpilot.whiskers import cloud
  params, tab = stage.params, stage.whiskers.tabs[WhiskersTab.DRIVES]
  for name, address, status, said in (
    ("no_address", False, None, "no address and token"),
    ("not_yet", True, None, ""),
    ("uploading", True, ("uploading", "128 files to go"), "Right now: 128 files to go."),
    ("waiting", True, ("waiting", "waiting for Wi-Fi"), "Right now: waiting for Wi-Fi."),
    ("small_only", True, ("done", cloud.FULL_WAITS), "the full videos wait for your home Wi-Fi"),
    ("done", True, ("done", "everything is there"), "Right now: everything is there."),
    ("error", True, ("error", "the server's name isn't known. Is Tailscale running?"), "Is Tailscale running?"),
    ("off", True, ("off", "off"), "")):
    params.put_bool("WhiskersCloud", name != "off", block=True)
    for key, value in CLOUD.items():
      params.put(key, value, block=True) if address else params.remove(key)
    params.remove("WhiskersCloudStatus") if status is None else params.put("WhiskersCloudStatus", {"state": status[0], "detail": status[1]}, block=True)
    stage.layout.open_settings(PanelType.WHISKERS)
    stage.whiskers.set_tab(WhiskersTab.ALERTS)
    stage.whiskers.set_tab(WhiskersTab.DRIVES)
    item = tab._features.items["WhiskersCloud"]
    stage.shot(f"cloud_{name}")
    item._set_description_visible(True)
    assert said in item.description and ("Right now" in item.description) == (bool(status) and name != "off"), item.description
    assert "sent to comma" not in item.description
    stage.shot(f"cloud_{name}")
    tab._scroller.scroll_panel.set_offset(min(0.0, stage.whiskers.rect.y + stage.whiskers.HEADER_HEIGHT - item.rect.y))
    stage.shot(f"cloud_{name}")
    tab._scroller.scroll_panel.set_offset(0)
    item._set_description_visible(False)
    stage.layout._set_mode_for_state()
    stage.shot_home(f"cloud_{name}_home")
    copied = "copied to your own cloud" in stage.home._drives_card._where
    assert copied == (address and name != "off") and "Nothing is sent to comma" in stage.home._drives_card._where, name
  params.put_bool("WhiskersCloud", True, block=True)
  for key in (*CLOUD, "WhiskersCloudStatus"):
    params.remove(key)


def check_modem(stage) -> None:
  """The eSIM page with everything that can be wrong, and with comma's own SIM in use."""
  from openpilot.selfdrive.ui.layouts.settings.settings import PanelType
  from openpilot.selfdrive.ui.ui_state import ui_state
  from openpilot.selfdrive.ui.whiskers import esim
  from openpilot.system.ui.lib.application import gui_app
  from openpilot.system.ui.widgets.network import PanelType as NetworkPanel
  from openpilot.tools.whiskers.fake_esim import HOME, TRAVEL, WEBBING, FakeSim, installed
  network = stage.settings._panels[PanelType.NETWORK].instance

  def open_page(sim: FakeSim):
    stage.layout.open_settings(PanelType.NETWORK)
    network._set_current_panel(NetworkPanel.WIFI)
    network._esim_panel = esim.EsimPanel()
    network._set_current_panel(NetworkPanel.ESIM)
    if not sim.silent:
      stage.wait_for("the SIM chip", lambda: network._esim_panel._manager.is_euicc is not None)
    return network._esim_panel

  searching = {"registration": "searching", "state": "SEARCHING", "connected": False, "signal_quality": 0, "network_type": "unknown", "operator": ""}
  for name, modem in (("searching", searching), ("denied", searching | {"registration": "denied"}), ("roaming_off", searching | {"registration": "roaming"}),
                      ("connecting", searching | {"state": "CONNECTING"}), ("starting", searching | {"state": "INITIALIZING"}),
                      ("changing_over", {"iccid": TRAVEL.iccid}), ("no_imei", {"imei": ""}), ("no_operator", {"operator": "", "signal_quality": 4}),
                      ("long_operator", {"operator": "Example Wireless of the Greater Metropolitan Area", "network_type": "nr"}), ("no_modem", None)):
    sim = FakeSim(WEBBING, HOME, TRAVEL)
    sim.switch_profile(HOME.iccid)
    sim.modem = modem
    with installed(sim):
      open_page(sim)
      stage.shot(f"modem_{name}")
  prime = {"signal_quality": 71, "network_type": "lte", "operator": "Example Mobile", "registration": "roaming", "state": "CONNECTED", "connected": True}
  sim = FakeSim(WEBBING)
  sim.modem = prime
  with installed(sim):
    open_page(sim)
    stage.shot("modem_prime")
  with installed(FakeSim()) as sim:
    open_page(sim)
    stage.shot("modem_no_esim")
  with installed(FakeSim(WEBBING, HOME)) as sim:
    sim.silent = True
    page = open_page(sim)
    stage.shot("modem_chip_reading")
    page._asked -= esim.SILENCE
    stage.shot("modem_chip_silent")
  with installed(FakeSim(WEBBING, HOME)) as sim:
    page = open_page(sim)
    with patch.object(ui_state, "is_offroad", lambda: False):
      stage.shot("modem_driving")
    stage.now.network = "none"
    stage.shot("modem_offline")
    page._on_scan()
    stage.shot("modem_no_internet")
    gui_app.pop_widget()
    stage.now.network = "wifi"
    page._on_use(page._manager.profiles[1])
    stage.shot("modem_use")
    gui_app.pop_widget()
    page._on_rename(page._manager.profiles[1])
    stage.shot("modem_rename")
    gui_app.pop_widget()
  stage.layout._set_mode_for_state()


def check_without_navigation(stage) -> None:
  """The home screen of someone who turned the navigation off, and the summary of a drive with one of everything."""
  from openpilot.selfdrive.navigation import destinations
  from openpilot.selfdrive.ui.layouts.settings.settings import PanelType
  from openpilot.selfdrive.ui.ui_state import ui_state
  from openpilot.selfdrive.ui.whiskers.settings import WhiskersTab
  from openpilot.whiskers import drive_summary
  params = stage.params
  params.put_bool("NavigationEnabled", False, block=True)
  ui_state.update_params()
  stage.shot_home("home_no_navigation")
  assert stage.home._drives_card.rect.width > 1500, "the drives alone fill the screen"
  destinations.set_destination(params, destinations.make_place(32.73, -117.15, "Balboa Park", "San Diego, California"))
  ui_state.update_params()
  stage.layout.open_settings(PanelType.WHISKERS)
  stage.whiskers.set_tab(WhiskersTab.NAVIGATION)
  tab = stage.whiskers.tabs[WhiskersTab.NAVIGATION]
  tab._destination._set_description_visible(True)
  stage.shot("settings_navigation_off")
  tab._destination._set_description_visible(False)
  assert "Navigation is off" in tab._destination.description, "a route wouldn't start"
  destinations.clear_destination(params)
  stage.layout._set_mode_for_state()
  params.put(drive_summary.PARAM, SUMMARY | {"stops": 1, "takeovers": {"brake": 1}, "hardBraking": {"driver": 1}, "warnings": {"fcw": 1}, "notes": 1,
                                             "momentsKept": 1}, block=True)
  stage.shot_home("home_no_navigation_last_drive")
  lines = " ".join(stage.home._drive_card._lines)
  assert "1 stop," in lines and "1 stops" not in lines and stage.home._drive_card.shown, lines
  params.remove("WhiskersSetupLater")
  params.remove(drive_summary.PARAM)
  params.remove("CalibrationParams")
  stage.shot_home("home_no_navigation_setup")
  params.put_bool("NavigationEnabled", True, block=True)
  ui_state.update_params()


# *** with comma's servers ***

def connect(params: Params) -> None:
  """As the switch in Settings, Whiskers, Research and the restart after it do."""
  from openpilot.whiskers import comma_servers, policy
  params.put("DongleId", "0123456789abcdef", block=True)
  params.put("PrimeType", 1, block=True)
  comma_servers.connect(params)
  comma_servers.apply_setting(params)
  assert policy.comma_uses_allowed(params) == {policy.COMMA_DRIVES, policy.COMMA_REMOTE, policy.COMMA_ACCOUNT}


def check_comma(stage) -> None:
  """Paired with prime, paired without it and not paired; online, offline and with an error; and every page of the settings that changes."""
  from openpilot.selfdrive.ui.lib.prime_state import PrimeType
  from openpilot.selfdrive.ui.layouts.home import HomeLayoutState
  from openpilot.selfdrive.ui.layouts.settings.settings import PanelType
  from openpilot.selfdrive.ui.ui_state import ui_state
  from openpilot.selfdrive.ui.whiskers.settings import WhiskersTab
  from openpilot.selfdrive.ui.widgets.pairing_dialog import PairingDialog
  from openpilot.system.ui.lib.application import gui_app
  from openpilot.tools.whiskers import fake_drives
  from openpilot.common.hardware.hw import Paths
  from openpilot.whiskers import drive_summary
  params, home, now, shot, prime = stage.params, stage.home, stage.now, stage.shot, ui_state.prime_state
  assert ui_state.dm_enabled and prime.is_prime()

  def go(prime_type: PrimeType, navigation: bool) -> None:
    prime.set_type(prime_type)
    params.put_bool("NavigationEnabled", navigation, block=True)
    ui_state.update_params()

  # the connection, as the sidebar shows it
  for name, ping, said in (("offline", None, "OFFLINE"), ("error", 100.0, "ERROR"), ("online", 5.0, "ONLINE")):
    now.ping = ping
    stage.shot_home(f"comma_home_{name}")
    stage.check_metrics("TEMP GOOD", "PANDA OK", "VEHICLE ONLINE", f"COMMA {said}")
  where = home._drives_card._where
  assert "go to comma connect" in where and "Nothing is sent" not in where
  go(PrimeType.MAGENTA, False)
  stage.shot_home("comma_home_no_navigation")
  go(PrimeType.NONE, False)
  stage.shot_home("comma_home_no_prime")
  go(PrimeType.MAGENTA, True)
  params.put(drive_summary.PARAM, SUMMARY, block=True)
  stage.shot_home("comma_home_last_drive")
  params.remove(drive_summary.PARAM)

  # a device that isn't paired yet
  for navigation, name in ((True, "comma_unpaired"), (False, "comma_unpaired_no_navigation")):
    go(PrimeType.UNPAIRED, navigation)
    stage.shot_home(f"{name}_alert")
    home._set_state(HomeLayoutState.HOME)
    shot(name)
    assert home._drives_card.rect.y > home._pair_card.rect.y + home._pair_card.rect.height, "both are there"
  home._pair_card._button._click_callback()
  assert isinstance(gui_app.get_active_widget(), PairingDialog)
  shot("comma_pairing")
  gui_app.pop_widget()
  stage.layout.open_settings(PanelType.DEVICE)
  shot("comma_unpaired_device")
  go(PrimeType.MAGENTA, True)
  stage.layout._set_mode_for_state()
  fake_drives.add(Path(Paths.log_root()))
  stage.shot_home("comma_home")

  # the settings
  standard_pages(stage, "comma_page_")
  stage.layout.open_settings(PanelType.FIREHOSE)
  shot("comma_firehose")
  now.network, now.metered = "cell4G", True
  shot("comma_firehose_metered")
  now.network, now.metered = "wifi", False
  stage.settings._panels[PanelType.FIREHOSE].instance._scroll_panel.set_offset(-900)
  shot("comma_firehose_end")
  stage.layout.open_settings(PanelType.WHISKERS)
  for tab, layout in stage.whiskers.tabs.items():
    stage.whiskers.set_tab(tab)
    shot(f"comma_whiskers_{tab.name.lower()}")
    if hasattr(layout, "_scroller"):
      pages(stage, f"comma_whiskers_{tab.name.lower()}", layout, tab in (WhiskersTab.RESEARCH, WhiskersTab.SETUP))
  stage.whiskers.set_tab(WhiskersTab.DRIVES)
  cloud = stage.whiskers.tabs[WhiskersTab.DRIVES]._features.items["WhiskersCloud"]
  cloud._set_description_visible(True)
  assert "Off because comma's servers are on" in cloud.description and not params.get_bool("WhiskersCloud")
  shot("comma_whiskers_drives_cloud", 12)
  cloud._set_description_visible(False)
  buttons = [info.button_rect for info in stage.settings._panels.values()]
  assert len(buttons) == 7 and all(b.height >= 90 and b.y + b.height <= gui_app.height - 40 for b in buttons), "the settings list is cramped"
  from openpilot.selfdrive.ui.layouts.settings.device import DeviceLayout
  assert isinstance(stage.settings._panels[PanelType.DEVICE].instance, DeviceLayout)
  check_monitored_drive(stage)


def check_monitored_drive(stage) -> None:
  """The driving screen with the driver's face, engaged and not, and the sidebar with comma's connection."""
  from openpilot.cereal import messaging
  from openpilot.selfdrive.ui.ui_state import ui_state
  from openpilot.tools.whiskers.screen_shots import Scene
  stage.layout._set_mode_for_state()
  stage.drive_off()
  stage.layout._sidebar.set_visible(False)
  stage.shot("comma_road")
  scene = Scene(stage.layout)
  pm = messaging.PubMaster(["driverStateV2", "driverMonitoringState"])

  def frame() -> None:
    scene.send()
    face = messaging.new_message("driverStateV2", valid=True)
    for driver in (face.driverStateV2.leftDriverData, face.driverStateV2.rightDriverData):
      driver.faceOrientation, driver.facePosition, driver.faceProb = [0.05, 0.12, 0.0], [0.1, 0.0], 0.98
    pm.send("driverStateV2", face)
    state = messaging.new_message("driverMonitoringState", valid=True)
    state.driverMonitoringState.activePolicy = "vision"
    pm.send("driverMonitoringState", state)
  for name, engaged in (("engaged", "enabled"), ("disengaged", "disabled")):
    scene.state = engaged
    stage.shot(f"comma_road_{name}", 25, frame, True)
    assert scene.view.driver_state_renderer.is_visible, "driver monitoring is on, and its face isn't there"
  stage.layout._sidebar.set_visible(True)
  stage.shot("comma_road_sidebar", 6, frame, True)
  stage.check_metrics("TEMP GOOD", "PANDA OK", "VEHICLE ONLINE", "COMMA ONLINE")
  stage.now.started = False
  assert ui_state.dm_enabled
