"""comma's servers: off, unless the operator turns them on (WhiskersPilot).

Everything that would contact comma asks policy.comma_servers_allowed() first. block_comma_hosts() is the backstop for what that misses, such
as a new request in an upstream sync: every Python process the manager starts refuses to look up comma's host names. Native processes don't
use the network.

Turned on, WhiskersPilot does what upstream does: it registers, stays connected, and uploads. The difference is what may be uploaded. That is
decided drive by drive in drive_records.py, and everything that was recorded before is marked as never to be uploaded.
"""
from __future__ import annotations

import os
import re
import signal
import socket
from pathlib import Path

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import drive_records
from openpilot.whiskers.policy import comma_servers_allowed, comma_servers_chosen, os_download_allowed

OS_HOST = "commadist.azureedge.net"  # AGNOS images, see agnos.json
COMMA_HOSTS = re.compile(r"(^|\.)(comma\.ai|commadotai\.com)$|^comma[^.]*\.(azureedge|blob\.core\.windows)\.net$")
ACTIVE = "WhiskersCommaServersActive"
ATHENA_MODULES = ("openpilot.system.athena.", "system.athena.", "selfdrive.athena.")  # also its names in older openpilot


def choose(params: Params, on: bool, without_dm: bool = False) -> None:
  """Change the setting. On works from the next start of WhiskersPilot, off at once. The consent to go without driver monitoring ends with it."""
  params.put_bool("WhiskersCommaWithoutDm", on and without_dm, block=True)
  params.put_bool("WhiskersCommaServers", on, block=True)


def apply_setting(params: Params) -> None:
  """Once, when manager starts and before anything else does."""
  from openpilot.whiskers.recordings import NeverUpload
  chosen = comma_servers_chosen(params)
  if chosen and not params.get_bool(ACTIVE) and not NeverUpload().step():
    cloudlog.error("not using comma's servers: couldn't mark the recordings from before as never to be uploaded")
    chosen = False
  params.put_bool(ACTIVE, chosen, block=True)


def follow_setting(params: Params) -> None:
  """While manager runs: nothing turns comma's servers on, and turning them off ends the connection that manager can't end by itself."""
  if params.get_bool(ACTIVE) and not comma_servers_chosen(params):
    cloudlog.warning("comma's servers were turned off")
    params.put_bool(ACTIVE, False, block=True)
    params.put_bool("IsLiveStreaming", False)
    if params.get("IsOffroad") is False and (drive := params.get("CurrentRoute")):
      drive_records.allow_comma(drive, False)  # it went on without
    stop_leftover_athenad(params)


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
