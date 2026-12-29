"""The process replay gate: what differs from upstream on purpose passes, anything else doesn't."""
import contextlib
import io
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openpilot.common.params import Params
from openpilot.selfdrive.test.process_replay import process_replay
from openpilot.tools.whiskers import replay_check, replay_upstream
from openpilot.whiskers import features

REPORT = """***** tested against commit abc *****
***** differences for segment regenA|2025--0 *****
*** process: selfdrived ***
\tref: https://example/ref.zst
\tnew: /tmp/new.zst

\t('change', 'selfdriveState.alertText1', ('WARNING: This branch is not tested', 'Be ready to take over at any time'))
\t('change', 'selfdriveState.alertText2', ('replay', 'WhiskersPilot (replay), driver monitoring is off'))
*** process: dmonitoringd ***
\tref: r
\tnew: n

\t('change', 'driverMonitoringState.alertLevel', ('one', 'none'))
\t('change', 'valid', (False, True))
*** process: controlsd ***
\tref: r
\tnew: n

*** process: card ***
\tref: r
\tnew: n

*** process: plannerd ***
\tref: r
\tnew: n

"""


class TestReplayCheck(unittest.TestCase):
  def test_on_purpose(self):
    assert replay_check.check(REPORT) == ([], 4, 1)

  def test_anything_else_is_a_problem(self):
    for line in ("('change', 'longitudinalPlan.accels.3', (1.0, 1.1))", "('add', 'longitudinalPlan.accels', [(3, 0.1)])",
                 "logs are not same length: 5 VS 6", "('change', 'valid', (False, True))"):
      problems = replay_check.check(REPORT + f"\t{line}\n")[0]
      assert len(problems) == 1 and problems[0].startswith("plannerd: "), line

  def test_another_alert_is_a_problem(self):
    other = REPORT.replace("'Be ready to take over at any time'", "'TAKE CONTROL IMMEDIATELY'")
    assert replay_check.check(other)[0] == ["selfdrived: selfdriveState.alertTextN (1 times)"]

  def test_nothing_compared_is_a_problem(self):
    assert replay_check.check("***** tested against commit abc *****\n")[0]
    assert "controlsd" in replay_check.check(REPORT.replace("*** process: controlsd ***", "*** process: lagd ***"))[0][0]

  def run_with(self, text: str, *args: str) -> tuple[int, str]:
    with TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()) as out:
      file = Path(folder) / "diff.txt"
      file.write_text(text, encoding="utf-8")
      with mock.patch.object(sys, "argv", ["replay_check.py", *args, str(file)]):
        return replay_check.main(), out.getvalue()

  def test_settings(self):
    """With the settings as they come: what they change on which car, which is no failure."""
    changed = REPORT.replace("regenA|2025--0", "regenACF84CCF482|2024-08-30--03-21-55--0") + "\t('change', 'longitudinalPlan.aTarget', (0.1, -0.4))\n"
    code, said = self.run_with(changed, "--settings")
    assert code == 0 and "MAZDA, plannerd: longitudinalPlan.aTarget (1 times)" in said, said
    assert self.run_with(changed)[0] == 1, "without --settings it is a failure"
    code, said = self.run_with(REPORT, "--settings")
    assert code == 0 and said.endswith("none\n"), said
    assert self.run_with(REPORT.replace("*** process: controlsd ***", "*** process: lagd ***"), "--settings")[0] == 1
    assert self.run_with("", "--settings")[0] == 1


class TestReplayUpstream(unittest.TestCase):
  def test_off(self):
    settings = replay_upstream.off()
    assert {"WhiskersSmoothStops", "WhiskersSteerLimitSlowdown"} <= settings.keys()
    params = Params()
    for param, value in settings.items():
      assert features.value(params, param), f"{param} isn't on by default"
      params.put(param, value, block=True)
    left = [feature.param for feature in features.of(features.Place.DRIVING) if features.on(params, feature.param)]
    assert not left, f"still on: {left}"

  def test_reaches_the_replay(self):
    """The replayed processes get their settings from generate_params_config, by that name."""
    with mock.patch.object(process_replay, "generate_params_config", process_replay.generate_params_config), \
         mock.patch.object(replay_upstream.runpy, "run_path") as run, mock.patch.object(sys, "argv", ["replay_upstream.py", "-j2"]):
      replay_upstream.main()
      made = process_replay.generate_params_config(custom_params={"IsMetric": True})
      assert sys.argv == [str(replay_upstream.TEST), "-j2"]
    assert run.call_args.args == (str(replay_upstream.TEST),) and replay_upstream.TEST.is_file()
    assert made["IsMetric"] is True and made["OpenpilotEnabledToggle"] is True
    assert replay_upstream.off().items() <= made.items()


if __name__ == "__main__":
  unittest.main()
