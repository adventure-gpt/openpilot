# Rolling test of a torque request of 432: design

Design of 2026-12-30. **Not built, not approved, never tried.** 409 stays the value for driving.

## The short answer

1. **432 will probably fault while rolling too.** The recording points to a check on the requested number, not to the load of the standing tires.
2. **Not on a street.** To reach 432 the torque needs 1.4 s, and the car swerves meanwhile: at least 6 to 7.5 ft sideways, 10 to 13 ft with a useful hold (estimate). It needs an empty lot.
3. **The prize is 5.6% over today's 409.** The often named 12 to 15% is against 384.
4. **My advice: skip it**, unless a certain answer is worth a new panda exception and one more session to Bryan.

## What the standstill test really showed

Drive `00000024--ac8b6f1c69`, 2026-12-30 21:02 ET, build 8a20fe462, times in the recording:

| | 409 left | 409 right | 432 left |
|---|---|---|---|
| Held | 2 s | 2 s | not at all |
| Highest motor output | 17.0 | 17.1 | 17.6 |
| Middle value of the output | 15.3 | 15.1 | too short for one |
| Wheel turned | 9.2° | 12.5° | 10.6° |
| Fault | none | none | **0.07 s after passing 409, as the request reached 432** |

- **The load was almost the same.** The unit worked for 2 s per side against the standing tires with peaks of 17.0 and 17.1 and didn't mind. Then it faulted within 0.07 s of a larger request.
- **The motor's output follows the request, not the tires:** about 0.0375 per unit, standing and rolling. Rolling changes how far the wheel turns, not how much the motor gives.
- Older Hyundai and Kia units are known to fault above 409.
- **What one fault can't tell:** whether the limit is 409 with a short delay, or a value up to 432, or whether it changes with speed. Only that last point could make rolling different.
- The 17.1 to 17.6 at 432 are peaks. Compared with the *middle* value of 15.3 at 409 they look like 12 to 15% more. Peak against peak it is about 3%, over 0.07 s: no measurement of a gain.

## Why not a quiet straight street

At 16 to 21 mph this car reached 1.4 to 1.7 m/s² sideways at the torque limit (measured). Torque rises by 3 and falls by 7 every 10 ms. Calculated from that, with nobody correcting:

| 432 held for | Sideways when the torque is gone | Car points away by | Way driven at 17.5 mph |
|---|---|---|---|
| 0.05 s, the shortest | 6 to 7.5 ft | 12 to 14° | 65 ft |
| **0.5 s** | **10 to 12.5 ft** | **16 to 20°** | **76 to 78 ft** |
| 2 s, as standing | 30 to 36 ft | 33 to 40° | 115 ft |

And it goes on drifting until the driver steers back. A car in a 10 ft lane has about 2 ft on each side. Holding the wheel straight by hand is no way out: panda takes torque away when the driver pulls against it, so 432 would never be reached.

## The test, if it is wanted

**Place:** empty, dry, level lot, no curbs, poles or people: at least 250 ft long and 100 ft wide, starting in the middle. Daylight, Bryan alone in the car.

**Two parts, and the first usually ends it:**

| Part | Speed | Runs | What it answers |
|---|---|---|---|
| 1 | 1 to 2 mph | 409 left, 432 left, 409 right, 432 right; 0.5 s each | Is it the standing tires? They no longer scrub at walking speed. The car moves about 10 ft per run |
| 2, only if part 1 passes | 15 to 17 mph | The same four, then 432 twice more per side | Does it hold at speed? |

**A run:** drive straight, press Set, hands around the wheel without holding it, foot over the brake. One pulse to one side, torque back to 0, "Steer back, brake" on the screen. The next run needs Set again.
Steering is on for about 3 s per run, so 12 s in part 1 and 24 s in part 2. With driving back it takes **5 to 10 minutes, not one** (estimate).

**Torque rises by 3 per message, as in the standing test.** Quicker Steering (4) is on in the drive settings and has to be off here, so that only the speed is different.

**At the end** the test switches WhiskersPilot off by itself, and the screen says "Press Cancel, then shift to Park". The standing test stayed engaged after the fault, so the lever passing R set off the red Reverse Gear alert.

**It ends for good at:** the first steering fault or warning light, output below 70% of what is expected.
**The torque goes away at once at:** a hand on the wheel, brake, gas, more than 18 mph, more than 2.0 m/s² sideways, more than 20° off the starting direction, 3.5 s since the start of the pulse.

**What to expect at a fault:** the 3X's steering is gone at once and the car runs straighter. The normal power steering should stay, as it did standing; that hasn't been seen at speed.

## What the results mean

| Result | Then |
|---|---|
| Fault at 432 in part 1 or 2 | The lane-keeping input ends at 409. Close the subject |
| All runs pass | **Not yet a driving value.** 432 would be the highest value ever seen to work, with an unknown edge above it, and a fault in a corner takes the steering away. First a session with long holds, then a new decision |

Even then it is worth little: from 409 to 432 is 5.6%, about 0.9 more output. Ordinary corners need 16 to 20, and 409 gives about 15.3, 432 would give about 16.2.

## What building it takes

- An own test branch from the installed version, never merged. The standing test has no such mode: its rolling part runs at 1 mph and it allows 512 only up to 2 m/s.
- **A new panda exception:** 432 up to 18 mph, own safety bit, off by default, with safety, coverage and mutation tests. The approval for 512 was for the one session that is over, so this needs **Bryan's own yes**.
- Simulated sessions: all runs pass, fault in each part, hand, brake, too fast, too far sideways.
- Install only with the car parked and Bryan ready, roll back right after, as last time.

## Decisions of 2026-12-30

- 409 stays for driving. 432 is not adopted.
- Parking steering: ruled out as a simple switch that evening, as the unit reports `CF_Mdps_SPAS_FUNC` = 0. Since then a `SPAS11` test has been prepared to check it directly (session a25bd625, `STEERING-CAN-FINDINGS.md` in the handoff folder). **Its result comes before the next interceptor step.**
- The [torque interceptor](TORQUE-INTERCEPTOR.md) is otherwise the way to more strength, on a bench. The free steps are approved: photos under the dash, a dealer's parts desk (sensor connector, used column price). **Orders are on hold: no purchase without Bryan's explicit word.**
- After the 409/432 test Bryan reported no steering light and no heavy wheel. The fault was temporary and cleared itself.
