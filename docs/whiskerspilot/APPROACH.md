# Stops, curves, cars ahead and steady speed

Settings, Whiskers, Driving. One rule, `openpilot/whiskers/approach.py`, owns everything the car slows down for, with a switch for each part. Only for
Hyundai with WhiskersPilot's gas and brake. **Not driven yet:** all numbers below are from the logs of the first drives and from simulation.

| Setting | Default | What it does |
|---|---|---|
| Complete Stop, Then Wait for You | on | Makes a planned stop a full one, and holds the car until you press the gas |
| Brake Earlier and Evenly | on | Starts to slow down when the driving model first plans to, at an even pace |
| Slow Down for Curves | on | Slows down before bends that the camera sees, with or without a route |
| More Room Behind Cars | on | 0.35 s more to the car ahead, and slower ones are approached earlier |
| Keep Up Speed | on | On clear road, speeds up gently when the model is content with less than the set speed. Only where the map knows the next 10 s of road |

Changes count from the next drive.

## What went wrong on the first drives

2026-12-28: 53 miles, 86 minutes of them engaged, all in rain and poor light. That version had Learned Steering and Ease Off at the Steering Limit off.

- **Late and hard at stops.** The model's plan showed the stop 100 m ahead and more, but the acceleration it asked for next to that plan stayed at −0.1 to
  −0.6 m/s², and came to −2 only in the last 40 m. openpilot uses the request, not the plan. At 16 of 20 slow points the driver braked first. The brakes did what they were asked.
- **Rolling through.** openpilot holds the car only below 0.3 m/s, and only while the model doesn't want to go. The model plans to roll through many stop
  signs: one was passed at 4 mph with a plan that never went below 1.6 m/s. And once the car stands, it goes as soon as the model wants to.
- **Curves.** openpilot's own slowdown for curves starts at 2.8 m/s² sideways and takes off at most 0.5 m/s². The model's plan shows a bend straighter than it
  is: 1.4 to 2.0 five seconds before bends that came to 2.3 to 3.2. The map's curves are off by default, need a route, and the 3X had no details file.
- **Cars ahead.** This car's radar reports no objects, so every car ahead is the camera's estimate. It became sure of slower cars at 35 to 108 m, and once
  took one to be faster than it was: the gap shrank by 80 m while its speed accounted for 48.
- **Too slow on clear road.** The model asked for about 0 while 3 to 7 mph under the set speed. Uphill the car also gave 0.13 m/s² less than asked. In 78% of
  the time without a car ahead and more than 4 mph under the set speed, the bends ahead allowed more.

## What the rule does

**It can only slow the car down**, apart from Keep Up Speed. It works on the finished plan, after openpilot has taken the lowest of model, cruise and lead,
so what it asks for counts whichever of them is in charge. At most 2.5 m/s²; more stays with the planner and Stronger Emergency Braking. The braking comes at
1.5 m/s³ and goes at 2. Nothing starts on one picture: six in a row have to agree, and the mildest counts.

- **Even braking** starts when an even slowdown to what the model plans takes 0.6 m/s², and lasts until it takes less than 0.3.
- **A stop** is a plan that comes down to 2 m/s (4.5 mph) or less within 45 m, or to 4.5 m/s at a stop sign on the map. It is called off above 3 m/s when the
  model wants to go on for half a second, as when a light turns green. Slower than that, the car stops first.
- **The hold** begins below 0.3 m/s. The screen says "Stopped: Press the Gas to Go". Only the gas releases it; the same line doesn't stop the car again for
  12 m. Braking or canceling turns WhiskersPilot off as always.
- **Behind another car there is no hold**, so stop-and-go traffic works as before. A standing car that the camera loses counts for 3 s more. When it has gone and
  you come up to the line yourself, that is a stop of your own.
- **Curves** are taken at 1.9 m/s² sideways when they are near, and at 1.4 as planned 4 s ahead, because the plan straightens them. At most 1.5 m/s² of braking.
- **Cars ahead**: 1.8 s instead of 1.45 with Standard, in the lead planner and here. The speed of the car ahead is checked against how fast the gap shrinks.
- **Keep Up Speed** raises only the model's request, by at most 0.4 m/s². It never passes the set speed and never overrules cruise or the lead planner. Any reason
  to be slow turns it off: a car or a hint of one, a stop, a curve, a turn within 200 m, a stop line on the map, your signal, hand or foot, or a plan that slows
  down. It fades the more the model objects, so the car settles instead of surging.

## Before and after, on the logs of those drives

| 15 places where the car came near a stop, medians | Before | With the default settings |
|---|---|---|
| Braking starts, before the line | 71 m | 106 m |
| Hardest braking | 2.4 m/s² | 1.6 m/s² |
| Speed 50 m and 25 m before the line | 25 and 20 mph | 21 and 15 mph |
| Stops completely and waits for the gas | 0 (8 never came below 1 mph) | 14. The 15th was a van that turned off: not stopping was right |

| Three whole drives, 77 minutes | Before | Default settings | With Keep Up Speed too |
|---|---|---|---|
| More than 2.4 m/s² sideways | 34 s | 21 s | 22 s |
| Most sideways | 4.0 m/s² | 3.1 m/s² | 3.0 m/s² |
| More than 4 mph under the set speed | 838 s | **952 s** | 492 s |

This table is from the first version, when Keep Up Speed was off by default. **Without it, the other settings don't cure driving below the set speed.** They make it a
little worse, because curves and stops begin earlier. Keep Up Speed is the part that helps. It has been on since 2026-12-29, see below.

The model can't be asked again what it would do at another speed, so this is an estimate: good for when the braking starts and how hard it gets, not for the
last meter.

Looked at in the road camera's pictures: every place where the plan came down to 2 m/s or less, about 20, was a red light, a stop sign, or the end of a
road or parking lot. None was a false stop. That is one afternoon on a few roads.

**What it gets wrong**, from all four drives (82 minutes engaged), with [approach_check.py](#after-a-drive):

- It would have slowed down 110 times, and 25 times for nothing: about every three minutes, by 0.4 to 1.4 m/s² at its hardest. 15 of the 25 were bends that turned
  out easier than planned. In the three others that were looked at, the model did plan to slow down or stop, about 80 to 110 m ahead, and dropped it after 1 to 5 seconds.
  Waiting longer before believing the model removed few of these and made the real slowdowns later.
- Six stops with nobody ahead began with the driver's foot before the rule had settled on a stop. At five of them it was slowing down by then, 20 to 109 m before the
  line. At the sixth, **84 m before a stop at 39 mph, the model didn't plan to stop yet.** Nothing here can brake for a stop that the model doesn't see.

## What was checked, and what wasn't

- **Off means off.** All recorded driving with WhiskersPilot (125 minutes, 84 engaged, 150,174 frames of the driving model) went through the real planner, in the version
  before this and in this one with its switches off: not one frame differs.
- **On, it only slows down.** Over the same frames, with Keep Up Speed off, the rule never gave more than the planner handed it, no hold began above 0.3 m/s, and it never
  failed. The plan can still be higher than without the rule for a moment after a slowdown: the planner remembers that it slowed down and picks up speed again, never
  above the set speed.
- Closed loop with cars ahead (`lead_scenarios.py`): the real radard, planner and LongControl, and a model of the Sonata's brakes. Not the driving model. Of the
  [scorecard](RADAR.md#the-scorecard)'s 192 results 37 got better and none worse.
- The whole stack with the driving model, on drawn pictures (`sim_drive.py`), 15 different drives: from 34 mph it stopped 7.2 m behind a stopped car with at most 2.0 m/s², and
  4.4 m behind one that braked to a stop with at most 2.3. It didn't wait for the gas behind either. After the one-stop brake test it stood until the gas was
  pressed, then drove on. When nobody answered "Are You There?" it stopped and stayed. There are no stop signs or lights in those pictures, so a stop at one has only
  been tried on recordings.
- It is no emergency brake. When a stopped car appears 65 m ahead at 45 mph, or the car ahead brakes as hard as it can, it still collides without the radar's
  object reports: at 26.0 mph instead of 26.3, and 26.8 instead of 29.7, one run each.
- Other cars: process replay on 16 recorded ones shows no change by this.
- **Nothing here is a drive.** The tables above are estimates from recordings, where the car didn't obey the rule.

## Keep Up Speed needs the map

It is the only part that drives faster than the model wants. In its first version it would have pushed for 32 minutes on these drives, and in 37 s of that a
slowdown or the driver's brake came within 10 s, with nothing in the model's plan yet. So it was off by default. It now acts only where the map knows the next
10 s of road and shows nothing there that may stop you, and it is on.

47.5 recorded miles, driven again by calculation (an estimate, not a drive), clear road driven more than 4 mph too slow:

| | |
|---|---|
| The version before (3e827024e) | 19.2 % |
| This one (80384ce00) with the map's details file | 8.3 % |
| This one without that file | 22.0 % |

**Without the details file this version is slower than the one before.** Check on the 3X that `whiskersMapInfo.reach` is above 0 on a road.

## The map

Stop signs and lights from the map need a details file on the 3X ([MAP-DETAILS.md](MAP-DETAILS.md)); on 2026-12-28 there was none, since
2026-12-29 New England's is there. Without it, Keep Up Speed doesn't act, and the car depends on the driving model alone at stop signs: in the calculation it then
crossed the line at 9 and 12 mph at two of three ordinary ones. With it, a stop sign makes a slow roll a stop.

For the area you drive in, on the PC, from an extract of OpenStreetMap that covers it:

```
python openpilot/tools/whiskers/map_details.py area.osm.pbf --center <latitude>,<longitude> --radius-km 60 --out home.details.sqlite
python openpilot/tools/whiskers/maps.py install home.details.sqlite --host <3X address>
```

Two whole states had taken over 3 GB of memory when the build was stopped, unfinished; a part needs much less.

## After a drive

`approach_check.py` gives a recorded drive to the real planner, without and with this, and lists each slowdown with what the car then did, false alarms, and stops
that it didn't see. On the parked 3X or with copied logs:

```
python openpilot/tools/whiskers/approach_check.py /data/media/0/realdata/<drive>--*/rlog.zst
```

## In the log

`whiskersSpeedPlan.approach`: `reason` (even, curve, lead, stop or nothing), `stopping` with `stopDistance`, `holding`, what each part asks for, `curveSpeed` and
`push`. A stop that was missed: look at the lowest speed in `modelV2.velocity` there. A stop for nothing: at `stopDistance` and the picture.

## What only the car can answer

1. **First: an empty road with a stop sign, foot over the brake.** Does it stop fully, before the line, and wait? Does a touch of the gas release it, and does it
   then drive on instead of stopping again?
2. How long the Sonata holds the car. Its own system may let go or set the parking brake after some minutes. **Keep your foot ready at every hold.**
3. At a light: it also waits after green. Is that right, or only wanted at stop signs?
4. Slow traffic: no hold behind a car, and no "Press the Gas" in the middle of a queue.
5. Whether the braking feels early or too early, and curves right or too slow.
6. In good light and dry weather, how often it stops for nothing.

**It can miss a stop sign or a light.** It makes complete what the model plans; it doesn't look for signs. Be ready to brake at every one.
