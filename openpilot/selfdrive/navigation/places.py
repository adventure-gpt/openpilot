"""Businesses, sights and towns in the map on this device (WhiskersPilot): search by name or by kind ("gas", "coffee in Lincoln"), closest first.

The places are in a file of their own beside the map, `<name>.places.sqlite`, made on the PC by openpilot/tools/whiskers/map_places.py from
OpenStreetMap. geocode.py calls search(); nothing here uses the network. A place is found when every word that was typed is in its name, its
brand or its town. If there is none, one word may be missing, and the result says so.
"""
from __future__ import annotations

import difflib
import math
import re
import sqlite3
from dataclasses import dataclass, replace
from pathlib import Path

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation import address
from openpilot.selfdrive.navigation.tile_sources import media_dir

SUFFIX = ".places.sqlite"
FORMAT = 1
COORDINATE = 1e-6
MAX_RESULTS = 12
SAME_PLACE = 0.15  # km: two entries of one name closer than this are one place
TOWN = "Town"
OFFICES = {"Lawyer", "Company", "Insurance", "Estate agent", "Accountant", "Financial advisor"}  # rarely what a name that also fits others means
NO_ROAD = {"Peak", "Lake", "Spring", "Cave entrance"}  # few go there by car, and what goes by the same name mostly has a parking lot

# in `word`, a plain word is one of the name, "@lincoln" one of the town, "@nh" the state, "=gas" the kind
SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE place (id INTEGER PRIMARY KEY, lat INTEGER, lon INTEGER, name TEXT, label TEXT, street TEXT, town TEXT, state TEXT);
CREATE TABLE word (word TEXT, place INTEGER, PRIMARY KEY (word, place)) WITHOUT ROWID;
CREATE TABLE term (word TEXT PRIMARY KEY, uses INTEGER) WITHOUT ROWID;
"""

# kind: what people type for it
KINDS = {
  "gas": "gas|gas station|gas stations|gasoline|fuel|petrol|diesel|service station",
  "charging": "charging|charger|chargers|ev charger|ev charging|ev|charging station|charging stations|car charger",
  "coffee": "coffee|coffee shop|coffee shops|cafe|cafes|espresso",
  "food": "food|eat|restaurant|restaurants|lunch|dinner|places to eat|somewhere to eat|diner|diners",
  "fastfood": "fast food|drive thru|drive through",  # codespell:ignore thru
  "burger": "burger|burgers|hamburger|hamburgers|burger place",
  "pizza": "pizza|pizzeria|pizza place",
  "chinese": "chinese|chinese food|chinese restaurant",
  "mexican": "mexican|mexican food|mexican restaurant|tacos",
  "italian": "italian|italian food|italian restaurant",
  "japanese": "japanese|sushi|japanese food|japanese restaurant|sushi restaurant|ramen",
  "thai": "thai|thai food|thai restaurant",
  "indian": "indian|indian food|indian restaurant",
  "bbq": "bbq|barbecue|barbeque|bbq restaurant",
  "seafood": "seafood|seafood restaurant|lobster",
  "steak": "steak|steakhouse|steak house",
  "breakfast": "breakfast|brunch|pancakes",  # codespell:ignore brunch
  "sandwich": "sandwich|sandwiches|subs|deli",
  "bakery": "bakery|donut|donuts|doughnuts|bagel|bagels",  # codespell:ignore doughnuts
  "icecream": "ice cream|icecream",
  "bar": "bar|bars|pub|pubs|brewery|breweries|beer",
  "grocery": "grocery|groceries|grocery store|grocery stores|supermarket|supermarkets|food store",
  "convenience": "convenience store|convenience|corner store|general store|mini mart",
  "liquor": "liquor|liquor store|wine|beer store",
  "pharmacy": "pharmacy|pharmacies|drugstore|drug store|chemist",
  "hospital": "hospital|hospitals|emergency room|er|emergency",
  "doctor": "doctor|doctors|clinic|walk in clinic",
  "dentist": "dentist|dentists",
  "vet": "vet|vets|veterinarian|animal hospital",
  "hotel": "hotel|hotels|motel|motels|inn|lodging|place to stay|hostel|bed and breakfast",
  "camping": "campground|campgrounds|camping|campsite|rv park",
  "bank": "bank|banks|credit union",
  "atm": "atm|atms|cash|cash machine",
  "toilet": "restroom|restrooms|bathroom|bathrooms|toilet|toilets|public restroom",
  "rest": "rest area|rest areas|rest stop|rest stops|service area|service plaza",
  "parking": "parking|parking lot|parking garage|park and ride",
  "park": "park|parks|state park",
  "playground": "playground|playgrounds",
  "dogpark": "dog park|dog parks",
  "golf": "golf|golf course|golf courses",
  "bowling": "bowling|bowling alley",
  "zoo": "zoo|zoos",
  "aquarium": "aquarium|aquariums",
  "waterfall": "waterfall|waterfalls",
  "view": "viewpoint|scenic view|scenic overlook|overlook|lookout",
  "church": "church|churches",
  "visitor": "visitor center|visitors center|tourist information|welcome center",
  "launch": "boat launch|boat ramp",
  "beach": "beach|beaches",
  "trail": "trailhead|trailheads|hiking|trail|trails",
  "ski": "ski|skiing|ski area|ski resort|ski mountain|snowboarding",
  "gym": "gym|gyms|fitness",
  "school": "school|schools",
  "library": "library|libraries",
  "police": "police|police station",
  "post": "post office|post offices|mail",
  "airport": "airport|airports",
  "station": "train station|bus station|train|bus stop",
  "museum": "museum|museums",
  "cinema": "movie theater|movies|cinema|theater",
  "hardware": "hardware|hardware store|home improvement",
  "autoparts": "auto parts|car parts",
  "repair": "mechanic|auto repair|car repair|garage|tires|tire shop",
  "carwash": "car wash|carwash",
  "laundry": "laundromat|laundry",
  "hairdresser": "haircut|hair cut|haircuts|barber|barbershop|hair salon",
  "mall": "mall|shopping mall|shopping center|outlets",
  "clothes": "clothes|clothing|clothing store",
}
SPOKEN = {phrase: kind for kind, phrases in KINDS.items() for phrase in phrases.split("|")}
# what people type for a name that is written another way
ALIASES = {"dunkin donuts": "dunkin", "dunkin donut": "dunkin", "dunks": "dunkin", "micky ds": "mcdonalds", "mickey ds": "mcdonalds", "mcds": "mcdonalds",
           "mc donalds": "mcdonalds", "wal mart": "walmart", "711": "7 eleven", "bk": "burger king", "kentucky fried chicken": "kfc",
           "home depo": "home depot", "bjs wholesale": "bjs", "dunkins": "dunkin", "macdonalds": "mcdonalds", "game stop": "gamestop",
           "cumbys": "cumberland farms", "cumbies": "cumberland farms", "bww": "buffalo wild wings", "bdubs": "buffalo wild wings",
           "5 guys": "five guys", "99 restaurants?": "ninety nine restaurant", "99s": "ninety nine restaurant"}
WHOLE_ALIASES = {"99": "ninety nine restaurant", "the 99": "ninety nine restaurant"}  # only if nothing else was typed
# says nothing about which place, if there is none that has it in its name: "cheap gas", "hyundai dealer"
WEAK = {"cheap", "cheapest", "best", "good", "great", "any", "some", "a", "an", "my", "for", "to", "go", "24", "7", "hour", "hours", "late", "night", "open",
        "today", "dealer", "dealers", "dealership", "store", "stores", "shop", "shops", "restaurant", "restaurants", "place", "places", "location",
        "locations", "drive", "dr", "thru", "through"}  # codespell:ignore thru
# "24 hour pharmacy" would be house number 24 of a street in Australia
HERE = re.compile(r"\b(?:near(?:est)?(?: to)? (?:me|here|by)|nearby|nearest|closest|around (?:here|me)|close (?:by|to me)|" +
                  r"open (?:now|late|today|24 ?hours)|24[ -]?(?:hours?|hrs?|h)|24/7)\b", re.IGNORECASE)
LINKS = {"in", "near", "by", "around"}  # "coffee in Lincoln"


@dataclass(frozen=True)
class Found:
  name: str
  details: str
  latitude: float
  longitude: float
  away: float | None  # km
  exact: bool         # the name is just what was typed or a part of it, or the kind was asked for
  town: bool = False
  missing: str = ""   # the word that is not there
  begins: bool = False  # the name begins with what was typed: "Walmart Supercenter"
  remote: bool = False
  office: bool = False
  whole: bool = False  # the name is all that was typed and nothing else: "Fenway Park"
  part: bool = False   # it is only a part of that: "Fenway"


@dataclass(frozen=True)
class Wanted:
  kind: str = ""
  words: tuple[str, ...] = ()  # of the name, or of the town if there is a kind
  state: str = ""


def clean(query: str) -> str:
  """The query without "near me" and "24 hour": closest first is how it's done anyway, "me" would be Maine, and nobody here knows opening hours."""
  return " ".join(HERE.sub(" ", query).split()) or query.strip()


def files_in(folder: Path) -> list[Path]:
  """The places files in a folder, newest first."""
  try:
    return sorted(folder.glob(f"*{SUFFIX}"), key=lambda p: p.stat().st_mtime, reverse=True)
  except OSError:
    return []


def understand(query: str) -> Wanted:
  text = " ".join(re.split(r"[^a-z0-9]+", address.plain(clean(query)))).strip()
  if text in SPOKEN:
    return Wanted(SPOKEN[text])
  text = WHOLE_ALIASES.get(text, text)
  for typed, name in ALIASES.items():
    text = re.sub(rf"\b{typed}\b", name, text)
  asked = address.parse(clean(query))
  tokens = text.split()
  state = asked.state
  if state:  # the parser knows the ways to write one; it is at the end
    for n in (3, 2, 1):
      tail = " ".join(tokens[-n:])
      if len(tokens) > n and (address.STATE_NAMES.get(tail) or address.STATE_ABBREVIATIONS.get(tail)) == state:
        tokens = tokens[:-n]
        break
  if asked.postcode and tokens and tokens[-1] == asked.postcode[:5] and len(tokens) > 1:
    tokens = tokens[:-1]
  for n in range(min(4, len(tokens)), 0, -1):  # "gas station in Lincoln", "gas lincoln nh"
    if (kind := SPOKEN.get(" ".join(tokens[:n]))) and (n == len(tokens) or tokens[n] in LINKS):
      return Wanted(kind, tuple(address.words(" ".join(tokens[n + 1:]))), state)
  tokens = [t for i, t in enumerate(tokens) if not (0 < i < len(tokens) - 1 and t in LINKS)]
  words = tuple(dict.fromkeys(w for w in address.words(" ".join(tokens)) if w not in address.FILLER))
  return Wanted("", words, state)


def kind_and_town(wanted: Wanted) -> Wanted | None:
  """"coffee lincoln": a kind with a town behind it, if no name has these words."""
  for n in range(len(wanted.words) - 1, 0, -1):
    if kind := SPOKEN.get(" ".join(wanted.words[:n])):
      return Wanted(kind, wanted.words[n:], wanted.state)
  return None


def without_weak(wanted: Wanted) -> Wanted | None:
  """What is left of "cheap gas" and "hyundai dealer" without the words that no name has."""
  left = tuple(w for w in wanted.words if w not in WEAK)
  if not left or left == wanted.words:
    return None
  kind = SPOKEN.get(" ".join(left))
  return Wanted(kind, (), wanted.state) if kind else Wanted("", left, wanted.state)


def name_and_kind(wanted: Wanted) -> tuple[Wanted, str] | None:
  """"cannon mountain ski area", "shaws supermarket": a name with its kind behind it."""
  for n in range(1, len(wanted.words)):
    if kind := SPOKEN.get(" ".join(wanted.words[n:])):
      return Wanted("", wanted.words[:n], wanted.state), kind
  return None


def kilometers(first: tuple[float, float], second: tuple[float, float]) -> float:
  east = math.cos(math.radians((first[0] + second[0]) / 2))
  return 111.2 * math.hypot(first[0] - second[0], (first[1] - second[1]) * east)


def singular(words) -> set[str]:
  return {w.removesuffix("s") if len(w) > 3 else w for w in words}


def shown(text: str) -> str:
  """The map has several values in one, "148;150 Federal Street". The first one is enough."""
  return re.sub(r"\s*;[^\s,;]*", "", text) if re.match(r"\d", text) else text.split(";", maxsplit=1)[0].strip()


def same_name(first: str, second: str) -> bool:
  one, two = set(address.words(first)) - address.FILLER, set(address.words(second)) - address.FILLER
  return bool(one and two) and (one <= two or two <= one)


class Places:
  """One places file, read only."""

  def __init__(self, path: Path):
    self.db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, check_same_thread=False)
    try:
      found = dict(self.db.execute("SELECT key, value FROM meta")).get("format")
      if found != str(FORMAT):
        raise ValueError(f"places in format {found}, this build reads {FORMAT}")
      self.db.execute("PRAGMA cache_size=-4096")  # KiB
    except Exception:
      self.db.close()
      raise

  def close(self) -> None:
    self.db.close()

  def uses(self, word: str) -> int:
    row = self.db.execute("SELECT uses FROM term WHERE word = ?", (word,)).fetchone()
    return row[0] if row else 0

  def spellings(self, word: str, marks: tuple[str, ...]) -> list[str]:
    """The word as the file has it, in names ("") or towns ("@"), or the closest spellings there are."""
    # "mcdonald", "wendy", "lowe"
    also = [word + "s"] if "" in marks and len(word) > 3 and word.isalpha() and not word.endswith("s") and self.uses(word + "s") else []
    if known := [mark + word for mark in marks if self.uses(mark + word)] + also:
      return known
    if len(word) < 4 or not word.isalpha():
      return []
    close = []
    for mark in marks:
      start = mark + word[0]
      vocabulary = [row[0] for row in self.db.execute("SELECT word FROM term WHERE word >= ? AND word < ?", (start, mark + chr(ord(word[0]) + 1)))
                    if abs(len(row[0]) - len(mark) - len(word)) <= 3]
      close += difflib.get_close_matches(mark + word, vocabulary, n=1, cutoff=0.8)
    # the start of a longer word: "walgr"
    return close or [row[0] for row in self.db.execute("SELECT word FROM term WHERE word >= ? AND word < ? ORDER BY uses DESC LIMIT 3", (word, word + "~"))]

  def having(self, groups: list[list[str]], found: set[int] | None = None) -> set[int]:
    """The places that have a word of every group; of `found`, if given."""
    for group in sorted(groups, key=lambda g: sum(self.uses(w) for w in g)):  # the rarest first
      marks = ",".join("?" * len(group))
      if found is not None and len(found) < 500:
        ids = list(found)
        rows = self.db.execute(f"SELECT DISTINCT place FROM word WHERE word IN ({marks}) AND place IN ({','.join('?' * len(ids))})", group + ids)
      else:
        rows = self.db.execute(f"SELECT DISTINCT place FROM word WHERE word IN ({marks})", group)
      here = {row[0] for row in rows}
      found = here if found is None else found & here
      if not found:
        break
    return found or set()

  def named(self, words: tuple[str, ...], state: str) -> set[int]:
    """All of the words in the name or the town, at least one of them in the name."""
    groups = [self.spellings(w, ("", "@")) for w in words]
    if not groups or not all(groups):
      return set()
    in_name = [w for group in groups for w in group if not w.startswith("@")]
    if not in_name:
      return set()
    return self.having([*groups, in_name, *([["@" + state]] if state else [])])

  def rows(self, ids: set[int]) -> list[tuple]:
    numbers, rows = sorted(ids), []
    for i in range(0, len(numbers), 500):
      part = numbers[i:i + 500]
      rows += self.db.execute(f"SELECT id, lat, lon, name, label, street, town, state FROM place WHERE id IN ({','.join('?' * len(part))})", part)
    return rows

  def search(self, wanted: Wanted, near: tuple[float, float] | None) -> list[Found]:
    missing = ""
    of_kind: set[int] = set()  # "logan airport" is the airport, not a hotel that has it in its name
    if wanted.kind:
      groups = [self.spellings(w, ("@",)) for w in wanted.words]
      ids = self.having([["=" + wanted.kind], *groups, *([["@" + wanted.state]] if wanted.state else [])]) if all(groups) else set()
    else:
      ids = self.named(wanted.words, wanted.state)
      if (other := kind_and_town(wanted)) is not None:  # "pizza littleton" is every pizza place there, not only "Littleton Pizza"
        of_kind = self.in_town(other)
        ids |= of_kind
      if not ids and len(wanted.words) > 1 and (other := kind_and_town(wanted)) is not None and (found := self.search(other, near)):
        return found
      if (split := name_and_kind(wanted)) is not None:
        of_kind |= self.having([["=" + split[1]]], self.named(split[0].words, wanted.state))
        ids |= of_kind
      if not ids and (other := without_weak(wanted)) is not None and (found := self.search(other, near)):
        return found
      if not ids and len(wanted.words) > 1:  # without the word that says least
        for word in sorted(wanted.words, key=lambda w: -max(self.uses(w), self.uses("@" + w)) or -math.inf):
          if ids := self.named(tuple(w for w in wanted.words if w != word), wanted.state):
            missing = word
            break
    asked = singular(wanted.words)
    found = []
    peaks, towns = [], []  # km to those with just this name
    for ident, lat, lon, name, label, street, town, state in self.rows(ids):
      latitude, longitude = lat * COORDINATE, lon * COORDINATE
      ordered = [w for w in address.words(name) if w not in address.FILLER]
      own = singular(ordered)
      where = ", ".join(x for x in (shown(street) or label, " ".join(x for x in (town if label != TOWN else "", state.upper()) if x)) if x)
      away = kilometers(near, (latitude, longitude)) if near else None
      whole = not wanted.kind and not missing and own == asked
      if whole and away is not None and label in (TOWN, "Peak"):
        (towns if label == TOWN else peaks).append(away)
      found.append(Found(shown(name), where, latitude, longitude, away,
                         bool(wanted.kind) or ident in of_kind or (not missing and bool(own) and own <= asked), label == TOWN, missing,
                         tuple(ordered[:len(wanted.words)]) == wanted.words, label in NO_ROAD, label in OFFICES, whole,
                         not wanted.kind and bool(own) and own < asked))
    if "mt" in asked and peaks and towns and min(peaks) < min(towns):  # Mount Washington is the mountain, not a village two states away
      found = [replace(p, town=not p.town, remote=False) if p.whole and (p.town or p.remote) else p for p in found]
    return found

  def in_town(self, wanted: Wanted) -> set[int]:
    """The places of a kind in the town of just this name."""
    ids = self.having([["=" + wanted.kind], *(["@" + w] for w in wanted.words), *([["@" + wanted.state]] if wanted.state else [])])
    return {row[0] for row in self.rows(ids) if tuple(address.words(row[6])) == wanted.words}


def order(place: Found) -> float:
  """Closest first, but what was typed beats what only has it in its name, and a town by that name beats its businesses."""
  factor = 0.95 if place.whole else 1.25 if place.part else 1.0 if place.exact else 1.15 if place.begins and not place.office else 3.0
  return ((place.away or 0.0) + 2.0) * factor * (0.05 if place.town and place.exact else 3.0 if place.remote else 1.0)


def search(query: str, near: tuple[float, float] | None = None, folder: Path | None = None) -> list[Found]:
  """Best first. near: (latitude, longitude)."""
  wanted = understand(query)
  if not wanted.kind and not wanted.words:
    return []
  found: list[Found] = []
  for path in files_in(folder if folder is not None else media_dir()):
    try:
      places = Places(path)
      try:
        here = places.search(wanted, near)
        if wanted.kind and not here and not wanted.words:  # nothing of that kind in the file: maybe a name
          here = places.search(Wanted("", tuple(address.words(clean(query)))), near)
        found += here
      finally:
        places.close()
    except Exception:
      cloudlog.exception(f"places: unreadable file {path.name}")
  results: list[Found] = []
  for place in sorted(found, key=lambda p: (bool(p.missing), order(p))):
    if place.missing and results and not results[0].missing:
      break
    if not any(p.town == place.town and same_name(p.name, place.name) and
               kilometers((p.latitude, p.longitude), (place.latitude, place.longitude)) < SAME_PLACE for p in results):
      results.append(place)
    if len(results) == MAX_RESULTS:
      break
  return results
