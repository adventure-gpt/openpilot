# Day zero: comma 3X in the 2020 Sonata

Everything here can be done without touching code. Work top to bottom; each drive builds on the one before.

**You are the only safety monitor.** Driver monitoring is off, and with openpilot longitudinal on, the Sonata's own
emergency braking is off too. Read [What it can't do](#what-it-cant-do) before the second drive.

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

## 2. Install

On the 3X, connected to Wi-Fi:

1. Settings, Software, **Uninstall**. It reboots into setup.
2. Choose **Custom Software**, scroll through the warning, and enter:

   ```
   installer.comma.ai/adventure-gpt/whiskerspilot
   ```

3. Leave it on Wi-Fi and power. It downloads about 650 MB, may update its operating system and reboot, then builds
   itself. The build happens once and can take a long time, because two driving models are compiled on the device. A
   progress bar means it is working.
4. Accept the terms and go through the training guide.

It worked if the home screen says **WhiskersPilot** at the top and shows a "Where to?" card.

If the build fails, the error stays on screen. Take a photo of it; that is what Claude needs.

## 3. Check settings while parked

- Settings, Whiskers: Driving Model is **Auto**, Driver Monitoring is off.
- Settings, Developer: turn on SSH and add your GitHub username, so logs can be copied off later.
- Settings, Navigation, **Set From Your Phone**: scan the code and search for an address.
- On the same phone page, open **Mapbox** at the bottom and paste your token (it starts with `pk.`). It should then say
  "token saved". Routes will know about traffic and search will find businesses.
- Leave the three lane change settings and Stronger Emergency Braking in Settings, Whiskers **off** for now. They come last, in steps 9 and 10.
- Offline maps: see [NAVIGATION.md](NAVIGATION.md). Optional if the 3X is registered with comma, whose map it then uses. Without any map,
  a lane change to the left always takes a nudge.

## 4. Install in the car

Follow comma's harness video for the 2020-23 Sonata. Mount the device high and centered, level, with a clear view
through the windshield.

Ignition on, parked, brake held:

- [ ] The 3X wakes and shows the road.
- [ ] No "Car Unrecognized" message. If there is one, stop here and copy the logs (step 11).
- [ ] No warning lights on the dash that weren't there before. A warning about forward safety is **expected** while
      openpilot longitudinal is on.
- [ ] Settings, Whiskers, Route Model says **Ready**. Anything else is the reason it isn't; the car still drives on the
      stock model.

## 5. Drive 1: steering only, 30 minutes

Purpose: prove the harness, camera calibration and steering, with the car's own cruise control and AEB still active.

1. Parked, Settings, Developer: turn **off** "openpilot Longitudinal Control (Alpha)". Turn the car off and on.
2. Drive normally at 20 to 60 mph on straight, marked roads until calibration finishes.
3. Set cruise. openpilot steers; the car's own cruise handles speed.

- [ ] It stays centered and doesn't ping-pong.
- [ ] Turning the wheel yourself always wins, easily.
- [ ] Brake and cancel both disengage immediately.
- [ ] No driver-monitoring alerts at any point.

This drive is also what Claude needs to work on keeping the car's emergency braking on later: make it at least 20 minutes, and while parked
with the engine on switch Forward Safety off and on once in the car's Driver Assistance settings. The rest of that list is in [AEB.md](AEB.md).

## 6. Drive 2: openpilot gas and brake

1. Parked, turn "openpilot Longitudinal Control (Alpha)" back **on**. Car off and on. Factory AEB is now off.
2. Empty road first, then light traffic. Foot over the brake.

- [ ] Smooth acceleration to the set speed.
- [ ] Follows a car and slows with it.
- [ ] Stops behind a car that stops gradually, and moves off again.
- [ ] Your brake overrides instantly.

Do not test it against a stopped car at speed. If you see stopped traffic, brake yourself, every time.

## 7. Drive 3: directions only

1. Settings, Whiskers, Driving Model: **Stock**.
2. Set a destination and drive to it yourself, or with openpilot engaged and you doing the turns.

- [ ] The map follows the car and faces the right way.
- [ ] Instructions match the road, and it reroutes when you miss a turn.
- [ ] The status line says **Directions only**.

## 8. Drive 4: route following

This uses comma's own experimental route model ("experiment", not a release). It has never driven this car.

1. Driving Model back to **Auto**. Set a destination **before** driving off, somewhere with a few simple turns on
   quiet, low-speed streets you know.
2. Check the status line is green: **openpilot is following the route**. If it says "Disengage once", do that.
3. For every turn: hands on the wheel, foot over the brake, and decide early whether you're taking over.

- [ ] It keeps the frame rate: no "driving model lagging" alert. If the device can't keep up it goes back to the stock
      model by itself and the status line says so.
- [ ] It slows for the turn, and turns the way the route says.
- [ ] It doesn't turn where the route goes straight.

It follows the route it is given, **including a wrong one**. It doesn't know about closed roads, new one-way streets
or a bad GPS position. Lane changes are still yours: signal, then nudge the wheel.

## 9. Drive 5: lane changes

Only after the others have gone well. What each setting does and when it holds back: [LANE-CHANGES.md](LANE-CHANGES.md).

1. First, on a highway with little traffic, a normal one: signal, then nudge the wheel.
   - [ ] With a car beside you and your signal on, the screen says "Car Detected in Blindspot" and it stays in the lane.
2. Settings, Whiskers, turn on **Lane Change on Turn Signal**. On the same highway, check your mirrors, then only signal.
   - [ ] "Changing Lanes Left Once Clear", then it moves over by itself and settles in the next lane.
   - [ ] With a car in the blind spot it waits.
   - [ ] Steering the other way stops it at once. Try this early in a lane change, with the lane beside you empty.
   - [ ] It doesn't move toward a shoulder when you signal right in the right lane.
   - [ ] On a two-way road above 40 mph, with nobody around, signal left: it must stay in its lane and say "Steer Left to Start Lane Change
         Once Safe". Don't nudge the wheel. If it says "Changing Lanes Left Once Clear", cancel, turn the setting off and tell Claude where.
3. Turn on **Lane Changes for Your Route**, with a route that leaves the highway.
   - [ ] It asks for your signal well before the exit, if you aren't in the exit lane yet, and changes lanes when you signal.
4. **Turn Signals for Your Route** reminds you to signal before turns. It can't work the Sonata's signals itself.

Going left by itself relies on the map to know a one-way road. The map doesn't know about roadworks with oncoming traffic on your side:
turn the setting off there. openpilot also can't tell solid lines from dashed ones, and doesn't see fast cars coming from far behind.

Two things to record for Claude, parked, engine on:
- Signal left five times, then right five times, a few seconds each, ten seconds apart. Claude looks for how the signals work.
- Switch the blind spot system off in the car's own menu, drive a block, and switch it back on. Claude checks that openpilot notices.

## 10. The brake test, if you want Stronger Emergency Braking

It lets openpilot brake almost twice as hard when nothing less avoids the car ahead. Nobody knows yet whether the Sonata follows. The test on an
empty road that answers it, and what to look for: [BRAKING.md](BRAKING.md#the-brake-test). Leave the setting off until it has been done.

## 11. Getting data back to Claude

On the PC, with the 3X on the same Wi-Fi and SSH on (Settings, Network shows its address):

```
python openpilot/tools/whiskers/lab/pull_drives.py --host <address>
```

Tell Claude the time something happened and what you expected.

## What it can't do

From simulation of this car's planner, control loop and limits (`openpilot/tools/whiskers/lead_scenarios.py`):

- openpilot may brake at 3.5 m/s² at most. That is firm braking, not an emergency stop, which is about twice as hard. (6 with
  Stronger Emergency Braking, once your car has shown it follows.)
- To stop for a stopped car it has to **see it** this far ahead:

  | Speed | Distance | Time |
  |---|---|---|
  | 25 mph | 28 m | 2.5 s |
  | 35 mph | 49 m | 3.1 s |
  | 45 mph | 75 m | 3.7 s |
  | 55 mph | 108 m | 4.4 s |
  | 65 mph | 145 m | 5.0 s |

- The Sonata's steering motor is limited, and so is what panda lets openpilot ask of it. Sharp turns may need your hands.
- Seeing stopped cars late is a known weak spot of these systems. Comma's own number for its small model on
  stopped cars was low.
- If the car ahead brakes hard from 45 mph (5 m/s²) at a normal following distance, openpilot hits it at about 19 mph
  unless **you** brake. Full braking at the allowed limit would hit it too; only you can brake harder.

## Going back to stock

- Settings, Software, Uninstall, then enter `openpilot.comma.ai` as the custom software URL.
- If the device won't boot: https://flash.comma.ai on a computer restores it completely.
- To drive the car without any of this, unplug the cable from the 3X with the ignition off. The factory systems come
  back on the next start. Check that the forward safety warning is gone.
