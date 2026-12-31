# Computers for the car: every option

As of 2026-12-30. 64 options, from $0 to $5,500, merged from two searches. **Nothing is ordered, and nothing gets ordered until Bryan says so.**
The reasons and the plan are in [COMPUTE.md](COMPUTE.md). The same list as data: [COMPUTE-OPTIONS.json](COMPUTE-OPTIONS.json).

## Which one, by budget

| Budget | Pick |
|---|---|
| **$0: test first** | Replay the big model over recorded drives, night and rain included. If it isn't better, only signs and cameras justify a box. |
| **Cheapest useful: about $35** | A USB case for your 1 TB disk: storage, no computing. Nothing under about $450 runs the big model in time, is sold today, and can stay in the car. Only worth it if the Jetson is far off. |
| **Sweet spot: about $455** | Jetson Orin Nano Super kit with your own disk inside. The first real buy. The only one that is measured, in stock, and takes cameras too. |
| **Tougher body: about $800 to $1,800** | The same chip in a Seeed box, if the kit fails in frost or heat: Super J3011, about $825, rated -10 to 60 °C, or the sealed Industrial J3011, about $1,055, rated -20 to 60 °C. The software and the disk move over. Your own disk is rated from 0 °C, so a start in frost would also need another disk. |
| **No limit: $1,700 and up** | Orin NX with car-camera sockets and sealed cameras all around. A faster computer alone adds little: today's largest model already fits in time. |

## Kit or box?

**The kit. Your disk is rated from 0 °C as well, so with it inside, a dearer box doesn't gain a colder start.** Below 0 °C the computer waits until the cabin has warmed up, and the 3X drives alone meanwhile, as today. A Seeed box still helps in summer heat, up to 60 °C. For starts in frost it needs a disk rated for that; the 128 GB one in Seeed's boxes hasn't been checked.
A thermometer under the passenger seat for a week in January answers it before any money is spent.

## Your 1 TB disk

A spare, unused one, not the desktop's drive D:. It goes into the Jetson, so no small disk is needed. It is a Micron 2400: 80 mm and listed as one-sided, so it fits the kit and Seeed's boxes once a look at its back confirms that. It is rated from 0 °C, so even a sealed box shouldn't start in frost with it.
It fits neither the Dragon Q6A (30 mm) nor AAEON's sealed Jetson (42 mm).

## How to read it

- **Big model:** comma's large driving model, about 770 MB. The 3X stops using an answer after 46 ms. "Measured" is a real run on that machine, "estimate" is mine from a similar one.
- **Price:** as it would go in the car, in dollars: the expected price, then the range. Cable, 12 V lead, fuse and mount are estimates and only included where the note says so.
- **Watts:** driving and parked. Only the Jetson kit was measured by somebody.
- Only the free test, the kit and the camera box are first picks. "Good" means a sensible second choice.

## All options

### $0: test first

| Option | Verdict | Price | Big model | Why |
|---|---|---|---|---|
| **Tests at home on recorded drives** | First pick | $0 | **22.4 ms, measured** | It shows whether the big model drives better before any money is spent. |
| **Nothing added: the 3X alone** | Good | $0 | No | The fallback with every other option, whenever a box is cold, hot or unplugged. |
| **iPhone 18 Pro, if you already have one** | Possible | $0 ($0 to $40) | **14 ms, measured** | The fastest time measured, but the app must stay open and your phone is busy. |
| **A computer in the cloud** | No | not known | No | A lost signal would mean a lost model. Fine for training, never for driving. |
| **Soldering computing into the 3X** | No | not known | No | One slip ends the 3X. |

Technical details:

| Option | Big model, details | Detector | Cameras | 1 TB disk | Link to the 3X |
|---|---|---|---|---|---|
| Tests at home on recorded drives | 22.4 ms typical, 27.0 ms for 99 of 100, model only, on our RTX 4070 laptop. The route model: 25.8 and 33.4 ms | Not measured | Recorded drives only | Not needed | None |
| Nothing added: the 3X alone | The big model is too large for its chip. It drives on the small model | The sign camera already shares its chip | Its own three | Only from outside, in a USB case | None |
| iPhone 18 Pro, if you already have one | 14 ms, measured in the phone by JetLink | Not looked up | No | No | USB cable to the 3X, JetLink app |
| A computer in the cloud | Mobile data is too slow and drops out. The answer has to be there in 46 ms, every time | Not for driving | No | No | Cellular |
| Soldering computing into the 3X | No free connection inside | No | All its camera inputs are taken | No | Inside |

In the car:

| Option | Power | Parked | Size | Temperature | Weather |
|---|---|---|---|---|---|
| Tests at home on recorded drives | Mains | Not needed | Nothing in the car | Stays indoors | Recorded drives at night and in rain can be replayed, if we have enough of them |
| Nothing added: the 3X alone | As today | As today | As today | Already in the car | As today |
| iPhone 18 Pro, if you already have one | Own battery. Charging it through the 3X can restart the 3X | Leaves with you | A phone | Apple: use at 0 to 35 °C, store at -20 to 45 °C, don't leave it in a car | It leaves the car with you, so parked cold and heat don't matter. Sun on it while driving does |
| A computer in the cloud | None | None | None | Indoors | Rain and dead spots make the link worse |
| Soldering computing into the 3X | From the 3X | As the 3X | Inside | As the 3X | As the 3X |

Prices and stock:

| Option | Available | Price note | Still to check |
|---|---|---|---|
| [Tests at home on recorded drives](https://github.com/zoompilot/jetlink) | in stock. Ready now | Uses the laptop with an RTX 4070 that is already here. | How many recorded drives have rain, snow or night in them |
| Nothing added: the 3X alone | in stock. In the car | What drives today. |  |
| [iPhone 18 Pro, if you already have one](https://github.com/zoompilot/jetlink/blob/main/docs/backends.md) | in stock. Which phone you have isn't known here | Only if the phone is already yours. The high price is a powered hub (estimate). | Long drives, heat and charging |
| A computer in the cloud | in stock | Not priced, because it can't work. |  |
| Soldering computing into the 3X | unknown | Not priced. |  |

### Cheapest useful: about $35

| Option | Verdict | Price | Big model | Why |
|---|---|---|---|---|
| **USB case for your 1 TB disk, on the 3X** | Good | $35 | No | Cheapest useful buy: no drive is lost on a long trip. Only worth it if the Jetson is far off, because the disk goes inside that. |
| **Radxa Dragon Q6A, 12 GB (Qualcomm QCS6490)** | Possible | $306 ($238 to $390) | **83 ms, measured** | Watch it: if the 29 ms program comes back, the big model costs half as much. |
| **Raspberry Pi 5 8 GB with Hailo-8 (26 TOPS)** | Only with others | $346 ($324 to $430) | No | Good for signs and cameras alone. For $110 more the Jetson does that and the big model. |
| **Mini PC with Intel N150 (or N100)** | Only with others | $405 ($329 to $690) | No | Records many cameras cheaply, adds no thinking. |
| **Vehicle PC with Intel N97 or N305 (Arestech, Teguar, Arbor)** | Only with others | $977 ($638 to $1,463) | No | The right body for a car with too little brain. |
| **Raspberry Pi 5, 2 or 4 GB** | No | $166 ($117 to $250) | No | Storage only, and a dead end once a Jetson comes. The $35 case does that job. |
| **Raspberry Pi 5 8 GB with Hailo-10H** | No | $436 ($414 to $545) | No | Costs as much as the Jetson and does less. |
| **RK3588 board (Orange Pi 5 Plus 16 GB, Rock 5B+)** | No | $456 ($393 to $575) | No | Memory prices killed the bargain. |
| **Mini PC with Intel N305** | No | $416 ($399 to $500) | No | Faster processor than the N150, same problem. |
| **Hailo-8 card (M.2)** | No | $185 ($169 to $200) | No | In a Jetson it would take the disk's place without helping the big model. |
| **DEEPX DX-M1 card (M.2)** | No | $170 ($150 to $190) | No | In a Jetson it would take the disk's place without helping the big model. |
| **MemryX MX3 card (M.2)** | No | $149 | No | In a Jetson it would take the disk's place without helping the big model. |
| **Google Coral** | No | $60 ($60 to $140) | No | Old, slow, and no longer looked after. |
| **Used laptop, RTX 3050 or RTX A2000** | No | $560 ($355 to $900) | Not known | You ruled out a laptop in the car. |
| **Used Galaxy S24 Ultra or other Snapdragon 8 Gen 3** | No | $440 ($427 to $495) | **33 ms, measured** | Costs nearly as much as the Jetson, and JetLink itself calls Android unproven. |
| **Used iPhone 15 Pro** | No | $415 ($400 to $450) | Not known | Jetson money for something you must open and carry each time. |
| **Used Jetson Xavier NX** | No | $356 ($229 to $565) | No | Too old for the software. |
| **Rubik Pi 3 (Qualcomm QCS6490, as the Dragon Q6A)** | No | $355 ($338 to $439) | No | Dearer twin of the Dragon Q6A. |

Technical details:

| Option | Big model, details | Detector | Cameras | 1 TB disk | Link to the 3X |
|---|---|---|---|---|---|
| USB case for your 1 TB disk, on the 3X | Adds storage, no computing | No | No | This is the disk | The 3X's only USB port |
| Radxa Dragon Q6A, 12 GB (Qualcomm QCS6490) | 83 to 98 ms with the normal tools, too slow. One person got 29 ms with a special program on recorded drives, and its code is no longer public | Not looked up | USB and three camera sockets. Compresses video | Only short 30 mm disks, so not a full-size one | USB 3 to the 3X, our own software |
| Raspberry Pi 5 8 GB with Hailo-8 (26 TOPS) | Not the big model | 55 pictures a second | USB | The Hailo board takes the disk's connection | Network over USB, our own software |
| Mini PC with Intel N150 (or N100) | Too slow (estimate): even a separate Intel Arc B580 card needs 39 ms | About 6 or fewer (estimate) | USB, several. Compresses video | Yes on most, check the model | Network over USB, our own software |
| Vehicle PC with Intel N97 or N305 (Arestech, Teguar, Arbor) | Too slow (estimate), as the other N305 computers | Low | USB, several. Compresses video | Not checked | Network over USB, our own software |
| Raspberry Pi 5, 2 or 4 GB | No | A few pictures a second | USB, one or two | With an extra M.2 board | Network over USB, our own software |
| Raspberry Pi 5 8 GB with Hailo-10H | Not the big model, as far as anybody has shown | 70 pictures a second (derived) | USB | The AI board takes the disk's connection | Network over USB, our own software |
| RK3588 board (Orange Pi 5 Plus 16 GB, Rock 5B+) | Too slow (estimate from the detector) | 17 pictures a second | USB. Compresses video | 1 TB disk goes inside | Network over USB, our own software |
| Mini PC with Intel N305 | Too slow (estimate) | Low | USB, several. Compresses video | Yes on most | Network over USB, our own software |
| Hailo-8 card (M.2) | Nobody has shown the big model on it | 55 pictures a second | Through its computer | Takes the disk's slot | Through its computer |
| DEEPX DX-M1 card (M.2) | Nobody has shown the big model on it | 50 pictures a second (YOLOv8l, an older test) | Through its computer | Takes the disk's slot | Through its computer |
| MemryX MX3 card (M.2) | Nobody has shown the big model on it | Not looked up | Through its computer | Takes the disk's slot | Through its computer |
| Google Coral | No | Far less than the others | Through its computer | No | Through its computer |
| Used laptop, RTX 3050 or RTX A2000 | Not measured. Some have only 4 GB for graphics | Not looked up | USB | 1 TB disk goes inside on most | One USB 3 cable (A to C) to the 3X, with JetLink |
| Used Galaxy S24 Ultra or other Snapdragon 8 Gen 3 | 33 ms, with the phone's AI chip to itself | Not looked up | No | No | USB hub and the 3X's USB network, JetLink app |
| Used iPhone 15 Pro | JetLink's oldest supported iPhone, no time found | Not looked up | No | No | USB cable, JetLink app |
| Used Jetson Xavier NX | JetLink doesn't support it | Not looked up | USB | 1 TB disk goes inside | None |
| Rubik Pi 3 (Qualcomm QCS6490, as the Dragon Q6A) | Same chip as the Dragon Q6A, so too slow with the normal tools (estimate) | Not looked up | USB and camera sockets | Not checked | Our own software |

In the car:

| Option | Power | Parked | Size | Temperature | Weather |
|---|---|---|---|---|---|
| USB case for your 1 TB disk, on the 3X | From the 3X, 5 V | The 3X switches it off | About a phone | Your Micron 2400 is rated 0 to 70 °C in use | Dry inside the car. Copy only while the disk is above 0 °C |
| Radxa Dragon Q6A, 12 GB (Qualcomm QCS6490) | 12 V over USB-C, about 2 to 10 W in reviews | Not known | About a credit card (Raspberry Pi size) | No rating found | No weather rating found |
| Raspberry Pi 5 8 GB with Hailo-8 (26 TOPS) | 5 V, 5 A | Shut down, no sleep | 9 x 6 cm, stacked | Pi rated 0 to 70 °C, the Hailo board 0 to 50 °C | Fails the cold: an average January night here is about -11 °C |
| Mini PC with Intel N150 (or N100) | 12 V or 19 V by model. MINIX: 12 V, 12 to 25 W | Normal PC sleep, waking is fiddly | About 12 x 12 x 4 cm | By model: 0 to 35 °C (Gigabyte), 0 to 50 °C without a fan (MINIX) | Fails the cold: an average January night here is about -11 °C |
| Vehicle PC with Intel N97 or N305 (Arestech, Teguar, Arbor) | Arestech 9 to 48 V with ignition wire | Follows the ignition by itself (Arestech) | Small box, not measured | Arestech rated -40 to 70 °C, no fan. The others not checked | The Arestech covers any New Hampshire winter but the record |
| Raspberry Pi 5, 2 or 4 GB | 5 V, 5 A over USB-C | Has to be shut down, not made to sleep | 9 x 6 cm board | Rated 0 to 70 °C | Fails the cold: an average January night here is about -11 °C |
| Raspberry Pi 5 8 GB with Hailo-10H | 5 V, 5 A | Shut down, no sleep | 9 x 6 cm, stacked | Pi rated 0 to 70 °C, the Hailo board 0 to 50 °C | Fails the cold: an average January night here is about -11 °C |
| RK3588 board (Orange Pi 5 Plus 16 GB, Rock 5B+) | 5 V supply | Not known | 10 x 7 cm board | Rock 5B+ rated 0 to 50 °C | Fails the cold: an average January night here is about -11 °C |
| Mini PC with Intel N305 | Usually 12 V | Normal PC sleep | About 12 x 12 x 4 cm | No rating found | No weather rating found |
| Hailo-8 card (M.2) | From its computer | With its computer | 2 x 8 cm | Rated -40 to 85 °C, if it is cooled | As its computer |
| DEEPX DX-M1 card (M.2) | From its computer | With its computer | 2 x 8 cm | No rating found | As its computer |
| MemryX MX3 card (M.2) | From its computer | With its computer | 2 x 8 cm | No rating found | As its computer |
| Google Coral | USB | With its computer | A USB stick | Not looked up | Not looked up |
| Used laptop, RTX 3050 or RTX A2000 | Own battery, 100 W and more to charge | Laptop sleep, waking is fiddly | A laptop | Usually 5 or 10 to 35 °C | Battery and screen dislike cold and a hot car |
| Used Galaxy S24 Ultra or other Snapdragon 8 Gen 3 | Powered hub | Stays on or leaves with you | A phone and a hub | No rating looked up. Phones slow down when hot | A battery shouldn't stay in a hot car |
| Used iPhone 15 Pro | Own battery | Has to be opened for each drive | A phone | Apple: use at 0 to 35 °C, don't leave it in a car | Can't stay in the car |
| Used Jetson Xavier NX | 9 to 20 V | Not checked | As the kit | Not looked up | No weather rating found |
| Rubik Pi 3 (Qualcomm QCS6490, as the Dragon Q6A) | Not checked | Not known | Small board | No rating found | No weather rating found |

Prices and stock:

| Option | Available | Price note | Still to check |
|---|---|---|---|
| [USB case for your 1 TB disk, on the 3X](https://www.bestbuy.com/product/insignia-m-2-nvme-to-usb-c-ssd-enclosure-black/J2FPJKSYR3/) | in stock. Best Buy, from a search summary | The case only, the disk is yours. | Whether the 3X's port feeds it; Whether it disturbs GPS |
| [Radxa Dragon Q6A, 12 GB (Qualcomm QCS6490)](https://ameridroid.com/products/radxa-dragon-q6a) | in stock. Ameridroid, US | The board alone, 6 or 12 GB. No case, supply or cooler. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). | Whether the fast program returns |
| [Raspberry Pi 5 8 GB with Hailo-8 (26 TOPS)](https://www.sparkfun.com/raspberry-pi-ai-hat-26-tops.html) | in stock | Pi $175 to $180, Hailo board $110. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). |  |
| [Mini PC with Intel N150 (or N100)](https://computingforgeeks.com/mini-pc-prices/) | in stock | 16 GB and 500 GB, middle of 12 listings on December 3. Barebones from $235. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). | Sockets and temperature of each model |
| [Vehicle PC with Intel N97 or N305 (Arestech, Teguar, Arbor)](https://things-embedded.com/us/arestech/cb-2200-2250/) | unknown. Through dealers | Arbor $599 and $839, Teguar $1,323, Arestech without a price. Search summaries, the middle is an estimate. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). | Price of the Arestech |
| [Raspberry Pi 5, 2 or 4 GB](https://datasheets.raspberrypi.com/rpi5/raspberry-pi-5-product-brief.pdf) | in stock. List prices from its product sheet | The board alone. Disk board, supply and case are extra. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). |  |
| [Raspberry Pi 5 8 GB with Hailo-10H](https://www.raspberrypi.com/products/ai-hat-plus-2/) | in stock | Pi $175 to $180, AI HAT+ 2 $200 to $225. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). |  |
| [RK3588 board (Orange Pi 5 Plus 16 GB, Rock 5B+)](https://pricehistory.app/p/orange-pi-5-plus-16gb-rockchip-rk3588-BtshZ1zp) | in stock. From a search summary | Orange Pi 5 Plus, 16 GB. The middle is an estimate. Older guides list a Rock 5B+ at $150 to $229. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). |  |
| [Mini PC with Intel N305](https://www.starryhope.com/minipcs/processor/intel-processor-n150/) | in stock. From a search summary | Barebone, without memory or disk. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). |  |
| [Hailo-8 card (M.2)](https://hailo.ai/products/ai-accelerators/hailo-8-m2-ai-acceleration-module/) | in stock. From search summaries | The card alone. It needs a computer around it. |  |
| DEEPX DX-M1 card (M.2) | in stock. From search summaries | The card alone. It needs a computer around it. |  |
| MemryX MX3 card (M.2) | in stock. From search summaries | The card alone. It needs a computer around it. |  |
| [Google Coral](https://physicalailab.io/en/google-coral-tpu-edge-tpu-status-coral-npu/) | discontinued. Software archived in April 2026, the dual card is at its end | USB stick $60, others up to $140. |  |
| [Used laptop, RTX 3050 or RTX A2000](https://www.ebay.com/sch/i.html?_nkw=gaming+laptop+rtx+3060&_sop=12) | used only | Wide range of asking prices; the middle is an estimate. |  |
| [Used Galaxy S24 Ultra or other Snapdragon 8 Gen 3](https://github.com/zoompilot/jetlink/blob/main/docs/backends.md) | used only | Phone $387 to $394 from an old listing, plus a powered hub and cable (estimate, $40 to $100). | Long drives |
| [Used iPhone 15 Pro](https://github.com/zoompilot/jetlink/blob/main/docs/backends.md) | used only | About $392 in an old listing, plus cable (estimate). |  |
| [Used Jetson Xavier NX](https://qscompute.com/blog/used-refurbished-jetson-orin-market-guide-2026) | used only | Used; the middle is an estimate. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). |  |
| [Rubik Pi 3 (Qualcomm QCS6490, as the Dragon Q6A)](https://www.thundercomm.com/product/rubik-pi/) | short. Out of stock at Arrow | Maker's shop, from a search summary. $179 at launch. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). |  |

### Sweet spot: about $455

| Option | Verdict | Price | Big model | Why |
|---|---|---|---|---|
| **Jetson Orin Nano Super kit, 8 GB** | First pick | $455 ($438 to $589) | **25 ms, measured** | The only computer with a finished, measured path that also takes the cameras and the disk. |
| **Orin Nano module on another board** | No | $644 ($627 to $750) | 25 ms, estimate | More money than the kit for the same chip. |
| **Yahboom Orin Nano kits** | No | $615 ($598 to $699) | 25 ms, estimate | NVIDIA's own kit is $160 cheaper. |
| **Seeed Super J3010 (Orin Nano 4 GB)** | No | $725 ($708 to $809) | Not known | Half the memory for more than the full kit costs. |
| **Chestnut board with your own graphics card** | No | $600 ($560 to $750) | Not known | Loose parts in a car, without cameras or disk. |
| **ADT-UT3G adapter with your own graphics card** | No | $550 ($450 to $700) | Not known | Like Chestnut, less finished. |
| **Mini PC with a separate graphics card (OCuLink)** | No | not known | Not known | Two boxes, two supplies and loose cables for what one Jetson does. |
| **Used laptop, RTX 3060** | No | $700 ($694 to $937) | 30 ms, estimate | You ruled out a laptop in the car. As a test tool, the RTX 4070 one here is better. |
| **Used MacBook Air M1 (or M2)** | No | $461 ($419 to $725) | 28 ms, estimate | Still a laptop in the car, and the wrong one for frost. |
| **Used Mac mini M1 (or M2)** | No | $470 ($435 to $509) | 28 ms, estimate | Mains power in a car for what the Jetson does on 12 V. |
| **Thunderbolt graphics box** | No | $549 ($300 to $549) | No | Doesn't connect to the 3X at all. |
| **Our own board under a Jetson module, or our own graphics dock** | No | not known | Not known | Costs more than the finished kit before the board is even made. |

Technical details:

| Option | Big model, details | Detector | Cameras | 1 TB disk | Link to the 3X |
|---|---|---|---|---|---|
| Jetson Orin Nano Super kit, 8 GB | 24.5 ms typical, 25.8 ms for 99 of 100, cable included, on a comma four. The larger Lebowski model: 37 ms | 110 pictures a second (YOLO11m, makers' figures) | USB cameras; five at once is untested. Four sockets share one USB 2 link, the USB-C has its own. Can't compress video in hardware | 1 TB disk goes inside if it is 80 mm long and has chips on one side | One USB 3 cable (A to C) to the 3X, with JetLink |
| Orin Nano module on another board | Same chip as the kit | 110 pictures a second (YOLO11m, makers' figures) | Depends on the board | 1 TB disk goes inside | One USB 3 cable (A to C) to the 3X, with JetLink |
| Yahboom Orin Nano kits | Same chip as the kit | 110 pictures a second (YOLO11m, makers' figures) | USB cameras; five at once is untested | 1 TB disk goes inside | One USB 3 cable (A to C) to the 3X, with JetLink |
| Seeed Super J3010 (Orin Nano 4 GB) | Nobody has shown the big model in 4 GB | About half the 8 GB one (estimate) | USB cameras; five at once is untested | 1 TB disk goes inside | One USB 3 cable (A to C) to the 3X, with JetLink |
| Chestnut board with your own graphics card | Should be fast enough, that card family is supported. No time found | Not used this way | No, and the 3X's port is gone | No | The 3X's USB port, comma's own software |
| ADT-UT3G adapter with your own graphics card | Same bridge chip as Chestnut. comma tried it on a 3X in May 2025 | Not used this way | No, and the 3X's port is gone | No | The 3X's USB port |
| Mini PC with a separate graphics card (OCuLink) | As the card. JetLink supports RTX 20 and newer | As the card | USB | 1 TB disk goes inside | One USB 3 cable (A to C) to the 3X, with JetLink |
| Used laptop, RTX 3060 | About 30 ms, from our own RTX 4070 laptop's 22 | Not looked up | USB | 1 TB disk goes inside | One USB 3 cable (A to C) to the 3X, with JetLink |
| Used MacBook Air M1 (or M2) | M1 iPad 25 ms and M1 Pro 31 ms were measured, this one wasn't | Not looked up | USB | Only outside | One USB 3 cable (A to C) to the 3X, with JetLink |
| Used Mac mini M1 (or M2) | As the M1 devices that were measured | Not looked up | USB | Only outside | One USB 3 cable (A to C) to the 3X, with JetLink |
| Thunderbolt graphics box | The 3X can't use Thunderbolt | No | No | No | None. Only behind a mini PC |
| Our own board under a Jetson module, or our own graphics dock | As the module | As the module | As designed | As designed | One USB 3 cable (A to C) to the 3X, with JetLink |

In the car:

| Option | Power | Parked | Size | Temperature | Weather |
|---|---|---|---|---|---|
| Jetson Orin Nano Super kit, 8 GB | 12 V directly (takes 9 to 20 V). 14 W driving | 0.3 W. The 3X wakes it, ready in about 27 s once set up, 45 to 100 s from cold | About 10 x 8 x 4 cm (estimate) | Rated 0 to 35 °C, with a fan | Fails the cold: an average January night here is about -11 °C. Start only above 0 °C, hand back to the 3X when hot |
| Orin Nano module on another board | 9 to 19 V on the Yahboom board. 14 W driving | Not checked | About as the kit | Depends on board and cooler | No weather rating found |
| Yahboom Orin Nano kits | 9 to 19 V. 14 W driving | Not checked | About as the kit | No rating found | No weather rating found |
| Seeed Super J3010 (Orin Nano 4 GB) | 12 to 19 V | Not checked | A small box | Rated -10 to 60 °C, with a fan | Covers a cool morning and a warm car, not an average January night (about -11 °C) |
| Chestnut board with your own graphics card | 12 V, about 100 W (estimate) | Off with the ignition | About a shoe box | No rating found. Card with fans | No weather rating found |
| ADT-UT3G adapter with your own graphics card | Needs its own supply | Off with the ignition | A bare board and a card | Bare board and a card with fans | Bare electronics: damp is a risk |
| Mini PC with a separate graphics card (OCuLink) | Two supplies, 150 W and more | PC sleep | Two boxes | Two boxes with fans | No weather rating found |
| Used laptop, RTX 3060 | Own battery | Laptop sleep, waking is fiddly | A laptop | Usually 5 or 10 to 35 °C | Battery and screen dislike cold and a hot car |
| Used MacBook Air M1 (or M2) | Own battery, USB-C | Laptop sleep | A thin laptop | Apple: 10 to 35 °C. No fan | Fails the cold: 10 °C is its limit |
| Used Mac mini M1 (or M2) | Mains only, so an inverter | Good sleep, the inverter doesn't sleep | 20 x 20 x 4 cm | Newer ones are rated 10 to 35 °C, this one not looked up | No weather rating found |
| Thunderbolt graphics box | Mains supply | No | A shoe box | Not looked up | No weather rating found |
| Our own board under a Jetson module, or our own graphics dock | As designed | As designed | As designed | As designed | As designed |

Prices and stock:

| Option | Available | Price note | Still to check |
|---|---|---|---|
| [Jetson Orin Nano Super kit, 8 GB](https://www.sparkfun.com/nvidia-jetson-orin-nano-developer-kit.html) | in stock. SparkFun, nothing ships before January 5. Used ones cost more | Kit with fan and mains supply. Your own disk: $0. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). | Timing on our 3X; A January morning and a July afternoon; Five cameras at once |
| [Orin Nano module on another board](https://www.cnx-software.com/2026/07/22/nvidia-increases-the-price-of-jetson-modules-and-devkits-by-up-to-101/) | in stock. From search summaries | Module $459, Yahboom board $129, case $22. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). |  |
| Yahboom Orin Nano kits | in stock. From search summaries | Cheapest kit. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). |  |
| [Seeed Super J3010 (Orin Nano 4 GB)](https://www.seeedstudio.com/reComputer-Super-Bundle.html) | unknown. Listed at Seeed, stock not shown | Box with 128 GB disk. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). |  |
| [Chestnut board with your own graphics card](https://comma.ai/shop/chestnut) | in stock | Board $249, used RX 7600 $237 to $275, supply and case (estimate). |  |
| [ADT-UT3G adapter with your own graphics card](https://www.newegg.com/p/3C6-06GK-01AS8) | short. Often sold out | Adapter $110 to $283, used card $237 to $275, supply (estimate). |  |
| [Mini PC with a separate graphics card (OCuLink)](https://computingforgeeks.com/mini-pc-prices/) | in stock | Barebone from $340 and a used card about $270, before memory, dock and supply. No total worked out. |  |
| [Used laptop, RTX 3060](https://www.ebay.com/sch/i.html?_nkw=gaming+laptop+rtx+3060&_sop=12) | used only | Asking prices, mostly Dell G15. |  |
| [Used MacBook Air M1 (or M2)](https://dealhunter.io/prices/apple-macbook-air-m1) | used only | M1 $380 to $430, M2 about $580. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). |  |
| [Used Mac mini M1 (or M2)](https://github.com/zoompilot/jetlink/blob/main/docs/mac-performance.md) | used only | M1 $435, M2 $509. Inverter not included. |  |
| Thunderbolt graphics box | in stock | From about $300 with a card, $549 used with an RTX 4060. |  |
| Our own board under a Jetson module, or our own graphics dock | unknown | The module alone is $459, more than the whole kit. |  |

### Tougher body: about $800 to $1,800

| Option | Verdict | Price | Big model | Why |
|---|---|---|---|---|
| **Seeed Super J3011 (Orin Nano 8 GB, boxed)** | Good | $825 ($655 to $937) | 25 ms, estimate | The kit with a better temperature rating, for about $370 more. |
| **Seeed Industrial J3011 (sealed Orin Nano 8 GB)** | Good | $1,055 ($938 to $1,139) | Not known | The body to buy if the kit fails in frost or heat. The software stays the same. |
| **Seeed Industrial J4012 (sealed Orin NX 16 GB)** | Good | $1,805 ($1,788 to $1,889) | Not known | Sealed body and video compression, for USB cameras. |
| **Advantech MIC-713 (sealed Orin Nano)** | Possible | $862 ($845 to $946) | Not known | Cheaper than Seeed's sealed box, but its data sheet couldn't be read. |
| **Other sealed Orin Nano boxes (Aetina, Arbor, EnGenius)** | Possible | not known | Not known | EnGenius has the widest heat rating, Arbor the best voltage range. |
| **Chestnut, ready to drive (RX 9060)** | Possible | $899 | Not known | Best if you only ever want the big model. It ends the camera and disk plan. |
| **Mini PC with RTX 4060 (ROG NUC 14 and others)** | Possible | $1,200 ($1,140 to $2,107) | 25 ms, estimate | As fast as the Jetson with more memory and power use. Only if other large models come. |
| **Seeed Super J4012 (Orin NX 16 GB)** | Possible | $1,505 ($1,438 to $1,643) | 25 ms, estimate | Buys video compression and memory for many cameras, not a faster big model. |
| **Seeed Super J4011 (Orin NX 8 GB)** | No | $1,105 ($903 to $1,189) | Not known | Pays for video compression only. |
| **comma four** | No | $999 | No | A second device, no added computing. |
| **Mini PC, Ryzen AI 9 HX 370** | No | $1,025 ($909 to $1,700) | No | Twice the Jetson's price and too slow for the big model. |
| **Mini PC, Ryzen 7 8845HS** | No | $991 ($938 to $1,469) | No | Dearer than the Jetson because of memory prices, and slower. |
| **Mini PC, Intel Panther Lake with Arc B390** | No | $1,556 ($1,539 to $2,540) | Not known | New and dear, and unproven with the big model. |
| **Desktop PC with Intel Arc B580** | No | not known | **39 ms, measured** | Listed as the yardstick: anything with weaker graphics is too slow. |
| **Used Intel NUC 11 with RTX 2060** | No | $949 ($815 to $1,530) | Not known | Dearer, hungrier and older than the Jetson. |
| **Used HP Z2 Mini G9 with RTX A2000** | No | $1,175 ($1,175 to $3,199) | Not known | An office PC that needs an inverter. |
| **New laptop, RTX 4060** | No | $1,044 | 25 ms, estimate | You ruled out a laptop in the car. |
| **New Mac mini M6 or M5 Pro** | No | $899 ($779 to $1,699) | Not known | Fast and quiet, but built for a wall socket. |
| **iPad Air M1** | No | not known | **25 ms, measured** | Fast enough, but no cameras or disk, and it can't live in the car. |
| **Qualcomm IQ-9075 board** | No | $900 ($720 to $1,240) | Not known | Months of our own work before the first picture. |
| **AAEON BOXER-8621AI (sealed Orin Nano)** | No | $1,330 ($1,313 to $1,414) | Not known | Dearer than Seeed's, and your disk doesn't fit. |

Technical details:

| Option | Big model, details | Detector | Cameras | 1 TB disk | Link to the 3X |
|---|---|---|---|---|---|
| Seeed Super J3011 (Orin Nano 8 GB, boxed) | Same chip at the same speed as the kit | 110 pictures a second (YOLO11m, makers' figures) | USB cameras; five at once is untested | 1 TB disk goes inside | One USB 3 cable (A to C) to the 3X, with JetLink |
| Seeed Industrial J3011 (sealed Orin Nano 8 GB) | 25 ms if it can run at the Super speed. Sold as the slower 40 TOPS version | 31 (derived) to 110 pictures a second, by speed | USB, two network sockets | 1 TB disk goes inside | One USB 3 cable (A to C) to the 3X, with JetLink |
| Seeed Industrial J4012 (sealed Orin NX 16 GB) | Perhaps 25 ms (estimate), slower if it can't use the Super speed | 103 pictures a second | USB, network. Compresses video | 1 TB disk goes inside | One USB 3 cable (A to C) to the 3X, with JetLink |
| Advantech MIC-713 (sealed Orin Nano) | As the Industrial J3011 | 31 (derived) to 110 pictures a second, by speed | USB, network | Yes, size not checked | One USB 3 cable (A to C) to the 3X, with JetLink |
| Other sealed Orin Nano boxes (Aetina, Arbor, EnGenius) | As the Industrial J3011 | 31 (derived) to 110 pictures a second, by speed | USB, network | Yes, size not checked | One USB 3 cable (A to C) to the 3X, with JetLink |
| Chestnut, ready to drive (RX 9060) | Made for the big models. An owner saw a slightly larger card only 3 to 9% busy. No time in ms found | Not used this way | No, and the 3X's port is gone | No | The 3X's USB port, comma's own software |
| Mini PC with RTX 4060 (ROG NUC 14 and others) | About 25 ms. Our RTX 4070 laptop needs 22 ms in the model | Not looked up | USB, several. Compresses video | 1 TB disk goes inside | One USB 3 cable (A to C) to the 3X, with JetLink |
| Seeed Super J4012 (Orin NX 16 GB) | About the same as the Nano: same memory speed, not measured | 103 pictures a second | USB cameras; five at once is untested. Compresses video | 1 TB disk goes inside | One USB 3 cable (A to C) to the 3X, with JetLink |
| Seeed Super J4011 (Orin NX 8 GB) | Not measured. Probably near the Nano's 25 ms, same memory speed | 53 pictures a second (derived, before the Super speed) | USB cameras; five at once is untested. Compresses video | 1 TB disk goes inside | One USB 3 cable (A to C) to the 3X, with JetLink |
| comma four | Not by itself, it needs Chestnut or JetLink too | As the 3X | Its own | No | Replaces the 3X |
| Mini PC, Ryzen AI 9 HX 370 | Too slow (estimate): its graphics are weaker than the Arc B580's 39 ms | Not looked up | USB, several. Compresses video | 1 TB disk goes inside | One USB 3 cable (A to C) to the 3X, with JetLink |
| Mini PC, Ryzen 7 8845HS | Too slow (estimate), weaker than the HX 370 | Not looked up | USB, several. Compresses video | 1 TB disk goes inside | One USB 3 cable (A to C) to the 3X, with JetLink |
| Mini PC, Intel Panther Lake with Arc B390 | Probably too slow: said to match an RTX 4050 at best, nobody has tried | Not looked up | USB. Compresses video | 1 TB disk goes inside | One USB 3 cable (A to C) to the 3X, with JetLink |
| Desktop PC with Intel Arc B580 | 39 ms, 99 of 100 within 44 ms, none over 50 | Not looked up | USB | 1 TB disk goes inside | One USB 3 cable (A to C) to the 3X, with JetLink |
| Used Intel NUC 11 with RTX 2060 | Not measured. RTX 20 is the oldest JetLink supports, 6 GB of graphics memory | Not looked up | USB, several | 1 TB disk goes inside | One USB 3 cable (A to C) to the 3X, with JetLink |
| Used HP Z2 Mini G9 with RTX A2000 | Not measured | Not looked up | USB, several | 1 TB disk goes inside | One USB 3 cable (A to C) to the 3X, with JetLink |
| New laptop, RTX 4060 | About 25 ms | Not looked up | USB | 1 TB disk goes inside | One USB 3 cable (A to C) to the 3X, with JetLink |
| New Mac mini M6 or M5 Pro | Not measured. An M5 Max needs 11 ms | Not looked up | USB | Only outside | One USB 3 cable (A to C) to the 3X, with JetLink |
| iPad Air M1 | 25.1 ms typical, 26.5 ms at worst | Not looked up | No | No | USB cable, JetLink app |
| Qualcomm IQ-9075 board | Nobody has tried | Not found | Many | Yes | Our own software |
| AAEON BOXER-8621AI (sealed Orin Nano) | 25 ms if it can run at the Super speed, not checked | 31 (derived) to 110 pictures a second, by speed | USB, network | No: takes only 42 mm disks | One USB 3 cable (A to C) to the 3X, with JetLink |

In the car:

| Option | Power | Parked | Size | Temperature | Weather |
|---|---|---|---|---|---|
| Seeed Super J3011 (Orin Nano 8 GB, boxed) | 12 to 19 V: engine start can dip below 12. 14 W driving | Not checked | A small box | Rated -10 to 60 °C, with a fan | Covers a cool morning and a warm car, not an average January night (about -11 °C) |
| Seeed Industrial J3011 (sealed Orin Nano 8 GB) | 12 to 24 V: engine start can dip below 12 | Not checked | 16 x 16 x 6 cm, 1.6 kg | Rated -20 to 60 °C, no fan, needs some moving air (0.7 m/s) | Covers an average January night and a warm car. Record cold is still below it |
| Seeed Industrial J4012 (sealed Orin NX 16 GB) | 12 to 24 V: engine start can dip below 12 | Not checked | 16 x 16 x 6 cm | Rated -20 to 60 °C, no fan, needs some moving air (0.7 m/s) | Covers an average January night and a warm car. Record cold is still below it |
| Advantech MIC-713 (sealed Orin Nano) | Not checked | Not checked | Not checked | No fan. Rating couldn't be read | No weather rating found |
| Other sealed Orin Nano boxes (Aetina, Arbor, EnGenius) | Aetina 12 to 24 V, Arbor AEC-2000 9 to 24 V | Not checked | Small boxes | Aetina AIE-CO31 -25 to 55 °C, EnGenius E5-NA08 -20 to 70 °C | Covers an average January night and a warm car. Record cold is still below it |
| Chestnut, ready to drive (RX 9060) | 12 V, planned for 100 W; an owner saw 25 to 30 W on the card | Off with the ignition. Bugs with engine start and remote start are open | About a shoe box | No rating found. 61 °C on an owner's card | No weather rating found |
| Mini PC with RTX 4060 (ROG NUC 14 and others) | Strong converter. The graphics alone can take up to 135 W | PC sleep, waking is fiddly | 27 x 18 x 6 cm, 2.6 kg (ROG NUC 14) | No rating found. Loud fans | No weather rating found |
| Seeed Super J4012 (Orin NX 16 GB) | 12 to 19 V, up to 40 W | Not checked | A small box | Rated -10 to 60 °C, with a fan. Seeed says the plainer one isn't stable at its top speed in heat | Covers a cool morning and a warm car, not an average January night (about -11 °C) |
| Seeed Super J4011 (Orin NX 8 GB) | 12 to 19 V | Not checked | A small box | Rated -10 to 60 °C, with a fan | Covers a cool morning and a warm car, not an average January night (about -11 °C) |
| comma four | From the car | As the 3X | Smaller than the 3X | Not looked up | As the 3X |
| Mini PC, Ryzen AI 9 HX 370 | 19 V converter | PC sleep | About 13 x 13 x 6 cm | No rating found | No weather rating found |
| Mini PC, Ryzen 7 8845HS | 19 V converter | PC sleep | About 13 x 13 x 6 cm | No rating found | No weather rating found |
| Mini PC, Intel Panther Lake with Arc B390 | 19 V converter | PC sleep | About 13 x 13 x 5 cm | No rating found | No weather rating found |
| Desktop PC with Intel Arc B580 | Mains supply | PC sleep | A desktop PC | Indoor PC | Not for a car |
| Used Intel NUC 11 with RTX 2060 | 19.5 V, 230 W supply: strong converter | PC sleep | 22 x 14 x 4 cm (estimate) | No rating found | No weather rating found |
| Used HP Z2 Mini G9 with RTX A2000 | 280 W supply, separate brick, from the mains: inverter | PC sleep | 22 x 21 x 7 cm, 2.4 to 3.1 kg | Not looked up | No weather rating found |
| New laptop, RTX 4060 | Own battery | Laptop sleep | A laptop | Usually 5 or 10 to 35 °C | Battery and screen dislike cold and a hot car |
| New Mac mini M6 or M5 Pro | Mains only, so an inverter | Good sleep, the inverter doesn't sleep | 13 x 13 x 5 cm | Apple: 10 to 35 °C | Fails the cold: 10 °C is its limit |
| iPad Air M1 | Own battery | Has to be opened for each drive | A tablet | Apple: use at 0 to 35 °C, don't leave it in a car | Can't stay in the car |
| Qualcomm IQ-9075 board | Not checked | Not checked | A board | No rating found | No weather rating found |
| AAEON BOXER-8621AI (sealed Orin Nano) | 12 to 24 V: engine start can dip below 12 | Not checked | Not found | Rated -15 to 60 °C, no fan, needs some moving air | Covers an average January night and a warm car. Record cold is still below it |

Prices and stock:

| Option | Available | Price note | Still to check |
|---|---|---|---|
| [Seeed Super J3011 (Orin Nano 8 GB, boxed)](https://www.seeedstudio.com/reComputer-Super-Bundle.html) | unknown. Listed at Seeed, stock not shown | $769 at Seeed, with a 128 GB disk. Micro Center lists it at $616, not available for pickup. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). | Sleep at 0.3 W; Engine start |
| [Seeed Industrial J3011 (sealed Orin Nano 8 GB)](https://www.seeedstudio.com/reComputer-Industrial-J3011-p-5682.html) | unknown. Listed at Seeed, stock not shown | $999 at Seeed, $899 at Hackster. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). | Whether it runs at the Super speed; Room under the seat; Engine start |
| [Seeed Industrial J4012 (sealed Orin NX 16 GB)](https://www.seeedstudio.com/reComputer-Industrial-J4012-p-5684.html) | unknown. Listed at Seeed, stock not shown | Seeed. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). | Engine start; JetLink's guide covers only the Orin Nano Super kit |
| Advantech MIC-713 (sealed Orin Nano) | unknown | $806 in a search summary. The shop page is gone, so the price may be old. | Temperature, voltage, speed |
| Other sealed Orin Nano boxes (Aetina, Arbor, EnGenius) | unknown. Ask a dealer | No prices found, sold through dealers. | Price, speed, stock |
| [Chestnut, ready to drive (RX 9060)](https://comma.ai/shop/chestnut) | in stock | comma's shop. | Whether it really runs on a 3X |
| Mini PC with RTX 4060 (ROG NUC 14 and others) | in stock | Refurbished $1,000, open box $1,140, new $1,399 and up. Plus a strong 12 V converter, cable, fuse and mount (estimate, $140 to $330). | Room under the seat |
| [Seeed Super J4012 (Orin NX 16 GB)](https://www.seeedstudio.com/reComputer-Super-Bundle.html) | unknown. Listed at Seeed, stock not shown | $1,449 at Seeed, the plainer J4012 $1,399. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). | JetLink's guide covers only the Orin Nano Super kit |
| [Seeed Super J4011 (Orin NX 8 GB)](https://www.seeedstudio.com/reComputer-Super-Bundle.html) | in stock | $1,049 at Seeed, $864 at Micro Center. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). | JetLink's guide covers only the Orin Nano Super kit |
| [comma four](https://comma.ai/shop) | in stock | New device. |  |
| [Mini PC, Ryzen AI 9 HX 370](https://www.starryhope.com/minipcs/processor/amd-ryzen-ai-9-hx-370/) | in stock | 32 GB. Barebones $599 to $695. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). |  |
| [Mini PC, Ryzen 7 8845HS](https://computingforgeeks.com/mini-pc-prices/) | in stock | 32 GB and 1 TB on December 3. Barebone $340. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). |  |
| [Mini PC, Intel Panther Lake with Arc B390](https://www.starryhope.com/minipcs/panther-lake-nuc-arc-b390-mini-pcs/) | short | Leaked and listed prices. The $699 barebone has weaker graphics. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). |  |
| [Desktop PC with Intel Arc B580](https://github.com/zoompilot/jetlink/blob/main/docs/linux-pc.md) | in stock | Not priced: far too big for the car. |  |
| [Used Intel NUC 11 with RTX 2060](https://www.ebay.com/shop/nuc11phki7?_nkw=nuc11phki7) | used only | eBay asking prices. Plus a strong 12 V converter, cable, fuse and mount (estimate, $140 to $330). |  |
| [Used HP Z2 Mini G9 with RTX A2000](https://www.ebay.com/shop/z2-mini-g9?_nkw=z2+mini+g9) | used only | eBay, most ask far more. Running auctions at $450 to $510. |  |
| New laptop, RTX 4060 | in stock | From. |  |
| [New Mac mini M6 or M5 Pro](https://www.macprices.net/2026/12/19/save-150-on-apples-m5-pro-mac-mini-now-1549-at-amazon-and-bh/) | in stock | M6 $779 to $899, M5 Pro $1,549 to $1,699. Inverter not included. |  |
| [iPad Air M1](https://github.com/zoompilot/jetlink/blob/main/docs/backends.md) | used only | Used price not looked up. |  |
| Qualcomm IQ-9075 board | short. Test boards for engineers | €610 to €1,050, turned into dollars roughly (estimate). |  |
| [AAEON BOXER-8621AI (sealed Orin Nano)](https://eshop.aaeon.com/ai-embedded-box-pc-nvidia-jetson-orin-nano-boxer-8621ai-jp511n-a1-1010.html) | unknown. Stock not looked up | Maker's shop, from a search summary, undated. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). | Super speed |

### No limit: $1,700 and up

| Option | Verdict | Price | Big model | Why |
|---|---|---|---|---|
| **Seeed Robotics J4012 with car-camera sockets (Orin NX 16 GB)** | First pick | $1,695 ($1,678 to $2,200) | 25 ms, estimate | With no limit, put the money into sealed cameras all around. They add more than a faster computer. |
| **Jetson AGX Orin 64 GB kit** | Possible | $2,678 ($1,974 to $3,639) | 13 ms, estimate | Only if we later run much larger models of our own. |
| **OnLogic Karbon 525 (sealed car PC with NVIDIA graphics)** | Possible | $5,403 | Not known | The toughest body there is, at twelve times the kit's price. |
| **Neousys Nuvo-9154GC (car PC with camera sockets)** | Possible | not known | Not known | Built for exactly this job, for company budgets. |
| **Neousys NRU-160 family (waterproof Orin Nano or NX)** | Possible | not known | Not known | The best body around the same chip, made for vehicles. Price unknown. |
| **Jetson AGX Orin 32 GB kit, older** | No | $2,051 ($1,789 to $2,635) | Not known | Nearly the price of the 64 GB one. |
| **Jetson AGX Thor kit** | No | $5,499 | Not known | Four times the detector speed with nothing to use it for. |
| **Mini PC, Ryzen AI Max+ 395 (Strix Halo)** | No | $2,600 ($2,340 to $4,230) | Not known | Pays for 64 GB and more of memory that driving doesn't need. |

Technical details:

| Option | Big model, details | Detector | Cameras | 1 TB disk | Link to the 3X |
|---|---|---|---|---|---|
| Seeed Robotics J4012 with car-camera sockets (Orin NX 16 GB) | About the same as the Nano, not measured | 103 pictures a second | Four car-grade cameras (GMSL2) and USB. Compresses video | 1 TB disk goes inside | One USB 3 cable (A to C) to the 3X, with JetLink |
| Jetson AGX Orin 64 GB kit | About half the Nano's time, from its detector speed. Not measured | 213 pictures a second | Many. Compresses video | 1 TB disk goes inside | One USB 3 cable (A to C) to the 3X, with JetLink |
| OnLogic Karbon 525 (sealed car PC with NVIDIA graphics) | Not measured, depends on the graphics module | Depends on the graphics module | USB, network. Compresses video | Yes | One USB 3 cable (A to C) to the 3X, with JetLink |
| Neousys Nuvo-9154GC (car PC with camera sockets) | Depends on the RTX card (up to 150 W) | Depends on the card | Four car-grade cameras (GMSL2), network. Compresses video | Yes | One USB 3 cable (A to C) to the 3X, with JetLink |
| Neousys NRU-160 family (waterproof Orin Nano or NX) | 25 ms if it can run at the Super speed, not checked | As the Orin Nano or NX inside | Car-camera or network sockets, by model | Not checked | One USB 3 cable (A to C) to the 3X, with JetLink |
| Jetson AGX Orin 32 GB kit, older | Not measured | 73 pictures a second (derived) | Many. Compresses video | 1 TB disk goes inside | One USB 3 cable (A to C) to the 3X, with JetLink |
| Jetson AGX Thor kit | JetLink's guide doesn't cover it | 455 pictures a second | Many. Compresses video | 1 TB disk goes inside | Not supported by JetLink today |
| Mini PC, Ryzen AI Max+ 395 (Strix Halo) | Not measured. The strongest built-in graphics, perhaps near the Arc B580's 39 ms | Not looked up | USB, several. Compresses video | 1 TB disk goes inside | One USB 3 cable (A to C) to the 3X, with JetLink |

In the car:

| Option | Power | Parked | Size | Temperature | Weather |
|---|---|---|---|---|---|
| Seeed Robotics J4012 with car-camera sockets (Orin NX 16 GB) | 24 V converter, listed at $21 to $90 (not in the price) | Not checked | A small box | Rated -20 to 60 °C at 25 W | Covers an average January night and a warm car. Record cold is still below it. The sealed cameras are what helps in rain and snow |
| Jetson AGX Orin 64 GB kit | Not checked, 15 to 60 W | Not checked | 11 x 11 x 7 cm | Kit rated 0 to 35 °C, with a fan | Fails the cold: an average January night here is about -11 °C |
| OnLogic Karbon 525 (sealed car PC with NVIDIA graphics) | 12 to 48 V with ignition timer | Follows the ignition by itself | Large and heavy | Rated -40 to 70 °C, no fan | Rated for any New Hampshire winter but the record. Of the computers here with NVIDIA graphics, the only one |
| Neousys Nuvo-9154GC (car PC with camera sockets) | 8 to 48 V with ignition sensing: the best range here | Follows the ignition | Large | Not read | No weather rating found |
| Neousys NRU-160 family (waterproof Orin Nano or NX) | Not checked | Not checked | Not found | Rated -25 to 70 °C, no fan, waterproof (IP66) | Covers an average January night and a warm car. Record cold is still below it |
| Jetson AGX Orin 32 GB kit, older | Not checked | Not checked | 11 x 11 x 7 cm | Not looked up | No weather rating found |
| Jetson AGX Thor kit | More than 60 W | Not checked | A large box | Not looked up | No weather rating found |
| Mini PC, Ryzen AI Max+ 395 (Strix Halo) | Strong converter, 100 W and more | PC sleep | Large mini PC | No rating found | No weather rating found |

Prices and stock:

| Option | Available | Price note | Still to check |
|---|---|---|---|
| [Seeed Robotics J4012 with car-camera sockets (Orin NX 16 GB)](https://files.seeedstudio.com/Bazaar/product_pdf/100026552.pdf) | unknown. Listed, stock not shown | The computer only. With five car-grade cameras see the camera project. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). | JetLink's guide covers only the Orin Nano Super kit |
| [Jetson AGX Orin 64 GB kit](https://sharpest.ai/sbc/jetson-agx-orin-64gb) | in stock | Used from $1,935, typically $2,622; list price $3,499. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). | JetLink's guide covers only the Orin Nano Super kit |
| [OnLogic Karbon 525 (sealed car PC with NVIDIA graphics)](https://www.onlogic.com/store/k525/) | in stock | OnLogic's own page, before options. | Which graphics module, and its speed |
| [Neousys Nuvo-9154GC (car PC with camera sockets)](https://www.neousys-tech.com/en/product/processor/gpu-computing/nvidia-rtx) | unknown. By quote | By quote only. | Price, temperature |
| [Neousys NRU-160 family (waterproof Orin Nano or NX)](https://www.neousys-tech.com/en/product/feature/gmsl-camera/nru-160-awp) | unknown. Through dealers | By quote only. | Price, voltage, speed |
| [Jetson AGX Orin 32 GB kit, older](https://www.ebay.com/shop/nvidia-jetson-agx-orin?_nkw=nvidia+jetson+agx+orin) | used only | Asking prices on eBay. The $700 I listed before came from one doubtful source. Plus cable, 12 V lead, fuse and mount (estimate, $39 to $140). | JetLink's guide covers only the Orin Nano Super kit |
| [Jetson AGX Thor kit](https://www.cnx-software.com/2026/07/22/nvidia-increases-the-price-of-jetson-modules-and-devkits-by-up-to-101/) | in stock. From a search summary | Kit. Modules alone $2,999 and $4,999. |  |
| [Mini PC, Ryzen AI Max+ 395 (Strix Halo)](https://computingforgeeks.com/ryzen-ai-max-395-mini-pc-comparison/) | in stock | 64 GB from about $2,400, 128 GB about $3,650 to $3,900. Plus a strong 12 V converter, cable, fuse and mount (estimate, $140 to $330). Framework lists 64 GB at $1,959, on pre-order. |  |

## Weather

- Average January night in Concord, NH: about -11 °C (12.9 °F). Average July afternoon: 28 °C (83 °F). National Weather Service.
- A closed car in the sun: air at 47 °C after an hour on days of 35 °C and more, dashboard 69 °C (San Diego and Arizona study). In another test, 71 °C at the windscreen but only 35 °C in the footwell. So the box goes low and never on the dash.
- The Jetson kit is rated 0 to 35 °C. Seeed's boxes: -10 to 60 °C with a fan, -20 to 60 °C sealed. OnLogic: -40 to 70 °C.
- Rule for any box: don't start below its limit, hand back to the 3X when hot. The 3X drives by itself meanwhile, on the small model.
- Snow melts off shoes: fix the box above the carpet, with cables leaving downward, and not where water collects. A fan also pulls in dust and damp air, a sealed box doesn't.
- A cold box in a warming, damp car can get wet inside. Start it once the cabin has warmed, not at once.
- More computing doesn't see through snow or a dirty lens. Whether the big model is better at night or in rain is unknown until the free test. Sensors for bad weather are a project of their own.

## Room for bad-weather sensors

From the sensors session.

- No recommended sensor needs a special box: no car-camera (GMSL) socket and no second disk slot. A cold rating counts more than sockets.
- LiDAR, last in the order: one ordinary network socket, about 22 Mbit/s for a Livox Mid-360 and 50 for a HAP (estimate), up to 23 GB an hour if all of it is kept.
- Heat camera: one USB 2 connection, up to about 130 Mbit/s uncompressed. The Jetson kit's four USB-A sockets share one USB 2 link, so it can't run beside three webcams there: it or the webcams go on the USB-C socket.
- Added radars: one USB adapter with only those radars on it. Nothing goes on the car's own CAN.
- With every sensor the four USB-A sockets are full. More webcams need a hub with its own power on the USB-C socket.
- Computing: no separate model for rain, snow or night is planned. The heat camera needs one small detector pass, shared with the webcams (not measured). A LiDAR detector doesn't fit beside the big model on the Orin Nano: 39 ms published for a small one. Simple geometry on the processor does.
- Power: about 30 W on the 12 V feed beside the Jetson, up to 45 W at start. It comes from the fuse block, not from the Jetson.

## Still unchecked

- Is the big model better on our own drives, at night and in rain? Free to test, and it decides everything.
- JetLink's timing on our 3X, beside our own processes. The 25 ms were measured on a comma four.
- The kit on a January morning and in a hot car. I found no test of either.
- Whether the sealed Industrial J3011 runs at the Super speed. Ask Seeed before buying.
- Whether an Orin NX or AGX works with JetLink. Its guide covers only the Orin Nano Super.
- Engine start: Seeed's boxes want at least 12 V, the kit 9 V. The car's dip hasn't been measured.
- The back of your Micron 2400 disk: it must be flat, without chips. It is listed as one-sided.
- Prices from search summaries and eBay asking prices. Check again on the day. No sold prices were found.
- Watts in the car are known only for the Jetson kit. Others show none.

## Sources

Each option links to its price or timing. Also: [Concord's climate normals](https://www.weather.gov/media/gyx/climo/connormals.pdf), [hot cars, UC San Diego](https://today.ucsd.edu/story/hot_cars_can_hit_life_threatening_levels_in_approximately_one_hour), [footwell and windscreen temperatures](https://www.mdpi.com/2673-4591/125/1/15), [kit rated 0 to 35 °C](https://forums.developer.nvidia.com/t/jetson-orin-nano-series-operating-temperature-range/370485), [detector speeds](https://edgeaistack.ai/benchmarks/jetson-orin-nano-super/yolo11/m/), [Q6A at 83 to 98 ms](https://huggingface.co/Xylolabs/openpilot-QCS6490), [Q6A at 29 ms](https://huggingface.co/karelnagel/openpilot-big-npu), [phone temperatures, Apple](https://support.apple.com/en-us/118431), [JetLink](https://github.com/zoompilot/jetlink).

Prices without a link, and many others, come from search summaries. Written by `whiskers-lab\compute\compute_options.py`: change it there, not here.
