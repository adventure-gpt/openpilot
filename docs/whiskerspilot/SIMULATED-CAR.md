# The simulated Sonata, and what public logs say about ours

Ideas 34, 16 and the measuring half of 13. Everything here is from public drives of other people's cars and from simulation.
**No road test of our car.** Fitted by `openpilot/tools/whiskers/simcar_fit.py` in the `simcar-fit` workflow, 2026-12-24.

Data: [commaCarSegments](https://huggingface.co/datasets/commaai/commaCarSegments) (MIT), platform `HYUNDAI_SONATA`, 1,465 one-minute
pieces of 40 cars, CAN only; [commaSteeringControl](https://huggingface.co/datasets/commaai/commaSteeringControl) (MIT),
`HYUNDAI_SONATA_2020`. openpilot drove the speed in 451 of the pieces (11 cars), the factory cruise or a person in the rest. Only
aggregates are published: no routes, no places, cars are numbers.

The workflow runs on pushes to the `whiskerspilot-simcar` branch that change `simcar_*`; a run takes about 15 minutes and leaves
`results.json` as an artifact. `sonata_fit.json` holds the numbers from it.

**In short.**
- The simulated car's braking numbers hold up: on stops of cars the fit hadn't seen, the old simple car predicted the speed at least as well as
  the fitted one. The default is unchanged, so the committed scorecard is too. `--car fitted` is there, with the spread between cars.
- A learned steering model (sunnypilot's) predicts the torque for low-speed curves clearly better than the proportional one. It is in the
  fork as the setting **Learned Steering** (`WhiskersLearnedSteering`), **off**. Never tried in a car.

## The fitted car (idea 34)

`openpilot/tools/whiskers/sonata_fit.json`, used by `sonata_model.py`:

```
python openpilot/tools/whiskers/lead_scenarios.py --car fitted --seeds 5
python openpilot/tools/whiskers/sim_drive.py follow --car fitted [--seed 3]
```

The response is `a = gain x lag(tau, request(t - delay)) + bias`, the request being SCC12's `aReqValue` (the fit from `aReqRaw` is no better).

| | Delay (s) | Lag (s) | Gain at 0.5-5 / 5-10 / 10-20 / 20+ m/s | Between cars, 10th to 90th: delay, lag, gain |
|---|---|---|---|---|
| Braking | 0.04 | 0.40 | 0.88 / 0.94 / 0.95 / 0.77 | 0.00-0.16, 0.10-0.75, 0.78-1.03 (22 cars) |
| Accelerating | 0.32 | 0.15 | 1.06 / 0.90 / 0.92 / 0.87 | 0.09-0.48, 0.02-0.39, 0.78-1.08 (23 cars) |
| The simple car, both | 0.10 | 0.40 | 1 | |

**Held-out check**: 46 stops the cruise made (15 cars, 28 of them openpilot's), each predicted open loop from the requests, by a fit that
left its car out.

| | Simple (the default) | Fitted |
|---|---|---|
| Speed error, mean / median (m/s) | 0.37 / 0.27 | 0.42 / 0.36 |
| Distance error at the end, mean / median (m) | 2.8 / 2.0 | 3.3 / 2.4 |

The fitted car was closer on 37% of the stops; resampling whole cars, the difference isn't clearly either way. So simple stays.

**Hard braking is unknown.** Public logs hold 17 s of requests between 3 and 4 m/s^2 (the car reached 90 to 110% of them) and **none beyond
4**. What the car does with Stronger Emergency Braking's 6 is an assumption, in both cars, until the brake test. `lead_scenarios.py` says so
on every run.

**Nothing on a pedal** (median acceleration, m/s^2; road slope and gear are in the spread): creeping up to 1 m/s at +0.3 to +0.4, +0.2 at
1-1.5 m/s, about 0 at 1.5-3, then slowing: -0.1 at 3-4, -0.2 at 4-7, -0.3 above 7 m/s.

**Steering.** `lat accel = factor x lag(tau, play(friction, torque(t - delay)))`: delay 0.08 s, lag 0.7 s, no measurable backlash, factor
2.7 at 10-20 m/s and 3.5 above 20 (between cars 2.6 to 4.4). On cars left out (37), the error in lat accel was 0.19 against the simple car's
0.23 at 10-20 m/s, 0.24 against 0.27 at 20-30 and 0.29 against 0.32 above. Below 10 m/s the logs are nearly all straight driving, so the
fitted gain there (0.2 to 1.5) says nothing about turning; `--car fitted` keeps the old 2.96 there. It stays an option also because the
closed loop with a 0.7 s lag has not been driven.

**Above 85 degrees.** openpilot's own pause showed 148 times: 0.02 s without the request, after 0.9 s of steering that far round. The
steering still reported a fault 20 times above 85 degrees while being steered, and never below it in 12 hours. The simulator doesn't model
the fault.

## Steering models (idea 16)

Error of lateral acceleration predicted from torque, m/s^2 (root mean square), on data no model was fitted on: every fifth block of
commaSteeringControl's files, and separately the openpilot-steered parts of commaCarSegments.

| Speed (m/s) | 1-5 | 5-10 | 10-20 | 20-30 | 30+ |
|---|---|---|---|---|---|
| **commaSteeringControl** | | | | | |
| Proportional, opendbc's values (this tree) | 0.338 | 0.285 | 0.250 | 0.203 | 0.191 |
| Proportional, learned as torqued does | 0.378 | 0.318 | 0.244 | 0.183 | 0.187 |
| sunnypilot's model, as shipped | 0.233 | 0.199 | 0.211 | 0.211 | 0.206 |
| **sunnypilot's, as Learned Steering uses it** | 0.239 | 0.205 | 0.205 | 0.196 | 0.194 |
| Our small net on a fitted proportion | 0.269 | 0.226 | 0.193 | 0.175 | 0.176 |
| **commaCarSegments** | | | | | |
| Proportional, opendbc's values | 0.282 | 0.227 | 0.178 | 0.189 | 0.210 |
| Proportional, learned as torqued does | 0.344 | 0.293 | 0.244 | 0.238 | 0.265 |
| sunnypilot's model, as shipped | 0.189 | 0.168 | 0.166 | 0.186 | 0.204 |
| **sunnypilot's, as Learned Steering uses it** | 0.192 | 0.171 | 0.164 | 0.183 | 0.202 |
| Our small net on a fitted proportion | 0.228 | 0.222 | 0.250 | 0.271 | 0.301 |

- **sunnypilot's model wins at low speed** on both sets: 25 to 32% less error below 10 m/s than the values this tree starts with (in torque,
  the direction the feedforward works: 9 to 16% less). At highway speed it is about even.
- **Our own net does not.** It won on the data set it was fitted on and lost on the other, so it isn't used.
- "As Learned Steering uses it": the model's past and future inputs filled with the present, made odd (no pull on a straight road), and
  never more than 0.25 m/s^2 from the proportional model. The table's row adds it to opendbc's values: no speed came out more than 2% worse.
  Added to values learned as torqued learns them (as in the car after some driving) it was better at every speed on both sets. 0.25 is
  about the car's steering friction, which the feedback overcomes anyway. A bound of 0.5 gains a little more below 10 m/s and is 3% worse
  above 30.
- Limits: this is open-loop prediction, not driving. The model is from 2023; whether it was trained on some of these drivers can't be told.
  The correction fades to nothing if anything is unexpected (another car, a damaged file, a number that isn't one).

The setting is read when a drive starts. **Only the car can answer** whether it turns better, or starts to weave.

## Stops: what the factory cruise does (idea 13)

Stops that ended below 0.1 m/s after at least 4 m/s, with the cruise (or, for the last column, a person's foot) in charge of the last 4 s.
Median, with the 10th to 90th percentile. Speed and acceleration come from the wheel speeds, smoothed over 0.5 s (jerk over 1 s), so
real jerk peaks are sharper than these.

| | Factory cruise (19 stops, 8 cars) | openpilot (29 stops, 7 cars) | A person braking (229, 33 cars) |
|---|---|---|---|
| Braking at 8 m/s (m/s²) | 1.6 (1.0 to 2.6) | 1.5 (0.9 to 2.1) | 1.9 (1.0 to 3.1) |
| at 5 m/s | 1.2 (0.8 to 2.3) | 1.3 (0.9 to 1.8) | 1.7 (1.0 to 2.8) |
| at 3 m/s | 1.3 (0.7 to 1.7) | 1.0 (0.6 to 1.7) | 1.7 (0.9 to 2.4) |
| at 2 m/s | 0.90 (0.50 to 1.63) | 0.94 (0.48 to 1.48) | 1.56 (0.86 to 2.30) |
| at 1 m/s | 0.77 (0.42 to 1.30) | 0.81 (0.53 to 1.21) | 1.13 (0.57 to 1.83) |
| at 0.5 m/s | 0.81 (0.41 to 1.07) | 0.92 (0.49 to 1.08) | 0.88 (0.48 to 1.31) |
| Last half second | **0.51** (0.18 to 0.77) | **0.65** (0.23 to 0.79) | 0.52 (0.20 to 0.93) |
| Hardest of the stop | 1.75 (1.00 to 2.65) | 1.67 (1.14 to 2.63) | 2.13 (1.37 to 3.26) |
| Jerk, peak in the last 3 s (m/s³) | 1.1 (0.4 to 1.4) | 1.1 (0.6 to 1.4) | 1.4 (0.7 to 2.5) |
| Jerk in the last second (90th percentile of it) | 0.86 (0.25 to 1.41) | 1.13 (0.54 to 1.40) | 0.98 (0.31 to 2.15) |
| Seconds from 5 m/s to standstill | 5.7 (3.6 to 8.6) | 5.7 (3.7 to 8.3) | 4.1 (2.8 to 7.2) |
| Gap when stopped (m) | 3.4 (2.1 to 3.9) | 5.9 (3.9 to 12.4), 13 stops | 3.1 (2.0 to 5.6) |
| Gap at 5 m/s (m) | 8.3 (6.6 to 12.6) | 14.9 (10.3 to 21.6), 10 stops | 11.0 (8.2 to 16.7) |

Starting again (first 4 s): factory peak acceleration 1.75 m/s² (1.2 to 2.9), peak jerk 1.35, 5.1 m/s after 4 s (16 starts); openpilot
1.8, 2.2, 4.6 (9 starts); a person 2.2, 2.4, 6.2 (214).

**Targets for stop-and-go shaping** (idea 13): ease from about 1.2 m/s² at 5 m/s to 0.8 at 1 m/s and **0.4 to 0.6 in the last half
second**; keep jerk near the stop under about 1 m/s³; stand **about 3.5 m** behind the car ahead; start at up to about 1.7 m/s² with jerk
near 1.5 m/s³.

Read with care:
- The stops aren't matched: each group met different traffic. 19 factory stops are few.
- **The two gaps aren't measured the same way.** The factory's is what SCC11 reports; openpilot's is from the radar's object reports.
  For the same kind of stop by a person, the reports read about 2 m longer than SCC11 (5.3 against 3.1 m, different cars), so openpilot's
  real gap is probably nearer 4 m than 6.
