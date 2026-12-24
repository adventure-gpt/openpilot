"""Voice commands: the wake word, what each command does, and recordings made with other voices run through the recognizer in car noise."""
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.navigation import destinations
from openpilot.tools.whiskers import check_voice
from openpilot.whiskers import listend, voice_model
from openpilot.whiskers.listend import UNKNOWN, Listener, WakeWord, Word, perform
from openpilot.whiskers.tests.voice_model_for_tests import require_model

DATA = Path(__file__).with_name("voice_data")


def words(text: str, start: float = 1.0, confidence: float = 1.0) -> list[Word]:
  return [Word(word, confidence, start + i * 0.4, start + i * 0.4 + 0.3) for i, word in enumerate(text.split())]


class TestWakeWord(OpenpilotTestCase):
  def test_in_one_breath(self):
    for phrase, command in listend.COMMANDS.items():
      assert WakeWord().feed(words(f"whiskers {phrase}")) == command, phrase

  def test_after_a_pause(self):
    wake = WakeWord()
    assert wake.feed(words("whiskers", 1.0)) is None
    assert wake.feed(words(UNKNOWN, 2.0)) is None, "noise in between doesn't count"
    assert wake.feed(words("take me home", 2.5)) == "home"
    assert wake.feed(words("take me home", 6.0)) is None, "once"

  def test_wake_word_starts_what_is_said(self):
    assert WakeWord().feed(words(f"{UNKNOWN} whiskers take me home")) is None, "in the middle of a sentence"
    assert WakeWord().feed(words("is whiskers take me home")) is None
    after_a_pause = [Word(UNKNOWN, 1.0, 0.0, 0.5), *words("whiskers take me home", 1.0)]
    assert WakeWord().feed(after_a_pause) == "home"
    wake = WakeWord()
    assert wake.feed(words(f"whiskers {UNKNOWN}")) is None and wake.feed(words("take me home", 2.0)) is None, "the sentence went on"

  def test_too_late(self):
    wake = WakeWord()
    wake.feed(words("whiskers", 1.0))
    assert wake.feed(words("take me home", 6.0)) is None

  def test_refused(self):
    for text in ("take me home", "take whiskers", f"whiskers {UNKNOWN} take me home", "whiskers take me", "whiskers how how far"):
      assert WakeWord().feed(words(text)) is None, text
    wake = WakeWord()
    wake.feed(words("whiskers"))
    assert wake.feed(words(f"{UNKNOWN} the", 2.0)) is None and wake.feed(words("take me home", 3.0)) is None, "something else was said"

  def test_confidence(self):
    assert WakeWord().feed([Word("whiskers", 0.7, 0, 0.5), *words("take me home")]) is None
    assert WakeWord().feed([Word("whiskers", 1.0, 0, 0.5), *words("take me home", confidence=0.7)]) is None
    mixed = words("take me home")
    mixed[1] = Word("me", 0.4, mixed[1].start, mixed[1].end)
    assert WakeWord().feed([Word("whiskers", 1.0, 0, 0.5), *mixed]) is None


class TestCommands(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.params = Params()
    self.params.put_bool("NavigationEnabled", True, block=True)

  def test_home_and_work(self):
    assert perform("home", self.params) == "no_home" and destinations.current(self.params) is None
    destinations.set_favorite(self.params, "home", destinations.make_place(32.7317, -117.1465, "Balboa Park"))
    assert perform("home", self.params) == "going_home"
    assert destinations.current(self.params)["place_name"] == "Balboa Park"
    assert perform("work", self.params) == "no_work"

  def test_navigation_off(self):
    self.params.put_bool("NavigationEnabled", False, block=True)
    assert perform("home", self.params) == "navigation_off"

  def test_cancel(self):
    assert perform("cancel", self.params) == "no_route"
    destinations.set_destination(self.params, destinations.make_place(32.7317, -117.1465))
    assert perform("cancel", self.params) == "route_canceled" and destinations.current(self.params) is None

  def test_the_others(self):
    assert [perform(c, self.params) for c in ("bookmark", "how_far", "mute", "unmute")] == ["bookmarked", "how_far", "muted", "unmuted"]

  def test_listener_reports_only_with_the_setting(self):
    class Heard:
      def accept(self, audio):
        return words("whiskers how far")
    listener = Listener(Heard(), self.params)
    assert listener.hear(b"") is None and self.params.get("WhiskersVoiceHeard") is None, "off by default"
    self.params.put_bool("WhiskersVoiceCommands", True, block=True)
    assert listener.hear(b"") == "how_far"
    heard = self.params.get("WhiskersVoiceHeard")
    assert heard["reply"] == "how_far" and 0 <= time.monotonic() - heard["at"] < 5
    assert set(heard) == {"reply", "at"}, "neither sound nor words are kept"


class TestModelDownload(OpenpilotTestCase):
  def test_wrong_file_is_not_used(self):
    class Response:
      def __enter__(self):
        return self

      def __exit__(self, *args):
        pass

      def raise_for_status(self):
        pass

      def iter_content(self, size):
        yield b"not the file"

    with mock.patch.dict("os.environ", {"WHISKERS_VOICE_DIR": str(Path(self.tmp_path()) / "voice")}), \
         mock.patch.object(voice_model.requests, "get", return_value=Response()):
      with self.assertRaises(ValueError):
        voice_model.download()
      assert not voice_model.installed() and not voice_model.folder().exists()

  def test_archive_paths_stay_inside(self):
    folder = Path(self.tmp_path())
    with zipfile.ZipFile(folder / "a.zip", "w") as z:
      z.writestr("vosk/libvosk.so", "x")
      z.writestr("vosk/../../outside.so", "x")
    voice_model._extract(folder / "a.zip", folder / "out", lambda name: name.startswith("vosk/"))
    assert (folder / "out/vosk/libvosk.so").is_file() and not (folder / "outside.so").exists()

  def test_missing(self):
    with mock.patch.dict("os.environ", {"WHISKERS_VOICE_DIR": str(Path(self.tmp_path()) / "nothing")}):
      assert not voice_model.installed()

  def tmp_path(self) -> str:
    import tempfile
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    return folder.name


class TestRecognizer(unittest.TestCase):
  """Phrases of three Piper voices that the fork's own recordings aren't made with."""

  @classmethod
  def setUpClass(cls):
    cls.environ = mock.patch.dict("os.environ")
    cls.environ.start()
    cls.addClassCleanup(cls.environ.stop)
    require_model()
    cls.recognizer = listend.Recognizer(voice_model.library_path(), voice_model.model_path())

  def run_files(self, snr: float | None) -> tuple[int, int, list[str]]:
    """(commands understood, commands said, false alarms)"""
    understood, said, false = 0, 0, []
    for seed, path in enumerate(sorted(DATA.glob("*.wav"))):
      name = path.stem.split("__")[0]
      expected = [] if name == "no_wake" or name.startswith("talk") else [name]
      x, rate = check_voice.read(path)
      assert rate == listend.SAMPLE_RATE
      heard = check_voice.commands_in(self.recognizer, check_voice.as_microphone(x, snr, seed))
      if expected:
        said += 1
        understood += heard == expected
      if heard not in ([], expected):
        false.append(f"{path.stem}: {heard}")
      elif heard != expected:
        print("missed", path.stem, "at", snr, "dB")
    return understood, said, false

  def test_quiet_and_noisy(self):
    for snr in (None, 15.0, 5.0):
      understood, said, false = self.run_files(snr)
      print(f"{snr} dB: {understood} of {said} commands, false alarms: {false}")
      assert said == 21 and understood >= said - (1 if snr is None else 3), (snr, understood)
      assert not false, false

  def test_the_directions_never_wake_it(self):
    audio = b"".join(check_voice.as_microphone(check_voice.spoken(clips)) for clips in check_voice.SENTENCES)
    assert check_voice.commands_in(self.recognizer, audio) == []
