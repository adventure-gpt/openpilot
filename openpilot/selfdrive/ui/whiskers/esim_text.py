"""What the 3X's eSIM page understands and says (WhiskersPilot): activation codes, the modem's state, and errors in plain words.

No raylib, so it is testable on its own."""
from __future__ import annotations

import re
from urllib.parse import unquote

import requests

from openpilot.common.esim.base import WEBBING_ICCID_PREFIX, Profile
from openpilot.selfdrive.ui.whiskers.nav_text import display_text
from openpilot.system.ui.lib.multilang import tr, tr_noop

CODE_START = "LPA:1$"
CODE = re.compile(r"LPA:1\$([^\s&]+)", re.IGNORECASE)
SERVER = re.compile(r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]", re.IGNORECASE)

NETWORK_NAMES = {"gsm": "2G", "utran": "3G", "lte": "LTE", "nr": "5G"}

USED = tr_noop("This code was used before. If the eSIM is in the list, just switch to it. If not, ask the carrier for a new code.")
# What the eSIM code in common/esim says, and what it means here. The rest of its messages are clear, or too rare to be worth more than their own words.
ERRORS = {
  "already installed on this device": tr_noop("This eSIM is already on this device. You find it in the list."),
  "already installed on another device": USED,
  "download has already been completed": USED,
  "may have already been used": tr_noop("The eSIM could not be installed. The code may have been used before. Ask the carrier for a new one."),
  "has expired": tr_noop("This code has expired. Ask the carrier for a new one."),
  "Not enough memory": tr_noop("There is no room left on the SIM chip. Delete an eSIM that you no longer need."),
  "Confirmation code required": tr_noop("The carrier wants a confirmation code for this eSIM. This page can't enter one yet. Ask for an eSIM without it."),
  "System time is not set": tr_noop("The device doesn't know the time yet. Connect it to Wi-Fi, wait a minute and try again."),
  " not found": tr_noop("This eSIM is no longer on the device."),
  "iccidOrAidNotFound": tr_noop("This eSIM is no longer on the device."),
  "profileNotInDisabledState": tr_noop("This eSIM is in use. Switch to another one first."),
  "disallowedByPolicy": tr_noop("The carrier doesn't allow this for its eSIM."),
  "catBusy": tr_noop("The SIM chip is busy. Wait a minute and try again."),
  "refusing to delete a comma profile": tr_noop("This eSIM came with the device and stays on it."),
}
# from the serial port and the SIM chip, which gives them no type of their own
NO_ANSWER = ("ISD-R", "AT command", "+CGLA", "APDU")


class CodeError(ValueError):
  """The code can't be used. The message says why, for the screen."""


def read_code(text: str) -> str:
  """The activation code in what was scanned or typed, the way the eSIM code takes it: LPA:1$server$ID.

  Also finds it in the links that carriers send for phones (...?carddata=LPA:1$...), and adds LPA: when only the rest was typed.
  """
  text = "".join(unquote(text).split())
  if text.startswith("1$"):
    text = "LPA:" + text
  found = CODE.search(text)
  if found is None:
    raise CodeError(tr("This is not an eSIM code. Those start with LPA:1$"))
  # after the ID, both optional: the server's certificate number, and 1 if there is a confirmation code
  server, activation, _, confirmation = (found[1].split("$") + ["", "", ""])[:4]
  if not SERVER.fullmatch(server):
    raise CodeError(tr("The part after LPA:1$ has to be the carrier's server, such as rsp.example.com"))
  if not activation:
    raise CodeError(tr("The activation code after the server is missing."))
  if confirmation == "1":
    raise CodeError(tr(ERRORS["Confirmation code required"]))
  return f"{CODE_START}{server}${activation}"


def server_of(code: str) -> str:
  return code.split("$")[1]


def profile_name(profile: Profile) -> str:
  return display_text(profile.nickname).strip() or display_text(profile.provider).strip() or tr("eSIM without a name")


def profile_lines(profile: Profile) -> list[str]:
  """Its name, and what else identifies it."""
  name, provider = profile_name(profile), display_text(profile.provider).strip()
  lines = [name]
  if profile.is_comma:
    lines.append(tr("Came with the device, for comma prime"))
  elif provider and provider != name:
    lines.append(provider)
  return [*lines, f"ICCID {profile.iccid}"]


def modem_status(modem: dict, active: Profile | None, roaming: bool) -> tuple[str, str]:
  """The mobile connection in a word, and what is known about it or can be done. From what AGNOS's modem.py writes down."""
  if not modem:
    return tr("No Modem"), tr("The modem isn't answering. If this stays, restart the device.")
  state, registration, iccid = modem.get("state"), modem.get("registration"), modem.get("iccid") or ""
  if active is not None and iccid and iccid != active.iccid:
    return tr("Changing Over"), tr("The modem is starting with {name}.").format(name=profile_name(active))
  if modem.get("connected"):
    network = NETWORK_NAMES.get(modem.get("network_type") or "", "")
    signal = tr("signal {percent}%").format(percent=modem.get("signal_quality") or 0)
    return tr("Connected"), ", ".join(part for part in (display_text(modem.get("operator") or "").strip(), network, signal) if part)
  if state in ("INITIALIZING", "DISCONNECTING") or not iccid:
    return tr("Starting"), tr("The modem is starting.")
  if registration == "denied":
    return tr("Not Connected"), tr("The network refuses this SIM. Ask the carrier whether the plan is active.")
  if state in ("CONNECTING", "CONNECTED"):
    return tr("Connecting"), tr("A network was found. If this stays, the carrier may need an APN: Back, Advanced.")
  if iccid.startswith(WEBBING_ICCID_PREFIX):
    return tr("Not Connected"), tr("No network. This SIM is comma's own, for its prime subscription.")
  if registration == "roaming" and not roaming:
    return tr("Not Connected"), tr("Only another carrier's network was found. Turn on Enable Roaming: Back, Advanced.")
  return tr("Not Connected"), tr("Searching for a network.")


def explain(error: Exception | None, text: str = "") -> str:
  """An error of the SIM chip, the modem or the carrier's server, for someone who wants to know what to do."""
  if isinstance(error, CodeError):
    return str(error)
  if isinstance(error, requests.exceptions.SSLError):
    return tr("The server in this code could not prove that it belongs to a carrier. Check that you have the right code.")
  if isinstance(error, requests.HTTPError) and error.response is not None:
    return tr("The carrier's server has a problem ({status}). Try again later.").format(status=error.response.status_code)
  if isinstance(error, requests.RequestException):
    return tr("The carrier's server doesn't answer. Check the internet connection and try again.")
  text = str(error) if error is not None and str(error) else text
  for said, meaning in ERRORS.items():
    if said in text:
      return tr(meaning)
  if isinstance(error, OSError) or any(sign in text for sign in NO_ANSWER):  # TimeoutError and SerialException are OSErrors
    return tr("The SIM chip doesn't answer properly. Wait a minute and try again. If that doesn't help, restart the device.")
  text = display_text(text) or type(error).__name__
  return text if len(text) <= 200 else text[:197] + "..."
