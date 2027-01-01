# SPAS lock sweep test (TEST VERSION ONLY, never merge)

Turns the steering wheel by angle to the full lock, first left, then right, while the car rolls at about 5 mph. Each side starts only when you press Set.
Branch `whiskerspilot-spas-450-sweep-minimal`, on home24 `86dccbca1`. panda and opendbc are home24's, nothing is flashed. **Never tried in a car.**

## Room

The car drives a full circle for as long as the wheel is held. Calculated for the Sonata at 5 mph, body included, not measured:

| | from where the car is when you press Set |
|---|---|
| ahead of the front bumper | 9 m, 12 m if the wheel turns only half as fast |
| to the side it turns to, from the middle of the car | 13 m, 14 m if slower |
| to the other side, and behind | 2 m |
| the circle itself | 14 m across (46 ft) |

**Have 20 m (65 ft) clear ahead and to the side it turns to.** An empty parking lot is best. Most cul-de-sacs are too small to start in the middle: start near
the right edge for LEFT and near the left edge for RIGHT, and only if the paved circle is at least 26 m (85 ft) across. No people, parked cars, curbs or
poles. WhiskersPilot doesn't look for any of them here.

## Steps

1. Parked: Settings, Developer, **SPAS Lock Sweep Test** on. WhiskersPilot restarts by itself if the car is on.
2. Drive to the place yourself. Wheel straight, rolling at about 5 mph, foot off the brake. Press **Set**: WhiskersPilot engages and holds 5 mph. The wheel
   doesn't turn yet.
3. The screen says **Lock Test: Press Set for LEFT**. Look all around. Press **Set** again and take your hands off, arms clear of the spokes.
4. About a quarter of a second after your hands are off, the wheel turns left, for about 4 seconds. Then **LEFT at 450°: Holding**, and the car goes round.
5. **Brake.** That ends it at once. WhiskersPilot is off then, as after every braking, and the wheel is yours: it runs back by itself as the car rolls.
6. Stop, go back to your starting place. Steps 2 to 5 again: now it says **Press Set for RIGHT**.
7. **Lock Test Done.** The setting turns itself off. Switch the car off and on for the usual angle steering and set speed.

Keep a foot over the brake all the time. The brake always ends it. So do Cancel, a firm hand on the wheel, and a speed below 2.2 or above 7.5 mph.
A side that didn't get to its lock stays the next one, and waits for another Set. Nothing starts or repeats by itself.

If it ends by itself (too fast, too slow, a fault), WhiskersPilot is still on, and its usual steering takes the wheel from wherever it is: brake.

## While the test is on

- Engaged below 10 mph, the set speed is 5 mph, whatever the speed limit, until you disengage. Engaged above 10 mph, it is as always, and the test won't start.
- Angle steering does nothing but the test. The usual torque steers in between.

## What it records

`WhiskersSpasSweepTestResult`: for each try the seconds from Set to the lock, where the wheel stopped, whether it got to 450, the fastest turn, the largest gap
between asked and real angle, the speeds, the hand and the torque sensor (the wobble), why it ended, and 20 samples a second of all that. `events` has the
handshake, `counts` what panda refused. All the messages are in the rlog: 0x390 asked, 0x381 the power steering's state, 0x2B0 the wheel.

Limits: 450 degrees and 125 degrees per second, panda's own. The lock is at about 474. If the wheel stops earlier, it is held where it stopped.
The torque sensor swings 10 times a second while angle steering holds the wheel (drive 0x42), so a hand is the mean over 0.1 s here.
