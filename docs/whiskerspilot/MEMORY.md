# Memory on the 3X

Measured 2026-12-24 with `openpilot/tools/whiskers/memory_report.py`, which only reads. The car was off (the 3X is on the desk), so the driving
processes (cameras, models, controls) aren't in it. Version on the device: `03b214c`, from before the newest features. PSS shares common memory out
among processes and can be added up.

| Process | PSS, MB | RSS, MB |
|---|---:|---:|
| `openpilot.selfdrive.ui.ui` | 186 | 205 |
| `magic.py` (comma's) | 42 | 45 |
| `tailscaled` (the operator's) | 33 | 32 |
| `openpilot.system.hardware.hardwared` | 23 | 42 |
| `openpilot.system.logmessaged` | 18 | 48 |
| `manager.py` | 17 | 48 |
| `tmux` | 17 | 17 |
| `./pandad` | 11 | 13 |
| `openpilot.selfdrive.pandad.pandad` | 10 | 39 |
| `NetworkManager` | 10 | 13 |
| `openpilot.whiskers.navweb` | 9 | 38 |
| `modem.py` (comma's) | 8 | 11 |
| `manager.py`, second | 8 | 39 |
| `openpilot.system.updated.updated` | 8 | 37 |
| `tombstoned`, `timed`, `deleter` | 7 each | 36 each |
| system services and the rest | 57 | |

All processes: 478 MB. In use: 1,021 of 3,617 MB (28%), 2.6 GB available, no swap.

**Still open:** the same table while driving, with everything on. That is the number that matters (another fork reached 85 to 87%); it needs the car,
or the device put on road at the desk. Run the tool during the first drive and add the table here.

## The budget in CI

`openpilot/whiskers/tests/test_memory.py` imports each of this fork's processes in a Python of its own and fails if one adds more than its limit.
That catches a heavy import that slipped in; it says nothing about what a process takes after hours.
