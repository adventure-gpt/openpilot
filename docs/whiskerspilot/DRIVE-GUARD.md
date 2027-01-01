# No access while driving (drive guard)

Out of Park, the 3X takes nothing from outside and runs nothing that came from outside. In Park, or with the car off, everything works as set.
Setting: Settings, Whiskers, Setup, **No Access While Driving** (`WhiskersDriveGuard`, on by default). It needs no network and no cloud.

Built 2027-01-01. Tested off the car only: never run on the 3X, never driven.

## What is cut

| | |
|---|---|
| SSH | The service is stopped and can't start again until Park, also if something writes the SSH setting. Logins are refused. |
| Logins that are already open | Every process of every login is killed, also what was started with `nohup` or `setsid`: copies, archive pulls, probes, shells. |
| ADB | Stopped the same way. |
| The development agent's download and build | Ended by the agent itself when the car leaves Park (`device.py deploy` with the engine running). |

**Not cut:** all of openpilot (with the phone page on port 8082, which is part of navigation), Wi-Fi, cellular and Tailscale, and the small notice to
your own cloud. Drive uploads already wait while the car is on, as before.

## How it knows

`researchd`, which reads every `carState` anyway, writes the gear into `/dev/shm/whiskers_gear`. The guard reads that file twice a second. It doesn't
subscribe to any message: a topic has room for 25 readers, `carState` had 21 taken on the 3X, a closed reader doesn't free its place, and the 26th
throws all of them out for a moment.

| Seen | Then |
|---|---|
| A gear other than Park, or the car moving | Closed, within about a second |
| Park and standing | Open after 3 s |
| Car off | Open after 15 s |
| Car on, gear not known, WhiskersPilot running | Stays as it was, closed after 90 s |
| Car on, gear not known, WhiskersPilot not running | Stays as it was, open after 30 s: nothing of it is driving, and it may need mending |
| The setting off, or an installed version without the guard (a rollback) | Open |

## Never locked out of a parked car

1. **Turning the car off always opens it** (after 15 s), whatever else is wrong. So does Park.
2. The guard is a service of its own. systemd runs `restore.sh`, a few lines of shell, whenever it stops, crashes, or stops answering for 30 s,
   and then starts it again.
3. While parked it looks every 10 s that SSH, if switched on, is running, and starts it.
4. Everything it changes is under `/run`. **A restart of the 3X undoes all of it** (holding the power button, or unplugging).
5. If the gear can't be read while parked with the engine running (researchd dead, the car not recognized), it closes after 90 s. Turn the car off.

## Telling you

The guard notes each change in `/data/whiskers_guard/events.json`. The cloud process sends the newest ones to your WhiskersCloud, also while the car
is on; without a network they wait. It needs Your Own Cloud set up and a server from this version or later (`cloud_deploy.py`). On the PC:

```
python openpilot/tools/whiskers/drive_state.py            # the last change
python openpilot/tools/whiskers/drive_state.py --follow   # a line for each change
```

This asks the server, never the 3X. An old "parked" is no promise: a car that just set off without a network still reads "parked". The 3X itself is
the guarantee: it refuses the connection.

## Trying it on the parked 3X

After installing the version, with the car off. It makes the guard believe for 30 s that the car is in Drive.

```
# a second way back, by itself after 3 minutes
sudo systemd-run --unit=dg-failsafe --on-active=180 /bin/bash -c 'systemctl stop whiskers-drive-guard; /bin/bash /run/whiskers-guard/restore.sh'
sudo systemd-run --unit=dg-try /usr/bin/python3 -c 'import json,time
for i in range(300):
  open("/dev/shm/whiskers_gear","w").write(json.dumps({"t":time.monotonic(),"gear":"drive","moving":False}))
  time.sleep(0.1)'
```

The SSH connection drops at once. New ones are refused for about 45 s, then work again. Then:
`journalctl -u whiskers-drive-guard -n 20` shows "closed: gear drive" and "open: car off". Afterwards `sudo systemctl stop dg-failsafe.timer`, or
leave it: it then restarts nothing that isn't already right, but stops the guard until the next start of WhiskersPilot.

## Limits

- Between the engine starting and the first gear, it is as open as before (a few seconds; 90 s at most).
- It ends what came in through SSH or ADB. A job that an SSH user hands to systemd (`sudo systemd-run`) outlives the login. Only the development
  agent does that, and it watches the gear itself.
- Something that reaches the 3X physically (the serial console, opening it) isn't considered.
