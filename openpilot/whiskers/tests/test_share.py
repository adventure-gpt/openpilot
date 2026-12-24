"""Sharing a place from a phone: reading the links, opening them safely, deciding what is meant, and the second token."""
from __future__ import annotations

import socket
import threading
import unittest
from unittest.mock import MagicMock, patch

import requests

from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.navigation import destinations, geocode
from openpilot.whiskers import features, share, share_links
from openpilot.whiskers.navweb import NavServer, get_token
from openpilot.whiskers.share_links import LinkError, Shared

# Boston Public Library
LAT, LON = 42.3493, -71.0781
PIN = "/data=!3m1!4b1!4m6!3m5!1s0x89e37a0:0x1!8m2!3d42.3493!4d-71.0781!16s"


def at(shared: Shared) -> tuple:
  return (shared.latitude, shared.longitude, shared.name)


def feature(lat: float, lon: float, **properties) -> dict:
  return {'geometry': {'coordinates': [lon, lat]}, 'properties': {'countrycode': 'US', **properties}}


def found(*features_):
  """Photon answers this; the other services know nothing."""
  return patch.object(geocode, '_get', lambda url, params: {'features': list(features_)} if 'photon' in url else
                      [] if 'nominatim' in url else {'features': []})


LIBRARY = feature(LAT, LON, name='Boston Public Library', housenumber='700', street='Boylston Street', city='Boston', state='Massachusetts',
                  type='house')
BRANCH = feature(42.36, -71.06, name='Boston Public Library', housenumber='25', street='Parmenter Street', city='Boston', state='Massachusetts',
                 type='house')


class Page:
  def __init__(self, status: int = 200, location: str = '', body: bytes = b''):
    self.status_code, self.headers, self.body = status, {'Location': location} if location else {}, body
    self.is_redirect = bool(location)
    self.read = 0

  def __enter__(self):
    return self

  def __exit__(self, *args):
    return False

  def iter_content(self, size):
    for i in range(0, len(self.body), size):
      self.read += size
      yield self.body[i:i + size]


class Web:
  """Stands in for `requests` in share_links: every address it was asked to open is kept."""
  RequestException = requests.RequestException

  def __init__(self, pages: dict):
    self.pages, self.opened = pages, []

  def get(self, url, **kwargs):
    assert kwargs['allow_redirects'] is False and kwargs['stream'] and 0 < kwargs['timeout'] <= share_links.HOP_TIMEOUT
    assert set(kwargs['headers']) == {'User-Agent'}, "no cookies and nothing else about us"
    self.opened.append(url)
    page = self.pages[url]
    if isinstance(page, Exception):
      raise page
    return page


def web(pages: dict, public: bool = True):
  fake = Web(pages)
  both = patch.multiple(share_links, requests=fake, public_host=MagicMock(return_value=public))
  return fake, both


class TestLinks(unittest.TestCase):
  def test_google(self):
    place = "https://www.google.com/maps/place/Boston+Public+Library/@42.35,-71.09,17z" + PIN
    self.assertEqual(at(share_links.read_link(place)), (LAT, LON, "Boston Public Library"))  # the pin, not where the map looked
    for url in ("https://www.google.com/maps/@42.3493,-71.0781,17z", "https://maps.google.com/?q=42.3493,-71.0781",
                "https://www.google.com/maps/search/42.3493,+-71.0781?entry=tts", "https://maps.google.com/maps?ll=42.3493,-71.0781",
                "https://www.google.co.uk/maps/search/?api=1&query=42.3493%2C-71.0781"):
      self.assertEqual(at(share_links.read_link(url))[:2], (LAT, LON), url)
    degrees = "https://www.google.com/maps/place/42%C2%B020'57.5%22N+71%C2%B004'41.2%22W/@42.35,-71.09,80m/data=!4m4!8m2!3d42.3493!4d-71.0781"
    self.assertEqual(at(share_links.read_link(degrees)), (LAT, LON, ''))
    route = """https://www.google.com/maps/dir/South+Station/Boston+Public+Library/@42.35,-71.07,14z/data=!4m14!4m13!1m5!1m1!1s0x1:0x2
      !2m2!1d-71.0552!2d42.3519!1m5!1m1!1s0x3:0x4!2m2!1d-71.0781!2d42.3493!3e0""".replace('\n      ', '')
    self.assertEqual(at(share_links.read_link(route)), (LAT, LON, "Boston Public Library"))  # where the route ends
    named = share_links.read_link("https://www.google.com/maps/place/Old+State+House,+206+Washington+St,+Boston,+MA/data=!4m2!3m1!1s0x1:0x2")
    self.assertEqual((named.located, named.name), (False, "Old State House, 206 Washington St, Boston, MA"))
    searched = share_links.read_link("https://www.google.com/maps/search/coffee/@42.35,-71.09,15z")
    self.assertEqual((searched.located, searched.name, searched.near), (False, "coffee", (42.35, -71.09)))
    consent = "https://consent.google.com/ml?continue=https%3A%2F%2Fwww.google.com%2Fmaps%2F%4042.3493%2C-71.0781%2C17z&gl=DE"
    self.assertEqual(at(share_links.read_link(consent))[:2], (LAT, LON))

  def test_apple(self):
    new = "https://maps.apple.com/place?address=700%20Boylston%20St,%20Boston,%20MA&coordinate=42.3493,-71.0781&name=Boston%20Public%20Library"
    shared = share_links.read_link(new)
    self.assertEqual((at(shared), shared.address), ((LAT, LON, "Boston Public Library"), "700 Boylston St, Boston, MA"))
    self.assertEqual(at(share_links.read_link("http://maps.apple.com/?ll=42.3493,-71.0781&q=Library")), (LAT, LON, "Library"))
    self.assertEqual(at(share_links.read_link("https://maps.apple.com/?daddr=42.3493,-71.0781&dirflg=d")), (LAT, LON, ""))
    self.assertEqual(share_links.read_link("https://maps.apple.com/?daddr=Boston+Common").name, "Boston Common")
    search_only = share_links.read_link("https://maps.apple.com/?q=Aquarium&sll=42.3493,-71.0781")
    self.assertEqual((search_only.located, search_only.near), (False, (LAT, LON)))

  def test_geo_osm_and_waze(self):
    for url in ("geo:42.3493,-71.0781", "geo:42.3493,-71.0781;u=35?z=17", "geo:0,0?q=42.3493,-71.0781(Library)",
                "https://www.openstreetmap.org/?mlat=42.3493&mlon=-71.0781#map=17/42.0/-71.0",
                "https://www.openstreetmap.org/#map=17/42.3493/-71.0781", "https://www.openstreetmap.org/directions?route=42.0,-71.0;42.3493,-71.0781",
                "https://waze.com/ul?ll=42.3493%2C-71.0781&navigate=yes", "https://ul.waze.com/ul?ll=42.3493,-71.0781",
                "https://www.waze.com/live-map/directions?to=ll.42.3493%2C-71.0781"):
      self.assertEqual(at(share_links.read_link(url))[:2], (LAT, LON), url)
    self.assertEqual(share_links.read_link("geo:0,0?q=700+Boylston+St,+Boston").address, "700 Boylston St, Boston")
    hashed = share_links.read_link("https://waze.com/ul/hdrt2yzr")
    self.assertAlmostEqual(hashed.latitude or 0.0, 42.35, delta=0.05)
    self.assertAlmostEqual(hashed.longitude or 0.0, -71.07, delta=0.05)

  def test_nonsense_reads_as_nothing(self):
    for url in ("https://example.com/maps/@42.3,-71.0", "https://maps.google.com.evil.example/?q=1,2", "geo:91,200", "geo:0,0",
                "https://www.google.com/search?q=42.3,-71.0", "https://www.openstreetmap.org/node/1", "https://waze.com/ul/h!!"):
      self.assertTrue(share_links.read_link(url).empty, url)

  def test_the_lines_around_a_link(self):
    links, lines = share_links.split_text("Check out Boston Public Library on Google Maps:\n(617) 555-0100\nhttps://maps.app.goo.gl/abc123.")
    self.assertEqual((links, lines), (["https://maps.app.goo.gl/abc123"], ["Boston Public Library"]))


class TestOpening(unittest.TestCase):
  SHORT = "https://maps.app.goo.gl/abc123"
  LONG = "https://www.google.com/maps/place/Boston+Public+Library/@42.35,-71.09,17z" + PIN

  def test_short_link(self):
    fake, patched = web({self.SHORT: Page(302, self.LONG)})
    with patched:
      self.assertEqual(at(share_links.resolve(self.SHORT)), (LAT, LON, "Boston Public Library"))
    self.assertEqual(fake.opened, [self.SHORT])  # the answer is in the address; Google's page is never read

  def test_apple_page(self):
    short, long = "https://maps.apple/p/abc", "https://maps.apple.com/place?place-id=ICC18&_provider=9902"
    page = b""" <head><meta property="place:location:latitude" content="42.3493"><meta property="place:location:longitude" content="-71.0781">
      <meta property="og:title" content="Boston Public Library &amp; Annex">
      <meta name="description" content=" View details about Boston Public Library in Boston, MA United States on Apple Maps. More."></head>"""
    body = Page(body=page + b'x' * (4 * share_links.MAX_PAGE))
    _, patched = web({short: Page(301, long), long: body})
    with patched:
      shared = share_links.resolve(short)
    self.assertEqual(at(shared), (LAT, LON, "Boston Public Library & Annex"))
    self.assertEqual(shared.address, "Boston, MA United States")
    self.assertLess(body.read, 64 * 1024)  # nothing past the header is read

  def test_only_map_services_over_https(self):
    fake, patched = web({})
    with patched:
      for url in ("https://example.com/", "https://127.0.0.1/maps", "https://maps.app.goo.gl:8082/x", "https://u:p@maps.apple.com/?ll=1,2",
                  "https://goo.gl/abc"):
        with self.assertRaises(LinkError, msg=url):
          share_links.resolve(url)
    self.assertEqual(fake.opened, [])
    self.assertEqual(share_links._secure("http://maps.app.goo.gl/x#frag"), "https://maps.app.goo.gl/x")

  def test_every_redirect_is_checked(self):
    for where in ("https://evil.example/", "http://192.168.1.1/", "https://[::1]/", "file:///etc/passwd", "ftp://maps.apple.com/"):
      fake, patched = web({self.SHORT: Page(302, where)})
      with patched, self.assertRaises(LinkError, msg=where):
        share_links.resolve(self.SHORT)
      self.assertEqual(fake.opened, [self.SHORT])

  def test_never_into_a_private_network(self):
    fake, patched = web({}, public=False)
    with patched, self.assertRaises(LinkError):
      share_links.resolve(self.SHORT)
    self.assertEqual(fake.opened, [])
    for address, public in (('192.168.1.1', False), ('127.0.0.1', False), ('100.64.0.1', False), ('::1', False), ('142.250.80.46', True)):
      with patch('socket.getaddrinfo', return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, '', (address, 443))]):
        self.assertEqual(share_links.public_host('maps.app.goo.gl'), public, address)
    with patch('socket.getaddrinfo', side_effect=OSError):
      self.assertFalse(share_links.public_host('maps.app.goo.gl'))

  def test_limits(self):
    loop = {self.SHORT: Page(302, self.SHORT)}
    fake, patched = web(loop)
    with patched, self.assertRaises(LinkError):
      share_links.resolve(self.SHORT)
    self.assertEqual(len(fake.opened), share_links.MAX_HOPS + 1)
    for answer in (Page(404), requests.ConnectionError("https://maps.app.goo.gl/secret")):
      _, patched = web({self.SHORT: answer})
      with patched, self.assertRaises(LinkError) as caught:
        share_links.resolve(self.SHORT)
      self.assertNotIn("goo.gl", str(caught.exception))


class TestFinding(OpenpilotTestCase):
  def find(self, text: str) -> share.Result:
    return share.find(text, Params())

  def test_coordinates_in_the_link_need_no_search(self):
    with patch.object(geocode, '_get', side_effect=AssertionError("no search")):
      result = self.find("Boston Public Library\nhttps://maps.apple.com/?ll=42.3493,-71.0781")
      self.assertEqual(result.message, "Sent to your car: Boston Public Library")
      assert result.place
      self.assertEqual((result.place['latitude'], result.place['longitude']), (LAT, LON))
      typed = self.find("Trailhead\n42.3493, -71.0781").place
      self.assertEqual((typed or {}).get('place_name'), "Trailhead")

  def test_a_name_and_address_in_plain_text(self):
    with found(LIBRARY):
      result = self.find("Boston Public Library\n700 Boylston St\nBoston, MA 02116\nUnited States")
    self.assertEqual(result.message, "Sent to your car: Boston Public Library")

  def test_two_places_of_that_name_are_offered_not_guessed(self):
    with found(LIBRARY, BRANCH):
      result = self.find("Boston Public Library")
    self.assertIsNone(result.place)
    self.assertEqual(len(result.candidates), 2)
    self.assertTrue(result.message.startswith("Not sent yet") and "Parmenter" in result.message, result.message)

  def test_a_closest_match_is_not_sent(self):
    with found(feature(42.1, -71.5, name='Boylston Street', city='Boston', state='Massachusetts', type='street')):
      result = self.find("700 Boylston Street, Boston, Massachusetts")
    self.assertIsNone(result.place)
    self.assertIn("no number 700", result.candidates[0]['note'])

  def test_a_link_that_cannot_be_read_falls_back_to_the_name(self):
    _, patched = web({"https://maps.app.goo.gl/x1": requests.Timeout()})
    with patched, found(LIBRARY):
      self.assertEqual(self.find("Boston Public Library https://maps.app.goo.gl/x1").message, "Sent to your car: Boston Public Library")
    with patched, found():
      self.assertIn("couldn't be opened", self.find("https://maps.app.goo.gl/x1").message)

  def test_nothing_found_and_no_connection(self):
    with found():
      self.assertIn("couldn't find", self.find("Nowhere Special").message)
    with patch.object(geocode, '_get', side_effect=geocode.GeocodeError("x")):
      self.assertIn("internet connection", self.find("Nowhere Special").message)
    self.assertIn("no place found", self.find("   ").message)


class TestServer(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.params = Params()
    self.params.put_bool("NavigationEnabled", True, block=True)
    self.server = NavServer(('127.0.0.1', 0), self.params)
    threading.Thread(target=self.server.serve_forever, daemon=True).start()
    self.addCleanup(self.server.server_close)
    self.addCleanup(self.server.shutdown)
    self.url = f"http://127.0.0.1:{self.server.server_port}"
    self.full = {'X-Nav-Token': get_token(self.params)}
    self.shortcut = {'X-Nav-Token': share.get_share_token(self.params)}

  def post(self, path, headers, **kwargs):
    return requests.post(self.url + path, headers=headers, timeout=5, **kwargs)

  def get(self, path, headers):
    return requests.get(self.url + path, headers=headers, timeout=5)

  def test_on_by_default(self):
    self.assertTrue(features.on(self.params, "WhiskersPhoneShare"))
    self.assertFalse(features.on(self.params, "WhiskersTailnetPage"))

  def test_a_shortcut_gets_one_short_line(self):
    link = {'text': 'Boston Public Library\nhttps://maps.apple.com/?ll=42.3493,-71.0781'}
    for path in ('/api/share', '/api/destination'):
      response = self.post(path, self.shortcut, json=link)
      self.assertEqual((response.status_code, response.text), (200, "Sent to your car: Boston Public Library"), path)
      self.assertTrue(response.headers['Content-Type'].startswith('text/plain'))
    self.assertEqual(destinations.current(self.params)['latitude'], LAT)
    # the text as it is, without JSON around it (Android), and coordinates
    self.assertIn("Sent", self.post('/api/share', self.shortcut, data=b'geo:42.0,-71.0?q=42.0,-71.0(Pond)').text)
    self.assertEqual(self.post('/api/destination', self.shortcut, json={'latitude': 41.5, 'longitude': -71.0, 'place_name': 'Dock'}).text,
                     "Sent to your car: Dock")

  def test_the_share_token_can_do_nothing_else(self):
    for path in ('/api/status', '/api/search?q=x', '/api/share', '/api/share/setup', '/api/health'):
      self.assertEqual(self.get(path, self.shortcut).status_code, 401, path)
    destinations.set_destination(self.params, {'latitude': 1, 'longitude': 2})
    for path, body in (('/api/destination/clear', {'clear': True}), ('/api/favorite', {'slot': 'home', 'place': None}),
                       ('/api/mapbox', {'token': ''}), ('/api/calendar', {'url': ''}), ('/api/share/token', {})):
      self.assertEqual(self.post(path, self.shortcut, json=body).status_code, 401, path)
    self.assertIsNotNone(destinations.current(self.params))
    reply = self.post('/api/share', self.shortcut, json={'text': 'geo:42,-71'}, params={}).text
    self.assertNotIn(get_token(self.params), reply)

  def test_wrong_token_and_bad_requests(self):
    for headers in ({}, {'X-Nav-Token': 'wrong'}):
      response = self.post('/api/share', headers, json={'text': 'geo:42,-71'})
      self.assertEqual(response.status_code, 401)
      self.assertTrue(response.text.startswith("Not sent"))
    for body in ({}, {'text': '  '}, {'text': 5}):
      self.assertEqual(self.post('/api/share', self.shortcut, json=body).status_code, 400, body)
    self.assertEqual(self.post('/api/destination', self.full, json=[1]).status_code, 400)
    self.assertEqual(self.post('/api/share', self.shortcut, data=b'x' * 20000).status_code, 400)
    self.assertIsNone(destinations.current(self.params))

  def test_turned_off(self):
    self.params.put_bool("WhiskersPhoneShare", False, block=True)
    for path, body in (('/api/share', {'text': 'geo:42,-71'}), ('/api/destination', {'latitude': 1, 'longitude': 2})):
      response = self.post(path, self.shortcut, json=body)
      self.assertEqual(response.status_code, 403, path)
      self.assertIn("turned off", response.text)
    self.assertIsNone(destinations.current(self.params))
    # the page itself is as before
    self.assertEqual(self.post('/api/destination', self.full, json={'latitude': 1, 'longitude': 2}).json()['destination']['latitude'], 1)

  def test_candidates_wait_on_the_page_until_one_is_picked(self):
    with found(LIBRARY, BRANCH):
      response = self.post('/api/share', self.shortcut, json={'text': 'Boston Public Library'})
    self.assertTrue(response.text.startswith("Not sent yet"))
    self.assertIsNone(destinations.current(self.params))
    waiting = self.get('/api/share', self.full).json()['candidates']
    self.assertEqual(len(waiting), 2)
    self.post('/api/destination', self.full, json=waiting[1])
    self.assertEqual(self.get('/api/share', self.full).json()['candidates'], [])

  def test_setup_and_a_new_token(self):
    setup = self.get('/api/share/setup', self.full).json()
    self.assertEqual(setup, {'urls': [f"{self.url}/api/share"], 'token': self.shortcut['X-Nav-Token']})
    new = self.post('/api/share/token', self.full, json={}).json()['token']
    self.assertNotEqual(new, setup['token'])
    self.assertEqual(self.post('/api/share', self.shortcut, json={'text': 'geo:42,-71'}).status_code, 401)
    self.assertEqual(self.post('/api/share', {'X-Nav-Token': new}, json={'text': 'geo:42,-71'}).status_code, 200)
    page = requests.get(self.url, timeout=5).text
    self.assertNotIn(new, page)

  def test_what_was_shared_is_not_logged(self):
    with patch.object(share, 'cloudlog') as log, patch.object(share_links, 'resolve', side_effect=RuntimeError("secret place")):
      with found():
        self.post('/api/share', self.shortcut, json={'text': 'secret place https://maps.app.goo.gl/zz'})
    self.assertNotIn("secret", str(log.mock_calls))


class TestWhoIsAnswered(OpenpilotTestCase):
  def may(self, client: str, local: str = '192.168.1.2') -> bool:
    from openpilot.whiskers.navweb import private_address
    with patch.object(share, 'tailscale_interface_address', return_value='100.101.1.1'):
      return share.may_connect(Params(), client, local, private_address(client))

  def test_default_is_the_local_network_only(self):
    for client in ('192.168.1.5', '10.0.0.2', '127.0.0.1', '::ffff:192.168.1.5'):
      self.assertTrue(self.may(client), client)
    for client in ('100.101.1.9', 'fd7a:115c:a1e0::9', '::ffff:100.101.1.9', '8.8.8.8', 'x'):
      self.assertFalse(self.may(client, '100.101.1.1'), client)

  def test_tailscale_when_asked_for(self):
    Params().put_bool("WhiskersTailnetPage", True, block=True)
    self.assertTrue(self.may('100.101.1.9', '100.101.1.1'))
    self.assertTrue(self.may('fd7a:115c:a1e0::9'))
    # the same numbers from the phone network are a stranger
    self.assertFalse(self.may('100.101.1.9', '100.70.0.3'))
    for client in ('8.8.8.8', '2001:4860:4860::8888', '100.200.0.1'):
      self.assertFalse(self.may(client, '100.101.1.1'), client)

  def test_tailscale_without_an_interface_arrives_from_the_device_itself(self):
    Params().put("WhiskersCloudProxy", "127.0.0.1:1055", block=True)
    self.assertFalse(self.may('127.0.0.1'))
    Params().put_bool("WhiskersTailnetPage", True, block=True)
    self.assertTrue(self.may('127.0.0.1'))


if __name__ == "__main__":
  unittest.main()
