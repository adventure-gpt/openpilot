# Ports from other forks: driving, power and sound

Five of the ports in [FORK-SURVEY.md](FORK-SURVEY.md). The screen ports are in [PORTS-SCREEN.md](PORTS-SCREEN.md). All settings are in Settings, Whiskers.
Tests: `openpilot/whiskers/tests/test_ports_drive.py`. **None of this has been tried in a car.**

## Relaxed follows farther (`WhiskersLongFollow`, on)

Upstream keeps 1.45 s for both Relaxed and Standard. With this on, Relaxed keeps 1.75 s, so the wheel's distance button cycles through 1.25, 1.45 and
1.75 s. Standard and Aggressive don't change, and with Relaxed not chosen the setting does nothing. Needs openpilot longitudinal. Read when the drive
starts. It lengthens the lead planner's gap only; the driving model's own braking is unchanged.

Checked: following distance in upstream's maneuver simulation, and the stopped, slow and cut-in scenarios of `lead_scenarios.py` with Relaxed are no
worse than without. Car: only to judge the taste.

## Ease off when steering is at its limit (`WhiskersSteerLimitSlowdown`, on)

From comma's experiment branch [`curve-speed-steering-saturation`](https://github.com/commaai/openpilot/tree/curve-speed-steering-saturation) (MIT,
`48106a093`), not merged upstream. When torque steering has been at its maximum for 0.4 s and is still behind, the plan gets the same gentle offset as
for a sharp curve: up to 0.5 m/s², changing by at most 0.5 m/s³ a second. The offset is on the driving model's wish, so the effect on the car can be
smaller than 0.5 m/s². The usual "Take Control" warning is unchanged. It works above 22 mph only (upstream doesn't judge saturation below), needs
openpilot longitudinal, and can't help in a corner the car can't make at all. Read when the drive starts.

Car: whether it saves any curve at all.

## Pause Steering on Signal (`WhiskersSignalPause`, 10 mph; off, 20, 25 or 30 mph)

Below the chosen speed, your own turn signal pauses the steering. Speed control goes on. The screen shows "Steering Paused" and the outline turns gray.
Steering comes back a second after the signal ends.

The rule is meant to be predictable from the driver's seat: **your own signal always means you steer, also at a turn on the route.** On the Sonata,
WhiskersPilot can't switch the signal on and may ask you to ("Signal Right for Your Turn"): you signal, and you steer that turn. A rule that depended on
what the map knows would sometimes steer and sometimes not, with nothing on the screen to tell which to expect.

Not paused: hazard lights, a lane change already under way, a signal WhiskersPilot switched on itself, and one it asked for to change lanes on the
route (it is going to do that change).

Things to know:

* The setting is read when the drive starts.
* Below the chosen speed a signal no longer starts a lane change. With 25 or 30 mph that includes the 20 mph and up where lane changes used to work.
* Once paused, it stays paused while the signal is on, until the car is 5 mph faster than the setting. So a forgotten signal doesn't leave you without
  steering on the highway. If it comes back with the signal still on, that signal starts no lane change by itself (a nudge still does).
* The tight turn warning is unchanged. It comes before the signal and says the same thing: you steer.
* No sound. You caused the pause; the screen says it. If in the car it turns out to be easy to miss, a soft tone is the next step.

Car: how letting go and taking back feel, and what the car's cluster shows meanwhile. Panda's limits are untouched; to panda it is the same as not steering.

## Shut down when parked (`WhiskersShutdownHours`, 30 h; 1, 3 or 8)

Upstream shuts down after 30 hours. This sets that time. The low voltage cutoff (11.8 V) and upstream's battery budget are unchanged and always win;
a missing or odd value means 30. While a copy is running, to the computer (`dashcam_sync.py`) or your own cloud, the time is the usual 30 hours.
The computer's copy leaves a note in `/dev/shm` with every request and counts as running for two minutes after the last one. The idea is FrogPilot's
`DeviceShutdown` (MIT); the code is ours.

Car: the real drain, and whether the 3X comes back on the next start every time.

## Engage and disengage chimes (`WhiskersChimeStyle`: current, soft, off)

Settings, Whiskers, Alerts, "Engage and Disengage Chimes", also on the phone page. The next chime has a change, without a restart, also while driving.

| Choice | On | Off |
|---|---|---|
| Current (default) | Upstream's `engage.wav`, A5 then B5 | Upstream's `disengage.wav`, A5 then G5 |
| Soft | E5 up to B5 | B5 down to E5 |
| Off | nothing | nothing when the driver does it |

Soft is about 5 dB quieter than Current, starts more slowly (25 ms instead of 16) and has no click between the notes. It is made from sine waves by
`openpilot/tools/whiskers/make_chimes.py`: nothing is sampled or taken from anywhere, and the same numbers give the same files. `--check` measures them.

**With Off, look at the screen.** Pressing cancel, braking, the parking brake and the main button end WhiskersPilot without a sound. So does the car's
own cruise control ending by itself, if that is what drives: openpilot gets the same event for it as for the cancel button. What still sounds:

- every warning, prompt and refusal, byte for byte the same in every style, also when it comes together with a disengagement;
- an end that WhiskersPilot decided on and that has only this chime, such as "Speed too low", and cruise that was on at the start. They play Current's.

A missing or broken file, an unknown value or a setting that can't be read means the usual chime. The sounds are ordinary files in git, not LFS.
Code: `whiskers/chime_style.py`, in `soundd.py` where a sound starts. Tests: `test_chimes.py`, also with the real selfdrived in front of soundd.

Car: how Soft sounds from the 3X's speaker, and whether it is heard over the road.

## Engage and disengage volume (`WhiskersChimeVolume`: normal, quiet, off only)

Quiet plays the two chimes, in either style, at 0.4 of the usual loudness (about 8 dB less). Off Only drops the engage chime. This setting never
silences the disengage chime, only the style Off above does. Every other sound is byte for byte the same in every setting.

Car: whether "quiet" is the right amount.
