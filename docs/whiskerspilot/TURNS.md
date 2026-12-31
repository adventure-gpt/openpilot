# Corners and tight bends

From the operator's notes of 2026-12-29 (7, 10, 11, 12) and the audit of that day's drives. **Tested on recordings and in simulators. None of it has been driven.**

| Setting (Settings, Whiskers) | Default | What it does |
|---|---|---|
| Slow Down for Your Turns | Off: the operator's choice, 2026-12-29 | Slows down to 8 to 12 mph for a corner on the route, and says "You Turn" there if the car is about to drive straight on |
| Slow Down for a Turn You Signal | **On** | The same without a route: slows down for the next street on the side of your signal, and for a highway exit |
| Finish the Turn You Start | **On** | You begin the turn while your signal pauses the steering, let go of the wheel, and WhiskersPilot steers the rest |
| Try Tight Turns | **Off** | Tells the driving model to turn at such a corner while you signal that way |
| Slow Down Before Tight Bends | On | A little slower before bends that need all the steering has |
| Take Control Only When Needed | Off | "Take Control, Turn Exceeds Steering Limit" only when the car is really about to leave its lane. Off in the release: 0.7 s before the line is too late for a hand |
| More Steering Power Below 40 mph | **Off** | 6.5% more steering torque at low speed. Changes panda's safety code: [PANDA-OPTIONS.md](PANDA-OPTIONS.md#3-more-steering-power-below-40-mph) |

The code: `route_turn.py`, `signal_turn.py`, `bend_speed.py`, `runs_wide.py` and `steering_torque.py` in `openpilot/whiskers`, and "You Turn" in `tight_turn.py`.

## Corners on the route

**What was wrong.** Nothing slowed down for a turn of the route. On one drive the car went toward a right angle at 33 mph, 64 m before it, and the driving model planned to
go straight on. One second after the driver had braked it planned the turn. Of 12 tight turns on that route it made one alone, one it had slowed down for by itself.

**The speed.** The steering motor can turn the wheel far enough only when the car is slow: what it holds was measured in the turns that the car made without a hand. That gives
8 to 12 mph for ordinary corners. WhiskersPilot slows down to it

- in full, with up to 2.3 m/s², once you signal that way or the model's path has a third of the turn in it;
- for the route alone only gently (1.0 m/s², never below 23 mph), and not any more 30 m before the corner. In three of 28 turns of the route the driver went another way.
- after your own gas in front of the turn or in it, the map's corner asks for no less than 21 mph. What the driving model sees of the corner still counts. The next turn begins
  anew.
- It holds the speed through the turn and pulls away once the path is straight again, without a leap.

**It used to brake for turns that were over (mended 2026-12-30).** The rule looked at the map only while it had the speed. When the driver let go of a pedal, it went on with the turn from
before that. On drive 21 it braked at 6:05 for a corner passed 1 minute 45 earlier, at 23:50 in a left turn, and at 23:53 behind it. On drive 23 it did so at 1:59 on a straight road,
four seconds after the turn. He answered with the gas each time, and each press made it forget again where in the turn the car was. Now it follows the route also while the driver has the speed.
Replayed on the full logs with the pedals as they were:

| Drives | The old rule asks for the brakes | The new one |
|---|---|---|
| 7, c, d, e | 43 times | 29 times |
| 21 (19 of its 44 minutes) | 3 times, as on the road | never |
| 23 (3 of its 4 minutes) | 6 times | 3 times, all of them in front of a real turn or in it |

On drive e it had also taken itself to be slowing for the next turn, 759 m ahead, and held the car back for 40 s. Without a pedal both rules ask for the same, except in turns that the map
has some meters too far ahead: there the model's path counts earlier. The new one has not been on the road yet.

**Telling the model to turn.** Slowing down is enough for some turns, as for the one of the complaint, and not for others. The model has an input for "turn left" and "turn right" that openpilot
uses for the turn signal below 20 mph, and that was switched off with a map. Try Tight Turns uses it, 40 m before the corner.

**From a stop: you begin it, the car finishes it (2026-12-30).** `WhiskersFinishTurn`, on. Below 10 mph your signal pauses the steering (Pause Steering on Signal). At a turn of
the route you steer into it. Once the car has turned 45 degrees, you have let go of the wheel for 0.2 seconds, and the driving model plans the rest of the turn, WhiskersPilot
takes the steering back, instead of a second after the signal goes out, with a chime and "Finishing Your Turn". Keep your hand on it and it stays yours.
It doesn't take over with your foot on the brake or while the car stands: you may be waiting for somebody. If it already has the turn and you brake to a stop, it goes on with the
turn when you press the gas, and chimes again. The chime comes with every setting of the chimes. A hand that only lies on the wheel counts as let go: the sensor can't tell the two apart (measured: 50 to 60 of the 150 that
count as steering while the wheel slips back through his hands, up to 140). If you brake to the stop yourself and then turn by hand, Keep Steering After Braking switches off as always, and there is
nothing to finish: this is for when WhiskersPilot itself has stopped at the sign and you press the gas.

Why not all by itself: measured with the route model on recorded pictures of five corners, the car standing 1 to 20 m before them and pulling away with the gas.

| Who turns | Made | Beside his way |
|---|---|---|
| The model alone, not told | 3 of 9 starts | 1.4 to 3.4 m |
| Told to turn (Try Tight Turns) | **0 of 9** | runs wide, or cuts the corner |
| Told only once it rolls with 6 mph | 0 of 9 | the same |
| He does the first 35 degrees and lets go, with the real code | 4 of 8 | three turned 35 degrees too far |
| **He does the first 50 degrees and lets go, with the real code** | **6 of 6** | 0.2 to 2.7 m |

Why half of it and not a third: after he lets go nobody steers for a moment, the wheel goes back, the car runs wide, and the model then makes too much of it. In a simulation without
that moment a third looked like enough (8 of 9). Why 0.2 seconds: in the corners that he drove himself his longest gap between two grips was 0.16 seconds.
Standing 2 m earlier or later decided whether the model made it alone: it begins the turn at the wrong place by a few meters. 6 or 8 mph instead of 11 didn't help.
Not known: how it feels when the steering comes back, and corners other than these. 3 m is a lane's width: be ready to steer.

**At a sign or a light, your gas is the go-ahead (2026-12-30).** With Try Tight Turns on, signal as early as you like: the signal is for the others. The car keeps its lane, stops as
before, and says "Press the Gas to Turn Right, Once the way is clear". When you have looked and press the gas, it tries the turn, however tight it is. Details:

- At a stop sign the gas counts once the car has stood. At a light it also counts while the car rolls up to a green one. A foot that has been on the gas all the way says nothing.
- If the car stands again, as in a queue, it takes the gas again. Rolling along behind another car is no go-ahead.
- Pause Steering on Signal doesn't pause the steering for such a turn. It did, and so a signal at 20 mph and less canceled the turn that it was meant for.
- It needs a destination and the driving model for routes, like the rest of Try Tight Turns. **From a stop, with the gas, it doesn't work yet: 0 of 9 (see below).**

**It makes about half of the turns.** Four recorded turns of the route without a light or a sign, driven again by the real route model from the recorded pictures, with all the car's limits and today's
steering torque. The driver signals 60 m before. A run ends 5 m beside the driver's own path:

| Turn | Slower only (the default) | Told 60 m before | **Told 40 m before (Try Tight Turns)** | Told 25 m before |
|---|---|---|---|---|
| **The turn of the complaint:** right, 81°, 13 m | **Made it**, at most 0.5 m beside the driver's path | Made it, 0.5 m | **Made it**, 1.7 m | Missed |
| Left, 102°, 13 m | Straight on, 8° | Too early, 5 m | **Made it**, 3.4 m | Too late |
| Left, 94°, 14 m | **Too early**, 5 m | Too early, 5 m | **Too early**, 5 m | Made it, 3.5 m |
| Right, 126°, 8 m | Ran wide after 30° | Ran wide after 34° | Ran wide after 34° | Ran wide after 24° |

- **On a left turn it may cut the corner:** at the third one it began about 8 m before the driver did, also without being told. Once the car is slow, the route model turns by itself.
- **The last one is beyond the steering motor:** it needs almost 300° at the wheel, and the motor holds about 120° to 140°. Such a turn stays the driver's.
- **It doesn't wait for oncoming cars.** Slower, it turns left by itself more often than before, also with Try Tight Turns off. With somebody coming, brake yourself.
- So keep your hands on the wheel and a foot over the brake in every one of these turns.

**Why that is off by default.** The model then turns also where it would have stopped. In a recorded left turn lane with a red light it stood by itself 12 m before the line.
Told to turn, it drove through. So it is told only while

- **you** signal that way, as for a lane change: the signal says that the way is clear. A signal that WhiskersPilot asked the car for doesn't count;
- the map on the device knows the corner and has no traffic light there, and no stop sign, or the car has already stood at it;
- the model's own path doesn't stop before the corner;
- the model for routes drives, with the route's map. The usual one doesn't know where the corner is, and telling it has not been tried.

With these the car stopped at that red light, also with the light taken out of the map. **It still can't be trusted to wait for oncoming
cars, bicycles or people.** On a left turn across traffic, signal only once the way is clear, or drive the turn yourself.

**Where the car had to wait, it stopped by itself** in all four recordings and wasn't told to turn: at a red light in a left turn lane, behind standing cars at two other turns, and before a right turn
in which the driver nearly stopped too.

**The turn signal.** Within 200 m or 12 seconds of a turn of the route, your signal that way no longer starts a lane change. At four turns of 2026-12-29 it had, and the car waited for a
nudge into the next lane instead of turning. To get into a turn lane that close to the turn, steer there yourself. Lane changes for the route, if they are on, still come first.

**Without a map the car may stop at the corner.** Slowing down for the turn makes the driving model plan slower still, sometimes nearly to a stand, and without
a map that counts as a stop sign: in simulation 3 of 8 times on 2026-12-29. It then stands until the gas is pressed. With a map that has no stop there, the
model has to plan a stop much more clearly. That rule isn't loosened for turns: a real stop sign at a corner that nobody knows of looks the same.

## Turns without a route

**What was wrong.** On five drives in December 2026 Bryan braked 16 times while WhiskersPilot had the speed. Eight of those were before a turn or an exit that he had signaled:
without a route nothing told the car, and it kept its speed.

**What it does.** The map on the device knows which roads leave ours, and the signal says on which side. "Slow Down for a Turn You Signal" takes the nearest street there that the car
can still slow down for gently, and then does what it does for a turn of the route: about 12 mph, held through the turn. A driveway counts only if there is no street. Never on a
motorway, on a route, or in the first 4 s of a lane change. To the right also not while the camera sees another lane there: that is a lane change (not in home17). You steer, and you brake for other cars. Your gas ends it, and so does turning the signal off.

**Tested** with the real map service over eight recorded drives (330 minutes, `gd_sigreplay.py`): it started 15 times
before a corner. 14 times he turned there, 13 of them within 12 m of the map's place. Once it took the street before the one he meant (30 mph); it can't know that, press the gas. Some 20
more times it began at the corner itself, at walking pace. On highways it never started, through some 40 signaled lane changes. **Never driven.**

**Lane changes in town** (2026-12-31). A signal put in every 2 s along drive 00000021, as if there was no route: with a line on the right and a side street ahead home17 lost more than 3 mph in 6 of 21, now in 2 (`gd_lcsig.py`).
At his 18 signaled right turns the camera was at most 0.09 sure of such a line. **To the left nothing changes, and it can still happen:** on a two-way street the line there is the oncoming lane's, so it tells nothing. Your gas ends it.

**Exits of a highway.** The map gives the curves of the next ramp on each side before it begins, and `SignalExit` slows down for them as "Slow Down for Curves on the Map" does on a
route, with 1.5 m/s² at most. A lane change is signaled as well, so the ramp has to be less than 5 s ahead with the signal on for a second, and behind its beginning it counts only if
the signal was still on there. Before the ramp it also counts only if the car was in the outermost lane when the signal came on, as the camera sees it: of 28 signals to the right
above 45 mph, 5 were for an exit, 4 of them from the outermost lane, where the edge of the road was 3.8 to 5.1 m away with no line in between. Two others came from that lane too, with no exit near. From another lane it slows down once the map has the car on the ramp. Without that,
a lane change right before an exit would have cost 7 to 13 mph on the highway. If the map hasn't seen the car on the ramp 140 m later, it lets go. Over 13 recorded drives (about 400 minutes) it started at two exits, which he took,
1.5 s before he braked and in the same moment, for 33, 28 and 20 mph; he drove 34 to 38, 29 to 31 and 13 to 19. It started nowhere else. Two exits are little proof. **Never driven.**
Not for ramps that begin at a street.

## Tight bends

**What was wrong.** The model takes bends of 40 to 110 m for much wider ones until it is nearly in them. The car went in with 32 to 34 mph, the steering ran out at 2.0 to 2.2 m/s²,
the car ran wide and braked in the bend. The map has the bend 100 m ahead, and is about right in 29 of 41. On two older
drives that nothing here was tuned on it is within a quarter in 14 of 24, and in 6 the road is much wider than the map says: the map alone is not enough.

**The slowdown** needs both: the bend on the map, and at least a third of it in the model's path. Then it slows down evenly, by 0.6 to 1.1 m/s² at most, to what the steering holds.
In the bend the driving model decides again, and pulling out of it takes 1.0 m/s² at most. The real code with the recorded messages of four drives and a simple car:

| 36 bends of 25 to 130 m | Without | With |
|---|---|---|
| Too fast for the steering, in the 20 bends that reached its limit | 2.3 s each | 1.7 s |
| Hardest braking inside those | 1.2 m/s² | 1.1 m/s² |
| Slowest, all bends | 26.7 mph | 25.7 mph |
| Time, all bends | | 0.4 s more each |

**It is a help, not a cure:** in none of the 20 does the time come below the 0.4 s that the audit asked for, because the bend is in the model's path only 30 to 50 m before it. In 8 of the 36 it slowed down by about 1.5 mph for nothing, once by 7 mph where the map has a
radius of 82 m and the road 177 m. Slowing down for the map alone was tried on `whiskerspilot-longfix` and taken back, because it did that in 10 bends.

**Off by default since 2026-12-30.** With the real driving model on 85 minutes of recorded drives there were 21 more slowdowns. Of the 18 that were measured against the real road,
8 were needed and 10 were not, by 3 to 7 mph, mostly where the road is much wider than the map says. No stop was new and none was lost.

## "Take Control, Turn Exceeds Steering Limit"

openpilot shows it as soon as the steering gives all it has and the car turns a fifth less than asked. In 21 places on four drives the steering was at its limit; the alert came four
times. Twice the car never came nearer than 34 cm to the line outside. Now it also waits until the car would be over that line in 0.7 s, or, where no line is seen, half a meter
off the model's path in one second. Those two stay silent, and the two where 6 and 12 cm were left still come. It is also gone after 1 s instead of 2.

New is that it comes at a corner below 22 mph, where openpilot never looked: when the steering has given its most for 0.6 s and the car still turns much less than asked. On eight
recorded drives that is once, half a second before the driver took the wheel there. "You Steer" is no longer hidden behind "Steer Left to Start Lane Change" at such a turn.

## In the car

First in an empty lot, then on a quiet street, one new thing at a time. Hands on the wheel, foot over the brake.

- [ ] **A corner of the route, Try Tight Turns off:** signal 60 to 80 m before. It slows down to about 10 mph. If it doesn't turn it says "You Turn" with one chime.
  On a left turn: does it begin too early? Hold the wheel back if it does, and bookmark it.
- [ ] **Try Tight Turns on**, a right turn on a quiet street without a light, a sign or traffic. It should begin to turn at the corner. Then a left one with nobody coming.
- [ ] **A stop sign:** it stops first and turns only after that, with the signal still on.
- [ ] **Not at a traffic light:** it must not begin to turn by itself.
- [ ] **The bends** where it ran wide: a little slower before them, no shake of the wheel needed, no "Take Control" below 35 mph.
- [ ] **A turn that you don't take:** without a signal it may lose some speed and must pick it up again 30 m before.
