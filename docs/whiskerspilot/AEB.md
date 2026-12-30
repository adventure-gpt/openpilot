# The Sonata's own emergency braking with WhiskersPilot's gas and brake

**Where it stands: not working in your car yet, and nothing here has been tried on a car.** The Sonata's emergency braking (AEB) can only
stay on while WhiskersPilot controls the speed if its radar stays on, and that takes a small hardware change behind the front bumper. The
software for it is in this branch and passes its tests in simulation. Two Sonatas in public logs already drive with their radar kept
on this way.

What your own drives of 2026-12-28 show: in the first seven seconds of each start, before WhiskersPilot turns the radar off, your car's emergency braking is
**on, without a fault, and its brakes are ready for it**. After that it is off **for the whole drive, also while you drive by hand**.

Until then you have two choices, in Settings, Developer, "WhiskersPilot Longitudinal Control (Alpha)":

| Setting | Speed | Steering | The car's AEB |
|---|---|---|---|
| Off | The car's own cruise | WhiskersPilot | **On** |
| On | WhiskersPilot | WhiskersPilot | **Off** |

The 3X says so: on the driving screen until the car has been driven, and as the first line of Settings, Whiskers, Driving.

## Why it goes off

One radar, behind the front bumper, sends both the factory cruise commands (SCC) and the emergency braking commands (FCA). WhiskersPilot has
to send the cruise commands itself. Two senders of the same message break each other's messages, so WhiskersPilot turns the whole radar
off, and the emergency braking goes with it. WhiskersPilot then tells the car "AEB is off", which is the warning on the dash.

So the job is to hold back only the radar's cruise messages. In 1,465 minutes of public logs from 40 Sonatas like yours, everything the
emergency braking needs is in the radar's own message (FCA11), separate from the cruise. WhiskersPilot never has to send or copy it:
it goes from the radar straight to the brakes. panda's rules against WhiskersPilot sending emergency braking commands stay as they are.

## Three ways to keep it

**A. A gateway in the radar's wires. This is the one to aim for.** A small box between the radar and its plug holds back the cruise
messages while WhiskersPilot sends its own, and passes everything else. Without power, or if it fails, the radar is connected as from the
factory. WhiskersPilot notices the box by itself.

- Those two Sonatas use sunnypilot's version of the box (ESCC). Their radar reports
  emergency braking as on and without faults while WhiskersPilot drives, and the brake controller reports no cruise fault in nearly all of
  their logs. None of those logs contains a real emergency stop.
- This branch has its own version in `openpilot/tools/whiskers/radar_gateway`, for a comma red panda with a harness box. It is
  a prototype: it builds, and its decisions were tested with two hours of real Sonata messages, but it has never run on hardware.
- That setup looks healthy: in 50 minutes of the one with radar objects too, the radar said "on" in 149,936 of 149,937 messages, no fault, and the brakes none
  either.
- Why not simply use the ESCC software: 14 of about 102,000 of its status messages were garbled so that they read as an emergency braking
  command. This branch ignores them. Its Sonata variant also reports a false speed to the car, which this one doesn't.

**B. Move the radar's wires to the camera side of the comma harness.** Newer Hyundais are built like that, and WhiskersPilot already
supports them: the 3X does the gateway's job. It needs no extra electronics, but two wires from the front bumper to the
windshield. It can't be detected, so it has a hidden setting, `WhiskersRadarOnCameraSide`. If the setting doesn't match the wiring, panda
stops WhiskersPilot instead of letting two senders fight. Simulated only; I know of no Sonata wired like this.

**C. No hardware.** Turn WhiskersPilot's gas and brake off and use the factory cruise. The emergency braking stays, but so does the factory
cruise's weak spot with stopped cars. sunnypilot can also press the car's set-speed buttons for you; that isn't built here.

Ruled out: leaving the radar on without holding anything back (two senders), and asking the radar over diagnostics to stop only its cruise
messages (that command silences all of its messages or none).

## What sunnypilot's branch for CAN FD cars does, and why it can't do that here

The branch is `hkg-canfd-radar-tracks` in sunnypilot's opendbc, read at `f8225388`. It keeps the emergency braking on with openpilot's gas and brake, with
software only.

- On the cars it is for, newer ones with CAN FD and without Highway Driving Assist 2, the **camera** sends the cruise and the emergency braking, as
  separate messages. The harness sits between that camera and the car, so panda can hold back the cruise and let the emergency braking (0x160) through.
  That is one entry less in panda's list. Its author writes that it is only for CAN FD, and that a 2021 Kia K5, a CAN car, is not covered.
- The 2020 Sonata is a CAN car. It has no 0x160, and its **radar** sends both, on wires that don't pass through the harness. There is nothing for panda to
  let through. Leaving the message out of our list would change nothing: panda already refuses WhiskersPilot's FCA11 when the radar stays on.
- Way B above is the same idea for this car, and it is built. It takes the two wires.
- The branch's radar objects (0x210 to 0x21F and 0x3A5 to 0x3C4) are CAN FD messages too, and its lead on the dash is for CAN FD displays. Ours for this car is
  [below](#the-distance-on-the-cars-dash).

What this fork took from sunnypilot's work is something else, the list of the car's own camera: [RADAR.md](RADAR.md#the-cars-own-camera-follow-cars-with-the-cars-own-camera).

## Following cars with the radar that stays on

Settings, Whiskers, Driving, **Follow Cars with the Car's Own Radar** (`WhiskersRadarLead`). Off by default, never tried on a car. It does nothing without the
hardware above, and nothing if the radar reports all its objects, which is better.

Once the radar stays on, it also says which car its own cruise would follow, with the distance and a directly measured speed. The box passes that on in its "I
am here" message, laid out as ESCC does it; with way B it is on bus 2 anyway. WhiskersPilot takes it like any radar object: its own camera has to see the car
too. A message counts only if the next one says the same, because real ESCC boxes garble one now and then.

**How good it is,** from the one public Sonata with ESCC and radar objects, 5,078 comparisons: the distance is 0.2 m short, within 1 m in 9 of 10 cases; the
speed is within 0.1 m/s.

**What it doesn't do: see a parked car early.** In 277 minutes of public Sonata drives there are 26 stops from more than 18 mph behind something. In 17 the car
ahead was moving when the radar first had it. In the other 9 it already stood, and the radar's cruise had it from **24 to 75 m, 43 m in the middle**, and from 65 m
or more only twice. At 45 mph, stopping takes 65 m at the very least. So for parked cars the box alone brings the factory's emergency braking, and not an earlier
WhiskersPilot. For that the radar has to report its objects: [RADAR.md](RADAR.md).

## What it costs

Prices from comma's shop on 2026-12-22:

| Part | |
|---|---|
| [Red panda](https://comma.ai/shop/red-panda), the box's computer | $99, **out of stock**. Used ones exist |
| [Harness box](https://comma.ai/shop/harness-box), with the relay that joins the wires when anything fails | $50 |
| [Harness connector](https://comma.ai/shop/harness-connector), "Developer": the harness box's plug with open wires | $50 |
| A plug and a socket that fit the radar's connector | Identified, see [The radar's plug](#the-radars-plug): 7282-8850-30 and 7283-8850-30, a few dollars. No wire of the car has to be cut |
| Not this one | The "ADAS Driving ECU Interceptor" ($399) of sunnypilot's shop is for another computer, behind the dash of newer cars |
| Ready-made | [Circuit-Pro's openpilot fork](https://github.com/Circuit-Pro/openpilot) mentions a radar harness from a seller on Discord. I haven't checked the seller, the price or whether it fits your car |

**Don't buy anything yet.** Item 1 below comes first.

## What I need from you

In this order. The first needs nothing but the 3X. The wiring diagram isn't on the list any more: see [The radar's plug](#the-radars-plug).

1. **A drive with WhiskersPilot's gas and brake off.** Not urgent: any drive in the coming weeks. That is drive 1 of [DAY-ZERO.md](DAY-ZERO.md), 20 minutes
   or more, in the mode Factory AEB of [RESEARCH-LOGGING.md](RESEARCH-LOGGING.md). **Leave Forward Safety in the car's settings alone.** With
   WhiskersPilot's gas and brake on the radar's emergency braking is silent, and the car then lets you switch it off but not on again (it happened on
   2026-12-30; it came back in the mode Factory AEB). Then:

   ```
   python openpilot/tools/whiskers/aeb_check.py <the log files>
   ```

   It shows whether your car's messages match the public ones, which radar you have, and what "on" and "off" look like. The seven seconds at each start of your
   drives already say "on"; a whole drive also shows warnings.
2. **Nothing about the plug for now.** Photos of the radar's label and plug are welcome when the front of the car is open anyway. They are a check before the box
   goes in, not something to wait for.
3. **The radar's settings**, read only, 5 minutes. Over SSH on the 3X, parked, ignition on, engine off:

   ```
   tmux kill-session -t comma
   python openpilot/tools/whiskers/radar_read.py
   ```

   It is part of [DAY-ZERO.md](DAY-ZERO.md#read-the-radar-first), and also says whether the radar reports the cars it sees ([RADAR.md](RADAR.md)).

   The short version needs nobody in the car but the driver: `radar_points.py ask` on the PC, start the car once, `radar_points.py answer`. It reads only the
   setting for object reports.

   A long shot: if the radar can be told that the car has no factory cruise, no box would be needed. Nobody seems to have found such a
   setting. The tool only reads.
4. **Before the box goes in:** the checks under [The radar's plug](#the-radars-plug), and with the ignition off for ten minutes the resistance between the
   two C-CAN pins, 4 and 5, once with the radar plugged in and once without. 60 ohms both times is good. If it jumps to 120, the radar ends the bus and the box has to
   replace that.

## The radar's plug

Found on 2026-12-29, without the car. **Not checked on Bryan's car yet.** The radar sits in the middle of the front, behind the grille, on top of the
bumper beam. Its plug points to the car's right side. To get at it, the bumper cover has to come off.

One row of six pins. Look at the car's plug **from the side where the wires go in, with the latch on top**:

| From the left | Hyundai's number | What it is |
|---|---|---|
| 1st | 1 | ground |
| 2nd | 2 | L-CAN high, the radar's private wires: object reports, bus 1. Leave them connected straight through |
| 3rd | 3 | L-CAN low |
| 4th | 4 | **C-CAN high**, the car's bus: cruise and emergency braking. The box goes here |
| 5th | 5 | **C-CAN low** |
| 6th | 6 | 12 V, on only with the ignition. The box runs from this one, so it can't empty the battery |

**The trap: harness makers count from the other end.** In their drawings pin 1 is the 12 V and pin 6 the ground. Go by the position, never by the number alone.
Counted from the wrong end, plus and minus are swapped.

Where it is from:

- Hyundai's service manual for the [Elantra](https://www.helantra7.com/hyundai_elantra_cn7_front_radar_unit-3920.html). Its page on the radar uses the Sonata's
  pictures: the photo shows a Sonata of this generation, and the circuit diagram's file name has the Sonata's prefix too.
- Kia's service manual for the [K5](https://www.kioptima.com/kia_optima_dl3_front_radar_unit-371.html), the Sonata's sister car: the same six pins, with a drawing
  of the socket.
- A [harness for this plug](https://community.sunnypilot.ai/t/enhanced-smart-cruise-control-escc-harness-module-for-hkg-can-vehicles-2020-2022-pallisade/3917)
  whose maker has it in a 2023 Sonata Hybrid since the summer. By position it matches the two manuals pin for pin.
- A seller of plugs lists the same [6-pin plug](https://findpigtails.com/connector/hyundai/sonata/2020/front-radar-sonar-sensor/) for the 2020 Sonata.

What is missing is Hyundai's own page for the 2020 Sonata. It is only on their paid service site, and none of the open copies has it. So the colors of the car's
wires are unknown, and before anything is connected, a multimeter has to agree: 12 V between the 6th and the 1st only with the ignition on, and about 2.5 V to
ground on the four in between.

**The harness.** Vehicle side 7282-8850-30, radar side 7283-8850-30 (also sold as DJ7061K-0.6-11 and -21, or MG643284-5), 26-pin plug 501646-2600 for the
panda. The maker's page has the whole pin table. It puts the car on bus 0 and the radar on bus 2, which is what our box expects. Nobody sells it ready-made now:
the maker's last kits are gone, and Mr. One has stopped making theirs.

**What the maker learned with a red panda,** which our box will have to show as well:

- At first the radar reported `FCA_Failinfo` 3 for a moment, a couple of times a minute, also when parked. `aeb_check.py` would show that as a fault.
- The cause they found: passing everything from the car on to a radar that isn't awake yet or is slow to take it. Their
  [firmware](https://github.com/alanbixby/escc-panda) passes messages to the radar only while it has been heard in the last 0.2 s, and drops them when the
  queue is nearly full. **Ours does the same since 2026-12-30,** written anew: nothing for a radar that sleeps, except diagnostics and, until it is heard for the
  first time, one message a second. What still waits for it when it falls silent is thrown away. The box counts all of this, and the faults that the radar
  reports; `flash.py --status` shows them.
- Collision warnings came through on their car. An emergency stop hasn't happened.

## When the hardware is in

Flash the box on a computer with `openpilot/tools/whiskers/radar_gateway/flash.py`, whose text explains the first-time step. Never plug its USB
into the 3X: WhiskersPilot would overwrite its software.

**First on the table, not in the car.** `radar_gateway/bench.py` plays the car and the radar to the box and looks at what comes out the other side: nothing for a
sleeping radar, every message unchanged as a plain wire, no emergency braking message lost while WhiskersPilot drives, the hand-back when it stops, the
radar going off and coming back, twice the car's load, and with `--unplug` a box without power. It needs a second panda, or two cheap USB to CAN adapters, and two
120 ohm resistors. `bench.py --simulate` does the same with the box's code on a computer, and passes. **No real box has been on the table yet.**

Then in the car. At every step `flash.py --status` on a laptop next to the box must say 0 faults of the radar and 0 messages dropped for want of room.

1. Parked, 3X unplugged, engine on: no new warnings, and the factory cruise works on a short drive. The box is now only a wire.
2. 3X plugged in, WhiskersPilot's gas and brake on, engine on: the forward safety warning that WhiskersPilot normally causes should **not** appear.
3. A short engaged drive on an empty road, then `aeb_check.py` on the log. It must say **ON**, with no cruise messages from the radar on the
   car's side.
4. Parked, engine on, unplug the red panda from its harness box: WhiskersPilot must stop with an error. With WhiskersPilot unplugged and the car
   restarted, the factory cruise must work.

Even then "on" means the radar says it is armed. Whether the brakes obey it while WhiskersPilot is asking for something else can only be shown
by a real event. **Don't try that with a car or a wall.** A soft car-shaped target on an empty lot at 10 to 15 mph is the only sensible
test. The system wants to recognize a car, so a cardboard box that it ignores proves nothing.

## The distance on the car's dash

Settings, Whiskers, Driving, **Real Distance on the Dash**. Off by default. **Never tried on a car. Leave it off until the check above is done.**

WhiskersPilot's messages to the car always report something 1 m ahead, standing still relative to you. That is upstream's choice: the car's brake
controller answers more tightly to a close object. With the setting, the messages carry what WhiskersPilot sees: the distance, the closing speed, or
nothing ahead.

- Only while the car brakes less than 1 m/s² and isn't stopping. Braking harder or stopping, the close object is back.
- If WhiskersPilot's information about the car ahead is old, the usual values are sent.
- With the setting off, every message is byte for byte as before (tested).
- panda checks only the address of these two messages (SCC11, SCC14), so its rules are unchanged.

What nobody knows: whether this car draws the distance from these messages at all; whether its brake controller drives differently with a distant
object (it may answer more slowly in gentle driving); and whether any other system of the car reacts to them. Other forks have seen systems react to
a close object. To check: one drive on an empty road with it on, watching the dash, then `aeb_check.py` and the logs for warnings.

## What the tests show

- **WhiskersPilot and panda:** with the box, or with the wires moved, the radar isn't turned off, WhiskersPilot sends no emergency braking messages,
  and panda blocks it if it tried. If the radar's cruise messages do get through, panda stops WhiskersPilot. If the radar goes quiet,
  WhiskersPilot disengages with a CAN error. While the car brakes by itself WhiskersPilot doesn't press the gas.
- **The box's decisions,** on 124 real one-minute logs: all 424,228 other radar messages passed, including 85 real collision warnings; none of
  575,867 cruise messages leaked while WhiskersPilot was sending; when WhiskersPilot stops, the factory cruise is back within 0.17 s.
- **Closed loop,** the whole of WhiskersPilot driving a simulated Sonata, both ways of wiring. A stopped car that appears 65 m ahead at 45 mph is hit at
  27 mph without AEB; with it the car stops 1.6 to 2.7 m short. A car ahead that brakes hard: 25 to 27 mph without, 13 to 14 with.
  WhiskersPilot stays engaged and shows "BRAKE!". Following, curves and stopping behind a stopped car: no false step-in, nothing blocked
  by panda, no two senders.
  The simulated radar decides to brake by a rule I made up, so this shows that WhiskersPilot and the emergency braking get along, not
  how well the Sonata's system stops.

## Notes for whoever continues this

- Bus 0: SCC11 0x420, SCC12 0x421, SCC13 0x50A, SCC14 0x389, FCA11 0x38D (50 Hz), FCA12 0x483 (5 Hz), FRT_RADAR11 0x4A2, all from the radar. Radar points
  0x500 to 0x51F are on bus 1 and don't pass through the box.
- Healthy: FCA11 `FCA_Status` 2 and `FCA_Failinfo` 0, FCA12 `FCA_USM` 3, TCS13 `ACCEnable` 0 and `AEB_EQUIP` 1. In one public log with a box
  `ACCEnable` was 3 throughout; the cause isn't known.
- No public Sonata log shows `FCA_CmdAct` set. One shows a warning with the brakes made ready (`CF_VSM_Prefill`, `CF_VSM_HBACmd` 3).
- 0x2AB, as ESCC sends it: 0 FCA_CmdAct, 1-2 FCA11 warning, 3 AEB_CmdAct, 4-5 SCC12 warning, 6 and 7 DecCmdAct from SCC12 and FCA11, 8-15 DecCmd from SCC12,
  16-18 object valid and status, 24-32 lateral position (0.1 m, from -20), 33-43 distance (0.1 m), 44-55 relative speed (0.1 m/s, from -170), 56-63 DecCmd from
  FCA11. This box sends the lead (bits 16 to 55) and zeros for the rest.
- Forks with ESCC support copy those fields into WhiskersPilot's SCC12. Cars whose AEB is in SCC12 need that; the Sonata doesn't, so this
  fork only accepts a box on cars with FCA11.
- Code: `HyundaiFlags.KEEP_RADAR`, `HyundaiSafetyFlags.RADAR_INTERCEPTOR` and `radar_moved_to_camera_side` in
  [our opendbc fork](https://github.com/adventure-gpt/opendbc/tree/whiskerspilot); `sim_drive.py --radar gateway` or `--radar camera`.
  The lead: `radar_lead.py` and `HyundaiFlags.RADAR_LEAD` there, `gateway_listen` in `gateway.h`. Its side is positive to the right.
- The radar's own diagnostics can't separate the two. Turning the radar off only while WhiskersPilot is engaged, so that AEB works while you drive by hand, would
  need a change to panda's rules (it treats the radar's cruise messages as a fault) and a clean handover at every engagement. Not built.
