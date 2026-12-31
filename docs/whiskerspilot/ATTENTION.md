# Attention: "Are You There?", stopping when nobody answers, and the chimes at a stop

Driver monitoring stays off. Nothing here uses the cabin camera. What counts is the wheel, the pedals and the buttons, as the car reports them.
None of this has been tried in a car. Both are off since 2026-12-30, the operator's choice. Before that, the question off and the stop on were the choice of
2026-12-29. **With the question off, nothing notices a driver who falls asleep or is unwell while the car drives on normally.** The stop then only follows the
steering limit warning.

## Settings (Settings, Whiskers)

| Setting | Default | What it does |
|---|---|---|
| Are You There? (`WhiskersAttentionCheck`) | Off; or 10 min, 30 min, 1 h | Asks after that long engaged without any input |
| Stop if Nobody Answers (`WhiskersUnansweredStop`) | Off (the operator's choice, 2026-12-30) | Brings the car to a stop when a take-over alert goes unanswered: the steering limit warning, and Are You There? if it is on. Needs openpilot's speed control. Read when the drive starts |
| Green Light Chime (`WhiskersGreenLight`) | On | One quiet chime, "Light May Be Green" |
| Car Ahead Has Left (`WhiskersLeadDeparture`) | On | One quiet chime, "Car Ahead Has Left" |

## What counts as an answer

* The wheel: `steeringPressed`, or a change of the driver torque by 75 (half of the Sonata's threshold) from its recent average for 0.1 s. The second is only
  used on Hyundai, whose units are known.
* Gas or brake.
* Any button on the wheel or stalk that the car reports, and the flag on the screen. Other touches of the screen don't count.

## The alerts

| Screen | When | Sound |
|---|---|---|
| Are You There? / Touch the Steering Wheel | The chosen time without input | one gentle tone |
| Are You There? / Touch the Steering Wheel Now | 15 s later | repeating |
| TAKE CONTROL / Nobody Answered | 10 s after that. openpilot stays engaged | take-over alarm |
| Stopping: Nobody Answered / Hazard lights are NOT on | 8 s after that, with the stop on | take-over alarm |
| Stopped: Nobody Answered / Hazard lights are NOT on | The car stands | take-over alarm |
| Car Held Stopped / Press Gas or Resume to Go On | Somebody touched the wheel or another button while it stood | none |

The car can't be told to switch on its hazard lights, and the screen says so.

## Which take-over alerts lead to a stop

A stop needs steering, brakes and a view of the road, and time.

| Alert | Steering and brakes | Stop | Why |
|---|---|---|---|
| "Are You There?" left unanswered, if it is on | yes | after 8 s of "TAKE CONTROL" | |
| Take Control, Turn Exceeds Steering Limit | yes; steering at its limit, and slowing helps | after 6 s of the alert | |
| Soft disables (communication, process, model, camera, localizer, calibration) | unreliable, or what openpilot sees is | no | openpilot brakes for its 3 s (upstream's forced deceleration) and then stops controlling |
| Soft disables (steering unavailable or time limit, ESP off or active, radar, overheating, memory, excessive actuation) | partly or no | no | the same, and no case for keeping control longer |
| Soft disables from a door, the seatbelt or the gear | yes | no | somebody just did that |
| Immediate disables (CAN errors, controls mismatch, cruise or steering fault, relay) | no | never | openpilot can't control the car |
| Steering Temporarily Unavailable (silent) | no steering | no | |
| Forward collision warning, lane departure | | no | they don't ask for a take-over, and have their own braking |

openpilot is never kept engaged past a soft-disable timeout. So for a fault, this feature does nothing beyond what openpilot did before.

## The stop

* The braking comes in at 0.8 m/s³ up to 1.2 m/s², in the lane, with steering as before. Never less braking than openpilot's own plan has, and Stronger
  Emergency Braking and collision warnings work as usual.
* While the car moves, any answer ends it at once, and openpilot drives on as before.
* Once it stands it is held. A touch of the wheel only silences the alarm. It goes on when the driver presses the gas, or Set or Resume. The brake
  disengages, as always.
* A soft disable while stopping or standing still takes over: openpilot brakes for 3 s and lets go. At a standstill that releases the brakes. A door or a
  seatbelt opened by a passenger does this.
* Without openpilot's speed control (the car's own cruise control) there is no stop, only the alerts.

## The chimes at a stop

* Car Ahead Has Left: after 2 s standing behind a car within 15 m, once it is 4 m farther and moving.
* Light May Be Green: after 4 s standing with nobody ahead, when the driving model has wanted to stand for 2 s and then wants to go for 1 s. That way it can chime
  at a stop sign or a turn across traffic, and at a real light it hardly ever comes, because the model says "stop" until the driver presses the gas.
  So it also comes when the sign camera saw our light red for 1 s while the car stood and then green for 0.3 s, and no other one is red for us. That needs
  Look for Signs and Lights, and the light has to be in the picture. Behind a car it stays quiet.
* Both: once per stop, never in park, reverse or neutral, or with the gas pressed.

## How it was checked

`test_attention.py` passed in CI on this package's own branch, before it was merged with the rest: each input and choice over fake clocks, the stop's
start, end and hold, missing and stale messages, settings off, and the real `SelfdriveD`. The closed loop (`sim_drive.py nobody`, with the question after
8 s instead of 30 min) passed on 2026-12-24: asked, asked more urgently 25 s later, then stopped from 45 mph in 18 s, at no more than 1.3 m/s², and
stayed. The pictures of the alerts (`ui_shots.py`) were looked at the same day. The stop after the turn alert has no closed-loop drive.

## What only the car can answer

The empty-lot test below. Also: how much the torque sensor reads with no hand on the wheel (bumps, and openpilot's own steering); whether the Sonata holds a
standstill under openpilot for long, and what its own hands-off warnings do; how often the turn alert stays up for 6 s on real roads.

## Empty-lot test

A large empty lot, a second person in the passenger seat who watches, engaged at the lowest speed the car allows. The question can't be shortened in the
car, so the stop is tested first with the turn alert: a turn tighter than openpilot can steer.

1. Hands off, feet off, drive straight for 2 minutes with the check off. In the log, `whiskersAttention.sinceInput` must only grow. If it resets, the torque
   threshold is too low.
2. Rest one hand lightly on the wheel. `sinceInput` must reset.
3. Stop on: enter a tight circle and do not touch anything. After 6 s of "Take Control" the screen says "Stopping". Check: braking is gentle, steering goes on,
   the car stands and stays standing for a minute.
4. Touch the wheel: the alarm ends, the car stays. Press Resume: it goes on.
5. Repeat 3 and touch the wheel, then tap the gas, then tap the brake, while it is still moving. Each ends the braking at once.
6. Check on, 30 minutes: the three steps, their sounds, and that a touch answers.
7. Chimes: stop behind the helper's car and let them drive off; stop at a real light with nobody ahead.
