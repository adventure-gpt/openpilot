#!/usr/bin/env python3
"""Render WhiskersPilot's 3X screens headlessly to PNGs. Also the UI smoke test (openpilot/whiskers/tests/test_ui.py).

  python openpilot/tools/whiskers/ui_shots.py out/
"""
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("RAYLIB_BACKEND", "headless")
os.environ.update(BIG="1", OFFSCREEN="1", SCALE="1")

import numpy as np

from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix


def main(out: Path) -> None:
  import raylib_nb as rl
  from openpilot.common.version import terms_version, training_version
  from openpilot.selfdrive.navigation import destinations
  from openpilot.selfdrive.navigation.geocode import GeocodeError, Place
  params = Params()
  for key, value in (("HasAcceptedTerms", terms_version), ("CompletedTrainingVersion", training_version), ("DongleId", "UnregisteredDevice"),
                     ("UpdaterCurrentDescription", "1.0.1 / whiskerspilot / abc1234 / Dec 21")):
    params.put(key, value, block=True)
  params.put_bool("NavigationEnabled", True, block=True)
  params.put("WhiskersModelStatus", {"mode": "auto", "knav_available": True, "knav_error": "", "initial_model": "stock"}, block=True)

  from openpilot.selfdrive.ui.layouts.main import MainLayout, MainState
  from openpilot.selfdrive.ui.layouts.settings.settings import PanelType
  from openpilot.selfdrive.ui.ui_state import device, ui_state
  from openpilot.selfdrive.ui.whiskers.destination import PhoneDialog, ResultsDialog, open_search
  from openpilot.system.ui.lib.application import gui_app
  rl.set_config_flags(rl.ConfigFlags.FLAG_WINDOW_HIDDEN)
  gui_app.init_window("whiskers ui shots", fps=20)
  layout = MainLayout()
  device.set_override_interactive_timeout(99999)
  frames = gui_app.render()

  def shot(name: str, count: int = 8):
    for _ in range(count):
      next(frames)
      ui_state.update()
    from PIL import Image
    screen = np.asarray(rl.cpu.screen())[::-1, :, :3]
    assert screen.std() > 5, f"{name} is blank"
    Image.fromarray(screen).save(out / f"{name}.png")

  out.mkdir(parents=True, exist_ok=True)
  shot("home")
  layout.open_settings(PanelType.NAVIGATION)
  shot("settings_navigation_empty")
  layout.open_settings(PanelType.WHISKERS)
  shot("settings_whiskers")
  for item in layout._layouts[MainState.SETTINGS]._panels[PanelType.WHISKERS].instance._lane_changes.values():
    item._set_description_visible(True)
  shot("settings_lane_changes")

  open_search(lambda place: None)
  shot("search_keyboard")
  gui_app.pop_widget()

  def found(query, near, p):
    return [Place("Balboa Park", "San Diego, California", 32.7317, -117.1465, 2900.), Place("Café São Paulo", "Main St, Springfield", 32.74, -117.15, 800.),
            Place("A very long place name that has to be cut off before it runs into the distance on the right side of the row",
                  "An equally long address line that goes on and on past anything reasonable, Some City, Some State", 32.8, -117.2, 41000.)]

  def failing(query, near, p):
    raise GeocodeError("photon: ConnectTimeout; nominatim: ConnectTimeout")

  for name, fn in (("search_results", found), ("search_none", lambda *a: []), ("search_failed", failing)):
    gui_app.push_widget(ResultsDialog("balboa park", lambda place: None, params, fn))
    time.sleep(0.2)
    shot(name)
    gui_app.pop_widget()

  gui_app.push_widget(PhoneDialog(params))
  shot("phone_code")
  gui_app.pop_widget()

  destinations.set_favorite(params, 'home', destinations.make_place(32.7317, -117.1465, "Balboa Park", "San Diego"))
  destinations.set_destination(params, destinations.make_place(32.7317, -117.1465, "Balboa Park", "San Diego"))
  layout.open_settings(PanelType.NAVIGATION)
  shot("settings_navigation_set")
  layout._set_mode_for_state()
  layout._home_layout._refresh()
  shot("home_destination")
  destinations.clear_destination(params)
  layout._home_layout._refresh()
  shot("home_favorite")
  gui_app.close()


if __name__ == "__main__":
  with OpenpilotPrefix():
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "whiskers_ui"))
