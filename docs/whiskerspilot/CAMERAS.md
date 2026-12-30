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
- **First step: one camera behind the rear glass on a laptop, about $610.** No hole, no wire outside, and it answers the biggest doubt: whether a camera sees a
  fast car early enough at night.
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
| 1. Rear glass camera on a laptop | $599 | $614 | $700 |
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

## Steps

| | Do | Passes if | Stop or change if |
|---|---|---|---|
| 0, free | Score arrangements (done). Measure the car with a tape, put the real places in the program. Run the detector on the 3X's recorded wide camera, day and night | G still leads; cars found at 25 pixels | 25 pixels is too few: longer rear lens |
| 1, $614 | Rear glass camera on the laptop, ordinary drives with day, night and rain | A car coming up in the next lane is found at 80 m by day and 60 m at night, in 95 of 100 cases; no false one in an hour | Glass or tint spoils the night: move it outside |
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
- Board quotes and assembly fees: see [BOARD.md](cameras/BOARD.md)

For the next hardware project: [HARDWARE-METHOD.md](HARDWARE-METHOD.md).
