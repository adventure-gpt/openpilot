# Ideas for WhiskersPilot

Written 2026-12-23 as a proposal, ranked, with the evidence behind it. **On 2026-12-24 all of it was built as far as it can be without the car:
[what became of each idea](#what-became-of-each-idea).** The text of each idea below is the proposal as it was.

The best find is about seeing stopped cars. Upstream's code expects the Sonata's radar to report every object it sees, and in public logs
most Sonatas of this model don't, apparently because a setting in the radar is off when the car is sold. Without it WhiskersPilot follows
cars by camera alone, and our own simulator doesn't show that, because it always assumes the radar reports. Checking it takes a few minutes
on the first day with the car.

**How to read the tags.** Effort is an agent's work with tests, not calendar time: **S** under an hour, **M** a few hours, **L** a day or
more. When: **now** (desktop only), **3X** (the 3X on the desk), **car** (harness and driving). Most ideas can be built now and proven in
the car later; the tag then says both. Nothing here needs new hardware. Everything is free and without a signup unless it says so.

## What became of each idea

"Built" means written and tested as far as that is possible without the car. Nothing here has been in one. Every switch and its default:
[FEATURES.md](FEATURES.md).

| # | Idea | State on 2026-12-24 | More |
|---|---|---|---|
| 1 | Radar's object reports | Steps and checks ready, waits for the car | [DAY-ZERO](DAY-ZERO.md) |
| 2 | Scorecard, camera and radar together | Built. Early Slowdown is off, and so is the car's own camera as a source | [RADAR](RADAR.md) |
| 3 | Own the map data | Built: a details file with limits, stops, lights and curves; a router on the device, or a server of your own | [MAP-DETAILS](MAP-DETAILS.md), [OFFLINE-MAPS](OFFLINE-MAPS.md) |
| 4 | Stop ahead | Built, on. It warns and never brakes | [STOP-AHEAD](STOP-AHEAD.md) |
| 5 | Turns the car can't make | Built, on at 90° | [NAVIGATION](NAVIGATION.md) |
| 6 | Newer route models | Measured on the 3X: both take 52 to 53 ms of the 50 a frame has, so it doesn't build or offer them. The standard one takes 45 and keeps up | [ROUTE-MODELS](ROUTE-MODELS.md) |
| 7 | Trial merge with upstream | Built; upstream's `be1122d0c` of 2026-12-23 is merged | [UPSTREAM](UPSTREAM.md) |
| 8 | Report after every drive, spoken notes | Built. The summary is on, the notes are off | [REPORT](REPORT.md) |
| 9 | What the car knows, on the screen | Built, on | [CAR-INFO](CAR-INFO.md) |
| 10 | The phone's share button | Built, on | [SHARING](SHARING.md) |
| 11 | Factory cruise with button presses | Built, off. A parked check first | [PANDA-OPTIONS](PANDA-OPTIONS.md) |
| 12 | Slow down for curves on the map | Built, off | [STOP-AHEAD](STOP-AHEAD.md) |
| 13 | Smoother stops | Built, on | [SMOOTH-STOPS](SMOOTH-STOPS.md) |
| 14 | Rain and ice | Built, on. It only reminds | [CAR-INFO](CAR-INFO.md) |
| 15 | Steering stays on while you brake | **Held** until ten ordinary drives; on a branch | [PANDA-OPTIONS](PANDA-OPTIONS.md) |
| 16 | A steering model for the Sonata | Built, off | [SIMULATED-CAR](SIMULATED-CAR.md) |
| 17 | The distance on the dash | Built, off, last to try | [AEB](AEB.md) |
| 18 | Stop if nobody answers | Built, on since 2026-12-29 | [ATTENTION](ATTENTION.md) |
| 19 | Could driver monitoring be bearable | A desktop tool that replays it on your drives. Needs your drives | [LAB](LAB.md) |
| 20 | One hour without input | Built, off | [ATTENTION](ATTENTION.md) |
| 21 | Connect's features without comma | Built: WhiskersCloud on your own server, off until it is linked | [CLOUD](CLOUD.md) |
| 22 | Spoken directions | Built, on | [VOICE](VOICE.md) |
| 23 | Look at a trip first | Built | [ROAD-INFO](ROAD-INFO.md) |
| 24 | Roads you really take | Built, off | [ROAD-INFO](ROAD-INFO.md) |
| 25 | Roadwork and weather | Built, off | [ROAD-INFO](ROAD-INFO.md) |
| 26 | Faster first GPS fix | Built, off. It uses Qualcomm's public file | [UPKEEP](UPKEEP.md) |
| 27 | Addresses without a connection | Built, on. It needs the details file | [MAP-DETAILS](MAP-DETAILS.md) |
| 28 | Night screen | Built, on | [SCREEN](SCREEN.md) |
| 29 | Readable for everyone | Colors are checked by a test; larger text is built, on | [SCREEN](SCREEN.md) |
| 30 | Settings that survive the 3X | Built, on | [UPKEEP](UPKEEP.md) |
| 31 | Pull the plug | Power cuts are tested in software. Pulling the real plug is left | [UPKEEP](UPKEEP.md) |
| 32 | A clip for the insurance | Built, a desktop tool | [REPORT](REPORT.md) |
| 33 | Search drives by words | Built, a desktop tool. Needs your drives | [LAB](LAB.md) |
| 34 | A simulated Sonata like the real one | Built as an option. At stopping it isn't better than the simple one | [SIMULATED-CAR](SIMULATED-CAR.md) |
| 35 | Not knowing which version | Built, off | [REPORT](REPORT.md) |
| 36 | Every take-over becomes a test | Built, a desktop tool. Needs your drives | [LAB](LAB.md) |
| 37 | Ask the big model | Built, a desktop tool | [LAB](LAB.md) |
| 38 | Training in a loop | **Prepared, not run**: no long training for now | [LAB](LAB.md) |
| 39 | Teach it the stops it misses | **Prepared, not run**: the same | [LAB](LAB.md) |
| 40 | Three failed starts | Built, on | [UPKEEP](UPKEEP.md) |
| 41 | Count the memory | Measured on the 3X, with limits in a test | [MEMORY](MEMORY.md) |
| 42 | Hold on to the operating system | Built: only AGNOS 20.8 is offered | [UPSTREAM](UPSTREAM.md) |
| 43 | One page that says all well | Built, on | [UPKEEP](UPKEEP.md) |
| 44 | Rehearse your commute | **Prepared, not run**: needs your drives and the PC's graphics card | [LAB](LAB.md) |
| 45 | Your roads in 3D | **Prepared, not run**: the same | [LAB](LAB.md) |
| 46 | "Whiskers, take me home" | Built, off. The recognizer is a download of 44 MB | [VOICE](VOICE.md) |
| 47 | A second detector for signs | Built as a check on the desktop, not on the 3X | [LAB](LAB.md) |
| 48 | A model that knows the Sonata | **Prepared, not run**: needs 38 first | [LAB](LAB.md) |

## Decisions for Bryan

| # | Question | My recommendation |
|---|---|---|
| 1 | May we change one stored setting in the car's radar, if day one shows that it is off? It stays in the car until changed back. Upstream's script warns that the car's own AEB "might be affected". | Yes, after reading and saving the original value, and with the AEB check before and after |
| 2 | Keep using Mapbox? Its terms require a paid license for anything used in a vehicle, development included ([idea 3](#3-own-the-map-data-openstreetmap-instead-of-mapbox)). | Make the free OpenStreetMap routing the default and build nothing more on Mapbox. The price is live traffic |
| 3 | May the fork change panda's safety code for one button, "set speed down"? It keeps the factory AEB with no extra hardware ([idea 11](#11-factory-cruise-with-whiskerspilot-pressing-its-buttons)). | Yes, as an option, with panda's full test suite |
| 4 | May map speed limits change the car's speed, or only be shown? | Since 2026-12-30 it may, if the driver turns it on ([STOP-AHEAD](STOP-AHEAD.md#the-set-speed-follows-the-limit)). Before: only shown, and one press takes it (**New Speed Limit with One Press**, off, [STOP-AHEAD](STOP-AHEAD.md#a-new-speed-limit-with-one-press)). Measured on 2026-12-30 against 41 limit signs in the road videos of seven drives in towns: the map had the sign's number at 24, one 5 mph beside it at 5, and none at 12. On the highways looked at, it agrees with Mapbox. And a new limit isn't always what you want at once: a car that slows down for each by itself would be wrong |
| 5 | "Stealth" driver monitoring off, with comma connect: still wanted? | No. Get what connect offers without comma ([idea 21](#21-connects-features-without-comma-instead-of-stealth)) |
| 6 | May WhiskersPilot brake to a stop by itself when nobody answers a take-over alert ([idea 18](#18-if-nobody-answers-a-take-over-alert-stop))? | Yes, once it has passed in the simulator |
| 7 | A free Tailscale account, to reach the 3X away from home? | Yes, when idea 10 is built |

## Top 10

| | Idea | What it gives | Effort | When |
|---|---|---|---|---|
| 1 | [Switch on the radar's object reports](#1-switch-on-the-radars-object-reports) | Distance and speed of cars ahead measured, not estimated | S | car |
| 2 | [A stopped-car scorecard, then camera and radar together](#2-a-stopped-car-scorecard-then-camera-and-radar-together) | Honest numbers on the known weak spot, and an earlier start of braking | M | now, car |
| 3 | [Own the map data](#3-own-the-map-data-openstreetmap-instead-of-mapbox) | Speed limits, stop signs, signals and offline routes, without a license problem | M | now, 3X |
| 4 | [Warn when a stop is ahead and the car isn't slowing](#4-warn-when-a-stop-is-ahead-and-the-car-isnt-slowing) | A second pair of eyes for stop signs and red lights | M | now, car |
| 5 | [Know which turns the car can't make](#5-know-which-turns-the-car-cant-make) | An early hand-over, not a surprise in the middle of an intersection | S | now, car |
| 6 | [Test comma's newer route models](#6-test-commas-newer-route-models-before-the-first-route-drive) | Better turns, and a faster model on the 3X | M | now, 3X |
| 7 | [A nightly trial merge with upstream](#7-a-nightly-trial-merge-with-upstream) | Fixes for late braking sooner, no surprise breakage | S | now |
| 8 | [A report after every drive, with spoken notes](#8-a-report-after-every-drive-with-spoken-notes) | Say what went wrong; the evidence is attached by the time you are inside | M | now, car |
| 9 | [What the car already knows, on the screen](#9-what-the-car-already-knows-on-the-screen) | Blind spot, green light, car ahead left, tires, outside temperature | S | now, car |
| 10 | [Send a place from the phone's share button](#10-send-a-place-from-the-phones-share-button) | Navigation that is quicker to use than typing on the 3X | S | now, 3X |

**To start now, without the car:** 7, then 2's scorecard, 5's calculation, 6 on the desktop, 9. **On day one:** 1's reading, before anything
else changes.

### 1. Switch on the radar's object reports

S · car · decision 1 · **2026-12-24: the steps are in [DAY-ZERO.md](DAY-ZERO.md#read-the-radar-first), the checks are built and tested. Waiting for the car**

**What and why.** The Sonata's front radar can send up to 32 objects with measured distance and closing speed (CAN 0x500 to 0x51F, bus 1).
openpilot uses them if they are there; if not, `radarUnavailable` is set and every car ahead is a camera estimate. In public logs, 13 of 40
cars on our exact platform (`HYUNDAI_SONATA`, 2020 to 2023) send them and 27 don't. Radars with the same part number (99110-L0000) appear in
both groups, so it is a setting, and owners of the 13 most likely switched it on. The points also keep coming when openpilot silences the
radar's cruise: seen on 6 cars without extra hardware.

**2026-12-29:** the reports are off in Bryan's radar, as his drives show without touching the car. `radar_points.py` reads the setting at a normal start, and
changes it with checks and a way back; use it instead of upstream's script. Decision 1 is made, yes: [RADAR.md](RADAR.md#decided-on-2026-12-29-switch-them-on).

**How.** Upstream has the script, `tools/scripts/car/hyundai_enable_radar_points.py`. It writes the radar's diagnostic setting 0x0142.

1. Our `openpilot/tools/whiskers/radar_read.py` already reads that setting and changes nothing. Run it first and keep the file.
2. Run `aeb_check.py` on a drive from before.
3. If the points are off and the radar's firmware is one the script lists, write the setting, restart the car, look for 0x500.
4. Run the AEB check again. Any new warning light or a missing AEB: write the saved value back.

**Risk.** It is stored in the car, not on the 3X, and the effect on AEB is unknown. Don't force it on a firmware the script doesn't know. If
the AEB gateway is built later, this has to be settled first, because both concern the same radar.

**Next experiment.** Add steps 1 to 4 to DAY-ZERO.md, and a line in the drive report: "radar points: yes or no".

### 2. A stopped-car scorecard, then camera and radar together

M · now for the scorecard, car for the rest · overlaps with Stronger Emergency Braking, which is about how hard to brake, not how early

**2026-12-24: the simulator option and the scorecard are done. Without the radar's reports the results are worse, so idea 1 is more urgent. Fusion is a
prototype outside the car, until real drives show its false alarms. All numbers: [RADAR.md](RADAR.md).**

**What and why.** Stopped cars are openpilot's best-known weak spot. In comma's own published test, a 1.0 model [stopped in time in 55 of
186 cases](https://commaai.github.io/model_reports/c8198a2a-674c-4c0b-af1d-e7c4bb28cbf8/40960/analyse_stoplead.html). A third of those cases
need harder braking than openpilot may use, but even of the 62 gentlest it failed 28. In September, NHTSA [opened an
investigation](https://static.nhtsa.gov/odi/inv/2026/INOA-PE26007-17274.pdf) into five crashes, with three deaths, in which cars with comma
devices hit stopped or slow vehicles. Our tests assume a distance at which the car is noticed; nothing yet says what that distance is.

**How.** In three steps, each useful alone:

- **Fix the simulator's optimism.** `Radar.send` in `sonata_car.py` reports a perfect object up to 150 m away, always. Add `--radar-points
  off` and run every emergency scenario both ways. Until then, read our simulated results as "with points", including the whole-stack
  numbers in STATUS.md.
- **A fixed scorecard** in `lead_scenarios.py`, with the speeds of [Euro
  NCAP](https://cdn.euroncap.com/cars/assets/Euro_NCAP_Protocol_Crash_Avoidance_Frontal_Collisions_v1_2_220d87e28a.pdf) (stationary car, 10
  to 80 km/h) and
  [IIHS](https://www.iihs.org/media/59f40278-9db9-4e93-a23e-4e42ffceee9f/uEf_jA/Ratings/Protocols/current/FCP_2.0_test_protocol.pdf) (50,
  60, 70 km/h, warning at least 2.1 s before impact). One table, the same every time, so that any change can be compared.
- **Fusion.** `radard.py` ignores a radar object until the camera is more than 50% sure of a car. Let a standing radar object in our path
  that has been tracked for a while lower that threshold, and let the pair start a mild slowdown earlier.

**Risk.** Radar alone must never brake. On ordinary drives in public logs the radar reported about 2.5 standing objects per minute in the
car's path that it simply drove past: signs, bridges, parked cars. The camera has to agree. The gain is uncertain too: standing cars were
first tracked anywhere from 179 m down to 15 m, and stopping from 45 mph with the normal limit takes about 75 m, from 65 mph about 145 m.

**Next experiment.** Run the existing emergency scenarios with the points off. If the results get worse, idea 1 becomes more urgent.

### 3. Own the map data: OpenStreetMap instead of Mapbox

M · now, then 3X · decision 2

**The problem.** [Mapbox's terms](https://www.mapbox.com/legal/tos) say that an application "related to vehicle usage" needs a purchased
license, also for development, and they count software added to a vehicle later. Its product terms also forbid storing results, and our
drive logs store the route. That is my reading, not legal advice, but it is plain enough not to build further on. HERE and TomTom exclude
this use as well. The token isn't in the repository, and that should stay so.

**What and why.** The free route provider is there already and stays without a token. It can do much more, from data that may be used and
stored:

- Speed limits, stop signs, signals, lanes and curves along the route, all missing today.
- Routes with no connection at all, and no third party that learns where you go.

**How.**

- [mapd](https://github.com/pfeiferj/mapd) (MIT, updated this month) runs on comma devices and gives the current and next speed limit,
  advisory speed, lanes and curvature from downloaded tiles. The quickest way to a speed limit sign.
- [Valhalla](https://pypi.org/project/pyvalhalla/) is the router behind our free provider, and it has a ready package for the 3X's
  processor. Build the tiles on the desktop, copy them like the map file. A large state took 143 s and 797 MB. Its `trace_attributes` and
  `locate` report limits, signals and stop signs.
- Put both behind `providers.py` and fill `speedLimit` in `navInstruction`, which exists and is empty.

**Risk.** Coverage: speed limits are known for 94% of US freeway segments in OpenStreetMap, 52% of secondary roads and 11% of residential
ones. A missing sign on the map means nothing. Memory: a long route took 341 MB at its peak on the desktop, while a Sonata drive on another
fork had about 500 MB left on this device. Run the router briefly and let it exit. The package is untested on the 3X.

**What is lost.** Live traffic. I found no free source whose terms allow it in a car.

**Next experiment.** On the desktop: routes for ten known trips from both providers, compared for path, limits and stops.

### 4. Warn when a stop is ahead and the car isn't slowing

M · now for replay, car for the rest · needs idea 3's data

**What and why.** openpilot 1.0 stops for signs and lights, but not reliably. In comma's published reports, the same 1.0 model [stopped at
25 of 59 stop signs](https://commaai.github.io/model_reports/c8198a2a-674c-4c0b-af1d-e7c4bb28cbf8/40960/analyse_stop.html) and in [5 of 89
late red lights](https://commaai.github.io/model_reports/c8198a2a-674c-4c0b-af1d-e7c4bb28cbf8/40960/analyse_stoplight.html). The second test
is meant to be hard: it starts 25 m or 10 m before the line. A map knows about the sign long before.

**How.** When a stop sign is mapped on our road, in our direction, and the model's plan isn't slowing by the point where a firm but normal
stop is still possible (49 m at 35 mph, at 2.5 m/s²), sound a warning: "Stop sign ahead". For signals the map only knows that there is one,
not its color, so show it and stay quiet unless the car speeds up toward it.

**Risk.** False warnings, which teach people to ignore it. No braking in the first version. If the warnings prove right over many drives, a
brake-only version could follow; it could only ever ask for more braking than the model.

**Next experiment.** Replay the intersections of the lab's comma5k drives against the map (results stay private): how many warnings per
hour, and how many are wrong.

### 5. Know which turns the car can't make

**Built on 2026-12-24**, not yet tried in the car: [NAVIGATION.md](NAVIGATION.md#tight-turns). The test in the empty lot is still to be done.

S · now, then car · overlaps with nothing planned

**What and why.** The route model draws the turn. Whether the Sonata's power steering can turn the wheel that far is another question, and
nobody has checked. By geometry, a turn tighter than about 28 m radius needs more than 90° at the wheel, and an ordinary right turn at an
intersection has 8 to 15 m. In public logs people used about 200° in slow corners. The Sonata's steering reports a fault when it is asked
for torque above 90° for longer, and openpilot works around that with short pauses. In about 19 minutes of openpilot steering through
corners I found one car that reached 208° with nobody holding the wheel. The other four beyond 90° all had the driver's hands helping.

**How.** For each turn on the route, compute the radius from the road center lines, then the wheel angle (wheelbase 2.84 m, steering ratio
15.3). Above a limit, announce it early: "Tight turn in 600 feet. You steer." The limit starts careful and comes from measurements later.
The code belongs in `openpilot/selfdrive/navigation`, next to the lane guides.

**Risk.** Low, it only talks. Too careful a limit announces every corner; that is still better than finding out in one.

**Next experiment.** Now: run it over a few public routes and count. In the car: an empty lot at walking pace, growing circles, with
openpilot steering, and read the angle at which it gives up. That test belongs before the first route drive.

### 6. Test comma's newer route models before the first route drive

M · now, then 3X · extends the k-model work

**What and why.** We ship comma's route model of December 20. Its [`k-model` branch](https://github.com/commaai/openpilot/tree/k-model) has
since got two newer models, a turn request to the model at low speed, no extra acceleration in turns, a fix for the timing between route and
camera, and compiler options for the 3X's own graphics chip. The last matters: the stock model takes 30.8 ms of 50, ours is about 1.4 times
the work, so roughly 43 ms if it scales. That leaves little, and nobody has measured it.

**How.** Bring the branch's model and `navd` changes in one at a time. Compare each on the desktop with `route_eval.py`, `switch_check.py`
and `sim_drive.py route`, then time them on the 3X with upstream's `model_replay.py`, which has limits built in. The numbers from comma5k
stay out of the repository, as always.

**Risk.** These are experiments by name. "Newer" is not "better": one of them changes only the steering. Keep the current model selectable.

**Next experiment.** The time per frame of today's model on the 3X, parked on the desk. If it is above 48 ms, this moves to rank 1.

### 7. A nightly trial merge with upstream

S · now · overlaps with "keep the fork syncable", which so far depends on somebody remembering

**What and why.** Upstream made 11 commits in the three days since our base, and a trial merge already conflicts in three places:
`opendbc_repo`, `modeld.py` and `modeld/helpers.py`. Some waiting changes matter for us:

- Braking late because the car ahead gets a new radar number: [#39668](https://github.com/commaai/openpilot/pull/39668).
- Radar objects used while the radar reports errors: [#39696](https://github.com/commaai/openpilot/pull/39696).
- An invalid number that sticks in the speed planner: [#39693](https://github.com/commaai/openpilot/pull/39693),
  [#39694](https://github.com/commaai/openpilot/pull/39694).
- A new operating system that replaces systemd, which `device_agent.sh` relies on:
  [#39739](https://github.com/commaai/openpilot/pull/39739).

**How.** A scheduled task in WSL: fetch, merge in a scratch worktree, build, run the fork's tests and the Sonata's process replay, write one
page. It never pushes. When something breaks, start an agent with that page. The four fixes above are open, not merged; test each in our
scenarios and take what helps.

**Risk.** Only the desktop's time. Run it at low priority, not while a game is on.

**Next experiment.** Try #39668 and #39696 on the scenarios of idea 2 with the points on.

### 8. A report after every drive, with spoken notes

M · now, then car · builds on the dashcam sync and the drive records, both nearly done

**What and why.** Bryan tests by driving. What he notices has to reach the agent that fixes it. Today that takes remembering, a time and a
log search.

**How.**

- **Spoken notes.** After a tap on the bookmark, keep the next 15 seconds of microphone sound with the drive. `micd` publishes it already;
  it is only stored if audio recording is on. The desktop turns it into text with an open speech model.
- **The report.** When the sync brings a drive home, run the checks that exist: `aeb_check.py`, `hard_brake_check.py`, lane changes. Add
  every take-over with ten seconds of video, late model frames, how well steering and speed followed the plan, and whether the radar points
  were there.
- **One page per drive** in the same folder as the videos. The agent reads the same page.

**Risk.** Sound of other people in the car: keep it to the 15 seconds after a tap, off by default, never uploaded. Slow work on the desktop
must wait until the PC is idle.

**Next experiment.** Build the report on the Sonata drive among upstream's test recordings, and see whether the page alone explains what
happened.

### 9. What the car already knows, on the screen

S each · now, then car · small, independent pieces

**What and why.** Of 60 public Sonatas, 58 send blind spot messages, all send individual tire pressures, wipers and headlights, and 43 the
outside temperature. WhiskersPilot shows none of it. In order of value:

1. **Blind spot marks** at the screen's edges, stronger when the signal is on. The lane change code uses the data already.
2. **A quiet chime when the light turns green or the car ahead leaves** while you stand still. sunnypilot has one in 170 lines (not under a license that lets us copy it: ours is written new).
3. **What it is following**: a mark on the car ahead with distance, in one color for "radar" and another for "camera only". It makes idea 1
   visible.
4. **Outside temperature** with a warning near freezing, and a **tire pressure** line when one is low.
5. **Speed limit**, from idea 3. In 19 of 60 cars the built-in navigation also sends a limit; use it if this car does.

**How.** `openpilot/selfdrive/ui/onroad`, in the fork's theme; the data comes from `carstate.py` in our opendbc fork. Coordinate with the
engaged outline, which another branch is changing.

**Risk.** Clutter. Everything stays hidden until it has something to say. No full-screen blending: on another fork it cut this device to 10
frames a second. A chime for a green light must not sound like "go".

**Next experiment.** Driving screens from recorded data, side by side with today's. The on-road branch has the tool, `onroad_shots.py`.

### 10. Send a place from the phone's share button

S for the first step · now, then 3X · extends the phone page

**What and why.** People find places in Google or Apple Maps. Sharing from there straight to the car beats searching again.

**How.**

- **iPhone.** A Shortcut in the share sheet that sends the link to the phone page's `/api/destination`, with its token. **Android.** The
  free app [HTTP Shortcuts](https://github.com/Waboodoo/HTTP-Shortcuts) does the same, as far as its description says.
- **On the 3X.** Read the place from the link. Google's short links gave the coordinates in 3 of 5 tries and otherwise a name to search for,
  Apple's in 3 of 3. No key is needed.
- **Later.** The next calendar appointment as a suggestion, from the calendar's private address. [Tailscale](https://tailscale.com/pricing)
  (free) to do it all from anywhere, and with real HTTPS, which Android's own share button for web apps requires.

**Risk.** The link formats are undocumented and will change someday; the name search is the fallback. The page only answers private
addresses now; Tailscale's have to be added on purpose. Tailscale's HTTPS puts the device's name in public logs, so give it a neutral one.

**Next experiment.** A test with ten shared links of each kind.

## Driving

Ranked within each section, like everything below.

### 11. Factory cruise, with WhiskersPilot pressing its buttons

M · now, then car · decision 3 · an alternative to the AEB gateway that needs no hardware

**What and why.** With the car's own cruise on, its AEB stays on. What is missing then is everything clever about speed: slowing for curves,
for ramps, for the limit. WhiskersPilot could get that by pressing the wheel's set-speed buttons, as sunnypilot does. panda already allows
the button that raises the speed and the one that cancels; only "set speed down" is blocked.

**How.** Allow button 2 on CLU11 in `opendbc/safety/modes/hyundai.h` while controls are allowed, write the button timing ourselves
(sunnypilot's code may not be copied), and feed it the curve and map speeds. **Risk.** A change to safety code, though in the direction of slower. The factory cruise brakes gently and
doesn't stop for signs or lights. **Next.** The panda change with its test suite and mutation tests, off by default, and a run in
`sim_drive.py`.

### 12. Slow down for ramps and curves before the camera sees them

M · now, then car · extends `curve_speed.py`

**What and why.** Our curve slowdown looks six seconds ahead, as far as the model plans. From 65 mph to a 35 mph ramp at a comfortable 1.5
m/s² takes 200 m and about nine seconds. **How.** Curvature from the road center lines that `roadd` already draws, along the route only, as
one more upper limit in the speed planner. **Risk.** A wrong map, or a ramp you don't take: only act when the route goes that way and the
model agrees that the road bends. **Next.** Compare the map's curvature with the driven curvature in the lab's drives.

### 13. Smoother in stop-and-go

M · now for the comparison, then car

**What and why.** openpilot asks every Hyundai for speed changes with the same fixed limits on how abruptly they may start, and only
sharpens them in an emergency. sunnypilot shapes them by speed and situation, and its users report softer stops. **How.** Write our own shaping
behind a setting (sunnypilot's, in `sunnypilot/car/hyundai/longitudinal`, may not be copied), with a test that every CAN message is identical
while it is off. Emergencies bypass it completely. **Risk.** It works on the same messages as Stronger Emergency Braking and must never soften that. "Smoother" is taste,
so judge it with idea 35. **Next.** Your own first stop-and-go drive. If the stops feel fine, drop this.

### 14. Rain and ice

S · now, then car

**What and why.** openpilot drives the same on a wet road. The car says when the wipers run and, in 43 of 60 public Sonatas, how cold it is.
**How.** When the wipers have run for a minute, choose the longer following distance and say so once; near freezing, show a warning. Never
the other way: nothing gets shorter or faster. **Risk.** Wipers also run for washing; hence the minute. **Next.** Decode both signals in our
Sonata car state and test on public logs.

### 15. Steering that stays on while you brake

M · now, then car · needs a panda change

**What and why.** Touching the brake switches everything off. Many forks keep the steering, and comma has its own trial of it with openpilot
controlling the speed ([`mads` branch](https://github.com/commaai/openpilot/tree/mads)). **How.** Take comma's version, not a fork's, with
steering paused while the brake is pressed. **Risk.** The most misunderstood mode there is: people forget what is on. The engaged outline
has to show "steering only" clearly. **Next.** Not before the first ten drives; it muddies every other test.

### 16. A steering model made for the Sonata

M · now · a free by-product of public data

**What and why.** openpilot treats steering as a simple proportion. sunnypilot ships a small learned model for the [2020
Sonata](https://github.com/sunnypilot/neural-network-data), and comma publishes [1.15 GB of Sonata steering
data](https://huggingface.co/datasets/commaai/commaSteeringControl). **How.** Compare both on logs that neither has seen, and take the
learned one only if it clearly predicts better at low speed, where idea 5 lives. **Risk.** The learned file is from 2023 and other cars.
**Next.** That comparison, on the desktop.

### 17. The distance on the car's own dash

S · car

**What and why.** We tell the car's display that there is always an object 1 m away. Real distance and speed would make the dash truthful.
**Risk.** On other forks, the car's systems reacted to a close object. The gain is cosmetic, so late. **Next.** Only after the AEB question
is settled, because the same messages carry both.

## Attention and driver monitoring

### 18. If nobody answers a take-over alert, stop

M · now in the simulator, then car · keeps driver monitoring off

**What and why.** With monitoring off, nothing notices a driver who has passed out. This doesn't watch the driver at all: it acts only after
WhiskersPilot has already asked for help, loudly, and for several seconds nobody touches wheel, pedals or buttons. Then it holds the lane
and brakes gently to a stop. **How.** A small state machine next to `selfdrived`, for the alerts in which steering and brakes still work.
The driver's steering torque, pedals and buttons are all on CAN. **Risk.** Stopping in a live lane is dangerous too, so: rare alerts only,
slowly, and any touch ends it. WhiskersPilot can't switch the hazard lights on. **Next.** A scenario in `sim_drive.py`, then count such
alerts in your own first drives. **This would change the default behavior;** I'd have it on.

### 19. Find out if driver monitoring could be bearable

S · needs the shadow monitoring now being built

**What and why.** The first daily version will have monitoring on. Shadow logs can say in advance how often it would have complained, and
about what: sunglasses, looking at the mirror, one hand on the wheel. **How.** Replay the policy over your own logs with different timings,
and report wrong complaints per hour. **Risk.** None, it is analysis. The 3X can't run monitoring next to the route model (about 57 ms of
work in a 50 ms frame), so shadow drives use the stock model. **Next.** The report's format, on upstream's recorded monitoring test drive.

### 20. One hour, no input: ask

S · now · off by default

**What and why.** A question on the screen after a long time without any touch of wheel, pedals or buttons, answered by touching the wheel.
No camera. **Risk.** Annoying on long trips, which is why it is a choice. **Next.** Together with 18, same code.

### 21. Connect's features without comma, instead of stealth

M · now, then 3X · replaces "stealth monitoring off, then comma connect"

**What and why.** Sending comma drives that hide that monitoring is off means feeding false safety data to the people who train on it and
investigate crashes with it. It also risks the device's access for good. I advise against it, and the reason for wanting it has other
answers: watching drives remotely, finding the car, getting files. **How.** The desktop sync covers files. Tailscale adds "from anywhere".
comma's own [connect web app](https://github.com/commaai/connect) is MIT and can point at a server of ours. **Risk.** A server to look
after; start without one. [Konik](https://stable.konik.ai) hosts the same for free, but then your video and places are with a third party.
**Next.** List what you would use connect for. Perhaps the sync and idea 8 already do it.

## Navigation

### 22. Spoken directions

S · now, then 3X

**What and why.** Looking at the screen for a turn is the least safe way to get it. **How.** Speech made on the desktop beforehand with
[Piper](https://github.com/OHF-Voice/piper1-gpl) (free; GPL, so only its sound files go in the fork) for fixed phrases ("In a quarter mile,
turn right"), played through `soundd`, lower than any alert. Street names need speech on the device; later. **Risk.** It must never cover a
warning. **Next.** Twenty phrases, played in `nav_sim.py`.

### 23. Look at a trip before driving it

S · now · uses `nav_sim.py`

**What and why.** For any destination, the desktop drives the route in the simulator and lists what will be hard: turns too tight for the
car (idea 5), left turns across traffic without a signal, roundabouts, missing map parts. **Risk.** None. **Next.** Your most frequent trip.

### 24. Prefer the roads you really take

M · needs your drives

**What and why.** The model follows the line drawn on its map, so a router's odd choice near home becomes a wrong turn. Your own recorded
drives are a better route for your regular trips. **How.** Match the logs' GPS to the map with Valhalla on the desktop, keep the favorites
as fixed routes, and offer them when the destination is the same. **Risk.** Closed roads; a normal new route after one refusal. The routes
are private: they never go into the repository. **Next.** After five drives of the same trip.

### 25. Roadwork and weather on the way

S · now, then 3X

**What and why.** Two free sources with terms that allow it: the US register of [work zone
feeds](https://datahub.transportation.gov/d/69qe-yiui) (45, of which 29 without a key) and the [National Weather
Service](https://www.weather.gov/documentation/services-web-api). One line on the map: "Roadwork in 3 miles". **Risk.** Many work zones have
unconfirmed places and times, so only a notice. Whether your state publishes one has to be looked up. **Next.** Your state's feed against a
week of trips.

### 26. A faster first GPS fix

S · 3X, then car

**What and why.** Without comma's assistance data, a cold start can take a minute or more. u-blox no longer gives new users access for this
chip. The same orbit data is [public](https://igs.bkg.bund.de/root_ftp/IGS/BRDC/) and can be converted and handed over at the start.
**Risk.** Some 3X units have a different GPS chip; look first. **Next.** Measure the time to first fix. If it is under 30 seconds, drop
this.

### 27. Find addresses without a connection

M · now

**What and why.** With offline routes, search is the last thing that needs the network. **How.** A search table for your states from
[Overture](https://docs.overturemaps.org/) places and addresses, built on the desktop. **Risk.** Storage and search quality. **Next.** After
idea 3, and only if a missing connection turned out to be a problem.

## Screen and ease of use

### 28. A calm night screen

S · now, then 3X

**What and why.** On a dark highway a bright map is tiring. Dim to the speed and the outline after a while without touch, and return at once
for any alert, turn or touch. The car's headlight message says when it is dark. **Risk.** An alert on a dark screen: test exactly that.
**Next.** A test that every alert wakes the screen within one frame.

### 29. Readable for everyone

S · now

**What and why.** Three cheap checks that nobody has made: the engaged colors as seen with the common kinds of color blindness, text size at
arm's length, and contrast in sunlight. State must never be shown by color alone. **How.** A filter over the existing screenshots, plus one
"larger text" setting for the driving screen. **Risk.** None. **Next.** The filter on today's screenshots.

### 30. Settings that survive the 3X

S · now, then 3X

**What and why.** `device.py` can keep the settings in a reinstall and bring them back in a rollback, but they exist only on the 3X. After
comma's own reset, or with a broken or stolen device, settings, favorites and calibration are gone. **How.** The desktop sync takes a copy
with every drive; `device.py` restores it. Leave out keys and tokens. **Risk.** Restoring an old calibration after the mount has moved: ask
first. **Next.** Together with the next change to the sync.

## Dashcam and data

### 31. Pull the plug

S · 3X

**What and why.** In a crash, power may go within a second. A dashcam that loses the last minute then is worth little. **How.** Record on
the desk, cut the power, and look at what is left of video, sound and logs, ten times. Then write to storage more often if needed. **Risk.**
None beyond a rough shutdown. **Next.** This test. It needs a turn on the 3X.

### 32. A clip for the insurance

S · now

**What and why.** From a moment to a finished video with speed, time, place and pedals in the picture, plus a checksum. The logs know more
than any bought dashcam. **How.** upstream's `openpilot/tools/clip/run.py` already renders the screen over the video. Save by itself on a
hard jolt, which the accelerometer shows; hard braking is in the logging branch already. **Risk.** Such a clip also shows your own mistakes
and that openpilot was on. It stays private until you send it. **Next.** One clip from upstream's demo drive.

### 33. "Show me every time a truck was beside me"

M · now · 16 GB of graphics memory is enough

**What and why.** Search your drives by words. It finds test material too: rain, tunnels, traffic cones. **How.** One picture per second
through [SigLIP 2](https://huggingface.co/google/siglip2-so400m-patch14-384) on the desktop, at night. **Risk.** Fun, but it helps only once
there are many hours. **Next.** After about 20 hours of drives.

## Experiments and tests

### 34. A simulated Sonata that brakes and steers like a real one

M · now · the most useful thing here for everybody else's work

**What and why.** Everything we claim off-car depends on the simulated car. Its delays are reasonable values, and its radar was too good
(idea 2). Public logs have 1,465 minutes from 40 cars like ours. **How.** Fit braking, acceleration and steering response to those logs,
check on cars left out, and use the result with its spread in `sonata_car.py` and `lead_scenarios.py`. **Risk.** Most public drives are
gentle; hard braking stays uncertain until the brake test. **Next.** Predict the speed of 20 logged stops and compare with what happened.

### 35. Drive without knowing which version

S · car

**What and why.** "It feels smoother" is easy to imagine. The 3X picks one of two settings per drive, hides which, and asks for a mark from
1 to 5 at the end. The logs show which it was. **How.** One more kind of preset in the logging branch. **Risk.** Only for comfort settings,
never for anything about safety, and any alert must say what is really on. **Next.** Two following distances or two curve speeds, ten
drives.

### 36. Every take-over becomes a test

M · needs drives · extends idea 8

**What and why.** The best test cases are the moments when you had to step in. **How.** Cut out the 20 seconds around each one, keep them in
a private set on the desktop, and run every new model and planner over them: would it have done better? **Risk.** Replay shows what a model
intends, not how it ends. **Next.** Your first ten take-overs.

### 37. Ask the big model

M · now

**What and why.** comma publishes a driving model of about 766 MB for its larger computer. It can't run on the 3X, but it can on the
desktop. Where it disagrees with the 3X's model about a stopped car or a stop, there is something worth watching. **How.** The lab's
`ort_model.py` can load models already; add a comparison to the drive report. **Risk.** The big model is wrong too; it points at moments, it
doesn't judge. **Next.** Both models over the lab's comma5k video; results stay private.

## Models

### 38. Training in a loop, with the route model

L · now · LAB.md names this as the next step; new here is the order

**What and why.** Our fine-tuning can't be driven, because the model never learned to recover from its own errors. comma's public [training
code](https://github.com/YassineYousfi/openpilot.distill/tree/master/rl) for its world model closes that loop. **How.** First, run it
unchanged with its own small model and see that it learns on this graphics card. Only then swap in the route model. **Risk.** High: days of
computing, and possibly nothing better than comma's next release. **Next.** The unchanged run, one night. If it doesn't improve its own
model, stop there.

### 39. Teach it the stops it misses

L · after 34, 36 and 38

**What and why.** A small training set of approaches to stopped cars and stop signs, weighted for what comma's reports show as weak.
**Risk.** A model that stops better may also stop for nothing. Measure both. **Next.** Nothing until 38 works. Idea 4 gets part of the
benefit for far less work.

## Reliability and upkeep

### 40. Three failed starts: standard settings

S · now, then 3X

**What and why.** `device.py` goes back when a new version fails its trial. As far as I can see, a bad *setting* outside such a trial isn't
covered: a wrong value can make a good version fail at every start. **How.** Count starts that don't reach the home screen; after three,
start with the fork's defaults, keep the old values aside, and say so. **Risk.** Low. **Next.** A test that puts nonsense in every setting,
one at a time.

### 41. Count the memory before adding anything

S · 3X

**What and why.** This device has 3.6 GB. Another fork's Sonata drive used 85 to 87% of it, and small video jobs were what pushed it up. We
have added map, routes, a web page, drive records and soon a router. **How.** Upstream's `openpilot/selfdrive/test/mem_usage.py` on a
replayed hour, with a budget per process, as a test. **Risk.** None. **Next.** Before idea 3 goes on the device.

### 42. Hold on to the current operating system

S · now · a rule more than a feature

**What and why.** A version that needs a newer system already waits for your yes. But comma's next one (AGNOS 21) is announced for the comma
four, and I found no 3X version. **How.** Don't offer the yes at all until that system is listed as tested on a 3X. **Risk.** Falling behind
on fixes; idea 7 keeps an eye on it. **Next.** Check what our updater does with an upstream merge that names a system the 3X can't get.

### 43. One page that says "all well"

S · now, then 3X · extends the phone page

**What and why.** Free space, last sync, temperature, version, last errors, GPS, radar points. When something is wrong, one button makes a
package for the agent. **Risk.** Private data in the package: list what is in it and leave out places and keys. **Next.** The list of ten
lines you would want to see.

## Moonshots

| | Idea | Why it might be great | Why it might not work | First cheap test |
|---|---|---|---|---|
| 44 | **Rehearse your commute.** Your own drives as the start of the world model's simulation, with changes: rain, a stopped car, another lane | Finds the failures of your roads before you do | It runs 7 to 10 times slower than real time and invents things after some seconds | Ten seconds from one of the lab's drives, with a stopped car put in |
| 45 | **Your roads in 3D.** Rebuild an intersection from several passes with [HUGSIM](https://github.com/hyzhou404/HUGSIM) and drive it in a closed loop | A real test of a turn (idea 5), again and again | One camera height, few passes, moving cars; about 61 GB of downloads | One of its ready-made scenes on the RTX 5070 Ti |
| 46 | **"Whiskers, take me home."** A wake word and a few commands, all on the device | Nothing to touch while driving | Road noise; the ready-made wake words are for non-commercial use only | An hour of recorded cabin sound: how often does it wake up by mistake? |
| 47 | **A second detector for signs and lights** on the 3X's unused signal processor | Independent of the driving model, for idea 4 | Tools for that chip are poor; the best-known detector has a license (AGPL) that would bind the fork | An open detector on the desktop over stops in the lab's video: does it see more than the driving model? |
| 48 | **A model that knows the Sonata.** The learned car of idea 34 inside the training loop of idea 38 | comma trains for all cars; this one would know its weak steering | Needs both to work first | None before those |

Effort is L for all. 44 to 47 can start now on the desktop; 48 needs drives.

## Not worth doing

- **Braking by radar alone.** 2.5 false objects a minute.
- **Copying other forks' "coast instead of brake" (dragonpilot) or automatic engaging (CarrotPilot).** They remove mild braking or the
  driver's decision.
- **"Conditional experimental mode".** It chose between two ways of driving that 1.0 no longer separates.
- **A language model on the 3X.** No memory or time for it. On the desktop it is fine.
- **Speed limits from the camera's sign message.** The Sonata's camera never sent one in 60 cars. Its fuel level message is always 0 as
  well.
- **Scraping Waze, gas prices or speed cameras.** Forbidden, unavailable for free, or too incomplete (1,521 cameras mapped in the whole US).
- **AlpaSim** (needs more than 24 GB of graphics memory), **NAVSIM and Bench2Drive** (made for other cars and sensors), **comma's controls
  challenge** (archived).
- **Centimeter GPS.** The chip can't compute it, and the windshield is in the way.
- **A road-edge check for lane changes, as in sunnypilot.** `lane_change.py` already has one.
- **More screen decoration** (rainbow road, music). It costs frame time and attention.
- **Being first on a new comma operating system with a 3X.**

## Overlap with work under way

| Already planned or being built | What this adds |
|---|---|
| AEB gateway | 1 has to come first (same radar); 11 is the way without hardware |
| Stronger Emergency Braking and its car test | 2 is about seeing earlier; 34 makes its simulation more honest |
| Dashcam and desktop sync | 8, 30, 32 and 33 start where the copy ends |
| Research modes, records and retention | 35 is one more mode; 19 uses the shadow logs |
| Engaged outline | 9 and 15 need a place in it; 29 checks its colors |
| Monitoring on for the first daily version, stealth later | 18 and 19 for the first; 21 argues against the second |
| Navigation | 3 changes the data behind it; 5, 12, 22, 23 use it |

## Where the numbers come from

Measured on 2026-12-23 on public drives (commaCarSegments: messages only, no video) and public services. **No road test, no measurement on
our car or 3X.**

- **What the Sonata sends:** 60 cars, of which 40 on our platform (`HYUNDAI_SONATA`) and 15 hybrids. The counts for signals are over all 60.
- **Radar objects:** 13 of the 40, 9 of the 15 hybrids. That somebody switched them on is a conclusion from identical part numbers, not
  something the logs say.
- **Distance to standing cars:** 84 minutes with a stop, 17 cars. In 19 of 50 stops the object already stood when the radar first tracked
  it; 8 of those were beyond 25 m. A small sample, and the tracking rule was strict, so real distances are probably longer.
- **False objects:** 96 in 37.7 minutes of ordinary driving, 22 cars, 88 km.
- **Steering:** two samples, 101 minutes of drives with corners, about 19 of them with openpilot steering. The radius in idea 5 is geometry
  without tire slip.
- **comma's model tests:** read from its published reports for one training stage of a 1.0 model. The model in our tree may do better or
  worse.
- **Time per frame on the 3X:** 30.8 ms for the stock model and 14.1 ms for monitoring, from [upstream's own
  test](https://github.com/commaai/openpilot/pull/39715). The route model's 43 ms is an estimate.
- **Map coverage:** share of OpenStreetMap road pieces, not miles, from [taginfo](https://taginfo.geofabrik.de/north-america:us). Router
  times and sizes: a desktop test with one state.
- **Memory on another fork:** one minute of one drive, in CarrotPilot's notes.
- **Licenses:** [Mapbox terms](https://www.mapbox.com/legal/tos), [HERE](https://www.here.com/en-gb/terms/here-platform-terms) (no systems
  that control a vehicle's speed, brakes or steering), [TomTom](https://developer.tomtom.com/terms-and-conditions) (no "Automotive Usage or
  Navigation Functionality"). Read, not reviewed by a lawyer.
