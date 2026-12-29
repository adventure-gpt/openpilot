# WhiskersCloud, the big pass: report

2026-12-28. The plan was [CLOUD-AAA-PLAN.md](CLOUD-AAA-PLAN.md); how everything works and is used is in [CLOUD.md](CLOUD.md). It runs on the live server
since that day, from the branch `whiskerspilot-cloudaaa`. Everything below was measured with the operator's real drives (10 drives, 15 GB) unless it says otherwise.

## Playback

The old player fetched a new file for each minute. Now a drive is one continuous video.

| | Before | After |
|---|---|---|
| Standstill where a minute ends, home connection | 333 and 367 ms | 67 ms: one picture, shown a little late |
| The same at LTE speed (5 Mbit/s, 80 ms delay) | 449 and 468 ms | 67 ms, in HD too |
| Opening a drive's page, home | 2.7 s | 0.3 s |
| First picture after pressing play, home / LTE | 2.1 s / 3.0 s | 0.4 s / 0.6 s |
| Jumping to another moment | | 0.05 to 0.2 s; 1 s on LTE if nothing is loaded yet |
| A bad connection (0.7 Mbit/s, 150 ms) | | first picture 2.9 s, then without a stop |

- Without a connection for 8 seconds it went on playing, with 54 seconds still loaded. A jump to a part that isn't loaded says that it waits, and goes on 0.4 s after the
  connection is back. Seven jumps within a second settle in 0.2 s.
- Three cameras in a grid: 33 ms apart in the middle, 50 to 83 ms at worst (a picture lasts 50 ms), while the server was also compressing.
- These were measured in Chromium on the server, with slower connections simulated.
- Safari on a Mac, with a made-up drive and Apple's own player, which an iPhone uses too: first picture after 0.3 to 0.9 s, 66 to 100 ms where a minute ends (184 ms in one
  picture of the grid), cameras 67 to 84 ms apart, and the HEVC originals play. The simulated iPhone hasn't run: GitHub had no Mac free for it.

## Compression

| MB per minute of one camera | Benchmark, one daylight minute | Real drives, 13 minutes at dusk and in rain | Saved |
|---|---|---|---|
| Original, HEVC 1928x1208 | 75 | 75 | |
| HD, H.264 1280x802 | 16.5 | road 13.5, wide 11.1, cabin 6.7 | 78 % to 91 % |
| Data saver, 640x400 | 4.1 | wide 3.0, cabin 2.0 | 94 % to 97 % |

- Likeness to the original (SSIM, 1 is the same, scaled back up to full size): HD 0.966, data saver 0.935.
- All cameras together: 224 MB a minute as recorded, 36 MB as copies: 84 % less. At that rate, the 14.1 GB of originals there now come to about 2.3 GB. An hour of driving that has given up its
  originals takes about 3 GB with logs instead of 14.
- HEVC copies would be half the size again at the same likeness, but take more than five times the work on this server, and not every browser plays them.
- About two minutes of one processor per camera and minute, two at a time, at the lowest priority. An hour of driving is done in about three hours. The first run over what
  is there takes about as long; until a minute is done, its small video plays, or the original where the browser can.

## Which cameras are there

Every drive has the small road video. Road, wide and cabin in full size are there for 9 of the 10 drives. The longest one, 71 minutes, had already lost its
full-size videos to the old clean-up, before this pass: it plays as the small road video, and the player says that the others are missing.

## What makes room

At most 25 GB, and 10 GB of the server's disk stay free. Looked at hourly and with every upload. In this order, the oldest first, and only as much as is needed:

1. Caches, then deleted drives (these go after 7 days anyway)
2. Originals that have an HD copy with every picture
3. Originals of kept drives, only with an HD copy **and** when the PC has them with the right hash
4. Originals without a copy: only for the small files of new drives, or if nothing has been compressed for an hour
5. HD copies, then full logs
6. Whole drives, those without driving first

A kept drive that isn't on the PC loses nothing, ever: new uploads are refused instead, stay on the 3X, and the Status page says why. If something else fills the disk, only
1 and 2 are taken. Before, room was only made during an upload, originals went with nothing in their place, and a deleted drive was gone at once.

## Keep, from end to end

- The Windows task "WhiskersCloud kept drives" is installed, every 15 minutes, into `Videos\WhiskersCloud`. It stops at 25 GB of free space, takes 6 MB/s at most, and
  waits while a game runs.
- Tried with a real drive of two minutes, on a copy of the server: 13 files, 464 MB, all with the hash the 3X made, and a `drive.mp4` with all 2,327 pictures. It was
  stopped halfway and went on. A file deleted on the PC and one with a single changed bit were both noticed and fetched again. After taking Keep back, everything stayed.
- That trial found a hole, now closed: what is lost or changed on the PC is taken back at the server before anything else, also while a game runs. Otherwise the
  server could have given up the only good copy.
- On the live server the task has reported in. No drive is kept there yet, so nothing has been copied.

## What else is new

Names and notes; how much of a drive has arrived; recordings without driving folded away; where WhiskersPilot drove on the timeline; speed and place in step with the
video; clips; Restore for 7 days; a Status page with the PC, the copies, storage, activity and problems; nightly copies of the account and settings, also to the PC;
stored files checked against their hashes over a week.

## Found on the way

- **The live site was three versions behind.** On 2026-12-25 an old checkout was deployed four minutes after the new look and the iPhone app. `deploy` now refuses to replace a
  version that the checkout doesn't have.
- A damaged file on the server could never be sent again. Fixed.

## How it was checked

- 93 tests of the server, sign-in, video and clean-up, on Python 3.12 and on the server's 3.8. On GitHub 118, with the 3X's side against openpilot itself; lint is clean.
- `cloud_shots.py`, all four parts: about 100 pictures, phone and desktop, without a connection, trash and Restore, every camera layout. No script errors, nothing cut off.
- 27 addresses asked as nobody, the 3X, the PC, the viewer, and from the internet with a stolen token: each only gets its own.
- After deploying: account, both passkeys, the tokens and every stored file unchanged, no failures, and the server's other stream undisturbed.

## Going back

`python openpilot/tools/whiskers/cloud/cloud_deploy.py rollback`. The version and state from before are also in `/root/wc-before-aaa` on the server. The old version doesn't know the
copies and the trash; it leaves them alone.

## What remains

- **Keep on the 3X itself** needs this branch merged and on the device (`openpilot/whiskers/cloud.py`). Until then, press Keep in the viewer.
- A real iPhone: the app on the Home Screen, full screen, the lock screen's buttons, and real LTE.
- The PC has 53 GB free. An hour of kept driving takes 14 GB, so there is room for about two hours before the task stops and says so. Its folder can be changed with
  `keep_sync.py install --to D:\somewhere`.
- The server has 18 GB free, and another program there is growing. At 10 GB WhiskersCloud starts to give up originals that have copies.
