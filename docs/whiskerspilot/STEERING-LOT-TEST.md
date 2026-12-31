# Steering strength test in a parking space: how much torque does the car take?

A **test version for one session of about a minute, with the car standing still**, approved by the operator on 2026-12-30. Branch `whiskerspilot-steering-lot-test2`, never merged into the version for driving.
It replaces the first version (`whiskerspilot-steering-lot-test`, f137743f2), which needed a big empty lot. Nothing here has been tried in a car. That the car accepts 512 is a hope.

## Does it work standing still?

| Question | Answer |
|---|---|
| Does WhiskersPilot switch on at 0 mph with the foot on the brake? | **Yes**, seen on six recorded drives of this car (07, 0d, 0e, 0f, 1a, 20). panda allows it too: Set pressed while the foot is already on the brake counts, as long as the car stands |
| What stopped it from steering then? | Only WhiskersPilot's own waiting state ("Release Brake to Engage"). This version skips it while the test is on |
| Does the motor answer requests at 0 mph? | **Not known.** On all drives WhiskersPilot had stopped steering before the car stood: below 1 m/s there is not one usable reading. The test finds out in its first two seconds. If the motor does nothing, the screen says so and the test goes on **rolling at 1 mph, 5 m at a time** |

**Standing still is the hardest case for the steering.** The tires scrub on the spot, so the wheel may hardly move, even at 512. That isn't a failure: what counts is that the power steering takes the request without a fault and its motor
puts out more. If the wheel does turn far at 0 mph, that is a strong result. The power steering also assists differently at 0 mph than at 6 or 30 mph, so a step that passes here is likely, but not proven, to work
while driving. The motor's output is in the result and in the recording for that reason.

## What is needed

**No hardware, no lot.** The car, the comma 3X, and a level driveway or parking space with nobody and nothing within about 3 feet in front, behind and beside the front wheels. For the rolling part, if it comes to that: 20 feet of free room ahead.

## Exact steps

**Before: somebody at the PC installs the version, with the car parked and off** (`device.py deploy --ref <commit>`, about 5 minutes). Don't drive with it.

1. **Car off.** On the 3X: Settings, Developer, **Steering Strength Lot Test** on, then **Turn On**.
2. **Start the engine** (not only the ignition). Seat belt on, doors closed. Turn **Auto Hold** off, and the engine's stop-start too (the button with an A and an arrow), or the engine stops in the middle of it.
3. Wait until the 3X shows **Steering Test 409**. If it doesn't, stop: the test isn't on.
4. **Foot firmly on the brake**, parking brake off, shift to **Drive**, wheel straight. Don't let go of the brake until the end.
5. Hands resting loosely on the outside of the rim, **thumbs out of the wheel**. Press **Set** (if nothing happens, the cruise button first, then Set).
6. It goes by itself: a pull to the left, a pull to the right, then the next step, **409, 432, 456, 480, 512**. Each pull takes about 4 seconds, all of it about 50. The screen says the step and the side.
7. **Steering Test Done** or **Steering Test Over**: shift to **Park**, switch the car off. The test switches itself off with it.
8. Say that you are done, and what you saw: did the wheel move, any light, noise or smell.

**Stop at any time: hold the wheel firmly, or take the foot off the brake, or press Cancel.** The pull is gone at once.
**If a steering light comes on, or something jerks, smells or sounds wrong:** shift to Park, car off. Don't start it a second time. After a fault the 3X may first say **Steering Assist Temporarily Unavailable** or **TAKE CONTROL IMMEDIATELY** with its alarm: that is expected.
If the light is still on after switching the car off and on, or the wheel is heavy: don't drive, call.

If the screen says **Foot came off the brake** or **The car moved**: foot on the brake, press Set, and it goes on with the same step.

### Only if it says "Motor Does Nothing Standing Still"

1. With 20 feet of free, level room ahead: press the brake (that switches WhiskersPilot off), let it go, and press **Set** while the car begins to creep. WhiskersPilot keeps it at 1 mph. Keep the foot **over** the brake.
2. It pulls left and right while rolling, so the car wanders. After 5 m (16 feet) the pull goes away and the car stops by itself. **Brake anyway**: that this works at 1 mph hasn't been tried in the car.
3. Drive back by hand, straighten the wheel, let it creep, press Set again. About five to seven times for all steps.

## Afterwards

1. **The normal version goes back on before the next drive:** `device.py rollback`, then `device.py status`.
2. The result is in the param `WhiskersSteeringLotTestResult`: for every step and side the motor's output, how far the wheel turned, the largest angle, the hand's torque, whether the wheel moved at all, and why it ended.
3. The value for driving stays **two steps below the one where it ended**. If everything passed: at most 480 to begin with, as 512 was only held for seconds and only standing. More for driving is a new decision of the operator, with its own safety check.

## What the version does

| | |
|---|---|
| Steps | 409, 432, 456, 480, 512. Today's limit is 409 up to 34 mph and 384 above |
| Each side | Torque builds up at the usual 3 per message, is held for 2 s (or until the wheel is at 270°), goes away, half a second of rest |
| Torque goes away at once | Firm hand on the wheel, foot off the brake, gas, more than 0.3 m/s or 0.3 m of movement, Cancel. Rolling: brake, more than 5 m. Outside of 0.2 to 0.9 m/s (2 mph) it fades within 0.7 s |
| Ends for good | First steering fault. The power steering's **warning light**, read from the car's own message (it was off in every recording looked at). Output below 70% of what the first step makes one expect. From 456 on, output that has risen by less than a third of what it should since 409, twice in a row. A hand that holds the torque back three times. 90 s of torque in all (it takes about 42), so that the motor stays cool. After 512 |
| panda | Has its own bit for this (32). More than the usual torque in full only up to 3 m/s, and nothing extra from 5 m/s (11 mph) on. The driver's hand always wins, as ever. Set has to be pressed; rolling with the foot on the brake, or pressing the brake afresh, ends all torque |
| Keep Steering After Braking | The version contains it (bit 32768), but leaves it off **while the test is on**. The test doesn't need it, and so the brake pedal ends everything in the simplest way |
| Off by default | The switch goes off by itself when the car is switched off. The driving model never gets the higher steps, even with the test on |

**Nobody looks out except the driver.** While the test is on, WhiskersPilot doesn't look at what the camera sees, and with WhiskersPilot working the gas and brakes the car's own emergency braking is off.

## How "no longer follows" is judged

The power steering reports its motor's output. While driving it was about 0.0375 per unit: 14.4 at 384. The middle value of a second varies by about 1.0, and one step adds only 0.9, so a single step says little. The test
compares both sides together with the first step, from 456 on, and does a suspicious step again. Standing still has its own scale, so only the first step is compared with driving, and only roughly (30%). It can still be wrong: a limit
just above 409 would be noticed at 456 or 480, not at 432. A fault or a drop is noticed at once.

## Is there a limit at 180° of wheel angle?

**Not on this car, and it doesn't change this test.** In the recordings the request still moved the motor up to 363° of wheel angle, with no fault and the same strength as below 60°. What does exist is at about 85 to 90°: above it the
request has to pause for 2 of every 91 messages, or the unit faults. That is built in, also in this test. What limits tight turns is torque, not an angle.
