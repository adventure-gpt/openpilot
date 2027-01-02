from openpilot.common.params import Params
from openpilot.whiskers.brake_test_text import VERDICTS, verdict
from openpilot.whiskers.hard_brake import can_brake_harder
from openpilot.whiskers.policy import developer_features_locked
from openpilot.selfdrive.ui.widgets.ssh_key import ssh_key_item
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.list_view import toggle_item
from openpilot.system.ui.widgets.scroller_tici import Scroller
from openpilot.system.ui.widgets.confirm_dialog import ConfirmDialog
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.multilang import tr, tr_noop
from openpilot.system.ui.widgets import DialogResult

# Description constants
DESCRIPTIONS = {
  'enable_adb': tr_noop(
    "ADB (Android Debug Bridge) allows connecting to your device over USB or over the network. " +
    "See https://docs.comma.ai/how-to/connect-to-comma for more info."
  ),
  'ssh_key': tr_noop(
    "Warning: This grants SSH access to all public keys in your GitHub settings. Never enter a GitHub username " +
    "other than your own. A comma employee will NEVER ask you to add their GitHub username."
  ),
  'alpha_longitudinal': tr_noop(
    "<b>WARNING: WhiskersPilot longitudinal control is in alpha for this car and may disable Automatic Emergency Braking (AEB).</b><br><br>" +
    "On, as it is by default: WhiskersPilot works the gas and brakes. Off: the car's built-in ACC does, and WhiskersPilot only steers. " +
    "Changing this setting will restart WhiskersPilot if the car is powered on."
  ),
  # WhiskersPilot
  'brake_test': tr_noop(
    "One stop at 6 m/s², close to a panic stop, to see whether your brakes follow. It needs an empty, straight, flat, dry road with nobody " +
    "behind you: WhiskersPilot doesn't look for that. With the car off, turn this on and start the car. Press Set at 20 to 30 mph. It goes to 25 mph, " +
    "holds it for three seconds, stops once, and waits for you. Gas, brake, any button or a hand steering ends it. It turns itself off as it " +
    "starts, or when you turn the car off. Never tried in a car."
  ),
  'sweep_test': tr_noop(
    "TEST VERSION. Turns the wheel all the way left, then all the way right, by angle, at about 5 mph. Each side only starts when you press Set while " +
    "WhiskersPilot is engaged. The brake ends it at once. It needs an empty place with 20 m clear to every side. Until both sides are done or you turn " +
    "this off, angle steering does nothing else. Changing this restarts WhiskersPilot if the car is on."
  ),
  'parked_test': tr_noop(
    "TEST VERSION. THE WHEEL TURNS BY ITSELF, all the way left, then all the way right, while the car stands. Car running, in Park, parking brake on, " +
    "doors closed, seat belt on, wheel straight, foot on the brake, hands off: after five seconds it goes, for about 45 seconds. Touch the wheel, let go of " +
    "the brake or press Cancel to end it. Every run needs this switch again. Changing this restarts WhiskersPilot if the car is on."
  ),
  'parked_hold': tr_noop(
    "TEST VERSION. Changes the SPAS Parked Lock Test: the wheel only goes 10° to the left, stays there for 60 seconds and comes back. Gentler on the " +
    "tires. The same conditions as the lock test, which this switch does not start."
  ),
}


class DeveloperLayout(Widget):
  def __init__(self):
    super().__init__()
    self._params = Params()
    self._is_release = developer_features_locked(self._params.get_bool("IsReleaseBranch"))  # WhiskersPilot: never locked

    # Build items and keep references for callbacks/state updates
    self._adb_toggle = toggle_item(
      lambda: tr("Enable ADB"),
      description=lambda: tr(DESCRIPTIONS["enable_adb"]),
      initial_state=self._params.get_bool("AdbEnabled"),
      callback=self._on_enable_adb,
      enabled=ui_state.is_offroad,
    )

    # SSH enable toggle + SSH key management
    self._ssh_toggle = toggle_item(
      lambda: tr("Enable SSH"),
      description="",
      initial_state=self._params.get_bool("SshEnabled"),
      callback=self._on_enable_ssh,
    )
    self._ssh_keys = ssh_key_item(lambda: tr("SSH Keys"), description=lambda: tr(DESCRIPTIONS["ssh_key"]))

    self._joystick_toggle = toggle_item(
      lambda: tr("Joystick Debug Mode"),
      description="",
      initial_state=self._params.get_bool("JoystickDebugMode"),
      callback=self._on_joystick_debug_mode,
      enabled=ui_state.is_offroad,
    )

    self._long_maneuver_toggle = toggle_item(
      lambda: tr("Longitudinal Maneuver Mode"),
      description="",
      initial_state=self._params.get_bool("LongitudinalManeuverMode"),
      callback=self._on_long_maneuver_mode,
    )

    self._brake_test_note = ""  # what Settings says below the description, read when the switches are
    self._brake_test_toggle = toggle_item(
      lambda: tr("One-Stop Brake Test"),
      description=self._brake_test_description,
      initial_state=self._params.get_bool("WhiskersBrakeTest"),
      callback=self._on_brake_test,
    )

    self._sweep_test_toggle = toggle_item(
      lambda: tr("SPAS Lock Sweep Test"),
      description=lambda: tr(DESCRIPTIONS["sweep_test"]),
      initial_state=self._params.get_bool("WhiskersSpasSweepTest"),
      callback=self._on_sweep_test,
      enabled=lambda: not ui_state.engaged,
    )

    self._parked_test_toggle = toggle_item(
      lambda: tr("SPAS Parked Lock Test"),
      description=lambda: tr(DESCRIPTIONS["parked_test"]),
      initial_state=self._params.get_bool("WhiskersSpasParkedTest"),
      callback=self._on_parked_test,
      enabled=lambda: not ui_state.engaged,
    )

    self._parked_hold_toggle = toggle_item(
      lambda: tr("SPAS Parked Test: 10° Hold"),
      description=lambda: tr(DESCRIPTIONS["parked_hold"]),
      initial_state=self._params.get_bool("WhiskersSpasParkedHold"),
      callback=self._on_parked_hold,
      enabled=lambda: not ui_state.engaged,
    )

    self._lat_maneuver_toggle = toggle_item(
      lambda: tr("Lateral Maneuver Mode"),
      description="",
      initial_state=self._params.get_bool("LateralManeuverMode"),
      callback=self._on_lat_maneuver_mode,
    )

    self._alpha_long_toggle = toggle_item(
      lambda: tr("WhiskersPilot Longitudinal Control (Alpha)"),
      description=lambda: tr(DESCRIPTIONS["alpha_longitudinal"]),
      initial_state=self._params.get_bool("AlphaLongitudinalEnabled"),
      callback=self._on_alpha_long_enabled,
      enabled=lambda: not ui_state.engaged,
    )

    self._ui_debug_toggle = toggle_item(
      lambda: tr("UI Debug Mode"),
      description="",
      initial_state=self._params.get_bool("ShowDebugInfo"),
      callback=self._on_enable_ui_debug,
    )
    self._on_enable_ui_debug(self._params.get_bool("ShowDebugInfo"))

    self._scroller = Scroller([
      self._adb_toggle,
      self._ssh_toggle,
      self._ssh_keys,
      self._joystick_toggle,
      self._brake_test_toggle,
      self._parked_test_toggle,
      self._parked_hold_toggle,
      self._sweep_test_toggle,
      self._long_maneuver_toggle,
      self._lat_maneuver_toggle,
      self._alpha_long_toggle,
      self._ui_debug_toggle,
    ], line_separator=True, spacing=0)

    # Toggles should be not available to change in onroad state
    ui_state.add_offroad_transition_callback(self._update_toggles)

  def _render(self, rect):
    self._scroller.render(rect)

  def show_event(self):
    super().show_event()
    self._scroller.show_event()
    self._update_toggles()

  def _update_toggles(self):
    ui_state.update_params()

    # Hide non-release toggles on release builds
    # TODO: we can do an onroad cycle, but alpha long toggle requires a deinit function to re-enable radar and not fault
    for item in (self._joystick_toggle, self._brake_test_toggle, self._long_maneuver_toggle, self._lat_maneuver_toggle, self._alpha_long_toggle):
      item.set_visible(not self._is_release)

    # CP gating
    if ui_state.CP is not None:
      alpha_avail = ui_state.CP.alphaLongitudinalAvailable
      if not alpha_avail or self._is_release:
        self._alpha_long_toggle.set_visible(False)
        self._params.remove("AlphaLongitudinalEnabled")
      else:
        self._alpha_long_toggle.set_visible(True)

      long_man_enabled = ui_state.has_longitudinal_control and ui_state.is_offroad()
      self._long_maneuver_toggle.action_item.set_enabled(long_man_enabled)
      self._lat_maneuver_toggle.action_item.set_enabled(ui_state.is_offroad())
    else:
      self._long_maneuver_toggle.action_item.set_enabled(False)
      self._lat_maneuver_toggle.action_item.set_enabled(False)
      self._alpha_long_toggle.set_visible(False)

    # WhiskersPilot: the brake test needs what moves the braking limit, and never moves it itself
    missing = self._brake_test_missing()
    self._brake_test_toggle.action_item.set_enabled(ui_state.is_offroad() and missing is None)
    self._brake_test_note = self._brake_test_result() + (f"<br><br><b>{missing}</b>" if missing is not None else "")

    # TODO: make a param control list item so we don't need to manage internal state as much here
    # refresh toggles from params to mirror external changes
    for key, item in (
      ("AdbEnabled", self._adb_toggle),
      ("SshEnabled", self._ssh_toggle),
      ("JoystickDebugMode", self._joystick_toggle),
      ("WhiskersBrakeTest", self._brake_test_toggle),
      ("WhiskersSpasParkedTest", self._parked_test_toggle),
      ("WhiskersSpasParkedHold", self._parked_hold_toggle),
      ("WhiskersSpasSweepTest", self._sweep_test_toggle),
      ("LongitudinalManeuverMode", self._long_maneuver_toggle),
      ("LateralManeuverMode", self._lat_maneuver_toggle),
      ("AlphaLongitudinalEnabled", self._alpha_long_toggle),
      ("ShowDebugInfo", self._ui_debug_toggle),
    ):
      item.action_item.set_state(self._params.get_bool(key))

  def _on_enable_ui_debug(self, state: bool):
    self._params.put_bool("ShowDebugInfo", state, block=True)
    gui_app.set_show_touches(state)
    gui_app.set_show_fps(state)

  def _on_enable_adb(self, state: bool):
    self._params.put_bool("AdbEnabled", state, block=True)

  def _on_enable_ssh(self, state: bool):
    self._params.put_bool("SshEnabled", state, block=True)

  def _on_parked_test(self, state: bool):
    self._params.put_bool("WhiskersSpasParkedTest", state, block=True)
    if state:
      self._params.put_bool("WhiskersSpasSweepTest", False, block=True)
      self._sweep_test_toggle.action_item.set_state(False)
    self._params.put_bool("OnroadCycleRequested", True, block=True)  # card reads it when it starts

  def _on_parked_hold(self, state: bool):
    self._params.put_bool("WhiskersSpasParkedHold", state, block=True)
    if self._params.get_bool("WhiskersSpasParkedTest"):  # armed: card has to read it again
      self._params.put_bool("OnroadCycleRequested", True, block=True)

  def _on_sweep_test(self, state: bool):
    self._params.put_bool("WhiskersSpasSweepTest", state, block=True)
    if state:
      self._params.put_bool("WhiskersSpasParkedTest", False, block=True)
      self._parked_test_toggle.action_item.set_state(False)
    self._params.put_bool("OnroadCycleRequested", True, block=True)  # card reads it when it starts

  def _brake_test_missing(self) -> str | None:
    if ui_state.CP is None or not ui_state.has_longitudinal_control or not can_brake_harder(ui_state.CP):
      return tr("Not available yet: WhiskersPilot has to have seen your car on a drive, with WhiskersPilot Longitudinal Control on.")
    if not self._params.get_bool("WhiskersStrongBraking"):
      return tr("Turn on Stronger Emergency Braking first, in Whiskers, Driving. Without it 6 m/s² would never reach your brakes.")
    return None

  def _brake_test_result(self) -> str:
    """The last test in words. Nothing for one that is missing or damaged."""
    try:
      result = self._params.get("WhiskersBrakeTestResult")
      if result is None:
        return ""
      braked, asked = float(result["braked"]), float(result["asked"])
      line = VERDICTS[verdict(braked, bool(result["stopped"]), bool(result.get("fault")))][1]
    except (KeyError, TypeError, ValueError, AttributeError):
      return ""
    return "<br><br>" + tr("Last test: it asked for {:.0f} m/s² and the car braked at {:.1f}.").format(asked, braked) + " " + tr(line)

  def _brake_test_description(self) -> str:
    return tr(DESCRIPTIONS["brake_test"]) + self._brake_test_note

  def _on_brake_test(self, state: bool):
    def turn_on(result: DialogResult):
      if result != DialogResult.CONFIRM:
        self._brake_test_toggle.action_item.set_state(False)
        return
      self._params.put_bool("WhiskersBrakeTest", True, block=True)
      for key, item in (("JoystickDebugMode", self._joystick_toggle), ("LongitudinalManeuverMode", self._long_maneuver_toggle),
                        ("LateralManeuverMode", self._lat_maneuver_toggle)):
        self._params.put_bool(key, False, block=True)
        item.action_item.set_state(False)

    if state:
      gui_app.push_widget(ConfirmDialog(f"<h1>{self._brake_test_toggle.title}</h1><br><p>{tr(DESCRIPTIONS['brake_test'])}</p>", tr("Turn On"), rich=True,
                                        callback=turn_on))
    else:
      self._params.put_bool("WhiskersBrakeTest", False, block=True)

  def _brake_test_off(self):
    self._params.put_bool("WhiskersBrakeTest", False, block=True)
    self._brake_test_toggle.action_item.set_state(False)

  def _on_joystick_debug_mode(self, state: bool):
    self._brake_test_off()
    self._params.put_bool("JoystickDebugMode", state, block=True)
    self._params.put_bool("LongitudinalManeuverMode", False, block=True)
    self._long_maneuver_toggle.action_item.set_state(False)
    self._params.put_bool("LateralManeuverMode", False, block=True)
    self._lat_maneuver_toggle.action_item.set_state(False)

  def _on_long_maneuver_mode(self, state: bool):
    self._brake_test_off()
    self._params.put_bool("LongitudinalManeuverMode", state, block=True)
    self._params.put_bool("JoystickDebugMode", False, block=True)
    self._joystick_toggle.action_item.set_state(False)
    self._params.put_bool("LateralManeuverMode", False, block=True)
    self._lat_maneuver_toggle.action_item.set_state(False)

  def _on_lat_maneuver_mode(self, state: bool):
    self._brake_test_off()
    self._params.put_bool("LateralManeuverMode", state, block=True)
    self._params.put_bool("JoystickDebugMode", False, block=True)
    self._joystick_toggle.action_item.set_state(False)
    self._params.put_bool("LongitudinalManeuverMode", False, block=True)
    self._long_maneuver_toggle.action_item.set_state(False)

  def _on_alpha_long_enabled(self, state: bool):
    if state:
      def confirm_callback(result: DialogResult):
        if result == DialogResult.CONFIRM:
          self._params.put_bool("AlphaLongitudinalEnabled", True, block=True)
          self._params.put_bool("OnroadCycleRequested", True, block=True)
          self._update_toggles()
        else:
          self._alpha_long_toggle.action_item.set_state(False)

      # show confirmation dialog
      content = (f"<h1>{self._alpha_long_toggle.title}</h1><br>" +
                 f"<p>{self._alpha_long_toggle.description}</p>")

      dlg = ConfirmDialog(content, tr("Enable"), rich=True, callback=confirm_callback)
      gui_app.push_widget(dlg)

    else:
      self._params.put_bool("AlphaLongitudinalEnabled", False, block=True)
      self._params.put_bool("OnroadCycleRequested", True, block=True)
      self._update_toggles()
