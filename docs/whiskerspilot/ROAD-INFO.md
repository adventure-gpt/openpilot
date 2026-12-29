# Trip preview, usual routes, roadwork and weather

None of this has been tried in the car. It is checked with made-up drives and hand-made answers of the services; no test uses the network.

## Trip preview

Settings, Whiskers, Navigation, **Preview the Trip**, or **Preview the trip** on the phone page, once a destination is set. It never opens by itself,
and on the 3X it closes when the car moves off.

It shows the whole way on a map (north up, over the offline map's roads when there is a map file), distance, time and arrival, the longest roads,
tolls and ferries when the router says so, the turns that the car may not be able to steer (the limit of the
[tight turn warning](NAVIGATION.md#tight-turns)), and roadwork and weather if that setting is on. When the router returns other ways, or your
usual way differs, you can choose one. The choice is kept as one or two points the route goes through; after a missed turn the router's own way is
used.

The preview asks the router what a route asks it: where the car is and where it goes. It has no setting of its own.

## Usual routes (`WhiskersUsualRoutes`, off)

Settings, Whiskers, Navigation, **Prefer Roads You Really Take**. Off by default because it records where the car goes.

- While it is on and navigation is on, a thin line of each drive is kept: a point about every 200 m.
- After three drives of the same way between the same two places, taken more often than any other, a route to that place goes your way if the
  router would go differently and yours takes at most 10% and at most 5 minutes longer.
- Only the first route to a destination. After a missed turn, the router's own.
- The router sees one or two points of your way, next to where you are and where you go. Nothing else leaves the device.
- Stored in a folder of its own next to the recordings (`/data/media/0/realdata_usual`): at most 30 pairs of places, 3 ways each. It is not part of
  uploads, drive records, settings backups or the cloud copy, and no position of it is logged. **Usual Routes, Forget** deletes it. Turning the
  setting off stops recording and using it, and keeps what is there.
- The PC learns the same from the recordings, also from before the setting was on, and can hand it over, with names for places: [PIPELINE.md](PIPELINE.md),
  Common drives. Named places driven to three times then appear among the recent destinations while the setting is on.

## Roadwork and weather (`WhiskersRoadConditions`, off)

Off by default because it contacts services. While driving with navigation on, and in the preview.

**What is contacted, when, and what it learns.** Every request has the User-Agent `WhiskersPilot`: no name, address or version. Like any request
it shows your network address.

| Service | When | What it learns |
|---|---|---|
| `api.weather.gov/points` | A place on the way whose weather zone isn't known yet, then not again for 30 days | A position rounded to two decimals, about 1 km |
| `api.weather.gov/alerts/active` | Every 5 minutes | The states on the way |
| `api.weather.gov/gridpoints/.../forecast/hourly` | The preview, at most every 30 minutes | A square of about 2.5 km around the destination |
| `datahub.transportation.gov` (register of work zone feeds) | Once a week | Nothing |
| The states' feeds that need no key, at the addresses in the register | Every 30 minutes, with a route | Nothing: the whole state is downloaded and filtered on the device |

Nothing is asked again within 5 minutes. A new route can ask about up to 8 places at once. Failures are retried after 10, 20, 40 and at most 80
minutes. Answers are kept on the device (at most 80 MB, `/data/media/0/realdata_roadinfo`; it holds rounded positions, so it isn't copied anywhere
either). A download over its size limit (40 MB for a feed) is dropped.

**Terms, as read on 2026-12-24.** The [weather service's API](https://www.weather.gov/documentation/services-web-api) is open data, free for any
purpose; it asks for a User-Agent, and its data must not be presented as one's own or as official when changed. The
[register](https://datahub.transportation.gov/d/69qe-yiui) is a US government work in the public domain, and lists which feeds need no key. The
feeds are published by each agency for others to use; several say CC0 in the data. Feeds that need a key (and so a signup) are not used, which
leaves out many states, among them Texas and California.

**What you see.** While driving, once for each: road closures and severe weather (tornado, blizzard, ice and snow storms, freezing rain and fog,
dense fog, floods, dust storms, hurricanes) with a chime, and other roadwork within about a mile without one. The navigation panel has a line for
what is closest. Other advisories only show in the preview. Without a route, only the weather where the car is.

**Limits.** Feeds have unconfirmed places and times, and many roads have no entries at all, so it is only a message: nothing steers, brakes or
reroutes because of it. A missing warning is no promise. A work zone on a road beside yours can be taken for yours. Zone alerts are placed with a
point every 25 km, so their distance is rough.

## Checks

`test_roadinfo.py` (parsing, route matching, off route, duplicates, stale data, no connection, limits, what is sent, notices, settings),
`test_usual_routes.py` (made-up drives, navd, both routers' requests, preview, phone page's API), and pictures from `ui_shots.py`.

Only the car or a real drive can answer: whether your state's feed places work zones well enough, and whether the usual way learned from real GPS
is the one the router can be pulled onto.
