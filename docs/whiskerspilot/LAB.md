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
| Stopped and slow cars | `python openpilot/tools/whiskers/lead_scenarios.py` | Whether the planner avoids everything that braking can avoid, with the usual limit and with Stronger Emergency Braking, and with and without the radar's object reports |
| Stopped-car scorecard | `lead_scenarios.py --scorecard --compare` | The same 32 tests at Euro NCAP and IIHS speeds every time, and what changed since the committed `scorecard.json`. After a wanted change, add `--save-reference`. See [RADAR.md](RADAR.md) |
| panda's safety code | `bash opendbc_repo/opendbc/safety/tests/test.sh` | Every car's limits, with 100% of the lines and branches covered. Run it after any change in `opendbc_repo` |
| Navigation, end to end | `python openpilot/tools/whiskers/nav_sim.py ...` | A trip through the real navd, mapsd and screen |
| Model switching | `python openpilot/tools/whiskers/switch_check.py` | Switches only while disengaged |
| Whole stack, closed loop | `. $WHISKERS_LAB/gpu.env; python openpilot/tools/whiskers/sim_drive.py curves` | All processes together; engages and stays engaged. A result only counts near `model_hz` 20 and `model_late_share` 0: a busy PC (a game, say) starves the model of pictures and the car leaves its lane. Then add `--rate 0.25`: slow motion, every clock in every process alike |
| Lane changes, closed loop | `sim_drive.py signal`, `signal_two_way`, `signal_off`, `route` | The car changes lanes on a signal alone and for the route, and not on a two-way road or with the settings off |
| Emergencies, closed loop | `sim_drive.py revealed`, `panic`, each with `--strong-braking` or `--radar gateway` | Each runs twice, with the radar's object reports off and on (`--radar-points off`, `on` or `both`; every other scenario has them off unless told). How hard the Sonata hits a stopped car it sees late, and how WhiskersPilot behaves while the car's own emergency braking acts |
| One-stop brake test | `sim_drive.py one_stop --strong-braking` | That it goes through its steps once, brakes at 6 m/s² and hands back, with panda's safety code in between |
| Install | `openpilot/tools/whiskers/install_rehearsal.sh /tmp/rehearsal` | The device's own install steps against GitHub, then a clean build |

`sim_drive.py` drives a simulated Sonata: real Hyundai CAN messages, with panda's real safety code between WhiskersPilot and the car. A run
fails if panda blocks anything or sees two senders. `--honda` is upstream's simulated Civic, without panda.

In process replay the startup alert's text is the only expected difference. Run it with `WHISKERS_DM=1` to include
dmonitoringd, whose upstream logic is unchanged when DM is turned back on.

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
itself to the GPU.

What is missing is the training loop around it. The world model works at 5 pictures a second and the car's model needs 20, so
the two have to be bridged, and the route map has to follow the simulated car. The `rl/` folder of
[openpilot.distill](https://github.com/YassineYousfi/openpilot.distill) shows the method for a different, smaller model.
