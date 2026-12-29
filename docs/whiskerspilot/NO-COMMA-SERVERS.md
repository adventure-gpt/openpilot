# No comma servers

WhiskersPilot runs without driver monitoring, and comma's rule for forks that do is that it will "get you and your users banned from comma.ai
servers" ([SAFETY.md](../SAFETY.md)). So by default it has nothing to do with those servers: it doesn't register the device, sign in, connect, upload or
download through them.

**This page describes that default.** Settings, Whiskers, Research, **comma's Servers** changes it, for research drives with driver monitoring on. It is off,
and asks before it is turned on. Turning it on is one touch to comma connect: driver monitoring and the first three uses below go on, and
[WhiskersCloud](CLOUD.md) goes off, so drives go to one place. Turning it off is the way back: every use and driver monitoring off, WhiskersCloud on. Each use has a
switch of its own below it, and with none of them the main switch is for nothing:

| Switch | What it is for | Param |
|---|---|---|
| Upload Drives to comma | Drives made from then on, and the system logs. comma connect shows them | `WhiskersCommaDrives` |
| Remote Access through comma | A lasting connection: online or not, live video, pictures, SSH with comma prime | `WhiskersCommaRemote` |
| comma Account and Prime | Pairing, prime, notifications and the Firehose page on the 3X | `WhiskersCommaAccount` |
| GPS Help from comma | Satellite positions for a faster first GPS fix. Only on older devices with a u-blox chip, so it isn't shown on Bryan's 3X | `WhiskersCommaGps` |

Any of them registers the device with comma: that alone tells comma that it runs WhiskersPilot. They start with the next start of WhiskersPilot and
end at once when turned off, or when driver monitoring is. What happens then is in [RESEARCH-LOGGING.md](RESEARCH-LOGGING.md#commas-servers). The research mode
The Comma Connect research mode turns on all of it. No other setting, update or environment variable turns on any. The one download without an ID, comma's operating system, has its own switch, see
[below](#the-operating-system).

Checked off-car only. Step 11 of [DAY-ZERO.md](DAY-ZERO.md) checks it on the device.

## Can this get the device banned?

**Not by anything WhiskersPilot sends, as long as comma's Servers is off, because then it sends comma nothing.** To ban this device, comma would have to
know that it runs this software, and only turning the setting on tells it. A ban also only concerns comma's own services: comma connect, uploads, prime. This build uses
none of them, so it would drive, navigate and update the same on a banned device.

What is outside this build, and what to do about it:

| | What comma sees | What to do |
|---|---|---|
| Stock openpilot, before or after | Everything stock openpilot sends, with the device's ID | Nothing. It runs with driver monitoring on. It can't pass on WhiskersPilot's drives, see below. |
| The setup screen after Uninstall or a factory reset | It checks for internet by opening `openpilot.comma.ai`, without an ID | Nothing |
| comma's installer service, `installer.comma.ai` | **The device's serial number, together with the name of the software** | Install from the GitHub address in DAY-ZERO.md instead. Then the serial number goes to GitHub. |
| A new operating system version | A plain download from comma's file server, without an ID | See "The operating system" below. Letting stock openpilot update first avoids it. |
| comma prime's LTE, over the Webbing eSIM the 3X comes with | It only carries the data, as any carrier does. WhiskersPilot sends nothing to comma over it: what goes to WhiskersCloud is inside Tailscale's encryption. But the plan is comma's, so comma may see that it is used, and how much | Nothing, if that is all right with you. Otherwise Wi-Fi, a phone hotspot, or an eSIM of your own: [ESIM.md](ESIM.md) |
| The fork on GitHub | It is public, and nothing in it names the device | Don't post the device's ID or serial number next to it, for example on comma's Discord |

This can't be an absolute guarantee: whom comma bans is comma's decision, and it could learn about the device in another way than from the
device. What is certain is this build's part: no contact.

## What is off

| Upstream does this | Here |
|---|---|
| Registers the device on the first start, with its serial number, its modem's number and a key | Never. An ID it already has stays on the device and is used for nothing but its own logs. |
| Stays connected to comma for remote access (`athenad`): snapshots, SSH from anywhere, live video, forwarding of system logs | Never starts. One left running by other software is stopped. |
| Uploads drives, crash logs and start logs (`uploader`) | Never starts |
| Asks for the subscription, the paired account and notifications every few seconds while the screen is on | Never starts; the pairing and prime screens are gone |
| Firehose | Gone |
| Directions and map from comma's servers | Gone, see [NAVIGATION.md](NAVIGATION.md) |
| Fetches satellite positions for a faster first GPS fix through comma | Only from u-blox, and only with an own `AssistNowToken` |
| Won't drive if registration failed | Drives |

Behind that is a second lock: every Python process of WhiskersPilot refuses to look up the name of a comma server. It is there for mistakes, such
as something new in an update from upstream. The tests also fail when an update brings a file that uses the network and isn't on the
reviewed list.

**Drives stay on the device**, until its storage is nearly full and the oldest are deleted, drives kept for research last. Watch them on the 3X, and let the desktop keep a copy: [DRIVES.md](DRIVES.md). `pull_drives.py` copies the logs for analysis. Each recorded file gets
stock openpilot's own "already uploaded" mark within half a minute. If stock openpilot is installed later without erasing the device, it
leaves them alone.

## What you lose

- comma connect: the map of your drives and storage in the cloud. Watching them works without it, see [DRIVES.md](DRIVES.md).
- comma prime: remote snapshots, remote SSH and live video, and comma's SIM service as something this software knows about.
- comma's own map and directions. **The map, and with it route following, needs an offline map file.** Directions don't.
- Notifications from comma, and comma's support, which asks for uploaded drives.
- A minute or so on the first GPS fix after the device has been off for long.
- Drives no longer help comma train its models.

Unchanged: driving, search, directions from Mapbox or OpenStreetMap, the phone page, updates from GitHub, SSH at home, all settings.

## What still goes over the internet, and to whom

| | When |
|---|---|
| GitHub | Checking for and downloading updates; your public SSH key when you enter your user name |
| Hugging Face | The driving model files, as part of an installation or update. It is where comma publishes them; no account. |
| Mapbox, or OpenStreetMap's Valhalla, Photon and Nominatim | Searches and routes: your position and destination |
| Mapbox, with your own token | Live traffic every 4 minutes of a trip: your position and destination. Map tiles where the offline map ends: which part of the map |
| Time servers | Setting the clock (operating system) |
| Your SIM's carrier | Adding, switching or deleting an eSIM, only when you do that in Settings, Network, eSIM |

## The operating system

The 3X runs comma's operating system, AGNOS, and only comma's file server (`commadist.azureedge.net`) has it. The download carries no
ID and no account, but it is comma's server, so this build doesn't use it by itself:

- **Updates.** One that needs an AGNOS that isn't listed as tested on a 3X (`TESTED_AGNOS` in `openpilot/whiskers/policy.py`, today 20.8) is not
  offered at all, whatever the settings say. One that needs another, listed version waits, and the home screen says so. Settings, Whiskers, Setup,
  **Operating System Downloads** allows
  it. Off by default.
- **Installation.** This version needs AGNOS 20.8. If the device has another one, the screen says "Update Required" and waits for your tap
  on Install. Without it WhiskersPilot can't start. If stock openpilot is up to date before you install, the device already has 20.8.

## How it is checked

`openpilot/whiskers/tests/test_comma_servers.py`. Most tests have a control that turns upstream's behavior back on and shows that the same check
then finds it.

- The whole manager, with its real processes, runs in a sealed network that records every name anything looks up. The device in it is
  registered, has prime and a file to upload. Upstream's behavior: `api.commadotai.com`. This build: nothing, and nothing even ran into the
  second lock.
- Whole simulated drives, with a route and with all driving processes, while `comma_check.py` (below) listened to the computer: they contacted
  nobody at all.
- Registration, sign-in, uploader, remote access, GPS assistance, screens, and starting to drive without registration.
- The second lock, for each way Python can open a connection.
- Marked drives, against stock openpilot's own upload code.
- Updates, with real git repositories: the same AGNOS, another one, and another one after allowing it.

On the device, `comma_check.py` lists every server that anything on it contacts, WhiskersPilot or not:

```
cd /data/openpilot && sudo python3 openpilot/tools/whiskers/comma_check.py --minutes 10
```

It ends with "no contact with comma's servers", or names the ones it saw. With stock openpilot it does find them.

**On the real 3X, 2026-12-23**, at the desk, for ten minutes from just after a restart, with a place search, WhiskersPilot restarted and an update
check: no contact with comma's servers. What it did contact: `ntp.ubuntu.com` (the time), `photon.komoot.io` and `nominatim.openstreetmap.org`
(search), and `github.com` (updates). Not covered yet: directions, which need a position, and a drive.

The rule is in `openpilot/whiskers/policy.py`: `comma_allowed(use)` is true only if comma's Servers and that use were on when WhiskersPilot started and still are, and
driver monitoring is on. There is no way around the last one. Registration and signing in ask `comma_servers_allowed()`: whether any use is.
