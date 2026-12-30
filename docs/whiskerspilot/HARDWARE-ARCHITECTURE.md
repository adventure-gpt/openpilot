# One plan for all car hardware, in any order

Plan of 2026-12-30 for the 2020 Sonata with the comma 3X. **Nothing was bought, built or connected, and nothing gets ordered until Bryan says so.** Details of each project:
[COMPUTE.md](COMPUTE.md), [CAMERAS.md](https://github.com/adventure-gpt/openpilot/blob/whiskerspilot-cameras/docs/whiskerspilot/CAMERAS.md), [AEB.md](AEB.md),
[STEERING-HARDWARE.md](https://github.com/adventure-gpt/openpilot/blob/whiskerspilot-steering-hardware/docs/whiskerspilot/STEERING-HARDWARE.md).

## The answer

**Yes, the projects fit together in any order, if two groups never touch each other:**

- **The seeing and thinking side:** a Jetson under the passenger seat, with the 2 TB disk and the cameras plugged into it. One USB cable goes to the 3X.
- **The car side:** the box at the radar that keeps the factory emergency braking, and steering. It is wired to the car's CAN and never to the Jetson.

Only the cameras have to wait for something else: in the car they need the Jetson. At home they can be tested before.

**The 2 TB disk is the holdover storage** for drives and clips when there is no connection home: about 118 hours of the 3X's full recordings, against 4.6 hours on the 3X itself. It belongs in the Jetson (step
about **$455**). Until then it can sit on the 3X in a $35 USB case, copying only while parked. [How it works](#the-disk-as-a-holdover).

**The disk is a spare, unused one** (Bryan, 2026-12-30), not the desktop's drive D:, which stays where it is. Its exact model is still needed to confirm that it fits: see [below](#which-disk).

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

1. **The 3X's free USB-C port has one user at a time.** First, if you like, the disk. From the Jetson on, only the cable to it, and everything else plugs into the Jetson. No camera, network adapter or Chestnut there.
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
| 3X, USB-C | The disk until there is a Jetson, then the cable to it | Nothing else |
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

## The disk as a holdover

Bryan, 2026-12-30: the disk is mainly **on-board storage for when there is no connection to the archive**. It holds today's drives and camera clips, and hands them over when there is a connection.

**How much it helps.** The 3X keeps the last 66 GB, about 4.6 hours at full rate, and then deletes the oldest, copied or not. A long trip without a good connection loses video today.
(An earlier version of this page said 40 minutes. That was wrong.)

| What is recorded | Per hour | 1,700 GB holds | At 75 minutes a day |
|---|---|---|---|
| The 3X, everything (measured: 240 MB a minute) | 14.4 GB | **118 hours** | 3 months |
| And five cameras that compress well | 27.9 GB | 61 hours | 7 weeks |
| And one plain webcam instead | 34 to 59 GB | 29 to 49 hours | 3 to 6 weeks |

The other 300 GB: 100 for the system and models, 200 always free. All recordings share one pool, so an empty camera part isn't wasted.

### Where it lives

| | On the 3X, in a USB case | **In the Jetson** |
|---|---|---|
| Works | Before there is a Jetson | From then on |
| Cost | About $35 for the case | $0 on top of the Jetson |
| Copies | **Only while parked.** The 3X's own 4.6 hours cover the drive; an hour of driving takes about 6 minutes at 40 MB/s | During the drive, each minute as it is finished |
| Camera clips | No | Yes, written straight to it |
| Risk to driving | None while driving, if its power is off then. That is the reason for copying only when parked | None: the 3X doesn't need it |
| Hands over at home | Through the 3X, over its slow Wi-Fi. Or carry the disk to the PC | Jetson's own Wi-Fi, or carry the disk |

**Both use the same folders on the same kind of partition (ext4), so moving the disk over needs no conversion.** The Jetson can also start from a memory card and leave the disk as it is.

sunnypilot already offers external storage on the 3X, and one owner uses it on long drives with a memory card in a small USB reader. So the idea is proven, but we shouldn't take that code as it is: it doesn't compare the
copy with the original, and when a move fails it deletes the minute.

**To test before trusting it on the 3X:** whether its port feeds this disk without the 3X restarting (use a hub with its own power if not), and **GPS**: owners report that some USB 3 adapters disturb it. An old USB stick is enough for a first try.

### How nothing gets lost

A minute of driving goes through four states. It may only be deleted in the last one.

```mermaid
flowchart LR
  A[Recorded<br/>on the 3X] --> B[Copied to the disk<br/>and compared] --> C[Copied to the archive<br/>and compared] --> D[May be deleted<br/>when room is needed]
```

1. **Only finished minutes** are copied, never one still being written.
2. **Copy, force it onto the disk, read it back, compare SHA-256, and only then give it its real name.** A power cut leaves a half file with a temporary name, which is thrown away and copied again.
3. **The 3X deletes what is already on the disk first**, and what isn't last. If a copy fails, the original stays.
4. **The archive on the PC fetches from the disk** as it does from the 3X today, with the same check. It then leaves a receipt for each file.
5. **The disk deletes only with a receipt**, oldest first, and keeps everything for a week in any case.
6. **If it fills up without receipts,** it takes no more ordinary full-size video, and the 3X's screen says so. Logs, small video and minutes in which something happened still go on.
7. **Camera files exist only here at first.** They are written so that a cut costs the last few seconds, not the file.

**Power off at any moment** costs at most what the 3X was recording just then, as today, and the last seconds of the cameras. **A broken disk is different:** once the 3X has deleted its own copy, the disk holds
the only one until the archive has it.

### Sending it home

| Way | Per hour of driving (14.4 GB) | |
|---|---|---|
| Carry the disk to the PC | about 6 minutes at 40 MB/s, less on a fast port | Best after a long trip |
| Jetson on home Wi-Fi | about 8 minutes at 30 MB/s (estimate; the parking spot decides) | The normal way |
| The 3X on home Wi-Fi | 5 hours at 0.8 MB/s (seen from the PC to the 3X) | Too slow for full video |
| The 3X's SIM card | Depends on place and plan | Logs and small video first, as today |

- **Order:** logs, small video, minutes in which something happened, then the rest.
- **While parked the Jetson stays awake only for this:** at most two hours, stopping below 12.0 V. A week of backlog (about 126 GB) takes about 70 minutes, some 15 Wh of roughly 700 in the battery.
- The archive already gets drives from two places, the server and the 3X. The disk becomes the third.

### How the 3X and the Jetson share it

- **A small network over the one USB cable.** The Jetson fetches finished minutes from the 3X with a key that can only read. The 3X needs no new program for it, and nothing changes there if the Jetson is off.
- **The driving model goes first.** It needs about 8 MB/s of the cable. Copying needs 4 MB/s to keep up, is held to 20, and stops at once when an answer comes late.
- **The 3X never records straight to the disk.** Its own storage stays the first place, so a loose plug can't cost a recording.
- JetLink has such a network for the iPhone. Together with its Jetson connection it is still to be built and tested. Without JetLink the network alone does the job.

### Which disk?

Bryan's spare 2 TB disk. The desktop's drive D: is a different one and keeps the drive archive. No small disk is bought unless this one turns out not to fit.

- **For the Jetson it must have chips on one side only**, be NVMe, 80 mm long at most, and without a tall heatsink. Look at the back: only a label is fine. The WD SN850X is described as one-sided; many others aren't.
- **Before the first use it is erased.** Look at what is on it first.
- **Power and heat:** the Jetson's slot can give about 7 W. Recording needs far less than the disk's top speed, so a flat thermal pad should do (estimate).
- **Wear:** an hour a day with three webcams is at most 55 TB a year. A 2 TB SN850X is rated for 1,200 TB.
- **Privacy:** months of places and faces. In the Jetson the recordings get encrypted. The 3X lacks the program for that, so until then a stolen disk can be read. Never record sound.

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
| **Disk** | The Jetson. Before that it can work on the 3X in a $35 case | Yes, holds drives until there is a connection | Storage for all, same folders in both places |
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
| Jetson and disk | Memory card first, the disk goes in later | Disk works on the 3X, then moves in with what is on it |
| Jetson and cameras | Plug the cameras in later | Webcam is tested on the PC, then moves over |
| Radar box and nose camera | Lay a string and leave the middle of the grille free | Camera 30 to 45 cm beside the radar, nothing in front of it or on its plug |
| Radar box and Jetson, cameras behind glass, or steering | No contact | No contact |
| Steering and the rest | Software only. Repeat the short steering check after each change to panda | Same |

If you want an order anyway: the free tests (big model at home, a USB stick on the parked 3X), the Jetson with the disk, then cameras. The $35 case only if the Jetson is far off. The radar box fits in whenever the bumper is off anyway.

## Conflicts found, and what settles them

| | Conflict | Settled by |
|---|---|---|
| 1 | The full camera plan connects its computer to the 3X by **Ethernet adapter**. JetLink needs the same port, with the 3X in the opposite role | Rule 1: a network over the USB cable, for every computer. JetLink does it for the iPhone; with the Jetson it is still to be built and tested |
| 2 | **Webcam data.** The camera plan says about 16 Mbit/s for each webcam in one place and 20 to 45 GB an hour in another, which is 44 to 100 Mbit/s. At the higher number three webcams need 130 to 300 of about 280 | Measure it in C1. Then cameras that compress themselves (H.264), or two groups as above |
| 3 | **The power board gives 24 V; the Jetson kit is limited to 20 V.** The full plan's computer takes 19 to 54 V | Board changed to a choice of 19 or 24 V, with a different plug for each. 19 V is the lowest the big one accepts, so it gets 24 |
| 4 | **Always on or only with the ignition?** JetLink wants constant power for its sleep, the camera plan switches everything off | Constant 12 V to the seat. The Jetson sleeps; anything without a sleep mode is switched behind the fuse block |
| 5 | **Cold and heat.** The kit is rated for **0 to 35 °C only**. A New Hampshire winter night and a car in the sun are both outside that | Under the seat, fan free. No start below 0 °C and a stop when hot, with the 3X driving alone meanwhile. A test in January decides, or the same chip in a Seeed box rated from -10 or -20 °C ([weather](COMPUTE-OPTIONS.md#weather)). The full plan's computer is rated -20 to 60 °C |
| 6 | **Radar box and the 3X's USB.** openpilot would overwrite the box's software | Its USB goes to a laptop only. Not to the 3X, and not to the Jetson |
| 7 | **Two ways to keep the radar on**, a box or moved wires | One or the other, never both |
| 8 | **Switches in panda.** I compared all our branches: radar box, steering after braking, faster torque, 409 and stronger braking each have their own bit, so they can be merged. But all 16 bits are now taken | The next hardware that needs panda's permission reuses a bit that only CAN FD cars use, as the lot test does, or gets a second field |
| 9 | **Chestnut** takes the 3X's port, no cameras and no disk | Not bought, or it replaces the Jetson and ends the camera and storage plans |
| 10 | **Disk on the 3X and the Jetson's cable** want the same port | The disk moves into the Jetson, with the same folders |
| 11 | **USB 3 can disturb GPS.** Reported for some adapters, and possible for the Jetson's cable too | Compare the 3X's GPS reception with and without, before the first drive. A shielded cable, away from the 3X |

## Growing later without starting over

- **Jetson too small:** the bigger camera computer takes its place on the same power wire and the same cable. The disk moves if it fits its slot (not checked), which would save the $380 disk in that plan.
- **Better cameras** replace cheap ones one place at a time. USB ones stay on USB; the sealed car type needs the bigger computer.
- **Steering hardware** isn't planned: the motor is used to about a seventh. If that ever changes, it is its own device on its own fuse and never fed by the Jetson.
- **A cheaper computer** may come: [COMPUTE.md](COMPUTE.md#options-compared) names one to watch. It would take only a short disk, not this one.
- **A new 3X or another comma device** keeps everything behind the one cable, as long as it has the same kind of port.

**Money that would be lost by changing course:** the first webcam when a better one replaces it ($31), the USB case ($35, still useful at home), the memory card (about $10, estimate), the 12 V lead ($13). Nothing else has to be bought twice.

## Checks before money or wires

1. The spare 2 TB disk's exact model: NVMe and not SATA, 80 mm at most, chips on one side, no tall heatsink. A photo of both sides is enough.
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
- sunnypilot's external storage: `deleter.py` in our copy of its repository, and [an owner's report](https://community.sunnypilot.ai/t/external-storage-usb/728)
- Our own: size of 374 complete recorded minutes in the archive, the desktop's list of disks, the 3X's ports read over SSH, and `HyundaiSafetyFlags` in all twelve WhiskersPilot branches of our opendbc fork, all on 2026-12-30
