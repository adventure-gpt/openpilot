"""Runs replays where there is a built checkout and the recordings: WhiskersCloud's server, day and night, and where there is a graphics card.

Any version of the software can run there: only its files that differ from the built checkout are sent, and laid over it. Compiled code that a replay uses
is built there when a version changes it, in some 20 s. One with another driving model can't run, and says so. Recordings and the map that a place doesn't have
are sent as well. Never on the 3X. The places with a graphics card, a laptop and this computer's own Linux, have to be named in
~/.config/whiskerspilot/dream.json. On this computer nothing begins while the game runs, and everything ends within seconds when it starts.
"""

from __future__ import annotations

import ast
import base64
import ctypes
import functools
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from openpilot.tools.whiskers.pipeline import archive, gate, hosts
from openpilot.tools.whiskers.pipeline.dream import HOME

HERE = Path(__file__).resolve().parent
KEPT = HOME / "replays"
CONFIG = hosts.CONFIG / "dream.json"
SCRIPTS = ("host.sh", "replay.py", "float32.py")
# code that is compiled into what a replay uses. params_keys.h isn't among them: replay.py keeps new settings itself
COMPILED = (".c", ".cc", ".cpp", ".pyx", ".pxd", ".h", ".hpp", "SConscript", "SConstruct")
# not part of what a replay runs
LEAVE_OUT = ("docs/", ".github/", "openpilot/selfdrive/ui/", "openpilot/selfdrive/assets/", "openpilot/tools/whiskers/pipeline/", "panda/")
# compiled too, but nothing that a replay runs: how things are built, the 3X's own program for the sign camera's network (a replay runs the same network
# with onnxruntime), the recorder and the like, and tools
BUILT_ELSEWHERE = ("SConscript", "SConstruct", "openpilot/whiskers/signs_cpu.c")
PROGRAMS = ("openpilot/tools/", "openpilot/system/")
# of the screens only what every text asks for when it is loaded
ALWAYS = ("openpilot/selfdrive/ui/__init__.py", "openpilot/selfdrive/ui/translations/languages.json", "openpilot/selfdrive/ui/translations/app_en.po")
PACKED = 3  # another number when what is sent of a version changes
# what a replay loads of the compiled code
LIBRARIES = (
  "openpilot/common/libparams_c.so",
  "openpilot/selfdrive/controls/lib/longitudinal_mpc_lib/acados_ocp_solver_pyx.so",
  "msgq_repo/msgq/_ipc.cpython-312-x86_64-linux-gnu.so",
  "msgq_repo/msgq/visionipc/_visionipc.cpython-312-x86_64-linux-gnu.so",
)
SIGN_NETWORK = "openpilot/selfdrive/modeld/models/road_signs_"  # small files that need no building here
SUBMODULE = "opendbc_repo"
LEAST_HERE = 3000  # MB


@functools.cache
def _hashed(file: str, size: int, changed: int) -> str:
  with open(file, "rb") as f:
    return hashlib.file_digest(f, "sha256").hexdigest()


def map_name(file: str) -> str:
  """The folder that a map file is in at a place. Another map is another folder, and another replay."""
  about = Path(file).stat()
  return _hashed(file, about.st_size, about.st_mtime_ns)[:12]


@dataclass
class Place:
  name: str
  host: hosts.Host
  env: dict[str, str]
  workers: int
  threads: int
  lock: str = ""  # held while the checkout there is copied
  most_minutes: float = 240
  shares_with_game: bool = False  # it is this computer
  facts: dict = field(default_factory=dict)
  map: str = ""  # the file of the map that the car has, on this computer
  map_since: str = ""  # the first version that the car had it with

  def map_for(self, commit: str) -> str:
    """A version gets the map only if the car has it with that version. For an older one, what the drive recorded counts."""
    return f"/media/map/{map_name(self.map)}" if self.map and self.map_since and contains(commit, self.map_since) else ""

  @property
  def gpu(self) -> bool:
    return self.env["GPU"] == "1"


class Wsl(hosts.Host):
  """A Linux inside Windows on the other side: the script goes in as standard input, because no quoting survives two shells."""

  def raw(self, script: str, stdin: bytes = b"", timeout: float = 60, check: bool = True) -> bytes:
    script = f"it() {{\n{script}\n}}\n"
    script += f"base64 -d <<'END_OF_INPUT' | it\n{base64.encodebytes(stdin).decode()}END_OF_INPUT\n" if stdin else "it < /dev/null\n"
    try:
      p = subprocess.run(self.ssh, input=script.encode(), capture_output=True, timeout=timeout, creationflags=hosts.NO_WINDOW)
    except subprocess.TimeoutExpired as e:
      raise hosts.Unreachable(f"{self.name}: no answer after {timeout:.0f} s") from e
    err = p.stderr.replace(b"\0", b"").decode(errors="replace").strip()
    said = p.stdout.replace(b"\0", b"") if p.returncode else b""  # wsl.exe's own words are UTF-16, and not on stderr
    if p.returncode == 255 or b"Wsl/Service" in said:
      raise hosts.Unreachable(f"{self.name}: {err or said.decode(errors='replace').strip()[-200:] or 'no connection'}")
    if check and p.returncode:
      raise RuntimeError(f"{self.name}: {err[-600:] or p.stdout.decode(errors='replace')[-600:]}")
    return p.stdout


def server() -> Place | None:
  host = hosts.oracle()
  if host is None:
    return None
  home = host.folder.rsplit("/", 1)[0]
  root = f"{host.folder}/ci/rootfs"
  env = {"ROOTFS": root, "TREE": f"{root}/openpilot", "DATA": host.drives, "GPU": "0", "SUDO": "sudo", "CPUS": "190%", "MEMORY": "5G", "LEAST_MB": "5000"}
  return Place("server", hosts.Host("server", host.ssh, f"{home}/whiskers-dream", host.drives, "python3"), env, 2, 2, lock=f"{host.folder}/ci.lock")


def free_here() -> int:
  """MB of memory that Windows has left: its Linux takes from the same."""
  if sys.platform != "win32":
    return LEAST_HERE

  class Status(ctypes.Structure):
    _fields_ = [("size", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(n, ctypes.c_ulonglong) for n in ("all", "free", "a", "b", "c", "d", "e")]

  status = Status(ctypes.sizeof(Status))
  ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
  return status.free // 2**20


def with_card(name: str) -> Place | None:
  """A place with a graphics card, if dream.json has it: {"laptop": {"ssh": "NAME", "tree": "...", "data": "...", "site": "...", "libs": "..."}}. Without
  "ssh" it is this computer's own Linux. site: the packages of onnxruntime, with spaces between them."""
  try:
    known = json.loads(CONFIG.read_text(encoding="utf-8"))[name]
  except (OSError, ValueError, KeyError):
    return None
  if known.get("off"):
    return None
  linux = ["wsl.exe", "-d", known.get("wsl", "Ubuntu-24.04"), "-u", "root", "--exec", "bash"]
  env = {"ROOTFS": "", "TREE": known["tree"], "DATA": known["data"], "GPU": "1", "SUDO": "", "SITE_FROM": known.get("site", "")}
  env |= {"LIBS": known.get("libs", ""), "LEAST_MB": "4000", "LEAST_DISK_MB": "20000"}
  host = Wsl(name, [*hosts.SSH, known["ssh"], *linux] if "ssh" in known else linux, known.get("folder", "/root/dream"), known["data"], "python3")
  return Place(
    name, host, env, int(known.get("workers", 2)), 1, shares_with_game="ssh" not in known, map=known.get("map", ""), map_since=known.get("map_since", "")
  )


def places(only: str | None = None) -> list[Place]:
  return [p for p in (with_card("laptop"), with_card("desktop"), server()) if p is not None and only in (None, p.name)]


def ready(place: Place) -> dict:
  """Makes sure that the place is there, set up and up to date. Raises Unreachable if it isn't there or has no room for this now."""
  host = place.host
  if place.shares_with_game and gate.gaming():
    raise hosts.Unreachable(f"{place.name}: the game is running")
  if place.shares_with_game and free_here() < LEAST_HERE:
    raise hosts.Unreachable(f"{place.name}: only {free_here()} MB of this computer's memory free")
  files = {name: (HERE / name).read_bytes().replace(b"\r\n", b"\n") for name in SCRIPTS}
  files["host.env"] = "".join(f"{k}='{v}'\n" for k, v in place.env.items()).encode()
  host.put(files)
  status = json.loads(host.run(f"cd {host.folder} && chmod +x host.sh && ./host.sh status", timeout=40))
  if status["free_mb"] < int(place.env["LEAST_MB"]):
    raise hosts.Unreachable(f"{place.name}: only {status['free_mb']} MB of memory free, others are working there")
  if not status["base"] or (not place.gpu and not host.run(f"ls {host.folder}/models 2>/dev/null || true").strip()):
    command = f"cd {host.folder} && ./host.sh setup"
    if place.lock:
      command = f"exec 9>{place.lock}; flock -w 20 9 || exit 75; {command}"
    host.run(command, timeout=900)
    status = json.loads(host.run(f"cd {host.folder} && ./host.sh status", timeout=40))
  place.facts = status
  return status


def git(*arguments: str, cwd: Path = hosts.REPO) -> str:
  return gate.git(*arguments, cwd=cwd)


def commit_of(ref: str) -> str:
  """The full commit that a branch, tag or commit means, here or on origin. This computer's own copy of a branch is often an old one: origin's counts
  if it goes on from there."""
  found = []
  for name in (ref, f"origin/{ref}"):
    try:
      found.append(git("rev-parse", "--verify", "--quiet", f"{name}^{{commit}}").strip())
    except (RuntimeError, subprocess.CalledProcessError, SystemExit):
      continue
  if not found:
    raise ValueError(f"no version {ref} here. git fetch origin?")
  return found[-1] if contains(found[-1], found[0]) else found[0]


def contains(commit: str, older: str) -> bool:
  return subprocess.run(["git", "-C", str(hosts.REPO), "merge-base", "--is-ancestor", older, commit], capture_output=True, check=False).returncode == 0


def differs(base: str, commit: str) -> tuple[list[str], list[str]]:
  """(files to send, compiled files that changed) between the built checkout and a version."""
  send, compiled = [], []
  for line in git("diff", "--name-status", "--no-renames", base, commit).splitlines():
    status, _, name = line.partition("\t")
    if not name or status == "D" or name == SUBMODULE or name.startswith(LEAVE_OUT) or "/tests/" in name:
      continue
    if name.endswith(BUILT_ELSEWHERE) or (name.endswith(COMPILED) and name.startswith(PROGRAMS)):
      continue
    if name.endswith(COMPILED) and not name.endswith("params_keys.h"):
      compiled.append(name)
    elif name.endswith((".onnx", ".safetensors")) and not name.startswith(SIGN_NETWORK):
      compiled.append(name)
    else:
      send.append(name)
  return send, compiled


def have(folder: Path, commit: str) -> None:
  """A submodule's commit that a version points to. The nightly fetch brings only openpilot's own, so one that is missing is fetched by its name."""
  try:
    git("cat-file", "-e", f"{commit}^{{commit}}", cwd=folder)
  except subprocess.CalledProcessError:
    subprocess.run(["git", "fetch", "-q", "origin", commit], cwd=folder, capture_output=True, check=True, timeout=300, creationflags=hosts.NO_WINDOW)


def bundle(base: str, commit: str) -> tuple[bytes, list[str], list[str]]:
  """(a tar of the version's files, their names, what would have to be built)."""
  send, compiled = differs(base, commit)
  buffer = io.BytesIO()
  with tarfile.open(fileobj=buffer, mode="w") as out:

    def take(names: list[str], what: str, cwd: Path, prefix: str) -> None:
      for start in range(0, len(names), 200):
        packed = subprocess.run(
          ["git", "archive", "--format=tar", what, *names[start : start + 200]], cwd=cwd, capture_output=True, check=True, creationflags=hosts.NO_WINDOW
        ).stdout
        with tarfile.open(fileobj=io.BytesIO(packed)) as tar:
          for member in tar.getmembers():
            if member.isfile() and (data := tar.extractfile(member)) is not None:
              content = data.read()
              if content.startswith(b"version https://git-lfs"):
                continue
              info = tarfile.TarInfo(prefix + member.name)
              info.size, info.mode = len(content), 0o755
              out.addfile(info, io.BytesIO(content))

    take([*send, *ALWAYS], commit, hosts.REPO, "")
    was, now = (git("rev-parse", "--verify", "--quiet", f"{c}:{SUBMODULE}").strip() for c in (base, commit))
    if was != now:
      folder = hosts.REPO / SUBMODULE
      try:
        have(folder, was)
        have(folder, now)
        inner = [n for n in git("diff", "--name-only", "--no-renames", "--diff-filter=d", was, now, cwd=folder).splitlines() if n]
        compiled += [f"{SUBMODULE}/{n}" for n in inner if n.endswith(COMPILED) and "/safety/" not in n]
        inner = [n for n in inner if not n.endswith(COMPILED) and "/tests/" not in n]
        take(inner, now, folder, f"{SUBMODULE}/")
        send += [f"{SUBMODULE}/{n}" for n in inner]
      except (RuntimeError, subprocess.SubprocessError, OSError, SystemExit):
        compiled.append(f"{SUBMODULE} (its version {now[:9]} isn't here)")
  return buffer.getvalue(), send, compiled


def sources(base: str, commit: str) -> bytes:
  """All compiled code that a version changes, also what no replay uses: how things are built names it."""
  changed = git("diff", "--name-only", "--no-renames", "--diff-filter=d", base, commit).splitlines()
  names = [n for n in changed if n.endswith(COMPILED) and not n.startswith(("panda/", "openpilot/selfdrive/ui/"))]
  was, now = (git("rev-parse", "--verify", "--quiet", f"{c}:{SUBMODULE}").strip() for c in (base, commit))
  tars = []
  if names:
    tars.append(subprocess.run(["git", "archive", commit, *names], cwd=hosts.REPO, capture_output=True, check=True, creationflags=hosts.NO_WINDOW).stdout)
  if was != now:
    folder = hosts.REPO / SUBMODULE
    inner = [n for n in git("diff", "--name-only", "--no-renames", "--diff-filter=d", was, now, cwd=folder).splitlines() if n.endswith(COMPILED)]
    if inner:
      command = ["git", "archive", f"--prefix={SUBMODULE}/", now, *inner]
      tars.append(subprocess.run(command, cwd=folder, capture_output=True, check=True, creationflags=hosts.NO_WINDOW).stdout)
  buffer = io.BytesIO()
  with tarfile.open(fileobj=buffer, mode="w") as out:
    for packed in tars:
      with tarfile.open(fileobj=io.BytesIO(packed)) as tar:
        for member in tar.getmembers():
          if member.isfile():
            out.addfile(member, tar.extractfile(member))
  return buffer.getvalue()


def give(place: Place, commit: str) -> str:
  """Sends a version. Returns its name there."""
  base = place.facts["base"]
  if commit == base:
    return "base"
  name = f"{commit[:12]}-{base[:7]}-{PACKED}"
  if name in place.facts["versions"]:
    return name
  packed, _, compiled = bundle(base, commit)
  if missing := [n for n in compiled if not n.endswith(COMPILED)]:
    raise ValueError(f"{commit[:9]} changes a model, or something that isn't here ({', '.join(missing[:3])}): it can't be tried")
  if compiled and place.env.get("ROOTFS"):
    raise ValueError(f"{commit[:9]} changes compiled code ({', '.join(compiled[:3])}): the {place.name} can't build it")
  folder = f"{place.host.folder}/changes/{name}"
  place.host.run(f"rm -rf {folder} && mkdir -p {folder}/files && tar xf - -C {folder}/files", packed, timeout=120)
  if compiled:
    place.host.run(f"tar xf - -C {folder}/files", sources(base, commit), timeout=120)
    try:
      place.host.run(f"cd {place.host.folder} && ./host.sh build {name} {' '.join(LIBRARIES)}", timeout=700)
    except RuntimeError as e:
      raise ValueError(f"{commit[:9]} can't be built: {e}") from e
  place.host.run(f"touch {folder}/.complete")
  place.facts["versions"].append(name)
  return name


def send(place: Place, file: Path, to: str) -> None:
  """A big file, through the shell that WSL's side is reached with. It has its name only when all of it is there, unchanged."""
  size, name = file.stat().st_size, f"{place.host.folder}/{to}"
  with open(file, "rb") as f:
    digest = hashlib.file_digest(f, "sha256").hexdigest()
    f.seek(0)
    script = f"mkdir -p $(dirname {name}); head -c {size} > {name}.part; echo '{digest}  {name}.part' | sha256sum -c --status"
    script += f" && mv {name}.part {name} && echo THERE\n"
    p = subprocess.Popen(place.host.ssh, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=hosts.NO_WINDOW)
    try:
      p.stdin.write(script.encode())
      p.stdin.flush()
      shutil.copyfileobj(f, p.stdin, 2**20)
      p.stdin.close()
      p.stdin = None
      said = p.communicate(timeout=300)[0]
    except (OSError, subprocess.TimeoutExpired) as e:
      p.kill()
      p.communicate()
      raise hosts.Unreachable(f"{place.name}: {file.name} didn't get there") from e
  if b"THERE" not in said:
    raise hosts.Unreachable(f"{place.name}: {file.name} didn't get there whole")


VIDEO = ("rlog.zst", "fcamera.hevc", "ecamera.hevc")


def supply(place: Place, wanted: list[dict], say=print) -> None:
  """Sends what the jobs need and the place doesn't have: minutes of recordings, and the map. Only to a place over SSH: this computer has them."""
  if not isinstance(place.host, Wsl) or "ssh" not in place.host.ssh[0]:
    return
  wanted = [j for j in wanted if kept(j["key"]) is None]
  if not wanted:
    return
  need = {f"{j['drive']}--{m}": (j["drive"], m) for j in wanted for m in j["minutes"]}
  data, own = place.env["DATA"], f"{place.host.folder}/drives"
  look = f"for d in {' '.join(need)}; do for r in {data} {own}; do [ -f $r/$d/{' ] && [ -f $r/$d/'.join(VIDEO)} ] && echo $d; done; done; true"
  here = set(patiently(place, lambda: place.host.run(look, timeout=60), say).split())
  missing = [n for n in need if n not in here]
  files = []
  for name in missing:
    drive, minute = need[name]
    files += [(p, f"drives/{name}/{v}") for v in VIDEO if (p := archive.root() / drive / "files" / str(minute) / v).is_file()]
  if any(j.get("map") for j in wanted):
    to = f"map/{map_name(place.map)}/newengland.details.sqlite"
    if not place.host.run(f"ls {place.host.folder}/{to} 2>/dev/null || true").strip():
      files.append((Path(place.map), to))
  if not files:
    return
  size = sum(p.stat().st_size for p, _ in files) / 1e6
  free = int(place.host.run(f"df -BM --output=avail {place.host.folder} | tail -1 | tr -dc 0-9"))
  if free < size + int(place.env.get("LEAST_DISK_MB", 20000)):
    raise hosts.Unreachable(f"{place.name}: no room for {size:.0f} MB of recordings")
  say(f"{place.name}: sending {len(missing)} minutes of recordings{' and the map' if len(files) and files[-1][1].startswith('map/') else ''}, {size:.0f} MB")
  for file, to in files:
    patiently(place, lambda file=file, to=to: send(place, file, to), say, 4)


def key_of(job: dict, commit: str, gpu: bool) -> str:
  """Two replays with the same key give the same result, so one of them is enough."""
  said = {k: job[k] for k in ("drive", "windows", "params", "model", "map", "car") if k in job}
  code = ast.dump(ast.parse((HERE / "replay.py").read_text(encoding="utf-8")))  # not its comments or line breaks
  return hashlib.sha256((json.dumps([said, commit, gpu], sort_keys=True) + code).encode()).hexdigest()[:20]


def kept(key: str) -> dict | None:
  try:
    with np.load(KEPT / f"{key}.npz") as file:
      return {"rows": file["rows"], "columns": [str(c) for c in file["columns"]], "about": json.loads(str(file["about"]))}
  except (OSError, KeyError, ValueError, EOFError, zipfile.BadZipFile):
    return None


@contextmanager
def awake(place: Place):
  """Windows ends its Linux a while after the last command from outside, also when something still runs in it."""
  if not isinstance(place.host, Wsl):
    yield
    return
  p = subprocess.Popen(place.host.ssh, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=hosts.NO_WINDOW)
  try:
    p.stdin.write(b"cat\n")  # until its input ends
    p.stdin.flush()
    yield
  finally:
    p.stdin.close()
    try:
      p.wait(5)
    except subprocess.TimeoutExpired:
      p.kill()


def patiently(place: Place, do, say=print, times: int = 8):
  """A busy computer sometimes doesn't answer for a while. That is no reason to lose half an hour of replays."""
  for left in reversed(range(times)):
    try:
      return do()
    except hosts.Unreachable as e:
      if not left or (place.shares_with_game and gate.gaming() and times > 3):
        raise
      say(f"{e}, trying again")
      time.sleep(10)


def replay(place: Place, wanted: list[dict], say=print, most_minutes: float | None = None) -> dict[str, dict]:
  """Runs jobs, each {"key", "commit", "drive", "minutes", "windows", "params", ...}. Returns key: {"rows", ...} or {"error"}. What was done isn't run again."""
  running: dict[str, float] = {}
  with awake(place):
    try:
      supply(place, wanted, say)
      return _replay(place, wanted, running, say, most_minutes)
    finally:
      for key in running:  # also when somebody stops it, or the game has started
        try:
          patiently(place, lambda key=key: place.host.run(f"cd {place.host.folder} && ./host.sh stop {key}", timeout=30, check=False), say, 3)
        except hosts.Unreachable as e:
          say(f"{e}: a replay may still run there")


def _replay(place: Place, wanted: list[dict], running: dict[str, float], say, most_minutes: float | None) -> dict[str, dict]:
  host, results = place.host, {}
  waiting = []
  for job in wanted:
    if (old := kept(job["key"])) is not None:
      results[job["key"]] = old
    else:
      waiting.append(job)
  end = time.monotonic() + 60 * (most_minutes or place.most_minutes)
  jobs, told_busy, again = {j["key"]: j for j in waiting}, set(), set()
  for key in patiently(place, lambda: host.run(f"cd {host.folder} && ./host.sh begun", timeout=30), say).split():
    if key in jobs:  # from a trial that broke off: it still runs there, or is done
      running[key] = time.monotonic()
      waiting.remove(jobs[key])
      say(f"{place.name}: {jobs[key]['drive'][:8]} with {jobs[key]['commit'][:9]} had begun already")
  while waiting or running:
    while waiting and len(running) < place.workers and time.monotonic() < end:
      job = waiting.pop(0)
      key = job["key"]
      try:
        version = patiently(place, lambda job=job: give(place, job["commit"]), say)
      except ValueError as e:
        results[key] = {"error": str(e)}
        continue
      told = {k: x for k, x in job.items() if k != "key"} | {"data": "/mnt", "out": f"/media/out/{key}.npz", "threads": place.threads}
      if place.gpu:
        told["need_gpu"] = True
      else:
        told |= {"providers": ["CPUExecutionProvider"], "float32": "/media/models"}
      patiently(place, lambda key=key, told=told: host.put({f"jobs/{key}.json": json.dumps(told).encode()}), say)
      patiently(place, lambda key=key, version=version: host.run(f"cd {host.folder} && ./host.sh start {version} {key}", timeout=30), say)
      running[key] = time.monotonic()
      say(f"{place.name}: {job['drive'][:8]} with {job['commit'][:9]}, {sum(b - a for a, b in job['windows']) / 10:.0f} s of road")
    if not running:
      break
    for _ in range(5):
      time.sleep(2)
      if place.shares_with_game and gate.gaming():
        raise hosts.Unreachable(f"{place.name}: the game has started, so the replays ended")
    look = f"cd {host.folder}/jobs && for k in {' '.join(running)}; do [ -f $k.code ] && echo $k $(cat $k.code); done; true"
    finished = patiently(place, lambda look=look: host.run(look, timeout=40), say)
    for line in finished.splitlines():
      key, code = line.split()
      started = running.pop(key)
      if code == "0":
        data = base64.b64decode(patiently(place, lambda key=key: host.run(f"base64 -w0 {host.folder}/out/{key}.npz", timeout=120), say))
        KEPT.mkdir(parents=True, exist_ok=True)
        (KEPT / f"{key}.npz").write_bytes(data)
        if (made := kept(key)) is None:
          (KEPT / f"{key}.npz").unlink()
        results[key] = made or {"error": "the result can't be read"}
        clean = f"cd {host.folder} && {place.env['SUDO']} rm -f out/{key}.npz jobs/{key}.*"
        patiently(place, lambda clean=clean: host.run(clean, timeout=30, check=False), say)
        say(f"{place.name}: {jobs[key]['drive'][:8]} with {jobs[key]['commit'][:9]} done after {time.monotonic() - started:.0f} s")
      else:
        if code == "75" and time.monotonic() < end:  # no memory or processor left just now: later
          waiting.append(jobs[key])
          if key not in told_busy:
            say(f"{place.name}: busy, {jobs[key]['drive'][:8]} waits")
          told_busy.add(key)
          time.sleep(30)
          continue
        if code != "75" and key not in again and time.monotonic() < end:  # a disk or a driver that failed once
          again.add(key)
          waiting.append(jobs[key])
          say(f"{place.name}: {jobs[key]['drive'][:8]} broke off, once more")
          continue
        log = patiently(place, lambda key=key: host.run(f"tail -c 1500 {host.folder}/jobs/{key}.log", timeout=30, check=False), say).strip()
        results[key] = {"error": "busy the whole time" if code == "75" else log[-600:] or f"ended with {code}"}
        say(f"{place.name}: {jobs[key]['drive'][:8]} failed: {results[key]['error'].splitlines()[-1] if results[key]['error'] else code}")
    if time.monotonic() > end:
      for key in running:
        results[key] = {"error": "stopped, it took too long"}
      break
  for job in waiting:
    results.setdefault(job["key"], {"error": "no time left for it"})
  return results
