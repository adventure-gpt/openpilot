# Stay between the lines

Settings, Whiskers, Driving, **Stay Between the Lines**. On by default. Only for the Sonata. **Tested on recordings of real drives, never yet on the road.**

## Why

On the first real drives the car cut its curves. Measured on three of them (about 100 minutes, engaged, nobody touching the wheel):

- In right-hand curves the car ran 21 to 24 cm to the inside of the lane's middle, and its right side was over the white line 2 to 7% of the time.
- In left-hand curves its left side was over the yellow line up to 4% of the time.
- Nearly all of it at 30 to 40 mph, with lines that the camera saw clearly. The worst was about 40 cm over the white line, on a wide paved shoulder.

Where it comes from:

| Suspect | Finding |
|---|---|
| **The driving model's own path** | **The cause.** 1.5 s before most crossings its path already ran within 20 cm of the line. It learned from people, and people cut curves, more so with a shoulder to spare. The route model cuts more than the standard one |
| Steering | Follows the request closely (95% of it, almost never at its limit), and slightly to the outside |
| Calibration | Steady. It wasn't finished in the first 9 minutes of the first drive, which may explain one wide turn then |
| Steering delay | openpilot learns it only above 50 mph, so it stays at 0.30 s. The recordings show 0.33 to 0.45 s. It makes turning in a little late, and doesn't cause the cutting |

## What it does

With each picture (20 a second), `openpilot/whiskers/lane_guard.py` looks where the model's own path takes the car's sides over the next 0.5 to 2.5 s. Where one
comes within 45 cm of a line, it adds a little steering away from it: 1 m/s² for each meter too close, at most 0.6. In the middle of a lane it adds nothing.

- **Only lines that are clear.** The model has to be sure of a line, and to have been so for a moment. Lines are never guessed: not from the other line, not from
  the map. In rain, on worn paint and in junctions it does nothing.
- **The road's edge** counts where there is no line, with 35 cm.
- **A narrow lane** gets a margin that fits. The two sides never pull against each other.
- **You come first.** It is gone within a quarter of a second when you steer, signal, or change lanes, and waits a second before it comes back.
- **Not in slow or sharp turns**: nothing below 11 mph, in full from 18 mph, and nothing in curves tighter than 25 m.
- openpilot's limits on steering come after it, and panda's after those. Neither was changed. If it fails, it turns itself off for that drive.

## Turns at corners

A turn at a junction has no lines to stay between: the model gives the inner line a probability of about zero there. So this doesn't help, and neither would anything else
that doesn't make lines up. The route model turned in early on two of the recorded left turns, and once cut a corner. Until there is something better:

- hands on the wheel at every turn, and steer when it turns in early;
- **Pause Steering on Signal** hands you every signaled turn below a speed you choose;
- **Driving Model: Stock** doesn't turn for the route at all.

