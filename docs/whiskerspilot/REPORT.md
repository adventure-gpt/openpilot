# After a drive: summary, report, spoken notes, kept moments, take-over tests, blind comparison

Ideas 8, 32, 35 and 36. **None of it has been tried in a car or on the 3X.** It was checked with made-up drives built from real messages.

## Settings (Settings, Whiskers, Drives)

| Setting | Default | What it does |
|---|---|---|
| Summary After Each Drive | on | A card on the home screen until "Done": time, distance, share driven, take-overs, hard braking, warnings, stops, closest following. |
| Spoken Notes | off | After a bookmark: a tone, "Listening for Your Note", and 20 s of sound beside the drive, also with microphone recording off. |
| Keep Hard Moments | on | The minutes around a jolt, braking harder than 4.5 m/s², a warning or a wrenched wheel are deleted after all other drives. |
| Blind Comparison | off | Distance (Relaxed: 1.45 or 1.75 s) or Stops (Smoother Stops off or on), picked per drive; thumbs up or down afterwards. |

A change applies from the next drive. Drives under a minute or 500 m don't replace the last summary.

**Kept moments** are bounded: an hour and 10 GB, the newest first. They rank above ordinary drives and below everything you bookmarked or kept.
They don't set upstream's preserve attribute: that only holds the five newest, and automatic marks would push your bookmarks out of it.

**Blind comparison.** manager picks before the driving processes start and puts your own setting back when the drive ends, or at the next start
after a power cut. Changing the setting by hand during such a drive makes it not count. It only runs with WhiskersPilot's gas and brake, and
Distance only with the Relaxed personality: on
Standard or Aggressive both would be the same, so such a drive isn't picked, and one that leaves Relaxed on the way isn't rated. The result (Fisher's exact test) appears after every ten rated drives and not in between, so that a
changing count can't give away the last drive. Opening Settings during the drive would show the switch: don't.

## On the computer

```
python openpilot/tools/whiskers/lab/pull_drives.py --host <3X> --drives 3     # logs, video, records and notes
python openpilot/tools/whiskers/report.py --checks                            # one page per drive in ~/whiskers-lab/reports
python openpilot/tools/whiskers/dashcam_sync.py install --report              # or by itself after every sync
python openpilot/tools/whiskers/clip.py last --list                           # marked moments
python openpilot/tools/whiskers/clip.py last --mark 2 [--cabin --places]      # one video, a SHA-256 and how it was made
python openpilot/tools/whiskers/takeovers.py make                             # test cases from take-overs
python openpilot/tools/whiskers/takeovers.py run && python openpilot/tools/whiskers/takeovers.py table
```

- They need openpilot's Python (WSL or Linux) and ffmpeg. The dashcam sync itself still needs only Python and ssh.
- Pages, clips and cases hold your own drives. They stay on your computer. `--places` is the only way a position gets into a page or a clip.
- `report.py --transcribe` uses faster-whisper if it is installed, with a model that is already there; `--download-model` allows one download.
- `takeovers.py run` needs `lab/takeover_suite.py` (branch `whiskerspilot-labtools`). This tool makes the cases; that one runs them.

## Only the car or the 3X can answer

- How loud the jolt threshold (6 m/s² sideways or along) and the wrenched-wheel threshold (350 torque units) really are: potholes, parking.
- Whether the note can be understood over road noise, and whether the tone lands in it.
- researchd's load on the 3X with the accelerometer and the summary.
- Spoken notes sit in the records folder: anything that copies that folder copies the voices in them too.
