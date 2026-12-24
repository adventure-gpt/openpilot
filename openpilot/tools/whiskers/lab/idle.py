"""Is somebody using this computer? The long jobs of the lab wait while they are.

The dashcam sync has nothing like this (it only yields to a slow Wi-Fi and a car that is on), so this looks at the processor and the graphics
card. It samples while our own job sleeps, so what it sees is other people's work. Under WSL it also asks Windows, where the games run.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable

CPU_BUSY = 50.0  # percent of all cores, by others
GPU_BUSY = 30.0  # percent
GPU_MEMORY = 3000  # MB held by others. A game keeps its pictures there even while it waits in a menu


def _cpu_times() -> tuple[float, float] | None:
  """(idle, total) since start-up."""
  if sys.platform == "win32":
    import ctypes
    idle, kernel, user = (ctypes.c_uint64() for _ in range(3))
    if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
      return None
    return float(idle.value), float(kernel.value + user.value)
  try:
    with open("/proc/stat") as f:
      values = [float(v) for v in f.readline().split()[1:9]]
  except OSError:
    return None
  return values[3] + values[4], sum(values)


def cpu_load(seconds: float = 2.0, sleep: Callable[[float], None] = time.sleep) -> float | None:
  before = _cpu_times()
  sleep(seconds)
  after = _cpu_times()
  if before is None or after is None or after[1] <= before[1]:
    return None
  return 100.0 * (1 - (after[0] - before[0]) / (after[1] - before[1]))


def parse_gpu(text: str) -> tuple[float, float] | None:
  """(percent busy, MB used) from nvidia-smi's csv."""
  try:
    usage, memory = text.strip().splitlines()[0].split(",")
    return float(usage), float(memory)
  except (ValueError, IndexError):
    return None


def gpu() -> tuple[float, float] | None:
  exe = shutil.which("nvidia-smi") or ("/usr/lib/wsl/lib/nvidia-smi" if os.path.exists("/usr/lib/wsl/lib/nvidia-smi") else None)
  if exe is None:
    return None
  try:
    return parse_gpu(subprocess.run([exe, "--query-gpu=utilization.gpu,memory.used", "--format=csv,noheader,nounits"],
                                    capture_output=True, text=True, timeout=20, check=True).stdout)
  except (OSError, subprocess.SubprocessError):
    return None


def windows_cpu() -> float | None:
  """Under WSL, Windows' own load: a game there doesn't show in /proc/stat."""
  exe = shutil.which("powershell.exe")
  if exe is None or sys.platform == "win32":
    return None
  try:
    out = subprocess.run([exe, "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).LoadPercentage"],
                         capture_output=True, text=True, timeout=30, check=True).stdout
    return float(out.strip().splitlines()[0])
  except (OSError, ValueError, IndexError, subprocess.SubprocessError):
    return None


def why_busy(cpu: float | None, card: tuple[float, float] | None, windows: float | None = None, own_gpu_mb: float = 0.0) -> str:
  """Empty when the computer is free. What can't be measured doesn't count against it."""
  if card is not None and card[0] > GPU_BUSY:
    return f"the graphics card is {card[0]:.0f}% busy"
  if card is not None and card[1] - own_gpu_mb > GPU_MEMORY:
    return f"something else holds {(card[1] - own_gpu_mb) / 1000:.0f} GB of graphics memory"
  for load in (cpu, windows):
    if load is not None and load > CPU_BUSY:
      return f"the processor is {load:.0f}% busy"
  return ""


def measure(own_gpu_mb: float = 0.0) -> str:
  load = cpu_load()
  return why_busy(load, gpu(), windows_cpu(), own_gpu_mb)


def wait_until_idle(say: Callable[[str], None] = print, check: Callable[[], str] = measure, sleep: Callable[[float], None] = time.sleep,
                    pause: float = 60.0) -> None:
  said = ""
  while why := check():
    if not said:
      say(f"waiting: {why}")
      said = why
    sleep(pause)
  if said:
    say("going on")
