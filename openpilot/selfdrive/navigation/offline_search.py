"""Address search in the map on this device (WhiskersPilot), for when there is no connection or the online search finds nothing.

It looks through the address points of the details files (map_details.py), which are only as complete as OpenStreetMap: many US houses
are not in it, and businesses aren't searched at all. It forgives abbreviations, a missing street type, city or state, and a letter or
two. geocode.py calls search(); nothing here uses the network.

Whole roads have no address point at all, and then neither the houses nor the road can be found that way. roads_near() offers the road itself.
"""
from __future__ import annotations

import difflib
import math
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation import address
from openpilot.selfdrive.navigation import map_details as md
from openpilot.selfdrive.navigation.tile_sources import media_dir

MAX_RESULTS = 8
MAX_STREETS = 300      # of the best matching street names that are looked at
DIRECTIONS = {'n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw'}
ROADS_WITHIN = 25.0    # km, for a road without a known house
MAX_ROADS = 2
TOWN_WITHIN = 3.0      # km, the closest address says which town a road is in
COMMON = address.SUFFIXES | DIRECTIONS  # words that don't tell one street from another
ALIASES = {'jr': 'junior', 'junior': 'jr', 'sr': 'senior', 'senior': 'sr'}


@dataclass(frozen=True)
class Found:
  name: str
  details: str
  latitude: float
  longitude: float
  score: float
  note: str = ''  # why it isn't what was asked for


def alike(first: str, second: str) -> bool:
  return first == second or (min(len(first), len(second)) >= 4 and difflib.SequenceMatcher(None, first, second).ratio() >= 0.8)


def known_words(db: sqlite3.Connection, word: str) -> list[str]:
  """The word as street names spell it, or the closest spellings there are."""
  def known(candidate: str) -> bool:
    return db.execute("SELECT 1 FROM word WHERE word = ? LIMIT 1", (candidate,)).fetchone() is not None

  if found := [w for w in (word, ALIASES.get(word)) if w and known(w)]:
    return found
  if len(word) < 4 or not word.isalpha():
    return []
  # "stret" and "nrth" are a slip in a word that is stored short
  if (long := difflib.get_close_matches(word, list(address.SAME_WORD), n=1, cutoff=0.8)) and known(address.SAME_WORD[long[0]]):
    return [address.SAME_WORD[long[0]]]
  vocabulary = [row[0] for row in db.execute("SELECT DISTINCT word FROM word WHERE word >= ? AND word < ?", (word[0], chr(ord(word[0]) + 1)))]
  return difflib.get_close_matches(word, vocabulary, n=3, cutoff=0.75)


def house(number: str) -> int:
  digits = ''.join(c for c in number.split('-', maxsplit=1)[0] if c.isdigit())
  return int(digits) if digits else 0


def search_file(db: sqlite3.Connection, asked: address.Asked) -> list[Found]:
  spelled: dict[str, str] = {}  # a word of the map's: the word of the query it stands for
  for word in asked.words:
    for known in known_words(db, word):
      spelled.setdefault(known, word)
  telling = [w for w in spelled if w not in COMMON] or list(spelled)
  if not telling:
    return []
  marks = ",".join("?" * len(telling))
  streets = db.execute(f"SELECT id, name FROM street WHERE id IN (SELECT street FROM word WHERE word IN ({marks}) " +
                       f"GROUP BY street ORDER BY count(*) DESC LIMIT {MAX_STREETS})", telling).fetchall()

  found = []
  for street, name in streets:
    words = address.words(name)
    matched = {spelled[w] for w in words if w in spelled}
    own = [w for w in words if w not in COMMON]
    if own and not any(w in spelled for w in own):
      continue
    # words of the street that weren't typed: a missing "Street" hardly matters, a missing "Martin" does
    base = 3.0 * len(matched) - sum(0.3 if w in COMMON else 1.5 for w in words if w not in spelled)
    base -= 0.5 * sum(1 for known, typed in spelled.items() if known in words and known != typed)
    rest = [w for w in asked.words if w not in matched]  # the city, or something that is wrong

    note = ''
    select = "SELECT number, place, lat, lon FROM address WHERE street = ?"
    if asked.number:
      rows = db.execute(f"{select} AND number = ?", (street, asked.number)).fetchall()
      if not rows:  # the closest house the map has on this street, in each town that has one
        closest: dict[int, tuple] = {}
        for row in db.execute(select, (street,)):
          if row[1] not in closest or abs(house(row[0]) - house(asked.number)) < abs(house(closest[row[1]][0]) - house(asked.number)):
            closest[row[1]] = row
        rows = list(closest.values())
        note = f"the map has no number {asked.number} here"
    else:
      rows = db.execute(f"{select} GROUP BY place", (street,)).fetchall()

    for number, place, latitude, longitude in rows:
      city, state, postcode = db.execute("SELECT city, state, postcode FROM place WHERE id = ?", (place,)).fetchone()
      town = set(address.words(city))
      code = address.state_code(state)
      wrong_state = bool(asked.state and code and code != asked.state)
      missing = [w for w in rest if not any(alike(w, t) for t in town)]
      score = base + 2.0 * (len(rest) - len(missing)) - (2.0 if town else 0.2) * len(missing) - 4.0 * wrong_state
      if asked.number:
        score += -3.0 if note else 3.0
      if asked.postcode and postcode:
        score += 1.0 if postcode.startswith(asked.postcode) else -0.5
      why = note
      if wrong_state:
        why = f"not in {address.US_STATES[asked.state]}"
      elif missing and town:
        why = f"\"{' '.join(missing)}\" doesn't match"
      line = f"{number} {name}" if asked.number else name
      where = ', '.join(x for x in (city, ' '.join(x for x in (state, postcode) if x)) if x)
      found.append(Found(line, where, latitude * md.COORDINATE, longitude * md.COORDINATE, score, why))
  return found


def roads_near(query: str, near: tuple[float, float], folder: Path | None = None) -> list[Found]:
  """Roads by that name around near = (latitude, longitude), closest first: the middle of each. For when no house on them is known.

  If more was typed than the road, it has to be the town, as far as the map knows that."""
  asked = address.parse(query)
  typed = set(asked.words)
  if not typed - COMMON:
    return []
  latitude, longitude = near
  east = math.cos(math.radians(latitude))
  rows = round(ROADS_WITHIN / 111.2 / md.CELL)
  columns = round(ROADS_WITHIN / 111.2 / east / md.CELL)
  best: dict[tuple[str, str], tuple[int, bool, float, str, str, float, float]] = {}
  for path in md.files_in(folder if folder is not None else media_dir()):
    try:
      details = md.MapDetails(path)
      try:
        names: dict[int, tuple[str, ...]] = {}  # the roads whose own words were all typed
        for key, name in details.db.execute("SELECT id, name FROM name WHERE " + " OR ".join(["name LIKE ?"] * len(typed - COMMON)),
                                            [f"%{word}%" for word in typed - COMMON]):
          words = address.words(name or '')
          if set(words) - COMMON and set(words) <= typed:
            names[key] = tuple(words)
        if not names:
          continue
        found: dict[int, int] = {}
        for row in range(-rows, rows + 1):
          first = md.cell_of(latitude + row * md.CELL, longitude - columns * md.CELL)
          found.update((edge, key) for edge, key in details.db.execute(
            "SELECT edge.id, edge.name FROM cell JOIN edge ON edge.id = cell.edge WHERE cell BETWEEN ? AND ?", (first, first + 2 * columns)) if key in names)
        if not found:
          continue
        reach = (ROADS_WITHIN + TOWN_WITHIN) / 111.2
        houses = np.array(details.db.execute("SELECT lat, lon, place FROM address WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?", tuple(
          round(x / md.COORDINATE) for x in (latitude - reach, latitude + reach, longitude - reach / east, longitude + reach / east))).fetchall(),
          dtype=float).reshape(-1, 3)
        for edge, key in found.items():
          middle = details._edge(edge).points
          lon, lat = middle[len(middle) // 2]
          away = math.hypot((lat - latitude) * 111.2, (lon - longitude) * 111.2 * east)
          if away >= ROADS_WITHIN:
            continue
          town, where = '', ''
          if len(houses):
            apart = np.hypot(houses[:, 0] * md.COORDINATE - lat, (houses[:, 1] * md.COORDINATE - lon) * east) * 111.2
            if apart.min() < TOWN_WITHIN:
              town, state = details.db.execute("SELECT city, state FROM place WHERE id = ?", (int(houses[apart.argmin(), 2]),)).fetchone()
              where = ', '.join(x for x in (town, state) if x)
          more = typed - set(names[key])
          if more and town and not any(alike(w, t) for w in more for t in address.words(town)):
            continue  # a road of that name in another town
          name = details.db.execute("SELECT name FROM name WHERE id = ?", (key,)).fetchone()[0]
          place = -len(names[key]), bool(more) and not town, away, name, where, float(lat), float(lon)
          index = ' '.join(names[key]), town
          best[index] = min(best.get(index, place), place)
      finally:
        details.close()
    except Exception:
      cloudlog.exception(f"offline search: unreadable map details {path.name}")
  note = f"the map has the road, but no number {asked.number}" if asked.number else ''
  return [Found(name, where, lat, lon, 0.0, note + ("; it doesn't say in which town" if unknown and note else ''))
          for _, unknown, _, name, where, lat, lon in sorted(best.values())[:MAX_ROADS]]


def search(query: str, near: tuple[float, float] | None = None, folder: Path | None = None) -> list[Found]:
  """Best first, and the closest first among equals. near: (latitude, longitude)."""
  asked = address.parse(query)
  if not asked.words:
    return []
  found: list[Found] = []
  for path in md.files_in(folder if folder is not None else media_dir()):
    try:
      details = md.MapDetails(path)
      try:
        found += search_file(details.db, asked)
      finally:
        details.close()
    except Exception:
      cloudlog.exception(f"offline search: unreadable map details {path.name}")

  def order(place: Found):
    away = 0.0
    if near is not None:
      away = ((place.latitude - near[0]) ** 2 + (place.longitude - near[1]) ** 2 * 0.6) ** 0.5
    return -round(place.score, 1), away

  results: list[Found] = []
  for place in sorted(found, key=order):
    if results and place.score < results[0].score - 4.0:
      break  # far worse than the best: noise
    if not any(place.name == p.name and abs(place.latitude - p.latitude) < 3e-4 and abs(place.longitude - p.longitude) < 3e-4 for p in results):
      results.append(place)
    if len(results) == MAX_RESULTS:
      break
  return results
