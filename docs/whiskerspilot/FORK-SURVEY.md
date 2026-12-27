# What other forks have that is worth porting

Written 2026-12-24. For a 2020 Hyundai Sonata SEL Plus and a comma 3X. It leaves out everything already in [IDEAS.md](IDEAS.md) and everything
rejected there. **Read from code, not READMEs. Nothing here was run or tried in a car.**

Paths without a repository name are in this repository (under `openpilot/`). Sizes: **S** under an hour of agent work, **M** a few hours, **L** a day
or more.

## Licenses: read this before copying anything

| Source | License | What we may do |
|---|---|---|
| comma (master and experimental branches), FrogPilot, StarPilot, CarrotPilot, mapd | MIT | Copy, keep the notice and say where it came from |
| sunnypilot (`openpilot/sunnypilot/`, `selfdrive/ui/sunnypilot/`, its opendbc's `sunnypilot/`) | **Not MIT in practice** | Read only, write our own |
| BluePilot (built on sunnypilot, has the same `LICENSE.md`) | Mixed | Read only, write our own |
| dragonpilot | **Non-commercial** (`LICENSE.md` and file headers, Rick Lan) | Don't copy. GitHub's "MIT" badge is wrong for it |
| IQ.Pilot | Proprietary ("IQ.Lvbs License") | Don't copy |

**sunnypilot's headers contradict themselves.** They say "licensed under the MIT License. See the LICENSE.md file", and `LICENSE.md` is a "Custom MIT
License" (commit `6edaf619b`) that needs written permission for commercial or closed use and asks for a visible credit. **This affects
[IDEAS.md](IDEAS.md):** ideas 9 (the chime), 11 (button timing), 13 (stop shaping) and 16 (steering model code) call sunnypilot code MIT. Whoever
builds them should write their own. The model data in `sunnypilot/neural-network-data` is a separate repository that GitHub lists as MIT.

## Shortlist

Twelve, in the order I would assign them. None needs a panda change. All can be built and tested off-car. Each needs a param in `params_keys.h` and an
entry in `whiskers/features.py` and Settings, which the architect owns. "Place" is the tab in Settings, Whiskers.

| # | Feature | Param | Default | Place | Size |
|---|---|---|---|---|---|
| 1 | Wheel button saves a bookmark | `WhiskersWheelBookmark` | on | Drives | S |
| 2 | Relaxed really follows farther | `WhiskersLongFollow` | on | Driving | S |
| 3 | Time before shutting down when parked | `WhiskersShutdownHours` | 30 (as today) | Setup | S |
| 4 | Slow down when steering is at its limit | `WhiskersSteerLimitSlowdown` | off | Driving | S |
| 5 | Pause steering on a turn signal at low speed | `WhiskersSignalPause` | 0 (off) | Driving | S |
| 6 | Amber path while slowing, striped red for a stop | `WhiskersStopColors` | on | Screen | S |
| 7 | Steering effort bar | `WhiskersSteeringBar` | on | Screen | S |
| 8 | Change settings from the phone page | `WhiskersPhoneSettings` | on | Setup | M |
| 9 | Engage and disengage chime volume | `WhiskersChimeVolume` | normal | Alerts | S |
| 10 | Stopped timer | `WhiskersStoppedTimer` | on | Screen | S |
| 11 | Chime when over the speed limit | `WhiskersSpeedChime` | 0 (off) | Alerts | S |
| 12 | Side view from the cabin camera on a turn signal | `WhiskersSideView` | off | Screen | M |

### 1. Wheel button saves a bookmark

- **For the driver.** Press the lane-keeping button on the wheel when something goes wrong. It marks and keeps that part of the drive, without reaching
  for the screen. It feeds idea 8 (reports) and the spoken notes.
- **Source.** No fork code needed. Our opendbc fork already reports the button as `ButtonType.lkas` when the car sends CAN 0x391
  (`opendbc/car/hyundai/interface.py`, flag `HAS_LDA_BUTTON`; `carstate.py`, `lda_button`), and openpilot ignores it. FrogPilot and StarPilot have
  wheel button remapping (`frogpilot/ui/qt/offroad/wheel_settings.cc`).
- **Port.** New `selfdrive/ui/whiskers/wheel_button.py`: its own `messaging.sub_sock('carState', conflate=False)`, drained each frame (`ui_state.sm`
  keeps only the newest message and would miss presses). On a release, call what `MainLayout._on_bookmark_clicked` does
  (`selfdrive/ui/layouts/main.py`). Keep it in the UI process: that process already publishes `userBookmark`, and a service has one publisher.
- **Test.** Real `carState` messages with press and release: one bookmark per press, none with the setting off, none for stale messages.
- **Car.** Yes: that this Sonata has the button on 0x391, and what the car's own cluster does on a press (it may toggle the factory lane keeping).

### 2. Relaxed really follows farther

- **For the driver.** In upstream 1.0, Relaxed keeps the same distance as Standard (`get_T_FOLLOW` in
  `selfdrive/controls/lib/longitudinal_mpc_lib/long_mpc.py`: both 1.45 s, Aggressive 1.25 s). With this on, the wheel's distance button cycles
  three real distances: 1.25, 1.45 and 1.75 s. Standard and Aggressive don't change.
- **Source.** Our own numbers. For comparison, FrogPilot `frogpilot/controls/lib/frogpilot_following.py` and CarrotPilot
  `selfdrive/carrot/t_follow.py` and `cruise_gap.py` have adjustable and speed-dependent gaps.
- **Port.** Read the param in `plannerd` at start, pass a flag through `LongitudinalMpc.update` to `get_T_FOLLOW`. The time gap is a solver
  parameter at run time, so the solver isn't rebuilt. Only ever lengthen. Rain and Ice (planned) needs the same hook: take the longer of the two.
- **Test.** `selfdrive/controls/tests/test_following_distance.py` at 1.75 s; `lead_scenarios.py` must not get worse; with it off, process replay is
  identical.
- **Car.** Only for taste. Needs openpilot longitudinal. The longer gap acts on the lead planner only; the model's own braking is unchanged.

### 3. Time before shutting down when parked

- **For the driver.** Protects the Sonata's 12 V battery, or keeps the 3X awake long enough to copy drives. Upstream shuts down after 30 hours, or
  below 11.8 V.
- **Source.** FrogPilot `frogpilot/common/frogpilot_variables.py` (`DeviceShutdown`, `LowVoltageShutdown`) with `system/hardware/power_monitoring.py`
  there (`2f6c13c`, MIT).
- **Port.** `system/hardware/power_monitoring.py`, `should_shutdown`: replace `MAX_TIME_OFFROAD_S` by the chosen 1, 3, 8 or 30 hours. Read at most
  once a second; a missing or odd value means 30. Leave the voltage cutoff as it is.
- **Test.** `system/hardware/tests/test_power_monitoring.py`: each choice, the default, nonsense, and that the low voltage cutoff still wins.
- **Car.** To measure the real drain. A shorter time also cuts the parked copy to the PC or cloud: say so in the description.

### 4. Slow down when steering is at its limit

- **For the driver.** The Sonata's steering is weak. In a curve where openpilot already asks for all of it and is still falling behind, the car eases
  off a little instead of only asking you to take over.
- **Source.** comma branch [`curve-speed-steering-saturation`](https://github.com/commaai/openpilot/tree/curve-speed-steering-saturation)
  (`48106a093`, MIT): `curve_speed.py` +2 lines, `longitudinal_planner.py` +12.
- **Port.** `CurveSpeed.update(model, roll, steer_saturated)`; in the planner take `saturated`, `active` and `output` from
  `controlsState.lateralControlState`. `plannerd` already subscribes to `controlsState`. It uses the existing limit of 0.5 m/s² and the existing
  rate limit. Keep the torque-control case only.
- **Test.** `CurveSpeed` with saturated and not saturated, real `controlsState` messages, setting off identical, `sim_drive.py` on a tight curve.
- **Car.** Yes. It can't help in a corner the car can't make at all (idea 5). Needs openpilot longitudinal. It is an experiment branch, not merged.

### 5. Pause steering on a turn signal at low speed

- **For the driver.** Turning at a corner with the signal on, openpilot lets go of the wheel instead of fighting you, and comes back a moment after the
  signal stops. Choices: off, below 20, 25 or 30 mph.
- **Source.** StarPilot `openpilot/starpilot/lateral/pause.py` (91 lines, `fe2b7d2`, MIT) and FrogPilot `PauseLateralSpeed`/`PauseLateralOnSignal`.
  sunnypilot has `blinker_pause_lateral.py`: don't copy it.
- **Port.** New `whiskers/signal_pause.py`, one line in `selfdrive/controls/controlsd.py` next to `CC.latActive`. One signal only (not hazards), plus a
  1 s delay after it ends. **Ignore signals that WhiskersPilot itself put on** (`whiskersLaneChange.signalRequest`, or a lane change in progress):
  `CS.leftBlinker` shows the lamp, whoever asked for it. Lane changes without a nudge start at 40 mph, so they don't collide.
- **Test.** Real `CarState` sequences: below and above the speed, hazards, the delay, our own signal, setting off identical.
- **Car.** Yes, for the feel of the hand-back. Panda is unaffected: it is the same as not steering. Show "steering paused" or it looks like a fault.

### 6. Amber path while slowing, striped red for a stop

- **For the driver.** At a glance: does it see that light or stopped car? The path turns amber while the plan slows, striped red only when the plan stops
  or brakes hard.
- **Source.** comma branch [`clarify-path-stop-colors`](https://github.com/commaai/openpilot/tree/clarify-path-stop-colors) (`61cbb321a`, MIT), about 47
  lines in `selfdrive/ui/onroad/model_renderer.py`.
- **Port.** By hand onto our `model_renderer.py` behind the param (the branch is 130 commits behind upstream). Skip its `mici` part.
- **Test.** `onroad_shots.py` with a stop from recorded data, both settings; a unit test of the "stopping" amount.
- **Car.** No. It only shows with openpilot longitudinal. Check that it reads apart from the engaged outline, and for color blind eyes (idea 29):
  stripes, not only color.

### 7. Steering effort bar

- **For the driver.** An arc that fills as openpilot nears the most it can steer. You see the hand-over coming before the alert.
- **Source.** Already in our tree for the small screen: `selfdrive/ui/mici/onroad/torque_bar.py` (259 lines, comma, MIT). sunnypilot's and StarPilot's
  developer overlays show the same and more (`openpilot/starpilot/ui/onroad_torque*.py`, MIT).
- **Port.** Put `TorqueBar` on the big screen through the on-road overlay hook, at the bottom of the camera view, also beside the map. Its thickness and
  margins are sized for the small screen and need scaling.
- **Test.** `onroad_shots.py`: low, high and saturated, with and without the map panel.
- **Car.** No, except to judge the clutter.

### 8. Change settings from the phone page

- **For the driver.** Every Whiskers switch on the phone, instead of tapping through the 3X. Useful for a hands-off owner and for trying things.
- **Source.** The idea from BluePilot's Companion (`bluepilot/backend/companion_settings.py`, don't copy) and CarrotPilot's web settings
  (`selfdrive/carrot_settings.json`, MIT). Ours is simpler because `whiskers/features.py` already lists everything.
- **Port.** `whiskers/navweb.py`: `GET /api/settings` and `POST /api/settings`, behind the existing token; a section in `navweb.html`. Accept only
  params in `features.FEATURES` and only their listed values; refuse `parked` ones while driving and `waits_for` ones always. Never driver
  monitoring, comma's servers or any token. Leave lane changes and Stronger Emergency Braking to the 3X in the first version.
- **Test.** HTTP tests: no token, unknown param, bad value, parked rule, a good change.
- **Car.** No. Risk: anybody with the link can change settings, hence the narrow list.

### 9. Engage and disengage chime volume

- **For the driver.** The chimes you hear all day can be quieter or, for engaging, off. Warnings are never touched.
- **Source.** StarPilot `openpilot/starpilot/audio/alert_volume.py` (MIT) has a volume per sound. sunnypilot's `quiet_mode.py`: don't copy.
- **Port.** `selfdrive/ui/soundd.py`: a factor for `AudibleAlert.engage` and `disengage` only, applied in `get_sound_data`. Choices: normal, quiet,
  and "no engage chime". The disengage chime never goes to zero.
- **Test.** `Soundd.get_sound_data` per alert: warnings and prompts are byte for byte the same in every setting.
- **Car.** Only to choose "quiet" by ear.

### 10. Stopped timer

- **For the driver.** How long you have been at this light. Fun, and it costs one line of text.
- **Source.** StarPilot `openpilot/starpilot/ui/onroad_stopped_timer.py` (70 lines, MIT). FrogPilot `StoppedTimer`.
- **Port.** In the on-road overlay: from `carState.standstill` after 5 s, not in reverse, not in the first minute of a drive. A small "1:23" under
  the speed.
- **Test.** The timer with real messages and a fake clock; a shot.
- **Car.** No.

### 11. Chime when over the speed limit

- **For the driver.** One soft chime after 5 s above the mapped limit plus 5 or 10 mph. Once per stretch.
- **Source.** Our own. sunnypilot and FrogPilot have speed limit warnings. **Builds on the speed limit work:** it needs
  `navInstruction.speedLimit` filled.
- **Port.** `whiskers/speed_chime.py`, called where the planned chimes are raised; choices off, +5, +10. Nothing when there is no limit or it is
  stale.
- **Test.** Hysteresis, a new limit, no limit, stale messages, off.
- **Car.** To learn how often the map is wrong. Never changes speed (decision 4).

### 12. Side view from the cabin camera on a turn signal

- **For the driver.** While you signal, a small picture of that side window. With monitoring off the cabin camera has no other job while driving.
- **Source.** StarPilot `openpilot/starpilot/ui/pip_sidecam.py` (306 lines), `pip_preferences.py`, `pip_render.py` (MIT): its crop for the 3X is a
  center of (315, 548) and (1571, 539) with size 580 in the 1928x1208 frame, and image sides are mirrored.
- **Port.** `selfdrive/ui/whiskers/side_view.py` with `CameraView('camerad', VisionStreamType.VISION_STREAM_DRIVER)` and a crop; follow
  `onroad/cabin_camera_dialog.py`. Only the driver's own signal (not ours), hidden during any alert.
- **Test.** Crop and side selection; a shot from a recorded cabin frame.
- **3X and car.** Yes: the framing, night, whether it costs frames, and whether the camera streams with cabin recording off. **It is not a blind spot
  check**, and the description must say so.

## Everything, ranked

Value for this driver against cost. "Short 3" is number 3 above.

| Rank | Candidate | From | Size | Panda | Verdict |
|---|---|---|---|---|---|
| 1 | Wheel button bookmark | our opendbc; FrogPilot | S | no | Short 1 |
| 2 | Longer Relaxed distance | ours; FrogPilot, CarrotPilot | S | no | Short 2 |
| 3 | Shutdown time when parked | FrogPilot | S | no | Short 3 |
| 4 | Slow down when steering saturates | comma branch | S | no | Short 4 |
| 5 | Pause steering on signal at low speed | StarPilot, FrogPilot | S | no | Short 5 |
| 6 | Stop and slowing path colors | comma branch | S | no | Short 6 |
| 7 | Steering effort bar | comma (in tree) | S | no | Short 7 |
| 8 | Settings from the phone | CarrotPilot, BluePilot | M | no | Short 8 |
| 9 | Chime volume | StarPilot | S | no | Short 9 |
| 10 | Stopped timer | StarPilot, FrogPilot | S | no | Short 10 |
| 11 | Over-the-limit chime | ours | S | no | Short 11 |
| 12 | Cabin side view on signal | StarPilot | M | no | Short 12 |
| 13 | Distance setting shown on screen (bars) | comma `longing-for-more` (`1f67643f0`, small screen only) | S | no | Good with short 2 |
| 14 | Lane change delay: 0.5, 1 or 2 s of signal | FrogPilot `LaneChangeTime`; `SIGNAL_STEADY` in `whiskers/lane_change.py` | S | no | Easy add |
| 15 | Road name on screen | sunnypilot `onroad/road_name.py` (write own) | S | no | With the map details |
| 16 | "10 s ahead" speed badge | comma `codex/smart-speed` (`29e55550f`), 50 lines | S | no | Fun; people may read it as a limit |
| 17 | Steering bias correction from the yaw sensor | comma `lat-torque-yaw-bias` (`975f7f9d0`) | S | no | Test against the learned steering; car |
| 18 | Camera side offset, for a mount off center or lane position | sunnypilot `modeld_v2/camera_offset_helper.py` (write own); CarrotPilot `PathOffset` | S | no | Changes model input; only if it hugs one side |
| 19 | Quicker pull-away on green | comma `better-green-lights` (`25a752098`), +21 lines | S | no | Experimental mode only; car |
| 20 | Faster response when changing personality | comma `better-personalities-hacky` (`31a0e1cbb`) | M | no | Needs opendbc and capnp changes; wait for upstream |
| 21 | Hold speed instead of small slowdowns | comma `speed-intent` (`742681abe`), 186 lines | M | no | Changes braking behavior; wait for upstream |
| 22 | Lifetime and weekly drive totals | sunnypilot `layouts/settings/trips.py` (uses comma's API: write own from our records) | S | no | Extend the drive summary |
| 23 | Manual screen brightness and screen-off time when parked | sunnypilot `display.py`, StarPilot display preferences | S | no | Night screen covers most |
| 24 | Turn request to the model below 20 mph with the signal on | sunnypilot `lane_turn_desire.py` (write own) | S | no | Car only; overlaps the route model's turns |
| 25 | Short press changes set speed by 5 instead of 1 | FrogPilot; `selfdrive/car/cruise.py` | S | no | Long press already does 5 |
| 26 | "You are close" reminder while you drive yourself | ours, `radarState` time gap | S | no | Risk of nagging; factory warning exists |
| 27 | Learn your own curve speed | FrogPilot `curve_speed_profile_learner.py`, StarPilot `curve_speed/` | M | no | After many drives |
| 28 | Parked watch: record on a knock | StarPilot `sentry_mode/` (MIT, about 1,800 lines) | L | no | Cool; needs parked power and cameras, drain unknown |
| 29 | See the lead car's brake lights | CarrotPilot `lead_brake_lights.py` | L | no | Display only, its own vision work |
| 30 | Camera-based blind spot check | CarrotPilot ONNX detection | L | no | The car has radar sensors for this |
| 31 | Loud blind spot warning while signaling | StarPilot `audio/blindspot_alert.py` (37 lines) | S | no | Add to blind spot marks as an option |
| 32 | Cruise buttons that engage or cancel differently | CarrotPilot `CruiseButtonMode` | M | maybe | No |
| 33 | Steering on without cruise ("always on lateral") | FrogPilot, StarPilot, sunnypilot MADS; comma `mads` (`048661da1`) | M | **yes** | Listed only; idea 15 covers it |
| 34 | Set speed down on the factory cruise | sunnypilot `icbm.py` | M | **yes** | Listed only; idea 11 |

## Rejected, and why

- **dragonpilot's coasting (ACM) and CarrotPilot's auto engage, conditional experimental mode, rainbow path, themes, sounds packs, music.** Rejected in
  IDEAS.md.
- **Fuel level or range.** The Sonata's fuel message is always 0.
- **Road edge check for lane changes (sunnypilot `relc.py`).** Ours has one.
- **Forced stops from the map (StarPilot, FrogPilot "Force Stops").** Braking from map data; idea 4 warns instead.
- **Model downloaders and selectors (sunnypilot, dragonpilot).** They fetch from their servers, and most models don't match this code.
- **Cloud services of the forks** (sunnylink, FrogPilot API, carrot_man phone apps, Konik). A third party gets drives or places; WhiskersCloud is ours.
- **Web dashboards with a live HUD (dragonpilot dashy).** Non-commercial license.
- **Speed cameras, traffic light CAN stops, Korean navigation links (CarrotPilot).** Country or car specific, or scraping.
- **Emergency braking by letting 0x160 through (sunnypilot `hkg-canfd-radar-tracks`).** Only for CAN FD cars whose camera sends it. Why, and what there is for the
  Sonata: [AEB.md](AEB.md#what-sunnypilots-branch-for-can-fd-cars-does-and-why-it-cant-do-that-here).
- **Hiding interface elements, always showing the set speed.** Upstream's screen is already small and always shows the set speed box.
- **Plugin framework (`OxygenLiu/openpilot-plugins`).** A layer we don't need in our own fork.
- **mapd and comma's connect web app.** Already part of ideas 3 and 21.

## Sources

Code was read from the local clones below. "Today" is the head on GitHub on 2026-12-24, where it was looked up; it was not read unless the clone is at it.

| Repository | Clone read | Today |
|---|---|---|
| commaai/openpilot | our base `9633d1bc` | master `be1122d0c` (11 newer commits: models, Wi-Fi, fixes; no driver feature) |
| sunnypilot/sunnypilot | `fa0c401` | `5a8d2ec84` |
| StarPilotHQ/StarPilot (`stable`) | `fe2b7d2` | `b30674c9d` |
| FrogAi/FrogPilot | `2f6c13c` | `bf17938cf` |
| ajouatom/openpilot (CarrotPilot, `carrot-wip`) | `67da04a` | `37aecf1c6` |
| BluePilotDev/bluepilot (`bp-dev`) | `74e1c50` | `a4f79d924` |
| dragonpilot/dragonpilot (`pre-build`) | `94ad85c` | `94ad85cfd` |
| IQLvbs/iqpilot | `e105d77` (license only) | not checked |
| pfeiferj/mapd | not cloned | `427675e50` |

comma's branches were read as GitHub diffs against master at the commits given above. Also looked at: `mads2`, `alerts_test` (a developer tool to inject
alerts), `fleet-speed-cap`, `curve-speed-simple`, `curve-speed-launch-boost`, `offroad-power-save`, `summon`, `mici-target-speed` (titles and file
lists only). Looked up only by name and date, code not read: `opgm/openpilot` (GM), `dhvms/KisaPilot` (last push September 2025). No Konik fork of
openpilot turned up. The Mr One branches and `openpilot.distill` are about driver monitoring and training and add nothing for this list.
