"""soundd with speech: without any the output is what it was, an alert always goes first, and sentences play without gaps."""
import tempfile
import time
import wave
from pathlib import Path

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.ui.soundd import AudibleAlert, Soundd
from openpilot.whiskers.speech_player import SpeechPlayer
from openpilot.whiskers.voiced import speech_message

FRAMES = 4096


def write(folder: Path, name: str, value: int, frames: int, rate: int = 48000) -> None:
  with wave.open(str(folder / f"{name}.wav"), "wb") as f:
    f.setnchannels(1)
    f.setsampwidth(2)
    f.setframerate(rate)
    f.writeframes(np.full(frames, value, dtype=np.int16).tobytes())


def loaded(player: SpeechPlayer) -> None:
  end = time.monotonic() + 5
  while player._sound is None:
    assert time.monotonic() < end, "not loaded"
    time.sleep(0.01)


def block(soundd: Soundd) -> np.ndarray:
  out = np.full((FRAMES, 1), 7, dtype=np.float32)
  soundd.callback(out, FRAMES, None, None)
  return out[:, 0]


class Clips(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder = Path(folder.name)
    write(self.folder, "a", 8192, 5000)
    write(self.folder, "b", -16384, 2000)
    write(self.folder, "slow", 100, 2000, rate=22050)


class TestPlayer(Clips):
  def test_joined_without_a_gap(self):
    player = SpeechPlayer(self.folder)
    player.say(["a", "b"])
    loaded(player)
    out = np.zeros(8000, dtype=np.float32)
    for i in range(0, 8000, 1000):
      player.mix(out[i:i + 1000], 0.5, False)
    assert np.all(out[:5000] == 0.125) and np.all(out[5000:7000] == -0.25) and np.all(out[7000:] == 0)
    assert not player.playing

  def test_missing_or_wrong(self):
    player = SpeechPlayer(self.folder)
    for clips in (["a", "c"], ["slow"], ["../a"], [], ["a"] * 17):
      assert player.load(clips) is None, clips
    player.say(["c"])
    time.sleep(0.2)
    assert not player.playing

  def test_stop_and_replace(self):
    player = SpeechPlayer(self.folder)
    player.say(["a"])
    loaded(player)
    player.mix(np.zeros(100, dtype=np.float32), 1.0, False)
    player.say(["b"])
    loaded(player)
    out = np.zeros(100, dtype=np.float32)
    player.mix(out, 1.0, False)
    assert np.all(out == -0.5), "the new one from its beginning"
    player.stop()
    out[:] = 0
    player.mix(out, 1.0, False)
    assert np.all(out == 0) and not player.playing


class TestSounddSpeech(Clips):
  def soundd(self) -> Soundd:
    soundd = Soundd()
    soundd.speech = SpeechPlayer(self.folder)
    soundd.current_volume = 1.0
    return soundd

  def test_without_speech_nothing_changes(self):
    for alert in (AudibleAlert.none, AudibleAlert.engage, AudibleAlert.prompt, AudibleAlert.promptRepeat, AudibleAlert.warningImmediateSystem):
      new, plain = self.soundd(), self.soundd()
      for s in (new, plain):
        s.update_alert(alert)
      for _ in range(20):
        assert np.array_equal(block(new), plain.get_sound_data(FRAMES)), alert

  def test_an_alert_interrupts(self):
    for alert in (AudibleAlert.engage, AudibleAlert.promptRepeat, AudibleAlert.warningImmediateSystem):
      new, plain = self.soundd(), self.soundd()
      write(self.folder, "long", 8192, 100000)
      new.speech.say(["long"])
      loaded(new.speech)
      assert np.all(block(new) == 0.25)
      for s in (new, plain):
        s.update_alert(alert)
      for _ in range(5):
        assert np.array_equal(block(new), plain.get_sound_data(FRAMES)), "byte for byte the alert"
      assert not new.speech.playing, "and the sentence doesn't come back"

  def test_a_silent_chime_cuts_nothing_off(self):
    soundd = self.soundd()
    soundd.update_alert(AudibleAlert.engage)
    soundd.chime_gain = 0.0  # "Off" of Engage and Disengage Chimes, or "Off Only" of their volume
    assert not soundd.alert_audible()

  def test_after_a_chime_that_has_ended(self):
    soundd = self.soundd()
    soundd.update_alert(AudibleAlert.engage)
    while soundd.alert_audible():
      block(soundd)
    soundd.speech.say(["a"])
    loaded(soundd.speech)
    assert np.all(block(soundd) == 0.25)

  def test_volume_follows_the_cabin(self):
    soundd = self.soundd()
    soundd.current_volume = 0.5
    soundd.speech.say(["a"])
    loaded(soundd.speech)
    assert np.all(block(soundd) == 0.125)

  def test_from_messages(self):
    soundd = self.soundd()
    sm = messaging.SubMaster(['whiskersSpeech'])
    sm.update_msgs(1.0, [speech_message(1, ["a"]).as_reader()])
    soundd.update_speech(sm)
    loaded(soundd.speech)
    sm.update_msgs(2.0, [])
    soundd.update_speech(sm)
    assert soundd.speech.playing, "nothing new, nothing changes"
    sm.update_msgs(3.0, [speech_message(0, []).as_reader()])
    soundd.update_speech(sm)
    assert not soundd.speech.playing

  def test_nothing_is_read_at_start(self):
    soundd = Soundd()
    assert soundd.speech._thread is None and soundd.speech._sound is None
