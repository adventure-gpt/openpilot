#!/usr/bin/env python3
# ruff: noqa: E501
"""The pass and fail matrix out of what the walks noted.  python matrix.py OUT TITLE [part of the notes' names]

A cell says how many looks there were. FAIL: a step wasn't reached and no later walk of the same size got through it.
flaw: every step was reached, but audit.js found something there that is never right. Its other kinds need a person's eye: findings.py lists them.
"""
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ORDER = ("320", "375", "390", "414", "430", "app375", "app393", "appland812", "land844", "appland852", "768", "1100", "1280", "1440", "1920")
NEVER_RIGHT = {"sideways", "contrast", "touching", "broken", "raw", "zoom", "unnamed"}
AREAS = (  # what a look's name begins with, and which part of the site that is; the first that fits
  ("PC off, busy or slow", r"pc-|busy|drives-loading|.*-off(-|$)"), ("Shared link, for a stranger", r"visitor|upright|link-never-was"), ("Shared links, for the owner", r"links|link-|make_link|create"), ("Video editor", r"edit|peek"), ("Video formats", r"format"),
  ("Passkeys", r"(agents-)?passkey|agents_passkeys"), ("After an update", r"update-|version-"), ("Sign-in", r"login"), ("No drives yet", r"empty"), ("Without a connection", r"offline"),
  ("Archive", r"archive"), ("Drive, playing, cameras", r"drive-|drive$|dialog|long-name"), ("Drives", r"drives"), ("Status", r"status"), ("Account", r"account"),
  ("Sessions", r"sessions"), ("Chat", r"chat|raw-"), ("Branches, tests, plans", r"branches|tests|plans|others"), ("Search", r"search"), ("Accessibility (axe)", r"axe"), ("Other", r"(?!)"))


def area(state: str) -> str:
  return next((name for name, begins in AREAS if re.match(begins, state)), "Other")


def main() -> None:
  looks: dict[tuple[str, str, str], dict[str, float]] = defaultdict(dict)
  flaws: dict[tuple[str, str, str], dict[str, set[str]]] = defaultdict(dict)
  for path in sorted(Path(sys.argv[1]).glob("notes-*" + (sys.argv[3] + "*" if len(sys.argv) > 3 else "") + ".json"), key=lambda p: p.stat().st_mtime):
    for look in json.loads(path.read_text(encoding="utf-8")):
      key = area(look["state"]), look["engine"], look["screen"]
      looks[key][look["state"]] = path.stat().st_mtime
      flaws[key][look["state"]] = {f["kind"] for f in look.get("found", [])} & NEVER_RIGHT  # the last look counts
  screens = [s for s in ORDER if any(k[2] == s for k in looks)]
  print(f"### {sys.argv[2]}\n\n| | " + " | ".join(screens) + " |\n|---|" + "---|" * len(screens))
  for name in dict.fromkeys(n for n, _ in AREAS):
    for engine in ("webkit", "chrome"):
      cells = []
      for s in screens:
        seen = looks.get((name, engine, s), {})
        if name == "Other" and seen:
          print("no area for:", *seen, file=sys.stderr)
        stuck = [k for k, at in seen.items() if "NOT-REACHED" in k and not any(t > at for o, t in seen.items() if "NOT-REACHED" not in o)]
        good = sum("NOT-REACHED" not in k for k in seen)
        wrong = sorted(set().union(*flaws.get((name, engine, s), {}).values()))
        cells.append(f"**FAIL** ({good})" if stuck else f"flaw: {', '.join(wrong)} ({good})" if wrong else f"pass ({good})" if good else "")
      if any(cells):
        print(f"| {name}, {'WebKit' if engine == 'webkit' else 'Chromium'} | " + " | ".join(cells) + " |")
  print()


if __name__ == "__main__":
  main()
