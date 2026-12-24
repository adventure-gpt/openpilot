# Keeping up with upstream

## What is merged

commaai/openpilot `be1122d0c` (2026-12-23), with opendbc `ce427b03` merged into our `adventure-gpt/opendbc`. The operating system stays AGNOS 20.8.
Checked in GitHub Actions, and since 2026-12-24 on the 3X at the desk. Not in the car.

- **Wi-Fi** is now handled by upstream's `openpilot/system/networkd.py`; NetworkManager is off until the next boot. The saved networks are read from the
  same files. It opens no connection to any server. On the 3X the Wi-Fi stayed connected through the first deploy, and came back by itself after each restart.
- **Models** compile to `.safetensors` with upstream's tinygrad and the IR3 compiler. The route model goes through the same loader. On
  the 3X it takes 45 of 50 ms with the cameras, the video encoder, the map and the screen running: [ROUTE-MODELS.md](ROUTE-MODELS.md).

## Fixes taken from open upstream pull requests

Their authors are kept in the history.

| Pull request | What it does | For this Sonata |
|---|---|---|
| [#39668](https://github.com/commaai/openpilot/pull/39668) | The lead's speed filter carries on when the radar gives the car a new number, so braking isn't noticed late | Only with radar points |
| [#39696](https://github.com/commaai/openpilot/pull/39696) | Radar objects are ignored while the radar reports errors or has gone quiet | Only with radar points |
| [#39693](https://github.com/commaai/openpilot/pull/39693) | An invalid number can't stick in the cruise part of the speed planner | Both |
| [#39694](https://github.com/commaai/openpilot/pull/39694) | An invalid number can't leave the lead part of the speed planner failing until a restart | Both |

On top of #39668, both leads are matched against what they were in the frame before: the first one no longer overwrites what the second one needs.
The failure that #39694 describes did not reproduce here: with our solver version the old reset recovered too (checked with an invalid
number in each field of the lead, on x86 and ARM computers in CI). It is kept as a harmless precaution. These fixes left the whole stopped-car scorecard unchanged; `test_radar_points.py` keeps checking a sample of it.

Left out, as of 2026-12-24: #39695 (steering parameter learning, not braking), #39740 (which alert shows first), opendbc #4190 and #4160 (camera-based
cruise and CAN FD cars, not this Sonata), opendbc #4158 (a change to the safety code, which is comma's to review).

## The trial merge

`python openpilot/tools/whiskers/upstream_trial.py` asks GitHub to merge today's upstream into our branch, build it, run the Whiskers, controls and
navigation tests, process replay and panda's safety tests, and prints one page: conflicts, new commits, a change of the operating system, and new code
that can reach the network. It never pushes. The page is also the run's summary and its `upstream-trial` artifact.

`install` does this every night at 04:30 as a Windows task and leaves the page in `%LOCALAPPDATA%\WhiskersPilotUpstream\last.md`. It is not
installed unless you run that. It needs the GitHub CLI, signed in.

Upstream's process replay only fails when a process crashes; it writes differences down and passes. `replay_check.py` reads them, here and in
whiskers-ci, and fails on every one that isn't ours on purpose: driver monitoring, which is off, and the startup alert's text. Added on
2026-12-24; on that day's replay of 16 recorded cars there was no other.

A clean page is not a tested merge: the closed-loop drives, the screens and the 3X are not part of it.

## The operating system

The updater offers only an AGNOS listed in `TESTED_AGNOS` (`openpilot/whiskers/policy.py`), see [NO-COMMA-SERVERS.md](NO-COMMA-SERVERS.md). After a
merge that names a newer one, a test fails on purpose.
