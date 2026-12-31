# Route models

The route model that Auto uses, and comma's two newer ones. Nobody has driven the newer ones in this car.

**The two newer ones are too slow for the comma 3X** (measured on it on 2026-12-24, see [below](#on-the-3x)). The 3X doesn't build them or list
them. They stay selectable on a PC, for the simulator and for comparisons.

## The setting

Settings, Whiskers, Driving, **Driving Model** (param `WhiskersDrivingModel`, default `auto`, applies from the next drive):

| Choice | Value | What drives |
|---|---|---|
| Auto | `auto` | The standard route model while there is a route, the stock model otherwise |
| Stock | `stock` | The stock model only |
| Route Always | `knav` | The standard route model for all driving |
| Newer, Longer Memory | `knav_memory` | As Auto, with the newer model below |
| Newer, Steering Only | `knav_steer` | As Auto, with the newest model below |

A newer one is listed only where it has been built, so not on a 3X. One that is missing gives way to the standard route model, one that
crashes modeld does too, and after two crashes it is no longer offered until the software changes. Each model has its own count.

**The sign camera also looks beside a route model**, on two of the processor's big cores. The graphics chip has no time for it: the route model takes 41 to 46
of its 50 ms, and a look would take about 14 of every 50. On drive 0x20 (2026-12-30) both ran there: up to 5.6 % of the pictures were lost, with "Driving
Model Lagging" four times and once a red "TAKE CONTROL IMMEDIATELY". Parked, the route model gets 0.1 to 0.3 ms slower with a look beside it on the processor.
**Not measured yet: a drive with a route, video and the map.** If the driving model suffers, the looking pauses for a minute and the screen says so.

## The models

All from [`k-model`](https://github.com/commaai/openpilot/tree/k-model) of commaai/openpilot, `driving_supercombo.onnx` at that commit,
MIT like the rest of that repository. The files are Git LFS objects in the same public Hugging Face bucket (`commaai/openpilot-lfs`) as
every other model here; the device pulls them with its updates, as before. No comma server is contacted.

| Here | Commit, date | comma's name | Size |
|---|---|---|---|
| `driving_knav.onnx` (standard) | 986a43c, 2026-12-20 | `intact_10c_s5q_winner` | 65 MB |
| `driving_knav_memory.onnx` | b49e100, 2026-12-22 | `stage6b_sprintB_final` | 71 MB |
| `driving_knav_steer.onnx` | 456c968, 2026-12-23 | `stage9_step5_steer_only_ribbon_mici` | 69 MB |

Inputs, the same as the standard route model's: two camera pictures (`new_img`), `desire`, `traffic_convention`, `action_t`, `nav_map`
(1x1x256x256), `navigation` (47 values), and recurrent state; the memory model keeps one more state (`long_mem`). Outputs: the same
2196 values, including `plan` and `action`. So modeld feeds all of them the same way. The distance is given as `log1p`, with
destinations included, to all three.

The one difference outside modeld: the steering-only model was trained with the map headed by 20 m of route behind and ahead instead
of 50 m. modeld reports the loaded model's window and `mapsd` draws with it.

Its metadata also names two fields of view for the wide camera (`dual_fov_sbig 455,260`) and ends in `mici`, the comma four.
comma's own branch feeds it the usual 455 picture, and so does this fork. Whether it was meant for the 3X's cameras is not known.

Not taken: the `k-model` commits of 2026-12-15 to 19 (older), and `nav-model-integration`, `behavior-cond-big-model` and
`newsyncrl-model`, which are for the big model on comma's external GPU, not for the 3X's own.

## Not ported from the k-model branch

- QCOM compiler options (`qcom_opt/`, `QCOM:IR3`): they need upstream's newer tinygrad and model format. They may make every model faster
  on the 3X; that comes with an upstream sync.
- A turn request to the model below 20 mph with the signal on, no extra acceleration in turns, and `navd`'s 10 Hz and 15 m timing.
  These change how the car drives with any model, so each needs its own decision.

## Build and space

scons compiles each on the device after the stock model, one at a time. A failed or missing one leaves a note instead of the model and
never stops the build. Each newer model is about 70 MB to download and, with its compiled form and git's copy, roughly 200 MB on `/data`.

## Time per frame on the 3X (open)

Parked, with the car off:

```
ssh -i ~/.ssh/whiskerspilot_3x comma@<3X address> 'cd /data/openpilot && PYTHONPATH=$PWD /usr/local/venv/bin/python openpilot/tools/whiskers/model_timing.py'
```

It runs every built model through modeld's own code and prints median, 99th percentile and worst time per frame, memory, and the time
relative to the stock model. It writes nothing. If the screen is off it switches the big CPU cores on for the run and off afterwards.
Driving adds load it can't see. A route model that takes more than 48 ms for 60 frames in a row is given up for that drive.

### On the 3X

Measured on 2026-12-24, parked on the desk, at the clocks it drives with, 400 frames each. modeld has 50 ms for a frame and gives a route model up at 48.

| Model | Typical | Slowest | Relative to stock | Verdict |
|---|---|---|---|---|
| Stock | 32.3 ms | 33.3 ms | 1 | Fits |
| Standard route model | 43.8 ms | 44.5 ms, with the screen drawing too | 1.36 | Fits, with about 4 ms to spare |
| Newer, longer memory | 52.8 ms | 53.1 ms | 1.63 | Never fits |
| Newer, steering only | 52.3 ms | 52.6 ms | 1.62 | Never fits |

With the cameras, the video encoder, the map and the driving screen running too (`desk_drive.py`, the same day), the standard route model took 45.0 ms,
46.2 at most, over 45 seconds, and missed no camera frame. The stock model took 33.0, 34.1 at most. What was missing is the rest of openpilot: the
controls, the logger and the car's messages, which use the processor, not the graphics chip. If the time is ever not enough, WhiskersPilot says "too
slow on this device" and drives on with the stock model.

After an upstream change to the compiler, time them again: `ROUTE_MODELS=all scons` in `/data/openpilot`, then the command above.

## What was measured elsewhere

**No comparison of how the models drive has been run yet**, so nothing here says a newer one is better, and Auto stays as it is.

What is known, from 2026-12-24:

- All three route models and the stock model load and run in ONNX Runtime 1.24.1, with the inputs and outputs above.
- One rough timing of that, on a desktop CPU with 4 threads, blank pictures, 10 frames, the PC busy with other things: stock 44 ms, standard
  route model 110 ms, longer memory 81 ms, steering only 87 ms. It says little about the 3X's GPU and should not decide anything.
- The build finished on a CI machine with the two newer models added. An optional model that fails to compile does not stop a build, so this
  does not show that they compiled.
- openpilot's public CI drives have real intersection turns with both cameras (`d545129f3ca90f28`, `376bf99325883932`,
  `17fc16d840fe9d21`), so route following can be compared without comma5k.

Missing, and how to get it (each is one CI run; they run only when named, so a run of all tests skips them):

| Missing | Run `whiskers-ci.yml` with | Or, on a built checkout |
|---|---|---|
| The built models in modeld's own code against their ONNX, time per frame relative to stock | `-f tests="test_model_eval_tinygrad test_model_eval_drive"` | `model_eval.py tinygrad` |
| Path and speed against what was driven, and against the standard route model | the same run | `model_eval.py drive` |
| No route, the right route and wrong ones at real turns | `-f tests="test_model_eval_turns"` | `model_eval.py turns` |

The script is `openpilot/tools/whiskers/model_eval.py`; results are printed in the run's log. None of it has run, so it may need fixes.

## Still open

- **On a GPU**, the route-following comparison over many real intersections (comma5k; results stay private, see [LAB.md](LAB.md)):

```
M=openpilot/selfdrive/modeld/models
MODELS="knav=$M/driving_knav.onnx memory=$M/driving_knav_memory.onnx steer=$M/driving_knav_steer.onnx"
python -m openpilot.tools.whiskers.lab.route_eval --turns 60 --out newer --models stock=$M/driving_supercombo.onnx $MODELS
python -m openpilot.tools.whiskers.lab.closed_loop --turns 40 --models $MODELS
python -m openpilot.tools.whiskers.lab.lane_check --segments 20 --models stock=$M/driving_supercombo.onnx $MODELS
```
- **In the car**: everything about how they drive.
