"""The switches of whiskers/features.py on the settings screen (WhiskersPilot)."""
from __future__ import annotations

import raylib_nb as rl

from openpilot.common.params import Params
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.list_view import ListItem, multiple_button_item, toggle_item
from openpilot.system.ui.widgets.scroller_tici import Scroller
from openpilot.whiskers.features import Feature, Place, new, of, on, value

BUTTON_WIDTHS = {2: 255, 3: 220, 4: 180}


def description(feature: Feature) -> str:
  text = tr(feature.description)
  if feature.waits_for:
    return text + " " + tr("Not available yet.") + " " + tr(feature.waits_for)
  if feature.next_drive and ui_state.started:  # parked, every change is for the next drive
    text += " " + tr("Applies from the next drive.")
  if new(feature):
    text += " " + tr("New: nobody has driven with it yet.")
  return text


def cloud_note(params: Params) -> str:
  """What WhiskersCloud is doing, or what it still needs."""
  if not on(params, "WhiskersCloud"):
    return tr("Off because comma's servers are on, in Research.") if params.get_bool("WhiskersCommaServers") else ""
  if not (params.get("WhiskersCloudUrl") and params.get("WhiskersCloudToken")):
    return tr("Nothing is sent yet: it has no address and token.")
  status = params.get("WhiskersCloudStatus")
  if not isinstance(status, dict) or not status.get("detail"):
    return ""
  text = tr("Right now: {}").format(tr(status["detail"]))
  return text if text.endswith(("?", ".", "!")) else text + "."


class FeatureItems:
  """One row for each feature of a tab, by its param."""

  def __init__(self, place: Place, params: Params):
    self._params = params
    self._cloud = ""  # as it was when the page was opened: a row that is open can't change its height
    self.features = {feature.param: feature for feature in of(place)}
    self.items: dict[str, ListItem] = {param: self._item(feature) for param, feature in self.features.items()}

  def _item(self, feature: Feature) -> ListItem:
    def set_value(chosen) -> None:
      self._params.put(feature.param, chosen, block=True)
      ui_state.update_params()

    def enabled() -> bool:
      return not feature.waits_for and (not feature.parked or ui_state.is_offroad())
    if feature.choices:
      item = multiple_button_item(lambda: tr(feature.title), lambda: self._description(feature),
                                  [lambda label=label: tr(label) for _, label in feature.choices], self._index(feature),
                                  button_width=BUTTON_WIDTHS[len(feature.choices)],
                                  callback=lambda index: set_value(feature.choices[index][0]))
      item.action_item.set_enabled(enabled)
      return item
    return toggle_item(lambda: tr(feature.title), lambda: self._description(feature), bool(value(self._params, feature.param)),
                       callback=set_value, enabled=enabled)

  def _description(self, feature: Feature) -> str:
    text = description(feature)
    return f"{text} {self._cloud}" if feature.param == "WhiskersCloud" and self._cloud else text

  def _index(self, feature: Feature) -> int:
    return [choice for choice, _ in feature.choices].index(value(self._params, feature.param))

  def refresh(self) -> None:
    """From the params: they can change on the phone page, over SSH or with a research mode."""
    self._cloud = cloud_note(self._params)
    for param, item in self.items.items():
      feature = self.features[param]
      if feature.choices:
        item.action_item.set_selected_button(self._index(feature))
      else:
        item.action_item.set_state(bool(value(self._params, param)))


class FeaturesLayout(Widget):
  """A tab with nothing but switches."""

  def __init__(self, place: Place):
    super().__init__()
    self._features = FeatureItems(place, Params())
    self._scroller = Scroller(list(self._features.items.values()), line_separator=True, spacing=0)

  def show_event(self):
    super().show_event()
    self._features.refresh()
    self._scroller.show_event()

  def _render(self, rect: rl.Rectangle):
    self._scroller.render(rect)
