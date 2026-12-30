# First camera test: at home, then in the car

One $31 webcam. It answers one question: **does a cheap camera see a car coming up from behind early enough, by day and by night?** First on a PC at home (C1), then
behind the rear glass on a Jetson that stays in the car (C2). No laptop in the car. It has no connection to the 3X or the car, and changes nothing about how the car
drives. Background: [CAMERAS.md](CAMERAS.md).

## Parts

| | Price on 2026-12-30 | Arrives |
|---|---|---|
| [onn 1440p webcam](https://www.walmart.com/ip/957953734), sold by Walmart | $31.43 | next day |
| [Monoprice 16 ft active USB cable](https://www.walmart.com/ip/40500580), for the car | $15.62 | January 5 to 7 |
| Mount for the car: tape, cardboard, black cloth | about $10 | |

The webcam's own 6 ft cord is enough at home.

## C1: at home, on a PC

Windows, PowerShell. Not run with this webcam yet. Find its name, then put it in the second command:

```
ffmpeg -list_devices true -f dshow -i dummy
ffmpeg -f dshow -rtbufsize 512M -use_wallclock_as_timestamps 1 -video_size 2560x1440 -framerate 30 -vcodec mjpeg -i video="NAME" -an -c:v copy -copyts -f segment -segment_time 300 bench_%03d.mkv
```

- **No sound, ever:** the command opens only the video, and `-an` makes sure. Tape over the microphone as well.
- It copies the webcam's own pictures and compresses nothing, so it is light. Even so, not on the desktop while Bryan plays.
- Set focus to far and fixed in the camera's settings (`-show_video_device_dialog true`): autofocus may jump to the window pane.
- If it refuses 1440p at 30 pictures, `-list_options true` shows what it can do.

| | Do | Passes at |
|---|---|---|
| Width of the picture | A tape measure on a wall, 2 m away: how much of it is in the picture? | 70 to 85 degrees. The plan counts on 77 |
| Sharpness | A parked car, its distance measured, at 20, 40 and 80 m | 25 pixels wide or more at 80 m, and the detector finds it |
| Steady | Two hours of recording | Fewer than 1 in 1,000 pictures lost; it never disappears |
| Delay | Film a clock with tenths of a second beside the PC's own clock | Under 150 ms, known to 20 ms |
| Day and night | Out of an upstairs window at passing cars, 30 minutes each, window open and shut | Headlights don't hide the car beside them |
| Fixed exposure | The same at night with automatic exposure off | Better or worse, written down |

**This can't pass the camera, only fail it.** Tinted glass, defroster lines, shaking and closing speed need the car. If it fails at night here, no car test
is needed: try the $83 low-light camera.

## Free, meanwhile

Film through the rear glass with a phone, fixed in the middle at the top, 1080p or better, no zoom: 10 minutes by day, 10 at night, on a road with two lanes each way.
Someone has to be in the car for this. Start and stop it parked.

## C2: in the car, on the Jetson

The Jetson first runs on the desk from the supply in its box: system on the disk, the webcam recording for two hours, then two cameras at once.

**Mount**

- In the middle, as high as the glass allows, lens as close to the glass as possible and looking between two defroster lines.
- Black cloth or cardboard around the lens, touching the glass. Without it the camera films the cabin's reflection.
- Level, straight back. The horizon belongs just above the middle of the picture.
- It must not block the inside mirror's view or the high brake light, and nothing may be able to fly forward. Jetson in a bracket under the passenger seat, away from
  the airbag wires; cable along the side, away from the belts.
- Measure and write down: height above the road, distance from the middle, distance to the rear bumper.

**Record.** On the Jetson (Linux), not run yet:

```
ffmpeg -f v4l2 -ts abs -input_format mjpeg -video_size 2560x1440 -framerate 30 -i /dev/video0 -an -c:v copy -copyts -f segment -segment_time 300 rear_%03d.mkv
```

It starts by itself with the car, so nobody touches it while driving. Expect 20 to 45 GB an hour (estimate): look at the size after five minutes.

**Clock.** The Jetson takes its time from the network before leaving, so the pictures can be laid beside the 3X's drive. Check the delay from C1 once more on the Jetson.

## Drives

| | Where | How long |
|---|---|---|
| 1 | Parked: someone walks and a car passes, from 10 to 100 m | 10 min |
| 2 | Day, highway with two or more lanes | 30 min |
| 3 | Night, the same road | 30 min |
| 4 | Rain or a dirty window, when it happens | 15 min |

Ordinary driving. Don't change lanes or speed for the test.

## Measure

Run a ready-made car detector over the recording afterwards, on the Jetson or a PC. For every car that comes up in a next lane, write down:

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

- **Passes by day and night:** two more webcams behind the rear side windows (C3, about $114 more).
- **Fails at night only:** first fixed exposure, then the lens closer to the glass, then the $83 low-light camera.
- **Fails by day:** defroster lines or tint. Compare with the camera held outside, parked.
- **Drops pictures:** other USB port, then without the long cable.

The recordings show other people's cars and plates: they stay on Bryan's machines and never go into the repository.
