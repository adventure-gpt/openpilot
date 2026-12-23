# Operator context — WhiskersPilot

Recorded 2026-12-21. This is the background agreed with the operator during research. It is
context for the project, not a replacement for `BRIEF.md` or the research files.

## Operator

- Bryan: CS degree (2024), software developer. Heavy Claude Code user. Trains ML at home
  (Rocket League bots under the Cat Distribution System / "Whiskers" name).
- Compute: desktop RTX 5070 Ti 16 GB, laptop RTX 4070. ~2 TB of spare external drives on
  hand (adapters needed). The project is intended to be a serious engineering effort, with
  Claude as an in-house research/engineering team around the car.
- Wants to own the hardware and run his own software; no brand loyalty. Dislikes comma's
  device end-of-life cadence in principle, but is using a 3X.

## Car and hardware

- **2020 Hyundai Sonata SEL Plus.** openpilot-supported (Sonata 2020-23, Hyundai A harness,
  flags allow alpha longitudinal). The 2012 Honda Civic is not in the current support list.
- **Used comma 3X (128 GB, LTE)**, ordered 2026-12-21; no returns; seller said reset, boots
  stock openpilot 0.11.1, ~5,000 prior miles, not road-tested since reset. Includes two
  mounts, "a cable" and stickers; no harness. Whether the cable is the correct 3/3X OBD-C
  cable is unconfirmed. A fresh mount is likely needed.
- **Hyundai A car harness** ordered from comma. The harness kit contains comma power, harness
  connector and harness box; it does **not** include the OBD-C cable. The matching cable is
  the "comma 3/3X OBD-C standard right-angle" ($20; the "comma OBD-C long" 9.5 ft variant is
  for kits that call for it). The comma-four OBD-C is a different part; a regular USB-C cable
  is not a substitute.
- No hardware has arrived yet; the device will be tested hands-on the day it arrives. Install
  and baseline stock testing before wholesale changes was suggested; the operator will decide.

## Goals / vision

- A premium, end-to-end, navigation-capable self-driving car, built as a real engineering
  project, with the operator's own openpilot fork (WhiskersPilot) and his own training work.
- openpilot fully controlling gas and brakes on the Sonata (openpilot longitudinal; factory
  AEB off is accepted).
- Revive and modernize openpilot navigation: the 0.9-era "Navigate on openpilot" allowed a
  destination, plotted a route and followed it in experimental mode; comma removed it. Make
  navigation work well and feel premium.
- Continue training/fine-tuning driving models on his own data and hardware; possibly add
  surround cameras/LiDAR and train a model that uses them; push toward point-to-point,
  end-to-end driving.
- Gather useful code, models, datasets and tools into one system with an "idealized" training
  pipeline; build automated testing (log replay/simulation) so Claude can test changes without
  real drives and iterate.
- He accepts the safety/testing split: updates never reach the car without his hands-on road
  testing. He does not intend to review code; he tests end results on road and is ready to take
  over.

## Settled positions on the car

- Driver monitoring is disabled in this fork, deliberately, in the way Mr One's builds do it
  (see `RESEARCH-DM.md`). He wants no DM alerts/lockout. He understands the safety/legal/
  insurance implications and the risk of comma-server bans.
- He doesn't use comma connect and wants to be sure this build can't get him banned from it. So it has no contact with comma's servers
  (2026-12-23, [NO-COMMA-SERVERS.md](NO-COMMA-SERVERS.md)).
- He never wants to go through openpilot's training guide again, also not after a reinstall or factory reset (2026-12-23).
- Panda safety limits are kept, except that he approved stronger braking on 2026-12-22, if it helps with stopped cars and changes nothing
  else ([BRAKING.md](BRAKING.md)).
- He wants the Sonata's own AEB on while openpilot controls the speed, and accepts a large custom integration for it ([AEB.md](AEB.md)). Until then:
- openpilot longitudinal: factory AEB may be off; he accepts that and will stay alert for
  stopped/slow vehicles (NHTSA PE26007 context; the 1.0 model card's stopped-lead benchmark
  was low).
- DM is independent of the operator's preference for eye tracking over steering-wheel nags;
  the fork has DM off.

## Timeline context

- openpilot 1.0 released 2026-12-15 (Autospeed, always on). 3X is on the secondary maintained
  `release-tizi` branch (1.0 as of this date). The 3X is presumably next to be deprecated
  (operator's inference, not an announced date). Official chestnut pairing is comma four.
- Fork name chosen: **WhiskersPilot**. Branch `whiskerspilot` in fork
  `adventure-gpt/openpilot`, upstream `commaai/openpilot`.

## Research available

- `docs/whiskerspilot/RESEARCH-DM.md` — Mr One's DM-disable code in detail and how it maps to
  official/sunnypilot/StarPilot/BluePilot/FrogPilot/dragonpilot/IQ.Pilot/CarrotPilot.
- `docs/whiskerspilot/RESEARCH-PROJECT.md` — everything else: navigation history and current
  upstream/k-model/CarrotPilot state, longitudinal gating, models/training/public data,
  testing/simulation, sensors, fork and hardware landscape.
- Reference clones under
  `C:\Users\brobb\Documents\deepseek-harness\default-workspace\research\openpilot-dm\repos\`.
