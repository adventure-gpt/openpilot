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

- **At most 0.6 m/s²**, a fifth of what openpilot itself may use, and half of that on a straight road. There the model may leave the middle for a reason, such as
  somebody on the shoulder.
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

## Turns at corners

A turn at a junction has no lines to stay between: the model gives the inner line a probability of about zero there. So this doesn't help, and neither would anything else
that doesn't make lines up. The route model turned in early on two of the recorded left turns, and once cut a corner. Until there is something better:

- hands on the wheel at every turn, and steer when it turns in early;
- **Pause Steering on Signal** hands you every signaled turn below a speed you choose;
- **Driving Model: Stock** doesn't turn for the route at all.

