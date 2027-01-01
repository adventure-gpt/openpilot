"""A small alert with a second line: both are on the screen, inside its box, also with larger text and beside the navigation."""
import unittest
from unittest import mock

import pyray as rl

from openpilot.cereal import log
from openpilot.selfdrive.ui.onroad import alert_renderer as ar
from openpilot.selfdrive.ui.whiskers import large_text
from openpilot.whiskers.angle_ended import quiet_alert
from openpilot.whiskers.steering_only import SteeringOnly
from openpilot.whiskers.tight_turn import press_gas
from openpilot.whiskers.turn_taken import TurnTaken

SMALL = log.SelfdriveState.AlertSize.small


class TestSmallAlerts(unittest.TestCase):
  def draw(self, text1: str, text2: str, width: float, larger: bool) -> tuple[rl.Rectangle, list]:
    """The box, and what is drawn: (text, x, y, width, height)"""
    drawn: list = []

    def measure(font, text, size, *_):
      return rl.Vector2(len(text) * size * 0.5, size)

    renderer = object.__new__(ar.AlertRenderer)
    renderer.font_bold = renderer.font_regular = None
    with mock.patch.object(ar, "measure_text_cached", measure), mock.patch.object(large_text, "on", lambda: larger), \
         mock.patch.object(ar.rl, "draw_text_ex", lambda font, text, at, size, *_: drawn.append((text, at.x, at.y, len(text) * size * 0.5, size))):
      box = renderer._get_alert_rect(rl.Rectangle(0, 0, width, 1080), SMALL)
      inside = rl.Rectangle(box.x + ar.ALERT_PADDING, box.y + ar.ALERT_PADDING, box.width - 2 * ar.ALERT_PADDING, box.height - 2 * ar.ALERT_PADDING)
      renderer._draw_text(inside, ar.Alert(text1=text1, text2=text2, size=SMALL, status=0))
    return box, drawn

  def test_both_lines(self):
    alerts = [*SteeringOnly().alerts.values(), TurnTaken().heard, TurnTaken().silent, quiet_alert(), press_gas(-1), press_gas(1)]
    for alert in alerts:
      self.assertTrue(alert.alert_text_2)
      for width in (2100, 1100):
        for larger in (False, True):
          with self.subTest(alert=alert.alert_text_1, width=width, larger=larger):
            box, drawn = self.draw(alert.alert_text_1, alert.alert_text_2, width, larger)
            self.assertEqual([d[0] for d in drawn], [alert.alert_text_1, alert.alert_text_2])
            for _, x, y, wide, high in drawn:
              self.assertGreaterEqual(x, box.x)
              self.assertLessEqual(x + wide, box.x + box.width)
              self.assertGreaterEqual(y, box.y + 10)
              self.assertLessEqual(y + high, box.y + box.height - 10)
            self.assertGreaterEqual(drawn[1][2], drawn[0][2] + drawn[0][4], "one on top of the other")

  def test_one_line_is_as_before(self):
    box, drawn = self.draw("Light Turned Green", "", 2100, False)
    self.assertEqual([(d[0], d[4]) for d in drawn], [("Light Turned Green", ar.ALERT_FONT_MEDIUM)])
    self.assertAlmostEqual(drawn[0][2] + drawn[0][4] / 2, box.y + box.height / 2, delta=1)


if __name__ == "__main__":
  unittest.main()
