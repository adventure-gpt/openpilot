# Release manifest, 2026-12-29

What is in this version, how it was checked and what is open, as of 2026-12-30 01:10 UTC. **What is in the car now is `403163439`, not driven yet.** The drives before it: [the first](#the-first-drive-measured), three on `f4595ebf1`, and a short one on `fb8da624c`: 13 minutes, no swing, no alerts of a fault, no stop sign finished without the driver, more than 4 mph under the set speed for 15% of the time on a clear road, mostly for curves and stops.

- Green: done, and checked as far as it matters.
- Yellow: in use, but something can only be seen on the road, on the 3X or on a real iPhone.
- Red: not in this version, or not solved.

## In the car since 2026-12-30 01:07 UTC: `403163439`, not driven yet

`b6da0c259` plus `67efdc91f` of `whiskerspilot-longfix`, a fix for Calm Night Screen, and `8f86afd0b` of `whiskerspilot-radaraeb`. opendbc and panda are unchanged.

| | |
|---|---|
| CI | [Green on this commit](https://github.com/adventure-gpt/openpilot/actions/runs/52646747270): build, lint, all tests, process replay, upstream's tests, screens, four drives in simulation |
| Read back from the 3X | Every file of the repository and its submodules equals the commit, no errors in the log, settings kept, updates held |
| No stop at a tight bend where neither map nor camera has a sign | With the real driving model on the video of the five complete drives of 2026-12-28 and 29, both versions with the map, against the stops version that was in the car: 25 parts, 18 identical. One needless stop is gone (slowest 5.9 mph, driven at 10), none is new, no real stop is lost. The hardest braking at a real stop is at most 0.10 m/s² higher |
| Calm Night Screen | It never came on in the first night drive, because the car reports "lights off" in the dark. Now the camera decides then: calm for 59 % of that drive and never in a day drive, by calculation from the recordings |
| Ignore the Radar's Object Reports | New, **on in the car, and has to stay on**: the radar reports objects since 2026-12-30, and nobody has compared them with the camera yet |
| Are You There? | Off, set on the 3X on 2026-12-30; off by default from the next version on. Stop if Nobody Answers is off too, by default from home13 on |
| Way back | **None for now.** `device.py rollback` would bring `b6da0c259`, which can't ignore the radar's reports and would brake on them. The same goes for everything older and for the branch `whiskerspilot`. The tool refuses it in the next version |

**Red, not new: past the line at a stop sign that the map lacks.** At one real sign with a painted line the bumper stands 1.4 to 2 m past it. The version before does the same within 0.1 m.
**Red, not new: needless stops in parking lots,** at two places on these drives. **Red, not new: a car ahead that brakes hard** is hit in the simulator. A first
improvement exists, isn't in this version, and still hits in four of five scenes. **Be ready to brake.**

## In the car from 23:53 to 01:07 UTC: `b6da0c259`, never driven

`70238cbd3` plus the stops of `whiskerspilot-longfix` (`d4a739a84`), `whiskerspilot-notes`, `whiskerspilot-premortem`, and a fix for the map. The operator's decision: it stays, the needless stops below are fixed next.

| | |
|---|---|
| CI | [Green on this commit](https://github.com/adventure-gpt/openpilot/actions/runs/52638496997): build, lint, WhiskersPilot's tests. [Everything](https://github.com/adventure-gpt/openpilot/actions/runs/52637732191) (process replay, opendbc, upstream's tests, screens, three drives in simulation) and [WhiskersSim's suite](https://github.com/adventure-gpt/openpilot/actions/runs/52637736124) green on `ac2df08b4`, which lacks only the fix for the map |
| Read back from the 3X | Every file of the repository and its submodules equals the commit, no errors in the log, settings kept, updates held |
| Stop signs that the map doesn't have | With the real driving model on the video of 2026-12-29: before the line at all four signs of one drive, by 1.5 to 3.9 m. `70238cbd3` rolls through one of them, and stands past the line at another if the map has it 8 m too far. The hardest braking there is still 2.4 m/s² at 7 mph |
| Stop signs that the map has | If the map drops out for up to 4 s, or a car crosses in front, it stands before the line and stays, by calculation |
| Mapbox chosen as the map | One-way roads were no longer known then, for Keep Right Without Lines and lane changes to the left. Fixed. **Open:** without a signal, no map picture where it hasn't been loaded before |
| New defaults | Are You There? after 10 minutes (off again since 2026-12-30, the operator's choice, see above), Stop if Nobody Answers on (off since 2026-12-30). Holding the cancel button ends the route |
| Way back | `device.py rollback` brings `70238cbd3` |

**Red: a needless stop** at a tight bend without a sign, on video. Fixed in the version above.

## In the car from 18:43 to 23:53 UTC: `70238cbd3`

Stopping behind cars: brakes earlier and lets up at the end. [All 22 jobs green](https://github.com/adventure-gpt/openpilot/actions/runs/52582403839), and in the [simulator](https://github.com/adventure-gpt/openpilot/actions/runs/52582409021) no verdict changed; behind a standing truck at 45 mph it stops
5.0 instead of 1.0 m away. With the real model on 52 minutes of video the hardest braking behind four stopping cars went from 1.56 to 1.18 m/s² on average. **It still hits**, as the versions before: a car that
brakes with 3 m/s² from 1.6 s ahead (8 mph), one that brakes harder (23 mph) and a standing car at 55 mph (28 mph, was 32). Every file read back from the 3X equals the commit, the settings
are as they were, updates held. `device.py rollback` brings `fb8da624c`.

**Red: stop signs that the map doesn't have.** On 2026-12-29 the car rolled through two of them, at 3.7 and 3.5 mph, seen in the road video. The driving model slowed down by itself and drove on. This version does the same.
Those two are on the car's own map since 19:34 UTC. Others that are missing can still be rolled.

**Red: stop signs that the map does have,** found by reading and calculating on 2026-12-29, all in this version. A stop sign that the map only expects can be rolled at about 5 mph if a certain one is farther on; it
happened on a drive (`0000000c`, 1:10). If the map drops out for 2 to 3 s just before a sign that the driving model doesn't see, the car goes over the line at 13 to 23 mph, coming at 30. A car that crosses in front can
cancel the stop, and the car may drive off by itself. **Be ready to brake at every stop sign.** Fixes are being made on `whiskerspilot-longfix`.

**Red: braking for nothing.** The audit counts 13 times in 70 minutes with WhiskersPilot on, over the five drives of 2026-12-29: 1 in 5.4 minutes, the limit is 1 in 30. The first drive's 0 in 7.6 minutes, below, was too little to judge by.

**Red: turns of the route.** Nothing slows the car down for them. On 2026-12-29 it went on toward a right-angle turn at 33 mph until the driver braked.

**Red: narrow S-bends with a destination set.** On one drive of 2026-12-29 the car went over the center line there, by about 15 cm for 0.7 s, at 28 mph in a lane of about 2.9 m. Not solved, also in this
version: hands on the wheel. [LANE-GUARD.md](LANE-GUARD.md)

## In the car from 18:28 to 18:43 UTC: `fb8da624c`, all of it also in the version now

| | |
|---|---|
| Commit | `fb8da624c` of `whiskerspilot-release`, opendbc `6f7e87a9`: all finished branches, their new settings off (radaraeb, routetwin, visionstops, guardgap), and worldsim, visualqa, cloudshare |
| Read back from the 3X | Every file of the repository and its submodules equals the commit. Keep Right Without Lines on, updates held, the new settings off, every process runs, no alerts |
| Rolled stop sign on the map, fixed | One of the 12 stops on `f4595ebf1` rolled over the line at 4 mph. The gas pedal, pressed 765 m before, had waved the next mapped sign through at any distance, in every version since 2026-12-28. Now only the sign that the car slows down for, or one within 30 m |
| Keep Right with a destination, fixed | In `f4595ebf1` it could swing the car up to 2.1 m to the right with a destination set, in simulation only. Now it acts only with the usual driving model, and by the pavement's end |
| Keep Up Speed | Up to 0.7 instead of 0.4 m/s² where the car is much too slow |
| CI | [52578220864](https://github.com/adventure-gpt/openpilot/actions/runs/52578220864): 21 green, one red: two tests shared their settings. The test is corrected and [green](https://github.com/adventure-gpt/openpilot/actions/runs/52580946449) |
| Simulator | [52578226314](https://github.com/adventure-gpt/openpilot/actions/runs/52578226314): 29 scenes, all as with `f4595ebf1` |
| Way back | `device.py rollback` brings `f4595ebf1` |

## In the car from 16:18 to 18:28 UTC: `f4595ebf1`

Two drives with a destination are measured, 37 minutes and 13.8 miles: 10 of 12 stops complete without the driver's foot, one finished by foot, one rolled. Keep Right Without Lines steered for 5 s, without a swing. The driver
braked by foot six times at 30 to 53 mph. The control program took 19 to 25% of a core. No dropped frames.

The third drive, 34 minutes and 15.8 miles: four stops complete without the driver's foot, one finished by foot. Keep Right steered for 39 s, at most 0.18 m/s², without a swing; at least 0.40 m of room to the right.
Twice the car ahead slowed hard and WhiskersPilot asked for no braking yet when the driver braked, at 39 and at 51 mph; **not solved: calculated from the recording, `70238cbd3` brakes
just as late there.** The camera notices for 2 to 4 s too late that a car far ahead is slow. How fast the gap shrinks
doesn't settle it: on six drives it overstated the difference, and braking for it would have added about as many needless brakings as it caught real ones. Faster building up of the
braking didn't help either. The Sonata's own camera had both cars as slow 4.5 and 1.5 s before the driver braked (radard replayed with that setting on, off by default). **That setting stays off:** calculated over 106
minutes, needless requests of more than 0.6 m/s² went from 8 to 32. A more careful use of that camera, only as a second witness, is on
`whiskerspilot-longfix` and not merged: 10 needless instead of 8, tuned on the same drives. It would have asked for more than 0.6 m/s² 1.4 s before the driver's foot in the first case, and no earlier than the foot in the second. More than 4 mph under the
set speed for 19% of the time on a clear road, but that is mostly right: of 223 such seconds on this drive and the next, 185 were curves, stops, turns or already speeding up. About 3% of the clear road is left. The control program took 21 to 26% of a core, no process missing, no dropped frames.

| | |
|---|---|
| Commit | `f4595ebf1` of `whiskerspilot-release` = `146f568b5` + the stop sign fix (`whiskerspilot-longfix` `355640de1`) + Keep Right Without Lines (`whiskerspilot-latfix` `a1bd6427f`). opendbc `5e330d24` and panda as before. Later commits here only change notes |
| Read back from the 3X | Every file of the repository and its submodules equals the commit. No alerts, updates held, Keep Right Without Lines on |
| CI | [52556888062](https://github.com/adventure-gpt/openpilot/actions/runs/52556888062): all 21 jobs green, among them opendbc's safety tests, both process replays and nine simulated drives |
| Simulator | [52556902335](https://github.com/adventure-gpt/openpilot/actions/runs/52556902335): 29 scenes, 17 pass, 9 fail, 3 in doubt, as before the two fixes. Standing cars at 55 mph, hard braking ahead and people at the edge stay unsolved |
| Stop sign, calculated from the first drive | Stands 0.9 m further forward, 11.4 instead of 12.9 s, lets up less in between, complete and held. The traffic light is the same. [APPROACH.md](APPROACH.md) |
| Road without lines, calculated from the first drive | On its worst stretch 1.41 instead of 1.86 m to the right edge, over the middle 29 instead of 76% of the time. No steering in 2,736 s on roads with lines. [LANE-GUARD.md](LANE-GUARD.md) |
| **What gets worse** | It passes a person at the right edge of such a road with 0.84 instead of 1.29 m, one coming toward it with 0.86 instead of 1.51 m: the driving model doesn't react to them. The operator knows this and chose to have it on: the driver steers around people |
| Time on the 3X | The new steering code: 1.9 ms median, 4.8 ms at most, 20 times a second, measured parked. The whole program with it is not measured while driving yet |
| Way back | The switch in Settings, Whiskers, Driving for Keep Right Without Lines; `device.py rollback` brings `146f568b5` |

## The build of the first drive

| | |
|---|---|
| Commit | `146f568b5` of `whiskerspilot-release`, with opendbc `5e330d24`. Its driving code is that of `80384ce00` (`whiskerspilot`), which the tables below were made with: one comment differs |
| On the 3X | `80384ce00` since 06:38 UTC, `146f568b5` since 13:27 UTC. Both read back from the 3X: no changed files, healthy, updates held. The 3X follows `whiskerspilot-release` now |
| CI | [52460394457](https://github.com/adventure-gpt/openpilot/actions/runs/52460394457): build, lint, unit tests, opendbc with safety and mutation, process replay, 12 simulated drives green. Two jobs red, both explained below |
| Map file | New England's details file, with two stop signs added by hand that OpenStreetMap doesn't have. They are private and not in this repository. Every row of its table of signs and lights equals the checked copy |
| What came after it | `whiskerspilot-release` has WhiskersCloud's and the agents page's new versions, the audit, Dream Drive and these notes as well, and isn't on the 3X. Its driving code is the same but for a comment. [All tests, lint and the pictures are green](https://github.com/adventure-gpt/openpilot/actions/runs/52485823975) at `2ad8d1be8`; later commits only change notes |
| Mapbox | Set up on the 3X since 06:45 UTC: first for routes, search and traffic, with the free router behind it. While navigating, the position goes to Mapbox |
| Way back | `python openpilot/tools/whiskers/device.py rollback` brings `80384ce00` |
| First drive | The operator: the one stop at a traffic light was perfect. On roads without lane lines the car keeps too much to the middle and has trouble staying to the right. The one stop sign, at the end of such a road, is being looked at. Fixes: `whiskerspilot-latfix`, `whiskerspilot-longfix` |

The two red jobs:

- Screens: the web player's cameras weren't on the same time. A real fault of WhiskersCloud's page, fixed in cloudarchive `4fc23ac73`, which is live. The 442 pictures of the 3X's own
  screens have no layout problem.
- Upstream's unit tests: 2910 pass, one stops with an error in the test's own setup (`test_lane_guard.test_bad_input`, a numpy warning about infinity). Corrected after this commit:
  all of them pass in [52467203385](https://github.com/adventure-gpt/openpilot/actions/runs/52467203385).

## The first drive, measured

`0000000b--4a87ea77bf`, 2026-12-29, 21 minutes, 4.3 miles, no destination. The car had the speed for 7.6 minutes and the steering for a little longer. Measured from the full log with the audit's scripts; one drive is
little, and there was no car ahead in it.

| | Calculated before | This drive | |
|---|---|---|---|
| Clear road, more than 4 mph too slow (limit 1%) | 8.2% | 8.4% of 6.0 min | Red, as calculated |
| Braking for nothing (limit 1 in 30 min) | 1 in 91 min | 0 in 7.6 min. Two touches of half a second that weren't needed | Too short to say. All five drives: 13 in 70 min, red |
| Complete stops | 20 of 20 | 2 of 2: a traffic light, and a stop sign that the map only expected. Both held until the gas | Green, little data |
| How the stops feel | | The light: 23 mph to 0 in 8 s with one even press, "perfect". The sign: 20 mph to 0 in 14 s, brakes, lets up and brakes again | Yellow: the sign |
| Jerk, p99.9 (limit 1.5 m/s³) | 1.2 | 1.07 | Green |
| Over a line, hands off | 1 crossing in 26.8 min | 0 in 5.9 min | Green, little data |
| Road without lines | not calculated | 1.7 m to the right edge, up to 2.7 m; on marked road of the same width it is 1.3 m | Red: what the operator noticed |
| Driver's brake | unknown | 4 times while moving, each to turn off, which the car can't know without a destination | Fine |
| Driver's hand on the wheel without a signal | unknown | 15 times, most of them on the road without lines and in turns | Red |
| Gap to the car ahead | 1.8 s | no car ahead | Unknown |
| The 3X | | no picture dropped, model 33 ms, at most 64 °C, no program missing, no error of the driving code | Green |

## What drives differently

All on by default, each with a switch in Settings, Whiskers, Driving. With all of them off, 16 recorded cars drive exactly as upstream (process replay).

| Setting | State |
|---|---|
| Complete Stop, Then Wait for You | Yellow |
| Brake Earlier and Evenly | Yellow |
| Slow Down for Curves | Yellow. Some mild bends 4 to 11 mph slower than before |
| More Room Behind Cars | Yellow |
| Keep Up Speed | Yellow. **Needs the map file** |
| Fewer False Slowdowns | Yellow. Needs the map file |
| Ease Down to the Set Speed | Yellow |
| Stay Between the Lines | Yellow. Not in turns at junctions, and see the first limits below |

Two sessions measured the version before (`3e827024e`) against this one, each with its own method. **Both are calculations with recordings, not a drive.**

| | longfix: the driving model on the video, 25 miles | premium-audit: the recorded plans, 47.5 miles |
|---|---|---|
| Complete stops | 5 of 13, now 13 of 13 | 5 of 20, now 20 of 20. Too good: the recorded plans contain the driver's own braking. See the harder test below |
| Hardest braking | 4.0, now 1.9 m/s² | 3.2, now 2.3 m/s² |
| Braking for nothing | 7, now 4 | 2, now 1 |
| Clear road more than 4 mph too slow | 16.5 %, now **13.3 %** | 19.2 %, now 8.2 % |
| Clear road more than 7 mph too slow | 8.2 %, now 7.9 % | 7.7 %, now 2.0 % |
| More than 2.4 m/s² sideways (longfix: 2.5) | 34 s, now 16 s | 20 s, now 4 s |
| Hardest jerk (p99.9) | not measured | 3.0, now 1.8 m/s³ |
| Over a lane line, in 26.8 minutes of video | not measured | 7.6 s, now 1.0 s |
| Without the map file | not measured | 22 % too slow, 13 brakings for nothing: worse than before |

They don't agree on how much is still too slow. Both say that it isn't gone.

**The audit's verdict:** clearly better than the version before, no reason to go back, and not yet what is asked for. Still failing: speed on clear road (the target is 1 %), the stop sign
in the harder test, the map (certain and in time at 3 of 14 stop signs, with its guesses 12 of 14), one crossing of a yellow line, needless chimes for tight turns. Unproven: turns at
junctions, lane changes, and how often the driver has to step in.

**The harder test,** by premium-audit: the real driving model on small pictures, nothing of the driver's braking in it, exactly what is installed. 14 of 15 stops are complete, 4 of 15
with the version before. **The one that still rolls, at 6 mph, is a stop sign that the map only guesses at** (12 mph before).

Left out on purpose: longfix `1a2f90181` (hold the speed against light requests). With the driving model in the loop it braked later at all three stops whose sign was taken out of
the map, and made a roll of one complete stop.

## Known limits

- **At a stop sign or a light the car may not brake at all.** The map doesn't know every sign, and it never brakes for a light. The driver has to be ready at every one.
- **It doesn't brake for what stands or moves at the edge of the lane, and leaves too little room.** At every parked car, cyclist and person there, the driver has to steer and brake,
  early. 126 simulated runs with the real driving model on a drawn straight road, 30 to 50 mph; the room is between the car's side and theirs:

  | At the edge, reaching into the lane | Stay Between the Lines off | On, as in the car |
  |---|---|---|
  | Parked car, 0.7 to 1.2 m | 0.48 to 1.11 m | 0.05 to 0.49 m |
  | Cyclist, 0.3 to 0.8 m | 0.31 to 0.92 m | 0.09 to 0.55 m |
  | Person walking, 0.3 to 0.8 m | 0.10 to 0.72 m | 0.05 to 0.54 m |
  | Person walking, with oncoming cars | 0.16 to 0.64 m, 2 of 9 hit | 0.10 to 0.55 m, the same 2 hit |

  The hardest braking in all of them is 0.5 m/s²: the driving model hardly ever reports anybody ahead. Off isn't the way out: it leaves more room, but for a parked car it goes
  over the center line, by up to 0.61 m on an empty road and 0.42 m with oncoming cars, which it then passes with 0.45 m. With the setting on it stays in its lane, 1.24 m from them. Real people and cyclists may be seen better than drawn ones; nobody has shown that.
- **On narrow roads with parked cars, drive without WhiskersPilot.** Lane of 3.0 m (10 feet), a parked car 0.4 to 0.9 m inside it, oncoming cars, 108 simulated runs each:

  | | Hits the parked car | At 30, 40, 50 mph, of 36 each | Farthest over the center line |
  |---|---|---|---|
  | Stay Between the Lines on, as in the car | 45 of 108 | 5, 18, 22 | 0.17 m |
  | Off | 18 of 108, and one head-on collision | 1, 6, 11 | 0.74 m |

  Neither is right for these roads, and no rule that stays in the lane can be: beside a car 0.9 m inside it, 24 cm are left for both sides together. Off, the car also goes 1.61 m over the
  line in a sharp left curve of such a lane, where it stays inside with the setting on. Anywhere else the guard lets go within a quarter of a second when the driver steers. The setting is
  read when a drive begins; changing it on the way does nothing until the next one.
- **Make the first drives without a destination.** With one, another driving model steers, the route model, and in the simulator it does much worse at the edge of the lane. The version in the
  car, lanes of 3.2 and 3.4 m, oncoming cars, 30 to 50 mph:

  | | Without a destination | With one |
  |---|---|---|
  | Hits the parked car | 6 of 54 | 25 of 54 |
  | Hits the cyclist | 7 of 36 | 17 of 36 |

  These are drawn roads, where the route model also weaves more than it did on the one real drive with a destination, so take them as a comparison. But 6 and 7 hits in lanes of ordinary
  width say the same as above: at everything that reaches into the lane, the driver has to steer and brake, early.
- **On a fast road, brake early for anything that stands in the lane.** The driving model reports a standing car ahead, but takes it for one that drives: a drawn one at 55 mph from 120 m, and
  with the pictures of two real approaches played at double speed, about 50 mph, it is reported only from 50 to 60 m. From 60 m at 55 mph even perfect braking takes 5 m/s². At 24 to
  27 mph, as really driven, its speed was right.
- In the simulator (`whiskerspilot-worldsim`) both versions still hit a stopped car at 55 mph (at 32 mph now, 34 before), a car ahead that brakes to a stop (8, 13) and one that brakes
  hard (23, 25). A person who crosses the road is never seen. Four of 24 scenes that the version before fails pass now.
- At stop signs that the map doesn't know, the car depends on the driving model alone: in the calculation it crossed the line at 9 and 12 mph at two of three.
- A stop sign that the map only guesses at can still be rolled through, see the harder test.
- Learn Stop Signs, on by default, can take a traffic light that the map doesn't have for a stop sign, and then the car brakes there at green too, until the driver presses the gas. It
  takes a crossing where the map expects a sign and two stops there with no car ahead. Less likely with every branch merged: one pass without a stop outweighs four with one, the gas pedal
  corrects it, and the car's own stops don't confirm it. Certain only with the camera looking for lights.
- The 3X's GPS position is about 0.6 s old when it arrives. Corrected in the car since `f4595ebf1`; not tried on a drive with a destination.
- Right turns at junctions: Stay Between the Lines doesn't act there.
- A stopped car that appears 65 m ahead at 45 mph is still hit in the simulator.
- The start screen's bright button with a destination set is End Route: one tap ends the route.
- The warning for tight turns still chimes often: 13 times in 23 minutes on one drive that already ran with the limit of 135°.
- openpilot's own gas and brake switch off the car's emergency braking ([AEB.md](AEB.md)).
- One place in the recordings is still 13 cm over the yellow line for 0.9 s.
- On the 3X under full load, 51 of 577 frames of the screen took more than 55 ms, 67 at most. The driving model kept its time: 44.9 ms, none missed.

## Every branch

| Branch | State | Commit | Evidence, and what is missing |
|---|---|---|---|
| longfix | Yellow | `36e4a99ca` | In the car. The stop sign fix isn't driven. Next: too slow after a stop and at 20 mph, needless brakings, the stops that aren't complete |
| latfix | Yellow | `23c99885e` | In the car, Keep Right Without Lines on. Not driven. Tight curves without lines are still 46% over the middle, and people at the edge get less room |
| maps | Yellow | `919924a32` | In the car. New Hampshire, Maine, Connecticut and Rhode Island have no official lists of stop signs |
| startscreen | Yellow | `fbdce1b08` | In the car. Nobody has looked at it on the 3X itself |
| chimes | Yellow | `a93109f07` | In the car. Nobody has heard Soft from the 3X's speaker |
| pipeline, with the agents page | Yellow | `877c8ca49` | Merged. Runs on the PC. Not tried on a real iPhone |
| cloudarchive, with cloudaaa | Yellow | `3f79d6bd4` | Final and live, answers, nothing without a sign-in. CI and Safari on a Mac green. Merged after the build for the car. Not tried on a real iPhone |
| cloudshare | Yellow | `233bad938` | Final, merged after the build for the car. [Tests and pictures](https://github.com/adventure-gpt/openpilot/actions/runs/52469039476) on the merge before the last change, [Chrome](https://github.com/adventure-gpt/openpilot/actions/runs/52470718337), [Safari on a Mac and a simulated iPhone](https://github.com/adventure-gpt/openpilot/actions/runs/52470714782) on this one (that run is red for two jobs that GitHub cancelled). What a stranger with a link can reach was read by a second session. Live since 2026-12-29 07:35 UTC, version before `3f79d6bd4` (`cloud_deploy.py rollback`). Checked after it: the server's 62 files equal the commit; from the public internet nothing but the sign-in page answers without a sign-in, and a wrong link and an ended one get 404. A second session walked through it with real drives. After an update the app shows its old version once more, without saying so. Not tried on a real iPhone; the editor's silent start there is a precaution, not a proven repair |
| cloudbrand | Yellow | `4ba5d4ab6` | Final, merged and deployed with cloudshare. The app has to be added to the Home Screen again |
| cloudshare, video formats | Yellow | `f157c40a9` | **Live**, all 62 files on the server equal the commit, nothing private open from outside. Way back: `b979be90a`. Not tried on a real iPhone |
| cloudshare, the next version | Yellow | `2ad8d1be8` | Live from 14:16 UTC until the row above, all 62 files on the server equal the commit, checked again from the internet. Way back: `233bad938`. Says when there is a new version, fits a phone held sideways, and the header's icon no longer lies on the name on an iPad. All tests, [Chrome](https://github.com/adventure-gpt/openpilot/actions/runs/52485827250), [Safari on a Mac and a simulated iPhone](https://github.com/adventure-gpt/openpilot/actions/runs/52485830621) passed. Not tried on a real iPhone |
| routetwin | Yellow | `102bc16cd` | Merged, off by default. Learns the roads that are driven. Needs repeat drives. Stop Where You Always Stop can brake at green at a light that the map doesn't have, unless the camera looks for lights; its text says so |
| radaraeb | Yellow | `38e019929` | Merged with opendbc `6f7e87a9`, off by default. Nothing in `opendbc/safety` differs. Never tried on a car. Keeping the car's own emergency braking takes hardware ([AEB.md](AEB.md)) |
| visionstops | Yellow | `59aca51da` | Merged, off by default. Where only the camera knows the stop, it is in time up to about 35 mph; without a map 7 short needless brakings instead of 2. So All stays off. Its computing time on the 3X isn't measured |
| dreamdrive | Green | `fea2ae373` | Final, merged after the build for the car. A tool for the PC that scores drives and replays fixes on recorded roads; nothing in the car, installs nothing by itself. Its replay of 15.4 minutes of real drives, this build against the one before: mixed. All 3 stops with too little braking are gone, over a line 0.69% of the time instead of 2.84%, fast curves at 2.85 m/s² sideways instead of 3.42. The same: too slow at 3 clear places. Worse: steering changes faster, 0.77 m/s³ instead of 0.69 |
| agentsaccess | Yellow | `5f6413cd4` | Final, merged after the build for the car, in use on the PC: also on a phone held sideways, answers in 0.04 s, nothing without a sign-in over the public address either, only port 8443 is public. Not tried on a real iPhone or on cellular |
| premium-audit | Green | `f6d114869` | [The report](audit/2026-12-29-PREMIUM-AUDIT.md) and its measuring scripts |
| guardgap | Yellow | `7baec6e3c` | Merged behind a setting of its own, More Room Around Parked Cars, off by default. With it off the lane guard is the one that was driven. In the simulator, lanes of 3.2 and 3.4 m: 0 of 54 parked cars and 0 of 36 cyclists hit, instead of 6 and 7. With a destination 18 and 12, instead of 25 and 17 |
| worldsim | Green | `8a0083420` | Merged. WhiskersSim, a tool for the PC and GitHub |
| visualqa | Green | `a666bcd99` | Merged. Scripts and a report about the dashboards |

The PC crashed at 06:14 UTC because a memory page came back damaged, which nobody has traced yet. Nothing for the car was built there: all 4,002 files of the software on the 3X were
read again after it and equal their commits, and its map file is intact.

The PC's archive disk: 870 files, all with the right checksum. The originals of the longest drive (about 16.7 GB) are only on the 3X; they are copied when it is parked at home.

## What is next

1. The recording of the first drive against the calculation above, and the fixes for what the operator noticed. They come before everything below.
2. Making room for parked cars, cyclists and people, and slowing down for them, without giving up what keeps the car in its lane. The room is solved in part, see guardgap above; slowing down is open.
3. The GPS position's age in the map code, with a check of navigation, which uses the same function.
4. Done: radaraeb, routetwin, visionstops, guardgap, worldsim and visualqa are merged, each off by default. Not merged on purpose: `whiskerspilot-panda-options`, whose steering after
   braking the operator holds until ten ordinary drives.
5. Then Follow Cars with the Car's Own Camera as the first setting to try: no hardware, and with an ideal second sensor that sees 40 m far, both crashes behind a braking car are gone in
   the simulator. First the new recording has to show how reliable that camera is.
6. The start screen: Show Map as the bright button instead of End Route.
7. The agents page: a job that never started looks like a chat, offers a Try Again that can't help, and can count under Needs you. After the PC was busy, an open chat says so for too long.
