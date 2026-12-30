# Voice: spoken directions and voice commands

Ideas 22 and 46. Neither has been heard or used in the car yet.

## Spoken directions

Settings > Whiskers > Navigation > **Spoken Directions**, off by default since 2026-12-29. They need Navigation and a destination.

- A maneuver is said twice below about 29 mph ("In five hundred feet, turn left." and at the turn "Turn left."), three times from there
  (early at a quarter mile, or two miles on a highway). With metric units the distances are meters and kilometers.
- A second turn that follows closely is added: "Turn left. Then, turn right."
- Nothing is said off the route, after arrival, or while the route keeps changing. A new route is announced with "Recalculating.".
- A sentence that couldn't end before the turn is not started.
- An alert that makes a sound always goes first: it cuts off the speech, which doesn't come back. The volume follows the cabin noise like
  the alerts'.
- Street names are not said: everything is prerecorded, and nothing is synthesized on the 3X.

`voiced.py` chooses the sentence and sends `whiskersSpeech`; `soundd` reads the recordings in a thread, joins them and mixes them in.

## The recordings

`openpilot/selfdrive/assets/whiskers/voice/`, about 8.5 MB, 48 kHz mono 16 bit, ordinary git files (LFS objects would have to be in comma's
storage). Made with `openpilot/tools/whiskers/make_voice.py`: [Piper](https://github.com/OHF-Voice/piper1-gpl) 1.9.2 with the voice
`en_US-ljspeech-high` from [rhasspy/piper-voices](https://huggingface.co/rhasspy/piper-voices), trained from scratch on the
[LJ Speech dataset](https://keithito.com/LJ-Speech-Dataset/), which is in the public domain. Piper itself is GPL and is not part of the fork.
The test recordings in `openpilot/whiskers/tests/voice_data/` use the voices norman, kristin and bryce from the same source (public domain
datasets).

`python openpilot/tools/whiskers/check_voice.py` prints length, peak, loudness and silence of every file, and what a speech recognizer makes of
whole sentences.

## Voice commands

Settings > Whiskers > Navigation > **Voice Commands**, off by default, from the next drive. It needs the recognizer: the row **Voice
Recognizer** below it downloads about 44 MB (the [Vosk](https://alphacephei.com/vosk/) library from pypi.org and its small US English model from
alphacephei.com, both Apache 2.0, pinned by hash). Over SSH: `python -m openpilot.whiskers.voice_model`. It is kept in
`/data/whiskers/voice_model`, so updates keep it; a factory reset doesn't.

Say "Whiskers" after a short pause and, within four seconds:

| Say | What happens |
|---|---|
| take me home / take me to work | the saved destination is set |
| cancel the route | the route ends |
| bookmark this | like the flag on the screen (with a spoken note, if Spoken Notes is on) |
| how far | the distance and time left are said |
| mute directions, or directions off | no directions until "directions on" or the next drive |

Each command is answered with two short notes, a spoken reply and the reply on the screen. No command touches the driving. "Unmute" is not in
the recognizer's vocabulary, hence "directions on".

The sound is what `micd` already publishes while the car is on. `listend` keeps, logs and sends none of it, and only the answer ("Going home.")
is in the drive's log. **Record Microphone Audio** is a separate setting: while it is on, the drive's video has the cabin's sound, commands
included.

## How it was checked, and what only the car can answer

- Tests: `test_voice.py` (simulated city and highway approaches, two quick turns, reroutes, settings), `test_speech.py` (without speech the
  sound output is unchanged; alerts interrupt), `test_listen.py` (wake word, commands, other voices with synthetic car noise at 15 and 5 dB),
  `test_voice_files.py` (the recordings by numbers and by recognizer).
- A false alarm found this way: the recognizer only knows the phrases above and forces other talk into them ("he said Whiskers would not take me
  home" was heard as "Whiskers take me home"). "Whiskers" therefore has to start what is said. Expect to have to pause before it while people talk.
- On the PC the recognizer took about 4 % of one core of a desktop processor and about 180 MB of memory. Neither is measured on the 3X.
- Open, for the 3X: that the download works there and the library loads on AGNOS, processor load and memory, and the loudness.
- Open, for the car: whether the speech is easy to hear and well timed, how often commands are missed in real road noise, with the radio on and
  with people talking, and how often it wakes by mistake (an hour of recorded cabin sound through `check_voice.py`).
