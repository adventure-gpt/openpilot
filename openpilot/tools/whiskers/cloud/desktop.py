"""The archive on the operator's own PC, over Tailscale: what is in it, and its videos, while the PC is on. docs/whiskerspilot/ARCHIVE.md

The PC's side is pipeline/archive_service.py. Where it is and its token are in desktop.json in the data folder, which cloud_deploy.py writes:
{"address": "the PC's Tailscale address", "port": 8379, "token": "..."}. Without that file there is no Archive page.

Nothing of this server waits for the PC: a PC that is off, slow or broken only makes the Archive page say so. What was in the archive the last time is
kept, so that the page can still show it. The browser never learns the address or the token, and can't ask the PC for anything that isn't in ASKED.
"""
from __future__ import annotations

import contextlib
import http.client
import json
import re
import socket
import threading
import time
from pathlib import Path
from urllib.parse import urlencode

try:
  from openpilot.tools.whiskers.cloud.store import DRIVE, Refused, now, read_json, write_json
except ImportError:  # on the server, where this folder is all there is
  from store import DRIVE, Refused, now, read_json, write_json  # ty: ignore[import-not-found]

CONFIG, KNOWN, NAMES = "desktop.json", "archive-known.json", "archive-names.json"
CONNECT, ANSWER = 3.0, 30.0  # seconds
REST = 6.0  # after no answer, nobody waits for one again for so long
AT_ONCE = 24  # of the requests that this server can handle at once, so that a slow PC can't take them all
IDLE, SPARE = 25.0, 8  # connections that are kept open between the pieces of a video
MOST = 64 * 1024 * 1024  # of what is read at once: lists and descriptions

NAME, MINUTE = r"[A-Za-z0-9_-]{1,40}--[A-Za-z0-9_-]{1,40}", r"(?:0|[1-9]\d{0,3})"
FILE = rf"(?:record\.json|report\.json|report\.html|{MINUTE}/(?:[qr]log(?:\.zst|\.bz2)?|qcamera\.ts|[fed]camera\.hevc))"
SPEC = r"[A-Za-z0-9_-]{4,3000}"  # a recipe of cut.py, which checks what is in it
CUT = r"video\.json|video\.m3u8|video\.mp4|state\.json|init\.mp4|still\.jpg|\d{1,5}\.m4s"
# everything that can be asked of the PC besides its list: both sides check it
ASKED = re.compile(rf"/(?:api/drives/{NAME}|api/story/{NAME}|play/{NAME}/(?:road|wide|cabin)/(?:master\.m3u8|(?:sd|hd|original)\.(?:json|m3u8))|"
                   + rf"play/{NAME}/{MINUTE}/(?:small|(?:road|wide|cabin)-(?:original|hd|sd))/(?:init\.mp4|\d{{1,5}}-\d{{1,5}}\.m4s)|"
                   + rf"strip/{NAME}/{MINUTE}\.jpg|wave/{NAME}/{MINUTE}\.json|thumb/{NAME}\.jpg|save/{NAME}\.mp4|report/{NAME}|files/{NAME}/{FILE}|"
                   + rf"cut/{NAME}/{SPEC}/(?:(?:road|wide|cabin)/)?(?:{CUT}))", re.ASCII)
QUESTIONS = {"t": r"\d{1,13}", "e": r"\d{1,9}", "v": r"[0-9a-f]{1,20}", "au": r"(?:[0-9a-f]{4}|[0-9a-f]{10})?",
             "from": r"\d{1,6}(?:\.\d{1,3})?", "to": r"\d{1,7}(?:\.\d{1,3})?", "view": r"road|wide|cabin", "quality": r"sd|hd|original", "download": r"1",
             "at": r"\d{1,6}(?:\.\d{1,3})?", "w": r"\d{2,4}", "make": r"1"}
# headers of an answer that go on to the browser
PASSED = ("Content-Length", "Content-Range", "Accept-Ranges", "Content-Encoding", "Content-Disposition", "Cache-Control", "ETag")
KINDS = ("application/json", "application/octet-stream", "application/vnd.apple.mpegurl", "image/jpeg", "text/html; charset=utf-8", "video/iso.segment",
         "video/mp4")

WHY = {
  "unset": "No archive is set up.",
  "off": "Your PC is off, asleep or not signed in to Windows.",
  "stopped": "Your PC is on, but its archive service isn't running.",
  "refused": "Your PC doesn't accept this server. Set up its archive service again.",
  "disk": "The archive's disk isn't connected to your PC.",
  "slow": "Your PC is on, but too busy with something else to answer.",
  "broken": "Your PC's answer couldn't be read.",
  "busy": "Too much is being asked of your PC at once.",
}


class Away(Refused):
  """The PC can't answer. 424, and not one of those that a browser takes for this server being away."""

  def __init__(self, why: str):
    super().__init__(424, WHY[why], pc=why)
    self.why = why


def path_of(path: str, query: dict) -> str:
  """What to ask the PC for, put together anew from what is allowed. Whatever else was in the address is left out or refused."""
  if not ASKED.fullmatch(path):
    raise Refused(404, "no such thing")
  asked = {}
  for name, shape in QUESTIONS.items():
    if name in query:
      if not re.fullmatch(shape, query[name], re.ASCII):
        raise Refused(400, "not understood")
      asked[name] = query[name]
  return path + (f"?{urlencode(asked)}" if asked else "")


class Desktop:
  def __init__(self, root: Path):
    self.root = Path(root)
    self.lock = threading.Lock()
    self.room = threading.BoundedSemaphore(AT_ONCE)
    self._config: tuple = (None, {})  # what the file looked like, and what was in it
    self._spare: list = []  # connections that wait for the next request: (since, address and port, connection)
    self._rest: tuple = (0.0, "")  # until when nobody asks again, and why
    self._known: dict | None = None

  def config(self) -> dict:
    """Read again when it changes, so that setting it up needs no restart."""
    path = self.root / CONFIG
    try:
      stat = path.stat()
      stamp = (stat.st_size, stat.st_mtime_ns)
    except OSError:
      return {}
    if self._config[0] != stamp:
      found = read_json(path, {})
      right = isinstance(found.get("address"), str) and isinstance(found.get("port"), int) and isinstance(found.get("token"), str) and len(found["token"]) >= 32
      with self.lock:
        self._config, self._rest = (stamp, found if right else {}), (0.0, "")
    return self._config[1]

  # *** asking the PC ***

  def _connection(self, config: dict):
    """One that is open already, or None."""
    where = (config["address"], config["port"])
    with self.lock:
      while self._spare:
        since, there, connection = self._spare.pop()
        if there == where and time.monotonic() - since < IDLE:
          return connection
        connection.close()
    return None

  def _failed(self, why: str) -> Away:
    if why in ("off", "stopped"):
      with self.lock:
        self._rest = (time.monotonic() + REST, why)
    return Away(why)

  @contextlib.contextmanager
  def open(self, path: str, method: str = "GET", headers: dict | None = None, again: bool = False):
    """The PC's answer, whose body is still to be read. Away if there is none. again: ask also if it didn't answer a moment ago."""
    config = self.config()
    if not config:
      raise Away("unset")
    if not again and time.monotonic() < self._rest[0]:
      raise Away(self._rest[1])
    if not self.room.acquire(timeout=5):
      raise Away("busy")
    connection = None
    try:
      sent = {"Authorization": f"Bearer {config['token']}", **(headers or {})}
      connection, answer = self._connection(config), None
      if connection is not None:
        try:
          connection.request(method, path, headers=sent)
          answer = connection.getresponse()
        except (OSError, http.client.HTTPException):  # it was closed while it waited. That says nothing about the PC
          connection.close()
          answer = None
      if answer is None:
        connection = http.client.HTTPConnection(config["address"], config["port"], timeout=CONNECT)
        try:
          connection.connect()
        except ConnectionRefusedError:
          raise self._failed("stopped") from None
        except OSError:
          raise self._failed("off") from None
        connection.sock.settimeout(ANSWER)
        try:
          connection.request(method, path, headers=sent)
          answer = connection.getresponse()
        except socket.timeout:  # noqa: UP041, two classes before Python 3.10
          raise self._failed("slow") from None
        except (OSError, http.client.HTTPException):
          raise self._failed("broken") from None
      self._rest = (0.0, "")
      if answer.status in (401, 403):  # must not look like this server's own: the browser would sign out
        raise Away("refused")
      if answer.status == 503:
        raise Away("disk")
      yield answer
      if answer.isclosed() and not answer.will_close:
        with self.lock:
          if len(self._spare) < SPARE:
            self._spare.append((time.monotonic(), (config["address"], config["port"]), connection))
            connection = None
    finally:
      if connection is not None:
        connection.close()
      self.room.release()

  @staticmethod
  def said(answer) -> dict:
    """The JSON of an answer. Refused if the PC says no, in its own words: not here, or still preparing it."""
    try:
      value = json.loads(answer.read(MOST))
    except socket.timeout:  # noqa: UP041, two classes before Python 3.10
      raise Away("slow") from None
    except (OSError, ValueError, http.client.HTTPException):
      raise Away("broken") from None
    # unmade: it tried, and can't read the video. Asking again is of no use, and the page has to know
    if not isinstance(value, dict) or (answer.status not in (200, 400, 404, 409) and not (answer.status == 500 and value.get("unmade") is True)):
      raise Away("broken")
    if answer.status != 200:
      raise Refused(answer.status, str(value.get("error", ""))[:200], **{k: value[k] for k in ("preparing", "of", "unmade") if isinstance(value.get(k), int)})
    return value

  def json(self, path: str, again: bool = False) -> dict:
    with self.open(path, again=again) as answer:
      return self.said(answer)

  # *** what is there ***

  def known(self) -> dict:
    """What the PC said the last time."""
    if self._known is None:
      self._known = read_json(self.root / KNOWN, {})
    return self._known

  def drives(self, only_known: bool = False) -> dict:
    """The list, asked now or as it was the last time. available says which, and why says what is wrong."""
    said, why = None, ""
    if not only_known:
      try:
        said = self.json("/api/drives", again=True)
        if not isinstance(said.get("drives"), list):
          raise Away("broken")
        said["drives"] = [d for d in said["drives"] if isinstance(d, dict) and DRIVE.fullmatch(str(d.get("drive")))]
      except Refused as e:
        said, why = None, getattr(e, "why", "broken")
    if said is not None:
      before, fresh = self.known(), {**said, "at": now()}
      self._known = fresh
      if {**before, "at": 0} != {**fresh, "at": 0} or fresh["at"] - before.get("at", 0) > 60:
        write_json(self.root / KNOWN, fresh)
    known = self.known()
    return {**known, "drives": [dict(d) for d in known.get("drives", [])], "at": known.get("at"), "available": said is not None, "why": why,
            "says": WHY.get(why, ""), "set": bool(self.config())}

  def health(self) -> dict:
    """How the archive was doing the last time, in the PC's words: text, problem, and when that was. Empty if it never said."""
    known = self.known() if self.config() else {}
    said = known.get("health")
    if not isinstance(said, dict) or not isinstance(said.get("text"), str) or not isinstance(known.get("at"), (int, float)):
      return {}
    return {"text": said["text"][:400], "problem": bool(said.get("problem")), "at": known["at"]}

  def names(self) -> set:
    return {d["drive"] for d in self.known().get("drives", [])} if self.config() else set()

  # *** what somebody called a drive stays after this server gave the drive up ***

  def titles(self) -> dict:
    return read_json(self.root / NAMES, {})

  def name(self, drive: str, about: dict) -> None:
    with self.lock:
      titles = self.titles()
      before = titles.get(drive, {})
      after = {k: v for k, v in {**before, **{k: about[k] for k in ("title", "note") if k in about}}.items() if v}
      if after == before:
        return
      if after:
        titles[drive] = after
      else:
        titles.pop(drive, None)
      write_json(self.root / NAMES, titles)

  @staticmethod
  def lacks(line: dict, files: dict) -> int:
    """How many of this server's files of a drive the archive doesn't have yet. line is the PC's: how many it has of each kind."""
    have, here = line.get("counts", {}), {}
    for rel in files:
      name = rel.rsplit("/", 1)[-1]
      here[name] = here.get(name, 0) + 1
    return sum(max(0, n - int(have.get(name, 0))) for name, n in here.items() if not name.startswith("report"))
