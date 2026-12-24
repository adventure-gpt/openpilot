"""The answer to a voice command, on the screen for a few seconds (WhiskersPilot)."""
from __future__ import annotations

import time

import raylib_nb as rl

from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers.nav_text import display_text
from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones
from openpilot.system.ui.lib.application import FontWeight, TextAlignment, gui_app
from openpilot.system.ui.lib.wrap_text import wrap_text
from openpilot.system.ui.widgets.label import gui_label

SHOWN_FOR = 4.0  # s
FONT_SIZE = 46
BACKGROUND = rl.Color(9, 14, 30, 225)


def answer(sm) -> str:
  """The text to show, or "": whiskersSpeech sentences that answer a command start with the "heard" tone."""
  if sm.recv_frame['whiskersSpeech'] == 0 or time.monotonic() - sm.recv_time['whiskersSpeech'] > SHOWN_FOR:
    return ""
  speech = sm['whiskersSpeech']
  return speech.text if len(speech.clips) and speech.clips[0] == "heard" else ""


def bookmark_asked(sm) -> bool:
  return bool(sm.updated['whiskersSpeech'] and "bookmarked" in list(sm['whiskersSpeech'].clips))


class VoiceAnswer(Overlay):
  PARAMS = ("WhiskersVoiceCommands",)
  UNDER_ALERTS = True  # the answer is spoken too

  def render(self, zones: Zones) -> None:
    text = answer(ui_state.sm)
    if not text:
      return
    rect = zones.voice
    font = gui_app.font(FontWeight.SEMI_BOLD)
    lines = wrap_text(font, display_text(text), FONT_SIZE, int(rect.width - 48))[:2]
    rl.draw_rectangle_rounded(rect, 0.35, 12, BACKGROUND)
    height = FONT_SIZE + 6
    top = rect.y + (rect.height - height * len(lines)) / 2
    for i, line in enumerate(lines):
      gui_label(rl.Rectangle(rect.x + 24, top + i * height, rect.width - 48, height), line, FONT_SIZE, rl.WHITE, FontWeight.SEMI_BOLD,
                alignment=TextAlignment.CENTER)
