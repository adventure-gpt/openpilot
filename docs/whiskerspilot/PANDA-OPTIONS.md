# Options that need a change to panda's safety code

Decided on 2026-12-24, the last one on 2026-12-29:

| Option | Decision | In this version |
|---|---|---|
| Work the Car's Own Cruise Control | **Approved**, after the parked check below | Yes, off by default |
| Keep Steering After Braking | **Held** until there are ten ordinary drives | No. Its switch can't be turned on, and its safety code is not in panda's firmware |
| More Steering Power Below 40 mph | **Approved**: "fix these turn limits, including the car's limit" | Yes, off by default, slow speeds only |
| Quicker Steering Below 34 mph | **Not decided**, built 2026-12-30 on `whiskerspilot-panda-deep` | On that branch only, off by default |

None has been tried in a car.

## 1. Work the car's own cruise control

The factory cruise drives the speed, so the car's emergency braking stays on. WhiskersPilot presses "set speed down" before a curve and "set speed
up" back to **your** set speed afterwards. Speed limits are only shown. Needs WhiskersPilot's own gas and brake turned off (Settings, Developer).

**What changes in panda** (`safety/modes/hyundai.h`): today panda lets WhiskersPilot send only "resume / speed up" while engaged, and "cancel" while
the cruise is on. With safety parameter bit 4096 it also lets "set speed down" through, only while controls are allowed **and** the car's cruise is
engaged, and never together with the main button. The bit does nothing when WhiskersPilot controls the speed itself.

**What could go wrong**

- The cruise control slows more than wanted, for example if the car reads the repeated presses as one long press and steps down by 5 mph.
- Somebody behind you is surprised by a slowdown for a curve.
- WhiskersPilot presses "speed up" (which panda already allows today) to return to your set speed. It only does so to undo its own lowering, never
  above what you set, and forgets everything when you press a speed button yourself.
- The factory cruise brakes gently and does not stop for signs or lights. This option does not change that.

### The parked check

1. With the car off: turn off WhiskersPilot's gas and brake (Settings, Developer), and turn on **Work the Car's Own Cruise Control** (Settings, Whiskers,
   Driving).
2. Start the car and stay parked. Over SSH: `cd /data/openpilot && PYTHONPATH=$PWD /usr/local/venv/bin/python openpilot/tools/whiskers/set_speed_check.py`
3. It has to say **READY**: the option is on in panda, panda gets the car's messages, and it blocked nothing for 10 seconds.

The check can't press the buttons: panda allows that only while the car's cruise is engaged. So whether the Sonata takes the presses shows on the road:
an empty one, one curve. The set speed has to step down by 1 and come back. If it jumps by 5, or does nothing, turn the option off.

## 2. Keep steering after braking

Today any touch of the brake switches everything off. With this, the brake ends only the speed control. The steering pauses while your foot is on
the brake and comes back when you let go. Set (the speed now) or Resume (the speed from before) brings the speed control back. The screen says
"Steering Only", and the outline is the one you see when you press the gas.

**What changes in panda** (`safety/safety.h`, `safety/lateral.h`): with bit 32768, and only where WhiskersPilot controls the speed, a brake press
that ends controls leaves a "steering only" state. Steering commands are accepted in that state while the brake is **not** pressed, with all the usual
torque limits. Gas and brake commands are not accepted. Cancel, the cruise main button, losing WhiskersPilot's heartbeat for three seconds, losing
the car's messages and changing safety mode all end it.

**What could go wrong**

- **You think it is off and it is still steering.** This is the real risk, and the most misunderstood mode in other forks.
- You brake hard to avoid something, let go, and the steering comes back while you are still recovering.
- While braking, WhiskersPilot tells the car that the driver overrides the cruise. Whether the car objects to that with the brake pressed is not
  known; it might show a cruise fault.
- Set or Resume pressed while still on the brake is ignored by the car's rules; press it again after letting go.
- Holding Set down straight after braking is treated as one press.

The car's own emergency braking is unaffected either way: panda still blocks every braking command of that kind from WhiskersPilot.

The code is on the branch `whiskerspilot-panda-options` of `adventure-gpt/opendbc` and `adventure-gpt/openpilot`, tested off the car (runs 51617344702 and
51620357464). Nobody touched the brake in its simulated drives, so they never reached the new state.

Before it is turned on for the first time: an empty road, brake lightly, let go, and confirm the outline and the "Steering Only" message. Then
Cancel: steering must stop.

## 3. More steering power below 40 mph

openpilot asks this Sonata's power steering for at most 384 units of torque. In tight bends and corners that is all used up: at 2.0 to 2.2 m/s² sideways, or with the wheel at some 80° at
walking pace. With the switch on it is **409** up to 34 mph, 384 again from 40 mph on, and in between in a straight line.

- **Why not more:** the motor's torque still followed the request in a straight line at 384, so there is something left. But from 409 on, units like this one are known to report a
  fault, and then the steering is gone for a moment, in the middle of the turn. This gives 6.5% more, about 0.15 m/s².
- **What changes in panda** (`safety/modes/hyundai.h`): with safety parameter bit 2048 the limit depends on the speed that panda itself reads from the wheels. Every other check is as it was:
  how fast the torque may rise and fall, what the driver's hand takes away, the 89 frames at large steering angles. Without the bit the code does what it did.
- Only for the 2020 Sonata. `card` decides at the start of a drive; the steering controller, the car controller and panda read it from the same place.
- **What could go wrong:** a steering fault in a bend, with the dash warning, sooner than today. Then turn it off.
- **Tested:** opendbc's safety tests with full coverage, the mutation test and the tests for this limit in whiskers-ci.

**First in an empty lot, about ten minutes:** at 5 to 15 mph let it steer through tighter and tighter circles, both ways. No warning on the dash, no jerk, no moment without steering. Then
one of the bends where it ran wide. Claude reads the torque and any fault from the recording. Not in traffic before that.

## 4. Quicker steering below 34 mph

`WhiskersLowSpeedTorqueRate`, safety parameter bit 1024. The torque request may rise by 4 per message instead of 3: full strength after 1.0 instead of 1.3 s. Why: [PANDA-REVIEW.md](PANDA-REVIEW.md).

- **What changes in panda** (`safety/modes/hyundai.h`): below 16 m/s by the wheels, 4 per message, and 150 instead of 112 over 250 ms. With 112, three messages that arrive bunched together would be enough for panda to
  drop the steering to zero for a moment. WhiskersPilot itself goes back to 3 at 15 m/s, so the two never disagree at the border.
- **What stays:** the most torque, how fast it falls, what the driver's hand takes away, the cut at large angles. Only the 2020 Sonata.
- **What could go wrong:** the wheel feels jerky or swings at walking pace, or the power steering reports a fault. Then turn it off.
- Upstream would use bit 1024 next. After every upstream sync check that it is still free.

- **Tested off the car** on 2026-12-30, whiskers-ci run 52848454032 on `0b49197fb`: build with panda's firmware, opendbc's safety tests with full coverage, the mutation test, the Hyundai car tests,
  all WhiskersPilot tests, and a simulated straight drive with the option off. It was never on in a simulated drive, and never in a car.

**First in an empty lot:** 5 to 25 mph, gentle and then tight curves both ways, with the switch off and then on. No swinging, no warning on the dash.

## How far the set-speed option is tested

Off the car, on 2026-12-24, opendbc `5e330d2`:

| What | Result | Cloud run |
|---|---|---|
| panda's safety tests, every line and branch of the safety code covered | Passed | 51656971973, 51657823606 |
| panda's mutation tests: every small deliberate bug put into the safety code was caught | Passed | 51657823606 |
| Hyundai car tests, with the presses through panda's real check | Passed | both |
| All WhiskersPilot tests, and three simulated drives with the option off | Passed | 51656971973 |
| Recorded drives with the option off | The same as before | 51656971973 |

**What this does not show:** the option was never on in a simulated drive, and never in a car. Unknown until then: whether the car takes the presses, and
whether it steps by 1 or by 5.
