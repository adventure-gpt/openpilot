"""The product is called WhiskersPilot wherever someone reads it: on the screen, in alerts, on the phone page and in this fork's tools.

"openpilot" stays in code (paths, params, package names, URLs) and where it means upstream's. A new string with the old name, which is what
an upstream sync brings, fails here. Rename it, in the translations too, or add it below with the reason why it stays.
"""
import ast
import json
import re
import unittest
from collections.abc import Iterator
from pathlib import Path

from openpilot.common.basedir import BASEDIR

ROOT = Path(BASEDIR)
CODE = ROOT / "openpilot"
TRANSLATIONS = CODE / "selfdrive/ui/translations"

URL = re.compile(r"https?://\S+|\b(?:github\.com|openpilot\.comma\.ai)\S*")
NAME = re.compile(r"(?<![A-Za-z0-9_./@~-])openpilot(?![A-Za-z0-9_/]|\.[A-Za-z0-9]|-[A-Za-z0-9])", re.IGNORECASE)
UPSTREAM = re.compile(r"\b(?:upstream|stock) $", re.IGNORECASE)  # "stock openpilot" is not this one

SKIPPED = re.compile(r"/(?:tests?|__pycache__)/|/test_\w+\.py$|^openpilot/tools/(?!whiskers/|sim/)")  # upstream's tools for its developers

# file: (why it says openpilot, the strings that may, or None for all of them)
ALLOWED: dict[str, tuple[str, tuple[str, ...] | None]] = {
  "openpilot/common/api.py": ("the user agent for comma's API, which is never called", ("openpilot-",)),
  "openpilot/common/version.py": ("the package's folder, and a key of the build's metadata", ("openpilot",)),
  "openpilot/system/updated/updated.py": ("the package's folder", ("openpilot",)),
  "openpilot/tools/whiskers/simcar_fit.py": ("who drove the cars in other people's recordings: stock openpilot", ("openpilot",)),
  "openpilot/tools/whiskers/state_shots.py": ("a key of the drive summary", ("openpilot",)),
  "openpilot/tools/whiskers/ui_shots.py": ("a key of the drive summary", ("openpilot",)),
  "openpilot/whiskers/drive_summary.py": ("a key of the drive summary", ("openpilot",)),
  "openpilot/whiskers/health.py": ("a key of the health package: upstream's version", ("openpilot",)),
  "openpilot/tools/whiskers/device.py": ("the package's folder", ("openpilot",)),
  "openpilot/tools/whiskers/pipeline/archive_service.py": ("the package's folder", ("openpilot",)),
  "openpilot/tools/whiskers/pipeline/ops/keeper.py": ("the package's folder", ("openpilot",)),
  "openpilot/tools/whiskers/audit/mapcheck.py": ("the package's folder", ("openpilot",)),
  "openpilot/selfdrive/navigation/providers.py": (
    "tells the map services whose software this is", ("WhiskersPilot/0.1 (openpilot fork; github.com/adventure-gpt/openpilot)",)),
  "openpilot/whiskers/policy.py": ("the version of openpilot it is built on", (" (openpilot ",)),
  "openpilot/system/networkd.py": ("the names of the Wi-Fi connections saved on the device", ("openpilot connection ",)),
  "openpilot/system/ui/tici_setup.py": ("comma's installer, which does install upstream openpilot", None),
  "openpilot/system/ui/mici_setup.py": ("comma's installer, which does install upstream openpilot", None),
  "openpilot/selfdrive/ui/layouts/settings/firehose.py": ("about training upstream openpilot, never shown without comma's servers", None),
  "openpilot/selfdrive/ui/mici/layouts/settings/firehose.py": ("about training upstream openpilot, never shown without comma's servers", None),
  "openpilot/selfdrive/ui/widgets/setup.py": ("about training upstream openpilot, never shown without comma's servers",
                                              ("Maximize your training data uploads to improve openpilot's driving models.",)),
  "openpilot/selfdrive/ui/mici/layouts/onboarding.py": ("about training upstream openpilot, never shown without comma's servers",
                                                        ("Sharing your data with comma helps improve openpilot for everyone.",)),
  "openpilot/selfdrive/ui/layouts/training_guide.py": (
    "says what it is a fork of", ("WhiskersPilot is a fork of openpilot. To read more about openpilot, visit github.com/commaai/openpilot.",)),
  "openpilot/system/tombstoned.py": ("the package name in crash reports", None),
}


def old_name(text: str) -> bool:
  text = URL.sub("", text)
  return any(not UPSTREAM.search(text[:m.start()]) for m in NAME.finditer(text))


def strings(source: str) -> Iterator[tuple[int, str]]:
  """Every string in the code that isn't a docstring."""
  tree = ast.parse(source)
  docstrings = {id(node.body[0].value) for node in ast.walk(tree)
                if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body and isinstance(node.body[0], ast.Expr)}
  for node in ast.walk(tree):
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
      yield node.lineno, node.value


def python_files() -> list[Path]:
  return [f for f in sorted(CODE.rglob("*.py")) if not SKIPPED.search(f.relative_to(ROOT).as_posix())]


class TestBranding(unittest.TestCase):
  def test_what_counts(self):
    for text in ("openpilot Unavailable", "Enable openpilot", "OpenPilot", "uses openpilot.", "openpilotを有効化", "read openpilot's terms", "openpilot"):
      assert old_name(text), text
    for text in ("OpenpilotEnabledToggle", "openpilotLongitudinalControl", "/data/openpilot", "openpilot/common", "openpilot.common.params",
                 "launch_openpilot.sh", "https://github.com/commaai/openpilot", "visit github.com/commaai/openpilot.",
                 "X-openpilot-serial", "stock openpilot uploads it", "WhiskersPilot"):
      assert not old_name(text), text

  def test_code(self):
    found, used = [], set()
    files = python_files()
    assert len(files) > 200, "the scan doesn't see the code"
    for file in files:
      path = file.relative_to(ROOT).as_posix()
      allowed = ALLOWED.get(path, ("", ()))[1]
      for line, text in strings(file.read_text()):
        if old_name(text):
          if allowed is None or text in allowed:
            used.add((path, text if allowed else None))
          else:
            found.append(f"{path}:{line}: {text[:120]!r}")
    assert not found, "say WhiskersPilot, or explain it in ALLOWED:\n" + "\n".join(found)
    expected = {(path, text) for path, (_, texts) in ALLOWED.items() for text in (texts or (None,))}
    assert used == expected, f"no longer there, remove from ALLOWED: {expected - used}"

  def test_alerts_phone_page_and_device_messages(self):
    texts = [f"{key}: {alert['text']}" for key, alert in json.loads((CODE / "selfdrive/selfdrived/alerts_offroad.json").read_text()).items()]
    texts += (CODE / "whiskers/navweb.html").read_text().splitlines()
    texts += [line for line in (CODE / "tools/whiskers/device_agent.sh").read_text().splitlines() if re.match(r"\s*(?:say|echo|print|fail)\b", line)]
    assert not [text for text in texts if old_name(text)]

  def test_translations(self):
    allowed = [text for _, texts in ALLOWED.values() for text in texts or ()]
    files = sorted(TRANSLATIONS.glob("app*.po*"))
    assert len(files) > 10
    for file in files:
      for block in file.read_text().split("\n\n"):
        text = "\n".join(line for line in block.splitlines() if not line.startswith("#"))
        assert not old_name(text) or any(a in text for a in allowed), f"{file.name}: {text}"

  def test_translations_follow_the_code(self):
    """A string renamed only in the code would silently lose its translations."""
    files = [f for folder in ("system/ui", "selfdrive/ui") for f in sorted((CODE / folder).rglob("*.py"))]
    in_code = "\0".join(text for file in files for _, text in strings(file.read_text()))
    ids = re.findall(r'^msgid "(.*WhiskersPilot.*)"$', (TRANSLATIONS / "app.pot").read_text(), re.MULTILINE)
    assert len(ids) > 10
    for msgid in ids:
      assert msgid.replace('\\"', '"') in in_code, msgid

  def test_no_capital_p(self):
    """Not even in a comment: the project never spelled it that way."""
    me = Path(__file__).resolve()
    files = [f for pattern in ("*.py", "*.cc", "*.h", "*.sh", "*.html", "*.json") for f in CODE.rglob(pattern) if f.resolve() != me]
    assert not [str(f) for f in files if re.search(r"\bOpenPilot\b", f.read_text(errors="replace"))]


if __name__ == "__main__":
  unittest.main()
