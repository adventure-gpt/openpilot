#!/usr/bin/env python3
# ruff: noqa: E501
"""What the measurements found, summed up.  python findings.py OUT [notes name part]   Without a connection, what can't be loaded is expected."""
import collections
import json
import re
import sys
from pathlib import Path

seen: dict = collections.defaultdict(list)
for path in sorted(Path(sys.argv[1]).glob("notes-*" + (sys.argv[2] + "*" if len(sys.argv) > 2 else "") + ".json")):
  for look in json.loads(path.read_text(encoding="utf-8")):
    away = "offline" in look["state"] or "pc-off" in look["state"]
    where = f"{look['engine'][:2]}{look['screen']}"
    for f in look["found"]:
      seen[(f["kind"], re.sub(r"\d+", "#", f["what"])[:46], f["where"][-64:])].append((look["state"], where, f["more"][:56]))
    for said in look["said"]:
      if not (away and re.search("DISCONNECTED|ERR_FAILED|INTERNET|offline", said)) and "Cross-Origin" not in said and "Refused to apply a stylesheet" not in said:
        seen[("said", re.sub(r"[0-9a-f]{8}--\w{10}|\d+", "#", said)[:120], "")].append((look["state"], where, ""))
for key, places in sorted(seen.items()):
  states = sorted({p[0] for p in places})
  print(" | ".join(key), f"x{len(places)}", places[0][2], "screens:", ",".join(sorted({p[1] for p in places})), "states:", ", ".join(states[:4]) + (" ..." if len(states) > 4 else ""))
