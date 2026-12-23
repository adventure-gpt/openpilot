"""The training guide never comes up: after an installation, a factory reset, an update or a lost param. The terms do, once."""
import os
import subprocess
import sys
from unittest import mock

from openpilot.common.basedir import BASEDIR
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.common.version import terms_version, training_version
from openpilot.system.manager import manager
from openpilot.whiskers import policy
from openpilot.whiskers.tests.helpers import goes_onroad

FIRST_START = os.path.join(BASEDIR, "openpilot/whiskers/tests/first_start.py")


class TestFirstStart(OpenpilotTestCase):
  def test_manager_completes_it_on_every_start(self):
    params = Params()
    for before in (None, "0", "1"):  # nothing at all is what an installation and a factory reset leave
      params.clear_all()
      if before is not None:
        params.put("CompletedTrainingVersion", before, block=True)
      manager.manager_init()
      assert params.get("CompletedTrainingVersion") == training_version
      assert params.get("HasAcceptedTerms") == "0", "the terms are the operator's to accept"

  def test_a_new_guide_version_is_completed_too(self):
    with mock.patch.object(policy, "training_version", "99"):
      manager.manager_init()
      assert Params().get("CompletedTrainingVersion") == "99"
      assert policy.training_completed(Params())

  def test_the_param_is_not_needed(self):
    assert Params().get("CompletedTrainingVersion") is None
    assert policy.training_completed(Params())
    with mock.patch.object(policy, "TRAINING_GUIDE", True):
      assert not policy.training_completed(Params())


class TestDriving(OpenpilotTestCase):
  def test_drives_with_only_the_terms_accepted(self):
    Params().put("HasAcceptedTerms", terms_version, block=True)
    assert goes_onroad()

  def test_does_not_drive_before_the_terms(self):
    assert not goes_onroad()

  def test_control_upstream_waits_for_the_guide(self):
    Params().put("HasAcceptedTerms", terms_version, block=True)
    with mock.patch.object(policy, "TRAINING_GUIDE", True):
      assert not goes_onroad()


class TestScreens(OpenpilotTestCase):
  def _run(self, big: str, *command: str) -> subprocess.CompletedProcess:
    env = os.environ | {"RAYLIB_BACKEND": "headless", "BIG": big}
    return subprocess.run([sys.executable, *command], env=env, capture_output=True, text=True, timeout=120, cwd=BASEDIR)

  def test_3x(self):
    run = self._run("1", FIRST_START)
    assert run.returncode == 0, run.stderr[-3000:]

  def test_comma_four(self):
    run = self._run("0", FIRST_START)
    assert run.returncode == 0, run.stderr[-3000:]

  def test_control_upstream_shows_the_guide(self):
    upstream = "from openpilot.whiskers import policy; policy.TRAINING_GUIDE = True; from openpilot.common.prefix import OpenpilotPrefix;" + \
               "from openpilot.whiskers.tests import first_start\nwith OpenpilotPrefix(): first_start.main(None)"
    run = self._run("1", "-c", upstream)
    assert run.returncode != 0 and "AssertionError: <openpilot.selfdrive.ui.layouts.onboarding.OnboardingWindow" in run.stderr, run.stderr[-3000:]
