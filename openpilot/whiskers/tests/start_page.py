"""The driving screen before the car is driven, tapped through on a headless screen. test_drive_start.py runs this in a process of its own."""
import time
import unittest
from unittest import mock

import raylib_nb as rl

from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.version import terms_version, training_version

params = Params()
params.put("HasAcceptedTerms", terms_version, block=True)
params.put("CompletedTrainingVersion", training_version, block=True)
params.put_bool("NavigationEnabled", True, block=True)

from openpilot.selfdrive.navigation import destinations
from openpilot.selfdrive.navigation.geocode import GeocodeError, Place
from openpilot.selfdrive.ui.layouts.home import HomeLayoutState
from openpilot.selfdrive.ui.layouts.main import MainLayout, MainState
from openpilot.selfdrive.ui.layouts.settings.settings import PanelType
from openpilot.selfdrive.ui.ui_state import device, ui_state
from openpilot.selfdrive.ui.whiskers import destination, home_card, nav_panel
from openpilot.selfdrive.ui.whiskers.destination import PhoneDialog, ResultsDialog, SearchKeyboard
from openpilot.selfdrive.ui.whiskers.onroad import CARD_FRACTION, PANEL_FRACTION, WhiskersRoadView
from openpilot.system.ui.lib.application import MouseEvent, MousePos, gui_app
from openpilot.system.ui.widgets import DialogResult
from openpilot.system.ui.widgets.keyboard import ENTER_KEY, Keyboard
from openpilot.whiskers.tests.test_dm_off import sonata_cp

PARK = destinations.make_place(32.7317, -117.1465, "Balboa Park", "San Diego")
OFFICE = destinations.make_place(32.7157, -117.1611, "1549 El Prado", "San Diego")
layout: MainLayout
view: WhiskersRoadView


def setUpModule():
  global layout, frames, pm, view
  rl.set_config_flags(rl.ConfigFlags.FLAG_WINDOW_HIDDEN)
  gui_app.init_window("start screen", fps=20)
  layout, frames = MainLayout(), gui_app.render()
  device.set_override_interactive_timeout(99999)
  pm = messaging.PubMaster(["deviceState", "pandaStates", "carState", "selfdriveState", "navInstruction"])
  view = layout._layouts[MainState.ONROAD]


class TestPage(unittest.TestCase):
  def setUp(self):
    self.ignition, self.gear, self.speed, self.critical, self.routing = False, "park", 0.0, False, False
    destinations.clear_destination(params)
    destinations.set_favorite(params, "home", PARK)
    destinations.set_favorite(params, "work", OFFICE)
    params.put_bool("WhiskersStartScreen", True, block=True)
    ui_state.update_params()
    self.run_frames(3)
    assert layout._current_mode == MainState.HOME

  def tearDown(self):
    while gui_app.get_active_widget() is not layout:
      gui_app.pop_widget()

  # *** what the car, a finger and time do ***

  def run_frames(self, count: int = 1) -> None:
    for _ in range(count):
      state, pandas = messaging.new_message("deviceState", valid=True), messaging.new_message("pandaStates", 1, valid=True)
      state.deviceState.started = self.ignition
      pandas.pandaStates[0].pandaType, pandas.pandaStates[0].ignitionLine = "tres", self.ignition
      pm.send("deviceState", state)
      pm.send("pandaStates", pandas)
      if self.ignition:
        car, selfdrive, nav = (messaging.new_message(s, valid=True) for s in ("carState", "selfdriveState", "navInstruction"))
        car.carState.vEgo, car.carState.gearShifter = self.speed, self.gear
        if self.critical:
          selfdrive.selfdriveState.alertText1, selfdrive.selfdriveState.alertSize = "TAKE CONTROL IMMEDIATELY", "full"
          selfdrive.selfdriveState.alertStatus = "critical"
        nav.valid = self.routing
        pm.send("carState", car)
        pm.send("selfdriveState", selfdrive)
        pm.send("navInstruction", nav)
      ui_state.update()
      next(frames)

  def wait(self, what: str, condition) -> None:
    deadline = time.monotonic() + 20
    while not condition():
      assert time.monotonic() < deadline, f"still waiting for {what}"
      self.run_frames()
      time.sleep(0.005)

  def touch(self, x: float, y: float) -> None:
    for down in (True, False):
      gui_app._mouse._events.append(MouseEvent(MousePos(x, y), 0, down, not down, down, time.monotonic()))
      self.run_frames()
    self.run_frames(2)

  def tap(self, widget) -> None:
    assert widget.rect.width > 0, "it was never drawn"
    self.touch(widget.rect.x + widget.rect.width / 2, widget.rect.y + widget.rect.height / 2)

  def switch_on(self) -> None:
    self.ignition = True
    self.wait("the road", lambda: layout._current_mode == MainState.ONROAD)
    self.run_frames(3)

  def switch_off(self) -> None:
    self.ignition, self.gear, self.speed = False, "park", 0.0
    self.wait("the home screen", lambda: layout._current_mode == MainState.HOME)
    self.run_frames(3)

  def pull_away(self) -> None:
    self.gear, self.speed = "drive", 3.0
    self.wait("the drive", lambda: layout._drive_start.driving)
    self.run_frames(3)

  def current(self) -> dict | None:
    return params.get("NavDestination")

  # *** what is on the screen ***

  def card(self) -> bool:
    if view._card_rect is None:
      return False
    assert view._panel_rect is None and abs(view._card_rect.width - view.rect.width * CARD_FRACTION) < 1
    return True

  def map(self) -> bool:
    if view._panel_rect is None:
      return False
    assert view._card_rect is None and abs(view._panel_rect.width - view.rect.width * PANEL_FRACTION) < 1
    return True

  def whole(self) -> bool:
    return view._card_rect is None and view._panel_rect is None and abs(view._content_rect.width - (view.rect.width - 60)) < 1

  # *** where to? ***

  def test_a_favorite_before_driving(self):
    self.switch_on()
    assert self.card()
    self.tap(view.card._favorites["work"])
    assert self.current()["place_name"] == OFFICE["place_name"] and self.map(), "the map, before leaving"
    self.routing = True
    self.pull_away()
    assert self.map()
    self.gear, self.speed = "park", 0.0
    self.run_frames(10)
    assert self.map(), "a stop changes nothing"

  def test_without_a_destination(self):
    self.switch_on()
    self.pull_away()
    assert self.whole()
    for self.gear, self.speed in (("drive", 0.0), ("park", 0.0), ("reverse", 1.0), ("drive", 1.0)):
      self.run_frames(5)
      assert self.whole(), f"{self.gear} at {self.speed}"
    destinations.set_destination(params, PARK)  # from the phone, on the way
    self.wait("the map", self.map)
    destinations.clear_destination(params)
    self.wait("the road alone", self.whole)

  def test_backing_out(self):
    self.switch_on()
    self.gear, self.speed = "reverse", 3.0
    self.run_frames(30)
    assert self.card()
    self.tap(view.card._search)
    self.tap(view.card._phone)
    assert gui_app.get_active_widget() is layout, "nothing to type on while the car rolls"
    self.tap(view.card._favorites["home"])
    assert self.map() and self.current()["place_name"] == PARK["place_name"]

  def test_set_before_the_car_is_on(self):
    destinations.set_destination(params, PARK)
    ui_state.update_params()
    self.switch_on()
    assert self.map()

  def test_the_card_behind_the_map(self):
    self.switch_on()
    self.tap(view.card._favorites["home"])
    panel = view._panel_rect
    self.touch(panel.x + panel.width / 2, panel.y + panel.height / 2)
    assert self.card() and view.card._current is not None
    assert view._button_rect is None and not layout._sidebar.is_visible
    self.tap(view.card._map)
    assert self.map()
    self.touch(panel.x + panel.width / 2, panel.y + panel.height / 2)
    self.tap(view.card._search)  # it says End Route now
    assert self.current() is None and self.card() and view.card._current is None
    self.tap(view.card._favorites["work"])
    assert self.map() and self.current()["place_name"] == OFFICE["place_name"]
    self.touch(panel.x + panel.width / 2, panel.y + panel.height / 2)
    assert self.card()
    self.pull_away()
    assert self.map(), "looking at the card didn't put the map away for the drive"
    self.touch(panel.x + panel.width / 2, panel.y + panel.height / 2)
    assert self.whole() and view._button_rect is not None, "as always while driving"

  def test_from_the_phone(self):
    self.switch_on()
    self.tap(view.card._phone)
    assert isinstance(gui_app.get_active_widget(), PhoneDialog)
    self.run_frames(30)
    assert isinstance(gui_app.get_active_widget(), PhoneDialog), "it stays until the phone has chosen"
    destinations.set_destination(params, PARK)
    self.wait("the code to close by itself", lambda: gui_app.get_active_widget() is layout)
    self.run_frames(2)
    assert self.map()
    view.hidden = True
    self.run_frames(2)
    destinations.set_destination(params, OFFICE)  # another one, while the card shows the first
    self.wait("the card to say so", lambda: view.card._current["place_name"] == OFFICE["place_name"])
    destinations.clear_destination(params)
    self.wait("the card to ask again", lambda: view.card._current is None and self.card())

  def test_the_phone_ends_the_route(self):
    """Only a new destination closes the code: a route that ends, or the one that was already set, doesn't."""
    self.switch_on()
    self.tap(view.card._favorites["home"])
    view.hidden = True
    self.run_frames(2)
    self.tap(view.card._phone)
    dialog = gui_app.get_active_widget()
    assert isinstance(dialog, PhoneDialog)
    destinations.clear_destination(params)
    self.wait("the dialog to notice", lambda: dialog._before is None)
    assert gui_app.get_active_widget() is dialog
    self.tap(dialog._close)
    self.wait("the question", lambda: self.card() and view.card._current is None)

  def test_the_camera_isnt_behind_the_card(self):
    self.switch_on()
    rect = view._card_rect
    for x, y in ((rect.x + 10, rect.y + 10), (rect.x + rect.width / 2, rect.y + 420), (rect.x + rect.width - 5, rect.y + rect.height - 5)):
      self.touch(x, y)
      assert not layout._sidebar.is_visible and self.card()
    self.touch(400, 500)
    assert layout._sidebar.is_visible and self.card() and view.rect.width == gui_app.width - 300
    self.touch(700, 500)
    assert not layout._sidebar.is_visible

  # *** search ***

  def search(self, answer) -> None:
    self.tap(view.card._search)
    keyboard = gui_app.get_active_widget()
    assert isinstance(keyboard, SearchKeyboard)
    keyboard.set_text("balboa park")
    with mock.patch.object(ResultsDialog.__init__, "__defaults__", (None, answer)):
      keyboard._key_callback(ENTER_KEY)
    self.run_frames(2)
    results = gui_app.get_active_widget()
    assert isinstance(results, ResultsDialog)
    self.wait("the answer", lambda: results.message != destination.tr("Searching..."))
    self.run_frames(2)

  def test_search(self):
    self.switch_on()
    self.search(lambda *args: [Place("Balboa Park", "San Diego", 32.7317, -117.1465, 900.0)])
    results = gui_app.get_active_widget()
    self.tap(results._scroller._items[0])
    assert gui_app.get_active_widget() is layout and self.map() and self.current()["place_name"] == "Balboa Park"

  def test_cancel(self):
    self.switch_on()
    self.tap(view.card._search)
    self.tap(gui_app.get_active_widget()._cancel_button)
    assert gui_app.get_active_widget() is layout and self.card() and self.current() is None

  def test_a_failed_search(self):
    def fail(*args):
      raise GeocodeError("no answer")
    self.switch_on()
    self.search(fail)
    assert "failed" in gui_app.get_active_widget().message
    self.tap(gui_app.get_active_widget()._cancel)
    assert self.card() and self.current() is None

  # *** the road comes first ***

  def open(self, what: str) -> None:
    if what == "results":
      self.search(lambda *args: [])
    else:
      self.tap(view.card._search if what == "keyboard" else view.card._phone)
    assert isinstance(gui_app.get_active_widget(), destination.COVERS)

  def test_moving_off_closes_it(self):
    for what in ("keyboard", "results", "phone"):
      with self.subTest(what):
        self.switch_on()
        self.open(what)
        self.gear, self.speed = "drive", 0.4
        self.run_frames(5)
        assert gui_app.get_active_widget() is not layout, "hardly rolling"
        self.speed = 0.6
        self.run_frames(2)
        assert gui_app.get_active_widget() is layout and self.card() and self.current() is None
        self.pull_away()
        assert self.whole()
        self.switch_off()

  def test_the_drive_starts_under_the_keyboard(self):
    self.switch_on()
    self.open("keyboard")
    with mock.patch.object(destination, "may_type", lambda: True):  # were it to stay
      self.pull_away()
      assert gui_app.get_active_widget() is not layout
    self.gear, self.speed = "drive", 0.0
    gui_app.pop_widget()
    self.run_frames(3)
    assert self.whole(), "the pull-away was missed"

  def test_a_critical_alert(self):
    self.switch_on()
    for what in ("keyboard", "results", "phone"):
      with self.subTest(what):
        self.open(what)
        self.critical = True
        self.run_frames(2)
        assert gui_app.get_active_widget() is layout and self.whole()
        self.critical = False
        self.run_frames(3)
        assert self.card()
    self.tap(view.card._favorites["home"])
    self.critical = True
    self.run_frames(2)
    assert self.whole()
    self.critical = False
    self.run_frames(2)
    assert self.map()

  def test_other_keyboards_stay(self):
    self.switch_on()
    keyboard = Keyboard()  # the one for a Wi-Fi password
    gui_app.push_widget(keyboard)
    self.speed = 0.6
    self.run_frames(3)
    assert gui_app.get_active_widget() is keyboard

  def test_closing_calls_nobody(self):
    calls: list[DialogResult] = []
    self.switch_on()
    self.open("keyboard")
    keyboard = gui_app.get_active_widget()
    keyboard.set_text("balboa park")
    keyboard.set_callback(calls.append)
    self.speed = 0.6
    self.run_frames(3)
    assert gui_app.get_active_widget() is layout and not calls

  def test_a_finger_on_the_card_as_it_goes(self):
    """The press was meant for what is no longer there: it does nothing when the card is back."""
    self.switch_on()
    rect = view.card._search.rect
    x, y = rect.x + rect.width / 2, rect.y + rect.height / 2
    gui_app._mouse._events.append(MouseEvent(MousePos(x, y), 0, True, False, True, time.monotonic()))
    self.run_frames()
    destinations.set_destination(params, PARK)
    ui_state.update_params()
    self.run_frames(2)
    assert self.map()
    gui_app._mouse._events.append(MouseEvent(MousePos(x, y), 0, False, True, False, time.monotonic()))
    self.run_frames(2)
    self.touch(x, y)  # on the map: the card comes with the finger where End Route is
    assert self.card() and self.current() is not None

  # *** settings, and failures ***

  def test_switched_on_in_the_settings(self):
    layout.open_settings(PanelType.DEVICE)
    self.run_frames(3)
    self.switch_on()
    assert self.card()

  def test_settings_before_driving(self):
    """They aren't taken away, and what is behind them is right when they close."""
    self.switch_on()
    layout.open_settings(PanelType.DEVICE)
    self.run_frames(10)
    assert layout._current_mode == MainState.SETTINGS
    layout._set_mode_for_state()  # as after ten seconds without a touch
    self.run_frames(3)
    assert self.card()
    layout.open_settings(PanelType.DEVICE)
    self.pull_away()
    layout._set_mode_for_state()
    self.run_frames(3)
    assert self.whole()

  def test_the_cars_own_emergency_braking(self):
    """Said until the car is driven, in the place of no alert, and only if it is off."""
    self.addCleanup(setattr, ui_state, "CP", ui_state.CP)
    for long_control in (True, False):
      with self.subTest(long_control), mock.patch.object(view, "_draw_aeb_note", wraps=view._draw_aeb_note) as drawn:
        ui_state.CP = sonata_cp()
        ui_state.CP.openpilotLongitudinalControl = long_control
        self.switch_on()
        drawn.reset_mock()
        self.run_frames(2)
        assert drawn.called == long_control
        self.critical = True
        self.run_frames(2)
        drawn.reset_mock()
        self.run_frames(2)
        assert not drawn.called
        self.critical = False
        self.pull_away()
        drawn.reset_mock()
        self.run_frames(2)
        assert not drawn.called
      self.switch_off()

  def test_a_failing_card_costs_no_road(self):
    """Not even a restart of the screen: three of those would put every setting back."""
    drive_start = layout._drive_start
    self.addCleanup(setattr, drive_start, "_failed", False)
    for broken in ("show_event", "_render"):
      with self.subTest(broken), mock.patch.object(type(view.card), broken, side_effect=RuntimeError), \
           mock.patch.object(drive_start, "fail", wraps=drive_start.fail) as fail:
        self.switch_on()
        assert self.whole() and fail.call_count == 1
        self.gear, self.speed = "drive", 8.0
        self.run_frames(5)
        assert self.whole() and fail.call_count == 1
      self.switch_off()
      drive_start._failed = False
    self.switch_on()
    assert self.card(), "and the next start has it again"

  def test_a_saved_place_that_cant_be_read(self):
    params.put("NavFavorites", {"home": {"place_name": "no coordinates"}}, block=True)
    self.addCleanup(setattr, layout._drive_start, "_failed", False)
    self.switch_on()
    self.tap(view.card._favorites["home"])
    assert self.whole() and layout._drive_start._failed and self.current() is None

  # *** the end of a drive, and the next one ***

  def test_arriving(self):
    destinations.set_destination(params, PARK)
    ui_state.update_params()
    self.switch_on()
    self.routing = True
    self.pull_away()
    assert self.map()
    destinations.clear_destination(params)  # as navd does
    self.routing, self.gear, self.speed = False, "park", 0.0
    self.wait("the road alone", self.whole)

  def test_every_ignition(self):
    self.switch_on()
    self.pull_away()
    self.switch_off()
    self.switch_on()
    assert self.card()

  def test_the_card_is_new_every_time(self):
    """After a start without a drive too: with the favorites of now, and without a touch from before."""
    with mock.patch.object(view.card, "show_event", wraps=view.card.show_event) as shown:
      for count in (1, 2):
        self.switch_on()
        assert self.card() and shown.call_count == count
        self.switch_off()

  def test_the_small_card_at_home(self):
    """With two rows of buttons nothing is written behind them: "Directions and route following" looked out between them."""
    home = layout._layouts[MainState.HOME]
    card = home._navigation_card
    self.addCleanup(params.remove, "WhiskersSetupLater")
    params.remove("WhiskersSetupLater")
    for places in (0, 1, 2):
      for slot, place in (("home", PARK), ("work", OFFICE)):
        destinations.set_favorite(params, slot, place if ("home", "work").index(slot) < places else None)
      home._refresh()
      home._set_state(HomeLayoutState.HOME)  # and not the alerts
      with mock.patch.object(home_card, "draw_paragraphs", wraps=home_card.draw_paragraphs) as drawn:
        self.run_frames(2)
      assert 0 < card.rect.height < 600, "the setup card is beside it"
      bottoms = [c.args[5] for c in drawn.call_args_list if c.args[1] >= card.rect.x and c.args[2] < card.rect.y + card.rect.height]
      assert bottoms and max(bottoms) <= card._search.rect.y < card._search.rect.y + card._search.rect.height <= card.rect.y + card.rect.height

  def test_waiting_for_gps_is_said_once(self):
    """By the banner before the route is there, and in place of the map when the position is lost on the way."""
    def said() -> int:
      with mock.patch.object(nav_panel, "_label", wraps=nav_panel._label) as label:
        self.run_frames()
      return [c.args[1] for c in label.call_args_list].count("Waiting for GPS")
    self.switch_on()
    self.tap(view.card._favorites["home"])
    assert self.map() and said() == 1
    self.routing = True
    self.wait("the route", lambda: ui_state.sm.valid["navInstruction"])
    self.pull_away()
    assert self.map() and said() == 1

  def test_the_banner_says_all_of_it(self):
    """"The old one stays on th...": on 2026-12-30 that was in the car, and the most important words were cut off."""
    self.switch_on()
    self.pull_away()
    panel = view.navigation
    font = nav_panel.gui_app.font(nav_panel.FontWeight.NORMAL)
    states = {"none": None, "lost": {"state": "lost"}, "error": {"state": "error", "errors": ["no routing provider available"]}}
    for name, status in states.items():
      with mock.patch.object(ui_state, "nav_status", status), mock.patch.object(ui_state, "nav_destination_set", name != "none"), \
           mock.patch.object(nav_panel, "latest_gps_source", return_value="gpsLocation"):  # fmt: skip
        for width in (907, 1080):
          text, lines = panel._idle_text()[1], panel._idle_lines(width - 2 * nav_panel.MARGIN)
          self.assertEqual(" ".join(lines), text, name)
          self.assertLessEqual(max(nav_panel.measure_text_cached(font, line, 40).x for line in lines), width - 2 * nav_panel.MARGIN, name)
          self.assertLessEqual(len(lines), 2, name)

  def test_a_failed_route(self):
    self.switch_on()
    self.tap(view.card._favorites["home"])
    params.put("NavStatus", {"state": "error", "provider": None, "errors": ["no routing provider available"]}, block=True)
    ui_state.update_params()
    self.addCleanup(params.remove, "NavStatus")
    self.run_frames(3)
    assert self.map(), "it says so before leaving"
    self.pull_away()
    assert self.map()

  def test_turned_off(self):
    params.put_bool("WhiskersStartScreen", False, block=True)
    layout._drive_start._read_at = None
    self.switch_on()
    assert self.whole()
    params.put_bool("WhiskersStartScreen", True, block=True)
    layout._drive_start._read_at = None
    self.run_frames(3)
    assert self.card()
    params.put_bool("NavigationEnabled", False, block=True)
    self.addCleanup(params.put_bool, "NavigationEnabled", True, block=True)
    self.wait("navigation to be off", self.whole)


if __name__ == "__main__":
  unittest.main()
