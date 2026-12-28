"""The drive preview, tapped through on a headless screen with the recording that is installed. test_drive_preview.py runs this in a process of its own."""
import gc
import socket
import tempfile
import threading
import time
import unittest
import weakref
from pathlib import Path
from typing import Any
from unittest import mock

import raylib_nb as rl

from openpilot.cereal import messaging
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.version import terms_version, training_version

params = Params()
params.put("HasAcceptedTerms", terms_version, block=True)
params.put("CompletedTrainingVersion", training_version, block=True)

from openpilot.selfdrive.ui.layouts.main import MainLayout, MainState
from openpilot.selfdrive.ui.layouts.settings.settings import PanelType
from openpilot.selfdrive.ui.ui_state import UIState, device, ui_state
from openpilot.selfdrive.ui.whiskers import drive_preview
from openpilot.selfdrive.ui.whiskers.settings import WhiskersTab
from openpilot.system.ui.lib.application import MouseEvent, MousePos, gui_app
from openpilot.whiskers.drive_preview import FILES, Recording

WITHOUT, WITH = False, True
layout: MainLayout
page: Any  # its parts are there only while it is open
whiskers: Any


def setUpModule():
  global layout, frames, pm, page, whiskers
  rl.set_config_flags(rl.ConfigFlags.FLAG_WINDOW_HIDDEN)
  gui_app.init_window("drive preview", fps=20)
  layout, frames = MainLayout(), gui_app.render()
  pm, page = messaging.PubMaster(["deviceState", "pandaStates"]), layout._preview_layout
  whiskers = layout._settings_layout._panels[PanelType.WHISKERS].instance


class TestPage(unittest.TestCase):
  def setUp(self):
    self.ignition, self.faults_expected = False, False
    self.log = self.enterContext(mock.patch.object(drive_preview.cloudlog, "exception"))
    layout.open_settings(PanelType.WHISKERS)
    self.run_frames(3)

  def tearDown(self):
    self.ignition = False
    self.run_frames(3)
    layout._set_mode_for_state()
    self.run_frames(2)
    assert page.stage is None and page._recording is None
    assert self.log.called == self.faults_expected, self.log.call_args

  # *** what a finger and time do ***

  def run_frames(self, count: int = 1) -> None:
    for _ in range(count):
      state, pandas = messaging.new_message("deviceState", valid=True), messaging.new_message("pandaStates", 1, valid=True)
      state.deviceState.started = self.ignition
      pandas.pandaStates[0].pandaType, pandas.pandaStates[0].ignitionLine = "tres", self.ignition
      pm.send("deviceState", state)
      pm.send("pandaStates", pandas)
      ui_state.update()
      next(frames)

  def wait(self, what: str, condition) -> None:
    deadline = time.monotonic() + 30
    while not condition():
      assert time.monotonic() < deadline, f"still waiting for {what}"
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

  def open(self) -> None:
    self.tap(whiskers._preview)
    assert layout._current_mode == MainState.PREVIEW
    self.wait("the two pictures", lambda: page.failed or all(card.picture is not None for card in page._cards))

  def play(self, navigating: bool) -> None:
    self.open()
    assert not page.failed
    self.tap(page._cards[navigating])
    assert page.playing and page.stage.navigating == navigating and page.stage.playback.playing
    self.wait("it to play", lambda: page.stage.playback.position > 0.3)

  def pause_at(self, seconds: float) -> None:
    page.stage.playback.playing = False
    page.stage.playback.seek(seconds)
    self.wait(f"the picture at {seconds} s", lambda: page.stage._shown is not None and abs(page.stage._shown[0] - 20 * seconds) <= 1)
    self.run_frames(2)

  def texts(self) -> list[str]:
    """What is written on the screen."""
    written, draw = [], rl.draw_text_ex

    def note(font, text, *args):
      written.append(text)
      draw(font, text, *args)
    with mock.patch.object(rl, "draw_text_ex", note):
      self.run_frames()
    return written

  # *** what the operator does ***

  def test_the_button_is_on_every_tab(self):
    for tab in WhiskersTab:
      whiskers.set_tab(tab)
      self.run_frames(2)
      assert "Drive Preview" in self.texts(), tab
    whiskers.set_tab(WhiskersTab.DRIVING)

  def test_both_drives_show_the_real_driving_screen(self):
    self.play(WITHOUT)
    moments = (14.0, 30.0, 55.0)
    for navigating in (WITHOUT, WITH):
      page.choose(navigating)
      for seconds in moments:
        self.pause_at(seconds)
        messages, written = page.stage.messages, self.texts()
        speed = messages["carState"].vEgoCluster or messages["carState"].vEgo
        assert str(round(max(0.0, speed * CV.MS_TO_MPH))) in written, (navigating, seconds, written)
        assert "PREVIEW" in written
        assert ("Dove Street" in written) == navigating, (navigating, seconds, written)
        assert page.stage.view._hud_renderer.is_cruise_set
        assert not [text for text in written if "Unresponsive" in text or "Waiting" in text], written
        panel = page.stage.view._content_rect.width < gui_app.width * 0.7
        assert panel == navigating, "the map is beside the road only with a route"

  def test_switching_goes_on_from_the_same_moment(self):
    self.play(WITHOUT)
    self.pause_at(20.0)
    for navigating in (WITH, WITHOUT, WITH):
      self.tap(page._controls._choices[navigating])
      assert page.stage.navigating == navigating and page.stage._shown == (400, navigating)
      assert page.stage.messages.logMonoTime["modelV2"] // 50_000_000 == 400
      assert page.stage.messages.seen["navInstruction"] == navigating, "nothing of the other drive is left"

  def test_play_pause_and_again(self):
    self.play(WITH)
    self.tap(page._controls._play)
    assert not page.stage.playback.playing
    self.run_frames(5)  # a picture that was under way
    position, shown = page.stage.playback.position, page.stage._shown
    time.sleep(1.2)
    self.run_frames(3)
    assert (page.stage.playback.position, page.stage._shown) == (position, shown)
    assert "Dove Street" in self.texts() and page.stage.messages.alive["modelV2"], "nothing gets old while it stands still"
    self.tap(page._controls._play)
    self.wait("it to go on", lambda: page.stage.playback.position > position + 0.3)
    page.stage.playback.seek(59.5)
    page._controls_shown = False
    self.wait("the end", lambda: page.stage.playback.ended)
    self.run_frames(2)
    assert page._controls_shown and not page.stage.playback.playing, "at the end there is what plays it again"
    self.tap(page._controls._replay)
    assert page.stage.playback.playing
    self.wait("the start", lambda: page.stage._shown[0] < 40)
    self.tap(page._controls._play)

  def test_the_controls_come_and_go(self):
    self.play(WITHOUT)
    assert page._controls_shown
    with mock.patch.object(drive_preview, "CONTROLS_SHOWN", 0.05):
      time.sleep(0.1)
      self.run_frames(2)
      assert not page._controls_shown, "they leave by themselves"
    self.tap(page._picture_area)
    assert page._controls_shown
    self.tap(page._picture_area)
    assert not page._controls_shown
    page.stage.playback.playing = False
    with mock.patch.object(drive_preview, "CONTROLS_SHOWN", 0.0):
      self.tap(page._picture_area)
      self.run_frames(3)
      assert page._controls_shown, "while it is paused they stay"

  def test_night_screen(self):
    self.play(WITHOUT)
    self.pause_at(14.0)
    assert page.stage.view.model_renderer.calm == 0.0, "this drive is at night, and the road has to be visible"
    self.tap(page._controls._night)
    self.run_frames(25)
    assert page.stage.view.model_renderer.calm == 1.0
    self.tap(page._controls._night)
    self.run_frames(8)
    assert page.stage.view.model_renderer.calm == 0.0

  def test_closing(self):
    self.play(WITH)
    playback = page.stage.playback
    self.tap(page._controls._close)
    assert layout._current_mode == MainState.SETTINGS, "back to where it was opened"
    assert page.stage is None and page._recording is None
    playback._thread.join(3)
    assert not playback._thread.is_alive(), "ffmpeg goes on"
    self.open()
    self.tap(page._close)
    assert layout._current_mode == MainState.SETTINGS

  def test_closed_before_it_is_loaded(self):
    go_on = threading.Event()

    class Slow(Recording):
      def load(self):
        go_on.wait(10)
        super().load()
    with mock.patch.object(page, "_make_recording", Slow):
      self.tap(whiskers._preview)
      loading = page._loading
      assert "Loading..." in self.texts()
      self.tap(page._close)
    go_on.set()
    loading.join(10)
    self.run_frames(2)
    assert page._recording is None and layout._current_mode == MainState.SETTINGS

  def test_it_leaves_nothing_in_memory(self):
    """The screen's process runs without a garbage collector: what is still held after closing is held until the 3X restarts."""
    gc.collect()
    gc.disable()
    self.addCleanup(gc.enable)
    self.play(WITH)
    self.run_frames(5)
    held = [weakref.ref(thing) for thing in (page._recording, page.stage, page.stage.playback, page.stage.messages)]
    playback = weakref.ref(page.stage.playback)
    self.tap(page._controls._close)
    self.wait("the memory", lambda: playback() is None)
    assert [thing() for thing in held] == [None] * len(held)

  # *** and what it must never do ***

  def test_the_car_comes_first(self):
    self.play(WITH)
    playback, self.ignition = page.stage.playback, True
    self.wait("the road", lambda: layout._current_mode == MainState.ONROAD)
    assert page.stage is None
    playback._thread.join(3)
    assert not playback._thread.is_alive()
    layout.open_drive_preview()
    assert layout._current_mode == MainState.ONROAD, "not while driving"
    layout.open_settings(PanelType.WHISKERS)
    self.run_frames(2)
    assert not whiskers._preview.enabled
    self.tap(whiskers._preview)
    assert layout._current_mode == MainState.SETTINGS

  def test_the_screen_turned_off(self):
    self.play(WITHOUT)
    for callback in device._interactive_timeout_callbacks:
      callback()
    self.run_frames(2)
    assert layout._current_mode == MainState.HOME and page.stage is None

  def test_nothing_else_notices(self):
    before = {key: params.get(key) for key in params.all_keys()}
    real, seen, stop = ui_state.sm, [], threading.Event()

    def others():  # such as the thread that reads the settings
      while not stop.is_set():
        seen.append((ui_state.sm is real, ui_state.started, ui_state.nav_destination_set))
    watcher = threading.Thread(target=others, daemon=True)
    inside, render = [], drive_preview.RecordedRoadView._render

    def look(view, rect):
      inside.append((ui_state.sm is page.stage.messages, ui_state.started))
      render(view, rect)

    def forbidden(*args, **kwargs):
      raise AssertionError("the preview needs no network")
    with mock.patch.object(drive_preview.RecordedRoadView, "_render", look), mock.patch.object(socket.socket, "connect", forbidden), \
         mock.patch.object(messaging, "PubMaster", forbidden), mock.patch.object(messaging, "pub_sock", forbidden):
      watcher.start()
      self.play(WITH)
      self.pause_at(50.0)
      stop.set()
      watcher.join()
    assert set(inside) == {(True, True)}, "the driving screen sees the recording"
    assert len(seen) > 100 and set(seen) == {(True, False, False)}, "and only it does"
    assert type(ui_state) is UIState and ui_state.sm is real and not ui_state.started
    assert {key: params.get(key) for key in params.all_keys()} == before, "no setting is changed"

  def test_a_damaged_recording(self):
    self.faults_expected = True
    installed = Recording()
    with tempfile.TemporaryDirectory() as folder:
      for name in FILES[1:]:
        (Path(folder) / name).symlink_to(installed.folder / name)
      damaged = Recording(Path(folder))
      with mock.patch.object(page, "_make_recording", lambda: damaged):
        self.open()
        assert page.failed and "The preview can't be shown" in self.texts()
        (Path(folder) / FILES[0]).symlink_to(installed.folder / FILES[0])
        (Path(folder) / "road.mp4").unlink()
        (Path(folder) / "road.mp4").write_bytes(b"not a video")
        self.tap(page._close)
        self.open()
        assert page.failed and layout._current_mode == MainState.PREVIEW, "there is no picture in it"
        self.tap(page._close)
    self.open()
    assert not page.failed, "with the right files it works again"
    map_view = page.stage.view.navigation.map_view
    self.wait("the map of the right recording", lambda: map_view.has_roads and map_view.complete and not map_view.loader.error)

  def test_an_error_in_the_driving_screen(self):
    self.faults_expected = True
    self.play(WITH)
    with mock.patch.object(drive_preview.RecordedRoadView, "_render", side_effect=ValueError("made up")):
      self.run_frames(2)
    assert page.failed and type(ui_state) is UIState
    self.tap(page._close)
    assert layout._current_mode == MainState.SETTINGS
