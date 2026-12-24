"""comma's servers: off, unless the operator turns them on (WhiskersPilot).

Everything that would contact comma asks policy.comma_allowed() for its use first. block_comma_hosts() is the backstop for what that misses, such
as a new request in an upstream sync: every Python process the manager starts refuses to look up comma's host names. Native processes don't
use the network.

The main setting alone connects to nothing. Each use has its own: with all of them, WhiskersPilot does what upstream does. The difference is what
may be uploaded. That is decided drive by drive in drive_records.py, and everything that was recorded before is marked as never to be uploaded.
"""
from __future__ import annotations

import os
import re
import signal
import socket
from collections.abc import Iterable
from pathlib import Path

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import drive_records
from openpilot.whiskers.policy import (COMMA_ACCOUNT, COMMA_DRIVES, COMMA_REMOTE, COMMA_USES, comma_allowed, comma_servers_allowed, comma_uses_active,
                                       comma_uses_allowed, comma_uses_chosen, os_download_allowed)

OS_HOST = "commadist.azureedge.net"  # AGNOS images, see agnos.json
COMMA_HOSTS = re.compile(r"(^|\.)(comma\.ai|commadotai\.com)$|^comma[^.]*\.(azureedge|blob\.core\.windows)\.net$")
ACTIVE = "WhiskersCommaActive"
ATHENA_MODULES = ("openpilot.system.athena.", "system.athena.", "selfdrive.athena.")  # also its names in older openpilot


def choose(params: Params, on: bool, uses: Iterable[str] = ()) -> None:
  """Change the main setting, and what for. On works from the next start of WhiskersPilot and only with driver monitoring, off at once. The uses
  end with it."""
  for use in uses if on else COMMA_USES:
    params.put_bool(use, on, block=True)
  params.put_bool("WhiskersCommaServers", on, block=True)


def connect(params: Params) -> None:
  """One touch for comma connect: comma's main uses on, driver monitoring on, WhiskersCloud off."""
  params.put_bool("WhiskersCloud", False, block=True)
  params.put_bool("WhiskersDriverMonitoring", True, block=True)
  choose(params, True, uses=(COMMA_DRIVES, COMMA_REMOTE, COMMA_ACCOUNT))


def disconnect(params: Params) -> None:
  """Back to the default: comma off, driver monitoring off, WhiskersCloud on."""
  choose(params, False)
  params.put_bool("WhiskersCloud", True, block=True)
  params.put_bool("WhiskersDriverMonitoring", False, block=True)


def needs_restart(params: Params) -> bool:
  return bool(comma_uses_chosen(params) - comma_uses_active(params))


def apply_setting(params: Params) -> None:
  """Once, when manager starts and before anything else does."""
  from openpilot.whiskers.recordings import NeverUpload
  chosen = comma_uses_chosen(params)
  if COMMA_DRIVES in chosen - comma_uses_active(params) and not NeverUpload().step():
    cloudlog.error("comma doesn't get drives: couldn't mark the recordings from before as never to be uploaded")
    chosen.remove(COMMA_DRIVES)
  params.put(ACTIVE, " ".join(sorted(chosen)), block=True)


def follow_setting(params: Params) -> None:
  """While manager runs: nothing turns a use of comma's servers on, and turning one off ends what manager can't end by itself."""
  allowed = comma_uses_allowed(params)
  if not (ended := comma_uses_active(params) - allowed):
    return
  cloudlog.warning(f"comma's servers aren't used any more for {sorted(ended)}")
  params.put(ACTIVE, " ".join(sorted(allowed)), block=True)
  if COMMA_DRIVES in ended and params.get("IsOffroad") is False and (drive := params.get("CurrentRoute")):
    drive_records.allow_comma(drive, False)  # it went on without
  if COMMA_REMOTE in ended:
    params.put_bool("IsLiveStreaming", False)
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
  if comma_allowed(COMMA_REMOTE, params):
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
