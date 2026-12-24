# Finishing the list: who builds what, and how it fits together

Written 2026-12-24. The scope is every idea in [IDEAS.md](IDEAS.md), WhiskersCloud, the eSIM page and the ports from [FORK-SURVEY.md](FORK-SURVEY.md).
Every switch with its default is in [FEATURES.md](FEATURES.md). [STATUS.md](../../STATUS.md) says what is finished; this file only says how it is divided.

## Rules

- One package, one branch `whiskerspilot-<name>`, one worktree. The architect owns the shared files and merges one branch at a time.
- Off by default: whatever changes how the car drives, contacts a new service, records something new, or needs something set up first.
  On by default: what only shows or says something and stays quiet without good data.
- With a feature off, the car behaves as before it existed. Process replay checks that.
- Panda's limits stay. Two ideas need a change there (11 and 15). They are prepared on a branch of the opendbc fork that isn't merged; their switches are
  visible and can't be turned on.
- sunnypilot, BluePilot, dragonpilot and IQ.Pilot code is not copied: their licenses don't allow it, whatever the file headers say.
  comma, FrogPilot, StarPilot and CarrotPilot are MIT.

## Where things plug in

| What | Where | How |
|---|---|---|
| A switch | `whiskers/features.py`, `common/params_keys.h` | One entry in each. Settings, FEATURES.md and the drive's record follow from it |
| A message for the driver | `whiskers/notices.py` | A class with `update(sm, CS, engaged, shown, metric) -> Alert or None`. It can't disengage or slow the car |
| Driving slower | `whiskers/slowdowns.py` | A class with `update(sm, v_ego, a_ego, planned) -> accel or None`. Only ever slower, never beyond the usual limit |
| Something on the camera's picture | `selfdrive/ui/whiskers/overlays/` | An `Overlay` that draws in its place from `Zones` |
| A process | `whiskers/processes.py`, `process_config.py` | A condition. None of them is needed to drive |
| The phone page's API | `GET` and `POST` in `whiskers/share.py`, `whiskers/health.py`; `EXTRA_GET`, `EXTRA_POST` in `navweb.py` | A function for each path |
| A screen for the pictures | `tools/whiskers/ui_shots.py`, `onroad_shots.py` | CI renders them as the artifact `screens` |

New messages, each with one publisher: `whiskersMapInfo` (mapinfod), `whiskersSpeedPlan` and `whiskersBrakeTest` (plannerd), `whiskersAttention`
(selfdrived), `whiskersSpeech` (voiced), `whiskersRoadConditions` (roadinfod). `whiskersCarState` (card) has new fields for wipers, lights, temperature,
tires and the car's own speed limit. The slots 16 to 19 in `custom.capnp` are free.

A source, an overlay or a notice that raises an exception is left out for the rest of the drive, and the log says so.

## Packages

The numbers are those in IDEAS.md.

| Branch | What | Touches |
|---|---|---|
| `upstream` | Merge upstream, its open brake and radar fixes, a nightly trial merge (7), no operating system that isn't tested on a 3X (42) | everywhere, merged first |
| `cloud` | The server, the uploader `cloudd`, the viewer: what connect offers, without comma (21) | `tools/whiskers/cloud/`, `whiskers/cloud.py` |
| `esim` | Settings, Network, eSIM (a separate session) | `selfdrive/ui/.../esim*` |
| `share` | Shared links and tokens (10), address search, the next appointment | `whiskers/share.py`, `navigation/geocode.py`, `navweb.*` |
| `braketest` | The one-stop 6 m/s² test | `whiskers/brake_test.py`, `longitudinal_planner.py` |
| `simcar` | A simulated Sonata that fits the real one (34), learned steering (16), numbers for 13 | `tools/whiskers/`, `latcontrol_torque*` |
| `labtools` | 19, 33, 36, 37, 47, and what 38, 39, 44, 45 and 48 need to start | `tools/whiskers/` |
| `mapinfo` | Limits, stops, signals and curves from the map (3), search without a connection (27) | `navigation/mapinfod.py`, `localmap.py` |
| `stopahead` | Stop ahead warning (4), slowing for map curves (12), over-the-limit chime | `whiskers/stop_ahead.py`, `map_curves.py`, `speed_chime.py`, overlay |
| `carinfo` | Blind spots, lead, temperature, tires, limit on the screen (9), rain and ice (14) | opendbc `hyundai/`, `whiskers/car_state.py`, `rain_ice.py`, overlays |
| `attention` | Are you there (20), stop if nobody answers (18), green light and lead departure (9) | `whiskers/attention.py`, `unanswered_stop.py`, `departures.py` |
| `report` | Report and spoken notes (8), kept moments and clips (32), take-over cases (36), blind comparison (35) | `tools/whiskers/report*`, `whiskers/drive_summary.py` |
| `voice` | Spoken directions (22), voice commands (46) | `whiskers/voiced.py`, `listend.py`, `soundd.py`, recordings |
| `screen` | Night screen (28), larger text and readability (29) | `ui/whiskers/night.py`, `theme.py`, HUD |
| `upkeep` | Settings backup (30), power cut (31), safe start (40), memory (41), health page (43), fast GPS (26) | `whiskers/`, `system/manager` |
| `roadinfo` | Trip preview (23), usual routes (24), roadwork and weather (25) | `whiskers/roadinfod.py`, `road_notices.py`, `navweb.*` |
| `kmodel` | Newer route models (6) | `selfdrive/modeld`, `whiskers/models.py` |
| `longfeel` | Early slowdown (2), smoother stops (13), distance on the dash (17), 11 and 15 prepared | `whiskers/early_slowdown.py`, opendbc branch |
| `portsdrive` | Relaxed follows farther, easing off at the steering limit, signal pause, shutdown time, chime volume | `long_mpc.py`, `curve_speed.py`, `controlsd.py`, `power_monitoring.py`, `soundd.py` |
| `portsui` | Stop colors, steering bar, stopped timer, side view, wheel bookmark, settings on the phone page | `model_renderer.py`, overlays, `navweb.*` |

Done before this: the desk part of 1, the scorecard of 2, and 5; see STATUS.md. `upstream` has 7 and 42, `share` has 10. Map limits never change the
car's speed. What IDEAS.md lists as not worth doing stays out.

## Checks

Merge first, then test (2026-12-24): packages push their code, the architect merges them into `whiskerspilot-architect`, and one cloud run tests the result.
Failures are fixed there. A branch is only tested by itself if it can't be merged yet, or for a single risky question.

1. Every package has its own tests with real messages and `CarParams`: default, on, off, bad input, stale input.
2. One `whiskers-ci` run on the merged branch: all tests, `shots=true`, `replay=true`, `sim="straight follow curves"`, `opendbc=true`.
3. Pictures of every new screen, looked at, before and after.
4. Only then `whiskerspilot`: the 3X updates itself from it.
5. The 3X: the version, `device.py logs --problems`, memory and processor load. What needs the car goes on the list in [DAY-ZERO.md](DAY-ZERO.md).
