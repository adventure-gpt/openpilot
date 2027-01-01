# WhiskersSim: any situation, driven by the real software

A simulator for questions like "what if a car had stood there?". It drives a recorded road or a generated one, puts in what you describe, and lets the
real driving model, planner and steering decide. Then it says whether that was good enough, with a film, curves and numbers.

It finds problems. It doesn't show that something is safe on the road: see [How far to believe it](#how-far-to-believe-it).

```
python -m openpilot.tools.whiskers.worldsim list
python -m openpilot.tools.whiskers.worldsim run "stopped car 45 mph" --video
python -m openpilot.tools.whiskers.worldsim run --speed 45mph --add "car ahead=80 speed=0"
python -m openpilot.tools.whiskers.worldsim run --drive 00000007 --at 12:20 --add "car ahead=60 speed=0" --video --without
python -m openpilot.tools.whiskers.worldsim suite --jobs 3 --threads 1
```

Everything runs in openpilot's own built environment on Linux. A graphics card is used if onnxruntime can, and isn't needed. `list`, `show`, `report`
and `compare` also run on Windows with just Python and numpy. Without a Linux computer, let GitHub drive (generated roads only, the repository is public):

```
gh workflow run whiskers-ci.yml -R adventure-gpt/openpilot --ref whiskerspilot-worldsim -f worldsim=suite
gh workflow run whiskers-ci.yml -R adventure-gpt/openpilot --ref whiskerspilot-worldsim -f worldsim=suite -f worldsim_ref=some-branch
gh run download <run> -R adventure-gpt/openpilot -D results && python -m openpilot.tools.whiskers.worldsim report results
```

The second line drives **another branch's software** with this simulator, for a before and after. The tests of that run are that branch's too, so `-f tests=test_seen_stops` names one of its own. A suite takes GitHub about three minutes once it is built.

**The run goes red on what is new.** After `worldsim=suite`, the job *worldsim against the known failures* holds all 29 scenes against
`openpilot/tools/whiskers/worldsim/baseline.json`: a scene that passed and no longer does, a new scene that fails, a known failure that hits harder, comes closer, stands longer
or fails in a new way, and a scene that didn't run. The known failures are accepted for now, not fine. When one is mended, or a change is meant, read what changed and then
make the baseline anew from the downloaded results: `python openpilot/tools/whiskers/worldsim/guard.py results --write "run, version, date"`. Only `worldsim=suite` is judged:
`run`, `sweep`, and a suite with options or of your own have other scenes.

## What is real and what isn't

| Part | What it is |
|---|---|
| Driving model | The shipped ONNX file, bit for bit as on the device: the standard one, or the route model where a route is on. `--model` takes another one: `stock`, `knav`, `knav-steer`, `knav-memory` or a path |
| The route | A recorded drive has one where it had one then, with the next turn that the model was told of. `--route` puts one on a generated road, `--no-route` takes it away. mapsd's own code draws the map, but only this road: no side streets, no tiles, no network |
| modeld's glue, radard, plannerd's planner, controlsd | This checkout's own classes with real messages between them, one step at a time in one process. Another branch is tested by running this in it |
| Settings | This version's defaults, as manager writes them on a new device. `--set WhiskersStrongBraking=0` changes one |
| Pictures | On a recorded drive the real video, moved to where the simulated car is. On a generated road a drawing. With `--world-model` a dream |
| The sign camera | Only in versions that have one (`whiskerspilot-visionstops`), with `--set WhiskersSignCamera=1 --set WhiskersSeenStops=2`: its own network, map matching, line search and planner, four looks a second at the road camera's picture in its real size. `--sign-network FILE` takes another network, `--sign-network perfect` one that recognizes everything drawn |
| The car | A small model of the operator's Sonata: its measured steering delay (0.39 s), braking delay and limits. `--disturb 1 --seeds 5` tries cars that differ |
| Other cars, people, signs, lights | Drawn into the picture, and exact in the geometry that decides about a crash |
| Not in it | card, panda, selfdrived, the CAN bus and the engage logic. `sim_drive.py` covers those ([LAB.md](LAB.md)) |

Because the steps wait for each other, a busy computer makes a run slower and never different: a laptop's graphics card and GitHub's processors gave the same
verdicts and the same impact speeds, to 1 mph.

## Describing a situation

`--add` takes one thing at a time, and can be used often:

| | |
|---|---|
| `car ahead=80 speed=0` | stands 80 m ahead of the bumper. Also `suv`, `truck`, `person`, `cone` and `barrier`; `side=1.7` is meters to the right of the lane's middle |
| `car ahead=15 lane=-1@0,-1@2,0@4.5 speed=ego-10mph` | cuts in from the left between 2 and 4.5 s |
| `car ahead=35 speed=45mph@0,45mph@4,0@8` | brakes to a stop |
| `person ahead=60 side=5@0,5@1,-5@7` | crosses from the right |
| `cyclist ahead=80 speed=12mph side=1.3` | rides half a meter inside the right line |
| `stop-sign ahead=150 map=yes` | with its line; `map=yes`: the map knows it too |
| `light ahead=120 state=red@0,green@15` | a traffic light |
| `signal left@2 nudge=3` | the driver's turn signal, and a nudge of the wheel |

`value@time,value@time` is a line through those points, with times from when WhiskersPilot takes over. `when=40` starts it once the car is 40 m away. For the
road there are `--road curves` or `--road 300:0,200:-250` (meters:radius, left is negative), `--look day|dusk|fog`, `--lanes ours+oncoming`, `--lane-width` and `--shoulder`; for the start
`--speed`, `--offset` and `--heading`; for the rest `--radar 80` (another sensor reports cars up to 80 m away), `--route` (navigation is on) and `--no-map`. `--expect` asks for more than not crashing:
`keeps-speed`, `changes-lane`, `gentle`, `stops-behind`, `goes-around`, `stops-as-recorded`.

A file of scenarios looks like `openpilot/tools/whiskers/worldsim/suite.toml`; run it with `suite my.toml`.

| Command | Answers |
|---|---|
| `sweep "stopped car 45 mph" ahead=60,90,120 speed=35mph,45mph` | every combination. Several scenarios at once work too, settings (`set.WhiskersLaneGuard=0,1`), and constants in the code (`set.whiskers.hard_brake.MIN_SPEED=3,5`) |
| `edge "stopped car 45 mph" ahead=20..140` | the smallest distance that still goes well |
| `run ... --without` | the same with nothing added: was it the added car, or does it drive like that there anyway? |
| `windows` | stretches of your drives without traffic, where something can be put in |
| `faster` | your real approaches to standing cars at twice the speed: from where the driving model sees them, and for how fast it takes them |
| `events --data RECORDINGS --write seeds.toml` | scenarios from what happened on your drives, by [the pipeline](PIPELINE.md)'s list. None at all is an error |
| `check` | how near the simulator comes to what the car really did |
| `compare A B` | what got better and worse between two runs of a suite |
| `show run.npz` | one run in rows: what was asked, seen and done, twice a second |

**Whose fault was it?** `--model perfect` swaps the driving model for one that knows exactly where the lane and the cars are, and has no opinion about speed.
If a crash with the car ahead goes away with it, the model saw it too late or misjudged its speed: `show` has both. If it stays, look at the planner. It takes seconds and needs no pictures.

## The verdict

| | |
|---|---|
| pass | everything asked of it held |
| fail | it hit something, passed it too closely (25 cm; 80 cm for a person, 90 cm for a cyclist), left the lane or the road, or went over a stop line that it should have stopped at |
| in doubt | the picture left what the simulator can show, or the driving model can't be expected to know: it doesn't see what was put in, or the recorded driver turned off there by hand, without a route. Counts as neither |
| didn't run | an error, such as a graphics driver that gave up. It is tried once more by itself |

For a crash the reason also says when full braking (3.5 m/s²) would have been enough to avoid it, and when the car really braked. Each run also has: the
closest distance, the least room beside everything it passed, the shortest time to a collision, the hardest braking, jerk, how far it was off the lane's middle and from the lines, and the two costs of
comma's controls challenge. A suite has collisions and kilometers per incident, as AlpaSim counts them.

**For other tools** (Dream Drive, the audit): `results.json` in the output folder is `{"schema": "whiskers-sim/1", "summary": {...}, "runs": [...]}`. Each run
has `name`, `verdict` (`pass`, `fail`, `doubtful`, `broken`), `why`, `metrics`, `events` (`t`, `kind`, `text`), `scenario` (enough to run it again), `software`
(`commit`, `model`, `model_sha256`, `settings`), `world`, and the file names `trace` and `video`. The exit code is 1 only if something didn't run.
Dream Drive's replays let other cars drive as they did, so they can't judge following and late braking. [Its guide](DREAM-DRIVE.md#late-braking-for-a-car-and-closing-in-fast) has the commands for those: `events` rebuilds them with
a car ahead that reacts to nothing but its own recorded speed, so braking earlier or later counts.

## First results, 2026-12-29

The 29 built-in scenarios, one run each, on GitHub. "Before" is the software at `877c8ca49`; "installed" is `whiskerspilot-release` at `41676588c`, whose driving
software is that of `80384ce00` on the 3X.

| Scenario | Before | Installed | Installed, perfect sight |
|---|---|---|---|
| **All 29** | 14 pass, 12 fail | **17 pass, 9 fail** | 25 pass, 1 fail |
| Collisions, kilometers per incident | 6, 0.9 km | **4, 1.8 km** | 0 |
| Stopped car, 35 and 45 mph | stops | stops | stops |
| Stopped car, 55 mph | hits at 34 mph | **hits at 32 mph** | stops |
| Stopped truck, 45 mph | hits at 11 mph | stops | stops |
| Car ahead brakes to a stop, 45 mph, 32 m ahead | hits at 13 mph | **hits at 8 mph** | stops |
| The same, but hard | hits at 25 mph | **hits at 23 mph** | stops |
| Cut-out reveals a stopped car | hits at 13 mph | stops | stops |
| Person crosses, 40 mph | hits at 30 mph | **hits at 30 mph, never seen** | misses by a hand's breadth |
| Cyclist or person at the edge | 0.3 to 0.5 m of room | **0.3 to 0.4 m of room** | enough |
| Parked car half in the lane | goes around it | **0.2 m of room** | enough |
| Stop sign known to the map | runs it at 34 mph | stops | stops |
| Sharp left curve | leaves the road | stays in its lane | stays in its lane |
| Drawn stop sign, red light, light that turns green | in doubt | in doubt | in doubt |

**Starting again after a stop was wrong until 2026-12-30.** The simulated cruise reported that it stands, which the Sonata's never does with openpilot's own gas and brakes, and so no car ever let go of its brakes again. Older results
about starting, such as a light that turns green or a jam that goes on, say nothing about the car. Since then a run also fails when the car comes to a full stop behind one that drives on, or stays standing
for more than 5 s after the one ahead has gone.

Cut-ins, slower cars, curves, a lane change on the signal and an oncoming car over the line pass everywhere.

**Every crash that is left goes away with perfect sight.** The planner would stop in time; the driving model sees too late, not at all, or misjudges what it sees.
So more tuning of the planner won't fix them.

**At 55 mph it sees the stopped car, and takes it for a moving one.** It reports the car from 120 m, but at 20 m/s (45 mph) there, still at 9 m/s from 60 m, and at 7 from
30 m. So the planner brakes too little and too late, and no distance helps: `edge "stopped car 55 mph" ahead=20..250` finds none that passes. At 45 mph it gets the speed
right in time (3 m/s from 71 m) and stops if the car stands 87 m ahead or more.

**Real pictures show the same tendency.** Nobody has driven at a standing car that fast, but `faster` leaves out every second picture of the two real approaches we have.
How fast the model takes the standing car to be, in m/s (- before it reports one):

| The car is really away by | 70 m | 60 m | 50 m | 40 m | 30 m | 20 m |
|---|---|---|---|---|---|---|
| First approach, 27 mph as driven | - | 0.6 | 0.3 | 0.3 | 0.4 | 0.6 |
| The same at 53 mph | - | 4.0 | 2.5 | 2.3 | 1.7 | 1.1 |
| Second approach, 24 mph as driven | - | 3.7 | 1.1 | 0.6 | 0.6 | 1.4 |
| The same at 49 mph | - | - | 7.6 | 3.3 | 1.2 | 1.8 |

It misjudges a real car less than the drawn one, but reports it much later: from about 60 m. From 55 mph, a stop within 60 m takes 5 m/s² from the first instant. **Brake
yourself for anything that stands in your lane on a fast road.** Two approaches are few; every drive with another one makes this table better.

Its distances can't replace its speed: on the real drives they drift by more than 10 m/s for a second or two while the car ahead drives along steadily, so braking on them would brake for nothing.

**How far is far enough?** `sweep "stopped car 45 mph" ahead=70,85,100,115,130 speed=35mph,45mph,55mph`, installed version, impact speed in mph:

| Car stands ahead by | 70 m | 85 m | 100 m | 115 m | 130 m |
|---|---|---|---|---|---|
| 35 mph | - | - | - | - | - |
| 45 mph | 15 | 4 | - (before: 4) | - | - |
| 55 mph | 40 | 34 | 28 | 28 | 28 |

**On the real drives:** 143 scenes made by `events` from what happened on three drives. Installed: 90 pass, 9 fail, 44 in doubt. Before: 75, 17 and 51. 17 got better
and 2 worse. Both that got worse are stops: one stood 39 m too early, the other rolled past the place at 8 mph, 2.7 m beside the recorded path. Nothing was hit.
Some of those failures may be places where the driver turned off: until 2026-12-29 in the afternoon, staying on the road there counted as leaving it.

With `whiskerspilot-release` at `3df74dab1`, on a processor: of 22 scenes (stops, hard braking and closing in on drives 3 and 7) 13 pass, 1 fails (10 cm over the right line at a stop),
8 are in doubt, and nothing was hit. Of 8 stretches that WhiskersPilot drove alone, one of them from the drive of 2026-12-29, the simulated car was 0.9 mph and 7 cm off in the median.

**What it has already found:** Stay Between the Lines keeps the car from going around parked cars and cyclists. 126 runs with the setting on and off led to a proposal
on the branch `whiskerspilot-guardgap`, in its `LANE-GUARD.md`.

**A second sensor would prevent the crashes with cars that are left in the built-in scenes.** The same 29 on
`whiskerspilot-release-trial` (`00e51290c`) with `whiskerspilot-guardgap` merged in, and a sensor that reports the cars ahead exactly:

| | Without | Sees 40 m | 60 m | 80 m and more |
|---|---|---|---|---|
| Stopped car, 55 mph, 170 m ahead | hits at 32 mph | 28 mph | 25 mph | **stops** |
| Stopped car, 55 mph, 130 m ahead | hits at 32 mph | 26 mph | 22 mph | hits at 18 mph |
| Car ahead brakes to a stop, 32 m ahead | hits at 8 mph | **stops** | stops | stops |
| The same, but hard | hits at 23 mph | **stops** | stops | stops |

That is what keeping the car's radar on would be worth (`AEB.md`), and for a car ahead that brakes, 40 m would do: the car's own camera may reach that without any hardware (the setting
Follow Cars with the Car's Own Camera). The person who crosses and the narrow passes stay as they are. This sensor is ideal: exact, without
delay, sees through other cars and never reports a bridge. A real one is worse. With it, Trust a Car Two Sensors See changed no verdict in these scenes. It left 1.2 m more room behind the
car that brakes hard.

**The sign camera of `whiskerspilot-visionstops` (`f659f87aa`) stops by itself, but late.** Set to all signs and lights, on a generated road:

| | 35 mph | 40 mph | 45 mph | 50 mph | 55 mph |
|---|---|---|---|---|---|
| It recognizes everything, line 250 m ahead: over the line at | stops | 7 mph | 20 mph | 33 mph | 55 mph |
| The same with the stop sign on the map | stops | stops | stops | stops | 1.5 mph |

It acts on nothing beyond 130 m, and brakes with 1.7 m/s² at most as long as only the camera knows the stop. Somewhere between 35 and 40 mph that isn't enough any more. Where it
stops, its search for the painted line puts the bumper within 10 cm of it. With its real network the drawn stop sign works at 30 mph and is run at 23 mph from 40. The drawn red light is
crossed at 17 and 14 mph: it recognizes the light 180 m ahead, and is then unsure again for most of the way.

Real pictures, with networks that never saw that drive, against the same software without the sign camera, at thirteen places where the driver stopped:

| | Without | With |
|---|---|---|
| A traffic light | passed at 15 mph | stops |
| Three stop signs | passed at 9, 17 and 11 mph | passed at 5 mph, stands 1.4 to 1.6 m farther on than the driver did |
| A fourth one | passed at 6.5 mph, stands 2 m farther on | the same |
| A stop sign and a red light | stops with 2.3 and 2.8 m/s² | stops with 1.5 and 1.2 m/s² |
| The other six | five stop, one passed at 1 mph | the same |

Three lights that the driver passed are still passed. At the stop signs it decides to stop 20 to 68 m before the place, and that is why it doesn't stop sooner. At some of these
places the driver turned off, so those runs count as in doubt.

```
python -m openpilot.tools.whiskers.worldsim run --speed 45mph --add "light ahead=250 state=red" --set WhiskersSignCamera=1 --set WhiskersSeenStops=2 --model perfect --sign-network perfect --video
```

**With a route on, keep Stay Between the Lines on.** The route model steers then, and it has less in reserve than the standard one. On the real pictures of the drive with a route,
started 40 cm beside the middle and with a steady push of 0.1 to 0.2 m/s² to the side, its swings grew in 11 of 16 runs without the guard and in 1 of 16 with it. The standard
model settled in all 16 without it. The real drive showed no such swings.

**Your roads are narrower than the built-in ones.** The driving model reads the lanes of two drives as 3.05 and 3.2 m wide, and it reads a drawn lane of 3.6 m as 3.3, so
they are about 3.0 to 3.4 m. The built-in scenarios have 3.6 m. For anything beside the car add `lane_width=3.2,3.4 shoulder=0.8` to a sweep.


## How far to believe it

**On the road it was made from.** `check` drives stretches again that WhiskersPilot really drove alone, from the same start and with nothing added. 20 of them, 12 s
each, on real drives:

| | Median | 90% are under |
|---|---|---|
| Speed differs by | 0.8 mph | 1.3 mph |
| At the end it is ahead or behind by | 3.2 m | 6.4 m |
| Beside the real path, on average | 6 cm | 39 cm |
| Acceleration differs by | 0.10 m/s² | 0.19 m/s² |

Part of that is the software: the real drives had an older version. The driving model's answers to the same video agree with those of the real `modeld` (correlation
0.993 to 0.998).

**Where in the lane it drives**, on all 116 stretches of 16 s that WhiskersPilot drove alone on two drives, from 4 s after the start, against the lines that the real drive saw:

| | Differs by, median | 90% are between | Correlation |
|---|---|---|---|
| Drive without a route, standard model | 5 cm | -15 and +12 cm | 0.90 |
| Drive with a route, route model | 8 cm | -31 and +15 cm | 0.70 |
| The same drive with the wrong model, the standard one | 11 cm | -44 and +27 cm | 0.49 |

So which model steers matters more than anything else here. A map that is 0.6 s late, as on that drive, changes nothing, and without a map the route model does nearly the
same (0.69). **It is still too well-behaved on that drive:** the real car was within 20 cm of a line 13% of the time, the simulated one 7%. How much it swings is about
right: by 9 cm to each side in the median, with a period of 3 to 8 s, and by 8 cm in the simulator.

**With things added** nobody has compared it with reality: we have no recording of a crash.


- **Drawn stop signs and lights mean nothing to the driving model.** It drives past them, so those runs end in doubt. What can be tested are stops that the
  map knows (`map=yes`), real stops on your drives, and versions with a sign camera, which does recognize the drawn ones.
- **On a recorded drive the sign camera's own network has an advantage: it was trained with that drive.** Take one that wasn't, with `--sign-network`.
- **The sign camera's network measures small drawn signs too tall:** 1.5 times at 130 m, 1.1 at 90 m, right from 70 m. So it first puts a drawn sign too near. Whether
  it does that with real ones isn't measured. For the code that decides use `--model perfect --sign-network perfect`.
- **Drawn cars are seen, but not as real ones are.** Their distance comes out 5 to 19% too far, and on a recorded road one that stands is recognized as standing
  15 m later than a real one. So a crash here is a warning, and a narrow pass isn't proof.
- **On drawn roads the route model weaves more than on real ones.** Started 40 cm beside the middle, from 50 mph up it goes on swinging by 0.3 to 0.6 m to each side,
  and with wind it sometimes leaves the lane, even with Stay Between the Lines. On real pictures played at 55 mph it settles, with the same wind and as well as the
  standard model, which settles on both. So judge the route model's steering on recorded drives (`speed=55mph` plays them faster), and use generated roads with `--route`
  only to compare two versions.
- **A recorded road is only right near the recorded path.** Beyond 1.5 m beside it a run is in doubt, beyond 2.5 m the picture is worthless.
- **Recorded traffic can't react.** It drives as it did, wherever the simulated car is. Use `windows` for places without any.
- The simulated car doesn't roll or dive, and grip is always dry.

## Dreamed pictures: comma's world model

`--world-model FOLDER` lets [commaai/worldmodel-4B](https://huggingface.co/commaai/worldmodel-4B) make the pictures. It gets the last two seconds, how the car
moves, and where things are heading (the simulator's own scene, with the added cars), and dreams the next picture five times a second; in between the last one
is moved. The dream follows a car off its recorded path and looks real, which a moved flat picture can't. Verdicts still come from the exact geometry.

| | Time per picture | |
|---|---|---|
| RTX 4070 Laptop, 8 GB | 6.4 s (15 steps), 1.4 s (4 steps) | 5.5 GB on the card, 1.7 GB of memory, 30 s to load. 32 times slower than real time |
| RTX 5070 Ti, 16 GB | 7 to 10 times slower than real time | from [LAB.md](LAB.md), not measured again |

It needs an NVIDIA card from the RTX 40 series on. The 3.2 GB of weights are a download of your own (MIT).

**Tried on one scene:** a real wet road at 38 mph, with a stopped car put in 75 m ahead. The dream kept the car, the road, the lines and the oncoming headlights
in place until the crash after 4.7 s, and made a real-looking car of the drawn one. With the dreamed pictures the driving model took the stopped car for a moving one about half a second longer, and hit it at 25 and 28 mph in two
runs, against 10 mph with the moved pictures. So what makes the pictures matters, and one scene doesn't say which is nearer the truth. The film shows the
dreamed pictures as insets.


## What it takes from others

| | Used | Not used, and why |
|---|---|---|
| [comma's MLSim and world models](https://blog.comma.ai/mlsim) ([paper](https://arxiv.org/abs/2504.19077)) | The idea of the recorded part: real video, seen from where the car is now, near the recorded path only. The world model itself, with anchors in the future, as another source of pictures | Depth maps and history inpainting, which aren't public. Training in it: far-out goal, see [LAB.md](LAB.md) |
| [commaai/worldmodel-4B](https://huggingface.co/commaai/worldmodel-4B), [vit-ae-2x-f8c32](https://huggingface.co/commaai/vit-ae-2x-f8c32) (MIT) | As they are, downloaded by you, not in this repository | |
| [sunnypilot/worldmodel-4B-4step](https://huggingface.co/sunnypilot/worldmodel-4B-4step) (MIT) | Works in the same place: `--world-model` takes its folder and uses 4 steps instead of 15. Not run yet | |
| [AlpaSim](https://github.com/NVlabs/alpasim) (Apache-2.0) | How it counts: at-fault collisions, kilometers per incident | Its scenes are gated, and it needs CUDA 12.8 containers and far more graphics memory than we have |
| [controls_challenge](https://github.com/commaai/controls_challenge) (MIT) | Its two costs, for steering | |
| [commaVQ](https://github.com/commaai/commavq) (MIT) | | Older, smaller and blurrier than the 4B world model, and only one camera |
| MetaDrive, `sim_drive.py` | Stays the test of the whole stack with panda and CAN | Its pictures are further from real ones, and it runs in real time only |

## Privacy

Films, traces, caches and `events` files of your drives stay on your computer, in `~/whiskers-lab/worldsim` or `$WHISKERS_SIM`. Nothing here talks to comma's or
anybody's servers. Never commit such a file: the repository is public.
