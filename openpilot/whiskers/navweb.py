#!/usr/bin/env python3
"""Phone page for navigation: search, set and clear destinations from a browser on the same network.

Needs no app or comma account: the 3X shows a QR code (Use Phone on the home screen) with this server's address and a
token. The API only answers clients on private networks that present the token. Sharing a place from a phone's map app
has a second token that can do nothing else (share.py).
"""
from __future__ import annotations

import base64
import hmac
import ipaddress
import json
import secrets
import socket
import struct
import threading
import time
from functools import cache
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import openpilot.cereal.messaging as messaging
from openpilot.common.basedir import BASEDIR
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation import destinations
from openpilot.selfdrive.navigation.geocode import GeocodeError, check_mapbox_token, search
from openpilot.selfdrive.navigation.providers import mapbox_token, param_str
from openpilot.whiskers import appointments, health, navpreview, phone_settings, share

PORT = 8082
MAX_BODY = 16 * 1024
DRAIN_LIMIT = 256 * 1024
PAGE = Path(__file__).with_name("navweb.html")
PREVIEW = Path(__file__).with_name("navpreview.html")
# more of the page's API, from other modules. Each gets the handler, and the query or the body, and sends the answer itself
EXTRA_GET = {**health.GET, **share.GET, **navpreview.GET, **phone_settings.GET}
EXTRA_POST = {**health.POST, **share.POST, **navpreview.POST, **phone_settings.POST}
ICON = Path(BASEDIR) / "openpilot/selfdrive/assets/whiskers/icon.png"
SERVICES = ['navInstruction', 'whiskersModelState', 'selfdriveState', 'carControl', 'carState', 'gpsLocation', 'gpsLocationExternal']


@cache
def page() -> bytes:
  """One file with the icon in it: the page may not load anything else."""
  return PAGE.read_bytes().replace(b"{{preview}}", PREVIEW.read_bytes()).replace(b"{{icon}}", base64.b64encode(ICON.read_bytes()))


def get_token(params: Params) -> str:
  token = param_str(params, "NavWebToken")
  if not token:
    token = secrets.token_urlsafe(12)
    params.put("NavWebToken", token, block=True)
  return token


def private_address(address: str) -> bool:
  try:
    ip = ipaddress.ip_address(address.split('%', maxsplit=1)[0])
  except ValueError:
    return False
  if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
    ip = ip.ipv4_mapped
  # is_private also covers documentation ranges and the like; the carrier side of LTE (100.64/10) is not private
  return ip.is_loopback or ip.is_link_local or (ip.is_private and not ip.is_unspecified)


def device_address() -> str | None:
  """The address a phone can reach: Wi-Fi first, else the default route's if it is a private one."""
  try:
    import fcntl
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
      request = struct.pack('256s', b'wlan0')
      return socket.inet_ntoa(fcntl.ioctl(s.fileno(), 0x8915, request)[20:24])  # SIOCGIFADDR
  except OSError:
    pass
  try:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
      s.connect(('10.255.255.255', 1))  # picks a route, sends nothing
      address = s.getsockname()[0]
      return address if private_address(address) and not address.startswith('127.') else None
  except OSError:
    return None


def page_url(params: Params) -> str | None:
  address = device_address()
  # in the fragment, so the token never appears in a request line or a log
  return f"http://{address}:{PORT}/#{get_token(params)}" if address else None


class LiveStatus:
  """The latest navigation messages, updated from one thread."""

  def __init__(self):
    self.lock = threading.Lock()
    self.instruction: dict | None = None
    self.model: dict | None = None
    self.position: tuple[float, float] | None = None
    self.stop = threading.Event()

  def update(self, sm) -> None:
    from openpilot.selfdrive.navigation.helpers import latest_gps_source
    from openpilot.selfdrive.ui.whiskers.nav_text import steers
    instruction = model = None
    if sm.alive['navInstruction'] and sm.valid['navInstruction']:
      ni = sm['navInstruction']
      instruction = {'text': ni.maneuverPrimaryText, 'secondary': ni.maneuverSecondaryText, 'type': ni.maneuverType,
                     'modifier': ni.maneuverModifier, 'distance': ni.maneuverDistance,
                     'distanceRemaining': ni.distanceRemaining, 'timeRemaining': ni.timeRemaining,
                     'delay': max(0.0, ni.timeRemaining - ni.timeRemainingTypical) if ni.timeRemainingTypical > 0.0 else 0.0}
    if sm.alive['whiskersModelState']:
      ms = sm['whiskersModelState']
      model = {'active': ms.activeModel, 'routeConditioned': ms.routeConditioned, 'steering': steers(sm), 'pending': ms.pendingModel}
    source = latest_gps_source(sm)
    with self.lock:
      self.instruction, self.model = instruction, model
      if source is not None:
        self.position = (sm[source].latitude, sm[source].longitude)

  def run(self) -> None:
    sm = messaging.SubMaster(SERVICES)
    while not self.stop.is_set():
      sm.update(500)
      self.update(sm)
      time.sleep(0.25)


class NavServer(ThreadingHTTPServer):
  daemon_threads = True
  allow_reuse_address = True

  def __init__(self, address, params: Params, live: LiveStatus | None = None):
    self.params = params
    self.live = live or LiveStatus()
    self.token = get_token(params)
    super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
  server: NavServer
  timeout = 15
  server_version = "WhiskersPilot"
  sys_version = ""

  def log_message(self, format, *args):  # noqa: A002 - the base class names it
    pass

  def _send(self, status: int, body: bytes, content_type: str) -> None:
    self.send_response(status)
    self.send_header('Content-Type', content_type)
    self.send_header('Content-Length', str(len(body)))
    self.send_header('Cache-Control', 'no-store')
    self.send_header('X-Content-Type-Options', 'nosniff')
    self.send_header('Referrer-Policy', 'no-referrer')
    self.send_header('Content-Security-Policy', "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; " +
                                                "connect-src 'self'; img-src data:; frame-ancestors 'none'")
    self.end_headers()
    self.wfile.write(body)

  def _json(self, value, status: int = HTTPStatus.OK) -> None:
    self._send(status, json.dumps(value).encode(), 'application/json')

  def _error(self, status: int, message: str) -> None:
    self._json({'error': message}, status)

  def _allowed(self, api: bool, sharing: bool = False) -> bool:
    """sharing: the share token is good enough for this request, and self.share_only says that it is all there was."""
    self.share_only = False
    client = self.client_address[0]
    if not share.may_connect(self.server.params, client, self.connection.getsockname()[0], private_address(client)):
      self._error(HTTPStatus.FORBIDDEN, 'This page can only be reached from a private network.')
      return False
    # a custom header cannot be sent cross-site without CORS, which this server never grants
    offered = self.headers.get('X-Nav-Token') or ''
    if api and not hmac.compare_digest(offered.encode(), self.server.token.encode()):
      self.share_only = sharing and share.token_matches(self.server.params, offered)
      if not self.share_only:
        if sharing:
          share.reply(self, HTTPStatus.UNAUTHORIZED, "Not sent: the token is wrong. Copy it again from the WhiskersPilot page.")
        else:
          self._error(HTTPStatus.UNAUTHORIZED, 'Scan the QR code on the device again.')
        return False
    return True

  def _read_body(self) -> bytes | None:
    """The request body, or None if it is missing or too big. Read before any answer: closing a connection with
    unread data resets it, and the phone would report a network failure instead of the real error."""
    try:
      length = int(self.headers.get('Content-Length') or 0)
    except ValueError:
      return None
    if not 0 < length <= DRAIN_LIMIT:
      return None
    data = self.rfile.read(length)
    return data if length <= MAX_BODY else None

  @staticmethod
  def _parse(data: bytes | None) -> dict:
    if data is None:
      raise ValueError('invalid request size')
    value = json.loads(data)
    if not isinstance(value, dict):
      raise ValueError('expected an object')
    return value

  def _status(self) -> dict:
    params, live = self.server.params, self.server.live
    with live.lock:
      instruction, model = live.instruction, live.model
    return {'enabled': params.get_bool("NavigationEnabled"), 'destination': destinations.current(params),
            'favorites': destinations.favorites(params), 'recents': destinations.recents(params),
            'route': params.get("NavStatus"), 'instruction': instruction, 'model': model,
            'metric': params.get_bool("IsMetric"), 'mapbox': mapbox_token(params) is not None}  # never the token itself

  def do_GET(self):
    url = urlsplit(self.path)
    if not self._allowed(api=url.path.startswith('/api/')):
      return
    if url.path == '/':
      self._send(HTTPStatus.OK, page(), 'text/html; charset=utf-8')
    elif url.path == '/api/status':
      self._json(self._status())
    elif url.path == '/api/search':
      query = (parse_qs(url.query).get('q') or [''])[0][:200]
      with self.server.live.lock:
        near = self.server.live.position
      try:
        places = search(query, near or destinations.last_position(self.server.params), self.server.params)
      except GeocodeError as e:
        self._error(HTTPStatus.BAD_GATEWAY, f'The search failed ({e}).')
        return
      self._json({'places': [{'place_name': p.name, 'place_details': p.details, 'latitude': p.latitude,
                              'longitude': p.longitude, 'distance': p.distance, 'note': p.note} for p in places]})
    elif url.path in EXTRA_GET:
      EXTRA_GET[url.path](self, parse_qs(url.query))
    else:
      self._error(HTTPStatus.NOT_FOUND, 'not found')

  def do_POST(self):
    data = self._read_body()
    sharing = self.path in share.PATHS
    if not self._allowed(api=True, sharing=sharing):
      return
    params = self.server.params
    try:
      # a Shortcut may send what was shared as it is, without JSON around it
      plain = sharing and data is not None and not data.lstrip().startswith((b'{', b'['))
      body = {'text': data.decode('utf-8', 'replace')} if plain else self._parse(data)
      if sharing and (self.share_only or self.path == '/api/share' or {'text', 'url'} & body.keys()):
        share.post_share(self, body)
        return
      if self.path == '/api/destination':
        destinations.set_destination(params, body)
      elif self.path == '/api/destination/clear':
        destinations.clear_destination(params)
      elif self.path == '/api/favorite':
        destinations.set_favorite(params, body['slot'], body.get('place'))
      elif self.path == '/api/mapbox':
        token = str(body['token']).strip()
        if token and (problem := check_mapbox_token(token)):
          self._error(HTTPStatus.BAD_REQUEST, f'Token not saved: {problem}')
          return
        params.put("MapboxToken", token, block=True) if token else params.remove("MapboxToken")
      elif self.path in EXTRA_POST:
        EXTRA_POST[self.path](self, body)
        return
      else:
        self._error(HTTPStatus.NOT_FOUND, 'not found')
        return
    except (ValueError, KeyError, TypeError, AttributeError) as e:
      if sharing and self.share_only:
        share.reply(self, HTTPStatus.BAD_REQUEST, "Not sent: there was no place in the request.")
      else:
        self._error(HTTPStatus.BAD_REQUEST, f'That request was not understood ({type(e).__name__}).')
      return
    self._json(self._status())


def main():
  params = Params()
  server = NavServer(('0.0.0.0', PORT), params)
  threading.Thread(target=server.live.run, daemon=True).start()
  threading.Thread(target=appointments.run, args=(params, server.live.stop), daemon=True).start()
  cloudlog.warning(f"navweb listening on port {PORT}")
  server.serve_forever()


if __name__ == "__main__":
  main()
