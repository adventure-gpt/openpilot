"""The engage and disengage chimes: Current, Soft and Off. The sound files themselves, what soundd plays for every alert, and what the speaker gets
from the real selfdrived when it is turned on and off, refuses, warns, or ends by itself."""
import shutil
import tempfile
import wave
from itertools import product
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.selfdrived.events import ET, EVENT_NAME, EVENTS, Alert, EventName
from openpilot.selfdrive.ui.soundd import CRITICAL_MAX, DM_CRITICAL_MAX, Soundd, sound_list
from openpilot.tools.whiskers import make_chimes
from openpilot.whiskers import chime_style, features
from openpilot.whiskers.tests.test_attention import car_state, long_cp

AudibleAlert = log.SelfdriveState.AudibleAlert
State = log.SelfdriveState.OpenpilotState
ALERTS = [alert for alert in sound_list if alert >= 0]
CHIMES = (AudibleAlert.engage, AudibleAlert.disengage)
STYLES = [style for style, _ in features.BY_PARAM["WhiskersChimeStyle"].choices]
EVENT_TYPES = [value for name, value in vars(ET).items() if name.isupper()]
PAIR = {AudibleAlert.engage: "soft_engage", AudibleAlert.disengage: "soft_disengage"}
SECOND = 48000
STEP = round(DT_CTRL * SECOND)


def choose(style, volume="normal") -> None:
  Params().put("WhiskersChimeStyle", style, block=True)
  Params().put("WhiskersChimeVolume", volume, block=True)


def played(alert, alert_type="", seconds=2.0) -> np.ndarray:
  """What the speaker gets when this alert comes and stays."""
  soundd = Soundd()
  soundd.current_volume = 0.5
  soundd.update_alert(alert, alert_type)
  return soundd.get_sound_data(round(seconds * SECOND))


class TestFiles(OpenpilotTestCase):
  def test_format_and_level(self):
    assert sorted(path.name for path in chime_style.CHIMES_DIR.iterdir()) == sorted(chime_style.FILES.values())
    for name in chime_style.FILES.values():
      with wave.open(str(chime_style.CHIMES_DIR / name), "rb") as f:
        assert (f.getframerate(), f.getnchannels(), f.getsampwidth(), f.getcomptype()) == (48000, 1, 2, "NONE"), name
      x, rate = make_chimes.read(chime_style.CHIMES_DIR / name)
      assert 0.5 < len(x) / rate <= 1.0, "no longer than the usual ones"
      assert 0.2 < np.abs(x).max() < 0.5, f"{name}: far from clipping"
      assert x[0] == x[-1] == 0 and abs(x.mean()) < 1e-4, f"{name}: no click at the ends"

  def test_softer_than_the_usual_ones(self):
    for alert, name in PAIR.items():
      soft, rate = make_chimes.read(chime_style.CHIMES_DIR / f"{name}.wav")
      usual, _ = make_chimes.read(make_chimes.USUAL / sound_list[alert][0])
      assert 3 < make_chimes.loudness(usual) - make_chimes.loudness(soft) < 8, f"{name}: gentler, and still to be heard"
      assert make_chimes.attack(soft, rate) > make_chimes.attack(usual, rate), name
      # a click is sound far above the notes
      high = [np.abs(np.fft.rfft(x))[round(6000 * len(x) / rate):].max() / np.abs(np.fft.rfft(x)).max() for x in (soft, usual)]
      assert high[0] < 1e-3 and high[0] < high[1], (name, high)

  def test_up_for_on_and_down_for_off(self):
    notes = {}
    for alert, name in PAIR.items():
      x, rate = make_chimes.read(chime_style.CHIMES_DIR / f"{name}.wav")
      notes[alert] = make_chimes.pitch(x, rate, 0.02), make_chimes.pitch(x, rate, 0.25)
    self.assertAlmostEqual(notes[AudibleAlert.engage][1] / notes[AudibleAlert.engage][0], 1.5, delta=0.02)
    self.assertAlmostEqual(notes[AudibleAlert.disengage][0] / notes[AudibleAlert.disengage][1], 1.5, delta=0.02)

  def test_the_files_are_what_the_tool_makes(self):
    assert {f"{name}.wav" for name in make_chimes.CHIMES} == set(chime_style.FILES.values())
    for name in make_chimes.CHIMES:
      x, _ = make_chimes.read(make_chimes.OUT / f"{name}.wav")
      assert np.abs(x * 32768 - make_chimes.chime(name)).max() <= 1, name  # another numpy may round the last bit differently


class TestStyles(OpenpilotTestCase):
  def test_settings(self):
    assert STYLES == ["current", "soft", "off"] and features.value(Params(), "WhiskersChimeStyle") == "current"
    assert chime_style.BY_THE_DRIVER == f"/{ET.USER_DISABLE}"
    assert not set(chime_style.FILES) & set(sound_list), "keys of their own"

  def test_every_alert_in_every_style(self):
    usual = {alert: played(alert).tobytes() for alert in ALERTS}
    soft = {alert: played_file(name) for alert, name in PAIR.items()}
    for style, alert, event_type in product([None, *STYLES, "nonsense", ""], ALERTS, ["", *EVENT_TYPES]):
      if style is None:
        Params().remove("WhiskersChimeStyle")
      else:
        choose(style)
      data = played(alert, f"anything/{event_type}" if event_type else "")
      where = (style, str(alert), event_type)
      if alert in CHIMES and style == "soft":
        assert np.allclose(data, soft[alert]), where
      elif style == "off" and (alert == AudibleAlert.engage or (alert == AudibleAlert.disengage and event_type == ET.USER_DISABLE)):
        assert not data.any(), where
      else:
        assert data.tobytes() == usual[alert], where

  def test_critical_alerts_still_get_to_their_loudest(self):
    choose("off")
    for sound in (CRITICAL_MAX, DM_CRITICAL_MAX):
      assert np.array_equal(Soundd().loaded_sounds[sound], make_chimes.read(make_chimes.USUAL / sound_list[sound][0])[0].astype(np.float32))

  def test_with_the_volume(self):
    for style in ("current", "soft"):
      choose(style)
      full = {alert: played(alert, "x/userDisable") for alert in CHIMES}
      choose(style, "quiet")
      assert all(np.allclose(played(alert, "x/userDisable"), full[alert] * 0.4) for alert in CHIMES), style
      choose(style, "off_only")
      assert not played(AudibleAlert.engage).any(), style
      assert np.array_equal(played(AudibleAlert.disengage, "x/userDisable"), full[AudibleAlert.disengage]), style
    for volume in ("normal", "quiet", "off_only"):
      choose("off", volume)
      assert not any(played(alert, "x/userDisable").any() for alert in CHIMES), volume

  def test_once(self):
    for style, alert in product(STYLES, CHIMES):
      choose(style)
      soundd = Soundd()
      soundd.update_alert(alert, "x/userDisable")
      length = len(soundd.loaded_sounds[soundd.current_sound])
      soundd.get_sound_data(length)
      assert not soundd.alert_audible(), (style, alert)
      for _ in range(20):
        soundd.update_alert(alert, "x/userDisable")  # the alert is still there
        assert not soundd.get_sound_data(4096).any(), (style, alert)
      soundd.update_alert(AudibleAlert.none)
      assert soundd.current_alert == AudibleAlert.none

  def test_silence_cuts_no_directions_off(self):
    choose("off")
    soundd = Soundd()
    soundd.update_alert(AudibleAlert.disengage, "buttonCancel/userDisable")
    assert not soundd.alert_audible()

  def test_chosen_while_driving(self):
    soundd = Soundd()
    for style, sound in (("soft", chime_style.SOFT_ENGAGE), ("current", AudibleAlert.engage), ("soft", chime_style.SOFT_ENGAGE)):
      choose(style)
      soundd.update_alert(AudibleAlert.engage, "buttonEnable/enable")
      assert soundd.current_sound == sound, "the next chime has it, without a restart"
      soundd.get_sound_data(SECOND)
      soundd.update_alert(AudibleAlert.none)


def played_file(name: str, seconds=2.0) -> np.ndarray:
  x, _ = make_chimes.read(chime_style.CHIMES_DIR / f"{name}.wav")
  return np.pad(x, (0, round(seconds * SECOND) - len(x))) * 0.5


class TestFallback(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder = Path(folder.name)
    self.usual = {alert: played(alert).tobytes() for alert in ALERTS}
    choose("soft")

  def check(self, engage_is_usual: bool, disengage_is_usual: bool, why: str) -> None:
    with patch.object(chime_style, "CHIMES_DIR", self.folder):
      for alert in ALERTS:
        usual = {AudibleAlert.engage: engage_is_usual, AudibleAlert.disengage: disengage_is_usual}.get(alert, True)
        data = played(alert)
        assert (data.tobytes() == self.usual[alert]) == usual and data.any(), (why, str(alert))

  def test_missing_or_broken_files(self):
    self.check(True, True, "no files")
    for name in chime_style.FILES.values():
      shutil.copy(chime_style.CHIMES_DIR / name, self.folder)
    self.check(False, False, "all there")
    engage = self.folder / "soft_engage.wav"
    good = engage.read_bytes()

    def rewrite(channels, width, rate, data):
      with wave.open(str(engage), "wb") as f:
        f.setnchannels(channels)
        f.setsampwidth(width)
        f.setframerate(rate)
        f.writeframes(data)
    for why, spoil in (("one is missing", engage.unlink), ("nothing in it", lambda: engage.write_bytes(b"")),
                       ("cut off in the header", lambda: engage.write_bytes(good[:20])),
                       ("an LFS pointer", lambda: engage.write_bytes(b"version https://git-lfs.github.com/spec/v1\noid sha256:0\nsize 1\n")),
                       ("no samples", lambda: rewrite(1, 2, 48000, b"")), ("44.1 kHz", lambda: rewrite(1, 2, 44100, bytes(9600))),
                       ("stereo", lambda: rewrite(2, 2, 48000, bytes(9600))), ("8 bit", lambda: rewrite(1, 1, 48000, bytes(9600)))):
      spoil()
      self.check(True, False, why)

  def test_the_setting_can_not_be_read(self):
    with patch.object(chime_style.features, "value", side_effect=OSError):
      for alert in ALERTS:
        assert played(alert, "buttonCancel/userDisable").tobytes() == self.usual[alert], str(alert)


class TestFromSelfdrived(OpenpilotTestCase):
  """The real selfdrived's alerts, as messages through the real soundd, 100 times a second and 20 times a second as on the 3X."""

  def drive(self, style, *steps, engaged=False) -> list[np.ndarray]:
    """What the speaker gets in each step of (events, seconds). The events are there for one frame, or all the time with a "*" in front."""
    from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD
    choose(style)
    sd = SelfdriveD(CP=long_cp())
    sd.initialized, sd.pm = True, MagicMock()
    sd.state_machine.state = State.enabled if engaged else State.disabled
    soundd, sm = Soundd(), messaging.SubMaster(['selfdriveState'])
    soundd.current_volume = 0.5
    out, frame, self.sounds = [], 0, set()
    for events, seconds in steps:
      heard = np.zeros((round(seconds / DT_CTRL), STEP), dtype=np.float32)
      for i in range(len(heard)):
        CS = car_state()
        sd.sm.frame = frame
        sd.events.clear()
        for name in events:
          if i == 0 or name.startswith("*"):
            sd.events.add(getattr(EventName, name.lstrip("*")))
        sd.enabled, sd.active = sd.state_machine.update(sd.events)
        sd.update_alerts(CS)
        sd.publish_selfdriveState(CS)
        sd.CS_prev = CS
        if frame % 5 == 0:
          sent = [call.args[1] for call in sd.pm.send.call_args_list if call.args[0] == 'selfdriveState']
          sm.update_msgs(frame * DT_CTRL, [sent[-1].as_reader()])
          self.sounds.add(str(sm['selfdriveState'].alertSound))
          soundd.get_audible_alert(sm)
          sd.pm.reset_mock()
        block = np.zeros((STEP, 1), dtype=np.float32)
        soundd.callback(block, STEP, None, None)
        heard[i] = block[:, 0]
        frame += 1
      out.append(heard.reshape(-1))
    self.enabled = sd.enabled
    return out

  def test_on_and_off(self):
    for enable, disable in product(("buttonEnable", "pcmEnable"), ("buttonCancel", "pedalPressed", "pcmDisable", "parkBrake", "wrongCarMode")):
      steps = ([enable], 3.0), ([disable], 3.0)
      for style in STYLES:
        on, off = self.drive(style, *steps)
        assert not self.enabled
        if style == "off":
          assert not on.any() and not off.any(), (enable, disable)
          continue
        for heard, alert in ((on, AudibleAlert.engage), (off, AudibleAlert.disengage)):
          expected = played(alert, seconds=3.0) if style == "current" else played_file(PAIR[alert], seconds=3.0)
          start = np.argmax(heard != 0) - np.argmax(expected != 0)
          assert 0 <= start <= 5 * STEP and np.allclose(heard[start:], expected[:len(heard) - start]), f"{style}, {disable}: the chime, once"

  def test_off_silences_nothing_else(self):
    """A warning, a refusal, or an end that comes with one of them, or that WhiskersPilot decided on: the same samples as with Current."""
    cases = {
      "fault while engaged": (True, ["*steerUnavailable"], "warningImmediateSystem"),
      "door while engaged": (True, ["*doorOpen"], "warningImmediateUser"),
      "take control in a curve": (True, ["*steerSaturated"], "promptRepeat"),
      "reverse gear, which is the driver's and has a warning": (True, ["*reverseGear"], "warningImmediateUser"),
      "too slow": (True, ["speedTooLow"], "disengage"),
      "refused": (False, ["buttonEnable", "*doorOpen"], "refuse"),
      "cruise was on at the start": (False, ["startupCruiseCanceled"], "disengage"),
      "fault and brake in the same moment": (True, ["*steerUnavailable", "pedalPressed"], "warningImmediateSystem"),
    }
    for name, (engaged, events, alert) in cases.items():
      sounds = {style: self.drive(style, (events, 4.0), engaged=engaged)[0] for style in STYLES}
      assert sounds["current"].any() and alert in self.sounds, (name, self.sounds)
      assert sounds["off"].tobytes() == sounds["current"].tobytes(), name
      if alert != "disengage":
        assert sounds["soft"].tobytes() == sounds["current"].tobytes(), name

  def test_taking_over_a_turn_is_always_heard(self):
    """The real TurnTaken's alerts, as selfdrived sends them, with every style and the engage chime's volume at nothing."""
    from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD  # noqa: F401
    from openpilot.whiskers.turn_taken import TurnTaken
    source = TurnTaken()
    for alert, heard in ((source.heard, True), (source.silent, False)):
      assert alert.alert_type.startswith(chime_style.ALWAYS) and (alert.audible_alert == AudibleAlert.engage) == heard
    for style in STYLES:
      for volume in ("normal", "off_only"):
        choose(style)
        Params().put("WhiskersChimeVolume", volume, block=True)
        assert played(source.heard.audible_alert, source.heard.alert_type).any(), (style, volume)
    Params().remove("WhiskersChimeVolume")

  def test_a_warning_right_after_a_silent_chime(self):
    for style in STYLES:
      warned = self.drive(style, (["buttonEnable"], 0.1), (["*steerUnavailable"], 2.0))[1]
      assert warned[-SECOND:].any() and np.abs(warned).max() > 0.45, style

  def test_what_off_can_silence(self):
    """If this fails after a merge from upstream: is the new one something the driver does? Off silences only those."""
    chimes = {f"{EVENT_NAME[event]}/{event_type}": alert.audible_alert for event, alerts in EVENTS.items()
              for event_type, alert in alerts.items() if isinstance(alert, Alert) and alert.audible_alert in CHIMES}
    assert {name.split("/")[1] for name, alert in chimes.items() if alert == AudibleAlert.engage} == {ET.ENABLE}
    kept = {name for name, alert in chimes.items() if alert == AudibleAlert.disengage and not name.endswith(chime_style.BY_THE_DRIVER)}
    assert kept == {"startupCruiseCanceled/permanent", "speedTooLow/immediateDisable"}
    assert {name.split("/")[0] for name in chimes if name.endswith(chime_style.BY_THE_DRIVER)} == {
      "buttonCancel", "parkBrake", "pcmDisable", "pedalPressed", "steerDisengage", "wrongCarMode", "wrongCruiseMode"}
    for alerts in EVENTS.values():
      alert = alerts.get(ET.USER_DISABLE)
      if isinstance(alert, Alert) and alert.audible_alert in CHIMES:
        assert not alert.alert_text_1, "nothing that has something to say goes silent"
