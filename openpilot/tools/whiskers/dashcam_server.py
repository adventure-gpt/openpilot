"""The half of dashcam_sync.py that runs on the 3X. It is sent there over SSH for every sync, runs from memory at the lowest priority, and is gone
afterwards. It reads recordings, logs and drive records, and never writes or deletes one. It writes one setting, the time zone, a note of when the copy
was complete, and in memory a note that it is copying.

Each request is a line of JSON. Each answer is a line of JSON, and then as many bytes as that says. While the car is on there is only one answer.
"""
import hashlib
import json
import os
import re
import sys
import time

ROOT = os.environ.get("WHISKERS_ROOT", "")  # only the tests set it
RECORDINGS = ROOT + "/data/media/0/realdata"
RECORDS = ROOT + "/data/media/0/realdata_records"
PARAMS = ROOT + "/data/params"
COPYING = ROOT + "/dev/shm/whiskers_pc_copy"  # see openpilot/whiskers/shutdown_time.py
FILES = ("qcamera.ts", "fcamera.hevc", "ecamera.hevc", "qlog.zst")
RECORD = re.compile(r"[\w-]+--[\w-]+(\.json|\.note-\d+\.wav)")
SETTINGS = ROOT + "/data/whiskers_settings_backup.json"  # see openpilot/whiskers/cloud_settings.py
COPIED = ROOT + "/data/media/0/realdata_records/last_pc_copy"  # for the health page
FOLDER = re.compile(r"[\w-]+--[\w-]+--\d+")
STILL_WRITTEN = 120  # seconds since the last change: a lock older than that is left over from a power cut


def parked():
  try:
    with open(PARAMS + "/d/IsOffroad") as f:
      return f.read().strip() == "1"
  except OSError:  # WhiskersPilot isn't running, or not yet
    return False


def path_of(request):
  if not FOLDER.fullmatch(request["folder"]) or request["file"] not in FILES:
    raise ValueError("not a recording")
  return os.path.join(RECORDINGS, request["folder"], request["file"])


def recordings(name):
  """[folder, size, modification time] of every finished file with this name."""
  found = []
  for folder in os.listdir(RECORDINGS) if os.path.isdir(RECORDINGS) else ():
    if not FOLDER.fullmatch(folder):
      continue
    path = os.path.join(RECORDINGS, folder, name)
    try:
      stat = os.stat(path)
    except OSError:
      continue
    locked = os.path.exists(path + ".lock") or os.path.exists(os.path.join(RECORDINGS, folder, "rlog.lock"))
    age = abs(time.time() - stat.st_mtime)  # noqa: TID251
    if stat.st_size and not (locked and age < STILL_WRITTEN):
      found.append([folder, stat.st_size, stat.st_mtime_ns])
  return found


def set_time_zone(zone):
  if not re.fullmatch(r"[A-Za-z0-9_+-]+(/[A-Za-z0-9_+-]+)*", zone):
    raise ValueError("not a time zone")
  target, new = PARAMS + "/d/WhiskersTimeZone", PARAMS + "/.whiskers_time_zone"
  try:
    with open(target) as f:
      if f.read() == zone:
        return
  except OSError:
    pass
  with open(new, "w") as f:
    f.write(zone)
  os.replace(new, target)  # in one step, as every setting is written


def note_copying():
  """A copy is under way: the device doesn't shut down sooner than usual while it is."""
  try:
    with open(COPYING, "w") as f:
      f.write(str(time.monotonic()))
  except OSError:
    pass


def records(drive):
  """[name, size] of the record and the spoken notes of a drive."""
  found = []
  for name in sorted(os.listdir(RECORDS)) if os.path.isdir(RECORDS) else ():
    if RECORD.fullmatch(name) and name.startswith(drive + "."):
      try:
        found.append([name, os.stat(os.path.join(RECORDS, name)).st_size])
      except OSError:
        pass
  return found


def answer(request):
  note_copying()
  if not parked():
    return {"error": "driving"}, b""
  try:
    if request["do"] == "list":
      if FILES.count(request["file"]) != 1:
        raise ValueError("not a recording")
      return {}, json.dumps(recordings(request["file"])).encode()
    if request["do"] == "read":
      with open(path_of(request), "rb") as f:
        f.seek(request["offset"])
        return {}, f.read(request["length"])
    if request["do"] == "sha256":
      with open(path_of(request), "rb") as f:
        return {"sha256": hashlib.file_digest(f, "sha256").hexdigest()}, b""
    if request["do"] == "records":
      return {}, json.dumps(records(request["drive"])).encode()
    if request["do"] == "record":
      if not RECORD.fullmatch(request["name"]):
        raise ValueError("not a record")
      with open(os.path.join(RECORDS, request["name"]), "rb") as f:
        return {}, f.read()
    if request["do"] == "settings":
      if not os.path.isfile(SETTINGS):
        return {}, b""
      with open(SETTINGS, "rb") as f:
        return {}, f.read()
    if request["do"] == "copied":
      os.makedirs(os.path.dirname(COPIED), exist_ok=True)
      with open(COPIED, "w") as f:
        f.write(str(int(time.time())))  # noqa: TID251
      return {}, b""
    if request["do"] == "time zone":
      set_time_zone(request["zone"])
      return {}, b""
    raise ValueError("unknown request")
  except FileNotFoundError:  # the 3X needed the space
    return {"error": "gone"}, b""


def main():
  os.nice(19)
  for line in sys.stdin.buffer:
    head, body = answer(json.loads(line))
    sys.stdout.buffer.write(json.dumps({**head, "bytes": len(body)}).encode() + b"\n" + body)
    sys.stdout.buffer.flush()


if __name__ == "__main__":  # also through exec, as dashcam_sync.py starts it
  main()
