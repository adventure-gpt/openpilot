"""Reading a place out of what a map app's share button hands over (WhiskersPilot).

The link formats of Google, Apple, OpenStreetMap and Waze aren't documented and will change, so everything here is a best
effort: what can't be read becomes a name to search for. Most links say where they lead by themselves. A few (short links,
Apple's place numbers) have to be opened, which is done under tight rules, see resolve().
"""
from __future__ import annotations

import ipaddress
import re
import socket
import time
from dataclasses import dataclass, replace
from html import unescape
from urllib.parse import parse_qsl, unquote, unquote_plus, urljoin, urlsplit, urlunsplit

import requests

from openpilot.selfdrive.navigation.geocode import valid_coordinates
from openpilot.selfdrive.navigation.providers import USER_AGENT

MAX_TEXT = 4000
MAX_HOPS = 5
MAX_PAGE = 512 * 1024
HOP_TIMEOUT = 6.0
RESOLVE_TIME = 12.0

# every host a link may be opened at, at every step of a redirect
SHORT_HOSTS = {'maps.app.goo.gl', 'goo.gl', 'maps.apple', 'osm.org'}
APPLE_HOSTS = {'maps.apple.com', 'maps.apple'}
OSM_HOSTS = {'openstreetmap.org', 'www.openstreetmap.org', 'osm.org', 'www.osm.org'}
WAZE_HOSTS = {'waze.com', 'www.waze.com', 'ul.waze.com'}
GOOGLE_HOST = re.compile(r'(?:www\.|maps\.)?google\.(?:com|ad|ae|at|be|bg|ca|ch|cl|cz|de|dk|ee|es|fi|fr|gr|hr|hu|ie|is|it|li|lt|lu|lv|nl|no|pl|pt|ro|rs|' +
                         r'se|si|sk|co\.(?:id|il|in|jp|kr|nz|th|uk|za)|com\.(?:ar|au|br|co|eg|hk|mx|my|pe|ph|sg|tr|tw|ua|vn))')

URL = re.compile(r'(?:https?://|geo:)[^\s<>"\']+', re.IGNORECASE)
PAIR = re.compile(r'\s*(?:loc:)?\s*([+-]?\d{1,2}(?:\.\d+)?)\s*[, ]\s*\+?(-?\d{1,3}(?:\.\d+)?)\s*')
# words an app puts around what is shared, which are no part of the place
BOILERPLATE = re.compile(r'^(?:check out|here is|take a look at|i\'m sharing|shared from)\s+|\s*(?:on google maps|in apple maps|- google maps)\s*[:.]?$',
                         re.IGNORECASE)
NOT_A_NAME = re.compile(r'^(?:dropped pin|marked location|my location|current location|pinned location|google maps|apple maps|' +
                        r'united states|[\d\s().+-]{7,})[:.]?$', re.IGNORECASE)  # the last alternative: a phone number


class LinkError(Exception):
  pass


@dataclass(frozen=True)
class Shared:
  latitude: float | None = None
  longitude: float | None = None
  name: str = ''
  address: str = ''
  near: tuple[float, float] | None = None  # where the map was looking: a bias for a search, not the place

  @property
  def located(self) -> bool:
    return self.latitude is not None

  @property
  def empty(self) -> bool:
    return not (self.located or self.name or self.address)


def pair(text: str) -> tuple[float, float] | None:
  match = PAIR.fullmatch(text or '')
  if match is None or not valid_coordinates(match[1], match[2]) or (float(match[1]), float(match[2])) == (0.0, 0.0):
    return None
  return float(match[1]), float(match[2])


def _at(point: tuple[float, float] | None, name: str = '', address: str = '') -> Shared:
  return Shared(point[0], point[1], name, address) if point else Shared(name=name, address=address)


def _query(text: str) -> dict[str, str]:
  return {key.lower(): value.strip() for key, value in parse_qsl(text, keep_blank_values=False)}


def _clean(text: str) -> str:
  return ' '.join(text.split())[:200]


def is_google(host: str) -> bool:
  return GOOGLE_HOST.fullmatch(host) is not None


def allowed_host(host: str) -> bool:
  return host in SHORT_HOSTS | APPLE_HOSTS | OSM_HOSTS | WAZE_HOSTS or host == 'consent.google.com' or is_google(host)


def read_geo(url: str) -> Shared:
  """geo:lat,lon?q=lat,lon(Label), or geo:0,0?q=an address."""
  body, _, query = url[4:].partition('?')
  point = pair(body.split(';')[0])
  q = unquote_plus(_query(query).get('q', '')) if query else ''
  label = ''
  if match := re.fullmatch(r'(.*?)\s*\((.*)\)\s*', q):
    q, label = match[1], match[2]
  if (at := pair(q)) is not None:
    return _at(at, _clean(label))
  if q:
    return Shared(name=_clean(label), address=_clean(q), near=point)
  return _at(point, _clean(label))


def read_google(url: str) -> Shared:
  parts = urlsplit(url)
  path, query = unquote(parts.path), _query(parts.query)
  view = None
  if match := re.search(r'/@(-?\d+\.\d+),(-?\d+\.\d+)', path):
    view = pair(f"{match[1]},{match[2]}")
  data = path.partition('/data=')[2]
  # the pin of the place; in directions the waypoints are !1d<longitude>!2d<latitude>, and the last one is where to
  pins = [pair(f"{a},{b}") for a, b in re.findall(r'!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)', data)]
  stops = [pair(f"{b},{a}") for a, b in re.findall(r'!1d(-?\d+\.\d+)!2d(-?\d+\.\d+)', data)]

  segments = [s for s in path.split('/') if s]
  kind = next((s for s in segments if s in ('place', 'dir', 'search')), '')
  after = segments[segments.index(kind) + 1:] if kind else []
  words = [s for s in after if not s.startswith(('@', 'data='))]

  if kind == 'dir' or 'destination' in query or 'daddr' in query:
    target = query.get('destination') or query.get('daddr') or (words[-1].replace('+', ' ') if words else '')
    point = pair(target) or (stops[-1] if stops and stops[-1] else None)
    return _at(point, '' if pair(target) else _clean(target))

  name = ''
  if kind in ('place', 'search') and words:
    name = words[0].replace('+', ' ')
  if (point := pair(name)) is not None:
    return _at(point)
  if re.search(r'\d°\s*\d', name):  # degrees and minutes: the pin says it better
    name = ''
  text = query.get('q') or query.get('query') or ''
  if (point := pair(text)) is not None:
    return _at(point)
  name = _clean(name or text)
  if pins and pins[-1]:
    return _at(pins[-1], name)
  if point := pair(query.get('ll', '') or query.get('center', '')):
    return _at(point, name)
  if kind == 'search' or (text and kind != 'place'):
    return Shared(name=name, near=view)
  return _at(view, name)


def read_apple(url: str) -> Shared:
  query = _query(urlsplit(url).query)
  name, address = _clean(query.get('name') or query.get('q') or ''), _clean(query.get('address') or '')
  for key in ('destination', 'daddr'):
    if target := query.get(key):
      point = pair(target)
      return _at(point, '' if point else _clean(target))
  point = pair(query.get('coordinate', '')) or pair(query.get('ll', ''))
  if (typed := pair(name)) is not None:
    point, name = point or typed, ''
  shared = _at(point, name, address)
  return shared if point else replace(shared, near=pair(query.get('sll', '')))


def read_osm(url: str) -> Shared:
  parts = urlsplit(url)
  query = _query(parts.query)
  if route := query.get('route'):
    return _at(pair(route.split(';')[-1]))
  if point := pair(f"{query.get('mlat', '')},{query.get('mlon', '')}"):
    return _at(point)
  if match := re.search(r'map=\d+(?:\.\d+)?/(-?\d+\.\d+)/(-?\d+\.\d+)', parts.fragment):
    return _at(pair(f"{match[1]},{match[2]}"))
  return Shared(name=_clean(query.get('query', '')))


def _geohash(code: str) -> tuple[float, float] | None:
  alphabet = '0123456789bcdefghjkmnpqrstuvwxyz'
  spans = [[-180.0, 180.0], [-90.0, 90.0]]
  if len(code) < 6 or any(c not in alphabet for c in code):
    return None
  bit = 0
  for c in code:
    for shift in (4, 3, 2, 1, 0):
      span = spans[bit % 2]
      span[0 if (alphabet.index(c) >> shift) & 1 else 1] = sum(span) / 2
      bit += 1
  return round(sum(spans[1]) / 2, 6), round(sum(spans[0]) / 2, 6)


def read_waze(url: str) -> Shared:
  parts = urlsplit(url)
  query = _query(parts.query)
  point = pair(query.get('ll', '')) or pair(query.get('latlng', '')) or pair(query.get('to', '').removeprefix('ll.'))
  if point is None and (match := re.search(r'/ul/h([0-9a-z]+)', parts.path)):  # waze.com/ul/h<geohash>
    point = _geohash(match[1])
  return _at(point, _clean(query.get('q', '')))


def read_link(url: str) -> Shared:
  """What a link says by itself, without opening it."""
  if url[:4].lower() == 'geo:':
    return read_geo(url)
  parts = urlsplit(url)
  host = (parts.hostname or '').lower()
  if host == 'consent.google.com':  # Google's cookie question: the link wanted is in it, no need to answer
    return read_link(_query(parts.query).get('continue', 'https://example.invalid/'))
  if host in APPLE_HOSTS:
    return read_apple(url)
  if host in OSM_HOSTS:
    return read_osm(url)
  if host in WAZE_HOSTS:
    return read_waze(url)
  if is_google(host) and (host.startswith('maps.') or parts.path.startswith('/maps')):
    return read_google(url)
  return Shared()


def read_apple_page(page: str) -> Shared:
  """maps.apple.com/place?place-id=... only says where it is in the page it serves."""
  def meta(name: str) -> str:
    match = re.search(rf'<meta[^>]+(?:property|name)="{name}"\s+content="([^"]*)"', page)
    return unescape(match[1]).strip() if match else ''

  point = pair(f"{meta('place:location:latitude')},{meta('place:location:longitude')}")
  if point is None:
    return Shared()
  where = re.search(r'View details about .*? in (.*?) on Apple Maps', meta('description'))
  return _at(point, _clean(meta('og:title')), _clean(where[1]) if where else '')


def public_host(host: str) -> bool:
  """Every address of this name is on the public internet: no request may be sent into a private network."""
  try:
    addresses = {info[4][0] for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
    return bool(addresses) and all(ipaddress.ip_address(str(a).split('%')[0]).is_global for a in addresses)
  except (OSError, ValueError):
    return False


def _secure(url: str) -> str:
  """The same link over https, refused unless the host is one of the map services."""
  parts = urlsplit(url)
  host = (parts.hostname or '').lower()
  if parts.scheme not in ('http', 'https') or parts.username or parts.password or parts.port not in (None, 80, 443) or not allowed_host(host):
    raise LinkError("not a map link")
  if host == 'goo.gl' and not parts.path.startswith('/maps/'):
    raise LinkError("not a map link")
  return urlunsplit(('https', host, parts.path, parts.query, ''))


def _needs_opening(url: str, shared: Shared) -> bool:
  parts = urlsplit(url)
  host = (parts.hostname or '').lower()
  if host == 'consent.google.com':
    return False
  if host in ('maps.app.goo.gl', 'goo.gl', 'maps.apple') or (host == 'osm.org' and parts.path.startswith('/go/')):
    return True
  if host == 'maps.apple.com':  # place-id and auid links
    return not shared.located and not shared.address and not shared.name
  return shared.empty and (is_google(host) or host in OSM_HOSTS)


def resolve(url: str) -> Shared:
  """Read a link, opening it if it doesn't say enough by itself.

  https only, only the map services' own hosts at every redirect, never a private address, no cookies (each request
  is on its own), and limits on the size, the number of redirects and the time. Only Apple's place pages are read;
  elsewhere the address a redirect points at is all that is wanted. Never logs the link.
  """
  if url[:4].lower() == 'geo:':
    return read_geo(url)
  deadline = time.monotonic() + RESOLVE_TIME
  url = _secure(url)
  for _ in range(MAX_HOPS + 1):
    shared = read_link(url)
    if not _needs_opening(url, shared):
      return shared
    host = urlsplit(url).hostname or ''
    remaining = deadline - time.monotonic()
    if remaining <= 0 or not public_host(host):
      break
    try:
      with requests.get(url, allow_redirects=False, stream=True, timeout=min(HOP_TIMEOUT, remaining), headers={'User-Agent': USER_AGENT}) as response:
        if response.is_redirect or response.status_code in (301, 302, 303, 307, 308):
          url = _secure(urljoin(url, response.headers.get('Location', '')))
          continue
        if response.status_code != 200:
          raise LinkError(f"the link answered {response.status_code}")
        if host not in APPLE_HOSTS:
          return shared
        page = bytearray()
        for chunk in response.iter_content(16 * 1024):
          page += chunk
          if len(page) >= MAX_PAGE or time.monotonic() > deadline or b'</head>' in page:
            break
        return read_apple_page(page[:MAX_PAGE].decode('utf-8', 'replace'))
    except requests.RequestException:
      raise LinkError("the link couldn't be opened") from None
  raise LinkError("the link couldn't be followed")


def split_text(text: str) -> tuple[list[str], list[str]]:
  """(links, the other lines that say something about the place)."""
  text = text[:MAX_TEXT]
  links = [m.rstrip('.,;)]') if not m.lower().startswith('geo:') else m.rstrip('.,;') for m in URL.findall(text)]
  lines = []
  for line in URL.sub(' ', text).replace('\r', '\n').split('\n'):
    line = BOILERPLATE.sub('', _clean(line)).strip(' ,;:|-')
    if line and not NOT_A_NAME.fullmatch(line):
      lines.append(line)
  return links, lines[:6]
