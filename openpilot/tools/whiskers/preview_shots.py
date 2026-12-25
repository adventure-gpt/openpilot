"""Pictures of the drive preview for ui_shots.py, with the recording that is installed (WhiskersPilot)."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from openpilot.tools.whiskers.layout_check import Box
from openpilot.whiskers.drive_preview import Recording


def check_drive_preview(stage: SimpleNamespace) -> None:
  from openpilot.selfdrive.ui.layouts.main import MainState
  from openpilot.selfdrive.ui.layouts.settings.settings import PanelType
  from openpilot.selfdrive.ui.whiskers import drive_preview
  layout, shot, wait_for, params = stage.layout, stage.shot, stage.wait_for, stage.params
  page = layout._preview_layout
  draw_controls = drive_preview.Controls._render

  def controls(widget, rect):
    stage.checker.new_layer(Box(rect.x, rect.y, rect.width, rect.height))  # they cover the lower edge of the driving screen on purpose
    draw_controls(widget, rect)

  def at(seconds: float) -> None:
    page.stage.playback.seek(seconds)
    wait_for(f"the picture at {seconds} s", lambda: page.stage._frame is not None and abs(page.stage._frame - 20 * seconds) < 3)

  def play(navigating: bool, seconds: float, bar: bool) -> None:
    page.choose(navigating)
    page.stage.playback.playing = False
    at(seconds)
    page._controls_shown = bar

  def opened() -> None:
    layout.open_drive_preview()
    wait_for("the two pictures", lambda: page.failed or all(card.picture is not None for card in page._cards))

  with patch.object(drive_preview.Controls, "_render", controls):
    layout.open_settings(PanelType.WHISKERS)
    shot("preview_button")
    opened()
    assert not page.failed, "the installed recording can't be played"
    shot("preview_choose")
    for navigating, name in ((False, "without"), (True, "with")):
      play(navigating, 14.0, False)
      shot(f"preview_{name}")
      play(navigating, 14.0, True)
      shot(f"preview_{name}_controls")
    play(True, 45.0, False)
    shot("preview_with_stopped")
    page.stage.view.calm = True
    shot("preview_with_night", count=25)
    page._controls_shown = True
    shot("preview_with_night_controls")
    page.stage.view.calm = False

    large, metric = params.get_bool("WhiskersLargeText"), params.get_bool("IsMetric")
    from openpilot.selfdrive.ui.whiskers import large_text
    from openpilot.tools.whiskers.ui_shots import use_metric
    use_metric(True)
    params.put_bool("WhiskersLargeText", not large, block=True)
    large_text.refresh()
    play(True, 20.0, False)
    shot("preview_with_other_settings", count=8)
    use_metric(metric)
    params.put_bool("WhiskersLargeText", large, block=True)
    large_text.refresh()

    page.close()
    shot("preview_closed", save=False)
    assert layout._current_mode == MainState.SETTINGS
    with patch.object(page, "_make_recording", lambda: Recording(Path("/nowhere"))):
      opened()
    assert page.failed
    shot("preview_missing")
    page.close()
