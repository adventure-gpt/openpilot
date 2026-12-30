# More computing power in the car

Research of 2026-12-30. **Nothing has been bought, installed or changed on the 3X.** What was measured, read or only estimated is marked as such.

## The answer

**One small computer under the passenger seat, a Jetson, on one USB cable to the 3X, with the 3X still doing the driving.** Before buying, a free test on recorded drives.

How this fits with the cameras, the 2 TB disk, the radar box and steering, in any order: [HARDWARE-ARCHITECTURE.md](HARDWARE-ARCHITECTURE.md).

Changed the same day: Bryan ruled out the laptop as the computer in the car (passed on by the cameras session), so the Jetson is the first one there.

| | Do | Cost | What it gives |
|---|---|---|---|
| **1. Cheapest useful step** | Run comma's big models over our recorded drives at home, next to today's model | **$0** | Tells whether the big model would do better at our stops, bends and turns before anything is bought |
| **2. Recommended** | Jetson Orin Nano Super 8 GB, first parked on a cable, then on test drives | **about $455** ($440 to $590) with Bryan's own 2 TB disk | Big model, sign camera beside it, and USB ports for the new cameras |
| **3. With it** | One to five USB cameras on the same box ([CAMERAS.md](https://github.com/adventure-gpt/openpilot/blob/whiskerspilot-cameras/docs/whiskerspilot/CAMERAS.md), the cheap way) | about $60 a camera, plus mounts and cables | Blind spots, rear view, recording |

This isn't an invention: [JetLink](https://github.com/zoompilot/jetlink) (open source, MIT) already runs big models this way, names the comma 3X as supported, and
StarPilot has it built in. It is young (September 2026) and calls itself experimental. **WhiskersPilot doesn't have it yet**: adding it is the work of step 2.

**Don't start with comma's own GPU box, Chestnut ($899).** It is the least software work, but it takes the 3X's only free USB port and can't take cameras.

## What more computing would buy

| Use | Worth it? | Why |
|---|---|---|
| **Sign camera while navigating** | **Yes, a real problem today** | With a route the model takes 46 ms of every 50 on the 3X, so the sign camera has to pause. With the driving model elsewhere, that room should come free (expected, not measured) |
| **Bigger driving model** | **Probably, not proven** | 766 MB against 70 MB on the 3X. comma puts most of its work into this class. But bigger isn't better at everything, see below |
| **Big model that follows the route** | **Promising** | comma published one as ONNX (815 MB). It takes the same map and instruction inputs as our route model. An experiment of theirs from October, not a release |
| **New cameras** | **Yes, impossible without it** | The 3X has no free camera input, no USB camera driver, no room on its disk and no time on its processor |
| Recording more, and Dream Drive | Later | The box has its own disk. Replays at home stay faster on the desktop and laptop, with no battery to drain |
| Talking assistant offline | Not a reason to buy | A small one fits in 8 GB, but not beside the driving model. The phone does it better |

**How much better is the big model?** Mixed, by comma's own simulator tests of openpilot 1.0, which I have only second-hand: highway tests passed 78% against 73% for
the small one, but turns 51% against 54%. The newer big model, Impala, isn't in those numbers. It would also undo tuning: our braking and stopping were
tuned on the small model. So first the recorded drives, then the road.

**Measured on our laptop** (RTX 4070 Laptop, plugged in, 20 pictures a second for 20 seconds, ONNX Runtime with CUDA). Model only, without cable and 3X:

| Model | Usual | Slowest 1 in 100 | Slowest | Over 50 ms |
|---|---|---|---|---|
| comma's big model, September | 22 ms | 27 ms | 31 ms | 0 of 400 |
| comma's big model with route inputs | 26 ms | 33 ms | 42 ms | 0 of 400 |

It fits, even without the faster engine JetLink uses (TensorRT). JetLink's own measurement on the Jetson: 16 ms in the model, 25 ms with cable and a comma four,
14 W. Nobody has published numbers for a 3X that I found. The laptop on battery wasn't tested, nor either machine in heat.

## What the 3X allows

Read over SSH on 2026-12-30, car parked, nothing changed:

| Fact | What follows |
|---|---|
| Its USB-C controller is free, SuperSpeed (5 Gbit/s), and can be host or device | **One** port for everything: GPU box, or computer, or network adapter |
| Its kernel has the parts for acting as a USB device and for network over USB | JetLink's cable link should work, and camera results can share the cable. The two together are untested on a 3X |
| No USB camera driver (UVC) | Cameras go on the box, never on the 3X |
| Disk 90% full, 9 GB free; 1.8 of 3.6 GB memory available | Models and recordings live on the box |
| The big model isn't on it, only placeholders | Chestnut wouldn't work today by just plugging it in |

The other USB-C socket is the harness (power and CAN). **Never plug a computer in there.**

Wi-Fi is fine for showing pictures and copying files, not for driving: too uneven for a 50 ms deadline. CAN is far too slow for pictures and has no reason to be used:
**the box gets no wire to the car's CAN**.

## Options, ranked

The order is my judgment for this car: use for driving, cameras, effort, price, and whether it copes with a car's power.

| | Option | Cost, all in | Big model | Cameras | For | Against |
|---|---|---|---|---|---|---|
| **1** | **Jetson Orin Nano Super 8 GB** | **$440 to $590** with our own disk | Yes, 25 ms | Yes, USB | Runs from 12 V, sleeps at 0.3 W, the 3X wakes it; 14 to 20 W; JetLink's main target | Stock is spotty; no video encoder; 8 GB is the ceiling |
| - | The laptop we have | about $15 | Yes, 22 ms in the model | Yes, USB | Works as proof on the desk | **Ruled out for the car by Bryan** |
| 3 | Used laptop with RTX 3060 | $300 to $650 | Should, not timed | Yes, USB, and a video encoder | Battery is its own backup, 6 GB of video memory | Old battery in a hot car; waking and sleeping by itself is fiddly |
| 4 | Chestnut, own graphics card | about $740 | Yes | **No** | Most powerful; the code is already in our fork | RX 9060 is $429 now; 100 W; takes the only port |
| 5 | Chestnut, ready to drive | $899 | Yes | **No** | comma's own, 30 days to return it | As above. comma names only the comma four; StarPilot says the 3X works |
| 6 | N150 mini PC | $190 to $350 | No | Yes, and it encodes video | Cheapest if only cameras are wanted | Dead end for driving models |
| 7 | Raspberry Pi 5 with Hailo-8 | $320 to $400 | No | Yes | 26 TOPS for small detectors | Costs nearly as much as the Jetson now; big models don't run on it with JetLink |
| 8 | Orin NX 16 GB with camera inputs | $1,639 and up | Yes | Yes, the good kind | The full version in CAMERAS.md | Three times the price |
| 9 | Mini PC with a graphics card | $800 and up | Yes | Yes | Most room to grow | 150 W and more, big, mostly needs mains power |
| 10 | iPhone 15 Pro or newer | $0 with a cable | Yes, experimental | No | JetLink has an app | Must stay open and unlocked; charging through the 3X can make it restart |
| - | comma four | $999 | No | No | | Not more computing, just another device |
| - | Computing in the cloud | | | | | Dead spots and delay: never for driving |

### Shopping list for the Jetson

| Part | Low | Expected | High | Basis |
|---|---|---|---|---|
| Orin Nano Super developer kit, with fan and mains supply | $399 | $399 | $449 | Listed 2026-12-30: SparkFun (in stock, reported by the cameras session; nothing ships before January 5), Seeed |
| NVMe disk | $0 | $0 | $0 | Bryan's own 2 TB, if it is a spare one with chips on one side only. Otherwise $45 for 256 GB, about $90 for 500 GB |
| USB 3 cable, A to C, 3 m | $12 | $18 | $35 | Estimate |
| 12 V lead, 5.5/2.5 mm plug, center positive, 25 W or more | $10 | $13 | $25 | Estimate |
| Fuse tap, wire, mount, strips | $17 | $25 | $80 | Estimate |
| **Total** | **$438** | **$455** | **$589** | |

It was $249 until July 2026. NVIDIA's own shop was reported sold out, so check stock again before ordering.

## How it fits together

```mermaid
flowchart LR
  CAMS[USB cameras, later] --> BOX[Jetson under the seat<br/>big model, sign camera,<br/>camera detector, disk]
  C3X[comma 3X<br/>its cameras, small model,<br/>control, screen] -->|two small pictures, map| BOX
  BOX -->|path, signs, what is beside us| C3X
  C3X -->|as today, through panda| CAR[Car]
  PWR[12 V, fused] --> BOX
```

The two arrows between the box and the 3X are one USB 3 cable.

1. **The 3X stays in charge.** Control, panda and its limits don't change. The box only answers questions.
2. **The small model stays on the 3X.** When an answer is late, the last one is used again for that picture. After five in a row, or 0.2 s of silence, the small model
   takes over. That is JetLink's rule, with a take-control warning. It isn't seamless: the small model starts with an empty memory.
3. **Never switch models while steering.** Only while openpilot is off, as WhiskersPilot already does with its route model.
4. **Order on the box:** driving model first, then signs, then cameras. Whatever doesn't fit into the 50 ms waits.
5. **Cameras may only add caution**, as in CAMERAS.md: an old or missing message means unknown, never clear.
6. **Cable out means today's WhiskersPilot.** Tested in the simulator, then parked, then driven.
7. Own setting, off until it has passed. Models are copied to the box by us, so nothing needs comma's servers.

**What the software takes**

| Part | State |
|---|---|
| Link, server, installer, sleep and wake | Exists in JetLink |
| JetLink in WhiskersPilot: process, model switch, alerts, setting on the 3X's screen | To do. JetLink has a guide for forks; our modeld differs by the route model and the sign camera |
| Stop the 3X drawing power from the cable | Exists in JetLink, must be taken along: a 3X was reported to brown out without it |
| Map and instruction inputs for the big route model | To do. JetLink sends neither; CarrotPilot has done it for a Jetson |
| Sign camera on the box | JetLink's part for a fork's own small models is proposed, not merged (pull requests 27 and 28) |
| Camera detector and its results on the same cable | To do, with the cameras |

## Power, heat and room

- **Socket.** The front outlet has a 20 A fuse by a fuse guide, about 240 W: plenty for a Jetson (25 W), enough for Chestnut (100 W). Read the fuse in the car.
- **Remote start.** A Sonata owner reported to comma that the outlet stays off after remote start, so the GPU never loaded. A Jetson on that outlet would start late in
  the same way. The small model drives until then. An always-on fused wire avoids it.
- **Engine start** pulls the voltage down; comma has an open bug where Chestnut fails on it. A Jetson that restarts comes back in 45 to 100 s, or 27 s once set up as JetLink says.
- **Parked.** 0.3 W asleep is about 7 Wh a day, against roughly 700 Wh in the battery: a week is nothing. A laptop or Chestnut must be switched with the ignition.
- **Heat and cold.** NVIDIA rates the kit for **0 to 35 °C only**. A winter night here and a car in the sun are both outside that, so it needs a test in January and limits at both ends.
  Under the seat, on its side, fan free, never on the dash or in the sun. JetLink hasn't tested long hot use. A temperature limit that hands back
  to the small model is part of the work.
- **Room.** The kit is about 10 x 8 x 4 cm with fan (estimate). Fix it with a bracket: a loose box is a projectile. Keep off the side airbag wires under the seat.

## A board of our own?

| Idea | Verdict |
|---|---|
| Own carrier board for the Jetson | **No.** The bare module costs $459, more than the whole kit with its board. Antmicro's open design (KiCad) exists if size ever matters |
| Own GPU dock | **No.** Chestnut's bare board is $249 with working firmware |
| Soldering into the 3X | **No.** All camera inputs are taken, and a broken 3X ends everything |
| **Power board: clean shutdown, battery guard, engine start** | **Maybe, later.** Already designed as [WPS-1 in the camera plan](https://github.com/adventure-gpt/openpilot/blob/whiskerspilot-cameras/docs/whiskerspilot/cameras/BOARD.md), $262 to $987 for two. It gives 24 V, and the Jetson kit takes 20 V at most, so it needs a 19 V setting. A bought M4-ATX does most of it for about $100 |

With a Jetson that sleeps by itself, first find out whether power is a problem at all.

## Steps

| | Do | Passes if | Stop if |
|---|---|---|---|
| 1, free | At home: newest big model and the big route model over our recorded drives, next to today's model: stops, bends, turns, cars ahead | Better in the places Bryan complained about, no new faults | It isn't: then only signs and cameras justify a box |
| 2a, about $455 | JetLink into WhiskersPilot on its own branch. Jetson and 3X on a cable, parked | An hour without a late picture; cable pulled ten times, small model back each time; 3X doesn't restart | The 3X's port or power doesn't hold: Chestnut wouldn't do better |
| 2b | Test drives | No loss of the link in five drives, and Bryan likes the driving | Keep the box for signs and cameras |
| 2c | The sign camera on it | Same as 2a, plus a cold morning, a remote start and a week parked | Heat or power fails: power board |
| 3 | Cameras on the Jetson: one, then more | CAMERAS.md | USB can't carry five: a USB card in its M.2 slot, or fewer |

**If only the cameras count**, the big model can wait: one camera on a PC at home first, then the Jetson in the car.

## Risks

1. **A model that drives differently** is the biggest one, not the hardware. Stopping and following were tuned on the small model.
2. **A handover at a bad moment.** A lost cable in a bend means a warning and a model without memory. It has to be rare enough to forget about.
3. **JetLink is young**, 80 stars and changing daily. Pin a version and own the code we take.
4. **The money comes before the road test.** Without a laptop in the car, only the recorded drives can speak against the big model before the Jetson is bought.
5. **Only one port.** Choosing Chestnut later means the cameras need another way to the 3X.
6. **Prices** of anything with memory rose all year.

## Not known yet

- Whether JetLink holds its timing on our 3X, beside our own processes.
- How much time the 3X really gains when the model runs elsewhere.
- Whether the car's outlet is on when parked, and the fuse in it. A look and a multimeter.
- Whether the Jetson carries five cameras at once. Its four USB-A sockets share one USB 2 link; the USB-C socket has its own.

## Sources

Seen on 2026-12-30. Prices change.

- JetLink: [requirements](https://github.com/zoompilot/jetlink), [Jetson timing and power](https://github.com/zoompilot/jetlink/blob/main/docs/jetson-performance.md),
  [guide for forks](https://github.com/zoompilot/jetlink/blob/main/docs/porting.md), [link and late answers](https://github.com/zoompilot/jetlink/blob/main/docs/link-protocol.md),
  [own small models](https://github.com/zoompilot/jetlink/pull/28), [Windows](https://github.com/zoompilot/jetlink/blob/main/docs/windows-app.md), [phone charging restarts](https://github.com/zoompilot/jetlink/issues/29)
- StarPilot's JetLink guide and its claim that Chestnut works on the 3X: our copy of its repository, `JETLINK.md` and `README.md`. The brownout report: CarrotPilot, `docs/jetlink_usb_power_20261019.md`
- Chestnut: [shop, $249 and $899](https://comma.ai/shop/chestnut), [announcement](https://blog.comma.ai/chestnut/), [how it connects](https://blog.comma.ai/0112release/),
  [Sonata and remote start](https://github.com/commaai/openpilot/issues/38685), [engine start](https://github.com/commaai/openpilot/issues/38947)
- comma's models: [published ONNX files](https://huggingface.co/commaai/openpilot_driving_models), the route one is `96244b1f…/12800`. Test results at second hand:
  [turns](https://commaguide.com/is-comma-chestnut-worth-it/), highway from a search summary; comma's [release post](https://blog.comma.ai/1.0release/) shows them as pictures
- Jetson: [price rise to $399](https://hwbusters.com/news/nvidia-jetson-prices-jump-up-to-101-the-249-orin-nano-super-is-now-399/), [Seeed $449](https://www.seeedstudio.com/NVIDIAr-Jetson-Orintm-Nano-Super-Developer-Kit-Bundle.html),
  [SparkFun $399](https://www.sparkfun.com/nvidia-jetson-orin-nano-developer-kit.html),
  [sockets](https://docs.nvidia.com/jetson/orin-nano-devkit/user-guide/latest/hardware_layout.html), [open carrier board](https://openhardware.antmicro.com/boards/jetson-orin-baseboard)
- Others, all from search summaries: [RX 9060](https://www.tomshardware.com/pc-components/gpus/best-gaming-graphics-card-gpu-deals-nvidia-rtx-amd-intel), [used RTX 3060 laptops](https://www.ebay.com/sch/i.html?_nkw=gaming+laptop+rtx+3060&_sop=12),
  [Hailo board](https://www.sparkfun.com/raspberry-pi-ai-hat-26-tops.html), [Pi 5 price](https://physicalfleet.io/jetson/compare/orin-nano-vs-raspberry-pi-5), [N150](https://www.bestbuy.com/product/geekom-air12-lite-mini-pc-intel-13th-alder-lake-n150-16gb-ddr4-ram-512gb-m-2-nvme-pcie-ssd-windows-11-pro-pre-installed-all-black/J3GW66828J),
  [M4-ATX](https://www.mini-box.com/M4-ATX), [fuses](https://fuse-box.info/?p=49575)
- Our own: `AUDIT-FRAME-BUDGET-FOR-SIGNS.md` in the handoff folder (46 ms), and the timing script, `whiskers-lab\compute\bench_model.py`
