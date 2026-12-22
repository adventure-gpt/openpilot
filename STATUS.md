# WhiskersPilot status

Last updated: 2026-12-21. Nothing here has been on a device or in a car yet.

**Ready to install.** When the 3X arrives, follow [docs/whiskerspilot/DAY-ZERO.md](docs/whiskerspilot/DAY-ZERO.md).
Install URL: `installer.comma.ai/adventure-gpt/whiskerspilot`

## Base

Official openpilot `master` at `9633d1b` (2026-12-20, 1.0.1-dev). `release-tizi` is not needed: master runs on the 3X, targets
the same AGNOS 20.8, and its only hardware differences from `release-tizi` are prebuilt binaries. `panda`, `opendbc` and every
other submodule are upstream's own commits, unmodified. Fork code is in `openpilot/whiskers`, `openpilot/selfdrive/ui/whiskers`
and `openpilot/tools/whiskers`; upstream files carry small hooks marked "WhiskersPilot".

## What works, and how it was checked

| | State | Evidence, all off-car |
|---|---|---|
| Driver monitoring off | Done | dmonitoringd publishes a neutral, valid state; the DM model doesn't run while driving; the cabin camera isn't required. Unit, live-process and closed-loop tests: no DM alert, lockout or slowdown. Settings, Whiskers turns it back on. |
| Release gate removed | Done | Developer toggles never hidden or cleared. The test fails against upstream's logic. |
| openpilot longitudinal | On by default | Available and enabled for the Sonata's CarParams. Factory AEB is off while it is on. |
| Everything else unchanged | Verified | Process replay: car interface, controls and planner on 16 recorded cars, and all the other processes on two of them, one a Sonata. Identical to upstream except the startup alert's text. modeld with the stock model: identical, zero tolerance. |
| Navigation | Done | Search on the 3X or a phone, routes without an account, offline maps, turn-by-turn panel, rerouting. Whole trips through the real navd, mapsd and screen, with a simulated GPS and a missed turn. |
| Route following | Works off-car, experimental | comma's k-model runs in the real modeld. Tested on recorded real intersections with right, wrong and no routes: the route changes what it plans, and a wrong route can lead it the wrong way. Results are private, see LAB.md. |
| Model switching | Done | Only while disengaged. Falls back to the stock model if the k-model is missing, fails to build, errors, crashes modeld, or can't hold the frame rate. |
| Stopped and slow cars | Characterized | The planner stops within about 1 m of what the allowed 3.5 m/s² permits. Harder braking ahead than that needs the driver. |
| Whole stack, closed loop | Passes | Straight, curves, following, a stopping car and a stopped car in a simple simulator: stays engaged throughout. |
| Installation | Rehearsed | The installer's own steps against GitHub, then a clean build and tests. |
| Evaluation and training | Working | Route-following evaluation, drive import and labelling, fine-tuning of the device's own model file, and comma's world model running on the desktop GPU. Closed-loop training isn't connected yet. See [LAB.md](docs/whiskerspilot/LAB.md). |

## Only the device or car can answer

1. Does it build on the 3X? The stock model is upstream's path. The k-model's compile for the 3X's GPU is untested here; if it
   fails, the rest still works.
2. Does the k-model hold 20 Hz on the 3X? It is 1.4 times the stock model's computation. The DM model no longer runs, which
   frees some time.
3. GPS quality, and how fast the first fix comes.
4. Screen smoothness with the map open. On the PC a map redraw takes about 10 ms, ten times a second at most.
5. The Sonata itself: fingerprint, harness, steering, longitudinal feel, and the dash after AEB is disabled.
6. Any real driving, above all the k-model's. comma calls it an experiment.
7. The seller's cable, and whether the mount can be reused.

## Known limits

- The k-model does not know a route is wrong. Bad directions, new one-way streets or closed roads are the driver's to catch.
- Lane changes stay driver-initiated, as in the old Navigate on openpilot. There is no automatic lane change or blinker for
  upcoming turns.
- The free OpenStreetMap routing has no live traffic. Mapbox does, with a token.
- Navigation text is English only.
- comma may refuse uploads or connect features from a build without driver monitoring. Driving doesn't depend on them.
- MetaDrive doesn't start headless in this WSL. Upstream's own MetaDrive test is disabled too. `sim_drive.py` replaces it.
- A fine-tuned model has not been through closed-loop training and is not for the car.

## Next

1. Day zero, in the order of DAY-ZERO.md, and send the logs back.
2. With his own drives: re-run the route evaluation on roads he uses, and measure the Sonata's real brake delay for
   `lead_scenarios.py`.
3. Connect the fine-tuning to comma's public world model for closed-loop training.
4. Surround cameras and LiDAR: not started.
