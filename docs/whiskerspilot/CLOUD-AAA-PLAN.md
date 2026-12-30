# WhiskersCloud, the big pass: plan

2026-12-28. What was looked at first: the code, the live server with its ten real drives, the PC's own copies, and how playback behaves at the
end of each minute. What came of it is in [CLOUD-AAA-REPORT.md](CLOUD-AAA-REPORT.md); how it works is in [CLOUD.md](CLOUD.md).

## What is wrong today

1. **Playback stops every minute.** The player gives the browser one MP4 per minute, swaps the file when one ends, and each file is only made by
   ffmpeg when it is first asked for. Nothing is loaded ahead. The recordings themselves run on without a gap: the last picture of one minute and the first
   of the next are 50 ms apart, on one clock.
2. **Room is only made while something is being uploaded**, in two steps: all full-size files, then whole drives. Full size takes 14 GB an hour, so the
   first 71-minute drive lost all of its full-size files within hours. A kept drive counts like any other: enough of them, and new drives are refused.
3. **Keep only protects on the server.** Nothing copies a kept drive to the PC; the PC's own dashcam copy holds 10 GB and deletes its oldest, kept or not.
   Keep on the 3X only reaches the server if something is still to be sent, and Keep in the viewer never reaches the 3X.
4. The full-size videos are there but can't be watched, only downloaded as raw `.hevc`. Where the drive went, its speed and when WhiskersPilot drove
   are in the short logs, and the viewer shows none of it.
5. Delete is final. Nothing says what was cleaned up, whether everything has arrived, or whether the server is well. Its account and
   settings have no backup.

## What gets built

**Streaming.** A small remuxer in the server (`media.py`, standard library only) reads the original files and makes one continuous timeline for
the whole drive: HLS with fragmented MP4 in pieces of six seconds. Nothing is converted, so nothing has to be waited for or stored twice. An iPhone plays the
HLS natively; other browsers get the same pieces through a small Media Source player that loads ahead, retries and goes on by itself after a lost
connection. One MP4 of the whole drive, with ranges, is the second way for both, the download, and the source of clips. The full-size road, wide and
cabin videos play the same way (HEVC), with the sound.

**Retention.** One janitor, hourly and whenever room is needed, with a fixed order: caches, recently deleted, then full-size files by how much they are
missed, then the full-size files of kept drives *that are verified on the PC*, then whole drives, those without any driving and the oldest first. Room
for small files is held back, so full-size video can never block a new drive. A kept drive that isn't on the PC yet is never touched.

**Keep on the PC.** `keep_sync.py`, a Windows task like the dashcam copy's, takes every kept drive to `Videos\WhiskersCloud`: one MP4 to open, and the
original files, checked by hash. It never deletes there. It stops before the disk gets full, goes slowly, and waits while a game is running. It
tells the server what is safe, and the viewer shows it.

**The viewer.** Player with previews on the timeline, cameras, engaged stretches, speed and the track in step with the video; clips; names for drives;
upload and processing state; recently deleted with undo; what happened on the server; search that includes names and notes; short parked recordings out of
the way; clear states for loading, nothing, errors and no connection. Keyboard, screen reader and reduced motion as before.

**Reliability.** Nightly copies of the account, names and settings, also on the PC; a slow check of all stored hashes; a health page; a watchdog.

**Compression.** The full-size cameras record 10 Mbit/s each, 14 GB an hour together. A service of its own, `encode.py`, makes H.264 copies that every
browser plays: 1280 wide at a quarter of the size or less, and 640 wide for slow connections (the road has its small video for that). It has the lowest priority
on the server and waits while others work. Originals only make room once their copy is complete, picture for picture. HEVC copies would save more, but
take seven times as long on this server, and not every browser plays them. Auto chooses by the connection; Data saver, HD and Original can be chosen.

**Several cameras at once.** Road, wide and cabin on one timeline: one camera, a small one over a large one, side by side, or a grid. One leads, with the
sound and the time; the others follow it by playing a little faster or slower, and jump if they are far off. What a camera doesn't have is said in its place.

## Order, and how it is proven

1. A copy of the service on the server, with the real drives as hard links, on the loopback address. Measure today's playback there.
2. Server parts with unit tests on Python 3.8 (the server's) and 3.12.
3. Viewer, tried in Chromium on the server with the real drives; Apple's own player in an iPhone simulator on GitHub with made-up drives.
4. Deploy with `cloud_deploy.py`, which goes back by itself if the new version doesn't answer. Then the PC's task, with a real kept drive.

Not touched: driver monitoring and comma's servers (off), the account, passkeys, tokens and stored drives, other services on the server, and the 3X.
Its part of Keep is in the branch and goes to it with the next merge.
