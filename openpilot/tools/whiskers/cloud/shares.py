"""Links to a part of a drive, for people without an account. docs/whiskerspilot/SHARE.md

  shares.json              every link: what it shows, until when, and how often it was opened
  shares/<id>/<n>/         the finished video of a cloud drive in each of its formats. It stays when the drive is given up
  shares/<id>/poster.jpg   its picture

A link shows its videos and nothing else. They are made from the chosen part and cameras alone, so that there is nothing around them to ask for. A drive of
the archive is played by the PC, through here, while the PC is on. Whoever has the link can watch, unless it has a password. A link that ended, one that
never was and one with a wrong character all get the same answer.

The secret part of the address is only in shares.json and in what the owner sees: not in folders, logs or errors. Only the standard library, and Python 3.8.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import sys
import threading
from pathlib import Path

try:
  from openpilot.tools.whiskers.cloud import account, media
  from openpilot.tools.whiskers.cloud.cut import FPS, LATER, NOW, WHEN, Cut, Cutter, data_rate, hides, part, recipe, spec_of
  from openpilot.tools.whiskers.cloud.desktop import Away, Desktop
  from openpilot.tools.whiskers.cloud.store import GB, Refused, Store, check_drive, now, read_json, tree_size, write_json
except ImportError:  # on the server, where this folder is all there is
  import account  # ty: ignore[import-not-found]
  import media  # ty: ignore[import-not-found]
  from cut import FPS, LATER, NOW, WHEN, Cut, Cutter, data_rate, hides, part, recipe, spec_of  # ty: ignore[import-not-found]
  from desktop import Away, Desktop  # ty: ignore[import-not-found]
  from store import GB, Refused, Store, check_drive, now, read_json, tree_size, write_json  # ty: ignore[import-not-found]

FILE = "shares.json"
TOKEN = re.compile(r"[A-Za-z0-9_-]{22}")
MOST, VIDEOS, LONGEST = 500, 4, 3 * 3600
ROOM = 5 * GB  # for all of them
REMEMBERED = 30 * 86400  # how long an ended link stays on the list
PASSWORD = (6, 128)
AGAIN = 1800  # seconds in which the same visitor counts once
GONE = "This link doesn't work anymore."
AWAY = "This video is on a computer that isn't on right now. Try again later."
SLOW = ("slow", "broken", "busy")  # why the PC didn't answer although it is on
BUSY = "The computer that this video is on is busy. It goes on in a moment."
MAKING = "This video is still being prepared."
LOST = "This video isn't there at the moment. Try again later."


class Watched:
  """One of a link's videos, and where it comes from now: the finished files, or the drive while they are being made."""

  def __init__(self, stream: dict, cut: Cut | None, folder: Path):
    self.stream, self.cut, self.folder = stream, cut, folder


class Shares:
  def __init__(self, store: Store, cutter: Cutter, desktop: Desktop):
    self.store, self.cutter, self.desktop = store, cutter, desktop
    self.path, self.folder = store.root / FILE, store.shares
    self.lock = threading.RLock()
    self.work = threading.Condition()
    self.new = False  # something was asked for since run() looked the last time
    self.shares: dict = {i: s for i, s in read_json(self.path, {}).get("shares", {}).items() if isinstance(s, dict) and TOKEN.fullmatch(str(s.get("token")))}
    self.progress: dict = {}  # (id, number) -> {made, of, size, problem}
    self.limiters: dict = {}
    self.hashing = threading.Lock()  # one at a time: each takes 32 MB
    self.visitors: dict = {}
    self.finished: dict = {}

  def save(self) -> None:
    write_json(self.path, {"shares": self.shares})

  # *** who may see what ***

  @staticmethod
  def ended(share: dict) -> str:
    return share.get("ended", {}).get("why", "") or ("expired" if share["expires"] and now() >= share["expires"] else "")

  def find(self, token: str) -> tuple:
    with self.lock:
      for name, share in self.shares.items():
        if hmac.compare_digest(share["token"].encode(), token.encode()) and not self.ended(share):
          return name, share
    raise Refused(404, GONE)

  def alive(self, name: str) -> bool:
    share = self.shares.get(name)
    return share is not None and not self.ended(share)

  @staticmethod
  def key(share: dict) -> str:
    """What a browser gets for the right password. Another password makes it worthless."""
    return hmac.new(bytes.fromhex(share["secret"]), json.dumps(share["password"], sort_keys=True).encode(), hashlib.sha256).hexdigest()

  def unlock(self, name: str, share: dict, password: str, client: str) -> str:
    with self.lock:
      limiter = self.limiters.setdefault(name, account.Limiter())
    limiter.attempt(client)
    hashed = share["password"]
    with self.hashing:
      right = hashed is not None and hmac.compare_digest(account.scrypt(password, bytes.fromhex(hashed["salt"]), hashed).hex(), hashed["hash"])
    if not right:
      raise Refused(403, "That isn't the password.")
    limiter.success(client)
    return self.key(share)

  def visited(self, name: str, client: str) -> None:
    who = (name, account.Limiter.place(client))
    with self.lock:
      self.visitors = {k: t for k, t in self.visitors.items() if now() - t < AGAIN}
      if who in self.visitors or name not in self.shares:
        return
      self.visitors[who] = now()
      self.shares[name]["views"] += 1
      self.shares[name]["seen"] = now()
      self.save()

  # *** making and ending them ***

  def hashed(self, password) -> dict | None:
    if password in (None, ""):
      return None
    if not isinstance(password, str) or not PASSWORD[0] <= len(password) <= PASSWORD[1]:
      raise Refused(400, f"The password needs {PASSWORD[0]} to {PASSWORD[1]} characters.")
    with self.hashing:
      return account.hash_password(password)

  @staticmethod
  def until(value) -> float:
    """value: seconds from now, 0 for no end."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 3660 * 86400:
      raise Refused(400, "That isn't a time for the link to end.")
    return now() + value if value else 0.0

  @staticmethod
  def titled(value) -> str:
    return " ".join(str(value or "").split())[:80]

  def looked(self, source: str, drive: str, value: dict) -> dict:
    """What a recipe comes to: how long, how large, which cameras. Refused if there is nothing."""
    if source == "archive":
      return self.desktop.json(f"/cut/{drive}/{spec_of(value)}/state.json?make=1")
    return self.cutter.state(self.cutter.cut(drive, value))

  @staticmethod
  def formats_in(given) -> None:
    if not isinstance(given, list) or not 1 <= len(given) <= VIDEOS or any(not isinstance(v, dict) or not isinstance(v.get("recipe"), dict) for v in given):
      raise Refused(400, f"Choose one to {VIDEOS} formats.")

  def fixed(self, source: str, drive: str, value: dict, when: dict) -> tuple:
    """What there is of the parts that were chosen, and they themselves as they stay. The drive can still grow. The link shows what there was when it was
    made: a camera that comes later must not turn up in what was already sent."""
    facts = self.looked(source, drive, {**value, **when})
    if facts["seconds"] > LONGEST:
      raise Refused(400, f"A link can show at most {LONGEST // 3600} hours. Choose a shorter part.")
    if when.get("then") and "then" not in facts:  # or what was left out would be in the video
      raise Refused(424, "Your PC's archive service doesn't know videos of several parts yet. Set it up once more.")
    then = [[round(a, 3), round(b, 3)] for a, b in facts.get("then", ())]
    return facts, {"start": round(facts["start"], 3), "end": round(facts["end"], 3), "muted": when["muted"], **({"then": then} if then else {})}

  def worked_out(self, source: str, drive: str, given: list, when: dict) -> tuple:
    """What a link's videos are: from the formats that somebody chose, and what the drive has of that part now. A video with "own" set has other parts than
    the first one."""
    chosen = recipe(given[0].get("recipe"))
    facts, when = self.fixed(source, drive, chosen, when)
    videos, size = [], 0
    for n, video in enumerate(given):
      value, about, parts = recipe(video.get("recipe")), facts, when
      # another format may arrange the cameras differently, but never bring in one that wasn't chosen, or sound
      wanted, layout = [c for c in value["cameras"] if c in chosen["cameras"]] or chosen["cameras"][:1], value["layout"]
      value.update(cameras=wanted, layout=layout if len(wanted) > 1 else "single", sound=chosen["sound"])
      if n and video.get("own"):
        about, parts = self.fixed(source, drive, value, part(video["recipe"]))
      cameras = [c for c in wanted if c in about["cameras"]] or about["cameras"][:1]
      value.update(cameras=cameras, layout=layout if len(cameras) > 1 else "single", **parts)
      one = {"name": self.titled(video.get("name"))[:40] or "Video", "recipe": value}
      if about is not facts:
        one.update(own=True, seconds=round(about["seconds"], 2))
      if cameras != wanted:  # what it was meant to show, for when it is there. An older version of this program doesn't look at it
        one["wanted"] = {"cameras": wanted, "layout": layout if len(wanted) > 1 else "single"}
      size += round(data_rate(value) * about["seconds"] / 8)
      videos.append(one)
    return facts, videos, size

  def room(self, size: int) -> None:
    if tree_size(self.folder) + size > ROOM:
      raise Refused(507, "The links have no room left for a video of this size. End an older link, or choose a smaller format or a shorter part.")
    self.store.room_for(size)

  def create(self, fields: dict) -> dict:
    source, drive = fields.get("source"), check_drive(str(fields.get("drive")))
    if source not in ("cloud", "archive"):
      raise Refused(400, "Choose the cloud or the archive.")
    if source == "archive" and drive not in self.desktop.names():
      found = self.desktop.drives()  # it may have come since somebody looked at the list
      if found["set"] and not found["available"]:
        raise Refused(424, "Your PC isn't on, so there can't be a link to its drives right now.")
    if (source == "cloud" and not self.store.meta(drive)) or (source == "archive" and drive not in self.desktop.names()):
      raise Refused(404, "This drive isn't there anymore.")
    given = fields.get("videos")
    self.formats_in(given)
    first = given[0]["recipe"]
    facts, videos, size = self.worked_out(source, drive, given, part(first))
    share = {"token": secrets.token_urlsafe(16), "secret": secrets.token_hex(32), "made": now(), "title": self.titled(fields.get("title")), "source": source,
             "drive": drive, "seconds": round(facts["seconds"], 2), "videos": videos, "sound": facts["sound"], "hasSound": facts["hasSound"],
             "expires": self.until(fields.get("expires", 0)), "download": bool(fields.get("download", True)), "password": self.hashed(fields.get("password")),
             "engaged": bool(fields.get("engaged", True)), "touches": bool(fields.get("touches", False)),
             "views": 0, "seen": None}
    with self.lock:
      if sum(not self.ended(s) for s in self.shares.values()) >= MOST:
        raise Refused(409, f"{MOST} links are the most. End one that nobody needs.")
      if source == "cloud":
        self.room(size)
      name = secrets.token_hex(6)
      (self.folder / name).mkdir(parents=True, mode=0o700)
      self.shares[name] = share
      self.save()
    self.store.event("shared", drive, name=share["title"])
    self.go_on()
    return self.told(name, share)

  def settings(self, fields: dict) -> dict:
    """What a link says and allows, without its videos: only what is in fields."""
    changes: dict = {}
    if "title" in fields:
      changes["title"] = self.titled(fields["title"])
    if "expires" in fields:
      changes["expires"] = self.until(fields["expires"])
    for flag in ("download", "engaged", "touches"):
      if flag in fields:
        changes[flag] = bool(fields[flag])
    if "password" in fields:
      changes["password"] = self.hashed(fields["password"])
    return changes

  def open_one(self, name: str) -> dict:
    share = self.shares.get(name)
    if share is None:
      raise Refused(404, "This link isn't there anymore.")
    if self.ended(share):
      raise Refused(409, "This link has ended. Make a new one.")
    return share

  def change(self, name: str, fields: dict) -> dict:
    changes = self.settings(fields)
    with self.lock:
      share = self.open_one(name)
      share.update(changes)
      self.save()
      return self.told(name, share)

  def again(self, name: str, fields: dict) -> dict:
    """Makes the videos of a link once more, at the same address and of the same part: in another format, with the cameras that were missing, or with
    or without sound. The sound stays as it was unless its owner says so."""
    with self.lock:
      share = self.open_one(name)
      old, source, drive = share["videos"], share["source"], share["drive"]
    self.still_there(source, drive)
    first = old[0]["recipe"]
    given = fields.get("videos")
    if given is None:
      given = [{"name": v["name"], "own": v.get("own", False), "recipe": {**v["recipe"], **v.get("wanted", {})}} for v in old]
    else:
      self.formats_in(given)
    # the same part with the same sound: a format never brings sound in by itself
    sound = fields["sound"] if isinstance(fields.get("sound"), bool) else first["sound"]
    given = [{**v, "recipe": {**v["recipe"], "sound": sound}} for v in given]
    facts, videos, size = self.worked_out(source, drive, given, {k: first[k] for k in WHEN if k in first})
    if share.get("lost") and facts["seconds"] < share["seconds"] - 1:
      raise Refused(409, "Not all of this part of the drive is back yet. The 3X sends what it still has.")
    return self.replace(name, share, old, facts, videos, size, {})

  def edit(self, name: str, fields: dict) -> dict:
    """The owner changes a link in every way: its settings, and with videos (as for create) also the part of the drive, the cameras, the sound and the
    formats. The address stays. All of it happens, or nothing."""
    changes = self.settings(fields)
    with self.lock:
      share = self.open_one(name)
      old, source, drive = share["videos"], share["source"], share["drive"]
    given = fields.get("videos")
    if given is None:
      return self.change(name, fields)
    self.formats_in(given)
    self.still_there(source, drive)
    facts, videos, size = self.worked_out(source, drive, given, part(given[0]["recipe"]))
    return self.replace(name, share, old, facts, videos, size, changes)

  def still_there(self, source: str, drive: str) -> None:
    if source == "cloud" and not self.store.meta(drive):
      raise Refused(409, "The drive isn't in the cloud anymore, so its video can't be made again.")

  def replace(self, name: str, share: dict, old: list, facts: dict, videos: list, size: int, changes: dict) -> dict:
    """Puts other videos behind a link. Those that come out as they were stay as they are."""
    with self.lock:
      if self.shares.get(name) is not share or self.ended(share):
        raise Refused(409, "This link has ended. Make a new one.")
      if share["videos"] is not old:
        raise Refused(409, "This link was just changed somewhere else. Look at it again.")
      if not share.get("lost") and [v["recipe"] for v in videos] == [v["recipe"] for v in old]:
        # only settings or a name are new, or the cameras that are asked for aren't there yet: the videos stay, and the link knows what it is meant to show
        share["videos"] = [{**v, "recipe": o["recipe"], **({"engaged": o["engaged"]} if "engaged" in o else {})}
                           for v, o in zip(videos, old)]  # noqa: B905 - Python 3.8
        share.update(changes)
        self.save()
        return self.told(name, share)
      if share["source"] == "cloud":
        self.room(max(0, size - tree_size(self.folder / name)))
      share.update(changes, videos=videos, seconds=round(facts["seconds"], 2), sound=facts["sound"], hasSound=facts["hasSound"])
      for old_state in ("ready", "lost"):
        share.pop(old_state, None)
      self.save()
      shutil.rmtree(self.folder / name, ignore_errors=True)
      (self.folder / name).mkdir(parents=True, mode=0o700, exist_ok=True)
      for known in (self.progress, self.finished):
        for key in [k for k in known if k[0] == name]:
          del known[key]
    self.store.event("shared", share["drive"], name=share["title"])
    self.go_on()
    return self.told(name, share)

  def end(self, name: str, why: str = "ended") -> None:
    """From here on nobody gets another piece. Its files go too."""
    with self.lock:
      share = self.shares.get(name)
      if share is None:
        raise Refused(404, "This link isn't there anymore.")
      if "ended" not in share:
        share["ended"] = {"at": now(), "why": why}
        self.save()
        self.store.event("unshared", share["drive"], name=share["title"], why=why)
    self.drop(name)

  def drop(self, name: str) -> None:
    shutil.rmtree(self.folder / name, ignore_errors=True)
    with self.lock:
      for known in (self.progress, self.finished):
        for key in [k for k in known if k[0] == name]:
          del known[key]
      self.limiters.pop(name, None)

  def forget(self, name: str) -> None:
    self.end(name)
    with self.lock:
      self.shares.pop(name, None)
      self.save()

  def tidy(self) -> None:
    for name, share in list(self.shares.items()):
      if self.ended(share) == "expired" and "ended" not in share:
        self.end(name, "expired")
      if "ended" in share:
        self.drop(name)
        if now() - share["ended"]["at"] > REMEMBERED:
          self.forget(name)
    for path in self.folder.iterdir() if self.folder.is_dir() else ():
      if path.name not in self.shares:
        shutil.rmtree(path, ignore_errors=True)

  # *** for the owner ***

  def told(self, name: str, share: dict) -> dict:
    videos = []
    for n, video in enumerate(share["videos"]):
      state = self.progress.get((name, n)) or self.kept(name, n)
      lacking = [c for c in video.get("wanted", {}).get("cameras", ()) if c not in video["recipe"]["cameras"]]
      videos.append({"name": video["name"], **{k: video["recipe"][k] for k in ("layout", "cameras", "width", "height", "fps", "codec")}, **state,
                     "recipe": video["recipe"], "own": bool(video.get("own")), **({"wanted": video["wanted"]} if "wanted" in video else {}),
                     **({"lacking": lacking} if lacking else {}), **({"seconds": video["seconds"]} if "seconds" in video else {}),
                     **({"parts": len(video["recipe"].get("then", ())) + 1} if video.get("own") else {})})
    first = share["videos"][0]["recipe"]
    why = self.ended(share)
    ended = share.get("ended") or ({"at": share["expires"], "why": why} if why else None)
    return {"id": name, **({"token": share["token"]} if not why else {}), "ended": ended, "videos": videos, "password": share["password"] is not None,
            "start": first["start"], "end": first["end"], "then": first.get("then", []), "muted": first["muted"], "cameras": first["cameras"],
            **({"lost": True} if share.get("lost") else {}), "engaged": share.get("engaged", True),  # older links have nothing about it: shown
            "touches": share.get("touches", False),  # and the driver's touches are only shown where somebody chose it
            **{k: share[k] for k in ("made", "title", "source", "drive", "seconds", "sound", "hasSound", "expires", "download", "views", "seen")}}

  def list(self) -> list:
    with self.lock:
      found = [(self.told(name, share), share) for name, share in self.shares.items()]
    for told, share in found:
      if told["ended"] is None and share["source"] == "cloud" and any("lacking" in v for v in told["videos"]):
        told["come"] = self.come(share)
    return sorted((told for told, _ in found), key=lambda s: s["made"], reverse=True)

  def come(self, share: dict) -> list:
    """The cameras that a link into the cloud was meant to show, that weren't there, and that are now: in every minute of its part that has the
    others, because they arrive a minute at a time."""
    found: set = set()
    for video in share["videos"]:
      if "wanted" in video:
        try:
          pieces = self.cutter.cut(share["drive"], {**video["recipe"], **video["wanted"]}).pieces
        except (Refused, media.Bad, OSError):
          continue
        found |= {c for c in video["wanted"]["cameras"] if c not in video["recipe"]["cameras"] and all(c[0] in there for _, _, _, there, _, _ in pieces)}
    return [c for c in ("road", "wide", "cabin") if c in found]

  def kept(self, name: str, n: int) -> dict:
    """How far one was when this process began."""
    about = read_json(self.folder / name / str(n) / "about.json", {})
    return {"made": about["of"], "of": about["of"], "size": about["size"], "problem": ""} if about else {"made": 0, "of": 0, "size": 0, "problem": ""}

  # *** making the videos ***

  def go_on(self) -> None:
    with self.work:
      self.new = True
      self.work.notify_all()

  def run(self, stop: threading.Event) -> None:
    while not stop.is_set():
      left = self.new = False
      for name, share in list(self.shares.items()):
        if stop.is_set():
          return
        if not self.ended(share):
          try:
            left = self.make(name, share, stop) or left
          except Exception:  # one that can't be made must not keep the others
            sys.excepthook(*sys.exc_info())
      with self.work:
        if not self.new:  # or a link that was made while another one's video was made would wait here
          self.work.wait(20 if left else 300)

  def make(self, name: str, share: dict, stop: threading.Event) -> bool:
    """Whether there is something left to do later."""
    left = False
    self.poster(name, share)  # first: apps that show a preview of a link ask for it right away
    if share["source"] == "archive":
      if not share.get("ready"):
        left = self.ask_pc(name, share)
    else:
      for n in range(len(share["videos"])):
        left = self.cook(name, share, n, stop) or left
        self.engaged(name, share, n)  # while the drive is still there: the video stays longer
    return left or not (self.folder / name / "poster.jpg").is_file()

  def ask_pc(self, name: str, share: dict) -> bool:
    ready = True
    for n, video in enumerate(share["videos"]):
      try:
        said = self.desktop.json(f"/cut/{share['drive']}/{spec_of(video['recipe'])}/state.json?make=1")
      except Refused:
        ready = False
        continue
      self.progress[name, n] = {k: said[k] for k in ("made", "of", "size", "problem")}
      ready = ready and said["made"] == said["of"]
    if ready:
      with self.lock:
        share["ready"] = True
        self.save()
    return not ready

  def cook(self, name: str, share: dict, n: int, stop: threading.Event) -> bool:
    folder = self.folder / name / str(n)
    if (folder / "about.json").is_file():
      return False
    if share.get("lost"):
      self.progress[name, n] = {"made": 0, "of": 0, "size": 0, "problem": "This video was lost with the old server. Make it again when the drive is back."}
      return False
    drive, value = share["drive"], share["videos"][n]["recipe"]
    state = self.progress.setdefault((name, n), {"made": 0, "of": 0, "size": round(data_rate(value) * share["videos"][n].get("seconds", share["seconds"]) / 8),
                                                  "problem": ""})
    try:
      if not self.store.meta(drive):
        raise Refused(404, "The drive was deleted before its video was finished.")
      one = self.cutter.cut(drive, value)
      state["of"] = len(one.pieces)
      if read_json(folder / "plan.json", {}).get("version") != one.version:  # the drive looks different now
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True, mode=0o700)
        write_json(folder / "plan.json", {"version": one.version})
      abouts, size = [], 0
      for i in range(len(one.pieces)):
        if stop.is_set() or not self.alive(name):
          return False
        if not self.current(share, n, value):  # it is made in another way now
          return True
        path = folder / f"{i}.m4s"
        if path.is_file():
          data = path.read_bytes()
        else:
          if not (folder / f"{i + 1}.m4s").is_file():
            self.cutter.ahead(one, i + 1, 1, LATER)
          data = self.cutter.fragment(one, i, LATER)
          with self.lock:
            if not self.current(share, n, value):
              return True
            put(path, data)
        abouts.append(media.fragment_of(data))
        size += len(data)
        state.update(made=i + 1, size=round(size * len(one.pieces) / (i + 1)), problem="")
      head = self.cutter.init(one)
      with self.lock:
        if not self.current(share, n, value):
          return True
        put(folder / "init.mp4", head)
      stream = self.cutter.stream(one)
      for line, about in zip(stream["pieces"], abouts):  # noqa: B905 - Python 3.8
        line[4] = about["content"][1]
      with self.lock:
        if not self.current(share, n, value):
          return True
        if self.alive(name):
          write_json(folder / "about.json", {"of": len(abouts), "size": size, "stream": as_sent(stream), "pieces": abouts})
          self.progress.pop((name, n), None)
      return False
    except (Refused, media.Bad, OSError) as e:
      state["problem"] = str(e) or type(e).__name__
      return getattr(e, "status", 500) != 404

  @staticmethod
  def current(share: dict, n: int, value: dict) -> bool:
    return n < len(share["videos"]) and share["videos"][n]["recipe"] is value

  def poster(self, name: str, share: dict) -> None:
    target = self.folder / name / "poster.jpg"
    if target.is_file() or not self.alive(name):
      return
    at, value = share["seconds"] / 2, share["videos"][0]["recipe"]  # the middle: a drive begins where its car was parked, and chats keep this picture
    try:
      if share["source"] == "archive":
        with self.desktop.open(f"/cut/{share['drive']}/{spec_of(value)}/still.jpg?at={at:.2f}&w=1280") as answer:
          data = answer.read(8 << 20) if answer.status == 200 else b""
      else:
        data = self.cutter.still(self.cutter.cut(share["drive"], value), at, level=LATER).read_bytes()
      with self.lock:
        if data and self.alive(name) and self.current(share, 0, value):
          put(target, data)
    except (Refused, media.Bad, OSError):
      pass  # the next time

  # *** watching ***

  def standing(self, name: str, share: dict) -> tuple:
    """Why it can't be watched at the moment, in words for whoever has the link, or nothing; and how far each video is. Only a finished one can be saved,
    and the PC goes on with it while somebody who may save it has the page open."""
    videos = [{**{k: v[k] for k in ("name", "width", "height", "fps", "codec", "made", "of", "size")},
               # a format is named after what it shows. Without one of its cameras its name would promise what nobody sees
               **({"name": " and ".join(c.capitalize() for c in v["cameras"])} if "lacking" in v else {}),
               **({"seconds": v["seconds"]} if "seconds" in v else {})} for v in self.told(name, share)["videos"]]
    shown, touched = share.get("engaged", True), share.get("touches", False)
    wanted = (*(("engaged",) if shown else ()), *(("touches",) if touched else ()), *(("unsure",) if shown or touched else ()))
    for n, video in enumerate(videos):
      if share["source"] == "cloud" and video["made"] < max(1, video["of"]):
        video.update(tracks=self.tracks(share, n), fit=share["videos"][n]["recipe"]["fit"])
      if share["source"] == "cloud" and wanted:
        video.update({k: v for k, v in self.engaged(name, share, n).items() if k in wanted})
    if share["source"] == "archive":
      for n, video in enumerate(videos):
        try:
          said = self.desktop.json(self.there(share, n, "state.json") + ("?make=1" if share["download"] else ""))
          video.update({k: said[k] for k in ("made", "of", "size", *wanted) if k in said})
          value = share["videos"][n]["recipe"]
          video.update(tracks=[] if hides(value) else said.get("tracks", []), fit=value["fit"])
        except Refused as e:
          if isinstance(e, Away) and e.why not in SLOW:  # one that is only slow plays on in a moment, and nobody is sent away
            return AWAY, videos
          if e.status != 409 and not isinstance(e, Away):
            return str(unnamed(e)), videos
          video.update(made=0)
    return LOST if share.get("lost") else "", videos

  def kept_stream(self, name: str, n: int) -> dict:
    """What there is to say about a finished video, or nothing."""
    known = self.finished.get((name, n)) or read_json(self.folder / name / str(n) / "about.json", {})
    if known:
      self.finished[name, n] = known
      while len(self.finished) > 8:
        self.finished.pop(next(iter(self.finished)))
    return known.get("stream", {})

  def watched(self, name: str, share: dict, n: int) -> Watched:
    if not 0 <= n < len(share["videos"]):
      raise Refused(404, GONE)
    folder = self.folder / name / str(n)
    if share["source"] == "archive":
      try:
        stream = self.desktop.json(self.there(share, n, "video.json"))
      except Refused as e:
        raise unnamed(e) from None
      return Watched(as_sent(stream), None, folder)
    stream = self.kept_stream(name, n)
    if stream:
      return Watched(stream, None, folder)
    if not self.store.meta(share["drive"]):
      raise Refused(404, GONE)
    if share.get("lost"):  # or it would show whatever part of the drive has come back so far
      raise Refused(409, LOST)
    try:
      one = self.cutter.cut(share["drive"], share["videos"][n]["recipe"])
      return Watched(as_sent(self.cutter.stream(one)), one, folder)
    except Refused as e:
      raise unnamed(e) from None

  def engaged(self, name: str, share: dict, n: int) -> dict:
    """Where WhiskersPilot was driving in one of its videos, in that video's own time. Kept with the link once all of it is known, as the drive can be
    deleted before the link ends."""
    video = share["videos"][n]
    known = video.get("engaged", {})
    current = "touches" in known and all(t[2] != "steering" for t in known["touches"])  # older ones don't say which way the wheel went
    if (known and not known["unsure"] and current) or share.get("lost") or not self.store.meta(share["drive"]):
      return known
    try:
      one = self.cutter.cut(share["drive"], video["recipe"])
      finished = self.kept_stream(name, n)
      if finished and abs(finished["seconds"] - one.length / media.CLOCK) > 0.2:  # the drive had less, or another clock, when the video was made
        return known
      found = self.cutter.engaged(one)
    except (Refused, media.Bad, OSError):
      return known
    if found and found != known:
      with self.lock:
        if self.shares.get(name) is share and share["videos"][n:n + 1] == [video]:  # it may have ended, or be another video by now
          video["engaged"] = found
          self.save()
    return found or known

  # An arrangement of cameras takes longer to make than to watch. Until it is finished, a visitor's browser arranges the cameras itself (Cutter.tracks)

  def tracks(self, share: dict, n: int) -> list:
    value = share["videos"][n]["recipe"]
    if hides(value) or share.get("lost") or not self.store.meta(share["drive"]):
      return []
    try:
      return self.cutter.tracks(self.cutter.cut(share["drive"], value))
    except (Refused, media.Bad, OSError):
      return []

  @staticmethod
  def may_see(share: dict, n: int, camera: str) -> None:
    """One camera by itself: only those in the video, and not if the format cuts something off."""
    value = share["videos"][n]["recipe"]
    if camera not in value["cameras"] or len(value["cameras"]) < 2 or hides(value) or share.get("lost"):
      raise Refused(404, GONE)

  def track(self, share: dict, n: int, camera: str) -> Cut:
    self.may_see(share, n, camera)
    if not self.store.meta(share["drive"]):
      raise Refused(404, GONE)
    return self.cutter.track(self.cutter.cut(share["drive"], share["videos"][n]["recipe"]), camera)

  def track_stream(self, share: dict, n: int, camera: str) -> dict:
    self.may_see(share, n, camera)
    try:
      if share["source"] == "archive":
        return as_sent(self.desktop.json(self.there(share, n, f"{camera}/video.json")))
      return as_sent(self.cutter.stream(self.track(share, n, camera)))
    except Refused as e:
      raise unnamed(e) from None

  def track_piece(self, share: dict, n: int, camera: str, which: int | None) -> bytes:
    """One piece, or the headers."""
    try:
      one = self.track(share, n, camera)
      return self.cutter.init(one) if which is None else self.cutter.fragment(one, which, NOW, 2)
    except Refused as e:
      raise unnamed(e) from None

  @staticmethod
  def there(share: dict, n: int, what: str) -> str:
    return f"/cut/{share['drive']}/{spec_of(share['videos'][n]['recipe'])}/{what}"

  def piece(self, name: str, share: dict, n: int, which: int) -> bytes:
    """One piece of a cloud drive's video."""
    path = self.folder / name / str(n) / f"{which}.m4s"
    try:
      return path.read_bytes()
    except OSError:
      pass
    one = self.watched(name, share, n)
    if one.cut is None or not 0 <= which < len(one.cut.pieces):
      raise Refused(404, GONE)
    try:
      return self.cutter.fragment(one.cut, which, NOW, 2)
    except Refused as e:
      raise unnamed(e) from None

  def init(self, name: str, share: dict, n: int) -> bytes:
    try:
      return (self.folder / name / str(n) / "init.mp4").read_bytes()
    except OSError:
      pass
    one = self.watched(name, share, n)
    if one.cut is None:
      raise Refused(404, GONE)
    return self.cutter.init(one.cut)

  def whole(self, name: str, share: dict, n: int) -> media.Joined:
    """The finished video of a cloud drive as one file."""
    folder = self.folder / name / str(n)
    if not 0 <= n < len(share["videos"]):
      raise Refused(404, GONE)
    about = read_json(folder / "about.json", {})
    if not about:
      state = self.progress.get((name, n), {})
      raise Refused(409, MAKING, preparing=max(1, state.get("of", 0) - state.get("made", 0)), of=max(1, state.get("of", 0)))

    def read(i: int) -> bytes:
      if not self.alive(name):
        raise Refused(404, GONE)
      return (folder / f"{i}.m4s").read_bytes()
    return media.Joined([(folder / "init.mp4").read_bytes()], [(0, piece) for piece in about["pieces"]], read)


def put(path: Path, data: bytes) -> None:
  path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
  new = path.with_name(f".{path.name}.{threading.get_ident()}")
  new.write_bytes(data)
  os.replace(new, path)


def as_sent(stream: dict) -> dict:
  """A stream for somebody who only has the link: without the drive's own times."""
  strip = re.compile(r"\?.*")
  return {"view": "cut", "quality": "cut", "seconds": stream["seconds"], "minutes": [[0, 0, 0, stream["seconds"], "cut"]], "missing": [], "qualities": [],
          "headers": [{**{k: h[k] for k in ("codec", "width", "height")}, "url": "init.mp4"} for h in stream["headers"]],
          "pieces": [[p[0], p[1], strip.sub("", str(p[2])), 0, p[4]] for p in stream["pieces"]], "sound": stream["sound"], "bitrate": stream["bitrate"],
          "fps": stream.get("fps", FPS)}


def unnamed(e: Refused) -> Refused:
  """An error in words that say nothing about whose computer it is or where a file was."""
  if isinstance(e, Away):
    return Refused(424, BUSY if e.why in SLOW else AWAY, state="busy" if e.why in SLOW else "away")
  if e.status == 409:
    return Refused(409, MAKING, state="making", **{k: v for k, v in e.extra.items() if k in ("preparing", "of")})
  return Refused(404, GONE) if e.status == 404 else Refused(500, "This video can't be played at the moment. Try again in a minute.", state="broken")
