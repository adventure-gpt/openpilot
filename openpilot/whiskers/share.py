"""Accepts places shared from a phone's map app (WhiskersPilot). navweb.py serves these paths.

A shared link or text becomes the destination if it says clearly which place is meant; otherwise nothing changes and the
candidates are offered on the phone page. The Shortcut on the phone holds its own token, which can do nothing else.
What was shared is never logged.
"""
from __future__ import annotations

import hmac
import ipaddress
import secrets
import socket
import struct
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from http import HTTPStatus

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation import address, destinations
from openpilot.selfdrive.navigation.geocode import GeocodeError, Place, parse_coordinates, search
from openpilot.selfdrive.navigation.providers import param_str
from openpilot.selfdrive.navigation.route import local_meters
from openpilot.whiskers import appointments, features, share_links
from openpilot.whiskers.share_links import LinkError, Shared

PATHS = frozenset({'/api/share', '/api/destination'})  # all that the share token may post to
MAX_CANDIDATES = 5
SAME_SPOT = 500.0  # m: results closer together than this are one place to drive to
PENDING_TIME = 15 * 60  # s: how long the phone page offers what couldn't be decided
TAILNET = ('100.64.0.0/10', 'fd7a:115c:a1e0::/48')


@dataclass
class Result:
  message: str
  place: dict | None = None  # sent to the car
  candidates: list[dict] = field(default_factory=list)


def get_share_token(params: Params) -> str:
  token = param_str(params, "WhiskersShareToken")
  if not token:
    token = secrets.token_urlsafe(16)
    params.put("WhiskersShareToken", token, block=True)
  return token


def replace_share_token(params: Params) -> str:
  params.remove("WhiskersShareToken")
  return get_share_token(params)


def token_matches(params: Params, offered: str) -> bool:
  token = param_str(params, "WhiskersShareToken")
  return bool(token) and hmac.compare_digest((offered or '').encode(), token.encode())


def _candidate(p: Place) -> dict:
  return destinations.make_place(p.latitude, p.longitude, p.name, p.details) | {'note': p.note, 'distance': p.distance}


def _queries(name: str, place_address: str, lines: list[str]) -> list[str]:
  """What to search for, the most precise first."""
  queries = []
  if place_address:
    queries += [place_address if not name or address.parse(place_address).number else f"{name}, {place_address}"]
  # "Name / 12 Main St / Town, ST 01234": from the line with the house number on is the address
  for i, line in enumerate(lines):
    if address.parse(line).number:
      queries.append(', '.join(lines[i:]))
      break
  if lines:
    queries.append(', '.join(lines[:3]))
  if name:
    queries.append(name)
  if lines:
    queries.append(lines[0])
  seen: list[str] = []
  for q in queries:
    if q and q.lower() not in (s.lower() for s in seen):
      seen.append(q[:200])
  return seen[:3]


def _far_apart(a: Place, b: Place) -> bool:
  return float(((local_meters((b.longitude, b.latitude), (a.longitude, a.latitude))) ** 2).sum()) ** 0.5 > SAME_SPOT


def certain(query: str, places: list[Place]) -> bool:
  """Whether the first result is surely the place that was meant."""
  if not places or places[0].note:
    return False
  best, others = places[0], [p for p in places[1:] if _far_apart(places[0], p)]
  asked = address.parse(query)

  def fits(p: Place) -> bool:
    return address.fit(asked, p.name, p.house, p.street, p.town, p.state, p.postcode).exact

  if asked.number:
    return fits(best) and not any(fits(p) for p in others)
  if not others:
    return fits(best)
  # by name: only if this one is called exactly that, and no other place elsewhere is
  wanted = set(asked.words)
  return set(address.words(best.name)) == wanted and not any(set(address.words(p.name)) == wanted for p in others)


def find(text: str, params: Params, near: tuple[float, float] | None = None, search_fn: Callable = search) -> Result:
  """The place meant by a shared link or text."""
  links, lines = share_links.split_text(text)
  shared, problem = Shared(), ''
  for link in links[:2]:
    try:
      shared = share_links.resolve(link)
    except LinkError as e:
      problem = str(e)
    except Exception:
      cloudlog.error("share: a link couldn't be read")  # no traceback: it would hold the link
      problem = "the link couldn't be read"
    if not shared.empty:
      break

  name = shared.name or (lines[0] if lines and not address.parse(lines[0]).number else '')
  if shared.located:
    label = name or shared.address or (lines[0] if lines else '')
    place = destinations.make_place(shared.latitude, shared.longitude, label, shared.address if shared.address != label else '')
    return Result(f"Sent to your car: {destinations.label(place)}", place)
  if not links and lines and (point := parse_coordinates(lines[-1])) is not None:
    place = destinations.make_place(point.latitude, point.longitude, lines[0] if len(lines) > 1 else '', '')
    return Result(f"Sent to your car: {destinations.label(place)}", place)

  queries = _queries(shared.name, shared.address, lines)
  if not queries:
    return Result(f"Nothing sent: {problem or 'no place found in what was shared'}. Try sharing it with its address.")
  best: list[Place] = []
  for query in queries:
    try:
      places = search_fn(query, shared.near or near, params)
    except GeocodeError:
      return Result("Nothing sent: the search can't be reached. Check the car's internet connection.")
    if certain(query, places):
      place = destinations.make_place(places[0].latitude, places[0].longitude, name or places[0].name,
                                      places[0].details or places[0].name)
      return Result(f"Sent to your car: {destinations.label(place)}", place)
    if places and (not best or (best[0].note and not places[0].note)):
      best = places
  if not best:
    return Result(f"Nothing sent: couldn't find \"{queries[0][:60]}\". Try sharing it with its address.")
  candidates = [_candidate(p) for p in best[:MAX_CANDIDATES]]
  listed = '\n'.join(f"{i}. {c['place_name']}, {c['place_details']}"[:80].rstrip(', ') for i, c in enumerate(candidates[:3], 1))
  return Result(f"Not sent yet: which one? Pick it on the WhiskersPilot page.\n{listed}", candidates=candidates)


def take(params: Params, text: str, near: tuple[float, float] | None = None) -> Result:
  """A shared place arrives: send it to the car, or keep the candidates for the page."""
  result = find(text, params, near)
  if result.place is not None:
    destinations.set_destination(params, result.place)
    if not params.get_bool("NavigationEnabled"):
      result.message += " (navigation is turned off on the device)"
  return result


# *** Tailscale ***

def tailnet_address(ip) -> bool:
  return any(ip.version == net.version and ip in net for net in map(ipaddress.ip_network, TAILNET))


def tailscale_interface_address() -> str | None:
  """This device's IPv4 address on Tailscale's own network interface, if it has one."""
  try:
    import fcntl
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
      return socket.inet_ntoa(fcntl.ioctl(s.fileno(), 0x8915, struct.pack('256s', b'tailscale0'))[20:24])  # SIOCGIFADDR
  except (ImportError, OSError):
    return None


def may_connect(params: Params, client: str, local: str, private: bool) -> bool:
  """Whether the phone page answers this client at all. `private` is navweb's own private-network rule.

  Tailscale's addresses only count with WhiskersTailnetPage on. Its IPv4 range is also what phone networks hand out,
  so there it has to come in through Tailscale's interface. Without an interface (userspace networking) Tailscale
  connects from the device itself, which then only counts with the setting on as well."""
  try:
    ip = ipaddress.ip_address(client.split('%', maxsplit=1)[0])
  except ValueError:
    return False
  if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
    ip = ip.ipv4_mapped
  if tailnet_address(ip):
    return features.on(params, "WhiskersTailnetPage") and (ip.version == 6 or local == tailscale_interface_address())
  if ip.is_loopback and params.get("WhiskersCloudProxy"):
    return features.on(params, "WhiskersTailnetPage")
  return private


# *** the paths ***

def _wants_json(handler) -> bool:
  return 'application/json' in (handler.headers.get('Accept') or '')


def reply(handler, status: int, message: str, extra: dict | None = None) -> None:
  """Short plain text, which a Shortcut can show as it is; JSON for the page."""
  if _wants_json(handler):
    handler._json({'message': message} | (extra or {}), status)
  else:
    handler._send(status, message.encode(), 'text/plain; charset=utf-8')


def post_share(handler, body: dict) -> None:
  server = handler.server
  params = server.params
  if not features.on(params, "WhiskersPhoneShare"):
    reply(handler, HTTPStatus.FORBIDDEN, "Sharing to the car is turned off in Settings, Whiskers, Navigation.")
    return
  if 'latitude' in body:  # the share token on /api/destination with coordinates
    destinations.set_destination(params, body)
    reply(handler, HTTPStatus.OK, f"Sent to your car: {destinations.label(destinations.current(params))}")
    return
  text = '\n'.join(str(body[key]) for key in ('name', 'title', 'text', 'url') if isinstance(body.get(key), str) and body[key].strip())
  if not text:
    raise ValueError("nothing was shared")
  with server.live.lock:
    near = server.live.position
  result = take(params, text, near or destinations.last_position(params))
  server.shared_pending = (time.monotonic(), result.candidates) if result.candidates else None
  reply(handler, HTTPStatus.OK, result.message, {'sent': result.place, 'candidates': result.candidates})


def get_share(handler, query: dict) -> None:
  """What the page shows beside its status: candidates to pick from, and the next appointment."""
  server = handler.server
  pending = getattr(server, 'shared_pending', None)
  candidates = pending[1] if pending and time.monotonic() - pending[0] < PENDING_TIME else []
  if candidates and (current := destinations.current(server.params)) and any(destinations.same_place(current, c) for c in candidates):
    server.shared_pending, candidates = None, []
  handler._json({'enabled': features.on(server.params, "WhiskersPhoneShare"), 'candidates': candidates,
                 'suggestion': appointments.suggestion(server.params),
                 'calendar': bool(param_str(server.params, "WhiskersCalendarUrl"))})


def get_setup(handler, query: dict) -> None:
  """What the Set up sharing section shows. Only for the page's own token."""
  params = handler.server.params
  port = handler.server.server_port
  urls = [f"http://{handler.headers.get('Host') or f'{handler.connection.getsockname()[0]}:{port}'}/api/share"]
  if features.on(params, "WhiskersTailnetPage") and (tailnet := tailscale_interface_address()):
    urls.append(f"http://{tailnet}:{port}/api/share")
  handler._json({'urls': list(dict.fromkeys(urls)), 'token': get_share_token(params)})


def post_token(handler, body: dict) -> None:
  replace_share_token(handler.server.params)
  get_setup(handler, {})


def post_calendar(handler, body: dict) -> None:
  url = str(body['url']).strip()
  try:
    message = appointments.set_url(handler.server.params, url)
  except appointments.CalendarError as e:
    reply(handler, HTTPStatus.BAD_REQUEST, f"Calendar not saved: {e}")
    return
  reply(handler, HTTPStatus.OK, message)


GET: dict[str, Callable] = {'/api/share': get_share, '/api/share/setup': get_setup}  # path: function(handler, query as a dict of lists)
# path: function(handler, body as a dict); /api/destination comes here when it isn't the page sending coordinates
POST: dict[str, Callable] = {'/api/share': post_share, '/api/destination': post_share, '/api/share/token': post_token,
                             '/api/calendar': post_calendar}
