# WhiskersPilot status

Last updated: 2027-01-02, about 07:02 ET.

## Where things stand

| | |
|---|---|
| **In the car now** | `whiskerspilot-home43` `155502ec7`, a **test version, never driven** (installed 2027-01-02, 05:48 ET). home42 + the speed test now asks first (one tap "Speed test today?" per drive; no tap = no trial) + the WhiskersSim guard + docs + no position in the route log. The car is parked and off, automatic updates are held |
| **Last build driven** | home40 `7dc568ab18` (drive `00000054`, 2027-01-01, 14 minutes). The branch `whiskerspilot` is this build, so a reinstall gives it |
| **Panda** | opendbc `f41e9496`, panda `2ac5253dd`. home40-speed-1, home41, home41-box, home42 and home43 all have these: no flash between them. `home43-panda` `e28a5fcad1` (opendbc `19d2f86009`) is ready and **flashes** panda in and back |
| **Settings in the car** | Speed test on (`WhiskersSpasSpeedOne`), no tap yet (`WhiskersSpasSpeedToday` empty), turn in on time, lighter hand and soft start on, parked lock test and 10° hold off, auto set speed off, Keep Steering After Braking off |
| **Way back** | home40 `7dc568ab18`, the last one driven: **it flashes panda** with the older firmware (opendbc `936485536b`). Without a flash, but never driven: home42 `f4cdb4e4c`, home41-box `d36512c183`, home41 `0d4969a1cf`, home40-speed-1 `355a9baac0` |

The 3X made its first drives in the Sonata on 2026-12-28. **What is new in home41, home42 and home43 has only been tested off the car** (unit tests, panda's safety tests, replays, simulator). In the sections below,
"never driven" and "not in a car" say what was true when each was written; home34, home36 and home40 have been on the road since (drives `4f`, `51`, `54`).

**home43, home42 and home41, what it costs** (seven changes are new to the road at once): the speed test steers by angle above 25 mph on straight road for 12 s and will likely cause one short steering fault on
purpose — but only after the tap "Speed test today?" on the driving screen while standing; without the tap nothing is tested. A stop can end up to 1 m farther on if the brakes stay weak. Gentle bends by angle begin 0.26 s later. A hand resting on the wheel can pause angle steering.

**Known open, not new with home43**

- It does not protect from a standing car or a person: the simulator still hits a car standing at 55 mph and a crossing person (WhiskersSim: 21 of 29 scenes pass, 8 fail, the same 8 as before).
  The factory's emergency braking is off with openpilot longitudinal.
- Torque steering runs out in Bryan's three tight turns at about 27.5, 30 and 32 mph; angle steering doesn't help above 25.
- The 3X's disk stalls while driving (twice each on drives `51` and `54`). The effects are mended as far as simulated; the cause isn't known. The disk was freed to 82 % on 2027-01-02.
- The EPS speed box is unproven: its firmware has never run on a board.
- The 12 V battery was low on 2026-12-31 (11.1 to 11.6 V): read 11.9 V or more before a deploy.
- The way turns are taken early or late at a few places, a fork taken straight, creeping forward at a stop sign, slightly slow takeoffs.

**Next:** Bryan's next drive on home42; then read the speed test (`WhiskersSpasResult.speedOne`), every segment's videos (loggerd has never run on the 3X's encoders), bends by angle below 25 mph and
the ends of stops. The parked lock test with the EPS box waits for the box. Updating and rolling back without touching the screen: [docs/whiskerspilot/UNATTENDED.md](docs/whiskerspilot/UNATTENDED.md).
Install URL for a new device: `github.com/adventure-gpt/openpilot/raw/installer/w`.

## TEST VERSION home44-close-follow: closer behind a car at low speed, not installed, never driven

Branch `whiskerspilot-home44-close-follow` on `whiskerspilot-home44`. No panda change, no flash. Setting "Closer at Low Speed" (`WhiskersCloseFollow`), on. Never merge it into `whiskerspilot`.

- Behind a moving car that the radar measures it keeps 2.6 m less at 10 mph and 4.3 m less at 20 mph, and the same as before from 30 mph on ([docs/whiskerspilot/CLOSE-FOLLOW.md](docs/whiskerspilot/CLOSE-FOLLOW.md)).
- It costs room when that car brakes suddenly, and stops behind a car get firmer. Simulated and tested only.

## TEST VERSION home44: home43 and the age of the map data, not installed, never driven

Branch `whiskerspilot-home44` on `whiskerspilot-home43`. No panda change, no flash. Nothing that drives the car differs from home43. Never merge it into `whiskerspilot`.

- The health page says how old the offline map is, and its speed limits and stop signs: amber after 180 days, red after 365 ([docs/whiskerspilot/UPKEEP.md](docs/whiskerspilot/UPKEEP.md)).
  The date comes from the files; before, the map's line counted from the day it was copied.
- Mended in the merge: a map without a date of its own would have shown the date its tool was built. Now the line says that the age isn't known.
- `whiskerspilot-home44-panda` is the same with the two mends of the panda review. **That one flashes panda, in and back.**

## TEST VERSION home43: home42 and a speed test that asks first, never driven

Branch `whiskerspilot-home43` on `whiskerspilot-home42` (`f4cdb4e4c`). No panda change, no flash. Never merge it into `whiskerspilot`.

- **The speed test asks first:** `WhiskersSpasSpeedOne` alone begins nothing any more. While the car stands, the driving screen asks "Speed test today?". One tap is a yes until the car is switched off.
  As merged, the driver's yes and the count of the handshake's steps had the same name (`asked`), so openpilot would never have given up on a power steering that doesn't get ready, with torque
  blocked meanwhile. Mended here: `said_yes`. `592721aaf4` by itself still has it: don't install that one.
- The route log no longer has the car's own position in it (the destination stays). CI: WhiskersSim's suite goes red on new failures only.
- `whiskerspilot-home43-panda` is the same with the two mends of the panda review (`docs/whiskerspilot/PANDA-OPTIONS.md` has the exceptions). **That one flashes panda, in and back.**

## TEST VERSION home42: home41-box, no swing after your turns, no crawl at the end of a stop, never driven

Branch `whiskerspilot-home42` on `whiskerspilot-home41-box` (`d36512c183`), with its speed test, box commands and parked lock test, whose switches stay off. No panda change. Never merge it into
`whiskerspilot`. The two changes don't meet: one limits the model's curvature for 4 s after a turn by hand below 22 mph, the other the braking below 2.2 mph. Angle steering gets the limited curvature too.

## home41: five changes on home40-speed-1, never driven

No panda change against home40-speed-1: clock limit 3.5 ms and no "Take Control" below 15 mph on straight road, the last meter of a stop, video after a disk stall, angle steering that turns in
on time, and a lighter hand that ends it. All three changes of angle steering together, with the speed test: `test_spas_together.py`.

## No swing of the wheel after the driver's own turn (home41-swing), never driven, on by default

No panda change. After a right turn by hand on 00000054 (213 s, 12 mph, straight road) the wheel went 43 degrees left and 22 right by itself: the model had asked for five times the curve that its path
needed. For about 3 s after such a turn it may ask for what the path needs or 0.4 m/s^2. Simulated: 28 and 13 degrees instead of 49 and 29. [docs/whiskerspilot/SOFT-START.md](docs/whiskerspilot/SOFT-START.md).

## Angle steering turns in on time (home41), never driven, on by default

No panda change. The driver of 00000054 pulled the car back to the right twice where a right bend becomes a left one, on a road without lane lines at 19 mph, while it was steered by angle.

- openpilot asks for the curvature 0.4 s ahead, as torque needs that long. The wheel has an angle after 0.14 s (measured on 39 s of that drive), so by angle every bend began and ended 0.27 s early.
- "Angle Steering Turns in on Time" (`WhiskersSpasOnTime`): the angle waits until it is due. None of it below 10 mph, for 130 degrees and more, or where the motor needs the time.
- Simulated with the real driving model on two recorded minutes of those roads: at worst 2.5 and 2.1 m toward the inside before, 0.3 and 0.7 m now, torque 0.2 and 0.4 m. Synthetic corners of 8 to
  70 m with motors of 80 to 125 degrees per second and faster: none more than 0.07 m wider or tighter than before.
- The third place, by torque, is no worse than on earlier drives, and this doesn't change it.

## No crawl at the end of a stop (whiskerspilot-home41-creep), never driven

No panda change. At the red light of 00000054 (4:24) the car crept for 2 s below 0.8 mph. The brakes let go by themselves below 1 mph, so now it arrives there with 0.8 m/s^2
instead of 0.45 and stands before that matters: [docs/whiskerspilot/SMOOTH-STOPS.md](docs/whiskerspilot/SMOOTH-STOPS.md). Checked on recorded stops with a model of the car only.

## The last meter of a stop without a jolt (home41), never driven

No panda change. At the stop sign of 00000054 (3:24) the brakes gave too little at 3.5 mph, and the last meter made up for it with up to 2.5 m/s^2. Now what is missing is asked
for at once, and the end has a limit: [docs/whiskerspilot/APPROACH.md](docs/whiskerspilot/APPROACH.md). Checked on recorded stops with a model of the car only.

## Angle steering gives way to a lighter hand (home41), never driven, on by default

No panda change of its own. "Let Go at a Lighter Touch" (`WhiskersSpasLightTouch`): while it steers by angle, a mean of 100 on the torque sensor over 0.1 s is a hand, until now 150.

- Only if no sample went further than 20 to the other side, and if neither the wheel nor the angle asked for has turned faster than 60 degrees per second in the last
  0.2 s. Without the first, 0000004d would have let go once for nothing. Without the second, the parked tests from lock to lock four times.
- It isn't asked while such a hand is on the wheel. Once the power steering has let go by itself, 150 counts as before, so its own failures are counted as they were.
- While torque steers nothing has changed. Nor in panda, which lets go by itself at 200.
- After a drive: does it pause without a hand? In `WhiskersSpasResult` each pause is a `cancel` with its `hand`.

## A test: 1 instead of 0 km/h for the power steering, and the real speed every 9th time (home40-speed-1), never driven, off by default

**Panda change** (opendbc): its answers may say 1 km/h instead of 0, if openpilot's first one does, and only while the power steering steers by angle. With a flag of
its own, which it only gets for this test, it also leaves out every 9th or 19th of those answers: wheel within 10 degrees of the middle, 25 mph and more.

- The question: does either keep away the power steering's fault after 5.01 s above 25.5 mph? An older Hyundai fork said 1 and steered by angle up to 41 mph. Recorded drives can't say.
- "Test Angle Steering Above 25 mph" (`WhiskersSpasSpeedOne`): on straight road at 28 to 34 mph, by angle for 12 s. Step 1 is 1 km/h and every 9th one real. If it lets go twice, step 2
  is 1 km/h and every 19th. If it holds three times, step 3 is 1 km/h alone. The first fault ends all of it for good. The next step begins with the next start of the car.
- `speedOne` in `WhiskersSpasResult` has the step, N (`every`), what happened and the answer. All other angle steering goes on with 0 and without gaps, and no limit has changed.
- The flag is in `alternativeExperience`, as Hyundai's safety parameter has no free bit.

## After drive 00000051 (home38), never driven

No panda change.

- **A late status no longer ends the drive at once.** The 3X's disk stalled for 6.8 and 8.4 s, `deviceState` was missing, and openpilot switched off on the road, twice. Now `deviceState`
  and `managerState` may be up to 12 s late: a small silent note, "3X Status Is Late", and then the usual end. Every other service counts as before, and these two do as well when invalid or never
  heard. hardwared writes four of its settings without waiting for the disk. Which write hung isn't proven, and the disk can stall again.
- **Quiet where an alert doesn't help:** no "Turn Exceeds Steering Limit" while a hand turns the wheel against the motor, and a second after it. No "Steer This Turn" below 5 mph.
- **Stop signs where the car has stopped before:** up to 2 m farther, if the learned place and the camera's sign both say so. One look at something like a line no longer forbids it, two do.
- **A learned turn the other way:** signaling right no longer slows the car for the left turn that every earlier drive took there, and neither does a bend to the other side on the camera.

## Angle steering without the power steering's fault, and why it lets go (home37), never driven

From 00000051, the first drive with home36: 3 faults at 26 to 30 mph ended it for the drive, and it let go 13 times. No panda change.

- **The fault is a check of 5.01 s**, from the first false 0 or from 25.5 mph on the dash, whichever is later. It fits all seven on the road. Home35's "below 31 mph" was wrong.
- **All the time up to 25 mph, by the dash or the wheels, whichever is more.** Faster, up to 36 mph, only short bends that torque can't hold, for 4.4 s at most, with 1.3 s of the true speed in between. Longer ones stay
  with torque and "Steer This Turn". In 35 recorded minutes at these speeds no bend went over what torque can hold.
- **Why it lets go without a fault:** its clock drifts against the engine computer's, and for up to 90 s at a time, about a third of all time, it reads the real speed before panda's 0.
  speed_clock.py measures that, and it isn't asked then: 18 of 22 recorded tries in that time let go within a second, 2 of 32 others. That can only be avoided, not mended, in software.
- Retries after 0.5 s, and never more than 8 s apart. One fault above 25 mph only ends it above that.

## TEST VERSION whiskerspilot-home41-box: the parked lock test on home41, never in a car

home41, the commands for the EPS speed box below, and [the parked lock test](docs/whiskerspilot/SPAS-PARKED-LOCK-TEST.md) with its 10° hold. No panda change. Never merge it into
`whiskerspilot`. Git merged them without a conflict, but card would have crashed with the parked test on, and the rolling test would have ended itself: home41's card gives angle
steering `lateralDelay` and reads the speed test's flag from it. Both mended, and the tests with the real card cover it.

## Commands for the EPS speed box (on home40), never tried on a box

In Park, over SSH, without a laptop on the box: `openpilot/whiskers/box_cmd.py status | level 3 | sim box 45`. No panda change and no message more on the bus.
Guide: [docs/whiskerspilot/BOX-COMMANDS.md](docs/whiskerspilot/BOX-COMMANDS.md).

## "Steer This Turn" only when the bend really is too tight (home36), never driven

On 0000004f it came before four bends that torque then made. No panda change, and nothing about the driving changes.

- It spoke from 0.8 of what torque can do, now from 0.95, or after a second over 0.85. Replayed over 435 recorded minutes: 45 times instead of 79, and 10 instead of 26 of them needless.
  On 0000004f only the one at the right turn is left, which torque couldn't do. Two of 16 bends just beyond torque (1.10 and 1.11 of it) have no early warning any more, only "Take Control".
- It ends at once when angle steering takes the bend, and says "Too Tight Without Angle Steering" when only torque is the limit.
- **Turning in early isn't mended.** Holding the turn back until the corner is near was simulated on 66 recorded turns and dropped: it gains 0.1 to 0.6 m and sends many of them wide,
  toward the other lane, because the motor turns the wheel more slowly than a hand. The map can't say when, either: on 0000004f its crossing was 8 to 13 m too far on.

## Angle steering comes back after half a second, and the screen says why it is off (home35), never driven

From drive 0000004f: it was paused for 46 % of the time below 40 mph, and three of four tight turns fell into a wait of 20 to 120 s. No panda change.

- **Comes back:** 0.5 s after the power steering has let go, on straight road. Only if it doesn't hold for 2 s does the wait grow: 0.5, 1, 2, 4, 8, 15, 30 s. Off for the drive after the tenth
  time in a row, the third short fault, or a fault that stays for a second.
- **Below 30 mph only, up to 31, from the start.** Every time above that ended with a fault after 4.8 to 6.1 s, if nothing ended it before. 31 to 43 mph is steered by torque.
- **Not in the middle of a bend:** a hand from 38 s before let it ask in one, panda refused, and nothing steered for 0.3 s. That memory now lapses after 2 s.
- **The screen says why:** "trying again", "again in 8 s", "after this bend", "hand on wheel", "over 30 mph", or "off:" and the reason. No time is promised in the notice any more.
- Not solved: why the power steering lets go by itself below 30 mph. It still does.

## Stop signs, the traffic light card and the set speed (home35), never driven

What the first drive with home34 (0000004f) did wrong. No panda change. Replayed on recordings only, details at the end of `docs/whiskerspilot/APPROACH.md`.

- **Hot stop sign:** braking begins as early as before home34 for a sign that map and camera have, and goes on when a bend hides the sign.
- **Short of stop signs:** up to 2 m farther than the driving model's place where the camera has the sign and sees no painted line, and a car on the crossing road no longer takes that back.
- **Poles are no lights:** the card shows a light that the map has, or that the car stops for.
- **Set Speed Follows the Limit** is off by default. The one press offer says "RES + for 35" or "SET - for 35".

## Less needless braking (home34), never driven

Home33 and mends for what the first drive with home32 did wrong. No panda change. Replayed on recordings only, details at the end of `docs/whiskerspilot/APPROACH.md`.

- Brakes that are still building up no longer count as a slippery road. That had made every later stop of the drive too early and too soft.
- No braking for the next street after the turn that the signal was for, and late instead of early for a learned turn at a junction.
- At a red light a standing car just before the map's line counts more than a camera place far in front of it.
- Not proven: Stop Closer to the Line, as that drive had no painted line in the car's own lane. The last meter is only slightly quicker.

## Angle steering comes back in the same drive, and says when it is off (home33), replaced by home35

Until home32 angle steering was over above 8 mph for the whole drive after the power steering had let go twice, or refused three times. No panda change.

- **Comes back:** 20 s after it has let go, then 40, 60, 90 and 120, on a road that is straight for the next 1.5 s. A minute of angle steering makes up for one. Setting "Angle Steering
  Comes Back" (`WhiskersSpasReturns`), on.
- **Stays off for the drive:** after the sixth time, after a fault of the power steering that lasts for a second, or after a second short one. After one short fault (0.05 to 0.07 s on the
  road) it waits for a minute and then steers by angle below 30 mph only.
- **Says so:** a quiet "Steer Tight Turns for Now" for a pause, "Steer Tight Turns" with a chime when it is off for the drive, and a small "Angle steering: paused / off" on the driving
  screen for as long as it lasts. `WhiskersSpasResult` has `angleSteering`, `againIn`, `offWhy`, `drops` and `faults`.
- **Before a stop:** a wheel that is held no longer turns farther out if angle steering has just begun (0000004c, 404 s: 215 to 255 degrees).

## Stops nearer to the line, hills and the set speed (home30), never driven

Driving fixes that were finished on home18 to home24 and were missing from home25 to home29, brought back onto home29 with torque begins. No panda change.

- **Stop signs without a painted line:** where several pictures of the road show no line, the car stands up to 1 m farther on; with a line in sight it stands before it
  (setting "Stop Closer to the Line", `WhiskersStopAtLine`, on). Lights and unclear pictures stay as they were.
- **Hills:** the gas is asked for 0.8 s before the slope, from the road pitch that the driving model sees ahead. **Set speed:** the push begins closer to it where the model asks for
  only a touch less.
- **Cars ahead:** a car that pulls out in front of a standing one no longer hides it, no braking yet in town for a car that stands far ahead, no stop of its own far behind a queue.
- **Standing:** the brakes no longer let go for a moment. A slow tap of the gas near a stop moves the car up and the stop stays.

## Angle steering that fails in a bend: torque begins with most of what the bend needs (on home29), never driven

When the power steering leaves the angle by itself, torque may begin once above 0: at most 75 % of what held the wheel, 280 of 384 (panda's limit: 85 %, 300, within 0.2 s, no hand,
no brake). Setting "Hold the Turn If Angle Steering Stops" (`WhiskersSpasTorqueBegins`), on. It waits 0.02 s, because on 0000004a the power steering reported a short fault right
after letting go, and then begins after that fault. Simulated in a 100 m bend at 32 mph: 0.2 to 0.3 m sideways instead of 1.5 to 1.8 m. At 9 mph and in an easy bend at 39 mph it
makes no difference, and in a corner that torque can't hold anyway the car still leaves its lane.
Not known: how the real power steering takes such a first message. Empty lot first. It changes panda's firmware.

## Angle steering: a quiet text when torque takes over at once, and a still wheel before a stop (home29), never driven

From drive 0000004a (2027-01-01). No panda change.

* At 3:20.9 the power steering ended angle steering with a fault of 0.05 s, on a straight road at 29 mph. Torque steered 0.09 s after the fault began, but "TAKE CONTROL
  IMMEDIATELY" was on the screen for 2 s. That alert now waits for 0.25 s (`openpilot/whiskers/angle_ended.py`). If the car says by then that it takes torque, the text is
  "Usual Steering Took Over", without a sound. If not, it is the old alert. In a bend, or with one within a second, without angle steering before, or a second time within 10 s it
  comes at once, as before.
* At 5:24 the wheel turned to 42 degrees by itself in the last 5 m before a stop sign. Angle steering now holds the wheel in the last 7 m before a stop sign or a light
  (`last_meters.py`, `WhiskersSpasHoldAtStop`, Driving, "Hold the Wheel at a Stop", on by default). Not with the turn signal on, not where the route turns, and not where holding
  it would put the car 0.4 m beside the path. Not behind a car.

That the power steering ends angle steering by itself is not solved here.

## Why the power steering lets go of the angle by itself: measured, and panda answers sooner (home29), never driven

On route 4a it left the angle four times by itself, at 7.5 to 32 mph. Right before each of the four, panda's 0 km/h had waited in its queue behind openpilot's messages
(0.9 to 1.2 ms, one in seven answers waits). By chance that is about 1 in 100, so it points to the real speed being heard, but four cases prove nothing.

**It changes panda** (flashed anew): the answer goes to the front of panda's queue (`send_first.h` in opendbc). On route 4a's messages that leaves 1.2 % instead of 6.1 % of the
answers waiting for over 1 ms, and 11 % instead of 14 % over 0.3 ms: the one message that the CAN controller already holds still goes first. So don't expect that it never lets go any more.

`zeroWaits` in `WhiskersSpasResult` says for every time it steered by angle how long the answers waited, the last five before it ended, and whether openpilot had asked for the end.
`answer_waits.py` does the same from rlogs and says which guess the numbers point to. Not measured: the time on the bus itself, at least 0.25 ms.

## Stops and bends in home29, never driven

From drive 0000004a (2027-01-01), details in `docs/whiskerspilot/APPROACH.md` and `SMOOTH-STOPS.md`. No panda change.

* Red light after a bend (8:36): braking that is already there goes on while the camera is sure of red, instead of letting go and braking harder later.
* Stop sign (5:24): brakes that give less than asked are made up for from 0.8 m/s2 on, not only from 1.2, so the braking doesn't grow up to the end. And the last half meter is meant to take less time.
* One red light that the camera told at two places set off "Red Light Ahead" although the car was stopping for it. It doesn't any more.
* Slow Down Before Tight Bends counts a road that is tilted to the outside: the steering holds less there, so the car comes in 2 to 3 mph slower.

## Angle steering with all of the wheel's range in slow corners (home28), never driven

Asked for by Bryan, 2026-12-31: as much of the wheel as tight turns need at low speed, also from a stop, and the protection at higher speeds stays.

| | home27 | home28 |
|---|---|---|
| Most angle at the wheel | 200 degrees at every speed | 450 up to 8 mph, 379 at 10, 307 at 12, 200 from 15 mph on |
| Most degrees per second asked for | 120 at every speed | 200 up to 12 mph, 147 at 14, 120 from 15 mph on |
| panda, degrees per second | 125 at every speed | 205 in Drive below 16 mph by the wheels, else 125 |
| Begins with the wheel turned | at most 15 degrees, or where the path is | at any angle, if the car takes less than 0.5 m/s^2 sideways |
| "Steer This Turn" before a turn | path over 150 degrees | path over 300 degrees |

Unchanged: 3.6 m/s^2 sideways in openpilot and panda (182 degrees at 16 mph, 120 at 20, 58 at 30), jerk, panda's 450 degrees, how far the angle may be ahead of the wheel, hand, brake, Cancel,
43/45/47 mph. **It changes panda** (the firmware is flashed anew).

**Not known: whether the motor does 200 degrees per second.** On the car 125 was asked for, and the wheel followed it 0.09 s late. So its speed is measured in every turn (`motorRate` in
`WhiskersSpasResult`), and the wheel is brought back as early as that speed needs. 98 recorded tight turns, simulated, within 0.5 m of their line:

| Wheel by hand | home27 | home28, motor does 200 | 150 | 125 |
|---|---|---|---|---|
| 200 to 290 degrees | 8 of 27 | 27 | 25 | 17 |
| over 290 | 1 of 29 | 21 | 12 | 5 |

If the power steering lets go while more than 120 per second is asked for, the rest of the drive is at 120, and after the second time every drive (`quickFailed`).

## The wheel straightens by itself after parking (home27), never tried in the car

Asked for by Bryan, 2026-12-31. Lever in Park, hands off: after 1.5 seconds the wheel turns to the middle by itself, without a foot on the brake. On by default
(`WhiskersSpasStraighten`, Driving, "Straighten Wheel After Parking"), needs `WhiskersSpasSteering`. `openpilot/whiskers/straighten_wheel.py`, once for each time in Park, only if
the wheel is more than 15 degrees off, 90 degrees per second, 8 seconds at most, from full lock. A hand, a door, Cancel, shifting, the engine off, a fault or a curb ends it at once.

**It changes panda** (the firmware is flashed anew): `HyundaiSafetyFlags.SPAS_STRAIGHTEN` lets a parked SPAS11 through without a foot on the brake, but only in Park, standing, with the
engine running, controls off, no hand, and only toward the middle or within 45 degrees of it. Without the bit panda is as before. All 16 bits of the
parameter are in use, so it shares 4096 with the set speed buttons, which need the car's own cruise and so never go with SPAS11.

On the three recorded parked runs the wheel sprang back to 32 degrees when it was let go in the middle, because standing tires twist. So it goes 32 degrees past the
middle and back. **That this leaves it straight is a model, not a measurement**: `rests` in `WhiskersSpasStraightenResult` says where it ended up.
**Not known:** whether the power steering takes the handshake in Park without the brake. It did with the brake, and nothing says that it reads the brake.
Wheels turned to the curb on a hill get straightened, too: hold the wheel for 20 seconds, or turn it off.

## Always by angle below 40 mph, and does it wobble (home26), never driven

Asked for by Bryan, 2026-12-31: angle steering all the time, on straight road too, and faster than before. It begins below 40 mph, goes on up to 43, and is taken again below
40: above 43 the usual torque steers after half a second of straight road, in a bend only from 45 mph on, with a warning. panda's own limit is 47 mph, unchanged.
`WhiskersSpasOnlyTight` makes no difference any more: there is no speed left at which it could begin for a tight turn only.
Shown on the car: 18 mph (drive 0x42). **Everything between 18 and 43 is new to this power steering.** An older Hyundai fork stops at 41 because the wheel wobbles faster than that.

`WhiskersSpasResult` says whether it wobbles: `wobble.fromMph` is the lowest speed at which it did (null: never), `wobble.worst` the worst one with its speed, degrees and
rate, and `speeds` has for every 5 mph how much the wheel, the angle asked for and the torque sensor swing. Each one is also an event in the log ("spas steering", what=wobble).
A wobble is four swings in a row of 0.75 degrees to either side from 25 mph on, 2 degrees below 15: with the usual torque that
happened in none of 141 recorded minutes at 30 to 45 mph, and on drive 0x42 by angle not once.

Tried and left out: smoothing the angle asked for over 0.1 s near the middle. In the closed loop at 39 mph the car weaved as much with it as without, the 97 recorded tight
turns came out the same, and the wheel caught up with a step where a turn begins. So the angle of the path is asked for as it is, and the swinging is only measured.

If angle steering fails in the middle of a bend, torque still needs almost a second to build up, and the faster the car, the wider it runs: about 1 m at 31 mph in the
simulator. The mend for that (whiskerspilot-home25-torque-begins) changes panda and isn't in here.

## Out of a tight corner in time (home25, HUNT 171), never driven

By angle the wheel came back with at most 100 degrees per second from up to 420, a driver does it with 260 to 500: in corners at 5 to 10 mph home24 turned too far to
the inside, without a word. Now the wheel is never turned more than 200 degrees by angle, moves with 120 per second (panda: 125, unchanged), begins to come back
by the model's path, and "Steer This Turn" comes before a corner over that, and whenever the wheel can't be where the path wants it. A motor that is slower than
that, but follows, no longer ends angle steering in the middle of the corner.

Simulated car on 97 recorded tight turns, the real spas_steering.py and panda's code, over 0.5 m too far to the inside: wheel over 290 degrees 20 of 28 before, 1 now
(a wheel that the driver threw back with 516 per second, warned). 200 to 290 degrees: 14 of 27 before, none now. All 55 told before the wheel passed 200.
The price: in corners over 200 degrees the car runs wide if nobody steers, by 2.6 m in the middle of those over 290. **The driver has to steer sharp corners.**
No closed loop with the driving model has such a corner: on a drawn one of 14 m it speeds up and leaves the road, home24 just the same.
Assumed, not measured: that the power steering holds an angle while rolling, and 120 degrees per second there. Parked the wheel reached 117 when 100 was asked.

## Angle steering starts with a foot on the gas, too (home25), never driven

Bryan presses the gas a lot, such as when he pulls away from a stop, and until home24 that kept angle steering from starting. Now the gas doesn't matter. All the
other conditions stay: no hand, no brake, half a second of straight road (at walking pace the wheel near the middle), 0.3 s at most in which nothing steers.
On 12 recorded drives, open loop: 45 starts on the gas instead of 3. At 5 of 26 drive-offs it steers 0.2 to 0.9 s after the car moves, not 1.4 to 5.7 s or never.
Not changed: a turn that has begun, a wheel already turned over 15 degrees when the car drives off, or a hand on the wheel leave it to torque.
A tap on the gas at a red light can now start it, too, and it turns the wheel along the path. The brake ends it.

## The wheel's own swing is no hand (home25), never driven

Drive 0x42 was the first on which the power steering kept steering by angle (home24, up to 18 mph). Both pauses "by a hand" on it were false: meanwhile the torque
sensor swings 10 times a second, by up to 446 to both sides, and 150 count as a hand. With the turn signal on that could also have been a nudge for a lane change, to either
side. Now the hand is the mean of the last 0.1 s, while it steers by angle and 0.5 s after. Everything that reads carState gets that; the limits of the usual
torque, like panda's, still use the sensor itself.
Replayed on that drive: 80 at most, no false hand. 218 recorded hands laid on its swing: all found, 10 ms earlier than now in the middle, 70 ms later at worst.

## Steering by angle up to 41 mph (home19, 2026-12-31), never driven

On by default (`WhiskersSpasSteering`). The Sonata's power steering takes parking steering messages (SPAS11) only while the engine computer's 0x366 says 0 km/h, seen
twice with the car standing. So while openpilot asks for and steers by angle, it follows each real 0x366 with a copy that says 0. panda allows that only in Drive,
rolling, with controls allowed, no foot on the brake, right after a real message, and only around steering by angle. Whatever ends it ends the false speed in the same
step, and the usual torque steers on. Above 41 mph the usual torque steers, angle steering is taken again below 38, and both only after half a second of straight
road, so whoever steers finishes the bend. Only at 45 mph torque takes over in a bend, too, with a warning. panda's own limit is 47 mph. After three failures at speed it is asked only below 8 mph until the car is switched off.

**Not known:** whether the power steering stays in it, as it hears the real speed in between, 100 times a second (parked, with the two the other way round, it did not).
How light the wheel gets when it believes 0 km/h at road speed. Whether it takes torque at once after angle steering at speed; if not, openpilot disengages and says so.
What happened is in `WhiskersSpasResult` and in the log.

## Base

Official openpilot `master` at `be1122d0c` (2026-12-23, 1.0.1-dev). `release-tizi` is not needed: master runs on the 3X, targets
the same AGNOS 20.8, and its only hardware differences from `release-tizi` are prebuilt binaries. `opendbc` is our own public fork,
[adventure-gpt/opendbc](https://github.com/adventure-gpt/opendbc/tree/whiskerspilot): upstream's `ce427b03` plus the Hyundai changes for
stronger braking and for keeping the radar on. panda's firmware takes its safety code from there. `panda` and every other submodule are
upstream's own commits, unmodified. Fork code is in `openpilot/whiskers`, `openpilot/selfdrive/ui/whiskers` and
`openpilot/tools/whiskers`; upstream files carry small hooks marked "WhiskersPilot".

## WhiskersSim, 2026-12-29 (tools for the PC and GitHub, nothing in the car)

[WORLD-SIM.md](docs/whiskerspilot/WORLD-SIM.md): puts a stopped car, a cut-in, a stop sign or anything else on a recorded drive or a generated road, and lets the real driving
model, planner and steering drive it. Verdicts, films, comparisons of two branches, and optionally pictures from comma's world model.

- **Works and is tested:** closed loop on generated roads (GitHub, about 3 minutes for 29 scenarios after the build) and on recorded drives (a Linux PC with the
  recordings), sweeps, comparisons, reports, tests in whiskers-ci. A real scene dreamed by comma's 4B world model on an 8 GB laptop card, 32 times slower than real time.
- **Checked against reality:** 20 stretches that WhiskersPilot drove alone. Median: 0.8 mph off, 6 cm beside the real path. With a route the route model steers in it, as
  in the car: on the drive that had one its place in the lane is 8 cm off in the median, against 11 with the standard model.
- **Results:** of 29 scenarios the version before passes 14, the installed one 17, and 25 when the driving model is swapped for one that sees everything. What still
  crashes: a stopped car at 55 mph, a car ahead that brakes to a stop, a crossing person. In all of them the driving model sees too late, or takes a standing car
  for a moving one. It does that with real pictures as well, when real approaches are played at twice the speed.
- **A second sensor would prevent the crashes with cars that are left in the 29 scenes:** one that sees 80 m for the stopped car at 55 mph, 40 m for a car ahead that brakes. Simulated with an ideal one.
- **The sign camera of `whiskerspilot-visionstops` drives along in it.** Known by the camera only, it stops in time up to 35 mph, and crosses at 7 mph from 40 and at 20 from
  45. On real pictures it stops at one light and brings the car to a stop at three signs that were passed without it, 1.4 to 1.6 m too far.
- **Not possible with it:** drawn stop signs and lights in versions without a sign camera (the driving model ignores them), traffic that reacts, and any claim about safety on the
  road.

## Installed on 2026-12-29, for the second day of driving

`80384ce00` is on `whiskerspilot`, and was on the 3X first: the stops, curves and speed work of `whiskerspilot-longfix`, the lane guard of `whiskerspilot-latfix`, `whiskerspilot-maps`, and
the start screen, chimes, pipeline and cloud archive. `146f568b5` of `whiskerspilot-release` followed at 13:27 UTC, with the same driving code. **Since 16:18 UTC the 3X has `f4595ebf1`: the stop sign fix and Keep Right Without Lines (on), all tests green, not driven yet.** **First drive on 2026-12-29, 21 minutes: [measured](docs/whiskerspilot/RELEASE-MANIFEST.md#the-first-drive-measured).** Before and after, from recordings: [APPROACH.md](docs/whiskerspilot/APPROACH.md#before-and-after).
**[RELEASE-MANIFEST.md](docs/whiskerspilot/RELEASE-MANIFEST.md)** has every branch with its state, its evidence and what is missing.

- **Stops:** 13 of 13 complete on the video of two drives, 5 before; hardest braking 1.9 m/s² instead of 4.0. The car now also stops at the map's stop signs.
- **Braking for nothing:** one per 13 minutes instead of 7 on that video; by a second method 1 in 91 minutes instead of 2.
- **Below the set speed on clear road:** better, not gone. More than 4 mph too slow on 13.3% instead of 16.5%, by the second method on 8.2% instead of 19.2%.
- **Lane:** over a line for 1.0 s instead of 7.6 in 47.5 miles, by the second method. [LANE-GUARD.md](docs/whiskerspilot/LANE-GUARD.md).
- **On the 3X, parked:** built, started twice, no warning. The whole map of New England is on it (490 MB), found the road in 118 of 118 looks, and holds two four-way stops that no
  list has; those are private and not in this repository. Full load for 30 s: driving model 44.9 ms, no picture missed; 51 of 577 screen frames took over 55 ms, 67 at most.
- **Mapbox** is first for routes and search since then, because it measured better at lanes and in rush hour. The free router behind it answered on the 3X too.
- **Checks:** cloud run 52459188412 on this driving code (all simulated drives, opendbc's tests), and after two fixes in tests and lint 52463126302 on the commit after it: everything
  passes but the process replay, whose differences are the lane guard on the Sonata and Ease Off When Steering Is at Its Limit on the Mazda.

**Updates are held:** the 3X was installed by commit, so it doesn't follow `whiskerspilot` until the next `device.py deploy`. **Way back:** `device.py --host <address> rollback` brings
`3e827024e`. The settings from before are saved on the PC (`device.py settings list`).

**Driven on 2026-12-29** as `146f568b5`, 20.9 minutes: both stops complete and held until the gas. The light was "perfect", the stop sign "slow and a little too far back, but just barely". No braking
without a reason. [The measurements](docs/whiskerspilot/APPROACH.md#the-drive-of-2026-12-29).

**On `whiskerspilot-longfix` for Bryan's notes of 2026-12-29, not driven, and the closed loop with the real model still open:** later and quicker stops at signs, two rolled signs that the map lacks settled on
the recorded pictures, separate settings for stopping and pulling off in Normal and Aggressive, and five fixes from a review: a map lost for a moment, a sign farther on, crossing cars, Firm, and snow. `docs/whiskerspilot/APPROACH.md`.

**After the audit of the same day, `d4a739a84`, not driven:** in the closed loop on recorded video it stands before the line at all four signs of drive 0e, also at the two that no map has, with 1.4 to 1.6 m/s² at most, and
2.4 at the late one (16:13). A tap of the gas no longer cancels a stop, the snow rule applies only near freezing. In the car since 2026-12-29 evening. It also stops needlessly in a tight bend (0e, 2:20): fixed after it where the map knows the bend, not driven.
[The numbers](docs/whiskerspilot/APPROACH.md#the-audits-notes-of-2026-12-29-the-last-40-m-a-tap-of-the-gas-the-second-sign).

**On `whiskerspilot-longfix` since then, not driven yet:** at that stop sign 11.3 s of braking instead of 13.1 and 1 m further forward, the light unchanged; the 3X's position corrected for its age of
0.6 s; no stop at a yield where the model only slows down; Keep Up Speed at once after the gas pedal. Then, not in the car: Keep Up Speed with up to 0.7 m/s² where 10 mph are missing
(APPROACH.md, "Three questions after that"). **After the two drives of 2026-12-29 with `f4595ebf1`, not driven yet:** firm early and gentle at the end behind stopping cars, a soft
end there, no restless braking at almost their speed, no pulling up when too close, gently off after the gas at a stop sign
([what happened and why](docs/whiskerspilot/APPROACH.md#two-drives-on-2026-12-29-with-f4595ebf1-cars-ahead)). **Next:** pushes before bends, and lanes with a low speed set.

## New on 2026-12-29, corners, tight bends and roads without lines (branch `whiskerspilot-latfix`, not on the 3X, not driven)

From the operator's notes on that day's drives. [TURNS.md](docs/whiskerspilot/TURNS.md) has the evidence and the steps for the car.

- **Turns of the route:** the car slows down to 8 to 12 mph for a corner (on), and says "You Turn" when it is about to drive straight on. In a simulation with the recorded pictures that alone made
  the turn of the complaint: 79 of 81 degrees, 10 mph at its start.
- **It makes about half of such turns by itself:** of four recorded ones, one with the slowdown alone, two with Try Tight Turns (off by default). One left turn it began 8 m too early, and one is too
  tight for the steering motor.
- **It can't be trusted at traffic lights, or with oncoming cars.** Told to turn, the model drove through a recorded red light. So it is told only with the driver's own signal, a map that knows no light
  there, a sign only after standing at it, and a path that doesn't stop before the corner.
- **Tight bends:** a slowdown before bends that the map and the model both show (on). Too fast for the steering for 1.7 s instead of 2.3 s in each of the 20 bends that reached its limit. A help, not a cure.
- **"Take Control, Turn Exceeds Steering Limit"** only when the car is about to leave its lane (on): 2 instead of 4 on four drives. New below 22 mph, where it never came.
- **More Steering Power Below 40 mph** (off): 6.5% more torque, behind a flag in panda. opendbc's safety tests, their coverage and the mutation test pass. An empty lot first:
  [PANDA-OPTIONS.md](docs/whiskerspilot/PANDA-OPTIONS.md#3-more-steering-power-below-40-mph).
- **Keep Right Without Lines** works with a destination too, half as strong, and takes on some of the driver's own place in the road.
- **A turn signal close to a turn of the route** no longer starts a lane change.

## New on 2026-12-29, the memory of roads (off by default, not on the 3X)

The car can remember the roads it drives, without a destination: usual stops and their lines, curves and how people took them, speeds, the place in the lane, rough
spots, and where WhiskersPilot was slow or cut a curve. [ROAD-MEMORY.md](docs/whiskerspilot/ROAD-MEMORY.md) has the numbers. Learning is off by default, and so are the
three settings that let it drive: slower before a known curve, a stop where every drive stopped, more room in curves that were cut.

- What was seen and what the map says are kept apart. It never guesses who drives; on the PC a driver can be made private.
- Tried with ten real recordings (85 km) and with one real drive repeated by calculation. **Nothing real counts as learned yet:** it wants two days, and all roads driven
  twice were driven on one.
- All of WhiskersPilot's tests pass, and in the simulator it slowed for a curve and stopped at a line that only this memory knew. In the process replay its settings, all off,
  change nothing: the two known differences from upstream, the lane guard and the Mazda's planner, are line for line those of a build without this branch.
- **It has not run on the 3X or in the car.** The branch contains `whiskerspilot-maps` and `whiskerspilot-latfix`, and an earlier state of `whiskerspilot-longfix`.

## Links and video formats in WhiskersCloud, 2026-12-29 (live, `f157c40a9` since 16:50 UTC)

[SHARE.md](docs/whiskerspilot/SHARE.md): a link to a part of a drive from the cloud or the archive, with a timeline editor for the part, the cameras, the arrangement and
the sound; video formats that are made in the browser and used in the player, the editor and behind links.

- Tested with made-up drives and real ffmpeg output, on GitHub, on the server's Python 3.8, and in Chrome as phones and computers. Links to a real drive of the cloud and of the archive were opened over the
  public internet and ended again. Not on a real iPhone.
- `cloud-safari.yml` runs the whole walk through WhiskersCloud on GitHub in about three minutes, without openpilot's build.
- It replaces nothing: three new files beside the server's data, which an older version ignores.
- Repaired after Bryan tried it: a format whose cameras hadn't arrived yet became a road-only one without a word (it says so now, and the cameras can be added at the same address when they come), dragging and
  jumping in a video, the format that is used first, a format's sample, and Result on an iPhone. New: a floating window where the browser has it, and another format for a link that was already sent.

## The archive in WhiskersCloud, 2026-12-28 (live)

[ARCHIVE.md](docs/whiskerspilot/ARCHIVE.md): WhiskersCloud has an Archive tab that plays the drives on the PC's 2 TB disk while the PC is on, and says so when it isn't.

- Live since 2026-12-28: the server runs this branch, and the PC's service starts with Windows. Tried with the ten real drives, also with the service killed.
- Tested with made-up drives in Chrome, as a phone's Home Screen and as a computer. Not on an iPhone.
- The originals of the longest drive (16.7 GB) are only on the 3X. The archive gets them when it is parked at home on Wi-Fi.

## The pipeline, 2026-12-28

[PIPELINE.md](docs/whiskerspilot/PIPELINE.md): real drives become searchable facts whatever the settings, drives that come back are learned without a destination,
an archive for the 2 TB disk, checks on the Oracle server instead of GitHub Actions, agent tasks with a budget, and a ranked list of what to fix.

- Run on all ten recordings so far (139 minutes, 85 km). Three events compared with the video: a stop sign rolled through, and a line crossed in one and
  the same curve on two drives.
- **Learning is proven only with copies**: no drive has come back yet. The five real trips, repeated with GPS noise, are all learned and kept apart.
- **2026-12-29:** the scheduled update runs on the PC every 30 minutes; its first run by itself copied 47 files, none wrong. When the archive's disk is full, the oldest
  full-size videos make room by themselves, 60 GB stay for logs, and WhiskersCloud's Status and the 3X's Health page say how it is
  ([PIPELINE.md](docs/whiskerspilot/PIPELINE.md#when-it-gets-full)). Tested with 200 days on a small made-up disk and 125 on a real file system of 40 MB. Not installed yet, on the PC, the server or the 3X.
- The archive copied and verified 14 files from the server into a test folder, and one small log from the 3X. 16.7 GB, most of the longest drive, is only
  on the 3X. The archive is on the 2 TB disk since 2026-12-28.
- `pipeline ops`: one local, read-only page about all Claude and DeepSeek sessions. Reworked after the operator rejected the first one: ages come from the last message, a
  usage limit is no question, conversations open at the newest message, open tabs renew themselves. Tried in a real browser with made-up sessions and 28 real ones.
- The same page on a phone (2026-12-28): `ops/public.py` behind WhiskersCloud's sign-in, on a Funnel port of its own; Home Screen app, passkeys, only this project's sessions,
  read-only. Tested in Chromium and WebKit with made-up sessions, not on an iPhone.
- That page was often unreachable, because Windows starved it while the PC was busy (2026-12-29). Now a small door answers without waiting for the rest, and `ops/keeper.py` starts
  again what ends or hangs and repairs the Funnel of 8443. Tried on the PC by ending, freezing and disconnecting each. Not tried: a phone on cellular, IPv6, a restart of Windows.
- `test_report` hung in full runs because ffmpeg took the script that started the tests for keys. Clips, reports and take-over cases could end early for the same reason.
- No agent task has been run with a real agent, and the scheduled update isn't installed.
- Changed on the 3X's side, only with Prefer Roads You Really Take on: named places driven to often are offered as destinations. Not on the device yet.

## Dream Drive, 2026-12-29 (a tool for the PC, nothing in the car)

[DREAM-DRIVE.md](docs/whiskerspilot/DREAM-DRIVE.md): every drive is scored, what bothered becomes a ticket with video, and fixes are driven on the recorded roads with the
real driving model before a person decides about them. `pipeline dream run | serve | trial | every-night`.

- On the recorded drives (79 km with WhiskersPilot, 4 drives): 54 of 100. Weakest: stops (the driver braked in every one of them), curves, cutting over the inside line.
- What it takes a stop for was compared with the independent audit's look at the pictures: the same at 34 of 42 places. The audit's list now counts more than the map.
- Trial 3, `80384ce00` (installed on 2026-12-29) against `3e827024e` (what the drives ran), on 15.4 minutes of drives 2, 3 and 7: **mixed**. All 3 stops where the old
  one braked too little are gone (2.8, 2.6 and 6.7 m/s² needed at the end, now 1.1 to 1.3), a side over a line 0.69% of the time instead of 2.84%, fast curves at 2.85 m/s²
  sideways instead of 3.42. Not better: speed on a clear road at the 3 moments that could be judged, and one needless slowdown. Worse: steering changes a little faster, 0.77
  instead of 0.69 m/s³.
- The nightly Windows task ran the whole turn by itself on 2026-12-29, started by hand after its first run at 02:30 had found two faults, now fixed.
- A replayed model that differs from the car's own log by more than 0.3 m/s² isn't used, and a stretch that lost pictures fails.
- **Everything is off the car.** Nothing was installed, and no fix that won here has been driven. Following other cars can't be judged by a replay.
- Open: the comfort profile has no ratings and no driver labels yet, so it only shows ordinary values moved a little. No fix by Claude was started, because it costs money.

## New on 2026-12-28, on the branch `whiskerspilot-maps`

More stop signs and lights than OpenStreetMap has, for the planner and the warnings: from the states' and cities' own lists, and marked as only expected where the way
the roads meet usually comes with one. Of the roads with a stop sign in Vermont the map knew 15%, now 84%; in Boston 29%, now 81%. **It still doesn't know all of them, and
nothing off the car can make it.** Mapbox has exactly OpenStreetMap's signs and lights, so it can't help there; it is better at routes in traffic and at lanes and stays first
when there is a token, with the free router behind it. A bug found on a recorded drive is fixed: on a bypass lane that the route didn't take, the stop sign at its end was
not told. Checked with unit tests and recordings of three drives; the 3X has not run it. Numbers: [MAP-DETAILS.md](docs/whiskerspilot/MAP-DETAILS.md#stop-signs-and-lights-how-many-are-missing),
[NAVIGATION.md](docs/whiskerspilot/NAVIGATION.md#why-mapbox-comes-first).

## New on 2026-12-28, on the branch `whiskerspilot-longfix`

From the logs of the first drives (53 miles, 86 minutes engaged, in rain): stops came late and hard, the car rolled through stop signs, took curves fast and followed
closely. One rule in the planner now owns all of it: a complete stop that waits for the gas pedal, braking when the model first plans to slow down, slower
curves and more room behind cars, on by default; keeping up speed on clear road, off at first and on since 2026-12-29. **The rule itself has not driven yet.** Causes, numbers and what to try in which
order: [APPROACH.md](docs/whiskerspilot/APPROACH.md). What follows is about the first version.

Checked off the car, first on the parked 3X (a sealed copy next to the real install), then on a laptop's Linux together with the branch `whiskerspilot-latfix`,
merged there only:

- **Built** without errors on both.
- **Tests:** all 81 modules of WhiskersPilot, 1,455 tests, and 557 of upstream's own for planner, controls, car interfaces and alerts. All pass on the laptop.
  `test_brake_test` failed once beside other jobs, when plannerd answered too late, and passed twice alone.
- **Recorded drives:** all 125 minutes through the real planner, on the 3X. With the switches off not one of 150,174 frames differs from the version before.
- **Process replay** on 16 recorded cars: this branch changes nothing in any of them, and the only Sonata there drives without openpilot's gas and brakes, so its rule
  isn't tested by it. `replay_check.py` still reports two differences: the lane guard on that Sonata, which is meant, and the planner on the Mazda, up to 0.67 m/s². The
  Mazda's is Ease Off When Steering Is at Its Limit, on by default since `88f86252d` and before this branch: with it off the difference is gone.
- **Whole stack with the driving model** (`sim_drive.py`, drawn pictures, quarter speed): 15 different drives, among them following, stopping, curves, a lane change, a route,
  nobody answering, and both brake tests. All passed at 20 Hz without late frames or false alerts. `narrow` is the other branch's: it fails without the lane guard, as it should.
  Beside other jobs the same drives showed "TAKE CONTROL IMMEDIATELY" (`commIssue`, `locationdTemporaryError`); alone, none did.
- **Emergencies, still collisions without radar points.** 45 mph, Stronger Emergency Braking on, one run each, the version before → both branches: a stopped car that appears
  65 m ahead is hit at 26.3 → 26.0 mph (10.3 → 11.5 with radar points), a car that brakes as hard as it can at 29.7 → 26.8 (9.3 → not hit). `sim_drive.py` had used the
  stronger braking in every run since it became the default, also without `--strong-braking`: manager follows new defaults at its start. Fixed.
- **Stopped-car scorecard:** 37 of 192 results better, none worse. **Screens:** 371 pictures, no layout problem; the five switches were looked at.
- **Types:** 24 new findings of `ty` in this branch's tests, one in `sim_drive.py` like the line above it. None in what drives the car.

**Not yet:** a drive.


## New on 2026-12-24

Every idea in [IDEAS.md](docs/whiskerspilot/IDEAS.md#what-became-of-each-idea), WhiskersCloud, the eSIM page, the fork survey and its ports, and upstream of
2026-12-23. Six ideas are not finished: two need a change to panda that is the operator's to decide, and four need his drives or long training runs and are
only prepared. **None of it has been in a car.** Every feature has its own switch; [FEATURES.md](docs/whiskerspilot/FEATURES.md) has all 66 with their defaults. What
only shows or says something is mostly on. What newly changes how the car drives or listens is off, except for the operator's choices of 2026-12-24: Stronger
Emergency Braking, Smoother Stops and Relaxed Follows Farther are on, and drives go to his own cloud.

How it was checked: all of the fork's tests, the screens (rendered in GitHub Actions and looked at, with and without the new parts), every closed-loop drive
of `sim_drive.py`, upstream's process replay, and panda's safety tests, all on the merged code. On the 3X at the desk: it was installed from Windows, has run
since, and `desk_drive.py` ran its cameras, encoder, route model, map and screen together. That found five faults that no test had shown, all fixed: a map
redraw that made half the screen's frames late, two newer models that are too slow for the 3X, a stop over SSH counted as a failed start, an empty
default setting counted as changed, and pairing with the cloud using the wrong Python.

**Everything again, the same evening, by looking at it.** Every screen, state and switch as a picture (`ui_shots.py`, now with `state_shots.py`), the
driving screen over real footage, the replay demo, and for the first time the phone page, the health page and the cloud's viewer in a real browser
(`web_shots.py`). All 17 closed-loop drives, some again with every driving switch on. What that found, all fixed: connecting to comma from the
switch failed with an error; texts cut off or saying what wasn't so ("following the route" before anything steers, "the route starts" with
navigation off, Relaxed's distance, where drives are sent); Auto sent full videos over a phone's hotspot; the cloud's viewer
showed a drive's settings as raw data; both web pages were wider than a small phone.

**Once more from scratch, after everything was merged**, on the PC only: the 3X and the cloud's server were left alone. All tests, process replay with driver
monitoring off and on, panda's safety tests, every closed-loop drive, all 356 pictures and 44 of the web pages, now with the cloud's sign-in in a real
browser: password, passkeys, signing out, too many tries. A drive was sent to a server on the PC over each kind of network with each setting. What that found, all fixed:

- Drives could go to both comma and WhiskersCloud, or to neither, when a research mode, the driver monitoring switch, a settings copy or the standard settings
  after failed starts changed the mode. Only the switch in Research did it right. Turning driver monitoring off now asks, and turns both around.
- Stronger Emergency Braking was on by default only for new installations. A 3X that was installed before turns it on too, once; turned off after that, it stays off.
- The cloud's account page cut off the email on a small phone and pulled a passkey's buttons apart. A drive's changed settings were raw data.
- The tight turn warning said 150 m beside a panel that said 180 m. Small things: the stop sign's text, the setup list's spacing, the phone page at 320 px.
- The lab tools' tests replaced the graphics card's onnxruntime with the processor's, and the simulated drives after them were too slow to count.
- Guides that still said Stronger Emergency Braking is off, that driver monitoring can be off with comma on, or that comma prime's LTE is to be avoided. It is
  the carrier, and nothing goes to comma over it.

| | State | Only the 3X or the car can answer |
|---|---|---|
| Upstream merged | openpilot `be1122d0c` and opendbc `ce427b03`, with four fixes for braking and radar taken from open pull requests. Process replay: identical on 16 recorded cars, except for the driver monitoring that is off and the startup alert's text. A trial merge can be run any day with `upstream-trial.yml`; only AGNOS 20.8 is offered. [UPSTREAM.md](docs/whiskerspilot/UPSTREAM.md) | Answered on the 3X: the Wi-Fi stays connected, and the route model fits, see below |
| WhiskersCloud | Runs on the operator's Oracle server, with a web page for drives, all cameras in step as one continuous video, and settings copies: from anywhere behind a password or passkeys, and over Tailscale with a token. The 3X uploads while parked, on Wi-Fi or cellular, stops when the car starts, and never deletes. Kept drives go to the PC with their originals; the rest makes room in a fixed order, originals after their HD copy. On by default since 2026-12-24, and does nothing on a device that isn't paired with a server; the operator's is. [CLOUD.md](docs/whiskerspilot/CLOUD.md) | On the 3X simulated drives arrived complete over home Wi-Fi (Full) and over LTE alone (Small, with a break in the middle), and were deleted again. The public sign-in was tried with a real browser. Real drives since 2026-12-25; the big pass of 2026-12-28 is measured with them in [CLOUD-AAA-REPORT.md](docs/whiskerspilot/CLOUD-AAA-REPORT.md). Still open: a real iPhone, and Keep on the 3X itself, which needs branch `whiskerspilot-cloudaaa` on it |
| One-Stop Brake Test | One stop at up to 6 m/s² and its result on the screen. Off, turns itself off as it starts, any touch ends it. [BRAKING.md](docs/whiskerspilot/BRAKING.md#the-brake-test) | Whether the Sonata brakes harder than 4 m/s² |
| The map's own data | Speed limits, stop signs, lights, curves and addresses from OpenStreetMap, in one file beside the map, with stop signs and lights of official lists and expected ones. Limits are only shown. [MAP-DETAILS.md](docs/whiskerspilot/MAP-DETAILS.md) | How often the map is wrong on the operator's roads |
| Stop Ahead, curves on the map, limit chime | The warning is on and never brakes. Slowing for curves on the map is off, and acts only where map and camera agree. [STOP-AHEAD.md](docs/whiskerspilot/STOP-AHEAD.md) | False warnings, and whether it is early enough |
| Stop signs and lights by camera | Off, on the branch `whiskerspilot-visionstops`. A small network looks for them in the road camera's picture, and they are joined with the map. A second setting brakes for them. Judged on recorded drives only: on two drives that the network had never seen, 7 of 7 stop signs (3 of them not on the map) and 5 of 5 red lights known in time, and one false braking of 0.1 s. Driven again at other speeds, a simulated car stands at the line for 12 of 19 at 25 mph, 8 at 45, and from 40 mph on for none that only the camera knows. [ROAD-SIGNS.md](docs/whiskerspilot/ROAD-SIGNS.md) | How long a look takes on the 3X, night and rain, and every stop on the road |
| What the car knows, on the screen | Blind spot, distance ahead, temperature, tires, limit, rain and ice, car ahead left, green light chime: on. [CAR-INFO.md](docs/whiskerspilot/CAR-INFO.md) | Whether this Sonata sends all of them |
| Are You There?, Stop if Nobody Answers | The first asks after a time without a touch, the second brakes gently to a stop in the lane. Both off since 2026-12-30, the operator's choice. [ATTENTION.md](docs/whiskerspilot/ATTENTION.md) | Nothing planned |
| Slow Down for Cars Far Ahead | Off. Light braking when the Sonata's own camera sees a car beyond 50 m slow down and ours doesn't yet. Judged on the logs of five drives, the same ones that its values were chosen on. [RADAR.md](docs/whiskerspilot/RADAR.md#slow-down-for-cars-far-ahead-the-same-camera-but-not-as-the-lead) | Whether it helps on a new drive, and brakes for nothing |
| Softer driving | Smoother Stops and Relaxed Follows Farther: on since 2026-12-24, the operator's choice. Learned Steering and easing off at the steering limit: on since the first real drives. Early Slowdown, Real Distance on the Dash, pausing the steering on a signal: off. Early Slowdown gains little in simulation and, at worst, slows for nothing 23 times an hour. [SMOOTH-STOPS.md](docs/whiskerspilot/SMOOTH-STOPS.md), [RADAR.md](docs/whiskerspilot/RADAR.md), [SIMULATED-CAR.md](docs/whiskerspilot/SIMULATED-CAR.md), [PORTS.md](docs/whiskerspilot/PORTS.md) | How any of it feels |
| Stay Between the Lines | A small push away from a clear line that the driving model gets too close to, for the curves it cut on the first real drives. On, only for the Sonata. Tested on recordings of those drives, with the driving model steering again from the video, and in the simulator with every process and panda's safety code (`sim_drive.py narrow`). It can't help in turns at corners, which have no lines. [LANE-GUARD.md](docs/whiskerspilot/LANE-GUARD.md) | Whether it holds on the road, and that it doesn't weave |
| Keep Right Without Lines | On a two-way road without lane lines the driving model drives down the middle: seen by the operator on 2026-12-29, and measured. A weak push toward the right half by the road's edges, on, only for the Sonata. Half as strong with a destination, because the route model makes a swing out of a push. Goes less far right after the driver steers to the left. Nothing on roads with lines, in tight curves, in turns, while the driver steers, or when the model goes around something. Since 2026-12-29 measured against the end of the pavement in the pictures, because the model's own edges are up to 1.5 m wrong: over the middle 21% of the time without it and 12% with it, with as much room at the right as before. Tested on that drive and two older ones with the driving model steering again from the video, on made-up roads with parked cars, cyclists and people, and with every process in the simulator (`sim_drive.py unmarked`). [LANE-GUARD.md](docs/whiskerspilot/LANE-GUARD.md#roads-without-lines) | Where the car really sits. Look out at the right: nothing in the model's outputs shows a person at the edge, so it can't give way for one |
| The car's own cruise control, worked by button presses | **In this version since 2026-12-24, approved by the operator.** Off. For curves, with the car's own cruise and emergency braking on. panda lets "set speed down" through only with the option on and the cruise engaged. [PANDA-OPTIONS.md](docs/whiskerspilot/PANDA-OPTIONS.md) | The parked check, then one curve |
| Steering that stays on after braking | **Approved on 2026-12-30**, off by default. In panda's safety code since then, tested off the car only: `PANDA-OPTIONS.md`, section 2 | The first drive with it |
| The sound for on and off | Current, Soft (two gentle notes, made from scratch) or Off, and its volume. Current unless chosen. Warnings never change. [PORTS.md](docs/whiskerspilot/PORTS.md) | How Soft sounds from the 3X's speaker, and over the road |
| Spoken directions, voice commands | Directions are on, with recordings made on the PC. Commands are off, and need a download of 44 MB; nothing is kept or sent. [VOICE.md](docs/whiskerspilot/VOICE.md) | Loudness, and road noise |
| Places from the phone, trip preview | Sharing from Google Maps or Apple Maps is on. The trip can be seen before driving it. Usual roads, roadwork and weather are off. The address search that failed now checks number, street and town, and asks the next service. [SHARING.md](docs/whiskerspilot/SHARING.md), [ROAD-INFO.md](docs/whiskerspilot/ROAD-INFO.md) | |
| After a drive | A summary on the home screen and kept hard moments: on. Spoken notes and the blind comparison: off. On the PC: a report page, clips, and take-overs as test cases. [REPORT.md](docs/whiskerspilot/REPORT.md) | The thresholds |
| The driving screen | From the survey: the path's stop colors and the wheel's bookmark button are on; since 2026-12-24 also the steering bar, stopped timer, night screen and larger text. The side window is off. Over a white sky the speed has a dark edge. [SCREEN.md](docs/whiskerspilot/SCREEN.md), [PORTS-SCREEN.md](docs/whiskerspilot/PORTS-SCREEN.md) | On the 3X a frame takes 38 of 50 ms with navigation and the route model, 99 of 100 within 46. The extras cost about 1.5 |
| Upkeep | Standard settings after three failed starts, a health page on the phone, settings copies on the PC, changing settings from the phone. [UPKEEP.md](docs/whiskerspilot/UPKEEP.md), [MEMORY.md](docs/whiskerspilot/MEMORY.md) | The 3X lost power twice on the desk and came back by itself, nothing lost. Not yet while recording |
| Newer route models | comma's two newer ones take 52 to 53 ms on the 3X, more than the 50 a frame has, so it doesn't build or offer them. The standard one takes 45 ms with everything else running, and missed no picture of the camera. [ROUTE-MODELS.md](docs/whiskerspilot/ROUTE-MODELS.md) | The same in a real drive, with the controls and the logger running too |
| Drive Preview on the 3X | Settings, Whiskers, Drive Preview: a recorded minute on the 3X's own driving screen while parked, without and with navigation, offline. Tapped through on the 3X on the desk, 2026-12-25: 20.0 pictures a second without navigation, 19.7 with it. [DRIVE-PREVIEW.md](docs/whiskerspilot/DRIVE-PREVIEW.md) | A drive of the operator's own, by day |
| Replay demo | A real recorded drive on the 3X's driving screen, with and without navigation, with the driving models run on it, on GitHub or a Linux PC. Makes videos, stills and a report of anything cut off, covered or hard to read. [REPLAY-DEMO.md](docs/whiskerspilot/REPLAY-DEMO.md) | One of the operator's own drives |
| Desktop lab | Searching drives by words, checking stop signs, asking a big model, replaying monitoring. Training, the world model and 3D roads are prepared and were not run. [LAB.md](docs/whiskerspilot/LAB.md) | They need the operator's drives |

**From other forks** ([FORK-SURVEY.md](docs/whiskerspilot/FORK-SURVEY.md)): twelve were worth having, all are built. Code was only taken from MIT projects (comma,
FrogPilot, StarPilot, CarrotPilot). sunnypilot, BluePilot, dragonpilot and IQ.Pilot don't allow it; what they inspired is written new.

## What worked before that, and how it was checked

| | State | Evidence, all outside the car, on the PC unless it says 3X |
|---|---|---|
| Setup before navigation | Done, on the 3X | The home screen starts with a setup card: car, camera calibration, route model, map, each from what the device itself reports, and "not started" or "none" where nothing is known. Navigation and the drives are beside it, and navigation takes over once setup is done. Unit tests for every state; on the 3X it says no harness, no calibration, route model installed, no map, which is right for the desk. What it looks like in the car, with calibration running, has only been rendered on the PC. |
| Status at the left | Done, on the 3X | Four lines: TEMP, PANDA, the harness or vehicle, COMMA. The panda has its own, so a desk reads TEMP GOOD, PANDA OK, NO HARNESS, COMMA OFF. Captured from the 3X's display, also with its panda silent for a few seconds: NO PANDA in red, and PANDA OK again afterwards. VEHICLE ONLINE, and the four next to the flag button while driving, have only been rendered on the PC. |
| Your Drives on the 3X | Done, on the 3X, with simulated drives | The drives card opens a list with pictures, newest first; a tap plays the small recording of the road camera, with pause, a bar to drag and 10-second jumps. It only reads. Tapped through on the 3X's screen: a frame takes 16 of 50 ms, and decoding 15 to 20% of one core. A drive made by the 3X's own encoder plays, and every jump lands on the exact picture. [DRIVES.md](docs/whiskerspilot/DRIVES.md) |
| Dashcam copy on the desktop | Done, on the 3X, with simulated drives | `dashcam_sync.py` copies the small recordings over the home network while parked, newest first, at most 10 GB, and prunes only its own copies. It never deletes on the 3X. From Windows: 255 minutes in 53 s, all identical by hash; cut off and resumed; limit and pruning; one minute in full resolution. The car being switched on and slow Wi-Fi are only tested on the PC. |
| Where To? before you drive | Done off-car, **never on the 3X** | With the car on and not driven yet, half of the driving screen asks for a destination: Search, Use Phone, Home, Work. With a destination it is the map (42%), and it makes room for the road as the car pulls away, once for each time the car is switched on. What was opened there closes when the car moves or a critical alert comes, the phone's code also once the phone has set a place. A card that fails leaves the camera alone and never restarts the screen. On by default. `test_drive_start.py`: the decision with real messages, and the real screen tapped through. `ui_shots.py` draws it in both text sizes, with and without the sidebar, and fails if a text is cut off. The Sonata's logs copied on 2026-12-28 through the same code (`start_check.py`): in the three that were driven the card went at 5.6 to 5.9 mph in Drive, also after backing out, and never came back; in the four that weren't it stayed. The real `ui.py` with one of these drives replayed on a PC, without a destination, with one, and with one set on the phone page, did what it should. Not seen yet: the screen on the 3X, its frame time with the card, and a drive with it. [NAVIGATION.md](docs/whiskerspilot/NAVIGATION.md#where-to-before-you-drive) |
| Settings and look | Done, on the 3X | Six entries instead of seven: Navigation is a tab in Whiskers, with Driving, Alerts, Screen, Drives, Research and Setup. One theme from the operator's artwork. All panels were opened on the 3X by taps on its touchscreen and captured from its display. A frame takes 31 ms at home and 8 to 12 in Settings, of 50. See [INTERFACE.md](docs/whiskerspilot/INTERFACE.md). |
| eSIMs on the 3X | Done off-car, **never tried with a carrier** | Settings, Network, eSIM: the list with the one in use, whether mobile data works and why not, adding with the carrier's QR code or by typing it, switching, renaming, deleting. Every change needs a confirmation and the car off; comma's own Webbing eSIM can't be deleted. In GitHub Actions the real page is tapped through with a made-up SIM chip and a made-up camera picture: every button, wrong codes, errors of the chip and of the carrier's server, no internet, the car switched on, the screen going home during an installation. Read only, on the real 3X: its chip answers in 0.1 s, has exactly the Webbing eSIM, in use and the same one the modem names, and finds no network without comma prime; and it reads a generated code of the camera's size in 0.13 to 0.16 s. Still open: the page on the 3X itself, a code in front of its real camera, and a real installation, switch and deletion. Confirmation codes aren't supported. [ESIM.md](docs/whiskerspilot/ESIM.md) |
| The name | Done | Screens, alerts, translations, the phone page and the tools say WhiskersPilot. `test_branding.py` fails on a new text with the old name; it lists the exceptions with reasons. comma's own setup screens, which belong to the operating system, still say openpilot. |
| Driver monitoring off | Done | dmonitoringd publishes a neutral, valid state; the DM model doesn't run while driving; the cabin camera isn't required. Unit, live-process and closed-loop tests: no DM alert, lockout or slowdown. Settings, Whiskers, Driving turns it back on. |
| Research drives | Done, off-car only | Every drive has its complete mode in its logs and in a small file next to them: gas and brake, driver monitoring, comma, driving model, software, panda, harness, calibration. The car's own AEB is read from its messages, and its warnings and braking, bookmarks and hard braking are marked. Seven modes in Settings, Whiskers, Research, or with `research.py`, which also lists, checks and exports drives. Drives made in a mode are deleted last. Real `loggerd` and `researchd` in the tests: every CAN bus comes back out of the log, and the same recorders run in all 256 combinations of the settings. In two simulated drives with every driving process, WhiskersPilot stayed engaged, and an emergency stop with the radar kept on was marked as warning, factory braking and hard braking. Shadow driver monitoring logs the same as the real one through all its alerts, while the car hears nothing of it. **Not on the 3X yet**: processor load, and shadow mode's frame rate. [RESEARCH-LOGGING.md](docs/whiskerspilot/RESEARCH-LOGGING.md) |
| comma's servers, if turned on | Done, off by default, never tried with the real servers | The main switch turns on driver monitoring, uploading drives, remote access and the account, and turns WhiskersCloud off; off is the way back. Each use has a switch of its own below it. From the next start, and only with driver monitoring. Only drives made entirely with uploading on can be uploaded, listed or fetched; everything from before is marked first, and if that fails it stays off. Every upload is written down with its hash. In the sealed network the setting makes the device contact comma, and without it nothing does. |
| No contact with comma's servers | Done, the default | No registration, sign-in, remote access, uploads, prime, pairing, notifications, or map, directions and GPS assistance through comma. The whole manager ran in a sealed network that records every server anything looks up, on a device that is registered, has prime and a file to upload: none of comma's, while upstream's behavior is caught with the same check. A second lock in every process refuses comma's host names, and a test fails when an upstream sync brings new network code. Recordings are marked so that stock openpilot, installed later, doesn't upload them. It drives without being registered. What is lost, what is outside the fork's control, and whether it can get the device banned: [NO-COMMA-SERVERS.md](docs/whiskerspilot/NO-COMMA-SERVERS.md). |
| No training guide | Done | Never shown or waited for, whatever the device's storage says: after an installation, a factory reset (both start from empty storage), a lost or old setting, or a new version of the guide. The real 3X screens were clicked through from empty storage: the terms, once, then home. hardwared starts driving with only the terms accepted, and not without them. With upstream's behavior turned back on, the same tests see the guide and don't drive. The button to review it is gone from Settings, Device too. |
| Release gate removed | Done | Developer toggles never hidden or cleared. The test fails against upstream's logic. |
| WhiskersPilot longitudinal | On by default | Available and enabled for the Sonata's CarParams. Factory AEB is off while it is on, until the hardware of the next row is in. |
| Factory AEB with WhiskersPilot longitudinal | Prototype, **needs hardware, not working in the car** | The radar has to stay on with only its cruise messages held back: by a gateway in its wires, or by panda if its wires move to the camera side. WhiskersPilot, panda and the simulated car handle both; the gateway's logic passed on 124 minutes of real Sonata messages, and its red panda firmware builds. Since 2026-12-30 it gives a sleeping radar nothing, which cured a fault on another owner's Sonata, and `radar_gateway/bench.py` tries a real box on the table first. No hardware has run it. Since 2026-12-29 the gateway also passes on which car the radar's cruise would follow, and WhiskersPilot can follow it (off by default). In the operator's drives the AEB is on and healthy for the seven seconds of each start before WhiskersPilot silences the radar. What is needed from the operator, in order: [AEB.md](docs/whiskerspilot/AEB.md). |
| Two sensors for the car ahead | Written, off by default, not tried in the car | **Trust a Car Two Sensors See**: with a sensor that agrees, the driving model doesn't have to be as sure before WhiskersPilot brakes, and a car that cuts in counts before the model follows it. A sensor alone never brakes. Whole stack, a stopped car that appears 65 m ahead at 45 mph, with Stronger Emergency Braking: 24.7 mph with the camera alone, 10.2 with the car's own camera as well, and 1.8 and 4.4 with this setting on top, all without hardware; with radar reports 10.0 and 10.6, and 5.6 and 4.9 with it. Since 2026-12-29 it also counts a standing car that the model takes for a moving one: the end of a queue at 65 mph is hit at 7 mph instead of 34, with radar reports. The simulated car brakes at 6 m/s², which no log of the real one shows. `witness_check.py` says what it would have done on any recorded drive. [RADAR.md](docs/whiskerspilot/RADAR.md) |
| The radar's object reports | **On in the operator's radar since 2026-12-30**, recorded, not used yet | `radar_points.py` asks the radar at a normal start of the car, and can change the setting with a check and a way back. Decided on 2026-12-29: switch it on. The radar answered that day: a known version with the factory value. Written on 2026-12-30 and checked after a normal start, parked: the object messages arrive, all still empty as on public Sonatas before they move, emergency braking on, no fault. They go on while WhiskersPilot does gas and brake, so any drive records them. `reports_check.py` says whether they are good enough to use. Not driven yet. Later: a drive in the mode Factory AEB with `aeb_check.py`. [RADAR.md](docs/whiskerspilot/RADAR.md). [DAY-ZERO.md](docs/whiskerspilot/DAY-ZERO.md) |
| Stronger Emergency Braking | Done, on by default (untested) | Up to 6 m/s² instead of 3.5, only when 3.5 doesn't avoid the car ahead. **How much it helps depends on the radar's object reports, which are off on most such Sonatas.** In 60 simulated late sightings of a stopped car it avoids 3 of 31 hits with the camera alone and 10 of 29 with radar reports. Whole-stack, a stopped car that appears 65 m ahead at 45 mph is hit at 27 mph instead of 28 with the camera alone, and at 9 to 11 instead of 26 with radar reports. Every ordinary drive is the same with it on and off. panda's 4,134 safety tests pass with full coverage, and it never blocked anything. On by default at the operator's request, even though no log shows this car's brake controller following more than about 4 m/s²; turn it off if it faults. The brake test that settles it: [BRAKING.md](docs/whiskerspilot/BRAKING.md). |
| Everything else unchanged | Verified, last on 2026-12-24 | Process replay: car interface, controls and planner on 16 recorded cars, and all the other processes on two of them, one a Sonata. Identical to upstream except the driver monitoring that is off and the startup alert's text. modeld with the stock model: identical, zero tolerance. |
| Navigation | Done | Search on the 3X or a phone, routes without an account, offline maps (the only map now, since comma's isn't used), turn-by-turn panel, rerouting. Whole trips through the real navd, mapsd and screen, with a simulated GPS and a missed turn. |
| The free map and Mapbox together | Done, not in the car and not on the 3X | A router on the device itself (Valhalla, 0.3 to 0.6 s a route on an ARM server), live traffic every 4 minutes, Mapbox's map where the offline one ends, and bypass lanes at intersections where the router leaves them out (uncommon: one in 236 turns). Each works without the others, and without a token nothing asks Mapbox. [NAVIGATION.md](docs/whiskerspilot/NAVIGATION.md#the-free-map-and-mapbox-together), files for a region: [OFFLINE-MAPS.md](docs/whiskerspilot/OFFLINE-MAPS.md) |
| Route following | Works off-car, experimental | comma's k-model runs in the real modeld. Between GPS fixes the map and the distance to the turn move on with the car, which makes up for most of a late GPS. Tested on recorded real intersections with right, wrong and no routes: the route changes what it plans, and a wrong route can lead it the wrong way. Results are private, see LAB.md. |
| Lane change on the turn signal alone | Done, off by default | Needs working blind spot sensors, an empty blind spot, a visible lane, 40 mph and one second of signal; one lane per signal, and a signal from before engaging doesn't count; steering or signaling the other way cancels. To the left also needs a one-way road by the map, since the camera takes an oncoming lane for a lane. Unit tests with real messages, including hundreds of thousands of random frames checked against all of these rules. Closed loop, at full speed and with the real `roadd`: the car changes lanes on a signal and stays put on a two-way road; with the setting off it stays put too. On real highway video both driving models plan a lane change to the asked side. |
| One-way roads from the map | Done | `roadd` finds the road under the car, with or without a route. Driven over every road of a city map with GPS errors of 2, 5 and 10 m: no two-way road was ever taken for a one-way one. On real drives it was right about every two-way road looked at. |
| Lane changes for the route | Done, on by default since 2026-12-30 with the driver's nudge | From the lanes Mapbox and Valhalla say stay on the route. Asks the driver for the signal, waits out earlier exits, moves left only on highways. Unit tests, live routes from both services, closed loop. |
| Tight turn warning | Done, on at 90°, since 2026-12-28 at 135° | "You Steer: Tight Turn in 600 ft" before turns on the route that need more steering wheel than the limit (Off, 90°, 135°, 180°). A message only: nothing that steers or brakes reads it. The wheel angle is estimated from the map's lines, with corner lengths measured on public recordings of 40 Sonatas; one turn in ten needs 90° more than estimated. At 90° it announces nearly every corner in town. Unit tests with real messages and three real OpenStreetMap routes, the screens, closed loop. See [NAVIGATION.md](docs/whiskerspilot/NAVIGATION.md#tight-turns). |
| Turn signals for the route | Reminders work; real signals staged | No known way to work the Sonata's lamps, so it reminds the driver. The path that would work them is tested up to controlsd's request, for a car with upstream's (unused) support. `signal_finder.py` looks for a way in drive logs, without sending anything. |
| Mapbox | Works | With the operator's token, live: search with businesses, routes with traffic, rerouting, lanes. Entered on the phone page and checked before it is saved, in the `MapboxToken` param. For tests on the PC it is in `C:\Users\brobb\.config\whiskerspilot\mapbox.token` and, in WSL, `/root/.config/whiskerspilot/mapbox.token`: never in git. |
| Model switching | Done | Only while disengaged. Falls back to the stock model if the k-model is missing, fails to build, errors, crashes modeld, or can't hold the frame rate. |
| Stopped and slow cars | Characterized | The planner stops within about 1 m of what the allowed 3.5 m/s² permits, now with the brake delay measured on public logs of nine Sonatas. Harder braking ahead than that needs the driver, or the setting above. Seeing a stopped car in time remains the weak spot; neither changes that. Since 2026-12-24 every emergency scenario runs with and without the radar's object reports, and a fixed scorecard at Euro NCAP and IIHS speeds shows what a change does. Of its 32 tests, camera only hits 12 (7 with stronger braking), with radar reports 10 (5). With the camera alone, traffic stopping at 3 m/s² from 45 mph is hit at 10 mph, which braking could avoid. [RADAR.md](docs/whiskerspilot/RADAR.md) |
| Radar object reports | Used in the car on 2026-12-30 | `radar_read.py` reads the setting, keeps the original and says whether upstream's script may be used; `aeb_check.py` says whether a drive had reports. Steps in DAY-ZERO.md. |
| Camera and radar together | Off by default, as **Early Slowdown**, **not tried in the car** | A slight early slowdown when both hint at a standing car; the radar alone never brakes. It helps in simulation, but only 14 minutes of public driving could test it for false alarms, and it never stepped in. |
| The car's own camera as a source | Written, off by default, not tried in the car | On every public Sonata the car's own front camera lists the cars ahead on bus 1. Its speeds are close to the cruise radar's, also when a car brakes, but it doesn't have standing cars early. **Follow Cars with the Car's Own Camera** uses it in place of radar objects when WhiskersPilot's camera sees the same car. The layout and the numbers come from public logs. Its tests first ran on 2026-12-29 and showed that with the usual braking limit it makes some collisions behind very hard braking 2 to 4 mph faster, because its speed is 0.3 s late; with Stronger Emergency Braking, the default, it doesn't. `lead_check.py` on drive 1 says whether it is worth turning on. sunnypilot's way to keep the car's AEB with software alone is only for CAN FD cars: [AEB.md](docs/whiskerspilot/AEB.md). [RADAR.md](docs/whiskerspilot/RADAR.md) |
| Whole stack, closed loop | Passes | A simulated Sonata over real Hyundai CAN messages, with panda's real safety code in between. Straight, curves, following, a stopping car, a stopped car, lane changes on a signal and for the route, re-run on 2026-12-22 on the final braking and AEB code, with Stronger Emergency Braking off and on: stays engaged, within 0.3 m of the lane's middle in curves, stops 5 to 7 m short, panda blocks nothing. At full speed, with the model at 19 to 20 Hz: curves, following, a stopping car, a stopped car and one seen late, each with the setting off and on, and the straight road with it on. Only in slow motion (`--rate 0.25` to `0.4`: every clock slowed alike), because a game had the PC: the lane changes, the hard stop ahead with the setting on, the brake test, and the runs with the radar kept on. A busy PC starves the model of pictures and breaks any run; such runs were thrown away and repeated. In runs where the PC still dropped single pictures, WhiskersPilot briefly said "TAKE CONTROL IMMEDIATELY"; upstream's code does that for one dropped picture. Runs without drops had no such alert. Whether the 3X drops any is for the device to show. After the no-comma and training guide changes of 2026-12-23, curves and the route were driven again, in slow motion because a game had the PC: both pass, the same as the day before's code under the same load. On 2026-12-24 all 19 were driven on the merged code, at 0.6 of real speed with the model at 19 to 20 Hz, and ten again after the last fixes: all pass. "TAKE CONTROL IMMEDIATELY" only came up when several ran at once: one that was listened to had it in the very moment the model missed 1 of 596 pictures, and by itself the same kind of drive had none. |
| Installation | Rehearsed | The installer's own steps against GitHub, with our opendbc fork, then a clean build and tests. Last done on 2026-12-23 at `c6b4322`, from the GitHub install address; only tests and documents changed since. |
| Working on the 3X from the PC | Done, for development only | `device.py` updates, checks, rolls back and cleanly reinstalls the 3X over SSH, with nothing to tap. A new version is built while the installed one runs, goes on trial, and the device goes back by itself if it doesn't run. **Tested on the 3X on 2026-12-23**: updates (about 70 s, or 7 min with everything built from nothing), a version that doesn't compile (never installed), one that crashes at the start (back after 89 s), one that reboots the device at every start (back after three tries, without the PC), rollback both ways, a clean reinstall (8.5 min; Wi-Fi, SSH, accepted terms, drives and maps kept, the rest erased), and an installation from the state of comma's setup screen with only Wi-Fi joined (7 min; that state was imitated, comma's own reset wasn't run). A device erased by comma's own reset still needs Wi-Fi joined by hand; avoiding that would take a changed operating system image. [UNATTENDED.md](docs/whiskerspilot/UNATTENDED.md) |
| Evaluation and training | Working | Route-following evaluation, drive import and labeling, fine-tuning of the device's own model file, and comma's world model running on the desktop GPU. Closed-loop training isn't connected yet. See [LAB.md](docs/whiskerspilot/LAB.md). |

## Only the device or car can answer

*Written before the car arrived, and not all reread since: the drives from 2026-12-28 on answer some of it.*

1. ~~Does it build on the 3X?~~ Yes, on 2026-12-23: everything from nothing in six to eight minutes, both driving models included.
2. ~~Does the k-model hold 20 Hz on the 3X?~~ Yes, on the desk, on 2026-12-24: 45 of 50 ms, 46.2 at most, with the cameras, the encoder, the map and the
   screen running, and no camera picture missed. In a real drive the controls and the logger run too.
3. GPS quality, and how fast the first fix comes.
4. ~~Screen smoothness while driving with the map open.~~ 20 frames a second on the desk, 38 of 50 ms, once the map's redraw was spread over frames.
5. The Sonata itself: fingerprint, harness, steering, longitudinal feel, and the dash after AEB is disabled.
   Whether its radar reports objects. Whether it brakes harder than 4 m/s² when asked, and whether its emergency braking works with the radar kept on.
6. Any real driving, above all the k-model's. comma calls it an experiment.
7. The seller's cable, and whether the mount can be reused.
8. Lane changes in traffic: how the blind spot sensors behave, and what the car reports when its blind spot system is off.
   The settings trust them only while it reports "working", which was read from public logs of two Sonatas.
9. Whether any CAN message works the Sonata's turn signals. If there is one, panda's safety list would also have to change, which
   this fork doesn't do. See [LANE-CHANGES.md](docs/whiskerspilot/LANE-CHANGES.md).
10. Whether a carrier's eSIM installs, switches and connects on the 3X, and how well its cabin camera reads a code on a phone. A data-only eSIM with a QR
   code settles both, at the desk. Steps in [ESIM.md](docs/whiskerspilot/ESIM.md).
11. How far the Sonata's steering can turn the wheel by itself. The tight turn warning's limit is a careful guess until the test in an empty lot.

## Known limits

*Written before the car arrived, and not all reread since: the drives from 2026-12-28 on answer some of it.*

- The car stops where the driving model plans to and at the stop signs that the map has. The map doesn't have all of them, and never the color of a light: it can miss one.
- WhiskersPilot still drives slower than the set speed where the model does, less often than before. Keep Up Speed works only where the map file knows the road.
- The tight turn warning goes by the map: a turn without one can still be too tight, and the lines of parking lots and driveways are often missing.
- The k-model does not know a route is wrong. Bad directions, new one-way streets or closed roads are the driver's to catch.
- WhiskersPilot can't see which lanes are for oncoming traffic. Without a nudge it goes left only where the map or the route shows a one-way
  road; the map doesn't know about roadworks. It also can't tell a solid line from a dashed one, and doesn't see fast cars coming
  from far behind. The lane change settings leave those to the driver.
- If the route model fails while driving, WhiskersPilot says so, hands control back, and continues on the stock model.
- WhiskersPilot can't put the Sonata's turn signals on.
- Stronger Emergency Braking doesn't look behind the car.
- The free OpenStreetMap routing has no live traffic. Mapbox does, with a token.
- Navigation text is English only.
- An update from GitHub comes without its build. The 3X builds it at the next start, with a progress bar on the screen for up to several minutes,
  depending on how much changed. An update installed by `device.py` is built beforehand. Until 2026-12-23 this also happened without any update,
  because the updater staged the installed version again; fixed, and checked on the 3X.
- After the 3X was without power, search and directions work only once the network has set its clock, half a minute to a minute after it
  starts. Seen on the 3X; until then the phone page says "SSLError".
- No comma connect unless comma's servers are turned on: drives exist only on the 3X and, once `dashcam_sync.py install` has run, on the desktop. The 3X deletes its oldest when it fills up, the
  desktop its oldest copies above 10 GB. The desktop has only the small recording of the road camera, unless you fetch more.
- The 3X's clock runs in UTC until the first desktop copy tells it the time zone. Until then the time of arrival is in UTC too.
- No map and no route following until an offline map file is on the device, or a Mapbox token and a connection. Directions work without.
- A bypass lane is only found where OpenStreetMap has it as a link road, and with a details file on the device.
- An update that needs a newer version of comma's operating system waits until Settings, Whiskers, Setup, Operating System Downloads allows
  fetching it from comma's file server.
- MetaDrive doesn't start headless in this WSL. Upstream's own MetaDrive test is disabled too. `sim_drive.py` replaces it.
- A fine-tuned model has not been through closed-loop training and is not for the car.

## Next, as of 2026-12-29

*Written before the car arrived, and not all reread since: the drives from 2026-12-28 on answer some of it.*

Every idea in the list has been worked through: built, or prepared as far as it goes without the car, his drives or long training runs. So have WhiskersCloud,
the eSIM page and the fork survey. What is left needs one of those, or a decision:

**Repository move:** make a proper standalone `adventure-gpt/WhiskersPilot` repository with full git
history, `main` as default, the installer branch, Actions, issues and a proper README. Keep `upstream` for commaai sync and the old
fork as an archive/redirect.

1. Day zero, in the order of DAY-ZERO.md, and send the logs back. The modes in RESEARCH-LOGGING.md set up its first two drives.
2. WhiskersCloud: it is on unless comma is connected, so the first real drive goes there once the 3X is parked. Look at it.
3. The [parked check](docs/whiskerspilot/PANDA-OPTIONS.md#the-parked-check) of the set speed by button presses, then one curve. Keep Steering After
   Braking: brake lightly on an empty road, let go, then Set, and once more with Cancel.
4. With his own drives: `aeb_check.py` and `hard_brake_check.py` first, then the brake test. Re-run the route evaluation on roads he uses,
   and put his car's own brake delay into `lead_scenarios.py`.
5. AEB: the radar's plug and its wires are known since 2026-12-29, from Hyundai's and Kia's manuals of sister cars (AEB.md, "The radar's plug"). Open: a drive with
   the factory AEB, and who builds the harness.
6. Look in his first logs for how the Sonata's turn signals and blind spot status work.
7. Later: connect the fine-tuning to comma's public world model for closed-loop training. A far-out goal, not a current one.
8. Surround cameras and LiDAR: not started.
