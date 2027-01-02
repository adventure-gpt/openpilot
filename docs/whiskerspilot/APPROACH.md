# Stops, curves, cars ahead and steady speed

Settings, Whiskers, Driving. One rule, `openpilot/whiskers/approach.py`, owns everything the car slows down for, with a switch for each part. Only for
Hyundai with WhiskersPilot's gas and brake. The version before this one drove on 2026-12-29: [what it did](#the-drive-of-2026-12-29). **The changes made after that drive have not been
driven yet.** Their numbers are from the real driving model on recorded video.

| Setting | Default | What it does |
|---|---|---|
| Complete Stop, Then Wait for You | on | Makes a planned stop a full one, stops at the map's stop signs, and holds the car until you press the gas |
| Brake Earlier and Evenly | on | Starts to slow down when the driving model first plans to, at an even pace |
| Slow Down for Curves | on | Slows down before bends that the camera sees, with or without a route |
| More Room Behind Cars | on | 0.35 s more to the car ahead, and slower ones are approached earlier |
| Keep Up Speed | on | On clear road that the map knows, speeds up gently when the model is content with less than the set speed |
| Fewer False Slowdowns | on | Light braking for something far away that neither the map nor the camera explains is only a lift of the foot for the first two seconds |
| Ease Down to the Set Speed | on | Coasts when you lower the set speed or let go of the gas above it |
| Stopping in Normal Mode, in Aggressive Mode | Even, Even | Gentle, Even or Firm: how early a stop at a sign or behind a car begins, and how hard it may be |
| Pulling Off in Normal Mode, in Aggressive Mode | Brisk, Strong | Calm, Brisk or Strong: how quickly it pulls off, also behind a car that drives off, and speeds up. Before, Normal was Calm and Aggressive Brisk |
| Learn Stop Signs (Navigation) | on | Two full stops at a crossing that the map only guesses about make it a stop sign, and one time without a stop outweighs four with one: [what it learns](#learn-stop-signs). Not where the camera sees a traffic light, if Look for Signs and Lights is on ([ROAD-SIGNS.md](ROAD-SIGNS.md)) |
| Why It Slows Down | on | The screen names the reason |

Changes count from the next drive. **Keep Up Speed, Fewer False Slowdowns and the stops at mapped signs need the map details file** ([MAP-DETAILS.md](MAP-DETAILS.md)).
Without it they do nothing, and the rest is slower on open road than the version before.

## What went wrong on the first drives

2026-12-28: 53 miles, 86 minutes of them engaged, all in rain and poor light. That version had Learned Steering and Ease Off at the Steering Limit off.

- **Late and hard at stops.** The model's plan showed the stop 100 m ahead and more, but the acceleration it asked for next to that plan stayed at −0.1 to
  −0.6 m/s², and came to −2 only in the last 40 m. openpilot uses the request, not the plan. At 16 of 20 slow points the driver braked first. The brakes did what they were asked.
- **Nothing on the map there** (the exit of a parking lot, 0x3a 2:52): the model's place moves on by up to 9 m while it only rolls, and the stop follows it. It stood 9 m short before. Where the map has a line, also one it only expects, the stop stays as it was: 0c 1:08 went 14 m into the cross street.
- **Rolling through.** openpilot holds the car only below 0.3 m/s, and only while the model doesn't want to go. The model plans to roll through many stop
  signs: one was passed at 4 mph with a plan that never went below 1.6 m/s. And once the car stands, it goes as soon as the model wants to.
- **Curves.** openpilot's own slowdown for curves starts at 2.8 m/s² sideways and takes off at most 0.5 m/s². The model's plan shows a bend straighter than it
  is: 1.4 to 2.0 five seconds before bends that came to 2.3 to 3.2. The map's curves are off by default, need a route, and the 3X had no details file.
- **Cars ahead.** This car's radar reports no objects, so every car ahead is the camera's estimate. It became sure of slower cars at 35 to 108 m, and once
  took one to be faster than it was: the gap shrank by 80 m while its speed accounted for 48.
- **Too slow on clear road.** The model asked for about 0 while 3 to 7 mph under the set speed. Uphill the car also gave 0.13 m/s² less than asked. In 78% of
  the time without a car ahead and more than 4 mph under the set speed, the bends ahead allowed more.

## What the rule does

**It can only slow the car down**, apart from the three parts at the end of this list. It works on the finished plan, after openpilot has taken the lowest of model, cruise and
lead, so what it asks for counts whichever of them is in charge. At most 2.5 m/s²; more stays with the planner and Stronger Emergency Braking. The braking comes at
1.5 m/s³ and goes at 2. Nothing starts on one picture: six in a row have to agree, and the mildest counts.

- **Even braking** starts when an even slowdown to what the model plans takes 0.6 m/s², and lasts until it takes less than 0.3. Where the map knows the road and has no reason
  there, and nobody is ahead, only a slowdown that the model has planned for 4 s counts in full.
  For a car that stands more than 4 s ahead in town, below 29 mph, the extra braking for it begins at 1.0 m/s² instead of 0.5. At 20 mph that was 9 s before it, and
  the driver pressed the gas five times (drive 00000035). Replayed: 7 s below 10 mph instead of 10.
- **A stop sign on the map** that faces you is stopped at whether or not the model has seen it: from where the stop takes 1.05 m/s² (0.75 on Gentle, 1.2 on Firm), to 2 m before the map's line. Told so
  late that it would take more than 3.2, it is left to the model. Pressing the gas pedal for a second dismisses that sign. Where the road ends without a sign the car comes down to 11 mph. Where the
  look of the roads says that there should be a sign, but no list has one, it only lifts off.
- **At a stop sign it doesn't creep.** Where the map has a stop sign and no light, and the model plans the stop, the car brakes more lightly than evenly while there is room to spare, and
  slightly more than evenly from 1.4 m/s² on (1.1 on Gentle, 1.55 on Firm), so that it doesn't get harder and harder. Below 6 mph the braking falls off toward the line. It plans to stand 1.5 m before the place that the model sees, because the brakes answer late. At a light it still brakes early and evenly, because the light may turn green.
- **A stop** is a plan that comes down to 2 m/s (4.5 mph) or less within 45 m, or to 4.5 m/s at a stop sign on the map. Where the map knows the road and shows nothing, it has to be 1 m/s,
  or 2 m/s on a straight road with the speed going up again behind it: a sign that the map lacks. It is called off above 3 m/s when the
  model wants to go on for half a second, as when a light turns green. Slower than that, the car stops first.
- **Closer to the line at a stop sign** (`seen_line.py`, setting Stop Closer to the Line, since 2026-12-31, never driven). Bryan: "about a meter too far back from the line". On video the bumper stood right at the painted line where there is one (0e 3:45, 4:24), and 2 to 3 m before the crossing road where there is none (0x3d). The map can't tell the two apart. So the car stands before a painted line that the camera sees, at most 1 m farther than the model's place, and 1 m farther where at least three pictures from at most 10.5 m away show the road there, each part of it on one of them, and nothing like a line. From farther away even a bright line doesn't show: until 2026-12-31 that counted too, and at 00000007 6:27 one was missed in 11% of 300 runs with other moments for the pictures, now in none. The nearest look at a line counts. Anything unclear, a stop settled on less than 8 m before it, as after a press of the gas, a car ahead or a light leaves it as it was. In the closed loop with the looks at the real video: 0c 7:16 1.0 m farther, 3d 6:21 0.65 m (there the sign camera's own rule stops 0.9 m before the model, and now follows by up to 1.2 m), 0e 3:45 and 4:24, with painted lines, unchanged. 3d 1:21 stays as it was, too: a sunny seam in the asphalt there looks like a line. Not at night or in deep shade. A worn line that the camera misses would be crossed by up to about half a meter.
- **No jolt at the end of that** (2027-01-02, never driven). At 00000054 3:24 the brakes gave 0.2 of the 0.8 m/s^2 that were asked for at 3.5 mph. The place to stand stays where it is on the road, so the last meter had to make up for it, and the request went from 0.85 to 2.3 at 2.4 mph. Now what the brakes give less is asked for on top below 6.5 mph and down to 1 mph, up to 0.5 m/s^2, and the request has a limit that falls with the speed: 1.2 at 2.7 mph, 0.8 at walking pace (`ROLL_SHORT_*`, `ROLL_END`). With brakes that stay that weak to the end the car stands up to about a meter farther on. Only for stops that go on past the model's place, at signs and at painted lines of lights.
- **No crawl at the end of that either** (2027-01-02, never driven). With 0.45 m/s^2 asked for from 2 mph on, the car came to 1 mph so slowly that the brakes let go, and it crept: 2 s at 00000054 4:24. So from 2.2 mph down it is at least 0.8, as at any other stop, once it can end no more than 1 m before the place (`ROLL_IN`). It stands about 0.3 m earlier for it. See [SMOOTH-STOPS.md](SMOOTH-STOPS.md).
- **And at a red light** (`SeenLine.to_light`, the same setting, since 2027-01-01, never driven). Until then a light was left out, and that is where the car stood farthest back: camera to paint 4.3 m (0000000b 13:14), 5.0 (0000000e 17:43), 6.1 (00000040 2:43) and 5.1 (0000004a 8:54) in the replay of home30, and openpilot really stood at 3.3, 5.6 and 5.1 in three of these. The median of Bryan's own stops at paint is 2.5 m; the bumper is about 2.0 m ahead of the camera. With a painted line that the camera surely sees, from 13.4 mph down and with nobody ahead, the car now goes on to 3.0 m before it, by at most 2.5 m after the model's place: 3.6, 3.7, 4.8 and 3.5 m, and no harder. A road without a line is no reason here, and a line that is gone again gives the model's place back. The car passes that place at a walk, where the model asks for ever more braking; only what goes beyond 1.5 times what its own place takes (`ROLL_ON_PLACE`), or a hint of a car, gets its way at once. 300 tries per line with other moments for the pictures, a third of them lost: at the lights never closer than 2.8 m. At two stop signs whose crosswalk looks like a line from afar it would have been 1.4 m, so a light with such a crosswalk may put the bumper up to 0.6 m over its first stripe. A light whose line is worn stays as it was (0000003a 4:14, 7.3 m).
- **The hold** begins below 0.3 m/s. The screen says "Stopped: Press the Gas to Go". Only the gas releases it; the same line doesn't stop the car again for
  12 m. Braking or canceling turns WhiskersPilot off as always.
- **Behind another car there is no hold**, so stop-and-go traffic works as before. A standing car that the camera loses counts for 3 s more. When it has gone and
  you come up to the line yourself, that is a stop of your own.
- **With the car ahead, not well after it** (`start_behind.py`, not with Calm). On 2026-12-30 the car ahead drove off, ours let go of the brake 0.5 s later, rolled after 1.6 s and had all its gas after 4.2 s; at
  five of six such starts the driver pressed the gas. The lead planner builds the gas with 0.5 m/s³. Now it may be 2.5, up to 1.5 m/s² (2.0 with Strong), but no more than 0.5 above what that car pulls
  with, nor 1.0 for each m/s that it is faster. Only from a standstill to 13 mph, once openpilot has let go of the brake by itself, the model wants to go, and there is room should that car stop again. Everything that
  slows down has its say after it. That start on the bench: 5.6 instead of 3.7 mph after 4 s. Not driven yet.
- **Pulling off behind a car is no stop.** The slowest place of the plan is then the car's own, and that was taken for a line: in a jam the car ahead drove off, ours rolled at 1 mph, braked again and stood until the
  driver pressed the gas (simulated 2026-12-30: 1 of 6 jams; none of 24 with the version before). No stop begins within 1 m, and none is held, while the same car has been ahead for 3 s, is within
  25 m and drives on, with no line of the map before it. It sets off when the model asks for more than 0.3 m/s², and for 4 s after that only the model
  asking for less than 0.1 m/s², or a line of the map within 25 m, makes it stop again. Without a car ahead nothing changes: at a crossing (0e 4:25) a first try would have let the car set off by itself. Nor does the plan's
  slowest place count as a sign on no map while the car brakes with more than 2.5 m/s² for the car ahead: behind highway traffic that braked hard and rolled on it came to a full stop.
- **Curves** are taken at 1.9 m/s² sideways, and wide ones (ramps, highways) with more, up to 2.4 from 250 m of radius on: see [Ramps](#ramps-and-highway-bends-2026-12-30). With a map the bend is the geometric mean of the model's, which is too straight, and the map's, which is too tight: over 62 bends
  that was right on average from 2 to 6 s ahead. Without one the model's own counts, at 1.4 when it is 4 s away. At most 1.5 m/s² of braking, 0.7 far away, and less when the
  car is only a little too fast. The slope of the road here counts for the next second, not for a bend farther on.
- **Cars ahead**: 1.8 s instead of 1.45 with Standard, in the lead planner and here. The speed of the car ahead is checked against how fast the gap shrinks. For the extra
  room alone it brakes with 0.7 m/s² at most, and by 0.35 for each m/s that the other is slower. **Behind a car that stops** it counts on that car to go on braking (from
  0.5 m/s², at most 2), and on its own brakes to answer 0.6 s late, and aims for a place that leaves 1 s of the current speed to spare: firm first, 2.4 at most, then
  gentle. Already closer than 0.2 s more than openpilot keeps, it doesn't pull any more unless that car is faster.
  It begins a little later than an even slowdown would ("a little too cautious", 2026-12-30: 4.6 s behind a car that slowed down it already braked with 0.7 to
  1.1 m/s²): where less than 1.5 is needed it asks for 0.6 of the difference less. Below 11 mph, and where 1.5 or more is needed, nothing changes, nor for a car that has
  been ahead for less than 3 s, nor above 56 mph (from 48 mph on it fades), because there the camera takes a standing car for a moving one at first. Nor less than 2.4 s behind it (fully from 3.2 s on): 2 s behind a car that slowed down gently and then braked hard, the braking
  held back was missing, 2 hits of 12 instead of 1 from 45 mph (simulated). Measured before that limit: the six approaches of that drive
  as simulator scenes: 1 to 9 m nearer at 20 mph, hardest braking 0.05 to 0.26 m/s² more, the 16 scenes with a car that brakes at 1.5 to 6 m/s² within 0.03. Not driven yet.
  Below 2 mph, within 7.5 m of a car that stands, it ends the stop with 0.55 m/s² instead of rolling up with 0.15 to 0.3: on 2026-12-30 that took 2.4 and 3.4 s. Worked out from that drive's log it takes 1.5 s,
  and the car stands 0.5 to 0.9 m farther back. Recorded video hardly shows it.
- **After the gas pedal at a stop sign** it sets off with 0.8 m/s² at most, for 12 m or up to 9 mph, because that press may only be to move up and look. For more, stay on the gas.
- **Keep Up Speed** raises only the model's request, to 0.4 m/s² at most, to 0.7 where 10 mph or more are missing, and to 1.0 below 29 mph where 20 mph or more are (his own foot gives as much, see 2026-12-30 below). It begins at 18 mph, and at 15 where 20 mph or more are missing. It never passes the set speed and never overrules cruise. Of the lead planner it only takes needless braking for a slower car far ahead, see below. Behind a car that is no slower it works from 2.4 s on (4 s until 2026-12-30). **It does nothing unless Since 2026-12-31 (drive 0x3a, 2 to 4 mph under the set speed on hills) it begins 0.7 mph under it instead of 1.6 and grows twice as fast. It only takes a share of the way from the model's request, so that light braking stays, and does nothing in a bend with more than 1.6 m/s² sideways.
  the map knows the next 10 s of road.** Any reason to be slow turns it off: a car or a hint of one, a stop, a curve, a turn within 200 m, a sign, light, yield or crossing that
  the car would have to slow down for, your signal, hand or foot, or a plan that slows down. It fades the more the model objects, so the car settles instead of surging. After you let go of the gas it helps at once instead of after 1.5 s.
  Where the model asks for only a touch less all the time (0f 6:05, an open road, 44 mph set) the car stayed 1 to 1.5 mph under the set speed. Since
  2026-12-31 the push begins there from 0.2 instead of 0.7 mph under it, and is all there from 0.9 instead of 1.6. What the model brakes for with 0.3 m/s² or
  more is left alone as before. Simulated: over 1 mph under it 28 instead of 49 % of the time there, up to 7 points less at five other places in town, none
  worse. Ten recorded stops and the highway are the same.
- **Its push comes and goes gently** (0.4 and 0.8 m/s³). At 0x3a 8:23 a plan that got a little slower took 0.5 m/s² of gas away in one frame. In the closed loop with
  that drive's hills the hardest change fell from 2.2, 1.6 and 1.4 to 1.5, 1.1 and 1.1 m/s³ at the same speed. A car ahead, a stop, a turn or a braking model still ends it
  at once. For anything else the gas fades within about a second.
- **Fewer False Slowdowns** also raises only the model's request, to −0.2 m/s², for 1.5 to 2.5 s, and never one below −1.0 or one for something near.
- **Ease Down to the Set Speed** makes the cruise part gentler, 0.15 m/s² for each m/s too fast.

## Before and after

`3e827024e`, which drove on 2026-12-28, against `80384ce00`, which is installed since 2026-12-29. **Neither column is a drive with the new version.**

**1. The real driving model on the video of two drives,** 25 miles, about 50 minutes. The virtual car goes at its own speed, sees each picture from where it is, and brakes as
measured on this Sonata, hills included. Cars ahead are the recorded ones.

| | Before | Now |
|---|---|---|
| Complete stops, of 13 where the driver came to a stop or nearly | 5 | **13** |
| Hardest braking | 4.0 m/s² | 1.9 m/s² |
| Braking with more than 1.5 m/s² | 32 s | 15 s |
| Braking for nothing (0.5 m/s² or more) | 7, one per 7 min | 4, one per 13 min |
| More than 2.5 m/s² sideways | 34 s | 16 s |
| Clear road more than 4 mph under the set speed | 16.5% | 13.3% |
| Clear road more than 7 mph under it | 8.2% | 7.9% |

Two more places where the driver slowed to a walk are left out: turns that they made by hand, without a route. At twelve of the 13 the car stands from 11 m before to 3 m past
where theirs was slowest, at one 10 m past: a junction without a stop sign on the map, where the driver had taken over.

**2. A second check with its own method,** by another session (branch `whiskerspilot-premium-audit`), 47.5 miles of four drives, the recorded plans at the car's own speed: more than
4 mph too slow on 8.2% of clear road instead of 19.2%, more than 7 mph on 2.1% instead of 7.7%. All 16 stops with nobody ahead complete, instead of 3; hardest 2.3 m/s² instead
of 3.2. Braking for nothing: 1 in 91 minutes instead of 2. Without the map file it is 13, and 22% of the clear road is too slow.

**3. What the driver felt on the first drives:** 9 brakings without a reason in 43 engaged minutes, one per 4.8. Given the same recordings, the rule itself begins 2 slowdowns
without a reason in the minutes engaged; its first version began 10.

**The two methods don't agree on how much is still too slow, 8% or 13%. Both say that it isn't gone.** What is left is mostly the model asking for a little less than nothing for a
long time. Holding the speed against that was tried and taken out again: at stop signs that the map doesn't have, the car then braked later, and one complete stop became a roll at
5 mph. Such light requests are also how the model begins to slow down for a sign that it only half sees.

**Keep Up Speed** was off at first, because it pushed for 32 minutes and in 37 s of them braking came within 10 s. Now, on three drives with 43 engaged minutes, it pushes for 4 minutes,
and in 5 s of those a slowdown follows. The second check still found three places where it added 4 to 7 mph before a bend and then braked with 0.6 to 1.2 m/s².

## The drive of 2026-12-29

`146f568b5`, 20.9 minutes, 4.3 miles, no destination; 7.6 minutes and 3.6 miles of it with the car's own gas and brake. It came to two stops by itself, and both were complete and held until the gas.

| | The stop sign, on a lane without lines | The light | The driver's own 22 stops, median |
|---|---|---|---|
| From | 20 mph, 58 m | 23 mph, 46 m | |
| Seconds of braking | 12.8 | 8.2 | |
| Average, hardest | 0.68, 1.08 m/s² | 1.15, 1.97 m/s² | 1.09, 2.67 m/s² |
| Below 10 mph | 6.1 s, 13.8 m | 3.1 s, 5.8 m | 2.3 s, 4.8 m |
| What he said | "Slow and a little too far back, but just barely" | "Perfect" | |

At the sign he had stood 2.7 m further forward the day before. The model planned the stop from 58 m, and even braking over that much room is so light that the car creeps for half of it.
Around 10 mph this car also gives less than it is asked: 0.5 where 0.8 was asked.

**No braking without a reason in 6.6 minutes of open road.** Both short ones, of 0.4 and 1.4 s, came with the driver's turn signal on, just before he turned.

**Too slow:** more than 4 mph under the set speed for 19% of the time above 11 mph with nobody ahead, by this count, which includes slowing down for and pulling away from stops and turns.
The second check, which leaves those out, says 8.4%. Most of it was picking up speed again after the sign, the light and the turns. On the lane at the end, with 20 mph set, the car
went 14 to 15 and he pressed the gas: Keep Up Speed did nothing below 18 mph.

## What changed after that drive

Measured with the real driving model on the recorded video, the car driving at its own speed. The model of the car's brakes is from its recordings.

| The stop sign, from 20 mph | On the road | `146f568b5`, on video | New, on video |
|---|---|---|---|
| Seconds of braking | 12.8 | 13.1 | 11.3 |
| Average, hardest | 0.68, 1.08 m/s² | 0.67, 0.94 m/s² | 0.69, 1.38 m/s² |
| Below 10 mph | 6.1 s, 13.8 m | 6.1 s, 14.3 m | 4.3 s, 8.9 m |
| Most that the braking lets up | 0.49 m/s² | 0.40 | 0.14 |
| Stands | | 0.1 m further forward than on the road | 1.0 m further forward |

- **The light is the same** in both versions: the same place, 8.4 s, 1.74 m/s² at most. Complete, and held until the gas, at both.
- **One meter was the target.** Bryan: "slow and a little too far back, but just barely", and about a meter was missing. A first version stood 2 m further forward, because the brakes answer late and
  braking later lets the car slip on. So at a sign it now plans to stand 1.5 m before the place that the model sees, takes only a tenth of each new place of the model, and brakes with no more than 1.5 m/s² below
  5.6 mph unless the model asks for more.
- **With other brakes** the stop at the sign stays complete, and the place changes less than before: with 15% weaker brakes 0.6 m further forward (3.2 m in the version before), with 15% stronger 0.9 m further back
  (3.4 m), with an answer 0.3 s late 0.2 m further forward.
- **Were that road 3% downhill,** the car would stand 0.9 m further back than the version before, with 2.49 m/s² at the hardest instead of 2.13.
- **Room to the crossing:** that road has no stop line. By eye on the picture, the bumper stood about 6 m before the crossing lane, give or take 1.5 m. So about 5 m would remain, and about 4.5 m with weak brakes.
- **Yields:** a plan to roll on at 7 mph counted as a stop there, as it does at a light. At one yield the car went down to 6 mph where the driver passed at 19; now to 11.
- **Keep Up Speed** helps at once after the driver's gas pedal. Only unit tests show that: nobody presses the gas in the runs on video. Helping from 12 mph on, for the lane with 20 mph set, was tried and taken back: no faster on 50 minutes of video, and it pushed
  just before braking for turns. **So that lane is still slower than set:** the model itself slows down there, for the narrow road and a bend.

**The two older drives, 51.9 minutes and 25 miles, with the version before and this one:** the car's own 11 stops from more than 15 mph let up by 0.20 m/s² instead of 0.32 (median), and take 8.9 m below 10 mph
instead of 9.8. Everything else stayed: complete at the same 12 of 14 places where the driver came to a stop or nearly (the other two are the turns by hand), 8 brakings without a visible reason (0.5 to
1.3 m/s²), 2.2 m/s² at the hardest, and 13.6% of clear road more than 4 mph too slow instead of 13.7%. **So neither the slow driving on open road nor those 8 brakings got better with this version.**
The counts differ from the table above because this run is longer and has other map data.

## Three questions after that

**1. Too slow after the stop sign.** From 24 to 30 mph took 16 s with 35 mph set: the model asked for 0.1 to 0.3 m/s² and Keep Up Speed was at its limit of 0.4. Since then the limit is 0.7 where 10 mph or
more are missing. On the video of that place, with the version before going as the real car did within 0.4 mph: 28.6 instead of 26.9 mph 5 s after the help began, with 0.5 m/s² instead of 0.3. Where the simulated car also sets off from
the sign by itself, it gains less: 28 mph after 16.9 instead of 17.2 s, and 30 mph after 21.3 s, which the old version hadn't reached by then. On the two older drives,
51.9 minutes on video, it helps with more than 0.4 for 29 s, never above the set speed. Clear road more than 4 mph too slow: 13.6 to 13.1%, more than 7 mph: 8.0 to 7.4%. All else is the same to the digit: 56 brakings,
8 of them needless, 12 complete stops of 14, 15 s of help that ended in braking. The sign and the light of 2026-12-29 are the same too. **Not driven.**

**The unmarked lane with 20 mph set stays slow,** 11 to 15 mph. The model itself plans to slow down there. Helping only while the plan keeps 95% of the speed never came to help; helping
against the plan pushed toward turns.

**The bends at 15:44 to 16:00 and 17:51 to 17:59 need their lower speed:** at the set speed they would pull sideways with 1.5 to 2.4 and 1.4 to 1.9 m/s². Nothing was changed there.

**2. The 8 brakings without a visible reason on the two older drives** were looked at one by one:

| Drive, minute | What it was |
|---|---|
| 3 8:51, 7 12:52 | No braking: the car asks for −0.2 to 0 and loses 3 mph where the road gets steeper by 2 to 3° within a few seconds. The Sonata makes up for a slope by itself, but about a second late |
| 7 8:29 | The same kind of light request, −0.2 to −0.5, that the model makes, with half a second in which it plans to be almost at a stop 60 m ahead. The real car went on at 33 mph |
| 7 1:34, 5:05, 27:27 | The driver slowed down there too, by 9, 5 and 4 mph |
| 7 21:07 | The model takes the stop sign of a side road, beside a crosswalk, for ours, for about a second: 1.3 m/s² |
| 7 27:13 | A parking lot with cars, for half a second: 0.9 m/s² |

They have no common cause that can be taken away. Helping where the road gets steeper was built, tried and taken out: at two of the three places it gave 0.15 m/s² at most and saved 0.1 to 0.2 mph. The last two are the model being careful
where care isn't wrong, and nothing tells them from a real stop in that second.

**3. The two places of 14 without a complete stop have no stop sign and no light,** by the pictures and by the map. At one (3 4:34) the driver turned off a main road by hand, with the turn signal on; at the other
(7 27:46) they parked. The camera for signs has nothing to find there.

## What it can still miss

- **A stop sign that neither the map nor the driving model knows.** With the sign taken out of the map at three ordinary stops, the car crossed the line of two at 4 and
  12 mph and stood 5 m past the third. Two real four-way stops of the first drives were missing in every list: it would have rolled through one and passed the other at 30 mph. They are
  added in the file on the 3X only, not in this repository.
- **A light.** The map has most of them but never their color. The model has to see red.
- **A bend that both draw too wide.**
- **A slower car far ahead, no harder than it takes** (`lead_ease.py`, part of Keep Up Speed). The lead planner takes a slower car for too close at 3 s already. On 2026-12-30 (drive 0000001d) it
  braked with 0.8 m/s² for one 11 mph slower, where 0.3 were enough, and the driver pressed the gas. For a car that a sensor measures, more than 2.4 s ahead (fully from 3.2), it now asks for the braking that
  ends at the usual distance, or behind that car if it brakes to a stop, plus 15 %. On the bench that is 0.68 instead of 0.80, and 0.55 instead of 0.78. From 1.6 m/s² on nothing changes.
- **Earlier and stronger starts behind a car** (`start_behind.py`, not in Calm). On drive 00000021 Bryan pressed the gas at nearly every one. Three reasons, measured on three drives: the lead planner's standstill came
  back and with it the brake (36:25), the car doesn't roll for less than 0.5 m/s², and below 7 mph it gives only 65 to 75 % of what it is asked for. Behind a car that the radar measures it now lets go when that car
  rolls and the model wants to go too, begins with 0.6, and asks for up to 0.5 more, never over 2. All of that only with 7 m of room should that car stop again, and it ends at 3 m/s:
  without these limits ours braked with over 3 m/s² in a third of the cases when that car stopped again with 4 m/s² after 5 s. Bench of 12 made-up cars, with this car's weak first meters: 4 s after
  the car ahead leaves 7.2 instead of 6.1 mph; it stops again with 4 m/s² after 3, 4 or 5 s: 1.94, 2.04, 2.13 on average instead of 1.93, 2.00, 2.02, the hardest 2.3; with 7 m/s² after 5 s: 2.8 instead
  of 2.3, five of 12 over 3 instead of two. No hits. Simulated only.
- **A faster car that cuts in** (since 2026-12-30, never driven). The rule for cars ahead checks the camera's speed by how fast the distance shrinks. While the camera went over to a car that cut in, from 36
  to 26 m, that looked like closing in: 1.8 m/s² at 60 mph for one 2 mph faster, where the lead planner asked for 0.2 (drive 0000001d, 11:41). Now the distance doesn't count where the radar measures
  the speed, or within 1.6 s of a car that the camera says is no slower than ours. In 167 minutes it had spoken five times, none of them with reason.
- **A car that the camera only expects** ahead within 2 s: the easing above counts for it, too. It was 1.5 m/s² at 73 mph for one that never came (39:47).

- **Room for cars from an on-ramp** (`merge_room.py`, setting Make Room for Cars from a Ramp). On drive 00000020 Bryan braked twice for such a car while ours did nothing (22:27, 74:50), and once ours braked with
  1.85 m/s² when it was in (57:47), although the radar had it for 3.5 s by then. Now ours eases off when the road's right edge has just moved out from a shoulder's width, and the radar has a slower car there that comes
  nearer: 0.4 to 1.5 m/s², 11 mph and 10 s at most, above 40 mph. In the full logs of four drives, 199 min above 40 mph, it acts for 7 cars: four came into our lane, for two Bryan braked himself (one of the
  four and one that stayed in the next lane), two did not need it. With the real radar tracker and planner over those recordings, the others as recorded, without and with it: 23:16 hardest braking 0.78 and 0.54
  m/s², least gap 27 and 48 m; 45:25 0.56 and 0.40, 42 and 46 m; 74:51 1.98 and 1.83, 12 and 16 m. At 57:46 it gains nothing (0.43 and 0.54, 36 m both): the newer planner is soft there by itself. At 22:24 it goes
  from 68 to 58 mph for a car that stays beside us; Bryan went to 61. At 49:10 of 0000001d it takes off 5 mph for nothing. It can't see cars beside us or behind. Never driven.
  In WhiskersSim with on-ramps (`worldsim/ramp.toml`) it left 31 instead of 15 m behind a truck and avoided a hit, but for the first of three cars it eased off while passing the last, and that one then came over
  right beside us: now it waits until a nearer car is passed. It also lets go when that car brakes on its own lane to let us by. When it stops at its 11 mph, letting go of the brake takes about 3 mph more.
- **Another car is no braking** (`radard.py`). When the lead went from one car to another in the next lane, as far away but slower, the difference in speed was taken for braking: at 64 mph ours braked with
  1.1 m/s² for nothing (drive 0000001a, 37:16). Now a car 2 m to the side, or 4 % of the distance if that is more, is another one. Once in 195 minutes.
- **A standing or crawling car far ahead on a fast road.** The camera first takes it for a moving one, but the distance it gives falls as it should. Over 38 mph,
  when the camera sees that car clearly slower than ours and the distance says it is slower still, the distance counts, with 3 m/s taken off (`Shrinking` in
  `lead_braking.py`). On all recorded drives that is 5 times in 34 minutes over 38 mph, 4 s in all, each time behind slow traffic, and it calls for 1.6 m/s² at most.
- **A car ahead that brakes very hard.** The camera notices the braking late. Since 2026-12-29 the braking is also read from the car's falling speed (`lead_braking.py`), which
  shows it about half a second earlier. What that speed calls for is then asked for at once, up to the usual 3.5 m/s², and harder braking goes on until our car is as slow
  as one that almost stands: close behind it the driving model puts it up to 11 m too far away. WhiskersSim, camera only, Stronger Emergency Braking on, five
  cars each that brake and accelerate a little differently:

  | Our speed, braking of the car ahead | Before (one run) | Now, closest in five runs |
  | --- | --- | --- |
  | 25 mph, 6 m/s² | hit at 9 mph | 3.0 to 3.5 m |
  | 35 mph, 4 m/s² | hit at 12 mph | 2.1 to 2.5 m |
  | 35 mph, 6 m/s² | not run | 1.6 to 2.5 m |
  | 45 mph, 6 m/s² | hit at 24 mph | 1.0 to 2.1 m |

  **That is a simulator on a dry road by day, and 1 to 2 m is little: worn or wet brakes use it up.** On 15 recorded minutes behind cars in the closed loop the gaps, the
  jerk and the surges stayed the same. One place brakes earlier, where the car ahead really braked. With the car's own camera or radar as the
  source, the driving model's view of the same car counts too, because that camera reports speeds 0.3 s late. **With the radar only if the radar sees that car brake with 0.6 m/s², too, or for what the view falls below the radar's speed.** The view often puts itself right from too
  fast, and that looked like hard braking: on 2026-12-30 (drive 00000021, 40:55) ours jabbed with 2.4 m/s² behind a car that drove steadily. On four drives, 155 minutes behind cars, the rule
  spoke 30 times before and 16 times now: 14 of 17 false alarms are gone, and the 13 real slowdowns are kept, not one of them later. In a simulated repeat of that moment ours brakes with 0.56 instead of 1.28 m/s². No limit was raised. On 171 recorded minutes, 27 of them behind cars, it spoke 8 times: in one
  slowdown that stayed hard for two seconds and in 7 of about 43 ordinary ones, during their hardest part. It spoke 0 times at 162 changes of the car ahead and 0 times
  while crawling. There are only about 2 minutes behind cars at night. Emergency braking stepped in 0 times, as before. It goes on and off with More Room Behind Cars, and needs the camera at least 90% sure of the car.
  Not tried in the car.

**Be ready to brake at every sign and light.**

## What was checked, and what wasn't

These are from the first version, unless they say otherwise. The changes since then went through the cloud's tests, its simulated drives and the two comparisons above.

- **Off means off.** All recorded driving with WhiskersPilot (125 minutes, 84 engaged, 150,174 frames of the driving model) went through the real planner, in the version
  before this and in this one with its switches off: not one frame differs.
- **On the 3X, 2026-12-29, parked:** `80384ce00` built, started twice and ran without a warning. The map reader found the road in 118 of 118 looks on recorded positions, the
  planner takes 5.6 ms of its 50, and with everything running for 30 s the driving model took 44.9 ms and missed no picture.
- **On, it only slows down.** Over the same frames, with Keep Up Speed off, the rule never gave more than the planner handed it, no hold began above 0.3 m/s, and it never
  failed. The plan can still be higher than without the rule for a moment after a slowdown: the planner remembers that it slowed down and picks up speed again, never
  above the set speed.
- Closed loop with cars ahead (`lead_scenarios.py`): the real radard, planner and LongControl, and a model of the Sonata's brakes. Not the driving model. Of the
  [scorecard](RADAR.md#the-scorecard)'s 192 results 37 got better and none worse.
- The whole stack with the driving model, on drawn pictures (`sim_drive.py`), 15 different drives: from 34 mph it stopped 7.2 m behind a stopped car with at most 2.0 m/s², and
  4.4 m behind one that braked to a stop with at most 2.3. It didn't wait for the gas behind either. After the one-stop brake test it stood until the gas was
  pressed, then drove on. When nobody answered "Are You There?" it stopped and stayed. There are no stop signs or lights in those pictures, so a stop at one has only
  been tried on recordings.
- It is no emergency brake. When a stopped car appears 65 m ahead at 45 mph, or the car ahead brakes as hard as it can, it still collides without the radar's
  object reports: at 26.0 mph instead of 26.3, and 26.8 instead of 29.7, one run each.
- Other cars: process replay on 16 recorded ones shows no change by this.
- **Only [the drive of 2026-12-29](#the-drive-of-2026-12-29) is a drive.** The other tables are estimates from recordings, where the car didn't obey the rule.

## The map

Stop signs, lights and the reach of the road need a details file on the 3X ([MAP-DETAILS.md](MAP-DETAILS.md)). Since 2026-12-29 there is one for all of New England,
`newengland.details.sqlite`, 490 MB. `map_details.py` makes one for another area, and `maps.py install` sends it:

```
python openpilot/tools/whiskers/map_details.py area.osm.pbf --center <latitude>,<longitude> --radius-km 60 --out home.details.sqlite
python openpilot/tools/whiskers/maps.py install home.details.sqlite --host <3X address>
```

**The 3X's position is 0.6 to 0.7 s old when it arrives**, measured on four drives. Lines were told about 10 m too far away at 37 mph. Since 2026-12-29 the map reader, the route and the map for the
model add what the car drove in that time (`FIX_AGE` in `navigation/helpers.py`). It is for the 3X's receiver only.

## After a drive

`approach_check.py` gives a recorded drive to the real planner, without and with this, and lists each slowdown with what the car then did, false alarms, and stops
that it didn't see. On the parked 3X or with copied logs:

```
python openpilot/tools/whiskers/approach_check.py /data/media/0/realdata/<drive>--*/rlog.zst
```

## In the log

`whiskersSpeedPlan.approach`: `reason` (even, curve, lead, stop or nothing), `stopping` with `stopDistance`, `holding`, what each part asks for, `curveSpeed` and
`push`. A stop that was missed: look at the lowest speed in `modelV2.velocity` there. A stop for nothing: at `stopDistance` and the picture.

## Two drives on 2026-12-29 with `f4595ebf1`: cars ahead

36 minutes; he was unhappy above all with stopping behind cars. Every slowdown was compared with the logs, and the unclear ones with the pictures.

| What happened | Why | Now |
|---|---|---|
| Nine stops behind cars: weak at first, hardest at the end. At 10:42 1.2 m/s² all the way would have done, and it was 2.6 at 6 mph. The driver's own: 1.7 at 23 mph, 0.8 at 10 | The request followed the other car's speed, not that it was braking. The brakes are 0.7 s behind | Counts on both |
| Those stops ended with a jerk of 4 to 8 m/s³; at signs and lights it is 0.5 | Smoother Stops went off for the whole stop when the car ahead was within 3 s, which it always is | Goes off only when standing 3.5 m behind it would take more than 1.5 m/s² |
| 0.7 m/s² of braking at almost the other car's speed, then gas again (3:27, 5:13, 14:42) | The extra room was used up, so any difference asked for all of it | By the difference in speed |
| 11:36: up to a car that was too close already, then the driver had to brake | openpilot's lead planner allows it | It doesn't pull |
| **Drove over the line of a stop sign** at 4 mph, the driver braked | Half a second of gas 765 m before it counted as waving it through | Only the sign that it is slowing down for. Found and fixed by the release branch as well |
| Gas to move up at a stop sign, then it shot off with 1.65 m/s² and the driver braked | The hold was over, and the model wanted to go | 0.8 m/s² |

**Measured** on the recorded cars ahead, with the planner, Smoother Stops and the measured brakes in a loop; the model's request is the recorded one, corrected for the
changed distance. Of ten stops and slowdowns behind cars nine are at most 0.06 harder than before, or softer; at 11:36 it is 1.4 instead of 1.1, earlier and with
1.3 s of distance instead of 1.1. Braking at 5 mph, mean of seven stops: 1.63 → 1.32 m/s²; at the very end 0.97 → 0.74. The
stop at 10:42: 2.66 at 6 mph → 1.88 at 18 mph, 7 m behind instead of 4.6. Both drives whole: 53 → 49 brakings, 18 → 15 above 1.5 m/s², 5 → 3 above 2.5, 27 → 23 jerks, the same
distance and 0.2 mph less. The installed version in that loop repeats what the car did to within about 0.1 to 0.3 m/s².

**With the real driving model on the video of two older drives** (52 minutes), before → after: four stops behind cars, mean of the hardest braking 1.56 → 1.18 m/s², at 5 mph
1.46 → 0.98, at the end 1.03 → 0.67, least gap 4.3 → 4.4 m. Brakings 56 → 55, needless ones 8 → 6, 21 full stops both times. The stop sign and the light of the first drive
of 2026-12-29 are stopped at in the same place with the same braking.

**WhiskersSim**, 29 scenes on generated roads, before → after: no verdict changed. Behind a standing truck at 45 mph it stops 5.0 m away instead of 1.0. **It still hits** a car
that stands on a 55 mph road (at 28 mph, before 32), one that brakes to a stop with 3 m/s² 1.6 s ahead (8 mph) and one that brakes harder (23 mph), the last two as before: the planner
already asks for about its limit there, and this rule builds up too slowly to add to it. Brake yourself for those.

**Tried after the third drive of that day (`0000000e`, still on `f4595ebf1`) and left out.** Twice the camera gave a car 75 to 115 m ahead far too much speed for 2 to 4 s, and the driver
braked first, at 39 and 51 mph. The present version isn't earlier there. **Be ready for a slow or stopping car far ahead at 40 mph and more.**

- Believing the shrinking gap in full instead of half: over six drives and 2436 moments, where the gap says 3 m/s slower or more, only about 25 to 40% of that was true.
  Braking on it would have caught 1 to 5 real slowdowns, with 1 to 10 needless brakings, about as many or more in most settings.
- Building up at 3 m/s³ instead of 1.5 for a car that brakes hard: at most 0.13 m/s² less at the peak, the same distance at the end.

Built since, and off by default: light braking when the car's own camera sees such a car slow down first. [RADAR.md](RADAR.md#slow-down-for-cars-far-ahead-the-same-camera-but-not-as-the-lead)

**Not solved:** on the wet lane without lines the driving model itself asked for 1.4 to 1.6 m/s² three times with nothing in the pictures to stop for, and the driver used the gas; this rule doesn't
overrule a model that brakes that hard. The car that braked with 2 m/s² 1.5 s ahead at 4:31 still ends in hard braking; more distance (Standard or Relaxed) is what helps. A red light
174 m ahead at 10:57 of the first drive: the driver braked before the model had begun.

To check any drive: `openpilot/tools/whiskers/approach_check.py` as below.

## Bryan's notes of 2026-12-29: too early, too slow, and two signs rolled

**Judged on recorded pictures and in simulation only. Nothing here has been driven yet, and the closed loop with the real driving model is still to come.**

| What he said | Why | Now |
|---|---|---|
| "It rolled through a stop" (0e, 2:57 and 16:13) | Both signs are missing on the map. The model came down to 2.4 to 5 mph there and drove on, and where the map shows nothing only a plan below 2.2 mph counted as a stop | A plan that comes below 4.5 mph on a straight road, speeds up again after that and goes straight on for 6 m is a stop too. Not where a turn of the route is, or the turn signal is on |
| "Slowing down way too early", "creeps up to stops way too slowly" | The model's own light braking from about 60 m on (0c, 2:11: 12 mph with 25 m left), and signs of the map were begun at 1.0 m/s² | On the way to a settled sign the model is held back, unless there is a car ahead, a bend, a reason to brake harder, or it brakes with more than 1.2 to 1.7 m/s² itself. Signs of the map begin at 1.2 |
| "Hates how it comes to a stop" (Aggressive) | The lead planner changes its braking twice as fast in that mode, and stops at signs were hardest at the end | It closes in on a car as smoothly as in Normal. At signs the braking falls off below 25 mph: 0.8 m/s² is left in the last second |
| Likes how Aggressive pulls off, not how Normal does | One switch for both | The four settings above. The rule against crowding a car ahead held back pulling off too, and now starts at 9 mph |
| "Slows a lot in turns, then demands takeover" (0e 12:24, 15:43) | The steering runs out at 2.0 to 2.2 m/s² sideways, with full torque, and the slowdown for curves starts at 1.9 | Unchanged: it needs more steering first. Slowing less before that would run wide |

- **A red light that the map lacks is no sign.** The model plans to stand there, or its plan ends before the car would. Such a stop is braked as before.
- **On eight recorded drives** the new stop rule settles the two signs and nothing else that lasts. Away from signs, stops ask for the same as before: more than 0.1 m/s² different in 6 of 189,000 pictures.
- **The second sign (16:13) was called solved here, and wasn't.** In the closed loop the car crossed the line and stood 6 m past it: the plan bent there until 12 mph, and a car that drove off ahead took the stop
  away. What was done about it is in the next section. Whether the car now stands before that line is open.
- **Tried and taken out:** slowing down earlier where the map knows a bend to be tighter than the model sees it (92 m for 135). It would have begun 5 bends about 3 s earlier, but also slowed by up to 6 mph
  in 10 that the car took without trouble, and Bryan wants less slowing in turns, not more.
- **Not solved: standing cars at a light that just turned green** (0e 22:46, from 51 mph). The camera took them for moving at 41 to 43 mph until Bryan was braking. The car's own camera may know better:
  "Slow Down for Cars Far Ahead", off until a new drive has been measured.

**What a review of the later braking found the same day**, all in simulation with a simple car and a made-up model:

- When the map said for a moment that it doesn't know (a bad GPS fix, no road matched), a sign ahead was dropped at once. Braking later left no room for that: from 30 mph, lost for 2 s, the car crossed the line at
  21 mph. Such a message now changes nothing. The last map counts down for 3 s, and then goes. A sign that the car brakes for already stays for 8 s.
- Where the model rolls at a crossing that only should have a sign, a certain sign farther along the road set the line, up to 300 m away. Now only one near where the model is slowest does.
- A car that crossed in front of ours as it came to a stand ended the stop, and ours could drive off by itself. A car over the line no longer counts; one that stands in the queue before the line still does.
- With 1.9 m/s² (Firm) the car stood up to 2.7 m past the line, as its brakes give less than asked. Now 1.65. All three stand 2.3 to 2.9 m before it.
- **Snow:** with 1.5 m/s² of grip the car stood 3 to 4 m past the line. How that is handled now: next section.

## The audit's notes of 2026-12-29: the last 40 m, a tap of the gas, the second sign

**From the closed loop on recorded video, recorded pictures, WhiskersSim on generated roads and a simple simulation. Not driven.**

| Note | Now |
|---|---|
| 0.4 s of gas cancelled a stop at a sign (0e, 17:11) | A press under a second leaves the stop, below 7 mph within 10 m of the line (there under 1.5 s, since 0000003a, 2:58, and no gas is given on the way that is left if stopping there already takes braking), and at any speed for a sign on the map. **Any other stop ends with any press**: it may be a mistake |
| A sign that no map has, and where the plan bends or a car drives off ahead (0e, 16:13) | A plan whose slowest place stays put on the road for 10 m while the car comes closer is a line, if the plan is straight within 6 m of it. A car past the line that drives off doesn't take the stop away |
| The last 40 m took too long | It begins later than evenly, brakes firmly once, and eases off from 6 mph |
| As on Gentle for ten minutes after the wipers, also in warm rain | Only with the wipers on at 3 °C or colder, and for 30 minutes after. And, as before, begins earlier once the brakes gave clearly less than asked |

In the closed loop with the real driving model on the recorded video of drive 0e, neither missing sign on the map. The place is from the bumper to the line:

| Sign | Stands: `70238cbd3` | `0f35ae7ef` | `d4a739a84` | Hardest braking: `70238cbd3` | `0f35ae7ef` | `d4a739a84` | Below 10 mph, first and last |
|---|---|---|---|---|---|---|---|
| 2:31 | 3.8 m before | 2.1 m | 2.6 m | 0.85 m/s² | 1.66 | 1.36 | 13.6 → 5.6 s |
| 2:57, on no map | 2.2 m before | 3.2 m | 3.9 m | 1.11 | 2.00 | 1.38 | 6.1 → 4.2 s |
| 3:57 | 0.4 m before, then crept over it | 1.2 m | 3.0 m | 1.48 | 2.20 | 1.64 | 4.0 → 3.8 s |
| 16:13, on no map | doesn't stop, 7.5 mph at the line | 0.7 m | 1.5 m | 2.10 | 2.53 at 5 mph | 2.36 at 7 mph | 3.1 → 2.9 s |

- **Why `0f35ae7ef` braked hard at the end:** the slowest place of a plan that rolls lies some 3 m past the line from far away and comes nearer in the last 10 m, and the brakes give 0.3 to 0.5 m/s² less than asked.
- **A sign 8 m too far on the map (16:13):** 0.2 m before the line. `70238cbd3` stands 3.9 m past it. 8 m too near: 0.6 m before, but 7.6 s below 10 mph. At the right place: 1.7 m before, 1.63 m/s².
- **Other drives,** parts of 7, 0c, 0d, 0e and 0f, looked at once after the values were chosen on 0e: 31 full stops instead of 28, none lost, and no needless one that `70238cbd3` doesn't have.
- **A needless stop in a tight bend:** `d4a739a84` stopped at a corner by a house (0e, 2:20, as `70238cbd3` did) that was driven at 10 mph. Where the map has a bend under 40 m of radius and no line within 25 m of it,
  a plan that only rolls is no stop any more, and braking evenly is only for the speed that gives 1.2 m/s² sideways. In the closed loop the car now takes it at 5.9 mph; the rest is the model's own braking.
  A junction where the road bends (drive 7, 27:03, driven at 10.8 mph) is taken at 11.5 mph instead of 8.0. **Without a map the rule can't help:** there both versions still stop at 27:03, and drive 7 was recorded without one.
  A run on drive 7 in the closed loop needs a map filled in afterwards; the log of each run now says in how many frames there was a map and the rule was at work.
  **The price:** a real sign in such a bend that no map has is left to the model. The 8 recorded drives looked through have 7 real stops in or right at a tight bend. The map has the line at 6. The 7th is a real stop sign
  (drive 7, 1:47, a way out of a parking lot): the model plans to stand there, and the car stops as with `d4a739a84`.
  **The next sign** (0e, 2:31) takes 7.2 s below 10 mph instead of 5.6: without the stop 60 m before it, the car arrives there rolling at about 10 mph.
- **Not solved: 16:13 still ends firmly,** as the sign is settled only 20 m before the line, and 2:57 stands further back than wanted.
- A line that the model has 2 m too far until 8 m before it: 0.2 to 0.7 m before the line in the simple simulation. If it stays 2 m too far to the end, the car stands 0.4 to 1.2 m past it.

The real driving model on a generated road with `0f35ae7ef`, a sign that the map has, 130 m ahead, Even:

| | 25 mph: `70238cbd3` | now | 35 mph: `70238cbd3` | now |
|---|---|---|---|---|
| Below 10 mph | 4.6 s | 3.9 s | 4.8 s | 3.8 s |
| Speed 20 m before standing | 15 mph | 17 mph | 15 mph | 17 mph |
| Hardest braking | 1.28 m/s² | 1.49 m/s² | 1.26 m/s² | 1.56 m/s² |
| Stands before the line | 2.2 m | 1.7 m | 2.3 m | 1.9 m |

- **Not later than this:** beginning 0.3 m/s² later gave 3.5 s, but up to 1.8 m/s² at 11 mph. With brakes as weak as measured it asked for 2.2 to 2.5, all it may, and with 1.5 m/s² of grip it stood 5 to 7 m past the
  line. Now it asks for 1.7 to 1.9 there, and stands before the line with that grip too.
- **Away from signs nothing changed:** on 99,775 recorded pictures of the drives 0c to 0f no request differs by more than 0.07 m/s². The two signs that no map has are settled 36 and 18 m before.
- **Snow without the wipers on can't be known** until the brakes gave less than asked once. On snow or ice choose Gentle.
- **A model that only slows to 8 mph** where the map merely expects a sign is still not stopped for.

## What only the car can answer

0. **Stops behind cars, new since the two drives above:** is the braking early enough but not too early, is the end soft, and is 5 to 7 m the right distance?

1. **First: the stop sign of 2026-12-29 again, foot over the brake.** Does it come up to it without creeping, stand about 1 m further forward, still before the line, and wait? The complete stop,
   the hold and the release by the gas worked on that drive.
2. How long the Sonata holds the car. Its own system may let go or set the parking brake after some minutes. **Keep your foot ready at every hold.**
3. At a light: it also waits after green. Is that right, or only wanted at stop signs?
4. Slow traffic: no hold behind a car, and no "Press the Gas" in the middle of a queue.
5. Whether the braking feels early or too early, and curves right or too slow.
6. In good light and dry weather, how often it stops for nothing.

## Learn Stop Signs

At a crossing where the map only expects a sign, two full stops with nobody ahead make it one for this car (`openpilot/selfdrive/navigation/known_stops.py`).
The reason may have been a red light that is on no map. Then the car would brake at a green one, with the camera setting off as it is by default. So:

- One time without a stop outweighs several with one: it takes four stops for each.
- **The gas pedal is a correction.** Pressed while the car slows down for a learned place, it counts as a time without a stop, however slow the car
  already was. Not after the car stood at the line, and not when you drive by hand.
- That the car stopped by itself where it had learned to stop counts as nothing, or a mistake would confirm itself. A stop that you make there counts.
- After ten stops or ten times without, both numbers are halved, so that a few odd times in years don't make a real sign uncertain for good.

What that is worth **comes from a simulation, not from drives**, and its shares are assumptions: the light is red at 30 or 50 of 100 visits, the driver
always corrects the car, half of the time late, and stops fully at 80 of 100 visits to a real sign, with 1 of 100 taken for driving through.

| | Before | Now |
|---|---|---|
| Stops for a green light, in 100 visits | 2.7 or 6.7 | 0.4 or 0.7 |
| Slows down for a green light, in 100 visits | 2.1 or 4.1 | 0.7 or 0.5 |
| Visits until a real sign is certain | 2.5 | 2.5 |
| Real sign certain, share of 100 visits | 98% | 94% |
| The same, of 600 visits | 83% | 94% |
| The same, of 100, if you often roll through faster than 9 mph (5 of 100, and 50 full stops) | 87% | 61% |

## Ramps and highway bends (2026-12-30)

"There was at least one turn it slowed for that I would have preferred it not slow for." The likely one, an interchange (00000021, 10:24): from 63 to 52 mph, and then the
driver's foot on the gas for ten seconds, up to 68. Two rules braked, both with more than 1 m/s²: the one for curves on the map (`map_curves.py`), and the one for bends in the camera's
plan, which takes the map's word for how tight they are. A badly drawn point had made 118 m of radius out of 300, which `road_ahead.py` no longer falls for. But
with 300 m both would still have slowed to about 55.

Both allowed 1.9 to 2.0 m/s² sideways in every bend. That suits a corner. A ramp is built for more: it is banked. In nine of ten bends that day above 45 mph
the bank took at least 0.5 m/s², and on this ramp 0.6 of 2.0. So from 120 m of radius on (35 mph) both allow more, and most from 250 m on (55 mph). Not with the wipers on
near freezing, nor for half an hour after.

**How much more, mended on 2026-12-31.** At first it was 0.5 everywhere, and the bank came on top of it. On a flat ramp of 300 m in WhiskersSim that was too much. Now the map's
rule, which can't know the bank, allows 0.25 more. The camera's rule allows 0.5 more for what is ahead, and where the car is only the bank that it measures.

| Flat ramp of 300 m, set to 65 mph, three cars | Before 12-30 | 0.5 everywhere | Now, by constants |
|---|---|---|---|
| Enters it with | 54 mph | 58 to 61 | 57 to 58 |
| Steering above 0.9 of its power | never | 4.0, 5.3 and 0.7 s | 0.7, 1.1 and 0.8 s |
| Nearest to a line | 0.33 m | 0.19 m | 0.28 m |

| Steering, that day's drives | Full power at, on flat road |
|---|---|
| 20 to 30 mph | about 2.2 m/s² |
| 30 to 40 mph | about 2.6 |
| above 50 mph | about 2.8 |

The recorded moments again, with the car's own speed: on the ramp it brakes with 0.8 m/s² for about a second, from 62 mph toward 58 (1.5 and 1.2 down to 52 before; the driver took it
with 57 to 60), and not at all at an interchange that it had slowed for from 67 to 59 mph (0000001d,
13:37). The slowdown for a 16 mph corner at the end of a ramp (00000021, 22:34) is as before. **Not driven yet.**

## A free road, far under the set speed (2026-12-30)

The car ahead turns off, 45 mph is set, and the car stays slow: in the simulator (home13) it gained 0.6 m/s² from 16 mph, and in one of six runs it stayed at 17 mph, because
Keep Up Speed began at 18. On five drives his own foot gave 1.0 m/s² in the middle from 18 to 25 mph with nothing ahead, 1.1 from 25 to 35, 0.8 to 50 and 0.7 above;
openpilot gave 0.3 from 18 to 25 (only 9 s of it). So where 20 mph or more are missing the push goes up to 1.0 m/s² below 29 mph, and begins at 15 mph. All reasons to stay slow count as before.

## Far behind a car in a queue isn't the first row (2026-12-31)

Complete Stop, Then Wait for You held the car wherever nobody stood within 10 m. Stopped 11 or 16 m behind the car ahead, it stayed when that car drove off, until the gas pedal: 2 of 8 simulated stops in traffic.
On five real drives 4 of 17 stops behind a car were over 10 m. Now the car it drove up behind, standing up to 25 m ahead, is a queue, unless the map has a stop sign, a light or another line between them. Before a stop sign or a light of the map it is one up to 45 m ahead, also while ours still rolls: simulated on 0e 24:30 ours stopped 34 m behind a car at a light and stayed there when the queue drove off. Now it closes up slowly and leaves with it. Never driven.
A car on the other side of a crossing doesn't count when openpilot was engaged while standing. Never driven.

The recorded moments again, with the car's own speed: on the ramp neither rule brakes any more (1.5 and 1.2 before), nor at an interchange that it had slowed for from 67 to 59 mph (0000001d,
13:37). The slowdown for a 16 mph corner at the end of a ramp (00000021, 22:34) is as before. **Not driven yet.** On a flat bend as wide as a ramp, 2.5 m/s² would take
nine tenths of the steering's power: that hasn't been seen on the road.

**Speeding up toward the ramp (2026-12-31).** The recorded car did 58 to 63 mph there. Left alone it would have been faster: with 65 set and nobody in front of it, it went from 61 to
64 mph with the ramp in view of the map, and then down to 56 with 1.5 m/s². The ramp is good for 57. Now a slowdown for a curve on the map also begins when the car speeds up and would
have to brake for that a moment later, and it counts the way that is gone until it brakes, and until it has let go of the brake again. What it slows down to, and what is too little
to slow down for, is as before.

| `audit/tomorrow.py` and `test_map_curves.py`, a virtual Sonata | Before | Now |
|---|---|---|
| The interchange of 0x21, from 10:06 on: hardest braking, fastest, slowest | 1.47 m/s², 63.8 and 55.8 mph | 0.86, 62.5 and 56.5 |
| 1008 approaches (radius 40 to 400 m, 25 to 70 mph, known 80 to 400 m before): braking of more than 1.2 m/s² | 312 | 184 |
| More than 1 m/s too fast where the curve begins | 184 | 170 |
| Slowdowns that weren't there before | | 0 |

**Not driven yet.**

## The set speed and the car's own speedometer (2026-12-31)

Set to 70 to 80 on a free highway, the dash and the driving screen showed 1 mph more half of the time and 2 more in 45 % of it. Nobody had complained; the audit measured it over four
drives. The set speed was held by the wheels, the Sonata's speedometer shows 2.8 % more than them, less half a mph, and by GPS that is still 0.8 mph too much at 65 to 80 mph.

With **Set Speed as on the Dash** (`dash_speed.py`, on by default) the planner learns that difference while driving and holds that much less. The number on the screen stays what the
driver has set. It can only make the car slower, by 5 % at most, and does nothing on a car whose speedometer shows no more than the wheels.

| Dash minus the set number, average, settled above 50 mph | Recorded | With it, computed over the same drive |
|---|---|---|
| 0x1d, 10 minutes | +1.8 | 0.0 |
| 0x20, 10 minutes | +0.8 | +0.1 |
| 0x21, 5 minutes | +1.3 | 0.0 |

It has learned most of it after 40 to 80 seconds above 30 mph. In the virtual car of `test_dash_speed.py` the dash then shows exactly the set number at 40, 65, 70 and 80 mph, without
hunting for it. The car is 1 to 2 mph slower on the highway than before with the same number. **Not driven yet.** How the car's own cruise control does it isn't known: no drive with it
was recorded.

## Steadier behind cars on the highway (2026-12-31)

Over 104 recorded minutes behind cars above 45 mph (five drives) the car swayed as much as the car ahead, 0.45 against 0.41 mph (what is slower than 20 s taken out), with 1.3 changes
between gas and brake a minute that can be felt. It sped up after every little gain of that car, and had to brake for the next loss.

**Steadier Behind Cars** (`steady_follow.py`, on by default) limits the gas to what takes the car to the average speed of the car ahead over 8 s and to the usual distance. It never
brakes, never brakes less and never asks for more. It lets go when that car really drives off, with much room, with a turn signal, and below highway speed.

**Not while we catch up** (2026-12-31, not in home17). Clearly slower than the car ahead, after a bend, a merge or a needless slowdown, the limit held the car back: at 65 mph behind one that drives 8 mph
faster 0.46 m/s² of gas instead of 0.79, and 11 s to its speed instead of 6. In 112 recorded minutes behind cars on the highway the driver pressed the gas 13 times, once in such a moment (drive 00000021, 10:31).
Now the limit fades out from 0.6 to 1.8 m/s below that car's average: 0.79 m/s² and 6 s again, 12 mph slower 13 -> 8 s (7 s without the setting). Behind the 60 recorded cars it stays calm, 0.35 changes between
gas and brake a minute instead of 0.70 without the setting. If that car then brakes to a stop with 5 m/s², ours stops 3.8 m behind it or more with Stronger Emergency Braking, as without the setting.
With the usual 3.5 m/s² it can touch, as without it. Simulated, never driven.

The 60 recorded cars ahead, followed by the real planner in `lead_scenarios.simulate`:

| | Without | With |
|---|---|---|
| Our speed sways, theirs 0.42 mph | 0.40 mph | 0.31 mph |
| Changes between gas and brake a minute | 0.74 | 0.35 |
| Hardest braking | 2.39 m/s² | 2.27 |
| Gap, average / least / most | 2.05 / 1.12 / 2.73 s | 2.18 / 1.12 / 2.73 s |
| The car ahead goes from 45 to 65 mph in 15 s: at its speed after, largest gap | 16 s, 2.1 s | 15 s, 2.3 s |
| From 55 to 63 mph | 8 s, 2.0 s | 8 s, 2.2 s |
| From 60 to 64 mph | 6 s, 2.0 s | 14 s, 2.4 s |

**Not driven yet.** The driving model's own wish isn't in that simulation. A little more room behind cars may bring a few more cut-ins.

## Steady speed on hills (2026-12-31)

On 0x3a he was 2 to 4 mph under the set speed on hills. The car finds the gas for a slope by itself, but about 1.2 s late: over twelve drives, what it did besides the request was 1.2 s times
the change of the slope per second (fitted on three of them), and next to nothing on a steady slope. **Steady Speed on Hills** (`hill_speed.py`, on by default) asks for that much while the slope changes,
0.5 m/s² at most, 80 % of what was measured, and never makes firm braking weaker.

More than 0.25 m/s² off the request, worked out from the recordings: 0x3a 20 → 8 % of the time, 0f 20 → 7, 0c 13 → 4, 07 10 → 4, 0e 9 → 5, the highway drives 1 or less before and after.
In the closed loop with the measured lateness, the most above the set speed: 0c 10:00 2.7 → 0.5 mph, 0x3a 8:20 1.4 → 0.4. How far it is below it on a climb changes less: there the driving model asks for little.

**Driven on 0x40 and 0x41** (2026-12-31, 6 min with it on): about 11 and 16 to 18 % of the time still more than 0.25 m/s² off the plan, worked out 14 and 27 without it.
What is left comes too late: a request takes 0.6 s to reach the wheels. The driving model sees the change of the slope 0.6 and 1.2 s ahead with a correlation of 0.78 to 0.97 and the right
size (0.88 to 1.03) on nine drives, so the rule now asks 0.8 s ahead of the slope, 1.5 times what the car lacks over 0.9 s. Without a fresh model message it does what it did before.

More than 0.25 m/s² off the plan, worked out from the recordings, without it → as driven → with the view ahead: all nine 14.5 → 9.5 → 7 % of the time, 0x3a 27 → 17 → 9, 0x41 27 → 18 → 11.
Closed loop with the lateness as measured, 14 hilly stretches of 07, 0c, 0e, 0f, 3a, 3d, 41: most over the set speed 1.0 → 0.43 → 0.26 mph on average, and all ups and downs of the speed
together 8.5 → 6.5 → 5.6 mph. How far it is under the set speed on average stays at 0.4 mph: there the plan asks for little.

**The view ahead is not driven yet,** and the closed loop takes the car's lateness from the same drives.

## Red lights after a bend, and brakes that give less (2027-01-01, drive 0000004a)

- **8:36, a red light after a bend:** braking evenly for the bend ended where the plan for the light got so slow that it counted as a stop, and the stop began 1.5 s
  later: 0.6, 0, then up to 1.7 m/s². With a red light that the camera is sure of (`SeenLights.stops()`, within 60 m past the plan's slowest place and told in the last
  second), the braking that is already there now goes on until the stop takes over. It never adds any, never more than stopping evenly takes, and it ends at once when
  the light turns green, a car is ahead or the camera is no longer sure. Nothing changes with Look for Stop Signs and Lights off.
- **5:24, a stop sign:** the brakes gave 0.5 m/s² less than the 1.0 asked for from 10 to 6 mph, and what was missing was made up for only above 1.2 (`SHORT_ASKED`).
  Now from 0.8. At 30 other recorded stops the largest change of the braking asked for was 0.13 m/s².
- **The chime at 8:44** came because the camera told one light twice, 43 and 14 m ahead. A light that turns up short of one already known no longer warns while
  WhiskersPilot itself brakes enough for the known one. The price: two real red lights less than 40 m apart, the nearer one seen last, count as one for the warning.
- Replayed on recorded logs with a virtual car, not driven.

## Needless braking on the first drive with home32 (2027-01-01, drives 0000004c and 0000004d)

Replayed on the recordings with a model of the car's brakes. Never driven.

- **"Slippery" by mistake:** when the brakes give much less than asked, the car takes the road for slippery and stops earlier and softer. It also did that while the
  brakes were only building up, at 1:24 and 2:38, and kept it for the rest of the drive: every stop then took at most 0.8 m/s² on its own and began far too early.
  Of six such moments in 523 recorded minutes, five were the same mistake and one can't be told. The new rule has none of them. Now both the request and the brakes have to be steady for half a
  second. One good braking clears it, whoever brakes, and it ends after 15 minutes. On snow the next stop after a slide still begins earlier.
- **The stop sign on the hill, 6:25 to 6:49:** mostly the same mistake. Braking now begins some 60 m before the sign, not 170. On a steady slope the car holds the braking
  that is asked within about 0.1 m/s², so there is no separate rule for hills. Where the slope changes, it still slows down more or less than asked for a second.
- **A sign that the map only expects**, as where the road ends: the camera's rule no longer brakes early for it by itself and then lets go again. Changed again on the same day, see below.
- **A red light that seemed 10 m ahead:** a car stood at 35 m, just before the map's line. Now a car that stands there shows that the line is no nearer.
- **Last meter:** the brakes come back twice as fast when the car hardly slows down. That is little. With more, the car grabs again as it comes to rest.

## Stop signs on the first drive with home34 (2027-01-01, drive 0000004f)

Replayed on the recordings with a model of the car's brakes. Never driven.

- **A hot stop sign, 7:26:** 32.7 mph uphill, the map expects a sign where the road ends, and the camera saw it from 109 to 79 m before a bend hid it. Home34 had the camera's rule wait for
  1.4 m/s² at such a sign, so it began 2 s late, and let go when the camera lost the sign. Now it begins with 0.9 again, and once the car brakes for a sign that map and camera had together,
  its place stays for as long as the map still expects one there. In the replay the car brakes evenly with 1.0 to 1.2 from 110 m on, where home34 needed 3.5.
- **Short of a stop sign, 1:28:** the camera showed room for 1 m more, but a car on the crossing road, 19 m ahead, took that back, and the brakes clamped. Now only a car within 6 m of the place to
  stand does (`ROLL_ON_CLEAR`). Lights are as before.
- **Farther without a painted line:** where the camera also has the sign, up to 2 m after the model's place instead of 1 (`NO_LINE_SIGN`), never past the place for the sign, and only if the pictures
  showed 5 m of road there without anything like a line. In the replay that is 0.8 to 1.4 m more at 1:28. Of 104 recorded stops seven end 0.2 to 1.1 m farther on, and none earlier or harder.
- **The sign of 0000004c 6:31 again:** it now brakes for it with 1.0 to 1.25 from 30 mph on, where home34 came to 3.5, and stands 0.8 m farther on.
- **Not better:** the last 2 mph take as long as before or up to 0.4 s longer. Where the model's place moves on by 2 to 3 m near the end, as at both of these signs, the brakes still let go at
  3 mph until 3 m are left, and the car rolls for some seconds. A red light whose line the camera sees late (2:21) is as it was, and there a car on the crossing road still takes the longer stop back.

## A learned stop, and a learned turn the other way (2027-01-01, drive 00000051)

**4:18, a stop sign without a line:** the car stood 2.2 m before the learned place, and Bryan drove on by 1.5 m. The camera's place for the sign was 1.7 m after the model's, but one look of nine had something
like a line 1.3 m after it, and that ruled out going farther (`seen_line.py`). Where the car has surely stopped before, and that place is more than 1 m farther on as well, a single look no longer
does. The car goes on to the nearer of the two places, by 2 m at the most, and stays before anything that was seen twice. Replayed, it stands 0.7 m farther on, without braking harder.
The learned place alone isn't enough: GPS moved it by 2.7 m on the way there.

**16:44, a turn to the right:** the car had turned left there on three drives, and braked with up to 2.0 m/s² for that turn's 13 mph, while he signaled to the right. Now a learned turn at a junction
ends with a signal to the other side, and a bend to the other side on the camera isn't taken for it. Replayed, the car comes down to 17 mph instead of 11, and asks for 1.3 m/s² instead of 1.8.
