# Stronger Emergency Braking

Settings, Whiskers, Driving, **Stronger Emergency Braking**. On by default (untested on the car). It lets WhiskersPilot brake at up to 6 m/s² instead of 3.5, but only when
3.5 would not be enough to avoid the car ahead. For comparison, a full emergency stop on dry road is 8 to 9.

**It hasn't been tried on a car.** What nobody knows yet is whether the Sonata's brake controller obeys more than about 4 m/s² over this
path: that is the hardest any public log shows openpilot or the factory cruise getting. If it doesn't obey, the setting does no harm and
no good. If it reports a fault, turn it off. It is on by default and has not been tried on the car yet; the brake test below is how to measure it.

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

**One stop, about a minute of driving.** Settings, Developer, **One-Stop Brake Test**. It asks the car for 6 m/s² once, from 25 mph, and tells you on the
screen how hard the car really braked. It is off unless you turn it on, and it turns itself off as soon as it starts: one stop at most.

### Where

An empty, straight, flat, dry road or lot, with **nobody behind you** and nobody ahead. From pressing Set to standing still takes about 300 feet;
have at least twice that clear. Seat belts on, nothing loose on the seats. The stop is close to a panic stop.

WhiskersPilot doesn't check the road for you. It won't start with a car seen less than 100 m ahead, in a curve, with the steering wheel turned
or with a turn signal on, but it doesn't see people, animals or things on the road, and it never looks behind. It doesn't need a car or
anything else to brake for: don't put anything in front.

### How

1. Do drives 1 and 2 of [DAY-ZERO.md](DAY-ZERO.md) first.
2. Parked, **with the car switched off** and the 3X still on:
   - Settings, Whiskers, Driving: **Stronger Emergency Braking** is on. The test needs it and never turns it on by itself. Without it, the switch
     in the next line is gray and says why.
   - Settings, Developer: turn on **One-Stop Brake Test** and confirm.
3. Start the car. The screen says "Brake Test Ready".
4. Look behind you. Drive at 20 to 30 mph, **press Set**, take your foot off the gas and keep it over the brake. Hands on the wheel, without
   steering against it.
5. The screen says what it is doing, and you don't touch it:

| Screen | What happens |
|---|---|
| Brake Test: Going to 25 mph | It goes to 25 mph |
| Brake Test: Hard Stop in 3 (2, 1), orange, with a chime | It holds 25 mph for three seconds. Your last moment to look behind |
| Brake Test: Braking Hard, orange | One stop at 6 m/s² |
| Done: 5.8 m/s². Press Gas | It stands and stays there. The number is what your car did, the second line what it means |

6. **Press the gas to drive on.** WhiskersPilot drives as always again, and Set is only the Set button. (Set or Resume also ends the test, but as at any
   other stop the car may wait for the gas.) The number and what it means are also in Settings, Developer, under the switch.

### How to stop it

**Gas, brake, any button on the wheel or firm steering end it at any moment** while it runs, and so does anything else that disengages
WhiskersPilot. It is then over for this drive: to try again, switch the car off and turn the test on again. If something else comes up before it
brakes (a car ahead, a curve, a turn signal, the speed doesn't settle, WhiskersPilot hands back control), it says so and waits for you to press
Set again. Once it brakes it goes through to the stop unless you end it.

It also doesn't override your ordinary driving plan on the way to 25 mph. If the planner or the driving model wants to slow down or stop for
anything (a person, a sign, a light, something crossing), the test stops at once, shows "Brake Test: Not Clear Ahead", and WhiskersPilot slows as
it normally would. A set speed under 25 mph alone doesn't count. While it brakes, whichever asks for more braking wins. The model can miss
things: the road still has to be empty.

Because it turns itself off the moment it starts, a restart or a crash can't bring a second one.

Stop testing if a warning light comes on or the car pulls to a side.

### What the number means

| The car braked at | What it says | What to do with Stronger Emergency Braking |
|---|---|---|
| 4.5 m/s² or more | Your car brakes harder than 4 | Keep it on. 5.5 to 6 is all of what it asks for |
| 3 to 4.5 | Not clearly harder than 4 | It adds little and does no harm; you can leave it on |
| Under 3, or it didn't stop | No answer | Test again on a flat, dry road |
| A cruise fault from the car | Car fault | Turn it off. The fault should clear when the car is restarted |

It is the hardest braking the car kept up for 0.3 seconds, from its own acceleration signal: good to a few tenths, and a hill changes it. One stop
says whether the car follows, not how that varies. The logs say more, such as the delay:

```
python openpilot/tools/whiskers/hard_brake_check.py <the log files>
```

It prints one line per stop: what WhiskersPilot asked for, what the car did, how fast it responded, and any fault from the brake controller.

**This has only run in simulation and never in a car.** There it stops the simulated Sonata at 5.9, and says 4.0 for one whose brakes stop at 4. That says
nothing about yours.

### The long version

Upstream's Longitudinal Maneuver Mode, extended here, brakes from 25 mph at 3.5, 4.5 and 6, twice each, and from 45 mph at 4.5 and 6. You only need it if the one stop
leaves questions, such as an in-between number. It takes about 3/4 of a mile in one go, and the same empty road.

1. Parked, car off, Stronger Emergency Braking on: Settings, Developer, **Longitudinal Maneuver Mode**. Start the car. It lasts until the car is switched off.
2. Press Set above 20 mph. The screen shows each step. Cancel pauses and Resume continues, so you can turn around in between.
3. Switch the car off and run the same tool on the logs.

## After the test

Run `hard_brake_check.py` on your first few hours of ordinary drives too. Every moment it lists where nothing serious was going on is a false alarm I need
to look at. If there is one, turn the setting off until I have.
