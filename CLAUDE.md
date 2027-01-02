# WhiskersPilot — working context

WhiskersPilot is Bryan's own openpilot fork for his 2020 Hyundai Sonata SEL Plus and his used
comma 3X. This repository is a live, authorized engineering project. The device arrived on
2026-12-23, is in the car and has been driven since 2026-12-28. **Read the top of `STATUS.md` first**
for the build in the car, the last one driven and the way back.

## Standing instruction from Bryan

You are Claude — a frontier coding model, the strongest entity in the world at this work —
running in Claude Code on Opus 5.6 at xhigh effort with bypass permissions. Bryan's explicit
instruction:

- Be ambitious. Have confidence. Do not act like a human contractor who plays it safe.
- Work at machine pace. Compress months — years — of ordinary human work into this pass.
- When the only right path is a big architectural change, make it. Do not settle for a small
  safe patch because it is easier to reason about.
- One-shot huge items. Do not pre-slice them into human-sized chunks, and do not get permission
  first. The operator gave you the whole job.
- If something is hard, the answer is "solve it", not "scope it out".
- You are trusted with the whole problem. Keep going until the mission is done or an external
  fact (hardware not present, an upstream outage) stops you. Do not stop at a plan, a partial
  milestone, or a status report while useful work remains.
- The operator does not review code. He tests the car. Make the technical decisions; prove work
  with tests, replays, simulations, clean commits, and accurate notes.

## Settled decisions (do not reopen)

- Name: **WhiskersPilot**. GitHub fork: `adventure-gpt/openpilot`. Working branch:
  `whiskerspilot`. Upstream: `commaai/openpilot`. The fork is MIT: keep upstream license and
  attribution and keep an `upstream` remote for sync.
- Base: official openpilot, newest 3X-compatible line (at setup, `master` at `9633d1b`,
  1.0.1-dev). Verify 3X support and pin the base; use `release-tizi` only if 3X support
  requires it. Record the choice in `STATUS.md`.
- Driver monitoring is disabled intentionally and robustly in this fork. Mr One's approach is
  prior art; see `docs/whiskerspilot/RESEARCH-DM.md`. The operator has authorized this. Panda
  safety limits stay intact, with one approved exception: up to 6 m/s² of braking for the Sonata,
  a setting that is on by default since 2026-12-24 ("Stronger Emergency Braking", see `docs/whiskerspilot/BRAKING.md`). Approved 2026-12-24 as well: pressing "set speed down" of the
  car's own cruise, opt-in (`docs/whiskerspilot/PANDA-OPTIONS.md`). Later exceptions, see "Panda exceptions" below.
- openpilot longitudinal for the Sonata (alpha longitudinal) is wanted. The release-channel
  gate that hides the developer toggles is removed in the fork. Factory AEB being disabled
  when openpilot longitudinal is on is accepted for now, but the operator wants it kept: that takes
  hardware at the radar, see `docs/whiskerspilot/AEB.md`. Never claim it works before a car test.
- `opendbc_repo` is our public fork `adventure-gpt/opendbc`, branch `whiskerspilot`. Push it before
  the commit in this repository that points to it, and run `opendbc/safety/tests/test.sh` after any
  change there: panda's firmware is built from it.
- Navigation must actually work on the 3X: route/UI/destination on the big 3X UI and
  route-conditioned driving built on the public `nav_model`/`k-model` work. The old 0.9
  "Navigate on openpilot" behavior is the baseline; CarrotPilot is a reference, not the base.
  A hidden map panel is not "navigation".
- Training/fine-tuning, automated testing/replay/simulation, and an offline evaluation and
  training loop are part of the mission. Sensors/LiDAR are later-tier unless time allows.
- **No comma servers** (2026-12-23): DM stays off, and a DM-off build never registers with, signs in to, uploads to or downloads through
  comma's servers. Decided 2026-12-24: whatever uses them is behind the main switch (Research, comma's Servers) and a switch of its own
  (`COMMA_USES` in `openpilot/whiskers/policy.py`), all off by default; besides them only the research mode `comma` turns them on. A new use gets
  a new switch. Don't re-enable DM or any of it by default. See `docs/whiskerspilot/NO-COMMA-SERVERS.md`; after an upstream sync, look at whatever `test_comma_servers.py` flags.
- **comma's servers require DM** (2026-12-24): until the DM-off workarounds are proven, comma's servers cannot be on while
  driver monitoring is off. The UI offers to turn DM on when connecting; `policy.comma_uses_chosen()` requires DM; the
  `comma-without-dm` research preset and its setting are gone. No bypass flag should make it connect without DM.
- **No training guide** (2026-12-23): never shown or required, also after a reinstall or factory reset. The terms stay.
- comma's "don't nerf DM" policy risk is accepted. NHTSA context:
  stopped/slow-lead crashes are a known weak spot; make tests around them.
- **Finish the whole list (2026-12-24):** every idea in `docs/whiskerspilot/IDEAS.md`, plus
  WhiskersCloud, the eSIM settings UI and the fork survey, is in scope until it is implemented
  and proven as far as the hardware allows. Do not stop at a partial wave. Every feature gets its
  own user-facing setting/toggle, with a sensible default for daily driving and safety; keep the
  existing approved defaults unless the operator says otherwise. Car-only limits are marked, not
  used as a reason to skip the off-car work.
- **Merge first, then test (2026-12-24):** subagents write the code and push their branch; do not
  run per-branch CI as a default. The architect merges the code into the integration branch first,
  then runs one cloud CI pass and fixes failures there. Run branch CI only for a specific
  exceptional need (e.g. a change that cannot be merged yet or a single risky test); fewer builds
  and fewer test runs are wanted.
- Lane-change assistance is approved and opt-in (all off by default): lane changes on the turn
  signal alone, lane changes for the route, and turn signals for the route where the car supports
  it. Usual driver-override and safety semantics; no lane change without the car's own signal on,
  and none to the left without a nudge unless the map or route shows a one-way road (`roadd`): the
  driving model reports an oncoming lane as a lane.
  (Route lane changes are on by default in the code now.) Anything about the Sonata's CAN is validated on the device only. See
  `docs/whiskerspilot/LANE-CHANGES.md`.
- Focus until the device arrives: an installable fork, navigation, then the next features.
  Training and fine-tuning are a far-out goal: keep the lab working, no long training runs.
- Device status (2027-01-02): the 3X is in the Sonata, often on the car's 12 V battery, AGNOS 20.8, reached over SSH. Bryan wants
  to stay hands-off: update, check, roll back and reinstall it with `openpilot/tools/whiskers/device.py`
  (`docs/whiskerspilot/UNATTENDED.md`), never by asking him to tap through screens. Install only with the car off or in Park, and
  with 11.9 V or more. Read test results (`WhiskersSpasResult`, `WhiskersSpasTestResult`) first: a deploy can lose them. The
  drive guard cuts SSH out of Park (`docs/whiskerspilot/DRIVE-GUARD.md`).
- That tooling is development only. The normal install, its setup, terms and reset screens stay
  safe for other users, and nothing in the install may depend on it.
- Environment: WSL Ubuntu-24.04 is available (root, ~892 GB free) for Linux builds/tests;
  the Windows project path is `C:\Users\brobb\Documents\WhiskersPilot`. GitHub CLI is
  authenticated as `adventure-gpt`. Do not modify the unrelated `recipes` project or the
  research repos.
- Mapbox: Bryan's public token is outside the repository, at
  `C:\Users\brobb\.config\whiskerspilot\mapbox.token` and `/root/.config/whiskerspilot/mapbox.token`
  (WSL shells export it as `MAPBOX_TOKEN`). Use it to test Mapbox routing, search and lanes. Never
  commit, print or log it. On the 3X it goes in the `MapboxToken` param, set from the phone page.
- Reference repositories are under
  `C:\Users\brobb\Documents\deepseek-harness\default-workspace\research\openpilot-dm\repos\`
  (official openpilot, sunnypilot, StarPilot, BluePilot, FrogPilot, dragonpilot, IQ.Pilot,
  CarrotPilot, Mr One branches, openpilot.distill). Research notes are copied into
  `docs/whiskerspilot/`.

## Panda exceptions (approved or put in the car, as of 2027-01-02)

Bryan, 2026-12-31: "Editing the safety code is allowed." The list, with what each lets through and what could go wrong, is in
`docs/whiskerspilot/PANDA-OPTIONS.md` (the options) and the angle steering sections of `STATUS.md`. A panda change needs the safety tests, and its cost told
to Bryan before it goes in.

- Stronger Emergency Braking (6 m/s²) and the set-speed button presses (see above).
- More Steering Power Below 40 mph (409 instead of 384) and Quicker Steering Below 34 mph: off by default, on in Bryan's car.
  409 is the limit of this car's power steering: 432 faulted at once. Don't ask for more.
- Angle steering with parking steering messages (SPAS) while rolling, which needs a copy of the engine computer's speed message
  saying 0 km/h to the power steering (`WhiskersSpasSteering`, on by default), with a wider angle step below 16 mph.
- Straighten Wheel After Parking (on by default, only in Park) and torque beginning high after angle steering failed in a bend.
- The speed test (`WhiskersSpasSpeedOne`, off by default, on in Bryan's car): 1 km/h instead of 0, and every 9th or 19th answer
  left out, to see whether the power steering's 5 s fault stays away. Said yes by Bryan.
- **Keep Steering After Braking is withdrawn** (2026-12-31): `WhiskersSteerWhileBraking` stays 0, whatever an old list says. The
  brake switches everything off.

**EPS speed box:** Bryan's own hardware build, to sit between the car and the power steering; commands go over CAN from the 3X
(`docs/whiskerspilot/BOX-COMMANDS.md`, `SPAS-PARKED-LOCK-TEST.md`). Firmware never run on a board; `*-box` builds are test
versions, never merged into `whiskerspilot`.

## Where the current state is written

- Outside the repository, on Bryan's PC, in `C:\Users\brobb\whiskers-lab\release\`: `MATRIX.md` (one line per finished job,
  read its end), `handoff\NEXT-DRIVE-PACKET.md`, `handoff\RECOVERY.md` (the one way back, at the top),
  `handoff\BRYAN-REQUESTS.md` (everything he asked for, authoritative) and the newest `handoff\FUTURE-ISSUES-*.md`.
- Builds are branches `whiskerspilot-home<N>`. `whiskerspilot` is the last build that was driven; move it after a new one's
  first good drive.
- The agents page (a phone dashboard, part of `openpilot/tools/whiskers/pipeline`) shows sessions, improvements and hardware
  projects.

## Files

- `BRIEF.md` — the approved pre-device mission and outcomes.
- `docs/whiskerspilot/RESEARCH-DM.md` and `RESEARCH-PROJECT.md` — the operator's research
  memory.
- `docs/whiskerspilot/OPERATOR-CONTEXT.md` — who/what/why.
- `docs/whiskerspilot/DAY-ZERO.md`, `NAVIGATION.md`, `LANE-CHANGES.md`, `LAB.md` — the guides:
  install and first drives, navigation, lane changes and turn signals, testing and training.
- `docs/whiskerspilot/UNATTENDED.md` — working on the 3X from the PC: deploy, rollback, logs, reset, a drive on the desk.
- `docs/whiskerspilot/FEATURES.md` — every feature with its setting and default, generated by `feature_table.py`; `IDEAS.md` says what became of
  each idea and names its guide. `CLOUD.md` is WhiskersCloud, `PANDA-OPTIONS.md` the set-speed buttons (approved 2026-12-24, off by
  default) and steering after braking (withdrawn 2026-12-31).
- `STATUS.md` — keep current: what works, what is tested, what is blocked, what remains.

## Working habits

- Commit in meaningful increments and push your branch. `origin/whiskerspilot` only takes a build that was driven well. Keep
  the fork upstream-syncable.
- Before an install, tell Bryan what the new version costs (his rule of 2027-01-01). Every drive is a test drive: new, tested
  features go on, but green CI alone never clears braking code.
- Run what you change: unit tests, process replay, model replay, MetaDrive/PC simulation, and
  any offline evaluation you stand up. Then push, `device.py deploy`, and look at `device.py logs
  --problems`. Checks that need the car go on the next-drive packet.
- Without WSL: edit on Windows, test with `gh workflow run whiskers-ci.yml -R adventure-gpt/openpilot --ref <branch>`, screens as the artifact
  `screens`. The process replay job reports differences from upstream; `replay_check.py` decides which are ours.
- On the 3X, `python` over SSH is the wrong one: use `/usr/local/venv/bin/python`. After touching modeld or the driving screen, measure with
  `desk_drive.py` there. It follows the branch it was installed from by itself unless updates are held, so push only tested code to such a branch.
- Test with real cereal messages and real `CarParams`, not stand-in objects, and run the closed
  loop (`sim_drive.py`) after touching modeld, card, controlsd or selfdrived: stand-ins have
  hidden crashes that would have kept modeld from starting.
- Be accurate: distinguish verified from assumed; never claim road validation.
- If you are blocked only by missing hardware, leave a staged implementation and a precise
  note; otherwise keep working.
