"""WhiskersPilot's look, in one place.

The colors come from the artwork: a night-blue scene lit in cyan from the left and in magenta from the right. Cyan marks what can be touched or
is chosen. Magenta is only the brand's accent, in the artwork, in brand_line() and in ENGAGED_LINE. Green, amber and red keep their meaning from
upstream (driving, attention, danger) and are used for nothing else. Upstream's widgets take their colors from here, so an upstream sync only has
to keep a few constants.
"""
from __future__ import annotations

import raylib_nb as rl

INK = rl.Color(5, 9, 22, 255)  # behind everything
PANEL = rl.Color(14, 20, 40, 255)  # settings and dialogs
CARD = rl.Color(11, 17, 36, 216)  # on the wallpaper, which shows through a little
RAISED = rl.Color(33, 43, 71, 255)  # buttons
RAISED_PRESSED = rl.Color(48, 61, 97, 255)
LINE = rl.Color(42, 54, 87, 255)

TEXT = rl.Color(240, 244, 252, 255)
SOFT = rl.Color(172, 184, 210, 255)
MUTED = rl.Color(134, 148, 181, 255)

CYAN = rl.Color(34, 211, 238, 255)
CYAN_PRESSED = rl.Color(103, 232, 249, 255)
CYAN_OFF = rl.Color(22, 98, 116, 255)
ON_CYAN = rl.Color(3, 22, 34, 255)
MAGENTA = rl.Color(236, 60, 196, 255)

GREEN = rl.Color(62, 226, 122, 255)
AMBER = rl.Color(255, 196, 84, 255)
RED = rl.Color(203, 40, 62, 255)  # white text on it, also as seen without the green cones
RED_PRESSED = rl.Color(188, 34, 52, 255)  # darker when pressed, so its text stays readable

ENGAGED_LINE = (CYAN, MAGENTA)  # around the camera while engaged, from left to right; for green to cyan: (GREEN, CYAN)

RADIUS = 32

LOGO = "whiskers/logo.png"  # the main logo; 256 pixels, so never show it larger
BACKGROUND = "whiskers/background.png"
SETUP_ART = "whiskers/setup.png"
ENGAGED_BADGE = "whiskers/engaged.png"
OFF_BADGE = "whiskers/off.png"
PIN = "whiskers/pin.png"
RING = "whiskers/ring.png"


def roundness(rect: rl.Rectangle, radius: float = RADIUS) -> float:
  return min(1.0, 2 * radius / max(1.0, min(rect.width, rect.height)))


def card(rect: rl.Rectangle, color: rl.Color = CARD, radius: float = RADIUS) -> None:
  rl.draw_rectangle_rounded(rect, roundness(rect, radius), 10, color)


def brand_line(x: float, y: float, width: float, height: float) -> None:
  """The cyan to magenta line, along its longer side. One per screen."""
  draw = rl.draw_rectangle_gradient_h if width >= height else rl.draw_rectangle_gradient_v
  draw(int(x), int(y), int(width), int(height), CYAN, MAGENTA)
