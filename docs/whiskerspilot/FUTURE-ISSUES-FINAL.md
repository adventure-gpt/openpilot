# Future issues, final list

2026-12-30, 19:00 UTC, by whiskers-premortem. Replaces FUTURE-ISSUES.md of 2026-12-29, whose numbers (P1, N2, ...) are kept. Nothing was installed for this list, and the 3X wasn't touched.

**Versions.** In the car: **30066b547**, since 17:50 UTC today. Next: **c5e3b8e07**, all tests green, or **1f730963f**, the same with better place search, whose tests were still running at 18:56 UTC. Neither is installed.

**How sure**
- **Driven**: seen in a recording of the car.
- **Run**: I ran it today on the car's code, with a simple made-up car and driving model. No road, no video.
- **Read**: seen in the code today.
- **Team**: from the other sessions' notes and tests. I didn't repeat it.
- **Not rechecked**: found on 2026-12-29, not looked at again today.

## The short version

1. **With a destination set, the sign camera is no help.** In the car now it can cause a red "TAKE CONTROL IMMEDIATELY". The next version stops that by not looking at all while the route model drives. Red lights, and stop signs that the map lacks, are then left to the driving model and Bryan.
2. **A standing car on a 55 mph road is not solved** in any version. Bryan has to brake.
3. **Going back to cf31f867f with Faster GPS Start on can cost the GPS for whole drives.** `apply.sh safe` turns that setting on.
4. **Today's full recordings are still only on the 3X**, apart from a few minutes.
5. Much is better: the first long highway drives went well, and most of the stop sign and navigation faults of 2026-12-29 are mended in the car.

## What Bryan should expect on the next drives

| When | What happens | What to do |
|---|---|---|
| A destination is set, version in the car | "Driving Model Lagging", at worst a red alert for about a second | Take the wheel. To avoid it: Driving Model on Standard, while parked |
| A destination is set, next version | "No Sign Camera with the Route Model" once | Brake for red lights and stop signs himself |
| He ends the route while WhiskersPilot is on | The route model keeps driving, and the camera stays off, until he disengages once | Disengage and engage again |
| No GPS | After 45 s of driving: "No GPS / No stop signs or limits from the map: brake yourself". After losing it for 150 s: "GPS Lost" | Brake for every sign. Steering and following go on |
| A stop on the way, under 90 minutes | The route comes back by itself, without a message | Hold cancel if he doesn't want it |
| Standing or suddenly braking traffic on a fast road | It may brake too late | Brake himself |
| Snow on the road, or the lines hidden | It may stop past the line and drift to the left. No warning | Drive by hand |
| Setting off behind a car | Slow | Tap the gas |

## Needs Bryan

| # | What | Why |
|---|---|---|
| B1 | **Driving Model: Auto or Standard with a destination?** (N2) He chose Auto today, before the red alert | In simulation the route model hit a parked car in 25 of 54 runs, the usual one in 6 (my runs of 2026-12-29). With it there is no sign camera. In 55 recorded route maneuvers it made one real turn alone (team). **My advice: Standard.** Map, directions and stop signs from the map stay |
| B2 | **Memory test of the PC** at the next restart: Windows key, `mdsched.exe`, Enter | A damaged memory page on 2026-12-29 was never explained. Windows has no test result, and the PC hasn't restarted since 2026-12-29 01:14 |
| B3 | **Tailscale: turn off key expiry** for the 3X, the cloud server and the PC, on its admin page, about 2 minutes (C2) | All three end on 2027-06-22 at about 06:00 UTC, checked again today. Cloud, uploads and remote access stop together. The PC can't do it by itself: tried, refused |
| B4 | **Slow Down for Your Turns: on or off?** | The notes disagree. BRYAN-REQUESTS.md says off, his choice. `apply.sh drive` turns it on, and a check at 12:45 ET found the 3X like that script. With it off, N1 and L2 below are back |
| B5 | **Stop if Nobody Answers: try it in an empty lot** | On by default, never tried in a car. Are You There? is off, his choice: if he falls asleep on a straight road, nothing asks him |
| B6 | **The car's own emergency braking** (S2) | Off whenever WhiskersPilot has the gas and brake, also when somebody drives by hand. The driving screen says so before each drive, and Settings too. To keep it on takes hardware at the radar, see AEB.md. Anybody who borrows the car has to know |

## Today's topics

| # | Issue | Status | Evidence | What is left |
|---|---|---|---|---|
| T1 | **Sign camera beside the route model** makes the driving model lose pictures: four "Lagging" and one red alert on drive 0x20, engaged, standing at a light | **In the car. Mended in the next version** (859326397) | Driven. Route model 46 ms of 50, usual one 34. CI 52810649609 green (team). Mend read by me | The mend is to stop looking. Never tried in the car |
| T2 | **No red lights and no unmapped signs with a destination.** This is what T1's mend costs | **Open, by design** | Read. In 186 recorded minutes the map lacked 11 of 32 real stop signs (team) | B1. A faster route model or smaller sign network would solve it |
| T3 | **Ending the route changes nothing until he disengages** | **Open** | Read: `ModelSelector.update` only switches while not engaged, and 15 s after the route's end at the earliest. On 0x20 it switched as soon as his pedal had ended it (team) | Say it once on the screen: "Route model until you disengage" |
| T4 | "The switch between models caused the red alert" | **Not so** | Pipeline compared the logs: the alert came 54 s before the switch, which lost 0.1 % of pictures at most | Nothing |
| T5 | The route model takes 46 ms; from 48 ms for 3 s on it is given up for the drive | **Open, small margin** | Read, and 0x20 | Heat could use it up. Not measured. Look at a long warm drive |
| T6 | **Faster GPS Start blocked the modem:** no GPS on 0x18, 0x19 and all 45 minutes of 0x1a | **Fixed in the car** | Driven: position after 1 s on 0x20. Upload tried on the real modem, parked (team) | T7 |
| T7 | **Going back to cf31f867f brings T6 back** if the setting is on. This morning's leftover file, which prevented it at noon, is deleted by the version in the car | **Open trap** | Read: `apply.sh` sets it on for `drive` and `safe`; cf31f867f has the old upload. What the modem would do now wasn't tried | Turn Faster GPS Start off before going back, or let `apply.sh` do it for versions without the mend |
| T8 | **Faster GPS Start is on but does nothing yet:** the modem doesn't use the orbit data | **Mended later:** d3442c577, tests green, not in the next version | Tried by hand on the real modem: it only takes the "xtra3" files (team) | The whole of it on the 3X, and whether the data survives a start. Little to gain: 1 to 34 s to a position without it in 23 of 24 drives |
| T9 | A drive without GPS has no route, no stop signs, bends or limits from the map | **Message in the car.** The limit itself stays | Read. 0x1a was driven like that, without the message | The message hasn't been seen on a drive |
| T10 | After 10 s or more without GPS on a route it could brake for signs already passed, up to 2.5 m/s² | **Fixed in the car** | Simulated by pipeline, never seen on a drive | A tunnel with a route |
| T11 | One lost picture gave a red "Communication Issue" (0x1a, 1.7 s, standing) | **Fixed in the car** | Team: 5 of 5 replays before, none now | Why the picture was lost is unknown |
| T12 | The destination was gone after a stop | **Fixed in the car:** Continue Your Trip After a Stop | Read. Tests green (team) | Not seen on a drive. It says nothing when the route comes back, and on Auto that also turns the sign camera off |
| T13 | Search for a business failed with a weak signal | **Next version**, with a data file | Team: 0.0 to 0.3 s without a network, on the laptop | Not tried on the 3X. New England only, no opening hours; some stores are missing from the map |
| T14 | **Search needs the matching file.** The PC now holds the file for 1f730963f, not the one for c5e3b8e07 | **Watch at the install** | File checked today: e24111a8... With only one of the two new, some kinds of search fall back to names (team) | Install 1f730963f once green. If c5e3b8e07 goes in, expect weaker kind searches |
| T15 | Wi-Fi with a sign-in page took the internet away | **Next version:** falls back to cellular | Team: tested with Linux's real routes | No real sign-in page tried. It can't sign in. **The 3X needs one restart after the install**, or the old network process stays |
| T16 | "Too cautious" behind a slowing car: it brakes early, and in two goes | **Open** | Driven: 0x1a, and 0x1f at 26:03, where he pressed the gas | longfix's 2fd4dd0bb is withdrawn: 2 hits of 12 instead of 1 when a car slows gently, then brakes hard. 0afd09e11 is being tested, its CI failed |

## Open: driving

| # | Issue | Evidence | Next step |
|---|---|---|---|
| D3 | **Standing car on a 55 mph road:** 9 of 30 simulated approaches hit it, 3 more pass it over the left line. The end of a queue at 65 mph is hit or nearly hit in 2 of 3. All 16 from 45 mph stop | Team, drawn pictures. On real drives the camera also takes such cars for moving when closing in fast, but there are only 2 cases | Every new version through the same 32 approaches |
| D4 | A car ahead brakes very hard after a gentle start: 1 of 12 hit | Team | As D3 |
| P5 | **Slippery road:** with the usual stopping strength (1.9) it goes 9 to 13 m past the line, at 12 to 14 mph, when the tires give 1.5 m/s²; with 2.0 it stops before it | **Run.** Below 1 °C, and with wipers on below 3 °C, the car takes a gentler stop, and that held down to 1.3. So the gap is slush or ice in milder weather, or after it has just braked well on a dry part | Gentle in winter. Firm goes over the line even at 2.0 |
| P5b | Covered road: drifts 0.3 to 0.8 m left, toward oncoming traffic; no warning | Team, simulated | Drive by hand. A warning when the lines are gone |
| P6 | He stops at a sign by foot and switches on: it rolls 3 to 10 m, stops again and wants the gas | **Run**, 5 of 6 cases | A stop by foot within 12 m of the sign counts as done |
| P7 | The reason to stop is gone, but it keeps braking for 3 to 3.5 s, down to 4 mph | **Run** | Let go once the plan stays above 3 m/s for 1 s |
| P1b | A sign that the map only expects is rolled at 5 to 7 mph when the model rolls faster | **Run**, 25 to 35 mph | Foot ready at every sign |
| D5 | Unmapped sign behind leaves in a bend: believed 16 m before it | Team, drive 0e | audit's proposal, 5 to 7 m to win |
| D6 | Starts late behind a car; he pressed the gas at 11 of 13 stands | Driven | longfix-start2 6ecd4c19b, simulated only, not in the next version |
| D7 | Stays standing after hard braking behind a car that creeps on: 4 of 8 runs | Team | Tap the gas |
| D8 | Parked cars, people and cyclists at the edge are passed with little room: people 0.2 to 0.6 m | Team | Steer around them |
| D9 | Left turns: it doesn't wait for oncoming traffic. Tight corners can exceed the steering (L3). Exits by itself are unproven | Read; L3 not rechecked | Turn by hand |
| L4 | "Take Control" in ordinary bends | Not rechecked. Slowing before tight bends and an alert only when really needed are in the car since | Count on the next drives |
| L5 | Learned steering is restored without asking whether the steering limit changed | Read: the key still lacks the limit. The effect wasn't measured | Put the limit in the key |
| L6 | Stay Between the Lines asks for more at the steering's limit | Not rechecked | Replay 0e at 743 s |
| D1 | Braking for nothing: once in 5.4 min on drives b to f. Several causes are mended since | Highway today: he braked 4 times and pressed the gas 5 times in 73 engaged minutes, never over 2 m/s² (team). **Near home it hasn't been counted again** | Count on the next town drive |

## Open: navigation, map and screens

| # | Issue | Evidence | Next step |
|---|---|---|---|
| N6 | Stop signs added by hand are lost with the next map file | Notes: it still takes a separate script | Keep them in a file of their own. The places file doesn't touch them |
| N7 | A missing or old file with signs and limits isn't reported; Health only checks the map picture | Read | A row "Signs and limits" with its date |
| N8 | Too many settings: 95 in the list | Counted in the car's version. It was 78 switches on 2026-12-29, perhaps not counted the same way | About 10 visible, the rest under Advanced |
| N9 | Tight turn chime comes too often: 26, now 19 on the same drives | Team, in the car | Silent where he has made the turn before |
| N10 | **Exact position and destination are written to the log at every route** | Read: `navd.py:257` | Log the distance only. Matters when a log is shared |
| N11 | Speed limits: 12 of 41 real signs aren't in the map, 5 are off by 5 mph | Team | Read the signs from his own drives |
| N12 | Limit sign jumps to another road's limit after a turn he skips; "Steer Left..." right after a lane change; the picture may fade in and out at dawn; routes over some 500 miles stop navigation | Team. Mended in 3396c2557, **in neither the car nor the next version** | Take it into the version after |
| N13 | A setting written milliseconds after another can be lost | Team. Mended on the pipeline branch only | No hurry |

## Open: installing and the 3X

| # | Issue | Evidence | Next step |
|---|---|---|---|
| O2 | An older version can still be put over a newer one. `--ref` is required, but the order isn't checked | Read | Refuse an older commit unless asked |
| O3 | A held update that lies ready is installed at the next start | Read: the start script doesn't ask for the hold. Whether one lies ready wasn't checked | Ask there too |
| O4 | Going back can lose newer settings | `rollback --settings` exists; the rest not rechecked | Save settings before each swap |
| O5 | Starting the car during an install leaves the build running | Not rechecked | Install only while parked for long |
| O6 | Only one version to go back to, and only with the PC | Not rechecked. See T7 | A "last good" version on the 3X |
| O7 | If the phone page or the storage cleaner crashes, WhiskersPilot can't be engaged | Read: neither is in the list of what isn't needed. Never seen | Add the phone page to it |
| O8 | No screen says that updates are held | Read | One line on the Software page |
| O9 | Nothing on the PC checks against upstream every night. We are 6 commits behind | No such Windows task by name; counted today | Sync weekly while it is cheap |

## Open: recordings and cloud

| # | Issue | Evidence | Next step |
|---|---|---|---|
| A4 | **Today's drives aren't safe yet.** On D: 0x1a has 1 of 45 full logs, 0x1f 8 of 28, 0x1d none, and no road video of any | Counted at 18:56 UTC. The copy only runs while the car is parked and online. The 3X holds about 350 minutes (team), so there is time | Leave it parked on Wi-Fi tonight, and count again tomorrow |
| A3 | D: will be full after about 110 more hours of driving: some 3 months at 75 minutes a day, 5 weeks at days like today | Calculated: 1,649 GB free, 257 MB a minute. Then new full videos aren't copied; 60 GB stay for logs. Nothing is deleted unless somebody says `make-room` | Decide in January what may go. **D: is never wiped**; a file `DO-NOT-WIPE.txt` on it would tell others, there is none |
| C6 | Restoring the cloud after losing the server exists, but was never done for real | Team | Try it once on an empty server |

## Fixed, in the car

| # | What | Evidence |
|---|---|---|
| P1, P2 | Rolled a sign because of one farther on; a crossing car cancelled the stop | **Run**: stands 1.2 to 1.8 m before the line; held in all 30 cases |
| P3 | A gap in the map dropped the sign | **Run**: gaps up to 4 s, 30 and 40 mph, stops 2.6 m before the line |
| P4 | Stopping Firm stood past the line | **Run**: before the line in most cases. With weak or slow brakes from 25 mph up to 2 m past it. Even, the default, is before it in all |
| P8 | Took a dry road for slippery | Read: limit is 0.6, the most seen dry was 0.52 |
| N1, L2 | No slowing for route turns; the signal before a turn started a lane change | Read. **Only with Slow Down for Your Turns on**, see B4. Not proven on a drive |
| L1 | No warning in tight corners below 22 mph | Read: alert after 0.6 s |
| N3, N4, N5 | Late directions, route lost on a dead connection, wrong town in search | N3 and N4 team, tests green; N5 read on 2026-12-29 |
| O1 | An install could stop openpilot while driving | My stand-ins on 2026-12-29, and the fix read |
| D10 | Braking for an exit ramp's stop sign on the highway, and for bends only drawn on the map | Team. Commits are in the car's version |
| D11 | Sign camera braked for a red hand, a side street's sign and tail lights | Team. 18 highway minutes on 0x20 without one wrong braking |
| S1, S2 | Stop if Nobody Answers on; messages that emergency braking is off | Read. Never used on the road |

## Fixed, on the PC and in the cloud

| # | What | Evidence |
|---|---|---|
| A1 | Full recordings weren't copied by themselves | The Windows task runs. The long drive of 2026-12-29 is complete, 71 of 71 |
| A2 | D: was to be wiped | Decided: it is the archive |
| C1, C4 | The cloud gave up whole drives for a large video; kept drives blocked the copy | Read (C1), team (C4). Live since 2026-12-30 |
| C3 | A shared video began at home | Read: now at a mark or in the middle. Check start and end before sending |
| C5 | No way to restore the cloud | `restore-state` exists, see C6 |

## Before and after the next install

1. Parked, at home, battery fine. Never while driving.
2. 1f730963f if its tests are green, with the places file. Then restart the 3X once.
3. Check: GPS position, a search with the network off, and `ip route` with the Wi-Fi at 600.
4. First drive with a destination: the camera message comes once, no "Lagging", and after ending the route and disengaging, the camera looks again. **Test the settings he really uses together:** the red alert came from two features that had each been tested alone.
5. To go back: Faster GPS Start off first.

**Never install:** 4be11e974, 2ebe4dc79, 0898c7a81, 2fd4dd0bb and 65840b73f (cars ahead), 549634a32 and 477c04893 (sign camera), 11795feb3 (unfinished GPS change).

## Not checked by anybody, as far as I found

Construction zones, heat in summer, a restart of the 3X while driving, maps outside New England, road memory after a year, a real tunnel with a route.

My scripts and today's results: `whiskers-lab\release\premortem\final`. They need this PC's folders.
