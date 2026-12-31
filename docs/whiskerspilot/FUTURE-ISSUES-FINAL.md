# Future issues, final list

2026-12-31, 00:30 ET (05:30 UTC), by whiskers-premortem, for the morning. Numbers like P1, N2 and H1 are kept. Nothing was installed for this list, and the 3X wasn't touched.

**Versions.** In the car: **home13, 92ca095d3**, installed 00:08 ET, checked on the parked 3X (team). To go back to: home12, feea26500, then 23e2b02c9, 0ae0828d8 and 1ad143628. Next: home14, on hold until it is rebuilt with both set speed mends (fb30b74ce, tests queued).

**How sure**
- **Driven**: seen in a recording of the car.
- **Parked**: measured in the real car, standing.
- **Run**: I ran it on the car's code, with a simple made-up car, map and driver. No road, no video.
- **Read**: seen in the code.
- **Team**: from the other sessions' notes and tests. I didn't repeat it.
- **Not rechecked**: found on 2026-12-29, not looked at again.

## The short version

1. **Nothing newer than 1ad143628 has been driven on a road.** I checked the recordings 0x24 to 0x2b: all at 0 mph. So the next drive is the first for everything in home6 to home13 at once.
2. **The sign camera now looks with a destination set (T2).** Closed as far as a parked car can show: 15 minutes without a lost picture. Whether it stops rightly on a road, and on a warm device after 30 minutes, is open.
3. **It doesn't make red lights safe (H14).** In the simulator home13 crosses most red lights that it meets at 35 to 50 mph. Bryan brakes for red lights himself.
4. **New in home13: a set speed that he chose low now holds, also when it shouldn't (H12).** 60 chosen on a 70 mph highway stays 60 in the 45 and the 35 zone after it. home14 mends that.
5. **"Steering Only" after braking now warns loudly when nothing brakes (H3).** It still doesn't brake.
6. **A standing car on a 55 mph road is not solved.** Bryan has to brake.
7. **Steering: 409 stays the limit.** This morning's parked test asks whether the car's parking steering can be woken. If it stays silent, the torque interceptor is the path. Nothing is ordered.

## Closed or new since 20:35 ET

- **Closed in home13:** sign camera with a destination (T2, parked only), the lower limit that raised the set speed (H2), Set overruled after a second (H1), most parallel roads (H7), the loud "Not Braking" (H3), settings after a rollback (H5), Stop if Nobody Answers off also after a reset (H11), 30 mph at a toll plaza and 40 afterwards.
- **Also in the car since then:** the speed rises on on-ramps, Finish the Turn You Start, softer braking for cars that cut in, room for cars from a ramp, merging cars count sooner, no braking on motorways for a van's brake lights (HUNT 103).
- **Route model faster:** 46.5 to 43 ms, no lost pictures in 15 minutes, parked with video (T5).
- **Steering strength test done** (B7), result below. Bryan saw no steering light and felt no heavy wheel afterwards.
- **Tailscale key expiry is off** (B3). Confirmed by Bryan 21:00 ET, and checked, see Fixed.
- **Dropped by Bryan:** Stop if Nobody Answers (B5). Are You There? is off too, so nothing asks him if he falls asleep.
- **New:** H12 to H17. **Still open:** H4, H6, H10.

## What Bryan should expect on the next drive (home13)

| When | What happens | What to do |
|---|---|---|
| A destination is set | The sign camera should be looking. "No Sign Camera" or "Driving Model Lagging" would be the thing to report | Brake for red lights and signs himself anyway, foot ready |
| He chose a speed below the limit, and a lower limit comes | **The set speed stays.** 60 chosen on a highway is still 60 in a 35 zone | One press of - takes the new limit, but only for about 20 s after the sign. Later, hold -  |
| He presses Set below the limit, at a light for example | It stays there, 25 for example | One press of + within about 20 s takes the limit |
| He hasn't chosen a speed himself | The set speed follows the limit + 5 | Watch the signs, the map can be wrong and knows no work zones |
| On-ramp | The set speed goes up to the highway's after the last tight curve | Look at the traffic first |
| A slower car joins from a ramp | It eases off early | Gas if it isn't needed |
| He brakes and lets go | "Steering Only": it steers and brakes for nothing. "Not Braking" sounds when a car or a stop comes closer | Brake. Then Set or Resume, or Cancel |
| He ends the route while WhiskersPilot is on | The route model stays until he presses Cancel; a brake press isn't enough (H4) | Cancel, then Set |
| Signal on below 10 mph, at a turn of the route | He steers. After about half the turn, with no force on the wheel, the car steers the rest, without a sound. It doesn't look for people or oncoming cars | Keep hold of the wheel to do it himself |
| He shifts to P without Cancel | Red "TAKE CONTROL IMMEDIATELY / Reverse Gear" for 4 s (H10) | Nothing is wrong |
| Coming to a stop, first times | Softer at the end, perhaps a few inches farther | Foot over the brake, first on flat ground |
| Behind a car that drives off | A quicker start | Watch the gap |
| Parking at the destination | It may tell him to turn around. Mended for home14 | Ignore it |
| Standing traffic on a fast road; snow or hidden lines | May brake too late; may drift left or stop past the line | Brake himself; drive by hand |

After the drive: which signs and lights it stopped for or missed, and whether "Steering Assist Temporarily Unavailable" came below 34 mph. The recordings show the rest.

## Needs Bryan

Only things that take his hands, his car or his account.

| # | What | Why |
|---|---|---|
| B8 | **This morning: the parking steering test**, about a minute, only after somebody says READY. In the seat, doors closed, engine on, Park, parking brake on, belt on, **wheel straight**, foot firmly on the brake, hands off. If a warning light comes on or the wheel moves: let go of the brake pedal and switch off | It tells whether the car can be steered by its own parking function. **No driving until home13 is back and checked.** Owner a25bd625 |
| B2 | **Memory test of the PC** at the next restart: Windows key, `mdsched.exe`, Enter | A damaged memory page on 2026-12-29 was never explained, no result yet. The restart also helps: 2 GB of memory were free at 00:21 ET |
| B6 | **Tell anybody who borrows the car: its own emergency braking is off** | Also when they drive by hand |

Only if the parking steering stays silent: photos under the dash (engine off, nothing unplugged) and a question at a dealer's parts desk. He has approved both, see TORQUE-INTERCEPTOR.md.

## Steering

**Strength test (B7), done** 2026-12-30 at 21:02 ET, standing. I read the recording myself. 409 passed on both sides: the wheel moved 9.2 and 12.5 degrees, motor output 15.3 and 15.1. On the way to 432 a temporary fault came 0.07 s after the request passed 409, no permanent one. **409 stays, 432 isn't adopted, and rolling isn't worth a trip for 5.6 %.** 409 may have little to spare.

**The parking steering test (B8).** I read the test's code, 770b72497, not panda's part.
- It commands no movement: every message carries the angle that the wheel already has. It goes past the idle states only if the power steering says that it is ready, and stops at a fault, a warning light, 1 degree of movement or any motor output.
- **Put the wheel straight first.** Last time it stood at -6 degrees. The code assumes that sign and scale are the same as in the wheel's own message, and nobody could check that on this car. At 0 degrees a mistake there can't ask for a movement. *Owner: a25bd625.*
- Silence proves little: wrong checksum or rate looks the same. The test tries three checksums, one rate.
- The way back is home13 by its full number, then `apply.sh drive`, because a deploy doesn't set the drive settings. **MORNING.md still says home12 in step 5**; STEERING-CAN-FINDINGS.md has it right. A plain rollback isn't the way.

**If it stays silent: the interceptor, built in the car, without a bench (H15).** That is the lead's plan now. The project's own design says why a bench came first: one wrong full-strength signal, and the motor is stronger than Bryan.

## Findings since 2026-12-30, 20:00 ET

| # | Issue | Status | Evidence | Next step, owner |
|---|---|---|---|---|
| H12 | **A speed chosen below the limit holds into slower zones:** 60 on a 70 highway stays 60 in 45 and 35. Set at 25 from a light stays 25. 35 set on a street without a limit stays on the next 50 road. It is the price of the mend for H1 and H2 | **Open in home13** | **Run**, on a route too. One press of - takes the new limit only in the first 20 s | home14 with fb30b74ce: my cases give 50 and 40 there. Release |
| H13 | With fb30b74ce, Set at 20 mph or less gives 25, and a second later the limit + 5: 25 to 50 in a 45 zone. In snow that is the old H1 again, at walking speed | **In home14, as decided** | **Run.** On his drives he raised it himself all 8 times | Only offer it when it is near freezing or the wipers are on. Lead, pipeline |
| H14 | **Red lights from 35 to 50 mph:** crossed in 18 of 24 simulated cases, and in 13 of 15 with lights of real size. On two recorded lights: one is stopped for up to 45 mph, the other is crossed at every speed | **Open** | Team, longfix-LIGHTS.md, drawn or replayed | fa501a307, checks running. longfix |
| H15 | **An interceptor fitted without a bench test** puts its first fault into the car that he drives | **Open, before anything is ordered** | Read: TORQUE-INTERCEPTOR.md, "the limit has to be in the hardware, twice" | At least try both hardware limits and the cut-off on the table, and the first time with the front wheels off the ground. Lead, steering session |
| H16 | Small messages never showed their second line on the 3X, so "Steering Only" doesn't say how to get the speed back (HUNT 109) | **Open in home13** | Team | ea7f4e527, ready for home14. pipeline |
| H17 | Kept cloud drives and the archive are now both on D:, so new drives have no second disk | **Open** | Team, WHISKERSCLOUD-SYNC-TO-D.md | A second place for the kept ones; don't delete the old ones in Videos. pipeline |
| H1, H2, H7 | Set overruled; a lower limit raised the speed; a parallel road slowed the car | **Closed in home13** | **Run**: none of my cases does it any more. One rest: on a 25 street, a 50 road beside it for 10 s still raises 30 to 55 | See H12, H13 |
| H3 | Steering Only taken for driving | **Better in home13**: "Not Braking". It is told by the car ahead and the driving model; a light that the model misses stays silent | Read. On 6 replayed drives 4 warnings, 1 needless (team) | Drive it |
| H4 | The route model stays after a brake press | **Open in home13** | Read | 59828779e, for home14 |
| H5, H11 | Settings after a rollback; the stop when nobody answers | **Closed in home13** | Read. After a *deploy* `apply.sh drive` is still needed | |
| H6 | Finish the Turn takes a light grip for letting go | **Open in home13** | Read | home14: not while braking or standing, with a chime. The light grip stays |
| H10 | **Parking sets off the red reverse alarm** (HUNT 100) | **Open in home13, not in home14's list either** | **Driven**: the lever passes R for 0.2 s on 6 of 6 drives, the alarm was seen in the steering test. Read: nothing handles it | Leaving D while standing with only the steering on ends it quietly. panda session, release |
| H8 | C: 78 GB free at 00:21 ET | New drives go to D:, and the agents page warns below 40 GB | Measured | Bryan's game stays on C: |

## What could go wrong in home13 and home14

| What | What is known | Look at |
|---|---|---|
| Sign camera with a destination | 900 s parked: looks of 119 ms, at most 128 of 160 allowed, route model 43.4 ms, no picture lost (team). If it gets too slow it pauses, and after several pauses it is off for that drive | A warm device after 30 minutes, and every stop it made or missed |
| Room for cars from a ramp | Two faults found and mended before the install. 45 simulated ramps without a hit (team) | Slowing for a car that never joins |
| Starts behind a car | 1.3 m in one of eight simulated cases, 2.6 m before (team) | longfix still has to look |
| GPS | 2 s after an install (team) | A cold start after this night |
| Video recorder | Restarts by itself, never tried with the real fault | Video in every minute after the drive |
| Many versions in one night | The 3X was changed about ten times. `previous` is home12 only until the next deploy | Release: only by full number |
| home14 | On hold. It must have fb30b74ce, neither half alone | H12, H13, H10 |

## Topics of 2026-12-30 that are still open

| # | Issue | Status | Owner |
|---|---|---|---|
| T2, T5 | Sign camera with a destination; time of the route model | **Mended, parked only.** Closed for good after a warm drive of 30 minutes with a route | signs-on-route, premium-audit |
| T7 | Going back to cf31f867f with Faster GPS Start on can cost the GPS | Trap for that old version only | release |
| T12 | The trip goes on after a stop without saying so | Not seen on a drive | navmode |
| T16 | "Too cautious" behind slower cars (HUNT 72, 89) | Partly mended, simulated only | longfix |
| T17 | 2 of 3 starts behind a car needed his gas (HUNT 86) | Stronger starts in the car, never driven | longfix |

## Open: driving

"Same in both" means that I ran it on home11 and home12 on the evening of 2026-12-30. home13 has the same stop rules and speed planner, file for file.

| # | Issue | Evidence | Next step |
|---|---|---|---|
| D3 | **Standing car on a 55 mph road:** 2 of 32 simulated approaches hit it, at 14 and 17 mph. End of a queue at 65 mph: 9 of 12 | Team, home13, drawn pictures; the queue on home7 | Every new version through the same approaches |
| D4 | A car ahead brakes very hard after a gentle start: 1 of 12 hit | Team, home13 | As D3 |
| P5 | **Slippery road:** at the usual stopping strength it goes 9 to 13 m past the line, at 12 to 14 mph, when the tires give 1.5 m/s² | **Run**, same in both. Below freezing the car stops more gently by itself, and that held | Stopping on Gentle in winter |
| P5b | Covered road: drifts 0.3 to 0.8 m left, no warning | Team, simulated | A warning when the lines are gone |
| P6 | He stops at a sign by foot and switches on: it rolls 3 to 10 m, stops again and wants the gas | **Run**, 5 of 6, same in both | A stop by foot within 12 m counts as done |
| P7 | The reason to stop is gone, but it brakes 3 to 3.5 s longer, down to 4 mph | **Run**, same in both | Let go once the plan stays above 3 m/s for 1 s |
| P1b | A sign that only the map expects is rolled at 5 to 7 mph when the model rolls faster | **Run**, same in both | Foot ready at every sign |
| D5 | Unmapped sign behind leaves in a bend: seen 16 m before it | Team, drive 0e | audit's proposal |
| D8 | People at the edge are passed with 0.2 to 0.6 m | Team | Steer around them |
| D9 | Left turns: it doesn't wait for oncoming traffic | Read | Turn by hand |
| D11 | Four turns at 24 to 27 mph were told too late from lane changes | Team, all drives replayed | navmode |
| L4, L6 | "Take Control" in ordinary bends; more asked at the steering's limit | Not rechecked | Count on the next drives |
| L5 | Learned steering is restored without asking whether the steering limit changed | Read in home11. **It matters more now:** the limits below 34 mph changed today | Put the limit in the key |
| D1 | Braking for nothing near home hasn't been counted since 2026-12-29 | | Count on the next town drive |

## Open: navigation, installing, recordings

| # | Issue | Evidence | Next step |
|---|---|---|---|
| N10 | **Exact position and destination are written to the log at every route** | Read in home13: `navd.py:257` | Log the distance only |
| N7 | A missing or old file with signs and limits isn't reported. **It now also steers the set speed** | Read this morning; that file didn't change | A row in Health with its date |
| N11 | 12 of 41 real limits aren't in the map, 5 are off by 5 mph. It knows no work zones | Team | Read the signs from his own drives |
| N6 | Stop signs added by hand are lost with the next map file | Notes, not rechecked | A file of their own |
| N8 | Too many settings: 105 | Counted in home13 | About 10 visible, the rest under Advanced |
| N9 | Tight turn chime comes too often | Team | Silent where he has made the turn before |
| O2 | An older version can be put over a newer one without a question | Read this morning | Refuse unless asked |
| O3 | A held update that lies ready is installed at the next start | Read in home11: the start script doesn't ask for the hold | Ask there too |
| O6 | Only one version to go back to, and only with the PC | Not rechecked. See H5 | A "last good" version on the 3X |
| O7 | If the phone page or the storage cleaner crashes, WhiskersPilot can't be engaged | Read in home11 | Put the phone page on the list of what isn't needed |
| O9 | 13 commits behind upstream | Counted | Sync weekly while it is cheap |
| O10 | The first try to put new software into the panda failed at the last install, the second worked | Team | Check the panda after every install, as was done |
| A4 | Road video of 0x20 is on D: for 49 of 81 minutes; all its logs are. The rest is only on the 3X | Counted 00:21 ET | Copies by itself |
| A3 | D: lasts for about 85 more hours of driving, 1.38 TB free after the copy of the Xbox dump. Nothing is deleted by itself | Calculated, 257 MB a minute | Decide in January. **D: is never wiped**; there is still no `DO-NOT-WIPE.txt` on it |
| C6 | Restoring the cloud after losing the server was never done for real | Team | Try it once |

## Fixed, in the car

| # | What | Evidence |
|---|---|---|
| T1 | The sign camera made the driving model lose pictures: red alert on 0x20 | Read. Since home13 it runs on the processor instead, see T2 |
| T6, T8 | Faster GPS Start blocked the modem, then did nothing | Driven on 0x20 (T6); T8 team |
| T10, T11 | Braking for passed signs after a tunnel; a red alert for one lost picture | Team, simulated and replayed |
| T13, T14, T15 | Search without a signal, with its file; Wi-Fi with a sign-in page | Team, search tried on the 3X; no real sign-in page tried |
| N12 | Limit sign of another road, wrong lane change text, flicker at dawn | The commit is in home11; tests by the team |
| P1, P2, P3, P4 | Rolled signs, a crossing car, map gaps, stops past the line | **Run** again tonight, same in both. Firm can still go up to 2 m past the line with weak brakes |
| N1, L1, L2 | Slowing for route turns, warning in tight corners, signal before a turn | Read. Not proven on a drive |
| O1, D10, S1, S2 | Installing while driving, braking for exits, warning that emergency braking is off. The stop when nobody answers is there, but off by his choice | Read or team |

**B3 (C2), Tailscale keys that ended on 2027-06-22: done.** Confirmed by Bryan 21:00 ET on 2026-12-30: key expiry is off on all machines. Checked after midnight with `tailscale status --json` on the PC: the 3X, the cloud server and the PC show no end date any more. The PC still showed 2027-06-22 on 2026-12-29.

On the PC and in the cloud: A1, A2, C1, C3, C4 and C5 are done, as this morning.

## Before the next install

1. Parked, off, battery fine. All checks green, by its full number.
2. After it: `apply.sh drive`, `apply.sh check`, the panda, GPS, a search, video.
3. Never leave a test build in the car.

**Never install:** 4be11e974, 2ebe4dc79, 0898c7a81, 2fd4dd0bb, 65840b73f, 0afd09e11, 3184facde, 0d47f63ad, bb214e781 (cars ahead); 549634a32, 477c04893 (sign camera); 11795feb3 (GPS); 989217f07, f13e3967a, 2971f0186, d4f65ae86, 111efb84c (unfinished builds); be707e7c5, 27c4ab11b (turns); 725c2bc03 (set speed). 71b79049a, 0ca4a0ad9, b7c97ffee (room for cars from a ramp), a9fd3bed5 (home14 without fb30b74ce). Test builds, never for driving: f137743f2, 8a20fe462, 47121f71d, c8003fd43, b79e54731, 770b72497.

## Not checked by anybody, as far as I found

Construction zones, summer heat, a restart of the 3X while driving, maps outside New England, road memory after a year, a real tunnel with a route, and **all the new things of home6 to home13 working together on a road**.

My scripts and results: `whiskers-lab\release\premortem\final`, the newest in `h11`, `h12`, `speed\h13` and `steer`. They need this PC's folders.
