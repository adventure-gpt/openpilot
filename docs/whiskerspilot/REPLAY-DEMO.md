# Replaying a drive on the driving screen

`openpilot/tools/whiskers/replay_demo.py` plays a real drive through the 3X's driving screen, once without navigation and once with it, and writes
videos, stills and a report of what is wrong on the screen.

**On the 3X itself:** this is a computer's tool. To see both on the 3X, tap Settings, Whiskers, **Drive Preview**: [DRIVE-PREVIEW.md](DRIVE-PREVIEW.md).

## The easy way: from any computer, no build

GitHub builds openpilot and runs the demo; you download the result. It takes about an hour, most of it the two driving models on GitHub's CPU.
With `-f demo_args="--no-infer"` it takes about 15 minutes and shows the model output the car logged, which never saw a route.

```
gh workflow run whiskers-ci.yml -R adventure-gpt/openpilot --ref whiskerspilot -f demo=true -f tests=test_replay_demo
gh run list -R adventure-gpt/openpilot --workflow whiskers-ci.yml --branch whiskerspilot -L 1
gh run download <run id> -R adventure-gpt/openpilot -n replay-demo -D replay-demo
```

Options of the tool go in `-f demo_args="--navigation --start 20 --seconds 10"`.

## On Linux with a built openpilot

```
python openpilot/tools/whiskers/replay_demo.py out/                       # both, and the side by side
python openpilot/tools/whiskers/replay_demo.py out/ --navigation          # only with navigation
python openpilot/tools/whiskers/replay_demo.py out/ --no-navigation
```

| Option | Default | |
|---|---|---|
| `--state` | `engaged` | `disengaged`, `override`, or `recorded` to keep what the drive said |
| `--setting NAME=on` or `=off` | night screen off | switch a feature; repeat it for more. The night screen would fade the road away, this drive being at night |
| `--no-longitudinal` | on | the screen as without openpilot longitudinal: no lead marker |
| `--no-infer` | runs the models | show the recorded model output instead; much faster, but it never saw a route |
| `--start`, `--seconds` | all 60 s | a part of the drive |
| `--moments` | five of the sample drive | stills, such as `8 42:stopped` |
| `--tiles` | latest Protomaps build | a `.pmtiles` file or URL |
| `--live-routing`, `--provider` | stored route | ask Valhalla or Mapbox again |

It needs a built openpilot (the build compiles the driving models), `ffmpeg`, and internet for the sample drive (86 MB, kept in
`~/.cache/whiskers_replay_demo`) and the map. It refuses to run on the device.

## Your own drive

```
python openpilot/tools/whiskers/lab/pull_drives.py --host <the 3X's address>   # rlog, road and wide video, to ~/whiskers-lab/drives
python openpilot/tools/whiskers/replay_demo.py out/ --drive ~/whiskers-lab/drives/<drive>--<segment> --destination <latitude>,<longitude>
```

The destination decides where the route goes: pick one that matches the streets the drive took, or navd will rightly reroute. Your videos show where
you were, so keep them to yourself.

## What is in the output

| File | |
|---|---|
| `side_by_side.mp4` | without navigation above, with it below |
| `navigation_off.mp4`, `navigation_on.mp4` | each on its own, 20 fps |
| `compare_<moment>.jpg` | the two at one moment |
| `navigation_*_<moment>.jpg`, `navigation_*_state_*.jpg` | stills, also disengaged, override, a critical alert and the panel hidden |
| `report.md`, `report.json` | the checks and findings |

## What is real and what is not

With the default sample drive:

| | |
|---|---|
| **Real** | The road video, the car's speed and set speed, the radar/lead output, the GPS, the calibration: comma's public test drive (`98395b7c5b27882e/0000002b--2686b5a2d0`, segment 1), 60 s at night (9:20 PM) on West Washington Street, San Diego |
| **Real, computed by this code** | The route and turn instructions (navd, from an OpenStreetMap routing answer), the map (mapsd's renderer on OpenStreetMap tiles), the driving model output (modeld run on the frames: stock without a route, the route-conditioned k-model with one), and every pixel of the screen |
| **Made up** | That openpilot is engaged and drives the car's speed (nobody ever engaged it in this drive), and the critical alert in the one still that has it |
| **Not this car** | A comma four in a Kia EV6, not a comma 3X in your Sonata. The screen is laid out as on the 3X; the camera picture is the comma four's |

The lead marker comes from the recorded radar output, which was made by the drive's own model, not by the one run here.
`selfdrived` is not run, so its alerts don't appear, the tight turn warning's sound and alert among them. The line under the next turn does.

The route turns onto Dove Street, past where the drive ends, so the turn is never taken: the demo shows the countdown, not the turn. The screen is
rendered on a PC's CPU; how smooth it is, and whether the k-model keeps 20 Hz on the 3X, only the device can tell.

openpilot's replay harness sometimes stalls while running a model: a pass that takes no frame for 5 minutes is stopped, says where it stood, and is
run again, three times at most.

## How the checks work

Every piece of text the UI draws is recorded with its box and clip region. A tenth of a second apart, and in every still, the tool looks for text cut
off at its area's edge, shortened with `...`, drawn over other text, or too faint against what is behind it (WCAG contrast, the worst tenth of the
background); and checks the screen against the messages: the speed, the border color for the state, the model's path, the lead marker, the panel
beside the camera only with navigation, the countdown, the line that says whether the model follows the route, and the route drawn on the map.
The path and the lead marker are only looked for once the model has sent something (the sample's first frame has no output), and a check of its
own fails if the model's output is missing for the frames shown. It can't judge whether something looks good: look at the stills.
