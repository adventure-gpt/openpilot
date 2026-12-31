# Stop signs and traffic lights: camera and map together

The map misses stop signs, has some in the wrong place, and never knows what color a light is. So the road camera looks for both, and what it sees is
joined with the map. Two settings, both **off**, and **never tried in the car**:

| Setting | Default | What it does |
|---|---|---|
| Look for Signs and Lights (Settings, Whiskers, Alerts) | off | The camera looks for stop signs and lights and shows them. Stop Ahead Warning then also warns of signs that the map doesn't have and of red lights. It never brakes |
| Stop for Signs and Red Lights (Settings, Whiskers, Driving) | off | **On Map** brakes for the map's stop signs and for its lights while the camera sees them red. **All** also brakes for what only the camera sees. Needs WhiskersPilot's gas and brake, and the setting above |

**It can miss a sign or a light, and it can stop for a wrong one. From about 35 mph on it is mostly too late for what the map doesn't have**
([at other speeds](#at-other-speeds)). openpilot's driving model stops for many of them by itself, as before; this only adds to it.

## What it does

`signsd` takes a picture of the road camera four times a second and gives it to a small network (350,000 weights, made for this). The network says where
stop signs and lights are in the picture and which lamp is lit.

The graphics chip belongs to the driving model. So the network runs on two of the processor's big cores, beside the planner, the cameras and modeld, which all
go first (`signs_cpu.c`, made from the same `.onnx` files). A look takes about 0.1 s, also while the route model drives. Where that part wasn't built, the
network runs on the graphics chip as before, in four pieces, one after each picture that the driving model has finished, and not beside the route model.

`openpilot/whiskers/road_signs.py` follows each thing over many pictures. A real sign stands still on the ground and grows in the picture as the car comes
closer, at the pace that fits a sign's real size. That gives its distance, and leaves out red octagons that are something else: the small one on a
yellow "stop ahead" sign, one on a truck, one for the side road. Then it is joined with the map:

| | Camera sees it | Not yet | Had a clear view of nothing |
|---|---|---|---|
| Stop sign the map is sure of | stop | stop | slow down to 10 mph |
| Stop sign the map only expects, or a place where the car has always stopped | stop | nothing | nothing |
| Stop sign the map doesn't have | stop, with **All** | | |
| Light, on the map | stop at red | nothing | nothing |
| Light the map doesn't have | the same, with **All** | | |

"Nothing" means that the driving model decides, as without this, or another setting: Complete Stop and Stop Where You Always Stop go on stopping
where the car has always stopped. Green, red and green at once, or a lamp it can't make out do nothing. Yellow counts as red if the light was
green just before, and the car would get to the line after it is red (it lasts 3 s, or 1 s and the speed over 6.1 m/s²);
one that only flashes yellow does nothing. What can't stop with 3.0 m/s² in time, or is through before red, drives on. A stop begun for yellow goes on for up to 6 s in which the camera
loses the light, until it is seen green: after yellow it can only be red. A light that was red stays so for up to two seconds while its color can't be made out.

**A lit green light over our way that is at least as tall in the picture as every red one of a junction overrules them.** Lights are about the same size, so
the red ones can't hang nearer, whatever their place seems to be: they are the same junction's, for another road or lane. On the first night drive
(2026-12-29) the cross street's dim red ones seemed up to 70 m nearer than our green one, and it wanted to stop for them four times, 3.3 s in all. With this
it doesn't, and on drives 3 and 7 nothing changed. On drive 2 a false stop that was there before asks for 2.0 m/s² instead of 1.8. That is one night drive
and one junction, in a replay.

**A light that no map has** looks like a stop sign to a car that only knows where it always stopped. With Look for Signs and Lights on, a green light
there calls the stop off, and Learn Stop Signs forgets the place once it is passed (`openpilot/whiskers/seen_lights.py`). A red one never ends any
braking, a sign on the map is never called off, and neither is one that the camera sees. On drives 2, 3 and 7 every one of the 9 signs and 9 lights was
taken as if it had been learned: the 9 signs were braked for exactly as without the camera, and no light would have been learned. **With the setting off,
as it is by default, nothing of this helps:** the car can brake at such a light while it is green. The gas pedal drives on.

Where to stop comes from the sign or light itself, 2 m before the sign and 20 m before the lamps, and from the map. For a sign, the nearer it is the more
the camera's place counts. For a light, that is the middle of both from afar and the nearer one in the last 30 m. The 20 m, and 10 m before the map's
point, come from nine lights on these drives: the lamps seemed 3 m behind the line from afar and 14 m from near, give or take 10. A painted line seen
from above (`stop_line.py`, no network) moves a known stop nearer, or up to 10 m farther for a light, which is still well before the lamps.
A seam in the asphalt with the sun on one side was taken for one (0000003d 1:21): the road before and behind a painted line has to be equally bright, in most
of the looks at it. What else looks like a line is told apart from it, for Stop Closer to the Line ([APPROACH.md](APPROACH.md)).

## What keeps a wrong one harmless

- It only ever makes the plan slower. At most 2.2 m/s² for what the camera sees, 1.7 for what only the map says, and never at once: the brakes take a
  second and a half to get there. In the last 60 to 40 m before a light that is red, and at any distance before one that turned yellow, it may be 3.4 and
  come on twice as fast if the stop needs it: running it is worse, and so is a stop that ends in the junction. For a stop sign that the camera sees it is 3.0.
  Below 9 mph the brakes ease off again, to 0.9 at standing: hard stops ended with a jolt before (WhiskersSim). Never driven.
- A stop that would take more than that isn't begun. Only if it is nearly enough, and camera and map agree, or the camera sees a red light or a stop sign, the car brakes all the same
  and at worst crosses the line slower. Stop Ahead Warning speaks up in both cases. A red light's place is often told too near from afar: before 2026-12-30 the
  car therefore drove through some at full speed that it could have stopped for (WhiskersSim, 45 mph, 115 m ahead). Never driven.
- A light's distance comes from its size until the car is close, and housings differ by 20%. So where a stop at a red light, or at a sign that the camera sees, already takes 1.0 to 1.5 m/s², it is planned as
  if up to 15% of the way were missing: firmer at first, easier at the end. Before that the car crossed the line at a red light at 10 to 13 mph in WhiskersSim (45 mph,
  the light 140 m ahead). Easier stops are as before. Never driven.
- **The gas pedal ends it at once**, and the same sign doesn't stop the car again.
- A light that turns green lets go of the brakes within half a second. Once the car stands, it waits for the gas pedal: it never drives off by itself.
  A car that is about to stand at the line does so, also if the light can't be seen anymore from there.
- For a sign that the map doesn't have, more is asked: it has to face the car, stand within 6 m of its way, be clear, and have grown as a sign of that
  size does. A red light has to have a light's shape and height.
- Above 60 mph it only stops for what both know.
- **DO NOT ENTER signs** look like stop signs to the network, with a score of up to 0.92, and stand at every ramp of a highway. `white_bar` reads what is on the
  sign: their bar has a dark gap above and below, where a stop sign has its letters. Of 293 looks at 13 of them 98 % were told, and none of 585 looks at 29
  stop signs was taken for one. Four more in drives 3 and 7, which weren't used to make it, were all told.
- **A shop's sign**, red with a white border and a white word, had up to 0.83. It is an oval: wider than 1.15 times its height and higher than 0.85 m (`OVAL`).
  Real ones look as wide when a bend blurs them, but none of them seemed higher than 0.81 m then.
- Checked with both on 186 minutes of 13 drives, day and night, ten of them new to the network: it brakes for 44 stop signs and 19 red lights, all real, and for
  nothing else but two moments of 0.2 s with 0.7 m/s² at most. Before, it also braked for two DO NOT ENTER signs in a parking lot and for the shop's sign, up to
  2.2 m/s². Of 65 places where the car stood, none was at a sign or light it knew nothing of, except behind other cars. The drives are replayed as they were
  driven, so this says when it would brake and not how the stop goes on.
- **That was one pass, and partly luck.** In the car the looks fall on other pictures. Eight passes over the same minutes with a tenth of the looks left out by
  chance, and nine with pauses, braked for four wrong things, each of them known to the camera alone, all in drive 0e: the red hand of a crossing at
  5:54 (4 of 8 passes) and 1:38 (2 of 8), up to 1.5 m/s² at 25 mph; the side street's stop sign at a fork at 6:04 (2 of 8), up to 1.5 m/s² at 32 mph; and the
  tail lights of a truck ahead at 6:18 (1 of 9), up to 1.9 m/s² at 35 mph. Since then:
  - What isn't on the map has to be within some 5 m of our way (`LIGHT_SIDE_ALONE`, `SIGN_SIDE_ALONE`). Being believed once, beside our own red light,
    doesn't free a red hand of that.
  - What shows in most looks in the body of the car ahead, at that car's distance and below 1.3 m, is its tail light (`ON_CAR`). Real lights over a car
    were at 1.3 m or higher there, by the middle of their looks.
  - Now none of the four is left in the same passes, nor in 17 new ones, and no real sign or light got lost. The rules were
    made from these very drives, so the next ones have to confirm them.
  - With **On Map** none of the four would have happened. It would also not have braked for 11 of 32 real stop signs and 6 of 22 red lights.
- After every change of a rule: `evaluate.py passes condensed/ looks/`. It drives them 17 times that way and lists what it braked for while the driver drove on.
- Known to come late: a sign behind leaves in a bend (drive 0e, 16:11), believed 16 m before it. Its first look, half covered, is taken for another sign.
- A sign that isn't on the map counts only once it is 18 pixels high, 110 m away, so that this can be told.
- The driving model goes first. If it loses pictures or takes more than 42 of its 50 ms for 3 s, or a look takes more than 160 ms, the camera part pauses for a
  minute and tries again, four times at most. In the middle of a stop for something that it sees it waits 8 s longer with that. While it pauses, a light seen
  before counts for 3.5 s, a sign stays where it was, and the map's stops go on. The screen says "Sign Camera Off", once in a drive, also
  when it fails or no picture comes. If the car was stopping for something that only the camera sees, it says "You Brake", and for what, at once, each time. Looking half as often instead was worse: over 186 recorded minutes it braked for three wrong red lights, two of them the
  red hand for pedestrians, and late for real signs.
- On the processor the limit for the driving model is 48 ms, where modeld gives a route model up, and it also pauses when the driving model answers more than
  75 ms after a picture. On the graphics chip it doesn't look at all while the route model drives.
- A look on the processor may take 200 ms, and when only the looks are long it pauses for 10 s, however often. On drive 0x3f (2026-12-31) looks went from 125 to
  169 ms on the way to a red light, and the limit of 160 ms turned the camera off for a minute at the crossing, though the driving model took its usual 31 ms and
  lost no picture. The planner, on core 6 with one of the two threads, took twice its usual time then. That explains a part of it, the rest isn't known. The
  next look begins after 250 ms.

## How it was checked

On recorded drives and pictures, 2026-12-29. **This is not a road test, and few signs were on these drives.**

**Two drives, each judged with a network that had never seen that drive**, by the code that runs on the 3X, with the 0.15 s that the four pieces take:

| | Drive 3 (11.8 miles, 23 min) | Drive 7 (12.8 miles, 27 min) |
|---|---|---|
| Map alone, as before | stop signs 2 of 2, red lights 0 of 2 | stop signs 1 of 5, red lights 0 of 3 |
| **On Map** | 2 of 2, 2 of 2, no false braking | 2 of 5 (the map lacks three), 3 of 3, no false braking |
| **All** | 2 of 2, 2 of 2, no false braking | 5 of 5, 3 of 3, false braking once |
| Camera without any map | 2 of 2, 2 of 2, false braking once | 5 of 5, 3 of 3, false braking three times |
| Map's places 15 m too far or too near | 2 of 2, 2 of 2, false braking never or once | 5 of 5, 3 of 3, false braking once |
| Half as many pictures, without any map | 2 of 2, 2 of 2, false braking once | 5 of 5, 2 of 3, no false braking |

"Of 5" are the places where the car had to stop. One counts if the setting brakes for it, and if it was known early enough for that: with 2.2 m/s² for what
the camera sees, with 1.7 for what only the map has.

- The false braking with **All** was 0.1 s at up to 0.5 m/s², for a light that really was red for the car's lane but seemed nearer than it was. A second pair
  of networks, which also hasn't seen drive 2 (3 drives, 25 miles), did it twice: the same light, 2.8 s at up to 0.5 m/s², and 0.9 s at up to 1.8 m/s² for
  one that was red and turned green just before the car was there.
- Without the map there were 7 for both networks together, five of them at such lights. One was 0.2 s at 2.2 m/s²: in a replay the car doesn't slow down, so
  what is asked for grows. One was for another road's red lights while the car turned, 1.7 s at 0.6 m/s², the last lasted 0.2 s before a red light. The
  rules before had only 2, but stopped for less: the next table.
- The camera clearly saw some 50 other stop signs on these two drives, for side roads and the other direction. The car would not have braked for any.
- Without the map, a stop sign was known 18 to 92 m before the line, a red light 97 to 200 m. Two of the stop signs on drive 7 were hidden until then and
  took 1.6 m/s².
- 30 m before a light, its line was told up to 13 m too far with the map and 26 m without.
- 11 painted lines were found on drives 2, 3 and 7. One was the crossing road's own, one was too faint to tell, the others were stop lines and crosswalks.

### At other speeds

A replay can't say how a stop ends, or what happens on a faster road. `again.py` drives the recorded roads again with a simulated car at any speed: it sees
what the network made of the picture taken at that place, brakes as the code asks, with the Sonata's own delay, and is followed to the line. How often it
stood there, no more than 3 m past the last right place, of 19 (ten places, nine of them judged with two networks each):

| mph | 15 | 20 | 25 | 30 | 35 | 40 | 45 | 55 | Braked for nothing, at 15 speeds |
|---|---|---|---|---|---|---|---|---|---|
| With the map | 17 | 15 | 12 | 11 | 11 | 9 | 8 | 6 | 2 times |
| the rules before | 16 | 12 | 11 | 10 | 11 | 8 | 6 | 4 | 5 times |
| Without any map | 15 | 13 | 10 | 9 | 3 | 0 | 0 | 0 | never |
| the rules before | 13 | 11 | 7 | 7 | 0 | 0 | 0 | 0 | 4 times |

- **The table above is about knowing in time at the speed that the car had, this one about the stop itself.** Three of the ten places aren't on the map,
  and the camera was never certain of those from more than 45 m away. From 30 mph on nothing here stops for them.
- Without the map, a sign is certain from 70 to 95 m. Stopping with 2.2 m/s² takes 66 m from 35 mph and 104 m from 45 mph. So on faster roads only the
  map's word, or the driver, is in time. It takes a network that sees farther to change that.
- At one of the two red lights here the lamps hang 46 m behind the line. The simulated car crosses that line at 5 to 14 mph and stands after it. At the
  other it stands up to 45 mph.
- What it braked for wrongly: 1.1 s, 4 mph lost, for a red light that seemed too near, and 2.1 s, 5 mph lost, for an oncoming truck. The rules
  before also braked for the small sign on a yellow "stop ahead" sign.
- In WhiskersSim (29 scenes on generated roads, the driving model included, [run](https://github.com/adventure-gpt/openpilot/actions/runs/52519509221))
  the car crosses the line of a red light at 7 mph, before at 14, and stands after it. It still runs a stop sign that only the camera sees, at 34 mph: the
  drawn sign doesn't grow in the network's eyes as real ones did, so it is certain at 27 m only. The scenes without a stop are as before.
- Other cars are where they were, and the lights have the color they had. Painted lines, which correct the place, take no part.
- The rules were chosen on these same roads, with only two red lights that count here. So these numbers are more likely too good than too bad.

### Single pictures

**1,804 road pictures of comma10k** from 177 other cars' devices, none of them in the training, with 22 stop signs and 2,193 lights of 12 pixels or more, one picture
at a time. In the car a thing has to hold up over many pictures, so this is about the network alone:

| Score from | Stop signs: right of what it says, found of what is there | Lights |
|---|---|---|
| 0.30 | 20 % (85 wrong), 95 % (21 of 22) | 62 %, 82 % |
| 0.45 | 42 % (22 wrong), 73 % (16 of 22) | 88 %, 68 % |
| 0.60 | 70 % (7 wrong), 73 % (16 of 22) | 98 %, 49 % |

- A red light was read as red in 420 of 421 pictures. A green one was read as red in 4 of 298.
- Missed: signs at night, seen from the side, or behind a car. Wrong: red shop signs, the back of a red truck, orange construction signs.

**What this doesn't show**

- All of the car's own video in full resolution is from one rainy day. No sun, snow or night on our roads.
- The rules were made while looking at drive 7 and changed after judging drive 3: its first run had one false braking, 0.4 s at 1 m/s² for the red arrow of a
  turning lane. So only the network meets these drives for the first time, not the rules. The next drives are the first real test of both.
- 7 stop signs and 5 red lights are too few to say how often it misses one.
- The network in this repository was trained with these drives too. Its own numbers on them would prove nothing.
- Drive 1 has only small video, so its two stop signs that the map lacks can't be judged.

## New drives make it better

Everything here runs on the PC, and the pictures stay there: they show where you live.

```
python -m openpilot.tools.whiskers.lab.signs.label teacher <drive>/files/*/fcamera.hevc   # a big detector looks at everything
python -m openpilot.tools.whiskers.lab.signs.watch new.onnx looks/ <drive>/files/*/fcamera.hevc  # and the small one
python -m openpilot.tools.whiskers.lab.signs.label todo stopSign      # sheets with only what they disagree on, or neither is sure of
python -m openpilot.tools.whiskers.lab.signs.label say 3=wrong 4-9=yes 12=red
python -m openpilot.tools.whiskers.lab.signs.train --out runs/new.pt --without <drive to test on> --export new.onnx
```

The most is learned from what only the small network sees (`todo ... --small`): its own mistakes. Training gives them a share of their own.

Then the judgment, with the same code that runs on the 3X: `evaluate.py record`, then `draft`, which guesses from the drive what there was, for you to
correct in `truth.json` with the video beside it, then `judge`, and `passes` for what happens by chance. `judge` counts
stop signs and red lights known in time, and false stops, with the map, without it, and with the map's places moved by 15 m. `again.py` drives the same
roads at other speeds and says where the car stands. Before a new network
goes into `openpilot/selfdrive/modeld/models/` (`--export new.onnx` also writes `new_1.onnx` to `new_4.onnx`, they are `road_signs_1.onnx` and so on
there), train one without a drive and judge it on that drive. `evaluate.py places` writes
what the camera saw as places for the map. That list names where you drive and stays on the PC.

The big detector is D-FINE-L (Apache-2.0). The network starts from ImageNet's weights of MobileNetV4 (Apache-2.0). It learned from COCO, Open Images
and [comma10k](https://github.com/commaai/comma10k) (MIT, from GitHub), and from this car's own drives. No picture is in this repository.

## What only the car can answer

- [ ] **Time.** Measured on the parked 3X on 2026-12-29 with `model_timing.py`: a piece takes 17 ms, the slowest 28. The driving model beside it takes 32.5 ms
      instead of 32.1, 34.2 at most. By the first rule, a piece no longer than what is free, the camera part would have turned itself off within
      seconds. **In the car on 2026-12-30** the first piece took 55 ms, and by the limit of 40 ms for a piece the camera part was off after 15 s, on both
      drives of that morning. The driving model hardly noticed: 34.1 instead of 33.6 ms, no picture lost. Now the whole look counts, 109 ms then, 160 at most.
      That was 8 s in a parked car. While driving, warm and with the map on the screen, it isn't measured: after the next drive, look at
      `whiskersRoadSigns.executionTime`, `modelV2.modelExecutionTime` and `modelV2.frameDropPerc`.
- **In the car on 2026-12-31, parked, engine on, route set, cameras and map running:** the two threads stayed on core 6 together, a look took 200 ms, and it paused.
  Each on a core of its own: 111 to 125 ms over 33 looks. The driving model kept 43 ms and lost no picture. Over minutes, 117 ms (slowest 128) and
  always looking, but camerad has ordinary priority on core 6 too: 1 % of the pictures reached the driving model 23 ms after they were taken, not 3. So both
  threads now only run when nothing else wants the core. That is still to be measured over the 15 minutes.
- [ ] **Time on the processor.** Parked 3X, 2026-12-31, engine off, short bursts: 152 ms a look on one big core, 80 on two, 97 beside the route model, which took
      43.9 to 44.1 instead of 43.8 ms. Not measured: with cameras, video, map and screen, for 30 minutes and warm. After the next drive with a route, look at
      `whiskersRoadSigns.executionTime`, how old the driving model's pictures are, and `modelV2.frameDropPerc`.
- [ ] **Looking only, for at least five drives**, with Look for Signs and Lights on and Stop for Signs off. Every sign and light the car passes is
      a test, in sun, at night and in rain. Then judge those drives as above.
- [ ] Then **On Map**, below 30 mph, with nobody behind, foot over the brake: does it begin early enough, and stand at the line? Lights above all: where
      their line is comes from nine of them.
- [ ] **All** last, and only when the drives before had no false stop that would have braked.
- [ ] Night, low sun, snow on signs, flashing lights, arrows for another lane, temporary lights and flaggers' signs: hardly any or none of these were
      in the recorded drives.
