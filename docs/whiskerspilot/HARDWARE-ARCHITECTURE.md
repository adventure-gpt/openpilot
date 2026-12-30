# One plan for all car hardware, in any order

Plan of 2026-12-30 for the 2020 Sonata with the comma 3X. **Nothing was bought, built or connected, and nothing gets ordered until Bryan says so.** Details of each project:
[COMPUTE.md](COMPUTE.md), [CAMERAS.md](https://github.com/adventure-gpt/openpilot/blob/whiskerspilot-cameras/docs/whiskerspilot/CAMERAS.md), [AEB.md](AEB.md),
[STEERING-HARDWARE.md](https://github.com/adventure-gpt/openpilot/blob/whiskerspilot-steering-hardware/docs/whiskerspilot/STEERING-HARDWARE.md).

## The answer

**Yes, the projects fit together in any order, if two groups never touch each other:**

- **The seeing and thinking side:** a Jetson under the passenger seat, with the 2 TB disk and the cameras plugged into it. One USB cable goes to the 3X.
- **The car side:** the box at the radar that keeps the factory emergency braking, and steering. It is wired to the car's CAN and never to the Jetson.

Only two things have to wait for something else: the disk and the cameras need the Jetson before they are useful **in the car**. Both are useful at home before that.

**The 2 TB disk goes into the Jetson.** It saves the $90 disk in the plan, so the Jetson step is about **$455** instead of $545.

**One question first: which disk is it?** The desktop's drive D: is itself a 2 TB NVMe in a Best Buy case, and it holds the drive archive. If that is the one, leave it
where it is: see [below](#which-disk).

## The picture

```mermaid
flowchart LR
  subgraph S[Seeing and thinking]
    CAMS[Cameras] -->|USB| JET[Jetson<br/>under the seat]
    JET --- SSD[(2 TB disk<br/>inside it)]
  end
  subgraph C[Car side]
    CAR[Car CAN] --- GW[Radar box<br/>behind the bumper] --- RAD[Radar]
  end
  JET <-->|one USB 3 cable| X[comma 3X]
  X <-->|harness, panda's limits| CAR
  FEED[12 V, own fuse] --> JET
  RPWR[12 V from the radar's plug] --> GW
```

## The rules that keep every order possible

1. **The 3X's free USB-C port belongs to one computer, on one cable.** No disk, camera, network adapter or Chestnut there. Everything else plugs into that computer.
2. **The 3X must drive exactly as today with that cable pulled out.** Each project has its own setting, off until it is tested.
3. **The Jetson gets no wire to the car's CAN.** The kit has a place for a CAN plug; it stays empty. Only panda, with its limits, lets anything through to steering, gas and brakes.
4. **Anything new on CAN is its own small device** with its own fuse, and leaves the car as from the factory when it loses power. The 3X's three CAN buses are all in use.
5. **Never power anything from the 3X or its harness.** The Jetson has its own fused wire, the radar box uses the radar's plug.
6. **Cameras only ever add caution.** Old, missing or doubtful means "unknown", never "clear".
7. **Data from any computer to the 3X has one format**, whichever computer sends it. A later computer then replaces the Jetson without new work on the 3X.
8. **Plugs, not splices.** Label both ends, and leave a pull string wherever a cable goes through a wall of the car.

## Who gets which port

| Port | For | Kept free for |
|---|---|---|
| 3X, USB-C | Cable to the Jetson | Nothing else |
| 3X, harness port | Harness only. **Never plug a computer in** | |
| Jetson, USB-A 1 | Cable to the 3X | |
| Jetson, USB-A 2 to 4 | First cameras | |
| Jetson, USB-C | Second group of cameras, on a hub with its own power | Setting up the Jetson again |
| Jetson, long M.2 slot (2280) | **The 2 TB disk** | |
| Jetson, short M.2 slot (2230) | Empty | A USB card if five cameras are too many, or a second disk |
| Jetson, network socket | Empty | Network cameras, a LiDAR, copying at home |
| Jetson, camera sockets (2) | Empty | Ribbon cables are too short and fragile for a car |

**Why two groups of cameras.** NVIDIA's drawing shows one hub behind all four USB-A sockets, so all webcams there share one USB 2 link, about 280 Mbit/s of real use. The USB-C socket is a
separate link. The cable to the 3X uses the hub's USB 3 wires, so it should not compete with them. That is by design and untested.

## The 2 TB disk

### Which disk?

| If it is | Then |
|---|---|
| **A spare one** | Use it as below |
| **Drive D: on the desktop** | **Leave it.** It holds about 245 GB, among them the drive archive, and drive C: has only 93 GB free. It already does a useful job. The Jetson then gets a small disk (256 GB, $45 at the last look) |
| The laptop's or the desktop's own disk | Not available: Windows runs from it |

**It must have chips on one side only.** NVIDIA allows nothing else in the kit. Look at the back: only a label is fine. The WD SN850X is described as one-sided; many other 2 TB disks aren't.
It also has to be NVMe, 80 mm long at most, and without a tall heatsink.

### Where it goes

| Place | Verdict | Why |
|---|---|---|
| **In the Jetson's long slot** | **Yes** | No cable, no extra power supply, fast enough by a factor of ten or more |
| In a USB case on the desktop | **Yes, until the Jetson exists** | Useful at once, see below. A case costs $35 if there isn't a spare one |
| In a USB case on the Jetson | No | Same result with a plug that can shake loose, and one socket fewer |
| On the 3X | **No** | The 3X's system has a driver for USB disks, but the disk takes the only port and draws its power from the 3X. It would have to go again for the Jetson |

### What it makes possible

| | Before the Jetson, at home | In the Jetson |
|---|---|---|
| Drives | A second copy of the archive's best drives | **Full-size copies of drives over the cable.** The 3X has only about 9 GB free, which is some 40 minutes |
| Cameras | Recordings of the webcam test | One-minute files from every camera |
| Dream Drive | Room for its scenes | Keeps the hard moments until the car is home. The replays themselves stay on the PCs |
| Driving model | | The big models (about 0.8 GB each) and the system |

**How the space is shared**, so that no project can fill the disk for another. Each part deletes its own oldest files first, never those marked "keep":

| Part | Size | Lasts |
|---|---|---|
| System, models, logs | 100 GB | |
| Drives from the 3X, 14 GB an hour | 700 GB | 50 hours |
| Cameras | 1,000 GB | 74 hours with five cameras that compress well (13.5 GB an hour), 22 to 50 hours with **one** plain webcam (20 to 45 GB an hour) |
| Always free | 200 GB | Keeps the disk fast |

- **Power and heat.** The slot can give about 7 W (2.1 A at 3.3 V). Recording needs far less than the disk's top speed, so a flat thermal pad to the bracket should do. Estimate, to be measured.
- **Wear.** One hour a day with three webcams and the 3X's drives is at most 55 TB a year. A 2 TB SN850X is rated for 1,200 TB.
- **Sudden loss of power.** Files of one minute, so at most the last one is lost. Nothing the 3X needs for driving lives on this disk.
- **Privacy.** It would hold months of places and faces. Encrypt the drives and cameras part, and never record sound.
- **Before the first use the disk is erased.** Look at what is on it first.

## Power

| User | Draw | From | When the car is off |
|---|---|---|---|
| Jetson with disk | 14 to 20 W measured by JetLink, without cameras; up to about 37 W with everything at its limit | Own fused 12 V wire, always on | Sleeps at 0.3 W, the 3X wakes it |
| Cameras | About 1.5 W each | Jetson, or the powered hub | Off |
| Radar box | Small, not measured | Pin 6 of the radar's plug | Off with the ignition |
| 3X | As today | Its harness | As today |

- **The kit takes 9 to 20 V, at most 3.5 A.** A plain 12 V lead ($13) is what JetLink recommends and is fine to begin with. If the Jetson restarts when the engine starts, or for the final wiring, a
  car converter to **19 V** (about $25, estimate) evens out dips and spikes.
- **One wire, laid once.** Fuse box to under the seat, thick enough for 15 A, ending in a small fuse block with two spare places. Hub, later board and later computer connect there.
- **The front outlet is fine for trials.** Not for good: a Sonata owner reported that it stays off after a remote start.

## Every project on its own

| Project | Needs first | Useful alone? | Leaves ready for the others |
|---|---|---|---|
| **Disk** | Nothing at home; the Jetson in the car | Yes, more archive | Storage for all |
| **Jetson**, $455 with your disk | Nothing. Without the disk it starts from a memory card, 64 GB or more | Yes: big model and sign camera, **if** the free test at home says so | Power wire, cable to the 3X, sockets |
| **C1**, one webcam at home, $57 | Any PC | Yes, answers whether it sees at night | The same webcam goes into the car |
| **C2 to C4**, cameras in the car | The Jetson. The big model isn't needed | Yes: rear view, recording | |
| **Steering** | Nothing. No hardware is planned: it is software and a test in an empty lot | Yes | Nothing to work around |
| **Radar box**, about $200 in parts plus plugs | A drive in Factory AEB mode, and a bench test | Yes, keeps the factory emergency braking | Bumper open: lay the nose camera's cable or a string |
| **Own power board** (WPS-1) | A Jetson that proves to have a power problem | No | |
| **Later:** LiDAR, better GPS, network cameras | The Jetson | Depends | Network socket, short slot |

**Any two in either order**

| | If this comes first | If the other comes first |
|---|---|---|
| Jetson and disk | Memory card first, then move the system to the disk (about an hour, estimate) | Disk works at home, then moves in |
| Jetson and cameras | Plug the cameras in later | Webcam is tested on the PC, then moves over |
| Radar box and nose camera | Lay a string and leave the middle of the grille free | Camera 30 to 45 cm beside the radar, nothing in front of it or on its plug |
| Radar box and Jetson, cameras behind glass, or steering | No contact | No contact |
| Steering and the rest | Software only. Repeat the short steering check after each change to panda | Same |

If you want an order anyway, cheapest knowledge first: the free model test at home, the $57 webcam, then the Jetson with the disk. The radar box fits in whenever the bumper is off anyway.

## Conflicts found, and what settles them

| | Conflict | Settled by |
|---|---|---|
| 1 | The full camera plan connects its computer to the 3X by **Ethernet adapter**. JetLink needs the same port, with the 3X in the opposite role | Rule 1: a network over the USB cable, for every computer. JetLink does it for the iPhone; with the Jetson it is still to be built and tested |
| 2 | **Webcam data.** The camera plan says about 16 Mbit/s for each webcam in one place and 20 to 45 GB an hour in another, which is 44 to 100 Mbit/s. At the higher number three webcams need 130 to 300 of about 280 | Measure it in C1. Then cameras that compress themselves (H.264), or two groups as above |
| 3 | **The power board gives 24 V; the Jetson kit is limited to 20 V.** The full plan's computer takes 19 to 54 V | Board changed to a choice of 19 or 24 V, with a different plug for each. 19 V is the lowest the big one accepts, so it gets 24 |
| 4 | **Always on or only with the ignition?** JetLink wants constant power for its sleep, the camera plan switches everything off | Constant 12 V to the seat. The Jetson sleeps; anything without a sleep mode is switched behind the fuse block |
| 5 | **Cold and heat.** The kit is rated for **0 to 35 °C only**. A New Hampshire winter night and a car in the sun are both outside that | Under the seat, fan free. No start below 0 °C and a stop when hot, with the 3X driving alone meanwhile. A test in January decides. The full plan's computer is rated -20 to 60 °C |
| 6 | **Radar box and the 3X's USB.** openpilot would overwrite the box's software | Its USB goes to a laptop only. Not to the 3X, and not to the Jetson |
| 7 | **Two ways to keep the radar on**, a box or moved wires | One or the other, never both |
| 8 | **Switches in panda.** I compared all our branches: radar box, steering after braking, faster torque, 409 and stronger braking each have their own bit, so they can be merged. But all 16 bits are now taken | The next hardware that needs panda's permission reuses a bit that only CAN FD cars use, as the lot test does, or gets a second field |
| 9 | **Chestnut** takes the 3X's port and no cameras | Not bought, or it replaces the Jetson and ends the camera plan |

## Growing later without starting over

- **Jetson too small:** the bigger camera computer takes its place on the same power wire and the same cable. The disk moves if it fits its slot (not checked), which would save the $380 disk in that plan.
- **Better cameras** replace cheap ones one place at a time. USB ones stay on USB; the sealed car type needs the bigger computer.
- **Steering hardware** isn't planned: the motor is used to about a seventh. If that ever changes, it is its own device on its own fuse and never fed by the Jetson.
- **A new 3X or another comma device** keeps everything behind the one cable, as long as it has the same kind of port.

**Money that would be lost by changing course:** the first webcam when a better one replaces it ($31), the memory card (about $10, estimate), the 12 V lead ($13). Nothing else has to be bought twice.

## Checks before money or wires

1. Which 2 TB disk, what is on it, and are its chips on one side? A photo of both sides is enough.
2. The free test of the big model on recorded drives.
3. When the Jetson is there: `lsusb -t` with two webcams and the 3X, all running for an hour. Confirms or refutes the two groups.
4. Voltage at the seat while the engine starts, and with the car off.
5. The whole box in a cold car in the morning, and once in the sun.

**Not known:** everything about the Jetson here comes from documents. None of it has been tried with our 3X.

## Sources

- NVIDIA, [carrier board specification](https://developer.nvidia.com/downloads/assets/embedded/secure/jetson/orin_nano/docs/jetson_orin_nano_devkit_carrier_board_specification_sp.pdf) v1.3: 9 to 20 V, 3.5 A, one hub for
  the USB-A sockets, one-sided disks only, 2.1 A for the slots, 0 to 35 °C. [Slots and sockets](https://docs.nvidia.com/jetson/orin-nano-devkit/user-guide/latest/hardware_layout.html)
- JetLink [on the Jetson](https://github.com/zoompilot/jetlink/blob/main/docs/jetson.md): constant 12 V, sleep, memory card. [Its power measurements](https://github.com/zoompilot/jetlink/blob/main/docs/jetson-performance.md)
- [SN850X, one-sided, 1,200 TB](https://www.storagereview.com/review/wd-black-sn850x-ssd-review) and [the Best Buy case, $35](https://www.bestbuy.com/product/insignia-m-2-nvme-to-usb-c-ssd-enclosure-black/J2FPJKSYR3/sku/6500317), both from search summaries
- Our own: the desktop's list of disks, the 3X's ports read over SSH, and `HyundaiSafetyFlags` in all twelve WhiskersPilot branches of our opendbc fork, all on 2026-12-30
