# Closer at low speed

Setting "Closer at Low Speed" (`WhiskersCloseFollow`), on by default, only with openpilot's gas and brake and with Stronger Emergency Braking. Code: `openpilot/whiskers/close_follow.py`, used by
the longitudinal planner. No panda change. **Simulated and tested, never driven.**

Bryan, 2027-01-02: "At low speeds, I'd like it to follow lead cars closer."

## Where the distance came from

Behind a car at a steady 17 to 23 mph the car kept 21.8 m in the middle, his own foot 12.6 m (23 s of it). The lead planner set it: 6 m, 1.45 s (Normal), and 0.35 s from
More Room Behind Cars. The driving model wasn't the reason: at 1.1 to 1.4 s it asked for just what the car did, and only below 0.5 s did it push back. Standing behind a
car was 5.3 m and stays as it is.

## What it does

Up to 18 mph it takes 0.6 s out of that distance, less and less up to 30 mph, and nothing above. At least 0.9 s and the 6 m always stay. Every driving mode gets
closer by the same amount. Distances in Normal mode, bumper to bumper, simulated:

| Speed | Before | Now | Closer by |
|---|---|---|---|
| 10 mph | 14.0 m | 11.4 m | 2.6 m |
| 15 mph | 18.1 m | 14.1 m | 4.0 m |
| 20 mph | 22.1 m | 17.8 m | 4.3 m |
| 25 mph | 26.2 m | 23.6 m | 2.6 m |
| 30 mph and up | | | the same |

The usual distance counts while our car closes in by more than 0.6 to 1.6 m/s, while the car ahead brakes with 1 to 2 m/s² or more, when that car stands before it was ever
followed, near freezing with the wipers on, and for a car that only the camera sees. The distance is taken back with 1 m/s at most, so the car doesn't rush up.

More Room Behind Cars keeps 0.8 s in reserve for a stop behind a car. That reserve shrinks with the distance, to 0.3 s at least, or every stop would begin with a jab.

On recorded radar data from 14 drives about 78 % of the shortening was in effect while following steadily, because the radar loses the car or changes to another one now and
then. So the road will show a little less than the table.

## What it costs

Measured in `lead_scenarios.py` with the radar, before and now:

- **An ordinary stop behind a car is firmer**: the car ahead brakes with 1.5 m/s², ours with 1.7 at most instead of 1.1 from 10 mph, 1.9 instead of 1.4 from 15, 1.8 instead of 1.5
  from 20. It stands as far behind as before. A tap on the brakes ahead at 15 to 20 mph is answered with up to 2.0 instead of 1.6.
- **A sudden stop takes Stronger Emergency Braking**: the car ahead brakes with 9 m/s² at 15 to 20 mph, ours with 4.7 instead of 2.4 to 2.7, and still 4.3 m are left. Without that
  setting the weakest of seven simulated Sonatas hit the car ahead in 3 of 24 stops that were fine before, so without it this does nothing.
- **Weak brakes use up the room**: no hit with seven cars drawn from public Sonata logs, the least room 1.8 m instead of 3.6. With 30 % less than is asked for, one mild stop ended 0.5 m
  behind the car instead of 3.7 m, and with that much less 0.4 m was already possible before, from 25 mph.

The same to the last digit: from 30 mph on, behind a car that stands, and with the camera alone.
