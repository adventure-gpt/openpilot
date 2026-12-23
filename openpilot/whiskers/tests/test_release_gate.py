"""The release-channel gate is removed: developer features and WhiskersPilot longitudinal are never locked."""
from opendbc.car.car_helpers import interfaces
from opendbc.car.hyundai.values import CAR as HYUNDAI
from openpilot.common.params import Params, ParamKeyFlag
from openpilot.common.test import OpenpilotTestCase
from openpilot.common.version import RELEASE_BRANCHES
from openpilot.whiskers.policy import developer_features_locked


class TestReleaseGate(OpenpilotTestCase):
  def test_never_locked(self):
    for release in (False, True):
      assert not developer_features_locked(release)

  def test_alpha_long_defaults_on(self):
    params = Params()
    assert params.get_default_value("AlphaLongitudinalEnabled") is True
    assert params.get_default_value("NavigationEnabled") is True

  def test_manager_init_keeps_development_params_on_release_branch(self):
    """manager_init on a release-named branch must not clear AlphaLongitudinalEnabled (DEVELOPMENT_ONLY)."""
    from unittest import mock
    from openpilot.system.manager import manager
    params = Params()
    params.put_bool("AlphaLongitudinalEnabled", True, block=True)
    md = mock.MagicMock()
    md.release_channel = True
    md.tested_channel = True
    md.channel = RELEASE_BRANCHES[0]
    md.openpilot.version = "1.0.1"
    md.openpilot.git_commit = "0" * 40
    md.openpilot.git_commit_date = ""
    md.openpilot.git_origin = "https://github.com/adventure-gpt/openpilot"
    md.openpilot.git_normalized_origin = "github.com/adventure-gpt/openpilot"
    md.openpilot.is_dirty = False
    cleared = []
    real_clear_all = Params.clear_all
    def spy(self, flag):
      cleared.append(flag)
      return real_clear_all(self, flag)
    with mock.patch.object(manager, "get_build_metadata", return_value=md), \
         mock.patch.object(manager, "register", return_value="0123456789abcdef"), \
         mock.patch.object(Params, "clear_all", spy):
      manager.manager_init()
    assert ParamKeyFlag.DEVELOPMENT_ONLY not in cleared, "release gate cleared DEVELOPMENT_ONLY params"
    assert params.get_bool("AlphaLongitudinalEnabled")
    assert params.get_bool("IsReleaseBranch"), "IsReleaseBranch still reports the truth; only the gate is gone"

  def test_sonata_openpilot_longitudinal_on_release(self):
    """With the toggle on, the 2020 Sonata gets WhiskersPilot longitudinal even on a release-named branch."""
    CarInterface = interfaces[HYUNDAI.HYUNDAI_SONATA]
    fingerprint = {i: {} for i in range(8)}
    for release in (False, True):
      CP = CarInterface.get_params(HYUNDAI.HYUNDAI_SONATA, fingerprint, [], alpha_long=True,
                                   is_release=developer_features_locked(release), docs=False)
      assert CP.alphaLongitudinalAvailable
      assert CP.openpilotLongitudinalControl
