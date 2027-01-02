"use strict";
// The Hardware page: the engineering projects, their parts and what they cost. It uses what ops.js has, which is loaded after it.

const SVG = "http://www.w3.org/2000/svg";
const GEAR_TOPICS = {computer: "Computer and storage", cameras: "Cameras", radar: "Radar box", sensors: "Other sensors and weather", steering: "Steering", panda: "Panda", together: "All together"};
const GEAR_STATE = {hold: "Not ordered", later: "Later, if at all", approved: "Approved, no parts needed", done: "Plan done"};
let gear = null, gearSign = "", gearTopic = "", mapView = "parts";
let chosen = null;  // the parts that are being added up. Nothing is ordered by it

function svg(tag, props = {}, ...children) {
  const node = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(props)) if (v !== "" && v !== undefined) node.setAttribute(k, v);
  node.append(...children.flat().filter(Boolean));
  return node;
}

async function loadGear() {
  let got;
  try { got = await get("/api/hardware"); } catch (e) { got = gear && !(gear instanceof Error) ? gear : e; }
  const sign = got instanceof Error ? got.message : JSON.stringify(got);
  gear = got;
  if (sign === gearSign) return;
  gearSign = sign;
  if (!(gear instanceof Error) && !chosen) {
    let kept = null;
    try { kept = JSON.parse(localStorage.getItem("gear")); } catch { /* then the usual ones */ }
    chosen = new Set((kept instanceof Array ? kept : gear.sets[2][1]).filter((id) => gear.parts[id]));
  }
  if (at.page === "hardware") draw(true);
}

// *** money ***

const dollars = (n) => `$${Math.round(n).toLocaleString("en-US")}`;
const lineSum = (l, k) => (l[k] || 0) * l.qty;
const sums = (ids) => Object.fromEntries(["low", "expected", "high"].map((k) => [k, ids.reduce((all_, id) => all_ + gear.parts[id].lines.reduce((s, l) => s + lineSum(l, k), 0), 0)]));
const span = (s) => dollars(s.low) === dollars(s.high) ? "one price known" : `${dollars(s.low)} to ${dollars(s.high)}`;

// From the lowest to the highest, with a mark at what is expected. All of them on one scale, so that they can be compared
function range(s, most) {
  const box = el("div", {className: "range", role: "img", "aria-label": `Expected ${dollars(s.expected)}, ${span(s)}`}), bar = el("i"), mark = el("b");
  const at_ = (n) => `${100 * n / most}%`;
  bar.style.left = at_(s.low);
  bar.style.width = `max(4px, ${at_(s.high - s.low)})`;
  mark.style.left = at_(s.expected);
  box.append(bar, mark);
  return box;
}

function bill(ids, words = "") {
  const lines_ = ids.flatMap((id) => gear.parts[id].lines), s = sums(ids);
  const cell = (l, k) => l[k] === null ? "no price yet" : dollars(lineSum(l, k));
  return el("div", {className: "table bill"}, el("table", {}, el("tr", {}, ...["Part", "Where", "How many", "Low", "Expected", "High"].map((h) => el("th", {}, h))),
    ...lines_.map((l) => el("tr", {}, el("td", {}, l.link ? link(l.link, l.item) : marked(l.item, words), el("div", {className: "meta"}, l.basis)), el("td", {"data-name": "Where"}, l.shop),
      el("td", {"data-name": "How many", className: "n"}, String(l.qty)), ...["low", "expected", "high"].map((k) => el("td", {"data-name": k[0].toUpperCase() + k.slice(1), className: `n ${k}`}, cell(l, k))))),
    el("tr", {className: "sum"}, el("td", {}, lines_.some((l) => l.expected === null) ? "Together, without what has no price yet" : "Together"), el("td", {}), el("td", {}), ...["low", "expected", "high"].map((k) => el("td", {"data-name": k[0].toUpperCase() + k.slice(1), className: `n ${k}`}, dollars(s[k]))))));
}

// *** putting it together: what is chosen shows on the car and in the sum ***

const met = (need) => need.split("|").some((id) => chosen.has(id));
function choose(id) {
  const p = gear.parts[id];
  if (chosen.has(id)) {
    chosen.delete(id);
    for (let more = true; more;) {  // what needs it goes too
      const lost = [...chosen].filter((o) => (gear.parts[o].needs || []).some((n) => !met(n)));
      lost.forEach((o) => chosen.delete(o));
      more = lost.length > 0;
    }
    return;
  }
  for (const other of p.instead || []) chosen.delete(other);
  chosen.add(id);
  for (const need of p.needs || []) if (!met(need)) choose(need.split("|")[0]);
}

// Where things go, from above, in centimeters from the middle of the car: right and back are positive. The places are from the documents
const SPOTS = [
  {show: (c) => c.has("c4") || c.has("full"), at: [[-30, -247]], label: ["Nose camera"], side: -1, y: -262, wire: 1},
  {show: (c) => c.has("fenders"), at: [[-96, -115], [96, -115]], label: ["Fender cameras"], side: -1, y: -150, wire: 1},
  {show: (c) => c.has("c4") || c.has("full"), at: [[-100, -72], [100, -72]], label: ["Mirror cameras"], side: -1, y: -88, wire: 1},
  {show: (c) => c.has("c3"), at: [[-77, 105], [77, 105]], label: ["Side windows"], side: -1, y: 120, wire: 1},
  {show: (c) => c.has("c1") || c.has("full"), at: [[0, 108]], label: ["Rear window", "camera"], side: 1, y: 128, wire: 1},
  {show: (c) => c.has("c4") || c.has("full"), at: [[0, 247]], label: ["Tail camera"], side: 1, y: 258, wire: 1},
  {show: (c) => c.has("radar"), at: [[14, -228]], label: ["Radar box"], side: 1, y: -240, car: true},
  {show: (c) => c.has("thermal"), at: [[-34, -232]], label: ["Heat camera"], side: -1, y: -206, wire: 1},
  {show: (c) => c.has("corner"), at: [[-76, -222], [76, -222]], label: ["Corner radars"], side: 1, y: -196, wire: 1},
  {show: (c) => c.has("lidar"), at: [[0, -26]], label: ["LiDAR, on the roof"], side: -1, y: 74, wire: 1},
  {show: (c) => c.has("gps"), at: [[0, 82]], label: ["GPS antenna"], side: 1, y: 88},
];
function carMap() {
  const c = chosen, big = c.has("full"), box = c.has("jetson") || c.has("sealed") || big, hub = [40, 18], out = [];
  const label = (words, side, y, spot, kind) => {
    const x = side * 132;
    return svg("g", {class: kind}, svg("path", {class: "lead", d: `M${spot[0]} ${spot[1]}L${x - side * 6} ${y - 6}`}),
      ...words.map((w, i) => svg("text", {x, y: y + i * 26, "text-anchor": side < 0 ? "end" : "start"}, w)));
  };
  out.push(svg("path", {class: "body", d: "M-62 -240Q0 -262 62 -240Q90 -226 92 -190L93 190Q92 226 70 238Q0 252 -70 238Q-92 226 -93 190L-92 -190Q-90 -226 -62 -240Z"}),
    svg("path", {class: "glass", d: "M-72 -92Q0 -122 72 -92L60 -42Q0 -58 -60 -42Z"}), svg("path", {class: "glass", d: "M-60 106Q0 118 60 106L70 160Q0 176 -70 160Z"}),
    svg("path", {class: "glass", d: "M-79 -78L-68 -34L-68 98L-79 146ZM79 -78L68 -34L68 98L79 146Z"}), svg("path", {class: "body", d: "M-92 -84L-112 -72L-109 -58L-92 -64ZM92 -84L112 -72L109 -58L92 -64Z"}));
  const spots = SPOTS.filter((s) => s.show(c));
  if (box) {
    for (const s of spots.filter((s) => s.wire)) for (const [x, y] of s.at) out.push(svg("path", {class: "wire", d: `M${x} ${y}Q${x} ${hub[1]} ${hub[0]} ${hub[1]}`}));
    out.push(svg("path", {class: "wire cable", d: `M0 -52Q4 6 ${hub[0]} ${hub[1]}`}), svg("path", {class: "power", d: `M-62 -30Q-40 18 ${hub[0]} ${hub[1]}`}), svg("circle", {class: "power", cx: -62, cy: -30, r: 6}));
    out.push(label(["12 V, own fuse"], -1, -18, [-62, -30], "feed"));
    if (c.has("board")) out.push(svg("rect", {class: "node", x: -36, y: 4, width: 26, height: 20, rx: 4}), label(["Power board"], -1, 34, [-30, 16], ""));
    out.push(svg("rect", {class: "node hub", x: hub[0] - 25, y: hub[1] - 20, width: 50, height: 40, rx: 7}), label([big ? "Camera computer" : "Jetson", "with 1 TB disk"], 1, 24, [62, 18], ""));
  }
  out.push(svg("path", {class: c.has("radar") ? "bus on" : "bus", d: "M0 -226L0 -66"}), svg("rect", {class: "radar", x: -13, y: -238, width: 26, height: 12, rx: 3}),
    svg("rect", {class: "device", x: -17, y: -64, width: 34, height: 16, rx: 4}), label(c.has("case") && !box ? ["comma 3X", "with 1 TB disk"] : ["comma 3X"], 1, -56, [18, -56], "today"));
  for (const s of spots) {
    for (const [x, y] of s.at) out.push(s.car ? svg("rect", {class: "node car", x: x - 1, y: y - 14, width: 26, height: 20, rx: 4}) : svg("circle", {class: "node", cx: x, cy: y, r: 9}));
    out.push(label(s.label, s.side, s.y, s.at[s.side > 0 ? s.at.length - 1 : 0], s.car ? "car" : ""));
  }
  const names = [box ? "a computer under the passenger seat" : "", ...spots.map((s) => s.label.join(" ").toLowerCase())].filter(Boolean);
  return svg("svg", {viewBox: "-322 -290 644 580", role: "img", "aria-label": `The car from above with the comma 3X${names.length ? `, ${names.join(", ")}` : " and nothing else"}`}, ...out);
}

const sight = () => ["fenders", "H", "full", "G", "c4", "C4", "c3", "C3", "c1", "C1"].reduce((found, x, i, all_) => found || (i % 2 === 0 && chosen.has(x) ? all_[i + 1] : ""), "") || "3X";
function sightMap() {
  const c = gear.coverage[sight()], out = [];
  c.seen.forEach((row, y) => { for (const m of row.matchAll(/(\d)\1*/g)) out.push(svg("rect", {class: `s${m[1]}`, x: m.index, y, width: m[0].length, height: 1})); });
  const px = (x, y) => [30 - y / 0.4, 30 - x / 0.4];
  out.push(svg("rect", {class: "carbody", x: 30 - 2.33, y: 30 - 6.12, width: 4.66, height: 12.24, rx: 1.2}));
  for (const [, x, y] of c.cameras) { const [a, b] = px(x, y); out.push(svg("circle", {class: "eye", cx: a, cy: b, r: 0.75})); }
  return svg("svg", {viewBox: "0 0 60 60", class: "sight", role: "img", "aria-label": `Seen from above, 79 by 79 feet. Of the next lane ${c.lane}% is seen, of the road right beside the car ${c.near}%`}, ...out);
}
function sightFacts() {
  const c = gear.coverage[sight()];
  return [el("p", {className: "legend2"}, ...["Nothing sees it", "One camera", "Two", "Three or more"].map((t, i) => el("span", {}, el("i", {className: `s${i}`}), t))),
    el("dl", {className: "sees"}, ...[["Next lane", `${c.lane}%`], ["By two cameras", `${c.two}%`], ["Beside the car", `${c.near}%`], ["Behind", `${c.behind} m`], ["Score of 100", String(c.score)]].map(([k, v]) => el("div", {}, el("dt", {}, k), el("dd", {}, v)))),
    el("p", {className: "meta"}, "Worked out from a simple model of the car, not from pictures. It knows nothing of dirt, glare or night.", chosen.has("c1") && !chosen.has("jetson") && !chosen.has("sealed") ? " With only the webcam and no Jetson, it is tested at home." : "")];
}

function builder() {
  const box = el("section", {className: "builder", id: "builder", tabIndex: -1});
  const most = Math.max(...gear.sets.map(([, ids]) => sums(ids).high));
  const fill = () => {
    const ids = Object.keys(gear.parts).filter((id) => chosen.has(id)), s = sums(ids), same = (set) => set.length === ids.length && set.every((id) => chosen.has(id));
    const again = (what, key) => () => { what(); try { localStorage.setItem("gear", JSON.stringify([...chosen])); } catch { /* only now then */ } fill(); box.querySelector(`[data-key="${key}"]`)?.focus({preventScroll: true}); };
    const press = (key, name, on, what) => el("button", {type: "button", "data-key": key, "aria-pressed": String(on), onclick: again(what, key)}, name);
    box.replaceChildren(el("h3", {className: "how"}, "Put it together"), el("p", {className: "soft"}, "Tap a part: it shows on the car and in the total. This only adds up, it orders nothing."),
      el("div", {className: "choice", role: "group", "aria-label": "Ready-made choices"}, ...gear.sets.map(([name, set], i) => press(`set${i}`, name, same(set), () => { chosen = new Set(set); }))),
      el("div", {className: "bench"},
        el("div", {className: "map"}, el("div", {className: "choice", role: "group", "aria-label": "What the picture shows"}, press("parts", "Where it goes", mapView === "parts", () => { mapView = "parts"; }), press("sight", "What it sees", mapView === "sight", () => { mapView = "sight"; })),
          mapView === "parts" ? carMap() : sightMap(), ...mapView === "parts" ? [el("p", {className: "legend2"}, el("span", {}, el("i", {className: "seeing"}), "Seeing and thinking"), el("span", {}, el("i", {className: "driving"}), "The car's own side"), el("span", {}, el("i", {className: "feeding"}), "Power"))] : sightFacts()),
        el("div", {className: "picker"}, el("div", {className: "total", role: "status"}, el("span", {className: "big"}, dollars(s.expected)), el("span", {}, ids.length ? `expected, ${span(s)}` : "Nothing chosen"), range(s, most)),
          ...Object.entries(gear.parts).map(([id, p]) => el("button", {type: "button", className: "part-row", "data-key": id, "aria-pressed": String(chosen.has(id)), onclick: again(() => choose(id), id)},
            el("i", {className: "tick", "aria-hidden": "true"}), el("span", {}, el("b", {}, p.title), el("span", {className: "meta"}, p.note)), el("span", {className: "price"}, dollars(sums([id]).expected)))),
          ids.length ? folded("gear-bill", "Everything on this list", count(ids.flatMap((id) => gear.parts[id].lines).length, "line"), () => [bill(ids)]) : "")));
  };
  fill();
  return box;
}

// *** the projects ***

// [[computers]] is a way to that part of the page, [words](address) one to somewhere else
const words_ = (t) => t.split(/(\[\[\w+\]\]|\[[^\]]+\]\(https:[^\s)]+\))/).flatMap((x) => {
  const [, title, href] = /^\[([^\]]+)\]\((.+)\)$/.exec(x) || [];
  return href ? link(href, title) : /^\[\[/.test(x) ? el("a", {className: "to", href: `#/hardware/${x.slice(2, -2)}`}, {computers: "See all computers", sensors: "See all sensors", weather: "See the weather table"}[x.slice(2, -2)]) : inline(x);
});
function factTable(t, words) {
  const head = t.head.some(Boolean);
  return el("div", {className: "facts-of"}, t.title ? el("h5", {}, t.title) : "", el("div", {className: `table${head ? "" : " bare"}`}, el("table", {}, head ? el("tr", {}, ...t.head.map((h) => el("th", {}, h))) : "",
    ...t.rows.map((r, i) => el("tr", {className: i === t.pick ? "pick" : ""}, ...r.map((c, n) => el("td", {"data-name": t.head[n] || ""}, ...(words ? marked(c.replaceAll("**", "").replace(/\[([^\]]+)\]\(https:[^\s)]+\)/g, "$1"), words) : words_(c)))))))), t.note ? el("p", {className: "meta"}, t.note) : "");
}
const docLink = (id) => { const s = gear.sources[id]; return link(`https://github.com/adventure-gpt/openpilot/blob/${s.branch}/${s.path}`, s.title); };
const said = (p) => [p.title, p.need, p.gist, GEAR_TOPICS[p.topic], GEAR_STATE[p.status], ...p.text, ...p.decided, ...p.open, ...p.needs, ...p.tables.flatMap((t) => [t.title, t.note || "", ...t.rows.flat()]),
  ...[...p.parts, ...p.more].flatMap((id) => [gear.parts[id].title, ...gear.parts[id].lines.flatMap((l) => [l.item, l.shop])])].join(" ").replaceAll("**", "");
const showGear = (id) => { opened.add(`hw-${id}`); gearTopic = ""; draw(true); goTo(`hw-${id}`); };

function project(p, words, most) {
  const id = `hw-${p.id}`, s = p.parts.length ? sums(p.parts) : null, late = p.sources.filter((x) => gear.newer.includes(x));
  const box = el("details", {className: "better gear", id, tabIndex: -1, open: opened.has(id)}, el("summary", {}, el("span", {className: "gist"}, el("span", {className: `chip ${p.status}`}, GEAR_STATE[p.status]), el("h4", {}, p.title), el("span", {className: "short"}, p.gist)),
    el("span", {className: "cost"}, el("b", {}, s ? dollars(s.expected) : p.free || "$0"), el("span", {className: "meta"}, s ? span(s) : "nothing to buy"), s ? range(s, most) : "")));
  const list = (title, some) => some.length ? el("div", {className: "hw-note"}, el("h5", {}, title), el("ul", {}, ...some.map((t) => el("li", {}, ...words_(t))))) : "";
  const fill = () => {
    if (box.children.length > 1) return;
    box.append(el("div", {className: "inside"}, late.length ? el("p", {className: "beware"}, "Changed since this page was written: ", ...late.flatMap((x, i) => [i ? ", " : "", docLink(x)]), ". The document counts.") : "",
      el("p", {className: "wish"}, el("b", {}, "What it is for "), p.need), ...p.text.map((t) => el("p", {}, ...words_(t))),
      el("div", {className: "notes"}, list("Still open", p.open), list("Decided", p.decided), list("Needs first", p.needs)),
      p.parts.length ? el("div", {className: "facts-of"}, el("h5", {}, "Parts and prices"), bill(p.parts, words), el("button", {type: "button", onclick: () => { p.parts.forEach((x) => { if (!chosen.has(x)) choose(x); }); draw(true); goTo("builder"); }}, "Show it on the car")) : "",
      ...p.more.map((x) => folded(`${id}-${x}`, gear.parts[x].title, dollars(sums([x]).expected), () => [el("p", {className: "meta"}, gear.parts[x].note), bill([x], words)])),
      ...p.tables.map((t) => factTable(t, words)), el("p", {className: "from"}, "From: ", ...p.sources.flatMap((x, i) => [i ? " " : "", docLink(x)]))));
  };
  if (box.open) fill();
  box.firstChild.addEventListener("click", fill);
  box.addEventListener("toggle", () => { opened[box.open ? "add" : "delete"](id); if (box.open) fill(); });
  return box;
}

// *** what could be bought: every computer and every sensor that was looked at, with the same list for both ***

const GEAR_VIEWS = {"": "Projects", computers: "Computers", sensors: "Sensors", weather: "Weather", review: "Review"};
const VERDICT = {"first pick": "First pick", good: "Good", possible: "Possible", "only with others": "Only with others", no: "No"};
const DEADLINE = 46;  // milliseconds. After that the 3X no longer uses the answer
const picks = {computers: {group: "", wants: new Set(), sort: ""}, sensors: {group: "", wants: new Set(), sort: ""}};
const compared = {computers: new Set(), sensors: new Set()};
const yes = (t) => /^yes/i.test(t || "");
const cash = (p) => p ? {low: p[0], expected: p[1], high: p[2]} : null;
const big = (t) => t[0].toUpperCase() + t.slice(1);
const known_ = (t) => t ? big(t) : "Not known";
const amount = (o) => o.price?.[1];
const priced = (o) => o.price ? dollars(o.price[1]) : "No price";
const answer = (o) => typeof o.model.ms === "number" ? `${o.model.ms} ms (${o.model.kind})` : o.model.kind === "cannot" ? "Can't run it" : "Nobody has published it";
const frost = (o) => { const t = /^Rated (-?\d+) to/.exec(o.heat || ""); return t ? Number(t[1]) : undefined; };  // the least it is rated for, in °C
const inside = (o) => /goes inside|^yes/i.test(o.nvme || "");
const parked = (w) => !w ? "" : `${w[0] === null ? "Driving not known" : `${w[0]} W driving`}${typeof w[1] === "number" ? `, ${w[1]} W parked` : ""}`;
const LISTS = {
  computers: {
    items: () => gear.computers.options, groups: () => gear.computers.tiers.map((t) => [t.id, t.title, t.text]), group: (o) => o.tier,
    wants: {"Big model in time": (o) => o.model.ms !== null && o.model.ms <= DEADLINE, "Can take cameras": (o) => o.cameraCount !== 0, "1 TB disk inside": inside, "Rated below freezing": (o) => frost(o) < 0, "Under $500": (o) => amount(o) < 500, "Not ruled out": (o) => o.verdict !== "no"},
    sorts: {Price: (o) => amount(o) ?? Infinity, Speed: (o) => o.model.ms ?? Infinity, Cold: (o) => frost(o) ?? Infinity},
    facts: [["Price, as it goes in the car", (o) => o.price ? `${dollars(o.price[1])}, ${span(cash(o.price))}` : "No price found"], ["What that includes", (o) => o.priceNote], ["Big model", (o) => `${answer(o)}. ${o.model.text}`], ["Finding cars in pictures", (o) => o.detector], ["Cameras", (o) => o.cameras], ["1 TB disk", (o) => o.nvme], ["Link to the 3X", (o) => o.link],
      ["Fed by", (o) => [o.power, parked(o.watts)].filter(Boolean).join(". ")], ["When parked", (o) => o.sleep], ["Heat and cold", (o) => o.heat], ["Weather", (o) => o.weather], ["Size", (o) => o.size], ["To be had", (o) => [big(o.available), o.availableNote].filter(Boolean).join(". ")]].map(([k, f]) => [k, (o) => f(o) || "Not known"]),
    short: [["Big model", answer], ["Cold and heat", (o) => o.heat || "Not known"], ["Cameras", (o) => o.cameras || "Not known"], ["1 TB disk", (o) => o.nvme || "Not known"]],
  },
  sensors: {
    items: () => gear.sensors.sensors, groups: () => [...new Set(gear.sensors.sensors.map((o) => o.kind))].map((k) => [k, SENSOR_KINDS[k] || k, ""]), group: (o) => o.kind,
    wants: {"Can be bought now": (o) => o.available === "in stock", "Under $500": (o) => amount(o) < 500},
    sorts: {Price: (o) => amount(o) ?? Infinity},
    facts: [["Price", (o) => o.price ? `${dollars(o.price[1])} (${span(cash(o.price))})` : "No price found"], ["What that includes", (o) => o.priceNote], ["What it adds", (o) => o.buys], ["What else it needs", (o) => o.needs], ["Range", (o) => o.range], ["View", (o) => o.view], ["Connection", (o) => o.interface],
      ["Power", (o) => typeof o.watts === "number" ? `${o.watts} W` : "Not known"], ["Where it goes", (o) => o.mount], ["Heat and sealing", (o) => o.heat], ["Weather", (o) => o.weather], ["To be had", (o) => o.available]],
    short: [["Range", (o) => o.range || "Not known"], ["Connection", (o) => o.interface || "Not known"], ["Power", (o) => typeof o.watts === "number" ? `${o.watts} W` : "Not known"]],
  },
};
const SENSOR_KINDS = {lidar: "LiDAR", "radar long": "Long-range radar", "radar 4D": "4D radar", "radar corner": "Corner radar", ultrasonic: "Ultrasonic", thermal: "Thermal camera", camera: "Cameras", position: "Exact GPS"};
const every_ = (o) => Object.values(o).flatMap((v) => typeof v === "string" ? v : v instanceof Array ? v.filter((x) => typeof x === "string") : []).join(" ").concat(" ", o.model?.text || "", " ", SENSOR_KINDS[o.kind] || "");
const viewLink = (view, ...text) => el("a", {href: `#/hardware${view ? `/${view}` : ""}`}, ...text);

// How long the big model takes against the time there is
function speed(o, most) {
  const box = el("div", {className: `speed${o.model.ms > DEADLINE ? " late" : ""}`, role: "img", "aria-label": `${answer(o)} of the ${DEADLINE} ms there are`}), bar = el("i"), limit = el("b");
  bar.style.width = `${100 * Math.min(o.model.ms, most) / most}%`;
  limit.style.left = `${100 * DEADLINE / most}%`;
  box.append(bar, limit);
  return box;
}

function option(o, view, words, recount) {
  const L = LISTS[view], id = `op-${o.id}`, on = compared[view].has(o.id);
  const tick = el("button", {type: "button", className: "compare", "aria-pressed": String(on), "aria-label": `Compare ${o.name}`, onclick: () => {
    const now_ = !compared[view].has(o.id);
    compared[view][now_ ? "add" : "delete"](o.id);
    tick.setAttribute("aria-pressed", String(now_));
    recount();
  }}, el("i", {className: "tick", "aria-hidden": "true"}), "Compare");
  const box = el("details", {className: "better option", id, tabIndex: -1, open: opened.has(id)}, el("summary", {}, el("span", {className: "gist"}, el("span", {className: `chip v-${o.verdict.split(" ")[0]}`}, VERDICT[o.verdict] || o.verdict), el("h4", {}, ...marked(o.name, words)), el("span", {className: "short"}, o.why)),
    el("span", {className: "cost"}, el("b", {}, priced(o)), typeof o.model?.ms === "number" ? speed(o, 120) : ""),
    el("dl", {className: "short-facts"}, ...L.short.map(([k, f]) => el("div", {}, el("dt", {}, k), el("dd", {}, f(o)))))));
  const list = (title, some) => some?.length ? el("div", {className: "hw-note"}, el("h5", {}, title), el("ul", {}, ...some.map((t) => el("li", {}, ...marked(t, words))))) : "";
  const fill = () => {
    if (box.children.length > 1) return;
    box.append(el("div", {className: "inside"}, el("dl", {className: "sheet"}, ...L.facts.map(([k, f]) => [k, f(o)]).filter(([, v]) => v).map(([k, v]) => el("div", {}, el("dt", {}, k), el("dd", {}, ...marked(String(v), words))))),
      o.good?.length || o.bad?.length || o.unchecked?.length ? el("div", {className: "notes"}, list("For it", o.good), list("Against it", o.bad), list("Not checked yet", o.unchecked)) : "",
      o.url ? el("p", {className: "from"}, link(o.url, "Where the price is from"), o.priceDate ? ` Seen ${o.priceDate}` : "") : ""));
  };
  if (box.open) fill();
  box.firstChild.addEventListener("click", fill);
  box.addEventListener("toggle", () => { opened[box.open ? "add" : "delete"](id); if (box.open) fill(); });
  return el("div", {className: "option-row"}, box, tick);
}

function side(view) {
  const L = LISTS[view], some = L.items().filter((o) => compared[view].has(o.id));
  if (!some.length) return "";
  const clear = el("button", {type: "button", onclick: () => { compared[view].clear(); draw(true); }}, "Clear");
  if (some.length < 2) return el("div", {className: "sideby"}, el("p", {}, el("b", {}, some[0].name), " is chosen. Choose one more to see them side by side."), clear);
  const rows = [["Verdict", (o) => VERDICT[o.verdict] || o.verdict], ...L.facts, ["Why", (o) => o.why]].map(([k, f]) => [k, some.map((o) => f(o) || "Not known")]);
  return el("div", {className: "sideby"}, el("div", {className: "side-head"}, el("h3", {className: "how"}, "Side by side"), clear), el("div", {className: "table wide", tabIndex: 0, role: "region", "aria-label": "Side by side"}, el("table", {}, el("tr", {}, el("th", {}, ""), ...some.map((o) => el("th", {}, o.name))),
    ...rows.map(([k, cells]) => el("tr", {}, el("th", {scope: "row"}, k), ...cells.map((c) => el("td", {}, String(c))))))));
}

function optionList(view, words, intro, ...after) {
  const L = LISTS[view], pick = picks[view], groups = L.groups(), held = el("div", {role: "status"});
  const recount = () => held.replaceChildren(side(view));
  const fits = L.items().filter((o) => has(words, every_(o)) && [...pick.wants].every((w) => L.wants[w](o)));
  const items = fits.filter((o) => !pick.group || L.group(o) === pick.group);
  if (pick.sort) items.sort((a, b) => (L.sorts[pick.sort](a) - L.sorts[pick.sort](b)) || 0);
  const again = (change) => () => { change(); draw(true); };
  const rows = (some) => some.map((o) => option(o, view, words, recount));
  recount();
  return [...words ? [] : intro, el("section", {className: "finder"},
    el("div", {className: "choice", role: "group", "aria-label": "Group"}, ...[["", "All"], ...groups].map(([id, title]) => el("button", {type: "button", "aria-pressed": String(pick.group === id), onclick: again(() => { pick.group = id; })}, title, el("span", {className: "meta"}, String(id ? fits.filter((o) => L.group(o) === id).length : fits.length))))),
    el("div", {className: "choice", role: "group", "aria-label": "Must have"}, ...Object.keys(L.wants).map((w) => el("button", {type: "button", "aria-pressed": String(pick.wants.has(w)), onclick: again(() => { pick.wants[pick.wants.has(w) ? "delete" : "add"](w); })}, w))),
    el("div", {className: "choice", role: "group", "aria-label": "Order"}, ...["", ...Object.keys(L.sorts)].map((k) => el("button", {type: "button", "aria-pressed": String(pick.sort === k), onclick: again(() => { pick.sort = k; })}, k ? `By ${k === "Cold" ? "cold rating" : k.toLowerCase()}` : "By group")))),
  held, ...pick.sort ? rows(items) : groups.filter(([id]) => items.some((o) => L.group(o) === id)).map(([id, title, text]) => el("section", {}, el("h3", {className: "how"}, title, el("span", {className: "meta"}, String(items.filter((o) => L.group(o) === id).length))), text ? el("p", {className: "soft grouptext"}, text) : "", ...rows(items.filter((o) => L.group(o) === id)))),
  items.length ? "" : empty(words ? `Nothing here fits "${words}".` : "Nothing fits all of these."), ...words ? [] : after];
}

// *** how good something is in the dark, in rain and so on: a sign and a word, never only a color ***

const GRADE = {good: "Good", fair: "Fair", poor: "Poor", blind: "Fails", unknown: "Not known", none: "Doesn't matter"};
const mark = (g) => el("i", {className: `g g-${g}`, "aria-hidden": "true"});
const gradeKey = (...some) => el("p", {className: "legend2 left"}, ...some.map((g) => el("span", {}, mark(g), GRADE[g])));
const BRIEFLY = {dark: "Dark", glare: "Glare", rain: "Rain", snow: "Snow", fog: "Fog", dirt: "Dirt", heat: "Heat", cold: "Cold"};
const chosenOf = {weather: "", review: ""};

// A table of signs, and below it the words for one column or one row
function grid(view, cols, rows, cell, kinds) {
  const box = el("div", {className: "gridded"}), all_ = [...cols.map(([id, t]) => [`c:${id}`, t]), ...rows.map(([id, t]) => [`r:${id}`, t])];
  const fill = () => {
    const key = all_.some(([k]) => k === chosenOf[view]) ? chosenOf[view] : all_[0][0], [what, ...id_] = key.split(":"), id = id_.join(":"), byCol = what === "c";
    const press = (k, t, short) => el("button", {type: "button", "data-key": k, title: t, "aria-pressed": String(k === key), onclick: () => { chosenOf[view] = k; fill(); box.querySelector(`[data-key="${CSS.escape(k)}"]`)?.focus({preventScroll: true}); }}, short || t);
    const said_ = (byCol ? rows : cols).map(([other, t]) => [t, byCol ? cell(other, id) : cell(id, other)]).filter(([, c]) => c);
    box.replaceChildren(el("div", {className: "matrix"}, el("table", {}, el("tr", {}, el("td", {}), ...cols.map(([c, t]) => el("th", {scope: "col", className: key === `c:${c}` ? "on" : ""}, press(`c:${c}`, t, BRIEFLY[c])))),
      ...rows.map(([r, t]) => el("tr", {className: key === `r:${r}` ? "on" : ""}, el("th", {scope: "row"}, press(`r:${r}`, t)), ...cols.map(([c, ct]) => { const x = cell(r, c); return el("td", {className: key === `c:${c}` ? "on" : "", title: x ? `${t}, ${ct}: ${GRADE[x.grade]}. ${x.text}` : ""}, x ? mark(x.grade) : "", el("span", {className: "hush"}, x ? GRADE[x.grade] : "Nothing written")); }))))),
    gradeKey(...kinds), el("div", {className: "told", "aria-live": "polite"}, el("h4", {}, all_.find(([k]) => k === key)[1]), ...said_.map(([t, c]) => el("p", {}, mark(c.grade), el("span", {}, el("b", {}, t), " ", el("span", {className: "word"}, GRADE[c.grade]), el("span", {}, c.text), c.kind ? el("span", {className: "meta"}, {measured: "Measured", maker: "Says the maker", estimate: "Estimate"}[c.kind] || c.kind) : "")))));
  };
  fill();
  return box;
}
const plain = (title, some) => some?.length ? el("div", {className: "hw-note"}, el("h5", {}, title), el("ul", {}, ...some.map((t) => el("li", {}, ...words_(t))))) : "";

function weatherView(words) {
  const s = gear.sensors, cols = s.conditions.map((c) => [c.id, c.title]);
  const rows = s.performance.filter((p) => has(words, p.sensor, ...cols.map(([c]) => p[c]?.why || ""))).map((p) => [p.sensor, big(p.sensor)]);
  const cell = (r, c) => { const x = s.performance.find((p) => p.sensor === r)?.[c]; return x ? {grade: x.grade, text: x.why, kind: x.kind} : null; };
  return [words ? "" : el("p", {className: "lead2"}, "What each sensor still sees when it gets dark, wet or white outside. Tap a condition or a sensor to read why."),
    rows.length ? grid("weather", cols, rows, cell, ["good", "fair", "poor", "blind", "unknown"]) : empty(`No sensor fits "${words}".`),
    words ? "" : el("div", {className: "notes"}, plain("What helps", s.mitigations), plain("What it means for the projects", gear.meaning), plain("Not checked yet", s.unchecked))];
}

function reviewView(words) {
  const cols = Object.entries({night: "Night", rain: "Rain", snow: "Snow", fog: "Fog", heat: "Heat, cold", power: "Power", space: "Room", order: "When"});
  const some = gear.projects.filter((p) => has(words, said(p))), by = Object.fromEntries([...gear.sensors.matrix.map((m) => [m.project, m]), ...gear.projects.filter((p) => p.conditions).map((p) => [p.id, p.conditions])]), rows = some.filter((p) => by[p.id]).map((p) => [p.id, p.title]);
  const asked = (key, title) => folded(`rv-${key}`, title, some.reduce((n, p) => n + p[key].filter((t) => !words || has(words, t, p.title)).length, 0), () => some.map((p) => [p, p[key].filter((t) => !words || has(words, t, p.title))]).filter(([, l]) => l.length)
    .map(([p, l]) => el("div", {className: "asked"}, el("button", {type: "button", onclick: () => { opened.add(`hw-${p.id}`); gearTopic = ""; location.hash = "#/hardware"; setTimeout(() => goTo(`hw-${p.id}`)); }}, p.title), el("ul", {}, ...l.map((t) => el("li", {}, ...words_(t)))))));
  opened.add("rv-open");
  return [words ? "" : el("p", {className: "lead2"}, "Every project against what could spoil it. Tap a column or a project for the words behind the signs."),
    rows.length ? grid("review", cols, rows, (r, c) => by[r][c], ["good", "fair", "poor", "blind", "unknown", "none"]) : empty(`No project fits "${words}".`),
    some.length ? el("section", {}, asked("open", "Still open"), asked("decided", "Decided"), asked("needs", "Needed first")) : ""];
}

const ready = (view) => !view || Boolean(view === "computers" ? gear.computers?.options : gear.sensors?.sensors);
const strip = () => {
  const n = {computers: gear.computers?.options?.length, sensors: gear.sensors?.sensors?.length, "": gear.projects.length};
  return el("div", {className: "views", role: "navigation", "aria-label": "Parts of this page"}, ...Object.entries(GEAR_VIEWS).filter(([id]) => ready(id)).map(([id, t]) => { const a = viewLink(id, t, n[id] ? el("span", {className: "meta"}, String(n[id])) : ""); if ((at.kind || "") === id) a.setAttribute("aria-current", "true"); return a; }));
};
function computersView(words) {
  const c = gear.computers;
  return optionList("computers", words, [el("p", {className: "lead2"}, el("b", {}, `${c.options.length} computers, and the Jetson is still the one to aim for.`), " Start with the kit. Both it and your 1 TB disk are rated from 0 °C, so a dearer box alone would not make it ready for frost."),
    el("p", {className: "speedkey meta"}, el("span", {className: "speed"}, el("i"), el("b")), `The bar is how long comma's big driving model takes. It has to end before the white mark, ${DEADLINE} ms. No bar: nobody has published a time, or it can't run it. None was measured on your 3X.`)],
    el("div", {className: "notes"}, plain("Weather and the computer", c.weather), plain("What more sensors ask of it", c.sensors), plain("Still to check", c.unchecked)));
}
function sensorsView(words) {
  const s = gear.sensors;
  return optionList("sensors", words, [el("p", {className: "lead2"}, el("b", {}, "The best one for bad weather is already in the car: its radar."), " A used heat camera would be the first new one that sees something nothing in the car sees. LiDAR comes last, because fog and snow stop it first. None of these would steer or brake: they record, show or warn.")],
    el("div", {className: "notes"}, plain("Not checked yet", s.unchecked)));
}

function gearCard() {  // on the Improvements page
  return el("a", {className: "gearcard", href: "#/hardware"}, el("span", {}, el("b", {}, "Engineering projects"), el("span", {}, "64 computers, sensors, cameras, steering, and what night, rain and snow do to them. Nothing is ordered.")), el("i", {"aria-hidden": "true"}));
}

// The EPS box wiring guide is a page of its own (a 3D app), so it opens as a plain link, not a tab of this one
function boxCard() {
  return el("a", {className: "gearcard", href: "/eps-box"}, el("span", {}, el("b", {}, "EPS box wiring guide"), el("span", {}, "Step by step: build and wire the steering's speed box. One action per screen, with the holes and the meter checks.")), el("i", {"aria-hidden": "true"}));
}

function gearTop() {
  const first = gear.parts[gear.next.part], cheap = sums(gear.sets[2][1]), full = sums(gear.sets[3][1]);
  const free = (title, some) => el("div", {}, el("h4", {}, title), ...some.map(([what, why_, id]) => el("button", {type: "button", className: "todo", onclick: () => showGear(id)}, el("b", {}, what), el("span", {}, why_))));
  return [el("div", {className: "hero"},
    el("div", {className: "lock"}, el("p", {className: "big"}, "Nothing is ordered"), el("p", {}, gear.hold)),
    el("dl", {className: "keys"}, el("div", {}, el("dt", {}, "Spent so far"), el("dd", {}, "$0")),
      el("div", {}, el("dt", {}, "Everything, the cheap way"), el("dd", {}, dollars(cheap.expected)), el("dd", {className: "meta"}, span(cheap)), el("dd", {className: "meta"}, "Jetson, webcams, radar box, your own disk")),
      el("div", {}, el("dt", {}, "Everything, car-grade"), el("dd", {}, dollars(full.expected)), el("dd", {className: "meta"}, span(full)), el("dd", {className: "meta"}, "Seven sealed cameras, their computer, radar box, power board")))),
  el("div", {className: "nextbuy"}, el("div", {}, el("h3", {}, "First buy, when you say so"), el("p", {className: "what"}, el("b", {}, dollars(sums([gear.next.part]).expected)), " ", first.title), el("p", {}, ...words_(gear.next.text))),
    el("button", {type: "button", onclick: () => showGear(first.project)}, "Look at it")),
  el("section", {}, el("h3", {className: "how"}, "Free, and comes before any money"), el("div", {className: "frees"}, free("Yours", gear.free.you), free("Ours, nothing for you to do", gear.free.us)))];
}

// What was searched for may be in another part of the page
function elsewhere(words) {
  if (!words) return [];
  const found = [["computers", "Computers"], ["sensors", "Sensors"]].filter(([view]) => ready(view)).map(([view, name]) => [view, name, LISTS[view].items().filter((o) => has(words, every_(o))).length]).filter(([, , n]) => n);
  return found.length ? [el("p", {className: "also"}, "Also found: ", ...found.flatMap(([view, name, n], i) => [i ? " " : "", viewLink(view, `${n} in ${name}`)]))] : [];
}

function gearList(words) {
  if (gear instanceof Error) return [failure(gear, () => { gearSign = ""; loadGear(); })];
  if (!gear) return [skeleton()];
  const view = {computers: computersView, sensors: sensorsView, weather: weatherView, review: reviewView}[at.kind];
  if (view && ready(at.kind)) return [el("div", {className: "betters gears"}, el("h2", {}, "Engineering projects"), strip(), ...view(words))];
  const fits = gear.projects.filter((p) => has(words, said(p))), items = fits.filter((p) => !gearTopic || p.topic === gearTopic);
  const most = Math.max(...gear.projects.map((p) => p.parts.length ? sums(p.parts).high : 0)), calm = !words && !gearTopic;
  const chips = el("div", {className: "chips"}, el("div", {className: "choice", role: "group", "aria-label": "Topic"}, ...["", ...Object.keys(GEAR_TOPICS)].map((key) => el("button", {"aria-pressed": String(gearTopic === key), onclick: () => { gearTopic = key; draw(true); }},
    key ? GEAR_TOPICS[key] : "All", el("span", {className: "meta"}, String(key ? fits.filter((p) => p.topic === key).length : fits.length))))));
  if (words && items.length && items.length < 3) items.forEach((p) => opened.add(`hw-${p.id}`));
  const every = Object.values(gear.parts).flatMap((p) => p.lines).filter((l) => has(words, l.item, l.shop));
  return [el("div", {className: "betters gears"}, el("h2", {}, "Engineering projects"), strip(), ...elsewhere(words), ...calm ? [boxCard(), ...gearTop(), builder()] : [], el("section", {}, calm ? el("h3", {className: "how"}, "The projects", el("span", {className: "meta"}, String(items.length))) : "", chips,
    ...items.map((p) => project(p, words, most)), items.length ? "" : empty(words ? `No project fits "${words}".` : "None here.")),
  every.length && !gearTopic ? el("section", {}, folded("gear-parts", words ? "Parts that fit" : "Every part of every project", every.length, () => [el("p", {className: "meta"}, "Some are instead of others, so this has no total."), ...Object.entries(gear.parts).filter(([, p]) => p.lines.some((l) => has(words, l.item, l.shop))).map(([id, p]) => el("div", {className: "facts-of"}, el("h5", {}, p.title), bill([id], words)))])) : "",
  calm ? el("section", {}, folded("gear-docs", "The documents behind it", Object.keys(gear.sources).length, () => Object.keys(gear.sources).map((id) => el("p", {className: "doc"}, docLink(id), gear.newer.includes(id) ? el("span", {className: "meta"}, " changed since this page was written") : "")))) : "",
  el("p", {className: "meta legend"}, `Prices were looked up by December 30, 2026 and change weekly. An estimate is marked as one. ${gear.newer.length ? "A document that changed since is marked." : "None of the documents has changed since."}`))];
}
