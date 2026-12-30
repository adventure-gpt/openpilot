# Cameras all around the car

Research and design, 2026-12-30. **Nothing has been bought and nothing on the car has been changed.** Coverage numbers are geometry from a simple model of the
car, not pictures. Bryan asked for side, rear side and rear cameras, to their full potential, and is open to other arrangements.

## The answer

**Keep five cameras, but put them in other places.** Four fisheyes where Hyundai puts them on the Sonata Limited (nose, tail and under both mirrors) and one
camera with a longer lens looking back from behind the rear glass. Later, two more on the front fenders looking back.

| | As described: side, rear side, rear | **Recommended: arrangement G** | With fenders: arrangement H |
|---|---|---|---|
| Cameras | 5 | **5** | 7 |
| Next lane, from the front seats to 8 m behind the car | 99% | **100%** | 100% |
| The same, seen by two cameras | 63% | **77%** | 89% |
| The road within 2 m of the car: curbs, wheels, a child | 47% | **100%** | 100% |
| A car in the next lane behind is still 25 pixels wide at | 60 m | **120 m** | 120 m |
| Nose sticks out of a blind driveway before it sees a car 30 m away | 2.7 m | **0 m** | 0 m |
| Score, of 100 | 68 | **98** | 99 |

- **Cost, done by Bryan with some shop help: about $5,800** (from $4,900 to $8,700). With fenders and the board of our own about $7,500 ($6,400 to $11,300).
- **There is a cheap way, and it goes first: USB webcams on a small computer of their own in the car.** The first webcam is tested on a PC at home, about $57.
  With the computer $602, with three cameras $716, with five $1,131.
  See [The cheap way](#the-cheap-way). No hole, no wire outside, and it starts on the biggest doubt: whether a camera sees a fast car early enough at night.
- **The 3X's own cameras are no substitute:** they score 6 of 100. They cover the front, not the next lane or behind. See [the comparison](#compared-with-the-3xs-own-cameras).
- **The 3X can't take the cameras itself.** They need a computer and a disk of their own. The 3X gets results over Ethernet, not video.
- **At first the cameras may only say "wait".** They can hold back a lane change that the car's own blind spot radar would allow, never the reverse.

![Arrangement A](cameras/layout-A.svg) ![Arrangement G](cameras/layout-G.svg)

Pink: nothing sees it. Light to dark blue: one, two, three or more cameras, at 0.8 m height, the 3X's own included. 24 by 24 m.

## What it must do

| Use | What it takes |
|---|---|
| Lane change | The whole next lane beside and behind, and a fast car early: 45 mph faster is 20 m/s, so 5 s of warning is 100 m |
| Blind spot, also below 20 mph, where the car's own system is silent | The next lane, by two cameras where possible |
| Parking, curbs, tight turns, passing parked cars | The road right beside the body, all around |
| Pulling out of a driveway or past a parked van | A camera at the very nose and tail |
| Recording | All cameras at once, on the same moment as the 3X's |
| Training later | Known positions, one time base, fixed lenses |

## What is there

Measured on the 3X on 2026-12-30, only by reading (AGNOS 20.8, kernel 4.9.103), and from this repository:

| Fact | What follows |
|---|---|
| All three camera inputs are in use by its own cameras | No free input to solder or plug into |
| The kernel shows no USB camera driver | USB cameras don't work without a kernel of our own |
| Drivers for USB Ethernet are built in (RTL8152/8153, AX88179, CDC-NCM) | A network cable to another computer should work as it is |
| One USB controller has the modem, the USB-C one had nothing attached while the 3X was in the car | That port looks free. Which socket, and whether it feeds an adapter, is for the bench |
| 89 GB of storage, 88% full; 3.6 GB of memory | No room for more video |
| The processor is busy with the driving models and three encoders | No room for a detector on five pictures |

The car: 4.90 m long, 1.86 m wide without mirrors, 1.445 m high, wheelbase 2.84 m. Factory surround view existed on this body, so the places are proven:
grille camera 99250-L1000 (listed for the Hybrid), tail camera 99240-L1500, mirrors with a camera (87620-L0030, right), control unit 99960-L0100. **Hyundai's own
parts are not the way**: the control unit alone is $1,235, one mirror $904, and I found no documentation of the camera signal. Only the positions are worth copying.

## Arrangements

`openpilot/tools/whiskers/camera_layout.py` scores every arrangement the same way, with the car's own body in the way and the 3X's two road cameras counted in.

| | Arrangement | Cameras | All around, 30 m | By two | Next lane | By two | Road within 2 m | Behind | Nose out | Tail out | Score |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 3X | 3X alone | 0 | 32% | 11% | 0% | 0% | 0% | 0 m | never | never | 6 |
| A | As described: side, rear side, rear | 5 | 100% | 68% | 99% | 63% | 47% | 60 m | 2.7 m | 0.7 m | 68 |
| B | Tesla style: door pillar, fender, rear | 5 | 100% | 65% | 100% | 63% | 81% | 60 m | 2.7 m | 2.2 m | 70 |
| C | Factory surround view: four fisheyes | 4 | 100% | 99% | 100% | 77% | 100% | 42 m | 0.0 m | 0.0 m | 89 |
| D | Ring on the roof | 6 | 100% | 74% | 99% | 65% | 48% | 58 m | 2.4 m | 1.6 m | 67 |
| E | Bumper corners and rear | 5 | 98% | 55% | 75% | 49% | 41% | 60 m | 0.0 m | 0.0 m | 70 |
| F | Everything behind glass | 5 | 100% | 62% | 99% | 41% | 63% | 120 m | 2.7 m | 1.4 m | 72 |
| **G** | **Fisheyes and one long look back** | **5** | **100%** | **99%** | **100%** | **77%** | **100%** | **120 m** | **0.0 m** | **0.0 m** | **98** |
| H | G and fenders looking back | 7 | 100% | 99% | 100% | 89% | 100% | 120 m | 0.0 m | 0.0 m | 99 |
| I | G and mirrors looking back | 7 | 100% | 99% | 100% | 85% | 100% | 120 m | 0.0 m | 0.0 m | 98 |
| J | Fisheyes, fenders and pillars | 8 | 100% | 100% | 100% | 99% | 100% | 118 m | 0.0 m | 0.0 m | 100 |

"Nose out": how far the car must stick out past a wall or parked van before it sees a car 30 m up the road, on both sides.

**How sure is G?** The weights behind the score are my judgment, so I drew them at random 2,000 times: G was best of all with up to five cameras every time, and
H of all with up to seven. A search through every combination of 14 mounts also ends at G for five cameras. With every mount 5 degrees off G keeps 97. If one
mirror camera fails, G still covers 77% of that side's next lane, and the car's own blind spot radar is still there.

**What the others are good for**

| | For | Against |
|---|---|---|
| A, as described | Sharper sideways: 14 pixels per degree at the center instead of 10 | Blind right beside the body, and 2.7 m behind the nose |
| B, Tesla | Fender cameras are easy to wire, without a door | The same blind nose; Tesla solves it with more cameras up front |
| D, roof | Highest view, nothing drilled, easiest to calibrate, moves to another car | Car's own roof hides the road beside it; wind, looks, car wash, theft |
| E, bumper corners | Best at blind exits | Lowest, dirtiest, first to be hit |
| F, behind glass | No weather, no holes, dry and clean: ideal to try things | Tinted glass and reflections at night; sees no curb |
| Mirrors | Best single place: high, out from the body, clean | Wires go through the door; view changes with the door open or the mirror folded |

**Why not eight?** J adds two points for three more cameras. Beyond five they pay off as a second opinion, not as coverage. So: G first, then H if its pictures
show that fisheyes are too soft behind the car at night.

### Where exactly (arrangement G and H)

| Camera | Place | Lens | Looks |
|---|---|---|---|
| Nose | Grille, 0.65 m high, 30 cm left of the middle. **The radar is in the middle behind the grille** ([AEB.md](AEB.md)); up to 45 cm to the side costs no coverage | 190° fisheye | Forward, 20° down |
| Tail | Above the plate, beside the factory camera, 0.9 m high | 190° fisheye | Back, 25° down |
| Mirrors | Underside of the housing, as far out as possible | 190° fisheye | Outward, 45° down |
| Rear glass | Inside, top center, lens against the glass in a black cup | 60° | Back, 3° down |
| Fenders (H) | Behind the front wheel, at the height of the crease | 60° | Back along the car, 18° outward |

Places in the program are estimates from the outside dimensions. Measuring the real car comes before the first print.

## How it works

```mermaid
flowchart LR
  subgraph Outside
    N[Nose fisheye] & T[Tail fisheye] & ML[Left mirror] & MR[Right mirror]
  end
  RG[Rear glass 60°] -->|coax, then USB 3| BOX
  N & T & ML & MR -->|GMSL2: one coax each,<br/>picture and power| BOX[Camera computer under the<br/>passenger seat: Orin NX 16 GB]
  BOX --> SSD[(2 TB disk)]
  BOX <-->|Ethernet: objects, health, time,<br/>a small picture on request| C3X[comma 3X]
  C3X -->|as today, through panda| CAR[Car]
  RADAR[Car's blind spot radar] --> C3X
  PWR[Fused 12 V, ignition,<br/>24 V converter or WPS-1] --> BOX
  SSD -->|at home, over Wi-Fi| PC[Desktop archive]
```

**Computer.** Seeed's reComputer Robotics J4012 with GMSL extension: four GMSL2 inputs (MAX96712), Orin NX 16 GB, JetPack 6.2, and an overlay for exactly this
Sensing camera. It takes 19 to 54 V, so it needs a converter in a 12 V car. -20 to 60 °C at 25 W: a car in the summer sun can be hotter, so it goes low, in the
shade, with a temperature limit. The Orin Nano is cheaper but has no video encoder.

**Cameras.** Sensing SG3S-ISX031C, 1920 x 1536, HDR, 190°, IP67, 25 x 25 x 19 mm. It makes a finished picture itself, so there is no image tuning to do. For the
rear glass a Leopard USB 3 kit with the same Sony sensor: no input on the box used up, and no waterproofing needed.

**Amounts.** Five cameras at 30 pictures a second are 442 million pixels a second; the encoder is rated for 15 times 1080p30, 933 million. At 6 Mbit/s each
that is 13.5 GB an hour, so 2 TB hold about 140 hours. The 3X records about 14 GB an hour today: the archive would fill twice as fast, so only drives that are
kept, and moments around an event, should go there at full size. Raw video from the four fisheyes is 5.7 Gbit/s, too much for USB or Ethernet. That is
why the detector sits at the cameras.

**Power.** About 45 W while driving, 70 W at most (estimate), from its own fused wire, never from the 3X or its harness. Nothing runs when the car is off:
45 W would empty half the battery in about 8 hours. [Our own board](cameras/BOARD.md) comes later, for a clean shutdown, a battery guard and exact timing.

**Time.** The four fisheyes take their pictures together (frame sync, off by default in Seeed's driver, a setting turns it on). Box and 3X compare clocks over the
network, and each message says when its picture was taken. The USB camera runs free: up to 33 ms apart, known but not corrected.

### Software

| Where | What |
|---|---|
| Box: `camd` | Takes the pictures, checks each lens (dirty, dark, frozen, covered), records in one-minute files like the 3X |
| Box: `surroundd` | Finds cars, trucks, motorcycles, bicycles and people in each picture, puts them on the road by the calibration, follows them, and makes one list |
| 3X: `whiskers/surround.py` | Checks age, clock, calibration and health, and publishes `whiskersSurround`. No message, no effect |
| 3X: lane change | `lane_change.py` asks one thing more in `_waiting_for`; also counts for a nudged one through the same blind spot check |
| 3X: screen | Side view on the turn signal instead of today's cabin camera trick, rear view, and the car from above when slow |
| Cloud and archive | The new cameras join "all cameras at once" and the share formats |

The message, about 20 times a second: time of the picture, health of each camera, for each side `clear`, `occupied` or `unknown`, and for each object its kind,
place, speed, size and certainty.

**Rules**

1. **Unknown is not clear.** Dirty lens, old message, dark picture, open door, folded mirror: that side is unknown and says so on the screen.
2. **Only toward caution.** The cameras can hold back or stop a lane change. The car's radar keeps its say. Whether cameras alone may ever allow one is
   Bryan's decision after his own drives, and not part of this plan.
3. **No braking or steering from these cameras** in this plan, and nothing in panda changes.
4. **Box gone means today's WhiskersPilot**, tested by pulling the cable in the simulator and on the bench.
5. Each use has its own switch: recording, side view, view from above, lane change check. Pictures on, the lane change check off until it has passed.
6. Video only, no sound outside: New Hampshire wants everybody's consent for recording talk. Nothing goes to comma's servers.

**Models.** Start with a ready detector whose license allows it (RT-DETR is Apache 2.0; Ultralytics' YOLO is AGPL) and plain geometry. **No ready surround network
will just work**: those trained on one arrangement lose most of their accuracy on another (one 6-camera model fell to 1.8 mAP on a different lens in UniDrive's
test), and nuScenes may not be used commercially. Our own drives become the training data: the 3X, the radar and the car seen a second later in another camera
label them by themselves. Feeding these pictures into comma's driving model is a far-out goal: it takes two road pictures, and adding more means training it anew.

## Parts and cost

Everything with part number, seller, price range, source and whether the price was listed, quoted or guessed: [parts.csv](cameras/parts.csv).

| Step | Low | Expected | High |
|---|---|---|---|
| 1. Rear glass camera, USB 3 kit | $599 | $614 | $700 |
| 2. Computer, four fisheyes, install | $4,269 | $5,177 | $8,039 |
| **Arrangement G, steps 1 and 2** | **$4,868** | **$5,791** | **$8,739** |
| 3. Fenders (arrangement H) | $1,228 | $1,278 | $1,540 |
| Board WPS-1, two working ones | $262 | $430 | $987 |
| **Everything** | **$6,358** | **$7,499** | **$11,266** |

The big lines: computer $1,639, four fisheyes $1,836, rear glass kit $589, disk $380, donor mirrors $300, shop help $300. Low means Bryan does all the work.
Prices are from late December 2026; Nvidia raised its modules by up to 101% in July, and disks are rising too. Shipping and duties are an estimate.

| Checked and not chosen | Why |
|---|---|
| Leopard's 8-camera board for the Orin NX ($499) with Leopard's cameras ($399 to $479) | Its camera page marks Orin NX as *not* compatible, and the standard lens isn't glued, so not waterproof |
| **Leopard's "ONX Waterproof AI Box"**: Orin NX, 8 cameras, IP67, 9 to 36 V, CAN | **The best fit on paper**, to be shown at CES from January 6. No price yet: ask before buying step 2 |
| D3 8-camera carrier | $1,999 to $3,199, and cameras at $499 to $549 with 6 to 8 weeks |
| AGX Orin with 8 inputs | Developer kit $3,499; more than this needs |
| RK3588 board with analog car cameras | Much cheaper cameras, but softer pictures, no frame sync I could confirm, and no price or driver I could verify |
| Finished "360°" parking kits | A picture on a screen, no data for WhiskersPilot |

## The cheap way

Added 2026-12-30, after Bryan asked why the kits cost so much and said jank is fine.

**On hold: nothing gets ordered until Bryan explicitly says so (2026-12-30). What follows is a plan on paper.**

**The first purchase would be one $31 webcam from Walmart and a $16 cable, about $57 with a home-made mount, tested on a PC at home. Then a Jetson Orin Nano Super as the car's
camera computer.** Everything, five cameras included, comes to about $1,131. No laptop in the car (Bryan, 2026-12-30). The $589 kit is no longer the first purchase:
it is only worth buying if the cheap camera fails at night and the reason is the camera. How to test: [CAMERAS-C1-TEST.md](CAMERAS-C1-TEST.md).

Prices were checked in the shops on 2026-12-30. The Arducam camera first meant for this was on backorder ($71.55), its version with an adjustable lens was estimated for
February 24 without returns, and the maker of a similar one asks $50 for shipping. The webcam has more pixels and sees more of the next lane.

### Why the other plan costs $5,800

Nothing in it is made for Hyundais. The money goes to three things:

- **Car-grade cameras, $459 each.** They are sealed, handle sun and headlights in one picture, take all pictures at the same moment, and send video over a thin
  5 m cable with a locking plug (GMSL2). The $589 kit is one of those plus a converter to USB.
- **A computer with inputs for that cable, $1,639.** The 3X has no free camera input, so the cameras need a computer of their own. Nvidia doubled some prices in July.
- **The rest, about $1,700:** disk $380, spare mirrors $300, shop help $300, then cables, power and small parts.

A webcam sensor sees well enough to learn from. What the extra money buys is weatherproofing, exact timing and plugs that stay in.

### The plan

Each row includes the ones above it. Prices: [parts-cheap.csv](cameras/parts-cheap.csv).

| Step | What | Low | Expected | High |
|---|---|---|---|---|
| **C1** | One webcam, tested on a PC at home | $52 | $57 | $146 |
| **C2** | The Jetson in the car, with that webcam behind the rear glass | $550 | $602 | $916 |
| **C3** | Two more webcams behind the rear side windows | $654 | $716 | $1,208 |
| **C4** | Outside: four fisheyes at the nose, the tail and under the mirrors, in printed boxes | $893 | $1,131 | $1,860 |

0. **Free:** film through the rear glass with a phone on one day drive and one night drive, and run the detector on it. It shows what tint, defroster
   lines and headlights do.
1. **C1, at home.** Shows the real width of the picture, its delay, whether it runs for hours, and what headlights do to it at night. It can't show glass, tint and motion.
2. **C2, in the car.** The Jetson runs on the bench first, from the supply in its box. Then the real test: passes if it finds cars coming up in the next lane at
   80 m by day and 60 m at night, as in step 1 below.
3. **C3.** Only after C2 passes. No hole and no water, and it covers most of the blind spot.
4. **C4.** The mirror fisheyes take over from the side window webcams, which become spares. Boxes with a clear window, a gasket and a drying bag, on outdoor tape. Nothing is cut. Test each box under a garden hose first, then a car wash.

### What you lose

| | Next lane beside and behind | Seen by two cameras | Road within 2 m | Car behind is 25 pixels wide at | Score |
|---|---|---|---|---|---|
| C1 | 48% | 0% | 0% | 115 m | 34 |
| C3 | 87% | 27% | 21% | 115 m | 55 |
| C4 | 95% | 58% | 86% | 115 m | 78 |
| A, as first described | 99% | 63% | 47% | 60 m | 68 |
| **G, $5,791** | 100% | 77% | 100% | 120 m | 98 |

C2 sees the same as C1. This is the same geometry program as above. It knows nothing about glare, dirt or noise. Sellers give only one angle; it is
taken as the diagonal. If the webcam's 85 degrees are its width, a car behind is 25 pixels wide at 100 m instead of 115 m.

- **Timing.** USB cameras don't take their pictures together. At 30 pictures a second two can be 33 ms apart, plus a delay in the camera that has to be measured by
  filming a clock. An unnoticed 100 ms is 1.5 m for a car closing at 15 m/s. Stamp every picture on arrival with one clock, and compare that clock with the 3X's.
  Fine for "a car is there", poor for measuring its speed across two cameras.
- **Five on one hub.** Compressed (MJPEG or H.264) it should fit: one user measured about 16 Mbit/s a camera, of about 280 usable. In practice some cameras reserve
  the whole port anyway, and people report two to four 1080p cameras on a hub. How the Jetson's four sockets share is not checked: test two
  on it before buying five.
- **Night.** Unknown, and the biggest doubt: the webcam's sensor isn't named, and headlights behind may wash out the picture or automatic exposure may smear it.
  C1 and C2 are there to find out. If it fails: a low-light camera with a lens of 2.8 to 12 mm ($83 at Walmart, about two weeks).
- **Weather.** The fisheye boards for outside are rated -20 to 70 °C and not sealed at all. A box in the sun or a New Hampshire cold snap can go past either. Expect fog, dirt and salt.
- **Plugs and cables.** USB plugs shake loose, and about 5 m is the limit without an active cable. Glue or tie every plug, and restart a camera that goes quiet by itself.
- **Trust.** Good for recording, a picture on a screen and learning. **None of these steps may hold back or allow a lane change**; the car's own radar stays in charge.
- **Microphones.** These cameras have one. Never record it (New Hampshire needs everyone's consent), or remove it.

**What makes it dependable outdoors:** sealed cameras, locking plugs, a computer that starts and stops with the car, and a check that notices a dead, dirty or moved
camera. C3 and C4 get part of the way. The first of these is what the $459 cameras are for, so they can replace the cheap ones one place at a time.

### Compared with the 3X's own cameras

Added 2026-12-30, after Bryan asked whether the cameras already in the 3X are an option.

**The two road cameras already cover the front and the driving. They cannot see the next lane beside the car, or anything behind it.** The third, the cabin camera, faces
backward and gets glimpses of both through the car's windows. It costs nothing to look at what it has recorded, so do that first. It doesn't replace a camera at the glass.

| 3X camera | Faces | Picture | Job | Use it for something else? |
|---|---|---|---|---|
| Road | Forward | 1928 x 1208, about 40° wide | Driving model, screen, recording | No, driving needs it |
| Wide road | Forward | The same, about 119° wide | Driving model, screen, recording | No. Turned around, the driving model loses its wide view, and it scores less than a webcam |
| Cabin | Back, into the car | The same lens as the wide one | Recorded by default. With driver monitoring off, driving doesn't use it | **Yes, a little** |

All three take 20 pictures a second. The road cameras' high dynamic range sensor beats what I expect of a webcam at night, but it points forward. The cabin camera has infrared
light for the driver's face; it doesn't reach far outside and may reflect in the glass.

**The cabin camera today:** the switch "Side Window on Your Turn Signal" (off by default) already shows its view of the side window. It is no blind spot check.
Seats, heads, pillars and the roof are in the way, and at best a car behind is 25 pixels wide only up to 40 m. A lane change needs 100 m.

| | Option | All around, 30 m | Next lane | By two | Road within 2 m | Behind | Cost | Score |
|---|---|---|---|---|---|---|---|---|
| A1 | 3X, road cameras only | 32% | 0% | 0% | 0% | 0 m | $0 | 6 |
| A2 | 3X with its cabin camera, **best case** | 66% | 62% | 0% | 0% | 40 m | $0 | 29 |
| A3 | 3X, its wide camera moved to the rear glass | 43% | 65% | 0% | 0% | 40 m | not an option | 25 |
| **B, one** | **3X and one USB webcam behind the rear glass** | 53% | 48% | 0% | 0% | 115 m | $57 tested at home, $602 in the car | 34 |
| C, three | 3X and three webcams behind glass | 83% | 87% | 27% | 21% | 115 m | $716 | 55 |
| C, five | 3X and five USB cameras, four outside | 100% | 95% | 58% | 86% | 115 m | $1,131 | 78 |
| D1 | comma four instead of the 3X | 31% | 0% | 0% | 0% | 0 m | $999, or $699 after trading in a comma device | 6 |
| D2 | 3X and a comma four looking back from the rear glass | 63% | 64% | 36% | 0% | 82 m | $999 and a mount | 41 |

Same program and weights as the tables above. "Next lane" is the lane beside and behind, from the front seats to 8 m behind the bumper.
**A2's 29 is a ceiling, not an estimate:** it assumes no roof, no pillars, no seats and nobody in the car. How much is left of it only the recordings can show.

| | Gained | Lost or missing |
|---|---|---|
| A, 3X only | Free, already installed, all pictures on one clock | Nothing dependable beside or behind |
| B, one webcam | Sees a car coming from far behind, almost three times as far as the cabin camera at its best | Half of the next lane, everything right beside the car; needs a computer in the car |
| C, more webcams | Most of the next lane with three; the road beside the car, nose and tail with five | Water, dirt and cable work with five; pictures not taken together |
| D, comma four | A second one is a finished device with good cameras | As a replacement it looks the same three ways as the 3X, so it adds nothing here. As a second one it costs more than three webcams with their computer and scores less, and software to use it from the rear glass doesn't exist |

**Recommendation:**

1. **First, free:** watch the cabin camera's recordings of a few lane changes by day and at night, and count how often a car in the next lane can be seen. If it often can,
   the side window view is worth improving as a picture for the driver.
2. **Then B, when Bryan says to order.** It adds what the 3X lacks most: far behind.
3. **C with three** if B passes in the car, and five only after that. **Not A3, D1 or D2.**

Whatever the choice, the 3X's road cameras stay as they are, and none of these may hold back or allow a lane change.

### Other cheap cameras

| Option | Price | Verdict |
|---|---|---|
| **USB webcam, 1440p** | $31 | **Chosen for behind glass.** Here in a day, returnable, straight into the Jetson |
| USB fisheye boards, 1080p | $61 to $74 | **Chosen for outside (C4).** Weeks to get; the box is ours to make |
| An old phone | free if there is one | For the first look, or as a recorder. Heat, battery and Wi-Fi make it a poor permanent camera |
| Security cameras over Ethernet (Amcrest 5 MP, IP67) | $65 to $80 each, plus a powered switch | Already waterproof, and the cable can be long. But bulky, and their delay isn't stated. Second choice for the tail |
| Backup cameras (AHD 1080p, IP69K) | $25 to $46 each | The cheapest waterproof ones, and small. The catch is getting them into a computer: $158 for each camera with the converter I found |
| Truck recorder with four AHD cameras | $298 | Cheapest way to only *record* all around. No sign that a computer can read it live |
| Better night USB camera (IMX462) | $199 | Only if C1 fails at night |

### The computer

**Jetson Orin Nano Super 8 GB, the first pick of the compute study** (`COMPUTE.md` on the branch `whiskerspilot-compute`). It takes the cameras and can also run
openpilot's big driving model. On 2026-12-30 [SparkFun](https://www.sparkfun.com/nvidia-jetson-orin-nano-developer-kit.html) had it in stock at $399, its 19 V supply
included; Seeed asks $449, one per customer. It was $249 until July and sells out now and then.

- **Under the passenger seat, on fused 12 V, one USB cable to the 3X.** That is the 3X's only free port, so camera results share the cable with the big model, as a network
  over USB. Designed, not tested. Until then results go over Wi-Fi: fine for recording and pictures, not for driving decisions.
- **It can't compress video.** The webcam's own MJPEG is recorded as it comes, estimated at 20 to 45 GB an hour. Hence a 500 GB disk and not a memory card.
- **Its sockets may share one USB 2 bus.** Not checked: test two cameras, then buy more.
- **No camera goes into the 3X.** Its system has no webcam driver and little room left. It gets results only.
- **comma's Chestnut dock doesn't replace it:** it takes no cameras and uses the same port.
- **Fallback if only cameras are wanted:** an N150 mini PC, about $349, which does compress video but can't run the big model.

## Steps

With the $5,800 parts. The cheap way's C1 comes before step 1 and may replace it.

| | Do | Passes if | Stop or change if |
|---|---|---|---|
| 0, free | Score arrangements (done). Measure the car with a tape, put the real places in the program. Run the detector on the 3X's recorded wide camera, day and night | G still leads; cars found at 25 pixels | 25 pixels is too few: longer rear lens |
| 1, $614 | Rear glass camera on the car's computer, ordinary drives with day, night and rain | A car coming up in the next lane is found at 80 m by day and 60 m at night, in 95 of 100 cases; no false one in an hour | Glass or tint spoils the night: move it outside |
| 2a, bench | Box, one fisheye, then four. Network to the 3X on the desk | A day without a lost picture; under 150 ms from light to message; 3X drives the simulator the same with the cable pulled | 3X's port doesn't feed the adapter: powered hub |
| 2b, car | Nose and tail first, then donor mirrors. Record only | A month without water, rattle or a false low battery | |
| 2c, car | Side view and rear view on the screen, then the view from above | Bryan likes it | |
| 2d, car | Lane change check, first silent: only written down | 500 lane changes compared with the car's radar: no car missed that the radar saw, fewer than 1 in 100 held back for nothing | Stays silent |
| 3, $1,278 | Fenders | Step 2 shows they are needed | |
| 4 | Board WPS-1 | Its bench list | The bought converter is good enough |
| 5 | Own surround model on own drives | Better than step 2's on drives it never saw | |

Full potential, step by step: 1 sees what is coming from behind. 2 records everything, shows it, and makes lane changes more careful than the car's radar alone.
3 has a second opinion on both sides. 5 understands the scene as a whole, which is what gaps, merges and narrow streets need.

**Mounting.** Nothing original is cut: donor mirrors ($103 to $195 each on eBay) get the hole, the car's own go on the shelf. The door is the hard part, through
the rubber boot at the hinge with the window and lock wires. Nose cable through the firewall grommet, tail cable through the trunk hinge boot. Keep all of
it away from the side airbags and their wires. With the box under the passenger seat every run should fit the 5 m cable: measure first.

**Calibration.** Each lens once with a printed board. Then four boards on the driveway around the car for the places. Then a check on every drive against lane lines
and the 3X's own motion; a camera that has moved by more than a degree reports itself.

## Risks

1. **Trusting a picture that is wrong.** Dirt, sun, darkness. Hence rule 1, rule 2 and the silent step.
2. **Mirror wiring** through the door: the most work, and the likeliest place for water and broken wires. Fenders are the way out: wide fender
   cameras instead of the mirrors score 93, with the next lane still covered, but only 85% of the road beside the car.
3. **Heat** under the seat in summer: 60 °C is the box's limit at 25 W.
4. **Radar.** Nothing in front of it, and nothing on its wires. The front bumper work for AEB and the nose camera should be one job.
5. **Vibration and plugs.** GMSL plugs lock, USB plugs don't: the rear camera's gets a clamp.
6. **Prices and stock** move weekly. Ask about CES first.
7. **Insurance and inspection.** Mirrors must stay working mirrors: US rules require them. New Hampshire's inspection of added cameras: not checked.

## Not known yet

- Which 3X socket the free USB controller is on, and whether it powers an adapter.
- The real places on the car, the room under the seat, and whether the rear glass is tinted enough to matter.
- Real power draw: Leopard's camera is given as 97 mA at 12 V, Sensing's isn't given at all, and the box has no figure for the whole.
- Whether the mini-FAKRA cable comes with the box, and how Seeed's driver behaves with frame sync and four cameras in the cold.
- The detector's range in the dark. Only step 1 answers that.

## Sources

Seen on 2026-12-30 (UTC). Shop prices change.

- Box: [data sheet with price](https://files.seeedstudio.com/Bazaar/product_pdf/100026552.pdf), [Seeed wiki, four cameras and overlays](https://wiki.seeedstudio.com/recomputer_jetson_robotics_j401_getting_started/).
  One search result gave 9 to 19 V for a similarly named older board; the 19 to 54 V is from this product's own data sheet.
- Fisheye: [Seeed](https://www.seeedstudio.com/SG3S-ISX031C-GMSL2F-p-6245.html), [data sheet](https://files.seeedstudio.com/Bazaar/product_pdf/101090101.pdf)
- Leopard: [camera data sheet](https://leopardimaging.com/wp-content/uploads/pdf/LI-VENUS-ISX031-GMSL2-xxxH_Datasheet.pdf),
  [compatibility table and prices](https://leopardimaging.com/product/automotive-cameras/cameras-by-interface/adi-gmsl2-cameras/li-venus-isx031-gmsl2/li-venus-isx031-gmsl2-195h/),
  [8-camera board](https://leopardimaging.com/product/accessories/adapters-carrier-boards/for-nvidia-jetson/li-onx-cb-gmsl2-8cam/), [CES 2027](https://leopardimaging.com/ces-2027/)
- D3: [camera](https://www.d3embedded.com/product/isx031-smart-camera-wide-fov-gmsl2-sealed/), [carrier](https://www.d3embedded.com/product/designcore-nvidia-jetson-orin-nx-8-camera-gmsl2-carrier-board/)
- Nvidia: [price rise](https://videocardz.com/newz/nvidia-raises-jetson-prices-by-up-to-101-agx-thor-now-costs-5499), [no encoder in the Orin Nano](https://docs.nvidia.com/jetson/archives/r36.5/DeveloperGuide/SD/Multimedia/SoftwareEncodeInOrinNano.html),
  [encoder of the Orin NX](https://www.nvidia.com/en-us/autonomous-machines/embedded-systems/jetson-orin/)
- Sonata: [size](https://www.hyundaiusa.com/sonata/specifications.aspx), [control unit](https://www.hyundaipartsdeal.com/genuine/hyundai-unit-assy-surround-view-monito~99960-l0100.html),
  [grille camera](https://www.hyundaipartsdeal.com/genuine/hyundai-unit-assy-fr-view-camera~99250-l1000.html), [mirror with camera](https://hyundai.oempartsonline.com/oem-parts/hyundai-mirror-assembly-87620l0030)
- Tesla's places: [Not a Tesla App](https://www.notateslaapp.com/news/1452/tesla-guide-number-of-cameras-their-locations-uses-and-how-to-view-them)
- Models on other arrangements: [UniDrive](https://arxiv.org/html/2410.13864v1), [cross-rig benchmark](https://arxiv.org/abs/2606.27554) (figures read through a summary, not checked in the tables)
- Law: [FMVSS 111](https://www.govinfo.gov/content/pkg/FR-2014-04-07/html/2014-07469.htm), [NH RSA 570-A:2](https://gc.nh.gov/rsa/html/LVIII/570-A/570-A-2.htm)
- The cheap way, opened in the shop: [webcam](https://www.walmart.com/ip/957953734), [cable](https://www.walmart.com/ip/40500580),
  [low-light camera with adjustable lens](https://www.walmart.com/ip/19153514390),
  [Arducam with adjustable lens](https://www.robotshop.com/products/arducam-2mp-imx291-1080p-wdr-low-light-usb-camera-with-28-12mm-varifocal-lens-windows-linux-mac-android). Others: [Arducam at RobotShop](https://www.robotshop.com/products/arducam-2mp-imx291-1080p-fisheye-low-light-usb-camera-with-microphone-h264-uvc) (page read);
  Arducam's own shop prices, [Amcrest](https://amcrest.com/ip-cameras/poe-cameras/weather-resistant/ip67-weatherproof.html), [backup camera](https://www.ebay.com/itm/407327410524),
  [AHD to USB](https://www.newegg.com/p/2VR-00K1-00003), [truck recorder](https://www.ebay.com/itm/366689463700), [IMX462](https://www.robotshop.com/products/arducam-2mp-sony-starvis-imx462-ultra-low-light-manual-focus-usb-30-camera-module-w-encolsure)
  and [mini PCs](https://minipc.sh/processors/intel-n150) from search results, not opened: look again before buying.
  USB limits: [OpenPnP](https://github.com/openpnp/openpnp/wiki/USB-Camera-Troubleshooting-FAQ), Nvidia's forum ([1](https://forums.developer.nvidia.com/t/jetson-orin-nx-8gb-multiple-usb-cameras/263444), [2](https://forums.developer.nvidia.com/t/running-multiple-usb-cam-on-nano-error-failed-to-allocate-required-memory/115830)), also from search results.
  Detector speed: [DigiKey](https://www.digikey.com/en/maker/tutorials/2025/yolo11-speed-boosted-by-7x-with-openvino-on-lattepanda-mu)
- comma four: [price, trade-in and cameras](https://comma.ai/shop/comma-four). It gives no angles; those, and the 3X's, are from the focal lengths in
  `openpilot/common/transformations/camera.py`, which itself doubts the wide one. Directions are from `openpilot/system/camerad/cameras/hw.h`.
- Board quotes and assembly fees: see [BOARD.md](cameras/BOARD.md)

For the next hardware project: [HARDWARE-METHOD.md](HARDWARE-METHOD.md).
