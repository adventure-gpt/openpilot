# Two options that need a change to panda's safety code

**Not approved, not in your WhiskersPilot.** Both are built on separate branches, and their tests pass there. In this version their switches are visible
in Settings and can't be turned on. Nothing here has been tried on a car.

## The one decision

**May WhiskersPilot's safety code (panda) be changed for these two options, each off unless you turn it on?** You can answer for one and not the
other. My recommendation: yes to "set speed down" after a parked check that the car takes the button presses; wait with "steering after braking"
until you have ten ordinary drives behind you.

- Branches: `whiskerspilot-panda-options` in `adventure-gpt/opendbc` and in `adventure-gpt/openpilot`.
- To accept: merge both, and update the panda's firmware (it happens by itself on the 3X).

## 1. Work the car's own cruise control

The factory cruise drives the speed, so the car's emergency braking stays on. WhiskersPilot presses "set speed down" before a curve and "set speed
up" back to **your** set speed afterwards. Speed limits are only shown. Needs WhiskersPilot's own gas and brake turned off (Settings, Developer).

**What changes in panda** (`safety/modes/hyundai.h`): today panda lets WhiskersPilot send only "resume / speed up" while engaged, and "cancel" while
the cruise is on. With safety parameter bit 4096 it also lets "set speed down" through, only while controls are allowed **and** the car's cruise is
engaged, and never together with the main button. The bit does nothing when WhiskersPilot controls the speed itself.

**What could go wrong**

- The cruise control slows more than wanted, for example if the car reads the repeated presses as one long press and steps down by 5 mph.
- A slow car in traffic behind you gets surprised by a slowdown for a curve.
- WhiskersPilot presses "speed up" (which panda already allows today) to return to your set speed. It only does so to undo its own lowering, never
  above what you set, and forgets everything when you press a speed button yourself.
- The factory cruise brakes gently and does not stop for signs or lights. This option does not change that.

## 2. Keep steering after braking

Today any touch of the brake switches everything off. With this, the brake ends only the speed control. The steering pauses while your foot is on
the brake and comes back when you let go. Set (the speed now) or Resume (the speed from before) brings the speed control back. The screen says
"Steering Only", and the engaged outline shows the same as when you press the gas.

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

## How far it is tested

**Off the car, on 2026-12-24.** The tests cover both options: panda's safety tests with the ways out of "steering only"
(`safety/tests/test_hyundai.py`), the button presses through panda's real check (`car/hyundai/tests/test_panda_options.py`), and WhiskersPilot's side
(`openpilot/whiskers/tests/test_panda_options.py`). Tested code: opendbc `e8fb2199`.

| What | Result | Cloud run (whiskers-ci) |
|---|---|---|
| Build and lint | Passed | 51617344702 |
| panda's safety tests, every line and branch of the safety code covered | Passed | 51617344702 |
| panda's mutation tests (small deliberate bugs put into the safety code): 1924 of 1924 caught | Passed | 51617344702 |
| Hyundai car tests, with the button presses | Passed | 51617344702 |
| WhiskersPilot's panda-option tests (11) and feature list tests (12) | Passed | 51617344702 |
| The same 11 tests again, after a simulator fix | Passed | 51620357464 |
| Simulated drives with "steering after braking" switched on: a straight road, and a car ahead that stops | Passed, engaged the whole drive | 51620357464 |

**What this does not show**

- The simulated drives never touch the brake and don't run panda's code. They only show that nothing else breaks with the setting on.
- "Set speed down" was never driven in the simulator.
- The comparison of recorded drives with both options off (process replay) passed in run 51609608756, before the branch took in the newer
  WhiskersPilot. It was not repeated.
- No test on the car, and no run of this firmware on the 3X's panda.
- Unknown until the car: whether the car takes the button presses, whether it steps by 1 or 5, and whether it objects to the override while braking.

## Before turning either on in the car

1. Parked: check in the log that the safety parameter holds the bit and panda reports no blocked messages.
2. "Set speed": on an empty road, one curve; watch that the set speed steps down by 1 and returns. If it jumps by 5, turn it off.
3. "Steering": on an empty road, brake lightly, let go, and confirm the outline and the "Steering Only" message. Then Cancel: steering must stop.
