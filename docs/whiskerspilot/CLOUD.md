# WhiskersCloud

Your own place for your drives: what comma connect offers for looking at them, on a server of yours, with nothing going to comma. It is reachable
over [Tailscale](https://tailscale.com) only, so only your own devices can open it.

It has been tried with simulated drives, on 2026-12-24 also from the 3X itself. Nothing from a real drive has gone to it yet.

## What it does

- While the car is parked, the 3X sends what is new: newest drive first, each drive's record, report, short log (`qlog`) and small road video
  (`qcamera`). With **What the Cloud Gets** on Full, the full logs (`rlog`) and full-size videos, the cabin camera's too, follow after everything small.
- With **Auto**, the full files only go over a network without a data limit: Wi-Fi at home, or a cable. On cellular the small ones go, and the full
  ones wait until the 3X is home.
- Only over Wi-Fi, unless **Cloud over Cellular** is on. A Wi-Fi network marked as metered counts as cellular, and so does a phone's hotspot: an iPhone's
  is recognized by its addresses, an Android phone's by what it says when the 3X connects. Marking it as unmetered in Settings, Network overrules
  that. Tested with both kinds of answers, not yet with a real phone.
- It stops when the car is started and goes on later where it was. It never deletes or changes anything on the 3X.
- With **Back Up Settings** on (the default), your settings and camera calibration go along. Favorites, places, keys, tokens, SSH access, and the
  choices about comma's servers and driver monitoring don't; favorites and places are in the copies on your computer, see [UPKEEP.md](UPKEEP.md).

The viewer, on a phone or computer: the drives with date, length and a picture; a player with the bookmarks, warnings and hard braking on its timeline;
the drive's track, if the record or report has one (no map behind it: nothing is loaded from anywhere); how far it was and how much of it WhiskersPilot
drove; every setting it was driven with; the drive report; downloads; **Keep** and **Delete**; when the 3X was last heard from, its free space and version; the newest settings backup.

## Settings

Settings, Whiskers, Drives. All of them are on the 3X.

| Setting | Default | |
|---|---|---|
| Your Own Cloud | On | Nothing is sent while this is off, or before `pair` |
| What the Cloud Gets | Auto | Auto: full on an unmetered home network, small on cellular/phone hotspots. Small is about 150 MB an hour of driving. Full is more than 10 GB an hour |
| Cloud over Cellular | On | An hour of driving is about 150 MB with Small. Turn it off on a small data plan |
| Back Up Settings (Setup tab) | On | |

The address and the device's token are set from the computer with `cloud_deploy.py pair`. If Tailscale on the 3X runs without a network interface
(`--tun=userspace-networking`), give its HTTP proxy (`--outbound-http-proxy-listen=localhost:1055`) in the `WhiskersCloudProxy` setting. On Bryan's
3X it has an interface, so this is empty.

## Setting it up

The server needs Linux with systemd, Python 3.8 or later, `ffmpeg` for the videos and pictures, and Tailscale.

On the computer, `~/.config/whiskerspilot/cloud.json` says where it is. This file stays out of the repository:

```
{"ssh": "user@server", "key": "~/.ssh/the-key", "address": "the server's Tailscale address", "port": 8321, "quota_gb": 25, "floor_gb": 10}
```

The user needs `sudo` without a password. Then:

```
python openpilot/tools/whiskers/cloud/cloud_deploy.py deploy          # install or update
python openpilot/tools/whiskers/cloud/cloud_deploy.py pair --enable   # give the 3X the address and its token, and turn it on
python openpilot/tools/whiskers/cloud/cloud_deploy.py link            # the address to open on a phone or computer
python openpilot/tools/whiskers/cloud/cloud_deploy.py status
python openpilot/tools/whiskers/cloud/cloud_deploy.py rollback        # the version before
python openpilot/tools/whiskers/cloud/cloud_deploy.py remove          # --data also deletes what it stored
```

`deploy` makes a user `whiskerscloud`, the program in `/opt/whiskers-cloud`, what it stores in `/var/lib/whiskers-cloud` and the service
`whiskers-cloud`. It changes nothing else: no packages, no firewall, no restart of the machine. If the new version doesn't answer, the one before
comes back.

Open the `link` once on each device. It sets a cookie, good for a year. A browser that asks for a password instead takes the viewer's token, with
any name.

## Settings backups

```
python openpilot/tools/whiskers/cloud/cloud_deploy.py settings                    # the backups, newest first
python openpilot/tools/whiskers/cloud/cloud_deploy.py settings restore            # put the newest back on the 3X
python openpilot/tools/whiskers/cloud/cloud_deploy.py settings restore --back 3   # an older one
```

The last 20 versions are kept; the same settings again don't count as a new one. A restore only works while the car is off. It asks before it
restores the calibration: that describes how the 3X hung when the backup was made. If the mount has moved, answer no and let it calibrate.

## Room

- At most 25 GB (`quota_gb`), and at least 10 GB of the server's disk stays free (`floor_gb`).
- Room is made by the oldest drives that aren't kept: first their full logs and videos, then whole drives. A drive never pushes out a newer one, and
  nothing is deleted if that wouldn't be enough either.
- Keep in the viewer, or a drive that is kept on the 3X, is never deleted by itself.
- What was deleted or pruned on the server isn't sent again.

## Who can get in

- The server listens on its Tailscale address only, and refuses to start on any other. systemd also lets only Tailscale's addresses connect.
- Every request needs a token. The device's token can upload and nothing else; the viewer's can look, keep and delete. Both are made on the server,
  in `/var/lib/whiskers-cloud/tokens.json`, readable only by the service. For new ones: delete that file, restart the service, `pair` and `link` again.
- The connection is plain HTTP inside Tailscale's encryption. The 3X sends to Tailscale addresses only.
- What is stored isn't encrypted on the server's disk: whoever has the server has the drives, with where you were and, with Full, the cabin video
  and sound.
- The pages load nothing from elsewhere. A drive report can't run anything.
- It gives way to whatever else the server does: low priority, half of one processor at most, 512 MB of memory at most. It uses about 20 MB.

## Tailscale on the 3X

The 3X has to be on your Tailscale network. On Bryan's it was installed by hand in `/data/tailscale`. The launcher
starts it again after a restart (`openpilot/whiskers/start_tailscale.sh`); on a device without one that does nothing. In the Tailscale admin console, turning off key expiry
for the 3X and the server avoids having to sign in again after some months.

## How it was checked

`test_cloud_server.py`: tokens and roles, names and paths, size limits, pieces, broken connections, restarts, wrong hashes, the quota, the floor,
pruning, settings, videos. It also passed on the server's own Python 3.8. `test_cloud.py`: `cloud.py` against that server, with the car starting
mid-upload, no connection, each reason not to send, the settings backup and restore. The viewer was looked at at phone and desktop size. On the
deployed server, `cloud.py` sent two simulated drives from the PC, with stand-ins for openpilot's compiled parts: it was stopped mid-upload, went on,
and listing, playback, download and backup worked. It answers 401 without a token, and not at all on the server's public address.

On the 3X on 2026-12-24: `pair --enable` set it up, `cloudd` started by itself and within 45 seconds a simulated drive of 2.3 minutes and the settings
backup were on the server, every file with the same hash as on the 3X. It used 1% of a core and 42 MB. The drive was deleted again on both. The switch
has been on since then, over cellular too: the 3X's first real drives go there by themselves once it is parked.

Still to check: a real drive, its effect on temperature and power over a long upload, and `settings restore`.

## Later

Speaking comma connect's own interface, so that comma's [web app](https://github.com/commaai/connect) could be used with this server, is not done.
