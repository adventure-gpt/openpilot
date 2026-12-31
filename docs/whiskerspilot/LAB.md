# The lab: testing and training without the car

Everything runs on the desktop (WSL Ubuntu, RTX 5070 Ti). WhiskersPilot itself has to be built first (`tools/op.sh setup`, then
`scons`).

```
openpilot/tools/whiskers/lab/setup.sh ~/whiskers-lab
export WHISKERS_LAB=~/whiskers-lab; source ~/whiskers-lab/venv/bin/activate
```

On Bryan's PC the build is `/root/wp/openpilot` in WSL, the environment is `/root/wp/lab/venv`, and the data and results are
in `/root/wp/lab/data`.

## Before any change goes on the car

From the WhiskersPilot environment (`source .venv/bin/activate`):

| Check | Command | Shows |
|---|---|---|
| Unit tests | `python tools/test_runner.py openpilot/whiskers openpilot/selfdrive/navigation` | Fork behavior: DM off, release gate, model selection, routes, phone page, screens |
| Upstream regression | `python openpilot/selfdrive/test/process_replay/test_processes.py` | Every control process on 16 recorded cars, including a Sonata, against upstream's own output |
| Lost pictures | `python openpilot/tools/whiskers/lost_pictures.py rlog.zst` | What the driver is told when the model loses pictures: one or two in a row nothing, from three on a fault |
| Stopped and slow cars | `python openpilot/tools/whiskers/lead_scenarios.py` | Whether the planner avoids everything that braking can avoid, with the usual limit and with Stronger Emergency Braking, and with and without the radar's object reports |
| Stopped-car scorecard | `lead_scenarios.py --scorecard --compare` | The same 32 tests at Euro NCAP and IIHS speeds every time, and what changed since the committed `scorecard.json`. After a wanted change, add `--save-reference`. See [RADAR.md](RADAR.md) |
| Stops, curves and cars ahead | `approach_check.py <a drive's rlog files>` | What the rule of [APPROACH.md](APPROACH.md) asks for on a recorded drive, false alarms, and stops it didn't see |
| panda's safety code | `bash opendbc_repo/opendbc/safety/tests/test.sh` | Every car's limits, with 100% of the lines and branches covered. Run it after any change in `opendbc_repo` |
| Navigation, end to end | `python openpilot/tools/whiskers/nav_sim.py ...` | A trip through the real navd, mapsd and screen |
| Model switching | `python openpilot/tools/whiskers/switch_check.py` | Switches only while disengaged, or standing with only the steering on |
| Whole stack, closed loop | `. $WHISKERS_LAB/gpu.env; python openpilot/tools/whiskers/sim_drive.py curves` | All processes together; engages and stays engaged. A result only counts near `model_hz` 20 and `model_late_share` 0: a busy PC (a game, say) starves the model of pictures and the car leaves its lane. Then add `--rate 0.25`: slow motion, every clock in every process alike |
| Any situation, closed loop | `python -m openpilot.tools.whiskers.worldsim suite` | What the driving model, planner and steering of this checkout do with stopped cars, cut-ins, braking leads, signs, curves and lane changes, on generated roads or on your own recorded drives with things added. Verdicts, films and numbers, and a comparison of two branches. Doesn't need real time or a graphics card. See [WORLD-SIM.md](WORLD-SIM.md) |
| Lane changes, closed loop | `sim_drive.py signal`, `signal_two_way`, `signal_off`, `route` | The car changes lanes on a signal alone and for the route, and not on a two-way road or with the settings off |
| A narrow lane, closed loop | `sim_drive.py narrow`, and `narrow+WhiskersLaneGuard=0` to compare | Stay Between the Lines keeps the car more than 20 cm from the lines. Without it the driving model cuts the curve closer, and the run fails |
| A road without lines, closed loop | `sim_drive.py unmarked`, and `unmarked+WhiskersKeepRight=0` to compare | Keep Right Without Lines never brings the car within 40 cm of the right edge. The model alone comes to 55 cm there |
| Lanes and roads without lines, on recorded drives | `python -m openpilot.tools.whiskers.lab.lane_replay run OUT.npz <drive> --minutes 1`, then `score OUT.npz` | The real driving model steers a car through the recorded video, with a setting on and off: crossings, distances, where in the road it is without lines |
| Emergencies, closed loop | `sim_drive.py revealed`, `panic`, each with `--strong-braking` or `--radar gateway` | Each runs twice, with the radar's object reports off and on (`--radar-points off`, `on` or `both`; every other scenario has them off unless told). How hard the Sonata hits a stopped car it sees late, and how WhiskersPilot behaves while the car's own emergency braking acts |
| Things that only the radar reports, closed loop | `sim_drive.py clutter`, `clutter_slow`, `clutter_follow`, `clutter_crawl`, with `--radar-points on` | Signs over the road, posts and parked cars beside it, on an empty road at 45 mph, behind a slow car and at a crawl. It has to go on without braking. At a crawl that takes the setting Below 9 mph, Stop Only for Cars the Camera Saw (`+WhiskersCrawlSeen=0` to compare) |
| One-stop brake test | `sim_drive.py one_stop` | That it goes through its steps once, brakes at 6 m/s² and hands back, with panda's safety code in between |
| Install | `openpilot/tools/whiskers/install_rehearsal.sh /tmp/rehearsal` | The device's own install steps against GitHub, then a clean build |

`sim_drive.py` drives a simulated Sonata: real Hyundai CAN messages, with panda's real safety code between WhiskersPilot and the car. A run
fails if panda blocks anything or sees two senders, or if the car waits for the gas after a stop behind another car. `approach_s` is how long
[APPROACH.md](APPROACH.md)'s rule slowed it down for each reason. `--honda` is upstream's simulated Civic, without panda.

Process replay runs twice. With the settings off that change the driving (`replay_upstream.py`), the startup alert's text and driver monitoring are the
only expected differences from upstream, and `replay_check.py` fails on any other. With the settings as they come, `replay_check.py --settings` lists
what they change on which of the 16 recorded cars, for you to read. A replay is open loop: the car doesn't answer, so a small wish for the steering can
show as a large torque. Run it with `WHISKERS_DM=1` to include dmonitoringd, whose upstream logic is unchanged when DM is turned back on.

## Does the model follow routes?

```
python -m openpilot.tools.whiskers.lab.find_turns --segments 1500   # real intersection turns in comma5k
python -m openpilot.tools.whiskers.lab.route_eval --turns 60
```

Shows the model the same video of a real intersection four ways: no route, the right route, the opposite turn, straight on. A
model that follows routes changes its plan; one that doesn't, plans the same thing every time. It is open loop, so it measures
what the model intends, not how a whole turn would go.

`closed_loop.py` goes a step further: the model steers a simulated car through the same video, shifted to where the car would be.

## Does it know which lanes are there?

```
python -m openpilot.tools.whiskers.lab.lane_check --segments 20 --sheet
```

On real highway video: whether the lanes `lane_change.py` relies on were seen before drivers moved into them, and whether both
driving models plan a lane change, to the right side, when asked.

**comma5k results are confidential.** Its license allows development use, and treats benchmark results as comma's confidential
information. This repository is public: results stay in `$WHISKERS_LAB/results` and never get committed.

## Your own drives

```
python openpilot/tools/whiskers/lab/pull_drives.py --host <3X address> --drives 3
python -m openpilot.tools.whiskers.lab.label_drives
```

The mode each drive was made in comes along, see [RESEARCH-LOGGING.md](RESEARCH-LOGGING.md).

Two checks that need only the logs, for any Hyundai: `hard_brake_check.py` lists when Stronger Emergency Braking would have stepped in and what
the car did with firm requests ([BRAKING.md](BRAKING.md)); `aeb_check.py` says whether the car's own emergency braking is on
([AEB.md](AEB.md)).

`label_drives` works out where the car went at every camera frame from the logs. On a test drive its paths agree with GPS to
about 0.7 m five seconds ahead, GPS error included. openpilot.distill's localizer needs a comma four; this one works on a 3X.

## Fine-tuning

```
python -m openpilot.tools.whiskers.lab.finetune --turns 100 --out tuned.onnx
python -m openpilot.tools.whiskers.lab.route_eval --turns 60 --out compare \
  --models before=openpilot/selfdrive/modeld/models/driving_knav.onnx after=$WHISKERS_LAB/models/tuned.onnx
```

This trains the actual model file the 3X runs (`onnx_torch.py` runs the ONNX graph in PyTorch) and writes only the weights back,
so the result builds and runs exactly like the original. The vision part stays frozen, and distillation from the original holds
everything except the plan in place.

**Do not drive a fine-tuned model because these numbers improved.** It learns from recordings in which the car was always
where a human put it, so it never learns to recover from its own small errors. comma solves that by training in a simulator
afterwards.

## The world model: closed-loop training, next

```
python -m openpilot.tools.whiskers.lab.worldmodel_check
```

comma's public world model (`commaai/worldmodel-4B`) predicts what the cameras would see next, given how the car moves. That is
the simulator the step above needs. It runs on the RTX 5070 Ti in 4.3 GB, 7 to 10 times slower than real time, and what it
predicts follows the real recording closely when given the car's real motion. The first run spends several minutes tuning
itself to the GPU. On an RTX 4070 Laptop with 8 GB it takes 5.5 GB and 6.4 s per picture, 32 times slower than real time.
[WhiskersSim](WORLD-SIM.md) can drive in it.

What is missing is the training loop around it. The world model works at 5 pictures a second and the car's model needs 20, so
the two have to be bridged, and the route map has to follow the simulated car. The `rl/` folder of
[openpilot.distill](https://github.com/YassineYousfi/openpilot.distill) shows the method for a different, smaller model.

## The desktop tools

Seven things to run on the PC over drives copied from the 3X. They are not on the device and have no setting: nothing runs until you run it.
Everything they write stays next to your drives, and nothing about a drive is sent anywhere. Run them in the lab environment on WSL, from the
checkout (`setup.sh` installs what they need; the video ones also need `ffmpeg`). Get drives with `lab/pull_drives.py`, then:

```
export WHISKERS_LAB=~/whiskers-lab; source $WHISKERS_LAB/venv/bin/activate; . $WHISKERS_LAB/gpu.env
```

How they were checked: unit tests with real cereal messages and the real planner (`test_labtools.py`), and the real models on the processor over
upstream's public test recording (`test_labtools_heavy.py`, `test_labtools_bigmodel.py`, run by name in CI). **None has run on your drives or on
the graphics card yet**, so the times given here are estimates.

### Would driver monitoring have complained? (idea 19)

```
python -m openpilot.tools.whiskers.lab.dm_review $WHISKERS_LAB/drives
```

Turn on Shadow Driver Monitoring first, or drive with monitoring on: the drive needs the camera model's view of you. It runs the real policy
(`selfdrive/monitoring/policy.py`) with upstream's timings and two more patient ones (`--timing mine:vision=7/11/17,wheel=20/35/50` adds yours),
and prints alerts, lockouts and likely wrong complaints per hour, by reason: glasses, a mirror or shoulder check, one hand on the wheel. "Likely"
is a rule of thumb from the signals (`why()` in the tool), not the truth. A drive where openpilot was never on is judged as if it had steered the
whole way (`--engaged logged` to count only the real engagement). The report is `dm_review.json`.

### Search your drives by words (idea 33)

```
python -m openpilot.tools.whiskers.lab.drive_search index ~/Videos/WhiskersPilot        # or $WHISKERS_LAB/drives
python -m openpilot.tools.whiskers.lab.drive_search search ~/Videos/WhiskersPilot "a truck beside me" "heavy rain"
```

SigLIP 2 (Apache-2.0), one picture a second. The first run asks before downloading the model (4.5 GB with a graphics card, 1.5 GB for the small one
without). Indexing waits while the computer is in use (processor, graphics card and, under WSL, Windows' own processor load) and can be stopped at
any time. The dashcam sync has no such check, so this is its own (`lab/idle.py`). The index is `.whiskers_search` next to the drives; `search` writes
`search.html` there, with a picture and the time of each match. The camera that looks into the car is never read. It is worth it after some 20
hours of drives; at one picture a second that is 72,000 pictures, minutes of work on the card (estimate).

### Ask the big model (idea 37)

```
python -m openpilot.tools.whiskers.lab.big_model_check $WHISKERS_LAB/drives
```

Runs comma's big model next to the 3X's stock model over each new drive and lists the moments where only one of them sees a stopped car, a slower
car or a stop, hardest braking first: `big_model.json` next to the drive, for the drive report. The big model is the newest one comma published as
ONNX (766 MB, 2026-09-14, downloaded once after asking). Newer ones only come compiled for comma's external graphics unit and can't run on a
desktop card, so this compares an older big model with today's small one. A moment is something to watch, not a verdict. It compares what the
models say about the recorded video (open loop); it doesn't use the route model.

### A second pair of eyes for signs and lights (idea 47)

```
python -m openpilot.tools.whiskers.lab.sign_check $WHISKERS_LAB/drives
```

RT-DETRv2 (Apache-2.0, not the AGPL detectors) over the road video. For every approach to a stop sign or light: the estimated distance, what the
car did, and what the driving model planned (its `modelV2` in the log), ending in a verdict such as "ignored by the model". `signs.json` next to
the drive. Distances come from the size in the picture and are rough; whether a light is red is guessed from the lit lamp's color. Sideways and
far-off signs are left out, so a missing one isn't proof.

The small network that looks for signs and lights in the car has its own labels, training and judgment in `lab/signs`:
[ROAD-SIGNS.md](ROAD-SIGNS.md#new-drives-make-it-better).

### Every take-over as a test (idea 36)

```
python -m openpilot.tools.whiskers.lab.takeover_suite $WHISKERS_LAB/cases
python -m openpilot.tools.whiskers.lab.takeover_suite $WHISKERS_LAB/cases --model tuned.onnx --compare $WHISKERS_LAB/cases/results/driving_supercombo.json
```

A case is a folder `cases/<id>/`: `rlog.zst` of 20 seconds (with `carParams`, which may be stamped at the start), the road video whose first frame
is the log's first (`qcamera.ts`, or `fcamera.hevc` and `ecamera.hevc`), and `case.json`: `{"kind": ..., "moment": seconds from the log's start,
"driver": "braked" | "steered" | "gas"}`. `tools/whiskers/takeovers.py make` (REPORT.md) cuts them from your drives, and its `run` and `table` use this suite. The model, radard and the longitudinal planner run over it with openpilot
in charge and without the set speed limiting it; only what happens up to the moment counts. The table says whether it would have slowed or stopped
(and how long before you), not slowed where you pushed on, or steered at least half as much as your correction. It is open loop: what the model
and planner meant to do, not how it would have ended. The small video is below the model's own resolution, so a verdict from it is weaker than one
from the full one.

### Staged research runs (ideas 38, 39, 44, 45, 48)

```
python -m openpilot.tools.whiskers.lab.experiments list
python -m openpilot.tools.whiskers.lab.experiments rl --dry-run    # steps, disk and graphics memory, what it shows, when to stop
python -m openpilot.tools.whiskers.lab.experiments rl --start      # nothing starts without this
```

**Nothing has been started.** Each was written from the repository's own code at a pinned commit, and none has run on this PC. A step that finished is
not done again. The times and sizes are estimates.

| Run | What the first run does | Needs | Stop here if |
|---|---|---|---|
| `rl` (38) | comma's [openpilot.distill](https://github.com/YassineYousfi/openpilot.distill) `rl` loop, unchanged: its own small model distilled from 200 comma5k segments, then trained in the world model | 40 GB of disk, 12 GB of graphics memory, about a night | the loss of the last fifth of 200 steps isn't below 70% of the first fifth's. Its loss is noisy and it trains on one segment, so it shows that the machinery runs and learns, nothing about driving |
| `stops` (39) | collects the approaches `big_model_check` and `sign_check` flagged into `stops.json`. **The training on them isn't written**: it depends on how `rl` turns out with the route model | minutes | fewer than a few hundred approaches, or `rl` didn't pass |
| `dream` (44) `--minute <drive folder> --at <s>` | paints a stopped car into ten seconds of your drive and lets the world model continue (`dream_car.py`); `dream_car.jpg` and `.json` | 6 GB of disk, 8 GB of graphics memory, minutes | the model paints the car away (`car_kept_to_the_end` false) |
| `hugsim` (45) | [HUGSIM](https://github.com/hyzhou404/HUGSIM)'s ready-made nuScenes scene 0383, which has no other cars and needs no map, driven in its closed loop by a driver that only goes straight | 25 GB of disk, 8 GB of graphics memory, an evening | it doesn't compile on the card |
| `sonata` (48) | nothing yet: it waits for `rl` and for the learned Sonata (idea 34) | | |

Two things found while staging them. HUGSIM pins torch 2.4 with CUDA 11.8, which has no code for an RTX 50 series card, so the runner changes it to
torch 2.7.1 with CUDA 12.8 before installing; whether HUGSIM's compiled parts build with that is exactly what the first run finds out. And distill's
`rl` teacher is the 1.8 GB big model of August 2026 its README names, not the newer one `big_model_check` uses.

`dream_car.py --dry-run` only paints the car in, without the world model, on any computer: a quick look at whether it sits on the road.
comma5k results stay private, as everywhere in the lab.
