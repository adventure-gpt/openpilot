# Your drives

Two ways to the dashcam, both without comma's servers: on the 3X's own screen, and as a copy on the desktop.

## On the 3X

Home, **Your Drives**. The newest drive is first; a tile has the time it started, how long it is, and how much it takes. A tap plays it:

- Tap the picture or the round button to pause and go on. Drag the bar to any place, or jump 10 seconds back and forth.
- **Back** goes to the list, the X to the home screen.
- It is the small recording of the road camera (`qcamera.ts`, 526x330). The full resolution stays on the 3X beside it, and `full` below fetches it.
- Nothing can be deleted or changed here. The 3X itself deletes its oldest drives when it has less than 5 GB or 10% free, as before.
- Only while parked. When the car is switched on, the road is on the screen at once, whatever was playing.
- While a drive plays, the screen stays on for up to 15 minutes after the last touch.
- The 3X's clock runs in UTC. The desktop copy below tells it the computer's time zone, once. Until then the times say UTC. The time of arrival in
  navigation follows the same setting.

**If the video recorder hangs** during a drive, as it did 8 seconds into one on 2026-12-30, it is started again within seconds, up to three times in a drive. The screen
says "Video Recording Stopped" once, and "No Video for the Rest of This Drive" if that didn't help. The driving doesn't depend on it. The minute in which it
happened is shorter than the others, and some seconds are missing before the next one. Not seen on the 3X yet: tested with a simulated encoder.

A minute without a video is left out, and a drive without any says "No video". A drive recorded before the clock was set says "Unknown date".

## On the desktop

With Windows' own Python, from a checkout of this repository:

```
python openpilot/tools/whiskers/dashcam_sync.py install
```

Every ten minutes it looks for the 3X. When the 3X is on the home network and the car is off, it copies what is new to `Videos\WhiskersPilot`, one
folder a drive, one `.ts` file a minute; `play.m3u` plays the whole drive. It has no window. What it did is in
`C:\Users\<you>\.config\whiskerspilot\dashcam_sync.log`. It runs its own copy of the program, in `%LOCALAPPDATA%\WhiskersPilot`, so run `install` again
after an update of these tools.

| | |
|---|---|
| `dashcam_sync.py` | Copy now |
| `dashcam_sync.py list` | What is on the 3X, and what of it is here |
| `dashcam_sync.py full last 3 4` | Minutes 3 and 4 of the last drive in full resolution, about 75 MB each. A drive's name from `list` works instead of `last`, and `--camera wide` takes the wide camera. Windows' player doesn't open these files: use VLC, or `ffmpeg -r 20 -i x.hevc -c copy x.mp4` |
| `dashcam_sync.py uninstall` | Stop doing it by itself. The copies stay |

What it promises:

- **10 GB at most**, about 80 hours. It counts before every file, and first deletes its own oldest copies **on the desktop**. Fetched full resolution has
  its own folder and a limit of 4 GB, and is never deleted for you. Together that stays under 15 GB. It also stops when the disk has less than 15 GB free.
- **It never deletes anything on the 3X**, and changes nothing there but the time zone setting. The part that runs on the 3X can only list and read
  recordings; it is sent over for each sync and leaves no file.
- It deletes only files that it named itself. Anything else you put in the folders stays.
- Newest drives first. A copy that was cut off goes on where it stopped, and every file is compared by its SHA-256 before it counts.
- Never while the car is on: the 3X's side checks that before each piece, of at most 1 MB, and refuses.
- It leaves the Wi-Fi free a fifth of the time. Below 150 kB/s for 15 seconds it stops, and waits 20 minutes, then 40, up to 160.
- SSH to the 3X, with the key and the address that `device.py` uses. No cloud and nothing to install.

A drive you want to keep forever: copy it out of `Videos\WhiskersPilot`, since the oldest go when 10 GB are full.

## Taking it back

- Only the desktop copy: `dashcam_sync.py uninstall`, and delete `Videos\WhiskersPilot` if you don't want the copies.
- The 3X, to the last version without either: `python openpilot/tools/whiskers/device.py deploy --ref 25fd8de36`. It then holds automatic updates until
  the next `deploy`. `device.py rollback` goes back only one version, which may have both already. Recordings are not touched by going back or
  forward: both features only read them, in the format the 3X has always written.
- The time zone: `device.py run "rm /data/params/d/WhiskersTimeZone"`, and uninstall the desktop copy, which would set it again.

## How it was checked

There is no real drive yet, since the 3X hasn't been in a car. On the 3X, on 2026-12-23, with simulated drives (`fake_drives.py`, 11 drives, 255 minutes):

- Tapped through on the real screen: home, list, scrolling, playing, pausing, dragging the bar, jumping, back and close. A drive that plays keeps the
  screen on; once paused, the screen turns off after the usual 30 seconds and nothing is left running.
- Playing takes 16 ms of the 50 for a frame, and ffmpeg 15 to 20% of one core. So it plays the whole recording and needs no fallback to single
  pictures.
- **The 3X's own encoder and recorder** made a drive from generated pictures: 68 jumps in it, across three minutes, all landed on the exact picture, and the
  colors are right.
- The copy to the desktop: 255 minutes, 594 MB, in 53 seconds, all identical to the 3X's by hash and time. Cut off in the middle of a file and
  continued, a 100 MB limit never exceeded, older copies pruned, one minute in full resolution in 10 seconds. The list of files on the 3X, with
  sizes and times, was the same before and after. The Windows task ran it without a window, and is installed on the operator's PC.

Tests: `test_drives.py` and `test_dashcam_sync.py`, with recordings that were cut by a power cut, are empty, or whose clock starts over.

**Not tried yet**: real drives, the car being switched on during playback or a copy (only simulated on the PC), weak Wi-Fi from the garage, and a 3X
that turns itself off during a copy.

To try it without a car: `fake_drives.py add` on the 3X, in `/data/openpilot`, and `fake_drives.py remove` afterwards, which removes only those.

## Two mistakes this found

- After `device.py reset`, drives were numbered from zero again. The 3X deletes the lowest numbers first, so it would have deleted the new drives and
  kept the old ones. The number is kept now, unless the recordings are erased too.
- A power cut leaves lock files, and the 3X never deletes a locked recording. Upstream's uploader clears them, which never runs here. The deleter
  does it now when it starts.
