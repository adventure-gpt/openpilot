# Working on the 3X from the PC

For development: updating, checking, rolling back and even reinstalling the 3X without touching its screen. One command on the PC does it, over
Wi-Fi and SSH. **None of this is part of a normal installation.** The install address, the installer, the terms screen and the reset screen are
as they were; nothing in WhiskersPilot starts or contains any of what is described here, and a test checks that.

It needs one ordinary installation with SSH turned on (Settings, Developer: SSH, and the GitHub user name `adventure-gpt`). After that the
screen isn't needed again, except in the [cases below](#what-still-needs-a-hand).

## The commands

On Windows in the project folder, with `PYTHONUTF8=1` set, or in WSL in `/root/wp/openpilot`:

```
python openpilot/tools/whiskers/device.py --host <address> status   # the first time; the address is remembered
python openpilot/tools/whiskers/device.py deploy --ref <commit>     # that version from GitHub, always say which
python openpilot/tools/whiskers/device.py deploy --ref my-branch    # another branch, or a commit
python openpilot/tools/whiskers/device.py deploy --clean            # download and build everything from nothing
python openpilot/tools/whiskers/device.py rollback                  # back to the version before; again: forward
python openpilot/tools/whiskers/device.py logs --problems           # the last job, the screen's text, WhiskersPilot's warnings and errors
python openpilot/tools/whiskers/device.py restart                   # WhiskersPilot only
python openpilot/tools/whiskers/device.py reboot                    # the whole device
python openpilot/tools/whiskers/device.py run "df -h /data"         # any command; without one, a shell
python openpilot/tools/whiskers/device.py reset                     # clean reinstall
python openpilot/tools/whiskers/device.py settings save             # or restore, diff, list: see UPKEEP.md
python openpilot/tools/whiskers/device.py provision ...             # a device that is still in setup
```

The usual round: commit, `git push origin whiskerspilot`, `deploy`, `logs --problems`. Every command ends with an error code if it didn't work,
so they can be chained. The device takes what is **on GitHub**; `deploy` says so if there are local commits that aren't.

The address of the 3X is in Settings, Network, Advanced. If the router gives it another one, the tool looks for the device by its name. It uses
the key `.ssh\whiskerspilot_3x` in the Windows user folder. Address and host key are kept in `~/.config/whiskerspilot`, not in git.

**Only in Park.** While the car is driven the 3X refuses SSH and ends what is connected: [DRIVE-GUARD.md](DRIVE-GUARD.md). "Connection refused" or
a connection that drops can mean that somebody set off. `drive_state.py` says so without asking the 3X.

## What a deploy does

1. It copies the installed version to `/data/whiskers_dev/next`, brings that to the new commit, and builds what changed, driving models
   included. **The installed version keeps running meanwhile.** Then it loads every WhiskersPilot process once, to find mistakes that would only
   show while driving.
2. If any of this fails, nothing has changed on the device.
3. It stops WhiskersPilot, puts the new version in place, keeps the old one in `/data/whiskers_dev/previous`, and starts it.
4. The new version is **on trial** until all its processes have run for 30 seconds without a restart. If they don't, the device goes back to
   the old version and its settings **by itself**, also when the connection to the PC is gone, when the new version keeps restarting the device
   (after three starts), or after a power cut in the middle of the swap.

Settings, recordings, maps, Wi-Fi and SSH stay as they are. With the car off it just goes. With the car on (a remote start, say) it
goes only if the car **stands in Park with nothing engaged**: gear, speed and openpilot's state are read from the installed version's messages
for 2 seconds, at the start and again right before WhiskersPilot is stopped, and no messages counts as no. During the build it keeps looking, and
ends the build if the car leaves Park. `rollback` and `restart` follow the same rule. It refuses while the car is driving.

It also refuses a version that needs
another version of the operating system (AGNOS), because that download exists only on comma's server and is the operator's decision:
[NO-COMMA-SERVERS.md](NO-COMMA-SERVERS.md).

**Automatic updates.** After `deploy` of a branch, the 3X keeps following that branch as usual. After a rollback, or after deploying a single
commit, they are held (the `DisableUpdates` setting), or the updater would bring back the version that was just left. The next `deploy` of a
branch releases them. `status` shows which it is.

How long it takes on the 3X: about 70 seconds for a small change, half of it the trial. 7 minutes with `--clean` or `provision`, 8.5 for a `reset`. WhiskersPilot is
gone for a few seconds, or half a minute with a reboot. Right after a cold start a deploy first waits for the network to set the clock.

## A drive on the desk

`desk_drive.py` runs the 3X's own cameras, video encoder, driving model, map and driving screen together, with a made-up car, and prints how long
each frame took and what was late. It doesn't need the car and doesn't touch the settings or the panda. It has to be the only thing running:

```
sudo systemctl stop comma
cd /data/openpilot && PYTHONPATH=$PWD /usr/local/venv/bin/python openpilot/tools/whiskers/desk_drive.py --seconds 45
sudo systemctl start comma
```

`--stock` is the stock model, `--plain` the screen without the extras, `--light` only cameras and screen, `--pictures DIR` saves the screen; the cabin
camera's view of your room may be in those. On a 5 volt desk supply the full load is close to too much: on 2026-12-24 the 3X lost power twice. It now
stops by itself when the supply sags. What it measured: [the models](ROUTE-MODELS.md#on-the-3x) and [the screen](PORTS-SCREEN.md#the-screens-time-on-the-3x).

`python` over SSH isn't the 3X's own Python: always use `/usr/local/venv/bin/python`.

## Rollback

| | |
|---|---|
| A new version doesn't start | Nothing to do, it goes back by itself. `logs` shows why, and the bad version is in `/data/whiskers_dev/failed`. |
| It starts, but you don't like it | `rollback`. With `--settings` also the settings from before the last change. |
| Further back than one version | `deploy --ref <commit>` |
| To stop using all this | On the device: `rm -rf /data/whiskers_dev`. The extra line in `/data/continue.sh` then does nothing. |

By hand, over SSH, if even the tool is broken:

```
sudo systemctl stop comma
mv /data/openpilot /data/openpilot.bad && mv /data/whiskers_dev/previous /data/openpilot
rm -f /data/whiskers_dev/trial /data/openpilot/.overlay_init   # the second one: or a waiting update could take its place
sudo reboot    # not only a restart: a version from before networkd needs NetworkManager back
```

SSH belongs to the operating system, not to WhiskersPilot. It works while WhiskersPilot is stopped, broken or being replaced.

**Wi-Fi does not.** Since the upstream merge of 2026-12-23, WhiskersPilot's `networkd` handles Wi-Fi and Ethernet, and NetworkManager is off until the
next boot. So the trial also watches the network: if the 3X was on Wi-Fi before a deploy and isn't 90 seconds after the new version runs, it goes back
and restarts the device, which brings NetworkManager back. Going back to a version without `networkd` restarts the device for the same reason. The way
back is tested with stand-ins only. The way there worked on the 3X on 2026-12-24: the Wi-Fi stayed connected, with the same address.

## Clean reinstall

`reset` gives the result of a factory reset and a new installation, without the reset screen, the setup or the terms:

1. The current version, still running, downloads and builds everything from nothing. A failure here changes nothing.
2. Then everything on the device's storage is erased, except the list below, and the device restarts into the new installation, on trial like
   any other. If it doesn't run, the old version comes back with all of its settings.

| Kept | Why |
|---|---|
| Wi-Fi networks, and the device's SSH identity | Or it would be out of reach |
| SSH on, your key, the GitHub user name, ADB as it was | The same |
| That you accepted the terms, if you did | You already have. If you hadn't, it asks. |
| Recorded drives and offline maps | They can't be downloaded again. `--erase-media` erases them too. |
| The previous version and its settings | For the rollback |
| Ignore the Radar's Object Reports, if it is on, also after a reset | The reports stay on in the radar. `deploy` and `rollback` refuse a version that can't ignore them |

`--keep-settings` keeps the settings as well. The Mapbox token is a setting: without that option it has to be entered again on the phone page.

It erases files; it doesn't format the storage, as the reset screen does. The difference matters only if the storage itself is damaged.

## A device that was erased completely

After the real reset screen, a flash.comma.ai restore, or on another 3X, there is no Wi-Fi and no key, and nothing of ours on the device that could
help. comma's operating system then starts its setup, and only waits for the installer that somebody enters. **Doing that without any touch would
take a changed operating system image.** We don't make one: it would have to be flashed, kept up to date and trusted, for something that `reset`
makes unnecessary.

What is left by hand is only joining Wi-Fi:

1. On the 3X: Continue at the low voltage warning, if it shows one (it does on a desk). Tap the arrow at Getting Started, choose
   **openpilot**, Continue, then tap your network and type its password. **Stop there**: don't press Continue again, that would install stock
   openpilot.
2. On the PC, with the address that your router shows for it:

   ```
   python openpilot/tools/whiskers/device.py --host <address> provision --accept-terms
   ```

Every device in setup accepts comma's public key from the local network. `provision` uses that once to put your own key on it, and from then on
only yours works. (Tested on the 3X in an imitated setup state, not after a real reset.) It then installs, with the custom address, the warning, SSH, the GitHub user name and the terms done. `--accept-terms` says that
you have read openpilot's terms and accept them; without it the device asks.

## What still needs a hand

| When | What |
|---|---|
| First ever installation | The normal setup, once, and SSH in the settings. Or Wi-Fi by hand and `provision`. |
| After the real reset screen or flash.comma.ai | Joining Wi-Fi. The reset screen itself asks twice, and that stays: it is comma's, in the operating system. |
| New Wi-Fi network or password | Joining it, in Settings, Network |
| The operating system needs an update | Settings, Whiskers, Setup, Operating System Downloads |
| No power, or no Wi-Fi in reach | Power and Wi-Fi |
| A new version that runs steadily but is wrong | You notice, then `rollback`. The trial can't judge how it drives. |
