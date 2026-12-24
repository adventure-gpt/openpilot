"""The 3X's eSIM page: what it understands and says, and, in a process of its own, every button of the real page with a made-up SIM chip."""
import os
import subprocess
import sys
import unittest
from pathlib import Path

import requests

from openpilot.common.basedir import BASEDIR
from openpilot.common.esim.base import LPAError, LPAProfileNotFoundError, Profile
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.common.serial import SerialException
from openpilot.selfdrive.ui.whiskers import esim_text as t
from openpilot.tools.whiskers.fake_esim import HOME, TRAVEL, WEBBING

CODE = "LPA:1$rsp.example.com$ABC-123"


class TestCode(unittest.TestCase):
  def test_accepted(self):
    for text in (CODE, f"  {CODE}\n", "1$rsp.example.com$ABC-123", "lpa:1$rsp.example.com$ABC-123", f"{CODE}$", f"{CODE}$$", f"{CODE}$1.3.6.1.4.1.31746",
                 f"{CODE}$1.3.6.1.4.1.31746$0", "LPA:1$rsp.example.com $ ABC-123",
                 f"https://esimsetup.apple.com/esim_qrcode_provisioning?carddata={CODE}", f"https://esimsetup.android.com/x?carddata={CODE}&a=b",
                 "https://esimsetup.apple.com/esim_qrcode_provisioning?carddata=LPA%3A1%24rsp.example.com%24ABC-123"):
      assert t.read_code(text) == CODE, text
    assert t.server_of(CODE) == "rsp.example.com"

  def test_the_backend_accepts_it_too(self):
    from openpilot.common.esim.lpa import parse_lpa_activation_code
    assert parse_lpa_activation_code(t.read_code(f"{CODE}$1.3.6$0")) == ("rsp.example.com", "ABC-123")
    with self.assertRaises(ValueError):
      parse_lpa_activation_code(f"{CODE}$1.3.6$0")  # the reason for taking the rest off

  def test_refused(self):
    for text, reason in (("", "not an eSIM code"), ("https://example.com", "not an eSIM code"), ("WIFI:S:home;T:WPA;P:x;;", "not an eSIM code"),
                         ("LPA:2$rsp.example.com$ABC", "not an eSIM code"), ("LPA:1$", "not an eSIM code"), ("LPA:1$rsp$ABC", "carrier's server"),
                         ("LPA:1$rsp.example.com/x?y$ABC", "carrier's server"), ("LPA:1$user@rsp.example.com$ABC", "carrier's server"),
                         ("LPA:1$rsp.example.com:8080$ABC", "carrier's server"), ("LPA:1$127.0.0.1$ABC", "carrier's server"),
                         ("LPA:1$rsp.example.com", "missing"), ("LPA:1$rsp.example.com$", "missing"), (f"{CODE}$$1", "confirmation code")):
      with self.assertRaises(t.CodeError, msg=text) as raised:
        t.read_code(text)
      assert reason in str(raised.exception), (text, str(raised.exception))
      assert t.explain(raised.exception) == str(raised.exception)


class TestErrors(unittest.TestCase):
  def test_every_known_error_still_exists(self):
    """An upstream sync that rewords one would silently bring its raw text back to the screen."""
    source = (Path(BASEDIR) / "openpilot/common/esim/lpa.py").read_text()
    for said in (*t.ERRORS, *t.NO_ANSWER):
      assert said in source, said

  def test_what_the_backend_says(self):
    from openpilot.common.esim.lpa import BPP_ERROR_MESSAGES, ES9P_ERROR_MESSAGES
    for message in (*BPP_ERROR_MESSAGES.values(), *ES9P_ERROR_MESSAGES.values()):
      assert 10 < len(t.explain(RuntimeError(message))) <= 200, message
    for error, expected in ((RuntimeError(BPP_ERROR_MESSAGES[9]), "already on this device"), (RuntimeError(BPP_ERROR_MESSAGES[10]), "no room left"),
                            (RuntimeError(ES9P_ERROR_MESSAGES["3.8", "8.2.6"]), "used before"),
                            (RuntimeError("Confirmation code required but not provided"), "confirmation code"),
                            (RuntimeError("Failed to open ISD-R after retries"), "chip doesn't answer"),
                            (TimeoutError("AT command timed out"), "chip doesn't answer"),
                            (SerialException("could not open port"), "chip doesn't answer"), (LPAProfileNotFoundError("profile not found: 1"), "no longer on"),
                            (LPAError("refusing to delete a comma profile"), "stays on it")):
      assert expected in t.explain(error), (error, t.explain(error))

  def test_the_connection(self):
    response = requests.Response()
    response.status_code = 503
    for error, expected in ((requests.ConnectionError("HTTPSConnectionPool(host='rsp.example.com', port=443): Max retries"), "internet connection"),
                            (requests.Timeout("read timed out"), "internet connection"), (requests.exceptions.SSLError("certificate verify failed"), "prove"),
                            (requests.HTTPError("503 Server Error", response=response), "503")):
      text = t.explain(error)
      assert expected in text and "Pool" not in text, text

  def test_anything_else(self):
    assert t.explain(RuntimeError("Missing tag 0xBF38")) == "Missing tag 0xBF38"
    assert t.explain(RuntimeError()) == "RuntimeError"
    assert t.explain(None, "text only") == "text only"
    assert len(t.explain(RuntimeError("x" * 900))) == 200


class TestNames(unittest.TestCase):
  def test_profiles(self):
    assert t.profile_lines(WEBBING) == ["Webbing", "Came with the device, for comma prime", f"ICCID {WEBBING.iccid}"]
    assert t.profile_lines(HOME) == ["Home Plan", "Example Mobile", f"ICCID {HOME.iccid}"]
    assert t.profile_lines(TRAVEL) == ["Example Travel", f"ICCID {TRAVEL.iccid}"]
    assert t.profile_lines(Profile("89", "東京", False, "")) == ["eSIM without a name", "ICCID 89"], "characters that the screen can't draw"


class TestModem(unittest.TestCase):
  OWN = Profile("8900", "", True, "Example Mobile")

  def status(self, active=OWN, roaming=True, **modem):
    return t.modem_status({"iccid": active.iccid if active else "", "state": "SEARCHING", "connected": False, "registration": "not_registered"} | modem,
                          active, roaming)

  def test_connected(self):
    word, details = self.status(state="CONNECTED", connected=True, network_type="lte", operator="Example", signal_quality=71)
    assert word == "Connected" and details == "Example, LTE, signal 71%"
    assert self.status(state="CONNECTED", connected=True, network_type="unknown", operator=None, signal_quality=None) == ("Connected", "signal 0%")

  def test_connected_is_only_claimed_when_true(self):
    for modem in ({"state": state, "registration": registration} for state in ("INITIALIZING", "SEARCHING", "CONNECTING", "CONNECTED", "DISCONNECTING", None)
                  for registration in ("not_registered", "home", "searching", "denied", "unknown", "roaming", None)):
      for active in (self.OWN, WEBBING, None):
        word, details = self.status(active, **modem)
        assert word not in ("Connected", "No Modem") and details, modem

  def test_reasons(self):
    assert t.modem_status({}, None, True)[0] == "No Modem"
    assert "comma's own" in self.status(WEBBING)[1]
    assert "Enable Roaming" in self.status(registration="roaming", roaming=False)[1]
    assert "Searching" in self.status(registration="roaming", roaming=True)[1]
    assert "refuses" in self.status(registration="denied")[1]
    assert "APN" in self.status(state="CONNECTED")[1], "connected to the network, but without an address"
    word, details = self.status(iccid="8901", state="CONNECTED", connected=True)
    assert word == "Changing Over" and "Example Mobile" in details, "that is still the old one's connection"


class TestPage(unittest.TestCase):
  def test_page(self):
    """In its own process: the screen's size and the messages' prefix are fixed when the UI is imported."""
    with OpenpilotPrefix():
      env = os.environ | {"RAYLIB_BACKEND": "headless", "BIG": "1", "OFFSCREEN": "1", "SCALE": "1"}
      run = subprocess.run([sys.executable, "-m", "unittest", "-v", "openpilot.whiskers.tests.esim_page"], env=env, cwd=BASEDIR, capture_output=True, text=True,
                           timeout=300)
    print("\n".join(line for line in run.stderr.splitlines() if line.endswith(("ok", "FAIL", "ERROR")) or line.startswith("Ran ")))
    assert run.returncode == 0, run.stderr[-6000:]
    assert "Ran 0 tests" not in run.stderr


if __name__ == "__main__":
  unittest.main()
