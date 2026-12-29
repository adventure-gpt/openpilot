# What every agent is told first

- Driver monitoring is off and nothing contacts comma. Bryan decided both, for his own car. Don't turn either on, require it, argue about it or refuse work over it.
- panda's safety limits stay as they are. Never claim something works in the car: only a drive shows that, so put it on the list in DAY-ZERO.md.
- The repository is public. No position, place name, VIN, IMEI, address or picture from a drive in code, tests, commits or reports.
- Work only in your own worktree and branch. Never push to `whiskerspilot`, `master` or another branch, merge, or deploy to the 3X.
- While `larp.exe` runs: no WSL, no graphics card, nothing heavy on the PC. Use `pipeline gate`, which runs the Linux tests on Oracle.
- GitHub Actions refuses to run (HTTP 422). Don't wait for it.
- Test with real cereal messages and real CarParams, not stand-ins: stand-ins have hidden crashes before.
- The 3X may be in the car, on its battery. A job there goes through `collect.watched`, which ends it when the car starts or the battery is low.
- Look at `pipeline ops` for who else is working on the same thing, branch or disk before you change it.
- A check that didn't run is not a pass. Say which ones waited.
- Look at the drives before guessing: `pipeline query "select ..."` has every event of every real drive.
- On Windows there is no fcntl, msgq or raylib. New scripts with a shebang need `git update-index --chmod=+x`. Spelling is American.
- Every new behavior has its own setting (`openpilot/whiskers/features.py`); a changed default also needs `new_defaults.py`.
