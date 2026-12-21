# openpilot driver monitoring — Mr One's approach and whether it ports to an arbitrary fork

Research date: 2026-12-21. All repos cloned under `research/openpilot-dm/repos/`.

## Bottom line

Yes. Driver monitoring (DM) is entirely openpilot userspace code in every fork inspected. It
is not enforced by the panda firmware safety layer, opendbc safety, AGNOS, or any signature
check (`panda/` and `opendbc_repo/opendbc/safety/` contain no DM references). Any fork can
have DM disabled by patching that fork's own DM code, and a 3X with its cabin camera attached
needs no hardware change.

There is no single universal patch:

- The 1.0-generation forks (official, sunnypilot, StarPilot, BluePilot, and Mr One's current
  `3xl`) use a policy daemon: `dmonitoringmodeld` -> `driverStateV2` -> `dmonitoringd` ->
  `driverMonitoringState` -> `selfdrived`/`controlsd`/`modeld`/UI.
- FrogPilot (Oct 2026 snapshot) and IQ.Pilot still use the older event-based DM
  (`driverMonitoringState.events`, `awarenessStatus`), consumed in `controlsd`/`selfdrived`.
- StarPilot has a fork-specific consumer (AOL runtime) that gates on DM state.
- CarrotPilot (Hyundai-focused) already ships a supported off switch: the
  `DriverMonitoringEnabled` boolean (default on; exposed through Carrot Web setting search
  and a 3xCANCEL session gesture). Disabling it makes the DM daemon publish neutral valid
  state (`dm2Disabled=True`) with no alerts, force decel or lockout. It's the only fork found
  with a real setting for this.
- dragonpilot and IQ.Pilot have a "Lite HW" mode that disables DM (and some other things)
  when a tici board lacks a certain i2c device.
- Mr One's builds do it as a code patch. His current 1.0-based fork comments out the DM model
  process and suppresses the selfdrived alerts that then fail; his older branches ignore DM
  inputs and disable the DM processes.

Mr One's current suppression style is effective but blunt (it mutes all comm issues, camera
faults and process-not-running events). A more surgical port on any fork is to keep the DM
signal de-required (add it to the ignore lists) or keep a neutral valid DM state flowing.

## Repositories inspected

| Repo / branch | Commit | Date | Notes |
|---|---|---|---|
| commaai/openpilot master | `9633d1b` | 2026-12-20 | official 1.0 DM policy |
| jihulab.com/mr-one/openpilot `3xl` | `35a3f0c` | 2026-12-20 | Mr One current build, "MR.ONE-openpilot1.0" (sunnypilot 1.0 base) |
| jihulab mr-one/openpilot `StarPilot` | `f141966` | 2026-07-09 | older Mr One, event-DM base |
| jihulab mr-one/openpilot `C3XL` | `0fbca79` | 2026-08-09 | older Mr One, event-DM base |
| github.com/novicetopython/openpilot_mronetodelete | branches `dev`, `FrogPilot`, `dragonpilot`, `SPdevBackup` | 2025-11/12 | "Mr One's forks", 0.9.x era |
| github.com/qq262406286/openpilot `3xl` | mirror | 2026-12 | mirror of jihulab mr-one/openpilot |
| sunnypilot/sunnypilot master | `fa0c401` | 2026-12-20 | staging 2026.003 |
| StarPilotHQ/StarPilot stable | `fe2b7d2` | 2026-12-20 | 1.0 DM + AOL runtime |
| BluePilotDev/bluepilot | `74e1c50` | 2026-12-20 | [BP 8.0], sunnypilot-based |
| FrogAi/FrogPilot | `2f6c13c` | 2026-10-31 | old controlsd/event DM |
| dragonpilot/dragonpilot pre-build | `94ad85c` | 2026-09-29 | policy DM + LITE mode |
| IQLvbs/iqpilot | `e105d77` | 2026-12-13 | event DM + /tmp/lite_hw mode |
| ajouatom/openpilot `carrot-wip` | `67da04a` | 2026-12-21 | CarrotPilot, custom DM2 with off switch |

## What Mr One actually changed

### Current `3xl` branch (1.0, sunnypilot base)

- `openpilot/system/manager/process_config.py:109` — `dmonitoringmodeld` commented out with
  `# disabled`. `dmonitoringd` at line 126 still runs, but its input `driverStateV2` never
  arrives, so it never publishes. DM is dead.
- `openpilot/selfdrive/selfdrived/selfdrived.py` — the alerts that a dead DM pipeline would
  normally raise are turned into `pass#`:
  - `:416` `processNotRunning`
  - `:420` `cameraMalfunction`
  - `:444`, `:446`, `:448` `commIssue` / `commIssueAvgFreq` (all three branches)
  - `:473` `sensorDataInvalid`
  - `:508` `noGps`
- `openpilot/selfdrive/monitoring/policy.py:56` — `_SLEEP_THRESH` raised 0.5 -> 0.75 (less
  sensitive) even though the model normally no longer runs.
- `launch_openpilot.sh:4-8` — preseed `HasAcceptedTerms=2`, `HasAcceptedTermsSP=1.0`,
  `CompletedTrainingVersion=2`, `IsMetric=1` to skip onboarding/training. This matters
  because openpilot's DM onboarding pages wait for `driverMonitoringState` to arrive.
- Result: `driverMonitoringState` stays at its defaults (`lockout=false`,
  `alertLevel=none`, `noResponseForceDecel=false`, `activePolicy=vision`), so DM alerts,
  lockout, force decel and `driverMonitoringEscalation` never happen. Because the service is
  not valid, `sm.all_checks()` fails — which is why the comm/camera/process alerts had to be
  muted.

### Older Mr One branches

- `StarPilot` branch (2026-07): both `dmonitoringmodeld` and `dmonitoringd` commented out in
  `system/manager/process_config.py`; `selfdrive/selfdrived/selfdrived.py` has
  `if True: ignore += ['driverCameraState', 'managerState', 'driverMonitoringState']` and the
  same `pass#` suppression style.
- `C3XL` branch (2026-08): both DM processes still enabled, but `driverCameraState` is
  force-ignored (`if True: ignore += ['driverCameraState', 'managerState']`); process,
  camera and comm alerts suppressed. Its `selfdrive/selfdrived/selfdrived.py:95` holds the
  `if True:`; DM events from `driverMonitoringState.events` still enter at line 221.
- 2025 `dev` branch (sunnypilot 2025.002 base): `selfdrive/controls/controlsd.py` ignores
  `driverCameraState`, `managerState` and `driverMonitoringState`, and suppresses
  `cameraMalfunction`, `commIssue`, `sensorDataInvalid`, `noGps`.
- The 2025 `FrogPilot` branch does the same controlsd ignore list.

So the pattern has been stable across generations: kill the DM model process (or fail the
camera), add the DM/camera signals to ignore lists, and mute the resulting health alerts.
The exact edit sites move with the architecture.

## How DM works in openpilot 1.0 (official/sunnypilot/StarPilot/BluePilot)

Data path: cabin camera -> `camerad` -> `cabinCameraState`; DM model `dmonitoringmodeld`
publishes `driverStateV2`; `dmonitoringd` applies `DRIVER_MONITOR_SETTINGS`
(`openpilot/selfdrive/monitoring/policy.py`) and publishes `driverMonitoringState`;
consumers:

- `selfdrived.py:219-239` — lockout writes `DriverTooDistracted`, raises `tooDistracted`
  (NO_ENTRY), alert levels 1/2/3 become driverDistracted/driverUnresponsive events, DM
  uncertainty becomes an offroad alert.
- `controlsd.py:203-206` — `forceDecel = driverMonitoringState.noResponseForceDecel or
  softDisabling`; also sets `CC.driverMonitoringEscalation`.
- `modeld.py:389` — `isRHD = driverMonitoringState.isRHD`.
- UI driver state / cabin camera preview / onboarding training steps.
- `docs/SAFETY.md:44` asks fork maintainers not to disable or nerf DM; the comma servers may
  penalize it, but the car runs locally.

Defaults if DM never reports are benign (false/none/0) for lockout, alert level and force
decel; the only hard failure is the `sm.all_checks()` health check, which raises `commIssue`
(NO_ENTRY + SOFT_DISABLE). `cameraMalfunction` is raised if `cabinCameraState` /
`driverCameraState` is absent, hence it must also be ignored or removed from `camera_packets`
on camera-less hardware.

## Older event architecture (FrogPilot snapshot, IQ.Pilot, Mr One 2025/C3XL)

`driverMonitoringState` carries an `events` list and `awarenessStatus`; `controlsd` adds the
events and computes `force_decel = awarenessStatus < 0` (`controlsd.py:656`, `:909` in
FrogPilot). `camera_packets` uses old names `roadCameraState`, `driverCameraState`,
`wideRoadCameraState`. Disabling means disabling the DM model (and normally the daemon),
adding `driverMonitoringState` and `driverCameraState` to the consumer ignore lists (or
using the fork's `SIMULATION`/`LITE` path), and muting camera/comm health events.

## Fork-by-fork status

| Fork | DM implementation | Native off switch | What disabling needs | Fork-specific notes |
|---|---|---|---|---|
| official openpilot | 1.0 policy pipeline | No | Disable DM process(es); ignore `driverMonitoringState` (and cabin stream if no camera); or force neutral valid state | `docs/SAFETY.md` says don't nerf; defaults are benign but all_checks would raise commIssue |
| sunnypilot | Same 1.0 pipeline | No (`AlwaysOnDM` only) | Same | `DisableDriverCameraIR` only turns off IR emitters, not DM |
| StarPilot | 1.0 pipeline + AOL runtime | No | Same, but DM service must end up ignored or valid | `selfdrived.py:2137` sets `dm_lockout = not all_checks(['driverMonitoringState']) or ...`; a dead non-ignored service blocks AOL. `aol/dm.py` also reads `alertLevel`/`lockout` |
| BluePilot | Same 1.0 pipeline | No | Same | Companion/BT code reads DM for HUD/status; defaults harmless |
| FrogPilot | old event pipeline (`controlsd`, `monitoring/helpers.py`) | No | Disable DM procs; ignore `driverCameraState`+`driverMonitoringState` in `controlsd`; suppress camera/comm events | `frogpilot/selfdrive/car/toyota/door_control.py` reads `faceDetected`; `AlwaysOnDM` exists |
| dragonpilot | 1.0-style policy | **Yes: `LITE` mode** | Force `LITE=1` or patch like the others | `launch_chffrplus.sh` auto-sets `LITE=1` if `i2cget -y 0 0x10 0x00` is empty; process_config disables DM procs with `and not LITE`; selfdrived treats `LITE` as SIMULATION and ignores DM; also disables `micd`, `soundd`, `modem` and uses beepd |
| IQ.Pilot | old event pipeline | **Yes: `/tmp/lite_hw` / `LITE=1`** | Force marker/env or patch | `launch_chffrplus.sh` sets marker when same i2c probe is empty; `process_config` `driver_monitoring()` returns false; selfdrived removes `driverCameraState` and ignores `driverCameraState`+`driverMonitoringState`; also affects amp/panda hardware handling |
| CarrotPilot | custom DM2 daemon (`dm2d.py`) | **Yes: `DriverMonitoringEnabled`** | Set the param off | Default on, persistent; shown only in Carrot Web setting search. Publish neutral state with `dm2Disabled=True`, `alertLevel=none`, `noResponseForceDecel=false`, awareness 100. 3xCANCEL toggles it per ignition session. `docs/user/en/driver-monitoring.md` documents that OFF removes alerts, force decel, lockout, and interaction monitoring. `DriverMonitoringEnabled` is excluded from backups/restores |
| Mr One | 1.0 fork patch (current); older branches as above | No | — | Current `3xl` kills `dmonitoringmodeld` and mutes comm/camera/process alerts; older branches ignore DM/camera and suppress events |

## Is DM disable enforceable outside userspace?

No. In Mr One's repo, `panda/` and `opendbc_repo/opendbc/safety/` have no DM references.
AGNOS just runs the Python/C++ programs. Installing a fork with a DM patch needs no signed
artifact; the only external wrinkle is comma-server policy/ban risk if the car uploads as a
nerfed build.

## Porting implications / things to decide per fork

- Pick the layer:
  - Remove DM from the graph and de-require its services (close to Mr One, IQ.Pilot/dragonpilot
    Lite). Cheapest edit; must handle `selfdrived` health checks and camera packets.
  - Keep the pipeline but emit a neutral valid state (CarrotPilot's approach). Most
    compatible with fork consumers (AOL, UI, onboarding, RHD detection); more code in the DM
    daemon.
  - Use an existing native mode (CarrotPilot setting; dragonpilot/IQ.Pilot Lite). Note the
    Lite modes change more than DM.
- Check every consumer of `driverMonitoringState` / `driverStateV2` in the chosen fork; a
  patch that works on official may under-shoot on StarPilot (AOL) or FrogPilot (door
  control), and one that works on 1.0 line won't apply to FrogPilot's controlsd-based DM.
- A fresh/reset device's onboarding DM check waits for `driverMonitoringState`; pre-seed
  `HasAcceptedTerms` / `CompletedTrainingVersion` (Mr One does) or keep a valid state.
- Disabling DM removes the terminal "driver unresponsive" force decel (`noResponseForceDecel`)
  and the DM lockout that blocks engagement. With Hyundai openpilot longitudinal and factory
  AEB off, that removes a second automatic braking layer; the user should know that's part of
  "DM off".
- `isRHD` auto-detection goes away (defaults false, correct for a LHD Sonata).
- Tests: openpilot/fork unit tests assert DM behavior; disabling will need corresponding
  test updates. Not run here.
- Fork HEADs move weekly; re-check the line numbers before applying.

## Evidence index (paths in the clones)

Mr One current (3xl): `openpilot/system/manager/process_config.py:109`;
`openpilot/selfdrive/selfdrived/selfdrived.py:416,420,444,446,448,473,508`;
`openpilot/selfdrive/monitoring/policy.py:56`; `launch_openpilot.sh:4-8`.

Mr One older: branch `StarPilot` `system/manager/process_config.py` (both DM procs
commented), `selfdrive/selfdrived/selfdrived.py` `if True:`; branch `C3XL`
`selfdrive/selfdrived/selfdrived.py:95` and `:221`; 2025 `dev` branch
`selfdrive/controls/controlsd.py`.

Official 1.0: `openpilot/selfdrive/monitoring/policy.py`; `.../dmonitoringd.py`;
`.../selfdrived/selfdrived.py:219-239,371-374,450-453`;
`.../controls/controlsd.py:203-206`; `.../modeld/modeld.py:389`;
`openpilot/selfdrive/ui/mici/layouts/onboarding.py:125-128`; `docs/SAFETY.md:44`.

CarrotPilot: `openpilot/common/params_keys.h:433-434`;
`openpilot/selfdrive/monitoring/dm2d.py:127-158,229,267,317`;
`openpilot/selfdrive/monitoring/dm_alerts.py`; `docs/user/en/driver-monitoring.md`.

dragonpilot: `launch_chffrplus.sh` `set_lite_hw`; `system/manager/process_config.py:98,113`;
`selfdrive/selfdrived/selfdrived.py:29,85`.

IQ.Pilot: `launch_chffrplus.sh:32-40`; `iqpilot/selfdrive/selfdrived/selfdrived.py:108-119`;
`iqpilot/system/manager/process_config.py` `driver_monitoring`.

StarPilot: `openpilot/selfdrive/selfdrived/selfdrived.py:2137`;
`openpilot/starpilot/aol/dm.py`; `openpilot/selfdrive/monitoring/dmonitoringd.py`.

## Not verified here

No device was flashed; no runtime test was run. CarrotPilot's behavior is taken from its
source/docs. The 1.0 tests were not executed. Branch contents are snapshots as of the commit
dates above.
