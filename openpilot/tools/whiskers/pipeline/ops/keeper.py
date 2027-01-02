"""Keeps the agents page running, here and on the phone, without any Claude session.

  pipeline ops                                          all of it, until it is stopped
  pipeline ops start-with-windows | not-with-windows    from a copy of its own, whenever somebody is signed in to Windows
  pipeline ops status                                   how it is going

It starts two processes and starts each again when it ends or stops answering:
  reader   server.py, port 8377: reads what the agents left. Big, and slow when the computer is busy
  door     public.py, port 8378: what a phone talks to, through Tailscale. Small, always in memory, never waits for the reader's list
It also looks whether Tailscale still leads from the internet to the door, repairs that, and tries the whole way from outside every few minutes.
The log is agents-page.log and the state agents-status.json, both in ~/whiskers-lab/pipeline.

A task of Windows gets a low priority for the processor, the disk and the memory unless it asks for more. That is what made the page unreachable on
2026-12-29: while the computer was busy, Windows put it on the disk and let it wait there for more than a minute, and a phone gives up after 15 seconds.
Bryan's game runs with a high priority and takes the whole processor, so an ordinary program still waits behind it. The door does next to nothing, so it gets
the game's priority. The reader gets one that is above other programs and below the game: it answers sooner, but never takes time from the game.
"""

from __future__ import annotations

import contextlib
import ctypes
import http.client
import io
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Callable, Generator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from openpilot.tools.whiskers.cloud.store import write_json
from openpilot.tools.whiskers.pipeline import hosts
from openpilot.tools.whiskers.pipeline.ops import guide_only, public, server
from openpilot.tools.whiskers.pipeline.ops.sources import read_json

TASK = "WhiskersPilot agents page"
PROGRAM = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "WhiskersPilot" / "agents"
PACKAGES = ("zstandard", "cryptography")
LOG, LOCK = hosts.HOME / "agents-page.log", hosts.HOME / "agents-page.lock"
MODULE = "openpilot.tools.whiskers.pipeline.ops.keeper"
ROUND = 5.0  # seconds between two looks at the processes
STARTING = 90.0  # a process that was just started may take so long to answer
STUCK = 600.0  # one list doesn't take longer than that, whatever else the computer does
SHORT, LONGEST = 60.0, 60.0  # one that ended sooner than SHORT waits longer each time before it is started again, up to LONGEST
OUTSIDE, AGAIN = 300.0, 60.0  # seconds between two tries from outside: after a good one, and after a bad one
EVENTS = 30
KILLED = 0xFFFFFFFF  # what PowerShell's Stop-Process leaves as the result on Windows. Python and a crash leave others
ONCE_MORE = 5.0  # seconds until a try from outside that failed is repeated, before anybody hears of it
READER_MEMORY = 96  # MB of the reader that Windows must not put on the disk


def say(text: str) -> None:
  print(text, flush=True)


class Log(io.TextIOBase):
  """Everything that is said, with the time, in a file that doesn't grow for ever. Several processes write to it."""

  def __init__(self, path: Path, name: str, most: int = 1_000_000):
    self.path, self.name, self.most, self.lock = path, name, most, threading.Lock()
    path.parent.mkdir(parents=True, exist_ok=True)

  def write(self, text: str) -> int:
    if text.strip():
      with self.lock, contextlib.suppress(OSError):
        if self.path.is_file() and self.path.stat().st_size > self.most:
          with contextlib.suppress(OSError):  # another process writes right now: next time then
            os.replace(self.path, self.path.with_suffix(".old.log"))
        with open(self.path, "a", encoding="utf-8") as f:
          f.write("".join(f"{datetime.now():%Y-%m-%d %H:%M:%S} {self.name}: {line}\n" for line in text.rstrip().splitlines()))
    return len(text)


# *** the processes ***


@dataclass
class Part:
  name: str
  port: int
  patience: float  # seconds without an answer before it is started again
  host: Callable[[], str]  # what it is asked for by. Empty: it isn't wanted
  command: list[str] = field(default_factory=list)
  priority: str = "NORMAL_PRIORITY_CLASS"
  process: subprocess.Popen | None = None
  asked_for: str = ""
  since: float = 0.0  # when it was started, by the clock on the wall
  began: float = 0.0
  heard: float = 0.0
  answered: bool = False
  short: int = 0  # how many times in a row it ended right away
  wait: float = 0.0  # not started before this
  starts: int = 0


def answer(port: int, host: str, patience: float = 4.0) -> bytes | None:
  """What a process of ours says to /health."""
  c = http.client.HTTPConnection("127.0.0.1", port, timeout=patience)
  try:
    c.request("GET", "/health", headers={"Host": host})
    r = c.getresponse()
    body = r.read(1000)
    return body if r.status == 200 else None
  except (OSError, http.client.HTTPException):
    return None
  finally:
    c.close()


def one_fate() -> object:
  """Whatever this process starts ends with it, however it ends. Otherwise what is left behind would keep the ports."""
  if sys.platform != "win32":
    return None

  class Basic(ctypes.Structure):
    _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", ctypes.c_uint32), ("c", ctypes.c_size_t), ("d", ctypes.c_size_t),
                ("e", ctypes.c_uint32), ("f", ctypes.c_size_t), ("g", ctypes.c_uint32), ("h", ctypes.c_uint32)]  # fmt: skip

  class Extended(ctypes.Structure):
    _fields_ = [("Basic", Basic), ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]

  kernel = ctypes.WinDLL("kernel32", use_last_error=True)
  kernel.CreateJobObjectW.restype = kernel.GetCurrentProcess.restype = ctypes.c_void_p
  kernel.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
  kernel.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
  job, limits = kernel.CreateJobObjectW(None, None), Extended()
  limits.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
  set_up = kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
  if not set_up or not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess()):
    say(f"what this starts may outlive it: Windows says {ctypes.get_last_error()}")
  return job  # never closed, except by the end of this process


class Keeper:
  def __init__(self, parts: list[Part], status: Path = public.STATUS, clock: Callable[[], float] = time.monotonic):
    self.parts, self.status, self.clock = parts, status, clock
    self.state: dict = {"since": time.time(), "tailscale": {}, "outside": {}, "events": []}  # noqa: TID251 - dates, for people
    self.lock = threading.Lock()
    self.ended = threading.Event()
    self.last = clock()

  # *** what happened ***

  def event(self, text: str) -> None:
    say(text)
    with self.lock:
      self.state["events"] = [*self.state["events"], {"at": time.time(), "text": text}][-EVENTS:]  # noqa: TID251 - a date

  def write(self) -> None:
    with self.lock:
      parts = {p.name: {"running": p.process is not None, "answers": p.answered, "since": p.since, "restarts": max(p.starts - 1, 0)}
               for p in self.parts if p.asked_for}  # fmt: skip
      value = {**self.state, "at": time.time(), "parts": parts}  # noqa: TID251 - a date
    with contextlib.suppress(OSError):
      self.status.parent.mkdir(parents=True, exist_ok=True)
      write_json(self.status, value)

  # *** the processes ***

  def start(self, p: Part) -> None:
    flags = (subprocess.CREATE_NO_WINDOW | getattr(subprocess, p.priority)) if sys.platform == "win32" else 0
    p.process = subprocess.Popen(p.command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
    p.since, p.began, p.answered = time.time(), self.clock(), False  # noqa: TID251 - a date
    p.heard, p.starts = p.began, p.starts + 1

  def stop(self, p: Part) -> None:
    if p.process is not None:
      p.process.kill()
      with contextlib.suppress(subprocess.TimeoutExpired):
        p.process.wait(20)
      p.process, p.answered = None, False

  def look(self) -> None:
    """One look at each."""
    t = self.clock()
    if t - self.last > 4 * ROUND + sum(4.0 for _ in self.parts):
      # this process didn't get to run either, or the computer slept. So that somebody didn't answer in this time says nothing about them
      for p in self.parts:
        p.heard = max(p.heard, t - p.patience / 2)
    self.last = t
    for p in self.parts:
      wanted = p.host()
      if wanted != p.asked_for:
        if p.process is not None:
          self.event(f"{p.name}: stopped, because {'it is to have another address' if wanted else 'it was turned off'}")
          self.stop(p)
        p.asked_for, p.wait, p.short = wanted, 0.0, 0
      if wanted:
        self.look_at(p, t)

  def look_at(self, p: Part, t: float) -> None:
    if p.process is not None and (code := p.process.poll()) is not None:
      p.short = p.short + 1 if t - p.began < SHORT else 0
      pause = min(2.0 ** p.short, LONGEST) if p.short else 0.0
      how = "was ended by another program" if code == KILLED else f"ended by itself ({code})"
      self.event(f"{p.name}: {how}, started again{f' in {pause:.0f} s' if pause > ROUND else ''}")
      p.process, p.answered, p.wait = None, False, t + pause
    if p.process is None:
      if t >= p.wait:
        self.start(p)
      return
    said = answer(p.port, p.asked_for)
    t = self.clock()
    if said is not None:
      if not p.answered:
        say(f"{p.name}: answers, {t - p.began:.0f} s after its start")
      p.answered, p.heard = True, t
      with contextlib.suppress(ValueError, AttributeError, TypeError):
        if json.loads(said).get("busy", 0) > STUCK:
          self.event(f"{p.name}: has been at the same list for {STUCK / 60:.0f} minutes, started again")
          self.stop(p)
    elif t - p.heard > (p.patience if p.answered else max(p.patience, STARTING)):
      self.event(f"{p.name}: no answer for {t - p.heard:.0f} s, started again")
      self.stop(p)

  def run(self) -> None:
    one_fate()
    threading.Thread(target=self.run_outside, daemon=True).start()
    try:
      while not self.ended.is_set():
        self.look()
        self.write()
        self.ended.wait(ROUND)
    except KeyboardInterrupt:
      pass
    finally:
      for p in self.parts:
        self.stop(p)

  # *** the way from the internet ***

  def run_outside(self) -> None:
    guide, bad = next((p for p in self.parts if p.name == "guide"), None), 0
    while guide is not None and not self.ended.wait(20 if not self.state["outside"] else AGAIN if bad else OUTSIDE):
      if not guide.asked_for or not guide.answered:
        bad = 1  # soon again
        continue
      bad = 0 if self.look_outside(guide.asked_for) else bad + 1

  def look_outside(self, host: str) -> bool:
    problem = self.look_at_tailscale()
    began = time.monotonic()
    if not problem:
      problem = from_outside(host)
      if problem and not self.ended.wait(ONCE_MORE) and (problem := from_outside(host)):  # one lost packet is no news
        here = answer(guide_only.PORT, host) is not None
        problem += " On this computer the page answers, so it is the way through the internet." if here else " On this computer it doesn't answer either."
    was, at = self.state["outside"], time.time()  # noqa: TID251 - a date
    if problem != was.get("problem", ""):
      self.event(f"from the internet: {problem}" if problem else "from the internet: it answers again")
    with self.lock:
      self.state["outside"] = {"at": at, "problem": problem, "seconds": round(time.monotonic() - began, 2), "good": was.get("good") if problem else at}
    return not problem

  def look_at_tailscale(self) -> str:
    """Repairs only its own port: what else this computer's name leads to is none of its business. Tailscale itself stays off if somebody turned it off."""
    try:
      if (state := json.loads(public.tailscale("status", "--json")).get("BackendState")) != "Running":
        return f"Tailscale isn't connected on this computer ({state})."
      if not leads_here(json.loads(public.tailscale("serve", "status", "--json") or "{}")):
        self.event("Tailscale didn't lead to the page anymore. Turned on again")
        public.funnel_on()
    except (SystemExit, OSError, ValueError, subprocess.SubprocessError) as e:
      return f"Tailscale didn't answer: {str(e)[:200] or type(e).__name__}"
    return ""


def leads_here(config: dict) -> bool:
  end = f":{public.GUIDE_PORT}"
  sites = [v for k, v in (config.get("Web") or {}).items() if k.endswith(end)]
  right = any((site.get("Handlers") or {}).get("/", {}).get("Proxy") == f"http://127.0.0.1:{guide_only.PORT}" for site in sites)
  return right and any(on and k.endswith(end) for k, on in (config.get("AllowFunnel") or {}).items())


def public_addresses(name: str) -> list[str]:
  """As a phone without Tailscale finds it. This computer itself would go through Tailscale."""
  request = urllib.request.Request(f"https://1.1.1.1/dns-query?name={name}&type=A", headers={"Accept": "application/dns-json"})
  with urllib.request.urlopen(request, timeout=10) as said:
    return [a["data"] for a in json.load(said).get("Answer", []) if a.get("type") == 1]


def from_outside(host: str) -> str:
  """Out to the internet and back in through Tailscale's servers, with the certificate checked. What is wrong, or nothing."""
  name, _, port = host.partition(":")
  try:
    addresses = public_addresses(name)
  except (OSError, ValueError):
    return "This computer has no connection to the internet."
  if not addresses:
    return "The address isn't known on the internet."
  problem = ""
  for address in addresses[:3]:
    try:
      with socket.create_connection((address, int(port or 443)), 15) as raw, ssl.create_default_context().wrap_socket(raw, server_hostname=name) as s:
        s.sendall(f"GET /health HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
        said = b""
        while block := s.recv(4096):
          said += block
      if said.split(b"\r\n", 1)[0].split(b" ")[1:2] == [b"200"] and b"ok" in said.split(b"\r\n\r\n", 1)[-1]:
        return ""
      problem = f"Something else answers: {said[:60]!r}"
    except TimeoutError:
      problem = "No answer in time."
    except OSError as e:
      problem = f"No connection through Tailscale's servers ({type(e).__name__})."
  return problem


# *** running it ***


@contextlib.contextmanager
def only_one(path: Path) -> Generator[bool]:
  path.parent.mkdir(parents=True, exist_ok=True)
  with open(path, "a+b") as f:
    try:
      if sys.platform == "win32":
        import msvcrt

        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
      else:
        import fcntl

        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
      yield False
      return
    yield True


def parts() -> list[Part]:
  python = Path(sys.executable)
  python = python.with_name("python.exe") if python.name == "pythonw.exe" else python
  command = [str(python), "-s", "-W", "ignore", "-m", MODULE]
  return [Part("reader", server.PORT, 180, lambda: f"127.0.0.1:{server.PORT}", [*command, "reader"], "ABOVE_NORMAL_PRIORITY_CLASS"),
          Part("door", public.PORT, 40, lambda: public.host().lower(), [*command, "door"], "HIGH_PRIORITY_CLASS"),
          Part("guide", guide_only.PORT, 40, lambda: public.guide_host().lower(), [*command, "guide"], "HIGH_PRIORITY_CLASS")]  # fmt: skip


def run() -> int:
  with only_one(LOCK) as alone:
    if not alone:
      say(f"it runs already: http://127.0.0.1:{server.PORT}")
      return 0
    say(f"started, from {hosts.REPO}. The page: http://127.0.0.1:{server.PORT}. Log: {LOG}")
    Keeper(parts()).run()
  return 0


def main(which: str = "") -> int:
  sys.stdout = sys.stderr = Log(LOG, which or "keeper")  # type: ignore[assignment]
  match which:
    case "reader":
      public.stay_in_memory(READER_MEMORY)
      server.serve()
    case "door":
      public.serve()
    case "guide":
      guide_only.serve()
    case _:
      return run()
  return 0


# *** Windows ***


def files() -> list[Path]:
  """All that the page needs, below the repository."""
  tools = Path("openpilot") / "tools" / "whiskers"
  looks = {file for file, _ in public.LOOKS.values()} | set(server.FILES.values()) | set(server.WEB.iterdir())
  code = [p for folder in (tools / "cloud", tools / "pipeline", tools / "pipeline" / "ops") for p in (hosts.REPO / folder).glob("*.py")]
  packages = [Path("openpilot/__init__.py"), Path("openpilot/tools/__init__.py"), tools / "__init__.py"]
  return sorted({*packages, *(p.relative_to(hosts.REPO) for p in (*looks, *code) if p.is_file())})


def main_repository() -> Path:
  """Where the branches are. A worktree can be gone tomorrow."""
  try:
    done = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=hosts.REPO, capture_output=True, text=True,
                          check=True, creationflags=hosts.NO_WINDOW)  # fmt: skip
    return Path(done.stdout.strip()).parent
  except (OSError, subprocess.SubprocessError):
    return hosts.REPO


def copy_program(target: Path) -> None:
  """New first, then what is no longer part of it."""
  wanted = files()
  for rel in wanted:
    content = (hosts.REPO / rel).read_bytes()
    if not (to := target / rel).is_file() or to.read_bytes() != content:
      to.parent.mkdir(parents=True, exist_ok=True)
      new = to.with_name(f"{to.name}.new")
      new.write_bytes(content)
      os.replace(new, to)
  for old in (target / "openpilot").rglob("*"):
    if old.is_file() and old.suffix != ".pyc" and old.relative_to(target) not in wanted:
      old.unlink()


def get_packages(folder: Path) -> None:
  """A copy of its own too: an environment that somebody else changes or cleans up would take the page with it."""
  marker, wanted = folder / "READY", f"{' '.join(PACKAGES)} {sys.version_info[0]}.{sys.version_info[1]}"
  if marker.is_file() and marker.read_text(encoding="utf-8") == wanted:
    return
  shutil.rmtree(folder, ignore_errors=True)
  subprocess.run(["uv", "pip", "install", "-q", "--python", str(Path(sys.base_prefix) / "python.exe"), "--target", str(folder), "--only-binary", ":all:",
                  *PACKAGES], check=True, creationflags=hosts.NO_WINDOW)  # fmt: skip
  marker.write_text(wanted, encoding="utf-8")


def powershell(script: str) -> int:
  return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", f"$ErrorActionPreference = 'Stop'\n{script}"],
                        creationflags=hosts.NO_WINDOW).returncode  # fmt: skip


def free(port: int) -> bool:
  with socket.socket() as s:
    if sys.platform == "win32":
      s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
      s.bind(("127.0.0.1", port))
      return True
    except OSError:
      return False


def install() -> int:
  """A copy of the program, and a task that starts it. Without an administrator's rights."""
  if sys.platform != "win32":
    raise SystemExit("only on Windows")
  powershell(f"if (Get-ScheduledTask -TaskName '{TASK}' -ErrorAction SilentlyContinue) {{ Stop-ScheduledTask -TaskName '{TASK}' }}")
  end = time.monotonic() + 15
  while taken := [port for port in (server.PORT, public.PORT) if not free(port)]:
    if time.monotonic() > end:
      raise SystemExit(f"something else is on port {taken[0]}: stop it first, for example a pipeline ops that somebody started")
    time.sleep(0.2)
  get_packages(PROGRAM / "packages")
  copy_program(PROGRAM)
  python, launcher = Path(sys.base_prefix), PROGRAM / "agents.pyw"
  launcher.write_text(
    f"""# Keeps the agents page running. Made by: pipeline ops start-with-windows
import os, sys
sys.path[:0] = [r"{PROGRAM}", r"{PROGRAM / 'packages'}"]
os.environ.update(PYTHONPATH=r"{PROGRAM};{PROGRAM / 'packages'}", PYTHONUTF8="1", AGENTS_REPO=r"{main_repository()}")
os.chdir(r"{PROGRAM}")
sys.stdout = sys.stderr = open(r"{hosts.HOME / 'agents-page.err'}", "w", encoding="utf-8", buffering=1)  # only if it can't even begin
from openpilot.tools.whiskers.pipeline.ops import keeper
sys.exit(keeper.main())
""",
    encoding="utf-8",
  )
  # priority 4 is that of an ordinary program. The usual 7 also means the last place for the disk and for the memory
  code = powershell(f"""$a = New-ScheduledTaskAction -Execute '{python / "pythonw.exe"}' -Argument '-s "{launcher}"' -WorkingDirectory '{PROGRAM}'
$t = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 1)
$s = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit 0 -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
  -DontStopOnIdleEnd -Priority 4
Register-ScheduledTask -TaskName '{TASK}' -Action $a -Trigger $t -Settings $s -Force | Out-Null
Start-ScheduledTask -TaskName '{TASK}'""")
  if code == 0:
    say(f"The agents page runs from {PROGRAM}, and starts within a minute of signing in to Windows, or of its end. After changes to the program: this again.")
  return code


def uninstall() -> int:
  if sys.platform != "win32":
    raise SystemExit("only on Windows")
  return powershell(f"Stop-ScheduledTask -TaskName '{TASK}'; Unregister-ScheduledTask -TaskName '{TASK}' -Confirm:$false")


def report() -> int:
  """For pipeline ops status. 0 if all is well."""
  state, t = read_json(public.STATUS), time.time()  # noqa: TID251 - a date

  def ago(at: float | None) -> str:
    return "never" if not at else f"{(t - at) / 60:.0f} min ago" if t - at > 90 else f"{t - at:.0f} s ago"

  if not state or t - state.get("at", 0) > 60:
    say(f"running: no (last seen {ago(state.get('at'))}). pipeline ops start-with-windows")
    return 1
  well = True
  for name, p in state.get("parts", {}).items():
    well &= p["answers"]
    say(f"{name}: {'answers' if p['answers'] else 'does not answer'}, started {ago(p['since'])}, {p['restarts']} restarts")
  if outside := state.get("outside"):
    well &= not outside["problem"]
    say(f"from the internet: {outside['problem'] or 'answers'} ({ago(outside['at'])}, {outside['seconds']} s). Last good: {ago(outside['good'])}")
  for e in state.get("events", [])[-8:]:
    say(f"  {datetime.fromtimestamp(e['at']):%m-%d %H:%M:%S} {e['text']}")
  return 0 if well else 1


if __name__ == "__main__":
  sys.exit(main(*sys.argv[1:2]))
