# No swing of the wheel after your own turn

Setting "No Swing After Your Turns" (`WhiskersSoftStart`), on by default, Sonata only. Code: `openpilot/whiskers/soft_start.py`, called by controlsd. No panda change. **Simulated and replayed, never driven.**

## What happened
Drive 00000054, 213 s: the driver finished a right turn by hand and let go at 12 mph on straight road, about 0.4 m right of the middle. The wheel went 43 degrees left, then 22 right, by itself.

- **The driving model asked for too much.** Its request was a curve of 35 m radius to the left (28.5/km), at once. Its own path needed 3 to 6/km. It already asked for that 0.8 s before openpilot steered.
- **The steering answers late.** Torque may only rise by 4 of 409 a hundredth of a second, so it took about a second to get to 0.9 and the wheel still went left when the model had long asked for less.
- The torque controller did what it was asked to do. The place in the road, the learned values, Stay Between the Lines and Keep Right had no part in it.
- It is rare: of 120 recorded starts on about straight road below 25 mph this is the only one where the model asked for a multiple of what its path needs.

## What changed
For 3 seconds (and a fourth, fading) after the driver has steered a turn (tighter than 33 m, at most 3 s ago), below 22 mph, the model may ask for what its path needs in the next 1 to 3 s, or for
0.4 m/s^2, whichever is more. Where the path itself bends with less than about 65 m radius this fades out, and below 40 m nothing is held back. It only ever makes the request smaller.

## Evidence
The real driving model in a closed loop on the recorded video, the real torque controller at 100 Hz, panda's limits, and a wheel fitted on that drive. Fed with the recorded torque, that wheel goes from -22 to 47
degrees, the real one went from -21 to 45.

| Start | Wheel before: first, then back | Now | Least room to the right line, before and now |
|---|---|---|---|
| as it was | 49, 29 | 28, 13 | -0.08, -0.12 m |
| 0.3 m farther right | 55, 45 | 28, 14 | -0.36, -0.42 m |
| 0.5 m farther right | 56, 44 | 28, 16 | -0.55, -0.62 m |
| pointing 3 degrees to the right | 65, 49 | 39, 21 | -0.50, -0.55 m |
| both, 0.3 m and 3 degrees | 67, 50 | 41, 23 | -0.80, -0.84 m |
| 0.3 m farther left | 38, 13 | 28, 11 | 0.21, 0.18 m |
| pointing 3 degrees to the left | 19, 7 | 19, 6 | the same |

- The room is between the car's side and the line as the model saw it, which at that place is only half sure of one. The price is up to 7 cm there. On the other side the car no longer goes too far: 0.35 m more room to the left line in the first row.
- All 61 recorded starts after a turn by hand: besides this one, none is changed by more than 0.06 m/s^2, among them real turns that go on.
- Not simulated: the same start by angle. Angle steering follows the same request, so it gets the smaller one, too.

## First drive
Turn by hand, let go on straight road. The log says "soft start after the driver's turn". If the car comes back to its place too slowly, turn the setting off.
Simulated on one place and one car model, so trust the order of the numbers, not the degrees.
