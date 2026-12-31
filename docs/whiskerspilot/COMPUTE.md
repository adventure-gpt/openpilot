# More computing power in the car

Research of 2026-12-30. **Nothing has been bought, installed or changed on the 3X.** What was measured, read or only estimated is marked as such.

## The answer

**One small computer under the passenger seat, a Jetson, on one USB cable to the 3X, with the 3X still doing the driving.** Before buying, a free test on recorded drives.
After comparing [64 options](COMPUTE-OPTIONS.md) it is still the only one under $800 that runs the big model, takes cameras, takes the 1 TB disk inside and sleeps on 12 V.

**First buy, when you say so: the Jetson, with Bryan's spare 1 TB disk inside.** A $35 USB case would let the disk work on the 3X before that, and is only worth it if the Jetson is far off. Prices by budget are [below](#by-budget).

**Kit first.** the $399 kit is rated from 0 °C, Seeed's boxes with the same chip from -10 or -20 °C for about $825 to $1,055 all in. But the 1 TB disk is rated from 0 °C too, so with it inside a box only gains in summer heat: [kit or box?](COMPUTE-OPTIONS.md#kit-or-box).

How this fits with the cameras, the 1 TB disk, the radar box and steering, in any order: [HARDWARE-ARCHITECTURE.md](HARDWARE-ARCHITECTURE.md).

Changed the same day: Bryan ruled out the laptop as the computer in the car (passed on by the cameras session), so the Jetson is the first one there.

| | Do | Cost | What it gives |
|---|---|---|---|
| **1. Cheapest useful step** | Run comma's big models over our recorded drives at home, next to today's model | **$0** | Tells whether the big model would do better at our stops, bends and turns before anything is bought |
| **2. Recommended** | Jetson Orin Nano Super 8 GB, first parked on a cable, then on test drives | **about $455** ($440 to $590) with Bryan's own 1 TB disk | Big model, sign camera beside it, and USB ports for the new cameras |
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
| Disk always about 90% full on purpose: it holds 66 GB of drives, then deletes the oldest. 1.8 of 3.6 GB memory available | About 4.6 hours of driving at full rate. Models and more recordings live elsewhere |
| It can switch on 5 V for something on that port, has the driver for USB disks and can format one (read, not tried) | A disk there should work until a computer needs the port |
| The big model isn't on it, only placeholders | Chestnut wouldn't work today by just plugging it in |

The other USB-C socket is the harness (power and CAN). **Never plug a computer in there.**

Wi-Fi is fine for showing pictures and copying files, not for driving: too uneven for a 50 ms deadline. CAN is far too slow for pictures and has no reason to be used:
**the box gets no wire to the car's CAN**.

## Options, compared

The short version. Every option with price, size, power, temperature and availability: [COMPUTE-OPTIONS.md](COMPUTE-OPTIONS.md). Three questions decide nearly everything:

1. **Does the big model answer in time?** 50 ms a picture, cable and 3X included. After 46 ms the 3X no longer uses the answer.
2. **Can cameras and the 1 TB disk plug in?**
3. **Does it live in a car,** on 12 V, asleep when parked?

"Measured" is somebody's real run of comma's big model of about 770 MB, "estimate" is mine. Prices are for the device alone, seen 2026-12-30 unless noted. The detector column is one common test
(YOLO11m, pictures a second), collected by one site from makers' own tables: good for comparing, not exact.

### Jetsons

| Option | Price | Big model | Detector | Cameras | 1 TB disk | Power | In the car |
|---|---|---|---|---|---|---|---|
| **Orin Nano Super kit, 8 GB** | **$399**, in stock at SparkFun. Used ones ask more | **25 ms measured**, cable included | 110 | USB; can't compress video | **Yes, inside** | 14 to 20 W, 0.3 W asleep | 12 V, wakes by itself. **Rated 0 to 35 °C only** |
| Same chip in a box (Seeed Super, Seeed Industrial, Advantech) | $616 to $999 | As above if it can run at the Super speed (not checked) | 31 to 110 | USB, network | Yes, 80 mm in Seeed's | About the same | **Best body:** Super -10 to 60 °C with fan, Industrial -20 to 60 °C without |
| Bare module on another board | $459 and $129 | As above | 110 | Depends on the board | Yes | Same | More money for the same thing |
| Orin NX 16 GB (Seeed J4012) | $1,503 | About the same: same memory speed, and the detector is no faster | 103 | USB, and it compresses video; car cameras with the right board | Yes | Up to 40 W | Good. You pay for video and memory, not for speed |
| AGX Orin 64 GB | $3,499; an old model used perhaps $700 to $1,050 (one doubtful source) | About half the time (estimate) | 213 | Many | Yes | 15 to 60 W | Big and dear |
| AGX Thor | $5,499 | JetLink doesn't list it | 455 | Many | Yes | More than 60 W | Pointless here |

### Phones and Apple

| Option | Price | Big model | Cameras and disk | In the car |
|---|---|---|---|---|
| iPhone 18 Pro | $0 if it is your phone | **14 ms measured** (in the phone) | No | The app must stay open. Charging it through the 3X can restart the 3X. Your phone is then busy |
| Android with Snapdragon 8 Gen 3 | Galaxy S24 Ultra about $390 used, old listing | 33 ms measured | No | Needs a hub with its own power; heat unknown |
| MacBook Air M1, used | $380 to $430 | 25 to 30 ms measured on an M1 iPad and an M1 Pro, not on this one | USB cameras, disk only outside | Own battery, no fan. Still a laptop in the car |
| Mac mini | $779 to $899 new, $435 used M1 | Newest not measured | USB, disk outside | Needs mains power, so an inverter. No |

### PCs

| Option | Price | Big model | Cameras and disk | In the car |
|---|---|---|---|---|
| Intel N150 or N305 mini PC | $285 to $360 | **No** | Yes, and it compresses video | Cheap and cool. Only cameras and storage |
| AMD mini PC with strong built-in graphics (HX 370) | $870 to $1,560 | **No** (estimate): even Intel's Arc B580, a full graphics card, takes **39 ms measured** | Yes | Dearer than a Jetson and slower |
| Mini PC with RTX 4060 | $1,000 refurbished | About 25 ms (estimate; 22 ms in the model on our RTX 4070 laptop) | Yes, all | 100 W and more, fans, needs a strong converter |
| Used laptop, RTX 3060 | about $700 | About 30 ms (estimate) | Yes, all | Own battery. Waking and heat are fiddly. **You ruled out a laptop in the car** |
| Used laptop, RTX A2000 or 3050 | $355 to $720 | Not known; some have only 4 GB for graphics | Yes, all | As above |

### Graphics card on the 3X's own USB port

| Option | Price | Big model | Cameras and disk | In the car |
|---|---|---|---|---|
| Chestnut, ready to drive | $899 | **Yes, with lots of room:** an owner saw the slightly larger card 3 to 9% busy at 25 to 30 W | **No**, and the port is gone | comma's own. comma names only the comma four |
| Chestnut board, own card | $249 and a used RX 7600 at about $270, plus supply and case: about $600 (estimate) | Should; that card's family is supported | No | Loose parts in a car |
| ADT-UT3G adapter, own card | $110 to $283 and the card | Same chip as Chestnut's, comma tried it on a 3X in 2025 | No | As above, less finished |
| Thunderbolt graphics box | from about $300 with a card | The 3X can't use Thunderbolt; only behind a mini PC | | No |

### Small boards and add-on chips

| Option | Price | Big model | Detector | Cameras and disk | Verdict |
|---|---|---|---|---|---|
| Raspberry Pi 5, 2 or 4 GB | $78 to $110 | No | A few | USB; disk with an M.2 board | Storage only. A dead end once a Jetson comes |
| Pi 5 8 GB with Hailo-8 | $175 to $180 and $110 | No | 55 | USB | $290 before case and disk, for cameras only |
| Pi 5 8 GB with Hailo-10H | and $200 | No | 70 (derived) | USB | As dear as the Jetson, does less |
| RK3588 board (Orange Pi 5 Plus, 16 GB) | $354 to $435 | No | 17 | USB, and it compresses video | Memory prices killed the bargain |
| **Radxa Dragon Q6A** (Qualcomm QCS6490) | $199 to $250 in the US | **83 to 98 ms** with normal tools. **29 ms** with a program written for it | Not looked up | Compresses video; takes only short 30 mm disks, **not yours** | **Watch this one**, see below |
| Qualcomm IQ-9075 kit | €610 to €1,050 | Nobody has tried | Not found | Yes | A test board for engineers |
| Hailo-8, DEEPX, MemryX cards | $149 to $200 | No | 55 and up | Need a computer around them | Would take the Jetson's slot without helping it |
| Google Coral | $60 to $140 | No | Far less | | Being discontinued |
| comma four | $999 | No | | | A second device, no added computing |

**The cheap surprise.** In December somebody ran comma's big model on a $200 Dragon Q6A in 29 ms, with recorded drives only. An independent lab gets 83 to 98 ms from the same chip, and the code
of the fast version is no longer public. If it comes back, that would halve the price of the big model. Today it can't be bought as a solution.

### Our own circuit board

| Idea | Verdict |
|---|---|
| Own board under a Jetson module | **No.** The module alone costs $459, the whole kit $399 |
| Own graphics card dock | **No.** Chestnut's board is $249 with working software |
| Soldering into the 3X | **No.** All camera inputs are taken, and a broken 3X ends everything |
| **Power board** | **Maybe, later:** clean shutdown, battery guard, engine start. Designed as [WPS-1](https://github.com/adventure-gpt/openpilot/blob/whiskerspilot-cameras/docs/whiskerspilot/cameras/BOARD.md), $262 to $987 for two. It gives 24 V, and the Jetson kit takes 20 V at most, so it needs a 19 V setting. A bought M4-ATX does most of it for about $100 |

With a Jetson that sleeps by itself, first find out whether power is a problem at all.

## By budget

| Budget | Buy | You get |
|---|---|---|
| **$0** | Nothing. Test the big model on recorded drives; try a USB stick you have on the parked 3X | Whether the big model is worth it, and whether a disk on the 3X works |
| about $35 | Optional: a USB case for the 1 TB disk | **The holdover storage**, on the 3X, copying while parked: [how](HARDWARE-ARCHITECTURE.md#the-disk-as-a-holdover) |
| **about $455** | Orin Nano Super kit, the disk moves inside | Storage, big model, sign camera and cameras in one box. **The one to aim for** |
| about $825 to $1,055 | The same chip in a Seeed box, if the kit can't take the cold or heat. Or Chestnut, if you only want the big model and never cameras or the disk | |
| $1,500 and up | Orin NX with car-grade cameras | The full camera plan |

**The disk belongs in the Jetson.** The case is only a bridge: storage on the 3X while there is no Jetson. Skip it if the Jetson comes within a few weeks.

### Shopping list for the Jetson

| Part | Low | Expected | High | Basis |
|---|---|---|---|---|
| Orin Nano Super developer kit, with fan and mains supply | $399 | $399 | $449 | Listed 2026-12-30: SparkFun (in stock, reported by the cameras session; nothing ships before January 5), Seeed |
| NVMe disk | $0 | $0 | $0 | Bryan's own spare one, a Micron 2400 with 1 TB: 80 mm, listed as one-sided. [Good enough as the buffer](HARDWARE-ARCHITECTURE.md#which-disk) |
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
- Wider comparison, from search summaries unless marked: [detector table](https://edgeaistack.ai/benchmarks/hailo-8/yolo11/m/) (read), [Jetson prices](https://www.cnx-software.com/2026/07/22/nvidia-increases-the-price-of-jetson-modules-and-devkits-by-up-to-101/),
  [Seeed bundles](https://www.seeedstudio.com/reComputer-Super-Bundle.html), [sealed Orin Nano](https://hackster.io/products/buy/116824), [used Jetsons, doubtful](https://qscompute.com/blog/used-refurbished-jetson-orin-market-guide-2026),
  [Pi 5 prices, October](https://www.phoronix.com/news/Raspberry-Pi-5-2GB-Price-77.50), [Hailo-10H](https://www.raspberrypi.com/products/ai-hat-plus-2/), [Orange Pi](https://pricehistory.app/p/orange-pi-5-plus-16gb-rockchip-rk3588-BtshZ1zp),
  [HX 370](https://www.starryhope.com/minipcs/processor/amd-ryzen-ai-9-hx-370/), [N150](https://www.starryhope.com/minipcs/processor/intel-processor-n150/), [used MacBook Air](https://dealhunter.io/prices/apple-macbook-air-m1), [Mac mini](https://www.macprices.net/2026/12/19/save-150-on-apples-m5-pro-mac-mini-now-1549-at-amazon-and-bh/),
  [used RX 7600](https://www.pcprice.watch/guides/rx7600-used-price-2026), [ADT-UT3G](https://www.newegg.com/p/3C6-06GK-01AS8), [Coral](https://physicalailab.io/en/google-coral-tpu-edge-tpu-status-coral-npu/)
- Dragon Q6A (all read): [29 ms](https://huggingface.co/karelnagel/openpilot-big-npu), [83 to 98 ms](https://huggingface.co/Xylolabs/openpilot-QCS6490), [price](https://ameridroid.com/products/radxa-dragon-q6a)
- JetLink's timings of other machines (read): [Arc B580](https://github.com/zoompilot/jetlink/blob/main/docs/linux-pc.md), [phones and iPads](https://github.com/zoompilot/jetlink/blob/main/docs/backends.md), [Macs](https://github.com/zoompilot/jetlink/blob/main/docs/mac-performance.md)
- Others, all from search summaries: [RX 9060](https://www.tomshardware.com/pc-components/gpus/best-gaming-graphics-card-gpu-deals-nvidia-rtx-amd-intel), [used RTX 3060 laptops](https://www.ebay.com/sch/i.html?_nkw=gaming+laptop+rtx+3060&_sop=12),
  [Hailo board](https://www.sparkfun.com/raspberry-pi-ai-hat-26-tops.html), [Pi 5 price](https://physicalfleet.io/jetson/compare/orin-nano-vs-raspberry-pi-5), [N150](https://www.bestbuy.com/product/geekom-air12-lite-mini-pc-intel-13th-alder-lake-n150-16gb-ddr4-ram-512gb-m-2-nvme-pcie-ssd-windows-11-pro-pre-installed-all-black/J3GW66828J),
  [M4-ATX](https://www.mini-box.com/M4-ATX), [fuses](https://fuse-box.info/?p=49575)
- Our own: `AUDIT-FRAME-BUDGET-FOR-SIGNS.md` in the handoff folder (46 ms), and the timing script, `whiskers-lab\compute\bench_model.py`
