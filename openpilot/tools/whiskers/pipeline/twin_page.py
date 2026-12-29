"""The ways that come back, one at a time on a chart: how fast, against the limit, and what is where. One local file, without coordinates."""

from __future__ import annotations

import html
import json

STYLE = """
:root{color-scheme:light;--page:#f6f6f6;--card:#fff;--ink:#191919;--soft:#666;--line:#e2e2e2;--usual:#257de0}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--page:#111;--card:#191919;--ink:#efefef;--soft:#9c9c9c;--line:#333;--usual:#338ced}}
*{box-sizing:border-box}body{font:15px/1.45 system-ui,sans-serif;margin:0;background:var(--page);color:var(--ink)}
main{max-width:76rem;margin:0 auto;padding:1.5rem 1rem 3rem}h1{font-size:1.5rem;margin:0 0 .25rem}h2{font-size:1.1rem;margin:0}
p{margin:.25rem 0;color:var(--soft)}.bar{display:flex;flex-wrap:wrap;gap:1rem;align-items:center;margin:1.25rem 0}
select{font:inherit;padding:.4rem .6rem;max-width:100%;color:inherit;background:var(--card);border:1px solid var(--line);border-radius:6px}
label{display:flex;gap:.4rem;align-items:center}section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:1rem;margin-bottom:1rem}
.scroll{overflow-x:auto;position:relative}svg{display:block;min-width:640px;width:100%}text{fill:var(--soft);font-size:12px}
.key{display:flex;flex-wrap:wrap;gap:.25rem 1.25rem;color:var(--soft);font-size:13px;margin:.5rem 0}.key svg{display:inline;min-width:0;width:22px;height:12px}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}td,th{text-align:left;padding:.35rem .6rem;border-bottom:1px solid var(--line);
vertical-align:top}th{color:var(--soft);font-weight:500}#tip{position:fixed;pointer-events:none;background:var(--card);border:1px solid var(--line);
border-radius:8px;padding:.45rem .65rem;font-size:13px;box-shadow:0 2px 10px #0003;max-width:20rem;display:none;z-index:2}#tip b{font-weight:600}
pre{white-space:pre-wrap;font:13px/1.5 ui-monospace,monospace;color:var(--soft);margin:0}
"""

SCRIPT = r"""
const data = JSON.parse(document.getElementById('data').textContent), $ = id => document.getElementById(id), tip = $('tip');
const ROWS = [['Stops', i => /stop|map: (stop|traffic|yield)/.test(i.what)], ['Curves', i => /curve|turn/.test(i.what)],
              ['Rough road', i => i.what == 'rough road'], ['Slow or helped', i => /is slow|helps/.test(i.what)]];
const el = (name, at = {}, text) => {
  const e = document.createElementNS('http://www.w3.org/2000/svg', name);
  for (const k in at) e.setAttribute(k, at[k]);
  if (text != null) e.textContent = text;
  return e;
};
const far = m => (Math.max(m, 0) / 1609.344).toFixed(m < 16093 ? 2 : 1) + ' mi';
const learned = i => i.seen.state == 'learned';
const drives = s => s.of ? `${s.times} of ${s.of} drive${s.of > 1 ? 's' : ''}` + (s.days ? `, ${s.days} day${s.days > 1 ? 's' : ''}` : '') : 'no drive yet';
function about(i) {
  const out = [];
  if (i.usual_mph != null) out.push(`usually ${i.usual_mph} mph` + (i.by_hand_mph != null ? `, ${i.by_hand_mph} by hand` : ''));
  if (i.radius_m) out.push(`${i.degrees > 0 ? 'right' : 'left'}, ${i.radius_m} m radius`);
  if (i.cuts) out.push(`cut the inside ${i.cut} of ${i.steered} times`);
  if (i.stood_s != null) out.push(`stands ${i.stood_s} s`);
  if (i.spread_m != null && i.seen.times > 1) out.push(`line within ${i.spread_m} m`);
  if (i.drove_on) out.push(`${i.drove_on} drove on`);
  if (i.length_m) out.push(`${i.length_m} m long`);
  return out.join(', ');
}
function show(e, title, lines) {
  tip.replaceChildren();
  const b = document.createElement('b'); b.textContent = title; tip.append(b);
  for (const l of lines.filter(Boolean)) { const d = document.createElement('div'); d.textContent = l; tip.append(d); }
  tip.style.display = 'block';
  const r = tip.getBoundingClientRect();
  tip.style.left = Math.min(e.clientX + 14, innerWidth - r.width - 8) + 'px';
  tip.style.top = Math.max(e.clientY - r.height - 12, 8) + 'px';
}
function chart(r, items) {
  const W = 1100, L = 96, R = 16, H = 220, T = 12, ROW = 30, c = r.chart, end = Math.max(...c.m, 1);
  const speeds = [...c.usual, ...c.limit, 30].filter(v => v != null), top = Math.ceil(Math.max(...speeds) / 10) * 10;
  const x = m => L + m / end * (W - L - R), y = v => T + H - v / top * H, low = T + H + 24;
  const svg = el('svg', {viewBox: `0 0 ${W} ${low + ROWS.length * ROW + 8}`, role: 'img', 'aria-label': 'Speed and places along the way'});
  for (let v = 0; v <= top; v += top > 40 ? 20 : 10) {
    svg.append(el('line', {x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: 'var(--line)'}),
               el('text', {x: L - 8, y: y(v) + 4, 'text-anchor': 'end'}, v ? v : '0 mph'));
  }
  const step = [.1, .25, .5, 1, 2, 5, 10, 20].find(s => end / 1609.344 / s <= 10) || 50;
  for (let mi = 0; mi * 1609.344 <= end; mi += step)
    svg.append(el('text', {x: x(mi * 1609.344), y: T + H + 16, 'text-anchor': 'middle'}, mi ? +mi.toFixed(2) : '0 mi'));
  const path = (values, flat) => {
    let d = '', on = false;
    values.forEach((v, i) => {
      if (v == null) { on = false; return; }
      const px = x(c.m[i]).toFixed(1), py = y(v).toFixed(1);
      d += !on ? `M${px} ${py}` : flat ? `H${px}V${py}` : `L${px} ${py}`;
      on = true;
    });
    return d;
  };
  svg.append(el('path', {d: path(c.limit, true), fill: 'none', stroke: 'var(--soft)', 'stroke-width': 1.5, 'stroke-dasharray': '6 4'}),
             el('path', {d: path(c.usual), fill: 'none', stroke: 'var(--usual)', 'stroke-width': 2, 'stroke-linejoin': 'round'}));
  const cross = el('line', {y1: T, y2: low + ROWS.length * ROW, stroke: 'var(--soft)', visibility: 'hidden'});
  svg.append(cross);
  const cover = el('rect', {x: L, y: T, width: W - L - R, height: H, fill: 'transparent'});
  cover.addEventListener('pointermove', e => {
    const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(svg.getScreenCTM().inverse()), m = (p.x - L) / (W - L - R) * end;
    let i = 0; c.m.forEach((v, k) => { if (Math.abs(v - m) < Math.abs(c.m[i] - m)) i = k; });
    cross.setAttribute('x1', x(c.m[i])); cross.setAttribute('x2', x(c.m[i])); cross.setAttribute('visibility', 'visible');
    show(e, far(c.m[i]), [c.usual[i] != null && `usually ${c.usual[i]} mph`, c.limit[i] != null && `limit on the map ${c.limit[i]} mph`,
                          c.set[i] != null && `set speed ${c.set[i]} mph`, `${c.drives[i]} drive${c.drives[i] == 1 ? '' : 's'}`]);
  });
  cover.addEventListener('pointerleave', () => { cross.setAttribute('visibility', 'hidden'); tip.style.display = 'none'; });
  svg.append(cover);
  ROWS.forEach(([name, mine], k) => {
    const mid = low + ROW * k + ROW / 2;
    svg.append(el('text', {x: L - 8, y: mid + 4, 'text-anchor': 'end'}, name), el('line', {x1: L, x2: W - R, y1: mid, y2: mid, stroke: 'var(--line)'}));
    for (const i of items.filter(mine)) {
      const g = el('g', {tabindex: 0}), only = !i.seen.times;
      g.append(el('circle', {cx: x(i.m), cy: mid, r: 12, fill: 'transparent'}));
      const look = {fill: learned(i) ? 'var(--ink)' : 'var(--card)', stroke: only ? 'var(--soft)' : 'var(--ink)', 'stroke-width': 2};
      g.append(only ? el('path', {d: `M${x(i.m) - 5} ${mid - 5}l10 10m0 -10l-10 10`, ...look}) : el('circle', {cx: x(i.m), cy: mid, r: 5, ...look}));
      const tell = e => {
        const box = g.getBoundingClientRect(), at = e.clientX ? e : {clientX: box.x, clientY: box.y};
        show(at, `${i.what}, ${far(i.m)}`, [`${i.seen.state}: ${drives(i.seen)}`, about(i), i.map && !only && 'the map has one too']);
      };
      g.addEventListener('pointermove', tell); g.addEventListener('focus', tell);
      for (const off of ['pointerleave', 'blur']) g.addEventListener(off, () => tip.style.display = 'none');
      svg.append(g);
    }
  });
  return svg;
}
function draw() {
  const r = data[$('way').value];
  if (!r) return;
  const items = r.items.filter(i => !$('sure').checked || learned(i));
  $('title').textContent = `${r.from} to ${r.to}`;
  $('facts').textContent = `${r.state}: ${r.drives} drive${r.drives > 1 ? 's' : ''} on ${r.days} day${r.days > 1 ? 's' : ''}, ${far(r.km * 1000)}, ` +
    `${far(r.known_again_km * 1000)} of it driven more than once. Drivers: ${Object.entries(r.drivers).map(([k, n]) => `${k} ${n}`).join(', ')}`;
  $('chart').replaceChildren(chart(r, items));
  $('rows').replaceChildren(...items.map(i => {
    const tr = document.createElement('tr');
    const map = {stopSign: 'stop sign', signal: 'traffic light', yield: 'yield sign', railroad: 'railroad crossing'}[i.map] || '';
    for (const v of [far(i.m), i.what, `${i.seen.state} (${drives(i.seen)})`, map, about(i)]) {
      const td = document.createElement('td'); td.textContent = v; tr.append(td);
    }
    return tr;
  }));
}
data.forEach((r, i) => $('way').append(new Option(`${r.from} to ${r.to} (${r.drives}x)`, i)));
$('way').onchange = $('sure').onchange = draw;
draw();
"""


def page(found: list[dict], summary: list[str]) -> str:
  data = json.dumps(found, separators=(",", ":")).replace("<", "\\u003c")
  body = """
<div class=bar><label>Way <select id=way></select></label><label><input type=checkbox id=sure> Only what is learned</label></div>
<section><h2 id=title></h2><p id=facts></p><div class=key>
<span><svg><path d="M0 6h22" stroke="var(--usual)" stroke-width=2 /></svg> usual speed without a car ahead</span>
<span><svg><path d="M0 6h22" stroke="var(--soft)" stroke-width=1.5 stroke-dasharray="6 4"/></svg> limit on the map</span>
<span><svg><circle cx=11 cy=6 r=4.5 fill="var(--ink)" stroke="var(--ink)" stroke-width=2 /></svg> learned: three drives on two days</span>
<span><svg><circle cx=11 cy=6 r=4.5 fill="var(--card)" stroke="var(--ink)" stroke-width=2 /></svg> seen, not learned yet</span>
<span><svg><path d="M7 2l8 8m0 -8l-8 8" stroke="var(--soft)" stroke-width=2 /></svg> only on the map</span></div>
<div class=scroll id=chart></div></section>
<section><h2>Everything along it</h2><div class=scroll><table><thead><tr><th>At<th>What<th>What the drives show<th>What the map says<th>Details</thead>
<tbody id=rows></tbody></table></div></section>""" if found else "<section>No way was driven from start to end yet.</section>"
  return (
    "<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width'><title>Roads you drive</title>"
    + f"<style>{STYLE}</style><main>"
    + "<h1>Roads you drive</h1><p>What the drives have in common, beside what the map says. Only on this computer.</p>"
    + body
    + f"<section><h2>All roads</h2><pre>{html.escape(chr(10).join(summary))}</pre></section></main><div id=tip role=status></div>"
    + (f"<script type=application/json id=data>{data}</script><script>{SCRIPT}</script>" if found else "")
    + "</html>"
  )
