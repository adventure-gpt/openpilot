# WhiskersPilot — pre-device mission (approved 2026-12-21)

## Mission

Build **WhiskersPilot** as Bryan's own openpilot fork for his 2020 Hyundai Sonata SEL Plus and
his comma 3X. The device and harness are ordered but not present. Complete the pre-device
program now: a fork that is installable and ready for real testing the day the 3X arrives,
plus the navigation and training/test infrastructure behind it. Everything that can be built,
implemented, tested off-car and staged is in scope. Stop only at genuine hardware-only gates.

The full operator context and research are in `docs/whiskerspilot/` and `CLAUDE.md`.

## Outcomes — all in scope in this pass, in priority order

1. **Fork, identity, build and test environment**
   - Fork of official openpilot on branch `whiskerspilot` (GitHub `adventure-gpt/openpilot`),
     upstream remote kept, MIT attribution kept. Base is official openpilot's newest
     3X-compatible line; verify 3X support, pin the exact commit, record it.
   - WhiskersPilot identity in the fork (version strings, UI where appropriate, docs).
   - A working Linux development and test environment on the PC (WSL Ubuntu-24.04 is
     available) able to build and run what the fork changes.
   - Installable by a comma 3X on day zero (installer URL/branch and/or prebuilt as the
     upstream tooling allows). No step should be left that requires the operator to debug a
     build on device day unless it is truly hardware-only; state anything that is.

2. **Core behavior the operator has approved**
   - Driver monitoring disabled for this fork, robustly and deliberately (see
     `RESEARCH-DM.md`). It must not rely on one fragile symptom patch; design it properly for
     this fork. Keep panda safety limits intact.
   - The release-channel gate that hides alpha longitudinal / navigation developer toggles is
     removed in the fork; WhiskersPilot exposes them.
   - openpilot longitudinal is enabled/available for the 2020 Sonata SEL Plus (Hyundai A
     harness) without the operator needing to fake release status. Factory AEB being disabled
     when openpilot longitudinal is on is accepted.
   - Onboarding/training gates that would block a DM-off or dev-fork device are handled. Later decision (2026-12-23): the training guide is
     never shown or required, also after a reinstall or factory reset. The terms stay.
   - Later decision (2026-12-23): no contact with comma's servers at all. See `docs/whiskerspilot/NO-COMMA-SERVERS.md`.

3. **Navigation — make it real on the 3X**
   - 3X big-UI navigation: turn-by-turn instructions, rendered map, and a practical way to set
     a destination/route. The hidden comma-four-only alpha map panel is not enough. Use
     whatever route/map source is appropriate (on-device/phone, configurable
     Mapbox or self-hosted; not comma's servers); document online/account dependencies.
   - Route-conditioned driving: wire the public upstream `nav_map` + Odin/navigation-vector
     work (`nav-model-integration`, `k-model`) into the fork's model path so the 3X can follow
     a route. CarrotPilot's K-model Nav/NOO work is the reference implementation; upstream
     k-model commits are experimental and may need hardening. Cover model selection/fallback
     and make unavailability explicit instead of silently pretending to navigate.
   - The old 0.9 "Navigate on openpilot" behavior (map/instructions as model input, keep
     left/right at forks/exits, lane changes still driver-initiated) is the baseline. Add the
     modern equivalents the model supports (ATS/ATC-style lane and turn assistance if
     appropriate). Real route-following on the 3X is the target; a map display alone is a
     partial result and should be labelled as such.

4. **Testing, replay, simulation and training infrastructure**
   - Off-car verification for every change: upstream tests, process replay, model replay,
     MetaDrive or equivalent PC-in-the-loop simulation, and any offline evaluation you can
     stand up. Add tests for DM-off, alpha-long release-gate removal, navigation inputs and
     stopped/slow-lead scenarios.
   - Stand up the training/fine-tuning/evaluation loop with the public assets
     (`openpilot.distill`, `worldmodel-4B`, `commavq`, `comma5k`, openpilot weights) and the
     data path for the operator's own 3X logs. Build the environment and at least demonstrate
     model loading/evaluation; do not try to reproduce comma's 2M-segment pretraining from
     scratch. Sensors/LiDAR remain later-tier unless you can make real progress.

5. **Day-zero package**
   - Install instructions for the 3X, first-boot and road-test checklist, and a rollback path
     to stock openpilot. Include the hardware facts: harness kit has no OBD-C cable; the
     correct 3X cable is the "comma 3/3X OBD-C standard right-angle" (or long 9.5 ft for kits
     that call for it), not the comma-four cable or a regular USB-C; seller's cable is
     unverified.
   - Clear list of what is verified off-car and what can only be checked once the 3X and
     harness arrive (camera/DM behaviour, car fingerprint, CAN, steering/ACC, road behaviour).

## Ground rules

- The device is a 3X (tizi) on stock 0.11.1. PC platform is Windows with WSL Ubuntu-24.04
  (root); project path `C:\Users\brobb\Documents\WhiskersPilot`; WSL path
  `/mnt/c/Users/brobb/Documents/WhiskersPilot`. GitHub CLI is authenticated as
  `adventure-gpt`.
- Base branch is `master` from the fork (`9633d1b`, 2026-12-20) unless 3X support requires
  `release-tizi`; the fork has all upstream branches (`release-tizi`, `origin/k-model`,
  `origin/nav-model-integration`). Upstream is `commaai/openpilot`; keep it for sync.
- Read `CLAUDE.md` standing: frontier model, machine pace, ambitious architectural work,
  one-shot big items, bypass permissions, no need to ask the operator permission; he tests
  the car, not the code.
- The operator's approved positions are settled: DM off, openpilot longitudinal with AEB
  alert disabled by the car, no use of comma's servers, panda safety limits kept,
  TC/insurance/road-safety responsibility is the operator's and he will supervise.
- Never claim road validation without the device. Distinguish verified, tested off-car,
  unverified-but-staged, and blocked.

## Definition of done for this pass

The fork can be installed on a stock comma 3X with one documented action; the three core
behaviours (DM off, openpilot longitudinal, real navigation/route-following) have code and
off-car tests; the test/training loop and the day-zero checklist exist; STATUS.md is accurate
and the branch is pushed. Anything not done is a real external blocker, written down precisely.

## Scope update (2026-12-22)

- Keep working off-car: the 3X, the harness and his own drive logs are a few days away and block
  nothing here.
- **Lane-change assistance, approved now, all opt-in and off by default**, with the usual
  driver-override and safety semantics and off-car tests:
  1. A lane change on the turn signal alone, without the nudge, keeping the engagement, speed,
     blind-spot and cancellation conditions.
  2. Lane changes for the route, from the route's lane guidance, properly gated.
  3. Turn signals for an upcoming route turn or lane change where the car supports it, staged and
     tested off-car. What the Sonata's CAN allows is a device-only question.
  This replaces "lane changes still driver-initiated" above. The driver's turn signal, or on cars
  that allow it openpilot's own, is still needed for every lane change.
- Mapbox: use the operator's public token to validate Mapbox routing, search and lane guidance. It
  is stored outside the repository, at `C:\Users\brobb\.config\whiskerspilot\mapbox.token` and
  `/root/.config/whiskerspilot/mapbox.token`, and is never committed. On the device it goes in the
  `MapboxToken` param.
- Training and fine-tuning are a far-out goal. The lab stays working; no long training runs. The
  order is: installable fork, navigation, next features.
- **Stronger braking, approved later the same day.** openpilot, opendbc and panda may allow the Sonata more than 3.5 m/s² if it clearly
  improves stopped cars and changes no other drive; opt-in if it is a tradeoff. This is the one exception to "keep panda safety
  limits intact". Every other panda limit stays.
- **The Sonata's own AEB while openpilot controls the speed**, also approved: study it, prototype what can be done off-car, and write down
  what the operator has to supply. It isn't claimed to work until it has been tested on the car. This replaces "Factory AEB being
  disabled is accepted" as the goal, not as today's fact.

## Scope update (2026-12-24)

- **All ideas are now in scope.** Work through the full `docs/whiskerspilot/IDEAS.md` list, WhiskersCloud, the eSIM settings UI, the fork
  survey, and the follow-ups already in `STATUS.md` until each is implemented and tested as far as possible without the car. A partial
  batch is not done.
- **Every feature has its own toggle.** Each new feature gets a user-facing setting with a sensible default. Safety- and
  daily-driving-sensitive features default to the operator's approved state; cautious defaults are preferred until a car test proves more.
  Keep existing decisions, including no comma servers by default and the panda-safety exception.
- Car-only work (AEB hardware, real Sonata drives, deep driver-monitoring/stealth evidence, sensors) is staged and clearly marked; it is
  not a reason to stop the off-car work.
- **Test after merging** (2026-12-24): agents write code and push branches; the architect merges into the integration branch first, runs
  one cloud CI pass, and fixes failures there. Do not run per-branch CI/test loops by default; branch CI only for an exceptional need.
  The aim is fewer builds and fewer test runs.
