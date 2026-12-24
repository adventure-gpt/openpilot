"""The recordings themselves: there, the right kind, equally loud, small, ordinary files, and understood by a recognizer."""
import unittest
from unittest import mock

from openpilot.common.basedir import BASEDIR
from openpilot.common.test import OpenpilotTestCase
from openpilot.tools.whiskers import check_voice
from openpilot.whiskers import voice_model
from openpilot.whiskers.listend import Recognizer
from openpilot.whiskers.tests.voice_model_for_tests import require_model
from openpilot.whiskers.voice_phrases import PHRASES, TONES


class TestRecordings(OpenpilotTestCase):
  def test_numbers(self):
    paths = sorted(check_voice.VOICE_DIR.glob("*.wav"))
    assert {p.stem for p in paths} == set(PHRASES) | set(TONES)
    assert sum(p.stat().st_size for p in paths) < 9e6
    for path in paths:
      assert path.read_bytes()[:4] == b"RIFF", f"{path.name} isn't an ordinary file"
      stats = check_voice.measure(path)
      assert stats["rate"] == 48000, path.name
      assert 0.15 < stats["seconds"] < 3.5, (path.name, stats)
      assert stats["peak"] <= 0.9, (path.name, stats)  # -1 dBFS, nothing clipped
      assert stats["lead"] < 0.1 and stats["tail"] < 0.15, (path.name, stats)
      if path.stem not in TONES:
        assert -19.0 < stats["db"] < -15.0, (path.name, stats)

  def test_ordinary_git_files(self):
    attributes = (check_voice.Path(BASEDIR) / ".gitattributes").read_text()
    assert "openpilot/selfdrive/assets/whiskers/voice/*.wav -filter" in attributes


class TestUnderstandable(unittest.TestCase):
  def test_sentences(self):
    with mock.patch.dict("os.environ"):
      require_model()
      results = check_voice.understood(Recognizer(voice_model.library_path(), voice_model.model_path(), None))
    for said, heard, share in results:
      print(f"{share:4.0%}  {said!r} -> {heard!r}")
    total = sum(share for _, _, share in results) / len(results)
    assert total >= 0.85, total
    assert min(share for _, _, share in results) >= 0.4
