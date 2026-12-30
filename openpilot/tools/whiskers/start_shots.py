"""The driving screen before the car is driven, as pictures and through the layout check (WhiskersPilot). Part of ui_shots.py.

The road and its messages are screen_shots.py's. The car stands in Park until the last pictures, where it pulls away as a real one would.
"""
from __future__ import annotations

import time
from types import SimpleNamespace

from openpilot.cereal import log, messaging

HOME = (32.7317, -117.1465, "Balboa Park", "San Diego")
WORK = (32.7157, -117.1611, "1549 El Prado", "San Diego")
LONG = (32.8, -117.2, "A very long place name that has to be cut off before it runs into the pin", "Some City")

AlertSize, AlertStatus = log.SelfdriveState.AlertSize, log.SelfdriveState.AlertStatus


def alert(text1: str, text2: str, size, status=AlertStatus.normal) -> SimpleNamespace:
  return SimpleNamespace(alert_text_1=text1, alert_text_2=text2, alert_size=size, alert_status=status)


ALERTS = {"startup": alert("Be ready to take over at any time", "Always keep hands on wheel and eyes on road", AlertSize.mid),
          "small": alert("Press Resume to Exit Standstill", "", AlertSize.small),
          "reverse": alert("Reverse\nGear", "", AlertSize.full)}
CRITICAL = alert("TAKE CONTROL IMMEDIATELY", "Steering Temporarily Unavailable", AlertSize.full, AlertStatus.critical)


def check_start(stage) -> None:
  from openpilot.selfdrive.navigation import destinations
  from openpilot.selfdrive.ui.ui_state import ui_state
  from openpilot.selfdrive.ui.whiskers import large_text
  from openpilot.selfdrive.ui.whiskers.onroad import CARD_FRACTION, PANEL_FRACTION
  from openpilot.system.ui.lib.application import MousePos
  from openpilot.tools.whiskers.screen_shots import Scene
  params, sidebar = stage.params, stage.layout._sidebar
  scene = Scene(stage.layout)
  view, card = scene.view, scene.view.card

  def picture(name: str, count: int = 6, save: bool = True) -> None:
    stage.shot(name, count, scene.send, save)
    if view._card_rect is not None:
      cut = {text for text in stage.checker.elided if text.startswith(f"{name}: ")}
      assert not cut or "_long" in name or name == "start_settle", f"cut off on the card: {cut}"
      wrapped = [button._label._text_wrapped for button in card._children if len(button._label._text_wrapped) > 1]
      assert not wrapped, f"{name}: a button's text in two lines: {wrapped}"

  def settle() -> None:
    picture("start_settle", save=False)

  def halves(fraction: float) -> None:
    beside = view._card_rect if fraction == CARD_FRACTION else view._panel_rect if fraction else None
    assert (view._card_rect is not None, view._panel_rect is not None) == (fraction == CARD_FRACTION, fraction == PANEL_FRACTION)
    room = view.rect.width - 2 * 30 - (beside.width if beside is not None else 0)  # the border around the camera
    assert abs(view._content_rect.width - room) <= 1, "the camera and what is beside it don't fill the screen"

  def go(place: tuple | None) -> None:
    if place is None:
      destinations.clear_destination(params)
    else:
      destinations.set_destination(params, destinations.make_place(*place))
    ui_state.update_params()

  def text(large: bool) -> None:
    params.put_bool("WhiskersLargeText", large, block=True)
    large_text.refresh()

  def ignition(on: bool) -> None:
    stage.now.started = on
    scene.speed, scene.gear, scene.state, scene.alert = 0.0, "park", "disabled", None
    stage.shot("ignition", 4, scene.send if on else None, False)
    sidebar.set_visible(False)

  # *** nothing chosen: the camera and the card, half and half ***
  ignition(True)
  for large in (False, True):
    text(large)
    size = "_large" if large else ""
    for slot in destinations.FAVORITE_SLOTS:
      destinations.set_favorite(params, slot, None)
    for open_sidebar in (False, True):
      sidebar.set_visible(open_sidebar)
      where = size + ("_sidebar" if open_sidebar else "")
      card.refresh()
      picture(f"start{where}")
      halves(CARD_FRACTION)
      destinations.set_favorite(params, "home", destinations.make_place(*HOME))
      card.refresh()
      picture(f"start_one_favorite{where}")
      destinations.set_favorite(params, "work", destinations.make_place(*WORK))
      card.refresh()
      picture(f"start_favorites{where}")
      for name, shown in ALERTS.items():
        scene.alert = shown
        picture(f"start_alert_{name}{where}")
        halves(CARD_FRACTION)
      scene.alert = CRITICAL
      picture(f"start_alert_critical{where}")
      halves(0)
      scene.alert = None
      # *** a destination: the map before leaving, and the card behind it ***
      go(HOME)
      picture(f"start_destination{where}")
      halves(PANEL_FRACTION)
      scene.alert = CRITICAL
      picture(f"start_destination_critical{where}")
      halves(0)
      scene.alert = None
      settle()
      view._handle_mouse_press(MousePos(view.rect.x + view.rect.width - 100, view.rect.y + 500))
      picture(f"start_destination_card{where}")
      halves(CARD_FRACTION)
      go(LONG)
      view._show_map()
      view.navigation._place_at = None
      picture(f"start_destination_long{where}")
      halves(PANEL_FRACTION)
      view.hidden = True
      card.refresh()
      picture(f"start_destination_card_long{where}")
      card._map._click_callback()
      settle()
      halves(PANEL_FRACTION)
      go(None)
      settle()
      halves(CARD_FRACTION)
      for slot in destinations.FAVORITE_SLOTS:
        destinations.set_favorite(params, slot, None)
  sidebar.set_visible(False)
  for slot, place in (("home", HOME), ("work", WORK)):
    destinations.set_favorite(params, slot, destinations.make_place(*place))

  # *** a route that navd couldn't find ***
  go(HOME)
  params.put("NavStatus", {"state": "error", "provider": None, "errors": ["no routing provider available"]}, block=True)
  gps = messaging.PubMaster(["gpsLocationExternal"])

  def fix() -> None:
    scene.send()
    m = messaging.new_message("gpsLocationExternal", valid=True)
    m.gpsLocationExternal.hasFix, m.gpsLocationExternal.latitude, m.gpsLocationExternal.longitude = True, 32.72, -117.15
    gps.send("gpsLocationExternal", m)
  ui_state.update_params()
  stage.shot("start_no_route", 8, fix, True)
  halves(PANEL_FRACTION)
  params.put("NavStatus", {"state": "lost", "provider": None, "errors": ["no answer from the route server"]}, block=True)
  ui_state.update_params()
  stage.shot("start_off_the_route", 8, fix, True)
  halves(PANEL_FRACTION)
  params.remove("NavStatus")
  go(None)

  # *** in the dark the picture stays, however long it takes ***
  params.put_bool("WhiskersNightScreen", True, block=True)
  scene.night, view.night._read_at = True, None
  picture("start_night", 20)
  assert view._hud_renderer.calm == 0, "the picture faded before the drive"
  scene.night = False

  # *** rolling, and backing out: still the card, without a keyboard to open ***
  for name, gear, speed in (("creeping", "drive", 1.4), ("reversing", "reverse", 3.0)):
    scene.gear, scene.speed = gear, speed
    for _ in range(3):
      picture(f"start_{name}")
      time.sleep(0.3)
    halves(CARD_FRACTION)
    assert not card._search.enabled and not card._phone.enabled and card._favorites["home"].enabled

  # *** pulling away: the whole screen for the road, and it stays so ***
  scene.gear, scene.speed = "drive", 2.5
  deadline = time.monotonic() + 10
  while view.parked:
    assert time.monotonic() < deadline, "the card never made room for the road"
    picture("start_pulling_away", 2)
  picture("start_driving")
  halves(0)
  for name, gear in (("light", "drive"), ("park", "park"), ("reverse", "reverse")):
    scene.gear, scene.speed = gear, 0.0
    picture(f"start_then_{name}")
    halves(0)
  scene.gear = "drive"
  go(HOME)
  picture("start_driving_destination")
  halves(PANEL_FRACTION)
  go(None)

  # *** the next time ***
  ignition(False)
  ignition(True)
  picture("start_again")
  halves(CARD_FRACTION)
  params.put_bool("WhiskersStartScreen", False, block=True)
  stage.layout._drive_start._read_at = None
  picture("start_setting_off")
  halves(0)
  params.put_bool("WhiskersStartScreen", True, block=True)
  ignition(False)
  text(True)
