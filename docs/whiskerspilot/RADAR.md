# The radar's object reports, and stopped cars

Written 2026-12-24, last changed 2026-12-29. The numbers come from simulation, public logs and the recordings of Bryan's drives. No setting described here has
been on in his car.

**His radar doesn't report objects.** On public Sonatas a certain message (0x5ED to 0x5EF, bus 1) is there exactly when the reports are off, and his
drives of 2026-12-28 have it, and none of the reports. So the "camera only" numbers count until the setting is changed.

**In short.** The Sonata's radar can report the cars it sees, but on most cars like ours that is switched off. Then WhiskersPilot judges
distance by camera alone, and **Stronger Emergency Braking loses most of its value**: it brakes later and less hard than it could. So reading
that setting is the first thing to do with the car, and until it is known, the "camera only" numbers below are the ones that count.

## Decided on 2026-12-29: switch them on

Bryan left the decision to Claude. **The radar's reports are on since 2026-12-30, 01:36 UTC, and WhiskersPilot uses them since 03:35 UTC that day**: Bryan wants promising new
things on for his next drive, and the public drives and simulations below speak for it. So step 5 was taken before step 4. No drive with them yet. The order was:

1. **Done, 2026-12-29:** at a normal start of the car the radar named its exact version, which is on upstream's list, and its setting: 000000010000, the factory
   value. The start went as always, and the radar was silenced after 6.5 s as before.
2. **Done, 2026-12-30:** 403163439, which has the setting of step 3, went on the 3X. Then the radar's setting was written: parked, ignition on, engine off, over
   SSH. The first attempt was undone by the tool: the radar takes the write and is silent while it stores it, and the tool asked only once. The second stayed:
   000000010000 -> 000000010001. After switching the car off and starting it normally: all 32 object messages 20 times a second from the first 0.1 s, the radar's emergency
   braking on (2) with fault 0 in 397 of 398 messages until WhiskersPilot silenced it after 8 s (the first message is its start), the brakes' cruise ready in
   3,065 of 3,065. Of the radar's 52 values 46 are the same. Besides the setting, five differ (0x0109, 0x0171, 0x0173, 0x0175, 0x0190); they look like measurements, which
   isn't confirmed.
3. **Ignore the Radar's Object Reports** is on from then on. The reports are recorded, and WhiskersPilot drives as before.
   **Don't go back to a version before 403163439 (b6da0c259 is the one before it), and don't install a branch without this setting:** it would follow and brake on
   the reports. A factory reset turns the setting off too: turn it on again before driving with WhiskersPilot's gas and brake, or `restore` the radar.
4. A drive in the mode Factory AEB has to say **AEB ON**, no fault, objects reported. If not, the old value goes back.
5. The recorded reports are compared with the camera. Only then is the setting of step 3 turned off.

Why:

- **It doesn't seem to disturb the factory's emergency braking.** Public one-minute logs of Sonatas with the factory cruise and exactly the radar version that ours
  names (F-CUP 1.00 1.00 99110-L0000):

  | Object reports | Cars | Minutes | The radar says emergency braking is on | Faults, of the radar or the brakes' cruise |
  |---|---|---|---|---|
  | on | 3 | 68 | 204,001 of 204,001 messages | 0 |
  | off | 9 | 77 | 231,187 of 231,187 messages | 0 |

  With the other versions of this radar it is 314,727 of 314,727 with the reports on. None of these minutes has a collision warning in it, so they show that it
  says it is armed, not that it brakes.
- **It helps where it matters,** in simulation: a stopped car 65 m ahead at 45 mph is hit at 10 mph instead of 25, and the table below has 5 hits instead of 7.
- **There is a way back,** and until step 5 nothing about the driving changes.

In normal use the radar names its version without the build date that upstream's list has. The date only shows in the diagnostic session, where it matches.

## Is it on?

- In public logs, 13 of 40 cars of our platform report objects (CAN 0x500 to 0x51F, bus 1). The same part numbers and firmware appear in both
  groups, so it is most likely a setting and not a different radar.
- `radar_read.py` reads the setting (0x0142) and says ON, OFF or UNKNOWN. It changes nothing on the car.
- `aeb_check.py` says for any drive whether objects were reported.

- `radar_points.py ask`, on the PC, lets WhiskersPilot read it by itself at the next start of the car, in the moment before it silences the radar anyway;
  `radar_points.py answer` shows what the radar said. Nobody has to do anything in the car. It only reads.

The steps are in [DAY-ZERO.md](DAY-ZERO.md#read-the-radar-first).

## Switching it on

`openpilot/tools/whiskers/radar_points.py on --change-my-radar`, on the 3X, parked, ignition on, engine off. It writes only if `radar_read.py` has saved the
original values, the radar is on upstream's list, and the setting has the factory value. Then it reads the setting back, and undoes it if it isn't right.
`restore` puts the saved value back. Done in the car on 2026-12-30; `restore` by itself is tested against a simulated radar only, but the
first attempt wrote the old value back in the same way.

**Stop WhiskersPilot before the ignition comes on, not after.** Once it has silenced the radar it sends the radar's messages itself. When it is stopped then, or
the 3X restarts, they are missing, and the brakes report a cruise fault (`ACCEnable` 3) that stayed when the engine was started: "Cruise Fault: Restart the car to
engage". Seen on 2026-12-30.

`on` also turns on Settings, Whiskers, Driving, **Ignore the Radar's Object Reports** (`WhiskersIgnoreRadarPoints`), before it writes. Without it, WhiskersPilot
follows and brakes on the reports from the next start. Versions before 403163439 don't have this setting, so while it is on:

- `device.py deploy` and `rollback` refuse a version without it, and the 3X's own updater holds one back and says so on the home screen.
- It stays on after a reset, after a restored copy of old settings, and when three failed starts in a row put the extra features back to their defaults. Only you can
  turn it off.
- After **Reset Device** or a fresh install, which erase everything, look: it must be on before the next drive.

The reports go on while WhiskersPilot does gas and brake. It silences the radar's cruise and emergency braking, not these (seen twice on 2026-12-30, parked). So every
drive records them.

**No object has been in them yet.** In 21 minutes parked every message was empty, also while the 3X's camera thought that something was 15 m ahead. That is most
likely normal: public Sonatas with this radar report nothing either until the car first moves, one of them for a whole minute, and then 10 to 20 objects. The first
minute of driving shows it.

## On public drives: what WhiskersPilot would do with them

93 minutes of 7 Sonatas with this radar, their reports on and their own cruise radar recorded, 52 of them behind a car above 9 mph (2026-12-30). WhiskersPilot's own code
picked the car ahead from the reports. The camera was a stand-in that sees the car that the cruise radar follows, 5 to 10% too far away and with 60 to 85% of the closing
speed. So this says how good the reports are and whether the wrong object gets picked, not what happens when the real camera is wrong about which car it is.

- **Right:** the distance is typically 0.2 m from the cruise radar's, the closing speed 0.05 m/s. The camera errors of 5 to 10% in distance and 15 to 40% in closing speed are gone.
- **Too hard:** 9 moments, 3 s in all, the longest 0.6 s. Stronger Emergency Braking never stepped in falsely.
- **Too soft:** 4 s in all.
- **Below 9 mph upstream stops for anything that the radar has within 25 m straight ahead,** also when the camera sees nothing, and stays stopped until you press the gas. 24
  times while rolling without a car there for the cruise radar, 11 of them real braking, and 9 of those the driver drove past: things beside the road, in turns and car parks. The
  setting **Below 9 mph, Stop Only for Cars the Camera Saw** (`crawl_lead.py`), on by default, leaves none of them. In the simulator the car stops for such a thing
  without it (`sim_drive.py clutter_crawl`).
- A stricter comparison of the radar with the camera above 9 mph was tried and left out: it changed little and made the car ahead jump between the two more often.
- **Trust a Car Two Sensors See** on top: no more false braking, and fewer jumps between the two (35 instead of 46).
- **Standing cars:** in 5 of 6 approaches the reports had the standing or stopping car first, 62 to 164 m away (104 m in the middle). The car's own cruise radar had it at 46 m.
- **Things that stand straight ahead without being a car** are reported 10% of the time above 27 mph, up to 172 m away: bridges, signs. That is why the radar alone never brakes.

## Are they good enough to use?

```
python openpilot/tools/whiskers/reports_check.py <the log files of all drives since they are on>
```

It runs the real code that picks the car ahead over the drives twice, with the camera alone and with the reports, and says GOOD, NOT GOOD or NOT ENOUGH:

| It looks at | Good enough | Which drives count |
|---|---|---|
| The reports against the lead of the car's own cruise radar | Distance within 1 m or 5%, closing speed within 0.5 m/s, both 90% of the time, for 5 minutes behind a car | Only with the radar's cruise on: the mode Factory AEB |
| The reported speed against how the reported distance changes | Within 0.5 m/s 90% of the time | Any |
| Moments in which the reports call for braking and the camera alone doesn't | None that nothing else pointed at, in 2 hours | Any |

The limits were chosen before the first drive. Look at every moment that it calls FOR NOTHING in the video before you believe it either way. GOOD means that **Ignore the
Radar's Object Reports** may be turned off for a first careful drive. `radar_check.py` and `witness_check.py` read the ignored reports too.

Upstream's script `tools/scripts/car/hyundai_enable_radar_points.py` does it. It knows 11 radars, two of them Sonata 99110-L0000. Three
things about it, checked in the code and against a simulated radar in `test_radar_points.py`:

- **It writes first and checks afterwards.** If the old value isn't the factory one, it says "aborted", but the new value is already written.
- `--default` writes the factory value from its own list, not the value that was there before.
- It refuses a radar that isn't on its list. Don't add ours to the list to get around that.

That is why `radar_read.py` comes first: it says whether the script may be used, and it never overwrites the file with the original values.

What it could do to the car's own emergency braking isn't known; the script itself warns that AEB "might be affected". The setting stays in the
car, also without the 3X. It also wakes an upstream rule that isn't used without points: below 4 m/s (9 mph), an object within 25 m counts
even if the camera doesn't see it. This fork asks that the camera saw it before, see above.

## The scorecard

`python openpilot/tools/whiskers/lead_scenarios.py --scorecard` runs the same 32 tests every time: a stopped car at the speeds of Euro NCAP
(10 to 80 km/h), with the camera sure of it 5, 4, 3 or 2 seconds before impact. IIHS uses 50, 60 and 70 km/h and wants a warning at least 2.1 s
ahead. `--compare` shows what a change did, against the committed `scorecard.json`; `--save-reference` replaces that file.

These are not Euro NCAP or IIHS ratings. Their speeds, impact bands and warning time are used; how early the camera is sure is the test's
input, because nobody has measured it on this car. A dash means it stops.

Impact in mph, with the camera sure 5 / 4 / 3 / 2 s ahead, since 2026-12-28 with [More Room Behind Cars](APPROACH.md), which made 37 of all 192 results better
and none worse:

| km/h (mph) | Camera only, usual limit | Camera only, stronger | Radar points, usual limit | Radar points, stronger |
|---|---|---|---|---|
| 10 (6) | - / - / - / - | - / - / - / - | - / - / - / - | - / - / - / - |
| 20 (12) | - / - / - / 3 | - / - / - / - | - / - / - / - | - / - / - / - |
| 30 (19) | - / - / - / 7 | - / - / - / - | - / - / - / 5 | - / - / - / - |
| 40 (25) | - / - / - / 13 | - / - / - / 3 | - / - / - / 13 | - / - / - / 3 |
| 50 (31) | - / - / 1 / 21 | - / - / - / 15 | - / - / - / 20 | - / - / - / 14 |
| 60 (37) | - / - / 12 / 27 | - / - / - / 21 | - / - / 11 / 27 | - / - / - / 21 |
| 70 (43) | - / - / 21 / 34 | - / - / 8 / 29 | - / - / 21 / 34 | - / - / - / 29 |
| 80 (50) | - / 6 / 28 / 39 | - / - / 12 / 35 | - / 3 / 28 / 39 | - / - / - / 35 |

| | Hits, of 32 | Mean impact over all | Euro NCAP's points for these impacts | Warned 2.1 s ahead, of 12 |
|---|---|---|---|---|
| Camera only, usual limit | 12 | 6.6 mph | 69% | 0 |
| Camera only, stronger | 7 | 3.8 mph | 84% | 1 |
| Radar points, usual limit | 10 | 6.3 mph | 73% | 1 |
| Radar points, stronger | 5 | 3.2 mph | 87% | 3 |
| Poor camera, usual limit | 16 | 7.4 mph | 62% | 0 |
| Poor camera, stronger | 11 | 5.4 mph | 74% | 0 |

The warning counted is WhiskersPilot's own. It rarely comes early, because it is made for the moment when braking isn't enough.

## The whole stack, both ways

`sim_drive.py`, 45 mph, the real driving model looking at drawn pictures, panda's safety code in between. Impact speeds, two runs each, all at
20 Hz with no late frames, and nothing blocked by panda:

| | Camera only | Radar points |
|---|---|---|
| Stopped car appears 65 m ahead, usual limit | 28 and 28 mph | 26 and 26 mph |
| The same, stronger | **27 and 27 mph** | 11 and 9 mph |
| Car ahead brakes at 6.7 m/s², usual limit | 31 and 31 mph | 26 and 26 mph |
| The same, stronger | **31 and 31 mph** | 10 and 6 mph |

These are of 2026-12-24. Newer ones, with the car's own camera as well, are [below](#two-sensors-trust-a-car-two-sensors-see).

This is worse for camera only than the scorecard. In these drawn pictures the model judges the closing speed too low, so stronger
braking steps in late and never asks for more than 4.5 of its 6 m/s². A drawn car isn't a real one: how good the camera is on real roads is what
Bryan's drives have to show. A stopped car seen from far away, a stopping car, following and curves were run without points and went well.

## How the simulated camera was made

20 public one-minute drives with radar points, camera compared with radar. They are from older driving models:

- Distance: up to about 10% too far in one case of ten.
- Closing speed: wrong by 9 to 19% on four drives, by 58% on a fifth.
- How hard the car ahead brakes: 33 and 45% of the real value, on the only two drives that show it.

"Typical" is 0% on distance, 15% too little closing speed and 40% of the braking; "poor" is 10%, 20% and 40%. The braking share rests on two drives,
and results in which the car ahead brakes depend on it. The simulator assumes that the driving model's own plan doesn't help.

## Camera and radar together: Early Slowdown

Settings, Whiskers, Driving, **Early Slowdown for Stopped Cars**. Off by default. **Never tried on a car**, and it does nothing unless the radar reports
objects.

`openpilot/whiskers/early_slowdown.py`, run by plannerd as one of its slowdowns. radard ignores a radar object until the camera is more than 50% sure
of a car. With the setting on, a standing object starts a slight slowdown from 25%, if the radar has had it in the path for a second, the camera's
distance fits, and the camera also sees something slow. It is left out when the radar's report is more than 0.3 s old or invalid.

**The radar alone never brakes.** A false alarm is limited: at most 1 m/s² for 1.5 s (under 3.5 mph), once per object, and after one that the camera never
confirmed, nothing new for 20 s. After that the camera has to be sure.

What it would bring depends on how slowly the camera becomes sure, and that is known from one real approach only. The 32 tests of the scorecard, with
the setting off and on (whiskers-ci run 51608963622, 2026-12-24):

| Certainty from 0 to 100% in | Hits, usual limit | Mean impact | Hits, stronger | Mean impact |
|---|---|---|---|---|
| at once | 10 to 10 | 6.3 to 6.3 mph | 5 to 5 | 3.2 to 3.2 mph |
| 1 s | 14 to 13 | 9.9 to 9.4 mph | 9 to 9 | 6.7 to 6.2 mph |
| 2 s | 18 to 16 | 13.1 to 11.6 mph | 12 to 11 | 9.8 to 8.9 mph |
| 3.5 s | 22 to 20 | 18.1 to 16.0 mph | 18 to 17 | 15.8 to 14.2 mph |

It was never worse, and **it helps only a little**: a slight slowdown can't do more. An earlier version with 1.5 m/s² did somewhat better.

**False objects.** In 3.8 hours of public Sonata driving above 8 m/s, the radar had 324 standing objects in the car's path for a second or more. The car
stopped behind 19, slowed a lot for 23, and drove past 282: **74 an hour**. Braking for the radar alone would be unusable.
In drives of two other cars, the radar also had a standing object in the path while the camera was sure of a car driving further on. That is why the
prototype requires the camera to see something slow too.

**Why it is off.** Over the 20 public drives that have both camera and radar (14 minutes above 8 m/s, 14 standing objects) it never
stepped in: no false alarm, but no true one either. That is far too little to know its false alarms. What can be said is the worst case, as if the
camera hinted at every standing object: over 4.6 hours of public Sonata driving above 8 m/s it slowed down 137 times, and 109 times the driver drove on
without braking, **at most 23 an hour**. Each cost about 1 mph, 3 mph at most. Without the 20 s pause it would be 38 an hour. How much of that is left with
a real camera, only drives can show.

## Two sensors: Trust a Car Two Sensors See

Settings, Whiskers, Driving (`WhiskersSecondWitness`). Off by default. **Never tried on a car.** It needs a second sensor: the radar's object reports, the
radar's cruise lead through the box of [AEB.md](AEB.md), or the list of the car's own camera.

WhiskersPilot follows a car only when the driving model is more than 50% sure of it, and Stronger Emergency Braking waits for 80%. On Bryan's drives the
model took a typical 0.55 s from 25 to 50% and 1.65 s to 80%, and at 45 mph the latter is 33 m of road. With the setting on:

- **Confirm.** From 25%, a sensor that reports the same car at the same place and speed is enough for ordinary braking.
- **Nearer.** The model sees a car, and something moving is in the path well before it: a cut-in, while the model still follows the car that was there.
- **Stays.** A car that a sensor measures stays the car ahead when the model's own distance drifts away from it. Upstream's rule drops the sensor at 5 m of
  difference. It ends when the model isn't sure any more, when its distance jumps (it means another car), or when the car leaves the path. Below 9 mph, where
  upstream takes the nearest object without the model's certainty, that car keeps it, so that strong braking doesn't let go in the last meter.
- **Stronger Emergency Braking** starts at 50% instead of 80% when a sensor agrees, or when the car's own collision warning is on. Once it brakes
  for something a sensor measures, it goes on for that same thing down to 50%: in the last 2 m a car fills the picture, and the model gets unsure of it.

- **Stands** (2026-12-29). The driving model often takes a standing car far ahead for one that drives: at 65 mph it gave the last car of a queue 45 mph. Upstream then refuses the
  radar's standing object for about 2 s. But the model's own distance to that car shrinks as fast as for a standing one. When it does for 0.6 s, by more than half of what a
  standing car's would, at the place of an object that stands straight ahead, the object counts. Not when the model sees the car about as fast as ours (over 80%): then it drives,
  and the object is a bridge or a sign. The radar may have only a sign behind the car and not the car itself. So the car counts as never farther away than the camera says.

**A sensor alone never brakes.** Radars report bridges, signs and parked cars, 74 an hour (above), and in Bryan's drives a car that was turning off lay in the
path for two seconds while the model rightly saw nobody.

**On his recorded drives,** 50 minutes above 7 mph with the list of the car's own camera as the second sensor:

- Stronger Emergency Braking would never have stepped in, with the setting or without: no false alarm, and no case where it was needed.
- One cut-in was seen 1.05 s earlier. The model was 91% sure of a car at 54 m while one was at 26 m; the driver braked half a second later.
- Something nearly standing 28 m ahead at 23 mph was seen 0.4 s earlier; the driver braked for it.
- Upstream's rule let go of the car it was following 127 times. "Stays" kept it for 14 s in 68 moments. Of the 12 that called for more than 1 m/s², the driver
  slowed down for 10, such as a nearly standing car at 18 m that the model had at 24 m. **The other two were false**: something standing beside a turn, for one frame
  (0.05 s) each, too short to brake for.
- Everything else asked for no braking worth mentioning. **This is one driver on a few roads: enough to say it isn't wild, not how rare its false alarms are.**

`python openpilot/tools/whiskers/witness_check.py <the log files>` does this for any drive, without the setting being on.

**A lesson from its test.** The first version asked for the same speed within 3 m/s. Of a standing car at 45 mph the model typically thinks that it moves at
3 m/s, so the setting did nothing in the very case it is for, and only the simulation showed it. How far off the model may be now grows with the closing
speed, up to 40% of it (25% for Stronger Emergency Braking). In the recorded drives the model was off by 18 and 35% where it became sure of the
sensor's car later, and by 58 to 97% where the two meant different cars. That is a handful of cases; more drives may move the limit.

**In simulation: a stopped car comes into view 65 m ahead at 45 mph,** and the radar reports it from there on. Impact in mph without the setting and with it
(planner simulation, whiskers-ci run 52455793051):

| The model gets from 0 to 100% sure in | Usual limit | Stronger Emergency Braking |
|---|---|---|
| at once | 18 to 18 | stops, stops |
| 1 s | 27 to 23 | 8 to **stops** |
| 2 s | 33 to 26 | 25 to **2** |
| 3.5 s | 40 to 31 | 40 to 24 |

It assumes that the radar has the car the moment it comes into view. How early a real radar has it is the next section.

**The same with the whole stack** (`sim_drive.py revealed`, 2026-12-29): the real driving model on drawn pictures, panda's safety code, Stronger Emergency Braking on.
Every drive ran at 20 Hz without a late frame.

| What measures the car ahead | Without the setting | With it |
|---|---|---|
| WhiskersPilot's camera alone | 24.7 mph | does nothing without a second sensor |
| **The car's own camera, no hardware** | 10.2 mph | **1.8 and 4.4 mph** |
| The radar's object reports | 10.0 and 10.6 mph | 5.6 and 4.9 mph |

- In these drives the car's own camera had the stopped car only from 44 m, about as on real roads (34 to 63 m, below); the radar from 65 m.
- Without the setting radard drops the sensor in the last 9 m, because the model thinks the car is further away, and the brakes let go. With it they hold.
- Even with it, the stopped car is still touched. In the last meter, at walking pace, strong braking hands over to the usual planner, which brakes softly.
- The one car that brakes at 6.7 m/s² isn't hit with radar reports, 1.7 m short with the setting and without. With the car's own camera and the setting it is hit at 10.
- A stopped car seen from far away, a car that stops, and following: never harder than 2.3 m/s² with the setting, and nothing blocked by panda.
- **The simulated car brakes at 6 m/s² when asked. No log shows that the real one follows more than about 4,** see [BRAKING.md](BRAKING.md). Drawn pictures aren't a road either.

**The end of a queue at 65 mph** (WhiskersSim, 2026-12-29, Stronger Emergency Braking on, the 3X's settings, the radar exact):

| | Impact | Three cars that differ a little |
|---|---|---|
| Camera alone | 42 mph | 36, 41, 31 mph |
| With the radar's reports | 34 mph | 24, 33, 18 mph |
| and Trust a Car Two Sensors See, before the rule "stands" | 32 mph | |
| with the rule "stands" | 7 mph | |
| and the braking of `whiskerspilot-longfix-lead` a08a5b825, and more reserve until the car brakes as hard as asked | | **stops three times**, 1.2 to 1.8 m short |

**The same with an untidy radar** (`--real-radar`: late, noisy, with bridges and signs, as in the 93 public minutes), 8 different radars per scene, all of the 3X's settings on:

| | The version of 2026-12-30, 03:43 UTC | With "stands", longfix-lead and the reserve |
|---|---|---|
| End of a queue, 65 mph | hits 7 of 8, at 16 to 53 mph | hits 4 of 8, at 16 to 43 mph |
| Standing car, 55 mph | hits 1 of 8, at 21 mph; another time the car steers around it | hits 1 of 8, at 14 mph; the same |
| Traffic brakes hard to a crawl, 70 mph | hits 1 of 8, at 17 mph; otherwise 4.3 to 10.7 m left | hits none of 8, 10.7 to 14.4 m left, once 0.5 m |

So a queue at highway speed is **not** solved: it is sometimes prevented, and otherwise the impact is lower. In the simulator the camera is sure of the car at 117 m and later, when full braking
would have had to begin already. A rule that braked by the camera's distance alone, without waiting for its speed, was tried and dropped (branch `whiskerspilot-radaraeb-try-early`): 5 of 8 hit instead of 4.

**Open: the brakes let go when the driving model changes its mind.** In one of the 8 runs with the standing car the model decided to steer around it, 21 m before it at 27 mph. Its certainty of
a car ahead fell from 80 to 27%, and below 50% nothing in WhiskersPilot follows a car, although the radar still had it straight ahead. The car passed at 17 mph with half a meter to spare, in the next lane and without a turn
signal. On Bryan's drives the certainty fell like that in 3 of 28 approaches to a car that stood or crept, each time at 15 mph while he was braking. Whether the car should keep braking then can be judged
from recordings with both the driving model and the radar's reports. The first of those comes from the drive of 2026-12-30.

- With the setting the distance of the car ahead no longer jumps between radar and camera: 1 time instead of 9 in front of a stopped truck, 0 instead of 8 behind a car that brakes hard.
- On the 93 public minutes above, "stands" changes nothing. With a camera that takes every car for a 30% slower one than ours, it spoke for one frame, about the right car.
- On Bryan's drives, 4.4 minutes behind a car above 18 mph, the model's distance to a moving car shrank like a standing one's 12 times, 4 s in all. In 10 of them the model saw
  the car as fast as ours. Hence the 80%.
- This needs braking at 5.3 m/s². No log shows that the real car follows more than about 4 ([BRAKING.md](BRAKING.md)).

## How early can the radar see a standing car?

At 45 mph WhiskersPilot has to be sure of it 75 m ahead, or about 65 m with everything at its best. From public Sonatas, stops from above 18 mph behind something
that already stood when the radar first had it:

| | Such stops | First seen at |
|---|---|---|
| The radar's own cruise (277 minutes) | 9 | 24 to 75 m, 43 m in the middle; 65 m or more twice |
| The radar's object reports (151 minutes, 4 cars) | 1 | 98 m |

So the radar's cruise lead alone, all that the box can give, is usually too late for this. The object reports did better in the one
stop there was, but **one proves nothing**: other standing cars in public logs were reported from anywhere between 179 and 15 m.

## The car's own camera: Follow Cars with the Car's Own Camera

Settings, Whiskers, Driving (`WhiskersFactoryCameraLead`). Off by default. **Never tried on a car.** It is for a Sonata whose radar doesn't report objects,
and does nothing if it does: a radar's reports are better.

The Sonata has a front camera of its own, and bus 1 carries a list of up to ten cars and people, 33 times a second. It needs no hardware and no
change to the car. With the setting on, WhiskersPilot takes the distance and speed of the car ahead from that list **when its own camera sees the same
car**. As with a radar, there is one exception: below 4 m/s (9 mph), something within 25 m straight ahead counts by itself.
If the list stops, WhiskersPilot goes on with its own camera, without an alert.

**Why it could help.** The 3X's camera saw only 33 and 45% of the braking of a car ahead in the two public drives that show it, and following a car that brakes
is where "camera only" does badly. The car's own camera reports a speed over ground that follows the radar closely.

**Is it really a camera?** Most likely, not proven. The list was there on all 40 Sonatas in public logs, also on those without radar objects, and it keeps
coming while the radar is silenced. It tells kinds of objects apart, and its distance drifts with range, differently on each car. sunnypilot's
[opendbc#541](https://github.com/sunnypilot/opendbc/pull/541), which published the layout, calls it radar tracks. The screen says "Car's Camera".

**Measured** in 275 one-minute pieces of public drives of those 40 cars, against the lead of the car's own cruise radar (SCC11). Matching the two leaves
out the worst cases, so the real errors are somewhat larger:

| | |
|---|---|
| Speed of the car ahead | Within about 0.7 m/s in 8 of 10 cases, up to 120 m. About 0.3 s behind the radar |
| How hard it brakes | 1.1 times the radar's value in the middle of 45 cases, 0.9 to 1.4 in 8 of 10 |
| Distance | 0.6 m too far below 10 m, 0.8 m short at 50 m, 3 m short at 70 m, 5% short at 100 m |
| A moving car that the cruise radar follows | In the list 96% of the time or more, at every distance |
| A standing one | Always up to 40 m, 90% at 40 to 60 m, 65% at 60 to 80 m. When it first appeared it was 34 to 63 m away |
| Something standing in the path that the car then drove past | 1 in 3.5 hours above 8 m/s. The radar's objects: 108 in 1.2 hours |
| Below 4 m/s, something in the way that the cruise radar didn't have | 3 times in half an hour it was driven over, each for a second or less |

So it says well **how a car ahead moves**, and it doesn't see a stopped car early. In the planner simulation it changes little for stopped cars. In the whole stack
it did more, because there WhiskersPilot's own camera judges the closing speed badly: [the numbers](#two-sensors-trust-a-car-two-sensors-see).

**Where it is worse.** Its speed is 0.3 s late. In the simulation, with the usual braking limit, behind a car that brakes harder than WhiskersPilot can, the collision is
faster with it: 17 instead of 15 mph behind one that stops at 5 m/s² from 45 mph, 41 instead of 37 behind one that brakes at 8 m/s² from 65 mph. **With Stronger
Emergency Braking it is never worse there**: the first stops in time either way, the second is 21 mph either way. Behind a car that stops at 3 m/s² it stops 4.5 m short
instead of 0.8, and of the scorecard's 32 stopped cars it hits 5 instead of 7 with stronger braking, 10 instead of 12 without.

**Not known:** whether it is better than the 3X's camera with today's driving model. I found no public drive of a Sonata that has both next to a radar's
lead. Drive 1 of [DAY-ZERO.md](DAY-ZERO.md#after-drive-1-which-camera-judges-better) answers that:

```
python openpilot/tools/whiskers/lead_check.py <the log files>
```

It runs radard over the drive with the setting off and on and prints the errors of both against the car's cruise radar. Turn the setting on only if the
speed errors are clearly smaller with the car's camera and it sees more of the braking.

In the simulator, `lead_scenarios.py --sources` compares the three sources, and every simulated Sonata sends the list:
`sim_drive.py panic+WhiskersFactoryCameraLead=1`. **Early Slowdown** also works with the list's standing objects.

**Only on this model.** Hyundai's other models use the same addresses with another layout: decoded this way, a Niro, an Optima, a Nexo and a 2019 Santa Fe
show nonsense. It is limited to `HYUNDAI_SONATA` (2020 to 2023, not the hybrid, of which there was too little to check).

## Slow Down for Cars Far Ahead: the same camera, but not as the lead

Settings, Whiskers, Driving (`WhiskersCameraSlowdown`, `openpilot/whiskers/camera_slowdown.py`). Off by default. **Never tried on a car**, and not yet run through the whole planner.

**Why.** On 2026-12-29, drive `0000000e`, WhiskersPilot's camera twice took a slowing car 75 to 115 m ahead to be much faster than it was, and the driver braked. The car's own camera had it
sooner. Following that camera (`WhiskersFactoryCameraLead`) isn't the answer: with the rule for cars ahead of [APPROACH.md](APPROACH.md), it asked for more than 0.6 m/s² 66 times instead of 37 in 106
minutes, and 32 of them were needless instead of 8. Its speed is 7 to 8 mph wrong for moments, which looks like braking. Keeping hold of the car while the two cameras disagree stops most of
the switching between them, but not that (33 needless).

**What it does.** The lead stays WhiskersPilot's own. The car's camera only adds light braking, 1.2 m/s² at most, for a car that WhiskersPilot's camera sees too, beyond 50 m, after 1.5 s without
a jump, and it counts braking only as far as both halves of that time show it.

**Measured** with the code itself on the logs of drives `0000000b` to `0000000f`, 104 minutes. The car's speed is the recorded one, so this shows when it would have asked, not what the car
would have done. "Needless" means that the car then lost less than a fifth of its speed until 6 s after the request:

| | Requests over 0.6 m/s² | Needless | Needless over 1.2 |
|---|---|---|---|
| WhiskersPilot's camera alone | 37 | 8 | 0 |
| With this setting | 44 | 10 | 0 |

- Drive `0000000e` at 1198 s, 39 mph: over 0.6 m/s² about 1.4 s before the driver's foot.
- At 1361 s, 51 mph: light braking begins 0.3 s before the foot and passes 0.6 at about the same time as it. That helps little.
- The two extra needless ones ask for 0.7 and 0.8, behind cars at a steady speed at 33 and 34 mph.

**The values were chosen on these same drives**, so expect less on others. They stay as they are until Bryan's next drive has been measured with them.

**With the other settings.** With only this one on, radard gets none of these cars, so Trust a Car Two Sensors See does nothing, as without it. Early Slowdown for Stopped Cars does get them.
With Follow Cars with the Car's Own Camera on as well, both work. With a radar that reports objects, or with Follow Cars with the Car's Own Radar on, this one does nothing.

To measure a drive again: `longfix-tools\camreal.py` and `camreal_sum.py` in `whiskers-lab`.

## What only the car can answer

1. Whether its radar reports objects while driving. The messages are there since 2026-12-30, empty so far, parked.
2. Whether switching them on leaves the car's own emergency braking alone.
3. How early the camera is sure of a real stopped car, and how well it judges closing speed and braking.
4. Early Slowdown's false alarms. With points on, a few hours of ordinary driving answer 3 and 4 (full logs, `rlog`):

   ```
   python openpilot/tools/whiskers/radar_check.py <the log files>
   ```

   Worth leaving on only if it has practically no false alarms in ten hours or more, and gains half a second or so when it is right.
5. Whether the car's own camera judges the car ahead better than the 3X's: `lead_check.py` on drive 1.
