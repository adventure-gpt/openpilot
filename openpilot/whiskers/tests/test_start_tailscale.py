"""start_tailscale.sh, with stand-ins for sudo and pgrep: it starts what is there, once, and otherwise does nothing."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from openpilot.common.basedir import BASEDIR

SCRIPT = Path(BASEDIR) / "openpilot/whiskers/start_tailscale.sh"


class TestStartTailscale(unittest.TestCase):
  def run_script(self, installed=True, signed_in=True, running=False) -> str:
    """What it asked sudo for."""
    with tempfile.TemporaryDirectory() as folder:
      root = Path(folder)
      tools, home = root / "bin", root / "tailscale"
      tools.mkdir()
      home.mkdir()
      for name, script in (("sudo", f'echo "$@" > {root}/asked'), ("pgrep", f"exit {0 if running else 1}")):
        (tools / name).write_text(f"#!/bin/sh\n{script}\n")
        (tools / name).chmod(0o755)
      if installed:
        (home / "tailscaled").write_text("#!/bin/sh\n")
        (home / "tailscaled").chmod(0o755)
      if signed_in:
        (home / "tailscaled.state").write_text("{}")
      env = os.environ | {"PATH": f"{tools}:{os.environ['PATH']}", "WHISKERS_TAILSCALE": str(home)}
      subprocess.run([str(SCRIPT)], env=env, check=True, timeout=10)
      return (root / "asked").read_text().replace(str(home), "HOME") if (root / "asked").is_file() else ""

  def test_starts_it(self):
    asked = self.run_script()
    assert asked.startswith("systemd-run ") and "HOME/tailscaled --state=HOME/tailscaled.state --socket=/run/tailscale/tailscaled.sock" in asked

  def test_does_nothing_otherwise(self):
    assert not self.run_script(installed=False), "every other device"
    assert not self.run_script(signed_in=False), "nobody signed in"
    assert not self.run_script(running=True)

  def test_the_launcher_does_not_wait_for_it(self):
    line = next(line for line in (Path(BASEDIR) / "launch_chffrplus.sh").read_text().splitlines() if "start_tailscale.sh" in line)
    assert line.split("#")[0].rstrip().endswith("&")


if __name__ == "__main__":
  unittest.main()
