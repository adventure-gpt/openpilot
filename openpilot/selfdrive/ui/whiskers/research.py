"""The Research tab: what mode drives are made in, and whether comma's servers get them."""
from __future__ import annotations

from collections.abc import Callable

import raylib_nb as rl

from openpilot.common.params import Params
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.widgets import DialogResult, Widget
from openpilot.system.ui.widgets.confirm_dialog import ConfirmDialog
from openpilot.system.ui.widgets.list_view import button_item, text_item, toggle_item
from openpilot.system.ui.widgets.option_dialog import MultiOptionDialog
from openpilot.system.ui.widgets.scroller_tici import Scroller
from openpilot.whiskers import comma_servers, drive_records
from openpilot.whiskers.policy import comma_servers_allowed, comma_servers_chosen, driver_monitoring_enabled, shadow_dm_enabled
from openpilot.whiskers.research_modes import PRESETS, NotNow, changed_since, choose, current


def ask(text: str, button: str, confirmed: Callable[[], None], cancelled: Callable[[], None] | None = None) -> None:
  def answer(result: DialogResult) -> None:
    if result == DialogResult.CONFIRM:
      confirmed()
    elif cancelled is not None:
      cancelled()
  gui_app.push_widget(ConfirmDialog(text, button, callback=answer))


def comma_state(params: Params) -> str:
  if comma_servers_allowed(params):
    return tr("On")
  if comma_servers_chosen(params):
    return tr("After a Restart")
  return tr("Needs Monitoring") if params.get_bool("WhiskersCommaServers") else tr("Off")


def offer_restart(params: Params) -> None:
  """Connecting to comma starts with WhiskersPilot."""
  if comma_servers_chosen(params) and not comma_servers_allowed(params):
    ask(tr("comma's servers are used from the next start. Restart now?"), tr("Restart"), lambda: params.put_bool("DoReboot", True, block=True))


class ResearchLayout(Widget):
  def __init__(self):
    super().__init__()
    self._params = Params()
    self._drive = ""
    self._kept = False
    self._missing = ""
    self._preset = button_item(lambda: tr("Mode: ") + tr(PRESETS[current(self._params)].title), lambda: tr("CHOOSE"), self._preset_description,
                               callback=self._on_preset, enabled=ui_state.is_offroad)
    self._comma = toggle_item(lambda: tr("comma's Servers"), self._comma_description, self._params.get_bool("WhiskersCommaServers"),
                              callback=self._on_comma, enabled=ui_state.is_offroad)
    self._shadow = toggle_item(lambda: tr("Shadow Driver Monitoring"), self._shadow_description, self._params.get_bool("WhiskersShadowDm"),
                               callback=self._on_shadow, enabled=ui_state.is_offroad)
    self._last = button_item(lambda: tr("Last Drive"), lambda: tr("RELEASE") if self._kept else tr("KEEP"), self._last_description,
                             callback=self._on_last, enabled=lambda: bool(self._drive))
    self._recordings = text_item(lambda: tr("Recordings"), lambda: tr("Incomplete") if self._missing else tr("Complete") if self._drive else tr("None Yet"),
                                 self._recordings_description)
    self._scroller = Scroller([self._preset, self._comma, self._shadow, self._last, self._recordings], line_separator=True, spacing=0)

  # *** the mode ***

  def _preset_description(self) -> str:
    text = tr(PRESETS[current(self._params)].summary)
    if changed_since(self._params):
      text += " " + tr("You have changed some of its settings since.")
    return text + " " + tr("Every drive is recorded in full in every mode, together with the settings it was made with. Drives made in a mode " +
                           "other than Everyday are deleted last. A mode applies from the next drive.")

  def _on_preset(self) -> None:
    titles = {tr(preset.title): name for name, preset in PRESETS.items()}
    dialog = MultiOptionDialog(tr("Mode"), list(titles), tr(PRESETS[current(self._params)].title))

    def chosen(result: DialogResult) -> None:
      if result != DialogResult.CONFIRM or dialog.selection not in titles:
        return
      name = titles[dialog.selection]
      if PRESETS[name].risk:
        ask(tr(PRESETS[name].risk), tr("Accept the Risk"), lambda: self._use(name))
      else:
        self._use(name)
    dialog._callback = chosen
    gui_app.push_widget(dialog)

  def _use(self, name: str) -> None:
    try:
      choose(self._params, name, accept_risk=True)
    except NotNow:  # the car was started while the dialog was open
      return
    self._refresh()
    offer_restart(self._params)

  # *** comma's servers ***

  def _comma_description(self) -> str:
    text = tr("Off: nothing goes to comma. On: the device registers with comma and stays connected, and drives made from then on are uploaded, with " +
              "driver monitoring on as comma requires. Drives from before stay here. What was sent is written down on the device.")
    if self._params.get_bool("WhiskersCommaServers"):
      if not comma_servers_chosen(self._params):
        text += " " + tr("Right now nothing goes to comma, because driver monitoring is off.")
      elif not driver_monitoring_enabled(self._params):
        text += " " + tr("Driver monitoring is off, and comma can see that. This can cost the device its access to comma for good.")
      if comma_servers_chosen(self._params) and not comma_servers_allowed(self._params):
        text += " " + tr("Restart the device to connect.")
    return text

  def _on_comma(self, state: bool) -> None:
    if not state:
      comma_servers.choose(self._params, False)
      self._refresh()
    elif driver_monitoring_enabled(self._params):
      ask(tr("Connect to comma's servers? They get the drives you make from now on."), tr("Connect"), self._connect, self._refresh)
    else:
      ask(tr("comma bans devices that drive without driver monitoring. Turn on driver monitoring too, and connect?"), tr("Turn On Both"),
          self._connect, self._refresh)

  def _connect(self) -> None:
    if ui_state.is_offroad():
      self._params.put_bool("WhiskersDriverMonitoring", True, block=True)
      comma_servers.choose(self._params, True)
    self._refresh()
    offer_restart(self._params)

  # *** driver monitoring, for the log ***

  def _shadow_description(self) -> str:
    text = tr("Driver monitoring stays off: no alerts, no lockout, no slowing. The device only logs what it would have seen and done, to compare it " +
              "with drives that have it on. The log stays on this device.")
    if self._params.get_bool("WhiskersShadowDm") and not shadow_dm_enabled(self._params):
      text += " " + (tr("It does nothing while driver monitoring is on.") if driver_monitoring_enabled(self._params) else
                     tr("It does nothing now: it needs the Stock driving model."))
    return text

  def _on_shadow(self, state: bool) -> None:
    self._params.put_bool("WhiskersShadowDm", state, block=True)

  # *** the drives ***

  def _last_description(self) -> str:
    if not self._drive:
      return tr("There is no drive yet.")
    mode = drive_records.read(self._drive).get("mode", {})
    words = [tr("WhiskersPilot's gas and brake") if mode.get("openpilotLongitudinal") else tr("the car's own cruise control"),
             tr("driver monitoring on") if mode.get("driverMonitoring") else tr("driver monitoring logged only") if mode.get("shadowDriverMonitoring")
             else tr("driver monitoring off"), tr("comma's servers on") if mode.get("commaServers") else tr("comma's servers off")]
    kept = tr("It is kept: it goes last when the storage is full.") if self._kept else tr("Keep it, and it goes last when the storage is full.")
    return f"{self._drive}: {', '.join(words)}. {kept}"

  def _on_last(self) -> None:
    drive_records.keep(self._drive, not self._kept)
    self._refresh()

  def _recordings_description(self) -> str:
    if self._missing:
      return tr("Missing from the last drive: ") + self._missing
    return tr("After each minute, WhiskersPilot checks that its logs and videos are there.")

  # ***

  def _refresh(self) -> None:
    recorded = drive_records.recorded()
    self._drive = recorded[-1] if recorded else ""
    self._kept = self._drive in drive_records.kept()
    missing = drive_records.read(self._drive).get("missing", {}) if self._drive else {}
    self._missing = "; ".join(f"{tr('minute')} {minute}: {', '.join(files)}" for minute, files in missing.items())
    self._comma.action_item.set_state(self._params.get_bool("WhiskersCommaServers"))
    self._shadow.action_item.set_state(self._params.get_bool("WhiskersShadowDm"))
    ui_state.update_params()

  def show_event(self):
    super().show_event()
    self._refresh()
    self._scroller.show_event()

  def _render(self, rect: rl.Rectangle):
    self._scroller.render(rect)
