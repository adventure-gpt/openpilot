#!/usr/bin/env python3
"""The speech recognizer of the voice commands, downloaded when asked for and never part of the fork (WhiskersPilot).

Two public files, pinned by their hashes: the library of Vosk (Apache 2.0, the wheel on pypi.org, used without installing it) and its small
US English model (Apache 2.0, from alphacephei.com). Nothing is sent along. Settings, Whiskers, Navigation has the button; over SSH:

  python -m openpilot.whiskers.voice_model          download
  python -m openpilot.whiskers.voice_model --remove
"""
from __future__ import annotations

import argparse
import hashlib
import os
import platform
import shutil
import threading
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import requests

from openpilot.common.hardware import PC
from openpilot.common.hardware.hw import Paths
from openpilot.common.swaglog import cloudlog

TIMEOUT = 30


@dataclass(frozen=True)
class Download:
  url: str
  sha256: str
  size: int  # bytes


MODEL_NAME = "vosk-model-small-en-us-0.15"
MODEL = Download(f"https://alphacephei.com/vosk/models/{MODEL_NAME}.zip", "30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498", 41205931)
_WHEELS = "https://files.pythonhosted.org/packages/"
LIBRARIES = {
  ("Linux", "aarch64"): Download(_WHEELS + "a4/23/3130a69fa0bf4f5566a52e415c18cd854bf561547bb6505666a6eb1bb625/vosk-0.3.45-py3-none-manylinux2014_aarch64.whl",
                                 "54efb47dd890e544e9e20f0316413acec7f8680d04ec095c6140ab4e70262704", 2368543),
  ("Linux", "x86_64"): Download(_WHEELS + "fc/ca/83398cfcd557360a3d7b2d732aee1c5f6999f68618d1645f38d53e14c9ff/" +
                                "vosk-0.3.45-py3-none-manylinux_2_12_x86_64.manylinux2010_x86_64.whl",
                                "25e025093c4399d7278f543568ed8cc5460ac3a4bf48c23673ace1e25d26619f", 7173758),
  ("Windows", "AMD64"): Download(_WHEELS + "c0/4c/deb0861f7da9696f8a255f1731bb73e9412cca29c4b3888a3fcb2a930a59/vosk-0.3.45-py3-none-win_amd64.whl",
                                 "6994ddc68556c7e5730c3b6f6bad13320e3519b13ce3ed2aa25a86724e7c10ac", 13997596),
}
LIBRARY_NAMES = {"Linux": "libvosk.so", "Windows": "libvosk.dll"}


def folder() -> Path:
  if override := os.environ.get("WHISKERS_VOICE_DIR"):
    return Path(override)
  # outside /data/openpilot, so that an update keeps it
  return Path(Paths.comma_home()) / "whiskers_voice" if PC else Path("/data/whiskers/voice_model")


def library() -> Download | None:
  return LIBRARIES.get((platform.system(), platform.machine()))


def model_path() -> Path:
  return folder() / "ready" / MODEL_NAME


def library_path() -> Path:
  return folder() / "ready" / "vosk" / LIBRARY_NAMES.get(platform.system(), "libvosk.so")


def _marker() -> str:
  lib = library()
  return f"{MODEL.sha256} {lib.sha256 if lib else ''}"


def installed() -> bool:
  try:
    return (folder() / "ready" / "complete").read_text() == _marker() and library_path().is_file() and model_path().is_dir()
  except OSError:
    return False


def remove() -> None:
  shutil.rmtree(folder(), ignore_errors=True)


def _fetch(item: Download, target: Path, progress: Callable[[int], None]) -> None:
  digest = hashlib.sha256()
  size = 0
  with requests.get(item.url, stream=True, timeout=TIMEOUT, headers={"User-Agent": "WhiskersPilot"}) as response:
    response.raise_for_status()
    with open(target, "wb") as f:
      for chunk in response.iter_content(1 << 16):
        size += len(chunk)
        if size > item.size:
          raise ValueError(f"{target.name} is larger than it should be")
        digest.update(chunk)
        f.write(chunk)
        progress(len(chunk))
  if digest.hexdigest() != item.sha256:
    raise ValueError(f"{target.name} is not the file it should be")


def _extract(archive: Path, target: Path, wanted: Callable[[str], bool]) -> None:
  with zipfile.ZipFile(archive) as z:
    for name in z.namelist():
      parts = Path(name).parts
      if wanted(name) and not name.endswith("/") and ".." not in parts and not Path(name).is_absolute():
        z.extract(name, target)


def download(progress: Callable[[float], None] = lambda fraction: None) -> None:
  """Raises if the device can't run it, the download fails, or a file isn't the pinned one. A half download is never used."""
  lib = library()
  if lib is None:
    raise RuntimeError("there is no recognizer for this computer")
  work = folder() / "new"
  shutil.rmtree(folder(), ignore_errors=True)
  work.mkdir(parents=True)
  done = 0

  def count(n: int) -> None:
    nonlocal done
    done += n
    progress(done / (lib.size + MODEL.size))

  try:
    _fetch(lib, work / "library.zip", count)
    _fetch(MODEL, work / "model.zip", count)
    _extract(work / "library.zip", work, lambda name: name.startswith("vosk/") and name.endswith((".so", ".dll")))
    _extract(work / "model.zip", work, lambda name: name.startswith(MODEL_NAME + "/"))
    (work / "library.zip").unlink()
    (work / "model.zip").unlink()
    (work / "complete").write_text(_marker())
    work.rename(folder() / "ready")
  except BaseException:
    shutil.rmtree(folder(), ignore_errors=True)
    raise


class Downloader:
  """The download in the background, for the settings screen."""

  def __init__(self):
    self.thread: threading.Thread | None = None
    self.fraction = 0.0
    self.failed = False

  @property
  def running(self) -> bool:
    return self.thread is not None and self.thread.is_alive()

  def start(self) -> None:
    if self.running:
      return
    self.fraction, self.failed = 0.0, False
    self.thread = threading.Thread(target=self._run, daemon=True)
    self.thread.start()

  def _run(self) -> None:
    try:
      download(lambda fraction: setattr(self, "fraction", fraction))
    except Exception:
      cloudlog.exception("voice model download failed")
      self.failed = True


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--remove", action="store_true")
  if parser.parse_args().remove:
    remove()
  elif not installed():
    download()
  print("installed" if installed() else "not installed", folder())


if __name__ == "__main__":
  main()
