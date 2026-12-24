"""The trip preview on the phone page (WhiskersPilot): GET /api/preview, POST /api/preview/choose. The page's part is navpreview.html.

Distances and times go out as numbers and the page words them; the ways are lines in a 1000 by 1000 square, so the page needs no map.
"""
from __future__ import annotations

from collections.abc import Callable
from http import HTTPStatus

import numpy as np

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation import trip_preview
from openpilot.selfdrive.navigation.route import local_meters

SIZE = 1000.0
MARGIN = 60.0


def frame(lines: list[np.ndarray]) -> Callable[[np.ndarray], np.ndarray]:
  """(longitude, latitude) rows to pixels of the square, north up and to scale, that shows all the lines."""
  origin = lines[0][0]
  meters = np.concatenate([local_meters(line, origin) for line in lines])
  low, high = meters.min(axis=0), meters.max(axis=0)
  scale = (SIZE - 2 * MARGIN) / max(float((high - low).max()), 100.0)
  middle = (low + high) / 2

  def pixels(points: np.ndarray) -> np.ndarray:
    xy = (local_meters(points, origin) - middle) * scale
    return np.round(np.column_stack((SIZE / 2 + xy[:, 0], SIZE / 2 - xy[:, 1])), 1)
  return pixels


def as_json(result: trip_preview.Preview) -> dict:
  pixels = frame([option.line for option in result.options])
  options = []
  for option in result.options:
    marks = [{'kind': 'turn', 'title': 'Tight turn: you steer', 'distance': along, 'severe': True, 'at': pixels(np.array([spot]))[0].tolist()}
             for along, spot in option.tight_turns]
    marks += [{'kind': item.kind, 'title': f"{item.title} on {item.road}" if item.road else item.title, 'distance': item.along,
               'severe': item.severe, 'source': item.source, 'at': pixels(np.array([item.position]))[0].tolist() if item.position else None}
              for item in option.road]
    options.append({'label': option.label, 'distance': option.distance, 'duration': option.duration, 'summary': option.summary,
                    'toll': option.toll, 'ferry': option.ferry, 'via': option.via, 'line': pixels(option.line).tolist(),
                    'marks': sorted(marks, key=lambda m: (not m['severe'], m['distance'] or 0.0))[:20]})
  forecast = {'fahrenheit': result.forecast[0], 'text': result.forecast[1]} if result.forecast else None
  return {'name': result.name, 'options': options, 'conditions': result.conditions, 'forecast': forecast, 'steers': result.steers}


def get_preview(handler, query: dict) -> None:
  with handler.server.live.lock:
    near = handler.server.live.position
  try:
    result = trip_preview.preview(handler.server.params, near)
    handler._json(as_json(result))
  except trip_preview.PreviewError as e:
    handler._error(HTTPStatus.CONFLICT, str(e))
  except Exception as e:
    cloudlog.error(f"trip preview failed ({type(e).__name__})")  # no places in the log
    handler._error(HTTPStatus.INTERNAL_SERVER_ERROR, "The preview failed.")


def post_choose(handler, body: dict) -> None:
  trip_preview.choose(handler.server.params, body['via'])
  handler._json(handler._status())


GET = {'/api/preview': get_preview}
POST = {'/api/preview/choose': post_choose}
