#!/usr/bin/env python3
"""Writes docs/whiskerspilot/FEATURES.md from openpilot/whiskers/features.py. Runs anywhere, also on Windows.

  python openpilot/tools/whiskers/feature_table.py
"""
from pathlib import Path

from openpilot.whiskers.features import FEATURES, Feature, Place, new, of

DOC = Path(__file__).parents[3] / "docs/whiskerspilot/FEATURES.md"
INTRO = """# Every switch

Written by `openpilot/tools/whiskers/feature_table.py` from `openpilot/whiskers/features.py`: don't edit it here. These are the features with a plain
switch in Settings, Whiskers. The driving model, driver monitoring, lane changes, the tight turn warning, Stronger Emergency Braking, the brake test and
comma's servers have rows of their own there.

"Driven with" says whether the car has gone at least 25 km with it on while WhiskersPilot was driving. Before that it has only been tested off the road.
It doesn't say that it worked every time, and some wait for something rare. Settings calls the others new.
"""


def shown(feature: Feature, value) -> str:
  if feature.choices:
    return dict(feature.choices)[value]
  return "On" if value else "Off"


def text() -> str:
  parts = [INTRO]
  for place in Place:
    parts.append(f"\n## {place.capitalize()}\n\n| Feature | What it does | Default | Driven with | Param |\n|---|---|---|---|---|\n")
    for feature in of(place):
      tried = "Waiting: " + feature.waits_for if feature.waits_for else "No" if new(feature) else "Yes" if feature.untried else "Doesn't matter"
      parts.append(f"| {feature.title} | {feature.description} | {shown(feature, feature.default)} | {tried} | `{feature.param}` |\n")
  return "".join(parts)


if __name__ == "__main__":
  DOC.write_text(text(), encoding="utf-8", newline="\n")
  print(f"{len(FEATURES)} features in {DOC}")
