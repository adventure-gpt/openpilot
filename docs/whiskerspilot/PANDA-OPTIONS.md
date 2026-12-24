# Two options that need a change to panda's safety code

Decided on 2026-12-24:

| Option | Decision | In this version |
|---|---|---|
| Work the Car's Own Cruise Control | **Approved**, after the parked check below | Yes, off by default |
| Keep Steering After Braking | **Held** until there are ten ordinary drives | No. Its switch can't be turned on, and its safety code is not in panda's firmware |

Neither has been tried in a car.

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
