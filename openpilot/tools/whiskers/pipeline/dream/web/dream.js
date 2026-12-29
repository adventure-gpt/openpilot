"use strict";
// Everything that comes from the server is put in as text, never as HTML.
const page = document.getElementById("page"), KEY = document.querySelector("meta[name=key]").content;
const MPH = 2.23694, HALF = 0.93;  // facts.HALF_WIDTH
const VERDICT = {"win": ["good", "Win"], "mixed": ["warn", "Better here, worse elsewhere"], "no change": ["", "No change"], "worse": ["bad", "Worse"], "can't tell": ["", "Can't tell"]};
const STATE = {open: "Open", trying: "A fix was tried", won: "A fix won, waits for you", approved: "Approved, not installed", installed: "Installed, watching", fixed: "Fixed", parked: "Parked"};
const WAS = {fixed: ["good", "Gone"], less: ["good", "Less"], same: ["", "Same"], worse: ["bad", "Worse"], broke: ["bad", "New"], "not shown": ["", "Not in the replay"], unknown: ["", "Unknown"]};
let who = "", turn = 0;
try { who = localStorage.getItem("who") || ""; } catch { /* then it is asked again */ }

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === false || v === null) continue;
    if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k in node && typeof v !== "string" || k === "className" || k === "textContent" || k === "value") node[k] = v;
    else node.setAttribute(k, v === true ? "" : v);
  }
  node.append(...children.flat(3).filter((c) => c !== null && c !== undefined && c !== "" && c !== false));
  return node;
}
function pic(tag, props = {}, ...children) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(props)) node.setAttribute(k, v);
  node.append(...children);
  return node;
}
function trouble(text) {
  const p = document.getElementById("problem");
  p.hidden = !text;
  p.textContent = text || "";
}
async function get(path, query = {}) {
  const answer = await fetch(`${path}?${new URLSearchParams(query)}`, {cache: "no-store"});
  if (!answer.ok) throw new Error(answer.status === 404 ? "That isn't there anymore." : "The page's program had a problem with this.");
  return answer.json();
}
async function say(path, body) {
  const answer = await fetch(path, {method: "POST", headers: {"Content-Type": "application/json", "X-Dream": KEY}, body: JSON.stringify(body)});
  const said = await answer.json().catch(() => ({}));
  if (!answer.ok) throw new Error(said.error || "That didn't work. Load the page again.");
  return said;
}

const short = (drive) => `Drive ${parseInt(drive.slice(0, 8), 16)}`;
const at = (m) => `${m.minute}:${String(Math.floor(m.second)).padStart(2, "0")}`;
const day = (t) => t ? new Date(t * 1000).toLocaleDateString([], {month: "short", day: "numeric", year: "numeric"}) : "";
const clock = (t) => t ? `${day(t)}, ${new Date(t * 1000).toLocaleTimeString([], {hour: "numeric", minute: "2-digit"})}` : "";
const number = (x, digits) => x === null || x === undefined ? "?" : x.toFixed(digits);
const many = (n, one, more = one + "s") => `${n} ${n === 1 ? one : more}`;
// *** charts: time from the moment on the x axis, a crosshair that names every line, and the video's place in it ***
function chart({title, unit, x, series, ref, digits = 0, height = 170, least = 0}) {
  const W = Math.min(720, innerWidth - 50), L = 40, R = 12, T = 8, B = 22, H = height;
  const values = series.flatMap((s) => s.y).concat(ref ? ref.y : []).filter((v) => v !== null);
  if (!values.length) return null;
  let lo = Math.min(...values), hi = Math.max(...values);
  if (hi - lo < least) { const middle = (hi + lo) / 2; lo = middle - least / 2; hi = middle + least / 2; }
  const step = [0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200].find((s) => (hi - lo) / s <= 4.5) || 500;
  lo = Math.floor(lo / step) * step; hi = Math.ceil(hi / step) * step;
  const X = (t) => L + (t - x[0]) / (x[x.length - 1] - x[0]) * (W - L - R), Y = (v) => T + (hi - v) / (hi - lo) * (H - T - B);
  const path = (y) => y.reduce((d, v, i) => v === null ? d : `${d}${i && y[i - 1] !== null ? "L" : "M"}${X(x[i]).toFixed(1)} ${Y(v).toFixed(1)}`, "");
  const svg = pic("svg", {viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${title}, ${unit}`, tabindex: "0"});
  for (let v = lo; v <= hi + step / 1000; v += step) {
    svg.append(pic("line", {class: "grid", x1: L, x2: W - R, y1: Y(v), y2: Y(v)}), pic("text", {x: L - 8, y: Y(v) + 4, "text-anchor": "end"}, String(+v.toFixed(2))));
  }
  for (let t = Math.ceil(x[0] / 3) * 3; t <= x[x.length - 1]; t += 3) if (X(t) < W - 14) svg.append(pic("text", {x: X(t), y: H - 5, "text-anchor": "middle"}, t === 0 ? "here" : `${t > 0 ? "+" : ""}${t} s`));
  svg.append(pic("line", {class: "here", x1: X(0), x2: X(0), y1: T, y2: H - B}));
  if (ref) svg.append(pic("path", {class: "refline", d: path(ref.y)}));
  series.forEach((s) => svg.append(pic("path", {class: `series ${s.color}`, d: path(s.y)})));
  const play = pic("line", {class: "play", x1: -9, x2: -9, y1: T, y2: H - B}), cross = pic("line", {class: "play", x1: -9, x2: -9, y1: T, y2: H - B});
  svg.append(play, cross);
  const tip = el("div", {className: "tip", hidden: true});
  const keys = [...series.map((s) => ({...s, cls: `key ${s.color}`})), ...(ref ? [{...ref, cls: "key dash"}] : [])];
  const show = (i) => {
    cross.setAttribute("x1", X(x[i])); cross.setAttribute("x2", X(x[i]));
    tip.replaceChildren(el("div", {className: "meta"}, `${x[i] > 0 ? "+" : ""}${x[i].toFixed(1)} s`),
      ...keys.map((s) => el("div", {}, el("span", {className: s.cls}, s.name), el("b", {}, `${number(s.y[i], digits)} ${unit}`))));
    tip.hidden = false;
    const box = svg.getBoundingClientRect(), left = X(x[i]) / W * box.width;
    tip.style.top = `${svg.offsetTop + 6}px`;
    tip.style.left = `${left > box.width / 2 ? Math.max(left - tip.offsetWidth - 12, 0) : left + 12}px`;
  };
  const hide = () => { tip.hidden = true; cross.setAttribute("x1", -9); cross.setAttribute("x2", -9); };
  let chosen = x.findIndex((t) => t >= 0);
  svg.addEventListener("pointermove", (e) => {
    const box = svg.getBoundingClientRect(), t = x[0] + ((e.clientX - box.left) / box.width * W - L) / (W - L - R) * (x[x.length - 1] - x[0]);
    chosen = Math.max(0, Math.min(x.length - 1, x.findIndex((v) => v >= t) < 0 ? x.length - 1 : x.findIndex((v) => v >= t)));
    show(chosen);
  });
  svg.addEventListener("pointerleave", hide);
  svg.addEventListener("focus", () => show(chosen));
  svg.addEventListener("blur", hide);
  svg.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    chosen = Math.max(0, Math.min(x.length - 1, chosen + (e.key === "ArrowLeft" ? -2 : 2)));
    show(chosen);
  });
  const node = el("figure", {className: "chart"}, el("figcaption", {}, el("b", {}, `${title}, ${unit}`), keys.length > 1 && keys.map((s) => el("span", {className: s.cls}, s.name))), svg, tip);
  node.follow = (t) => { const p = t >= x[0] && t <= x[x.length - 1] ? X(t) : -9; play.setAttribute("x1", p); play.setAttribute("x2", p); };
  return node;
}

function charts(m) {
  const s = m.signals, out = [];
  if (s) {
    const x = s.v.map((_, i) => +(s.start + i * s.dt).toFixed(1)), times = (y, f) => y && y.map((v) => v === null ? null : v * f);
    out.push(chart({title: "Speed", unit: "mph", x, least: 15, series: [{name: "The car", y: times(s.v, MPH), color: "c1"}], ref: s.set_speed && {name: "Set speed", y: times(s.set_speed, MPH)}}));
    if (["lanes", "takeovers", "curves", "marked"].includes(m.part) && s.line_l && s.line_r) {
      const room = (y, p, sign) => y.map((v, i) => v === null || p && p[i] < 0.5 ? null : (sign * v - HALF) * 100);
      out.push(chart({title: "Room to the lines (below 0 is over it)", unit: "cm", x, least: 60, series: [{name: "Left", y: room(s.line_l, s.line_l_p, -1), color: "c1"}, {name: "Right", y: room(s.line_r, s.line_r_p, 1), color: "c2"}],
        ref: {name: "The line", y: x.map(() => 0)}}));
    }
    if (!["lanes"].includes(m.part)) out.push(chart({title: "Acceleration", unit: "m/s²", x, digits: 1, least: 2, series: [{name: "The car", y: s.a, color: "c1"}, ...(s.plan_accel ? [{name: "What WhiskersPilot planned", y: s.plan_accel, color: "c2"}] : [])]}));
  }
  for (const t of m.trials || []) {
    const x = t.before.at, reach = (arm, f) => x.map((time) => { const i = arm.at.findIndex((v) => v >= time); return i < 0 || Math.abs(arm.at[i] - time) > 0.6 ? null : f(arm, i); });
    const lanes = m.part === "lanes" || m.part === "curves" && m.kind === "over_line", side = m.facts.side === "left" ? (a, i) => (-a.line_l[i] - HALF) * 100 : (a, i) => (a.line_r[i] - HALF) * 100;
    out.push(chart(lanes ? {title: `Replay, trial ${t.id}: room to the ${m.facts.side || "right"} line`, unit: "cm", x, least: 60, series: [{name: "Version in the car", y: reach(t.before, side), color: "c2"}, {name: `With ${t.name}`, y: reach(t.after, side), color: "c3"}], ref: {name: "The line", y: x.map(() => 0)}} :
      {title: `Replay, trial ${t.id}: speed at the same place`, unit: "mph", x, least: 15, series: [{name: "On the drive", y: t.before.rec_v.map((v) => v * MPH), color: "c1"}, {name: "Version in the car", y: reach(t.before, (a, i) => a.v[i] * MPH), color: "c2"},
        {name: `With ${t.name}`, y: reach(t.after, (a, i) => a.v[i] * MPH), color: "c3"}]}));
  }
  return out.filter(Boolean);
}

function rating(m, again) {
  const mine = m.ratings.find((r) => r.by === who.toLowerCase()) || (who ? null : m.ratings[0]);
  const name = el("input", {placeholder: "Your name", value: who, "aria-label": "Your name, for your comfort profile", autocomplete: "off", onchange: () => {
    who = name.value.trim();
    try { localStorage.setItem("who", who); } catch { /* only for now, then */ }
  }});
  return el("div", {className: "rate", role: "group", "aria-label": "How was it?"}, el("span", {className: "soft"}, "How was it?"),
    m.choices.map((c) => el("button", {type: "button", "aria-pressed": String(Boolean(mine && mine.said === c)), onclick: async () => {
      who = name.value.trim();
      try { Object.assign(m, await say("/api/rate", {moment: m.id, said: c, by: who})); trouble(""); again(); } catch (e) { trouble(e.message); }
    }}, c[0].toUpperCase() + c.slice(1))), el("label", {}, name));
}

async function viewer(place, ident) {
  const mine = ++turn, m = await get("/api/moment", {id: ident});
  if (mine !== turn) return;
  const lines = charts(m), video = el("video", {controls: true, muted: true, playsInline: true, preload: "metadata", src: `/clip?id=${m.id}`, "aria-label": "Road video of this moment"});
  video.addEventListener("error", () => video.replaceWith(el("p", {className: "none"}, "No video of this moment")));
  const follow = () => { lines.forEach((c) => c.follow(video.currentTime - m.clip_start)); if (!video.paused) requestAnimationFrame(follow); };
  ["play", "seeking", "timeupdate"].forEach((e) => video.addEventListener(e, follow));
  video.addEventListener("loadedmetadata", () => { video.currentTime = Math.max(m.clip_start - 3, 0); }, {once: true});
  const rate = el("div");
  const again = () => rate.replaceChildren(rating(m, again));
  again();
  place.replaceChildren(el("h3", {}, m.words), el("p", {className: "facts"}, m.said), el("p", {className: "meta"}, el("a", {href: `#/drive/${m.drive}`}, short(m.drive)), ` at ${at(m)}. Severity ${m.severity} of 5.`), video, rate, ...lines);
}

function momentRows(list, chosen, link, drive = true) {
  return el("ul", {className: "rows"}, list.map((m) => el("li", {}, el("a", {href: link(m), "aria-current": m.id === chosen ? "true" : undefined},
    el("strong", {}, drive ? `${short(m.drive)}, ${at(m)}` : at(m)), el("span", {className: "side meta"}, m.ratings.length ? m.ratings[m.ratings.length - 1].said : m.severity.toFixed(1)),
    el("span", {className: "meta"}, drive ? m.said : m.words)))));
}

// *** pages ***
function measureTable(card, part) {
  const rows = Object.values(card.measures).filter((m) => m.part === part && m.value !== null);
  return el("div", {className: "measures wide"}, rows.length ? el("table", {}, el("thead", {}, el("tr", {}, el("th", {}, "Measured"), el("th", {className: "n"}, "Now"), el("th", {className: "n"}, "100 points"), el("th", {className: "n"}, "0 points"))),
    el("tbody", {}, rows.map((m) => el("tr", {}, el("td", {}, m.words, m.score === null && el("span", {className: "meta"}, " (too little to judge)")), el("td", {className: "n"}, `${number(m.value, m.digits)} ${m.unit}`),
      el("td", {className: "n soft"}, String(m.good)), el("td", {className: "n soft"}, String(m.bad)))))) : el("p", {className: "meta"}, "Nothing to measure yet."));
}
function scorecard(card) {
  const box = el("div", {className: "parts"});
  for (const [part, points] of Object.entries(card.parts)) {
    const button = el("button", {type: "button", className: "partline", "aria-expanded": "false", onclick: () => {
      const open = button.getAttribute("aria-expanded") === "true";
      box.querySelectorAll(".measures").forEach((n) => n.remove());
      box.querySelectorAll(".partline").forEach((n) => n.setAttribute("aria-expanded", "false"));
      if (open) return;
      button.setAttribute("aria-expanded", "true");
      button.after(measureTable(card, part));
    }}, el("span", {}, el("b", {}, part), el("span", {}, points === null ? "unknown" : String(points))), el("div", {className: `meter${points === null ? " unknown" : ""}`}, points !== null && el("i")));
    if (points !== null) button.querySelector("i").style.width = `${points}%`;
    box.append(button);
  }
  return box;
}
function ticketRows(list) {
  return el("ul", {className: "rows"}, list.map((t) => el("li", {}, el("a", {href: `#/ticket/${t.id}`}, el("strong", {}, t.title),
    el("span", {className: `side ${t.state === "won" ? "warn" : "meta"}`}, STATE[t.state] || t.state),
    el("span", {className: "meta"}, `${many(t.facts.moments, "moment")} on ${many(t.facts.drives, "drive")}${t.facts.per_10_km ? `, ${t.facts.per_10_km} per 10 km` : ""}${t.facts.audit ? `, ${many(t.facts.audit.length, "audit finding")}` : ""}`)))));
}
function trialRows(list) {
  return el("ul", {className: "rows"}, list.map((t) => el("li", {}, el("a", {href: `#/trial/${t.id}`}, el("strong", {}, t.name),
    el("span", {className: `side ${VERDICT[t.verdict][0]}`}, t.approved ? "Approved" : VERDICT[t.verdict][1]), el("span", {className: "meta"}, `${t.commit.slice(0, 9)}, ${clock(t.at)}`)))));
}

const PAGES = {
  async ""() {
    const o = await get("/api/overview"), waiting = o.trials.filter((t) => ["win", "mixed"].includes(t.verdict) && !t.approved && !o.trials.some((u) => u.name === t.name && u.id > t.id));
    const open = o.tickets.filter((t) => !["fixed", "parked"].includes(t.state) && t.kind !== "marked");
    const run = o.runs[0];
    return ["Score", el("div", {className: "top"}, el("p", {className: "total"}, o.together.total === null ? "?" : String(o.together.total), el("small", {}, " of 100")),
      el("div", {}, el("h1", {}, "How WhiskersPilot drove"), el("p", {className: "soft"}, `All ${many(o.drives.filter((d) => d.engaged_km > 0).length, "drive")} with it on, ${o.drives.reduce((n, d) => n + d.engaged_km, 0).toFixed(0)} km. 100 is a very good driver. Choose a part to see what was measured.`),
        run && el("p", {className: run.ok ? "meta" : "bad"}, `Last looked at ${clock(run.at)}${run.note ? `. ${run.note}` : ""}`))), scorecard(o.together),
      waiting.length > 0 && [el("h2", {}, "Waits for you"), trialRows(waiting)],
      el("h2", {}, "What bothers most"), ticketRows(open.slice(0, 6)), open.length > 6 && el("p", {}, el("a", {href: "#/tickets"}, `All ${open.length} tickets`))];
  },
  async tickets() {
    const o = await get("/api/overview"), of = (f) => o.tickets.filter(f), closed = of((t) => ["fixed", "parked"].includes(t.state));
    const marked = of((t) => t.kind === "marked" && !closed.includes(t));
    return ["Tickets", el("h1", {}, "Tickets"), el("p", {className: "soft"}, "One for each kind of problem, the most important first. The drives open them, and so does the bookmark button in the car."),
      ticketRows(of((t) => t.kind !== "marked" && !closed.includes(t))), marked.length > 0 && [el("h2", {}, "Marked in the car"), ticketRows(marked)], closed.length > 0 && [el("h2", {}, "Fixed or parked"), ticketRows(closed)]];
  },
  async ticket(id, moment) {
    const t = await get("/api/ticket", {id}), box = el("div", {className: "moment"}), chosen = t.moments.find((m) => String(m.id) === moment) || t.moments[0];
    const put = (state) => async () => { try { await say("/api/ticket-state", {id: t.id, state}); show(); } catch (e) { trouble(e.message); } };
    if (chosen) viewer(box, chosen.id).catch((e) => trouble(e.message));
    return [t.title, el("h1", {}, t.title), el("p", {className: "soft"}, `${STATE[t.state]}. ${t.facts.replay_can_judge ? "A replay of the drives can judge a fix." : "Only new drives can show whether a fix works."}`),
      t.facts.trial && el("p", {}, el("a", {href: `#/trial/${t.facts.trial}`}, `The last trial of a fix, number ${t.facts.trial}`)),
      t.facts.audit && el("details", {}, el("summary", {}, many(t.facts.audit.length, "finding") + " of the audit"), el("ul", {className: "say"}, t.facts.audit.map((a) => el("li", {}, a.what)))),
      el("div", {className: "rate"}, ["fixed", "parked"].includes(t.state) ? el("button", {type: "button", onclick: put("open")}, "Open it again") : el("button", {type: "button", onclick: put("parked")}, "Leave it as it is")),
      t.moments.length ? el("div", {className: "split"}, momentRows(t.moments, chosen.id, (m) => `#/ticket/${t.id}/${m.id}`), box) : el("p", {className: "soft"}, "No moments of it on the drives that are here.")];
  },
  async drives() {
    const o = await get("/api/overview");
    return ["Drives", el("h1", {}, "Drives"), el("div", {className: "wide"}, el("table", {}, el("thead", {}, el("tr", {}, ["Drive", "When", "Driver", "Version"].map((h) => el("th", {}, h)), el("th", {className: "n"}, "With WhiskersPilot"), el("th", {className: "n"}, "Score"))),
      el("tbody", {}, o.drives.map((d) => el("tr", {}, el("td", {}, el("a", {href: `#/drive/${d.drive}`}, short(d.drive))), el("td", {}, day(d.started)), el("td", {}, d.driver || el("span", {className: "meta"}, "not labeled")), el("td", {}, d.version.slice(0, 9)),
        el("td", {className: "n"}, `${d.engaged_km.toFixed(1)} of ${d.km.toFixed(1)} km`), el("td", {className: "n"}, d.total === null ? el("span", {className: "meta"}, "too short") : String(d.total))))))),
      el("p", {className: "meta"}, "Say who drove with ", el("code", {}, "pipeline label DRIVE NAME"), ". It is never guessed.")];
  },
  async drive(name, moment) {
    const d = await get("/api/drive", {drive: name}), box = el("div", {className: "moment"}), chosen = d.moments.find((m) => String(m.id) === moment) || d.moments[0];
    if (chosen) viewer(box, chosen.id).catch((e) => trouble(e.message));
    return [short(name), el("div", {className: "top"}, el("p", {className: "total"}, d.total === null ? "?" : String(d.total), el("small", {}, " of 100")), el("div", {}, el("h1", {}, short(name)),
      el("p", {className: "soft"}, `${day(d.started)}. ${d.engaged_km.toFixed(1)} of ${d.km.toFixed(1)} km with WhiskersPilot, version ${d.version.slice(0, 9)}, ${d.driver ? `${d.driver} drove` : "driver not labeled"}.`))), scorecard(d.card),
      chosen && [el("h2", {}, `${many(d.moments.length, "moment")}`), el("div", {className: "split"}, momentRows(d.moments, chosen.id, (m) => `#/drive/${name}/${m.id}`, false), box)]];
  },
  async trials() {
    const o = await get("/api/overview");
    return ["Trials", el("h1", {}, "Trials"), el("p", {className: "soft"}, "The version in the car and a candidate drive the same recorded road, with the real driving model. A win here is a win in a replay, not on the road."),
      o.trials.length ? trialRows(o.trials) : el("p", {className: "soft"}, "None yet. Try one with ", el("code", {}, "pipeline dream trial BRANCH")), o.watch.length > 0 && [el("h2", {}, "Tried on every new drive"), el("ul", {className: "say"}, o.watch.map((w) => el("li", {}, w.ref)))]];
  },
  async trial(id) {
    const t = await get("/api/trial", {id}), r = t.result, [tone, word] = VERDICT[t.verdict];
    const by = el("input", {required: true, value: who, autocomplete: "off"}), typed = el("input", {required: true, autocomplete: "off", placeholder: t.after.commit.slice(0, 7)}), note = el("input", {required: t.verdict === "mixed", autocomplete: "off"});
    const act = (path, body) => async (e) => { e.preventDefault(); try { await say(path, body()); trouble(""); show(); } catch (x) { trouble(x.message); } };
    return [`Trial ${t.id}`, el("p", {className: "meta"}, `Trial ${t.id}, ${clock(t.at)}`), el("h1", {}, t.name), el("div", {className: "verdict"}, el("strong", {className: tone}, word), el("span", {className: "soft"}, r.why || "")),
      el("p", {className: "soft"}, `${t.after.commit.slice(0, 9)}${Object.entries(t.after.params).map(([k, v]) => `, ${k} ${v}`).join("")} against ${t.before.commit.slice(0, 9)}, on ${r.road_minutes} minutes of recorded road.`),
      el("p", {className: "meta"}, `While it saw the same road, the replayed model was typically ${r.off[0]} m/s² from what the car's own had said for the speed, and ${r.off[1]} m/s² sideways. ${r.dropped ? `${many(r.dropped, "stretch", "stretches")} left out because that was more.` : ""}`),
      r.map && el("p", {className: "meta"}, r.map[1] ? "The new version had the map file that the car has now." : "The new version had no map file: what it does at the map's stop signs isn't in here."),
      r.errors.length > 0 && el("p", {className: "bad"}, `Not everything ran: ${r.errors.map((e) => e.split("\n").pop()).join("; ")}`),
      Object.entries(r.tickets).map(([k, x]) => [el("h2", {}, t.names[k] || k), el("p", {}, el("span", {className: VERDICT[x.verdict][0]}, VERDICT[x.verdict][1]), el("span", {className: "soft"}, `. ${x.why}`)),
        el("div", {className: "wide"}, el("table", {}, el("thead", {}, el("tr", {}, el("th", {}, "Moment"), el("th", {className: "n"}, "Before"), el("th", {className: "n"}, "After"), el("th", {}, ""), el("th", {}, ""))),
          el("tbody", {}, x.moments.map((m) => el("tr", {}, el("td", {}, m.id ? el("a", {href: `#/drive/${m.drive}/${m.id}`}, `${short(m.drive)}, ${at(m)}`) : `${short(m.drive)}, ${at(m)}`), el("td", {className: "n"}, number(m.before, 1)), el("td", {className: "n"}, number(m.after, 1)), el("td", {className: "soft"}, m.unit),
            el("td", {className: WAS[m.is][0]}, WAS[m.is][1]))))))]),
      Object.keys(r.measures).length > 0 && [el("h2", {}, "Everything that was measured"), el("div", {className: "wide"}, el("table", {}, el("thead", {}, el("tr", {}, el("th", {}, ""), el("th", {className: "n"}, "Before"), el("th", {className: "n"}, "After"), el("th", {}, ""), el("th", {}, ""))),
        el("tbody", {}, Object.entries(r.measures).map(([k, m]) => el("tr", {}, el("td", {}, t.words[k].words), el("td", {className: "n"}, number(m.before, t.words[k].digits)), el("td", {className: "n"}, number(m.after, t.words[k].digits)), el("td", {className: "soft"}, t.words[k].unit),
          el("td", {className: ["bad", "", "good"][m.is + 1]}, ["Worse", "", "Better"][m.is + 1]))))))],
      r.not_replayed.length > 0 && el("details", {}, el("summary", {}, `${many(r.not_replayed.length, "changed file")} that a replay doesn't run`), el("ul", {className: "say"}, r.not_replayed.map((f) => el("li", {}, f)))),
      t.can_approve && el("section", {className: "approve"}, el("h3", {}, t.approved ? "Approved" : "Approve it for the car"),
        t.approved ? [el("p", {className: "soft"}, `By ${t.approvals[0].by}, ${clock(t.approvals[0].at)}. Nothing is installed by that. With the car parked, somebody runs `, el("code", {}, `pipeline dream install ${t.id}`), " in a terminal."),
          el("form", {onsubmit: act("/api/withdraw", () => ({trial: t.id, by: who || t.approvals[0].by}))}, el("button", {}, "Take it back"))] :
          [el("p", {className: "soft"}, "This says that you want this exact commit in the car. It installs nothing."), t.gate && el("p", {className: "warn"}, `Before it can be installed: ${t.gate}`),
            el("form", {onsubmit: act("/api/approve", () => { who = by.value.trim(); return {trial: t.id, typed: typed.value, by: by.value, note: note.value}; })}, el("label", {}, "Your name", by), el("label", {}, `Type ${t.after.commit.slice(0, 7)}`, typed),
              el("label", {}, t.verdict === "mixed" ? "It makes something else worse. Why do you want it anyway?" : "Note, if you like", note), el("div", {}, el("button", {className: "go"}, "Approve")))])];
  },
  async comfort() {
    const c = await get("/api/comfort"), names = Object.keys(c.profiles);
    return ["Comfort", el("h1", {}, "What feels right"), el("p", {className: "soft"}, "Learned from how somebody drives, where they take over, and what they say about moments here. It changes nothing by itself."),
      names.length === 0 && el("p", {}, "Nothing yet."), names.map((n) => { const p = c.profiles[n]; return [el("h2", {}, n === "not labeled" ? "Drives without a driver's name" : n[0].toUpperCase() + n.slice(1)), el("p", {className: "meta"}, `${many(p.drives, "drive")}, ${many(p.ratings, "rating")}`),
        Object.entries(p.tastes).map(([k, t]) => el("div", {className: "taste"}, el("span", {}, c.tastes[k].words[0].toUpperCase() + c.tastes[k].words.slice(1)), el("b", {}, `${t.value} ${c.tastes[k].unit}`),
          el("span", {className: "meta"}, `${t.low} to ${t.high}. ${t.count ? `Seen ${many(t.count, "time")} on ${many(t.drives, "drive")}` : "Nothing seen"}${t.known ? "." : `. Still learning: it takes ${c.enough} on ${c.drives} drives.`}`))),
        el("h3", {className: "then"}, "What that would mean"), el("ul", {className: "say"}, p.proposals.map((x) => el("li", {className: x.ready ? "" : "meta"}, x.say, x.ready ? "" : " (too early to act on)")))]; })];
  },
};

let shown = "";
async function show() {
  const [name, ...rest] = location.hash.replace(/^#\/?/, "").split("/").map(decodeURIComponent), key = `${name}/${rest[0] || ""}`;
  document.querySelectorAll("nav a").forEach((a) => a.dataset.page && name.startsWith(a.dataset.page.replace(/s$/, "")) || !a.dataset.page && !name ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  try {
    const [title, ...content] = await (PAGES[name] || PAGES[""])(...rest);
    if (location.hash.replace(/^#\/?/, "").split("/").map(decodeURIComponent).join() !== [name, ...rest].join()) return;
    const list = page.querySelector(".split > .rows"), down = list && key === shown ? [list.scrollTop, scrollY] : null;
    page.replaceChildren(...content.flat(9).filter((c) => c !== null && c !== undefined && c !== false && c !== ""));
    document.title = `${title} | Dream Drive`;
    if (down) { page.querySelector(".split > .rows").scrollTop = down[0]; scrollTo(0, down[1]); } else if (shown) { scrollTo(0, 0); page.focus({preventScroll: true}); }
    shown = key;
    trouble("");
  } catch (e) {
    trouble(e instanceof TypeError && !navigator.onLine ? "No connection to the page's program." : e.message);
  }
}
addEventListener("hashchange", show);
show();
