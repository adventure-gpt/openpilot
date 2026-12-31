# Restore point and recovery plan — 2026-12-30 21:14 ET

> **Update 2026-12-31, 00:10 ET: the version to come back to is now home13, `92ca095d3f59c825098efb8048418c622e51f2f9`.** Everything below was written for home12.
> After a test, with the car parked and off and the result saved: `device.py deploy --ref 92ca095d3f59c825098efb8048418c622e51f2f9`, then `bash settings/apply.sh drive` in
> `whiskers-lab/release`, then check the version, 0 changed files and the settings. No plain `rollback`, and not `home12.sh`: that one only knows home12.
> home12 `feea26500` is now the first fallback.

**Where the car is now (the point we come back to):**

- 3X: **home12 `feea265003240213fe7f4ee723d1c9398e6b6b94`** (`whiskerspilot-home12`), clean tree, parked and off, `IsOffroad=1`. All checks green.
- Settings (as on the car): Auto Set Speed 1, LimitOver 5, UnansweredStop **0** (Bryan turned it off), SignalPause 10, SignalAtStop 1, RouteLaneChange 1, LimoStop 1, LowSpeedTorque 1, LowSpeedTorqueRate 1, SteerWhileBraking **0, never 1** (with it the engine pushed against the brake, 2026-12-31), SignCamera 1, SeenStops 2, DrivingModel auto, FastGps 1, KeepSpeed 1, CurveSpeed 1; off: TryTurns, AutoLaneChange, LearnedStops, FactoryCameraLead, AttentionCheck, SpokenDirections.
- Next build (not installed): `da89637c9` (as Improvements showed at 21:13 ET).
- Params snapshot, all 201 files: `C:\Users\brobb\whiskers-lab\release\backups\params-home12-feea26500.tgz` and on the 3X `/data/whiskers-params-backup/params-home12-feea26500.tgz`. Also `/data/whiskers-params-backup/d/` on the 3X.

**Fallbacks, newest first (only the served version is installed at a time):**

| Version | Full commit | Note |
|---|---|---|
| home12 | `feea265003240213fe7f4ee723d1c9398e6b6b94` | **the restore point**, installed and verified 21:10 ET |
| home11 | `23e2b02c91dbb8a4d0685d68508acb5823cdd30c` | installed 20:08 ET, verified |
| home10 | `6106bbda716c5fdeb4d65601e333ec126cf9265f` | installed 19:25 ET; AutoSetSpeed had the toll bug |
| home6 | `0ae0828d872491d1cc1ec246280aa7065cc92969` | driven fallback |
| home4 | `1ad143628068d3a30407c186df31c5fc669b60b5` | driven fallback |
| home5 | `30066b5478ec3cdb4dc1ded2d4ef87ecef2d22be` | older fallback |

**Never install** `whiskerspilot-home8` = `f13e3967ac3b77002b53baaf377e177b76da9342` (release rule).

**Restore (car parked and off; ~1–2 minutes):**

```powershell
cd C:\Users\brobb\Documents\WhiskersPilot-release
python openpilot\tools\whiskers\device.py status
# if an experiment build is on the car, undo the last deploy:
python openpilot\tools\whiskers\device.py rollback
# or go straight to the restore point whatever is on the car:
python openpilot\tools\whiskers\device.py deploy --ref feea265003240213fe7f4ee723d1c9398e6b6b94
python openpilot\tools\whiskers\device.py status
```

`device.py rollback` goes back to the version that was there before the last deploy (i.e. home12, if the experiment was deployed over home12). If in doubt, deploy home12 by its full commit above.

**Settings restore** (corrected by release, 21:17 ET): with home12 in the car, parked and off, `home12.sh restore` writes back every drive setting that differs from the snapshot, `home12.sh check` only compares. Both are in `whiskers-lab\release\settings`. Don't unpack all 201 files into `/data/params/d` while WhiskersPilot runs: that also brings back old counters and states.

**A test session, exactly** (release, 21:17 ET, PowerShell):

```powershell
cd C:\Users\brobb\Documents\WhiskersPilot-release
$bash = "C:\Program Files\Git\bin\bash.exe"; $set = "C:/Users/brobb/whiskers-lab/release/settings"
# 1. before: must say "RESTORED: this is the restore point", else stop
& $bash $set/home12.sh check
# 2. the test build, by its full commit
python openpilot\tools\whiskers\device.py deploy --ref <full commit of the test build>
# 3. the test. Then save its result BEFORE going back, home12 deletes it at its start
python openpilot\tools\whiskers\device.py run cat /data/params/d/WhiskersSteeringLotTestResult > result.txt
# 4. back to home12 with the settings from before the deploy, ONCE
python openpilot\tools\whiskers\device.py rollback --settings
# 5. must say "RESTORED: this is the restore point". If only settings differ: home12.sh restore, then check again
& $bash $set/home12.sh check
```

**What rollback does** (read in device_agent.sh and params.cc):

- `deploy` first copies all settings to `/data/whiskers_dev/previous_params`, and keeps the version that was in the car as "previous", already built.
- `rollback` swaps the two versions and leaves the settings as they are. Changes that the test made stay.
- `rollback --settings` also writes that copy back. The drive counter goes back too, so a number can come twice.
- Every version deletes the settings it doesn't know when it starts. That is why the steering test's result was gone after the rollback, and why a test build made from home11 deletes Finish the Turn. `--settings` brings that one back.
- **Only one step back is kept.** A second `rollback` puts the test build in again. After two deploys in a row "previous" is the first test, not home12, and the saved settings are the first test's.
- In those cases: `device.py deploy --ref feea265003240213fe7f4ee723d1c9398e6b6b94`, then `home12.sh restore`. This one needs the internet.
- **Before the first test the car's "previous" is home11.** A rollback without a test deploy before it leaves home12.
- If a test build has other panda code, home12's goes back into the panda at the next start of the car.

**Car-level recovery (independent of the 3X):**

- The 3X is not in the steering loop: the EPS powers and steers the car with the 3X removed. A failed build, a bad OTA or a dead 3X does not stop the car being steered by hand or its factory systems.
- EPS temporary fault (as seen at 432 standing): shift to Park, switch the car off, wait, start again — `steerFaultTemporary` clears and no permanent fault was stored. If a steering light stays on after a restart, or the wheel feels heavy: don't drive, roll back and tell the lead.
- If the 3X will not boot or has no network: the last deployed build is on it; recover by USB/SSH or the comma screen. Do not OTA while `IsOffroad=0`.
- Panda: the tested panda flash procedure can reflash it from the 3X harness (Keep Steering After Braking bit unchanged since home10).

**Rules for the bold on-car experiments:**

1. Deploy over **home12 while parked and off** (`IsOffroad=1`); never while moving.
2. Never leave a test build on the car: after each session `rollback` (or deploy home12), `status`, verify `head=feea26500`, clean, and the settings above.
3. Every test must be logged in `MATRIX.md` with the result and the rollback not later than the end of the session.
4. Bryan is present at the car for anything that moves it; the lead says when.
