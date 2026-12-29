# Two drives with `f4595ebf1`, 2026-12-29

What went wrong in drives 0000000c (12 min) and 0000000d (25 min), found from the logs and pictures without a description from the driver, who only said that stopping behind cars
and following distance were bad. Times are minute:second of the video. "Measured" is from the car. "Calculated" is the planner driving a simulated Sonata behind the recorded car.

Drive d is **the first ever with real traffic ahead**: 14 minutes behind cars, against 3 in all earlier drives together. My audit of this morning passed the gap to the car ahead
"on only 6 minutes" and never said that no stop behind a car had been tested. It should have.

## In short

- **Stopping behind cars was bad, and he was right to be unhappy.** The braking starts weak and ends hard. It made 8 stops alone and stood each time, but at their hardest they
  took about twice the braking that was needed. Two of them came within 2.2 and 2.5 s of contact.
- **The version that is waiting (`whiskerspilot-release-candidate` 70238cbd3) repairs most of that**, by my own calculation too.
- **It does not repair the most dangerous moment, 4:31.** That one is the 3X's camera seeing the braking of the car ahead a second late. The Sonata's own camera saw it.
- **Nobody works on three things yet:** starting behind a car (he used the gas in 7 of 10), gaps that open up afterwards, and a short tap on the gas that cancels a stop at a
  sign.

## What he most likely felt, in order

| | What | How often in d | The worst |
|---|---|---|---|
| 1 | Brakes late, then hard, behind a car that stops | 2 of 8 stops over 2.5 m/s², and a third at 9:04 after he had braked. Median 1.6 where 0.8 would have done | 10:24 to 10:42: hardest at 5 mph. He changed the mode 10 s later |
| 2 | Had to brake for a car himself | 5 times | 4:31, below |
| 3 | Had to start the car with the gas | 7 of 10 starts | 9:43, 16:23: more than 1 s before that car had moved half a meter |
| 4 | Had to press the gas because the gap got too big or it kept braking | 8 times | 18:55: 40 m behind at 28 mph while that car did 32 |
| 5 | Speeds up toward a car, then brakes for it | 5 times | 4:40: +0.9, then -1.9 m/s² |
| 6 | Too close after a start or a merge | 4 times, 18 s | 11:53: down to 1.1 s at 26 mph, and 6 s until it had opened |
| 7 | Tight turn chime with no turn | 3 of 7 | 18:37 to 18:48, three in a row |

In drive c it was the narrow road at 1:36 to 2:20. The driving model wanted to brake with 0.6 to 1.5 m/s² for nothing that the pictures show, and he held the gas against it six
times.

## What was most dangerous

| | What | Measured |
|---|---|---|
| 1 | **d 4:31, he had to brake for a car** | 37 mph, 24 m (1.5 s) behind a car doing 28. 2.8 m/s² was needed, 2.3 was asked, the car did 1.4. He took 3.4 |
| 2 | **c 3:35, drove over the line of a stop sign.** He didn't mention it | Behind a van that turned off. 4 mph at the line, then it asked for +1.3 m/s² into the cross street. He braked 1 m past it |
| 3 | d 6:43, 9:04 and 10:24, stops with 2.5 m/s² | 2.5, 2.7 and 2.2 s from contact at the least |
| 4 | c 7:22, set off too hard at a stop sign | After he touched the gas: +2.0 m/s² into the junction. He braked for a crossing car |
| 5 | d 11:53, 1.1 s behind after a merge | He had steered in himself. It took it over that close and opened the gap slowly |
| 6 | c 4:30 to 4:34, narrow S-bend | 12 cm over the right line, then 6 cm over the left one, at 26 to 29 mph |

## Why it brakes late behind cars

Measured, in d. From the moment the car ahead began to brake to our hardest braking, this much was missing:

| | Not seen by the 3X | Not asked by the planner | Asked, but the brakes were behind |
|---|---|---|---|
| 4:22 | 4.6 m/s | 0.2 | 1.9 |
| 6:43 | 4.3 | 0.9 | 1.4 |
| 10:24 | 3.5 | 0.9 | 1.6 |

That says what happened, not what would mend it. So, calculated, with one thing changed each time. Hardest braking in m/s² / least time to contact / least gap:

| | Measured | Installed | + Sonata's camera | + perfect sight | New version | **New + Sonata's camera** | New + perfect sight |
|---|---|---|---|---|---|---|---|
| 4:18, the take-over, had he not braked | – | 3.1 / 3.1 s / 8 m | 3.0 / 4.4 / 12 | 2.9 / 4.5 / 12 | 3.1 / 3.3 / 8 | **2.6 / 5.4 / 15** | 2.2 / 7.4 / 19 |
| 6:38 | 2.6 / 2.5 | 2.5 / 2.4 / 5 | 3.1 / 2.7 / 6 | 2.6 / 2.4 / 5 | 2.5 / 2.4 / 5 | **2.4 / 3.4 / 8** | 1.7 / 3.9 / 10 |
| 8:58, had he not braked | – | 3.3 / 2.4 / 5 | 3.0 / 2.8 / 6 | 2.7 / 2.6 / 5 | 2.6 / 2.7 / 5 | **2.4 / 3.7 / 8** | 2.1 / 3.5 / 7 |
| 10:18 | 2.5 / 2.2 | 2.8 / 2.1 / 5 | 2.3 / 2.3 / 5 | 2.6 / 2.1 / 5 | 1.7 / 3.1 / 7 | **1.6 / 3.6 / 9** | 1.6 / 4.0 / 12 |
| 17:24 | 1.6 / 2.9 | 1.5 / 2.8 / 4 | 1.5 / 2.9 / 4 | 1.4 / 2.9 / 4 | 1.2 / 3.4 / 5 | **1.2 / 3.7 / 5** | 1.1 / 3.6 / 5 |
| 13:28, a car that only slows | 1.8 / 8.5 | 1.7 / 7.4 / 24 | 1.4 / 8.8 / 26 | 1.3 / 10 / 27 | **2.0** / 7.8 / 26 | 1.8 / 8.9 / 27 | 1.3 / 17 / 34 |

- **The planner comes first.** With the installed one even perfect sight hardly helps: it follows the other car's speed and doesn't count on it to stop.
- **Then sight.** With the new planner, what the 3X sees is the limit. Its camera notices about a second late that a car brakes. At 60 to 90 m it also takes that car for 4 mph
  faster than it is (in drives d and 3; in drive 7, in dark rain, for 1 mph slower).
- **The Sonata's own camera saw the car all the time in all six of these.** At 60 to 90 m it was off by 0.1 mph. That flatters it, as my reference uses its distance. The setting
  for it, Follow Cars with the Car's Own Camera, is in the new version, off, and **has never been on in the car**.
- Aggressive or Relaxed changes little at these stops: 0.1 to 0.3 m/s². It is a matter of distance, not of late braking.
- A tested hypothesis that was wrong: that the 3X forgets the other car's braking too soon (0.3 s instead of 1.5). With 1.5 nothing changes.

The new version over all 15 engaged minutes with cars in d, calculated: brakings over 2.5 m/s² 2 → 0, over 1.5 m/s² 8 → 6, time within 3 s of contact 10.8 → 3.0 s, the same
distance. With the Sonata's camera as well: 0 s within 3 s of contact, but 12 brakings over 1.5 m/s² and more time with a wide gap (61 → 94 s).

## Why it starts late

Measured at 16:56, 18:12, 11:21 and 12:39. The brake is held for up to half a second after the car ahead moves. Then the request grows with that car's speed: 0.4 to 0.6 m/s² in
the first second. At walking pace the Sonata hardly answers that: at 12:41 it did 0.06 to 0.23 where 0.5 to 1.1 was asked. His foot got 1.2 to 1.8 at once. Alone it reaches 10
mph about 2.2 s after the car ahead.

## Why it rolled over the stop sign (c 3:35)

**Any touch of the gas waved through the next stop sign on the map, however far away.** At 2:16 that was 881 m. The release branch found it first (fb8da624c). My first
explanation, the van ahead, was **wrong**: with the same recorded messages the repaired version begins for the sign at 3:24 and asks for 1.5 to 1.6 m/s² in the last 5 m.

One gap is left. At 3:33.9, 2 m before the line, he touched the gas for 0.2 s. That still cancels the stop in the new version, and it then asks for +0.8 m/s².

## Against the earlier drives, measured

| | 1 | 3 | 7 | b | **c** | **d** |
|---|---|---|---|---|---|---|
| Version | 2d402f9cc | 3e827024e | 3e827024e | 146f568b5 | **f4595ebf1** | **f4595ebf1** |
| Engaged, min | 24.5 | 19.9 | 22.6 | 8.3 | 9.3 | 17.2 |
| Behind a car, min | 0 | 1.7 | 0.8 | 0 | 0.2 | 14.2 |
| Over or on a line, per hour | 42 | 15 | 80 | 0 | 19 | 0 |
| Slower than set for no reason, s per hour | 752 | 78 | 0 | 72 | 0 | 0 |
| Brakes for nothing or too hard, per hour | 7 | 6 | 16 | 0 | 13 | 0 |
| He gave gas, per hour | 44 | 39 | 50 | 43 | 84 | 70 |
| He braked, per hour | 17 | 27 | 32 | 29 | 13 | 21 |

Keeping the lane and keeping the speed got much better. The roads differ, so small differences mean nothing. All older drives were reviewed too. At 10:15 and 7:50 of drive 3 the
old version came up to stop signs too fast in dark rain, and he braked with up to 4.0 m/s². Of drive 1 only 41 of 71 minutes have a full log. Drives 0, 2, 4, 5, 6, 8, 9 and a
were hardly or never engaged.

## The requirements, for the first time on the road

| | | c | d |
|---|---|---|---|
| R1 | Slower than it could | 0 s without a reason (the release branch counts bends too: 14% of clear road) | 0 s |
| R2 | Brakes for nothing | **FAIL**, 1:37, and too hard at 8:57 | **PASS**, 0 in 17 min |
| R3 | Complete stops at known stop signs | **FAIL**, 1 of 2 | none on the way |
| R4 | Stays between the lines | **FAIL**, 3 in one narrow S-bend | **PASS**, 0 |
| R5 | Jerk, 99.9% of the time under 1.5 m/s³ | **FAIL**, 1.9 | **FAIL**, 2.8 |
| R6 | Never under 1.2 s behind a car | hardly any cars | **FAIL**, 1.1 s for 2 s after the merge |
| new | Stops behind cars at most 1.5 times the even braking and 3 s from contact | – | **FAIL**: 3 of 8 under 3 s, and 4:31 |
| R7 | He doesn't have to step in | **FAIL** | **FAIL**, 26 times with a pedal in 17 min |
| | Chimes that weren't needed | **FAIL**, 3 of 12 | **FAIL**, 3 of 7 |

## What to do

1. **Install the new version** once its checks are through. Of the 13 cases it is clearly softer in 6, and in none does it come closer to contact. It is harder in 3, by 0.1 to
   0.3 m/s². At 13:28 that is for a car that only slows down (2.0 instead of 1.7), because it counts on that car to stop: for longfix to look at.
2. **Try Follow Cars with the Car's Own Camera** as the next step, as a drive of its own: first in a quiet place, foot over the brake. It is the only thing here that helps at
   4:31. The driver decides.
3. **longfix: starts behind a car.** When that car clearly moves (over 2 mph) and is no closer than it stood, ask for about 1.0 m/s² at once instead of growing with its speed. A
   proposal, not calculated: my simulated car isn't checked at walking pace.
4. **longfix: gaps after a start.** At 18:55, 14:46 and 12:43 the gap grew to 20 to 40 m with that car pulling away.
5. **longfix or release: a tap on the gas in the last meters before a stop sign** (under half a second, not yet standing) shouldn't cancel the stop.
6. **longfix: hold while standing** (15:51 to 16:17). The hold was dropped and built up 6 times on tiny changes of that car's speed. The car didn't move.
7. **latfix: the S-bend at c 4:30 to 4:34**, and steering at its limit at 4:49 and 9:55.
8. **maps: chimes** at d 18:37, 18:41 and 18:48 and c 8:53 and 9:00 on roads that go straight on.
9. Until 1 is installed: Standard or Relaxed, and foot over the brake behind cars that stop.

## How sure

- Measured numbers come from two cameras and the car's own speed. The place of the car ahead is good to about a meter.
- The calculation repeats the recorded stops to within 0.25 m/s² and 0.6 s, but for 12:10 (1.6 instead of 1.1 m/s², 2.8 instead of 3.6 s). It has no Smoother Stops and no driver.
- Nothing here says how the new version feels. It hasn't been driven.
- Two of my own first conclusions were wrong and are corrected: the van at the stop sign, above, and that stops end with too much of a jolt. They end like his own (1.0 against
  0.9 m/s²).

Repeat it: `review.py 0000000c 0000000d`, then `lead_cases.py` and `leadloop.py`, all in [EVERY-DRIVE.md](EVERY-DRIVE.md). The private reviews with pictures are in
`whiskers-lab/audit/reviews`.
