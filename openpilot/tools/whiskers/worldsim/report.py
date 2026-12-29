"""Results as one page to open in a browser: what passed, why not, films and curves. It needs nothing from the internet."""
from __future__ import annotations

import html
import json
import math
from pathlib import Path

import numpy as np

from openpilot.tools.whiskers.worldsim.judge import FRONT, summary
from openpilot.tools.whiskers.worldsim.scenario import MPH

WORDS = {"pass": ("✓", "Passed"), "fail": ("✕", "Failed"), "doubtful": ("?", "In doubt"), "broken": ("!", "Didn't run")}
MOST_POINTS = 160
NUMBERS = (("closest_m", "Closest", "m"), ("beside_least_m", "Least room beside", "m"),
           ("least_ttc_s", "Least time to a collision", "s"), ("hardest_brake", "Hardest braking", "m/s²"),
           ("jerk_95", "Jerk, 95%", "m/s³"),
           ("off_middle_most_m", "Farthest from the lane's middle", "m"), ("line_least_m", "Nearest to a line", "m"),
           ("side_accel_most", "Most sideways", "m/s²"),
           ("lataccel_cost", "Steering cost", ""), ("jerk_cost", "Sideways jerk cost", ""), ("distance_m", "Driven", "m"), ("mean_mph", "Mean speed", "mph"))


def _beside(name: str) -> str:
  return Path(__file__).with_name(name).read_text(encoding="utf-8")


def _values(y: np.ndarray, digits: int = 2) -> list[float | None]:
  return [round(float(v), digits) if math.isfinite(v) else None for v in y]


def curves(trace: Path) -> dict:
  with np.load(trace) as f:
    r = {k: f[k] for k in f.files}
  pick = np.unique(np.linspace(0, len(r["t"]) - 1, min(len(r["t"]), MOST_POINTS)).astype(int))
  r = {k: v[pick] for k, v in r.items()}
  charts = [
    {"name": "Speed", "unit": "mph", "include": [0], "least": 10, "series": [{"name": "speed", "y": _values(r["v"] / MPH, 1)}]},
    {"name": "Acceleration", "unit": "m/s²", "include": [0], "least": 2,
     "series": [{"name": "the car's", "y": _values(r["a"])}, {"name": "asked for", "y": _values(r["target"])}]},
    {"name": "Distance to the line", "unit": "m", "include": [0], "least": 1,
     "series": [{"name": "to the nearer line", "y": _values(np.minimum(r["line_left"], r["line_right"]))}]}]
  gap = np.where((r["gap"] < 160) & (r["gap"] >= 0), r["gap"], np.nan)
  if np.isfinite(gap).any():
    sight = np.where((r["lead_p"] > 0.5) & (r["lead_x"] < 200), r["lead_x"] - FRONT, np.nan)
    charts.insert(1, {"name": "Distance to what is ahead", "unit": "m", "include": [0], "least": 10,
                      "series": [{"name": "really", "y": _values(gap, 1)}, {"name": "as the driving model sees it", "y": _values(sight, 1)}]})
  return {"t": _values(r["t"]), "charts": charts}


def load(folder: Path) -> list[dict]:
  """The results in a folder, in the order they were asked for. Of a suite that several computers shared: the folder with their folders in it."""
  whole = folder / "results.json"
  if whole.is_file():
    return json.loads(whole.read_text(encoding="utf-8"))["runs"]
  shares = sorted(p.parent for p in folder.glob("*/results.json"))
  if shares:
    return [r | {k: f"{share.name}/{r[k]}" for k in ("video", "trace") if r.get(k)} for share in shares for r in load(share)]
  return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))]


def write(folder: Path) -> Path:
  runs = load(folder)
  if not runs:
    raise ValueError(f"no results in {folder}")
  total, e = summary(runs), html.escape
  data, parts = {}, []
  rows = []
  for i, r in enumerate(runs):
    sign, word = WORDS[r["verdict"]]
    m = r["metrics"]
    verdict = f'<span class="verdict {r["verdict"]}">{sign} {word}</span>'
    why = "; ".join(r["why"]) or "; ".join(f"{s['kind']}: {s['result']}" for s in m.get("stops", []))
    rows.append(f'<tr><td>{verdict}</td><td><a href="#r{i}">{e(r["name"])}</a></td><td>{e(why)}</td></tr>')
    card = [f'<section class="run" id="r{i}"><h2>{e(r["name"])}</h2><p>{verdict} {e(why)}</p>']
    about = r["scenario"].get("about")
    if about:
      card.append(f'<p class="soft">{e(about)}</p>')
    if r.get("video"):
      card.append(f'<video id="film-{i}" src="{e(r["video"])}" controls preload="metadata" playsinline></video>')
    if r.get("trace") and (folder / r["trace"]).is_file():
      data[i] = curves(folder / r["trace"])
      charts = [f'<div class="chart" data-run="{i}" data-chart="{k}"><h3>{e(c["name"])}, {e(c["unit"])}</h3><div class="legend"></div></div>'
                for k, c in enumerate(data[i]["charts"])]
      card.append(f'<div class="charts">{"".join(charts)}</div>')
    numbers = "".join(f"<tr><th>{e(label)}</th><td>{m[key]} {unit}</td></tr>" for key, label, unit in NUMBERS if m.get(key) is not None)
    seen = m.get("seen")
    if seen:
      first = f"from {seen['first_m']} m" if seen["first_m"] is not None else "never"
      numbers += f"<tr><th>The driving model saw {e(str(seen['of']))}</th><td>{first}, {seen['share']:.0%} of the time</td></tr>"
    happened = "".join(f"<tr><th>{x['t']:.1f} s</th><td>{e(x['text'])}</td></tr>" for x in r["events"])
    again = e(json.dumps(r["scenario"], ensure_ascii=False))
    card.append(f"<details><summary>All numbers</summary><table>{numbers}</table></details>")
    if happened:
      card.append(f"<details><summary>What happened when</summary><table>{happened}</table></details>")
    card.append(f"<details><summary>The scenario</summary><code>{again}</code></details></section>")
    parts.append("".join(card))
  per = f"{total['km_per_incident']}" if total["km_per_incident"] is not None else "none"
  odd = [("didn't run", total["broken"])] if total["broken"] else []
  tiles = "".join(f'<div class="tile"><b>{v}</b><span class="soft">{k}</span></div>' for k, v in (
    ("passed", total["pass"]), ("failed", total["fail"]), ("in doubt", total["doubtful"]), *odd, ("km driven", total["km"]), ("km per incident", per)))
  soft = next((r["software"] for r in runs if r.get("software")), {})
  origin = f"Commit {soft.get('commit') or 'unknown'}, model {soft.get('model', '')} {soft.get('model_sha256', '')}." if soft else ""
  page = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>WhiskersSim: {e(folder.name)}</title>
<style>{_beside("report.css")}</style></head><body class="viz-root"><main><h1>WhiskersSim</h1>
<p class="soft">{e(folder.name)}. {e(origin)} A simulation: it finds problems, it doesn't show that something is safe on the road.</p>
<div class="tiles">{tiles}</div>
<div class="list"><table><tr><th>Result</th><th>Scenario</th><th>Why</th></tr>{''.join(rows)}</table></div>{''.join(parts)}</main>
<script>const RUNS={json.dumps(data).replace("</", "<" + chr(92) + "/")};{_beside("report.js")}</script></body></html>"""
  path = folder / "index.html"
  path.write_text(page, encoding="utf-8")
  return path


def table(trace: Path, every: float = 0.5) -> str:
  """A run in rows, to read what led to what."""
  with np.load(trace) as f:
    r = {k: f[k] for k in f.files}
  step = max(round(every / max(float(r["t"][1] - r["t"][0]), 0.01)), 1) if len(r["t"]) > 1 else 1
  out = ["    s   mph     a  asks model | ahead m  model sees m  mph  sure | off mid  line  curve 1/km  from   slowed by"]
  for i in [*range(0, len(r["t"]), step), len(r["t"]) - 1]:
    x = {k: v[i] for k, v in r.items()}
    gap = f"{x['gap']:7.1f}" if math.isfinite(x["gap"]) else "      -"
    car = f"{x['t']:5.1f} {x['v'] / MPH:5.1f} {x['a']:5.2f} {x['target']:5.2f} {x['model_accel']:5.2f}"
    sees = f"{gap} {x['lead_x'] - FRONT:10.1f} {x['lead_v'] / MPH:6.1f} {x['lead_p']:5.0%}"
    lane = f"{x['d']:7.2f} {min(x['line_left'], x['line_right']):5.2f} {x['curvature'] * 1e3:8.1f}"
    out.append(f"{car} | {sees} | {lane}     {x['source']:6} {x['slowed_by']}" + (" WARNS" if x["warning"] else "") + (" stop" if x["should_stop"] else ""))
  return "\n".join(out)


COMPARED = (("closest_m", 0.5, 1), ("beside_least_m", 0.1, 1), ("least_ttc_s", 0.2, 1), ("hardest_brake", 0.2, -1), ("jerk_95", 0.2, -1),
            ("off_middle_mean_m", 0.03, -1),
            ("line_least_m", 0.05, 1), ("lataccel_cost", 0.2, -1), ("jerk_cost", 1.0, -1))


def compare(a: Path, b: Path) -> str:
  """What changed between two folders of the same scenarios, worst first."""
  one, two = ({r["name"]: r for r in load(x) if r["verdict"] != "broken"} for x in (a, b))
  order = {"fail": 0, "doubtful": 1, "pass": 2}
  lines, better, worse = [], 0, 0
  for name in (n for n in one if n in two):
    x, y = one[name], two[name]
    step = order[y["verdict"]] - order[x["verdict"]]
    better, worse = better + (step > 0), worse + (step < 0)
    changes = [f"{key} {p:g} -> {q:g} ({'better' if (q - p) * way > 0 else 'worse'})" for key, least, way in COMPARED
               if (p := x["metrics"].get(key)) is not None and (q := y["metrics"].get(key)) is not None and abs(q - p) >= least]
    if step or changes:
      verdicts = x["verdict"] if not step else f"{x['verdict']} -> {y['verdict']}"
      lines.append((step, f"{verdicts:18} {name}: {', '.join(changes) or '; '.join(y['why'])}"))
  lines.sort(key=lambda v: v[0])
  missing = [n for n in one if n not in two] + [n for n in two if n not in one]
  head = f"{len(set(one) & set(two))} scenarios in both: {better} got better, {worse} got worse"
  return "\n".join([head, *(t for _, t in lines), *([f"only in one of them: {', '.join(missing)}"] if missing else [])])
