# Stronger Emergency Braking

Settings, Whiskers, Driving, **Stronger Emergency Braking**. On by default (untested on the car). It lets WhiskersPilot brake at up to 6 m/s² instead of 3.5, but only when
3.5 would not be enough to avoid the car ahead. For comparison, a full emergency stop on dry road is 8 to 9.

**It hasn't been tried on a car.** What nobody knows yet is whether the Sonata's brake controller obeys more than about 4 m/s² over this
path: that is the hardest any public log shows openpilot or the factory cruise getting. If it doesn't obey, the setting does no harm and
no good. If it reports a fault, turn it off. It is on by default and has not been tried on the car yet; the brake test below is still how to measure it.

## What it changes

**How much it helps depends on the radar.** Most Sonatas like ours have the radar's object reports switched off, and then distance and speed
come from the camera alone. Until yours is known ([RADAR.md](RADAR.md)), count on the camera-only columns. Before 2026-12-24 this page showed only the
numbers with radar reports.

In simulation of this car's planner, control loop and measured brake delay (`lead_scenarios.py`):

| | Camera only, usual limit | Camera only, with the setting | Radar reports, usual limit | Radar reports, with the setting |
|---|---|---|---|---|
| Stopped car appears 70 m ahead at 45 mph | Hits it at 12 mph | Stops 0.4 m short | Hits it at 12 mph | Stops 1.8 m short |
| Car ahead stops at 3 m/s² from 45 mph | Hits it at 10 mph | Hits it at 4 mph | Stops | Stops |
| Car ahead brakes hard (5 m/s²) from 45 mph | Hits it at 19 mph | Hits it at 9 mph | Hits it at 16 mph | Stops 1.8 m short |
| Car ahead brakes as hard as it can from 65 mph | Hits it at 40 mph | Hits it at 25 mph | Hits it at 41 mph | Hits it at 19 mph |
| Stopped car appears 40 m ahead at 45 mph | Hits it at 35 mph | Hits it at 30 mph | Hits it at 35 mph | Hits it at 30 mph |
| 60 stopped cars, appearing 1 to 7 s ahead | 31 hits, 17 mph on average over all | 28 hits, 13 mph | 29 hits, 17 mph | 19 hits, 11 mph |
| Distance at which it must be sure of a stopped car, 45 mph | 76 m | 70 m | 75 m | 56 m |
| The same at 65 mph | 146 m | 140 m | 145 m | 102 m |

It doesn't make WhiskersPilot **see** a stopped car any earlier. That is the bigger weakness, and it is still yours to cover.

In the whole-stack simulation, with panda's real safety code between WhiskersPilot and the car, at 45 mph:

| Two runs each, 2026-12-24 | Camera only, usual limit | Camera only, with the setting | Radar reports, usual limit | Radar reports, with the setting |
|---|---|---|---|---|
| Stopped car appears 65 m ahead | Hit at 28 mph | **Hit at 27 mph** | Hit at 26 mph | Hit at 11 and 9 mph |
| Car ahead brakes at 6.7 m/s² | Hit at 31 mph | **Hit at 31 mph** | Hit at 26 mph | Hit at 10 and 6 mph |

With the camera alone the setting brought almost nothing here. The driving model looks at drawn pictures in this simulation and judges the closing
speed too low; on real roads it may do better, and only your drives can show it.

## What it doesn't change

- **Ordinary driving.** WhiskersPilot's planner is untouched and still plans with 3.5. The stronger braking is a separate check beside it that says
  nothing while 3.5 is enough. In the whole-stack simulation, straight road, curves,
  following, stopping behind a car, a stopped car and lane changes went the same with the setting on and off, and it never stepped in.
  With it off, all of comma's recorded-drive comparisons are unchanged.
- **Phantom braking.** It needs 0.2 seconds in which every frame agrees, and the camera has to be at least 80% sure there is a vehicle: a radar
  echo from a bridge doesn't count. Run over 17 hours of real Sonata driving it would have stepped in 21 times: 18 while a
  person was driving, often close behind someone, and 3 with cruise on. Each of those 3 was followed by really hard braking
  (3.8, 4.4 and 7.6 m/s²).
- **You.** Gas, brake and cancel work as before.
- **panda's other limits.** Only the Hyundai braking limit moves, only with this setting, and panda refuses anything beyond 6. With the
  setting off, every safety check is comma's own.

One real disadvantage: a car close behind you has less time. WhiskersPilot doesn't look back.

6 was chosen because more brings little: from 3.5 to 6 every step avoids clearly more, 7 only one more of the 60 cases, and it is further from
what the car has been seen to do.

## The brake test

An empty, straight, flat, dry road or lot, about 3/4 of a mile if you do it in one go, with **nobody behind you**. Everything loose out of the
seats. WhiskersPilot doesn't look at the road for obstacles in this mode.

1. Do drives 1 and 2 of [DAY-ZERO.md](DAY-ZERO.md) first.
2. Parked, **with the car switched off** and the 3X still on: make sure Stronger Emergency Braking is on, and turn on Settings, Developer, "Longitudinal
   Maneuver Mode". Now start the car. The maneuver mode lasts until the car is switched off again; then it turns itself off.
3. Press Set above 20 mph. WhiskersPilot goes to 25 mph, holds it for three seconds and brakes to a stop: at 3.5, then 4.5, then 6, twice
   each. Then from 45 mph at 4.5 and 6. The screen shows each step. Cancel pauses and Resume continues, so you can turn around in between.
4. **Stop the test** if a warning light comes on, the car pulls to a side, or the braking doesn't end when you press the gas.
5. Switch the car off. If the car reported a fault, turn Stronger Emergency Braking off. Copy the logs and run:

   ```
   python openpilot/tools/whiskers/hard_brake_check.py <the log files>
   ```

In the simulator the test runs through every step and the simulated car reaches each value; that says nothing about yours.

It prints one line per stop: what WhiskersPilot asked for, what the car did, how fast it responded, and any fault from the brake controller.

- The car does about 6 when asked for 6: the setting works, and I can measure the real delay and tune it.
- It stays at 3.5 to 4: the Sonata limits it. The setting brings nothing and should stay off.
- A cruise fault: turn it off. The fault should clear when the car is restarted.

Then run the same tool on your first few hours of ordinary drives, with the setting still off. Every moment it lists where nothing
serious was going on is a false alarm I need to look at **before** you turn it on.
