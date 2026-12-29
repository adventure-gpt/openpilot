# Navigation

## Setting a destination

- **Home screen**: Search, Home, Work, or Use Phone.
- **Driving screen, before you drive**: the same four, beside the camera. See [below](#where-to-before-you-drive).
- **Phone**: Use Phone on the home screen, or Settings, Whiskers, Navigation, Set From Your Phone, shows a QR code. The phone has to be on the same network as the
  3X. No app and no account. The page only answers private-network addresses that have the code's token. Once the phone has set a destination, the code closes by
  itself and the map is there.
- comma connect doesn't work with this build, see [NO-COMMA-SERVERS.md](NO-COMMA-SERVERS.md).

Typing on the 3X is only possible while the car is stopped. Once it moves, or a critical alert comes, the keyboard, the search results and the phone's
code close by themselves, and nothing is set. The destination is forgotten when the car is turned off.

## Where To? Before You Drive

Settings, Whiskers, Navigation; on by default. When the car is on and hasn't been driven yet, the driving screen is shared:

| | What is on the screen |
|---|---|
| Not driven yet, no destination | Camera and "Where to?", half and half |
| Not driven yet, with a destination | Camera and the map, so that "No route" or "Waiting for GPS" shows before you leave. Tapping the map shows the card with End Route and Show Map |
| Driving, with a destination | Camera and the map, as always |
| Driving, without one | The camera alone |
| A critical alert, at any time | The camera alone |

**Driving** starts with the first of these, and then holds until the car is switched off. A light, a stop sign, Park or reverse never bring the card back:

- 4.5 mph (2 m/s) in a forward gear for half a second
- 11 mph (5 m/s) in any gear but reverse, or by GPS if the car doesn't tell its speed
- WhiskersPilot is engaged

Backing out, rolling in neutral and creeping don't count. While the car rolls, Search and Use Phone are off; Home and Work still work with one tap. The
night screen doesn't fade the picture before you drive. The card comes once each time the car is switched on, not after a stop in Park.

The decision is in `selfdrive/ui/whiskers/drive_start.py`. It runs with every frame of the screen, also under the keyboard, and only believes car data from
since the car was switched on. The param `WhiskersDriveStarted` keeps the answer if the screen's process restarts at a light. If anything in the card fails,
such as a saved place that can't be read, the screen goes on with the camera alone until the next start, and doesn't restart.

`python openpilot/tools/whiskers/start_check.py <segment folders>` says when the card made room in recorded drives, by the same code. The Sonata's logs that
were copied from the 3X on 2026-12-28, seven times switched on:

| | The card was up | It made room |
|---|---|---|
| Backed out, then drove off | 63 s and 44 s | at 5.6 and 5.9 mph in Drive, 11 and 10 s after the car first rolled |
| Drove straight off | 25 s | at 5.6 mph in Drive, 2.3 s and 3 m after it first rolled |
| Not driven, four times | until the car was off | |

It never came back during a drive. The real `ui.py`, fed with the second of these drives by `replay`, did the same on a PC: the card with the ignition, still there in
reverse, the camera alone at 6.1 mph in Drive; with a destination, set before the ignition or on the phone page before leaving, the map from then on. The screen itself
wasn't in the car yet.

## What needs the internet

| Part | Default | Alternatives |
|---|---|---|
| Search | Mapbox if a token is set, then Photon, then Nominatim (OpenStreetMap, no account) | Typed coordinates need nothing; addresses in the [map details file](MAP-DETAILS.md) |
| Routes | Mapbox if a token is set, then Valhalla (OpenStreetMap, no account) | Your own Valhalla server, set as **Route Server** |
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
`/data/media/0/navigation` is used automatically. Routes still need the internet. Speed limits, stop signs and address search need a second file, see [MAP-DETAILS.md](MAP-DETAILS.md).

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
| `WhiskersDrivingModel` | `auto`, `stock`, `knav`, `knav_memory`, `knav_steer`: see [ROUTE-MODELS.md](ROUTE-MODELS.md) |
| `WhiskersTightTurnAngle` | Degrees at the steering wheel, 45 to 450, default 135. 0 is off. See [Tight turns](#tight-turns) |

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
- The panel says "WhiskersPilot is following the route" only when the k-model is running, has a live map and a live
  instruction, **and** WhiskersPilot is steering. Until you engage, and while your turn signal pauses the steering, it says "Ready to
  follow the route". Everything else says "Directions only" and why.

Between GPS fixes, the map and the distance to the next turn move on with the car, for at most 1.5 seconds. GPS is always a little
late, and without this the model would see the turn a few meters too far away.

Steering limits, panda safety and your override are the same with either model.

Lane changes for the route are separate from the model and off by default: see [LANE-CHANGES.md](LANE-CHANGES.md).

## Tight turns

The route model draws a turn; whether the car's power steering can turn the wheel that far is another question. So `navd` looks for the turns on
the route that need a lot of steering wheel, and WhiskersPilot says so early: "You Steer: Tight Turn in 600 ft", with one chime. **It is only a
message. It doesn't steer, brake, slow down or disengage, and WhiskersPilot goes on trying to make the turn.**

- While WhiskersPilot steers, 10 seconds ahead, but at least 600 feet and at most a quarter mile. The text stays until the turn is done, except while
  the car stands or once you steer.
- One chime for each turn. Turns within 50 m of each other share one.
- Every other warning goes first, such as "Take Control: Turn Exceeds Steering Limit", which still comes when the steering really gives up.
- The navigation panel says "Tight turn: you steer" under the next maneuver, also while you drive yourself.
- Without a route, after a missed turn until there is a new route, or when `navd` stops, it says nothing.

**The limit** is in Settings, Whiskers, Driving, Tight Turn Warning, as an angle at the steering wheel. Nobody has measured what this Sonata can do, so
it starts at 90°: the Sonata's steering reports a fault when it is asked for torque beyond that for longer. How many turns that is, by the estimate, on
14 routes of about 250 km together through cities, suburbs, mountains and highways:

| Limit | Radius | Turns announced on the 14 routes |
|---|---|---|
| 90° | 28 m | 81: nearly every corner in town. Two were no turns, only a kink in the map's lines |
| 135° | 18 m | 67 |
| 180° | 14 m | 30: most right turns at ordinary corners, few left ones |

After the test in an empty lot (step 8 of [DAY-ZERO.md](DAY-ZERO.md)), set it a little below the angle at which the steering gave up.

**How good the estimate is.** Maps draw a corner as two lines that meet, without a radius. On 1,415 public one-minute recordings of 40 Sonatas, an
ordinary corner was driven as if its angle were spread over 18 m for a right turn and 23 m for a left one, so that is what `tight_turns.py` does; a curve
that the map does draw keeps its own radius. Radius to wheel angle is this car's wheelbase and steering ratio, from its CarParams. On 310 of those
turns, half the drivers turned the wheel to within about 35° of the estimate, one in ten about 90° further, and one in ten 70° less. Of the turns
that needed more than 90°, a limit of 90° announces 99%; for 135° it is 95%, and for 180° only 64%. Those are the same turns that the 18 and 23 m come
from, and their angles are the driven ones instead of a map's, so real routes will be less exact. **A turn without a warning can still be too
tight**: parking lots and driveways are often missing from the map, and the map can be wrong.

Every turn that needs more than 45° is in the recording with its estimate (`whiskersNavState`), whatever the limit, next to the steering angle that was
really driven. That is what the limit and the estimate can be improved with.

## Testing it without the car

```
# A whole trip through the real navd, mapsd and 3X screen
RAYLIB_BACKEND=headless python openpilot/tools/whiskers/nav_sim.py --start 32.7498,-117.1722 --end 32.7470,-117.1660 \
  --tiles sandiego.pmtiles --screenshots out/
# Every navigation screen
python openpilot/tools/whiskers/ui_shots.py out/
# A turn that is too tight, in the closed loop
python openpilot/tools/whiskers/sim_drive.py tight_turn
# Model switching in the real modeld
python openpilot/tools/whiskers/switch_check.py
# Does the model follow routes at real intersections? (needs the lab, see LAB.md)
python -m openpilot.tools.whiskers.lab.route_eval --turns 60
```
