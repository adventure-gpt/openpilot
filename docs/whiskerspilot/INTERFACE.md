# The screen

## Home

Setup comes first. Until it is done, the large card is **Let's get set up**, with navigation and the drives beside it. Then navigation gets the
large place. The card shows only what the device itself knows, and says so when it knows nothing:

| Line | Done when | Comes from |
|---|---|---|
| Car | A car was recognized, on the last drive or now. Before that: "No harness seen", or "Harness connected. Start the car to identify it" | pandad's `pandaStates`, and the `CarParamsPersistent` that card saves |
| Camera Calibration | calibrationd says calibrated. Before that: not started, how many percent, or that the mount is at a wrong angle | `CalibrationParams` |
| Route Model | It is built, and the last drive had no error with it. Not needed with Driving Model on Stock | The built file, and modeld's `WhiskersModelStatus` |
| Map | There is a map file, or an address for one. Not needed with Navigation off | The same check as mapsd |

Nothing is claimed that hasn't happened: a route model that was built but never drove reads "Installed, for the next drive."
WhiskersPilot can't drive without the first two, so those can't be put off. Once they are done, **Finish Later** leaves the route model and the map for another day. If the
calibration is reset or the car isn't recognized, the card is back. The same list is always in Settings, Whiskers, Setup.

## The status at the left

Four lines, from top to bottom. Upstream has three, and mixes the second and the third: it says "Vehicle online" as soon as the device's own panda
answers.

| | Says | Comes from |
|---|---|---|
| Temperature | **TEMP GOOD**, or **TEMP HIGH** in red | hardwared's `deviceState` |
| Panda, the part of the device that talks to the car | **PANDA OK**, or **NO PANDA** in red when it isn't heard for a second | `pandaStates` |
| Car | **VEHICLE ONLINE** when the harness is plugged in, or **NO HARNESS** in orange | The harness status in `pandaStates` |
| comma | **COMMA OFF**: no contact with comma's servers, the default. With remote access through comma turned on, it says **ONLINE**, **OFFLINE** in orange before the first contact, or **ERROR** in red. **ON** means that only something else of comma's is turned on | The setting, then the last answer from comma. See [RESEARCH-LOGGING.md](RESEARCH-LOGGING.md#commas-servers) |

On a desk that is TEMP GOOD, PANDA OK, NO HARNESS, COMMA OFF. Without a panda nothing can see a harness, so then it says NO PANDA and NO HARNESS,
whatever the panda's last message was.

## Your drives

The drives card opens the list of recorded drives, and a tap plays one. Not while the car is on. See [DRIVES.md](DRIVES.md).

## Settings

Six entries: Device, Network, Toggles, Software, Developer and Whiskers, and Firehose as a seventh while comma's account is allowed. Whiskers has seven tabs:

- **Driving**: driving model, lane changes, turn signals, tight turn warning, stronger braking, driver monitoring.
- **Alerts**: stop ahead, green light, car ahead left, rain and ice, Are You There?, the chimes.
- **Screen**: what the driving screen shows, the night screen, brightness by day and at night, larger text.
- **Navigation**: destination, phone, home and work, recent places, navigation on and off, directions service, map.
- **Drives**: your own cloud, the summary after a drive, spoken notes, kept moments, the blind comparison.
- **Research**: the mode of the next drives, comma's servers and what for, shadow driver monitoring, keeping the last drive, and whether it was recorded completely.
  Anything that involves comma asks first. See [RESEARCH-LOGGING.md](RESEARCH-LOGGING.md).
- **Setup**: the list above, operating system downloads, whether comma's servers are used.

**Drive Preview**, at the top right on every tab, plays a recorded drive on the driving screen while parked, without and with navigation. See
[DRIVE-PREVIEW.md](DRIVE-PREVIEW.md).

Network has a page of its own for **eSIMs**: the data plans on the SIM chip, adding one with the carrier's QR code, switching, and whether mobile data
works. Upstream has that only on the comma four. See [ESIM.md](ESIM.md).

## Tight turns

"You Steer: Tight Turn in 600 ft", in orange at the bottom of the road, with one chime: a turn on the route may be tighter than the car can make by itself.
Next to it, or by itself while you drive, the navigation panel says "Tight turn: you steer" under the maneuver. It is a message and changes nothing about
the driving. Any other alert takes its place while there is one. Off, 90°, 135° or 180° in Settings, Whiskers, Driving. See
[NAVIGATION.md](NAVIGATION.md#tight-turns).

At the corner itself, "You Turn: Not Turning by Itself" says that the car is about to drive straight on where the route turns, with a chime if you signal that way. See
[TURNS.md](TURNS.md).

## Colors and artwork

`openpilot/whiskers/theme.py` has every color and the names of the pictures. Buttons, switches, lists and dialogs are upstream's and take their
colors from there. Cyan is for what can be pressed or is on. Magenta appears only next to it, in thin lines. Green, orange and red keep
upstream's meaning while driving: driving, warning, take over. While the car is on there is no picture behind the road, the alerts or the speed.

The border around the camera says who drives. Engaged is a line from cyan at the left to magenta at the right, in place of upstream's green. The
other two are upstream's wider border: dark blue when disengaged, gray while you override. It is the same with navigation beside the camera. The
line's two colors are `ENGAGED_LINE` in the theme; `(GREEN, CYAN)` makes it green to cyan.

The pictures in `openpilot/selfdrive/assets/whiskers` are made from the original artwork, which isn't in git:

```
python openpilot/tools/whiskers/brand_assets.py <folder with the originals>
```

They are drawn at the size they are saved in, since the 3X scales pictures on its processor. They are ordinary files in git, not LFS, because LFS
objects would have to be in comma's storage.

## The name

It says WhiskersPilot wherever someone reads the name of what is running. "openpilot" stays in paths, packages, settings' internal names, addresses, the
license, comma's terms, and where upstream or stock openpilot is meant. `openpilot/whiskers/tests/test_branding.py` fails when a new text has
the old name, for example after an upstream sync, and has the list of exceptions with their reasons. comma's own setup and reset screens
belong to the operating system and still say openpilot.

## Checking it

`python openpilot/tools/whiskers/ui_shots.py out/` renders all screens on the PC in under a minute, more than 350 pictures: every page and feature, on and
off, and the states that are rarely seen (`state_shots.py`: the modem's, the cloud's, comma connected, no navigation). It fails if the status at the left says something else than it
should on the desk, in the car, without a panda or while driving, or if it doesn't fit, or if the border around the camera has the wrong colors.
`python openpilot/tools/whiskers/web_shots.py out/` does the same in Chrome for the pages that the 3X serves to a browser: the phone page and the health page.
`python openpilot/tools/whiskers/cloud_shots.py out/` does it for WhiskersCloud, on a server of its own and without a built openpilot: the viewer, the public entrance
with password and passkeys (Chrome's virtual authenticator), and the web app at an iPhone's size with its notch, also without a connection. Both fail if a page scrolls
sideways on a small phone or has a script error; `cloud_shots.py` also if something is too small for a thumb, lies under the clock or the tabs, shows raw data, or loses
what was typed or chosen.
`python openpilot/tools/whiskers/onroad_shots.py <recorded drive> out/ --tiles map.pmtiles` renders the driving view with a real road, without and
with navigation. On the 3X, on 2026-12-23, a frame of the home screen took 31 ms of the 50 there
are (at most 34), and one of any settings page 8 to 12.
