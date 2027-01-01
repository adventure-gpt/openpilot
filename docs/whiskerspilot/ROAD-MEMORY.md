# Roads the car remembers

Settings, Whiskers, Navigation, **Learn the Roads You Drive**. Off by default, because it keeps where the car goes. **It has never run in the car.**

It learns every road this car drives, with or without a destination: where people stop, how they take the curves, how fast they go, where in the lane, where the road
is rough, and where WhiskersPilot was slow or cut a corner. On a road it knows, it says what comes next, farther ahead than the camera can see.

## What it is good for

| Setting | Default | What it does |
|---|---|---|
| Learn the Roads You Drive | Off | Learns, and says what is ahead. A place where every drive has stopped also gets the stop warning ("You Always Stop Here"). Nothing brakes for it |
| Known Road | On | The small sign on the screen: how many drives, and the next curve, usual stop or rough road |
| Slow Down for Curves It Knows | Off | Gently down to the speed that people took this curve with, before the camera sees it. Without a route |
| Stop Where You Always Stop | Off | An even stop at a line where every drive so far has stopped, also if the camera sees nothing. It then counts as a stop sign for complete stops too. Not while the camera sees a green light there, if Look for Signs and Lights is on |
| More Room Where It Cut a Curve | Off | Stay Between the Lines keeps 12 cm more from the inner line, only in curves where WhiskersPilot got within 10 cm of it before |

The last three change how it drives. Each only ever makes it slower, or steers a little within the lane guard's own limits; none can speed up, and the limits of openpilot
and panda come after them. Turn on learning first, drive the same way on three days, look at the sign, and only then try one of them.

## What it learns, and when it believes it

- **Three drives on two days** before anything is called learned, and in most of them. Before that it is "seen once" or "seen again", and only shown.
- **A stop has to be sure** before the car acts on it: five of five drives, and one that goes on ends that. So a traffic light doesn't become a stop: sooner or later it is
  green. Lights on the map are never stops. With a stop sign on the map three stops are enough, as long as no person drove on.
- **The line** is where the first car stands. Stops behind other cars don't count, nor does parking.
- **A curve's speed** is how people took it, if they did twice, within 1.5 to 2.6 m/s² sideways. Otherwise it is a comfortable one, 2.0 m/s²: from WhiskersPilot's own drives it
  would learn its own mistakes.
- **Evidence and map facts are kept apart**, everywhere. What the map says stands beside what was seen, and is never changed by it. If you or WhiskersPilot roll through a stop sign,
  the car doesn't unlearn the sign. If people drive past one three times without slowing, it is listed as disputed and nothing else happens.
- **At a fork** that drives have taken both ways it says nothing beyond it, unless a route is active. It never guesses where you want to go.
- Each direction of a road is a road of its own. The last twelve drives over a place count, so a new stop sign is learned and an old one forgotten.

For a tight turn at a junction (25 m of radius or less, 45 degrees or more) it slows down late, with about 1.5 m/s², as the driver does, and not with 0.8 from 140 m on.
After the driver's gas it leaves that turn alone until they signal for it or the camera sees the bend.

## Who drove

**It never guesses.** The car can't know, and the 3X learns every drive the same. On the PC, a drive has a driver only if you say so.

```
pipeline label 00000007 robin      who drove
pipeline private robin             their drives stay on this PC, out of every list that isn't about them (--no takes it back)
```

`pipeline twin device FILE` leaves the drives of private drivers out, and tells the 3X to forget what it had learned from them itself. Drives without a label could be anybody's and are
left out too, unless you add `--unlabeled`.

## Where it is kept

On the 3X, in `/data/media/0/realdata_roads`, next to the recordings. No upload, record, backup or research mode reads that folder. The messages between the processes, which are
in the drive's own log, say how far away a stop is and never where; nothing is ever printed with a coordinate. In the file a drive is a scrambled name and a day, without the time of day.
**The points of the roads themselves are in it, unencrypted**: whoever holds the 3X can read where it was, as with the recordings.

- **Settings, Whiskers, Navigation, Learned Roads, Forget**: the last drive only, or everything. A drive is learned when the next one begins, so forgetting the last one leaves
  nothing of it. The recordings stay; they have their own switches.
- The PC has its own, `~/whiskers-lab/pipeline/roads.npz`, from the recordings. Nothing sends it anywhere.
- Mapbox isn't asked. It has the same stop signs and lights as the free map ([MAP-DETAILS.md](MAP-DETAILS.md#stop-signs-and-lights-how-many-are-missing)), and asking would tell it where you drive.

## On the PC

```
pipeline twin                      what is known, in numbers
pipeline twin routes [--driver X]  the ways that come back, and what is on each
pipeline twin page                 the same as a local page, with speed, limit, stops, curves and rough spots along the way
pipeline twin check                how good it is: see below
pipeline twin device FILE          for the 3X
```

`pipeline update` learns new drives by itself. To give the 3X what the PC knows, copy the file to `/data/media/0/realdata_roads/from_pc.npz` while it is parked, with the setting on. It is
taken over when the car starts next. Nothing copies it by itself.

## How well it works

`pipeline twin check` learns from all drives but one, drives that one along the memory, and compares. "Half / nine of ten" is how close half, and nine tenths, of the cases were.

| | Real drives, 2026-12-29 | The longest real drive, made into seven |
|---|---|---|
| What it is | 85.5 km in four drives; what was driven twice was driven on one day | The same 43.8 km on seven days: up to 8% faster or slower, begun up to 30 s later, with another GPS error of about 2 m |
| Road known beforehand | 25.0 km | 43.6 km |
| Learned, not only seen | Nothing: it wants two days | 124 stops and curves after three drives, 131 after six |
| Stops there | 7, of which 4 were expected | 13, all expected, and none expected that didn't come |
| Said this far ahead | 802 m | 804 m |
| Where the line is | 0.7 / 2.2 m, from only four stops | 4.1 / 7.6 m |
| Curves found again | 60 of 66 | 118 of 118 |
| Their radius | 6% / 19% | 0.7% / 9% |
| The speed in them | 1.1 / 2.8 mph | 1.1 / 1.4 mph |
| Speed on open road | 1.2 / 3.8 mph | 1.4 / 2.4 mph |
| Place in the lane | 12 / 33 cm | 4 / 12 cm |
| Rough spots found again | 0 of 1 | |

The right column shows that the parts work together, not how alike two real drives are: only the left one can. A made-up drive stops wherever the real one did.

- **Size:** those 43.8 km take 42 kB after one drive, 87 kB after three and 268 kB after twelve, where it stops growing. All real drives together: 73 kB for 73 km. The limit
  is 500,000 points, about 2.6 MB; after that the roads not driven for longest go. The drive being written down takes 1 kB a second.
- **Work, measured on the PC:** 0.02 s to open, up to 0.2 s for what is learned on 44 km, 0.6 ms for each second of driving. `roadmemd` adds 52 MB of memory on Linux. Not measured on the 3X.
- **The same from both sides:** `roadmemd` and the pipeline read the same four recorded minutes of one real drive. In the values that the learning uses, at least 99 of 100 are
  equal; speed and acceleration differ by up to 0.006 m/s and 0.04 m/s². The three curves came out as the same three.
- **Rolled stops:** ten real passes at stop signs that the map has, at 0 to 1.7 mph. All count as stops, so no sign was disputed.
- **Stops by calculation** from 15 to 65 mph, with positions that jump by up to 1.5 m: it stands 0.7 to 1.1 m before the line, with at most 1.5 m/s² of braking.
- **The whole system in the simulator** (`sim_drive.py known_road`): a curve and a stop that only this memory knew, nothing on the map. It slowed for the curve
  123 m before it, began to stop 128 m before the line, and stood 1.0 m before it. The hardest braking was 2.0 m/s². The pictures there are drawings.

## What it can't do

- **Nothing is learned from the real drives yet.** The parts that were driven twice were driven on one day, and it wants two. Everything about learned roads is shown with
  made-up repeats of a real drive, or with "seen again".
- Rough spots hardly repeat from drive to drive (the shaking of two drives over the same road agrees to 0.25 to 0.35), so they are shown and nothing uses them.
- It doesn't know who drives, and learns from everybody.
- A road under or beside another one going the same way within 22 m can be taken for it. Without GPS it is silent.
- Road works, a new stop sign or a changed speed take up to three drives to be learned, and a stop that is gone is taken off by the first drive that goes on.
- **Whether any of it feels right in the car is unknown.** Stopping at a line that the camera doesn't see can surprise whoever drives behind.

## For developers

`openpilot/whiskers/road_memory.py` is all of the learning, numpy only, the same on the 3X and on the PC. `roadmemd.py` writes the drive down at 10 Hz (1 KB a second), learns the one
before it when the car starts, and sends `whiskersRoadMemory` once a second. `learned_road.py` is what drives: two sources in `slowdowns.py`, and the margin for `lane_guard.py`.
`mapinfod.py` puts sure stops into `whiskersMapInfo.usualStops`, for the warning and the screen, and into `stops`, which the planner brakes for, only while
Stop Where You Always Stop is on. `openpilot/tools/whiskers/pipeline/twin.py` is the PC's side.
