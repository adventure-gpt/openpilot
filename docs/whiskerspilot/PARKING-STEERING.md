# Does the Sonata's power steering take parking steering?

State of 2026-12-31. **Open. Nothing has been sent to the power steering yet.**

## What the car says by itself (measured)

60 seconds of listening on 2026-12-30, about 9:36 PM ET: parked, engine on, 439,387 messages, nothing sent for it.

| Signal | Value |
|---|---|
| MDPS11 (0x381), 3000 messages | `SPAS_FUNC` 0, `LKAS_FUNC` 1, `CurrMode` 0, `Stat` 1, no warning lamp. The same in every message |
| MDPS12 (0x251), 6000 messages | No fault flags, driver's torque about 0.06 Nm, motor output about 0 |
| SPAS11 (0x390) and SPAS12 (0x4F4), the messages of a parking computer | Not on any bus |
| Version | `DN8 MDPS C 1.00 1.01 56310-L0010 4DNAC101` |

So the unit says that it has lane keeping and no parking steering, and nothing in the car asks for it. That makes "no reaction" the likely answer. It isn't one.

## The test

Branch `whiskerspilot-spas-test`, 770b72497. **A test version only: a temporary exception in panda, never merged, never driven.** Code: `openpilot/whiskers/spas_test.py`.

- It runs only with the lever in Park, parking brake set, belt on, doors closed, foot on the brake and hands off the wheel. It starts after 3 seconds of that and takes about half a minute.
- It sends SPAS11 with the angle that the wheel already has, so there is no reason to move: idle states 0, 1 and 2, with each of three checksums (this car's own kind and two from an older fork).
- Only if the power steering answers with state 2 or higher does the handshake follow (3, 4, 5, then 7 to cancel), still at the same angle.
- A fault, a warning light, 1 degree of movement or motor output above 2 ends it.
- The result is in the param `WhiskersSpasTestResult`. Save it before the next version goes in: it is deleted then.

Two bugs were found in the test and fixed: the card crashed at the first step (b79e54731), and panda expected the wheel's angle in 5 bytes where this car sends 6 (770b72497). With recorded starts of this car, 1199 and 1200 messages now pass and none is blocked.

## What an answer means

- **It reacts:** the unit knows the mode. Moving the wheel is a separate test and a separate decision.
- **It stays silent,** with messages sent and none blocked: this unit probably can't be woken this way. Not proof: the message's rate and layout come from other cars, and we don't fake a speed as the old fork did. Then the torque interceptor is next, built for and fitted in the car. Nothing is ordered.
