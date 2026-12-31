# More turning power: what hardware can and can't do

Research of 2026-12-30, updated that evening with the standstill test, for the 2020 Sonata SEL Plus (1.6T) with a comma 3X. Nothing on the car was changed. Numbers marked **measured** come from this car's own
recordings; prices are listings found that day; **estimate** means nobody has measured it.

## The short answer

1. **The steering motor is not the weak part.** With WhiskersPilot steering at its limit, the motor reports an output of about 14 to 15. When the driver turns the wheel at
   parking speed, the same motor reports up to 100. WhiskersPilot gets about a seventh of what the motor can give.
2. **The limit is the lane-keeping input of the power steering's computer**, and the cap that openpilot and panda put on it (384, now 409 at low speed). A bigger motor, other gears
   or a stronger battery would change nothing.
3. **409 is the most that input takes.** Tested standing in the driveway on 2026-12-30: 409 passed on both sides, 432 gave a temporary steering fault at once ([result](#b-the-units-real-limit-tested)). **409 stands for driving, 432 is not adopted.** Software alone has nothing more to give here.
4. **More strength now means hardware**, and the main path is an own [torque interceptor](TORQUE-INTERCEPTOR.md): on a bench, about $640 for the first experiment, **not in the car** without an outside safety check. The same used column would also show whether the
   firmware can be read, the other way left. Nothing is ordered.
5. **Don't buy:** a motor for the steering wheel, a parking-assist hack, a separate motor controller, or the N Line's rack for this purpose.
6. **There is no 180° cap on this car.** Its lane-keeping input still moved the motor with the wheel at 180 to 363°, with hardly any hand on it. The other claims from the Gemini chat are checked [below](#the-gemini-chat-checked).
7. **Physical changes** ([below](#physical-ways-to-turn-better)) mostly don't help. A quicker steering ratio makes it **worse**: the 3X would lose a third of its force. More steering lock
   and rear-wheel steering make U-turns tighter, but no kit was found and the 3X doesn't use the lock it has. The only physical thing with a big gain is a motor that turns the steering wheel, and that belongs on a closed test site.

## What the car has

| | |
|---|---|
| Power steering | Motor on the steering column (C-MDPS). Part 56310-L0010, software `DN8 MDPS C 1.00 1.01`, read from the car. Hyundai now sells 56310-L0210 instead |
| Motor and computer | One unit, the "power pack" (56370), on the column [1] |
| Steering ratio, lock to lock | 13.27 to 1, 2.6 turns, so about 470° each way [2]. Measured: up to 481° |
| Turning circle | 35.9 ft from curb to curb [2] |
| How the 3X steers | A torque request 100 times a second (`LKAS11`), the way the factory lane keeping does. There is no "go to this angle" |
| Parking steering | None: the unit reports its parking function (`CF_Mdps_SPAS_FUNC`) as 0 in all nine minutes looked at, and its lane-keeping function as 1 |

## Where the turning really stops

| Limit | Value | Who sets it | Does it matter? |
|---|---|---|---|
| **Torque request** | 384; 409 up to 34 mph with More Steering Power | openpilot and panda | **Yes, first** |
| **How fast torque may rise** | 3 per 10 ms: 1.3 s from nothing to 384 | openpilot and panda | **Yes, second.** At 10 mph the car rolls 19 ft in that time |
| Torque above 85° of wheel | The request is dropped for 2 of every 91 messages, as the unit faults without that | The power steering; worked around | Little. It still steers at 180 to 363° ([measured](#does-it-steer-past-180)) |
| Driver's hand | More than 0.4 Nm **against** the 3X takes torque away | openpilot and panda | Not when the hand helps |
| What the unit accepts | **409 yes, 432 no** (temporary fault, measured) | Power steering firmware | **Yes. It is the end for a higher request** |
| Motor strength | About 7 times what is used now | Motor | No |
| Steering lock | 470° | Rack | No: 300° is already a radius of about 7 m |

### Measured on this car

67 recorded minutes at 384, then today's drives, which ran with 409.

| Torque request | Motor output |
|---|---|
| 128 to 159 | 5.6 |
| 256 to 287 | 10.3 |
| 352 to 383 | 14.1 |
| 384 | 14.4 |
| **409** (5.1 s in three places, at 20 to 32 mph) | **14.7 to 15.3** |
| Driver turning the wheel, up to 5 mph | up to 100 |

- **Output still followed the request at 409, and there was no steering fault** in those three minutes. Five seconds is little, and none of it was below 20 mph. The standstill test added 2 s on each side at 0 mph, also without a fault.
- At the limit the car held 1.4 to 1.7 m/s² sideways at 16 to 21 mph and mostly 1.9 to 2.4 at 24 to 34 mph.
- The unit of the motor's output isn't documented. Only the ratios are used here. 100 looks like the top of the scale.

### Does it steer past 180°?

**Yes.** In ten recorded minutes from seven drives the 3X was steering for 24.7 s with the wheel past 180°. The power steering reported the 3X's request as active for 24.1 s of that. The rest fits the short cuts openpilot makes on purpose
above 85°. The unit's lane-keeping fault flag never came on.

| Drive | Wheel | Speed | Request | Motor output | Driver's hand | Length |
|---|---|---|---|---|---|---|
| 0x0c, minute 1 | 345 to **363°**, still turning in | 5 mph | 293 to 384 | 12 to 17 | 0.2 Nm | 0.3 s |
| 0x01, minute 56 | 224°, held | 10 mph | 384 | 13 to 16 | 0.2 Nm | 0.4 s |
| 0x07, minute 1 | 188 to 180° | 11 mph | 233 to 384 | 8 to 16 | 0.2 Nm | 0.4 s |

- With the hand under 0.5 Nm, a request of 300 or more gave a middle output of 14.4 past 180° and 13.5 below 60°. **The strength is the same at every wheel angle.**
- What this doesn't show: a long turn past 180° with no hand at all. These are fractions of a second, and the driver was turning the wheel just before or after most of them. The 24.7 s include turning by hand.
- Drive 0x23, with nothing above 62°, had no such moment. That is why it couldn't answer the question.

**Lot test for the long turn** (no new panda limit needed, today's 384 is enough): dry, empty lot, second person at the laptop with openpilot's joystick mode, 5 to 8 mph, hands around the wheel without holding it, foot over the brake. Raise the torque
step by step in one direction until the wheel is past 180°, hold two seconds, then the other direction. Stop at a dash warning or a jerk. Pass: the wheel holds or keeps turning, and the output follows the request. Joystick mode hasn't been tried on this car yet.

### 384/409 or the unit's own cap?

**Up to 409 openpilot's and panda's, above that the unit's own.** At 384 and 409 the output followed the request. At 432 the unit gave a fault. The exact number in between isn't known.
"Turn Exceeds Steering Limit" is openpilot's own message about its own request, not a report from the power steering.

### How much more a corner needs

By hand and by the 3X at the same speed and wheel angle, 1 Nm of the driver's hand is worth about 2 units of motor output. With that (estimate, good to perhaps a quarter):

| | Motor output needed | Against 14.4 at 384 |
|---|---|---|
| Hold the wheel in a corner: 160 to 300°, 7 to 15 mph | 16 to 20 | 1.1 to 1.4 times |
| Turn in as fast as the driver does, usual peaks in 33 corners | 25 to 50 | 1.7 to 3.5 times |

So **a third more would hold most corners**, if the car turns in more slowly than a person. The request can't give that, as the unit stops between 409 and 432. Driving corners like a person takes two to three times as much. More torque also
doesn't make the driving model choose the corner, or wait for oncoming cars: see [TURNS.md](TURNS.md).

## The options

Ordered by what I would do.

| | Option | Gain | Money | Work | Risk | Verdict |
|---|---|---|---|---|---|---|
| A | More Steering Power, 409 | +6.5% requested, about +5% measured | $0 | Done, on since 2026-12-30 | Low so far | **Keep** |
| B | Find the unit's real limit | **None above 409** | $0 | Done 2026-12-30 | | **Done: 432 faults** |
| C | Let torque rise faster at low speed (4 instead of 3) | Full torque after 1.0 instead of 1.3 s; 11 to 17% less shortfall (replayed) | $0 | Done, on in the drive settings since 2026-12-30 | Low to medium | **Keep, watch the first drives.** No drive looked at yet |
| D | Tire pressure, alignment, steering joints | Small; up to about 12% when parking if tires are low | $0 to about $200 (estimate) | One shop visit | Very low | **Do it if due anyway** |
| E | Change the power steering's firmware, on a spare unit | Perhaps 1.5 to 3 times (estimate) | $175 used column, about $500 to $900 with bench gear (estimate) | Months, may fail | Low on the bench, **very high in the car** | Second path, same column as I |
| F | Rack-mounted power steering from the N Line | About 7% from the ratio at best; more torque unproven | $500 used or $2,260 new, plus column, wiring, labor: about $2,500 to $5,000 (estimate) | Several days, coding | High | No |
| G | Column of a Sonata with parking assist | Full lock, at parking speed only | $300 to $1,600 for the part | Column swap and new software | High | No |
| H | Motor on the steering wheel | Large: the car's own power steering helps it like a hand | $300 to $620 | Custom mount | **Very high** | No on the road |
| I | Torque interceptor, our own | Two to three times below 12 mph | About $640 to listen, $789 for the bench | New electronics | **Very high** in the car | **Main path, bench only**: [plan](TORQUE-INTERCEPTOR.md#bench-plan) |
| K | Full bypass with an own motor controller | All of the motor | $600 to $1,200 for a bench (estimate) | Months | **Extreme** in the car | No; bench only as a hobby |
| J | Bigger motor, other gears, stronger battery, better angle sensor | None | | | | Pointless |

### A. 409, already on
It is on in the "drive" settings. Look at every drive for `steerFaultTemporary` while steering. One such fault, and it goes off.

### B. The unit's real limit, tested
Bryan ran it on 2026-12-30 at 21:02 ET, standing in the driveway with the brake held, on a test version that was taken out again right after.

- **409: passed**, 2 s each side. Motor output 15.3 left and 15.1 right, the wheel turned 9.2° and 12.5°.
- **432: temporary steering fault**, 0.07 s after the request passed 409. It cleared after 0.15 s. No permanent fault. 456 to 512 were not tried.
- The output above 409 peaked at 17.6, against 17.0 and 17.1 during the two holds at 409. So there is **no measured gain** from 432, and the fault doesn't look like overload. It fits a check of the number asked for (judgment, one fault).
- A rolling test could show whether that differs while driving. It is designed in `STEERING-ROLLING-TEST.md` (branch `whiskerspilot-steering-rolling-test`), not approved or driven. By this result I expect the same fault. The bench can answer it without the car.
- The test version isn't to be installed again or merged into a driving version.

### C. Faster rise
- **The faster rise is built, off by default in the code, and on in the drive settings by Bryan's word.** No drive with it has been looked at yet. A steering fault or a jerk: turn it off first. Branch `whiskerspilot-panda-deep`, switch `WhiskersLowSpeedTorqueRate`, 4 per message below 34 mph. panda's check over 250 ms has to go from 112 to 150 for it:
  its window is a little longer than 250 ms, and a few messages arriving together would pass 112 and cut the torque to zero. (An earlier version of this page said 112 was enough. That was wrong.)
- It helps less than the time to full torque suggests: with today's recorded requests replayed, the average shortfall is about 11% smaller at 11 to 22 mph and 17% at 22 to 34 mph.
- It has not been tested at the unit: the standstill test used the usual 3 per message.

### D. Less load on the steering
Low tires, worn joints and wrong alignment make the wheel heavier. Set the pressure on the door sticker, cold. If the car pulls or the tires wear unevenly, have the alignment checked and set **to Hyundai's values**.
Less caster than specified makes steering lighter and the car worse at holding straight, so it isn't worth it. Don't pump tires above the sticker for this either: it costs grip.

### E. Firmware of the power steering
This is the only hardware-side way to a big gain with the parts the car has. It was done for some Hondas and a 2010 VW Golf [13]. comma's own article calls a small change to a
table in that firmware "likely much safer" than an interceptor or faked parking mode [6]. That is a comparison, not an all-clear: the same article reminds that power steering needs the highest safety rating for cars.

For this Sonata **I found no published firmware dump, patch or flashing tool.** So it would be:
1. Buy a used column with the same number, **56310-L0010** ($175 at A&H [7]).
2. On the bench: a strong 12 V supply with a fuse, a CAN adapter, the wheel end clamped, an emergency stop. First only learn: does it wake up, take requests, report output, and **at which request does it fault?**
   That would show the exact limit and whether speed matters, though the unit needs believable speed and engine messages first.
3. Open the power pack, identify the chip, see whether it can be read. If it is locked, stop there.
4. Only then look for the limit in the program.

**A changed unit should not go into the car.** A mistake can lock, jerk or drop the steering, and panda can't stop a power steering that misbehaves by itself. Bench findings are still worth having, for the honest limit and for a spare part.

### F. The N Line's rack
The 2.5T N Line has its motor on the rack, 12.35 to 1 and 2.44 turns [2]. The part is 57700-L0000: $2,259 new [8], $500 used from a 2022 N Line [9]. openpilot lists that part under the same car model, **with the same 384 limit**.
So the swap buys a quicker ratio, not a known higher lane-keeping torque. A quicker ratio also needs more torque at the wheel for the same road wheels. It means another rack, a column without a motor, a new power cable, coding and alignment.
Whether it bolts in is not confirmed. Not worth it.

### G. Parking assist
Cars with Remote Smart Parking Assist are steered by their own computer to large angles. Older Hyundai forks used that path (SPAS) with an extra harness that **tells the power steering a false speed**. Their own notes
say 2019 and older, "newer vehicles needing more work" [10]. This unit reports no such function. comma says of faked parking mode that it "should never be used outside a private test environment" [6]. A column from a Limited might have it,
but I couldn't confirm which part number does, or what messages it needs.

**Does this car have it? Everything points to no:**
- Cars.com: Smart Park comes only on the Limited [24]. One preview calls it optional without naming a trim, so the window sticker has the last word.
- The parking messages (`SPAS11` 0x390, `SPAS12` 0x4F4, `RSPA11` 0x38C) don't appear on any of the three buses the 3X sees, in 13 full minutes from nine drives.
- The unit says "no parking function" in every message of nine minutes, and its parking state stays at 1. The old fork waits for 2 before it asks for anything [25]. Whether that is a missing part, missing program or only a setting can't be told from outside.

**Can the 3X reach the power steering? Yes to talk, no to fool it:**

| Bus at the 3X | What is on it |
|---|---|
| 0, the car | Power steering (0x251, 0x381), steering angle (0x2B0), engine with speed (0x366), wheel speeds (0x386) |
| 1 | The radar. **WhiskersPilot uses it**, so it isn't free |
| 2 | The factory camera with its lane-keeping request (0x340) |

- A parking request sent on bus 0 would reach the unit. A false speed would reach the stability control, the dash and everything else as well, next to the true one. **That must never be done on bus 0.**
- So the power steering's two CAN wires would have to be cut and led through a second device under the dash, which passes everything on and changes the speed only for the power steering.
- Gemini names the wheel speeds (`WHL_SPD11`) as the message to fake. The old fork fakes the **engine's** speed instead (`EMS_366` or `EMS11`) [25]. This car has 0x366, and its speed byte follows the real speed. Which one this unit listens to is unknown.
- That fork goes to 360°, not to full lock, and by its own notes changes back to lane-keeping torque at 30 mph. Its panda check for the driver's hand is **commented out as "bugged"** [25]. That is the check that lets a person win.

| Cost of an attempt | Money |
|---|---|
| Two-bus board: ESP32-CAN-X2 $49.95, or Teensy 4.0 with two CAN in a case $125 [26] | $50 to $125 |
| Plugs, wire, fuse so nothing in the car is cut (estimate; the plug isn't identified) | $30 to $100 |
| Used column of the same type, to try it on a bench first [7] | $175 |
| 12 V supply and CAN adapter for the bench (estimate) | $150 to $300 |
| **Bench attempt** | **about $400 to $700** |
| If the unit really lacks the function: column from a Limited | plus $300 to $1,600 |

**Verdict: no, and decided so on 2026-12-30.** The likely result is a unit that ignores the request. If it works, the car has a power steering that believes it is parked while it drives, fed by a hobby board that must never fail.

### H. Motor on the steering wheel
Motors for tractor steering (Keya KY170 and KY173, 12 V, 7 Nm, 13 Nm peak, about $299 to $616 [11]) are strong enough: the driver uses 2 to 3.5 Nm. The car's power steering would help it like a hand, without a firmware change.
But it sits in front of the airbag, can fight or injure the driver's hands, isn't built for cars, and panda doesn't guard it. Only for a private test site, and not in this car.

### I. Torque interceptor
A box between the torque sensor and the computer that adds to the driver's hand. It is sold for certain Mazdas, none for Hyundai. **Building our own is worked out in [TORQUE-INTERCEPTOR.md](TORQUE-INTERCEPTOR.md).** In short: it was done on a Kia Soul and
would very probably work here, with 1.1 to 1.9 Nm of faked hand for ordinary corners. The danger is a fault that sends full strength. B is done and gave nothing above 409, so this is the main path now: on a bench, not in the car.

### K. Full bypass: own motor controller (VESC, ODrive)
Take the motor away from Hyundai's computer and drive it with a separate controller. Gemini is right that this alone removes every limit of the unit. It also removes the unit: **no power steering for the driver** unless we write that too, from the torque
sensor up, and the car would very likely show faults for the missing power steering.

| Part | Money |
|---|---|
| Used column, never the one in the car [7] | $175 |
| Controller: ODrive S1 $149, Pro $229 [27]; VESC-type 75 V, 200 to 300 A, $235 to $310 [28] | $149 to $310 |
| Motor angle sensor, reading the torque sensor, contactor, fuse, emergency stop, supply (estimate) | $300 to $700 |
| **Bench only** | **about $600 to $1,200** |

- Not checked: whether these controllers give full current at 12 V, and whether the motor's wires can be reached without destroying the power pack. The motor has an 80 A fuse [29].
- **In the car: no.** A single wrong command at full motor power is stronger than a driver, and nothing in a hobby controller is built to notice its own failure. A sensible version needs two independent channels, which is the professional system at $50,000 and up below.

## The Gemini chat, checked

| Claim | On this car |
|---|---|
| Motor on the column, classic CAN | **True**, read from the car |
| The motor is far stronger than what is used | **True**: about a seventh is used. "60 to 80 A, 700 to 1000 W" fits the 80 A fuse [29], but wasn't measured |
| Raise 384 to 409 | **Done already**, up to 34 mph |
| Lane keeping stops at 180° | **False here**: it steered at up to 363° |
| Parking mode goes to full lock with full torque | **Unproven.** The public code stops at 360°, and this car reports no parking mode |
| Parking mode is refused above about 10 mph | Plausible, not checked. The old fork fakes the speed for that reason |
| Fake the wheel speeds for the power steering | Needs its CAN wires separated; the old fork fakes the engine's speed instead |
| Ready-made two-bus boards are enough, no own circuit board | **True** for the electronics, and the smallest part of the problem |
| Community firmware doesn't run on the 3X's panda | True as it stands, and beside the point: our panda firmware is our own, but its three buses are all in use |
| Other motor or winding doesn't help | **True** |
| Tie rods and lock stops limit the angle | True at 470°, which the 3X doesn't use |
| Only a full bypass gives full control | True, and it takes away what protects the driver (option K) |
| Without limits the driver can't take over | **True, and the reason for most of the "no" here** |

**The Reddit thread wasn't read.** Reddit refuses the tool used here, and a search didn't find its text. What is known of it comes from the notes on the chat: mostly single experiences, a 180° cap reported by one owner of a **2025 Ioniq 5**, others with Hyundai and Kia
reporting 90° turns. That one report may be right for that car, which is a newer type. It isn't right for this one.

## Physical ways to turn better

"Turning better" is two different things, and almost every part helps only one of them:

- **Steering force:** how hard the 3X can turn the wheel. This is what fails in corners today. Holding a corner needs 1.1 to 1.4 times 384.
- **Tighter circle:** how sharply the car turns at full lock, 35.9 ft now. That matters for U-turns and parking by hand. The 3X's own turns mostly end at 120 to 190° of 470°, so for the 3X it changes nothing.

Figures here are calculated from wheelbase, ratio and turning circle unless a source is given. None was tried on a car.

| Method | Force for the 3X | Circle (35.9 ft) | Parts, money | Labor | Street use | Verdict |
|---|---|---|---|---|---|---|
| Correct tire pressure | 28 psi instead of 35 costs about 12% when parking; correcting it wins that back | Same | $0 | 10 minutes | Yes | **Do first** |
| Alignment check, to Hyundai's values | Only if something is off | Same | about $100 to $200 (estimate) | 1 hour, shop | Yes | **Do if it pulls or wears unevenly** |
| Less caster, 2° less | Perhaps 15 to 20% lighter (estimate) | Same | Coilovers with camber plates $750 to $1,195 [14]; those plates are for camber, no caster part found | 1 day and alignment | Doubtful: less stable, wheel returns worse | No |
| Camber, toe, Ackermann | About none | About none | Camber plates as above | Alignment | Within Hyundai's values only | No |
| Narrower tires (215/55R17 from the SEL [15]) | Little, not known | Same, the stops are in the rack | about $600 to $1,200 (estimate) | 1 hour | Yes, if they clear the brakes | Not for this |
| Wheel spacers, other offset | **Worse**: more scrub | Same or rubbing | $50 to $200 (estimate) | 1 hour | Doubtful | No |
| Quicker ratio, 1.5 to 1 "quickener" | **Worse: a third less** | Same, 1.7 turns instead of 2.6 | $134 to $175 [16] plus adapters | Cutting and welding the shaft | No | **No** |
| The same gearbox reversed, slower ratio | **1.5 times more** | Same, 3.9 turns | As above | As above | **No**, see below | Only as an idea |
| N Line rack | About 7% less from the ratio, own motor unknown | Same or larger | See F | See F | With coding | No |
| More lock: spacers or cut stops, +3° | None | about 33 ft | Fabrication, no kit found | Days | No: joints, tires, brake hoses | No |
| Rear-wheel steering, 3° opposite | A corner of 8 m needs about 223 instead of 259° of wheel | about 33 ft | No kit found; own design, $5,000 to $20,000 and more (estimate) | Months | No | No |
| Shorter wheelbase, other track | | Shorter turns tighter | Another car | | | Not possible |
| Braking one rear wheel | None | Tighter on gravel only | | | No: the stability control fights it | No |
| Larger or smaller steering wheel | None for the 3X; larger is lighter by hand only | Same | $200 to $500 (estimate) | Airbag work | No: loses the airbag | No |
| Changed steering angle sensor | **None** | None | | | **No** | Never |
| Lighter steering by a mobility shop | None as such: 40 to 70% less for the **hand** [17] | Same | Ask for a quote | Shop, with a backup system | Yes, if done by them | Not for this |
| **Motor on the steering wheel** | **Large** | Full lock within reach | $300 to $80,000, see below | Days to weeks | Closed site only | The only one with a big gain |

### Why a quicker ratio is the wrong way round
The motor sits on the column, before the rack. The 3X may only ask for so much torque there. With a 1.5 to 1 quickener that torque arrives at the rack as two thirds: the 2.0 m/s² it holds
today would be about 1.3. It feels sportier by hand because the driver has force to spare. The 3X has none.

**Reversed, the same box would give 1.5 times the torque**, about what corners need, without touching the power steering's computer. It still isn't a street part:
- The wheel would need 390° for a corner that takes 260° now, and 3.9 turns from lock to lock. That is slow in an emergency.
- The angle sensor would read 1.5 times too much for what the wheels do. Stability control compares it with how the car turns and could brake a wheel for nothing.
- The 85° limit of the power steering's lane keeping comes earlier.
- A single racing gearbox would sit in the only link between driver and wheels. The ones for sale have a 3/4 inch, 36 spline racing connection [16], not Hyundai's.

### Tires and alignment
- An old rule of thumb for parking says the torque falls with the square root of the pressure. 28 psi instead of 35 is then 12% more, which is easy to have in December. 38 instead of 35 is only 4% less: not worth going over the door sticker, usually 35 psi [15].
- Rolling, most of the load is the sideways force times the "trail" of the tire. Caster makes about half of that trail, so less caster really does make it lighter. But that is also what brings the wheel back
  straight, and it would change what the 3X has learned about this car.
- Toe and Ackermann change how the car begins to turn and how tires wear, not how much force is there.

### More lock and rear-wheel steering
- The front axle's joints limit the lock. Common ones work to about 45 to 48° [18]; body, hoses and tires may touch earlier. Lost clearance at full lock and full bump shows up as a cut tire or a broken joint, so it has to be measured, not guessed.
- Factory rear steering has its own motor, computer and links and is tied into the stability control. For a front-wheel-drive Sonata I found nothing to buy. A fault there steers the car from behind. The honest price is a research project.

### A motor that turns the wheel
It works on the driver's side of the torque sensor, so **the car's own power steering helps it as it helps a hand**. That removes the lane-keeping limit completely. By hand, corners took this driver 2 to 3.5 Nm.

| | Torque | Airbag | Money |
|---|---|---|---|
| Tractor motor, Keya KY170 | 7 Nm, 13 Nm peak [11] | In the way | $299 to $616 plus mount |
| OptimalDrive, open design of 2026: claws on the rim | 25 Nm through a 20 to 1 gear [19] | Not stated | about €3,200 for the whole kit with pedals [19] |
| AEVIT 2.0 for disabled drivers, two motors in one housing, checked constantly [20] | Not stated | Not stated | $50,000 to $80,000 installed [21]; a used servo alone $750 [22] |
| AB Dynamics SR15 Orbit, test-track robot | 15 Nm, 20 Nm short | Stays in place [23] | On request |

- **For the street only a complete, professionally fitted system** makes sense, and those are for people who need them to drive. A used servo without its computer and backup is just a motor.
- **For a test site** the open design is the sensible base. One warning: its article says steering goes to the **center** when the commands stop [19]. In a corner that is the wrong reaction.
- What it would take here: a slip clutch so a hand always wins (about 4 to 5 Nm), a hardware emergency stop, own angle and torque limits outside the 3X, no reach into the airbag's path, and new code, as
  panda guards only the car's messages. A strong actuator can break fingers, and with 25 Nm it wins against the driver. That is worse than a car that sometimes can't finish a turn.

### First physical experiments, in this order
1. **Tires, $0.** Check all four cold against the door sticker.
2. **The driver as the motor, $0.** The recordings already hold how many Nm the hand adds. In normal corners, pull lightly the way the car already turns, enough to finish the turn. The logs then show how much is missing
   in each corner, and that is what any motor or firmware would have to supply. No part needed.
3. **Alignment printout, about $100 to $200 (estimate),** only if it pulls or the tires wear unevenly. It also shows the real caster.
4. **Done: the limit of the request** (B). It is 409, so holding ordinary corners needs more than the request can give.
5. **Next, if the wish stays:** the used column on a bench, listening to its sensor ([plan](TORQUE-INTERCEPTOR.md#bench-plan)).

## Not possible with the stock car

- **Turning like a person in every corner.** A tight right turn at walking pace takes 300° and more, with motor output of 25 to 50. The 3X gets 15.
- **Commanding an angle.** The unit takes torque only.
- **Full lock while hardly moving** (parking, U-turns, three-point turns). The load is highest there: up to 100.
- **Using the unused motor power from outside.** The 3X can only ask, and the power steering's firmware decides.
- **A guarantee against faults.** The limits inside the unit are Hyundai's and not published.
- **Promising turns from torque alone.** The driving model is a second, separate limit.

## Law, insurance, warranty

Not legal advice.
- The federal rule against disabling safety equipment names manufacturers, distributors, dealers, rental companies and repair businesses, not owners [12]. A **shop** may therefore refuse E, G, H, I and K. State inspection rules can still apply to the owner; not checked, except that Massachusetts
  forbids changes to steering or suspension that impair safe operation: https://www.mass.gov/doc/540-cmr-6-alteration-of-motor-vehicle-height/download (search excerpt).
- After a crash, changed steering is what an insurer or lawyer asks about first. The driver stays responsible.
- A changed column can cost the warranty on the steering.
- A and B change only the 3X's software and can be undone by installing the earlier version.

## Budget

| Plan | Money | What you get |
|---|---|---|
| **For driving: A** | **$0** | 409, the most this unit takes. With C on top, full torque comes sooner |
| With D | up to about $200 (estimate) | The same, with the steering as light as Hyundai meant it |
| E, bench only | $175, then up to about $900 (estimate) | Knowledge and a spare column. Perhaps nothing for driving |
| **For more strength: I, bench only** | about $641 to listen, $789 in all (estimate) | Knowledge, and a working bench model |
| F, G, H, K, and the physical changes above | $0 | Don't, except tires and alignment |

If full city corners without a hand are the goal, the better buy is some day **a car whose steering takes angle commands**, not parts for this one.

## First step

**Costs nothing:** photos of the sensor cable and the unit's label under the dash, engine off, nothing unplugged, and a question at a dealer's parts desk. Then Bryan decides whether the used column is worth about $640 with everything around it. The steps are in
[TORQUE-INTERCEPTOR.md](TORQUE-INTERCEPTOR.md#bench-plan).

**Meanwhile, free:** check the cold tire pressure. And in a corner, **a light pull in the same direction** helps the 3X: it keeps its full torque and the power steering adds its own. Pulling against it takes torque away.

## What is not certain

- The limit rests on one fault, standing still, to the left. The exact number between 409 and 432, and whether it differs while rolling, is open. No bench test was done.
- The need of a corner rests on one car, 67 minutes and a rough conversion from hand to motor.
- Today's drives were scanned for faults ten times a second in the small recordings of six drives (283 minutes); only four minutes were read in full. The only faults were at standstill and not steering, until the standstill test caused one.
- Whether a fault leaves normal power steering working was not tested. It should, as only the lane-keeping part gives up.
- Shop pages blocked some lookups, so parts for parking assist are unconfirmed. Check any part by VIN with a dealer before buying.

## Sources

1. Hyundai bulletin 20-ST-001H-2, column-mounted MDPS: https://static.nhtsa.gov/odi/tsbs/2020/MC-10180981-0001.pdf
2. Hyundai Sonata product guides, seen as search excerpts: 2020 https://www.hyundainews.com/assets/documents/original/39575-2020SonataProductGuideSpecsv1.pdf and 2021 https://www.hyundainews.com/assets/documents/original/43884-2021SonataProductGuideSpecsPDF110520.pdf. An Australian N Line sheet says column motor and 2.6 turns, so it depends on the market
3. https://github.com/holux-design/Niro-2ND-Gen-Torque-Increase (its author's claim)
4. https://community.sunnypilot.ai/t/hda1-hitting-steering-limit/2637
5. UN R79, seen in a working paper only: https://globalautoregs.com/documents/23503 and the regulation https://eur-lex.europa.eu/eli/reg/2025/3/oj/eng
6. https://blog.comma.ai/safer-control-of-steering/ (2020)
7. https://ahparts.com/buy-used/2020-hyundai-sonata-shaft-steering-column-assy-56310-l0010-56310l0010/437752-1 ; new, $1,609: https://www.hyundaipartsdeal.com/genuine/hyundai-column-assy-steering~56310-l0010.html
8. https://www.hyundaipartsdeal.com/genuine/hyundai-gear-linkage-assy-mdps~57700-l0000.html
9. https://www.weberbrothersauto.com/product/steering-rack-gear-box-1000971697-b2a023/
10. https://github.com/Circuit-Pro/openpilot
11. https://www.dcmotorkeya.com/Keya-High-Torque-50w-Automatic-Steering-Wheel-Motor-for-AGopen-pd533396948.html ; $470 to $616 at other sellers
12. 49 U.S.C. 30122: https://www.law.cornell.edu/uscode/text/49/30122
13. Honda: https://jrdsgl.com/how-to-modify-your-civics-eps-firmware-with-a-comma3x/ ; VW: https://vicone.com/files/use_case_detecting-electronic-power-steering-ecu-firmware-modification.pdf (both seen as search excerpts)
14. Rev9 $760, Godspeed $750, BC Racing $1,195, all with camber plates for this Sonata: https://rev9power.com/hyundai-sonata-dn8-2020-26-hyper-street-ii-coilover-kit-w-32-way-damping-force-adjustment.html , https://godspeedproject.com/hyundai-sonata-dn8-2020-26-monoss-coilovers.html , https://shop.redline360.com/products/bc-racing-coilovers-hyundai-sonata-2020-2021-br-series-w-front-camber-plate
15. Sizes and 35 psi: https://tirepressure.com/2020-hyundai-sonata-tire-pressure , https://www.sizemytires.com/vehicle/2020/hyundai/sonata . The door sticker decides
16. Howe 5225: https://howeracing.com/collections/steering-quickeners , https://pitstopusa.com/products/howe-steering-quickener-1-5-1-ratio
17. https://www.amsvans.com/mobility-equipment/driving-aids/drive-master-low-zero-effort-steering . Whether a car with electric steering can have it isn't stated
18. https://en.wikipedia.org/wiki/Constant-velocity_joint . More lock loads them more: https://honda-tech.com/forums/road-racing-autocross-time-attack-19/adding-extra-steering-angle-3047344/
19. News article, the paper itself was blocked: https://bioengineer.org/open-source-drive-by-wire-kit-retrofits-standard-passenger-cars-for-autonomous-research/ . Files: https://zenodo.org/records/23865931
20. https://electronicmobilitycontrols.com/products/system-overview/
21. University of Pittsburgh's estimate: http://www.vaat.pitt.edu/index.php/14-adaptive-driving/32-advanced-electronic-vehicle-interface-technology-2-0-aevit-by-electronic-mobility-controls-emc
22. https://www.ebay.com/itm/197592619132 (search excerpt)
23. https://www.abdynamics.com/track-testing/driving-robots/sr15-orbit/
24. https://www.cars.com/articles/smart-park-feature-in-the-2020-hyundai-sonata-5-questions-answered-419062 ; "optional": https://www.jdpower.com/cars/new-car-previews/2020-hyundai-sonata-preview (search excerpts)
25. Code read, branch `stable`: https://github.com/Circuit-Pro/openpilot/blob/stable/selfdrive/car/hyundai/spas_rspa_controller.py and https://github.com/Circuit-Pro/openpilot/blob/stable/panda/board/safety/safety_hyundai_community.h
26. https://www.cnx-software.com/2024/06/17/autosport-labs-esp32-can-x2-board-combines-two-can-bus-transceivers-with-automotive-grade-power-supply/ and https://www.tindie.com/products/electroneering/automotive-teensy-40-with-dual-canbus-hat (search excerpts)
27. https://eu.odriverobotics.com/shop/odrive-s1 (€149; the US shop shows $149) and https://shop.odriverobotics.com/products/odrive-pro (search excerpts)
28. Maytech 75/200 and FRCESC 75300, reseller pages seen as search excerpts: https://reach.dog/shop/michobbycom/products/in-stock-maytech-75200-200a-75v-vesc-for-electric-skateboard-efoil-robots-speed-controller-based-on-v75-300
29. https://car-box.info/hyundai/sonata/dn8-2019-2023.html (search excerpt)

Sources 14 to 18, 21 and 22 were seen as search excerpts, except the mobility shop page in 17. The tire rule of thumb is from memory; the search confirmed only that pressure matters.

Limits in code: opendbc `car/hyundai/values.py`, `car/hyundai/carcontroller.py`, `safety/modes/hyundai.h`. Related: [TURNS.md](TURNS.md), [PANDA-OPTIONS.md](PANDA-OPTIONS.md). The scripts behind the measurements are outside the repository, in `whiskers-lab\steering-hardware`.
