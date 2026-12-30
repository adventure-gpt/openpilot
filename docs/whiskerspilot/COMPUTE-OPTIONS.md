# Every computer we compared

As of 2026-12-30. **Nothing ordered, nothing to order without Bryan's word.** Written for the Engineering projects page; the same rows as data are in `COMPUTE-OPTIONS.json`. The reasons behind them: [COMPUTE.md](COMPUTE.md).

## The answer

**The Jetson Orin Nano Super is still the one to aim for, but which box it comes in depends on a cold morning.** The $399 kit is rated for 0 to 35 °C. The same chip in a Seeed box costs $616 to $999 and is
rated down to -10 or -20 °C. None of the 45 options does the same job for less.

| Budget | Pick | What you get | What you don't |
|---|---|---|---|
| **$0** | Big model on our recorded drives, at home | Whether the big model is worth buying anything for | Nothing in the car |
| **$0, if you have an iPhone 15 Pro or newer** | JetLink's phone app, as a trial | The big model on a real road; 14 ms on an iPhone 18 Pro | Cameras, disk. Your phone is busy |
| **about $455, cheapest useful and best value** | **Orin Nano Super kit** and your spare 2 TB disk | Big model, sign camera, USB cameras, 118 hours of storage | A rating for winter or a hot car; compressing video |
| **about $670 to $1,055, weather pick** | The same chip in a **Seeed box**: Super J3011 (-10 to 60 °C) or Industrial J3011 (-20 to 60 °C, no fan) | The same, in a closed box | Nobody has published the big model's time on these boxes |
| **about $1,560 and up** | Orin NX 16 GB, Seeed Super J4012 | Compresses video from many cameras | Hardly more speed |
| **No limit, about $3,550** | AGX Orin 64 GB | Room for every camera at once | Its kit is rated 0 to 35 °C too |
| **$899, only the big model** | Chestnut, ready to drive | Plenty of speed | Cameras and disk; comma doesn't list the 3X |

Totals add about $56 for cable, 12 V lead, fuse and mount, as in COMPUTE.md, and count the disk as $0.

**Buy the kit or the Seeed box?** If it has to work this winter without a test, the box. Otherwise the kit: in a warm car it does everything, and below 0 °C or when hot the 3X drives alone as it does today.
A logger or cheap thermometer under the seat for a week in January answers it before any money is spent.

## Your 2 TB disk

It is a spare, unused one, not the desktop's drive D: (Bryan, 2026-12-30). It goes into the Jetson as the car's buffer, so no small disk is needed. **It is expected to fit; the exact model still has to confirm it:**
NVMe and not SATA, 80 mm long at most, chips on one side only, no tall heatsink. A photo of both sides is enough.

It does **not** fit the Dragon Q6A (30 mm) or AAEON's sealed Jetson (42 mm). Seeed's boxes take 80 mm and come with a 128 GB disk in that slot, which yours would replace.

## Weather

The computer works in the cabin, so rain and snow reach it only as wet shoes and condensation. Heat and cold are what count.

| | What happens | What it means for the computer |
|---|---|---|
| **Winter night** | Average January low in Concord, NH is about 13 °F (-11 °C). A parked car ends up near that | Below the rating of the kit (0 °C), of the Super box (-10 °C) by a little, and of most mini PCs. Only the sealed boxes cover it. On the coldest nights not even -20 °C is enough |
| **Summer sun** | A cabin can heat up by about 40 °F in an hour, so past 100 °F (38 °C) | Above the 35 °C of the kit, phones, Macs and mini PCs. Under the seat is the coolest place; the footwell was not measured |
| **Rain, snow, slush** | Wet floor under the seat, damp air on cold metal | Raise it off the carpet, connectors sideways. A fan pulls damp air through an open board, a sealed box doesn't |
| **Night** | Nothing for the computer | It is the camera that decides. More computing doesn't make a dark picture brighter |
| **Bad weather needs more computing?** | Extra models for rain or snow run beside the big model | The Orin Nano has limited spare time beside it, not measured. AGX Orin has clearly more |

**Ways to make the cheap kit survive:** don't start below 0 °C, let it warm up with the cabin, stop when hot. The Orin Nano chip itself is rated -25 to 105 °C, so the board and the disk around it set the limit.
Outside the rating it may still work, but nobody promises it.

**What is rated for a New Hampshire winter (-20 °C or lower):** Seeed Industrial J3011, Neousys NRU-160 (-25 °C), vehicle PCs such as Arestech (-40 °C, too slow for the big model).

## All 45 options

**Big model:** the whole answer has to arrive within 46 ms. "Measured" is somebody's real run, not on our 3X. "Estimate" is mine. "Unknown" means nobody published it.
Times on phones, Macs and laptops are for the model alone; the cable adds about 8 ms.
**Detector:** pictures a second in one common test (YOLO11m), from makers' tables. "Not checked" means I haven't looked, "not found" that I looked and found nothing. A dash means it doesn't apply or isn't known.
Bold names are the ones with a place in the budget table, for tests or to watch.

### Jetson

| Option | New | Used | Big model | How known | Detector | Cameras | 2 TB disk | Verdict |
|---|---|---|---|---|---|---|---|---|
| **Jetson Orin Nano Super kit, 8 GB** | $399 | $425 asked: no bargain | 25 ms | measured | 110 | USB, about five; can't compress video | Yes, inside, 80 mm, chips on one side | Best value by far. The weak point is its temperature rating |
| **Same chip, boxed: Seeed reComputer Super J3011** | $616 to $797 | not looked up | about 25 ms | estimate | 110 | USB; four ribbon cameras | Yes, 80 mm | The kit's weather-ready brother. Buy this one if the kit fails in the cold |
| **Same chip, sealed: Seeed Industrial J3011** | $899 to $999 | not looked up | 25 ms only if it runs at Super speed | estimate | 31 to 110 | USB, two network sockets | Yes, 80 mm | Toughest Orin Nano: tested for shaking and shocks. Sold as the slower 40 TOPS version |
| Same chip, sealed: Advantech MIC-713 | $806 | not looked up | 25 ms only if it runs at Super speed | estimate | 31 to 110 | USB | not checked | Alternative to the Seeed |
| Bare Orin Nano module on another board | $459 + $129 | not looked up | about 25 ms | estimate | 110 | depends on the board | depends on the board | Dearer than the kit. Useful later: the kit's own module may move to a better board |
| **Jetson Orin NX 16 GB: Seeed reComputer Super J4012** | $1,503 to $2,222 | module alone $750 to $850 | about 25 ms | estimate | 103 | USB, and it compresses video; car cameras with the right board | Yes, 80 mm | Memory and video, hardly more speed: same detector result as the Nano |
| Jetson Orin NX 8 GB: Seeed Super J4011 | $864 | not looked up | not known, about 25 ms at best | unknown | 53 | USB, compresses video | Yes, 80 mm | Between two chairs: Nano memory at twice the price |
| **Jetson AGX Orin 64 GB kit** | $3,499 | 64 GB $1,999 refurbished; 32 GB $2,300, one doubtful guide says $700 to $1,050 | about half the Nano's time | estimate | 213 | Many, compresses video | Yes | Real headroom for every camera at once |
| Jetson AGX Thor kit | $5,499 | none seen | not known | unknown | 455 | Many | Yes | Pointless here |
| Older Jetson Xavier NX | module $899 | $190 to $425 | not supported by JetLink | unknown | - | USB, ribbon | Yes | Cheap for a reason: skip |
| Same chip, sealed: AAEON BOXER-8621AI | $1,274 | not looked up | 25 ms only if it runs at Super speed | estimate | 31 to 110 | USB | **No:** takes 42 mm disks only | A trap: your disk doesn't fit |
| Waterproof Orin Nano or NX: Neousys NRU-160 family | on request | not looked up | 25 ms only if it runs at Super speed | estimate | 31 to 110 | Car cameras or network cameras | not checked | Made for vehicles, priced for companies |

| Option | Link to the 3X | Power and cooling | Size | Asleep | Rated for | Availability |
|---|---|---|---|---|---|---|
| Jetson Orin Nano Super kit, 8 GB | USB cable, JetLink | 14 to 20 W; 9 to 20 V; fan | about 10 x 8 x 4 cm, open board | 0.3 W, the 3X wakes it | 0 to 35 °C | In stock at SparkFun Dec 30, ships from Jan 5; Seeed $449 |
| Same chip, boxed: Seeed reComputer Super J3011 | USB cable, JetLink | as the kit; 12 to 19 V; fan | 13 x 12 x 6.6 cm, closed | not tested | -10 to 60 °C | Micro Center: no pickup shown; Seeed lists it. Seeed announced price rises |
| Same chip, sealed: Seeed Industrial J3011 | USB cable, JetLink | 12 to 24 V; no fan | 15.9 x 15.5 x 5.7 cm, 1.6 kg | not tested | -20 to 60 °C with some moving air | Listed at Seeed $999; Hackster $899 |
| Same chip, sealed: Advantech MIC-713 | USB cable, JetLink | no fan | not found | not tested | not checked | Maker's shop, undated |
| Bare Orin Nano module on another board | USB cable, JetLink | 9 to 19 V (Yahboom) | like the kit | not tested | chip -25 to 105 °C, board not checked | Listed |
| Jetson Orin NX 16 GB: Seeed reComputer Super J4012 | USB cable, JetLink | up to 40 W; 12 to 19 V; fan | 13 x 12 x 6.6 cm | not tested | -10 to 60 °C | Listed at Seeed and OpenELAB |
| Jetson Orin NX 8 GB: Seeed Super J4011 | USB cable, JetLink | 12 to 19 V; fan | 13 x 12 x 6.6 cm | not tested | -10 to 60 °C | Micro Center listing |
| Jetson AGX Orin 64 GB kit | USB cable, JetLink | 15 to 60 W | bigger, not checked | not tested | 0 to 35 °C | Kit was out of stock at NVIDIA in July |
| Jetson AGX Thor kit | JetLink lists only Orin | above 60 W | large | not tested | not checked | Out of stock at NVIDIA in July |
| Older Jetson Xavier NX | own software needed | not checked | small | not tested | not checked | Used only |
| Same chip, sealed: AAEON BOXER-8621AI | USB cable, JetLink | 12 to 24 V; no fan | not found | not tested | -15 to 60 °C with some moving air | Maker's shop, undated |
| Waterproof Orin Nano or NX: Neousys NRU-160 family | USB cable, JetLink | no fan; input not checked | not found | not tested | -25 to 70 °C | On request |

### Graphics card on the 3X's own port

| Option | New | Used | Big model | How known | Detector | Cameras | 2 TB disk | Verdict |
|---|---|---|---|---|---|---|---|---|
| **comma Chestnut, ready to drive (RX 9060)** | $899 | not looked up | well under 50 ms | estimate | - | No | No | Best if you only ever want the big model |
| Chestnut board with your own card | $249 + card | RX 7600 about $240 to $275 | under 50 ms | estimate | - | No | No | About $600 in the end, and loose parts in a car |
| ADT-UT3G adapter with your own card | $110 to $283 + card | as above | under 50 ms | estimate | - | No | No | Same idea, less finished |
| USB4 or Thunderbolt graphics box | from about $300 with a card | $549 seen with RTX 4060 | does not work on the 3X | unknown | - | No | No | Only as an add-on to a mini PC |

| Option | Link to the 3X | Power and cooling | Size | Asleep | Rated for | Availability |
|---|---|---|---|---|---|---|
| comma Chestnut, ready to drive (RX 9060) | Takes the only port; the 3X is not on comma's list | 25 to 30 W seen in use with a slightly larger card; comma's kit plans for about 100 W | box with a full card | switched with the car | not found | Ships in 4 to 12 weeks, 30 days to return |
| Chestnut board with your own card | Takes the only port | card rating plus supply | loose parts | switched with the car | not found | Ships in 2 to 6 weeks |
| ADT-UT3G adapter with your own card | comma showed this one on a 3X in 2025 | card rating plus supply | loose parts | switched with the car | not found | Often sold out |
| USB4 or Thunderbolt graphics box | The 3X has no Thunderbolt: needs a mini PC in between | 100 W and more | large | no | not found | Many |

### Mini PCs and desktops

| Option | New | Used | Big model | How known | Detector | Cameras | 2 TB disk | Verdict |
|---|---|---|---|---|---|---|---|---|
| Intel N100 or N150 mini PC | $285 to $340 | not looked up | too slow | estimate | - | USB, compresses video | Yes in most | Cameras and storage only |
| Intel N305 mini PC | $360 without memory | not looked up | too slow | estimate | - | USB, compresses video | Yes in most | As above |
| Vehicle PC with N97 or N305 (Arestech, Teguar, Arbor) | $599 to $1,323 | not looked up | too slow | estimate | - | USB, compresses video | Usually | The best body for a car, with too little brain |
| Ryzen AI 9 HX 370 mini PC (Radeon 890M) | $870 to $1,560 | not looked up | too slow | estimate | - | USB, compresses video | Yes | Dearer and slower than the Jetson |
| Intel Panther Lake mini PC | $559 without memory, $1,039 to $1,429 complete | not looked up | too slow | estimate | - | USB, compresses video | Yes | As above |
| Ryzen AI Max+ 395 mini PC, 64 to 128 GB | $1,959 to $4,000 | not looked up | not known | unknown | - | USB, compresses video | Yes | Bought for memory, which this job doesn't need |
| PC with Intel Arc B580 card | card price not looked up | not looked up | 39 ms | measured | - | USB, compresses video | Yes | Yardstick: a full card, slower than the Jetson |
| Mini PC with RTX 4060 (ASUS ROG NUC 14) | $1,399 and up | $1,000 refurbished | about 25 ms | estimate | - | USB, compresses video | Yes | Fast and open, but hungry |
| Used small workstation with RTX A2000 (HP Z2 Mini G9, Lenovo P340) | not looked up | $450 to $1,300 | not known, may fit | unknown | - | USB, compresses video | Yes | Cheapest NVIDIA PC, awkward to power in a car |

| Option | Link to the 3X | Power and cooling | Size | Asleep | Rated for | Availability |
|---|---|---|---|---|---|---|
| Intel N100 or N150 mini PC | USB cable, own software | 12 V, 12 to 25 W (MINIX) | palm size | with work | 0 to 35 °C (Gigabyte), 0 to 50 °C (MINIX, no fan) | Many |
| Intel N305 mini PC | USB cable, own software | not measured | palm size | with work | not checked | Listed |
| Vehicle PC with N97 or N305 (Arestech, Teguar, Arbor) | USB cable, own software | 9 to 48 V with ignition wire (Arestech); no fan | small box | built in | -40 to 70 °C (Arestech) | Distributors; Arestech without a price |
| Ryzen AI 9 HX 370 mini PC (Radeon 890M) | JetLink (new) | not checked | palm size | with work | not checked | Listed |
| Intel Panther Lake mini PC | JetLink (new) | not checked | palm size | with work | not checked | Listed |
| Ryzen AI Max+ 395 mini PC, 64 to 128 GB | JetLink (new) | not checked | shoebox | with work | not checked | Listed; some pre-order |
| PC with Intel Arc B580 card | JetLink | full graphics card | desktop | no | not checked | Many |
| Mini PC with RTX 4060 (ASUS ROG NUC 14) | JetLink | graphics alone up to 135 W, fans | 27 x 18 x 6 cm, 2.6 kg | with work | not checked | Newegg refurbished |
| Used small workstation with RTX A2000 (HP Z2 Mini G9, Lenovo P340) | JetLink | 280 W supply from the mains | 22 x 21 x 7 cm | with work | not checked | eBay, some at auction |

### Laptops

| Option | New | Used | Big model | How known | Detector | Cameras | 2 TB disk | Verdict |
|---|---|---|---|---|---|---|---|---|
| **Your laptop (RTX 4070)** | $0 | - | 22 ms in the model alone | measured | - | USB, compresses video | Outside or its slot | Ruled out for the car by you. Good for tests at home |
| Used laptop with RTX 3060 | - | $694 to $700 | about 30 ms | estimate | - | USB, compresses video | Yes | Works, but you don't want a laptop in the car |
| Used ThinkPad P15 or P1 with RTX A2000 | - | $495 to $719 | not known, may fit | unknown | - | USB, compresses video | Yes | As above |
| Used laptop with RTX 3050 | - | $355 to $670 | not known, some have only 4 GB | unknown | - | USB, compresses video | Yes | As above |

| Option | Link to the 3X | Power and cooling | Size | Asleep | Rated for | Availability |
|---|---|---|---|---|---|---|
| Your laptop (RTX 4070) | JetLink | own battery | laptop | fiddly | not checked | Here |
| Used laptop with RTX 3060 | JetLink | own battery, fans | laptop | fiddly | not checked | eBay, Back Market |
| Used ThinkPad P15 or P1 with RTX A2000 | JetLink | own battery, fans | laptop | fiddly | not checked | eBay |
| Used laptop with RTX 3050 | JetLink | own battery, fans | laptop | fiddly | not checked | eBay |

### Apple and phones

| Option | New | Used | Big model | How known | Detector | Cameras | 2 TB disk | Verdict |
|---|---|---|---|---|---|---|---|---|
| **iPhone 18 Pro** | $0 if it is yours | - | 14 ms | measured | - | No | No | Cheapest way to feel the big model on a road |
| Android with Snapdragon 8 Gen 3 (Galaxy S24 Ultra) | - | about $390, old listing | 33 ms | measured | - | No | No | Experimental. Heat is unknown |
| Used MacBook Air M1 | - | $380 to $430 | 25 to 31 ms on an M1 iPad and an M1 Pro | measured on relatives | - | USB, compresses video | Outside only | Quiet and quick, still a laptop |
| Mac mini M6, or used M1 | $779 to $899 | $435 (M1) | M1 about 30 ms | estimate | - | USB, compresses video | Outside only | No 12 V, no sleep with the car |

| Option | Link to the 3X | Power and cooling | Size | Asleep | Rated for | Availability |
|---|---|---|---|---|---|---|
| iPhone 18 Pro | USB cable, app must stay open | own battery; charging through the 3X can restart it | phone | no | 0 to 35 °C | If you have a 15 Pro or newer |
| Android with Snapdragon 8 Gen 3 (Galaxy S24 Ultra) | USB through a hub with its own power | hub and charger | phone | no | not checked | Swappa |
| Used MacBook Air M1 | JetLink | own battery, no fan | thin laptop | no, kept awake | 10 to 35 °C | Swappa, Back Market |
| Mac mini M6, or used M1 | JetLink | needs mains power, so an inverter | 13 cm square (newer ones) | no | 10 to 35 °C | Amazon, Apple |

### Small boards

| Option | New | Used | Big model | How known | Detector | Cameras | 2 TB disk | Verdict |
|---|---|---|---|---|---|---|---|---|
| **Radxa Dragon Q6A (Qualcomm QCS6490)** | $199 to $250 in the US | not looked up | 83 to 98 ms; 29 ms with one special program | measured | - | USB (one fast socket), ribbon; compresses video | Only 30 mm disks: not yours | Watch it: the fast program is no longer public |
| Rubik Pi 3 (same chip) | $299 | not looked up | as the Q6A | estimate | - | USB, ribbon; compresses video | not checked | Dearer twin of the Q6A |
| Qualcomm IQ-9075 kit | €610 to €1,050 | not looked up | nobody has tried | unknown | - | Many | not checked | A sample for engineers |
| Raspberry Pi 5, 2 or 4 GB | $78 to $110 | not looked up | no | estimate | - | USB | With an extra board | Storage only |
| Pi 5 8 GB with AI HAT+ (Hailo-8) | $285 to $290 | not looked up | no | estimate | 55 | USB, ribbon | Competes for the same slot | Detector at half the Jetson's speed |
| Pi 5 8 GB with AI HAT+ 2 (Hailo-10H) | $375 to $405 | not looked up | no | estimate | 70 | USB, ribbon | Competes for the same slot | Costs a Jetson, does less |
| RK3588 board (Orange Pi 5 Plus 16 GB, Radxa Rock 5B+) | $150 to $435 | $398 asked (8 GB) | no | estimate | 17 | USB, ribbon; compresses video | Yes in most | Slowest detector here |

| Option | Link to the 3X | Power and cooling | Size | Asleep | Rated for | Availability |
|---|---|---|---|---|---|---|
| Radxa Dragon Q6A (Qualcomm QCS6490) | USB cable, own software | 2 to 10 W; 12 V over USB-C | 8.5 x 5.6 cm | not tested | not found | Ameridroid lists both sizes |
| Rubik Pi 3 (same chip) | own software needed | not checked | small | not tested | not found | Maker's shop; Arrow sold out |
| Qualcomm IQ-9075 kit | own software needed | not checked | large | not tested | not found | European shops |
| Raspberry Pi 5, 2 or 4 GB | USB cable, own software | 5 V, a few watts | credit card | with work | not checked | List price, October |
| Pi 5 8 GB with AI HAT+ (Hailo-8) | USB cable, own software | 6.5 W for the chip board | credit card, stacked | with work | AI board 0 to 50 °C | List price, October |
| Pi 5 8 GB with AI HAT+ 2 (Hailo-10H) | USB cable, own software | a few watts more | credit card, stacked | with work | AI board 0 to 50 °C | Listed |
| RK3588 board (Orange Pi 5 Plus 16 GB, Radxa Rock 5B+) | USB cable, own software | not checked | credit card and up | with work | 0 to 50 °C (Rock 5B+) | Prices all over the place |

### Add-on chips and own boards

| Option | New | Used | Big model | How known | Detector | Cameras | 2 TB disk | Verdict |
|---|---|---|---|---|---|---|---|---|
| Hailo-8 card | $169 to $200 | not looked up | no | estimate | 55 | needs a computer | takes the disk's slot | Helps only a computer without its own AI chip |
| DEEPX DX-M1 or MemryX MX3 card | $80 to $190 | not looked up | no | estimate | - | needs a computer | takes the disk's slot | DEEPX beat Hailo-8 in one test. Same limits |
| Google Coral | $60 to $140 | - | no | estimate | - | needs a computer | USB or slot | Skip |
| Own circuit board under a Jetson | $459 module + board | not looked up | about 25 ms | estimate | - | what we draw | what we draw | Costs more than the kit, and every fault is ours |
| comma four | $999 | - | no | estimate | - | Its own three | No | Not more computing for the 3X |

| Option | Link to the 3X | Power and cooling | Size | Asleep | Rated for | Availability |
|---|---|---|---|---|---|---|
| Hailo-8 card | none by itself | 2.5 to 8 W | M.2 card | - | -40 to 85 °C if cooled | Listed |
| DEEPX DX-M1 or MemryX MX3 card | none by itself | about 6 to 8 W | M.2 card | - | not checked | Listed |
| Google Coral | none by itself | small | stick or card | - | not checked | Running out: Mouser marks it end of life |
| Own circuit board under a Jetson | USB cable, JetLink | what we draw | smallest | what we draw | chip -25 to 105 °C | Weeks to months |
| comma four | a second device | - | small | - | not checked | comma |

## Measured, in order

| Machine | Big model, middle value | Slow ones (1 in 100) | Includes the cable |
|---|---|---|---|
| MacBook with M5 Max | 11 ms | - | No |
| iPhone 18 Pro | 14 ms | - | No |
| Our laptop, RTX 4070 | 22.4 ms | 27 ms | No |
| **Jetson Orin Nano Super** | **24.5 ms** | **25.8 ms** | **Yes, with a comma four** |
| iPad Air M1 | 25 ms | 26.5 ms at worst | No |
| Radxa Dragon Q6A, special program | 29 ms | - | No, recorded drives |
| MacBook Pro M1 Pro | 30 ms | 33 to 35 ms | No |
| Snapdragon 8 Gen 3 phone | 33 ms | - | No |
| Intel Arc B580 card | 39 ms | 44 ms | Not stated |
| Dragon Q6A, normal tools | 83 to 98 ms | - | No |

Everything else on this page is an estimate or unknown.

## Still to check

1. **The disk's exact model.**
2. **Temperature under the passenger seat,** a week in January and once in summer sun.
3. **Do Seeed's boxes run at full "Super" speed under the big model,** and do they sleep and wake with the 3X like the kit? JetLink describes the kit only. The Industrial one is sold at the slower rating.
4. **Seeed's real price and delivery** on the day: shops differ by hundreds of dollars and Seeed announced rises.
5. **Does the big model drive better at all?** The free test at home.
6. **The Jetson with our 3X:** not tried. Neither is the cable, or five cameras at once.
7. **Size and heat of the options marked "not checked".** Only worth it if one of them becomes a candidate.

## Sources added for this page

Prices and sources of the first round are in [COMPUTE.md](COMPUTE.md#sources). New ones, from search summaries unless marked (read):

- Jetson: [Orin Nano chip -25 to 105 °C](https://plink-ai.com/uploads/20260529/0cf0a3910f554335f1b5138246b1775f.pdf), [AGX kit 0 to 35 °C](https://forums.developer.nvidia.com/t/jetson-agx-orin-developer-kit-operating-temperature-range/297607),
  Seeed's own pages for [Super](https://www.seeedstudio.com/reComputer-Super-Bundle.html) and Industrial (read), [Super J3011 at Micro Center](https://www.microcenter.com/product/711326/seeed-studio-recomputer-super-j3011-advanced-edge-ai-computer-with-nvidia-jetson-orin-nano),
  [J4012 at OpenELAB](https://openelab.com/products/seeed-studio-recomputer-super-j4012), [AAEON price](https://eshop.aaeon.com/ai-embedded-box-pc-nvidia-jetson-orin-nano-boxer-8621ai-jp511n-a1-1010.html) and [its datasheet](https://shop.bressner.de/datenblatt/BOXER-8621AI-Datasheet.pdf),
  [Neousys NRU-160](https://www.neousys-tech.com/en/product/feature/gmsl-camera/nru-160-awp), [used AGX Orin](https://www.ubbcentral.com/store/item/NVIDIA-Jetson-AGX-Orin-64GB-Developer-Kit-Used-Wiped-Reflashed-Unit-Only_407349098851.html)
- PCs: [Arestech](https://things-embedded.com/us/arestech/cb-2200-2250/), [Teguar](https://teguar.com/product/tb-6145/), [Arbor](https://westwardsales.com/arbor-sb-244-1n97-industrial-fanless-pc), [Ryzen AI Max+ 395](https://storagediskprices.com/ryzen-ai-max-395-mini-pc/),
  [Panther Lake](https://www.gsmgotech.com/2026/12/chuwi-unibox-pro-358h-mini-pc-launches.html), [ROG NUC](https://rog.asus.com/us/desktops/mini-pc/rog-nuc/spec/), [HP Z2 Mini](https://www.ebay.com/shop/hp-z2-mini?_nkw=hp+z2+mini), [N150](https://gigabyte.com/Mini-PcBarebone/GB-BTIP-N150/sp)
- Small boards: [Dragon Q6A power](https://smarthomecircle.com/radxa-dragon-q6a-best-alternative-to-the-raspberry-pi-5), [Rubik Pi 3](https://www.thundercomm.com/product/rubik-pi/), [AI HAT+ 2](https://pip-assets.raspberrypi.com/categories/1319-raspberry-pi-ai-hat-2/documents/RP-009655-MM-6-raspberry-pi-ai-hat-plus-2-product-brief.pdf),
  [Rock 5B+](https://dl.radxa.com/rock5/5b%2B/docs/rad-doc-0114_radxa_rock5bp_product_brief__revision_1.2_gd4f9b5b.pdf), [Hailo-8](https://hailo.ai/hailo-files/hailo-8-m-2-key-m-et-datasheet-en/)
- Weather: [Concord, January](https://www.weather.gov/media/gyx/climo/CONNormal01.pdf), [parked cars in the sun](https://www.eurekalert.org/news-releases/524108). That a parked car cools to the outside temperature overnight is general knowledge
