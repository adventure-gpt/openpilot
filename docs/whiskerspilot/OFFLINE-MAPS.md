# Offline maps for a region

Three files make navigation work without a connection, all from OpenStreetMap, free and without an account. Each one helps without the others.

| File, in `/data/media/0/navigation` | What it gives | Six smaller US states |
|---|---|---|
| `<name>.pmtiles` | The picture of the roads, for the route model and the panel | 1,170 MB |
| `<name>.details.sqlite` | Speed limits, stops, lights, addresses, bypass lanes: [MAP-DETAILS.md](MAP-DETAILS.md) | 490 MB |
| `<name>.places.sqlite` | Businesses, sights and towns to search for: [MAP-DETAILS.md](MAP-DETAILS.md#businesses-sights-and-towns) | see there |
| `valhalla/` (a folder) | Routes | 1,042 MB |

With a Mapbox token as well, Mapbox is asked first for routes, traffic and businesses, and its map goes on where the `.pmtiles` file ends. See
[NAVIGATION.md](NAVIGATION.md#the-free-map-and-mapbox-together).

## 1. The map

[go-pmtiles](https://github.com/protomaps/go-pmtiles/releases) takes a region out of Protomaps' daily world map, without downloading the rest. Works on Windows.

```
python openpilot/tools/whiskers/maps.py extract --bbox <west>,<south>,<east>,<north> --out region.pmtiles
```

go-pmtiles gives the file its full size first, so a download that broke off looks finished. The command therefore works on a file with another name, tries again
up to five times, checks the result with `pmtiles verify` and with the 3X's own reader, and only then gives it its name. `--dry-run` says how large it gets.

## 2. The details

```
pip install osmium
python openpilot/tools/whiskers/sign_inventories.py --out signs.csv   # New England only, see MAP-DETAILS.md
python openpilot/tools/whiskers/map_details.py one-latest.osm.pbf two-latest.osm.pbf --signs signs.csv --out region.details.sqlite
```

The states come from [Geofabrik](https://download.geofabrik.de/north-america/us.html). Neighbors both have the roads across their border; those are taken once.
Six states took 17 minutes on one ARM core of a server, and over 5 GB of memory: 3.55 million pieces of road, 3.74 million addresses, and 605,630 stops and
signals. Of those 118,653 are in OpenStreetMap, 29,653 only in official lists, and 457,324 only expected:
[MAP-DETAILS.md](MAP-DETAILS.md#stop-signs-and-lights-how-many-are-missing). Of the pieces of road, 58% of motorways, 41% of secondary roads and 12% of
residential ones have a speed limit.

## 3. The router

Needs Linux (WSL, or a server), `pip install pyvalhalla==3.9.3 osmium`, and `osmium-tool` for more than one state:

```
python openpilot/tools/whiskers/maps.py router one-latest.osm.pbf two-latest.osm.pbf --out valhalla
```

It merges the states, builds the road network, and adds Valhalla's own package for the 3X's processor, whose checksum is fixed in `maps.py`. Tiles and program have
to be the same version, so both come from one command. For six states with 792 MB of extracts, on 4 ARM cores: 52 s to merge, 19 s for the borders, 4 min 22 s
for the network, which is 978 MB. A `tiles.tar` that was built elsewhere goes in with `--tiles` and `--bbox`, on Windows too.

**What was measured**, with the same files on an ARM server with Python 3.12, not yet on the 3X: 0.3 to 0.6 s for a route, also for one of 959 km,
and 146 MB of memory while it looks. Every route runs in a process of its own that ends with the answer, so a crash or a broken file only means "no route", and the
next router is asked. Against Mapbox on ten trips between public places in six states, nine had at least 90% of their way on the same roads, five of them all of it.

## 4. On the 3X

```
python openpilot/tools/whiskers/maps.py install region.pmtiles region.details.sqlite valhalla --host <3X address>
```

About 2.7 GB. The newest map and details file that fit are used; the folder has to be called `valhalla`. Settings, Whiskers, Navigation says under **Route Provider**
from when the router's roads are, and **Map Tiles** says "Offline" or "Offline + Mapbox".

Roads change: build all three again once in a while. Health says so after 180 days.

## A server of your own instead

The same tiles serve several devices. Run Valhalla's service on an address that only your devices reach, such as a server's Tailscale one, never on a public one: it
has no password, and requests say where you are and where you go. With the `tiles.tar` from step 3, on the server:

```
pip install pyvalhalla==3.9.3
python - <<'END'
import json, valhalla
config = valhalla.get_config(tile_extract="tiles.tar", tile_dir="")
config["httpd"]["service"]["listen"] = "tcp://<private address>:8002"
json.dump(config, open("server.json", "w"))
END
$(python -c "import valhalla, os; print(os.path.dirname(valhalla.__file__))")/bin/valhalla_service server.json 2
```

Then set **Route Server** to `http://<private address>:8002`. Run on an ARM Ubuntu server, listening only to itself: 0.4 to 0.8 s for routes of 120 to 170 km, with
the turn instructions and lanes that `navd` needs. It isn't left running anywhere.

Data © OpenStreetMap contributors, [ODbL](https://opendatacommons.org/licenses/odbl/). Protomaps' tiles are made from it.
