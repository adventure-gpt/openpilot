# More turning power: what hardware can and can't do

Research of 2026-12-30 for the 2020 Sonata SEL Plus (1.6T) with a comma 3X. Nothing on the car was changed. Numbers marked **measured** come from this car's own
recordings; prices are listings found that day; **estimate** means nobody has measured it.

## The short answer

1. **The steering motor is not the weak part.** With WhiskersPilot steering at its limit, the motor reports an output of about 14 to 15. When the driver turns the wheel at
   parking speed, the same motor reports up to 100. WhiskersPilot gets about a seventh of what the motor can give.
2. **The limit is the lane-keeping input of the power steering's computer**, and the cap that openpilot and panda put on it (384, now 409 at low speed). A bigger motor, other gears
   or a stronger battery would change nothing.
3. **Spend nothing first.** The cheapest real gain is to find out how far that input goes beyond 409, in an empty lot. About 510 would hold most ordinary corners. This changes a panda
   safety limit, so it needs the operator's yes.
4. **If the power steering refuses more than about 410, only its firmware is left.** Nobody was found who has done that for this car. The way in is a used column on a workbench, from about $175,
   never the one in the car.
5. **Don't buy:** a torque interceptor, a motor for the steering wheel, a parking-assist hack, or the N Line's rack for this purpose.
6. **Physical changes** ([below](#physical-ways-to-turn-better)) mostly don't help. A quicker steering ratio makes it **worse**: the 3X would lose a third of its force. More steering lock
   and rear-wheel steering make U-turns tighter, but no kit was found and the 3X doesn't use the lock it has. The only physical thing with a big gain is a motor that turns the steering wheel, and that belongs on a closed test site.

## What the car has

| | |
|---|---|
| Power steering | Motor on the steering column (C-MDPS). Part 56310-L0010, software `DN8 MDPS C 1.00 1.01`, read from the car. Hyundai now sells 56310-L0210 instead |
| Motor and computer | One unit, the "power pack" (56370), on the column [1] |
| Steering ratio, lock to lock | 13.27 to 1, 2.6 turns, so about 470° each way [2]. Measured: up to 481° |
| Turning circle | 35.9 ft from curb to curb [2] |
| How the 3X steers | A torque request 100 times a second (`LKAS11`), the way the factory lane keeping does. There is no "go to this angle" |
| Parking steering | None: the unit reports its parking function (`CF_Mdps_SPAS_FUNC`) as 0 in all four minutes looked at, and its lane-keeping function as 1 |

## Where the turning really stops

| Limit | Value | Who sets it | Does it matter? |
|---|---|---|---|
| **Torque request** | 384; 409 up to 34 mph with More Steering Power | openpilot and panda | **Yes, first** |
| **How fast torque may rise** | 3 per 10 ms: 1.3 s from nothing to 384 | openpilot and panda | **Yes, second.** At 10 mph the car rolls 19 ft in that time |
| Torque above 85° of wheel | The request is dropped for 2 of every 91 messages, as the unit faults without that | The power steering; worked around | Little. Hands-off turns to about 180° are in the recordings |
| Driver's hand | More than 0.4 Nm **against** the 3X takes torque away | openpilot and panda | Not when the hand helps |
| What the unit accepts | Unknown above 409 | Power steering firmware | **The open question** |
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

- **Output still followed the request at 409, and there was no steering fault** in those three minutes. Five seconds is little, and none of it was below 20 mph.
- At the limit the car held 1.4 to 1.7 m/s² sideways at 16 to 21 mph and mostly 1.9 to 2.4 at 24 to 34 mph.
- The unit of the motor's output isn't documented. Only the ratios are used here. 100 looks like the top of the scale.

### How much more a corner needs

By hand and by the 3X at the same speed and wheel angle, 1 Nm of the driver's hand is worth about 2 units of motor output. With that (estimate, good to perhaps a quarter):

| | Motor output needed | Against 14.4 at 384 |
|---|---|---|
| Hold the wheel in a corner: 160 to 300°, 7 to 15 mph | 16 to 20 | 1.1 to 1.4 times |
| Turn in as fast as the driver does, usual peaks in 33 corners | 25 to 50 | 1.7 to 3.5 times |

So **a third more would hold most corners**, if the car turns in more slowly than a person. Driving corners like a person takes two to three times as much. More torque also
doesn't make the driving model choose the corner, or wait for oncoming cars: see [TURNS.md](TURNS.md).

## The options

Ordered by what I would do.

| | Option | Gain | Money | Work | Risk | Verdict |
|---|---|---|---|---|---|---|
| A | More Steering Power, 409 | +6.5% requested, about +5% measured | $0 | Done, on since 2026-12-30 | Low so far | **Keep** |
| B | Find the unit's real limit, then raise the cap at low speed only | Up to +33% at 512, if accepted | $0 | Software, then about 30 minutes in an empty lot | Medium: a fault takes the 3X's steering away for a moment | **Do first** |
| C | Let torque rise faster at low speed (4 instead of 3) | Full torque after 1.0 instead of 1.3 s; 11 to 17% less shortfall (replayed) | $0 | With B | Low to medium | **Test with B** |
| D | Tire pressure, alignment, steering joints | Small; up to about 12% when parking if tires are low | $0 to about $200 (estimate) | One shop visit | Very low | **Do it if due anyway** |
| E | Change the power steering's firmware, on a spare unit | Perhaps 1.5 to 3 times (estimate) | $175 used column, about $500 to $900 with bench gear (estimate) | Months, may fail | Low on the bench, **very high in the car** | Only if B fails |
| F | Rack-mounted power steering from the N Line | About 7% from the ratio at best; more torque unproven | $500 used or $2,260 new, plus column, wiring, labor: about $2,500 to $5,000 (estimate) | Several days, coding | High | No |
| G | Column of a Sonata with parking assist | Full lock, at parking speed only | $300 to $1,600 for the part | Column swap and new software | High | No |
| H | Motor on the steering wheel | Large: the car's own power steering helps it like a hand | $300 to $620 | Custom mount | **Very high** | No on the road |
| I | Torque interceptor | Large | No product for Hyundai | New electronics | **Very high** | No |
| J | Bigger motor, other gears, stronger battery, better angle sensor | None | | | | Pointless |

### A. 409, already on
It is on in the "drive" settings. Look at every drive for `steerFaultTemporary` while steering. One such fault, and it goes off.

### B and C. Find the real limit (needs the operator's yes)
What others report differs by car: a 2023 Niro EV is said to run at 409 instead of 270 [3], a 2022 Sorento faults already at 275 to 384 [4]. Neither has this Sonata's unit, so only this car can tell.

- A test version with steps 409, 432, 456, 480, 512. **Only below 20 mph, ramping back to 384 by 30 mph**, with an extra safety bit in panda that is off by default, as for 409.
- It is only for the lot, and the normal version goes back on afterwards. A fault, or output that no longer follows the request, ends the series. The final value stays two steps below that point.
- Why low speed: the same torque turns the car much more sharply at speed. European rules use 3 m/s² sideways as the maximum for lane-keeping systems [5]; that is a sensible ceiling here too. Panda should not allow
  more torque where the car could exceed it.
- **The faster rise is built, off by default and not driven:** branch `whiskerspilot-panda-deep`, switch `WhiskersLowSpeedTorqueRate`, 4 per message below 34 mph. panda's check over 250 ms has to go from 112 to 150 for it:
  its window is a little longer than 250 ms, and a few messages arriving together would pass 112 and cut the torque to zero. (An earlier version of this page said 112 was enough. That was wrong.)
- It helps less than the time to full torque suggests: with today's recorded requests replayed, the average shortfall is about 11% smaller at 11 to 22 mph and 17% at 22 to 34 mph.
- The steps above 409 are not built. The panda review (`PANDA-REVIEW.md` in the handoff folder) has both tests and asks the operator once, for one session in the lot.

### D. Less load on the steering
Low tires, worn joints and wrong alignment make the wheel heavier. Set the pressure on the door sticker, cold. If the car pulls or the tires wear unevenly, have the alignment checked and set **to Hyundai's values**.
Less caster than specified makes steering lighter and the car worse at holding straight, so it isn't worth it. Don't pump tires above the sticker for this either: it costs grip.

### E. Firmware of the power steering
This is the only hardware-side way to a big gain with the parts the car has. It was done for some Hondas and a 2010 VW Golf [13]. comma's own article calls a small change to a
table in that firmware "likely much safer" than an interceptor or faked parking mode [6]. That is a comparison, not an all-clear: the same article reminds that power steering needs the highest safety rating for cars.

For this Sonata **I found no published firmware dump, patch or flashing tool.** So it would be:
1. Buy a used column with the same number, **56310-L0010** ($175 at A&H [7]).
2. On the bench: a strong 12 V supply with a fuse, a CAN adapter, the wheel end clamped, an emergency stop. First only learn: does it wake up, take requests, report output, and **at which request does it fault?**
   That alone answers B without the car, though the unit needs believable speed and engine messages first.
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

### H. Motor on the steering wheel
Motors for tractor steering (Keya KY170 and KY173, 12 V, 7 Nm, 13 Nm peak, about $299 to $616 [11]) are strong enough: the driver uses 2 to 3.5 Nm. The car's power steering would help it like a hand, without a firmware change.
But it sits in front of the airbag, can fight or injure the driver's hands, isn't built for cars, and panda doesn't guard it. Only for a private test site, and not in this car.

### I. Torque interceptor
A box between the torque sensor and the computer that fakes the driver's hand. It is sold for certain Mazdas; I found none for Hyundai. comma: "Unless you have experience with ASIL-D hardware and software engineering,
you shouldn't be messing with this" [6]. Here the sensor's harness belongs to the column: if it is damaged, Hyundai has the whole column replaced [1].

## Physical ways to turn better

"Turning better" is two different things, and almost every part helps only one of them:

- **Steering force:** how hard the 3X can turn the wheel. This is what fails in corners today. Holding a corner needs 1.1 to 1.4 times 384.
- **Tighter circle:** how sharply the car turns at full lock, 35.9 ft now. That matters for U-turns and parking by hand. The 3X stops at about 120 to 190° of 470°, so for the 3X it changes nothing.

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
4. **Lot test of the torque limit** (B). If 512 is accepted, every physical idea here is unnecessary for holding corners.
5. **Only if B fails and the wish stays:** a wheel motor on a bench, with the used column from E, never first in the car.

## Not possible with the stock car

- **Turning like a person in every corner.** A tight right turn at walking pace takes 300° and more, with motor output of 25 to 50. The 3X gets 15.
- **Commanding an angle.** The unit takes torque only.
- **Full lock while hardly moving** (parking, U-turns, three-point turns). The load is highest there: up to 100.
- **Using the unused motor power from outside.** The 3X can only ask, and the power steering's firmware decides.
- **A guarantee against faults.** The limits inside the unit are Hyundai's and not published.
- **Promising turns from torque alone.** The driving model is a second, separate limit.

## Law, insurance, warranty

Not legal advice.
- The federal rule against disabling safety equipment names manufacturers, distributors, dealers, rental companies and repair businesses, not owners [12]. A **shop** may therefore refuse E, H and I. State inspection rules can still apply to the owner; not checked, except that Massachusetts
  forbids changes to steering or suspension that impair safe operation: https://www.mass.gov/doc/540-cmr-6-alteration-of-motor-vehicle-height/download (search excerpt).
- After a crash, changed steering is what an insurer or lawyer asks about first. The driver stays responsible.
- A changed column can cost the warranty on the steering.
- A and B change only the 3X's software and can be undone by installing the earlier version.

## Budget

| Plan | Money | What you get |
|---|---|---|
| **Recommended: A, B, C** | **$0** | The real limit of this car, and up to a third more torque below 20 mph |
| With D | up to about $200 (estimate) | The same, with the steering as light as Hyundai meant it |
| If B stops near 409 and curiosity wins: E, bench only | $175, then up to about $900 (estimate) | Knowledge and a spare column. Perhaps nothing for driving |
| F, G, H, I, and the physical changes above | $0 | Don't, except tires and alignment |

If full city corners without a hand are the goal, the better buy is some day **a car whose steering takes angle commands**, not parts for this one.

## First step

**The operator decides one thing: may panda allow more than 409, below 20 mph, in a test version for an empty lot?**

If yes, that version is built with the steps from B, checked with opendbc's safety and mutation tests, and installed only for the test. Then, dry and empty lot, nobody around, hands loosely on the wheel, foot over the brake:

0. **The driving model won't drive circles in an empty lot.** openpilot's joystick mode does: it commands the torque directly, in steps of 5% (`openpilot/tools/joystick`). Today it stops at 384, so the test version has to allow the steps. A second person
   works the laptop. The driver only drives.
1. Start at 409, 5 to 8 mph, one tightening circle each way. Then one step up at a time.
2. Stop at the first dash warning, jerk or moment without steering.
3. Afterwards the recording is read: request against motor output, wheel angle reached, fault flags.
4. The normal version goes back on.

**Meanwhile, free:** check the cold tire pressure. And in a corner, **a light pull in the same direction** helps the 3X: it keeps its full torque and the power steering adds its own. Pulling against it takes torque away.

## What is not certain

- No bench or lot test was done. That 512 is accepted is a hope, not a finding.
- The need of a corner rests on one car, 67 minutes and a rough conversion from hand to motor.
- Today's drives were scanned for faults ten times a second in the small recordings of six drives (283 minutes); only four minutes were read in full. The only faults were at standstill and not steering.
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

Sources 14 to 18, 21 and 22 were seen as search excerpts, except the mobility shop page in 17. The tire rule of thumb is from memory; the search confirmed only that pressure matters.

Limits in code: opendbc `car/hyundai/values.py`, `car/hyundai/carcontroller.py`, `safety/modes/hyundai.h`. Related: [TURNS.md](TURNS.md), [PANDA-OPTIONS.md](PANDA-OPTIONS.md). The scripts behind the measurements are outside the repository, in `whiskers-lab\steering-hardware`.
