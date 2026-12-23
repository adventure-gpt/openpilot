"""The Navigation and WhiskersPilot settings panels on the 3X."""
from __future__ import annotations

import raylib_nb as rl

from openpilot.common.params import Params
from openpilot.selfdrive.navigation import destinations
from openpilot.selfdrive.navigation.providers import param_str
from openpilot.selfdrive.navigation.tile_sources import candidates
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers.destination import PhoneDialog, may_type, open_search
from openpilot.selfdrive.ui.whiskers.nav_text import display_text
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.multilang import tr, tr_noop
from openpilot.system.ui.widgets import DialogResult, Widget
from openpilot.system.ui.widgets.confirm_dialog import ConfirmDialog
from openpilot.system.ui.widgets.list_view import button_item, multiple_button_item, text_item, toggle_item
from openpilot.system.ui.widgets.option_dialog import MultiOptionDialog
from openpilot.system.ui.widgets.scroller_tici import Scroller
from openpilot.whiskers.car_state import has_blind_spot_sensors
from openpilot.whiskers.hard_brake import can_brake_harder
from openpilot.whiskers.lane_change import turn_signals_supported
from openpilot.whiskers.models import KNAV, MODES, STOCK, normalize_mode
from openpilot.whiskers.policy import FORK_NAME, FORK_VERSION

PROVIDERS = ("auto", "valhalla", "mapbox")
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
    self._enabled = toggle_item(lambda: tr("Navigation"), lambda: tr("Turn-by-turn directions and the route map."),
                                self._params.get_bool("NavigationEnabled"), callback=self._on_enabled)
    self._provider = button_item(lambda: tr("Route Provider"), lambda: param_str(self._params, "NavRoutingProvider").upper() or "AUTO",
                                 lambda: tr("Auto uses Mapbox if a token is set, otherwise the public OpenStreetMap router (Valhalla). " +
                                            "Your position and destination are sent to the provider."), callback=self._on_provider)
    self._maps = text_item(lambda: tr("Map Tiles"), lambda: self._map_source,
                           lambda: tr("Offline maps are used when a .pmtiles file is in /data/media/0/navigation. See docs/whiskerspilot/NAVIGATION.md."))
    self._scroller = Scroller([self._destination, self._phone, *self._favorites.values(), self._recent, self._enabled, self._provider, self._maps],
                              line_separator=True, spacing=0)

  # destination
  def _destination_title(self) -> str:
    current = destinations.current(self._params) if ui_state.nav_destination_set else None
    return display_text(destinations.label(current)) if current else tr("No Destination")

  def _destination_description(self) -> str:
    status = ui_state.nav_status
    if ui_state.nav_destination_set and status and status.get('state') == 'error':
      return tr("No route: ") + display_text('; '.join(status.get('errors') or []))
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

  # setup
  def _on_enabled(self, state: bool):
    self._params.put_bool("NavigationEnabled", state, block=True)
    ui_state.update_params()

  def _on_provider(self):
    dialog = MultiOptionDialog(tr("Route provider"), list(PROVIDERS), param_str(self._params, "NavRoutingProvider") or "auto")
    dialog._callback = lambda result: self._params.put("NavRoutingProvider", dialog.selection, block=True) if result == DialogResult.CONFIRM else None
    gui_app.push_widget(dialog)

  def show_event(self):
    super().show_event()
    ui_state.update_params()
    self._enabled.action_item.set_state(self._params.get_bool("NavigationEnabled"))
    sources = [name for name, _ in candidates(self._params)]
    first = sources[0] if sources else ""
    self._map_source = tr("Offline") if first.startswith("local:") else tr("Your server") if first else tr("None")
    self._scroller.show_event()

  def _render(self, rect: rl.Rectangle):
    self._scroller.render(rect)


class WhiskersLayout(Widget):
  MODEL_LABELS = (tr_noop("Auto"), tr_noop("Stock"), tr_noop("Route"))

  def __init__(self):
    super().__init__()
    self._params = Params()
    self._status: dict | None = None
    self._has_map = True
    self._model = multiple_button_item(
      lambda: tr("Driving Model"), self._model_description, [lambda label=label: tr(label) for label in self.MODEL_LABELS],
      MODES.index(self._mode()), button_width=255, callback=self._on_model)
    self._dm = toggle_item(lambda: tr("Driver Monitoring"), lambda: tr(
      "Off in WhiskersPilot: no distraction alerts, lockout, or slowing for an unresponsive driver. You are the only monitor. " +
      "Turn on to use openpilot's driver monitoring.") + " " + tr(RESTART),
      self._params.get_bool("WhiskersDriverMonitoring"), callback=self._on_dm, enabled=ui_state.is_offroad)
    self._lane_changes = {param: toggle_item(title, description, self._params.get_bool(param),
                                             callback=lambda state, param=param: self._params.put_bool(param, state, block=True))
                          for param, title, description in (
      ("WhiskersAutoLaneChange", lambda: tr("Lane Change on Turn Signal"), self._auto_lane_change_description),
      ("WhiskersRouteLaneChange", lambda: tr("Lane Changes for Your Route"), self._route_lane_change_description),
      ("WhiskersTurnSignals", lambda: tr("Turn Signals for Your Route"), self._turn_signals_description))}
    self._strong_braking = toggle_item(lambda: tr("Stronger Emergency Braking"), self._strong_braking_description,
                                       self._params.get_bool("WhiskersStrongBraking"),
                                       callback=lambda state: self._params.put_bool("WhiskersStrongBraking", state, block=True),
                                       enabled=ui_state.is_offroad)
    self._os_download = toggle_item(lambda: tr("Operating System Downloads"), lambda: tr(
      "WhiskersPilot updates come from GitHub. Now and then one needs a newer version of comma's operating system, which only comma's file " +
      "server has. Off: such an update waits and you get a message. On: the device downloads it. Nothing about you or the device is sent along."),
      self._params.get_bool("WhiskersOsDownload"), callback=lambda state: self._params.put_bool("WhiskersOsDownload", state, block=True))
    self._scroller = Scroller([
      text_item(lambda: FORK_NAME, lambda: FORK_VERSION),
      self._model,
      text_item(lambda: tr("Route Model"), self._model_status, lambda: tr("Whether the route-following model is ready, as of the last drive.")),
      *self._lane_changes.values(),
      self._strong_braking,
      self._dm,
      text_item(lambda: tr("comma's Servers"), lambda: tr("Off"), lambda: tr(
        "This device doesn't register with comma, sign in, or send it anything, so comma connect and prime don't work with it. " +
        "There is no setting that turns this on.")),
      self._os_download,
    ], line_separator=True, spacing=0)

  def _mode(self) -> str:
    return normalize_mode(self._params.get("WhiskersDrivingModel"))

  def _model_description(self) -> str:
    return tr("Auto follows the route with comma's experimental route model while a destination is set, and uses the stock model otherwise. " +
              "The route model can steer into turns and exits, including wrong ones: watch every maneuver. " +
              "Switching models only happens while openpilot is disengaged.") + " " + tr(RESTART)

  def _model_status(self) -> str:
    if self._status is None:
      return tr("Not run yet")
    return tr("Ready") if self._status.get("knav_available") else display_text(self._status.get("knav_error") or tr("Unavailable"))

  def _on_model(self, index: int):
    mode = MODES[index]

    def apply(result: DialogResult):
      if result == DialogResult.CONFIRM:
        self._params.put("WhiskersDrivingModel", mode, block=True)
        self._params.remove("WhiskersRouteModelGuard")  # choosing a model gives one that crashed another try
      self._model.action_item.set_selected_button(MODES.index(self._mode()))

    if mode == KNAV:
      gui_app.push_widget(ConfirmDialog(tr("Use the experimental route model for all driving, even without a route?"), tr("Use It"), callback=apply))
    else:
      apply(DialogResult.CONFIRM)

  @staticmethod
  def _strong_braking_description() -> str:
    text = tr("openpilot brakes at up to 3.5 m/s², a firm stop. With this on it may brake at up to 6 m/s², close to a panic stop, but only when " +
              "nothing less avoids the car ahead; everything else drives as before. How your brakes answer to it has not been checked on a car: " +
              "try it on an empty lot first.") + " " + tr(RESTART)
    if ui_state.CP is not None and not can_brake_harder(ui_state.CP):
      text += " " + tr("It does nothing on your car as it is set up now: openpilot has to control the speed.")
    return text

  @staticmethod
  def _needs_blind_spot_sensors() -> str:
    if ui_state.CP is not None and not has_blind_spot_sensors(ui_state.CP):
      return " " + tr("openpilot can't read blind spot sensors on your car, so it still needs a nudge of the wheel.")
    return ""

  def _auto_lane_change_description(self) -> str:
    text = tr("Above 40 mph, your turn signal alone starts a lane change, without a nudge of the wheel. It waits for an empty blind spot and " +
              "a lane it can see, and moves one lane per signal. Steer the other way to cancel. To the left it still takes a nudge unless the map " +
              "shows a one-way road, such as a highway. Blind spot sensors don't see fast cars coming from far behind: signal only when it is safe.")
    if not self._has_map:
      text += " " + tr("No map is installed yet.")
    return text + self._needs_blind_spot_sensors()

  def _route_lane_change_description(self) -> str:
    return tr("When your route needs another lane, openpilot asks for your turn signal and then changes lanes by itself, one lane at a time. " +
              "Signal the other way to decline. It moves left for the route only on highways.") + self._needs_blind_spot_sensors()

  def _turn_signals_description(self) -> str:
    if ui_state.CP is not None and turn_signals_supported(ui_state.CP):
      return tr("openpilot puts your turn signal on for the route's turns and lane changes.")
    return tr("Reminds you to signal for the route's turns. openpilot has no known way to work your car's turn signals by itself.")

  def _on_dm(self, state: bool):
    self._params.put_bool("WhiskersDriverMonitoring", state, block=True)
    ui_state.update_params()

  def show_event(self):
    super().show_event()
    self._status = self._params.get("WhiskersModelStatus")
    self._has_map = bool(candidates(self._params))
    self._model.action_item.set_selected_button(MODES.index(self._mode()))
    self._dm.action_item.set_state(self._params.get_bool("WhiskersDriverMonitoring"))
    self._os_download.action_item.set_state(self._params.get_bool("WhiskersOsDownload"))
    self._strong_braking.action_item.set_state(self._params.get_bool("WhiskersStrongBraking"))
    for param, item in self._lane_changes.items():
      item.action_item.set_state(self._params.get_bool(param))
    self._scroller.show_event()

  def _render(self, rect: rl.Rectangle):
    self._scroller.render(rect)


assert MODES == ("auto", STOCK, KNAV)
