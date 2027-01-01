# SPAS Parked Lock Test (TEST VERSION ONLY, never merge)

The parked car turns its steering wheel by itself: left to 420 degrees, back to 0, right to 420 degrees, back to 0. About 45 seconds. Started in Settings, no SSH.
Branch `whiskerspilot-spas-parked-settings`, on `55b4d601e`. panda and opendbc are unchanged. The steps, speeds and handshake are those of the test that went
from lock to lock on 2026-12-31. This version, started from Settings, has not been tried in a car yet.

1. Car running, lever in **Park**, **parking brake on**, all doors closed, seat belt on, wheel about straight. Nothing may lean on the wheel or hang in it.
2. Settings, Developer, **SPAS Parked Lock Test** on. WhiskersPilot restarts by itself. Leave Settings.
3. Foot on the **brake** and keep it there. The screen says **Parked Lock Test: Armed** and what is still missing.
4. **Hands off**, arms clear of the spokes. The screen counts down: **Wheel Turns by Itself in 5**. Touching the wheel stops the countdown.
5. It goes: **LEFT 10°, 30, 90, 180, 360, 420**, back to 0, then the same to the right. Keep the foot on the brake.
6. **Parked Lock Test Done**, with the angles it reached. The wheel is yours; it may spring back a little.

To end it: touch the wheel, let go of the brake, or press Cancel. A fault, a steering warning light, an open door or leaving Park ends it too. It never goes
on by itself. The setting goes off as the wheel starts, so every run needs the switch again. Armed but not started, it gives up after ten minutes or when the
car drives off. After the test the usual angle steering is back as soon as the lever leaves Park.

The result is in `WhiskersSpasTestResult`: why it ended, the angles reached, and for each step the time, motor output, wheel speed and hand torque.
The rolling test (SPAS Lock Sweep Test) goes off when this one is switched on, and the other way round.
