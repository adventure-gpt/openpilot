# Upkeep: safe start, health page, settings copies, memory, power cuts, GPS

Ideas 26, 30, 31, 40, 41 and 43 of [IDEAS.md](IDEAS.md). Checked off the car with tests; none of it has been driven. Every switch is in
Settings, Whiskers.

## Standard settings after three failed starts (Setup, on)

`whiskers/safe_start.py`. Counted, each in a row: starts after which a process died within 90 seconds or WhiskersPilot didn't get that far, and
drives in whose first two minutes a process that driving needs died. A restart, stop or shutdown that you asked for doesn't count, also one
over SSH, and neither does a short drive without trouble. A power cut in the first 90 seconds does count, so three of those in a row also lead here.

After three, at the next start or drive, the switches of the Whiskers tabs, the driving model choice and the lane change options go back to their
defaults. Driver monitoring, longitudinal control, navigation, braking, tokens and destinations stay as they are. The home screen says so, with
**Put Mine Back** and **Keep Standard**. It runs from `launch_chffrplus.sh`, before manager. It never restarts anything, so it
can't loop.

It can't help if the fault isn't a setting, or if a process hangs instead of dying.

## When a version changes a default

`whiskers/new_defaults.py`. The first start writes every default into the settings, so a new default alone would only reach new installations. At each
start, a setting that is still what the default used to be follows the new one, once. One that you changed stays, and so does what you turn off
afterwards. Off that you chose while off was the default looks the same as the default, so it follows too. The first time was 2026-12-24, when the operator
had eleven features turned on: Your Own Cloud and Cloud over Cellular (they need the server's address and token, so they do nothing until the 3X is
paired with one), Smoother Stops, Relaxed Follows Farther, Green Light Chime, Are You There? (1 h), Chime Over Speed Limit (5 mph), Steering
Effort, Time at a Stop, Calm Night Screen and Larger Text While Driving. On 2026-12-29 Are You There? went from 1 h to 10 min, and Stop if Nobody
Answers on. Then Are You There? went off.

## Health page (Setup, on)

`http://<the 3X>:8082/health`, linked from the navigation page; the same pairing code. It needs the phone page, so navigation and Settings on the
phone have to be on. Thirteen lines in green, amber or red. **Make a package for the agent** builds a zip: versions, the page's lines, settings,
the last warnings and errors, and the records of the last five drives. It lists what is in it and what is left out. Keys, places, Wi-Fi names,
network addresses, the VIN and the serial number are removed, and tests plant each of them to check. Messages of the parts that handle places
(navigation, the screen, voice) are left out entirely; only where they happened stays. Look at the zip before you send it anywhere public.

The radar line counts objects from the next recorded drive on.

**Map** and **Limits and signs** say how old the map's data is, from the date written in each file. Amber after 180 days, red after 365: maps are
made on the computer and copied over by hand, and nothing renews them.

## Copies of your settings (Setup, on)

The 3X writes `/data/whiskers_settings_backup.json` within ten seconds of a change. The desktop sync (`dashcam_sync.py`, install it again to get
this) takes a copy with every run into `~/.config/whiskerspilot/settings`. By hand, from the PC:

```
python openpilot/tools/whiskers/device.py settings save               # --with-secrets: keys and tokens too, in a file of its own
python openpilot/tools/whiskers/device.py settings list
python openpilot/tools/whiskers/device.py settings diff
python openpilot/tools/whiskers/device.py settings restore            # --calibration only if the mount hasn't moved
python openpilot/tools/whiskers/device.py settings restore "secret settings 2026-12-24 18.00.00.json"
```

Within three days of a new installation, `restore` takes the newest copy from before it, so that the fresh settings copied since don't win.
Favorites and places are only in the copies on your computer, never in the cloud or the health package. What is read and filtered is decided in one
place, `whiskers/cloud_settings.py`. Driver monitoring and everything about comma's servers is never restored.

## Memory

[MEMORY.md](MEMORY.md) has the table of what runs on the 3X. `memory_report.py` makes it again (it only reads); `test_memory.py` limits what each of
this fork's processes adds by being started.

## Power cuts

Drive records, the settings copy and the failed-start count are written with fsync before the rename. `test_power_cut.py` kills the writers at random
moments and gives every reader half files. That found two faults, both fixed: drive records weren't synced before they replaced the old one, and a
spoiled `comma.jsonl` could not be read at all.

What a test can't show is what the storage does. At the desk, with the plug in hand:

```
python openpilot/tools/whiskers/power_cut_check.py           # says what it would do
python openpilot/tools/whiskers/power_cut_check.py --run
```

It needs the 3X to be recording for the video part. Not yet run on the 3X. But on 2026-12-24 the 3X lost power twice on the desk, under full load on a
weak supply. Both times WhiskersPilot, its settings, Wi-Fi, SSH and Tailscale came back by themselves. Nothing was being recorded.

One weakness is left, in comma's update swap (`launch_chffrplus.sh`): power lost between its two renames would leave no `/data/openpilot`. The window
is a fraction of a second, only at a start that installs an update.

## Faster GPS start (Navigation, off)

The 3X has no u-blox: there is no `/dev/ttyHS0`, and the receiver is the one in its Quectel EG25-G modem (firmware `EG25GGBR07A08M2G`). Upstream
handed it Qualcomm's assistance data until April 2026, and dropped that together with ModemManager. With the switch on:

* parked on Wi-Fi (not metered), `xtra3gr.bin` (23 kB) is downloaded from `xtrapath1.izatcloud.net`, at most daily. Qualcomm sees your
  internet address.
* right after that, still parked, it is uploaded to the modem and handed over with `AT+QGPSXTRADATA`. The modem keeps it for a week. The first time, the
  assistance has to be switched on, which the modem takes over after a restart.
* when the car starts, nothing is sent and nothing is waited for.

Tried on the 3X's modem on 2026-12-30: it says OK to every kind of file but takes only the third (`xtra3...`). The `xtra2.bin` that Quectel's note names
left the data from June 2025 in it, or none, so until then the switch never made anything faster. Qualcomm's servers answer the same name with
different kinds, so the seventh byte is looked at before a file is used, and the date that the modem gives afterwards decides.

**There is little to gain.** Without it the first position came 1 to 34 s after the start in 23 of 24 recorded drives (128 s in the first), and always before the car
moved, so what is left is a start in a new place or after weeks. The `WhiskersGpsAid` setting says how long the last one took.

It has cost the GPS once. On 2026-12-30 it was switched on in the car, and the drive of 45 minutes that morning had no GPS: no navigation and no
stop signs, limits or bends from the map. The upload took the empty line before the modem's `CONNECT` for no answer and gave up, and the modem took every
later command for a part of the file. It does so until it hears nothing for ten seconds, and AGNOS's own modem service asks it something every five. Now:

* the upload reads the answers right, checks the size that the modem took, and deletes what is left of an earlier one first
* after an upload that fails, the port is held in silence until the modem listens again
* `qcomgpsd` does the same whenever the modem doesn't answer at its start, whoever left it like that, with the switch on or off
* the driver is told: "No GPS" after 45 s of driving without a position, "GPS Lost" after 150 s, "The Map Stopped Working" when its process is gone
  (`whiskers/no_gps.py`, with Road Details from the Map)

`test_upkeep.py` runs this against a modem on a real serial line that answers as this one did. **The mended upload hasn't run on the 3X's modem yet.** The
receiver keeps its last position itself, and its commands have no way to give it one; the time is already set by openpilot when the clock is right.
