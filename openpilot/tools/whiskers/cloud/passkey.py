"""Checking passkeys (WebAuthn level 2), for one site and one person. docs/whiskerspilot/CLOUD.md

Only what this server needs: attestation isn't asked for and isn't looked at, every answer has to come from this site and from someone the phone or
computer recognized (fingerprint, face or PIN). The signatures are checked by the system's own python3-cryptography; without it there are no passkeys.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import struct

try:
  from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
  from cryptography.hazmat.backends import default_backend
  from cryptography.hazmat.primitives import hashes
  from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa
  AVAILABLE = True
except ImportError:
  AVAILABLE = False

ES256, EDDSA, RS256 = -7, -8, -257
ALGORITHMS = (ES256, EDDSA, RS256)
PRESENT, VERIFIED, ATTESTED = 0x01, 0x04, 0x40


class Bad(Exception):
  """Not a valid passkey answer. The message is for the log, never for whoever sent it."""


def b64(data: bytes) -> str:
  return base64.urlsafe_b64encode(data).decode().rstrip("=")


def unb64(text) -> bytes:
  if not isinstance(text, str) or len(text) > 20000:
    raise Bad("not base64url")
  try:
    return base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)
  except (binascii.Error, ValueError) as e:
    raise Bad("not base64url") from e


def cbor(data: bytes, at: int = 0, depth: int = 0):
  """One value and where it ends. Only the definite-length kinds that authenticators send."""
  if depth > 6 or at >= len(data):
    raise Bad("broken CBOR")
  kind, info = data[at] >> 5, data[at] & 31
  at += 1
  if info < 24:
    n = info
  elif info <= 27:
    size = 1 << (info - 24)
    if at + size > len(data):
      raise Bad("broken CBOR")
    n = int.from_bytes(data[at:at + size], "big")
    at += size
  else:
    raise Bad("unsupported CBOR")
  if kind == 0:
    return n, at
  if kind == 1:
    return -1 - n, at
  if kind in (2, 3):
    if at + n > len(data):
      raise Bad("broken CBOR")
    raw = data[at:at + n]
    try:
      return (raw if kind == 2 else raw.decode()), at + n
    except UnicodeDecodeError as e:
      raise Bad("broken CBOR") from e
  if kind in (4, 5):
    if n > len(data):
      raise Bad("broken CBOR")
    items: list = []
    for _ in range(n * (kind - 3)):
      value, at = cbor(data, at, depth + 1)
      items.append(value)
    if kind == 4:
      return items, at
    if any(not isinstance(key, (int, str, bytes)) for key in items[::2]) or len(set(items[::2])) != n:
      raise Bad("broken CBOR")
    return dict(zip(items[::2], items[1::2])), at  # noqa: B905, Python 3.8
  if kind == 7 and info in (20, 21, 22):
    return {20: False, 21: True, 22: None}[info], at
  raise Bad("unsupported CBOR")


def public_key(cose: dict):
  """The key object, or Bad if it isn't a sound key of a kind that was offered."""
  if not AVAILABLE:
    raise Bad("no python3-cryptography")
  kind, algorithm = cose.get(1), cose.get(3)
  try:
    if (kind, algorithm, cose.get(-1)) == (2, ES256, 1) and len(cose[-2]) == len(cose[-3]) == 32:
      x, y = int.from_bytes(cose[-2], "big"), int.from_bytes(cose[-3], "big")
      return ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key(default_backend())  # refuses a point that isn't on the curve
    if (kind, algorithm, cose.get(-1)) == (1, EDDSA, 6) and len(cose[-2]) == 32:
      return ed25519.Ed25519PublicKey.from_public_bytes(cose[-2])
    if (kind, algorithm) == (3, RS256) and 256 <= len(cose[-1]) <= 1024:
      return rsa.RSAPublicNumbers(int.from_bytes(cose[-2], "big"), int.from_bytes(cose[-1], "big")).public_key(default_backend())
  except (KeyError, TypeError, ValueError, UnsupportedAlgorithm) as e:
    raise Bad("unusable key") from e
  raise Bad("a kind of key that wasn't offered")


def signed_by(cose: dict, signature: bytes, data: bytes) -> None:
  key = public_key(cose)
  try:
    if cose[3] == ES256:
      key.verify(signature, data, ec.ECDSA(hashes.SHA256()))
    elif cose[3] == EDDSA:
      key.verify(signature, data)
    else:
      key.verify(signature, data, padding.PKCS1v15(), hashes.SHA256())
  except InvalidSignature as e:
    raise Bad("wrong signature") from e


def client_data(raw: bytes, kind: str, origin: str) -> bytes:
  """The challenge that was answered, once it is certain that the browser was on this site."""
  try:
    data = json.loads(raw.decode())
    asked, where, across, challenge = data["type"], data["origin"], data.get("crossOrigin", False), data["challenge"]
  except (ValueError, KeyError, AttributeError, TypeError) as e:
    raise Bad("broken client data") from e
  if asked != kind:
    raise Bad("an answer to something else")
  if where != origin or across is not False:
    raise Bad("from another site")
  return unb64(challenge)


def authenticator_data(raw: bytes, host: str) -> tuple:
  """(flags, count, the rest)"""
  if len(raw) < 37:
    raise Bad("broken authenticator data")
  if not hmac.compare_digest(raw[:32], hashlib.sha256(host.encode()).digest()):
    raise Bad("for another site")
  flags, count = struct.unpack(">BI", raw[32:37])
  if not flags & PRESENT or not flags & VERIFIED:
    raise Bad("nobody was recognized")
  return flags, count, raw[37:]


def register(client: bytes, attestation: bytes, host: str) -> dict:
  """The new passkey. client_data() has to have been checked."""
  value, end = cbor(attestation)
  if end != len(attestation) or not isinstance(value, dict) or not isinstance(value.get("authData"), bytes):
    raise Bad("broken attestation")
  flags, count, rest = authenticator_data(value["authData"], host)
  if not flags & ATTESTED or len(rest) < 18:
    raise Bad("no key in it")
  length = int.from_bytes(rest[16:18], "big")
  credential = rest[18:18 + length]
  if not 1 <= length <= 1023 or len(credential) != length:
    raise Bad("broken passkey id")
  cose, end = cbor(rest, 18 + length)
  if not isinstance(cose, dict):
    raise Bad("broken key")
  public_key(cose)
  return {"id": b64(credential), "key": b64(rest[18 + length:end]), "count": count}


def authenticate(passkey: dict, client: bytes, authenticator: bytes, signature: bytes, host: str) -> int:
  """The passkey's new count. client_data() has to have been checked."""
  _, count, _ = authenticator_data(authenticator, host)
  signed_by(cbor(unb64(passkey["key"]))[0], signature, authenticator + hashlib.sha256(client).digest())
  if (count or passkey["count"]) and count <= passkey["count"]:
    raise Bad("its count went back: a copy of the passkey?")
  return count
