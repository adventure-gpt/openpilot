# Navigation

## Setting a destination

- **Home screen**: Search, Home, Work, or Use Phone.
- **Driving screen, before you drive**: the same four, beside the camera. See [below](#where-to-before-you-drive).
- **Phone**: Use Phone on the home screen, or Settings, Whiskers, Navigation, Set From Your Phone, shows a QR code. The phone has to be on the same network as the
  3X. No app and no account. The page only answers private-network addresses that have the code's token. Once the phone has set a destination, the code closes by
  itself and the map is there.
- comma connect doesn't work with this build, see [NO-COMMA-SERVERS.md](NO-COMMA-SERVERS.md).

Typing on the 3X is only possible while the car is stopped. Once it moves, or a critical alert comes, the keyboard, the search results and the phone's
code close by themselves, and nothing is set.

When the car is switched off on the way, the route is back if it is switched on again within 90 minutes: "Continue Your Trip After a Stop" in Settings, Whiskers,
Navigation, on by default. Not when the car was within 500 m of the destination, on the route's last step, or when the driver ended the route. A way that was
chosen in the preview isn't kept, the router looks for the best one from there. After a longer stop the destination is the first one in the recent places.

To end the route while driving, hold the cruise control's **cancel button** on the steering wheel for 5 seconds. A short press only cancels cruise, as always, and holding
it cancels cruise too. The setting is "Hold Cancel to End the Route" in Settings, Whiskers, Navigation, on by default. Tested with simulated button presses only: the
recorded drives have none of this button yet.

If nobody knows the house number, but the offline map has a road by that name within 25 km, the search offers the road first and says so. It leads to the middle of the road.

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
| Routes | Mapbox if a token is set, then Valhalla (OpenStreetMap, no account): your server, the 3X itself, the public one | **Route Provider** |
| Map | A `.pmtiles` file on the device, then a URL if one is set. Where that ends, Mapbox if a token is set | See below |
| Live traffic | Mapbox if a token is set | **Live Traffic**: Off, On, Reroute |

Your position and destination are sent to whichever route and search service is used. The public OpenStreetMap
servers are free and fair-use. They have no live traffic; Mapbox does.

**Without a map there is no route following**: the route model needs it. Until there is a map file, a URL or a Mapbox token there are
directions, but no map. Upstream's source, comma's hosted map, isn't used.

## The free map and Mapbox together

Both are used, each for what it is better at, and either one works without the other:

| | With a connection | Without one |
|---|---|---|
| Routes | Mapbox, with traffic. If it fails: your server, the 3X itself, the public Valhalla | The router on the 3X |
| Map | The file on the 3X. Mapbox where it ends. With `NavTilesSource` on `mapbox` the screen always shows Mapbox; the driving model gets the file first | The file on the 3X, and Mapbox's tiles from the last 30 days |
| Search | Mapbox: businesses too | Addresses from the details file |
| Arrival time | Corrected every 4 minutes for today's traffic | From when the route was made |

The arrival time and the time left stay as they are until they are 20 s past their minute, on the 3X and on the phone page. Before, the arrival time went
back and forth near a full minute: 153 times in 127 recorded minutes with a route. On five recorded trips it was right to 3 minutes, mostly to 1, as long as the route was followed.

### Why Mapbox comes first

Compared on 2026-12-28 on 35 trips between public town centers in New England, 2,538 km, with the free router (Valhalla, OpenStreetMap):

| | Mapbox | Free |
|---|---|---|
| Turns and exits with lanes | 55% of 411 | 41% of 386 |
| Driving time at 8:00 on a weekday, 25 trips | 62 min on average | 2.0 min more (3.2%); over 5 min more on 6 trips |
| At 17:00 | 65 min | 2.7 min more (4.2%); over 5 min more on 6 trips, 16 at worst |
| Live traffic, businesses in the search | Yes | No |
| Stop signs and lights | OpenStreetMap's | The same ones: [MAP-DETAILS.md](MAP-DETAILS.md#stop-signs-and-lights-how-many-are-missing) |
| Without a connection or a token | No | Yes |

The times are Mapbox's own forecast for both ways, the only one there is for free, so they lean its way; half of the trips cost nothing extra. Ten of the 35
trips are left out of the times because the free way couldn't be traced exactly. So **Auto** asks Mapbox first when there is a token and falls back to the
free router. Stops, lights, limits and curves always come from the file on the 3X.

- **Route Provider** (Settings, Whiskers, Navigation): **Auto** is the order above. **Mapbox** is the same today. **Valhalla** asks only your route server and the 3X.
  **Offline** asks nobody but the 3X. With Valhalla or Offline, live traffic and Mapbox's map are off too: both would tell Mapbox where the trip goes. Searching for
  a place still asks the search services.
- **Live Traffic** (On). Mapbox is asked every 4 minutes, and 45 seconds after a route from elsewhere, how long the rest of the same way takes. The panel
  and the phone page say when it is at least 3 minutes and a tenth longer than usual. **Reroute** also takes another way that saves that much, but not within
  500 m of a turn and never instead of a way you chose in the preview or usually take. It is off because a route that changes by itself has not been tried in the car.
- **Use Bypass Lanes at Intersections** (on). Next to some intersections a short link road takes one of the turns. It is on the map, but routers charge for using a
  link, so Mapbox and Valhalla can both send the route through the middle, where hardly anybody who turns there drives, and the route model gets a picture of a
  turn that the road doesn't have. With a [details file](MAP-DETAILS.md), `navd` finds such a link and asks the same router for the same route over it. One-way roads and
  forbidden turns stay the router's business. The result is only taken when it is no longer, at most 15 seconds slower by the router's own count, and the same
  everywhere else. It is uncommon: on 40 random trips between towns with Mapbox, 2,672 km with 236 turns, one such link was left out. At a real intersection where
  every router leaves it out, both of its turns now use it, with Mapbox, the public Valhalla and the 3X's own router, and the other ten ways through stay as they were.
- **Mapbox's map** is drawn by the same code as the offline one. Along five routes in cities, on highways and in the country, 200 pictures from both had a median 97 to
  98% of their road surface in common (at worst 76%, where one of them has a driveway more). Tiles are kept for 30 days, at most 64 MB. If one can't be fetched the
  offline map goes on, and mapsd never waits for the network. **Mapbox's Map Where Yours Ends** (on) turns it off.
- **A slow signal** doesn't leave holes in the map: the screen asks for the whole view at once, and after a second the map on the 3X stands in until Mapbox's is there.
- **A missed turn without a connection** doesn't take the route away. `navd` looks for the new one in the background while the directions go on. If there is
  none yet after 8 seconds, or nobody has one, the panel says "Off the route", the old route stays on the map as a line, and nothing else in the car uses it. The
  search goes on every 10 seconds, and where the car comes back onto the old route in its direction, the directions continue from there. With a
  router on the 3X ([OFFLINE-MAPS.md](OFFLINE-MAPS.md)) there normally is a new route after about 6 seconds, also without a connection.
- **After a time without GPS**, as in a tunnel, the stop signs, limits and bends are looked up where the car is on the route, at once.
- **The check behind lane changes to the left** (is this road one-way?) uses OpenStreetMap's map only, never Mapbox's.
- What Mapbox calls 3D Lanes, Autopilot Map and ADAS data is only sold to companies by contract. With an ordinary token there are lanes before turns, speed limits,
  congestion and closed roads, which is what is used here.

## Offline maps

On the PC, once, with SSH turned on in the 3X's Settings, Developer, and the [go-pmtiles](https://github.com/protomaps/go-pmtiles/releases) program installed:

```
python openpilot/tools/whiskers/maps.py extract --center <latitude>,<longitude> --radius-km 150 --out home.pmtiles
python openpilot/tools/whiskers/maps.py install home.pmtiles --host <3X address>
```

A 60 km radius around a city is about 95 MB and 150 km about 340 MB. The newest file in
`/data/media/0/navigation` is used automatically. Speed limits, stop signs, bypass lanes and address search need a second file, and routes without a connection a
router: [OFFLINE-MAPS.md](OFFLINE-MAPS.md) makes all three for a whole region.

## Mapbox (optional)

With a Mapbox public token, routes know about traffic, search finds businesses, and lanes come from Mapbox. On the phone page, open
**Mapbox** at the bottom, paste the token and save: the 3X checks it with Mapbox first. The page never shows a saved token
again, and it is left out of the logs.

## Settings without a screen

Over SSH, for example `echo -n "pk.abc" > /data/params/d/MapboxToken`:

| Param | Values |
|---|---|
| `MapboxToken` | A Mapbox public token |
| `NavRoutingProvider` | `auto`, `mapbox`, `valhalla`, `offline` |
| `NavValhallaUrl` | Your server, default `https://valhalla1.openstreetmap.de` |
| `NavTilesSource` | `auto`, `local`, `http`, `mapbox` |
| `WhiskersLiveTraffic` | `off`, `time`, `reroute` |
| `WhiskersBypassLanes`, `WhiskersMapboxMap` | `1`, `0` |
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
- Slowly off the last street, less than 100 m before the route's end, you are parking: no new route is looked for unless you drive faster than 20 mph or
  get more than 250 m away, and the trip ends once you are farther from the street than was left to drive. Before, the screen said to turn around while the car was being parked.
- In **Auto**, modeld uses the k-model while there is a route and the stock model otherwise. It only ever changes models
  while nothing of it moves the car, because a model starts with no memory of the last few seconds: while WhiskersPilot is off, or while the car
  stands with only the steering on (Keep Steering After Braking). Otherwise it waits, and the panel says "Press Cancel once to follow the route".
- If the k-model fails while driving, the stock model takes over at the next frame, and WhiskersPilot says "Driving Model Failed"
  and hands control back to you. If it can't keep up with the camera, or crashed before, modeld uses the stock model instead.
- The panel says "WhiskersPilot is following the route" only when the k-model is running, has a live map and a live
  instruction, **and** WhiskersPilot is steering. Until you engage, and while your turn signal pauses the steering, it says "Ready to
  follow the route". Everything else says "Directions only" and why.

Between GPS fixes, the map and the distance to the next turn move on with the car, for at most 1.5 seconds. On the 3X they also
count the 0.6 seconds that a fix is already old when it arrives. Without this the model would see the turn a few meters too far away.

Steering limits, panda safety and your override are the same with either model.

Lane changes for the route are separate from the model. They are asked for by default, and your signal and nudge start them: see [LANE-CHANGES.md](LANE-CHANGES.md).

## Tight turns

The route model draws a turn; whether the car's power steering can turn the wheel that far is another question. So `navd` looks for the turns on
the route that need a lot of steering wheel, and WhiskersPilot says so early: "You Steer: Tight Turn in 600 ft", with one chime. **It is only a
message. It doesn't steer, brake, slow down or disengage.** Slowing down for the turn and trying it are settings of their own: [TURNS.md](TURNS.md). With "Try Tight
Turns" on, the text is "Be Ready to Steer".

- While WhiskersPilot steers, 10 seconds ahead, but at least 600 feet and at most a quarter mile. The text stays until the turn is done, except while
  the car stands or once you steer.
- One chime for each turn. Turns within 50 m of each other share one.
- Every other warning goes first, such as "Take Control: Turn Exceeds Steering Limit", which still comes when the steering really gives up.
- The navigation panel says "Tight turn: you steer" under the next maneuver, also while you drive yourself.
- Without a route, after a missed turn until there is a new route, or when `navd` stops, it says nothing.

**The limit** is in Settings, Whiskers, Driving, Tight Turn Warning, as an angle at the steering wheel. Nobody has measured what this Sonata can do, so
it started at 90°: the Sonata's steering reports a fault when it is asked for torque beyond that for longer. Since the first drives it is 135°, the
operator's choice. How many turns that is, by the estimate, on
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
