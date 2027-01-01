# Dream Drive

Every drive goes in, gets a score, and what bothered in it becomes a ticket with video. Fixes are tried on the same recorded roads with the real driving model, and a
person decides what goes into the car. Code: `openpilot/tools/whiskers/pipeline/dream/`, on top of [the pipeline](PIPELINE.md). Below, `dream` stands for:

```
python -m openpilot.tools.whiskers.pipeline dream
```

Its data is in `~/whiskers-lab/dream`, never in the repository: video, places, ratings and the comfort profile stay on this computer.

```
dream run                      one turn now. --no-3x leaves the 3X alone, --no-trials only scores
dream every-night              the same every night at 02:30, as a Windows task. It waits while the game runs. --no-3x as above. not-every-night ends it
dream serve                    the page: http://127.0.0.1:8380
dream score [DRIVE]            the score in the terminal. drives, tickets, ticket 3, trials, show 1, profile, status
dream trial BRANCH             try a branch on the tickets' moments. --ticket late_brake-sign, --set WhiskersX=1 for a setting, --on server
dream watch BRANCH             every turn tries this branch again when there are new drives or commits
dream fix 3 --budget 10        Claude writes a fix for ticket 3 on a branch of its own, and it is tried. It costs money
dream approve 1                a person's yes to the exact commit of trial 1
dream install 1                a person's, with the car parked
```

## One turn

1. **New drives in**, by `pipeline update`: from the server, and from the 3X only while it is parked, connected and its battery is well.
2. **Moments** (`moments.py`): 21 kinds, each with a time, a strength from 0 to 5 and a sentence. Braking for nothing, braking too late, stops rolled through or missed, crossed
   lines (inside, outside, straight), fast curves, abrupt changes, too slow, too fast, too close, take-overs, steering against it, and what somebody marked in the car.
3. **Score** (`score.py`): each measure is a number with a unit and two public ends: 100 is what a very good driver does, 0 is where nobody would leave it on. A part without
   enough data has no score, and never counts as fine. Only the time in which WhiskersPilot drove is looked at.
4. **Tickets** (`tickets.py`): the same problem on all drives is one ticket. One mild moment is none, one missed stop sign is. A ticket is fixed only after 30 km with the
   installed fix at under a third of the moments for each kilometer, and opens again if it comes back.
5. **Video** (`evidence.py`): a few seconds of the road camera for the worst moments. Never the cabin's.
6. **Trials** (`trial.py`) of the watched candidates, below.
7. **Report**: `~/whiskers-lab/dream/reports/`. A part that fails is in it, and doesn't keep the others from running.

**The independent audit is the seed.** Its `truth.json` has every place where the car stood or nearly stood, as the pictures show it. Where it knows a drive, it
counts more than the map: signs that the map lacks are added, and stops on private ground are left out. Without it the map and the radar said the same as the pictures at
34 of 42 places; at 4 of the other 8 it was a car that waited at the same light or sign. Each turn takes the file from the audit's branch until that is merged.

`seeds/audit.json`, a list of findings from an audit (`id`, `kind`, `what`, `severity`, `drive`, `at`, `verdict`), is imported once for each id.

## How a fix is tried

`replay.py` drives the recorded road again in a closed loop. A virtual Sonata starts where the real one was. The driving model gets every recorded picture as it would look from
where the virtual car is, the version's own planner and lane guard decide, and [the Sonata's measured answer to the brakes](BRAKING.md) moves it. After the real driver braked,
it goes on by itself: that shows whether the driver had to.

The version in the car and the candidate drive the same stretches: the tickets' worst moments, and calm ones where a fix could break something. Both are looked at by the same
detectors. The verdict is **win** (clearly less, nothing else worse), **mixed**, **no change**, **worse** or **can't tell**.

It says "can't tell" when
- the version in the car doesn't show the problem in the replay,
- the replayed model is more than 0.3 m/s² from what the car's own model said on the same pictures, which is checked in every stretch,
- the change is in code that a replay doesn't run. The report names the changed files that it does run.

Compiled code that a replay loads (settings, messages, the speed planner's solver) is built on the laptop when a version changes it, in some 20 seconds beside the built checkout. A
branch with another driving model is refused, and so is one that doesn't build. The recorder, tools, panda's safety code and the 3X's own program for the sign camera take no part.

The sign camera is part of a replay. Its network looks at the road camera's picture four times a second, and the version's own code decides what to stop for. It runs with
onnxruntime and never pauses, so a replay doesn't show stops that the car misses because the 3X was too busy to look.

Both versions drive with the Whiskers settings that are on in the car now (`whiskers-lab/pipeline/hunt/car-settings.json`, read by `pipeline hunt`), not with those of the drive's day.
The set speed stays the one of the drive, so what sets it by itself isn't judged.

**What a replay can't know.** Other cars drive as they did, so following and gaps aren't tested; [WhiskersSim can](#late-braking-for-a-car-and-closing-in-fast). Pictures are shifted as if the road were flat, good for a meter or two sideways.
Things that come from outside the camera (the map, GPS) are those of the drive. A win is a win on recorded roads: **the car has the last word.**

### Late braking for a car, and closing in fast

[WhiskersSim](WORLD-SIM.md) can try a fix for the tickets "Brakes too late behind a car that slows or stands" and "Comes up fast on cars ahead": it rebuilds the car ahead,
with the distance and speeds it had, on a generated road. Nothing here starts it, so it is by hand, on a Linux PC with the recordings:

```
S="python -m openpilot.tools.whiskers.worldsim"
$S events --db drives.db --data RECORDINGS --kinds closing_fast,stop,hard_brake --write seeds.toml
$S suite seeds.toml --data RECORDINGS --out before      # in the tree of the version in the car
$S suite seeds.toml --data RECORDINGS --out after       # in the tree of the candidate
$S compare before after
```

`drives.db` is the pipeline's, `RECORDINGS` a folder with full logs and video. Count "in doubt" as neither passed nor failed. The gap behind a car isn't judged there, only
how close it came. `seeds.toml` and the results name your drives: they stay on your computers. Without Linux, GitHub drives the built-in scenes with any branch:
`gh workflow run whiskers-ci.yml --ref whiskerspilot-release -f worldsim=suite -f worldsim_ref=BRANCH`.

## Where it runs

| Place | Needs | Speed |
|---|---|---|
| This PC's Linux, with its graphics card | `desktop` in `~/.config/whiskerspilot/dream.json`; not while the game runs, and only with 3 GB of memory free | 2 to 5 times slower than real time for each of 2 at once, depending on what else runs |
| A laptop with a graphics card | `laptop` in the same file, with `ssh`; tried first | 68 s of road in 158 s with 2 at once, beside other work; longer when it is crowded |
| WhiskersCloud's server, processor only | nothing | 7 times slower than real time |

```
{"desktop": {"wsl": "Ubuntu-24.04", "tree": "a built checkout", "data": "the recordings", "folder": "/root/dream", "workers": 2, "site": "...", "libs": "..."}}
```

A version that needs a map file has to be replayed with it: `"map": "C:/.../newengland.details.sqlite", "map_since": "COMMIT"` names the file on this PC, and
the first version that the car had it with. It is sent to the place and checked there; for a new map only this path changes. The report says which version had it. Without it, stops at
the map's signs aren't judged. If it should be there and isn't, the replay fails.

A laptop also gets the minutes of recordings that it lacks, from the archive into `drives` in its folder: some 160 MB each, and only while 20 GB stay free. Nothing deletes them.

`"off": true` in a place's entry leaves it out. A job waits while a computer's processors or memory are short. One that loses a picture or whose driver fails is
an error, never a short result, and is tried once more. A connection that breaks doesn't end a trial: the job goes on there and is picked up again.
Only one turn or trial runs at a time; the nightly one waits up to 6 hours for the other.

Only the files in which a version differs from the built checkout are sent. An opendbc version that this computer doesn't have yet is fetched by itself. Every replay is kept, so the same version is never driven twice on the same road.

## Comfort profile

`profile.py` learns how one person likes it: how hard to brake for a stop, how fast into a curve, how much room to a car, how quickly to start. From three things: how they drive
themselves, where they took over, and what they rated on the page or with `dream rate DRIVE 12:30 "too fast" --by NAME`.

It starts at ordinary values and moves with the evidence, shows how sure it is, and proposes a setting only when it is. **It changes nothing by itself.** Who drove is only what
somebody said with `pipeline label`; drives without a label have a profile of their own.

## What gets into the car

Only what a person approved and a person installs. `approve` belongs to one exact commit with its settings, and a mixed result needs a reason. `install` asks for the commit to
be typed, and looks twice that the car is parked and off, the battery is well, the gate passed, and GitHub still has that commit on the branch. Both refuse to run for Claude and
in the nightly task, and the page can't install. Then it is [`device.py deploy`](UNATTENDED.md), with its own way back.

A fix by Claude goes through [the pipeline's agents](PIPELINE.md#agents): own branch, gate, review by a second agent, 40 dollars a day for all together. It is off in the
nightly run until somebody gives it a budget with `dream watch --fix-budget 10`.

## The page

`dream serve` shows the score, tickets with video and signals, trials with both versions in one picture, and the comfort profile. It listens on this computer only, refuses
other websites, and changes things only with a key that only its own page has.

## Tests

`python -m unittest openpilot.whiskers.tests.test_dream`, on Windows or Linux, without a car or a driving model. In the gate as `dream` and `dream-linux`.
