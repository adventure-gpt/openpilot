# Stops and curves from the map, and the speed limit chime

Three features that use what the map knows about the road ahead (`whiskersMapInfo`, from mapinfod) before the camera can. All need
"Road Details from the Map" and a map file with those details. **None has been tried in the car.** Stopping at signs and slowing for curves without the map
is in [APPROACH.md](APPROACH.md).

| Setting | Default | What it does |
|---|---|---|
| Stop Ahead Warning | on | Warns for a stop sign that nobody is slowing down for. Shows the next stop sign, light, yield or crossing on the screen |
| Slow Down for Curves on the Map | off | Brakes gently before a ramp or sharp curve on the route |
| Chime Over the Speed Limit | off (5 or 10 mph) | One chime after 5 s that far over the limit |

## Stop ahead

The warning ("Stop Sign Ahead", one chime) comes at the last point from which stopping is still comfortable: 1 s to react and then 2.5 m/s^2,
about 210 ft at 35 mph. A driver who begins to brake later than that, even gently, hears it first. It works with WhiskersPilot on and while driving by hand. The warning itself never brakes: with WhiskersPilot on, Complete Stop, Then Wait for You does ([APPROACH.md](APPROACH.md)), and the warning then stays silent.

* Only stop signs that the map says face you. Lights are only drawn on the screen: the map doesn't know their color. So are yields and crossings.
* Nothing while you brake or speed up, while the car already slows enough, while WhiskersPilot itself is stopping, below 18 mph, or while a sharp
  turn on the way comes first.
* One warning for each sign. A sign that was warned about and then driven past at more than 18 mph counts as a mistake of the map and is not warned
  about again until the car is restarted.

A missing sign on the map means nothing. A sign that the map places for the wrong road or direction will warn falsely.

## Map curves

Only on the active route, for curves tighter than 500 m that turn by 20 degrees or more. The speed for a curve gives 2 m/s^2 sideways (openpilot's own
curve slowdown steps in at 2.8), or the advisory sign plus 10% if that is less, never below 16 mph. Braking starts when it takes 0.8 m/s^2, is
never more than 1.5, and comes and goes at 1 m/s^3. It ends behind the curve, when the model sees a straight road there, when the model brakes by itself
for a curve it sees, when the map is silent for 3 s, and after 40 s at the latest. It only ever makes the plan slower. It needs openpilot longitudinal.
The log has it in `whiskersSpeedPlan.mapCurve`, with why it began or ended.

The map has to reach far enough: from 65 to 35 mph at this gentleness takes some 400 m. With less notice it brakes at 1.5 m/s^2 and arrives faster.

## Speed limit chime

The limit is the car's own (`whiskersCarState.dashSpeedLimit`), else the map's. One chime for each limit, again after 2 s below it or at a new limit.

## Judging false warnings from the log

`selfdriveState.alertType` starts with `stopAhead/` while the warning is on. For each one, look at the road video at that moment and at
`whiskersMapInfo.stops`, `roadName` and `source`:

* no sign to be seen: the map is wrong (fix it in OpenStreetMap);
* a sign for another road or lane: `facesUs` was wrong, tell mapinfod;
* a real sign, and you were going to stop anyway: note the speed and how hard you braked afterwards. If this is common, `COMFORT` or `REACTION` in
  `whiskers/stop_ahead.py` is too cautious.

Count warnings per hour and how many were wrong. More than a rare wrong one and the warning teaches people to ignore it.

For curves, compare `whiskersSpeedPlan.mapCurve` with the speed actually driven through the curve, and look at every end with
"the model sees a straight road" on a curve that did bend.

## How it was checked

Off the car only: `test_stop_ahead.py`, `test_speed_chime.py`, `test_map_curves.py` (simulated approaches at 16 to 70 mph with real messages, the
real selfdrived and longitudinal planner), pictures from `ui_shots.py`, and the closed loop `sim_drive.py map_curve` and `map_stop`.

## What only the car can answer

* How often the map is wrong about signs, directions and limits, and whether the warning's timing feels right.
* Whether the model's straight-road check gives up too early or too late on real ramps (their curve often starts where the camera looks straight on).
* Whether the braking for curves feels natural, and whether 2 m/s^2 in the curve is the right speed for this car.
* How fresh and right the Sonata's own speed limit is, and how loud the chime is over road noise.
