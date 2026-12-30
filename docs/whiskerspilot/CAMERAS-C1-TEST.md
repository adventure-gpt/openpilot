# First camera test (C1)

One webcam: first on the desktop, then behind the rear glass. It answers one question: **does a cheap camera see a car coming up from behind early enough, by day and by
night?** It has no connection to the 3X or the car, and changes nothing about how the car drives. Background: [CAMERAS.md](CAMERAS.md).

## Parts

| | Price on 2026-12-30 | Arrives |
|---|---|---|
| [onn 1440p webcam](https://www.walmart.com/ip/957953734), sold by Walmart | $31.43 | next day |
| [Monoprice 16 ft active USB cable](https://www.walmart.com/ip/40500580) | $15.62 | January 5 to 7 |
| Mount: tape, cardboard, black cloth | about $10 | |

The webcam's own cord is 6 ft. With the laptop on the back seat it probably reaches, so the test needn't wait for the long cable.

## Free, before it arrives

Film through the rear glass with a phone, fixed in the middle at the top, 1080p or better, no zoom: 10 minutes by day, 10 at night, on a road with two lanes each way.
Someone has to be in the car for this. Start and stop it parked.

## First on the desktop

Needs nothing in the car. The webcam looks out of a window at a street, lens close to the glass, cardboard around it. Record with the command below, 10 minutes each:
by day, at dusk and at night with headlights coming towards it. **No sound.** While Bryan plays, only record here; run the detector on the laptop.

| Check | Passes at |
|---|---|
| What it can do: `-list_options true` | 2560x1440 at 30 pictures a second, MJPEG |
| Lost pictures in 10 minutes | fewer than 1 in 1,000 |
| Width of view: two marks 2 m apart, seen from 3 m | written down; decides between 100 and 115 m in CAMERAS.md |
| Focus fixed at far, exposure fixed | both can be set and stay set after unplugging |
| Sharpness: a parked car at a measured 50 m | wide enough: about 57 pixels expected |
| Night: a car beside another one's headlights | still found |
| Long cable, once it is here | same results |
| Delay, with the clock below | known to 20 ms, under 150 ms |

Passes: plan the mount. Fails at night: send it back before January 31 and take the low-light camera.

**In the car, no laptop.** The recording computer is the Jetson (about $500, [CAMERAS.md](CAMERAS.md)). It has no video encoder, so it stores the webcam's own MJPEG: about 20 to
45 GB an hour (estimate). Where the steps below say laptop, read Jetson; the command there is `ffmpeg -f v4l2 -input_format mjpeg -video_size 2560x1440 -framerate 30 -i /dev/video0
-an -c copy`, with the same ending. Not tried yet. Before there is a Jetson, only a phone can show how the rear glass behaves.

## Mount

- In the middle, as high as the glass allows, lens as close to the glass as possible and looking between two defroster lines.
- Black cloth or cardboard around the lens, touching the glass. Without it the camera films the cabin's reflection.
- Level, straight back. The horizon belongs just above the middle of the picture.
- It must not block the inside mirror's view or the high brake light, and nothing may be able to fly forward. Strap the laptop down, cable along the side, away from the belts.
- Measure and write down: height above the road, distance from the middle, distance to the rear bumper.

## Record

On the laptop, in PowerShell. Find the camera's name, then put it in the second command:

```
ffmpeg -list_devices true -f dshow -i dummy
ffmpeg -f dshow -rtbufsize 512M -use_wallclock_as_timestamps 1 -video_size 2560x1440 -framerate 30 -vcodec mjpeg -i video="NAME" -an -vf format=nv12 -c:v hevc_qsv -global_quality 24 -fps_mode passthrough -copyts -f segment -segment_time 300 rear_%03d.mkv
```

- **No sound, ever:** the command opens only the video, and `-an` makes sure. Tape over the microphone as well.
- Compressing was tried on the laptop with a made-up 1440p picture: the Intel chip (`hevc_qsv`) works and real clock times stay in the file. The Nvidia chip
  (`hevc_nvenc`) needs driver 610 or newer; the laptop has 592. `-fps_mode passthrough` keeps gaps visible instead of filling them.
- Not run with this webcam yet. If it refuses 1440p at 30 pictures, `-list_options true` shows what it can do.
- Set focus to far and fixed, and automatic exposure off for one night run, in the camera's settings (`-show_video_device_dialog true`). Autofocus may otherwise jump to the glass.
- The laptop had 50 GB free. Look at the size after five minutes; expect 5 to 15 GB an hour (estimate).
- Start it parked, keep the lid open or sleep switched off, and don't touch it while driving.

**Clock.** Before and after each drive, hold a phone showing a clock with tenths of a second in front of the camera for 10 seconds, and film the laptop's own clock
with the same phone. The difference gives the camera's delay. Let the laptop set its time from the internet before leaving, so the pictures can be laid beside the 3X's drive.

## Drives

| | Where | How long |
|---|---|---|
| 1 | Parked: someone walks and a car passes, from 10 to 100 m | 10 min |
| 2 | Day, highway with two or more lanes | 30 min |
| 3 | Night, the same road | 30 min |
| 4 | Rain or a dirty window, when it happens | 15 min |

Ordinary driving. Don't change lanes or speed for the test.

## Measure

Run a ready-made car detector over the recording on the laptop, afterwards. For every car that comes up in a next lane, write down:

| What | How | Passes at |
|---|---|---|
| Distance when it is first found and then kept | Its width in pixels and a car of 1.8 m; checked at three marked distances in drive 1 | 80 m by day, 60 m at night, for 95 of 100 cars |
| Cars missed | A person looks through 10 minutes of each drive | none within 30 m |
| False cars | Same | none in an hour |
| Lost pictures | Gaps between time stamps over 100 ms | fewer than 1 in 1,000 |
| Delay | The clock | known to 20 ms; under 150 ms |
| Night | Headlights behind: is the car beside them still found? | yes in 9 of 10 |

With fewer than 100 cars, give the count and don't call it passed.

## Then

- **Passes by day and night:** two more webcams behind the rear side windows (C2, about $140 more).
- **Fails at night only:** first fixed exposure, then the lens closer to the glass, then the $83 low-light camera.
- **Fails by day:** defroster lines or tint. Compare with the camera held outside, parked.
- **Drops pictures:** other USB port, then without the long cable.

The recordings show other people's cars and plates: they stay on Bryan's machines and never go into the repository.
