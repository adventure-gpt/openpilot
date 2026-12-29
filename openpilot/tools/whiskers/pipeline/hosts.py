"""The three places where drives and spare processors are: WhiskersCloud's server, the 3X, and this computer.

Python's standard library and ssh, so it runs on Windows as it is. Addresses and keys come from the files that device.py and cloud_deploy.py already use,
in ~/.config/whiskerspilot, and never go into the repository or into a report.
"""

from __future__ import annotations

import io
import json
import os
import shlex
import subprocess
import sys
import tarfile
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
CONFIG = Path.home() / ".config" / "whiskerspilot"
LAB = Path(os.environ.get("WHISKERS_LAB", Path.home() / "whiskers-lab"))
HOME = LAB / "pipeline"  # everything this pipeline writes on this computer, outside the repository
NO_WINDOW: int = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SCHEMA = {
  "include/c++.capnp": "openpilot/cereal",
  "log.capnp": "openpilot/cereal",
  "custom.capnp": "openpilot/cereal",
  "deprecated.capnp": "openpilot/cereal",
  "car.capnp": "opendbc_repo/opendbc/car",
}


class Unreachable(Exception):
  pass


@dataclass
class Host:
  name: str
  ssh: list[str]  # up to and including user@address
  folder: str  # where the pipeline keeps its own files there
  drives: str  # where the recorded minutes are
  python: str  # that has numpy, pycapnp and zstandard
  reader: str = ""  # goes before a command that has to read the drives

  def run(self, script: str, stdin: bytes = b"", timeout: float = 60, check: bool = True) -> str:
    return self.raw(script, stdin, timeout, check).decode(errors="replace")

  def raw(self, script: str, stdin: bytes = b"", timeout: float = 60, check: bool = True) -> bytes:
    try:
      p = subprocess.run([*self.ssh, script], input=stdin, capture_output=True, timeout=timeout, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired as e:
      raise Unreachable(f"{self.name}: no answer after {timeout:.0f} s") from e
    err = p.stderr.decode(errors="replace").strip()
    if p.returncode == 255:
      raise Unreachable(f"{self.name}: {err or 'no connection'}")
    if check and p.returncode:
      raise RuntimeError(f"{self.name}: {err[-600:] or p.stdout.decode(errors='replace')[-600:]}")
    return p.stdout

  def put(self, files: dict[str, bytes], folder: str | None = None) -> None:
    """Small files, all at once."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
      for name, data in files.items():
        info = tarfile.TarInfo(name)
        info.size, info.mode = len(data), 0o755 if name.endswith(".sh") else 0o644
        tar.addfile(info, io.BytesIO(data))
    where = shlex.quote(folder or self.folder)
    self.run(f"mkdir -p {where} && tar xf - -C {where}", buffer.getvalue())


SSH = ["ssh", "-oBatchMode=yes", "-oConnectTimeout=8", "-oServerAliveInterval=5", "-oServerAliveCountMax=6", "-oLogLevel=ERROR"]


def oracle() -> Host | None:
  """WhiskersCloud's server. None if this computer doesn't know it."""
  try:
    known = json.loads((CONFIG / "cloud.json").read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return None
  home = f"/home/{known['ssh'].split('@')[0]}/whiskers-pipeline"
  return Host(
    "oracle",
    [*SSH, "-i", str(Path(known["key"]).expanduser()), known["ssh"]],
    home,
    "/var/lib/whiskers-cloud/drives",
    f"{home}/venv/bin/python",
    "sudo -n -u whiskerscloud ",
  )


def threex() -> Host | None:
  try:
    address = (CONFIG / "3x").read_text(encoding="utf-8").split()[0]
  except (OSError, IndexError):
    return None
  return Host(
    "3x",
    [
      *SSH,
      "-i",
      str(Path.home() / ".ssh/whiskerspilot_3x"),
      "-oIdentitiesOnly=yes",
      "-oHostKeyAlias=whiskerspilot-3x",
      "-oUserKnownHostsFile=~/.config/whiskerspilot/known_hosts",
      f"comma@{address}",
    ],
    "/data/whiskers_pipeline",
    "/data/media/0/realdata",
    "/usr/local/venv/bin/python",
  )


def bundle() -> dict[str, bytes]:
  """What a computer without this repository needs to turn logs into signals."""
  files = {"signals.py": (HERE / "signals.py").read_bytes().replace(b"\r\n", b"\n")}
  for name, folder in SCHEMA.items():
    files[f"schema/{name}"] = (REPO / folder / name).read_bytes().replace(b"\r\n", b"\n")
  return files


# *** Python with the packages that reading logs takes, on a computer that has only uv ***

PACKAGES = ("numpy", "pycapnp==2.1.0", "zstandard")


def with_packages(script: Path, *args: str) -> list[str]:
  """The command that runs a script of this folder. In openpilot's own environment they are there already."""
  try:
    import capnp  # noqa: F401
    import numpy  # noqa: F401
    import zstandard  # noqa: F401

    return [sys.executable, str(script), *args]
  except ImportError:
    return ["uv", "run", "--no-project", "--python", "3.12", *(x for name in PACKAGES for x in ("--with", name)), "python", str(script), *args]
