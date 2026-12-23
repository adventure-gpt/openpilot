#!/usr/bin/env python3
"""Watch this device's own network traffic and list every server it contacts. Fails if one of them is comma's.

  sudo python3 openpilot/tools/whiskers/comma_check.py --minutes 10

It reads the names from the outgoing DNS lookups and TLS handshakes of every process, WhiskersPilot's or not, and changes nothing. Uses only
Python's standard library, so it also works with stock openpilot, where it does find comma's servers.
"""
import argparse
import socket
import struct
import sys
import time

ETH_P_ALL = 3
IPV4, IPV6, TCP, UDP = 0x0800, 0x86DD, 6, 17


def is_comma(name: str) -> bool:
  return "comma" in name  # comma.ai, commadotai.com, comma's commadist/commadata... stores on Azure; github.com/commaai is a path, not a name


def dns_name(message: bytes) -> str | None:
  """The name a DNS query asks for."""
  if len(message) < 17 or message[2] & 0x80 or struct.unpack("!H", message[4:6])[0] != 1:  # an answer, or not a query
    return None
  labels, at = [], 12
  while at < len(message) and 0 < message[at] < 64:
    labels.append(message[at + 1:at + 1 + message[at]])
    at += 1 + message[at]
  return b".".join(labels).decode(errors="replace").lower() or None


def tls_name(payload: bytes) -> str | None:
  """The server name in the first packet of a TLS connection."""
  if len(payload) < 44 or payload[0] != 0x16 or payload[5] != 1:
    return None
  try:
    at = 43  # record header 5, handshake header 4, version 2, random 32
    at += 1 + payload[at]  # session ID
    at += 2 + struct.unpack_from("!H", payload, at)[0]  # cipher suites
    at += 1 + payload[at]  # compression methods
    end = at + 2 + struct.unpack_from("!H", payload, at)[0]
    at += 2
    while at + 4 <= end:
      kind, length = struct.unpack_from("!HH", payload, at)
      if kind == 0:
        size = struct.unpack_from("!H", payload, at + 7)[0]
        return payload[at + 9:at + 9 + size].decode(errors="replace").lower() or None
      at += 4 + length
  except (struct.error, IndexError):  # the rest is in the next packet
    pass
  return None


def server_name(protocol: int, packet: bytes) -> str | None:
  """The server that an outgoing IP packet looks up or connects to."""
  try:
    if protocol == IPV4:
      transport, segment = packet[9], packet[4 * (packet[0] & 15):]
    elif protocol == IPV6:
      transport, segment = packet[6], packet[40:]
    else:
      return None
    port = struct.unpack_from("!H", segment, 2)[0]
    if transport == UDP and port == 53:
      return dns_name(segment[8:])
    if transport == TCP:
      payload = segment[4 * (segment[12] >> 4):]
      return dns_name(payload[2:]) if port == 53 else tls_name(payload)
  except (struct.error, IndexError):
    pass
  return None


class Watch:
  def __init__(self):
    self._socket = socket.socket(socket.AF_PACKET, socket.SOCK_DGRAM, socket.htons(ETH_P_ALL))  # DGRAM: IP packets on any interface
    self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 23)
    self._socket.settimeout(0.5)
    self.names: dict[str, int] = {}
    self.packets = 0

  def step(self) -> str | None:
    """Handle one packet. Returns a name that wasn't seen before."""
    try:
      packet, (_, protocol, kind, *_) = self._socket.recvfrom(65535)
    except TimeoutError:
      return None
    if kind != socket.PACKET_OUTGOING:
      return None
    self.packets += 1
    name = server_name(protocol, packet)
    if name is None:
      return None
    self.names[name] = self.names.get(name, 0) + 1
    return name if self.names[name] == 1 else None


def main() -> int:
  parser = argparse.ArgumentParser(description="List the servers this device contacts, and fail if any is comma's.")
  parser.add_argument("--minutes", type=float, default=10)
  minutes = parser.parse_args().minutes
  try:
    watch = Watch()
  except PermissionError:
    print("needs root: run it with sudo")
    return 2

  print(f"watching for {minutes:g} minutes, ctrl-c to stop earlier", flush=True)
  end = time.monotonic() + minutes * 60
  try:
    while time.monotonic() < end:
      name = watch.step()
      if name is not None:
        print(f"{time.strftime('%H:%M:%S')}  {name}{'   <-- comma' if is_comma(name) else ''}", flush=True)
  except KeyboardInterrupt:
    pass

  found = sorted(name for name in watch.names if is_comma(name))
  print(f"{watch.packets} packets sent, {len(watch.names)} servers named")
  if not watch.packets:
    print("nothing was sent at all: is the device online?")
    return 2
  print(f"CONTACTED COMMA: {', '.join(found)}" if found else "no contact with comma's servers")
  return 1 if found else 0


if __name__ == "__main__":
  sys.exit(main())
