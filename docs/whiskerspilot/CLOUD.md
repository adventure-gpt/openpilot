# WhiskersCloud

Your own place for your drives: what comma connect offers for looking at them, on a server of yours, with nothing going to comma. The 3X
sends to it over [Tailscale](https://tailscale.com). You open it in any browser, anywhere, after signing in with a password or a passkey.

Real drives have gone to it since 2026-12-25. What the big pass of 2026-12-28 measured with them is in [CLOUD-AAA-REPORT.md](CLOUD-AAA-REPORT.md).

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

The viewer, on a phone or computer, has these pages:

- **Drives**: each with a picture, its length, how far it went, how much of it WhiskersPilot drove and what happened. Search by day, event, name or note
  ("tuesday", "hard braking"), show only kept ones or those with marks or a report, and choose the order. Short recordings from standing around are folded away, and
  a drive that is still arriving says how much of it is there.
- A drive: the player, see below; its track with a dot that moves along; a name and a note, if you give it one; every setting it was driven with; the
  drive report; which cameras are there, and in what form; downloads; **Keep** and **Delete**.
- **Archive**: the drives on your PC's own disk, in full, while the PC is on: [ARCHIVE.md](ARCHIVE.md). The tab is there once that is set up.
- **Share**: links to a part of a drive for people without an account, and your own video formats: [SHARE.md](SHARE.md).
- **Status**: when the 3X was last heard from, what it has yet to send, its free space and version; whether the PC has all kept drives; how far the compressed
  copies are; what takes the room here; what happened lately; recently deleted drives, with **Restore**; the settings backups; and anything that is wrong.
- **Account**: only from the internet, see below.

## The player

- **One video from the beginning to the end.** The recordings are cut into minutes, the player isn't. It loads up to a minute ahead, so a hole in the connection
  shorter than that isn't noticed, and it goes on by itself after a longer one.
- **All cameras at once**: road, wide and cabin on the same moment. One camera; one large with the others small in it (press a small one to make it the large
  one); side by side; or a grid. The buttons below the video turn cameras on and off. What a camera doesn't have is said in its place.
- **Quality**: *Auto* takes the sharper picture when the connection carries it and the picture is large enough to show it. *Data saver*, *HD* and
  *Original* stay on that. Original is HEVC and needs a browser that plays it, such as Safari.

  | | Size | An hour of one camera |
  |---|---|---|
  | Data saver | 526 or 640 wide | 0.16 GB road, 0.12 to 0.25 GB the others |
  | HD | 1280 wide | 0.4 to 1 GB |
  | Original | 1928 wide | 4.5 GB |

  **Your formats** follow below these: several cameras in one video, other shapes and sizes, see [SHARE.md](SHARE.md). They are put together while you watch.

- On the timeline: marks, where WhiskersPilot drove, and a small picture under the mouse or finger. Touching a mark starts three seconds before it.
- **Save video** makes an MP4 of the whole drive or of the time around this moment, from any camera.

## Kept drives, on your PC

**Keep** protects a drive from the clean-up here, and brings it to your Windows PC with everything the 3X sent: the original videos, the logs, and
one `drive.mp4` to open. Once, on the PC:

```
python openpilot/tools/whiskers/keep_sync.py install     # a Windows task, every 15 minutes, without a window
python openpilot/tools/whiskers/keep_sync.py list        # what is kept, and how much of it is on the PC
python openpilot/tools/whiskers/keep_sync.py uninstall   # the drives stay
```

- They go to `Videos\WhiskersCloud`, a folder per drive. That is not the dashcam copy's folder, which deletes its oldest.
- Each file is checked against the hash the 3X made. Only then does the viewer say **On your PC**.
- It never deletes there, also if you take Keep back or delete the drive here. At 25 GB of free space it stops with the original videos, at 5 GB with everything, and the
  Status page says so. `"kept_folders": ["D:\\Kept", …]` in `cloud.json` names other places: a new drive goes to the first disk with room.
- It goes slowly, and waits while something fills the screen, such as a game. Programs that it should wait for besides: `"quiet_while": ["game.exe"]` in
  `cloud.json`. It also takes the nightly copies of the server's account, names, links and settings, also while a game runs.
- Its key can read kept drives and nothing else.

Keep on the 3X and in the viewer are the same: whichever you pressed last counts. The 3X's side of that needs the version from 2026-12-28 or later on it;
before, Keep on the 3X only arrives with a drive that is still being sent, and Keep in the viewer doesn't show on the 3X.

## On a computer

From 1100 pixels on the pages use the window: four drives next to each other at 1440 pixels, five at 1920 and six at 2560, or a **list** with one drive per line,
which it remembers. Search and filters stay on top while scrolling. The video is as large as the height of the window allows, with its controls in view and
the marks beside it. The mouse on the timeline shows the time and the mark that is there. Chrome and Edge can install it from the address bar.

| Where | Keys |
|---|---|
| Drives | `/` search, arrows from drive to drive, `Enter` opens |
| One drive | `Space` or `K` play, `←` `→` 5 seconds, `J` `L` 10 seconds, `P` `N` previous and next mark, `Shift+P` `Shift+N` previous and next drive, `,` `.` one picture back or on, `1` `2` `3` a camera, `V` layout, `F` full screen, `M` sound, `S` keep |
| Everywhere | `?` shows them |

## On the iPhone's Home Screen

In Safari, tap Share, then **Add to Home Screen**. It opens in its own window, without Safari around it, and asks you to sign in once: iOS keeps its sign-in apart from
Safari's. The same passkey works in both. An icon that was added earlier goes on working and gets the new pages by itself; only its picture and name stay the old ones
until it is removed and added again. That signs out nothing but the app, and the passkey stays. Since 2026-12-29 the picture is the cat looking out of a neon cloud, and
it is also what the phone shows while the app starts. The Agents page keeps the cat with the prompt, so the two can be told apart.

The icons (`icon-cloud-*.png`), the launch pictures (`splash-*.png`) and the small cat at the top of the page (`emblem.webp`) are drawn by
`brand_assets.py <folder with the originals> --web`. Browsers keep a picture for a day: a changed one needs a new name, or a phone may still add the old one.
`badge.webp` and `launch-*.png` next to them belong to the Agents page.

After an update the pages that the phone has kept come once more. A quiet line, "New version", then offers to load the new ones; an app that was left open notices it when it
is opened again. The line isn't shown next to a video, in the editor or while a format is made, and nothing reloads by itself. The version that brings this line can't announce
itself yet: open WhiskersCloud, leave it open for a minute, close it completely and open it again. The browser alone may take that long to look for a new version; from this one on
the page looks for itself.

Without a connection, or with a bad one:

- It opens anyway, with the list and the drives you have looked at, and says how old they are. Videos need a connection.
- Keep and Delete wait in line, also if the app is closed, and are sent when there is a connection. Until then a waiting Delete can be undone. If the server refuses
  one, it says so and offers to try again.
- What is typed on the sign-in and account pages stays there.

These copies are on the phone only. Signing out deletes them, and so does the next contact with the server after the phone was signed out from elsewhere. They are only
kept over HTTPS, so not at the Tailscale address.

## Signing in

The operator's address is `public_host` in `cloud_deploy.py`'s settings file and not in this public repository. It works from any network, with or without Tailscale on the phone or computer. There is one account.

1. Sign in with the email and password.
2. **Account**, at the bottom on a phone and at the top right elsewhere, **Add a passkey**, and confirm with your face, fingerprint or PIN. Do this on each device you use; a passkey that your
   phone or password manager syncs works on all of its devices.
3. From then on, **Sign in with a passkey**. The password goes on working.

Under **Account** you can also rename and remove passkeys, change the password, and sign out here or everywhere. Changing passkeys needs a sign-in from the
last ten minutes, and asks for one otherwise. Removing a passkey signs out where it was used. A sign-in lasts 30 days, or 7 without a visit.

**Lost the password or a device?** A passkey still gets you in, and the password still does without a passkey. If neither works, from the computer that has the
server's SSH key:

```
python openpilot/tools/whiskers/cloud/cloud_deploy.py account                   # asks for the email and a new password; signs everyone out
python openpilot/tools/whiskers/cloud/cloud_deploy.py account show              # the name, and the names of the passkeys
python openpilot/tools/whiskers/cloud/cloud_deploy.py account sign-out          # everywhere
python openpilot/tools/whiskers/cloud/cloud_deploy.py account remove-passkeys   # all of them, and signs out everywhere
```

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
{"ssh": "user@server", "key": "~/.ssh/the-key", "address": "the server's Tailscale address", "port": 8321, "quota_gb": 25, "floor_gb": 10,
 "public_host": "server.tailnet-name.ts.net"}
```

`public_host` is the server's full name in Tailscale. Leave it out if the internet has no business there. Passkeys need the package `python3-cryptography` on the
server; without it there is only the password.

The user needs `sudo` without a password. Then:

```
python openpilot/tools/whiskers/cloud/cloud_deploy.py deploy          # install or update
python openpilot/tools/whiskers/cloud/cloud_deploy.py pair --enable   # give the 3X the address and its token, and turn it on
python openpilot/tools/whiskers/cloud/cloud_deploy.py link            # the address to open on a phone or computer
python openpilot/tools/whiskers/cloud/cloud_deploy.py status
python openpilot/tools/whiskers/cloud/cloud_deploy.py rollback        # the version before. deploy itself refuses to go back, without --anyway
python openpilot/tools/whiskers/cloud/cloud_deploy.py remove          # --data also deletes what it stored
```

`deploy` makes a user `whiskerscloud`, the program in `/opt/whiskers-cloud`, what it stores in `/var/lib/whiskers-cloud` and the service
`whiskers-cloud`. It changes nothing else: no packages, no firewall, no restart of the machine. If the new version doesn't answer, the one before
comes back.

To reach it from the internet, set the account and then open the door. The account comes first, and `public on` insists on it:

```
python openpilot/tools/whiskers/cloud/cloud_deploy.py account
python openpilot/tools/whiskers/cloud/cloud_deploy.py public on       # `public off` closes it at once; the 3X's uploads don't notice
```

This uses [Tailscale Funnel](https://tailscale.com/kb/1223/funnel), which is free and needs no domain, open port or certificate of your own. If the tailnet
doesn't allow it yet, Tailscale prints a link to click. The name can take ten minutes to be known everywhere. It stays on after a restart. Keep the
server's name in Tailscale: passkeys belong to that name and are of no use under another.

`rollback` puts back the program together with its service file. To a version from before the sign-in existed, run `public off` first: that version
doesn't answer there. The account and passkeys stay in `/var/lib/whiskers-cloud` and work again after the next `deploy`.

The `link` is the way in without an account, over Tailscale only. Open it once on each device. It sets a cookie, good for a year. A browser that asks for a password instead takes the viewer's token, with
any name.

## Settings backups

```
python openpilot/tools/whiskers/cloud/cloud_deploy.py settings                    # the backups, newest first
python openpilot/tools/whiskers/cloud/cloud_deploy.py settings restore            # put the newest back on the 3X
python openpilot/tools/whiskers/cloud/cloud_deploy.py settings restore --back 3   # an older one
```

The last 20 versions are kept; the same settings again don't count as a new one. A restore only works while the car is off. It asks before it
restores the calibration: that describes how the 3X hung when the backup was made. If the mount has moved, answer no and let it calibrate.

## If the server is lost

```
python openpilot/tools/whiskers/cloud/cloud_deploy.py restore-state                 # the newest backup on this PC
python openpilot/tools/whiskers/cloud/cloud_deploy.py restore-state --from FILE     # another one
```

After `deploy` to a new server. It brings back the account with its password and passkeys, the formats, the settings backups, the links, and the names, notes and marks of the
drives. What is there already stays, unless `--over` is given; then the old state is saved first. The videos aren't in the backup. The 3X sends what it still has once more, and
the drives get their names back by themselves. Links into the cloud wait until their drive is back, and then need **Make it again** on the Share page; links into the archive work as
soon as the PC is connected. It says what else to do: pair the 3X, `archive on`, `public on`, and `keep_sync.py install`.

## Room

At most 25 GB (`quota_gb`), and at least 10 GB of the server's disk stays free (`floor_gb`). Full takes 14 GB an hour, so it is looked at every hour, and
whenever something arrives. What isn't kept goes in this order, each the oldest first, and only as much as is needed:

1. What can be made again (pictures, indexes), then recently deleted drives. These also go by themselves after 7 days.
2. Original videos that have their HD copy, of every drive, also newer ones, and the road's last. The drive still plays, in HD.
3. Original videos of **kept** drives, only if they have their HD copy **and** the PC has said it has them, with the same hash.
4. Original videos without a copy: only for the small files of new drives, or if the copies haven't been made for an hour. Otherwise the 3X waits with the next ones.
5. Full logs beyond a quarter of the room, then HD copies, the road's last, then the other full logs. The small video and what is known about the drive stay.
6. Whole drives, those that only stood around first, and only for small files.

- A kept drive that isn't on the PC never loses anything. If only those are left, new uploads are refused and stay on the 3X, and the Status page says so.
- If something else fills the server's disk, only steps 1 and 2 are taken for it.
- An original video never costs a whole drive, or anything else that can be watched of a newer one. 3 GB are held back for small files, and they may also go a little over the
  limit, so that full-size video can't be in the way of a new drive.
- Original videos of kept drives that the PC doesn't have yet get half of the room at most. Beyond that the 3X waits with them, and everything else still arrives.
- A file that gave way isn't sent again; the rest of its drive still is.
- The name and note of a drive that had to go stay, for the archive's copy of it.
- What was deleted or pruned on the server isn't sent again. **Delete** can be undone on the Status page for 7 days.

The compressed copies are made by a service of its own, `whiskers-cloud-encode`, with the lowest priority: it uses two of the four processors at most and
waits when others need the machine. A minute of one camera takes one of them about two minutes. An original counts as copied only if the copy has every picture of it.

## Who can get in

There are two doors, and neither opens with the other's key.

**From the internet** (`public_host`, port 443, HTTPS only):

- Tailscale takes the connection and hands it to `127.0.0.1:8322` on the server. No port of the server itself is open.
- Without signing in there is the sign-in page with its artwork, and what you made a link to, for whoever has that link ([SHARE.md](SHARE.md)). Nothing else. Tokens aren't accepted, and there is no upload.
- The password is stored as a salted scrypt hash. Five wrong ones from one place, and it waits a minute, then two, up to an hour. After 50 wrong ones an hour
  from everywhere, passwords wait for everyone; passkeys go on working, so nobody can lock you out by guessing.
- Passkeys (WebAuthn) have to recognize you, not only be touched. The server has only their public keys. Each challenge counts once, for five minutes.
- The cookie is `__Host-`, Secure, HttpOnly and SameSite=Strict, and the server stores only its hash. Every change also needs the right Origin and a
  token of that session, so that another website can't do anything in your name.
- Sign-ins and failed ones are in the log, with the address they came from: `journalctl -u whiskers-cloud`. Passwords, cookies and tokens never are.
- Tailscale's certificate puts the server's name into the public certificate logs, as every HTTPS certificate does. Expect strangers to find the sign-in page.

**Over Tailscale** (port 8321):

- The server listens on its Tailscale address, and refuses to start on any other. systemd also lets only Tailscale's addresses and the server itself connect.
- Every request needs a token. The device's token can upload and nothing else; the viewer's can look, keep and delete; the PC's can read kept drives. All are made on the server,
  in `/var/lib/whiskers-cloud/tokens.json`, readable only by the service. For new ones: delete that file, restart the service, `pair` and `link` again.
- The connection is plain HTTP inside Tailscale's encryption. The 3X sends to Tailscale addresses only.
- What is stored isn't encrypted on the server's disk: whoever has the server has the drives, with where you were and, with Full, the cabin video
  and sound.
- The pages load nothing from elsewhere. A drive report can't run anything.
- It gives way to whatever else the server does: low priority, one processor at most, 512 MB of memory at most. The compressed copies are a service of their own, without any network.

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

The sign-in: `test_cloud_login.py` tries every way around it that we could think of, wrong and stale passkeys, and W3C's own WebAuthn test vectors, also on
the server's Python 3.8. On 2026-12-24 a real Chrome, at phone size and with a virtual authenticator, used the public address through Tailscale's public
entrance: wrong password, password, list, picture, video, download, adding, using, renaming and removing a passkey. No real phone's passkey has been tried
yet. `rollback` and `deploy` were run on the live server too.

The video: `test_cloud_media.py` takes the pieces apart again and compares every picture; `test_cloud_cut.py` and `test_cloud_share.py` do that with formats and links, see [SHARE.md](SHARE.md); `test_cloud_retention.py` goes through the order above, Keep, the
PC's side with broken connections and damaged files, and Restore. `cloud_safari.py` plays a made-up drive in Apple's own player on GitHub's Macs
(`gh workflow run cloud-safari.yml`, which also runs `cloud_shots.py`, below).

The interface: `cloud_shots.py` goes through all of it in Chrome, about 90 pictures, which were looked at: phones of 320 and 390 pixels, an iPhone's Home Screen
(393 x 852 and 375 x 667, with the clock and the home bar) while the connection comes and goes, and windows of 1440, 1920 and 2560 pixels with mouse and
keyboard. It found that pressing Sign in before the page was complete left it dead until it was opened again; that is fixed, and tried each time. Chrome plays
the iPhone, so Face ID in the app, the launch picture, saving files and full screen are still to be seen on a real one.

Both networks, on the 3X on 2026-12-24, with simulated drives and everything on its default (Auto, cellular on):

- Home Wi-Fi: it chose Full. Two minutes, 12 files and 55 MB, were there in 20 seconds, with the same hashes.
- Only LTE, with Wi-Fi disconnected: it chose Small. The server was made unreachable in the middle of a video, and another drive was added. It said "can't
  reach the server", tried again after a minute, sent the new drive first and finished the video from where it had stopped. LTE manages roughly 70 kB/s
  here, so an hour of driving with Small takes about 35 minutes. Back on Wi-Fi, the full files followed by themselves.
- Nothing it sent anywhere went to comma, on either: every connection and name was written down, and they were Tailscale's, the server's and DNS.

Still to check: the effect of a long upload on the 3X's temperature and power, and `settings restore`.

## Later

Speaking comma connect's own interface, so that comma's [web app](https://github.com/commaai/connect) could be used with this server, is not done.
