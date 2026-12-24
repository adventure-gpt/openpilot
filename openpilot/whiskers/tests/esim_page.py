"""The real eSIM page, tapped through on a headless screen. The SIM chip, the modem and the pictures of the camera are made up; the rest is what runs on
the 3X. test_esim.py runs this in a process of its own."""
import time
import unittest
from unittest import mock

import raylib_nb as rl
import requests

from openpilot.cereal import messaging
from openpilot.common import qrcode
from openpilot.common.params import Params
from openpilot.common.tests.test_qrcode import LPA, make, render
from openpilot.common.version import terms_version, training_version
from openpilot.tools.whiskers.fake_esim import HOME, NEW, TRAVEL, WEBBING, FakeCamera, FakeSim, installed

params = Params()
params.put("HasAcceptedTerms", terms_version, block=True)
params.put("CompletedTrainingVersion", training_version, block=True)

from openpilot.selfdrive.ui.layouts.main import MainLayout, MainState
from openpilot.selfdrive.ui.layouts.settings.settings import PanelType
from openpilot.selfdrive.ui.ui_state import device, ui_state
from openpilot.selfdrive.ui.whiskers import esim
from openpilot.system.ui.lib.application import FontWeight, MouseEvent, MousePos, gui_app
from openpilot.system.ui.lib.cellular_manager import CellularManager
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.widgets.confirm_dialog import ConfirmDialog
from openpilot.system.ui.widgets.keyboard import ENTER_KEY, Keyboard
from openpilot.system.ui.widgets.label import gui_label

CODE = "LPA:1$rsp.example.com$ABC-123"


def fitting_label(rect, text, size=50, color=rl.WHITE, weight=FontWeight.NORMAL, **kwargs):
  """gui_label cuts off what doesn't fit. On this page nothing should be."""
  width = measure_text_cached(gui_app.font(weight), text, size).x
  assert width <= rect.width, f"cut off, {width:.0f} px in {rect.width:.0f}: {text}"
  gui_label(rect, text, size, color, weight, **kwargs)


def setUpModule():
  global layout, frames, pm, camera
  rl.set_config_flags(rl.ConfigFlags.FLAG_WINDOW_HIDDEN)
  gui_app.init_window("esim page", fps=20)
  layout, frames = MainLayout(), gui_app.render()
  pm, camera = messaging.PubMaster(["deviceState", "pandaStates"]), FakeCamera()


class TestPage(unittest.TestCase):
  def setUp(self):
    self.network, self.ignition = "wifi", False
    self.enterContext(mock.patch.object(esim, "gui_label", fitting_label))
    self.sim = self.enterContext(installed(FakeSim(WEBBING, HOME, TRAVEL, offers={CODE: NEW, LPA: NEW})))
    self.settings = layout._layouts[MainState.SETTINGS]
    network = self.settings._panels[PanelType.NETWORK].instance
    network._esim_panel = self.page = esim.EsimPanel()
    layout.open_settings(PanelType.NETWORK)
    self.run_frames(3)
    self.tap(network._esim_button)
    self.back = network._nav_button
    self.wait(lambda: self.page._rows or self.page._manager.is_euicc is False)

  def tearDown(self):
    self.sim.free.set()
    self.ignition = False
    self.run_frames(3)
    layout._set_mode_for_state()
    self.run_frames(3)
    assert gui_app.get_active_widget() is layout, "a dialog was left on the screen"
    assert self.camera_params() == (False, False)

  # *** what a finger and time do ***

  def run_frames(self, count: int = 1) -> None:
    for _ in range(count):
      state, pandas = messaging.new_message("deviceState", valid=True), messaging.new_message("pandaStates", 1, valid=True)
      state.deviceState.networkType = self.network
      state.deviceState.started = False
      pandas.pandaStates[0].pandaType, pandas.pandaStates[0].ignitionLine = "tres", self.ignition
      pm.send("deviceState", state)
      pm.send("pandaStates", pandas)
      ui_state.update()
      next(frames)

  def wait(self, condition, what: str = "") -> None:
    deadline = time.monotonic() + 15
    while not condition():
      assert time.monotonic() < deadline, f"still waiting: {what or self.said()}"
      self.run_frames()
      time.sleep(0.005)

  def tap(self, widget) -> None:
    assert widget.rect.width > 0, "it was never drawn"
    x, y = widget.rect.x + widget.rect.width / 2, widget.rect.y + widget.rect.height / 2
    assert 0 < x < gui_app.width and 0 < y < gui_app.height, "it isn't on the screen"
    for down in (True, False):
      gui_app._mouse._events.append(MouseEvent(MousePos(x, y), 0, down, not down, down, time.monotonic()))
      self.run_frames()
    self.run_frames()

  def type(self, *keys: str) -> None:
    for key in keys:
      self.tap(self.dialog(Keyboard)._all_keys[key])

  def dialog(self, kind=ConfirmDialog):
    dialog = gui_app.get_active_widget()
    assert isinstance(dialog, kind), f"{type(dialog).__name__} instead of {kind.__name__}: {self.said()}"
    self.run_frames()
    return dialog

  def said(self) -> str:
    dialog = gui_app.get_active_widget()
    return dialog._label._text if isinstance(dialog, ConfirmDialog) else type(dialog).__name__

  def confirm(self) -> None:
    self.tap(self.dialog()._confirm_button)

  def cancel(self) -> None:
    self.tap(self.dialog()._cancel_button)

  def row(self, profile):
    return next(row for row in self.page._rows if row.profile.iccid == profile.iccid)

  def finish(self) -> None:
    self.wait(lambda: self.page._task is None and self.page._waiting is None, "the chip")
    self.run_frames(2)

  def names(self) -> list[tuple[str, bool]]:
    return [(row.profile.nickname or row.profile.provider, row.profile.enabled) for row in self.page._rows]

  def camera_params(self) -> tuple[bool, bool]:
    return params.get_bool("IsDriverViewEnabled"), params.get_bool("DisableDriverCameraIR")

  def install(self, code: str = CODE) -> None:
    self.tap(self.page._type_button)
    keyboard = self.dialog(Keyboard)
    keyboard.set_text(code)
    self.type(ENTER_KEY)

  # *** tests ***

  def test_looking_changes_nothing(self):
    assert self.names() == [("Webbing", True), ("Home Plan", False), ("Example Travel", False)]
    webbing = self.row(WEBBING)
    assert webbing.use is None and webbing.rename is None and webbing.delete is None, "in use, and it stays as it came"
    self.run_frames(30)
    self.tap(self.back)
    self.run_frames(5)
    assert not self.page._visible and self.page._tick not in gui_app._nav_stack_ticks, "the chip is only asked while the page is shown"
    assert self.sim.done == [] and self.sim.notified == 0 and self.camera_params() == (False, False)

  def test_switch(self):
    self.tap(self.row(HOME).use)
    assert "Home Plan" in self.said()
    self.cancel()
    assert self.sim.done == [] and self.page._task is None
    self.sim.free.clear()
    self.tap(self.row(HOME).use)
    self.confirm()
    assert self.page._task.title == "Switching to Home Plan"
    assert device.interactive_timeout == esim.HOLD_SCREEN
    self.tap(self.row(TRAVEL).use)
    self.tap(self.row(TRAVEL).delete)
    assert gui_app.get_active_widget() is layout, "one thing at a time"
    self.sim.free.set()
    self.finish()
    assert self.sim.done == [("switch", HOME.iccid)] and self.sim.notified == 1
    assert self.names() == [("Webbing", False), ("Home Plan", True), ("Example Travel", False)]
    assert device.interactive_timeout == 30
    self.tap(self.row(WEBBING).use)
    self.confirm()
    self.finish()
    assert self.sim.get_active_profile() == WEBBING, "and back"

  def test_switch_works_without_internet(self):
    self.network = "none"
    self.run_frames(3)
    self.tap(self.row(HOME).use)
    self.confirm()
    self.finish()
    assert self.sim.done == [("switch", HOME.iccid)]

  def test_failed_switch(self):
    self.sim.error = RuntimeError("Failed to open ISD-R after retries")
    self.tap(self.row(HOME).use)
    self.confirm()
    self.finish()
    assert "chip doesn't answer" in self.said()
    self.confirm()
    self.wait(lambda: self.names()[0] == ("Webbing", True), "what the chip really uses")
    assert self.sim.done == []

  def test_delete(self):
    self.tap(self.row(TRAVEL).delete)
    assert "Example Travel" in self.said()
    self.cancel()
    assert self.sim.done == []
    self.tap(self.row(TRAVEL).delete)
    self.confirm()
    self.finish()
    assert self.sim.done == [("delete", TRAVEL.iccid)] and self.sim.notified == 1
    assert self.names() == [("Webbing", True), ("Home Plan", False)]

  def test_delete_is_refused(self):
    self.network = "none"
    self.run_frames(3)
    self.tap(self.row(HOME).delete)
    assert "no internet" in self.said()
    self.confirm()
    self.network = "wifi"
    self.tap(self.row(HOME).use)
    self.confirm()
    self.finish()
    self.tap(self.row(HOME).delete)
    assert "in use" in self.said()
    self.confirm()
    assert self.sim.done == [("switch", HOME.iccid)] and self.row(WEBBING).delete is None

  def test_rename(self):
    self.tap(self.row(HOME).rename)
    assert self.dialog(Keyboard).text == "Home Plan"
    self.type("a", "b", ENTER_KEY)
    self.finish()
    assert self.sim.done == [("rename", HOME.iccid, "Home Planab")]
    self.tap(self.row(HOME).rename)
    self.dialog(Keyboard).set_text(" ")
    self.type(ENTER_KEY)
    self.finish()
    assert self.names()[1] == ("Example Mobile", False), "the carrier's name again"

  def test_type_a_code(self):
    self.tap(self.page._type_button)
    assert self.dialog(Keyboard).text == "LPA:1$"
    self.type("a", "b", ENTER_KEY)
    assert "carrier's server" in self.said()
    self.confirm()
    assert self.dialog(Keyboard).text == "LPA:1$ab", "to correct it"
    self.dialog(Keyboard).set_text(CODE)
    self.type(ENTER_KEY)
    assert "rsp.example.com" in self.said()
    self.cancel()
    assert self.sim.done == [] and self.page._task is None, "not without a yes"
    self.install()
    self.confirm()
    self.finish()
    assert self.sim.done == [("download", CODE)] and self.sim.notified == 1
    assert "Example Wireless is installed" in self.said()
    self.cancel()
    assert self.names()[0] == ("Webbing", True) and self.names()[-1] == ("Example Wireless", False)
    assert self.page._typed == "", "the code is of no more use"

  def test_use_the_new_one_now(self):
    self.install()
    self.confirm()
    self.finish()
    self.confirm()
    self.finish()
    assert self.sim.done == [("download", CODE), ("switch", NEW.iccid)]
    assert self.names()[0] == ("Webbing", False) and self.names()[-1] == ("Example Wireless", True)

  def test_install_errors(self):
    for error, expected in ((RuntimeError("This eSIM profile is already installed on this device."), "already on this device"),
                            (RuntimeError("This eSIM profile is already installed on another device. Please use a new QR code."), "used before"),
                            (requests.ConnectionError("Max retries exceeded with url: /gsma/rsp2"), "carrier's server doesn't answer"),
                            (RuntimeError("Confirmation code required but not provided"), "confirmation code"),
                            (TimeoutError("AT command timed out"), "chip doesn't answer")):
      self.sim.error = error
      self.install()
      self.confirm()
      self.finish()
      assert expected in self.said(), (error, self.said())
      self.confirm()
    assert self.sim.done == [] and len(self.page._rows) == 3

  def test_no_internet(self):
    self.network = "none"
    self.run_frames(3)
    for button in (self.page._type_button, self.page._scan_button):
      self.tap(button)
      assert "no internet" in self.said()
      self.confirm()

  def test_scan(self):
    self.tap(self.page._scan_button)
    scan = self.dialog(esim.ScanDialog)
    assert self.camera_params() == (True, True), "the camera, without its light"
    something_else = b"https://example.com"
    not_esim = render(qrcode._Qr(2, something_else).modules, 7)
    camera.show(not_esim)

    def looking_at(code) -> None:
      camera.show(code)
      time.sleep(0.03)
    self.wait(lambda: looking_at(not_esim) or scan._message, "a code that is something else")
    assert "not an eSIM code" in scan._message and gui_app.get_active_widget() is scan
    self.wait(lambda: looking_at(make(LPA, box=7)[1]) or gui_app.get_active_widget() is not scan, "the eSIM's code")
    assert "rsp.truphone.com" in self.said() and self.camera_params() == (False, False)
    self.cancel()
    # what was in front of the camera then must not count the next time
    self.tap(self.page._scan_button)
    again = self.dialog(esim.ScanDialog)
    self.run_frames(5)
    time.sleep(0.6)
    self.run_frames(5)
    assert gui_app.get_active_widget() is again and self.sim.done == []
    self.wait(lambda: looking_at(make(LPA, box=7)[1]) or gui_app.get_active_widget() is not again, "the eSIM's code")
    self.confirm()
    self.finish()
    assert self.sim.done == [("download", LPA)]
    self.cancel()

  def test_leave_the_scanner(self):
    self.tap(self.page._scan_button)
    self.tap(self.dialog(esim.ScanDialog)._cancel)
    assert gui_app.get_active_widget() is layout and self.camera_params() == (False, False)
    self.tap(self.page._scan_button)
    self.tap(self.dialog(esim.ScanDialog)._type)
    assert self.camera_params() == (False, False)
    self.tap(self.dialog(Keyboard)._cancel_button)
    assert gui_app.get_active_widget() is layout and self.sim.done == []

  def test_the_car_is_switched_on(self):
    """hardwared doesn't start driving while the camera is on for this, and nothing may cover the road."""
    for button, kind in ((self.page._scan_button, esim.ScanDialog), (self.page._type_button, Keyboard)):
      self.tap(button)
      self.dialog(kind)
      self.ignition = True
      self.run_frames(5)
      assert gui_app.get_active_widget() is layout and self.camera_params() == (False, False)
      for row in self.page._rows[1:]:
        self.tap(row.use)
      assert gui_app.get_active_widget() is layout, "not while the car is on"
      self.ignition = False
      self.run_frames(5)
    assert self.sim.done == []

  def test_the_screen_goes_off(self):
    self.tap(self.page._scan_button)
    self.dialog(esim.ScanDialog)
    layout._set_mode_for_state()  # what the timeout calls
    self.run_frames(3)
    assert gui_app.get_active_widget() is layout and layout._current_mode == MainState.HOME and self.camera_params() == (False, False)

  def test_the_page_is_left_during_an_installation(self):
    self.tap(self.page._type_button)
    self.dialog(Keyboard).set_text(CODE)
    self.type(ENTER_KEY)
    self.sim.free.clear()
    self.confirm()
    layout._set_mode_for_state()
    self.run_frames(5)
    self.sim.free.set()
    self.wait(lambda: self.page._task is None)
    self.run_frames(5)
    assert self.sim.done == [("download", CODE)] and gui_app.get_active_widget() is layout, "it goes on, and doesn't disturb"
    assert self.page._tick not in gui_app._nav_stack_ticks
    layout.open_settings(PanelType.NETWORK)
    self.run_frames(3)
    self.tap(self.settings._panels[PanelType.NETWORK].instance._esim_button)
    self.run_frames(3)
    assert "Example Wireless is installed" in self.said()
    self.cancel()


class TestOtherSims(unittest.TestCase):
  def test_notes(self):
    for sim, note in ((FakeSim(euicc=False), "can't hold eSIMs"), (FakeSim(), "no eSIM yet")):
      with installed(sim):
        page = esim.EsimPanel(CellularManager())
        page.show_event()
        self.addCleanup(page.hide_event)
        deadline = time.monotonic() + 5
        while page._manager.is_euicc is None and time.monotonic() < deadline:
          page._tick()
          time.sleep(0.01)
        assert note in page._note(), page._note()
        assert page._may_change() == sim.euicc

  def test_silent_chip(self):
    sim = FakeSim(WEBBING)
    sim.silent = True
    with installed(sim):
      page = esim.EsimPanel(CellularManager())
      page.show_event()
      self.addCleanup(page.hide_event)
      for _ in range(20):
        page._tick()
        time.sleep(0.01)
      assert page._note() == "Reading the SIM chip..." and not page._may_change()
      page._asked -= esim.SILENCE + 1
      assert "doesn't answer" in page._note()


if __name__ == "__main__":
  unittest.main()
