# Screen and phone additions from other forks

Each has its switch in Settings, Whiskers. With the switch off, the screen and the car behave as before. None has been tried in a car.

| Setting | Default | What it does |
|---|---|---|
| Path Shows Slowing and Stopping (`WhiskersStopColors`) | on | Amber path while slowing, striped red when the plan stops or brakes hard |
| Steering Effort (`WhiskersSteeringBar`) | on | A bar at the bottom: how much of the car's steering is in use |
| Time at a Stop (`WhiskersStoppedTimer`) | on | "1:23" under the speed after 5 s of standing |
| Side Window on Your Turn Signal (`WhiskersSideView`) | off | The cabin camera's view of the side window |
| Bookmark with the Wheel (`WhiskersWheelBookmark`) | on | The lane-keeping button does what the flag does |
| Settings on the Phone Page (`WhiskersPhoneSettings`) | on | The switches, from a paired phone |

## Stop colors

Ported from comma's branch `clarify-path-stop-colors` (`61cbb321a`, MIT), in `selfdrive/ui/whiskers/stop_colors.py`. Beside the model's plan it looks at the
longitudinal plan, so that braking for a car that only the radar follows shows too. Amber is solid and red is striped: the two differ without
the colors as well. It shows only when WhiskersPilot controls the speed (alpha longitudinal on the Sonata), like the colored path before it.

## Steering bar and stopped timer

The bar is the small screen's torque bar (comma, MIT) sized for the 3X, only while WhiskersPilot steers. It turns amber above three quarters; its length against
the two end marks says the same without color. The timer hides in park and reverse and in the first minute of a drive. The rules are StarPilot's (MIT).

## Side view

**It is no blind spot check, and the screen says so.** It shows only on your own turn signal (not one WhiskersPilot works for a route, not the hazard
lights), mirrored like a mirror, at the left or right. It is hidden during alerts, except the lane change messages that come with the signal: otherwise it
would never show above 20 mph while engaged.

Which part of the picture is the window is from StarPilot (MIT): a 580 pixel square around (315, 548) and (1571, 539) of the 1928x1208 frame. camerad
publishes the cabin camera whenever the car is on, whether or not it is recorded and whether or not driver monitoring is on. Only the screen reads it:
no driver monitoring is started or needed. The connection to the camera is made only once the setting is on.

While the view is up, the screen converts the camera's main picture again for every frame instead of reusing it (the drawing code keeps one picture).
On the 3X that is well within a frame's time: see [the screen's time](#the-screens-time-on-the-3x).

## Wheel button

The Sonata sends the button on CAN 0x391 (`BCM_PO_11.LDA_BTN`); openpilot did nothing with it, and nothing else in this fork uses it. One bookmark for
each release, with the same "Bookmark Saved" as the flag. It needs no engagement, only that the car is on. If the car has no 0x391, nothing happens.

## Settings on the phone page

`GET` and `POST /api/settings` in `whiskers/phone_settings.py`, behind the phone page's token; a page on another site can't send that header. Only the
switches of `whiskers/features.py` and only their listed values. Not offered: this switch itself, driver monitoring, Stronger Emergency Braking, lane
changes, comma's servers and every token. Everything under Driving, and what is for parked cars, only changes while the car is off. With this switch off
the API refuses everything. The phone page needs navigation and "Use Phone" on, as before. Whoever has the page's link can change these switches, including
those that record sound or reach a service once it is set up.

## How it was checked, and what only the car or the 3X can answer

`whiskers/tests/test_portsui.py`, and pictures with a made-up road and cabin (`tools/whiskers/portsui_shots.py`, in CI's `screens`). The phone page was
looked at in a desktop browser.

- Is the side window framed well? The driver sits in front of the window on the driver's side. Is anything visible at night (the infrared light doesn't
  reach far outside), and does the view cost frames?
- Does this Sonata have the button on 0x391, and what does the car's cluster do on a press (it may switch the factory lane keeping)?
- Are the stripes readable in sunlight, and is the bar clutter?

## The screen's time on the 3X

Measured on 2026-12-24 with [`desk_drive.py`](../../openpilot/tools/whiskers/desk_drive.py): the 3X's own cameras, video encoder, route model, map and
driving screen, with a made-up car. A frame may take 50 ms.

| | Processor time, typical | 99 of 100 within |
|---|---|---|
| Defaults, stock model, no navigation | 37 ms | 42 ms |
| Defaults, navigation and route model, as it was | 48 ms | 54 ms, and half the frames came late |
| Defaults, navigation and route model, map redrawn in pieces | 38 ms | 46 ms |
| Only cameras and screen: defaults | 31 ms | 40 ms |
| Only cameras and screen: every extra on | 33 ms | 41 ms |
| The same with the dark edge around the speed, 2026-12-24 | 34 ms | 41 ms, none late |

The map was the problem: each redraw took 17 ms at once, every second frame. On the 3X it is now spread over a few frames and shown when it is complete.
All the extras together cost about 1.5 ms.
