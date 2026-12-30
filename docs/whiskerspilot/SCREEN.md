# The screen: night, larger text, readability

## Calm Night Screen (Settings, Whiskers, Screen; on by default)

In the dark the camera picture fades to about an eighth of its brightness over two seconds. The path, the lane lines, the car ahead, the speed,
the outline and navigation stay, a little dimmer. Alerts keep their colors.

| | |
|---|---|
| Dark | The car says its headlights are on (and the camera doesn't see bright day), or the camera's exposure says so. That the car says "off" doesn't count: the Sonata does so in the dark too |
| Headlights off | Never calm |
| Before the car is driven | Never calm while the screen [asks where to go](NAVIGATION.md#where-to-before-you-drive) |
| Takes | 8 seconds of dark to start, 4 seconds of light to end, so that an underpass or a lit junction changes nothing |
| Picture back at once | Any alert, in the same frame |
| Picture back | Turn signal (stays 4 s after), a turn on the route within 250 m, a tap (15 s). The first tap on a calm screen does nothing else |

The decisions are in `selfdrive/ui/whiskers/night.py`. The darkening goes through the camera's color curve, so it costs nothing to draw.

## Larger Text While Driving (same tab; on by default)

Speed, set speed, the navigation panel's distances, street names and times, and alerts are about a quarter larger. Where the bigger size doesn't
fit, the text is only as large as fits. Full-screen alert titles were already very large and stay. Overlays can ask with `large_text.size()`.

## Readable for everyone

`python openpilot/tools/whiskers/color_check.py` lists the contrast of each color pair for text and state, as seen normally and with the three kinds
of color blindness, and fails if one falls short (`test_screen.py` runs it). `--pictures screens out` shows screenshots as those eyes see them.

Text needs 4.5:1; the alerts' very large text and signs need 3:1. The orange alert (white text, 3.3:1) relies on that: it is kept as upstream has it.
What the camera shows behind the speed can't be promised: white digits over a white sky are hard to read, as upstream.

## The layout check

`python openpilot/tools/whiskers/ui_shots.py out/` records every text of every screen it draws and fails if one leaves the screen, its card or its
button, is covered by something drawn later, or lies on another one. `--report` only writes `out/layout.txt`. It also lists texts that were
shortened with "...". A new screen or overlay is checked as soon as a shot shows it.

## Not checked

Everything here is from drawn pictures. Only the 3X and the car can say: whether the headlight message and the exposure thresholds (8 and 25 of 100)
fit real dusk, streets and tunnels; whether the calm screen is calm enough, or too dark, at arm's length; and whether the larger text reads better
from the driver's seat.
