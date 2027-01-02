# Smoother stops

The last meters of a stop. When the braking starts, and that the car stops completely and waits, is in [APPROACH.md](APPROACH.md).

Settings, Whiskers, Driving, **Smoother Stops**. On by default since 2026-12-24. Only for the Sonata with WhiskersPilot's gas and brake. Driven on
2026-12-29: two stops, at the light "perfect". The body still felt 0.7 to 0.8 m/s² just before standing at the stop sign, because the brakes answer about 0.4 s late.

## What it does

openpilot holds about the same braking until the car stands, so the body dips and settles. In public logs of this car, openpilot's stops end at
a median of 0.6 m/s² of braking, and one in ten at 0.8 or more.

With the setting on, these things change in the request that goes to the car (`openpilot/whiskers/smooth_stops.py`, run by controlsd):

- **Below 2 m/s (4.5 mph)** the braking is let off toward 0.4 m/s² as the car comes to a stop.
  Since 2026-12-31 it goes by the speed the car will have 0.35 s later, because the brakes follow that late: 0.15 s of delay and a lag of 0.35 s, fitted to 17 stops of seven
  recorded drives (rms 0.17 m/s²; 0.29 without lateness). At 0000003d 6:24 it asked for 0.5 at 1 mph and the car still slowed down with 1.1.
- **No crawl at the end.** At walking pace the engine pushes at idle, by 0 to 0.5 m/s², more at one stop than at another. So the last half meter took up to 2.8 s at under 1 mph (drives
  21, 3f, 40, 42). While the car slows by less than 0.2 m/s² there, it gets more braking, by 1 m/s³, 0.5 at most and never more than openpilot asks for. Never driven.
- **It arrives fast enough not to crawl** (2027-01-02, never driven, with Limo Stop on). In 13 of the 15 stops that openpilot ended by itself from 2026-12-31 on, the car's
  brakes let go by themselves: from about 0.3 s after 1.1 mph to a third of the braking at 0.7 s, whatever was asked for, uphill and downhill. In the other two they did so later. Asking for more then takes a second
  to do anything (00000054 4:24, a red light: 0.95 asked for, 0.1 had, 2.1 s below 0.8 mph). So what counts is how it arrives. In 41 recorded ends, 24 of the 25 that came to 1.1 mph with 0.7 m/s²
  or more stood 0.4 to 0.9 s later (00000042 0:44 took 2.1), and all 16 with less took 1.1 to 2.7 s. The driver's own foot: 1.0 m/s², and 0.7 s (17 stops). So between 2.2 and 0.9 mph up to 0.8 m/s² is let
  through, if the plan asks for it, and less where the car slows harder than that anyway (`CARRY`). The brakes' own letting go then is the soft end.
- **Braking builds gradually** in those last meters, so letting off isn't followed by a second lurch. Once standing, the brakes build up to what
  holds the car.
- **Starting off** behind a car, the push builds at 2.5 m/s³ at most in Normal and 3.5 in Aggressive mode (1.5 before 2026-12-29, and with Pulling Off on Calm). This never brakes less, it only accelerates a little later.

- **The limo stop** (setting Limo Stop, on, since 2026-12-30, never driven): the car is told to stop and hold (`StopReq`) once it stands, no longer at 0.28 m/s. Bryan: "when the motion fully ceases it's
  kinda a hard jolt". In 8 of 9 stops of that day the body went from 0.3 to 0.9 m/s² to 1.0 to 1.2 within 0.45 s of that message, with 0.45 asked before and after: the car's own brake
  controller grabs. Without the message the same 0.45 slows a car that rolls at 0.2 to 0.45 m/s by 0.22 m/s² (95 moments). It then rolls in for about 0.15 m more. It is told anyway after
  2.5 s or 0.45 m, when it gains 0.03 m/s downhill, at once uphill of more than 4 % (or it could roll back), and at once in every case below. The plan's stop also flickered in 4 of 5 stops while the car came to rest, for up to 0.6 s, and the brakes let go: the braking now goes on
  over that, for 0.7 s at most, unless the car ahead moves or the plan asks for more than 0.25 m/s².
  Since 2026-12-31 also while it stands, however long and however close behind a car: there the flickers are 0.05 to 0.1 s long, and each let the brakes go from up to 2 m/s² to
  nothing, with up to 2 s until they held as before (15 times in 206 s of standing on 0000000d and 0000000e). Bridged for 0.12 s at most, and not when the plan asks for 0.3 m/s² or more.
  The plan of home18 on 180 recorded minutes, through its own speed control: 11 times before, once now. Never driven.
  In the tests' model of the measured brakes, the hardest braking of the last 0.4 m/s goes from 0.80 to 0.25 m/s² on the level, 0.08 m further, and from 0.97 to 0.69 on 1 % downhill;
  up to 0.38 m further where the light braking just holds the car's speed.

The planner is unchanged and sees what the car does.

## When it keeps its hands off

It passes the request through at once while the plan or the request is 2 m/s² or more of braking. It does so for the rest of that stop as well when it is 3 or more, the forward
collision warning is up, the car ahead is so close that standing 3.5 m behind it takes more than 1.5 m/s² (until 2026-12-29: within 3 s, so it was off at every stop behind a car), or nothing fresh is known about the car ahead. It never
asks for more braking than openpilot does.

Until 2026-12-31, 2 m/s² was enough to leave it out for the rest of the stop. Bryan, that day: "The limo stop is still quite hard". It was on in all of his drives, but at the one stop
that the car made by itself (0000003d 1:21, a stop sign) the plan had asked for up to 2.4 m/s² at 10 mph, so that stop had neither a soft end nor a limo stop. Replayed with the measured
brakes, the car still slows down with 0.35 m/s² instead of 1.08 as it comes to rest there, and with 0.36 instead of 1.07 at 0000000e 4:24, 0.1 m further on. Stops that ask for less than 2 are the same
as before. Never driven.

## What it costs

Letting off lengthens the stop. The shaper counts what it adds, including what is still to come at the current speed. At 0.25 m it lets off no further and holds the braking
it has; at 0.5 m by its own count, or after 3 s, it goes back to the request, by 1 m/s³. Until 2026-12-31 it went back at 0.25 m, by 3 m/s³: the brakes came back just as the car
stopped. Ten recorded stops replayed with the measured brakes: see the branch's report. The test (`test_smooth_stops.py`) runs the real planner and control loop against the simulated car in 14 kinds of stop, with and without
radar reports, and requires under 0.5 m extra and no new or harder hit.

The simulated car's brakes (0.1 s delay, 0.4 s lag) are close to the fit to public Sonata drives made on branch `whiskerspilot-simcar`
(0.04 s delay, 0.4 s lag while braking).

## What only the car can answer

- Whether it feels better. That is taste: compare it with Settings, Blind Comparison, once that offers stops.
- Whether it comes to rest gently without the stop message, and whether that message is still felt once it stands.
- Stops on a slope. The softening ends by itself after 3 s or 0.5 m, so a car that doesn't stop downhill gets the full request again.
