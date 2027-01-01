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

* Of lights, the card shows those on the map, and any other only once the car stops for it. The camera alone also takes telephone poles, trees and yellow signs for
  lights, and until 2027-01-01 each of them was drawn.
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

## A new speed limit with one press

**New Speed Limit with One Press** (Settings, Driving; `WhiskersLimitPress`; off, "The limit" or "5 over"). When the limit on the map changes, or you turn
WhiskersPilot on, a blue plate under the limit sign says which button to press and what for, for 20 seconds of driving.

**How to use it.** The plate says "RES + for 35" or "SET - for 35". Press the button that it names, once and briefly: RES + for a higher speed, SET - for a lower one. The
set speed jumps straight to the number. Don't want it? Do nothing, it goes away. A long press still changes the set speed by 5. The other button is an ordinary press: SET -
with 30 set gives 29 and ends the offer, which happened on 2027-01-01 when the plate only showed a + beside the number.

- It comes when the limit has been the same for a second, and up to 8 s before the sign. Not if your set speed is within 3 mph of it, and once for each limit.
- Without the press nothing changes. The other button, a long press and + from a stop do what they always did. A press that began before the plate had been
  there for half a second counts as an ordinary one.
- Only with WhiskersPilot's own gas and brake, and where the map knows the limit: all of the highways looked at, but in towns only half of the time (10 to
  81 % by drive).
- **The map can be wrong.** At 41 limit signs that the road videos of seven drives show, it had the sign's number at 24, one that was 5 mph too high or too
  low at 5, and none at 12. So the plate shows the number that a press takes, and the sign at the road counts.

**What it would have been worth**, from six recorded drives with 59 changes of the set speed: in 17 of them the plate would have been there, in 11 with the
number you chose or within 3 mph. A third of all changes are made right after turning it on, on roads whose limit the map doesn't know. Nobody has
driven with it: what it changes by being there can't be told from recordings.

## The set speed follows the limit

**Set Speed Follows the Limit** and **Over or Under the Limit** (Settings, Driving; `WhiskersAutoSetSpeed`, off; `WhiskersLimitOver`, -5, 0, +3, +5, +7, +10 or
+15, +5 unless chosen). The operator's wish of 2026-12-30, on by default until 2027-01-01. Then it had changed the speed 7 times by itself on one drive, and he wanted to press for
it: off by default since. With it off, the offers are the limit itself or 5 over, as chosen under New Speed Limit with One Press, and `WhiskersLimitOver` doesn't count. +5 is what he sets himself: on 42 stretches of two drives
with one limit and one set speed for 15 s or more, he was over the limit on 28, at it on 13 and under it on one, and the middle one is 5 over. The set speed becomes the limit plus that number, and the plate under the sign says "Set 50" for 6 s.

- A higher limit counts from its sign on, a lower one up to 8 s before it, and the car coasts down to it (Ease Down to the Set Speed).
- **What you choose with + or - stays until the limit changes.** So does Set above the limit, or 10 mph (16 km/h) or more below it: Set at 25 in a 45 zone stays 25, and
  the limit is only offered, for one press. Closer below the limit, or where Set gives 25 to a car that is slower than 10 mph (16 km/h), as at a light, the limit is taken, and
  so is the first limit after a street of which the map knows none. Resume brings back an
  old speed, and that follows the limit. If the map shows another limit for less than 20 s, as at a crossing, your own speed comes back with the old limit.
- **A lower limit never raises the set speed.** And while you choose to drive 10 mph (16 km/h) or more below the limit, as in snow, higher limits are only offered, until
  you choose another speed. A limit below your speed still lowers it, and after it your own speed is back.
- Faster than 55 mph, a lower limit on a road with another name, as on a parallel road, is offered after 3 s, and taken only if it is still there after 12 s or the car is
  slower by then. On the same road it counts after 1 s, as before.
- A limit that is more than 20 mph below the set speed is only offered, for a press of -, while the car is fast and has no route: the map now and then takes the road
  beside a highway for yours. It is taken once the car is within 10 mph of it, as at the end of an exit. On a route it is taken at once.
- A limit of 55 mph or more that is more than 20 mph above the set speed is only offered, for a press of +, until the car is within 20 mph of the new set speed: on a road beside a
  highway it would speed up to 70 otherwise. On the recorded drives that delays none of the five entries of a highway without a route. On a route it is taken at once.
- **On a ramp onto a highway** the set speed goes up to the highway's as soon as the last tight curve is nearly over, instead of at the highway's sign. The map
  has no limits for ramps, so the street's stayed there: on all four such ramps of three recorded drives the driver took over the gas for more than half of
  the ramp, and where WhiskersPilot had the speed they pressed + up from 30 or 35 mph. In a replay of these drives it would have gone up within
  about 3 s of when the driver sped up, and nowhere else. Not on an exit, not before a curve that is still to come, not with a street close beside the
  ramp, and it never lowers the set speed. Without a route it also waits until the last fork of the ramp is behind the car: on the map of New England 6 of about
  2500 on-ramps have a branch to a street. Merging stays yours: look, signal, and nudge the wheel.
- Where the map knows no limit, nothing changes. **In towns that is half of the time** (see above), and work zones aren't on the map at all.
- Never more than 90 mph. Curves, stops, turns and cars ahead slow the car down as before: this only sets the upper limit.
- With it on, New Speed Limit with One Press has nothing left to do, whatever it is set to.

Tested with the real button code, the driving of the whole system in a simulator (`sim_drive.py limits`), and not on the road.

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
