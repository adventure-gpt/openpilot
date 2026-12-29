# How the driving feels, third look, 2026-12-29

An independent look at drives 0000000b to 0000000f and at the newest candidate, by one question: what would feel wrong to a person? The operator's 23 notes of the day are the
yardstick, not our numbers. Times are drive and minute:second of the video. Nothing was installed. Nothing here has been driven with the candidate.

**Versions.** In the car: `70238cbd3`, not driven yet. Driven: b `146f568b5`, c, d and e `f4595ebf1`, f `fb8da624c`. Candidate: `whiskerspilot-longfix` `1684039de` (16:02), also `04ee9abf1`
and `b6dc46d17` before it. Steering: `whiskerspilot-latfix` `74d4111ce`.

**Kinds of evidence.** *Measured*: from the car. *Loop*: the version's stop rule drives a simple car over the recorded approach, with what the driving model said then. It repeats the
recorded stops to 1 to 2 mph. The model can't react to the new speed in it, so small differences prove nothing. *Planner*: the version's own planner behind the recorded car ahead.

## In short

- **The installed version will feel the same as f4595ebf1 at stop signs.** In the loop its stops are identical. Notes 1, 2, 3 and 9 are not mended by what is in the car.
- **The candidate is safer and worth having for the signs. It is not yet the feel he asked for.** It stands at both signs that were rolled. But it creeps as long as the installed
  version, stops behind cars as before, and changes nothing in turns.
- **What he disliked most is turns, and nobody has a fix in a candidate.** He shook the wheel exactly three times in five drives. All three came 2 to 6 s after a tight bend.
- **"Premium" is not a word for this build.** In the 27 engaged minutes of drive e he nudged the wheel 53 times, one every 30 s, pressed the gas 27 times and braked 9 times.

## What to fix first

| | What | Note | Owner | In 1684039de |
|---|---|---|---|---|
| 0 | Never roll a stop sign, also after a short tap on the gas | 3 | longfix | signs yes, the tap no |
| 1 | Tight bends: more steering and the slowdown before the bend, **together** | 7, 11, 12, 18, 19 | latfix with longfix | no |
| 2 | Turns of the route: slow down for them, and say so when it won't turn | 10 | longfix, latfix | no |
| 3 | The last 40 m of a stop: carry more speed, then brake once | 1, 2, 5, 9 | longfix | half |
| 4 | Behind cars: Aggressive stops, and cars seen late from 40 to 50 mph | 4, 6 | longfix | no |
| 5 | Pulling off by itself, promptly | 4, 5, 17 | longfix | settings are there, not proven |
| 6 | Braking and dawdling for nothing | 14 to 16 as the bar | longfix | no |
| 7 | Roads without lines | 8 | latfix | not looked at there |

## 0. Stop signs

- **Rolled, no car ahead, not on the map** (measured): e 3:00.8 at 3.7 mph, e 16:13.9 at 3.5 mph. Loop: `70238cbd3` rolls both again (3.7 and 3.3), all three candidates stand. At
  16:14 it still brakes with 2.7 m/s² at 11 mph, because the place is only settled 6 m before the line. Safe, not nice.
- **A tap on the gas cancels the sign.** e 17:11 to 17:14: at 3 mph he tapped for 0.4 s, the stop was gone, the car went on by itself and he had to brake at 2 mph. c 3:33 was the
  same. `Approach.reset()` in `1684039de` still treats every press alike. Wanted: a tap below 6 mph before the line moves the car up, and it stops again at the line. Only a real press
  (1 s, or past the line) dismisses the sign.
- The review of every drive now finds such places without the map ("slowed to a crawl and drove on"). On b to f it reports exactly these two and one behind a car.

## 1. Tight bends: the thing he complained about with his hands

**His shakes** (measured, all in e, none in b, c, d and f): 30:26.9, 30:48.4, 31:51.4. Before each, a bend of 41, 65 and 85 m radius with the steering at full torque for 2.4, 0.6 and
2.7 s. "Take Control" came at 12:24.2, 15:42.8 and 29:05.2.

**What happens.** The map knew these bends 100 to 120 m ahead and had the radius about right (map / driven, m: e 12:24 94/85, 12:47 56/57, 15:43 71/77, 16:35 111/110, 29:05 52/68; 25 of 29
usable, wrong where the map says under 30 m). The driving model sees them too flat until it is in them. So the car goes in at 32 to 34 mph, runs out of steering at 2.0 to 2.2 m/s² sideways,
brakes in the bend with up to 1.5 m/s², and speeds up with 1.5 to 1.9 after it. That is four unpleasant things in ten seconds.

| Bend | In at | Slowest | Lost before / in the bend, mph | Steering at its limit |
|---|---|---|---|---|
| e 13:17, 42 m | 32 | 26 | 2.7 / 6.2 | 2.5 s, he turned it himself with 4.1 m/s² |
| e 15:45, 77 m | 33 | 28 | 1.7 / 5.6 | 3.2 s |
| e 29:06, 68 m | 33 | 19 | 4.3 / 14.6 | 2.9 s, then 19.6 s of his gas |
| e 30:22, 41 m | 32 | 23 | 5.2 / 9.4 | 2.4 s, shake |
| Good: c 4:32, 76 m | 27 | 25 | 9.2 / 1.0 | 0.2 s, no hand |

**longfix built the slowdown before the bend (`972cdfb3a`) and took it out (`b6dc46d17`): "Bryan wants less slowing in turns, not more". That is half right.** Calculated for the 22 bends
of b to f that the car took without gas or a car ahead: braking evenly with 0.7 m/s² to be at the right speed at the start of the bend, against what it did.

| Radius | Bends | Seconds per bend, at 1.9 / 2.1 / 2.3 m/s² sideways | Slowest mph, driven → plan |
|---|---|---|---|
| 30 to 50 m | 5 | +0.6 / +0.1 / -0.3 | 20.1 → 18.6 / 19.4 / 20.2 |
| 50 to 100 m | 9 | 0.0 / **-0.3 / -0.6** | 28.0 → 27.7 / **29.0 / 30.1** |
| 100 to 130 m | 8 | -0.3 / -0.4 / -0.4 | 30.8 → 32.0 / 32.1 / 32.1 |

So slowing earlier is not slowing more, *if* the car may use 2.1 m/s² or more. At 1.9 it gains nothing. This plan knows the bend exactly and is an upper bound.
**Do both in one step:** the higher torque behind its own switch with all safety tests (latfix), and with it the slowdown before the bend for map bends of 30 to 100 m that the model
at least half confirms, aimed at the sideways value that latfix has proven, with no braking inside the bend and at most 1.0 m/s² out of it. Either one alone will disappoint him.
**Proof:** the bends in the table and c 4:49 with at most 0.4 s at full torque, none slower than recorded, no slowdown where today needs none. In the car: no shake, no "Take Control".

**Nudges** (measured): 138 in 65 steered minutes. In or after a bend: b 11 of 15, c 12 of 22, d 5 of 21, e 29 of 53, f 24 of 27.

## 2. Turns of the route

- **e 28:02** (note 10): right turn, 33 mph with 64 m to go, asked for 0.1 m/s² and no steering until he braked with 2.9 m/s² and turned. No rule slows down for a turn of the route.
- **e 8:08**, left turn: his turn signal started the lane change logic ("preLaneChangeLeft" at 8:00) instead of a turn, and at 8:07 he took it over.
- It can: **e 15:02**, 33 to 16 mph and round by itself, but with the steering at full torque for 3.9 s.
- Of the 12 tight route turns of e (under 35 m radius) it made that one alone. In three it steered together with his hands, eight were his.
- **Fix:** first a slowdown to 10 to 12 mph for a turn of the route, with a switch of its own. Then, if the model has not begun to turn 1.5 s before the corner, say "You Turn" instead of driving
  straight on in silence. More torque does not help here, the model never asked.

## 3. How it comes to a stop

His own stops, 8 without a car ahead from 30 to 43 mph, against the median of c 3:36, c 7:19.6 and f 4:09.9 in the loop. mph with so many meters left:

| m left | 100 | 80 | 60 | 50 | 40 | 30 | 20 | 15 | 10 | 5 | 2 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Bryan | 32 | 31 | 28 | 26 | 25 | 23 | 19 | 17 | 13 | 10 | 6 |
| Installed 70238cbd3 | 34 | 31 | 27 | 24 | 20 | 17 | 13 | 10 | 8 | 6 | 3 |
| b6dc46d17 | 34 | 33 | 29 | 26 | 22 | 19 | 14 | 12 | 10 | 7 | 5 |
| **1684039de** | 34 | 33 | 29 | 26 | 22 | 18 | 14 | 11 | 9 | 7 | 4 |

**He carries speed and brakes once, hardest below 25 mph. The car does its hard braking early (c 3:36 at 27 mph, c 7:19 at 20) and rolls out the rest.** Where it starts is now about right. The last 40 m are not.

| Six stops (b 1:41, c 3:36, c 7:19, e 4:25, f 1:37, f 4:09) | 70238cbd3 | 04ee9abf1 | b6dc46d17 | 1684039de | Bryan |
|---|---|---|---|---|---|
| Seconds under 10 mph, median | 5.4 | 4.3 | 4.8 | **5.4** | 2.1 to 3 |
| f 1:37 alone | 7.0 | 6.7 | 7.3 | **7.8** | |
| Braking begins before the stop, s, median | 14.2 | 11.2 | 11.7 | 12.4 | 10.9 (release's count) |
| Left at the very end, worst, m/s² | 0.6 | 1.9 | 0.6 | 0.6 | about 1.7 |
| Eases and then brakes harder again, by over 0.3 m/s² | 2 of 6 | 3 of 6 | 4 of 6 | 4 of 6 | |

- **`1684039de` gave the creep back.** For snow, Even went from 1.5 to 1.35 m/s² on every day of the year. On dry road note 9 is as open as before. Keep the snow rule, but let it act only when
  the road is slippery: wipers, frost, or brakes that gave less than asked, as the branch already does for ten minutes.
- **The end is soft now**, a real gain. The second bite is not gone: 0.4 to 0.8 m/s² at c 3:36, c 7:19, f 1:37, f 4:09. In f his own pedals are in the recording, so c 3:36 and c 7:19 count.
- **Note 2, measured on the painted line** (front bumper, ±0.5 m): c 7:19 3 m before it, b 13:14 2.4, e 3:57 and e 4:25 1.1. His own: e 17:45 2.5 to 3, f 4:09 1. The car is not far off his;
  what he sees as "a decent bit before the line" is at least partly the slow last 10 m.
- **COMFORT.md allows 4 to 5 s from 10 mph to standing. He takes 2.1 to 3.** With that goal a creeping candidate passes. Use at most 3.5 s, and 17 mph or more with 20 m left from 30 mph and up.
- **Tried and no help, so don't spend time on it** (loop, scratch copies): the model puts the stop about 10 m too near at 60 to 85 m, the map is only -3 to +6 m off; using the map's place changed
  1 mph. Holding the model back more: nothing. Lighter above 18 mph: 1 to 2 mph slower. Firm: 1 mph faster, 0.9 m/s² at the end. The slowness comes with the model's recorded
  answers, so the next step needs the real driving model in the loop.

## 4. Behind cars

Planner, "as driven" (the driver's foot left out):

| | Recorded | Release 0f68106cf | b6dc46d17 |
|---|---|---|---|
| e 6:38, Aggressive, stop | 2.0 m/s² at 3 mph, 1.9 s to contact, stood 2.1 m behind | 2.2, 2.8 s, 3.7 m | 2.2, 2.5 s, 3.5 m |
| e 24:12, Aggressive, stop | 2.3 at 6 mph, 2.0 s, end 2.2 | 1.5, 3.3 s | 1.6, 3.1 s |
| d 10:30, stop | 2.5 at 5 mph | 1.7 at 20 mph, 6.6 m | 1.9 at **7 mph**, 6.0 m |
| **e 22:34, 51 mph, note 6** | he braked after 12.2 s | 2.7 at 42 mph, asks after 11.2 s | 2.6, the same |
| e 19:54, 39 mph, standing cars | he braked with 3.2 | 3.1 at 26 mph | 3.1, the same |

- The simulated car has no Smoother Stops and is not exact (e 24:12 recorded 2.3, here 1.5). So only version against version counts.
- **"Closes in as smoothly as in Normal" can't be seen in any of these.** The candidate brakes a little later and ends 0.2 to 0.6 m nearer. For note 4 that is no step forward.
- **Note 6 is open in every version.** At e 22:46 the car ahead was 97 m away and did 24 mph, 0.8 m/s² was needed, nothing was asked. The 3X took it for faster than it was. The Sonata's own
  camera is the way to go there, off until a drive has been measured with it.
- Still missing too: d 4:31, the reported braking of the car ahead comes late ([drives c and d](2026-12-29-DRIVES-C-AND-D.md)). Worth 0.5 m/s² and 2 s of room for a small change.

## 5. Pulling off

- In e and f he started the car with his foot **every time** after a stop behind a car. e 24:31: 0.3 s after the other moved. He doesn't wait for it any more.
- His own: Aggressive 10 mph after 2.0 s, 2.1 m/s² after the first second. Normal 3.0 s and 1.3. The car alone, three starts in all, all in Normal: 2.8, 3.1 and **6.5 s** (d 12:39, 0.1 m/s² for three seconds).
- The two new settings are the right idea. openpilot's limit of 2 m/s² is below his Aggressive peak of 3.1, so what counts is the first second. **Nobody has shown a start with them.** Proof: 1 m/s²
  within 0.8 s of the other car moving, every time.

## 6. Braking and dawdling for nothing

- Braked for nothing (measured): e 32:40 1.8 m/s² at 22 mph, 32:57.9 1.6, 2:53.4 1.3 and then 14 mph for 6 s where 25 were set, 7:57.1, 16:55.2, 32:11; f 6:59.4 1.0 at 40 mph and 15 s of his gas.
  f 11:26.8 took 1.6 m/s² for a car that needed 0.3. Per engaged hour 18 in e and 21 in f.
- **`KEEP-UP-SPEED.md` says 3% of clear road is arguable. His foot says more.** He pressed the gas on free road 6 times in b, 10 in c, 4 in d, 16 in e and 9 in f; in 17 of these the car was braking.
  Longest: e 29:08 19.6 s, f 6:59 15 s, f 4:16 13.5 s at 27 mph where 33 were set.
- Keep what he praises: 30 mph roads, the 40s and 50s, ordinary braking for cars (notes 14 to 16).

## 7. Roads without lines

- By the model's edges (0.2 to 0.35 m wrong either way): in b the car's middle was 0.9 m right of the road's middle on a road 7.1 m wide, so its left side ran along the middle. In f, with the new Keep
  Right, 1.07 m. He himself: 1.0 and 0.9. The middle of his half would be 1.7.
- **In f he pushed it to the left 8 of 10 times on such roads** (0:32, 0:34, 1:01, 1:17, 1:57, 10:46, 12:15, 12:38), in b 2 of 6. The pictures show broken pavement and puddles at the right edge at
  1:17. Keep Right may now ask for a bit too much. Too little road to be sure: look at it on the next drive before pushing farther right.
- With a destination the setting does nothing, so on most of his drives note 8 stays as it was. That belongs in the notes for him.

## Claims that don't hold

| Claim | What I find |
|---|---|
| The waiting version mends the stops he complained about | For signs it is f4595ebf1 again, stop for stop |
| "Later and without a crawl" (04ee9abf1) | Later yes. 4.3 s under 10 mph then, 5.4 s in the newest version, 2.1 to 3 s for him |
| Aggressive now stops softly | At signs yes. Behind cars no difference |
| Less slowing in turns means no slowdown before them | He loses up to 14.6 mph in the bend today. Before the bend it would be less |
| Notes 14 to 16 show that following is done | He praised ordinary braking. The stops behind cars in Aggressive came within 1.9 and 2.0 s of contact |

## Verdict

- **`1684039de` for the car?** By this look yes for the signs, after release's own checks, and with one honest sentence for him: *stop signs are held, turns and creeping are not done yet.*
- **Not before the word "perfect" is used:** 1, 2 and the last 40 m of 3.
- **Test for the next two drives**, on which nobody tunes: no rolled sign, no shake, at most 60 nudges an hour (118 in e), no "Take Control" in a bend under 35 mph, he starts at most half of the
  stops behind cars himself, at most 3.5 s from 10 mph to standing.

## What I could not check

The candidate with the real driving model; its starts; whether the higher steering torque works in this car; anything on wet or slippery road; what he felt beyond his hands and feet. Section 4
was run with `b6dc46d17`; `1684039de` came later and changes signs, crossing cars and how strong Even and Firm are.

## How to repeat it

`review.py 0000000b 0000000c 0000000d 0000000e 0000000f` (branch `whiskerspilot-premium-audit`) finds the shakes, nudges, rolled signs and gas presses by cause. `lead_cases.py` and `leadloop.py` as in
[EVERY-DRIVE.md](EVERY-DRIVE.md), with e 6:38-6:59 24:12-24:28 22:34-22:52 19:54-20:07 and d 10:30-10:46. The loop for signs and the calculation for bends are scratch scripts, kept with their results
and the pictures in the private folder `whiskers-lab/audit/feel`.
