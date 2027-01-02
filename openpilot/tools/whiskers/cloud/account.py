#!/usr/bin/env python3
"""The one person who can sign in to WhiskersCloud from the internet: password, passkeys, sessions. docs/whiskerspilot/CLOUD.md

  account.json    name, scrypt hash of the password, public keys of the passkeys
  sessions.json   who is signed in: only hashes, so that the file is of no use to whoever reads it

cloud_deploy.py runs this file on the server to set the password; it never goes through a command line, where others could read it.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import sys
import threading
import time
from pathlib import Path

try:
  from openpilot.tools.whiskers.cloud import passkey
  from openpilot.tools.whiskers.cloud.store import Refused, now, read_json, write_json
except ImportError:  # on the server, where this folder is all there is
  import passkey  # ty: ignore[import-not-found]
  from store import Refused, now, read_json, write_json  # ty: ignore[import-not-found]

try:
  import fcntl
except ImportError:  # Windows, where only tests run it
  fcntl = None  # type: ignore[assignment]

SCRYPT = {"n": 1 << 15, "r": 8, "p": 3}  # 32 MB and a noticeable fraction of a second for each guess
PASSWORD_LENGTH = (12, 256)
SESSION_LIFE, SESSION_IDLE = 30 * 86400, 7 * 86400
SESSIONS_KEPT = 20
FRESH = 600  # seconds after signing in during which passkeys can be changed
CHALLENGE_LIFE = 300
PASSKEYS_KEPT = 20


def scrypt(password: str, salt: bytes, how: dict) -> bytes:
  return hashlib.scrypt(password.encode(), salt=salt, n=how["n"], r=how["r"], p=how["p"], maxmem=256 * 1024 * 1024, dklen=32)


def hash_password(password: str) -> dict:
  salt = secrets.token_bytes(16)
  return {**SCRYPT, "salt": salt.hex(), "hash": scrypt(password, salt, SCRYPT).hex()}


def digest(token: str) -> str:
  return hashlib.sha256(token.encode()).hexdigest()


class Limiter:
  """Wrong passwords: a few from one place, and a fair number from everywhere, then it waits. Passkeys can't be guessed and go on working."""
  PER_CLIENT, EVERYWHERE = 5, 50
  WAIT, LONGEST, WINDOW = 60, 3600, 3600

  def __init__(self, clock=time.monotonic):
    self.clock, self.lock = clock, threading.Lock()
    self.clients: dict = {}  # place -> [failures, last, locked until]
    self.all: list = []

  @staticmethod
  def place(address: str) -> str:
    try:
      ip = ipaddress.ip_address(address)
    except ValueError:
      return "?"
    return str(ip) if ip.version == 4 else str(ipaddress.ip_network(f"{ip}/64", strict=False))  # one home has a whole /64

  def attempt(self, address: str) -> None:
    """Counts as wrong until success() says otherwise, so that many at once don't slip through."""
    with self.lock:
      t = self.clock()
      self.all = [a for a in self.all if t - a < self.WINDOW]
      self.clients = {k: v for k, v in self.clients.items() if t - v[1] < 24 * 3600 or v[2] > t}
      entry = self.clients.setdefault(self.place(address), [0, t, 0.0])
      wait = entry[2] - t
      if len(self.all) >= self.EVERYWHERE:
        wait = max(wait, self.WINDOW - (t - self.all[0]))
      if wait > 0:
        raise Refused(429, "Too many tries. Wait a little, or use a passkey.", wait=int(wait) + 1)
      entry[0] += 1
      entry[1] = t
      self.all.append(t)
      if entry[0] >= self.PER_CLIENT:
        entry[2] = t + min(self.LONGEST, self.WAIT * 2 ** min(10, entry[0] - self.PER_CLIENT))

  def success(self, address: str) -> None:
    with self.lock:
      self.clients.pop(self.place(address), None)
      if self.all:
        self.all.pop()


def without_port(host: str) -> str:
  """A passkey belongs to a name. The site's address may also have a port, for the agents page (pipeline/ops/public.py)."""
  return host.partition(":")[0]


class Account:
  site = "WhiskersCloud"  # what a phone calls the passkey

  def __init__(self, root: Path):
    self.path, self.sessions_path, self.lock_path = (Path(root) / name for name in ("account.json", "sessions.json", "account.lock"))
    self.readonly_path = Path(root) / "readonly.json"
    self.lock = threading.RLock()
    self.hashing = threading.Lock()  # one at a time: each takes 32 MB
    self.secret = secrets.token_bytes(32)  # for challenges, which don't outlive the process
    self.used: dict = {}  # challenges that were answered -> when they run out
    self.nobody = {**SCRYPT, "salt": "00" * 16, "hash": "00" * 32}

  @contextlib.contextmanager
  def changing(self):
    """Also keeps out another process: the server and the command line both write."""
    with self.lock, open(self.lock_path, "a") as f:
      if fcntl is not None:
        fcntl.flock(f, fcntl.LOCK_EX)
      yield

  def load(self) -> dict:
    return read_json(self.path, {})

  # *** password ***

  def set_password(self, password: str, name: str | None = None) -> None:
    """Signs everyone out."""
    if not PASSWORD_LENGTH[0] <= len(password) <= PASSWORD_LENGTH[1]:
      raise Refused(400, f"The password needs {PASSWORD_LENGTH[0]} to {PASSWORD_LENGTH[1]} characters.")
    hashed = hash_password(password)
    with self.changing():
      account = self.load()
      name = name or account.get("name")
      if not name:
        raise Refused(400, "a name is needed")
      write_json(self.path, {"handle": secrets.token_hex(32), "passkeys": [], **account, "name": name, "password": hashed})
      self._save_sessions({})

  def right(self, name: str, password: str) -> bool:
    account = self.load()
    how = account.get("password") or self.nobody
    with self.hashing:  # also for a wrong name, which would otherwise be answered sooner
      same = hmac.compare_digest(scrypt(password[:PASSWORD_LENGTH[1]], bytes.fromhex(str(how["salt"])), how), bytes.fromhex(str(how["hash"])))
    known = hmac.compare_digest(digest(name.strip().lower()), digest(account.get("name", "").lower()))
    return same and known and "password" in account

  # *** sessions ***

  def _sessions(self) -> dict:
    t = now()
    return {k: s for k, s in read_json(self.sessions_path, {}).items() if t - s["made"] < SESSION_LIFE and t - s["seen"] < SESSION_IDLE}

  def _save_sessions(self, sessions: dict) -> None:
    write_json(self.sessions_path, dict(sorted(sessions.items(), key=lambda s: s[1]["seen"])[-SESSIONS_KEPT:]))

  def sign_in(self, how: str) -> str:
    token = secrets.token_urlsafe(32)
    with self.changing():
      t = now()
      self._save_sessions({**self._sessions(), digest(token): {"made": t, "seen": t, "how": how, "csrf": secrets.token_urlsafe(32)}})
    return token

  def session(self, token: str) -> dict | None:
    key = digest(token)
    session = self._sessions().get(key)
    if session is None:
      return None
    if now() - session["seen"] > 3600:
      with self.changing():
        sessions = self._sessions()
        if key not in sessions:  # signed out in the meantime
          return None
        sessions[key]["seen"] = now()
        self._save_sessions(sessions)
    return {**session, "key": key}

  def sign_out(self, key: str | None) -> None:
    """None: everywhere."""
    with self.changing():
      self._save_sessions({k: s for k, s in self._sessions().items() if key is not None and k != key})

  # *** a key that can only read ***

  def readonly(self) -> dict:
    """The read-only key, if one is turned on: {"key": ..., "made": ...}."""
    try:
      value = read_json(self.readonly_path, {})
    except (OSError, ValueError):
      return {}
    return value if isinstance(value, dict) and isinstance(value.get("key"), str) and value["key"] else {}

  def set_readonly(self, on: bool) -> dict:
    """Turn the read-only key on (a new one each time) or off."""
    with self.changing():
      if on:
        value = {"key": secrets.token_urlsafe(32), "made": now()}
        write_json(self.readonly_path, value)
      else:
        self.readonly_path.unlink(missing_ok=True)
        value = {}
    return value

  def check_readonly(self, key: str) -> bool:
    saved = self.readonly().get("key", "")
    return bool(saved) and hmac.compare_digest(saved, key)

  # *** passkeys ***

  def challenge(self, purpose: str) -> str:
    """Nothing is kept for one that isn't answered, so that asking for many does nothing."""
    start = secrets.token_bytes(16) + int(now()).to_bytes(8, "big")
    return passkey.b64(start + self._seal(start, purpose))

  def _seal(self, start: bytes, purpose: str) -> bytes:
    return hmac.new(self.secret, start + purpose.encode(), hashlib.sha256).digest()

  def _answered(self, challenge: bytes, purpose: str) -> None:
    start, seal = challenge[:24], challenge[24:]
    if len(start) != 24 or not hmac.compare_digest(seal, self._seal(start, purpose)):
      raise passkey.Bad("not a challenge from here")
    ends = int.from_bytes(start[16:], "big") + CHALLENGE_LIFE
    if now() > ends:
      raise passkey.Bad("too late")
    with self.lock:
      self.used = {c: end for c, end in self.used.items() if end >= now()}
      if challenge in self.used:
        raise passkey.Bad("answered before")
      self.used[challenge] = ends

  def creation_options(self, host: str, session: str) -> dict:
    account = self.load()
    return {"challenge": self.challenge("create" + session), "rp": {"id": without_port(host), "name": self.site},
            "user": {"id": passkey.b64(bytes.fromhex(account["handle"])), "name": account["name"], "displayName": account["name"]},
            "pubKeyCredParams": [{"type": "public-key", "alg": a} for a in passkey.ALGORITHMS], "timeout": CHALLENGE_LIFE * 1000,
            "excludeCredentials": [{"type": "public-key", "id": p["id"]} for p in account["passkeys"]], "attestation": "none",
            "authenticatorSelection": {"residentKey": "required", "requireResidentKey": True, "userVerification": "required"}}

  def request_options(self, host: str) -> dict:
    return {"challenge": self.challenge("get"), "rpId": without_port(host), "userVerification": "required",
            "timeout": CHALLENGE_LIFE * 1000, "allowCredentials": []}

  def add_passkey(self, answer: dict, title: str, host: str, session: str) -> None:
    client = passkey.unb64(answer.get("clientDataJSON"))
    challenge = passkey.client_data(client, "webauthn.create", f"https://{host}")
    new = passkey.register(client, passkey.unb64(answer.get("attestationObject")), without_port(host))
    self._answered(challenge, "create" + session)
    with self.changing():
      account = self.load()
      if any(p["id"] == new["id"] for p in account["passkeys"]):
        raise Refused(409, "This passkey is there already.")
      if len(account["passkeys"]) >= PASSKEYS_KEPT:
        raise Refused(409, "Remove a passkey first.")
      account["passkeys"].append({**new, "title": clean_title(title), "added": now(), "used": None})
      write_json(self.path, account)

  def check_passkey(self, answer: dict, host: str) -> None:
    account = self.load()
    known = next((p for p in account.get("passkeys", []) if p["id"] == answer.get("id")), None)
    if known is None:
      raise passkey.Bad("unknown passkey")
    if answer.get("userHandle") and passkey.unb64(answer["userHandle"]).hex() != account["handle"]:
      raise passkey.Bad("someone else's passkey")
    client = passkey.unb64(answer.get("clientDataJSON"))
    challenge = passkey.client_data(client, "webauthn.get", f"https://{host}")
    signed = passkey.unb64(answer.get("authenticatorData")), passkey.unb64(answer.get("signature"))
    with self.changing():
      account = self.load()
      current = next((p for p in account["passkeys"] if p["id"] == known["id"]), None)
      if current is None:
        raise passkey.Bad("unknown passkey")
      count = passkey.authenticate(current, client, *signed, without_port(host))
      self._answered(challenge, "get")
      current.update(count=count, used=now())
      write_json(self.path, account)

  def passkeys(self) -> list:
    return [{k: p[k] for k in ("id", "title", "added", "used")} for p in self.load().get("passkeys", [])]

  def change_passkey(self, which: str, title: str | None) -> None:
    """None removes it."""
    with self.changing():
      account = self.load()
      found = next((p for p in account["passkeys"] if p["id"] == which), None)
      if found is None:
        raise Refused(404, "no such passkey")
      if title is None:
        account["passkeys"].remove(found)
      else:
        found["title"] = clean_title(title)
      write_json(self.path, account)
      if title is None:  # a lost phone may still be signed in
        self._save_sessions({k: s for k, s in self._sessions().items() if s["how"] != f"passkey {which}"})

  def remove_passkeys(self) -> None:
    with self.changing():
      write_json(self.path, {**self.load(), "passkeys": []})
      self._save_sessions({})


def clean_title(title) -> str:
  return "".join(c for c in str(title) if c.isprintable()).strip()[:60] or "Passkey"


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("command", choices=("set", "show", "sign-out", "remove-passkeys"), help='set: takes {"name", "password"} as JSON from its input')
  parser.add_argument("--data", type=Path, default=Path("/var/lib/whiskers-cloud"))
  args = parser.parse_args()
  os.umask(0o077)
  account = Account(args.data)
  try:
    if args.command == "set":
      given = json.load(sys.stdin)
      account.set_password(given["password"], given.get("name"))
    elif args.command == "sign-out":
      account.sign_out(None)
    elif args.command == "remove-passkeys":
      account.remove_passkeys()
  except Refused as e:
    raise SystemExit(str(e)) from None
  saved = account.load()
  print(json.dumps({"name": saved.get("name"), "password": "password" in saved, "passkeys": [p["title"] for p in saved.get("passkeys", [])]}))


if __name__ == "__main__":
  main()
