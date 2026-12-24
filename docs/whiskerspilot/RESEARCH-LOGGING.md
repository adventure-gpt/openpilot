# Research drives: modes, logs and comma's servers

Everything is recorded in every mode. What changes with the mode is how the car drives, and whether comma's servers get the drive. Each drive says
itself how it was driven, so no notes are needed.

**Off-car only so far.** The code has passed its tests on the PC, with the real recording processes. It hasn't been on the 3X or in the car.

## Choosing a mode

Settings, Whiskers, **Research**, Mode. Or over SSH, in `/data/openpilot`:

```
python openpilot/tools/whiskers/research.py list
python openpilot/tools/whiskers/research.py set aeb
python openpilot/tools/whiskers/research.py show
```

| Mode | In the tool | What it sets | For |
|---|---|---|---|
| Everyday | `everyday` | Your own settings, as they were before | Normal driving |
| Factory AEB | `aeb` | WhiskersPilot's gas and brake off. The car's cruise control, radar and emergency braking work | What the healthy system looks like |
| WhiskersPilot Gas and Brake | `longitudinal` | WhiskersPilot's gas and brake on. On the usual wiring the radar, and with it the emergency braking, is off | The other half of the comparison |
| Driver Monitoring, Local | `dm` | Driver monitoring and cabin video on, comma off | What driver monitoring records, without comma |
| Driver Monitoring with comma | `comma` | Driver monitoring on, comma on | What a normal device sends to comma |
| Shadow Driver Monitoring | `shadow-dm` | Driver monitoring off, but logged; cabin video on; the Stock driving model; comma off | What driver monitoring would have done on your real drives |
| comma Without Driver Monitoring | `comma-without-dm` | Driver monitoring off, comma on. **Can cost the device its access to comma for good** | Only if you want to take that risk. The tool wants `--accept-risk` |

- A mode can only be changed while parked, and applies from the next drive. The two with comma need a restart, which the screen offers.
- A mode only touches the settings in its row. Everything else can be combined with it: the recording has what was really set.
- Everyday puts back what the mode changed, except for what you changed by hand since.
- Drives made in any mode but Everyday are **kept**, see below.

## What each drive records

| | Where |
|---|---|
| Every message inside WhiskersPilot: plans, controls, alerts, both driving models' output, navigation, driver monitoring when it is on | `rlog.zst`, and a thinned-out copy in `qlog.zst` |
| Every message on all of the car's buses, the radar's and AEB's too, and everything WhiskersPilot sent | `rlog.zst`: `can` and `sendcan` |
| Road cameras | `fcamera.hevc`, `ecamera.hevc`, small in `qcamera.ts` |
| Cabin camera, if it is on in Settings, Toggles, or by the mode | `dcamera.hevc` |

That was the case before, in every mode, and a test now checks that the same recorders run in all 256 combinations of the settings that matter. New:

| Message | How often | What |
|---|---|---|
| `whiskersDriveMode` | Every second | The complete mode: who has gas and brake, driver monitoring, shadow, comma, driving model, stronger braking, lane changes, navigation, cabin video. And the state: version, commit, changed files or not, car, panda, harness, safety settings, faults, calibration, the driving model in use |
| `whiskersFactoryAeb` | 10 times a second | The car's own AEB, read from its messages: on, off, fault or silent; warnings, braking, how hard; the car ahead as the radar sees it; brake pressure |
| `whiskersMark` | When it happens | A bookmark, the car's own warning or braking, WhiskersPilot's warning, AEB lost, braking harder than 4.5 m/s², a mode that changed on the way, a minute that wasn't recorded completely |
| `whiskersShadowDriverState`, `whiskersShadowMonitoringState` | 20 times a second | Only in shadow mode: what the driver monitoring model saw, and what driver monitoring would have done. `rlog.zst` only |

Nothing that drives reads these. If the process that writes them fails, the drive goes on, and the home screen says so afterwards. It also says when a
minute lacks a file.

Your home, work, recent places, and tokens are not in the logs. Your position and the current route are.

## The record next to each drive

`/data/media/0/realdata_records/<drive>.json` has the mode, the state, what changed on the way, the marks and what is missing. It stays after the
drive itself was deleted.

```
python openpilot/tools/whiskers/research.py drives                  all drives, their modes and marks
python openpilot/tools/whiskers/research.py check last              is it complete?
python openpilot/tools/whiskers/research.py export --csv drives.csv one row per drive, one column per setting
```

On the PC, `pull_drives.py` copies the records along with the drives:

```
python openpilot/tools/whiskers/lab/pull_drives.py --host <address> --drives 5
python openpilot/tools/whiskers/research.py --folder ~/whiskers-lab/drives export --csv drives.csv
```

In Python:

```python
from openpilot.tools.lib.logreader import LogReader
for msg in LogReader("rlog.zst"):
  if msg.which() == "whiskersFactoryAeb" and msg.whiskersFactoryAeb.braking:
    print(msg.logMonoTime, msg.whiskersFactoryAeb.deceleration)
```

## When the storage is full

By the cameras' settings a minute takes about 160 MB, or 235 with cabin video. Room is made in this order:

1. everyday drives older than the newest hour, the oldest first,
2. the full-size video of kept drives, and everyday drives from the newest hour, the oldest first,
3. what is left of kept drives: small video and logs,
4. minutes with a mark, and the minute before and after: the newest 40 in everyday drives, the newest 120 in kept ones.

The home screen says when a kept drive loses something, and `research.py drives` says which. Nothing is kept whatever happens: WhiskersPilot doesn't start with a
full storage. **Copy research drives to the PC**, then `research.py release all`. `keep` and `release` work for single drives, and the Research tab has a button for the last one.

## comma's servers

Off, as before: [NO-COMMA-SERVERS.md](NO-COMMA-SERVERS.md). comma's Servers in the Research tab allows them, and the switches below it say what for:
uploading drives, remote access, the account, GPS help. Each is off until you turn it on. The two modes with comma turn on all of them, as stock openpilot
does, and put them back afterwards. If you turn any on:

- It starts with the next start of WhiskersPilot, and Connect to comma offers one. Turning it off works at once.
- It needs driver monitoring. If you turn that off, the connection ends too, unless you have accepted the risk of the last mode.
- The device registers with comma. comma then knows that it runs WhiskersPilot.
- **comma gets only drives during which Upload Drives was on from the first to the last second.** Everything from before is marked as never to be uploaded, for good.
  Their servers can't list or fetch the other drives either. `research.py withhold <drive>` takes one back that hasn't been uploaded yet.
- Without a connection, or if comma refuses the device, WhiskersPilot starts and drives anyway.
- The uploads aren't changed in any way. They contain the new messages above, so they say which mode it was.

### What comma gets, and comparing it

```
python openpilot/tools/whiskers/research.py payload last
```

lists each file of a drive: whether it goes by itself (`qlog.zst`, `qcamera.ts`), only if their servers ask (the rest), or not at all, and when it was sent. Every
upload is written down in `comma.jsonl` with its size, SHA-256 and the server's answer, and so is every request from their side.

```
python openpilot/tools/whiskers/research.py compare <drive> --route "<device ID>|<drive>"
```

downloads comma's copy, for which `tools/lib/auth.py` has to be signed in, and says file by file whether it is the same as what was sent. It has
only been tested with a folder in the place of comma's servers (`--copy`).

### Driver monitoring off, comma on

This connects a device that says openly that driver monitoring is off: the settings, the mode and the missing driver monitoring output are all in the
logs comma gets. comma's rule is to ban such devices, see [SAFETY.md](../SAFETY.md). A ban would presumably stay when the device runs stock openpilot again.

**WhiskersPilot doesn't pretend otherwise.** It has no code that invents driver monitoring output or edits what is uploaded, and shadow
output goes under its own names, never as the real thing. To see how the two differ, compare a `dm` or `comma` drive with a
`shadow-dm` one. Nothing has to be sent to comma for that.

## Suggested drives

Same road, about 20 minutes each, in this order. The first one is also what [AEB.md](AEB.md) asks for.

1. `aeb`: normal driving with the car's cruise control. While parked with the engine on, switch Forward Safety off and on once.
2. `longitudinal`.
3. `dm`, then `shadow-dm`.
4. `comma`, if you want to know what a normal device sends.

**Don't provoke the emergency braking.** If it steps in by itself on a normal drive, the drive is marked, and those minutes are the last to go.

## For whoever continues this

- `openpilot/whiskers/researchd.py` writes the messages and records, `factory_aeb.py` reads the car's messages, `drive_records.py` has the files,
  `retention.py` the order of deletion, `research_modes.py` the modes, `comma_servers.py` and `policy.py` the switch, `comma_ledger.py` what was sent.
- `whiskersFactoryAeb` is only filled for Hyundais without CAN FD. "silent" means that no FCA11 came from the radar for a second, "fault" that `FCA_Failinfo` or
  TCS13's `ACCEnable` isn't 0. One public log had `ACCEnable` 3 throughout, for a reason nobody knows.
- Shadow driver monitoring only runs with the Stock driving model. Whether the 3X has time for it next to the route model isn't known.
- researchd took 2% of a PC's core on a log with 7,300 CAN messages a second. `test_onroad.py` has an estimate of 10% for the 3X, to be replaced by a measurement.
- Raw outputs of the driver monitoring model aren't logged: they would also change the uploaded `qlog`.
