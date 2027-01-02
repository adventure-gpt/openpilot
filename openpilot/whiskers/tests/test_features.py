"""The list of features: its defaults, its settings, and the places where the features are plugged in."""
import json
import unittest
from dataclasses import replace
from unittest.mock import MagicMock, patch

import openpilot.cereal.messaging as messaging
from opendbc.car.interfaces import ACCEL_MIN
from openpilot.cereal import custom
from openpilot.common.basedir import BASEDIR
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.selfdrived.events import Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert
from openpilot.system.manager import manager
from openpilot.system.manager.process_config import managed_processes
from openpilot.tools.whiskers import feature_table
from openpilot.whiskers import features, new_defaults, notices, processes, slowdowns
from openpilot.whiskers.features import FEATURES, Place
from openpilot.whiskers.tests.test_dm_off import sonata_cp

# decided with the operator, or because nobody has tried it in the car: a change here is a decision, not a cleanup
OFF = {"WhiskersFactoryCameraLead", "WhiskersIgnoreRadarPoints", "WhiskersSetSpeedButtons", "WhiskersLowSpeedTorque",
       "WhiskersTryTurns", "WhiskersLowSpeedTorqueRate", "WhiskersTailnetPage", "WhiskersRoadConditions", "WhiskersFastGps",
       "WhiskersVoiceCommands", "WhiskersBookmarkNotes", "WhiskersLearnedStops",
       "WhiskersUnansweredStop"}  # the last: the operator doesn't want it, 2026-12-30


class TestList(OpenpilotTestCase):
  def test_defaults(self):
    params = Params()
    for param, default in new_defaults.ALSO.items():
      assert params.get_default_value(param) == default, param
    for feature in FEATURES:
      default = params.get_default_value(feature.param)  # manager writes "" as an empty file, which reads as none: it has no default instead
      assert ("" if default is None else default) == feature.default, f"{feature.param}: params_keys.h and features.py don't agree"
      assert features.value(params, feature.param) == feature.default, feature.param
    assert OFF <= {feature.param for feature in FEATURES if not feature.default}, "something that isn't tried is on by default"
    gentler = {"WhiskersSmoothStops", "WhiskersLongFollow", "WhiskersLearnedSteering", "WhiskersSteerLimitSlowdown",
               "WhiskersFullStop", "WhiskersEarlyBraking", "WhiskersCurveSpeed", "WhiskersLeadRoom",  # the operator's choice, first drives
               "WhiskersKeepSpeed", "WhiskersCalmModel", "WhiskersCoastDown",  # and after them: hold the speed...
               "WhiskersLaneGuard", "WhiskersKeepRight",  # ...and the place in the road
               "WhiskersStopNormal", "WhiskersStopAggressive", "WhiskersGoNormal", "WhiskersGoAggressive",  # what he liked of each driving mode
               "WhiskersStopAtLine",  # "about a meter too far back from the line", 2026-12-31
               "WhiskersLimoStop",  # he asked for it, 2026-12-30
               "WhiskersCrawlSeen",  # takes braking away that only the radar's object reports would add
               # the operator's choice, 2026-12-30: every drive from now on is a test drive
               "WhiskersBendSpeed", "WhiskersTurnSpeed", "WhiskersLaneEnds", "WhiskersMapCurves", "WhiskersCameraSlowdown",
               "WhiskersMergeRoom", "WhiskersSignalTurn",
               "WhiskersDashSpeed",  # it only makes the car slower, by 1 to 2 mph
               "WhiskersSteadyFollow",  # it only gives less gas
               "WhiskersHillSpeed",  # he wants the set speed held, 0x3a
               "WhiskersSecondWitness", "WhiskersEarlySlowdown", "WhiskersRadarLead", "WhiskersLaneGuardRoom", "WhiskersLearnedCurves",
               "WhiskersLearnedMargin", "WhiskersDashDistance", "WhiskersLimitPress", "WhiskersSeenStops",
               "WhiskersLimitOver", "WhiskersSignalPause",  # his choice, 2026-12-30: "assume my next drives ARE TEST drives"
               "WhiskersFinishTurn",  # gives the steering back after the driver's own beginning, instead of a second after the signal
               "WhiskersSpasSteering",  # his choice, 2026-12-31: on in the regular build. Its switch is new, not the steering
               "WhiskersSpasReturns",  # the same: Bryan asked for it
               "WhiskersCloseFollow",  # the operator's wish, 2027-01-02
               "WhiskersSoftStart",  # mends the wheel's swing after the driver's own turn on 00000054
               "WhiskersSpasOnTime",  # mends angle steering's timing, the biggest thing the driver of 00000054 corrected
               "WhiskersSpasHoldAtStop",  # 2027-01-01, new features are on
               "WhiskersSpasStraighten",  # his choice, 2026-12-31. Only in Park
               "WhiskersSpasLightTouch",  # he asked for it, 2027-01-01: "easier to give way to his hand"
               "WhiskersSpasTorqueBegins",  # the same: every drive is a test drive. Only after the power steering has failed him in a turn
               "WhiskersSignalAtStop"}  # keeps a lane change from beginning, and never begins one
    assert {feature.param for feature in features.of(Place.DRIVING) if feature.default} == gentler, "what drives differently is off until it was tried"

  def test_complete(self):
    assert len({feature.param for feature in FEATURES}) == len(FEATURES) == sum(len(features.of(place)) for place in Place)
    for feature in FEATURES:
      assert feature.title and feature.description.endswith("."), feature.param
      if feature.choices:
        assert feature.default in [choice for choice, _ in feature.choices] and 2 <= len(feature.choices) <= 7, feature.param
      else:
        assert isinstance(feature.default, bool), feature.param

  def test_values(self):
    params = Params()
    params.put_bool("WhiskersStopAhead", False, block=True)
    assert not features.on(params, "WhiskersStopAhead")
    params.put("WhiskersAttentionCheck", 60, block=True)
    assert features.value(params, "WhiskersAttentionCheck") == 60
    params.put("WhiskersAttentionCheck", 0, block=True)
    assert features.value(params, "WhiskersAttentionCheck") == 0
    params.put("WhiskersAttentionCheck", 61, block=True)  # over SSH
    assert features.value(params, "WhiskersAttentionCheck") == features.BY_PARAM["WhiskersAttentionCheck"].default
    for feature in FEATURES:
      if feature.waits_for:
        params.put_bool(feature.param, True, block=True)
        assert not features.on(params, feature.param), f"{feature.param} can't work yet, and may not look as if it did"
    assert set(json.loads(json.dumps(features.settings(params)))) == {feature.param for feature in FEATURES}

  def test_nobody_has_tried_it_is_said_once(self):
    for feature in FEATURES:
      assert "tried" not in feature.description.lower(), f"{feature.param}: Settings adds that sentence by itself, while untried is set"

  def test_guide(self):
    assert feature_table.DOC.read_text(encoding="utf-8") == feature_table.text(), "run openpilot/tools/whiskers/feature_table.py"


class TestNewDefaults(OpenpilotTestCase):
  def test_an_installed_device_follows(self):
    params = Params()
    for param, before in new_defaults.BEFORE.items():
      params.put(param, before, block=True)
    params.put("WhiskersSpeedChime", 10, block=True)  # chosen
    assert set(new_defaults.follow(params)) == set(new_defaults.BEFORE) - {"WhiskersSpeedChime", "WhiskersAttentionCheck"}  # the latter is off again
    assert params.get("WhiskersSpeedChime") == 10
    now = {feature.param: feature.default for feature in FEATURES} | new_defaults.ALSO
    assert all(params.get(param) == now[param] for param in new_defaults.BEFORE if param != "WhiskersSpeedChime")
    params.put_bool("WhiskersNightScreen", False, block=True)
    assert not new_defaults.follow(params) and params.get("WhiskersNightScreen") is False, "turned off since, so it stays off"

  def test_attention_follows_unless_it_was_chosen(self):
    """2026-12-29: from an hour to ten minutes, then the question off, and on the 30th the stop too. What the device had written down before is
    what counts."""
    for known, minutes, after in ((60, 60, 0), (10, 10, 0), (10, 30, 30), (10, 60, 60), (10, 0, 0)):
      params = Params()
      params.put(new_defaults.PARAM, {feature.param: feature.default for feature in FEATURES} | new_defaults.ALSO |
                 {"WhiskersAttentionCheck": known, "WhiskersUnansweredStop": True}, block=True)
      params.put("WhiskersAttentionCheck", minutes, block=True)
      params.put_bool("WhiskersUnansweredStop", True, block=True)
      new_defaults.follow(params)
      assert params.get("WhiskersAttentionCheck") == after and params.get("WhiskersUnansweredStop") is False
      assert not new_defaults.follow(params) and params.get("WhiskersUnansweredStop") is False

  def test_one_that_was_left_out_at_first(self):
    """Stronger Emergency Braking is on by default since the day before the others, and devices had written down the others already."""
    params = Params()
    params.put(new_defaults.PARAM, {feature.param: feature.default for feature in FEATURES}, block=True)
    params.put_bool("WhiskersStrongBraking", False, block=True)
    params.put_bool("WhiskersNightScreen", False, block=True)
    assert new_defaults.follow(params) == ["WhiskersStrongBraking"] and params.get("WhiskersStrongBraking") is True
    params.put_bool("WhiskersStrongBraking", False, block=True)
    assert not new_defaults.follow(params) and params.get("WhiskersStrongBraking") is False, "turned off since, so it stays off"

  def test_the_cloud_stays_off_while_comma_gets_the_drives(self):
    params = Params()
    params.put_bool("WhiskersCloud", False, block=True)
    params.put_bool("WhiskersCommaServers", True, block=True)
    assert not new_defaults.follow(params) and params.get("WhiskersCloud") is False

  def test_the_next_change(self):
    params = Params()
    assert not new_defaults.follow(params), "a new installation has them already"
    params.put_bool("WhiskersLearnedStops", False, block=True)
    params.put_bool("WhiskersStopAhead", False, block=True)
    params.put_bool("WhiskersStopColors", True, block=True)  # as manager writes it
    turned = ("WhiskersLearnedStops", "WhiskersStopAhead", "WhiskersStopColors")
    changed = [replace(feature, default=not feature.default) if feature.param in turned else feature for feature in FEATURES]
    with patch.object(new_defaults, "FEATURES", changed):
      assert set(new_defaults.follow(params)) == {"WhiskersLearnedStops", "WhiskersStopColors"}
      assert params.get("WhiskersStopColors") is False, "on only because that was the default"
      assert params.get("WhiskersLearnedStops") is True and params.get("WhiskersStopAhead") is False
      assert not new_defaults.follow(params)

  def test_manager_does_it(self):
    params = Params()
    params.put_bool("WhiskersLargeText", False, block=True)
    manager.manager_init()
    assert params.get("WhiskersLargeText") is True and set(params.get(new_defaults.PARAM)) == {*features.BY_PARAM, *new_defaults.ALSO}


class TestProcesses(OpenpilotTestCase):
  def test_only_with_their_settings(self):
    params, CP = Params(), sonata_cp()
    params.put_bool("NavigationEnabled", True, block=True)

    def running(started: bool) -> set[str]:
      return {name for name in processes.NOT_NEEDED_TO_DRIVE - {"encoderd", "researchd"} if managed_processes[name].should_run(started, params, CP)}
    assert running(True) == {"mapinfod", "roadmemd", "signsd"} and running(False) == set(), "nothing is said unless somebody turns it on"
    for param, value in (("WhiskersRoadMemory", False), ("WhiskersSignCamera", False), ("WhiskersSeenStops", 0)):
      params.put(param, value, block=True)
    params.put_bool("WhiskersSpokenDirections", True, block=True)
    assert running(True) == {"mapinfod", "voiced"} and running(False) == set()
    params.put_bool("NavigationEnabled", False, block=True)
    assert running(True) == {"mapinfod"}
    for param in ("WhiskersRoadConditions", "WhiskersVoiceCommands", "WhiskersCloud"):
      params.put_bool(param, True, block=True)
    assert running(True) == {"mapinfod", "voiced", "listend"} and running(False) == set(), "the cloud needs an address"
    params.put_bool("NavigationEnabled", True, block=True)
    params.put("WhiskersCloudUrl", "http://cloud.example", block=True)
    assert running(True) == {"mapinfod", "voiced", "listend", "roadinfod", "cloudd"} and running(False) == {"cloudd"}


def an_alert(text: str) -> Alert:
  return Alert(text, "", AlertStatus.normal, AlertSize.small, Priority.LOWER, VisualAlert.none, AudibleAlert.none, .2)


class TestNotices(OpenpilotTestCase):
  def test_first_one_that_is_on(self):
    params = Params()
    board = notices.Notices(params)
    assert [type(source) for _, source in board.sources] == [source for _, source in notices.SOURCES]
    first, second = MagicMock(), MagicMock()
    first.update.return_value, second.update.return_value = an_alert("first"), an_alert("second")
    board.sources = [("WhiskersStopAhead", first), ("WhiskersLeadDeparture", second)]
    board.read_settings(params)
    assert board.update(None, None, True, "", False).alert_text_1 == "first" and second.update.called, "the second one keeps up"
    params.put_bool("WhiskersStopAhead", False, block=True)
    board.read_settings(params)
    assert board.update(None, None, True, "", False).alert_text_1 == "second"

  def test_a_failure_stays_alone(self):
    board = notices.Notices(Params())
    broken, fine = MagicMock(), MagicMock()
    broken.update.side_effect, fine.update.return_value = ZeroDivisionError, an_alert("fine")
    board.sources = [("", broken), ("WhiskersLeadDeparture", fine)]
    board.on[""] = True
    for _ in range(3):
      assert board.update(None, None, True, "", False).alert_text_1 == "fine"
    assert broken.update.call_count == 1

  def test_selfdrived_gets_the_messages(self):
    assert all(service in messaging.SERVICE_LIST for service in notices.SERVICES + slowdowns.SERVICES)


def long_cp():
  """With openpilot in charge of the speed."""
  CP = sonata_cp()
  CP.openpilotLongitudinalControl = True
  return CP


class Slow:
  hold = False

  def __init__(self, CP, dt):
    self.wanted: float | None = None

  def reset(self):
    self.wanted = None

  def update(self, sm, v_ego, a_ego, planned):
    if self.wanted == "broken":
      raise RuntimeError
    return self.wanted

  def fill(self, wish):
    wish.active, wish.accel = self.wanted is not None, self.wanted or 0.0


class TestSlowdowns(OpenpilotTestCase):
  def make(self):
    with patch.object(slowdowns, "SOURCES", (("WhiskersMapCurves", "mapCurve", Slow), ("WhiskersUnansweredStop", "unansweredStop", Slow))):
      return slowdowns.Slowdowns(long_cp(), DT_MDL)

  def test_off(self):
    params = Params()
    on = {field for param, field, _ in slowdowns.SOURCES if features.BY_PARAM[param].default}
    assert set(slowdowns.Slowdowns(long_cp(), DT_MDL).sources) == on, "what is on by default"
    for param, _, _ in slowdowns.SOURCES:
      params.put_bool(param, False, block=True)
    assert slowdowns.Slowdowns(long_cp(), DT_MDL).sources == {}, "with every setting off the plan isn't touched"

  def test_not_with_the_cars_own_cruise(self):
    params = Params()
    for param, _, _ in slowdowns.SOURCES:
      params.put_bool(param, True, block=True)
    CP = long_cp()
    assert len(slowdowns.Slowdowns(CP, DT_MDL).sources) == len(slowdowns.SOURCES)
    CP.openpilotLongitudinalControl = False
    assert not slowdowns.Slowdowns(CP, DT_MDL).sources

  def test_only_slower(self):
    params = Params()
    for param in ("WhiskersMapCurves", "WhiskersUnansweredStop"):
      params.put_bool(param, True, block=True)
    slow = self.make()
    curve, stop = slow.sources["mapCurve"], slow.sources["unansweredStop"]
    assert slow.update(None, 20., 0., 0.5) == 0.5 and slow.slowed_by == "nothing"
    curve.wanted = 1.0
    assert slow.update(None, 20., 0., 0.5) == 0.5, "never faster"
    curve.wanted, stop.wanted = -1.0, -2.0
    assert slow.update(None, 20., 0., 0.5) == -2.0 and slow.slowed_by == "unansweredStop"
    stop.wanted = -9.0
    assert slow.update(None, 20., 0., 0.5) == ACCEL_MIN, "never beyond the usual limit"
    assert slow.update(None, 20., 0., ACCEL_MIN - 1) == ACCEL_MIN - 1, "nor less braking than the plan"
    stop.wanted, stop.hold = None, True
    assert slow.update(None, 0., 0., 0.0) == -1.0 and slow.hold
    plan = custom.WhiskersSpeedPlan.new_message()
    slow.fill(plan)
    assert plan.slowedBy == "mapCurve" and plan.mapCurve.active and not plan.unansweredStop.active and plan.accel == -1.0
    curve.wanted = "broken"
    assert slow.update(None, 20., 0., 0.5) == 0.5 and list(slow.sources) == ["unansweredStop"]


class TestSettingsScreen(unittest.TestCase):
  def test_every_tab_has_its_features(self):
    from pathlib import Path
    source = (Path(BASEDIR) / "openpilot/selfdrive/ui/whiskers/settings.py").read_text()
    for place in Place:
      assert f"Place.{place.name}" in source, place


if __name__ == "__main__":
  unittest.main()
