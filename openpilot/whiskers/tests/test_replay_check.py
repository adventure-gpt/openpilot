"""The process replay gate: what differs from upstream on purpose passes, anything else doesn't."""
import unittest

from openpilot.tools.whiskers import replay_check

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


if __name__ == "__main__":
  unittest.main()
