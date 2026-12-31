# Our own torque interceptor for the Sonata: design and feasibility

Study of 2026-12-30, updated that evening after the standstill test. **Nothing is built, bought or changed on the car.** "Measured" means this car's own recordings. "Design" is a proposal that nobody has tested. The wider comparison is in
[STEERING-HARDWARE.md](STEERING-HARDWARE.md).

## The short answer

1. **It would very probably work.** It was done on Hyundai's sister cars: the open project OSCC steered a Kia Soul and a Kia Niro this way [1]. On this car the motor already adds its answer to a hand on top of the 3X's request (measured).
2. **It takes little.** A faked hand of about 1.1 to 1.9 Nm would hold ordinary corners. 2 to 3 Nm would give much of what you use to turn in at walking speed.
3. **The hard part is not the electronics but one fault.** If the box sends a full-strength signal by mistake, the motor is stronger than you are. So the limit has to be in the hardware, twice, and not only in a program.
4. **It is now the main path to more strength.** The standstill test is done: the lane-keeping input takes 409 and faults at 432 ([below](#why-this-is-now-the-main-path)). The first step costs nothing, the first experiment
   only listens to the sensor of a used column on a bench: about $640.
5. **For the road: no**, until it has two independent halves and someone outside has checked it. The people building one for Ford were quoted $50,000 to $150,000 for that check alone [2].

## Why this is now the main path

Bryan ran the test on 2026-12-30 at 21:02 ET, standing in the driveway (measured, route `00000024--ac8b6f1c69`):

| Request | Side | Held | Motor output: middle, highest | Wheel turned | Result |
|---|---|---|---|---|---|
| 409 | left | 2 s | 15.3, 17.0 | 9.2° | passed |
| 409 | right | 2 s | 15.1, 17.1 | 12.5° | passed |
| 432 | left | **not held** | 16.7, 17.6 while rising from 409 | 10.6° | **temporary fault 0.07 s after passing 409** |

- **409 stands for driving. 432 is not adopted**, and 456 to 512 were never reached. The fault cleared after 0.15 s, there was no permanent fault and no hand on the wheel.
- **There was no usable hold above 409.** The unit flagged the fault after seven messages above 409, just as the request reached 432. The 2 s with an output above 16.2 in the recording are nearly all from the two holds at 409.
- **It looks like a check of the number asked for, not of the load:** the output was hardly higher than the peaks at 409, which were held without a fault. One fault doesn't prove that, nor the exact limit between 409 and 432.
- An interceptor leaves the request at 409 or below and works through the sensor instead, so it doesn't meet this check. Whether the unit has another one for the sum of both is a question for the bench. With a real hand added there was none in the recordings.
- A short rolling test of 432 is designed in `STEERING-ROLLING-TEST.md` (branch `whiskerspilot-steering-rolling-test`), not approved or driven. By this result I expect the same fault there.

## What it is

The power steering measures how hard the driver turns the wheel, and its motor helps. The interceptor sits in the cable between that sensor and the power steering's computer. It passes the real value on and adds a small amount, so the computer helps more.

```
 steering wheel
      |
 [torque + angle sensor] --torque, 2 channels--> [ INTERCEPTOR ] --torque, 2 channels--> [power steering computer] --> motor
      |                                             |      ^
      +------------ angle: straight through --------+------|-----------------------------> [power steering computer]
                                                           |
                              speed, wheel angle, 3X's command (CAN), 12 V
```

It gets around the lane-keeping input and its cap. **It must not get around our own limits:** panda can't see this wire, so the box needs its own, and panda has to check the command as it does today.

## What is known about the sensor in this car

| Question | Answer | How sure |
|---|---|---|
| What is it? | One torque and angle sensor (TAS) inside the column | Hyundai's bulletin for this column [3] |
| How is it wired? | A short cable from the column housing, under a rubber grommet, to a plug on the computer | Same bulletin |
| Can the cable be unplugged? | On the sister cars yes: Kia shows it as a loose cable with a plug at each end [4] | Seen for the 2016 to 2017 Optima and Sorento, **not for ours** |
| Is the cable a spare part? | For the older Sonata: 56397-C1100, $46 to $86 [5]. 56397-L1000 is listed for "K5 and Sonata" [6] | Number for this car **not confirmed** |
| Two channels? | Almost surely, as every source on such sensors describes two that are compared | Not seen for this car |
| Signal: analog voltage, PWM or SENT (small digital packets)? | **Unknown.** The Kia Soul: two mirrored analog voltages [1]. Mando-Hella, a maker of such sensors, describes SENT and PWM [7]. Ford's trucks: SENT [2] | The first thing to measure |
| Number of pins, voltage, range in Nm | Unknown | In Hyundai's wiring diagrams (paid) or on the bench |

What the computer watches, by its fault codes: sensor signal (C1290), sensor voltage (C1112), angle (C1259), zero point (C1261) [3]. A clumsy signal therefore ends in a warning lamp **and no power steering**.

**Damage:** for this column Hyundai says to replace the whole unit if something is wrong with this wiring [3]. New that is $1,609, used about $175. So the car's own cable is never cut. A second cable is.

## How much faked hand is needed (measured)

67 recorded minutes. Motor output for the driver's hand alone, middle values:

| Hand | 5 to 12 mph | 12 to 20 mph | 20 to 30 mph | 30 to 45 mph |
|---|---|---|---|---|
| 1 Nm | 1.4 | 1.0 | 0.7 | 0.7 |
| 1.5 Nm | 4.2 | 3.1 | 2.1 | 1.7 |
| 2 Nm | 10 | 7 | 5 | 4 |
| 2.5 Nm | 20 | 13.5 | 7.5 | not enough data |
| 3 Nm | 31 | 23 | not enough data | not enough data |

- **The power steering helps less at speed by itself.** The interceptor keeps that.
- **It adds to the 3X's request.** With the 3X steering, 2 Nm of hand at 12 to 20 mph gave 7.6 on top of it; without the 3X it was 7.0. At 1.5 Nm: 3.8 against 3.1.

With the 3X at its 14.4 (request 384):

| Goal | Extra output | Faked hand, 5 to 12 mph | Faked hand, 12 to 20 mph |
|---|---|---|---|
| As much as a request of 512 | about 5 | 1.6 Nm | 1.8 Nm |
| Hold ordinary corners (16 to 20 in all) | 2 to 6 | 1.1 to 1.7 Nm | 1.3 to 1.9 Nm |
| Turn in like you, the gentler half | 10 to 20 | 2.0 to 2.5 Nm | 2.3 to 2.9 Nm |
| Turn in like you, the quickest | 35 | 3.2 Nm | not enough data |

**512 isn't available: the unit faults at 432.** So holding ordinary corners needs this too, not only quick turning-in. Nothing was measured for a hand at a full standstill. These numbers assume the computer can't tell a faked hand from a real one.

## Design

### Two ways to add the signal

| | A. Analog sensor | B. SENT or PWM sensor |
|---|---|---|
| How | The sensor's wire stays connected through a small resistor. A tiny current through it shifts the voltage | The box reads each packet, adds the amount, writes a new packet with a new checksum |
| Without power | **The real sensor simply passes through** | A relay has to connect the real sensor again |
| Hard limit | The resistor and the supply set the most it can ever shift | Only a second chip that compares in and out, and opens the relay |
| Delay | None worth mentioning | About one packet, up to 1 ms (from the SENT timing, not measured) |
| Verdict | Much the safer one, **if the sensor allows it** | Four chips and two separate halves, as the Ford project plans [2] |

For scale: on the Kia Soul the channels are 2.39 V + 0.135 V and 2.42 V − 0.145 V per unit of torque [1]. If that unit is Nm, 3 Nm is a shift of 0.4 V, up on one wire and down on the other.

**Add an offset, never multiply.** Multiplying the driver's hand makes the whole steering more nervous and can make it shake. An offset leaves its response alone and has a clear maximum.

### The board

| Part | Choice for the bench | Needed for a car |
|---|---|---|
| Processor | Two STM32G474 boards, one per channel ($16 to $20 each) [8] | Four, from two makers, in two electrically separate halves, or chips made for safety |
| Two channels | Each half makes its own signal from its own sensor wire. Neither can write both | Same |
| Bypass relay | Closed when there is no power: the real sensor goes straight through. Both channels switch together | Two relays in a row, contact position read back |
| Watchdog | Outside the processor. No sign of life for 10 ms: relay drops | One per half, able to stop the other half too |
| Link to the 3X | **CAN, not USB**, so that panda checks every command | Own message number, counter and checksum |
| Power | 12 V from ignition, fused. The sensor keeps its own supply from the computer | Protected against load spikes and reversed polarity |

The relay takes 1 to 3 ms to switch (typical, estimate). Whether the computer forgives a gap that long is unknown. The Kia computer went into its fault state when the signal jumped, and OSCC first moved its signal to the real value before switching [1].

### Limits (starting values, all enforced in the box)

| Limit | Value | Why |
|---|---|---|
| Most added hand | 3.0 Nm up to 12 mph, 2.0 at 20, 1.0 at 30, **0 from 35 mph** | You use up to 2.5 Nm in nine of ten moments, 4.1 in 99 of 100 (measured) |
| Rising | 3 Nm per second | Nine of ten of your own movements are slower (measured) |
| Falling | 15 Nm per second | Giving back must be quick, but not a jump |
| Sideways force | Nothing added beyond 2.5 m/s², from speed and wheel angle | 3 Nm at 12 mph could otherwise turn too sharply |
| Command older than 50 ms, wrong counter or checksum | Fade to zero, then relay | The 3X may restart at any time |
| Speed or wheel angle missing or not believable | Zero | Without them no limit holds |
| The two channels disagree, or in and out differ by more than allowed | Relay at once, off until the next start | |

### You always win

1. **By force.** With 3 Nm added, 3 Nm of your hand the other way cancels it completely, and the motor stops helping it. That is about what a normal corner takes. It holds even if every program has failed, **as long as the 3 Nm is a hardware limit**.
2. **By program.** More than 0.5 Nm of your hand against it removes the offset within about 0.2 s.
3. **The real hand must still be known.** The computer reports the faked value on CAN (0x251). The 3X and panda would take the box for you, and would notice you too late when you pull against it. So the box sends the **real** torque in its own message, and
   openpilot **and panda** must use that one. This is a change in panda's safety code with its own tests, and your yes.

Comma's warning is about point 1: "you can end up with a car that the driver cannot physically steer" [9]. That happens when a fault sends full scale instead of 3 Nm. At full scale the motor gives about 100, seven times today's 14.4.

### Calibration
- Zero: wheel released, standing, engine on, both ways to full lock and back. The offset must be 0 within 0.05 Nm.
- Scale: a torque wrench on the wheel nut of the **bench** column, −5 to 5 Nm, both channels, cold and warm. Compare with the hand torque the unit reports on CAN (128 units per Nm).
- The angle wires are never touched, so the steering angle needs no new calibration.

## What can go wrong

| Fault | What happens | Answer | What is left |
|---|---|---|---|
| Box loses power | Real sensor again, less help in the middle of a corner | Relay closed without power; way A needs none | The car runs wide. Your hands have to be there |
| One channel wrong | Computer sees a mismatch: warning lamp, **power steering off** | Separate halves | Heavy steering until the next start |
| **Both channels wrong the same way** | The computer believes it | Hard limit, second chip, two chip makers | **The dangerous one.** The reason for the outside check |
| Relay sticks | Bypass doesn't work | Two in a row, tested at every start | |
| Signal held still too long | Mazda's version faults after about 1.9 s of an unchanged command [10] | The real sensor's movement stays in the signal | Unknown for Hyundai |
| Steering starts to shake | Delay in the loop | Way A, or under 1 ms | Must be measured |
| Motor gets hot | The computer protects itself (C1603) and helps less | Time limit at full offset | |
| Loose plug, water, vibration | Warning lamp or no power steering | Car-grade plugs, tested | Ordinary DIY plugs are not good enough |

Power steering belongs to the strictest safety class for cars, ASIL-D. comma: if the chip "would not be acceptable for use in an EPS module, it is not acceptable for use in a torque interceptor", and "even at comma we don't feel comfortable doing it" [9].
Ours would not meet that class, and I wouldn't call it safe because the bench tests pass. Law and insurance: as in [STEERING-HARDWARE.md](STEERING-HARDWARE.md#law-insurance-warranty).

## Cost

Nothing is ordered. Every purchase is Bryan's decision.

| Part | Low | Expected | High | Basis |
|---|---|---|---|---|
| Used column 56310-L0010, with computer and motor | $175 | $175 | $300 | Listing [11]. Other used 2020 columns: $232 [15] |
| Its shipping, about the size of a suitcase and heavy | $50 | $100 | $200 | Estimate |
| 12 V: car battery with charger, or a used server supply | $60 | $100 | $200 | Estimate. A 60 A lab supply would be $845 [16] |
| Two-bus CAN board, ESP32-CAN-X2 | $50 | $50 | $50 | $49.95 [13] |
| Measuring: multimeter, simple 8-channel logic analyzer, one STM32G474 board | $55 | $66 | $85 | Analyzer $23 [12], board $16 to $20 [8], multimeter estimated |
| Frame, clamps, fuses 10 and 40 A, emergency stop, torque wrench | $80 | $150 | $300 | Estimate |
| **Stage 1: wake up and listen** | **$470** | **$641** | **$1,135** | |
| Second sensor cable to cut up | $46 | $60 | $111 | Older Sonata's cable [5]. Number for this car not confirmed |
| Second STM32G474 board | $16 | $18 | $20 | [8] |
| Two bypass relays, two contacts each, closed without power | $10 | $15 | $25 | Estimate |
| Plugs and wire that fit the sensor cable | $20 | $30 | $60 | Estimate, the plug isn't identified |
| Watchdog, drivers, resistors, box | $10 | $25 | $35 | Estimate, depends on the signal type |
| **Stages 1 to 3 together** | **$572** | **$789** | **$1,386** | |

- **Changed from the first version:** the $149 logic analyzer is gone. It only reads digital signals, so it would be blind if the sensor is analog. The STM32G474 board reads both, and is needed later anyway. Shipping is now counted.
- **Buy stage 1 only, and the column first.** The parts of stage 2 can't be chosen before the signal is known.
- A proper board with two separate halves: perhaps $500 to $1,500 more in parts and trial boards (estimate). The outside check: $50,000 to $150,000, as quoted to the Ford project [2].
- For comparison, Mazda's ready-made one is listed at about $314 to $471 [14]. It doesn't fit: other sensor, other plugs.
- **Your time (estimate):** a weekend to set up the column and listen, then some weekends of bench tests, plus waiting for parts and boards. The programs are my part and are not what takes long. The Ford project has a working bench version and expects production in mid-2027 [2].

## Against the other ways

| | Higher request | **Interceptor** | Changed firmware | Own motor controller |
|---|---|---|---|---|
| Money | $0 | $789 bench | $175 to $900 bench | $600 to $1,200 bench |
| Gain | **None above 409** | Two to three times below 12 mph | Perhaps 1.5 to 3 times | All of it |
| Will it work? | **No: fault at 432** | **Very probably** | Unknown: no way in is published for this unit | Yes, after much work |
| Car's own help and speed adjustment | Stays | **Stays** | Stays | Gone |
| Car's own fault checks | All stay | Stay, but **they are being lied to** | Mostly stay | Gone |
| Extra parts that can fail | None | Box, relay, plugs | None | Everything |
| Back to normal | Software | Unplug, original cable back in | Flash or swap | Swap |
| In the car | 409 stays, no more | No, not without the outside check | No | Never |

If a way into the firmware were found, it would be the better one: no extra box, and comma calls a small change there "likely much safer" [9]. The interceptor is the better bet for learning something, as it doesn't depend on breaking a lock.

## Bench plan

**Stage 0: before any money ($0)**
1. **Photos** under the dash, engine off, **without unplugging anything**: the cable between the column housing and the power steering's computer, its plug, and the label on the unit.
2. **A dealer's parts desk:** is there a "cable assembly, sensor" (56397) for this VIN, or only the whole column?
3. **The wiring diagram** for the power steering in Hyundai's service information (paid access, price not checked): number of wires, supply, signal type. It could answer the biggest question before the column is bought.
4. **The seller of the column:** photo of the label (56310-L0010 or its successor 56310-L0210), computer and motor included, sensor cable and plugs not cut.

**Stage 1: the first experiment. Wake up and listen, change nothing (about $641)**
1. Clamp the column, wheel end free of hands. Emergency stop in the 12 V line. **First power-up with a 10 A fuse**, later 40 A. Hands off whenever it has power: it can break fingers.
2. Play the car's recorded CAN messages to it, without the unit's own, speed 0. See whether it wakes up without fault codes.
3. Multimeter on each sensor wire first, then the analyzer: supply, number of signals, analog, PWM or SENT. Probe at the back of the plug, cut nothing.
4. Turn it with the torque wrench from −5 to 5 Nm, fixed to the frame and not held by hand. Record both channels, the torque the unit reports (0x251) and the motor's output, at played speeds of 0, 10, 20 and 30 mph.
5. **The 432 question, without the car:** raise the request slowly above 409, with the shaft free and then clamped, at played speeds of 0 and 15 mph. If it always faults at the same number, it is a check of the number.

| Result | Then |
|---|---|
| Signal type clear, both channels follow the wrench, motor's answer within about a quarter of the table above | Stage 2 |
| The unit doesn't wake up after two weekends | Stop, sell the column |
| Sensor built into the computer without a cable, or packets protected against copying | Stop. The same column can still show whether the firmware can be read |

**Stage 2: add the offset (about $148 more)**
1. Box in the second cable, with the relay closed: the unit must notice nothing for an hour.
2. Relay open, offset 0: the box passes the real value on. Again nothing for an hour.
3. Offset in 0.25 Nm steps up to 3 Nm, both ways, against a spring. Then together with a request of 384 and 409.

**Stage 3: break it on purpose ($0)**

Every fault in the table above, 100 times each: power off, one wire off, one channel wrong, processor stopped, CAN gone, relay stuck, speed missing. **One case above the 3 Nm limit, or one lost bypass, ends the project** until the design is changed.

**Stage 4: a decision, not a step.** Two separate halves on a proper board and an outside check. Without them it stays on the bench. **The car is not part of this plan.**

**Time for Bryan (estimate):** stage 0 an hour, stage 1 one or two weekends, stages 2 and 3 some weekends more, plus delivery times.

### Risks of the project itself

| Risk | How likely (judgment) | What limits it |
|---|---|---|
| Injury at the bench: the motor turns a shaft with great force | Real, whenever it has power | Clamp, emergency stop, small fuse first, no hands |
| The unit misses other computers and stays in a fault state | Medium. The biggest risk to the $641 | All of the car's messages are recorded and can be played |
| Wrong column, or one with a cut cable | Medium | Label photo before paying |
| Sensor is SENT with protection, or has no separate cable | Unknown | Stage 0 |
| It works on the bench, and the wish to try it in the car follows | High | Stage 4 is a separate decision |

## What is not certain

- Everything about this car's sensor signal. One look at the bench decides between way A and way B.
- Whether a faked hand looks real to this computer over a longer time. The recordings show real hands only.
- Above 20 mph with more than 2.5 Nm there is too little data. That is one more reason to stay at zero there.
- The exact limit of the request, and whether it is the same while rolling. The test had one fault, standing still.
- OSCC's code replaces the driver's torque instead of adding to it, and says nothing about the 2020 column. Its last change is from 2019.
- MoreTorque's price page and one paper refused the tool used here. Their facts come from search summaries.

## Sources

1. OSCC: https://github.com/PolySync/oscc , wiki pages Hardware-Steering and Firmware-Steering, `kia_soul_petrol.h`, `kia_niro.h`, `steering_control.cpp` (read)
2. BluePilot, interceptor for Ford: https://docs.bluepilot.dev/torque-interceptor/ and its pages "safety overview" and "October 2026 update"
3. Hyundai 20-ST-001H-2, includes the 2020 Sonata: https://static.nhtsa.gov/odi/tsbs/2020/MC-10180981-0001.pdf , pages 8 and 9
4. Kia CHA114, pages 6 to 8, with photos: https://static.nhtsa.gov/odi/tsbs/2022/MC-10209439-0001.pdf
5. 2015 to 2017 Sonata: https://static.nhtsa.gov/odi/tsbs/2022/MC-10207815-0001.pdf ; prices: https://www.ebay.com/itm/267142695930 (search summary)
6. https://parts.wheatonhyundai.ca/p/Hyundai__/CABLE-ASSY-SENSOR/121872167/56397L1000.html (search summary)
7. "Torque and Angle Sensor for EPS Systems", 2012-01-0941: https://www.scribd.com/document/944782301/2012-01-0941 (search summary)
8. https://octopart.com/part/stmicroelectronics/NUCLEO-G474RE (search summary)
9. https://blog.comma.ai/safer-control-of-steering/
10. https://github.com/StarPilotHQ/StarPilot/pull/296
11. https://ahparts.com/buy-used/2020-hyundai-sonata-shaft-steering-column-assy-56310-l0010-56310l0010/437752-1
12. 8 channels, 24 MHz, $22.95 in one listing (search summary). Whether its program decodes SENT wasn't confirmed
13. https://www.cnx-software.com/2024/06/17/autosport-labs-esp32-can-x2-board-combines-two-can-bus-transceivers-with-automotive-grade-power-supply/ (search summary)
14. https://torqueinterceptor.com/en-us/collections/all (search summary, prices differ between pages)
15. https://www.morrisrose.com/parts/HYUNDAI/SONATA/D8370/2020/STEERING_COLUMN/927626 (search summary, no part number shown)
16. B&K Precision 1900B: https://www.digikey.com/en/products/detail/b-k-precision/1900B/5957493 (search summary)

Measurements: `standstill432.py` (standstill test) and `fakehand.py` in `whiskers-lab\steering-hardware`.
