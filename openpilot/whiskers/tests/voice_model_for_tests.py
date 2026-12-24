"""The recognizer for the tests: downloaded once, from its public source, with its pinned hash. Tests that need it are skipped without a network."""
import os
import tempfile
import unittest

import requests

from openpilot.whiskers import voice_model


def require_model() -> None:
  """Points voice_model at a folder shared by the test modules, and fills it. A wrong file fails; no network skips."""
  os.environ["WHISKERS_VOICE_DIR"] = os.path.join(tempfile.gettempdir(), "whiskers_voice_for_tests")
  if not voice_model.installed():
    try:
      voice_model.download()
    except requests.RequestException as e:
      raise unittest.SkipTest(f"the recognizer can't be downloaded: {type(e).__name__}") from None
