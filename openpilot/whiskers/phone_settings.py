"""The switches of features.py on the phone page (WhiskersPilot). navweb.py serves these paths, behind its token.

Only what is in features.FEATURES, and only the values listed there. Not the setting that allows this: it is chosen on the 3X. While that is off,
everything here is refused. ON_DEVICE is shown, and changed only on the 3X. What is for parked cars, and everything under Driving, can only be
changed while the car is off.
"""
from __future__ import annotations

from collections.abc import Callable
from http import HTTPStatus
from typing import Any

from openpilot.whiskers import features
from openpilot.whiskers.features import BY_PARAM, FEATURES, Feature, Place

SWITCH = "WhiskersPhoneSettings"
# what records or listens to everybody in the car, what opens this page to more networks, and what keeps others out of the 3X while it drives:
# whoever sits in front of it decides
ON_DEVICE = ("WhiskersVoiceCommands", "WhiskersBookmarkNotes", "WhiskersTailnetPage", "WhiskersDriveGuard")
PATH = "/api/settings"
TABS = {Place.DRIVING: "Driving", Place.ALERTS: "Alerts", Place.SCREEN: "Screen", Place.NAVIGATION: "Navigation", Place.DRIVES: "Drives",
        Place.SETUP: "Setup"}
OFF_MESSAGE = "Changing settings from the phone is turned off on the device (Settings, Whiskers, Setup)."


def car_on(params) -> bool:
  """Unknown counts as on."""
  return not params.get_bool("IsOffroad")


def locked(feature: Feature, on: bool) -> str:
  """Why this can't be changed now, or nothing."""
  if feature.waits_for:
    return "Not available yet. " + feature.waits_for
  if feature.param in ON_DEVICE:
    return "Choose this on the 3X itself."
  if on and (feature.parked or feature.place == Place.DRIVING):
    return "Can only be changed while the car is off."
  return ""


def description(feature: Feature) -> str:
  text = feature.description
  if feature.next_drive:
    text += " Applies from the next drive."
  if feature.untried and not feature.waits_for:
    text += " Nobody has tried this in the car yet."
  return text


def listing(params) -> dict[str, Any]:
  on = car_on(params)
  return {'onroad': on, 'settings': [
    {'param': f.param, 'tab': TABS[f.place], 'title': f.title, 'description': description(f), 'value': features.value(params, f.param),
     'choices': [{'value': value, 'label': label} for value, label in f.choices], 'locked': locked(f, on)}
    for f in FEATURES if f.param != SWITCH]}


def change(params, body: dict) -> tuple[HTTPStatus, str]:
  """Sets body's 'param' to its 'value'. The status, and why not."""
  if not features.on(params, SWITCH):
    return HTTPStatus.FORBIDDEN, OFF_MESSAGE
  param, value = body.get('param'), body.get('value')
  feature = BY_PARAM.get(param) if isinstance(param, str) else None
  if feature is None or param == SWITCH:
    return HTTPStatus.BAD_REQUEST, "That isn't a setting that can be changed here."
  # by type too: True is not 1 and "20" is not 20
  allowed = [choice for choice, _ in feature.choices] if feature.choices else [False, True]
  if type(value) is not type(feature.default) or value not in allowed:
    return HTTPStatus.BAD_REQUEST, "That isn't one of the values of this setting."
  if reason := locked(feature, car_on(params)):
    return HTTPStatus.CONFLICT, reason
  if feature.choices:
    params.put(param, value, block=True)
  else:
    params.put_bool(param, value, block=True)
  return HTTPStatus.OK, ""


def get_settings(handler, query) -> None:
  params = handler.server.params
  if not features.on(params, SWITCH):
    handler._error(HTTPStatus.FORBIDDEN, OFF_MESSAGE)
    return
  handler._json(listing(params))


def post_settings(handler, body: dict) -> None:
  params = handler.server.params
  status, reason = change(params, body)
  if status != HTTPStatus.OK:
    handler._error(status, reason)
    return
  handler._json(listing(params))


GET: dict[str, Callable] = {PATH: get_settings}
POST: dict[str, Callable] = {PATH: post_settings}
