# WhiskersCam power and sync board (WPS-1)

Design of 2026-12-30. **Nothing has been routed, ordered or built.** This is the specification, block diagram, connections, placement and parts list that a
schematic is drawn from. Part values are first choices to be checked against the datasheets while drawing it.

## Why a board at all

The first car install doesn't need it: a relay on the ignition, a fuse and a bought 12 to 24 V converter run the camera computer. What they can't do:

| Need | Relay and converter | This board |
|---|---|---|
| Box shuts down cleanly when the car goes off | No, power just goes | Asks, waits, then cuts |
| Never drains the battery | Only if the relay never sticks | Cuts below 11.9 V, and draws about 0.1 mA when off |
| Rides through starting the engine | Depends on the converter | Boost keeps going down to about 6 V |
| Survives a voltage spike from the alternator | Not stated by the seller | Clamp and overvoltage cut |
| Tells why the box was off | No | Voltage, current and last reason, over USB |
| One time base for all cameras | No | 20 Hz pulse, shifted to match the 3X's own pictures |

No video passes through it, and **it has no connection to the car's CAN**. The video side (GMSL2) is bought finished: a board of our own for that would
need 6 Gbit/s coax design and a driver, and Seeed sells it working.

## Blocks

```mermaid
flowchart LR
  BAT[Battery 12 V<br/>15 A fuse] --> GUARD[Clamp, reverse and<br/>overvoltage guard, switch<br/>LM74800-Q1]
  GUARD --> METER[Voltage and current<br/>INA238]
  METER --> BOOST[Boost to 24 V, 4 A<br/>LM5122-Q1] --> BOX[Camera computer<br/>19 to 54 V in]
  METER --> OUT[Two guarded 12 V outputs<br/>TPS2H160-Q1] --> SPARE[Lens heaters, spare]
  BAT --> KEEP[Always-on 5 and 3.3 V<br/>LM5164-Q1] --> MCU[STM32G0B1]
  IGN[Ignition] --> MCU
  MCU -->|on or off| GUARD
  MCU -->|on or off| OUT
  MCU <-->|USB: state, please shut down, still alive| BOX
  MCU -->|20 Hz pulse| BOX
```

## Limits

| | |
|---|---|
| Input | 9 to 16 V working, down to 6 V while the engine starts, clamp at about 39 V, reverse battery safe |
| Output | 24 V, 4 A (96 W). The box, cameras and disk are estimated at 45 W, 70 W at most |
| Outputs for extras | Two of 12 V, 2 A each, switched and current-limited |
| When off | About 0.1 mA (goal) |
| Size | 100 x 80 mm, 4 layers, 1.6 mm, 2 oz copper outside, ENIG: [outline and placement](board-outline.svg) |
| Temperature | Parts for -40 to 105 °C; inductor and switches get the copper of all four layers |

## Connectors

| | Pin | Signal |
|---|---|---|
| J1, Mini-Fit Jr 4 | 1, 2 | Battery +, ground, 14 AWG, 15 A fuse at the source |
| | 3 | Ignition, through 100 kohm and a clamp |
| | 4 | Ground for the ignition line |
| J2, Mini-Fit Jr 2 | 1, 2 | 24 V, ground |
| J3, Mini-Fit Jr 4 | 1 to 4 | 12 V A, ground, 12 V B, ground |
| J4, JST GH 8 | 1, 2 | Sync pulse 3.3 V, ground |
| | 3, 4 | Serial out, in |
| | 5, 6 | Power-off request, box is running |
| | 7, 8 | 3.3 V reference from the box, ground |
| J5, USB-C | | Data only, takes no power from the box |

## Controller

1. **Off.** Sleeps. The ignition wakes it.
2. **Start.** Ignition on for 1 s and at least 11.5 V: switch on. If the box says nothing for 120 s, off and on once, then stay off and remember why.
3. **On.** Pulse at 20 Hz. The box sends the time offset to the 3X's pictures, and the pulse moves by at most 0.1 ms per picture until it is in the middle
   of the 3X's exposure. Below 11.5 V for 10 s: like ignition off.
4. **Off again.** Ask the box to shut down. Cut when it says so, or after 90 s.
5. **Parked recording** is off by default. If it is ever on: end at 11.9 V or after the set time, whichever is first.

A hardware watchdog restarts the controller; the switch stays as it was only if the last state is intact, otherwise it goes off.

## Price

Quotes taken from the makers' own calculators on 2026-12-30 (UTC) for five boards, 100 x 80 mm, 4 layers, ENIG, 2 oz outside:

| | Boards | Shipping to the US | Total |
|---|---|---|---|
| JLCPCB, 3 to 4 days | $61.30 | $25.54, duties included | **$86.84** |
| PCBWay, 4 to 5 days | $177.46 | $26.55, duties extra | **$204.01** |

With 1 oz copper outside JLCPCB asks $25.50, with OSP finish as well $8.00. The calculators differ in default material (JLCPCB TG135 and 0.5 oz inside,
PCBWay TG150 and 1 oz inside), which is part of the gap.

Assembly can only be quoted with finished files. Calculated from JLCPCB's published fees (standard, one side, two boards): setup $25.56, stencil $8.21,
about 25 feeders at $1.53, fixtures $16.42, handling from $14.93, hand soldering $3.58, joints and X-ray a few dollars: **about $115**. Parts for one board come to
**about $50** ([board-bom.csv](board-bom.csv); most lines are estimates). So two finished boards cost about $310, and with a second round $430.

## Before ordering

1. Draw the schematic in KiCad from this page and check every value against the datasheets (boost loop, clamp energy, MOSFET losses at 9 V and 96 W).
2. Route it, run the design checks, get the live assembly quote.
3. On the bench: reverse battery, 6 V dip for 100 ms, 16 V for an hour, short on every output, 70 W for an hour at 60 °C, 0.1 mA when off, a box that hangs.
4. Only then the car.
