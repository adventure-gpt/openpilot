# The archive in WhiskersCloud

The PC keeps every drive in full on a disk of its own ([PIPELINE.md](PIPELINE.md#the-archive-on-the-2-tb-disk)). WhiskersCloud has a tab for it, **Archive**, that plays
those drives from the PC, on a phone or any computer, as long as the PC is on. When it isn't, the tab says so, and everything else in WhiskersCloud goes on
as before.

```
phone or computer  ── HTTPS, signed in ──>  WhiskersCloud's server  ── Tailscale, with a token ──>  archive service on the PC  ──>  the 2 TB disk
```

## What is there

- **The list**: every drive in the archive, with its picture, length, distance and marks. Search, order, and filters for what is only on the PC, what has original video, and
  what has marks. A drive says whether it is still being copied, how many files the cloud has that the archive lacks, and who drove, if the pipeline knows.
- **A drive**: the same player as for the cloud's own drives: all cameras at once in every layout, every quality, the timeline, **Save video**, and every file with its size.
  A file that was compared with its original says *checked*, and shows its SHA-256 under the mouse.
- A name and a note belong to the drive wherever it is. They stay when the cloud's copy has gone.
- Nothing can be kept or deleted here: the archive is only for reading.
- **Status** says whether the PC is there, how much room its disk has, and what is still to come. If the archive has a problem, that is at the top. The 3X's Health
  page says the same under Copies, from the last time that the PC answered; the server asks it every hour.
- When the disk is full, the oldest full-size videos make room by themselves: [PIPELINE.md](PIPELINE.md#when-it-gets-full).

An original has to be looked through once before it can be played, a second or two for each minute. The PC does that by itself in the background, but not while a game
runs. Who is faster sees "Your PC is getting this ready: 12 of 56", and then it plays.

## When the PC is away

| It says | Why |
|---|---|
| Your PC is off, asleep or not signed in to Windows | no answer at all. A service that was stopped looks the same: Windows' firewall doesn't tell |
| Your PC is on, but its archive service isn't running | the PC refused the connection |
| The archive's disk isn't connected to your PC | the service runs, and the disk or its `.whiskers-archive` file isn't there |
| Your PC doesn't accept this server | the token changed: `archive on` again |
| Your PC didn't answer in time | it is very busy. It is asked again |

The list from the last time stays, with its pictures. Drives that are in the cloud too lead there. The page looks again every 15 seconds, so it comes back by itself.

## Setting it up

Once, on the PC, after `pipeline archive init` (`pipeline` is `python -m openpilot.tools.whiskers.pipeline`):

```
pipeline archive start-with-windows                                   # the service: now, and whenever somebody signs in to Windows
python openpilot/tools/whiskers/cloud/cloud_deploy.py archive on      # tells WhiskersCloud's server where it is, over SSH
```

`pipeline archive status` says whether it runs. `cloud_deploy.py archive` asks the server whether it gets through, and `archive off` takes the tab away.

- **After changing the program**, run `start-with-windows` again: the service runs from a copy in `%LOCALAPPDATA%\WhiskersPilot\archive`, so that switching branches doesn't
  break it. It notices the new copy within a minute.
- It is a task of Windows' own, *WhiskersPilot archive*, without a window and without administrator rights. It looks every five minutes whether the service still runs, and
  the service is started again within half a minute if it ends. It needs somebody signed in, locked is fine.
- Settings: `~/.config/whiskerspilot/archive-service.json` has the port (8379), the token, and this PC's Tailscale address. The server's is in `cloud.json`, as for
  `cloud_deploy.py`. Log: `~/whiskers-lab/pipeline/archive-service.log`. What it worked out about the videos: `~/whiskers-lab/pipeline/archive-cache`, which can be deleted.
- `pipeline archive not-with-windows` ends it. The archive stays as it is.

## More in the archive

`pipeline archive run` copies what is missing. It now also brings the HD and small copies that WhiskersCloud's server made, before the full video: with them, several
cameras play at once over a phone's connection, and in browsers that can't play HEVC. For originals that the server never saw, `pipeline archive copies` makes them on
the PC, one at a time with idle priority, and not while a game runs; it takes about as long as the drive for each camera.

## Who can get in

- The PC's service listens on its Tailscale address only. It isn't on the internet: no Funnel, no open port on the router.
- It answers the server and the PC itself, nobody else in the tailnet, and only with the token. The token is made on the PC, and is on the server in a file that only
  WhiskersCloud's service can read. It is in no page, answer or log.
- It can only read: there is no request that changes or deletes anything. A request names a drive, a minute and one of the file names that the 3X writes; there
  is no way to ask for a path, on either side.
- From the internet, the archive is behind the same sign-in as the rest of WhiskersCloud. Without it, not even the list or a picture is given.
  The one exception is a part that you make a link to, for whoever has that link: [SHARE.md](SHARE.md).
- The server passes videos on and keeps none. It keeps the last list, the pictures of the list, the names, and one picture for each link.

## How it was checked

- `test_cloud_archive.py`: the server against a stand-in for the PC that is off, refuses, hangs, breaks off or talks nonsense, and against the real service with a
  made-up archive: every camera in every quality, ranges, half-copied files, the disk going and coming back, wrong tokens and addresses, ways out of the folder. The
  server's part also ran on the server, with its Python 3.8.
- `cloud_shots.py out/ archive away`: Chrome as an iPhone's Home Screen (393 x 852), as phones of 320 and 390 pixels, and as windows of 1440 and 1920, with the
  PC on, off, and on again, and all layouts playing on the same moment.
- Live, on 2026-12-28, with the ten real drives (17.7 GB) over the real connection, in Chrome while a game ran on the PC: the list was there after 0.7 s, all three cameras of
  a 28 minute drive after 1.4 s, played at their own speed without a stop and on the same moment, and were 0.6 s later in the middle of the drive.
- With the service killed, the cloud's own drives still took 0.08 s, the archive said that the PC is away, and 23 seconds later it was back by itself. With everything of it
  ended, Windows' task started it again at the next five minutes.
- `cloud_safari.py` plays a made-up drive from the cloud and from an archive in Apple's own player, on GitHub's Macs (`gh workflow run cloud-safari.yml`). In Safari on a Mac
  every layout and the originals (HEVC) play over the end of a minute without a stop, with the cameras about 0.1 s apart. On a simulated iPhone with iOS 26.2 all of them play too.
  That machine is too slow to tell whether they play smoothly, and the test's taps don't arrive there, so a script starts the videos.
- Safari at times doesn't report the pictures of one of several videos. The check then looks at the pictures themselves, and calls a Mac that is too slow "can't be judged".

Not seen yet: a real iPhone, with a real finger on Play. The test's Chrome can't play the originals, and says so in the camera's place.

The disk gives about 40 MB/s, which is what a USB 2 connection gives. Playing needs a tenth of that. Copying and looking through originals would be faster on a USB 3 port.
