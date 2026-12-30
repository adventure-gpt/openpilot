# Lane changes and turn signals

Three settings in Settings, Whiskers, Driving. **Lane Changes for Your Route** is on since 2026-12-30, the other two are off until you turn them on. With all of them off,
lane changes work exactly as in upstream openpilot: signal, then nudge the wheel. Only the least speed is 10 mph instead of 20 while Pause Steering on Signal is at 10, as it comes.

| Setting | What it does |
|---|---|
| **Lane Change on Turn Signal** | Above 40 mph, your turn signal alone starts the lane change. No nudge. |
| **Lane Changes for Your Route** | When the route needs another lane, WhiskersPilot asks for your turn signal ("Signal Right to Change Lanes"), and your nudge of the wheel starts the change, one lane at a time. With Lane Change on Turn Signal on too, it goes by itself once it's clear. |
| **Turn Signals for Your Route** | Reminds you to signal for the route's turns. Not for one that is over, nor within 10 seconds after your own signal to that side. It can't put the Sonata's signals on by itself: see below. |

The operator, 2026-12-30: "the signal requested, human enabling the signal, then nudging the wheel to confirm it's good." Until then the route's lane changes needed no nudge.

The car never changes lanes without its own turn signal on. You are responsible for looking first, every time.

## What it waits for

With a nudge the wheel is your word that the lane is free, as in upstream: only the car's own blind spot warning and 20 mph (or 10, see the end) hold it back. The whole list is
for a lane change without a nudge.

| It needs | Otherwise |
|---|---|
| The turn signal on for one second | |
| The car's blind spot sensors working, and nothing in the blind spot for a second | You can still nudge the wheel, as in upstream |
| A lane it can see on that side: a line on both sides of it, and no road edge | Same |
| To the left: a road that goes one way, by the map or the route, such as a highway. Otherwise that lane may be for oncoming traffic | Same |
| 40 mph for a change you asked for; 20 mph for a route's | Same |
| You not braking, and the car not slowing | Same |
| For the route, on ordinary streets: the route also knows of more than one lane there, so a parking lane doesn't count | It doesn't ask |
| For the route: no earlier exit that the outer lane would take | It waits until that is passed |

**A signal for a turn of the route is not for a lane.** Within 200 m or 12 seconds of a turn of the route, a signal that way starts no lane change, also with the usual nudge
([TURNS.md](TURNS.md)).

**It knows its lane where that can be told (2026-12-30).** The driving model sees one lane beside the car at most. Where the road ends right beside the car, it is in the
outermost lane, and the map says how many there are. So from the far lane of a highway it asks 25 seconds earlier for each further lane (65 s before an exit two lanes away
instead of 40), and it asks for an exit of two lanes from there, too. Before, it took itself to be in the right lane already. In a middle lane it still goes by what it sees.

**To stop a lane change:** turn the wheel the other way, signal the other way, or brake or cancel as always. In the first second and
a half a car appearing in the blind spot stops it too. Stopping one, or signaling away from what the route wants, also stops the
route from asking again until its next turn or exit.

One signal moves one lane, also when you nudged the wheel for it. For another one, signal again. Only when the route needs several
lanes does a signal you leave on keep going, one lane at a time with a pause in between. A signal that was already on when you engaged
WhiskersPilot doesn't count: it still takes a nudge, or a new signal.

## What it can't do

- **It can't see which lanes are for oncoming traffic.** It relies on the map for that: on a two-way road, on a road the map isn't sure
  about, without a map, or without a good GPS fix, going left takes the nudge. The map doesn't know about roadworks that put both
  directions on one side of a highway. And a nudge is a nudge: on a two-way road it moves you into the oncoming lane, as in upstream.
- **Blind spot sensors look beside and a little behind the car.** They don't see a fast car coming up from far behind. Look.
- **It can't tell a solid line from a dashed one.** Next to an exit lane or a carpool lane behind a solid line, your signal would take
  you across it.
- It doesn't plan around traffic, speed up for a gap, or change lanes to pass someone.
- It doesn't take exits by itself. That is the route model's job, see [NAVIGATION.md](NAVIGATION.md).
- If the car's blind spot system is switched off in its menu, or reports a fault, these settings fall back to the nudge.

## Turn signals on the 2020 Sonata

WhiskersPilot can read the Sonata's turn signals but not work them. Its CAN messages for them (`CGW1`) are reports from the body computer:
nothing is known to answer to them. panda, the safety chip, also only lets WhiskersPilot send a short list of messages, and none of
them is about signals. Changing that list is not something this fork does.

Upstream has code to work the signals of some newer Hyundais, by standing in for their parking-assist computer. It is on for
no car. This fork's logic is wired to it, so if a way to signal the Sonata is ever found, the route's signals work without further
change; the tests cover that path.

What the first drives can find out, without sending anything: whether some message carries the signal stalk or a request to the lamps.
With the car parked and WhiskersPilot's logging on, signal left five times and right five times, a few seconds each and ten
seconds apart, copy the drive to the PC and run:

```
python openpilot/tools/whiskers/signal_finder.py <the drive's rlog.zst>
```

A message that changes before the lamp does is a candidate. Trying it means sending it with the car parked and panda in its test
mode, and then a change to panda's list, which is a separate decision.

## When your own lane ends

**Make Room Where Your Lane Ends** (Settings, Whiskers, Driving, off by default) doesn't change lanes. It only eases off. When your lane has become at least
0.6 m narrower within ten seconds, and a blind spot sensor sees a car beside you, WhiskersPilot slows down gently, by 5 mph at most, until that car is past
and you can move in behind it. You still have to steer into the next lane yourself.

It works above 35 mph, with both lines of the lane clearly visible, and it leaves a car alone that you are passing. While you press the gas, it does nothing.
It was built after a lane ended at 65 mph on 2026-12-30 with a van beside the car. Tested on that recording and in simulation, not yet on the road. In 114
recorded minutes of other drives, 26 of them over 35 mph, it never slowed the car down. The code is `openpilot/whiskers/lane_ends.py`.

## How it works

`navd` publishes the lanes that stay on the route (Mapbox and Valhalla both give them) in `whiskersNavState`. `card` publishes whether
the car's blind spot sensors are working (`LCA11.CF_Lca_Stat`), which upstream ignores: without it, sensors that are off look
like an empty lane. `openpilot/whiskers/lane_change.py`, inside `modeld`, decides, and stands in for the driver's nudge to upstream's
unmodified lane-change logic. `roadd` looks up the road under the car in the map, with or without a route, and says whether every
road the car could be on there goes one way (`whiskersRoad`). It runs only with *Lane Change on Turn Signal* on. Upstream's own checks still apply. `controlsd` works the signals where the car supports it, and
`selfdrived` shows the alerts.

`python -m openpilot.tools.whiskers.lab.lane_check` checks it against real highway video.

## When a turn signal isn't for a lane change

The operator, 2026-12-30: "Ideally it'd just figure out that i'm approaching a stop/light and know that the signal isn't for lane changing."

**Tell Turns from Lane Changes** (Settings, Driving; `WhiskersSignalAtStop`; on, because it can only keep a lane change from beginning). Your signal doesn't start or offer one

- below 35 mph while the car slows down, and once it has slowed to less than 20 mph with the signal on. Below 20 mph in any case, unless the driving model sees another lane on
  that side. Not on one-way roads and highways, for the sake of traffic jams;
- from 60 m or 6 s before a stop sign for your direction, and before any stop that WhiskersPilot is making, also one that no map has;
- from 50 m or 5 s before a light on the map, while the car is slower than 25 mph or slowing down. Past a green one at full speed it is for the lane, as always;
- in a turn of the route, as before.

The speeds come from 64 signals on four drives: every lane change was signaled at 35 mph or more, and below that every signal was for a turn or for pulling in or out. That is one
driver, so take them for a start.

It stays that way until the signal goes out, also behind the corner. A lane change that is under way goes on. The code is `signal_at_stop.py`.

**From 10 mph.** Pause Steering on Signal has a 10 mph choice. With it a signal below 10 mph means that you steer, and from 10 mph on it is for a lane change, with your nudge as always.
It is the default since 2026-12-30. With every other choice, and with Off, lane changes begin at 20 mph, as in openpilot. How well the driving model changes lanes between 10 and 20 mph isn't known: nobody has tried it.
