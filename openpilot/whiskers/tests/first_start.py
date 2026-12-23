"""What someone sees on the screen after an installation or a factory reset. Run by test_first_start.py: a UI needs its own process.

  RAYLIB_BACKEND=headless [BIG=1] python openpilot/whiskers/tests/first_start.py [folder for screenshots]
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("RAYLIB_BACKEND", "headless")
os.environ.update(OFFSCREEN="1", SCALE="1")

import numpy as np

from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.common.version import terms_version

BIG = os.environ.get("BIG") == "1"


def main(out: Path | None) -> None:
  import raylib_nb as rl
  from openpilot.selfdrive.ui.ui_state import device, ui_state
  from openpilot.system.ui.lib.application import MouseEvent, MousePos, gui_app
  from openpilot.system.ui.widgets import Widget
  if BIG:
    from openpilot.selfdrive.ui.layouts.main import MainLayout
    from openpilot.selfdrive.ui.layouts.settings.settings import PanelType
    from openpilot.selfdrive.ui.layouts.training_guide import TrainingGuide
  else:
    from openpilot.selfdrive.ui.mici.layouts.main import MiciMainLayout as MainLayout
    from openpilot.selfdrive.ui.mici.layouts.onboarding import TrainingGuide

  guides = []
  create_guide = TrainingGuide.__init__
  TrainingGuide.__init__ = lambda self, *args, **kwargs: (guides.append(self), create_guide(self, *args, **kwargs))[1]

  params = Params()
  rl.set_config_flags(rl.ConfigFlags.FLAG_WINDOW_HIDDEN)
  gui_app.init_window("first start", fps=20)
  device.set_override_interactive_timeout(99999)
  frames = gui_app.render()
  now = 0.

  def run(count: int) -> None:
    for _ in range(count):
      next(frames)
      ui_state.update()

  def shot(name: str) -> None:
    run(8)
    if out is not None:
      from PIL import Image
      out.mkdir(parents=True, exist_ok=True)
      Image.fromarray(np.asarray(rl.cpu.screen())[::-1, :, :3]).save(out / f"{'3x' if BIG else 'four'}_{name}.png")

  def touch(x: float, y: float, pressed: bool = False, released: bool = False) -> None:
    nonlocal now
    now += 0.05
    with gui_app._mouse._lock:
      gui_app._mouse._events.append(MouseEvent(MousePos(x, y), 0, pressed, released, not released, now))
    run(1)

  def click(widget: Widget) -> None:
    rect = widget.rect
    touch(rect.x + rect.width / 2, rect.y + rect.height / 2, pressed=True)
    touch(rect.x + rect.width / 2, rect.y + rect.height / 2, released=True)
    run(3)

  def start() -> MainLayout:
    """The UI as it comes up on a (re)start."""
    gui_app._nav_stack.clear()
    return MainLayout()

  # A new installation: the terms, once, and then straight to the home screen
  assert params.get("HasAcceptedTerms") in (None, "0") and params.get("CompletedTrainingVersion") in (None, "0")
  layout = start()
  assert gui_app.get_active_widget() is layout._onboarding_window
  shot("1_terms")
  assert params.get("HasAcceptedTerms") in (None, "0"), "the terms are never accepted for someone"
  if BIG:
    click(layout._onboarding_window._terms._accept_btn)
  else:
    layout._onboarding_window._terms._accept_button._click_callback()
    run(20)
    gui_app.get_active_widget()._on_confirm()
    run(40)
  assert params.get("HasAcceptedTerms") == terms_version
  assert gui_app.get_active_widget() is layout, f"{gui_app.get_active_widget()} after the terms"
  shot("2_home")

  # Nothing left in the settings either
  if BIG:
    layout.open_settings(PanelType.DEVICE)
    shot("3_device_settings")

  # The next starts, also without the param or with the one of an older version
  for version in (None, "0", "1"):
    if version is None:
      params.remove("CompletedTrainingVersion")
    else:
      params.put("CompletedTrainingVersion", version, block=True)
    layout = start()
    run(5)
    assert gui_app.get_active_widget() is layout, f"{gui_app.get_active_widget()} with training version {version}"

  assert not guides, "a training guide was created"
  gui_app.close()


if __name__ == "__main__":
  with OpenpilotPrefix():
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else None)
