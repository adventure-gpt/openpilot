# Day zero: comma 3X in the 2020 Sonata

Everything here can be done without touching code. Work top to bottom; each drive builds on the one before.

**You are the only safety monitor.** Driver monitoring is off, and with WhiskersPilot longitudinal on, the Sonata's own
emergency braking is off too. Read [What it can't do](#what-it-cant-do) before the second drive.

**Steps 1 and 2 are done** on your 3X (2026-12-23), and so is step 11 at the desk. Updates from now on don't need you: Claude does them from the PC, see
[UNATTENDED.md](UNATTENDED.md). Start at step 3.

## 1. Before the car

Hardware to have in hand:

| Part | Check |
|---|---|
| Hyundai A harness (from comma) | Harness connector, harness box, comma power. It does **not** include the cable. |
| comma 3/3X OBD-C cable, right-angle | Must be this part. The seller's "a cable" is unconfirmed. A normal USB-C cable or the comma four cable will not work. |
| Mount and adhesive | The used mount may not re-stick. A fresh one is a few dollars. |

Power the 3X on at your desk with USB-C and check, on its stock software: the screen and touch work, it joins
Wi-Fi, and Settings, Device, Driver Camera shows a picture. If something is broken, you want to know before you
change the software.

Then let the stock software bring itself up to date: Settings, Software, check, download and install, until it says it is up to date. That
also updates the device's operating system (AGNOS, to 20.8 as of December 2026), and WhiskersPilot then doesn't have to fetch it from comma.

## 2. Install

On the 3X, connected to Wi-Fi:

1. Settings, Software, **Uninstall**. It reboots into setup.
2. Choose **Custom Software**, scroll through the warning, and enter, exactly like this:

   ```
   github.com/adventure-gpt/openpilot/raw/installer/w
   ```

   This is comma's own installer, kept on your GitHub. `installer.comma.ai/adventure-gpt/whiskerspilot` installs the same thing, but tells
   comma your device's serial number along with the name WhiskersPilot. Use it only if the GitHub address doesn't work.
3. If the screen says **Update Required**, the operating system is older than 20.8. Tap Install: it fetches it from comma's file server,
   without any ID, and reboots.
4. Leave it on Wi-Fi and power. It downloads about 650 MB, then builds itself. The build happens once and can take a long time, because
   two driving models are compiled on the device. A progress bar means it is working.
5. Accept the terms. **There is no training guide**: not now, not after an update, a reinstall or a factory reset. The terms come up once per
   installation. The guide also used to ask about recording the cabin camera. That stays off; it is in Settings, Toggles.

It worked if the home screen says **WhiskersPilot** at the top and shows the **Let's get set up** card. Until the device is in the car, only Route
Model has a check mark there; Car, Camera Calibration and Map follow with the steps below. On the left it says
**TEMP GOOD**, **PANDA OK**, **NO HARNESS** and **COMMA OFF**. NO HARNESS becomes VEHICLE ONLINE in the car. COMMA OFF: this build has no contact with
comma's servers. What that means, and what you lose: [NO-COMMA-SERVERS.md](NO-COMMA-SERVERS.md).

If the build fails, the error stays on screen. Take a photo of it; that is what Claude needs.

## 3. Check settings while parked

- Settings, Whiskers has seven tabs. Driving: Driving Model is **Auto**, Driver Monitoring is off. Research: Mode is **Everyday**, comma's Servers is off.
- Settings, Developer: turn on SSH and add your GitHub username, `adventure-gpt`. The map and your drives are copied this way. The key for it is on
  your PC (`.ssh\whiskerspilot_3x`) and on your GitHub account, and the commands below use it by themselves.
- To see the driving screen before the first drive: Settings, Whiskers, **Drive Preview**, without and with navigation. [DRIVE-PREVIEW.md](DRIVE-PREVIEW.md).
- Your drives can be watched on the 3X, and the PC keeps a small copy of them: [DRIVES.md](DRIVES.md).
- Internet in the car without your phone's hotspot comes over the Webbing eSIM that is on the 3X, if you have comma prime. Settings, Network, **eSIM** says
  whether it is connected. Instead of prime you can add a data plan of your own there: Scan a QR Code. See [ESIM.md](ESIM.md).
- Settings, Whiskers, Navigation, **Set From Your Phone**: scan the code and search for an address.
- On the same phone page, open **Mapbox** at the bottom and paste your token (it starts with `pk.`). It should then say
  "token saved". Routes will know about traffic and search will find businesses.
- Leave the three lane change settings in Settings, Whiskers, Driving **off** for now; they come last in step 9. Stronger Emergency Braking is on by default (untested): run the brake test in step 10 when you can, and turn it off if it faults.
- **Put the map on it.** Without one there are directions, but no map on the screen and no route following, and a lane change to the left always
  takes a nudge. Two commands on the PC: [NAVIGATION.md](NAVIGATION.md#offline-maps).

## 4. Install in the car

Follow comma's harness video for the 2020-23 Sonata. Mount the device high and centered, level, with a clear view
through the windshield.

Ignition on, parked, brake held:

- [ ] The 3X wakes and shows the road.
- [ ] No "Car Unrecognized" message. If there is one, stop here and copy the logs (step 12).
- [ ] No warning lights on the dash that weren't there before. A warning about forward safety is **expected** while
      WhiskersPilot longitudinal is on.
- [ ] Before you drive, half of the screen asks **Where to?**. Tapping the camera's half opens the sidebar, tapping the card doesn't.
- [ ] The setup card on the home screen names your car.
- [ ] Settings, Whiskers, Driving, Route Model says **Ready**. Anything else is the reason it isn't; the car still drives on the
      stock model.

### Read the radar first

It changes nothing on the car.

**The easy way, without touching anything in the car.** With WhiskersPilot's gas and brake on, WhiskersPilot can ask the radar by itself at the next start,
in the moment before it turns the radar off anyway. On the PC:

```
python openpilot/tools/whiskers/radar_points.py ask
```

Start the car once, as always, and wait until WhiskersPilot is ready. Then `python openpilot/tools/whiskers/radar_points.py answer` says **ON**, **OFF** or
**UNKNOWN**. Bryan's radar said OFF on 2026-12-29, and that upstream's script knows it.

**The complete way**, needed before the setting may be changed, because it saves the original values. Five minutes. Parked, **ignition on, engine off** (press
start twice without the brake):

1. On the PC:

   ```
   ssh -i C:\Users\brobb\.ssh\whiskerspilot_3x comma@<address>
   tmux kill-session -t comma
   cd /data/openpilot && python openpilot/tools/whiskers/radar_read.py
   ```

2. **Save the original values.** They are in `/data/radar_settings.json`, which a factory reset erases. In a second window on the PC:

   ```
   scp -i C:\Users\brobb\.ssh\whiskerspilot_3x comma@<address>:/data/radar_settings.json C:\Users\brobb\Documents\radar_settings_original.json
   ```

3. Send Claude the last line. It says whether the radar reports the cars it sees: **ON**, **OFF** or **UNKNOWN**.
4. Restart the 3X (`sudo reboot`).

- [ ] The file is on the PC.
- [ ] No new warning light on the dash.

**Don't change the setting now**, whatever it says. Drive 1 comes first.

## 5. Drive 1: steering only, 30 minutes

Purpose: prove the harness, camera calibration and steering, with the car's own cruise control and AEB still active.

1. Parked, car off: Settings, Whiskers, Research, Mode, **Factory AEB**. That turns WhiskersPilot's gas and brake off and keeps this drive's recording.
2. Drive normally at 20 to 60 mph on straight, marked roads until calibration finishes.
3. Set cruise. WhiskersPilot steers; the car's own cruise handles speed.

- [ ] It stays centered and doesn't ping-pong.
- [ ] Turning the wheel yourself always wins, easily.
- [ ] Brake and cancel both disengage immediately.
- [ ] No driver-monitoring alerts at any point.

This drive is also what Claude needs to work on keeping the car's emergency braking on later: make it at least 20 minutes. Leave Forward Safety in the car's
Driver Assistance settings alone: with WhiskersPilot's gas and brake on, the car lets you switch it off but not on again. If that happened, use the mode Factory AEB,
restart the car, and switch it on. The rest of that list is in [AEB.md](AEB.md).

### After drive 1: which camera judges better

Copy the drive to the PC (step 12) and run:

```
python openpilot/tools/whiskers/lead_check.py <the log files>
```

It compares how WhiskersPilot judges the car ahead, with its own camera alone and with the car's own camera next to it, with the car's cruise radar. It needs a
car ahead for a good part of the drive, best in traffic that brakes.

- [ ] "the car's own list: there".
- [ ] The speed errors are clearly smaller after the arrow, and it sees more of the braking. Only then is **Follow Cars with the Car's Own Camera** worth a
      try in step 13. Send Claude the output either way.

### After drive 1: the radar's object reports

Copy the drive to the PC (step 12) and run this on it. This is the "before":

```
python openpilot/tools/whiskers/aeb_check.py <the log files>
```

Only if the radar said **OFF** is there something to do. Switching the reports on was decided on 2026-12-29, for the reasons in
[RADAR.md](RADAR.md#decided-on-2026-12-29-switch-them-on). The setting is stored in the car.
Do it only if **all** of these are true:

- [ ] `radar_read.py` said "OFF" and "Upstream's script knows this radar". With UNKNOWN: stop, and send Claude the file.
- [ ] The original file is on the PC.
- [ ] `aeb_check.py` said **AEB ON** for drive 1.
- [ ] Settings, Whiskers, Driving has **Ignore the Radar's Object Reports**. If not, update WhiskersPilot first.

Then, parked, with a charged battery (the ignition without the engine drains it within minutes), over SSH as above:

1. With the car still **off**: `tmux kill-session -t comma`. Then ignition on, engine off. The other way round the brakes report a cruise fault until the car is
   switched off and on.
2. `cd /data/openpilot && PYTHONPATH=$PWD /usr/local/venv/bin/python openpilot/tools/whiskers/radar_points.py on --change-my-radar`. It writes only if the
   radar is a known one with the factory value and the original values are saved, reads the result back, and undoes it if it isn't right.
3. Switch the car off, open the driver's door, wait a minute, ignition on again. No new warning light?
4. `python openpilot/tools/whiskers/radar_read.py` again. It writes a new file and lists what changed: only `0x0142`, and it now says **ON**.
5. Restart the 3X, and drive 20 minutes in the mode **Factory AEB** as in drive 1.
   Run `aeb_check.py` on it. This is the "after".

- [ ] **AEB ON** and fault 0, as before.
- [ ] "radar reports objects: yes".

**Ignore the Radar's Object Reports** is on now, so WhiskersPilot drives as before. Leave it on until Claude has compared the recorded reports with the camera:

```
python openpilot/tools/whiskers/reports_check.py <the log files of all drives since>
```

It says GOOD, NOT GOOD or NOT ENOUGH, and lists every moment in which WhiskersPilot would have braked for nothing. Drives with WhiskersPilot's gas and brake count
too: the radar keeps reporting objects then. Only the comparison with the car's own cruise radar needs drives in the mode Factory AEB.

These checks show that the system says it works, not that it would brake. **If anything is different or a warning light is on**, go back:
step 1, then the command of step 2 with `restore` instead of `on`, restart the car, and check with `radar_read.py` that `0x0142` has its old value.

## 6. Drive 2: WhiskersPilot gas and brake

1. Parked, car off: Settings, Whiskers, Research, Mode, **WhiskersPilot Gas and Brake**. Factory AEB is off from the next start of the car.
2. Empty road first, then light traffic. Foot over the brake.

- [ ] Smooth acceleration to the set speed.
- [ ] Follows a car and slows with it.
- [ ] Stops behind a car that stops gradually, and moves off again.
- [ ] Your brake overrides instantly.

Do not test it against a stopped car at speed. If you see stopped traffic, brake yourself, every time.

## 7. Drive 3: directions only

1. Mode back to **Everyday**. Then Settings, Whiskers, Driving, Driving Model: **Stock**.
2. Set a destination and drive to it yourself, or with WhiskersPilot engaged and you doing the turns.

- [ ] The map follows the car and faces the right way.
- [ ] Instructions match the road, and it reroutes when you miss a turn.
- [ ] The status line says **Directions only**.

## 8. Drive 4: route following

This uses comma's own experimental route model ("experiment", not a release). It has never driven this car.

**First, in a large empty lot, without a destination:** how far can the steering turn the wheel? At walking pace, with WhiskersPilot steering, let it
follow a curve, or drive a circle yourself and let go of the wheel, foot over the brake. Start wide and make the circles smaller.

- [ ] Note about how far the wheel was turned when it gave up ("Take Control: Turn Exceeds Steering Limit"), left and right. Claude reads the exact
      angles from the recording. A quarter turn is 90°.
- [ ] No steering warning on the dash that stays.

Until then Tight Turn Warning (Settings, Whiskers, Driving) is at **135°**, the operator's choice after the first drives. It announces most corners in town: "You Steer: Tight Turn in 600 ft".
Take those turns yourself. What it means: [NAVIGATION.md](NAVIGATION.md#tight-turns).

1. Driving Model back to **Auto**. Set a destination **before** driving off, somewhere with a few simple turns on
   quiet, low-speed streets you know.
2. Check the status line: **Ready to follow the route** before you engage, and green, **WhiskersPilot is following the route**, once you have.
   If it says "Press Cancel once", do that, or brake to a stop with Keep Steering After Braking on.
3. For every turn: hands on the wheel, foot over the brake, and decide early whether you're taking over.

- [ ] It keeps the frame rate: no "driving model lagging" alert. If the device can't keep up it goes back to the stock
      model by itself and the status line says so.
- [ ] It slows for the turn, and turns the way the route says.
- [ ] It doesn't turn where the route goes straight.
- [ ] "You Steer" comes once per tight turn, early enough, and not where the road only bends. Note the ones it missed or made up.

Then the corners and bends of [TURNS.md](TURNS.md#in-the-car): what slows down for them is on, trying them and more steering power are off.

It follows the route it is given, **including a wrong one**. It doesn't know about closed roads, new one-way streets
or a bad GPS position. Lane changes are still yours: signal, then nudge the wheel.

## 9. Drive 5: lane changes

Only after the others have gone well. What each setting does and when it holds back: [LANE-CHANGES.md](LANE-CHANGES.md).

1. First, on a highway with little traffic, a normal one: signal, then nudge the wheel.
   - [ ] With a car beside you and your signal on, the screen says "Car Detected in Blindspot" and it stays in the lane.
2. Settings, Whiskers, Driving, turn on **Lane Change on Turn Signal**. On the same highway, check your mirrors, then only signal.
   - [ ] "Changing Lanes Left Once Clear", then it moves over by itself and settles in the next lane.
   - [ ] With a car in the blind spot it waits.
   - [ ] Steering the other way stops it at once. Try this early in a lane change, with the lane beside you empty.
   - [ ] It doesn't move toward a shoulder when you signal right in the right lane.
   - [ ] On a two-way road above 40 mph, with nobody around, signal left: it must stay in its lane and say "Steer Left to Start Lane Change
         Once Safe". Don't nudge the wheel. If it says "Changing Lanes Left Once Clear", cancel, turn the setting off and tell Claude where.
3. **Lane Changes for Your Route** (on by default), with a route that leaves the highway.
   - [ ] It asks for your signal well before the exit, if you aren't in the exit lane yet, and changes lanes when you signal and nudge the wheel. Without the nudge it stays.
4. **Turn Signals for Your Route** reminds you to signal before turns. It can't work the Sonata's signals itself.

Going left by itself relies on the map to know a one-way road. The map doesn't know about roadworks with oncoming traffic on your side:
turn the setting off there. WhiskersPilot also can't tell solid lines from dashed ones, and doesn't see fast cars coming from far behind.

Two things to record for Claude, parked, engine on:
- Signal left five times, then right five times, a few seconds each, ten seconds apart. Claude looks for how the signals work.
- Switch the blind spot system off in the car's own menu, drive a block, and switch it back on. Claude checks that WhiskersPilot notices.

## 10. The brake test, if you want Stronger Emergency Braking

It lets WhiskersPilot brake almost twice as hard when nothing less avoids the car ahead. Nobody knows yet whether the Sonata follows. It is on by
default. One stop on an empty, straight road with nobody behind you answers it: with the car off, turn on Settings, Developer, **One-Stop Brake Test**, start
the car, and press Set at 20 to 30 mph. The screen shows each step, then how hard the car braked and whether that is more than 4 m/s² (keep the
setting on) or not (it adds little). Gas, brake or any button on the wheel ends it. If the car reports a fault, turn the setting off. It turns itself
off as it starts, and has never run in a car. Read [BRAKING.md](BRAKING.md#the-brake-test) first.

## 11. Check that it leaves comma alone

Done at the desk on 2026-12-23: no contact. Worth repeating once after the first drives, with the 3X on Wi-Fi:

```
ssh -i C:\Users\brobb\.ssh\whiskerspilot_3x comma@<address>
cd /data/openpilot && sudo python3 openpilot/tools/whiskers/comma_check.py --minutes 10
```

Meanwhile use the 3X: search for a place, open the settings, check for updates. It lists every server the device contacts.

- [ ] It ends with "no contact with comma's servers". If it names one, send Claude the list.

## 12. Getting data back to Claude

On the PC, with the 3X on the same Wi-Fi and SSH on (Settings, Network shows its address):

```
python openpilot/tools/whiskers/lab/pull_drives.py --host <address>
```

Tell Claude the time something happened and what you expected. How the device was set up is in the recording. To see that yourself, or to make
drives for comparisons: [RESEARCH-LOGGING.md](RESEARCH-LOGGING.md).

## 13. The other features, one at a time

None of these has been in a car. Every one has its own switch in Settings, Whiskers, and all of them are listed in [FEATURES.md](FEATURES.md). Change one
thing per drive, or nobody can tell what did it.

**Already on in your first drives.** They only show or say something. If one is wrong or annoying, turn it off and tell Claude the time:

- [ ] Distance to the car ahead: is it about right, and does it say Radar or Camera?
- [ ] Blind spot marks appear with a car beside you, and on the correct side.
- [ ] Outside temperature is the same as on the dash. The tire line appears only for a low tire.
- [ ] The path turns amber when WhiskersPilot slows down, striped red when it stops.
- [ ] If you'd like a different sound for on and off: Settings, Whiskers, Alerts, Engage and Disengage Chimes, Soft. It works from the next time on. Can
      you hear it at highway speed? With Off there is none, so look at the screen.
- [ ] The lane-keeping button on the wheel sets a bookmark. Does the car also switch its own lane keeping?
- [ ] "Car ahead has left" chimes once when the car in front drives off, and not when it creeps.
- [ ] Spoken directions come early enough, are clear, and aren't too loud. An alert cuts them off.
- [ ] "Where to?" stays while you back out, makes room for the road as you pull away, and doesn't come back at a light or in Park. If it goes
      too early or too late, `start_check.py` says afterwards at which speed and in which gear it went.
- [ ] Before driving off: Search finds a place over the car's own internet, and Use Phone works away from your home Wi-Fi. The code
      closes by itself once the phone has set a place.
- [ ] The summary on the home screen after a drive fits what happened.
- [ ] With a map details file ([MAP-DETAILS.md](MAP-DETAILS.md)): the speed limit fits the signs, and "Stop Ahead" comes when you approach a stop sign too
      fast. It is silent where the map has no sign: never wait for it.
- [ ] A route that takes a road cutting the corner next to an intersection: the map on the screen shows the route on it ("Keep left" or "Keep right"),
      not through the middle. **Use Bypass Lanes at Intersections** turns it off.
- [ ] With a Mapbox token: the arrival time follows the traffic. With the phone's hotspot off, a new destination still gets a route from the 3X's own router.

**New since the first drives, and on: how the car stops, takes curves and follows.** Foot over the brake for all of it. More in [APPROACH.md](APPROACH.md):

- [ ] Behind cars that stop: the braking comes early and gets lighter toward the end, and it stands about 5 to 7 m behind them. **Foot over the brake for the first few.**
- [ ] The stop sign of 2026-12-29 again: it comes up to it without creeping, stands about 1 m further forward than then but **before the line**, and says "Stopped: Press the Gas to Go".
- [ ] A red light: exactly as good as on 2026-12-29.
- [ ] A touch of the gas releases it, and it drives on instead of stopping again. Until then it holds; keep your foot ready, the car may let go by itself.
- [ ] A red light: the same, and it also waits after green.
- [ ] Slow traffic: it goes on by itself behind a car, without "Press the Gas".
- [ ] Curves without a route: slower than before, and not on a straight road.
- [ ] Note every sign or light that it did **not** stop for, with the time. It stops at the stop signs that the map has, and otherwise only where the driving model
      plans to. The map doesn't know all signs, and never the color of a light.
- [ ] Keep Up Speed (on): on a clear road it comes back to the set speed gently, and it never speeds up toward a sign, a curve or a car. After a stop sign with 35 mph set it should pull away from 24 mph
  more briskly than on 2026-12-29, without a jolt. Needs the map details file.
- [ ] Braking for nothing: press the lane-keeping button for a bookmark. The screen says below the speed why it slows down; no reason there means the driving model did.
- [ ] A short tap of the gas while it rolls up to a sign: it moves up a little and still stops. A press of more than a second drives on.
- [ ] A stop sign that isn't there: holding the gas pedal for a second dismisses it for this time. Bookmark it, so that it can be taken out of the map.

**Then, if you want them, in this order.** Each needs the ones before it to have gone well:

1. Comfort, after drive 2: **Relaxed Follows Farther**, then **Smoother Stops**. Follow a car through slow traffic, foot over the brake. It must still
   stop at the usual distance. **Blind Comparison** then lets you judge them without knowing which one is on.
2. **Slow Down for Curves on the Map**, on a ramp you know, with a destination set. It must slow before the ramp, and not on the straight road beside it.
3. **Ease Off When Steering Is at Its Limit**, and **Pause Steering on Signal**: at a corner, signal, steer yourself, and check that the steering comes
   back a second after the signal ends.
4. **Learned Steering**: the same quiet curves with it off and on, at 20 to 40 mph. If it weaves, turn it off.
   **Stay Between the Lines** (on): first a straight quiet road with clear lines, where you should notice nothing. Then curves both ways at 30 to 40 mph,
   hands on the wheel, also one with a wide shoulder. It should stay inside both lines, and not weave when it lets go. If it weaves, or pushes toward
   anything, steer, turn it off, and bookmark the moment. [LANE-GUARD.md](LANE-GUARD.md).
   **Keep Right Without Lines** (on): the road without lines where it drove down the middle, by day, hands on the wheel, first without and then with a destination. It should move over up to half a
   meter within some seconds, stay about a meter or more from the right edge, and drive on as before where lines begin. Look out at the right: is there still that meter?
   Too far right for you? Steer it to where you want it and let go: from then on it should stay nearer to that place.
   Steer around people, cyclists and parked cars yourself. Too close to the edge, or wandering: turn it off and bookmark the moment.
   [What to know first](LANE-GUARD.md#roads-without-lines).
5. **Are You There?** (off by default, turn it on for this), then on an empty road **Stop if Nobody Answers**, with somebody watching the traffic behind. Don't answer the question: it asks, asks
   you to take over, then brakes gently to a stop in its lane. Any touch has to end it. The hazard lights stay off, so do this only where nobody follows.
6. **Follow Cars with the Car's Own Camera**, only if `lead_check.py` said so after drive 1 and the radar doesn't report objects. Follow a car at 30 to 45 mph, foot
   over the brake. The mark on the car ahead says "Car's Camera". It must not brake for anything that isn't there, also when creeping in a queue.
7. **Trust a Car Two Sensors See**, once the radar reports objects or the setting before this one has proven itself. First run
   `witness_check.py` on two hours of drives: it says when the setting would have acted, without turning it on. Note every slowdown that had no reason.
8. **Early Slowdown for Stopped Cars**, only once the radar is known to report objects. Note every slowdown that had no reason.
9. **Learn the Roads You Drive** ([ROAD-MEMORY.md](ROAD-MEMORY.md)). Turn it on and drive one way, the same direction, on three different days.
   - [ ] From the second drive the small sign says "2 drives", and from the third the next curve fits the road. It is silent on a road that you never drove.
   - [ ] "You Always Stop Here" comes only where you do, and never for a traffic light.
   - [ ] Then one at a time, foot over the brake, with nobody close behind: **Slow Down for Curves It Knows**, **Stop Where You Always Stop**, **More Room Where It Cut a Curve**.
         Note where the car stands: it should be before the line, by less than a car's length. A touch of the gas has to end the stop.
10. **Look for Signs and Lights**, for at least five drives by itself: it only shows and warns. **Stop for Signs and Red Lights** comes after that, set to
   On Map, with nobody behind you: [ROAD-SIGNS.md](ROAD-SIGNS.md#what-only-the-car-can-answer).
11. **Real Distance on the Dash** last, after the emergency braking check: other systems of the car read the same messages.

**Work the Car's Own Cruise Control** has a [parked check](PANDA-OPTIONS.md#the-parked-check) of its own, before its first curve. **Keep Steering After
Braking** needs one try on an empty road first: [what to do](PANDA-OPTIONS.md#2-keep-steering-after-braking).

## What it can't do

From simulation of this car's planner, control loop and limits (`openpilot/tools/whiskers/lead_scenarios.py`):

- WhiskersPilot may brake at 3.5 m/s² at most. That is firm braking, not an emergency stop, which is about twice as hard. (6 with
  Stronger Emergency Braking, which is on, if your car follows. Until the brake test has shown that, count on 3.5.)
- To stop for a stopped car it has to be **sure of it** this far ahead. Count on the first column until your radar is known to report objects:

  | Speed | Camera only | Time | With radar reports |
  |---|---|---|---|
  | 25 mph | 32 m | 2.9 s | 28 m |
  | 35 mph | 51 m | 3.3 s | 49 m |
  | 45 mph | 76 m | 3.8 s | 75 m |
  | 55 mph | 108 m | 4.4 s | 108 m |
  | 65 mph | 146 m | 5.0 s | 145 m |

- The Sonata's steering motor is limited, and so is what panda lets WhiskersPilot ask of it. Sharp turns may need your hands.
- Seeing stopped cars late is a known weak spot of these systems. Comma's own number for its small model on
  stopped cars was low.
- If the car ahead brakes hard from 45 mph (5 m/s²) at a normal following distance, WhiskersPilot hits it at about 16 to 19 mph
  unless **you** brake. Full braking at the allowed limit would hit it too; only you can brake harder.
- With the camera alone, even traffic that stops at 3 m/s² from 45 mph is hit at about 10 mph in simulation. WhiskersPilot could avoid that one, but the
  camera sees too little of the braking. Be ready whenever brake lights come on.

## Going back to stock

- Settings, Software, Uninstall, then choose openpilot. Uninstall erases the device, including WhiskersPilot's drives, so there is nothing for
  stock openpilot to upload. Copy the drives you want first. Stock openpilot registers with comma and shows its training guide.
- If the device won't boot: https://flash.comma.ai on a computer restores it completely.
- To drive the car without any of this, unplug the cable from the 3X with the ignition off. The factory systems come
  back on the next start. Check that the forward safety warning is gone.
