"""The Whiskers settings panel on the 3X: everything this fork adds, in tabs. Plain switches come from whiskers/features.py."""
from __future__ import annotations

from collections.abc import Callable
from enum import IntEnum

import raylib_nb as rl

from openpilot.common.params import Params
from openpilot.selfdrive.modeld.helpers import knav_path
from openpilot.selfdrive.navigation import destinations, offline_router, usual_routes
from openpilot.selfdrive.navigation.providers import DEFAULT_VALHALLA, param_str, valhalla_address
from openpilot.selfdrive.navigation.tight_turns import LIMIT_PARAM, angle_limit
from openpilot.selfdrive.navigation.tile_sources import candidates
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers.destination import PhoneDialog, may_type, open_search
from openpilot.selfdrive.ui.whiskers.feature_items import FeatureItems, FeaturesLayout
from openpilot.selfdrive.ui.whiskers.voice_row import VoiceModelRow
from openpilot.selfdrive.ui.whiskers.nav_text import display_text
from openpilot.selfdrive.ui.whiskers.research import ResearchLayout, ask, comma_state
from openpilot.selfdrive.ui.whiskers.setup_card import current_status, draw_steps
from openpilot.selfdrive.ui.whiskers.trip_preview import PreviewDialog
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.multilang import tr, tr_noop
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.widgets import DialogResult, Widget
from openpilot.system.ui.widgets.button import Button, ButtonStyle
from openpilot.system.ui.widgets.confirm_dialog import ConfirmDialog
from openpilot.system.ui.widgets.keyboard import Keyboard
from openpilot.system.ui.widgets.label import gui_label
from openpilot.system.ui.widgets.list_view import button_item, multiple_button_item, text_item, toggle_item
from openpilot.system.ui.widgets.option_dialog import MultiOptionDialog
from openpilot.system.ui.widgets.scroller_tici import Scroller
from openpilot.whiskers import comma_servers, road_memory, theme
from openpilot.whiskers.car_state import has_blind_spot_sensors
from openpilot.whiskers.factory_aeb import switched_off, understood
from openpilot.whiskers.features import Place
from openpilot.whiskers.hard_brake import can_brake_harder
from openpilot.whiskers.lane_change import turn_signals_supported
from openpilot.whiskers.model_guard import ModelGuard
from openpilot.whiskers.models import KNAV, KNAV_MEMORY, KNAV_STEER, MODES, STOCK, normalize_mode
from openpilot.whiskers.policy import FORK_NAME, FORK_VERSION

PROVIDERS = ("auto", "mapbox", "valhalla", "offline")
RESTART = tr_noop("Applies from the next drive.")


class NavigationLayout(Widget):
  def __init__(self):
    super().__init__()
    self._params = Params()
    self._map_source = ""
    self._destination = button_item(self._destination_title, lambda: tr("END ROUTE") if ui_state.nav_destination_set else tr("SEARCH"),
                                    self._destination_description, callback=self._on_destination,
                                    enabled=lambda: ui_state.navigation_enabled and (ui_state.nav_destination_set or may_type()))
    self._phone = button_item(lambda: tr("Set From Your Phone"), lambda: tr("SHOW CODE"),
                              lambda: tr("Search and set destinations from a phone on the same Wi-Fi network. No app or account needed."),
                              callback=lambda: gui_app.push_widget(PhoneDialog(self._params)), enabled=lambda: ui_state.navigation_enabled)
    self._recent = button_item(lambda: tr("Recent Destinations"), lambda: tr("CHOOSE"), callback=self._on_recent,
                               enabled=lambda: ui_state.navigation_enabled and bool(destinations.recents(self._params)))
    self._favorites = {slot: button_item(lambda s=slot: self._favorite_title(s), lambda s=slot: tr("GO") if self._favorite(s) else tr("SET"),
                                         lambda s=slot: self._favorite_description(s), callback=lambda s=slot: self._on_favorite(s),
                                         enabled=lambda s=slot: ui_state.navigation_enabled and (bool(self._favorite(s)) or may_type()))
                       for slot in destinations.FAVORITE_SLOTS}
    self._navigation = toggle_item(lambda: tr("Navigation"), lambda: tr("Turn-by-turn directions and the route map."),
                                self._params.get_bool("NavigationEnabled"), callback=self._on_enabled)
    self._provider = button_item(lambda: tr("Route Provider"), lambda: param_str(self._params, "NavRoutingProvider").upper() or "AUTO",
                                 self._provider_description, callback=self._on_provider)
    self._server = button_item(lambda: tr("Route Server"), lambda: tr("CHANGE"), self._server_description, callback=self._on_server,
                               enabled=lambda: may_type())
    self._maps = text_item(lambda: tr("Map Tiles"), lambda: self._map_source,
                           lambda: tr("Offline maps are used when a .pmtiles file is in /data/media/0/navigation, and Mapbox's where they end if that " +
                                      "is on and a token is set. Speed limits, stops, bypass lanes and offline address search need a .details.sqlite " +
                                      "file beside it, offline business search a .places.sqlite file. See docs/whiskerspilot/OFFLINE-MAPS.md."))
    self._preview = button_item(lambda: tr("Preview the Trip"), lambda: tr("SHOW"), lambda: tr(
      "The whole way on a map before you drive it: distance, arrival, turns the car may not make, tolls, other ways, and roadwork and weather " +
      "if that is on. Only while the car is stopped."), callback=lambda: gui_app.push_widget(PreviewDialog(self._params)),
      enabled=lambda: ui_state.navigation_enabled and ui_state.nav_destination_set and may_type())
    self._forget = button_item(lambda: tr("Usual Routes"), lambda: tr("FORGET"),
                               lambda: tr("Deletes the ways that were learned from your drives. Nothing else is deleted."), callback=self._on_forget)
    self._forget_roads = button_item(lambda: tr("Learned Roads"), lambda: tr("FORGET"), lambda: tr(
      "Deletes what this device remembers of the roads you drive: the last drive only, or everything. The recordings stay."), callback=self._on_forget_roads)
    self._features = FeatureItems(Place.NAVIGATION, self._params)
    self._voice_model = VoiceModelRow()
    self._scroller = Scroller([self._destination, self._preview, self._phone, *self._favorites.values(), self._recent, self._navigation, self._provider,
                               self._server, self._maps,
                               *self._features.items.values(), self._voice_model.item, self._forget, self._forget_roads], line_separator=True, spacing=0)

  # destination
  def _destination_title(self) -> str:
    current = destinations.current(self._params) if ui_state.nav_destination_set else None
    return display_text(destinations.label(current)) if current else tr("No Destination")

  def _destination_description(self) -> str:
    if not ui_state.navigation_enabled:
      return tr("Navigation is off. Its switch is further down on this page.")
    status = ui_state.nav_status
    if ui_state.nav_destination_set and status and status.get('state') == 'error':
      return tr("No route: ") + display_text('; '.join(status.get('errors') or []))
    if ui_state.nav_destination_set and status and status.get('state') == 'lost':
      return tr("Off the route, and no new one yet. The old one goes on where the car comes back to it.")
    if ui_state.nav_destination_set:
      return tr("The route starts when the car is on and has a GPS fix.")
    return tr("Search for an address or place. Typing is only available while the car is stopped.")

  def _go(self, place: dict):
    destinations.set_destination(self._params, place)
    ui_state.update_params()

  def _on_destination(self):
    if ui_state.nav_destination_set:
      destinations.clear_destination(self._params)
      ui_state.update_params()
    else:
      open_search(self._go)

  def _on_recent(self):
    places = destinations.recents(self._params)
    names = {f"{i + 1}. {display_text(destinations.label(p))}": p for i, p in enumerate(places)}
    dialog = MultiOptionDialog(tr("Recent destinations"), list(names))
    dialog._callback = lambda result: self._go(names[dialog.selection]) if result == DialogResult.CONFIRM and dialog.selection in names else None
    gui_app.push_widget(dialog)

  # favorites
  def _favorite(self, slot: str) -> dict | None:
    return destinations.favorites(self._params).get(slot)

  def _favorite_title(self, slot: str) -> str:
    return {'home': tr("Home"), 'work': tr("Work")}[slot]

  def _favorite_description(self, slot: str) -> str:
    place = self._favorite(slot)
    return display_text(destinations.label(place)) if place else tr("Not set.")

  def _on_favorite(self, slot: str):
    place = self._favorite(slot)
    if place:
      self._go(place)
    else:
      open_search(lambda p: destinations.set_favorite(self._params, slot, p), self._favorite_title(slot))

  def _on_forget_roads(self):
    choices = {tr("The last drive"): road_memory.forget_last_drive, tr("Everything"): road_memory.forget}
    dialog = MultiOptionDialog(tr("What should it forget?"), list(choices))
    dialog._callback = lambda result: choices[dialog.selection]() if result == DialogResult.CONFIRM and dialog.selection in choices else None
    gui_app.push_widget(dialog)

  def _on_forget(self):
    ask(tr("Forget the ways learned from your drives?"), tr("Forget"), usual_routes.forget)

  # setup
  def _on_enabled(self, state: bool):
    self._params.put_bool("NavigationEnabled", state, block=True)
    ui_state.update_params()

  def _on_provider(self):
    dialog = MultiOptionDialog(tr("Route provider"), list(PROVIDERS), param_str(self._params, "NavRoutingProvider") or "auto")
    dialog._callback = lambda result: self._params.put("NavRoutingProvider", dialog.selection, block=True) if result == DialogResult.CONFIRM else None
    gui_app.push_widget(dialog)

  def _provider_description(self) -> str:
    router = offline_router.installed()
    here = tr("The router on this device has the roads of {}.").format(router.made) if router else tr("There is no router on this device yet.")
    return tr("Auto uses Mapbox, with live traffic, if a token is set, and OpenStreetMap's free router (Valhalla) if there is none or it fails: your " +
              "own server, this device, then the public server. Valhalla asks only the route server below and this device. Offline asks nobody but " +
              "this device. Your position and destination are sent to the others.") + " " + here

  def _server_description(self) -> str:
    current = param_str(self._params, "NavValhallaUrl")
    public = not current or current.rstrip('/') == DEFAULT_VALHALLA
    return (tr("The free public OpenStreetMap server is used: {}.").format(DEFAULT_VALHALLA.removeprefix("https://")) if public
            else tr("Your server: {}").format(display_text(current))) + " " + tr(
      "You can run your own Valhalla server, see docs/whiskerspilot/MAP-DETAILS.md. Leave it empty for the public one.")

  def _on_server(self):
    keyboard = Keyboard(max_text_size=100, min_text_size=0)
    keyboard.set_title(tr("Route server"), tr("Address of a Valhalla server, empty for the public one"))
    current = param_str(self._params, "NavValhallaUrl")
    keyboard.set_text("" if current.rstrip('/') == DEFAULT_VALHALLA else current)

    def done(result: DialogResult):
      if result != DialogResult.CONFIRM:
        return
      try:
        url = valhalla_address(keyboard.text)
      except ValueError:
        gui_app.push_widget(ConfirmDialog(tr("That is not a server address. Nothing was changed."), tr("OK"), callback=lambda _: None))
        return
      self._params.put("NavValhallaUrl", url, block=True) if url else self._params.remove("NavValhallaUrl")

    keyboard.set_callback(done)
    gui_app.push_widget(keyboard)

  def show_event(self):
    super().show_event()
    ui_state.update_params()
    self._navigation.action_item.set_state(self._params.get_bool("NavigationEnabled"))
    sources = [name for name, _ in candidates(self._params)]
    first = sources[0] if sources else ""
    self._map_source = tr("Offline") if first.startswith("local:") else "Mapbox" if first == "mapbox" else tr("Your server") if first else tr("None")
    if len(sources) > 1 and sources[-1] == "mapbox":
      self._map_source += " + Mapbox"
    self._features.refresh()
    self._scroller.show_event()

  def _render(self, rect: rl.Rectangle):
    self._scroller.render(rect)


class DrivingLayout(Widget):
  # each model's name in the row's title, and in the list to choose from
  MODEL_NAMES = {"auto": (tr_noop("Auto"), tr_noop("Auto: route model while you have a destination")),
                 STOCK: (tr_noop("Stock"), tr_noop("Stock: never a route model")),
                 KNAV: (tr_noop("Route Always"), tr_noop("Route model for all driving")),
                 KNAV_MEMORY: (tr_noop("Newer, Longer Memory"), tr_noop("Auto with comma's newer route model: longer memory")),
                 KNAV_STEER: (tr_noop("Newer, Steering Only"), tr_noop("Auto with comma's newer route model: route changes steering only"))}
  NEWER_MODELS = (KNAV_MEMORY, KNAV_STEER)
  TURN_LIMITS = (0, 90, 135, 180)  # degrees at the steering wheel

  def __init__(self):
    super().__init__()
    self._params = Params()
    self._status: dict | None = None
    self._has_map = True
    self._shown_mode = self._mode()
    self._model = button_item(lambda: tr("Driving Model") + ": " + tr(self.MODEL_NAMES[self._shown_mode][0]), lambda: tr("CHOOSE"),
                              self._model_description, callback=self._on_model)
    self._dm = toggle_item(lambda: tr("Driver Monitoring"), lambda: tr(
      "Off in WhiskersPilot: no distraction alerts, lockout, or slowing for an unresponsive driver. You are the only monitor. " +
      "Turn on to use the standard driver monitoring.") + " " + tr(RESTART),
      self._params.get_bool("WhiskersDriverMonitoring"), callback=self._on_dm, enabled=ui_state.is_offroad)
    self._lane_changes = {param: toggle_item(title, description, self._params.get_bool(param),
                                             callback=lambda state, param=param: self._params.put_bool(param, state, block=True))
                          for param, title, description in (
      ("WhiskersAutoLaneChange", lambda: tr("Lane Change on Turn Signal"), self._auto_lane_change_description),
      ("WhiskersRouteLaneChange", lambda: tr("Lane Changes for Your Route"), self._route_lane_change_description),
      ("WhiskersTurnSignals", lambda: tr("Turn Signals for Your Route"), self._turn_signals_description))}
    self._tight_turns = multiple_button_item(
      lambda: tr("Tight Turn Warning"), self._tight_turns_description, [lambda limit=limit: f"{limit}°" if limit else tr("Off") for limit in self.TURN_LIMITS],
      self._turn_limit(), button_width=180, callback=lambda index: self._params.put(LIMIT_PARAM, self.TURN_LIMITS[index], block=True))
    self._strong_braking = toggle_item(lambda: tr("Stronger Emergency Braking"), self._strong_braking_description,
                                       self._params.get_bool("WhiskersStrongBraking"),
                                       callback=lambda state: self._params.put_bool("WhiskersStrongBraking", state, block=True),
                                       enabled=ui_state.is_offroad)
    self._factory_aeb = text_item(lambda: tr("The Car's Own Emergency Braking"), self._factory_aeb_state, self._factory_aeb_description)
    self._features = FeatureItems(Place.DRIVING, self._params)
    self._scroller = Scroller([
      self._factory_aeb,
      self._model,
      text_item(lambda: tr("Route Model"), self._model_status, lambda: tr("Whether the route-following model is ready, as of the last drive.")),
      *self._lane_changes.values(),
      self._tight_turns,
      self._strong_braking,
      *self._features.items.values(),
      self._dm,
    ], line_separator=True, spacing=0)

  def _mode(self) -> str:
    return normalize_mode(self._params.get("WhiskersDrivingModel"))

  def _model_description(self) -> str:
    return tr("Auto follows the route with comma's experimental route model while a destination is set, and uses the stock model otherwise. " +
              "A route model can steer into turns and exits, including wrong ones: watch every maneuver. " +
              "While it drives there is no time to look for stop signs and lights with the camera, so only the map knows them then. " +
              "comma's newer route models are too slow for the comma 3X, so they aren't listed on one. " +
              "Switching models only happens while WhiskersPilot is disengaged.") + " " + tr(RESTART)

  def _model_status(self) -> str:
    if self._status is None:
      return tr("Not run yet")
    if not self._status.get("knav_available"):
      return display_text(self._status.get("knav_error") or tr("Unavailable"))
    if self._status.get("choice_error"):
      return tr("Using the standard one: ") + display_text(self._status["choice_error"])
    return tr("Ready")

  def _offered(self) -> list[str]:
    """A newer model is only a choice where it was built, which it isn't on a 3X (see modeld's SConscript), and unless it crashed modeld too often."""
    def usable(model: str) -> bool:
      try:
        built = knav_path(model).stat().st_size >= 1024  # smaller: the build's note about why it couldn't
      except OSError:
        return False
      return built and not ModelGuard.gave_up(self._params, model)
    return [mode for mode in MODES if mode not in self.NEWER_MODELS or mode == self._mode() or usable(mode)]

  def _set_model(self, mode: str):
    def apply(result: DialogResult):
      if result == DialogResult.CONFIRM:
        self._params.put("WhiskersDrivingModel", mode, block=True)
        self._params.remove("WhiskersRouteModelGuard")  # choosing a model gives one that crashed another try
      self._shown_mode = self._mode()

    if mode == KNAV:
      gui_app.push_widget(ConfirmDialog(tr("Use the experimental route model for all driving, even without a route?"), tr("Use It"), callback=apply))
    elif mode in self.NEWER_MODELS:
      gui_app.push_widget(ConfirmDialog(tr("Use comma's newer route model on routes? It is an experiment that nobody has driven in this car."),
                                        tr("Use It"), callback=apply))
    else:
      apply(DialogResult.CONFIRM)

  def _on_model(self):
    modes = self._offered()
    names = [tr(self.MODEL_NAMES[mode][1]) for mode in modes]
    dialog = MultiOptionDialog(tr("Driving model"), names, names[modes.index(self._mode())])

    def chosen(result: DialogResult):
      if result == DialogResult.CONFIRM:
        self._set_model(modes[names.index(dialog.selection)])
    dialog._callback = chosen
    gui_app.push_widget(dialog)

  @staticmethod
  def _factory_aeb_state() -> str:
    if ui_state.CP is None or not understood(ui_state.CP):
      return tr("Not known")
    return tr("OFF, also when you drive") if switched_off(ui_state.CP) else tr("Not turned off")

  @staticmethod
  def _factory_aeb_description() -> str:
    return tr("While WhiskersPilot controls the gas and brake, this device turns off the car's radar, and with it the car's own emergency braking and " +
              "collision warning. They stay off until the car is switched off, also for somebody who drives by hand. To keep them, turn off " +
              "WhiskersPilot's gas and brake in Developer.") + " " + tr(RESTART)

  @staticmethod
  def _strong_braking_description() -> str:
    text = tr("WhiskersPilot brakes at up to 3.5 m/s², a firm stop. With this on it may brake at up to 6 m/s², close to a panic stop, but only when " +
              "nothing less avoids the car ahead; everything else drives as before. How your brakes answer to it has not been checked on a car: " +
              "try it on an empty lot first.") + " " + tr(RESTART)
    if ui_state.CP is not None and not can_brake_harder(ui_state.CP):
      text += " " + tr("It does nothing on your car as it is set up now: WhiskersPilot has to control the speed.")
    return text

  @staticmethod
  def _needs_blind_spot_sensors() -> str:
    if ui_state.CP is not None and not has_blind_spot_sensors(ui_state.CP):
      return " " + tr("WhiskersPilot can't read blind spot sensors on your car, so it still needs a nudge of the wheel.")
    return ""

  def _auto_lane_change_description(self) -> str:
    text = tr("Above 40 mph, your turn signal alone starts a lane change, without a nudge of the wheel. It waits for an empty blind spot and " +
              "a lane it can see, and moves one lane per signal. Steer the other way to cancel. To the left it still takes a nudge unless the map " +
              "shows a one-way road, such as a highway. Blind spot sensors don't see fast cars coming from far behind: signal only when it is safe.")
    if not self._has_map:
      text += " " + tr("No map is installed yet.")
    return text + self._needs_blind_spot_sensors()

  def _route_lane_change_description(self) -> str:
    return tr("When your route needs another lane, WhiskersPilot asks for your turn signal. A nudge of the wheel then starts the lane change, " +
              "one lane at a time. With Lane Change on Turn Signal it needs no nudge. Signal the other way to decline. It asks to move left only on " +
              "highways.") + self._needs_blind_spot_sensors()

  def _turn_signals_description(self) -> str:
    if ui_state.CP is not None and turn_signals_supported(ui_state.CP):
      return tr("WhiskersPilot puts your turn signal on for the route's turns and lane changes.")
    return tr("Reminds you to signal for the route's turns. WhiskersPilot has no known way to work your car's turn signals by itself.")

  def _turn_limit(self) -> int:
    """The button for the limit in use, or the closest one: over SSH it can be any number."""
    limit = angle_limit(self._params)
    return min(range(1, len(self.TURN_LIMITS)), key=lambda i: abs(self.TURN_LIMITS[i] - limit)) if limit else 0

  @staticmethod
  def _tight_turns_description() -> str:
    return tr("While WhiskersPilot steers, it tells you about 600 feet ahead of a turn on your route that it may not be able to make: you steer that one. " +
              "The number is how far the steering wheel has to turn. 90° is the careful choice and includes most corners in town; 180° leaves mostly " +
              "right turns. It only tells you, and never steers or brakes because of it. A turn without a warning can still be too tight.")

  def _on_dm(self, state: bool):
    def apply():
      if state or not self._params.get_bool("WhiskersCommaServers"):
        self._params.put_bool("WhiskersDriverMonitoring", state, block=True)
      else:
        comma_servers.disconnect(self._params)
      ui_state.update_params()
    if not state and self._params.get_bool("WhiskersCommaServers"):
      ask(tr("comma requires driver monitoring. Turn both off? Your new drives then go to WhiskersCloud again."), tr("Turn Off Both"), apply,
          lambda: self._dm.action_item.set_state(True))
    else:
      apply()

  def show_event(self):
    super().show_event()
    self._status = self._params.get("WhiskersModelStatus")
    self._has_map = bool(candidates(self._params))
    self._shown_mode = self._mode()
    self._dm.action_item.set_state(self._params.get_bool("WhiskersDriverMonitoring"))
    self._strong_braking.action_item.set_state(self._params.get_bool("WhiskersStrongBraking"))
    self._tight_turns.action_item.set_selected_button(self._turn_limit())
    for param, item in self._lane_changes.items():
      item.action_item.set_state(self._params.get_bool(param))
    self._features.refresh()
    self._scroller.show_event()

  def _render(self, rect: rl.Rectangle):
    self._scroller.render(rect)


class SetupSteps(Widget):
  """The setup card's checklist, which leaves the home screen once it is done."""

  def __init__(self):
    super().__init__()
    self._params = Params()
    self.status = current_status(self._params)
    self.set_rect(rl.Rectangle(0, 0, 0, 660))

  def set_parent_rect(self, parent_rect: rl.Rectangle):
    super().set_parent_rect(parent_rect)
    self._rect.width = parent_rect.width

  def show_event(self):
    super().show_event()
    self.status = current_status(self._params)

  def _render(self, rect: rl.Rectangle):
    draw_steps(self.status.steps, rect.x + 20, rect.y + 40, rect.width - 40, rect.height - 60)


class SetupLayout(Widget):
  def __init__(self):
    super().__init__()
    self._params = Params()
    self._os_download = toggle_item(lambda: tr("Operating System Downloads"), lambda: tr(
      "WhiskersPilot updates come from GitHub. Now and then one needs a newer version of comma's operating system, which only comma's file " +
      "server has. Off: such an update waits and you get a message. On: the device downloads it. Nothing about you or the device is sent along. " +
      "A version that hasn't been tested on a comma 3X isn't downloaded either way."),
      self._params.get_bool("WhiskersOsDownload"), callback=lambda state: self._params.put_bool("WhiskersOsDownload", state, block=True))
    self._steps = SetupSteps()
    self._features = FeatureItems(Place.SETUP, self._params)
    self._scroller = Scroller([
      self._steps,
      self._os_download,
      *self._features.items.values(),
      text_item(lambda: tr("comma's Servers"), lambda: comma_state(self._params), lambda: tr(
        "While this is off, the device doesn't register with comma, sign in, or send it anything, so comma connect and prime don't work with it. " +
        "The Research tab can turn it on, with a switch for each thing it is used for.")),
    ], line_separator=True, spacing=0)

  def show_event(self):
    super().show_event()
    self._os_download.action_item.set_state(self._params.get_bool("WhiskersOsDownload"))
    self._features.refresh()
    self._scroller.show_event()

  def _render(self, rect: rl.Rectangle):
    self._scroller.render(rect)


class WhiskersTab(IntEnum):
  DRIVING = 0
  ALERTS = 1
  SCREEN = 2
  NAVIGATION = 3
  DRIVES = 4
  RESEARCH = 5
  SETUP = 6


class WhiskersLayout(Widget):
  """The logo and the name, the tabs below them, then the chosen tab."""
  LOGO_SIZE = 90
  HEADER_HEIGHT = 230
  TABS_TOP, TAB_HEIGHT, TAB_GAP, TAB_PADDING, TAB_FONT_SIZE = 118, 96, 12, 24, 40
  NAME_FONT_SIZE = 50
  PREVIEW_WIDTH = 400
  LABELS = {WhiskersTab.DRIVING: tr_noop("Driving"), WhiskersTab.ALERTS: tr_noop("Alerts"), WhiskersTab.SCREEN: tr_noop("Screen"),
            WhiskersTab.NAVIGATION: tr_noop("Navigation"), WhiskersTab.DRIVES: tr_noop("Drives"), WhiskersTab.RESEARCH: tr_noop("Research"),
            WhiskersTab.SETUP: tr_noop("Setup")}

  def __init__(self):
    super().__init__()
    self.tab = WhiskersTab.DRIVING
    self.tabs: dict[WhiskersTab, Widget] = {WhiskersTab.DRIVING: DrivingLayout(), WhiskersTab.ALERTS: FeaturesLayout(Place.ALERTS),
                                            WhiskersTab.SCREEN: FeaturesLayout(Place.SCREEN), WhiskersTab.NAVIGATION: NavigationLayout(),
                                            WhiskersTab.DRIVES: FeaturesLayout(Place.DRIVES), WhiskersTab.RESEARCH: ResearchLayout(),
                                            WhiskersTab.SETUP: SetupLayout()}
    self._logo = gui_app.texture(theme.LOGO, self.LOGO_SIZE, self.LOGO_SIZE)
    self._buttons = {tab: self._child(Button(lambda label=label: tr(label), lambda tab=tab: self.set_tab(tab), font_size=self.TAB_FONT_SIZE,
                                             text_padding=0, border_radius=50))
                     for tab, label in self.LABELS.items()}
    # beside the name, so that it is there on every tab
    self._preview = self._child(Button(lambda: tr("Drive Preview"), font_size=44, button_style=ButtonStyle.PRIMARY, border_radius=45))
    self._preview.set_enabled(ui_state.is_offroad)

  def set_preview_callback(self, callback: Callable[[], None] | None) -> None:
    self._preview.set_click_callback(callback)

  def tab_widths(self) -> list[float]:
    font = gui_app.font(FontWeight.MEDIUM)
    return [measure_text_cached(font, tr(label), self.TAB_FONT_SIZE).x + 2 * self.TAB_PADDING for label in self.LABELS.values()]

  def tabs_width(self) -> float:
    return sum(self.tab_widths()) + self.TAB_GAP * (len(self.LABELS) - 1)

  def set_tab(self, tab: WhiskersTab) -> None:
    if tab != self.tab:
      self.tabs[self.tab].hide_event()
      self.tab = tab
      self.tabs[tab].show_event()

  def show_event(self):
    super().show_event()
    self.tabs[self.tab].show_event()

  def hide_event(self):
    super().hide_event()
    self.tabs[self.tab].hide_event()

  def _render(self, rect: rl.Rectangle):
    rl.draw_texture_v(self._logo, rl.Vector2(rect.x + 20, rect.y + 8), rl.WHITE)
    x = rect.x + 20 + self.LOGO_SIZE + 26
    name_width = measure_text_cached(gui_app.font(FontWeight.BOLD), FORK_NAME, self.NAME_FONT_SIZE).x
    gui_label(rl.Rectangle(x, rect.y + 18, name_width + 10, 70), FORK_NAME, self.NAME_FONT_SIZE, theme.TEXT, FontWeight.BOLD)
    gui_label(rl.Rectangle(x + name_width + 28, rect.y + 24, 400, 64), FORK_VERSION, 38, theme.SOFT)
    self._preview.render(rl.Rectangle(rect.x + rect.width - 20 - self.PREVIEW_WIDTH, rect.y + 8, self.PREVIEW_WIDTH, 92))
    left = rect.x + 20
    for (tab, button), width in zip(self._buttons.items(), self.tab_widths(), strict=True):
      button.set_button_style(ButtonStyle.PRIMARY if tab == self.tab else ButtonStyle.NORMAL)
      button.render(rl.Rectangle(left, rect.y + self.TABS_TOP, width, self.TAB_HEIGHT))
      left += width + self.TAB_GAP
    self.tabs[self.tab].render(rl.Rectangle(rect.x, rect.y + self.HEADER_HEIGHT, rect.width, rect.height - self.HEADER_HEIGHT))


assert tuple(DrivingLayout.MODEL_NAMES) == MODES
