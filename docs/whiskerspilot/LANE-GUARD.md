# Stay between the lines

Settings, Whiskers, Driving, **Stay Between the Lines**. On by default. Only for the Sonata. **Tested on recordings of real drives, never yet on the road.**

## Why

On the first real drives the car cut its curves. Measured on three of them (78 minutes, engaged, nobody touching the wheel):

- In right-hand curves the car ran 21 to 24 cm to the inside of the lane's middle, and its right side was over the white line 2 to 7% of the time.
- In left-hand curves its left side was over the yellow line up to 4% of the time.
- Nearly all of it at 30 to 40 mph, with lines that the camera saw clearly. The worst was about 40 cm over the white line, on a wide paved shoulder.

Where it comes from:

| Suspect | Finding |
|---|---|
| **The driving model's own path** | **The cause.** 1.5 s before most crossings its path already ran within 20 cm of the line. It learned from people, and people cut curves, more so with a shoulder to spare. The route model cuts more than the standard one |
| Steering | Follows the request closely (95% of it, almost never at its limit), and slightly to the outside |
| Calibration | Steady. It wasn't finished in the first 9 minutes of the first drive, which may explain one wide turn then |
| Steering delay | openpilot learns it only above 50 mph, so it stays at 0.30 s. The recordings show 0.35 to 0.40 s. It makes turning in a little late, and doesn't cause the cutting |

## What it does

With each picture (20 a second), `openpilot/whiskers/lane_guard.py` looks where the model's own path takes the car's sides 1 to 2.5 s from now. If one of them
would come within 45 cm of a line, it adds a little steering away from it: 60% of the least push that would keep the path clear, so strong for a line that is
near and weak for one that is far.

- **With More Room Around Parked Cars on (off by default): on a straight road, 10 cm to the left line instead of 45.** There the car may go up to the center line, not over it. The driving model hardly cuts on straight road, and
  when it leaves the middle there it is going around something, such as a parked car or a cyclist. It reports nobody in those moments, so the guard couldn't ask. To the
  right it stays 45 cm: that is where parked cars and cyclists are. See [Around parked cars and cyclists](#around-parked-cars-and-cyclists). How straight the road is, it
  reads from the lines up to 60 m ahead: straight from a radius of 2500 m, a bend from 1250 m, and in between a margin in between. Into a bend the margin grows within half
  a second, out of it it shrinks within one and a half.

- **At most 0.6 m/s²**, a fifth of what openpilot itself may use, and half of that on a straight road.
- **Nothing while there is room.** With 80 cm between the car's side and the line it adds nothing, however the model plans to go on. In a narrow lane that is less.
  Without this rule it carried the car up to 25 cm past the middle.
- **Only lines that are clear.** The model has to be sure of a line, and to have been so for a moment. Lines are never guessed: not from the other line, not from
  the map. In rain, on worn paint and in junctions it does nothing.
- **The road's edge** counts where there is no line, with 35 cm.
- **A narrow lane** gets a margin that fits. The two sides never pull against each other.
- **You come first.** It is gone within a quarter of a second when you steer, signal, or change lanes, and waits a second before it comes back.
- **Not in slow or sharp turns**: nothing below 11 mph, in full from 18 mph, and nothing in curves tighter than 25 m.
- openpilot's limits on steering come after it, and panda's after those. Neither was changed. If it fails, it turns itself off for that drive.

## What the recordings say

Measured with 45 cm everywhere, as the guard is without More Room Around Parked Cars. What the 10 cm change is [below](#around-parked-cars-and-cyclists).

**The driving model steered again, from the recorded video.** The real model ran on the 3X and saw the road from where the simulated car was. The simulated car answers
0.45 s late, a little later than the real one. The closest that its side came to the line, in cm, measured with the lines the camera saw on the real drive. Negative is over
the line:

| Stretch | Guard off | Guard on |
|---|---|---|
| Right-hand curve, white line | -24 | +18 |
| Right-hand curve, white line, another drive | -21 | +13 |
| Left-hand curve, yellow line | -18 | +11 |
| Left-hand curve, yellow line, another one | -6 | +39 |
| Straight road, yellow line | -15 | +18 |
| Route model, four right-hand curves | -32, -22, -12, -4 | +20, +15, +26, +16 |
| Route model, left-hand curve, yellow line | -7 | +30 |
| The hardest curve | -3 | **-4: no gain** |
| A stretch that begins over the line | -14 | **-14: no gain**, and no quicker back |
| A curve that was driven well | +24 | +28 |

These stretches were picked because the car crossed or nearly crossed a line in them, so they say nothing about how often it helps.

- **The biggest correction** was 1 m, on a wet road where the recorded car was 0.6 m over the white line. Measured on the painted lines in the picture, the car ended
  0.8 to 1.0 m from the white line and 1.0 to 1.3 m from the yellow one: in the middle.
- **A car that steers later than this one** (0.57 s; eleven of the stretches) also stayed inside the lines, except in the hardest curve. There it went 16 cm over, worse than
  without the guard, and swung by half a meter. If the steering ever gets that slow, turn this off.
- **All 78 minutes of the three drives**, with the car where it was: it adds something (more than 0.05 m/s²) 27% of the time, more than 0.2 m/s² 12% of the time, and is at its
  limit 0.7% of the time. It changes sides twice a minute. The car went over a line 43 times, 72 seconds in all. Each time the guard was already pushing away when the car
  reached the line, 40 times for more than a second, and it never pushed toward it. With the route model it acts more often: 39% of the time.
- **The real `controlsd`**, fed with three recorded minutes: with the setting off it asks for exactly what it asked for before this existed. With it on the gas and brake don't
  change, the steering changes by at most 0.6 m/s², not at all while the driver steers, and it is as smooth as before.

## What the simulator says

`sim_drive.py`: every process of WhiskersPilot, the real driving model, a simulated Sonata, and panda's safety code in between. The pictures are drawings. Each drive ran once,
on the 3X, with nothing blocked by panda.

| Drive | Guard off | Guard on |
|---|---|---|
| A lane of 3.0 m with curves, 38 mph (`narrow`): closest to a line | 16 cm | 29 cm |
| The same: time within 30 cm of a line | 9.8 s | 0.9 s |
| The same: changes of direction sideways | 6 | 4 |
| A lane of 3.6 m with curves, 45 mph (`curves`): closest to a line | 61 cm | 61 cm: it had nothing to do |
| A lane change on the signal (`signal`) | not run | one lane over, at most 6 cm too far |

What none of this can show: how a real tire and a real driver answer, and how traffic does.

## Around parked cars and cyclists

**The setting More Room Around Parked Cars, off by default and not driven yet.** Without it the guard keeps 45 cm to both lines on straight road as well, as on the first drives, and that
keeps the car from going around things. Found with [WhiskersSim](WORLD-SIM.md)
(branch `whiskerspilot-worldsim`): the real driving model on a generated straight road, with something in the way at the right edge.

**In lanes as wide as most of ours**, 3.2 and 3.4 m, with oncoming cars and three simulated cars that steer a little differently, in some wind. The parked car sticks 0.4 to 0.9 m
into the lane (30 to 50 mph), the cyclist rides 0 to 0.7 m inside the line (30 and 40 mph):

| | Guard off | 45 cm everywhere | **With the setting: 10 cm to the center line** |
|---|---|---|---|
| Parked car, 54 runs: hits it | 0 | **6** | **0** |
| ...room to it, median | 0.46 m | 0.23 m | **0.38 m** |
| ...center line, nearest | **0.60 m over it** | 0.20 m | **0.11 m** |
| ...oncoming cars, nearest | **0.19 m** | 0.87 m | **0.77 m** |
| Cyclist, 36 runs: hits them | 0 | **7** | **0** |
| ...room to them, median | 0.36 m | 0.22 m | **0.27 m** |
| ...center line, nearest | **0.59 m over it** | 0.30 m | **0.06 m** |
| ...oncoming cars, nearest | 0.67 m | 1.09 m | **0.86 m** |

- **Off isn't better.** Without the guard the car goes far over the center line, toward the oncoming cars.
- **It isn't enough either.** Three feet for a cyclist are 0.9 m. The car would have to slow down for that, and it hardly does: when it is beside them it is 3 to 4 mph slower
  than at the start in the median, and by 20 mph in the best runs. It brakes with 0.4 m/s² in the median and 1.4 at most. In lanes of 3.6 m it is 1 mph and at most 0.5 m/s².
  A person who walks 0.8 m inside the line of a 3.6 m lane, with oncoming cars, was hit at 34 and 41 mph with every version. **Steer and brake yourself, early.**
- **The driving model gives nothing to build on there.** What it reported before it passed, in a lane of 3.6 m, against a stopped car and a clear road:

| | It reports a car ahead | Slows by itself | "A driver would brake" | "A driver would steer" |
|---|---|---|---|---|
| Cyclist at the edge | 11% sure | 0.1 m/s² | 2% | 20% |
| Parked car half in the lane | 25% | 0.3 m/s² | 4% | 56% |
| Person who crosses | 7% | 0.1 m/s² | 2% | 22% |
| Stopped car in the lane | 100%, from 117 m | 3.3 m/s² | 31% | 44% |
| Clear road, the car begins at the line | 0% | 0.1 m/s² | 2% | 71% |

**Narrow lanes with parked cars are yours.** A lane of 3.0 m (10 feet), a parked car whose side is 0.4 to 0.9 m inside the line, oncoming cars, 30 to 50 mph, shoulders of
0.3 and 3.5 m, and the same three cars. 108 runs each:

| | Guard off | 45 cm everywhere | **Now** |
|---|---|---|---|
| Hits the parked car | 18 | 45 | **24** |
| ...at 30, 40, 50 mph (of 36 each) | 1, 6, 11 | 5, 18, 22 | **1, 10, 13** |
| Center line | **up to 0.74 m over it** | up to 0.17 m over it, once | **always inside** |
| Least room to oncoming cars | **0, one crash** | 0.47 m | **0.65 m** |

No rule can do this inside the lane: with 0.9 m taken, 24 cm are left for both sides together. A driver slows down a lot or waits. WhiskersPilot is 4 mph slower in the
median, because the driving model doesn't report the car. **On narrow roads with parked cars, drive yourself.**

**With a route on, the route model steers, and it is worse at this.** The same runs as in the first table, with it:

| | Guard off | 45 cm everywhere | **Now** |
|---|---|---|---|
| Hits the parked car, of 54 | 16 | 25 | **18** |
| Hits the cyclist, of 36 | 13 | 17 | **12** |
| Center line until it has passed, nearest, parked car | 0.13 m over it | 0.15 m | **0.22 m** |
| Whole run, parked car: over a line, farthest | 1.63 m | 2.23 m | **2.22 m** |
| ...runs that are over a line by more than 10 cm, and by more than 1 m | 27, 3 | 14, 4 | **15, 7** |
| Whole run, cyclist: over a line, farthest | 1.00 m | 0.49 m | **0.50 m** |
| ...runs that are over a line by more than 10 cm | 15 | 1 | **3** |

Where 45 cm hit nothing, 10 cm never hit anything either. It hardly slows down: by less than 1 mph in the median. The route model moves over less than the standard one.
With the 10 cm, all hits but one were with the two cars that wind pushes to the right.

**After passing it swings on, to and beyond the right line.** That is what the lower half of the table shows: with either guard it is over the line 4 to 12 s after the car has passed.
Single runs are up to 0.9 m worse with the 10 cm than with 45, others are better. The real pictures of the drive with a route don't show it: pushed 50 cm to one side at 37 mph,
with wind and with cars that differ, 48 runs with each guard settled to swings of 12 and 13 cm in the median, 45 and 46 cm at most. From 5 s after the push on they were 27 and
26 cm from the nearest line in the median, and 3 of 48 with each were over one by more than 10 cm. In the worst single run the 10 cm came 29 cm nearer to it.

**With a route on, keep the guard on.** On the real pictures of the drive with a route, at 37 mph, started 40 cm beside the middle and with a steady push to the side of 0.1 to 0.2 m/s² (a strong crosswind), the route
model's swings grew in 11 of 16 runs without the guard, up to 0.7 m to each side, and in 1 of 16 with it. The standard model settled in all 16 without it. At 55 mph with the guard both
settle. The real drive with a route showed no such swings.

**Why 10 cm, and why only to the left.** Other margins in the same narrow lane, 36 runs each:

| Margin | Hits the parked car | Center line, nearest | Oncoming cars, nearest |
|---|---|---|---|
| **10 cm** | 5 | 0.07 m | 0.66 m |
| 0 cm | 3 | 0.01 m | 0.59 m |
| -10 cm | 2 | **0.08 m over it** | 0.51 m |

0 cm would save 2 runs of 36, all of them in lanes where you should drive yourself, and leaves no room for a line that is read a little wrong. Over the line is the
driver's decision. To the right, 10 cm gained nothing: not with a parked car, not with a cyclist, and not with an oncoming car up to 1 m over the center line (32 runs each,
the same room to 1 cm). It only let the car run closer to the white line.

**In bends nothing changes.** Generated curves of 45 mph and sharper, lanes of 3.0 and 3.6 m, shoulders of 0.3 and 3.5 m: the nearest the car came to a line differs by at
most 2 cm from the guard with 45 cm everywhere.

**The real drives stay as they were.** All 116 stretches of 16 s in which WhiskersPilot steered alone on two drives (31 minutes), driven again by the simulated car with the
recorded pictures:

| | Guard off | 45 cm everywhere | **Now** |
|---|---|---|---|
| A side of the car over a line | 14.6 s | 5.5 s | **5.5 s** |
| ...of it on straight road | 1.05 s | 0.90 s | **0.90 s** |
| Closer than 20 cm | 51.6 s | 20.9 s | **20.9 s** |
| Closer than 40 cm | 292 s | 222 s | 233 s: straight road, as intended |
| Sideways jerk, 95% and 99% of the time below | 0.53, 0.99 m/s³ | 0.61, 1.17 m/s³ | 0.60, 1.18 m/s³ |
| Drive with a route, by the route model (54 stretches): over a line | 16.8 s | 10.4 s | **10.4 s** |
| ...closer than 20 cm | 50.5 s | 20.8 s | **20.6 s** |

The first five rows are the standard model's. The nearest that the car came to a line is at most 4 cm nearer than before, in any stretch. (The seconds over a line are counted
against smoothed lines and include stretches that begin over one, so they can't be compared with other counts.)

**How often it matters on your roads.** Looked at every 4 s of the two drives above 25 mph (52 minutes): three vehicles stood near the lane, 0.6 to 2 m beyond the line, none in it,
and there was no cyclist. Two winter drives in rain say little about summer. A warning "narrow lane, take over" from the lane's width would have come 22 times and been
right not once, so there is none.

All of these are calculations with drawn or recorded pictures. The driving model may see a real cyclist better than a drawn one.

## Roads without lines

Settings, Whiskers, Driving, **Keep Right Without Lines**. On by default. Only for the Sonata. **Tested on recordings and in simulators, never yet on the road.**

On 2026-12-29 the operator drove with Stay Between the Lines and found that on two-way roads without lane lines the car drives down the middle. It does. On that drive, 55
seconds without lines and with nobody touching the wheel: a road 7.2 m wide, 1.70 m free at the right, and the car's left side over the road's middle 48% of the time. On that
drive's painted roads of the same width it kept 1.13 to 1.46 m from the edge. Stay Between the Lines did nothing, as built: it knows lines and edges, but not the middle of a road.

**What it does** (`openpilot/whiskers/keep_right.py`): it adds a little steering to the right until the car's right side is about 65% of the way out in the right half of the road:
1.1 m from the edge on a 7 m road, never aiming closer than 0.8 m or farther than 1.4 m.

- **Only without lines.** With a line that the model is 45% sure of, at either side, it adds nothing at all.
- **Only on a road it can measure:** both edges seen well enough for two seconds, 4.6 to 10.5 m apart, in full from 5.4 to 9 m.
- **At most 0.3 m/s²**, half of what Stay Between the Lines may use. The model pulls back to its own place, so that moves the car about a meter at the very most.
- **Not into right curves,** 200 m or tighter. There the model drives closer to the edge by itself, and reports that edge up to a meter farther out than it is.
- **Away from the edge** it steers from 0.8 m on, as the model sees it.
- **It gives way** for 6 seconds when the model's path goes around something: away from the right edge and toward the left one. The model doesn't say what stands at the side.
- **You come first:** gone when you steer, signal or change lanes, back a second later, ten seconds after you steered to the left. Also not next to a car in the right blind spot,
  in turns at junctions, on a road that the map calls one-way (only known with the lane changes on the signal), below 9 mph and above 49.
- openpilot's and panda's limits come after it and are unchanged. If it fails, it is off for that drive. `whiskersKeepRight` in the log says what it saw and did.

**Why it is weak, and stops at about the right place instead of steering until the picture is right.** The driving model hardly notices that the car has moved over on such a
road. With the recorded video shifted by a known distance, painted lines move with it one to one, but the model's right edge shows only a third of it. Steering until the edges
are where they belong therefore ended with the car half off the road in the simulation. That was the first version.

**On three recorded drives, 170 seconds of roads without lines,** the real model steering again from the video:

| | Off | On | On, if the right edge is really 0.6 m closer |
|---|---|---|---|
| Left side over the road's middle | 53% of the time | 31% | 28% |
| The same without the tight curves (111 s) | 58% | 23% | 20% |
| The road of the complaint, up to its stop sign | 76% | 29% | 24% |
| Room at the right: usual, and least | 1.66 m, 0.57 m | 1.45 m, 0.58 m | 1.33 m, 0.27 m |
| Sideways jerk (95%) | 1.83 m/s³ | 1.99 m/s³ | 2.09 m/s³ |

With the route model it helps as well, but less on the road of the complaint: 88% to 63% there, 67% to 11% on another one. A car that steers later than this one (0.45 s and a
slower wheel) ends up at the same place and doesn't swing. The model's wish to brake for that stop sign changes by 0.1 m/s² at most, measured with the version before the last.

**Not solved:** curves tighter than 160 m (45% with and without it) and forks. In tight left curves the model cuts over the middle, by up to 2.2 m at a fork. Steer there.

**Roads with lines** on four drives, 2,736 seconds: it never steered, 0.00 s.

**Made-up roads without lines,** the real model, least room between the car and what stands there:

| | Off | On |
|---|---|---|
| Parked car, 0.4 or 0.8 m in the road | 2.04 m, 2.01 m | 2.04 m, 2.01 m |
| Parked car in a left curve, 150 m and 80 m | 2.26 m, 2.83 m | 2.27 m, 2.68 m |
| Cyclist 0.5 m in the road | 1.59 m | 1.55 m |
| Cyclist at the edge | 1.49 m | 1.40 m |
| Cyclist in a left curve | 1.71 m | 1.36 m |
| Person walking 0.5 m in the road | 1.51 m | 1.51 m |
| **Person walking right at the edge, going, coming** | 1.29 m, 1.51 m | **0.84 m, 0.86 m** |
| Oncoming car | 1.57 m | 1.59 m |

The model doesn't move over for a person who walks right at the edge, so a car that drives farther right passes them closer. On painted roads it passes them with 0.15 to 0.70 m.
**Look out at the right, and steer around people.**

**Every process in the simulator** (`sim_drive.py unmarked`): a drawn road, 7 m wide, with bends of 200 m both ways, 45 seconds. The car came to 0.50 m from the right edge at the
least, and 0.77 m in the last ten seconds. Without it 0.55 m and 0.78 m: on this road the model drives far right by itself. The first version came to 0.24 m, in the right bend. The
run fails under 0.40 m. panda blocked nothing.

## Turns at corners

A turn at a junction has no lines to stay between: the model gives the inner line a probability of about zero there. So this doesn't help, and neither would anything else
that doesn't make lines up. The route model turned in early on two of the recorded left turns, and once cut a corner. Until there is something better:

- hands on the wheel at every turn, and steer when it turns in early;
- **Pause Steering on Signal** hands you every signaled turn below a speed you choose;
- **Driving Model: Stock** doesn't turn for the route at all.

