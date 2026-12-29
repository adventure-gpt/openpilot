# Release manifest, 2026-12-29

What is in this version, how it was checked and what is open, as of 06:50 UTC. **Nothing in it has been driven yet.**

- Green: done, and checked as far as it matters.
- Yellow: in use, but something can only be seen on the road, on the 3X or on a real iPhone.
- Red: not in this version, or not solved.

## The build in the car

| | |
|---|---|
| Commit | `80384ce00415735b8e01607e07a41b4e260b8b8b`, on `whiskerspilot` and `whiskerspilot-release`; opendbc `5e330d24` |
| On the 3X | Since 06:38 UTC, installed by the longfix session. Read back from the 3X by a second session: this commit, no changed files, healthy, updates held |
| CI | [52460394457](https://github.com/adventure-gpt/openpilot/actions/runs/52460394457): build, lint, unit tests, opendbc with safety and mutation, process replay, 12 simulated drives green. Two jobs red, both explained below |
| Map file | New England's details file, with two stop signs added by hand that OpenStreetMap doesn't have. They are private and not in this repository. Every row of its table of signs and lights equals the checked copy |
| Mapbox | Set up on the 3X since 06:45 UTC: first for routes, search and traffic, with the free router behind it. While navigating, the position goes to Mapbox |
| Way back | `python openpilot/tools/whiskers/device.py rollback` brings `3e827024e`, the version before |

The two red jobs:

- Screens: the web player's cameras weren't on the same time. A real fault of WhiskersCloud's page, fixed in cloudarchive `4fc23ac73`, which is live. The 442 pictures of the 3X's own
  screens have no layout problem.
- Upstream's unit tests: 2910 pass, one stops with an error in the test's own setup (`test_lane_guard.test_bad_input`, a numpy warning about infinity). Corrected after this commit:
  all of them pass in [52467203385](https://github.com/adventure-gpt/openpilot/actions/runs/52467203385).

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
| Stay Between the Lines | Yellow. Not in turns at junctions |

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
- At stop signs that the map doesn't know, the car depends on the driving model alone: in the calculation it crossed the line at 9 and 12 mph at two of three.
- A stop sign that the map only guesses at can still be rolled through, see the harder test.
- Mapped stops come 2 to 4 m late, because the 3X's GPS position is about 0.6 s old when it arrives. First item for the next version.
- Right turns at junctions: Stay Between the Lines doesn't act there.
- A stopped car that appears 65 m ahead at 45 mph is still hit in the simulator.
- The warning for tight turns still chimes often: 13 times in 23 minutes on one drive that already ran with the limit of 135°.
- openpilot's own gas and brake switch off the car's emergency braking ([AEB.md](AEB.md)).
- One place in the recordings is still 13 cm over the yellow line for 0.9 s.
- On the 3X under full load, 51 of 577 frames of the screen took more than 55 ms, 67 at most. The driving model kept its time: 44.9 ms, none missed.

## Every branch

| Branch | State | Commit | Evidence, and what is missing |
|---|---|---|---|
| longfix | Yellow | `2a6ba1f5d` | In the car (`a04249771`; after it only guides and comments). Not driven |
| latfix | Yellow | `ff8efd7aa` | In the car. Not driven; junctions unproven |
| maps | Yellow | `919924a32` | In the car. New Hampshire, Maine, Connecticut and Rhode Island have no official lists of stop signs |
| startscreen | Yellow | `fbdce1b08` | In the car. Nobody has looked at it on the 3X itself |
| chimes | Yellow | `a93109f07` | In the car. Nobody has heard Soft from the 3X's speaker |
| pipeline, with the agents page | Yellow | `877c8ca49` | Merged. Runs on the PC. Not tried on a real iPhone |
| cloudarchive, with cloudaaa | Yellow | `3f79d6bd4` | Final and live, answers, nothing without a sign-in. CI and Safari on a Mac green. Merged after the build for the car. Not tried on a real iPhone |
| cloudshare | Yellow | `ecd5407b6` | Final and merged after the build for the car. Tests, and the walk in Chrome, green ([1](https://github.com/adventure-gpt/openpilot/actions/runs/52467527481), [2](https://github.com/adventure-gpt/openpilot/actions/runs/52467524795)); links play in Safari on a Mac. What a stranger with a link can reach was read by a second session. **Not live yet.** Not tried on a real iPhone, nor with a real drive |
| cloudbrand | Yellow | `4ba5d4ab6` | Final and merged with it. Tests and the walk in Chrome green ([1](https://github.com/adventure-gpt/openpilot/actions/runs/52467125141), [2](https://github.com/adventure-gpt/openpilot/actions/runs/52467121997)). **Not live yet.** The app has to be added to the Home Screen again |
| routetwin | Red | `102bc16cd` | Final, off by default. Six files conflict with longfix; never built together with it |
| radaraeb | Red | `e180ad5ba` | Not final. Off by default. Never tried on a car |
| visionstops | Red | `a231baaae` | Not final. Off by default |
| dreamdrive | Red | `22aaaa2f1` | Not final |
| agentsaccess | Yellow | `e86a965dd` | Final, merged after the build for the car, and in use on the PC: answers in 0.04 s, nothing without a sign-in, only port 8443 is public. **On a phone held sideways a chat shows no messages**; being fixed. Not tried on a real iPhone or on cellular |
| worldsim, premium-audit, visualqa | Red | | Tools for the PC, still being worked on. Nothing for the car |

The PC's archive disk: 870 files, all with the right checksum. The originals of the longest drive (about 16.7 GB) are only on the 3X; they are copied when it is parked at home.

## What is next

1. The first drive with this version, then the comparison with the calculation above.
2. The GPS position's age in the map code, with a check of navigation, which uses the same function.
3. A look at the merged pages by the visual check, then deploy the cloud once from the merged version, with `cloud_deploy.py rollback` as the way back.
4. Merge what is off by default, each when its owner calls it final and CI is green: routetwin, radaraeb, visionstops, dreamdrive.
