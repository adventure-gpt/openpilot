#!/usr/bin/env python3
"""What runs on the 3X and how much memory it takes (WhiskersPilot, idea 41).

  python openpilot/tools/whiskers/memory_report.py            a table, over SSH, with the address and key that device.py remembers
  python openpilot/tools/whiskers/memory_report.py --json

It only reads. PSS counts memory that processes share only once, split among them, so the column can be added up. The script below is run by the
3X's Python from its standard input: nothing is written there.
"""
import argparse
import json
import sys

try:
  from openpilot.tools.whiskers.device import Unreachable, connect
except ImportError:  # run as a file
  from device import Unreachable, connect  # ty: ignore[import-not-found]

PROBE = r'''
import json, os, subprocess, time

def read(path, sudo=False):
  try:
    with open(path, "rb") as f:
      return f.read().decode(errors="replace")
  except PermissionError:
    if sudo:
      return subprocess.run(["sudo", "-n", "cat", path], capture_output=True).stdout.decode(errors="replace")
  except OSError:
    pass
  return ""

def fields(text):
  found = {}
  for line in text.splitlines():
    name, _, rest = line.partition(":")
    if rest.strip().endswith("kB"):
      found[name] = found.get(name, 0) + int(rest.split()[0])
  return found

processes = []
for pid in filter(str.isdigit, os.listdir("/proc")):
  if int(pid) == os.getpid():
    continue
  command = read("/proc/%s/cmdline" % pid).replace("\0", " ").strip()
  if not command:  # a part of the kernel
    continue
  memory = fields(read("/proc/%s/smaps_rollup" % pid, sudo=True) or read("/proc/%s/smaps" % pid, sudo=True))
  status = fields(read("/proc/%s/status" % pid))
  processes.append({"pid": int(pid), "name": command[:60], "pss": memory.get("Pss"), "rss": status.get("VmRSS", 0)})

gpu = read("/sys/class/kgsl/kgsl/page_alloc").strip()
print(json.dumps({"meminfo": fields(read("/proc/meminfo")), "processes": processes, "gpu": int(gpu) if gpu.isdigit() else None,
                  "offroad": read("/data/params/d/IsOffroad") == "1", "commit": (read("/data/openpilot/.git/HEAD").strip(),
                  read("/data/openpilot/.git/refs/heads/whiskerspilot").strip()[:9]), "uptime": float(read("/proc/uptime").split()[0])}))
'''


def table(data: dict, smallest: int = 4) -> str:
  """smallest: in MB, what takes less is added up in one line."""
  info = data["meminfo"]
  processes = sorted(data["processes"], key=lambda p: p["pss"] or p["rss"], reverse=True)
  lines = ["| Process | PSS, MB | RSS, MB |", "|---|---:|---:|"]
  rest = [0, 0, 0]
  for p in processes:
    pss, rss = (p["pss"] or 0) / 1024, p["rss"] / 1024
    if max(pss, rss if p["pss"] is None else 0) < smallest:
      rest = [rest[0] + 1, rest[1] + pss, rest[2] + rss]
      continue
    lines.append(f"| `{p['name']}` | {pss:.0f} | {rss:.0f} |" if p["pss"] is not None else f"| `{p['name']}` | ? | {rss:.0f} |")
  lines.append(f"| {rest[0]} smaller ones | {rest[1]:.0f} | {rest[2]:.0f} |")
  total = sum(p["pss"] or 0 for p in processes) / 1024
  used = (info.get("MemTotal", 0) - info.get("MemAvailable", 0)) / 1024
  gpu = "unknown" if data.get("gpu") is None else f"{data['gpu'] / 1e6:.0f} MB"
  lines += ["", f"All processes: {total:.0f} MB (PSS). In use: {used:.0f} of {info.get('MemTotal', 0) / 1024:.0f} MB " +
            f"({100 * used * 1024 / max(info.get('MemTotal', 1), 1):.0f}%), available {info.get('MemAvailable', 0) / 1024:.0f} MB. " +
            f"Swap: {info.get('SwapTotal', 0) / 1024:.0f} MB, {info.get('SwapFree', 0) / 1024:.0f} MB free. Memory held for the GPU: {gpu}. " +
            ("The car was off." if data.get("offroad") else "The car was on.")]
  return "\n".join(lines)


def main() -> int:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--host", help="address of the 3X. It is remembered, and shared with device.py")
  parser.add_argument("--port", type=int, default=22)
  parser.add_argument("--key", help="private SSH key, normally ~/.ssh/whiskerspilot_3x")
  parser.add_argument("--json", action="store_true")
  args = parser.parse_args()
  try:
    out = connect(args).run("python3", "-", stdin=PROBE.encode())
  except Unreachable as e:
    raise SystemExit(f"can't reach the 3X: {e}") from e
  data = json.loads(out)
  print(out if args.json else table(data))
  return 0


if __name__ == "__main__":
  sys.exit(main())
