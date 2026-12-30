# Driving audit, 2026-12-29

An independent check of how the car would drive with what is installed on the 3X, against how it drove on 2026-12-28. **Nothing here is a drive with the new version.** It is
calculated from recorded drives. The drive on 2026-12-29 is the first real test.

| | |
|---|---|
| Audited | `80384ce00` (branch whiskerspilot-release), on the 3X since 2026-12-29 06:38Z, with the finished New England map file and two stop signs added on the device only |
| Compared with | `3e827024e`, which drove on 2026-12-28 |
| Turned down | `1a2f90181` / `91158e77c`, see "What the audit changed" |
| Drives | 1 (71 min), 2 (5 min), 3 (26 min), 7 (28 min): 53 miles. Times below are minute:second of the drive |

## Verdict

**Clearly better than before, and not yet premium.** False braking and hard, incomplete stops were the worst faults of the first drives, and both are mostly gone in every test. It still
drives below the set speed for about a twelfth of the clear road, still doesn't know every stop sign, and nobody has seen it make a turn without hands.

| | Requirement | Limit | Before | Installed | Verdict |
|---|---|---|---|---|---|
| R1 | Clear road, more than 4 mph under what the road and the set speed allow | 1% | 19.2% | 8.2% | **FAIL**, less than half |
| | More than 7 mph | 0% | 7.7% | 2.0% | **FAIL** |
| | The same on full video | 1% / 0% | 8.5% / 2.5% | 5.4% / 1.8% | **FAIL** |
| R2 | Braking for nothing | 1 in 30 min | 2 in 91 min; video: 4 in 48 min | 1 in 91 min; video: 0 in 49 min | **PASS**, off the car |
| R3 | Complete stop at signs and red lights that the map or the camera knows | all | 5 of 20; video: 5 of 10; hardest test: 4 of 15 | 20 of 20; video: 10 of 10; hardest test: 14 of 15 | **FAIL**, one rolls |
| | Hardest braking at a stop with nobody ahead | 2.5 m/s² | 3.2; video: 4.0 | 2.3; video: 1.9 | **PASS**; 2.9 at drive 1, 10:12, where the calculation starts only 40 m before the sign |
| | Real stop signs that the map knows for certain and tells in time | 95% | no such map | 3 of 14 places; 12 of 14 with guesses | **FAIL** |
| | Keep Up Speed doesn't push towards something the map has told | never | didn't exist | 3 s of 740, the line 141 m away or more | **PASS** for lines, see R3 for bends |
| R4 | Time over a line, hands off | 0.1% | 1.5% | 0.06% | **PASS** |
| | Crossings, hands off | 0 | many | 1 in 27 min, 13 cm | **FAIL**, just |
| | Closer than 30 cm to a line for more than 2 s | 1 in 10 min | not counted the same way | 7 in 27 min | **FAIL** |
| | Turns at junctions, lane changes | none cut | made by hand | not tested | **UNPROVEN** |
| R5 | Jerk, 99.9% of the time below | 1.5 m/s³ | 3.0; video: 1.6 | 1.8; video: 1.2 | **PASS** on video, just over in the other test |
| | More than 2.4 m/s² sideways | 0 s | 20 s | 4 s; video: 0 s | nearly |
| R6 | Time gap to the car ahead | never under 1.2 s | 1.7 s (5% point) | 1.8 s (5% point), never under 1.2 | **PASS**, on only 6 minutes |
| R7 | The driver has to step in | 1 in 10 mi | brake 39 times in 47 mi | only the drive shows it | **UNPROVEN** |
| | Warning sounds that weren't needed | 1 in 30 min | 4 of 13 in 23 min | unchanged | **FAIL** |

The limits were set before the new version's numbers were seen.

## For the drive

1. **Brake yourself at every stop sign unless the car already does it.** Two real four-way stops were in no map. They are in the 3X's file now, but only for the direction driven. Where
   neither the map nor the model knows a sign, the car goes through it: at 30 mph at one of the two.
2. At a sign that the map only guesses, the car can slow down to walking speed and roll on (drive 1, 29:22: 6 mph, before 12).
3. Keep a hand on the wheel in turns at junctions. Nearly all of them were driven by hand so far.
4. The chime before tight turns comes as often as before. The limit of 135° was already in use on drive 7.

## R1: below the set speed

What is left is mostly the model asking for a little too little for a long time, on roads without a car, bend or sign. The longest with the new version, on the recorded plans:

| Drive | At | Seconds | Drove | Could | |
|---|---|---|---|---|---|
| 1 | 20:00 | 16 | 36 | 43 | before: 58 s at 35 |
| 1 | 29:33, 29:51, 30:26 | 68 | 22 to 27 | 31 to 35 | |
| 1 | 44:02, 44:16, 44:42 | 43 | 32 to 38 | 43 to 45 | |
| 1 | 46:02 | 16 | 37 | 45 | |
| 1 | 47:28 | 16 | 27 | 33 | after a turn |
| 1 | 25:52 | 17 | 29 | 35 | |
| 7 | 24:55 | 12 | 11 | 19 | |

By part, more than 4 mph too slow, before and after: drive 1, minutes 10 to 27, 36.0 to 10.8%; 28 to 43, 37.9 to 21.9%; 44 to 58, 21.9 to 11.7%; drive 3, 15.0 to 2.5% and 6.1 to 4.9%;
drive 7, 2.6 to 4.2% and 2.7 to 2.9%. Drive 7 used the model that follows a route. It was nearly right before and is **not** better now. (The parts are from the run before the correction below;
the total moved by 0.1.)

With a gentler yardstick (0.4 m/s² of gas, bends at 1.6 m/s² sideways) 3.1% is left instead of 14.3%.

## R2: braking for nothing

On the real drives of 2026-12-28 (76 engaged minutes measured): none on drives 1 and 3, four on drive 7. One of those isn't for nothing.

| Drive 7 | From | Lost | Hardest | |
|---|---|---|---|---|
| 23:53.4 | 34 mph | 2 mph | -0.8 | |
| 26:10.3 | 33 mph | 4 mph | -0.6 | gone in the new version |
| 26:59.5 | 18 mph | 8 mph | -1.4 | the end of the road, so not for nothing |
| 27:23.2 | 21 mph | 2 mph | -1.0 | gone in the new version |

With the new version one is left in 47.6 miles: drive 1, 55:05 (-1.6, 12 mph), where the driver turned onto a lot by hand; the virtual car can't know that. **It depends on the map file:** without it
there are 7 in 91 minutes, and 22% of the clear road is more than 4 mph too slow.

On full video with the real model there are none in 49 minutes, against 4 before (all on drive 7: 8:30, 21:06, 27:01 and 27:12, up to -1.0).
Longfix's own count of the same runs is 4 instead of 7. The yardsticks differ, the direction doesn't.

## R3: stop signs and lights

Every stop was found by looking at the pictures, not by asking the map (`truth.json`). Three tests, from the easiest to the hardest:

| | What it is | Before | Installed |
|---|---|---|---|
| A | The recorded plan by place, all 20 | 5 complete | 20 |
| B | The real model on the full video, 10 | 5 | 10 |
| C | The real model on the small video from where the virtual car is, nothing of the driver in it | 4 of 15 | 14 of 15 |

Test C, where a run says enough. Meters are from where the real car stood, which was 0 to 4 m before the line:

| Drive, stop | In the map | Before | Installed |
|---|---|---|---|
| 1 10:12 | certain | stops, -3 m | stops, -3 m, 2.9 m/s² |
| 1 12:37 | certain | **drives through, 37 mph** | stops, -1 m |
| 1 **19:41** | nowhere | **rolls, 11 mph** | stops, +2 m; only with the entry on the 3X, otherwise rolls at 6 mph |
| 1 27:38 | guessed | stops | stops, -3 m |
| 1 29:01 | as a yield | rolls, 6 mph | stops, +2 m |
| 1 **29:22** | guessed | **rolls, 12 mph** | **rolls, 6 mph** (5, 6 and 6 from three starts) |
| 1 30:56 | guessed | rolls, 9 mph | stops, but 9 m past |
| 1 **54:43** | nowhere | **31 mph** | stops, +4 m, 2.3 m/s²; only with the entry, otherwise 30 mph |
| 2 2:19 | guessed | stops, -8 m | stops, 15 m short |
| 3 7:57 | certain | rolls, 6 mph | stops, +1 m |
| 3 10:19 | certain | rolls, 10 mph | stops, +2 m |
| 3 23:38 light | | stops, +5 m | stops, +2 m |
| 7 6:27 | guessed | rolls, 8 mph | stops, +4 m |
| 7 15:35 | certain | rolls, 17 mph | stops, -3 m |
| 7 20:37 | certain, told late | 2 mph when the run ends, 5.5 m/s² | stops, +4 m, 3.6 m/s² (1.9 on full video) |

Five lights are missing in C because the run ends before the car would stand. All five are complete in A and B.

**The map.** 14 places with a real stop sign: 3 certain and told in time, 1 certain but told 22 to 24 m before, 5 expected at the end of a road, 2 expected otherwise, 1 only as a yield, 2 not at all.
No certain sign in 53 miles was wrong.

**What a missing sign means.** With the sign taken out of the map at three ordinary stops, the installed version crosses the line at 9, 12 and 4 mph. One of them is then no stop at all.

**A cause worth fixing: the GPS position is about 0.6 s old when it arrives** (0.68, 0.63 and 0.54 s on drives 1, 3 and 7; 4,900 to 6,000 pairs each, `gps_age.py`). The map reader counts
only from the arrival. So each line is told about 10 m too far at 37 mph. With 0.6 s counted in, the stop at 54:43 goes from 4.3 m past the place and 2.3 m/s² to 0.9 m and 1.6.
Tried at two places only, not installed.

**Keep Up Speed** pushes for 740 s of 91 minutes. In 46 s of those the car brakes within 10 s, and in 3 s the reason was already in the map, 141 m ahead or more. Three times it added 4 to 7 mph before
a bend that it hadn't counted: drive 3, 23:53 (then -1.2), drive 1, 25:18 (-1.0) and 24:05 (-0.6).

## R4: lanes

Before, measured on the recordings with hands off and no signal:

| | Over yellow | Over white |
|---|---|---|
| Drive 1 | 14.4 s, 10 crossings | 22.8 s, 13 |
| Drive 3 | none | 5.5 s, 3 |
| Drive 7 | 5.8 s, 4 | 27.0 s, 15 |

Looked at in the pictures and confirmed: over yellow in left bends (drive 1: 10:34, 24:07, 59:33), over white in right bends (drive 1: 66:15; drive 7: 8:11, 10:25, 17:28), along the right line with oncoming
cars (drive 3: 13:52; drive 7: 6:09, 13:51).

With the lane guard (`ff8efd7aa`), full video, 26.8 minutes hands off on drives 3 and 7: 23.5 s over a line as driven, 7.6 s in the loop without the guard, **1.0 s with it**. Left: drive 7, 13:15.9, 0.9 s, 13 cm over yellow at 35 mph.
In the closest 1% of the time the car is still 24 to 35 cm inside. The price is a little more sideways jerk: 0.85 to 0.98 m/s³ on drive 3 and 1.15 to 1.38 on drive 7 (99% point).

Drive 7's crossings one by one. Gone with the guard: 8:12, 10:26, 10:29, 10:32, 10:38, 13:10, 13:52, 17:30, 18:00, 18:59. Left: 13:16. **Not in the loop, so unknown:** 5:54, 6:09, 7:17, 7:20, 7:33, 12:10, 22:49, 26:02.

Also not tested: drive 1's 23 crossings (its full video is only on the 3X), turns at junctions, lane changes.

## R5 to R7: comfort, cars ahead, warnings

- Surging between gas and brake on clear road: 1.7 to 1.6 a minute on video, 1.9 to 2.2 in the other test. No real change.
- The hardest brakings that are left (up to 3.5 m/s²) are at places where the driver turned off by hand with the signal on. The virtual car can't know about those.
- Cars ahead: 6.4 minutes in all. Less than 4 s to a collision for 6.5 s instead of 14.6 s; the shortest moments are again turns made by hand.
- The last meter of a stop, and holding still, depend on the real brakes. Only the car shows them.
- **Tight turn warning:** 13 sounds in 23 minutes on drive 7, with the limit at 135° already. At 9 the wheel then really went to 135° or more, at 4 it didn't: 0:31 (20°), 5:01 (74°), 20:21 (111°), 24:16 (128°). The estimate
  from the map is usually 20 to 70° too high.
- CI on `80384ce00` (run 52460394457): two red jobs, neither about driving. `screens` is the cloud's web player check; `upstream's unit tests` is a numpy warning in a lane guard test that feeds it broken input on purpose.

## What the audit changed

`1a2f90181` was ready to be installed: it holds the speed against light requests of the model. On the recorded plans it gained 0.2 points. With the signs taken out of the map, it was later at all three stops:

| | Speed at the line | Lowest | Braking begins |
|---|---|---|---|
| 3 10:19 | 8.7 to 9.1 mph | 0.0 to **4.9 mph** | 66 to 65 m |
| 3 7:57 | 12.1 to 12.4 | 9.0 to 9.3 | 40 to 39 m |
| 7 15:35 | 3.5 to 3.8 | 0 both | 90 to 83 m |

It was taken back. The two four-way stops that no map had were found by this audit too, and were then added on the 3X.

**A correction of the audit itself:** until 06:35Z the virtual car left out the way driven since the last GPS position, which the real map reader adds. Mapped lines were up to 15 m too far. The tables here are from the
corrected runs unless they say otherwise. The numbers barely moved (brakings for nothing 3 to 1, too slow 8.3 to 8.2%).

## What to do next, in this order

1. Count in the age of the GPS position in the map reader, then look at every stop again.
2. Once a stop at a guessed sign is under way and the car is slow, finish it.
3. Learn stops that no map has from where the driver stops (whiskerspilot-routetwin can; off by default), or see them (whiskerspilot-visionstops).
4. The slowness that is left: the model's small negative requests. Only where the road ahead has no crossing at all.
5. Keep Up Speed before bends that only the model has seen.
6. The tight turn chime: fewer, or only when the driver really has to steer.

## How it was measured

- **The virtual car** (`rollout.py`): the real planner and the real map reader of the exact commit, the Sonata's brakes as measured from the recordings, the hills, and the recorded plan of the model for each place. It drives at its own speed.
  Weakness: the driver's braking is partly in the recorded plan.
- **On full video** (longfix's `looplong.py`, judged by this audit's `judge.py`): the real model sees each picture from where the virtual car is. 25 miles, drives 3 and 7. That these runs are of `80384ce00`'s driving code is
  longfix's word; the files don't say it.
- **On the small video** (`eyes.py`): the same, on the 526x330 recording. The model sees less there than in the car. Good for comparing versions, rough for absolute numbers. Drive 1 minutes 0 to 9 and 59 to 71 are missing.
- **Lanes:** latfix's loop, judged by `lanejudge.py`.

Commands, in `openpilot/tools/whiskers/audit/`; DIR has the files that `extract.py` made from the logs:

```
python extract.py DIR LOG...                        # the logs of a recorded drive, one file a minute
python measure.py DIR --events ROUTE                # a drive as it was driven
python rollout.py OUT.npz '{}:10-27' DIR ROUTE MAP  # the virtual car over minutes 10 to 27
python judge.py DIR --events ro/NAME/*.npz          # R1, R2, R5, R6
python stops.py DIR NAME...                         # every stop, one column a version
python versus.py DIR OLD NEW                        # where the new one is slower
python push.py DIR ro/NAME/*.npz                    # Keep Up Speed before each braking
python gps_age.py DIR ROUTE...
EYES_GPU=1 APPROACH=approach.py python rollout.py OUT.npz '{"eyes":"q","around":[54,43],"before":22}' DIR ROUTE MAP
```

The runs, event lists and pictures show places where the operator drives, so they aren't here. They are on the desktop in `whiskers-lab\audit` (`results`, `shots`).

## After the drive

The same table from the real recordings, plus every press of the brake with the 10 s before it. That turns R2, R3 and R7 from calculated into measured, and it is the first look at R4's turns.
