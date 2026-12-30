"""A budget for what each of this fork's own processes costs just to start (idea 41), and the report on the 3X's memory.

Each module is imported in its own Python, and what that adds to the memory in use is compared with its limit. A process that grows past it has
usually picked up a heavy import by accident. What runs on the 3X is in docs/whiskerspilot/MEMORY.md.
"""
import json
import subprocess
import sys
import unittest

from openpilot.common.basedir import BASEDIR
from openpilot.tools.whiskers import memory_report

# MB added over a bare Python. Everything here imports Params and most import messaging, which is the larger part
LIMITS = {
  "openpilot.whiskers.safe_start": 45,
  "openpilot.whiskers.upkeep": 50,
  "openpilot.whiskers.gps_aid": 45,
  "openpilot.whiskers.navweb": 110,
  "openpilot.whiskers.researchd": 110,
  "openpilot.whiskers.cloud": 100,
  "openpilot.whiskers.voiced": 100,
  "openpilot.whiskers.listend": 100,
  "openpilot.whiskers.roadinfod": 100,
  "openpilot.whiskers.roadmemd": 120,
  "openpilot.whiskers.signsd": 110,
  "openpilot.selfdrive.navigation.navd": 110,
  "openpilot.selfdrive.navigation.mapsd": 150,
  "openpilot.selfdrive.navigation.mapinfod": 120,
  "openpilot.selfdrive.navigation.roadd": 120,
}

PROBE = """
import importlib, sys
def used():
  with open("/proc/self/status") as f:
    return next(int(line.split()[1]) for line in f if line.startswith("VmRSS")) / 1024
before = used()
importlib.import_module(sys.argv[1])
print(used() - before)
"""


class TestImports(unittest.TestCase):
  @unittest.skipUnless(sys.platform == "linux", "reads /proc")
  def test_budget(self):
    found = {}
    for module in LIMITS:
      p = subprocess.run([sys.executable, "-c", PROBE, module], capture_output=True, text=True, cwd=BASEDIR, timeout=120)
      assert p.returncode == 0, f"{module}: {p.stderr}"
      found[module] = round(float(p.stdout.split()[-1]), 1)
    print("\nMB added by importing:", json.dumps(found, indent=1))
    assert not {module: mb for module, mb in found.items() if mb > LIMITS[module]}, found


class TestReport(unittest.TestCase):
  def test_table(self):
    data = {"meminfo": {"MemTotal": 3703776, "MemAvailable": 2669924, "SwapTotal": 0, "SwapFree": 0}, "gpu": 348160, "offroad": True,
            "processes": [{"pid": 1, "name": "big", "pss": 200_000, "rss": 210_000}, {"pid": 2, "name": "small", "pss": 1000, "rss": 2000},
                          {"pid": 3, "name": "closed", "pss": None, "rss": 9000}]}
    text = memory_report.table(data)
    assert "| `big` | 195 | 205 |" in text and "| `closed` | ? | 9 |" in text and "1 smaller ones" in text and "car was off" in text
    assert text.index("big") < text.index("closed")

  def test_probe_reads_only(self):
    compile(memory_report.PROBE, "probe", "exec")
    assert not [word for word in ('"w"', "'w'", "unlink", "remove", "rmtree", "kill", "systemctl") if word in memory_report.PROBE]


if __name__ == "__main__":
  unittest.main()
