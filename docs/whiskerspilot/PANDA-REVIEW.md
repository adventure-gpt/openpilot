# What else could we change at the panda?

Review of 2026-12-30 for the 2020 Sonata with the 3X as it is, no new parts. The numbers are from this car's recordings unless it says otherwise: up to 180 minutes with
WhiskersPilot on, seven drives of 2026-12-28 to 30. Nothing on the 3X was changed.

## What we do today

| | Today | Where it stands |
|---|---|---|
| Steering strength | 384, and 409 up to 34 mph with More Steering Power (on in the car since today) | 376 messages above 384 (3.8 s, three places). No steering fault, and the motor still followed: 14.4 at 384, 15.1 at 409 |
| How fast steering builds up | 3 per message, 1.3 s to full strength | Holds the steering back more than the strength does, see option 2 |
| Braking | Up to 6 m/s² with Stronger Emergency Braking | In 171 minutes it never asked for more than 3.5. Whether the car obeys 6 is unknown until the brake test |
| Gas | Up to 2 m/s² | At that limit 0.4% of the time |
| The car's radar | Its messages are switched off while we control the speed, its object list stays on | The factory's emergency braking is off for the whole drive |
| Set-speed buttons | Allowed with the car's own cruise, off | Does nothing while our gas and brake are on |

panda refused 52 steering or speed messages in 58 minutes of today's driving, each within 0.1 s of the driver pressing the gas or brake. That is what it should do.

## The options, ranked

| | Option | What you get | panda change | Risk | Verdict |
|---|---|---|---|---|---|
| 1 | **Keep Steering After Braking** | Steering comes back when you let go of the brake | Written, on another branch | Medium: you think it is off and it steers | **Do it.** Your ten drives are done |
| 2 | **Quicker Steering Below 34 mph** | Full steering strength in 1.0 instead of 1.3 s | **Built on this branch**, off | Low to medium | **Do it**, empty lot first |
| 3 | **More than 409 at very low speed** | Perhaps holds ordinary corners | Not written | Medium: a steering fault in the turn | **Test in an empty lot**, with 2 |
| 4 | **The car's own warnings on its dash** | Collision and Take Control warnings from the car's display and speaker too | None: panda lets it through | Low | **Worth a parked test** |
| 5 | **Factory emergency braking while you drive by hand** | The car's own protection whenever WhiskersPilot is off | A small one, two exact radar commands | Medium to high: a cruise fault until the car is restarted | **Parked experiment** |
| 6 | Set-speed buttons | Slows for curves with the factory cruise and its emergency braking | Done, off | Low | Only on days you want the factory cruise |
| 7 | Factory emergency braking together with our gas and brake | The car's own protection all the time | None, done | | **Needs hardware**, [AEB.md](AEB.md) |
| 8 | Turn signals, hazard lights, horn | Signals by itself, hazards when nobody answers | Unknown | High | Not now |
| 9 | Doors, windows, mirrors, seat | Comfort | Unknown | High for little | No |
| 10 | More gas or more than 6 m/s² of braking | Nothing you would notice | Easy | High | No |
| 11 | Your hand taking less steering away from the 3X | Steers on with a hand resting on the wheel | Easy | **High** | **No** |

### 1. Keep Steering After Braking
In the sample you braked 38 times while rolling faster than 9 mph, and each time the steering went off too. In the 22 cases that could be timed, it took 6.6 s (middle value) from letting go of the brake until WhiskersPilot
was on again. The other 16 couldn't be timed, 15 of them because it didn't come back within that minute of recording.

It was held until ten ordinary drives. The archive has 14 drives with WhiskersPilot on for a good part of the way. The safety code passed its tests on 2026-12-24 (branch
`whiskerspilot-panda-options`) but has to be brought up to today's version and tested again. The brake pauses the steering, Cancel ends it. Details: [PANDA-OPTIONS.md](PANDA-OPTIONS.md).

### 2. Quicker Steering Below 34 mph
How often the steering was held back, by speed. "Behind" means more than 30 units short of what the controller asked for, with the driver's hand not the reason:

| Speed | At full strength | Behind because it builds up too slowly |
|---|---|---|
| 4 to 11 mph | 0.3% | 19% |
| 11 to 22 mph | 1.1% | 19% |
| 22 to 34 mph | 1.2% | 6% |
| 34 to 40 mph | 0.1% | 2% |
| Above 40 mph | 0 | 0.4% |

With 4 instead of 3 per message, the same requests are followed with an average gap of 30 instead of 34 units at 11 to 22 mph, and 8 instead of 9.5 at 22 to 34. **So it helps, by about a tenth to a sixth,
and is no cure.** That is the recorded request replayed; in the car the request changes too, so the real gain is unknown.

4 is 2.2 m/s³ sideways on this car. opendbc's own test holds every car to 2.5. 5 would be 2.8, over that. How it is built and what to test: [PANDA-OPTIONS.md](PANDA-OPTIONS.md#4-quicker-steering-below-34-mph).

### 3. More than 409
The motor isn't the limit: it reports up to 100 when the driver parks, and 15 at 409. What the lane-keeping input accepts beyond 409 is unknown, and similar units are reported to fault there. The plan (steps to 512, only
below 20 mph, empty lot) is in the steering hardware research, `STEERING-HARDWARE.md`. It raises a safety limit beyond what was approved, so it needs a yes of its own. It is one test drive with option 2.

The power steering showed one more status bit in 9 messages while steering. All 9 are at more than 80° of wheel, where openpilot cuts its request for two messages on purpose. It isn't a fault.

### 4. The car's own warnings
- **Take Control:** we send the dash the orange "hands on the wheel" picture. By the notes in opendbc, the next two values are the red one, and red with a beep.
- **Collision warning:** the factory's is silent while our gas and brake are on. The message we send in its place has a warning field that the dash reads, and panda blocks only its braking commands.

Not known: whether the dash shows a warning while the same message says "emergency braking off", and whether the brakes or belts react to the warning alone (both read that message). So parked first, in two minutes,
before anything is sent while driving. In 17 public recordings of this model there was no factory warning to copy. Also there: the Highway Driving Assist icon, which is only decoration.

### 5. Factory emergency braking while you drive by hand
Today the radar is told to be silent at the start and stays so, also when WhiskersPilot is off. On your drives that is 8 to 20% of the long ones, and all of the drives without it.
The idea: let the radar talk again when WhiskersPilot goes off, and silence it when you press Set. panda would let through exactly those two commands, only while WhiskersPilot is off.

What can go wrong: for a moment both or neither send the cruise messages, and this car has already answered that with a cruise fault that stays until it is switched off and on. Pressing Set would also take a second or
so. If one parked test in five brings that fault, drop it.

### 7 to 9. What the wiring rules out
- **Emergency braking with our gas and brake:** one radar sends both the cruise and the emergency braking on wires that don't pass through the 3X. panda can't hold back one and let the other through.
- **Signals, hazards, horn, doors:** opendbc knows a message for remote horn, hazards and locks (0x53A). It is in none of 141 minutes of this car or 110 of 40 public Sonatas: that traffic stays behind the car's gateway.
  What we see are reports, and nothing is known to listen to a copy. What is left are workshop diagnostic commands to the body computer. They are made for a standing car, panda blocks them, and nobody has shown them
  working while driving. A signal that lies to other drivers is worse than none.
- Blind spot sensors are read already. There is nothing to send to them.

### 11. The one not to do
A hand against the steering takes strength away from the 3X: in 18% of the time below 11 mph and 9% at 11 to 22. That looks like something to gain. But it is what makes your hand win, always.

## Rules for all of them
- Each has a switch of its own and its own bit in panda, off by default. Without it panda does what it did.
- All of opendbc's safety tests, with full coverage, and the deliberate-bug test before anything is installed.
- What insurance or your state says about such changes to your own car I haven't looked into.

## Added 2026-12-30: the lot test

The operator said yes to the steps 409 to 512. They are built in a separate test version, branch `whiskerspilot-steering-lot-test`, with the procedure in `STEERING-LOT-TEST.md` there.
