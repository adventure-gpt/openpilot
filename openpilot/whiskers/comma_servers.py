"""The backstop behind policy.comma_servers_allowed() (WhiskersPilot).

Everything that would contact comma is already switched off where it starts. This is for what that misses, such as a new request in an
upstream sync: every Python process the manager starts refuses to look up comma's host names. Native processes don't use the network.
"""
from __future__ import annotations

import os
import re
import signal
import socket
from pathlib import Path

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers.policy import comma_servers_allowed, os_download_allowed

OS_HOST = "commadist.azureedge.net"  # AGNOS images, see agnos.json
COMMA_HOSTS = re.compile(r"(^|\.)(comma\.ai|commadotai\.com)$|^comma[^.]*\.(azureedge|blob\.core\.windows)\.net$")
ATHENA_MODULES = ("openpilot.system.athena.", "system.athena.", "selfdrive.athena.")  # also its names in older openpilot


def is_comma_host(host) -> bool:
  if isinstance(host, bytes):
    host = host.decode(errors="ignore")
  return isinstance(host, str) and COMMA_HOSTS.search(host.lower().rstrip(".")) is not None


def blocked(host) -> bool:
  return is_comma_host(host) and not comma_servers_allowed() and not (host == OS_HOST and os_download_allowed())


def block_comma_hosts() -> None:
  """Make this process, and the ones forked from it, unable to look up comma's servers."""
  lookup = socket.getaddrinfo
  if hasattr(lookup, "whiskers"):
    return

  def getaddrinfo(host, *args, **kwargs):
    if blocked(host):
      cloudlog.error(f"blocked a connection to {host}")
      raise socket.gaierror(socket.EAI_NONAME, f"WhiskersPilot doesn't connect to {host}")
    return lookup(host, *args, **kwargs)
  getaddrinfo.whiskers = True  # type: ignore[attr-defined]
  socket.getaddrinfo = getaddrinfo


def stop_leftover_athenad(params: Params) -> None:
  """Stop comma's connection if other software left it running: it is made to survive a restart of WhiskersPilot."""
  if comma_servers_allowed(params):
    return
  for process in Path("/proc").glob("[0-9]*"):
    try:
      arguments = (process / "cmdline").read_bytes().split(b"\0")
      if any(argument.decode(errors="ignore").startswith(ATHENA_MODULES) for argument in arguments):
        cloudlog.warning(f"stopping leftover {arguments[0]!r}")
        os.kill(int(process.name), signal.SIGKILL)
    except OSError:  # it ended, or isn't ours
      pass
  params.remove("AthenadPid")
