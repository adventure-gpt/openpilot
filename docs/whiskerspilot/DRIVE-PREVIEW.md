# Drive Preview: the driving screen, on the 3X, while parked

Shows on the 3X itself what driving with WhiskersPilot looks like, without and with navigation. No computer, no internet, no car.

## How

1. Car off. Tap the gear, then **Whiskers**, then **Drive Preview** at the top right. It is there on every tab.
2. Two pictures: tap **Without Navigation** or **With Navigation**. It plays full screen, one minute long.
3. The bar at the bottom: Close, pause, from the start, the night screen on or off, and the two drives. Switching goes on from the same moment, so the
   two can be compared at any place. Drag the line to go to another moment.
4. The bar leaves after 5 seconds. A tap on the road brings it back, another one takes it away. At the end it comes back by itself.

**Close** goes back to the settings. Switching the car on ends the preview at once and shows the road.

## What is real

It isn't a video of a screen. The 3X draws its own driving screen (`WhiskersRoadView`, the code that draws it while driving) from a recording, with the
settings of this device: larger text, miles or kilometers, the car ahead, the steering bar and so on. Change a setting, open it again, and it shows.

| | |
|---|---|
| Real | the road, the speed, the car ahead, the lanes and the path as the driving models saw them, the position, the route, the directions, the map |
| Simulated | that WhiskersPilot is engaged, and its gas and brake: the car in the recording was driven by another version, and it doesn't follow this path |
| Different from the Sonata | the drive is comma's public test drive: a Kia EV6 with a comma four, at night in San Diego |
| Left out | the side window on the turn signal (it is this device's own cabin camera), and sounds |

Without navigation the path comes from openpilot's own model, with navigation from the route model, which was given the route. The time of arrival counts from
now. The Calm Night Screen is off at first whatever the setting says, because this drive is at night and the road would be dark from the start. The
PREVIEW badge is always there, so that nobody takes it for the car.

## What it can't do

It only draws. While it plays, `ui_state` answers the drawing thread with the recording, and everything else on the 3X still sees a parked car. It sends no
message, writes no setting and opens no connection; `preview_page.py` checks each of these. Nothing it does reaches the car, comma or WhiskersCloud.

## Measured on the 3X

On the desk, 2026-12-25, tapped through its own screen, 10 to 20 seconds of each. The work for one picture, which has 50 ms:

| | Median | 99% within | Longest | Pictures a second | Longest gap between two |
|---|---|---|---|---|---|
| Without navigation | 34 ms | 41 ms | 41 ms | 20.0 | 52 ms |
| With navigation | 40 ms | 48 ms | 49 ms | 19.7 | 65 ms |

The supply stayed above 4.75 V, no video decoder was left after Close, and the settings were the same before and after. Not tried there: switching the car on
while it plays, which only the tests do (`test_the_car_comes_first`).

## Where the recording lives

`openpilot/selfdrive/assets/whiskers/drive_preview`, 9 MB, as ordinary files of the repository (not Git LFS), so every install and update brings it:

| File | |
|---|---|
| `road.mp4` | the road camera, and the wide one at low speed, as the driving screen chooses |
| `drive.zst` | speed, position, calibration and the rest, 20 times a second |
| `without_navigation.zst`, `with_navigation.zst` | what the driving model answered, and the route |
| `map.pmtiles` | the map 900 m around the route |
| `preview.json` | the length, the size, the camera changes, and where all of it comes from |

To make it again, for example after a new driving model, on Linux with a built openpilot (about 40 minutes, most of it the two models):

```
python openpilot/tools/whiskers/drive_preview_build.py --work ~/preview_work --pmtiles ~/bin/pmtiles
```

`--work` keeps the models' answers, so that a second run takes seconds. Every rebuild adds the files' size to the repository's history: only when it is worth it.
Changes to the screen need no rebuild.

Code: `whiskers/drive_preview.py` (the recording), `selfdrive/ui/whiskers/drive_preview.py` (the screen), `tools/whiskers/drive_preview_build.py`. Tests:
`test_drive_preview.py`, and the pictures `preview_*` of `ui_shots.py`.

Map data © OpenStreetMap contributors, ODbL. Route by Valhalla (FOSSGIS). Drive: comma's openpilot test data.
