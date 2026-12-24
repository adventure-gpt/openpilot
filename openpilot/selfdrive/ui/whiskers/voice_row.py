"""The row in Settings that downloads the speech recognizer of the voice commands, or removes it (WhiskersPilot)."""
from __future__ import annotations

import time

from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.widgets.list_view import button_item
from openpilot.whiskers import voice_model


class VoiceModelRow:
  def __init__(self):
    self.downloader = voice_model.Downloader()
    self._installed = False
    self._checked = 0.0
    self.item = button_item(lambda: tr("Voice Recognizer"), self._button, self._description, callback=self._on_press,
                            enabled=lambda: not self.downloader.running)

  def installed(self) -> bool:
    if time.monotonic() - self._checked > 1.0:
      self._installed, self._checked = voice_model.installed(), time.monotonic()
    return self._installed

  def _button(self) -> str:
    if self.downloader.running:
      return f"{int(self.downloader.fraction * 100)}%"
    if self.installed():
      return tr("REMOVE")
    return tr("RETRY") if self.downloader.failed else tr("DOWNLOAD")

  def _description(self) -> str:
    if self.installed():
      return tr("The speech recognizer for Voice Commands is on this device.")
    text = tr("Voice Commands need a 44 MB download: the free Vosk speech recognizer from alphacephei.com and pypi.org. Nothing about you is sent.")
    return (tr("The download failed. Check the connection.") + " " + text) if self.downloader.failed else text

  def _on_press(self) -> None:
    if self.installed():
      voice_model.remove()
    else:
      self.downloader.start()
    self._checked = 0.0
