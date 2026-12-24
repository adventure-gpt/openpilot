# Road details from the map

Speed limits, stop signs, traffic lights, yields, railroad crossings, advisory speeds, road names and addresses, all from OpenStreetMap, on the 3X,
without a connection. **It is information only: nothing here steers or brakes.** None of it has been tried in a car or on the 3X.

## Making and installing the file

The offline map (`.pmtiles`) has no such details. They are in a second file beside it, `<name>.details.sqlite`, made once on the PC:

```
# a state from https://download.geofabrik.de, a .osm.pbf
pip install osmium
python openpilot/tools/whiskers/map_details.py california-latest.osm.pbf --out home.details.sqlite
python openpilot/tools/whiskers/maps.py install home.details.sqlite --host <3X address>
```

`--center <latitude>,<longitude> --radius-km 150` or `--bbox west,south,east,north` keep only a part. Several files can be on the device; the newest one that
covers where the car is gets used. A map without a details file works as before and simply gives no details.

**Size and time.** A 4 km² piece of a dense US downtown (public data, 10.7 MB of OpenStreetMap XML, 398 KB as `.pbf`): 0.28 MB, 1,659 pieces of road, 428
stops and signals, 3,115 addresses, built in 3 s on the desktop. A whole state has not been built; from those numbers expect some hundreds of megabytes for a
large one, and the PC needs a few GB of memory while building it.

## What the 3X does with it

`mapinfod` publishes `whiskersMapInfo` once a second (setting **Road Details from the Map**, `WhiskersMapInfo`, on).

- **Which road.** The nearest one that goes the car's way, by position and GPS course; it stays on the road it was on rather than jumping to a parallel one.
  Below about 7 mph the last course stands.
- **With a route**, everything is along the route, as long as the car is within 40 m of it and heading along it.
- **Without one**, the road goes on through side streets, driveways and ramps while the same name or number carries on straight. At a fork, a T, a turn or a
  dead end, nothing beyond is said.
- **Limits** are for the direction driven. 0 means the map doesn't say.
- **Stops.** `facesUs` is true when the map says so for this direction: from a `direction` tag, or because the sign stands next to an intersection on that side.
  A sign that faces the other way is left out. One that can't be told (in the middle of a block, or on the middle of an intersection without `stop=all` or
  `stop=minor`) has `facesUs` false. Railroad crossings and traffic lights face everybody who comes to them. A sign mapped on the middle of an intersection is
  taken to be 7 m before it.
- **Curves** are worked out from the road's line: radius, where it starts and ends, how far it turns. Gentler than a 600 m radius or less than 15° in all is not
  listed. The estimate is from a line of straight pieces: exact for evenly spaced points on a circle, rougher where the map has few points.

Nothing is sent (the message is not valid) without a details file for the place, a GPS fix within 20 m, a course, and a road under the car.

**Coverage.** OpenStreetMap knows the speed limit of about 94% of US freeway segments, 52% of secondary roads and 11% of residential ones, and many stop signs
are missing. A missing sign on the map means nothing.

## Searching without a connection

Setting **Search Without a Connection** (`WhiskersOfflineSearch`, on). When there is no connection, or no online service finds anything, search looks through
the addresses of the details files. It forgives abbreviations, a missing "Street", city or state, and a small typing mistake, and says so when only the closest
house number on the street is there. It finds addresses only, no businesses, and OpenStreetMap lacks many US houses. Choosing a result still needs a route:
without a connection there are directions only if your own route server can be reached.

## Routes without Mapbox

The free OpenStreetMap router (Valhalla) is used when no Mapbox token is set, and when Mapbox fails. Mapbox stays the first choice while a token is set, for its
live traffic. Settings, Whiskers, Navigation, **Route Server** takes the address of your own server; if it fails, **Auto** goes on to the public one. **Route
Provider: Valhalla** asks only your server.

### Your own Valhalla server (ARM Ubuntu)

Not run here: check the steps against Valhalla's own documentation. A tile build for a large US state took 143 s and 797 MB of memory on the desktop.

With Docker ([Valhalla's images](https://github.com/valhalla/valhalla/tree/master/docker); check that the tag you pull has `arm64`):

```
mkdir -p ~/valhalla && cd ~/valhalla
curl -LO https://download.geofabrik.de/north-america/us/california-latest.osm.pbf
docker run -dt --name valhalla --restart unless-stopped -p <private address>:8002:8002 -v $PWD:/custom_files ghcr.io/valhalla/valhalla-scripted:latest
docker logs -f valhalla   # the first start builds the tiles
```

Or without Docker, with the [pyvalhalla](https://pypi.org/project/pyvalhalla/) package (Python 3.12, `linux-aarch64` wheels): `pip install pyvalhalla`,
`python -m valhalla --help` to see the programs, then `valhalla_build_config`, `valhalla_build_tiles` and `valhalla_service`.

Bind it to a private address, such as the server's Tailscale one, not to a public one: the server has no password, and requests carry where you are and where
you go. Then set **Route Server** to `http://<that address>:8002`.

## Checks

`openpilot/whiskers/tests/test_mapinfo.py` and `test_offline_search.py`, with real GPS and route messages: stops by direction, limits by direction, parallel
roads, a bridge, forks, side streets, a route with a turn, stale GPS, missing and unreadable files, curve radius against circles, odd spellings, and the time and
memory of a dense 3,000-piece town.

**Only the car can answer:** whether the right road is picked with the 3X's GPS, how far the stop distances are off, and how often the map is wrong where you
drive.

Data © OpenStreetMap contributors, [ODbL](https://opendatacommons.org/licenses/odbl/).
