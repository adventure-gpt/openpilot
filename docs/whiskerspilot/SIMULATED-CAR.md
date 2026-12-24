# The simulated Sonata, and what public logs say about ours

Ideas 34, 16 and the measuring half of 13. Everything here is from public drives of other people's cars and from simulation.
**No road test of our car.** Fitted by `openpilot/tools/whiskers/simcar_fit.py` in the `simcar-fit` workflow, 2026-12-24.

Data: [commaCarSegments](https://huggingface.co/datasets/commaai/commaCarSegments) (MIT), platform `HYUNDAI_SONATA`, 1,465 one-minute
pieces of 40 cars, CAN only; [commaSteeringControl](https://huggingface.co/datasets/commaai/commaSteeringControl) (MIT),
`HYUNDAI_SONATA_2020`. openpilot drove the speed in 451 of the pieces (11 cars), the factory cruise or a person in the rest. Only
aggregates are published: no routes, no places, cars are numbers.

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
