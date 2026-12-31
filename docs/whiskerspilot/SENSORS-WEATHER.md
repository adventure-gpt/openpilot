# Sensors beyond cameras, and bad weather

Research of 2026-12-30 for the 2020 Sonata with the comma 3X. **Nothing was bought, built or connected, and nothing gets ordered until Bryan says so.** No new sensor on this page steers or brakes: each one
records, shows or warns. Prices are from that day, before shipping, tax and duty, and mostly come from search results because many shops refuse to be read automatically.

Belongs to [HARDWARE-ARCHITECTURE.md](HARDWARE-ARCHITECTURE.md) (how it all connects), [COMPUTE-OPTIONS.md](COMPUTE-OPTIONS.md) (the computer) and
[CAMERAS.md](https://github.com/adventure-gpt/openpilot/blob/whiskerspilot-cameras/docs/whiskerspilot/CAMERAS.md). The same facts as data: [SENSORS-WEATHER.json](SENSORS-WEATHER.json).

## The answer

**The best bad-weather sensor is already in the car: its radar.** It needs no light, and rain and fog hardly bother it. Its weak spot is wet snow or ice on the grille, and WhiskersPilot doesn't notice that today.

1. **First, free:** keep the grille and windshield clear, record one night drive and one snow drive by hand, and build a warning for a sensor that has gone blind.
2. **First new sensor that sees something new: a heat camera** ($519 used, about $594 with small parts). People and deer in the dark, past the low beams. It needs the Jetson.
3. **Radars at the front corners** come next: crossing cars at junctions, which nothing in the car sees in the dark.
4. **LiDAR comes last,** even though it is the exciting one. It gives exact shapes in the dark, but it is the first to fail in fog and snow, exactly where help is wanted.

**No sensor sees lane lines under snow.** LiDAR sees curbs and snowbanks, exact GPS knows where the lane was. Paint under snow is gone for all of them. Then Bryan drives.

## What to buy, if anything

Each set includes the ones above it, and the Jetson from "Cameras only" on.

| Set | Low | Expected | High | What it adds |
|---|---|---|---|---|
| Minimum | $15 | $25 | $40 | Radar and cameras as they are, but clean, and a warning when one is blind |
| Cameras only | $669 | $741 | $1,248 | Next lane and behind, by day; at night if C1 passes |
| **Sensible** | $1,197 | $1,335 | $2,806 | And people and deer in the dark |
| + radar | $1,891 | $2,280 | $5,614 | And crossing traffic, in the dark and fog |
| Full, + LiDAR | $3,590 | $4,364 | $8,594 | And exact shapes ahead, in the dark and light rain |

| | For whom | Biggest risk |
|---|---|---|
| **Minimum** | Now, in any case | None |
| **Cameras only** | The largest gap in good weather: beside and behind | The webcam may fail at night. That is what the $57 test at home is for |
| **Sensible, my recommendation** | Night driving in New Hampshire, with deer | Used heat cameras have different video outputs: ask before buying |
| **+ radar** | When the bumper comes off anyway for the [radar box](AEB.md) | It may not see well through this bumper; FCC approval of used parts |
| **Full** | Learning and training material | About $2,100 for something that no part of WhiskersPilot can use yet |

"Cameras only" is not a bad-weather set. All cameras fail for the same reasons at the same moment, so five don't back each other up.

## How each sensor does in each condition

|  | Darkness | Low sun and headlights | Rain and spray | Falling snow, covered road | Fog | Dirt, slush or ice on the sensor | Heat | Cold |
|---|---|---|---|---|---|---|---|---|
| **3X's own cameras** | 🟡 fair | 🟡 fair | 🟢 good | 🟠 poor | 🟡 fair | 🟡 fair | 🟡 fair | 🟢 good |
| **USB webcam** | ⚪ unknown | 🟠 poor | 🟡 fair | 🟠 poor | 🟡 fair | 🟠 poor | ⚪ unknown | ⚪ unknown |
| **automotive GMSL camera** | 🟡 fair | 🟢 good | 🟡 fair | 🟠 poor | 🟡 fair | 🔴 blind | 🟢 good | 🟢 good |
| **Sonata's radar** | 🟢 good | 🟢 good | 🟢 good | 🟡 fair | 🟢 good | 🟠 poor | 🟢 good | 🟢 good |
| **4D radar** | 🟢 good | 🟢 good | 🟢 good | 🟢 good | 🟢 good | 🟠 poor | 🟢 good | 🟢 good |
| **LiDAR** | 🟢 good | 🟡 fair | 🟡 fair | 🟠 poor | 🟠 poor | 🔴 blind | 🟢 good | 🟢 good |
| **ultrasonic** | 🟢 good | 🟢 good | 🟡 fair | 🟠 poor | 🟢 good | 🟠 poor | 🟢 good | 🟠 poor |
| **thermal camera** | 🟢 good | 🟢 good | 🟡 fair | 🟡 fair | 🟡 fair | 🔴 blind | 🟡 fair | 🟢 good |

What stands behind each grade, and whether it was measured, claimed by the maker or is my estimate, is [further down](#reasons-for-each-grade).

### What the tests say

| Test | Clear | Rain | Fog | Snow |
|---|---|---|---|---|
| [K-Radar](https://papers.neurips.cc/paper_files/paper/2022/file/185fdf627eaae2abab36205dcd19b817-Paper-Datasets_and_Benchmarks.pdf), Korea: **4D radar** finds cars, score of 100 | 58.5 | 58.4 | 76.2 | 56.6 heavy, 60.3 sleet |
| The same: **LiDAR** | 56.6 | 57.8 | 52.0 | **30.8 heavy, 23.1 sleet** |
| [Seeing Through Fog](https://arxiv.org/pdf/1902.08913), Europe: **camera** alone | 75.8 | with snow | 78.3 in dense fog | 74.4 |
| The same: **LiDAR** alone | 57.3 | with snow | **25.2 in dense fog** | 52.3 |
| The same: camera, LiDAR, radar and infrared **together** | 85.6 | with snow | 81.5 | 83.7 |
| [ACDC](https://arxiv.org/pdf/2611.00071), Switzerland: a normal camera detector (YOLO11m) | 68.2 | 51.7 | 68.8 | 51.6. **At night 31.7** |

Scores can be compared only within a row. The radar test was made by people who wanted to show their radar. The lesson holds across all of them: **the night costs a camera more than rain or snow does, fog
and snow cost LiDAR most, and different kinds of sensor together beat any single one.**

- **After five minutes in heavy snow** the K-Radar car's camera and LiDAR were covered. The radars behind the same snow still worked.
- **Water on a radar cover** matters more than rain in the air. A closed film of 0.1 mm costs 7 dB one way, 0.8 mm about 26 dB ([measured](https://www.mdpi.com/2079-9292/15/23/5494)). Calculated from that, a range of
  100 m falls to 44 m, or to 5 m. A bumper sheds most of it, so a closed film is the bad case.
- **LiDAR in snow:** range falls to about 85 to 90% in light snow and to 30 to 65% in very heavy snow ([calculated in a review](https://www.mdpi.com/2813-8740/4/1/2)). Its wavelength, 905 or 1550 nm, makes no real difference there.
- **Rain on the windshield:** [AAA](https://newsroom.aaa.com/wp-content/uploads/2021/10/E-1-Research-Report-Sensor-Performance-Degradation-FINAL-9-28-21.pdf) sprayed water on the windshields of four cars, one of them a 2020 Hyundai Santa Fe. Lane keeping crossed the line in 69% of the runs. A third of the
  emergency stops from 35 mph ended in the car ahead, against 17% when dry. The extra ones all came from one car, two others weren't bothered.
- **People at night:** the factory systems AAA tested in 2019 were [ineffective in the dark](https://www.aaa.com/AAA/common/aar/files/Research-Report-Pedestrian-Detection.pdf).

### Bryan's own drives

I went through all 617 recorded minutes in the archive, December 28 to 30:

| | Rain, wipers on low or high | Dry |
|---|---|---|
| Both lane lines sure, 20 to 45 mph | **86%** of 82 minutes | 82% of 57 minutes |
| Radar objects recorded | Almost none: the reports were switched on after the rain | 11 to 14 objects at a time |

- **Rain by day didn't hurt the view of the lines.** The roads weren't the same ones, so take it as "no worse", not "better".
- **In the dry the camera judges distance well** once it agrees with the radar on a car: typically 2% off at 40 to 80 m, 3.5% at 80 to 150 m. Moments when the two disagreed aren't in that number.
- **Night is unknown:** 1.4 minutes above 20 mph in the dark. Most night recordings are parked or in car parks.
- **Snow and fog: zero minutes.** Simulated snow showed the car 0.3 to 0.8 m left of its lane on a covered road, towards oncoming traffic.

**So the most valuable next step costs nothing:** a night drive, and a snow drive steered by hand. Script to repeat this: `whiskers-lab\sensors\an.py` and `sum.py`.

New Hampshire, for scale: Concord gets [63.5 inches of snow a year, 173 nights of frost, and thick fog at some time on 48 days](https://www.weather.gov/media/gyx/climo/connormals.pdf) (at the airport, 1961 to 1990).

## What each sensor would buy WhiskersPilot

| Job | 3X's cameras | Car's radar | Webcams | Heat camera | Corner radar | LiDAR | Exact GPS |
|---|---|---|---|---|---|---|---|
| Car ahead, distance and speed | Yes | **Best** | No | Little | A bit | Yes, speed only over time | No |
| Standing car ahead, from far | Weak | **Yes, but bridges and signs too** | No | Warm ones | No | **Yes, by shape** | No |
| People, bikes, deer in the dark | Only in the headlights | Weak | No | **Best** | Weak | Yes, up to about 60 m | No |
| Car cutting in | Yes | Late | Early, from beside | No | **Yes** | Yes | No |
| Crossing cars at a junction | Partly, by day | No | Partly | Partly | **Best** | Only with a wide view | No |
| Next lane and behind | No | No | **Yes, by day** | No | No, the car has its own radars there | Only on a tall mount | No |
| Where the lane ends, parked cars, curbs | Partly | No | Beside the car | No | No | **Best** | From the map |
| Lines under snow | No | No | No | No | No | **No.** Curbs and snowbanks yes | Roughly, on known roads |
| Stop sign, face of it | **Yes** | No | No | No | No | Shape at best | From the map |
| Traffic light | **Only cameras** | No | No | No | No | No | No |
| How slippery the road is | No | No | No | No | No | No | No |

**What stays unsolved with everything on the list:** traffic lights behind glare or snow on the lamp, lines under snow, black ice, and a road too slick for the plan. More sensors don't add grip.

## Backing each other up

Two sensors count as two only if different things stop them.

| Condition | What still works today | What is missing | What fills it |
|---|---|---|---|
| Dark | Radar, cameras within the low beams | People and animals past the headlights | Heat camera |
| Glare | Radar | Lines and lights for some seconds | Nothing dependable. Slow down, driver takes over |
| Rain | Cameras behind the wiper, radar | Little, until heavy spray | Clean glass |
| Snow in the air | Radar, cameras with a shorter view | A warning when the grille is covered | Software |
| Snow on the road | Radar for cars | The lane | **Nobody. Bryan steers** |
| Thick fog | Radar | Nearly everything not made of metal | Slow down. Heat camera helps for the last 15 m only |
| Dirt or ice on a sensor | Whatever sits elsewhere: camera high behind glass, radar low in front | A second one in front | A warning first, corner radars later |

**The camera behind the glass and the radar in the grille are already a good pair:** one fails in the dark, the other when it is covered. That is why a second radar in the same grille adds little.

**Rules for software, for every new sensor:**

1. Old, missing or doubtful means "unknown", never "clear".
2. A new sensor may only add caution, and at first only record and show. Taking part in braking is a decision for Bryan after his own drives.
3. A LiDAR or heat camera that sees nothing in fog or snow doesn't mean that nothing is there.
4. The 3X drives exactly as today with everything unplugged.

## LiDAR

| Sensor | Price | Range | Socket, power | Cold and water | Verdict |
|---|---|---|---|---|---|
| [Unitree L2](https://unitree.com/L2/) | $419 ($395 to $519) | 30 m on a bright object | Ethernet or serial, 10 W | IP54, from about -10 °C | **No.** About 1 point on a car at 40 m |
| [Hesai JT16](https://lidarseek.com/hesai-lidar-price-2026.html) | $600 ($450 to $950) | 30 m | Ethernet | Not read | **No.** Made for robots, too short for a road |
| [Livox Mid-360 and 360S](https://aifitlab.com/products/livox-mid-360-lidar) | $899 ($820 to $1,350) | 40 m on a dark object, 70 m on a bright one | Ethernet, 100 Mbit/s, 6.5 W | -20 to 55 °C, IP67, warms itself (14 W) | **Possible.** Only 5 points on a car at 40 m |
| [RoboSense E1R](https://www.robosense.ai/en/rslidar/E1R) | $999 ($999 to $1,118) | 30 m on a dark object, 75 m at most | Not stated, perhaps automotive Ethernet | -40 to 85 °C, IP67 and IP6K9K | **Good.** Best near-range LiDAR for this climate |
| [Livox HAP (TX)](https://www.livoxtech.com/hap/specs) | $1,899 ($1,599 to $2,600) | 150 m on a dark object | Ethernet, 100 Mbit/s (the T1 needs a converter), 12 W | -40 to 85 °C, IP67 | **Possible.** The only road-range LiDAR here with a confirmed simple network plug, but nothing in WhiskersPilot uses it yet |
| [Hesai ATX](https://lidarseek.com/hesai-lidar-price-2026.html) | $1,790 | 200 m on a dark object | Not read, probably automotive Ethernet | Not read | **Possible.** Better numbers, but nothing confirmed for a single buyer |
| [Hesai AT128](https://lidarseek.com/hesai-lidar-price-2026.html) | $2,060 ($2,060 to $3,300) | 210 m on a dark object | Not read | Not read | **No.** Older, bigger and dearer than the ATX |
| [RoboSense EMX](https://store.robosense.ai/collections/frontpage) | $2,999 ($2,999 to $3,500) | Not read | Not read | Not read | **No.** Dearer than the ATX without a clear gain for us |
| [RoboSense Helios 16](https://aifitlab.com/products/robosense-helios-series-lidar) | $1,800 ($1,800 to $2,340) | Not read | Ethernet | Not read | **No.** 16 lines leave gaps bigger than a person |
| [Ouster OS0 and OS1](https://www.ebay.com/itm/356384649975) | $12,000 ($11,495 to $18,000) | Not read | Ethernet | Not read | **No.** Costs as much as the car |
| [Innoviz SMART and Two](https://www.prnewswire.com/il/news-releases/innoviz-technologies-announces-innovizsmart-is-now-available-to-order-with-short-lead-times-and-enhanced-production-302671239.html) | By quote | Not read | Not read | Not read | **No.** No price for one piece |
| [Luminar Iris and Halo](https://optics.org/news/luminar-agrees-22m-sale-of-lidar-unit) | By quote | - | - | - | **No.** No maker behind it for single buyers |
| [Used Valeo Scala from a scrapped car](https://www.ebay.com/itm/375983854761) | $400 ($188 to $400) | Not read | Car network, not documented | Made for cars | **No.** Cheap to buy, dear in work |

**Range on paper isn't enough: count the points.** How many land on a target in a tenth of a second, spread evenly (geometry):

| | Car's back at 40 m | Car's back at 80 m | Person at 20 m | Person at 40 m |
|---|---|---|---|---|
| Unitree L2 | 1 | 0 | 1 | 0 |
| Livox Mid-360 | 5 | 1 | 7 | 2 |
| RoboSense E1R | 12 | 3 | 17 | 4 |
| **Livox HAP** | **78** | **20** | **108** | **27** |
| Hesai ATX | 259 | 65 | 359 | 90 |

Below about ten points it is guesswork. A stop from 45 mph takes 54 m on a dry road and about 121 m on packed snow (one second to react, 6 and 2 m/s² of braking). **So the cheap round ones are for creeping past parked cars, not
for the road.** That starts at the HAP, near $1,900.

- **Where:** on the roof, front edge, the only place with a free view that the car wash and snow from the road don't hit first. In the grille it would sit beside the radar and be covered first. Behind the windshield nobody confirmed that enough light gets through.
- **Cleaning:** nothing wipes it. Water-repellent and a vertical window help; a washer jet would be home-made.
- **Fixing its position:** it has to be known to a fraction of a degree against the 3X. Half a degree is 0.7 m at 80 m. Done on a wall with marks, and checked again on straight roads.
- **Chinese makers** (Livox, Hesai, RoboSense, Unitree): the Pentagon may not buy them. I found no ban for private people, but new models may get harder to import.
- **Eyes and cameras:** the ones here with a stated class are Class 1, safe for eyes. Reports of damaged camera chips concern 1550 nm LiDARs, none of which are proposed.

## Radar

| Sensor | Price | Range | Socket, power | Cold and water | Verdict |
|---|---|---|---|---|---|
| [Sonata's own front radar (in the car)](https://github.com/adventure-gpt/openpilot/blob/whiskerspilot-radaraeb/docs/whiskerspilot/RADAR.md) | In the car | Standing cars first seen at 62 to 164 m on public Sonatas | Car's own wires, read by the 3X | Made for the car | **First pick.** Best sensor for bad weather, already paid for |
| [Sonata's own blind spot radars (in the car)](https://github.com/adventure-gpt/openpilot/blob/whiskerspilot/docs/whiskerspilot/CAR-INFO.md) | In the car | Not published | Car's own wires, read by the 3X | Made for the car | **First pick.** Already guards lane changes |
| [Continental (now Aumovio) ARS 408-21, used](https://platformselect.autonomoustuff.com/wp-content/uploads/2020/08/ARS-408-21-whitelabel.pdf) | $388 ($287 to $1,250) | 250 m narrow, 70 to 100 m wide | CAN, 500 kbit/s, 6.6 W | IP6K9K, LV 124 car standard | **Possible.** Documented and cheap; useful at the front corners, not straight ahead |
| [Continental (now Aumovio) ARS 548, 4D](https://engineering-solutions.aumovio.com/wp-content/uploads/2025/10/FS_ARS-548-RDI_EN.pdf) | $2,429 ($2,249 to $3,999) | 300 m | Automotive Ethernet, needs a converter, 18 W | IP6Kx, car standard | **Possible.** The best weather sensor on the market, but it doubles what the car has, at the same dirty spot |
| [Nanoradar SR75, 4D](https://sensorlidar.com/products/nanoradar-sr75-4d-imaging-engineering-vehicle-millimeter-wave-radar-sensor-40m-ranging-120-robot-collision-avoidance) | $405 ($342 to $405) | 40 m | CAN FD | IP67 | **Only with others.** New and cheap but short; made for slow machines |
| [smartmicro DRVEGRD 152 and 169](https://autonomoustuff.com/products/smartmicro-drvegrd-152) | By quote | 180 m front, 130 m corner | CAN or Ethernet | Not read | **No.** No price for one piece |
| [Ainstein O-79, T-79, K-79](https://wiki.ros.org/ainstein_radar_drivers) | By quote | 20 m (O-79) | CAN | Not read | **No.** Too short and no price |
| [TI radar test boards, AWR1843AOP and AWR2944](https://www.ti.com/product/AWR2944EVM/part-details/AWR2944EVM) | $299 ($288 to $830) | Depends on our own software | USB, CAN | Bare board | **No.** A lab tool |
| [Finished blind spot kits, 77 GHz](https://innovv.com/collections/main-products-for-homepage/products/thirdeye-bsd-system-mirror-version) | $277 ($259 to $775) | Not read | Lamp and buzzer wires | For outdoors | **No.** The car has its own |

- **Not another one straight ahead.** The car's own already reports up to 32 objects, 20 times a second, typically 0.2 m from the truth on public Sonatas.
- **Front corners are the useful place.** Turned about 45 degrees outward behind the plastic, clear of metal and of the towing eye. First hold one against the bumper from outside and inside and compare.
- **They get their own wire.** A USB to CAN adapter on the Jetson, with only these radars on it. The car's CAN stays closed to the Jetson, as settled in the hardware plan.
- **FCC:** a radar used here must have been approved for the United States. Look up the number on each one first. Cheap imports often have none.
- **Used radars from other cars** (Bosch, Aptiv, Tesla's Continental) cost little, but each needs its own unlocking. Tesla's Bosch radar has been made to work in openpilot forks by pretending to be the donor car. More work than an ARS 408, whose
  messages are documented.

## Heat cameras

| Sensor | Price | Range | Socket, power | Cold and water | Verdict |
|---|---|---|---|---|---|
| [Phone thermal camera, Topdon TC001](https://computingforgeeks.com/best-thermal-camera/) | $180 ($180 to $300) | A person is 18 pixels tall at 25 m (geometry, 56 degrees assumed) | USB 2, works like a webcam on Linux, 1 W | Not sealed | **Only with others.** For a test beside the parked car, too coarse for more than about 25 mph |
| [Finished car night vision, Thermal Master NV300](https://www.newegg.com/p/0AF-02U5-000D0) | $568 ($499 to $699) | 328 yards claimed; real sensor only 256 x 192 | Own screen, no known data output | IP69K claimed | **Possible.** Works alone, but a second screen, and WhiskersPilot gets nothing from it |
| [Used car thermal camera, InfiRay 640 x 512](https://www.ebay.com/shop/vehicle-thermal-camera?_nkw=vehicle+thermal+camera) | $519 ($493 to $1,320) | A person is 20 pixels tall at 100 m with a 32 degree lens (geometry) | Probably analog or network video | IP67 | **Good.** The first new sensor that sees something nothing in the car sees |
| [FLIR Boson 640 module, open box](https://www.ebay.com/itm/227219832128) | $1,299 ($1,299 to $1,989) | As above, 32 degrees | USB, 1 W | Bare module | **Possible.** Best data, but the box is ours to make |
| [FLIR ADK, thermal camera for car makers](https://groupgets.com/products/flir-adk) | $3,469 ($3,469 to $3,660) | As above | USB, Ethernet or GMSL | IP67 with a heated window | **No.** Seven times the used one |

**Why the $180 one isn't enough.** A detector needs a person to be roughly 20 pixels tall (rule of thumb):

| | 25 m | 40 m | 60 m | 100 m |
|---|---|---|---|---|
| 256 x 192, 56 degrees wide | 18 | 11 | 8 | 5 |
| **640 x 512, 32 degrees wide** | **80** | **50** | **33** | **20** |

A stop from 45 mph takes 54 m. The small one covers about 25 mph, the big one the speeds that matter.

- **It can't sit behind the windshield:** glass is a wall for heat pictures. It goes into the grille or on the front plate, beside the radar and never in front of it.
- **The window** needs a heater against frost. Only the expensive ADK is confirmed to have one.
- **Finished sets with their own screen** ($568) work without a Jetson. But then Bryan has to look at a second screen, and WhiskersPilot learns nothing.
- **Free first look:** borrow a heat camera for an evening. Fire departments, electricians and tool rentals have them.

## Cameras for the dark and the wet

| Sensor | Price | Range | Socket, power | Cold and water | Verdict |
|---|---|---|---|---|---|
| [USB webcam, onn 1440p](https://github.com/adventure-gpt/openpilot/blob/whiskerspilot-cameras/docs/whiskerspilot/CAMERAS.md) | $31 | A car behind is 25 pixels wide at about 115 m (geometry) | USB 2, 1.5 W | No rating found, not sealed | **Good.** Cheapest way to close the largest gap, behind the car |
| [Low-light USB camera, Arducam IMX462](https://www.arducam.com/arducam-2mp-sony-starvis-imx462-ultra-low-light-manual-focus-usb-3-0-camera-module-with-enclosure.html) | $159 ($136 to $199) | Depends on the lens | USB 3 | 0 to 70 °C, not sealed | **Only with others.** Only if the $31 webcam fails at night |
| [Car-grade camera, Sensing SG3S-ISX031C](https://github.com/adventure-gpt/openpilot/blob/whiskerspilot-cameras/docs/whiskerspilot/CAMERAS.md) | $459 ($459 to $549) | Close, 190 degree fisheye | GMSL2, one coax wire | IP67; temperature not read | **Good.** The right outside camera, but not the first purchase |
| [Stereo camera, ZED 2i](https://www.stereolabs.com/store/products/zed-2i) | $499 ($499 to $599) | 0.3 to 20 m | USB 3 | IP66 with its own cable | **No.** 20 m is too short, and it adds no second kind of sensing |

| | USB webcam behind glass | Sealed car camera |
|---|---|---|
| Night | Unknown. Test C1 decides | Better sensor, still needs light |
| Headlights and low sun | Picture washes out | Made for it |
| LED traffic lights and signs | Can flicker or look dark | Usually handled. To be checked in the datasheet |
| Rain, snow | Dry, but the rear window has no wiper | Sealed, but drops and dirt stay on the lens |
| Cold and heat | No rating found | Made for cars |
| Cost for one | $31 | $459, and a $1,639 computer |

**Webcams are fine behind glass and wrong outside.** The rear window's defroster does part of the cleaning.

## Ultrasonic and exact GPS

| Sensor | Price | Range | Socket, power | Cold and water | Verdict |
|---|---|---|---|---|---|
| [Waterproof ultrasonic sensor, DFRobot A02YYUW](https://wiki.dfrobot.com/sen0311/) | $16 ($16 to $24) | 3 cm to 4.5 m on a flat wall | Serial, needs an adapter, 0.05 W | -15 to 60 °C, IP67 | **No.** 4.5 m is nothing on a road, and -15 °C is too warm a limit here |
| [Exact GPS, SparkFun ZED-F9P board](https://www.sparkfun.com/sparkfun-gps-rtk-sma-breakout-zed-f9p-qwiic.html) | $330 ($260 to $400) | A few centimeters under open sky | USB | Not read | **Possible.** The only thing here that knows where a line is under snow, if the road was recorded before |

- **Ultrasonic is for parking.** 4.5 m is a third of a second at 30 mph.
- **Exact GPS** isn't a sensor for obstacles. With [Road Memory](ROAD-MEMORY.md) it could say where the lane was before the snow. Vermont has a free correction network and New Hampshire doesn't; the trees here are its other problem.

**Looked at and left out:** infrared cameras with their own flash and short-wave infrared cameras (good in fog in tests, no price for one piece), radar that looks into the ground (finds the road under snow in research, not for sale), stereo cameras (20 m).

## Does it fit the Jetson and the 3X?

| | Plugs into | Data | Power | Computing |
|---|---|---|---|---|
| Webcams, up to five | USB 2, shared by four sockets, and the USB-C one | 16 to 100 Mbit/s each, to be measured | 1.5 W each | One small detector for all |
| Heat camera | USB 2, on the other link than the webcams | About 20 to 130 Mbit/s raw, by size and pictures a second | A few watts | Shares that detector, trained on heat pictures |
| Two corner radars | One USB socket, own CAN adapter | Under 1 Mbit/s | 7 W each | Next to nothing |
| LiDAR HAP | The free network socket | About 50 Mbit/s | 12 W, 26 W at start | See below |
| Exact GPS | USB | Tiny | About 1 W | Nothing |
| **To the 3X** | The one USB 3 cable | Only results: a few kilobytes a second | None | None. Its processor is full |

- **A LiDAR network doesn't fit beside the big driving model** on the Orin Nano. That model takes about 25 of every 50 ms, and a small LiDAR network [39 ms](https://github.com/hova88/PillarJet). Simple geometry (ground, height, clusters) runs on the processor and is enough for "something stands
  there". Otherwise it takes an Orin NX or leaving the big model out.
- **Two USB links, not five sockets.** The kit's four USB-A sockets share one USB 2 link, about 280 Mbit/s of real use. A raw 640 x 512 heat picture takes up to 130 of that and three webcams 50 to 300, so another USB-A
  socket doesn't help. The webcams go on a powered hub at the USB-C socket, which has its own link; the heat camera and the radar adapter stay on USB-A. By design, not tested.
- **Power:** LiDAR, heat camera and radars take about 30 W together, up to 45 W at the start. They get their own fuse on the 12 V feed, not the Jetson's supply, and are switched off when the car is off. A LiDAR left on would take
  about 290 Wh a day of roughly 700 in the battery.
- **Cold:** the sensors chosen here take -40 °C or are parts for cars. The Jetson kit takes 0 °C. It is the weakest link in winter, see [COMPUTE-OPTIONS.md](COMPUTE-OPTIONS.md#weather).
- **Disk:** the HAP writes about 23 GB an hour at full rate (estimate), more than the 3X. Keep it only for minutes that matter.
- **The 3X** has no socket, driver or time left for any of this. It only receives results.

## Keeping sensors clean

- Brush snow off the grille's middle and the windshield in front of the 3X before driving off: free, and it helps the two sensors that do the work.
- Water-repellent on the windshield and on any outside window (about $10 to $25).
- Warm air on the windshield. The 3X's place clears first when the defroster runs.
- A warning when a sensor goes blind: no radar objects for minutes while the camera sees cars, or lane lines unsure on a road known to have them. Software only, to be built.
- Heated window for anything outside: a USB lens warmer costs about $20, but isn't made for outdoors. Finished ones are inside car-grade cameras (up to 4 W).
- Mount outside sensors vertical and high. In the climate chamber tilted windows were covered sooner.
- A washer jet for LiDAR or thermal, from the car's own washer pump. No finished kit with a price found.
- Low beams on: four times as much light on the road for the 3X's camera in our own night drive.

## Steps and when to stop

| | Do | Go on if | Stop if |
|---|---|---|---|
| 0, free | Night drive with low beams, and a snow drive steered by hand, both recorded. Run `sum.py` again | Now we know | |
| 1, free | Build "Sensor covered" from what is already recorded: no radar objects while the camera sees cars, or unsure lines where they are known. Shows a message only | It speaks up on the snow drive and stays silent on 600 dry and wet minutes | It cries wolf |
| 2 | Cameras: C1 at home, then as in CAMERAS.md | Cars seen at 60 m at night | C1 fails at night: low-light camera first |
| 3 | Borrow a heat camera, film a dark road with a person beside it from the parked car | Person plain to see at 60 m where the 3X sees nothing | The 3X sees the person as well |
| 4 | Used 640 heat camera, on the desk, then in the grille | Detector finds people at 60 m, few false ones on five drives | Video output or window no good |
| 5 | One corner radar behind the bumper, recorded only | Crossing cars seen at 50 m, at least as well as by eye | The bumper or snow swallows it |
| 6 | LiDAR | A job that none of the others does, seen in our own drives | There is none |

## Risks

1. **More sensors, more false alarms.** Radar sees bridges, LiDAR sees snowflakes and exhaust, heat cameras see warm manhole covers. That is why none may brake.
2. **Trust.** A car that shows more in bad weather invites driving faster in it. Grip and stopping distance don't change.
3. **Software is the big cost.** Every sensor needs a driver, exact position, common time, a detector and months of recordings. None of it exists in openpilot. I found no fork that uses a LiDAR.
4. **Used parts** come without returns or papers. Buy one, test it on the desk, then the second.
5. **Position drifts** after each bump, car wash or repair. A check on straight roads has to notice.
6. **The front of the car gets crowded:** radar, radar box, heat camera, nose camera. Nothing may cover the car's radar.

## Reasons for each grade

**Darkness**

| Sensor |  | Why | Basis |
|---|---|---|---|
| 3X's own cameras | 🟡 fair | Sees as far as the low beams. A generic detector lost half its score at night | measured |
| USB webcam | ⚪ unknown | Its sensor isn't even named. To be tested first | estimate |
| automotive GMSL camera | 🟡 fair | Good sensor, but it still needs light | estimate |
| Sonata's radar | 🟢 good | Needs no light | estimate |
| 4D radar | 🟢 good | Needs no light | estimate |
| LiDAR | 🟢 good | Brings its own light | measured |
| ultrasonic | 🟢 good | Needs no light | estimate |
| thermal camera | 🟢 good | Its home ground: warm people and deer stand out | measured |

**Low sun and headlights**

| Sensor |  | Why | Basis |
|---|---|---|---|
| 3X's own cameras | 🟡 fair | Made for contrast, but a low sun still washes the picture out | estimate |
| USB webcam | 🟠 poor | Headlights probably wash it out | estimate |
| automotive GMSL camera | 🟢 good | Sun and shadow in one picture is what it is built for | maker |
| Sonata's radar | 🟢 good | Doesn't notice it | estimate |
| 4D radar | 🟢 good | Doesn't notice it | estimate |
| LiDAR | 🟡 fair | Range is stated for bright sun. Direct low sun adds noise | maker |
| ultrasonic | 🟢 good | Doesn't notice it | estimate |
| thermal camera | 🟢 good | Headlights don't exist for it. A low sun only if it is in the picture | measured |

**Rain and spray**

| Sensor |  | Why | Basis |
|---|---|---|---|
| 3X's own cameras | 🟢 good | Lane lines as sure in 83 minutes of our rain as in the dry. Heavy spray is another matter | measured |
| USB webcam | 🟡 fair | Behind glass. The rear window has a defroster but no wiper | estimate |
| automotive GMSL camera | 🟡 fair | Sealed. Drops on a fisheye lens stay | estimate |
| Sonata's radar | 🟢 good | Rain itself costs little. A water film on the cover costs more | measured |
| 4D radar | 🟢 good | Score unchanged in rain | measured |
| LiDAR | 🟡 fair | Score unchanged in one test, but wet roads and paint return little | measured |
| ultrasonic | 🟡 fair | Drops can read as an echo | estimate |
| thermal camera | 🟡 fair | Drops and wet surfaces flatten the picture | estimate |

**Falling snow, covered road**

| Sensor |  | Why | Basis |
|---|---|---|---|
| 3X's own cameras | 🟠 poor | Falling flakes are bearable, but the lines are gone | measured |
| USB webcam | 🟠 poor | The rear window gets covered while driving | estimate |
| automotive GMSL camera | 🟠 poor | Outside and low: covered first | estimate |
| Sonata's radar | 🟡 fair | Flakes cost little. Packed wet snow on the grille can blind it | measured |
| 4D radar | 🟢 good | Score nearly unchanged in heavy snow, where LiDAR lost almost half | measured |
| LiDAR | 🟠 poor | Range 30 to 65% left in very heavy snow (calculated), with false points near the car | measured |
| ultrasonic | 🟠 poor | Snow swallows the sound | estimate |
| thermal camera | 🟡 fair | Flakes hide as much as from the eye, but warm against cold stands out | measured |

**Fog**

| Sensor |  | Why | Basis |
|---|---|---|---|
| 3X's own cameras | 🟡 fair | Better than expected in tests, but the view gets short | measured |
| USB webcam | 🟡 fair | As any camera | estimate |
| automotive GMSL camera | 🟡 fair | As any camera | estimate |
| Sonata's radar | 🟢 good | Fog doesn't stop it | measured |
| 4D radar | 🟢 good | Best of all in fog | measured |
| LiDAR | 🟠 poor | Score fell from 57 to 25 in dense fog | measured |
| ultrasonic | 🟢 good | Only a few meters anyway | estimate |
| thermal camera | 🟡 fair | Best camera in fog (0.90 against 0.47 at night), yet only about 15 m in the thickest | measured |

**Dirt, slush or ice on the sensor**

| Sensor |  | Why | Basis |
|---|---|---|---|
| 3X's own cameras | 🟡 fair | The wiper cleans its glass. Ice in front of it blinds it | estimate |
| USB webcam | 🟠 poor | Rear window dirt, no wiper | estimate |
| automotive GMSL camera | 🔴 blind | Nothing cleans it but you | estimate |
| Sonata's radar | 🟠 poor | 0.1 mm of water film: range falls to about 44%. Ice or slush: blind | measured |
| 4D radar | 🟠 poor | Same as the car's radar, and in the same place | estimate |
| LiDAR | 🔴 blind | In a climate chamber snow covered the window completely | measured |
| ultrasonic | 🟠 poor | Ice reads as a wall or as nothing | estimate |
| thermal camera | 🔴 blind | Water, ice and mud are walls for heat pictures | estimate |

**Heat**

| Sensor |  | Why | Basis |
|---|---|---|---|
| 3X's own cameras | 🟡 fair | It sits at the hottest place of the car, 71 °C at a windshield in one test | measured |
| USB webcam | ⚪ unknown | No rating found | estimate |
| automotive GMSL camera | 🟢 good | Made for cars, exact range not read | estimate |
| Sonata's radar | 🟢 good | Made for the car | estimate |
| 4D radar | 🟢 good | Car standard | maker |
| LiDAR | 🟢 good | Up to 85 °C for E1R and HAP, only 55 °C for Mid-360 | maker |
| ultrasonic | 🟢 good | Up to 60 °C | maker |
| thermal camera | 🟡 fair | Less contrast when the road is as warm as a person | estimate |

**Cold**

| Sensor |  | Why | Basis |
|---|---|---|---|
| 3X's own cameras | 🟢 good | Warm behind the glass once driving | estimate |
| USB webcam | ⚪ unknown | No rating found | estimate |
| automotive GMSL camera | 🟢 good | Made for cars, exact range not read | estimate |
| Sonata's radar | 🟢 good | Made for the car, except for ice on it | estimate |
| 4D radar | 🟢 good | Car standard | maker |
| LiDAR | 🟢 good | Down to -40 °C for E1R and HAP, -20 °C for Mid-360 | maker |
| ultrasonic | 🟠 poor | Only down to -15 °C | maker |
| thermal camera | 🟢 good | Most contrast in the cold; the window needs a heater | estimate |

## Every part with its price

| Part | Low | Expected | High | Basis |
|---|---|---|---|---|
| **Clean and check what is there** | **$15** | **$25** | **$40** |  |
| Water-repellent for the windshield, soft snow brush, washer fluid for -30 °C | $15 | $25 | $40 | estimate |
| **Cameras behind glass** | **$654** | **$716** | **$1,208** |  |
| [Camera plan C3 complete: Jetson, three webcams, cables, mounts](https://github.com/adventure-gpt/openpilot/blob/whiskerspilot-cameras/docs/whiskerspilot/CAMERAS.md) | $654 | $716 | $1,208 | camera plan |
| **Heat camera ahead** | **$528** | **$594** | **$1,558** |  |
| [Used 640 x 512 car thermal camera, IP67](https://www.ebay.com/shop/vehicle-thermal-camera?_nkw=vehicle+thermal+camera) | $493 | $519 | $1,320 | listing |
| Video converter to USB | $15 | $40 | $158 | estimate |
| Holder, cable, fuse | $20 | $35 | $80 | estimate |
| **Two radars at the front corners** | **$694** | **$945** | **$2,808** |  |
| 2 x [Used Continental ARS 408-21](https://www.ebay.com/itm/358535305156) | $574 | $775 | $2,500 | listing |
| [USB to CAN adapter with two ports, for these radars only](https://www.waveshare.com/usb-can-b.htm) | $80 | $100 | $158 | listing |
| Holders, plugs, wire, fuse | $40 | $70 | $150 | estimate |
| **One LiDAR on the roof** | **$1,699** | **$2,084** | **$2,980** |  |
| [Livox HAP (TX)](https://aifitlab.com/products/livox-hap-tx) | $1,599 | $1,899 | $2,600 | listing |
| Roof bar and holder | $60 | $120 | $250 | estimate |
| Outdoor network cable, 12 V wire, fuse | $30 | $50 | $100 | estimate |
| Water-repellent, spare window film | $10 | $15 | $30 | estimate |
| **Exact GPS with Road Memory** | **$258** | **$330** | **$400** |  |
| [ZED-F9P board](https://www.sparkfun.com/sparkfun-gps-rtk-sma-breakout-zed-f9p-qwiic.html) | $208 | $260 | $260 | listing |
| Roof antenna and cable | $50 | $70 | $140 | estimate |

"Listing" is a price seen on 2026-12-30, "camera plan" comes from CAMERAS.md, "estimate" is mine.

## Not checked

- Nothing here was tried on this car. Our recordings hold 83 minutes of rain by day above 20 mph, no snow, no fog that I know of, and under 2 minutes in the dark above 20 mph.
- The radar's object reports were switched on after the rain: never recorded in rain, snow or fog here.
- Shop prices mostly come from search results of 2026-12-30: many shops refused to be read automatically. No shipping, tax or import duty included.
- FCC approval of imported or used radars. Every one has to be looked up by its number before a purchase.
- Whether sensors on the roof or behind the bumper matter for inspection or insurance.

## Sources

Each sensor's name links to its price or data. Read in full or in the part used: K-Radar, Seeing Through Fog, the ACDC comparison, both AAA reports, the snow review, [the climate chamber test of a LiDAR](https://www.mdpi.com/2076-3417/16/4/2089), the radar water film
paper, data sheets of the ARS 408 and ARS 548, Livox's specifications, Unitree's L2 page and manual, RoboSense's E1R page, Hyundai's [Sonata manual on covered sensors](https://ownersmanual.hyundai.com/full_webhelp/DN8/2024/en_US/idbb494529251a.html) (2024 model), Concord's climate table.

From search summaries only: the heat camera's 15 m in the [fog tunnel](https://www.researchgate.net/publication/309291304_All-weather_vision_for_automotive_safety_which_spectral_band), [Luminar's end](https://optics.org/news/luminar-agrees-22m-sale-of-lidar-unit), [import rules](https://smartbotparts.com/articles/ndaa-lidar-ban-selection-guide.html),
[glass and heat pictures](https://www.flir.com/discover/rd-science/what-are-ir-camera-lenses-made-of/), [damaged camera chips](https://spectrum.ieee.org/keeping-lidars-from-zapping-camera-chips), [correction networks by state](https://rtksub.com/rtk-usa/networks-by-state/), [Tesla radar retrofit](https://github.com/NotAutopilot/openpilot/pull/33), and all shop prices except RoboSense's
E1R, Unitree's, Livox's Mid-360 at AIFitLab and Hesai's at LidarSeek.

Written by `whiskers-lab\sensors\build.py` from its template: change it there, not here.
