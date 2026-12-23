# Navigation

## Setting a destination

- **Home screen**: Search, Home, Work, or Use Phone.
- **Phone**: Use Phone on the home screen, or Settings, Whiskers, Navigation, Set From Your Phone, shows a QR code. The phone has to be on the same network as the
  3X. No app and no account. The page only answers private-network addresses that have the code's token.
- comma connect doesn't work with this build, see [NO-COMMA-SERVERS.md](NO-COMMA-SERVERS.md).

Typing on the 3X is only possible while the car is stopped. The destination is forgotten when the car is turned off.

## What needs the internet

| Part | Default | Alternatives |
|---|---|---|
| Search | Mapbox if a token is set, then Photon, then Nominatim (OpenStreetMap, no account) | Typed coordinates need nothing |
| Routes | Mapbox if a token is set, then Valhalla (OpenStreetMap, no account) | Your own Valhalla server |
| Map | A `.pmtiles` file on the device, then a URL if one is set | See below |

Your position and destination are sent to whichever route and search service is used. The public OpenStreetMap
servers are free and fair-use. They have no live traffic; Mapbox does.

**Without a map file there is no route following**: the route model needs the map. Until you put one on the device there are
directions, but no map. Upstream's source, comma's hosted map, isn't used.

## Offline maps

On the PC, once, with SSH turned on in the 3X's Settings, Developer, and the [go-pmtiles](https://github.com/protomaps/go-pmtiles/releases) program installed:

```
python openpilot/tools/whiskers/maps.py extract --center <latitude>,<longitude> --radius-km 150 --out home.pmtiles
python openpilot/tools/whiskers/maps.py install home.pmtiles --host <3X address>
```

A 60 km radius around a city is about 95 MB and 150 km about 340 MB. The newest file in
`/data/media/0/navigation` is used automatically. Routes still need the internet.

## Mapbox (optional)

With a Mapbox public token, routes know about traffic, search finds businesses, and lanes come from Mapbox. On the phone page, open
**Mapbox** at the bottom, paste the token and save: the 3X checks it with Mapbox first. The page never shows a saved token
again, and it is left out of the logs.

## Settings without a screen

Over SSH, for example `echo -n "pk.abc" > /data/params/d/MapboxToken`:

| Param | Values |
|---|---|
| `MapboxToken` | A Mapbox public token |
| `NavRoutingProvider` | `auto`, `mapbox`, `valhalla` |
| `NavValhallaUrl` | Your server, default `https://valhalla1.openstreetmap.de` |
| `NavTilesSource` | `auto`, `local`, `http` |
| `NavTilesUrl`, `NavTilesPath` | A PMTiles URL or file |
| `NavGeocoder` | `auto`, `mapbox`, `photon`, `nominatim` |
| `WhiskersDrivingModel` | `auto`, `stock`, `knav` |

## How route following works

Two driving models are on the device: upstream's stock model, and the **k-model**, comma's experimental model from its
public `k-model` branch (`intact_10c_s5q_winner`). The k-model has two extra inputs: a 256 m picture of the roads with
the route drawn on it, and the next maneuver with its distance.

- `navd` gets the route and publishes the next maneuver. `mapsd` draws the map picture, 20 times a second.
- `modeld` feeds both to the k-model. If either is missing or older than 1.5 seconds it is blanked, never guessed.
- More than 40 m from the route, both are withheld until there is a new one, so a missed turn never shows the model a map of
  somewhere it isn't.
- In **Auto**, modeld uses the k-model while there is a route and the stock model otherwise. It only ever changes models
  while WhiskersPilot is disengaged, because a model starts with no memory of the last few seconds.
- If the k-model fails while driving, the stock model takes over at the next frame, and WhiskersPilot says "Driving Model Failed"
  and hands control back to you. If it can't keep up with the camera, or crashed before, modeld uses the stock model instead.
- The panel says "WhiskersPilot is following the route" only when the k-model is running **and** has a live map and a live
  instruction. Everything else says "Directions only" and why.

Between GPS fixes, the map and the distance to the next turn move on with the car, for at most 1.5 seconds. GPS is always a little
late, and without this the model would see the turn a few meters too far away.

Steering limits, panda safety and your override are the same with either model.

Lane changes for the route are separate from the model and off by default: see [LANE-CHANGES.md](LANE-CHANGES.md).

## Testing it without the car

```
# A whole trip through the real navd, mapsd and 3X screen
RAYLIB_BACKEND=headless python openpilot/tools/whiskers/nav_sim.py --start 32.7498,-117.1722 --end 32.7470,-117.1660 \
  --tiles sandiego.pmtiles --screenshots out/
# Every navigation screen
python openpilot/tools/whiskers/ui_shots.py out/
# Model switching in the real modeld
python openpilot/tools/whiskers/switch_check.py
# Does the model follow routes at real intersections? (needs the lab, see LAB.md)
python -m openpilot.tools.whiskers.lab.route_eval --turns 60
```
