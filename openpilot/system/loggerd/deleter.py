#!/usr/bin/env python3
import os
import shutil
import threading
from openpilot.common.hardware.hw import Paths
from openpilot.common.swaglog import cloudlog
from openpilot.system.loggerd.config import get_available_bytes, get_available_percent
from openpilot.system.loggerd.uploader import clear_locks, listdir_by_creation
from openpilot.system.loggerd.xattr_cache import getxattr
from openpilot.common.params import Params
from openpilot.whiskers import retention
from openpilot.whiskers.recordings import NeverUpload

MIN_BYTES = 5 * 1024 * 1024 * 1024
MIN_PERCENT = 10

DELETE_LAST = ['boot', 'crash']

PRESERVE_ATTR_NAME = 'user.preserve'
PRESERVE_ATTR_VALUE = b'1'
PRESERVE_COUNT = 5


def has_preserve_xattr(d: str) -> bool:
  return getxattr(os.path.join(Paths.log_root(), d), PRESERVE_ATTR_NAME) == PRESERVE_ATTR_VALUE


def get_preserved_segments(dirs_by_creation: list[str]) -> set[str]:
  # skip deleting most recent N preserved segments (and their prior segment)
  preserved = set()
  for n, d in enumerate(filter(has_preserve_xattr, reversed(dirs_by_creation))):
    if n == PRESERVE_COUNT:
      break
    date_str, _, seg_str = d.rpartition("--")

    # ignore non-segment directories
    if not date_str:
      continue
    try:
      seg_num = int(seg_str)
    except ValueError:
      continue

    # preserve segment and two prior
    for _seg_num in range(max(0, seg_num - 2), seg_num + 1):
      preserved.add(f"{date_str}--{_seg_num}")

  return preserved


records = retention.Records()  # WhiskersPilot


def deleter_step() -> tuple[bool, str | None]:
  out_of_bytes = get_available_bytes(default=MIN_BYTES + 1) < MIN_BYTES
  out_of_percent = get_available_percent(default=MIN_PERCENT + 1) < MIN_PERCENT
  out_of_space = out_of_percent or out_of_bytes
  if not out_of_space:
    return False, None

  dirs = listdir_by_creation(Paths.log_root())
  preserved_dirs = get_preserved_segments(dirs)

  # WhiskersPilot: drives kept for research go last
  order = retention.Order(dirs, records)
  # what upstream holds on to (a bookmark) never goes before a hard moment that was kept by itself
  ranks = {d: max(order.rank(d), retention.AUTO) if d in preserved_dirs else order.rank(d) for d in dirs}

  # remove the earliest directory we can
  for delete_dir in sorted(dirs, key=lambda d: (d in DELETE_LAST, ranks[d], d in preserved_dirs)):
    delete_path = os.path.join(Paths.log_root(), delete_dir)

    if any(name.endswith(".lock") for name in os.listdir(delete_path)):
      continue

    try:
      if retention.make_room(delete_dir, ranks[delete_dir]):
        return True, delete_path
      cloudlog.info(f"deleting {delete_path}")
      shutil.rmtree(delete_path)
      return True, delete_path
    except OSError:
      cloudlog.exception(f"issue deleting {delete_path}")
  return True, None


def deleter_thread(exit_event: threading.Event):
  never_upload, params = NeverUpload(), Params()
  while not exit_event.is_set():
    never_upload.step()  # WhiskersPilot
    retention.clear_alert_if_released(params)
    out_of_space, _ = deleter_step()
    exit_event.wait(.1 if out_of_space else 30)


def main():
  if os.path.isdir(Paths.log_root()):
    clear_locks(Paths.log_root())  # WhiskersPilot: left by a power cut. The uploader, which never runs here, did it
  deleter_thread(threading.Event())


if __name__ == "__main__":
  main()
