# WhiskersPilot status

Last updated: 2026-12-21 (initial setup; Claude work not yet started)

## Where it stands

- Flow: WhiskersPilot — Bryan's own openpilot fork for the 2020 Sonata SEL Plus + comma 3X.
- GitHub fork: https://github.com/adventure-gpt/openpilot (branch `whiskerspilot`).
- Base: fork `master` at 9633d1b (official 2026-12-20 / 1.0.1-dev); 3X compatibility to be
  verified and the base commit pinned. Upstream remote `upstream` = commaai/openpilot.
- Device: ordered, not arrived. Harness ordered; OBD-C cable unconfirmed.
- Workspace: Linux dev via WSL Ubuntu-24.04 available; building/testing not set up yet.

## Mission

See `BRIEF.md`. Standing and settled decisions in `CLAUDE.md`.

## Next / remaining

Everything in BRIEF.md. Start with base verification, build/test environment, and the
core behavior/navigation work. Record tests, commits, blockers and device-only gates here as
you go.

## Verified

- Research only; no code changes or hardware validation yet.

## Device-only gates (cannot be verified until the 3X arrives)

- Boot, camera/DM behaviour, car fingerprint/CAN, steering and ACC, navigation on road,
  highway testing.
- The seller's "a cable" identity; whether a fresh mount is needed.
