# Lot test: how much steering torque does the car take?

A **test version for one session on an empty lot**, approved by the operator on 2026-12-30. Branch `whiskerspilot-steering-lot-test`, never merged into the version for driving.
Nothing here has been tried in a car. That the car accepts 512 is a hope.

## What is needed

**No hardware.** The car, the comma 3X, a phone or PC to install the version, and a lot. Not autopark: this car has none, and its power steering reports the parking function as absent
(`CF_Mdps_SPAS_FUNC` = 0, see `STEERING-HARDWARE.md` on `whiskerspilot-steering-hardware`). No laptop in the car either: the turn signal runs the test.

## What the version does

| | |
|---|---|
| Steps | 409, 432, 456, 480, 512. Today's limit is 409 up to 34 mph and 384 above |
| Speed | The car holds 6 mph by itself. More than the usual torque only below 20 mph, down to 384 by 30 mph, and panda checks that itself |
| Each step | Left and right once: torque builds up, is held for 2 s, goes away |
| Quicker rise | If **Quicker Steering Below 34 mph** is on, 409 is driven a second time with 4 instead of 3 per message (panda's check over 250 ms: 150 instead of 112). The higher steps always rise as usual, so that a fault has one cause |
| Ends for good | At the first steering fault. When the motor's output falls below 70% of what the request should give. When, from 456 on, output has risen by less than a third of what it should since 409, twice in a row. After 512. Then: no torque, and the car rolls to a stop |
| Torque goes away | Signal off, a firm hand on the wheel, below 2 or above 8.5 mph, brake, Cancel |
| Off by default | The switch goes off by itself when the car is switched off. Without it this version steers with the usual limits, and the driving model never gets more than those, even with it on |

**Nobody looks out except the driver.** While the test is on, WhiskersPilot doesn't look at what the camera sees, and with WhiskersPilot working the gas and brakes the car's own emergency braking is off.

## Before

1. Install the test version while parked at home: `python openpilot/tools/whiskers/device.py deploy --ref <commit>`, a commit marked READY in the handoff. A single commit holds automatic updates.
2. Drive to the lot **by hand**. This is not a version for the road.
3. The lot: dry, flat, empty, no curbs, poles or people within about 200 by 200 feet, daylight. Tires at the pressure on the door sticker.

## In the lot

1. Car off. Settings, Developer, **Steering Strength Lot Test** on, and confirm. For the quicker rise also **Quicker Steering Below 34 mph** (Whiskers, Driving).
2. Start the car. The screen says **Lot Test 409**. If it doesn't, stop here: the test isn't on.
3. Drive at 5 to 8 mph and press **Set**. Foot over the brake, hands around the wheel without holding it, thumbs outside the spokes: the wheel may turn far and quickly.
4. When it is clear to the left, signal **left**. The car turns left and lets go after about 4 s. Signal off. Then **right**. The screen says what is next and moves on by itself.
5. **Brake at once** if a warning light comes on in the dash, the wheel jerks, anything smells or sounds wrong, or something is in the way. After a warning light the session is over, whatever the screen says. After any
   other braking, press Set again and it goes on with the same step.
6. After a steering fault the screen first says **TAKE CONTROL IMMEDIATELY**, with its alarm: hold the wheel and brake. **Lot Test Done** or **Lot Test Over**: brake, switch the car off. The whole series takes about three minutes. Don't start it a second time after a fault.
7. If a steering warning is still on after switching the car off and on, or the wheel is heavy: don't drive on, call.

## After

1. **The normal version goes back on before the next ordinary drive:** `device.py rollback`, or `deploy --ref whiskerspilot` for the newest one, which also follows updates again. Then `device.py status`.
2. The result is in the param `WhiskersSteeringLotTestResult` (each step with the motor's output left and right, why it ended, the largest wheel angle), and all of it in the recording.
3. The value for driving stays **two steps below the one where it ended**. If everything passed: at most 480 to begin with, as 512 was only held for seconds. More for driving is a new decision of the operator, with its own safety check.

## How "no longer follows" is judged

The power steering reports its motor's output. On this car's drives it was about 0.0375 per unit: 14.4 at 384. At a steady 384 the middle value of one second was between 14.0 and 16.9 in seven places, so it varies by about 1.0,
and one step adds only 0.9. A single step therefore says little. The test compares both sides together with the first step, from 456 on, and drives a suspicious step again. It can still be wrong: a limit just
above 409 would be noticed at 456 or 480, not at 432. A fault or a drop is noticed at once.

## Is there a limit at 180° of wheel angle?

**Not on this car, and it doesn't change this test.** The claim comes from an owner of another model.
- In the recordings the 3X's request still moved the motor past 180°: 13 to 16 at 224° and 384 of request, with 0.2 to 0.3 Nm of hand. The steering session found 24.7 s past 180°, up to 363°, with no fault, the same strength as below 60°.
- A second look at 616 recorded minutes, in the small recordings (10 times a second), finds the same: about 1.2 s past 180° with the hand under 0.5 Nm and the motor pushing further in.
- Not shown: a **long** turn past 180° without a hand. Those moments are short, and the driver had usually just turned the wheel. The test notes the largest angle at full torque, so it may show that as well.
- What does exist is at about 85 to 90°: above it the request has to pause for 2 of every 91 messages, or the unit faults. That is built in, also in this test.

What limits tight turns is torque, not an angle.
