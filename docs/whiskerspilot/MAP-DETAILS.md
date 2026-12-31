# Road details from the map

Speed limits, stop signs, traffic lights, yields, railroad crossings, advisory speeds, road names and addresses, on the 3X, without a connection. They are from
OpenStreetMap, and in New England the stop signs and lights also from the states' and cities' own lists. `mapinfod` itself only informs. **The planner acts on it:** the car stops at the
stop signs of this file that face it, and Keep Up Speed and Fewer False Slowdowns work only where the file knows the road ([APPROACH.md](APPROACH.md)). A wrong
sign in it is a stop for nothing, which the gas pedal dismisses. Tried on recordings of real drives, not yet on the road.

## Making and installing the file

The offline map (`.pmtiles`) has no such details. They are in a second file beside it, `<name>.details.sqlite`, made once on the PC:

```
# a state from https://download.geofabrik.de, a .osm.pbf
pip install osmium
python openpilot/tools/whiskers/sign_inventories.py --out signs.csv   # New England only: the states' and cities' lists, 12 s
python openpilot/tools/whiskers/map_details.py vermont-latest.osm.pbf --signs signs.csv --out home.details.sqlite
python openpilot/tools/whiskers/maps.py install home.details.sqlite --host <3X address>
```

Several neighboring states go into one file by naming them all. `--center <latitude>,<longitude> --radius-km 150` or `--bbox west,south,east,north` keep only a part. Several files can be on the device; the newest one that
covers where the car is gets used. A map without a details file works as before and simply gives no details.

**Size and time.** A 4 km² piece of a dense US downtown (public data, 10.7 MB of OpenStreetMap XML, 398 KB as `.pbf`): 0.28 MB, 1,659 pieces of road, 428
stops and signals, 3,115 addresses, built in 3 s on the desktop. Six smaller states in one file: 490 MB, see
[OFFLINE-MAPS.md](OFFLINE-MAPS.md) for the time and memory it takes.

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
  `stop=minor`) has `facesUs` false. Railroad crossings and traffic lights face everybody who comes to them. A sign or light mapped on the middle of an
  intersection is taken to be before it: half of the lanes that are crossed, and 3.4 m more, or 6.4 m at a light. For two lanes that is 7 m and 10 m.
- **How it is known** (`basis`): `mapped` in OpenStreetMap, `published` in an official list, `expected` from how the roads meet, `learned` by the car. An expected
  one has no `facesUs`, as nobody has seen it, except the yield before a roundabout: whoever is in the circle goes first (of 747 entrances where somebody has
  seen what stands there, 86% are yields, 9% stop signs and 5% lights). `roadEnds` says that the road ends there at another one, so that the car has to turn off anyway.
- **Off the route's line.** When the car is on another road than the route's, such as a bypass lane next to an intersection that the route goes through the middle
  of, the stops and curves of its own road count as far as that road goes.
- **How far the map answers** (`reach`): no curve within it means a straight road, beyond it the map says nothing.
- **Curves** are worked out from the road's line: radius, where it starts and ends, how far it turns. Gentler than a 600 m radius or less than 15° in all is not
  listed. The estimate is from a line of straight pieces: exact for evenly spaced points on a circle, rougher where the map has few points.
  What bends less than 0.4 times as much before or behind the tight part is a curve of its own. Until 2026-12-31 a road that drifts to the left before its left
  corner was one curve with the corner's radius, and the car would have been at 16 mph up to 95 m before the corner. On 152 recorded miles the curves cost
  116 s against the driver instead of 180, on 28,000 km of made-up ways over the map a fifth less. A corner of 60° at one point of the line is one, whatever is
  drawn beside it: one in sixty was taken for a bend of 40 m and more.

Nothing is sent (the message is not valid) without a details file for the place, a GPS fix within 20 m, a course, and a road under the car.

**Coverage.** OpenStreetMap knows the speed limit of about 94% of US freeway segments, 52% of secondary roads and 11% of residential ones. A missing sign on the
map means nothing.

## Stop signs and lights: how many are missing

Measured on 2026-12-28 against Vermont's table of what controls each road at each intersection, and Boston's survey of all its signs:

| Approaches with a stop sign | Vermont (13,727) | Boston (5,156) |
|---|---|---|
| In OpenStreetMap | 15% | 29% |
| Not there, but expected from how the roads meet | 69% | 52% |
| Neither | 14% | 13% |
| Couldn't be matched to a road | 3% | 5% |

- **Mapbox has the same ones.** In both areas its stop signs, yields and lights were OpenStreetMap's, point for point within 3 m: 3,250 stop signs and 3,868 lights.
  It adds none.
- **Official lists** are taken where there are any (`sign_inventories.py`): stop signs and yields in Vermont (every road at every intersection), along
  Massachusetts' state roads and in Boston; signals in Vermont, New Hampshire, Maine and Massachusetts. **New Hampshire, Maine, Connecticut and Rhode Island
  publish no stop signs**: there it is what OpenStreetMap has, and what is to be expected.
- **What is expected:** a stop sign where a road ends at another one, or crosses one as big or bigger; a yield where a ramp or a road merges into one, or comes to a
  roundabout; a light where another road of the same intersection has one. A mapped sign that is tagged as part of an all-way stop counts for all of its roads.
  Driveways and parking lots are left out.
- **Read back** with the 3X's own code from 80 m before 1,200 random signs of each list, the finished file told 93% of Vermont's as facing the car, 89% of Boston's and 76%
  of those along Massachusetts' state roads. For 5 to 8% no road was found that goes to the sign; the others were told as something else, such as a light, or not at
  all. This checks the file, not places without a list.
- **It is wrong too:** of Vermont's approaches with no sign, 15% get an expected stop sign and 1% a yield, mostly where one small road meets another. That is why it is marked.
- **What nothing on the map shows:** an all-way stop where the bigger road stops as well, unless somebody tagged it or a list has it.

On recordings of three real drives, 42 km, all six places on public roads where the car stopped for a sign were told: four mapped, two expected. No expected
stop sign was driven through; two expected yields were. The stops that nothing told were in parking lots, behind other cars, or before what looks like a left
turn across traffic. That is a small sample.

## Searching without a connection

Setting **Search Without a Connection** (`WhiskersOfflineSearch`, on). When there is no connection, or no online service finds anything, search looks through
the addresses of the details files. It forgives abbreviations, a missing "Street", city or state, and a small typing mistake, and says so when only the closest
house number on the street is there. OpenStreetMap lacks many US houses. Choosing a result still needs a route:
without a connection that takes the router on the device, see [OFFLINE-MAPS.md](OFFLINE-MAPS.md).

### Businesses, sights and towns

These are in a third file, `<name>.places.sqlite`, made on the PC from the same extracts, one per state, and used by the same setting:

```
pip install osmium
python openpilot/tools/whiskers/map_places.py vermont-latest.osm.pbf new-hampshire-latest.osm.pbf --out home.places.sqlite
python openpilot/tools/whiskers/maps.py install home.places.sqlite --host <3X address>
```

- By name ("mcdonalds", "dunkin donuts", "mcdonlds"), by kind ("gas", "coffee near me", "restroom", "mexican food"), and either with a town ("gas in Lincoln", "mcdonalds lincoln nh").
- Closest first. A name that is just what was typed comes before one that only has it in it, and a town before the businesses named after it.
- It is asked every time, also with a connection: its places and the online ones are one list. If it knows the answer, an online search that takes longer than 3.5 s
  isn't waited for; if nobody knows it, the search ends after 16 s.
- Large places, such as ski areas, are driven to at their largest parking lot, if the map has one there.
- It only knows what OpenStreetMap has. It doesn't know opening hours, and a business that closed may still be in it.

## Routes without Mapbox

The free OpenStreetMap router (Valhalla) is used when no Mapbox token is set, and when Mapbox fails. Mapbox stays the first choice while a token is set, for its
live traffic and its lanes: [the numbers](NAVIGATION.md#why-mapbox-comes-first). Settings, Whiskers, Navigation, **Route Server** takes the address of your own server; if it fails, **Auto** goes on to the router on the 3X and the
public one. **Route Provider: Valhalla** asks only your server and the 3X.

### Your own Valhalla server (ARM Ubuntu)

[OFFLINE-MAPS.md](OFFLINE-MAPS.md#a-server-of-your-own-instead) has the steps without Docker, which were run. With Docker, which was not
([Valhalla's images](https://github.com/valhalla/valhalla/tree/master/docker); check that the tag you pull has `arm64`):

```
mkdir -p ~/valhalla && cd ~/valhalla
curl -LO https://download.geofabrik.de/north-america/us/california-latest.osm.pbf
docker run -dt --name valhalla --restart unless-stopped -p <private address>:8002:8002 -v $PWD:/custom_files ghcr.io/valhalla/valhalla-scripted:latest
docker logs -f valhalla   # the first start builds the tiles
```

Bind it to a private address, such as the server's Tailscale one, not to a public one: the server has no password, and requests carry where you are and where
you go. Then set **Route Server** to `http://<that address>:8002`.

## Checks

`openpilot/whiskers/tests/test_mapinfo.py` and `test_offline_search.py`, with real GPS and route messages: stops by direction, limits by direction, parallel
roads, a bridge, forks, side streets, a route with a turn, stale GPS, missing and unreadable files, curve radius against circles, odd spellings, and the time and
memory of a dense 3,000-piece town.

**Only the car can answer:** whether the right road is picked with the 3X's GPS, how far the stop distances are off, and how often the map is wrong where you
drive.

Data © OpenStreetMap contributors, [ODbL](https://opendatacommons.org/licenses/odbl/). Signs and signals: MassDOT, City of Boston, VTrans, NHDOT and MaineDOT.
