#!/usr/bin/env python3
"""Make the file with which the 3X finds businesses, sights and towns without a connection (WhiskersPilot).

Runs on the PC, from OpenStreetMap extracts of https://download.geofabrik.de, one per state: the file's name says which state a place is in.
Needs `pip install osmium` (pyosmium); nothing on the 3X does.

  python openpilot/tools/whiskers/map_places.py vermont-latest.osm.pbf new-hampshire-latest.osm.pbf --out home.places.sqlite
  python openpilot/tools/whiskers/maps.py install home.places.sqlite --host 192.168.1.50

Data © OpenStreetMap contributors, ODbL.
"""
from __future__ import annotations

import argparse
import datetime
import math
import sqlite3
import sys
import time
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from openpilot.selfdrive.navigation import address, places

KEYS = ("amenity", "shop", "tourism", "leisure", "healthcare", "office", "craft", "aeroway", "railway", "public_transport", "highway", "natural",
        "landuse", "historic", "waterway", "place", "club")
# of these keys only some values are places to go to; of the others, all that have a name
ONLY = {"aeroway": {"aerodrome", "terminal"}, "railway": {"station", "halt"}, "public_transport": {"station"},
        "highway": {"rest_area", "services", "trailhead"}, "natural": {"peak", "beach", "water", "spring", "cave_entrance", "waterfall"},
        "landuse": {"winter_sports", "retail", "cemetery"}, "waterway": {"waterfall"}, "place": {"city", "town", "village", "hamlet", "suburb",
              "neighbourhood", "island"}}
NEVER = {"amenity": {"bench", "waste_basket", "parking_space", "parking_entrance", "bicycle_parking", "hunting_stand", "vending_machine", "clock"},
         "leisure": {"pitch", "track", "garden", "swimming_pool", "picnic_table"}, "tourism": {"information", "artwork"}}
KIND_OF = {
  "amenity": {"fuel": "gas", "charging_station": "charging", "cafe": "coffee", "restaurant": "food", "fast_food": "fastfood food", "ice_cream": "icecream",
              "bar": "bar", "pub": "bar food", "biergarten": "bar", "pharmacy": "pharmacy", "hospital": "hospital", "clinic": "doctor", "doctors": "doctor",
            "dentist": "dentist",
              "veterinary": "vet", "bank": "bank", "atm": "atm", "toilets": "toilet", "parking": "parking", "school": "school", "library": "library",
              "police": "police", "post_office": "post", "bus_station": "station", "cinema": "cinema", "car_wash": "carwash", "food_court": "food",
            "place_of_worship": "church"},
  "shop": {"coffee": "coffee", "bakery": "bakery", "pastry": "bakery", "supermarket": "grocery", "grocery": "grocery", "greengrocer": "grocery",
           "convenience": "convenience", "general": "convenience", "alcohol": "liquor", "wine": "liquor", "chemist": "pharmacy", "doityourself": "hardware",
           "hardware": "hardware", "car_parts": "autoparts", "car_repair": "repair", "tyres": "repair", "laundry": "laundry", "hairdresser": "hairdresser",
           "mall": "mall", "clothes": "clothes", "department_store": "clothes"},
  "tourism": {"hotel": "hotel", "motel": "hotel", "guest_house": "hotel", "hostel": "hotel", "camp_site": "camping", "caravan_site": "camping",
              "museum": "museum", "zoo": "zoo", "aquarium": "aquarium", "viewpoint": "view", "information": "visitor"},
  "leisure": {"park": "park", "nature_reserve": "park", "playground": "playground", "fitness_centre": "gym", "beach_resort": "beach",
              "dog_park": "dogpark", "golf_course": "golf", "bowling_alley": "bowling", "slipway": "launch"},
  "waterway": {"waterfall": "waterfall"},
  "healthcare": {"hospital": "hospital", "clinic": "doctor", "doctor": "doctor", "dentist": "dentist", "pharmacy": "pharmacy"},
  "craft": {"brewery": "bar"}, "aeroway": {"aerodrome": "airport"}, "railway": {"station": "station", "halt": "station"},
  "highway": {"rest_area": "rest", "services": "rest", "trailhead": "trail"}, "natural": {"beach": "beach", "waterfall": "waterfall"},
              "landuse": {"winter_sports": "ski"},
}
CUISINES = {"coffee_shop": "coffee", "pizza": "pizza", "donut": "bakery coffee", "bagel": "bakery", "ice_cream": "icecream", "burger": "burger",
              "chinese": "chinese",
            "mexican": "mexican", "tex-mex": "mexican", "tacos": "mexican", "italian": "italian", "japanese": "japanese", "sushi": "japanese",
            "ramen": "japanese",
            "thai": "thai", "indian": "indian", "barbecue": "bbq", "bbq": "bbq", "seafood": "seafood", "steak_house": "steak", "steak": "steak",
            "breakfast": "breakfast", "pancake": "breakfast", "brunch": "breakfast",  # codespell:ignore brunch
            "diner": "breakfast", "sandwich": "sandwich", "deli": "sandwich"}
PARCELS = ("ups ", "fedex", "dhl")  # mapped as post offices, and not what anybody means by one
UNNAMED = {"gas", "charging", "atm", "toilet", "rest", "camping"}  # worth finding without a name
LABELS = {"fuel": "Gas station", "doityourself": "Hardware store", "toilets": "Restroom", "atm": "ATM", "fitness_centre": "Gym", "water": "Lake",
          "winter_sports": "Ski area", "aerodrome": "Airport", "doctors": "Doctor", "car_repair": "Auto repair", "hairdresser": "Hair salon",
          "alcohol": "Liquor store", "tyres": "Tire shop", "yes": "Shop", "camp_site": "Campground", "caravan_site": "RV park", "information": "Visitor center",
          "place_of_worship": "Place of worship", "slipway": "Boat launch"}
CITIES = {"city", "town", "village"}
LARGE = 0.25    # km across: whoever goes to something this big goes to its parking lot
PARKING = 0.05  # km around it


@dataclass
class Item:
  ident: tuple[str, int]
  latitude: float
  longitude: float
  tags: dict[str, str]
  bounds: tuple[float, float, float, float] | None = None  # south, west, north, east


@dataclass
class Place:
  latitude: float
  longitude: float
  name: str
  label: str
  street: str
  city: str
  state: str
  kinds: set[str]
  names: list[str]
  bounds: tuple | None = None
  town: str = field(default="")


def classify(tags: dict[str, str]) -> tuple[str, set[str]] | None:
  """What it is called when it has no name, and its kinds. None if it isn't a place to go to."""
  label, kinds = "", set()
  for key in KEYS:
    value = tags.get(key, "")
    if not value or value in ("no", "vacant") or (value in NEVER.get(key, ()) and tags.get("information") != "visitor_centre"):
      continue
    if key in ONLY and value not in ONLY[key]:
      continue
    if not label:
      label = places.TOWN if key == "place" and value in CITIES | {"hamlet"} else LABELS.get(value, value.split(";")[0].replace("_", " ").capitalize())
    kinds |= set(KIND_OF.get(key, {}).get(value, "").split())
  if "food" in " ".join(kinds) or "coffee" in kinds:
    for cuisine in tags.get("cuisine", "").split(";"):
      kinds |= set(CUISINES.get(cuisine.strip(), "").split())
  if "post" in kinds and any(p in tags.get("name", "").lower() + " " for p in PARCELS):
    kinds.discard("post")
  if "church" in kinds and tags.get("religion", "christian") != "christian":
    kinds.discard("church")
  if "airport" in kinds and not tags.get("iata"):
    kinds.discard("airport")  # a grass strip is found by its name
  return (label, kinds) if label else None


def state_of(source: str) -> str:
  return address.STATE_NAMES.get(source.split("-latest", maxsplit=1)[0].split(".", maxsplit=1)[0].replace("-", " ").lower(), "")


class Builder:
  def __init__(self):
    self.places: list[Place] = []
    self.towns: dict[str, list[tuple[float, float, str]]] = {}
    self.parking: list[tuple[float, float, float]] = []  # latitude, longitude, size
    self.seen: set[tuple[str, int]] = set()

  def add(self, item: Item, state: str = "") -> None:
    if item.ident in self.seen:
      return
    self.seen.add(item.ident)
    tags, private = item.tags, item.tags.get("access") in ("private", "no")
    if tags.get("amenity") == "parking" and item.bounds and not private:
      south, west, north, east = item.bounds
      self.parking.append((item.latitude, item.longitude, (north - south) * (east - west)))
    what = classify(tags)
    if what is None:
      return
    label, kinds = what
    name = tags.get("name") or tags.get("brand") or tags.get("operator") or ""
    if label in ("Parking", "Toilets", "Playground") and not tags.get("name"):
      name = ""
    if not name and (private or not kinds & UNNAMED):
      return
    state = address.state_code(tags.get("addr:state", "")) or state
    if label == places.TOWN and tags["place"] in CITIES:
      self.towns.setdefault(state, []).append((item.latitude, item.longitude, name))
    street = " ".join(x for x in (tags.get("addr:housenumber"), tags.get("addr:street")) if x) if tags.get("addr:street") else ""
    names = [tags[key] for key in ("name", "brand", "alt_name", "short_name", "official_name", "old_name", "ref") if tags.get(key) and
             (key != "ref" or label == "Airport")]
    names += [tags[key] for key in ("iata", "icao") if tags.get(key)]
    self.places.append(Place(item.latitude, item.longitude, name or label, label, street, tags.get("addr:city", ""), state, kinds, names, item.bounds))

  def finish(self) -> None:
    """The town of each, and where to drive to for the large ones."""
    grid: dict[tuple[str, int, int], list[tuple[float, float, str]]] = {}
    for state, towns in self.towns.items():
      for town in towns:
        grid.setdefault((state, math.floor(town[0] * 5), math.floor(town[1] * 5)), []).append(town)
    lots: dict[tuple[int, int], list[tuple[float, float, float]]] = {}
    for lot in self.parking:
      lots.setdefault((math.floor(lot[0] * 50), math.floor(lot[1] * 50)), []).append(lot)
    for p in self.places:
      here = p.latitude, p.longitude
      row, column = math.floor(here[0] * 5), math.floor(here[1] * 5)
      close = [t for r in (-1, 0, 1) for c in (-1, 0, 1) for t in grid.get((p.state, row + r, column + c), ())]
      p.town = min(close, key=lambda t: places.kilometers(here, t[:2]))[2] if close else ""
      if p.bounds is None or p.label == places.TOWN:
        continue
      south, west, north, east = p.bounds
      if places.kilometers((south, west), (north, east)) < LARGE:
        continue
      margin, sideways = PARKING / 111.2, PARKING / 111.2 / math.cos(math.radians(south))
      south, west, north, east = south - margin, west - sideways, north + margin, east + sideways
      inside = [lot for r in range(math.floor(south * 50), math.floor(north * 50) + 1) for c in range(math.floor(west * 50), math.floor(east * 50) + 1)
                for lot in lots.get((r, c), ()) if south <= lot[0] <= north and west <= lot[1] <= east]
      if inside:
        p.latitude, p.longitude, _ = max(inside, key=lambda lot: lot[2])

  def write(self, path: Path, source: str = "") -> dict:
    self.finish()
    path.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    try:
      db.executescript("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;" + places.SCHEMA)
      uses: Counter[str] = Counter()
      for i, p in enumerate(self.places):
        city = p.city or (p.town if p.label != places.TOWN else "")
        db.execute("INSERT INTO place VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (i, round(p.latitude / places.COORDINATE), round(p.longitude / places.COORDINATE),
                                                                         p.name, p.label, p.street, city, p.state))
        words = {"=" + kind for kind in p.kinds} | {"@" + w for w in address.words(f"{p.city} {p.town}")} | ({"@" + p.state} if p.state else set())
        for name in p.names:
          own = [w for w in address.words(name) if w not in address.FILLER]
          words |= set(own)
          if 2 <= len(own) <= 3:
            words.add("".join(own))  # "homedepot"
        uses.update(words)
        db.executemany("INSERT INTO word VALUES (?, ?)", [(w, i) for w in sorted(words)])
      db.executemany("INSERT INTO term VALUES (?, ?)", sorted(uses.items()))
      db.executemany("INSERT INTO meta VALUES (?, ?)", [("format", str(places.FORMAT)), ("source", source),
                                                        ("made", datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"))])
      db.commit()
      db.execute("VACUUM")
    finally:
      db.close()
    return {"places": len(self.places), "bytes": path.stat().st_size}


def read(source: Path) -> Iterator[Item]:
  try:
    import osmium
  except ImportError:
    raise SystemExit("this needs pyosmium: pip install osmium") from None
  wanted = osmium.filter.KeyFilter(*KEYS)
  for obj in osmium.FileProcessor(str(source)).with_areas(wanted).with_filter(wanted):
    if obj.is_node():
      yield Item(("node", obj.id), obj.location.lat, obj.location.lon, dict(obj.tags))
    elif obj.is_area():
      points = [(n.location.lat, n.location.lon) for ring in obj.outer_rings() for n in ring if n.location.valid()]
      if points:
        south, west = min(p[0] for p in points), min(p[1] for p in points)
        north, east = max(p[0] for p in points), max(p[1] for p in points)
        yield Item(("area", obj.id), (south + north) / 2, (west + east) / 2, dict(obj.tags), (south, west, north, east))


def build(sources: Iterable[Path], out: Path) -> dict:
  sources, builder = list(sources), Builder()
  for source in sources:
    state = state_of(source.name)
    if not state:
      print(f"{source.name}: its name says no state, so only addresses tell it")
    for item in read(source):
      builder.add(item, state)
    print(f"{source.name}: {len(builder.places)} places so far", flush=True)
  if not builder.places:
    raise SystemExit("no places in there")
  partial = out.with_name(out.name + ".partial")
  stats = builder.write(partial, ", ".join(s.name for s in sources))
  partial.replace(out)
  return stats


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("source", type=Path, nargs="+", help="OpenStreetMap extracts, .osm.pbf, one per state")
  parser.add_argument("--out", type=Path, default=Path("whiskers" + places.SUFFIX))
  args = parser.parse_args()
  if not args.out.name.endswith(places.SUFFIX):
    raise SystemExit(f"--out has to end in {places.SUFFIX}, or the 3X won't find it")
  start = time.monotonic()
  stats = build(args.source, args.out)
  print(f"{args.out}: {stats['bytes'] / 1e6:.1f} MB, {stats['places']} places, in {time.monotonic() - start:.0f} s")


if __name__ == "__main__":
  sys.exit(main())
