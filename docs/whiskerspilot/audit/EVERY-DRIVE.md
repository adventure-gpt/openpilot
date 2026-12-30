# The review of every drive

After each drive one command finds what went wrong, so that nobody has to remember it or put it into words. It reads the logs only. It installs nothing, sends nothing anywhere
and doesn't touch the 3X.

```
python openpilot/tools/whiskers/audit/review.py --new             # every drive on this computer that has no review yet
python openpilot/tools/whiskers/audit/review.py 0000000d --print  # one drive, again, with both rankings on the screen
```

A drive of 25 minutes takes about 40 seconds. It runs on Windows without a build and needs Python with numpy, pycapnp and zstandard, and ffmpeg for the pictures. While `larp.exe`
runs it uses two processes instead of six.

## What to do after a drive

0. Read how it felt before how it measured: the shakes and nudges are the driver's own word. [The look at the driving feel of 2026-12-29](2026-12-29-DRIVING-FEEL.md) shows how.
1. Get the logs (`device.py`, or the archive on D:). `AUDIT_DRIVES` says where to look: by default `~/whiskers-lab/drives` and `D:/WhiskersArchive`. A drive counts as complete
   when its last minute is 10 minutes old.
2. Run it with `--new`. The result is in `~/whiskers-lab/audit/reviews/DRIVE/`: `report.md`, `faults.json`, `score.json` and `pictures/`. **The folder is private** (road
   pictures, places in the extracted logs) and never goes into the repository.
3. Read the two rankings at the top: what was most likely felt, and what was most dangerous. Then "Against earlier drives", which says what is worse than usual.
4. Look at the pictures of the worst before calling something a fault. The finder can take a crossing car for one ahead.
5. For late braking behind a car: which change would have helped? See "Which part was it" below. The log alone doesn't answer that.
6. `--dream FILE` adds the worst to Dream Drive's `seeds/audit.json`. What others wrote there stays, and a second review adds nothing twice.

Without a build of this tree it needs the message definitions of the version that drove, in `AUDIT_SCHEMA` (or the newest `~/whiskers-lab/audit/src_*`):
`openpilot/cereal/*.capnp` and `car/car.capnp`.

## The quality review: a must for every drive

A drive without a fault can still be a dull or nervous one. So every report begins with **How it drove** (`quality.py`): what a passenger feels, measured, next to an aim, earlier
drives and the driver's own hands in the same drive. Then the three things that were farthest from their aim, with the moments, and what would have been better.

| Measured | Aim | Close |
|---|---|---|
| Jolt when the car comes to stand, by the 3X's accelerometer | 0.8 m/s² | 1.0 |
| Seconds from 5 mph to standing | 3.5 | 4.5 |
| Braked again right after letting go; braking over 2 m/s²; abrupt changes; from gas to brake within 3 s (per 10 min) | 1; 0.5; 0.5; 2 | 2.5; 1.5; 2; 5 |
| Starts behind a car that the driver had to make | 10 % | 30 % |
| Seconds until it follows the car ahead; seconds behind it at 10 mph | 1.2; 1.5 | 2; 2.5 |
| Sudden sideways changes, per 10 min | 0.5 | 2 |
| Wheel moving, and wandering in the lane, on straight road | 0.25°; 10 cm | 0.45°; 16 cm |
| Driver stepped in, per 10 miles | 3 | 8 |

The aims are the auditor's choice, a careful chauffeur, and not proven by anybody's taste yet. When the driver says how something felt, move the aim to fit.

**The numbers are half of it. The reviewer writes the other half** in `judgement.md` in the drive's folder and runs the review again: would a passenger have noticed, the best
and worst moments and what a chauffeur would have done, timing, hesitation, what the driver had to do and why, and at most three changes with an owner and a test. Until
that is there the report says **NOT WRITTEN YET**, and the drive doesn't count as reviewed.

## What it looks for

| | Found when |
|---|---|
| Took over behind a car | the driver braked while the car ahead needed more than 0.5 m/s² |
| Late, hard stop or slowdown behind a car | more than 1.6 m/s² and 1.5 times what an attentive driver needs, or under 2.4 s to contact, or over 2.4 m/s² |
| Speeds up, then brakes for the same car | over +0.35, then under -0.6 m/s² within 5 s |
| Too close, falls behind | under 82% of the wanted gap for 3 s; over 135% while that car pulls away |
| Starts | the driver's foot started it, or it follows late. Also: the hold is dropped while standing, jolt at the end of a stop, stands too close or too far |
| **A shake of the wheel** | back and forth at least three times in quick turns, and the wheel moves. The driver does it after something bad, so it ranks first, and whatever went wrong in the 10 s before it ranks higher too |
| Nudges of the wheel | short pushes, also those too weak for openpilot to count. Not with the turn signal on. A nudge means that the car wasn't where it belongs |
| The driver's pedals and steering | each time, with what was asked at that moment and by which part. The report counts the gas presses by what the car was doing |
| Brakes or crawls for nothing | without a bend, stop or car that explains it. Also: brakes much harder than the car ahead needs |
| Stop signs that the map knew | not stopped, rolling through, driving off again too soon |
| Slowed to a crawl and drove on | under 6 mph and on again without having stood, no turn, no sign on the map. Often a sign that the map lacks: look at the pictures |
| Lines, swinging, steering at its limit | from the lane lines that the model saw |
| Messages | warnings, tight turn chimes without a turn, errors in the log, heat, missed pictures |

"Even" is the braking of a driver who begins one second after the car ahead and brakes evenly. The driver's own stops were the yardstick for what counts as rough: in all drives
together they end with 0.9 m/s² (median) and 1.7 (one in ten).

**The car ahead is measured twice.** The 3X's own idea of its speed can't show that this idea is wrong. So the place of that car over the last seconds is what counts, with the
distance from the Sonata's own front camera where that sees it too (`second_eye.py` reads it from the recorded car messages; the installed version doesn't use it). Where both
cameras contradict the result, the 3X went from one car to another, and the cameras are believed.

**This reference knows what came afterwards.** It is smoothed over the whole recording, so every camera looks late against it. "The 3X said less" in the table of slowdowns
therefore proves nothing about the camera. Before blaming it, compare it with a second sensor at the same moment, and look at distance, speed and reported braking one by one. In
drive 0000000d that changed the answer: the speed was right and the reported braking was late.

## Which part was it

`leadloop.py` lets the build's own planner drive a simulated Sonata behind the car that was really there, and changes one thing at a time: perfect sight, the Sonata's own camera,
no brake delay, another mood. "camera's distance", "camera's speed" and "camera's braking" split up what a better sensor would bring. It needs Linux and a built tree.

```
python -m openpilot.tools.whiskers.audit.lead_cases FULL EYE RLOG cases.npz 6:38-7:00 10:18-10:44
python -m openpilot.tools.whiskers.audit.leadloop cases.npz out.json 6:38 10:18
```

"As driven" has to come close to what was recorded, or the rest means nothing. To judge a new version, run the same cases with its tree.

## What it can't see

- Darkness: whether the headlights are on (0x541 bits 31, 38 and 39 say it), smear and haze in the picture, unlit cars. See `2026-12-29-NIGHT.md`.
- Whether something *felt* wrong. It ranks by how hard, how close and how often. A drive with no findings can still feel bad.
- Stop signs that neither the map nor the driving model saw, and red lights. For those: pictures, or Dream Drive.
- Cars beside or behind, people, and everything else that no log line mentions.
- Whether it really was over a line. The place of the lines comes from the driving model, which can put them 0.2 to 0.3 m too near on a narrow road. Check it in the pictures.
- Gravel or roads without lines: there is no line to measure the car's place from, so only the driver's hand shows a fault.
- The simulated car in `leadloop.py` has no Smoother Stops (the last 5 mph come out harder than in the car) and no driver.
