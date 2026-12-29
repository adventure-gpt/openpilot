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
| Way back | `python openpilot/tools/whiskers/device.py rollback` brings `3e827024e`, the version before |

The two red jobs:

- Screens: the web player's cameras weren't on the same time. A real fault of WhiskersCloud's page, fixed in cloudarchive `4fc23ac73`, which is live. The 442 pictures of the 3X's own
  screens have no layout problem.
- Upstream's unit tests: 2910 pass, one stops with an error in the test's own setup (`test_lane_guard.test_bad_input`, a numpy warning about infinity). Corrected after this commit.

## What drives differently

All on by default, each with a switch in Settings, Whiskers, Driving. With all of them off, 16 recorded cars drive exactly as upstream (process replay).

| Setting | State | What was seen off the road |
|---|---|---|
| Complete Stop, Then Wait for You | Yellow | 20 of 20 complete stops instead of 5. Too good to be true: the recorded plans contain the driver's own braking |
| Brake Earlier and Evenly | Yellow | Hardest braking at a stop with nobody ahead 2.3 m/s² instead of 3.2 |
| Slow Down for Curves | Yellow | Simulated curves pass. Some mild bends 4 to 11 mph slower than before |
| More Room Behind Cars | Yellow | Simulated following and stopping pass |
| Keep Up Speed | Yellow | Clear road more than 4 mph too slow: 8.3 % instead of 19.2 %. **Needs the map file: without it 22.0 %** |
| Fewer False Slowdowns | Yellow | Brakings for nothing: 3 instead of 2 |
| Ease Down to the Set Speed | Yellow | Unit tests and recorded drives |
| Stay Between the Lines | Yellow | Over a lane line for 1.0 s instead of 7.6 s |

The numbers are from 47.5 recorded miles, driven again by calculation. They are estimates, not a drive. In that calculation mapped lines were told up to 15 m too far, more
than the car does, for both versions alike; the table is being repeated without that error.

Left out on purpose: longfix `1a2f90181` (hold the speed against light requests). With the driving model in the loop it braked later at all three stops whose sign was taken out of
the map, and made a roll of one complete stop.

## Known limits

- **At a stop sign or a light the car may not brake at all.** The map doesn't know every sign, and it never brakes for a light. The driver has to be ready at every one.
- At stop signs that the map doesn't know, the car depends on the driving model alone: in the calculation it crossed the line at 9 and 12 mph at two of three.
- Mapped stops come 2 to 4 m late, because the 3X's GPS position is about 0.6 s old when it arrives. First item for the next version.
- Right turns at junctions: Stay Between the Lines doesn't act there.
- A stopped car that appears 65 m ahead at 45 mph is still hit in the simulator.
- openpilot's own gas and brake switch off the car's emergency braking ([AEB.md](AEB.md)).
- One place in the recordings is still 13 cm over the yellow line for 0.9 s.
- On the 3X under full load, 51 of 577 frames of the screen took more than 55 ms, 67 at most. The driving model kept its time: 44.9 ms, none missed.

## Every branch

| Branch | State | Commit | Evidence, and what is missing |
|---|---|---|---|
| longfix | Yellow | `a04249771` | In the car. Not driven |
| latfix | Yellow | `ff8efd7aa` | In the car. Not driven; junctions unproven |
| maps | Yellow | `919924a32` | In the car. New Hampshire, Maine, Connecticut and Rhode Island have no official lists of stop signs |
| startscreen | Yellow | `fbdce1b08` | In the car. Nobody has looked at it on the 3X itself |
| chimes | Yellow | `a93109f07` | In the car. Nobody has heard Soft from the 3X's speaker |
| pipeline, with the agents page | Yellow | `877c8ca49` | Merged. Runs on the PC. Not tried on a real iPhone |
| cloudarchive, with cloudaaa | Yellow | `3f79d6bd4` | Final and live, answers, nothing without a sign-in. CI and Safari on a Mac green. Merged after the build for the car. Not tried on a real iPhone |
| cloudshare | Red | `c6a1a12ae` | Still being worked on, no handoff. Not live |
| cloudbrand | Red | `f80c5a761` | Finished, but contains cloudshare and waits for it. CI red. Not live |
| routetwin | Red | `102bc16cd` | Final, off by default. Six files conflict with longfix; never built together with it |
| radaraeb | Red | `e180ad5ba` | Not final. Off by default. Never tried on a car |
| visionstops | Red | `a231baaae` | Not final. Off by default |
| dreamdrive | Red | `22aaaa2f1` | Not final |
| agentsaccess | Yellow | `e86a965dd` | Final, merged after the build for the car, and in use on the PC: answers in 0.04 s, nothing without a sign-in, only port 8443 is public. Not tried on a real iPhone or on cellular |
| worldsim, premium-audit, visualqa | Red | | Tools for the PC, still being worked on. Nothing for the car |

The PC's archive disk: 870 files, all with the right checksum. The originals of the longest drive (about 16.7 GB) are only on the 3X; they are copied when it is parked at home.

## What is next

1. The first drive with this version, then the comparison with the calculation above.
2. The GPS position's age in the map code, with a check of navigation, which uses the same function.
3. Merge cloudshare, then cloudbrand; deploy the cloud once from the merged version, with `cloud_deploy.py rollback` as the way back.
4. Merge what is off by default, each when its owner calls it final and CI is green: routetwin, radaraeb, visionstops, dreamdrive.
