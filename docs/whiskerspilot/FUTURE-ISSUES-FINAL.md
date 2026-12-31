# Future issues, final list

2026-12-30, 21:15 ET (2026-12-31 02:15 UTC), by whiskers-premortem. Replaces this morning's edition; numbers like P1 and N2 are kept, new ones start with H. Nothing was installed for this list, and the 3X wasn't touched.

**Versions.** In the car: **home11, 23e2b02c9**, back at 21:03 ET after the steering test, clean (team), **not driven yet**. **home12, feea26500**, is green in all nine checks; release began to install it at 21:05 ET, and at 21:10 the log didn't yet say that it was in. After it: home13, da89637c9, being tested. To go back to: 0ae0828d8, then 1ad143628, which has been driven.

**How sure**
- **Driven**: seen in a recording of the car.
- **Run**: I ran it on the car's code, with a simple made-up car, map and driver. No road, no video.
- **Read**: seen in the code.
- **Team**: from the other sessions' notes and tests. I didn't repeat it.
- **Not rechecked**: found on 2026-12-29, not looked at again.

## The short version

1. **New: a low set speed doesn't last (H1, H2).** Set at 25 mph in a 45 zone, and a second later the set speed is 50. Worse: slowed to 45 for snow on a 65 mph highway, a *lower* limit of 55 raises it to 60. Both versions do it.
2. **New: "Steering Only" after braking looks like driving, but nothing brakes (H3).** Not for a car ahead, a sign or a light.
3. **With a destination the sign camera is off, and the route model still has no time to spare.** Red lights, and signs that the map lacks, are left to the driving model and Bryan.
4. **A standing car on a 55 mph road is not solved** in any version. Bryan has to brake.
5. **The steering test is done: 409 stays the limit.** At 432 the power steering reported a fault at once, so 409 may have little to spare. More turning strength now takes hardware, and the torque interceptor is the main path: on a workbench first, nothing ordered.
6. **New: parking can set off a red "TAKE CONTROL IMMEDIATELY / Reverse Gear" (H10).** Harmless, but loud. It is what flashed after the steering test.
7. **home11 brings many new things at once, all simulated only.** If something feels wrong, it won't be obvious which one it was. The bookmark helps.

## What changed since 14:00 ET

- Five versions for driving went in: 1f730963f, 1ad143628, 0ae0828d8, 6106bbda7 and home11. The first steering test version came off unused, the second did its one session.
- **New in the car:** Set Speed Follows the Limit (+5), the signal pauses the steering below 10 mph, lane changes for the route with his nudge, Keep Steering After Braking, Limo Stop, quicker steering below 34 mph, stronger starts behind a car, softer braking behind slower cars, room where our lane ends, fewer slowdowns in wide bends.
- **Mended since:** no sign camera beside the route model (T1), place search without a signal (T13, 0.2 to 0.6 s on the 3X), Wi-Fi with a sign-in page (T15), wrong limit sign after a skipped turn (N12), the video recorder restarts by itself, 40 mph after a toll plaza (HUNT 94, 95).
- **Recordings:** all full logs of today's drives are on D:. Video is missing only for 60 of 81 minutes of drive 0x20, and for nearly all of 0x21, where it was never recorded.
- **Steering strength test, done** at 21:02 ET in the driveway, see below.
- **Stop if Nobody Answers is off for good**, by Bryan's word at 21:08 ET. Are You There? is off, too. So nothing asks him and nothing stops the car if he falls asleep.
- **Settled:** Driving Model stays on Auto. No hardware is ordered until Bryan says so.

## What Bryan should expect on the next drive (home11)

| When | What happens | What to do |
|---|---|---|
| He presses Set below the limit | The set speed goes up to the limit + 5 about a second later, and the car speeds up | Wait for that change, then press - . That lasts until the next change of the limit |
| He has slowed for snow or fog | Every new limit can raise the speed again, even a lower one | Watch the set speed at each limit sign, or turn Set Speed Follows the Limit off while parked |
| He brakes and lets go | "Steering Only": it steers, but keeps no distance and stops for nothing | Set or Resume, or Cancel to end it |
| A road beside the highway has a limit up to 20 lower | If the map takes that road for his, the car slows, 70 to 50 for example. On a route a lower limit does it too | Gas, or press + |
| Toll plaza on a route | At one known place it still sets 30 on a 65 mph highway. Elsewhere it may stay at 40 afterwards | Press + . Mended in home12 |
| On-ramp | The set speed stays that of the street | Gas or + . home12 raises it |
| Signal on below 10 mph | He steers, the car keeps the speed. It steers again a second after the signal ends | Hands on the wheel |
| A destination is set | "No Sign Camera with the Route Model" once | Brake for red lights and stop signs himself |
| He ends the route while WhiskersPilot is on | The route model stays, and the camera stays off, until he disengages once. **A brake press may no longer be enough**, because steering stays on (H4) | Cancel, then Set |
| He parks straight after braking, without Cancel | A red "TAKE CONTROL IMMEDIATELY / Reverse Gear" with its alarm, for 4 s, because the lever passes R on the way to P (H10) | Nothing is wrong. Cancel before shifting avoids it |
| Coming to a stop | Softer at the end, perhaps a few inches farther | First on flat ground, foot over the brake. If it creeps or rolls: Limo Stop off |
| No GPS | After 45 s: "No GPS / No stop signs or limits from the map: brake yourself" | Brake for every sign |
| Standing or suddenly braking traffic on a fast road | It may brake too late | Brake himself |
| Snow on the road, or hidden lines | It may stop past the line and drift left. No warning | Drive by hand |

## Needs Bryan

Only things that take his hands, his car or his account. Nothing here is urgent.

| # | What | Why |
|---|---|---|
| B2 | **Memory test of the PC** at the next restart: Windows key, `mdsched.exe`, Enter | A damaged memory page on 2026-12-29 was never explained. Still no test result, and no restart since then |
| B3 | **Turn off key expiry in Tailscale** for the 3X, the cloud server and the PC, on its admin page, about 2 minutes | All three end on 2027-06-22. Cloud, uploads and remote access would stop together |
| B6 | **Tell anybody who borrows the car: its own emergency braking is off** | Also when they drive by hand. The screen says so. Keeping it on takes hardware, see AEB.md |

Done: **B7, the steering strength test** (Bryan, 21:02 ET). Dropped: **B5**, he doesn't want Stop if Nobody Answers. No longer his: Driving Model (settled: Auto) and Slow Down for Your Turns (on for test drives; release keeps it in the settings script).

## The steering strength test (B7, done)

Bryan ran 8a20fe462 at 21:02 ET, standing in the driveway. I read the recording myself.

| Step | What happened |
|---|---|
| 409, both sides | Passed. The wheel moved about 9 degrees left and 12.5 right, motor output 15.1 to 15.3 on average |
| 432, left | **Fault 0.07 s after the request passed 409**, in the same moment as it reached 432, not after a while of holding. It lasted 0.14 s, a temporary one. No permanent fault. The test ended itself |

- **409 stays, 432 isn't adopted, and the test isn't repeated.** The test version is never merged.
- The fault came within 0.07 s of leaving 409, so **409 may be close to the limit**. It was held for about 2 s a side without a fault here, only while standing. Watch for "Steering Assist Temporarily Unavailable" below 34 mph on the next drives. *Owner: steering session.*
- The motor output of 17.1 to 17.6 at 432 doesn't prove more strength: 409 to the right already reached 16.6 for moments, and at 432 there were only a few hundredths of a second.
- **Next: the torque interceptor.** TORQUE-INTERCEPTOR.md counts about $510 to $620 for the first experiment, which only listens to a used column, and $630 to $790 for the whole bench. The lead's figure is about $300 to $500, so one of the two needs correcting. Its own verdict for the road is still no, until it has two independent halves and an outside check. Nothing is ordered. *Owner: steering session.*
- **What flashed about "reverse" was WhiskersPilot's own alert**, see H10.

## New findings

| # | Issue | Where | Evidence | Fix | Owner |
|---|---|---|---|---|---|
| H1 | *Being mended with H2 and H7:* 56474a3ee, not ready. **Set below the limit is overruled after a second:** 25 to 50 in a 45 zone, 30 to 55, 40 to 60 at 55. Also when he presses Set again after braking. On highways from 55 mph on, a jump of more than 20 is held back | home11, home12 | **Run** with the real limit_press.py. Partly meant: the notes call Set after braking "a low speed" that isn't his choice. For a speed *above* the limit the rule was changed today, for one below it wasn't | Only offer it, as with Set above the limit. At least when it is freezing, the wipers are on, or the jump is over 10 mph | pipeline (limit_press.py); the lead decides, because it is also what makes the feature work without a press |
| H2 | **A lower limit raises the set speed:** he chose 45 on a 65 mph highway, the limit falls to 55, the set speed becomes 60. The same after choosing 35 in a 45 zone when it becomes 50, or 25 when it becomes 35 | home11, home12 | **Run.** No test covers it: the tests only check that a higher limit never lowers his speed | A lower limit never raises it. If he chose to drive below the limit, a new one is only offered | **pipeline, before the next snow** |
| H3 | *Mended in home13, being tested: a loud "Not Braking".* **Steering Only can be taken for driving:** car ahead, signs and lights are ignored until Set or Resume. One small line of text and one sound say so | home11, home12 | **Read:** no gas or braking after a brake press until then; the collision warning isn't switched off by it. Not driven | Say it louder when a car ahead comes closer or a stop is near: "Not braking" | panda session (Keep Steering After Braking), release |
| H4 | **The route model now stays longer.** It changes only when WhiskersPilot is off. Until today every brake press did that; with Keep Steering After Braking it stays on | home11, home12 | **Read**, both pieces of code. I didn't run them together | Allow the change while only the steering is on and the car stands, or say it on the screen | signs-on-route, pipeline |
| H5 | *Mended in home13, being tested.* **After a rollback, lane changes for the route start without his nudge.** The setting is on now; versions before home9 have it without the nudge rule. `rollback` doesn't set the settings again, and a version that goes back by itself can't | Going back to 0ae0828d8 or 1ad143628 | **Read:** the old version's notes, `device.py`, `apply.sh`, which does set it right when it is run. His turn signal is still needed | `rollback` runs `apply.sh drive`, or brings its settings back by default | release |
| H6 | **Finish the Turn You Start takes a light grip for letting go:** after 45 degrees of turn and 0.2 s without force on the wheel, it steers, also when he let go to wait for a person | home12 | **Read**, and the team's simulation: 9 of 9 turns when let go at 50 degrees. Real hands were never tried. It doesn't look for oncoming cars or people | Not while his foot is on the brake or the car stands; a short sound when it takes over | navmode |
| H7 | **A parallel road still slows the car on the highway:** 70 to 50 or 55 when the map shows a 45 or 50 road for 10 s; on a route also 70 to 35 | home11, home12 | **Run** with a made-up map. How often the map does this for so long on real drives: 9.9 hours replayed by the team showed no case besides the toll plazas | Ask for 3 s instead of 1 s, or for the same road name, before a lower limit counts above 55 mph | pipeline |
| H8 | **C: runs full.** 107 GB free at 14:00 ET, 59 at 20:37, 88 at 21:08 after old Linux copies were deleted | PC | Cause found by pipeline: kept drives from the cloud are saved to the Videos folder, 37 GB there, about 33 GB of it from today, 14 GB more to come | Save them to D:. Moving Bryan's 209 GB Xbox dump to D: is under way, by his word (team) | pipeline, release |
| H9 | *Over.* A search started by the DeepSeek Harness on 2026-12-29 used one processor core for more than a day | PC | It was gone at 21:10 ET. I didn't stop it | Nothing | |
| H10 | **Parking sets off the red reverse alarm.** From D to P the lever passes R for about 0.2 s. While WhiskersPilot is on, R means "TAKE CONTROL IMMEDIATELY" for 4 s. Until now his brake had always switched it off before. With Keep Steering After Braking it is still on, unless he pressed Cancel or turned the wheel past 45 degrees by hand | home11, home12, home13 | **Driven:** the test's recording shows R for 0.2 s, and the alert from then until 4 s later, long after P. All six drives of 2026-12-30 that I looked at pass R for 0.2 s with the foot on the brake, and WhiskersPilot was off each time. **Read:** nothing in the three versions handles it. Not yet seen after an ordinary drive | While only the steering is on and the car stands, leaving D ends it quietly | panda session (Keep Steering After Braking), release |
| H11 | **A reset would turn Stop if Nobody Answers back on.** The software's own default is still on (my S1 of 2026-12-29); only the 3X's setting and `apply.sh` say off | home11, home12, home13 | **Read** | Default off, and Settings says what that means | release |

## What could go wrong in home12

| What | Finding | Before the install |
|---|---|---|
| Set speed at toll plazas and ramps | My made-up plaza in steps on a route: 70 to 30 in home11, **no change in home12**. The team tried all 71 sharp drops on the map. H1, H2 and H7 stay | H2's mend comes after home12, so tell Bryan |
| On-ramps | The set speed rises before the merge. A first version did it on an exit; now only ramps that begin at a street count (team, 4 real ramps) | Watch the first exits that lead back to a highway |
| Finish the Turn You Start, on by default | H6. Try Tight Turns stays off: 0 of 9 turns | First at an empty corner, hand near the wheel |
| Cars that cut in | Brakes less for a car that is no slower than ours: 0.73 to 0.37 at one recorded place (team). Closer following when that car then brakes wasn't seen in the team's tests | **cutin3 stays out:** 0.5 to 1.0 m closer |
| Starts behind a car | home11 comes within 1.3 m of one of eight simulated cars, earlier versions 2.6 m (team) | home12 the same, 1.3 m. longfix should still look |
| Sign camera beside the route model | Still off. Without it the route model already loses a picture a minute with video on. home12 saves some copying; the gain was **never measured on the 3X** | Release runs `model_timing.py`, parked. If it is slower, don't drive with it |
| GPS start | Position 2 s after the installs of today (team). home11 and home12 have the mend for the modem | A cold start after a night, not only a restart |
| Video recorder hangs | It restarts by itself, at most 3 times a drive. Tried by ending it, never with the real fault. Why it hung is unknown | Look for video in every minute after each drive |
| Archive | Runs, also over cellular. It stood still from 14:45 to 15:39 ET today, and nobody was told | A warning when nothing was copied for 2 hours while the 3X is online |
| Drives list | On home11 it looks wrong from January 1. home12 mends it | Install home12 before then |

## Topics of 2026-12-30 that are still open

| # | Issue | Status | Owner |
|---|---|---|---|
| T2 | No red lights and no unmapped signs with a destination. In 186 recorded minutes the map lacked 11 of 32 real stop signs (team) | **Open.** Bryan wants the camera to work there. One look takes 109 ms in pieces, 3.5 ms are free | signs-on-route |
| T5 | Route model: 46.5 ms of 50 with video, answers up to 100 ms late (team, driven) | **Open.** home12's saving may be enough. Not judged on a warm drive of 30 minutes | premium-audit |
| T7 | Going back to cf31f867f with Faster GPS Start on can cost the GPS. The fallback versions of today don't have this | Trap for that old version only | release |
| T12 | The trip goes on after a stop without saying so | Not seen on a drive | navmode |
| T16 | "Too cautious" behind slower cars, 100 m ahead (HUNT 89); brakes up to 1.2 to make room after a lane change (HUNT 72) | Partly mended in home11, simulated only | longfix |
| T17 | 2 of 3 starts behind a car needed his gas (HUNT 86) | Stronger starts in home11, never driven | longfix |

## Open: driving

"Same in both" means that I ran it again tonight on home11 and home12, with the same result as this morning.

| # | Issue | Evidence | Next step |
|---|---|---|---|
| D3 | **Standing car on a 55 mph road:** 2 of 32 simulated approaches hit it, at 14 and 17 mph. End of a queue at 65 mph: 9 of 12 | Team, home11 and the versions just before it, drawn pictures | Every new version through the same approaches |
| D4 | A car ahead brakes very hard after a gentle start: 1 of 12 hit | Team, home11 | As D3 |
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
| N10 | **Exact position and destination are written to the log at every route** | Read in home11: `navd.py:257` | Log the distance only |
| N7 | A missing or old file with signs and limits isn't reported. **It now also steers the set speed** | Read this morning; that file didn't change | A row in Health with its date |
| N11 | 12 of 41 real limits aren't in the map, 5 are off by 5 mph. It knows no work zones | Team | Read the signs from his own drives |
| N6 | Stop signs added by hand are lost with the next map file | Notes, not rechecked | A file of their own |
| N8 | Too many settings: 103, this morning 95 | Counted in home11 | About 10 visible, the rest under Advanced |
| N9 | Tight turn chime comes too often | Team | Silent where he has made the turn before |
| O2 | An older version can be put over a newer one without a question | Read this morning | Refuse unless asked |
| O3 | A held update that lies ready is installed at the next start | Read in home11: the start script doesn't ask for the hold | Ask there too |
| O6 | Only one version to go back to, and only with the PC | Not rechecked. See H5 | A "last good" version on the 3X |
| O7 | If the phone page or the storage cleaner crashes, WhiskersPilot can't be engaged | Read in home11 | Put the phone page on the list of what isn't needed |
| O9 | 11 commits behind upstream, 6 this morning | Counted | Sync weekly while it is cheap |
| O10 | The first try to put new software into the panda failed at the last install, the second worked | Team | Check the panda after every install, as was done |
| A4 | Video of 60 minutes of 0x20 is only on the 3X | Counted 20:15 ET | Copies by itself |
| A3 | D: lasts for about 110 more hours of driving, 1.6 TB free. Nothing is deleted by itself | Calculated this morning | Decide in January. The Xbox dump takes 209 GB of it, about 14 hours of driving. **D: is never wiped**; there is still no `DO-NOT-WIPE.txt` on it |
| C6 | Restoring the cloud after losing the server was never done for real | Team | Try it once |

## Fixed, in the car

| # | What | Evidence |
|---|---|---|
| T1 | The sign camera made the driving model lose pictures: red alert on 0x20 | Read. Off beside the route model |
| T6, T8 | Faster GPS Start blocked the modem, then did nothing | Driven on 0x20 (T6); T8 team |
| T10, T11 | Braking for passed signs after a tunnel; a red alert for one lost picture | Team, simulated and replayed |
| T13, T14, T15 | Search without a signal, with its file; Wi-Fi with a sign-in page | Team, search tried on the 3X; no real sign-in page tried |
| N12 | Limit sign of another road, wrong lane change text, flicker at dawn | The commit is in home11; tests by the team |
| P1, P2, P3, P4 | Rolled signs, a crossing car, map gaps, stops past the line | **Run** again tonight, same in both. Firm can still go up to 2 m past the line with weak brakes |
| N1, L1, L2 | Slowing for route turns, warning in tight corners, signal before a turn | Read. Not proven on a drive |
| O1, D10, S1, S2 | Installing while driving, braking for exits, warning that emergency braking is off. The stop when nobody answers is there, but off by his choice | Read or team |

On the PC and in the cloud: A1, A2, C1, C3, C4 and C5 are done, as this morning.

## Before the next install

1. Parked, battery fine, never while driving. home12 has all nine checks green.
2. After it: the panda, GPS, a search, video in the first minutes, `apply.sh show`, `model_timing.py`.
3. **Going back: run `apply.sh drive` afterwards** (H5).

**Never install:** 4be11e974, 2ebe4dc79, 0898c7a81, 2fd4dd0bb, 65840b73f, 0afd09e11, 3184facde, 0d47f63ad, bb214e781 (cars ahead); 549634a32, 477c04893 (sign camera); 11795feb3 (GPS); 989217f07, f13e3967a, 2971f0186, d4f65ae86, 111efb84c (unfinished builds); be707e7c5, 27c4ab11b (turns); 725c2bc03 (set speed). The steering tests f137743f2 and 8a20fe462 are not for driving.

## Not checked by anybody, as far as I found

Construction zones, summer heat, a restart of the 3X while driving, maps outside New England, road memory after a year, a real tunnel with a route, and **all the new things of home11 working together on a road**.

My scripts and results: `whiskers-lab\release\premortem\final`, tonight's in `h11`, `h12`, `speed` and `steer`. They need this PC's folders.
