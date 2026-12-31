"use strict";
// Everything that comes from a conversation is put in as text, never as HTML.
const $ = (id) => document.getElementById(id);
const STATES = {blocked: "Blocked", failed: "Failed", limit: "Usage limit", working: "Working", waiting: "Waiting", idle: "Idle", done: "Done", stopped: "Stopped", passed: "Passed", unknown: "Not finished"};
const WHO = {person: "You", agent: "Agent", tool: "Tool", result: "Result", note: "Note"};
const PAGES = ["sessions", "branches", "tests", "plans", "improvements", "hardware", "search"];
const VERSION = document.querySelector("meta[name=version]").content;
const PHONE = document.querySelector("meta[name=place]").content === "phone";  // through public.py, from anywhere, after signing in
const MANY = 12;
let data = null, plans = null, hits = null, chat = null, source = "", quiet = false, all = false, allOthers = false, lostSince = 0, drawn = "", turn = 0, fresh = 0;
let everything = false;  // other projects too. A new tab starts without them; this one remembers
try { everything = sessionStorage.getItem("everything") === "1"; } catch { /* then not */ }
let at = {page: "sessions", words: "", kind: "", id: "", extra: ""};

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k in node && k !== "list") node[k] = v;
    else node.setAttribute(k, v);
  }
  node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== "" && c !== false));
  return node;
}

class Slow extends Error {}  // the PC is there, but can't say it right now

async function get(path, query = {}, patience = 60000, stop = new AbortController()) {
  const timer = setTimeout(() => stop.abort(new DOMException("No answer in time", "TimeoutError")), patience);
  try { return await ask(path, query, stop.signal); } finally { clearTimeout(timer); }
}

async function ask(path, query, signal) {
  const answer = await fetch(`${path}?${new URLSearchParams(query)}`, {cache: "no-store", signal});
  if (answer.status === 401) location.replace("/login");
  if (answer.status === 502 || answer.status === 504) throw new Slow("Your PC is on, but this page's program isn't running there. It starts again by itself.");  // only Tailscale answers
  if (answer.status === 503) throw new Slow((await answer.json().catch(() => ({}))).error || "Your PC is very busy right now.");
  if (!answer.ok) throw new Error(answer.status === 404 ? "It isn't there anymore." : "The page's program had a problem with this.");
  return answer.json();
}

// *** words for times and states ***

const now = () => Date.now() / 1000;
const lasts = (s) => s < 90 ? "1 min" : s < 5400 ? `${Math.round(s / 60)} min` : s < 129600 ? `${Math.round(s / 3600)} h` : `${Math.round(s / 86400)} days`;
const ago = (t) => now() - t < 60 ? "just now" : `${lasts(now() - t)} ago`;
const day = (t) => new Date(t * 1000).toDateString() === new Date().toDateString() ? "Today" : new Date(t * 1000).toLocaleDateString([], {weekday: "long", month: "long", day: "numeric"});
const hour = (t) => new Date(t * 1000).toLocaleTimeString([], {hour: "numeric", minute: "2-digit"});
const clock = (t) => t ? `${new Date(t * 1000).toLocaleDateString([], {month: "short", day: "numeric"})}, ${hour(t)}` : "";
const when = (t, text) => !t ? "" : el("time", {dateTime: new Date(t * 1000).toISOString(), title: clock(t)}, text || ago(t));

const NAMES = {claude: "Claude", dsh: "DeepSeek"};
const inScope = (x) => everything || x.ours;
const label = (s) => s.state === "blocked" && !s.ours ? "Asks something" : s.state === "blocked" && s.place === "earlier" ? "Never answered" : s.state === "blocked" && s.place === "assistant" ? "Needs the assistant" : s.state === "blocked" ? "Needs you" : STATES[s.state] || s.state;
const tone = (s) => s.place === "earlier" || !s.ours ? "old" : s.state;
const VERBS = {blocked: "asked", failed: "failed", limit: "stopped", working: "last message", waiting: "last message", done: "finished"};
const age = (s) => `${VERBS[s.state] || "last active"} ${ago(s.updated)}`;
function why(s) {
  if (s.state !== "limit") return s.why || s.doing;
  if (!s.resets) return s.why;
  return s.resets > now() ? `Nothing to decide. The limit resets in ${lasts(s.resets - now())}, ${clock(s.resets)}.` : `The limit reset ${ago(s.resets)}. It goes on when you tell it to.`;
}
const done = (s) => s.steps.filter((x) => x.state === "completed").length;
const link = (href, text) => /^(https:\/\/|http:\/\/127\.0\.0\.1:)/.test(href) ? el("a", {href, target: "_blank", rel: "noreferrer"}, text) : el("span", {}, text);
const has = (words, ...texts) => !words || texts.join(" ").toLowerCase().includes(words.toLowerCase());
function marked(text, words) {
  const i = words ? text.toLowerCase().indexOf(words.toLowerCase()) : -1;
  return i < 0 ? [text] : [text.slice(0, i), el("mark", {}, text.slice(i, i + words.length)), text.slice(i + words.length)];
}

// *** where we are: the address says it, so a reload and the back button work ***

const address = (page, ...rest) => `#/${[page === "search" ? `search=${at.words}` : page, ...rest].filter((x) => x !== "" && x !== undefined).map(encodeURIComponent).join("/")}`;
const here = (...rest) => address(at.page, ...rest);
function read() {
  let parts;
  try { parts = location.hash.replace(/^#\/?/, "").split("/").map(decodeURIComponent); } catch { parts = []; }
  const [first = "", kind = "", id = "", extra = ""] = parts, [page, ...words] = first.split("=");
  return {page: PAGES.includes(page) ? page : "sessions", words: words.join("="), kind, id, extra};
}

function route() {
  const before = at;
  at = read();
  const samePage = before.page === at.page && before.words === at.words;
  if (!samePage) { all = allOthers = false; $("list").scrollTop = 0; if (at.page !== "search") $("search").q.value = ""; }
  else if (at.page === "hardware" && before.kind !== at.kind) $("list").scrollTop = 0;
  if (at.page === "search" && !samePage) search();
  if (at.page === "plans") loadPlans();
  if (at.page === "improvements") loadBetter();
  if (at.page === "sessions") loadGoals();
  if (at.page === "hardware") loadGear();
  document.body.classList.toggle("reading", Boolean(at.id));
  draw(true);
  openDetail();
}

// *** lists ***

const part = (title, count, note) => el("h3", {className: "part"}, title, el("span", {}, String(count)), note ? el("span", {}, note) : "");
const empty = (text, ...more) => el("div", {className: "empty"}, el("p", {}, text), ...more);
const skeleton = () => el("div", {className: "skeleton", "aria-label": "Loading"}, ...Array.from({length: 5}, () => el("i")));
const current = (node, yes) => { if (yes) node.setAttribute("aria-current", "true"); return node; };
const failure = (e, again) => empty(e.name === "TimeoutError" ? "No answer in time." : e.message === "Failed to fetch" ? "No connection to the page's program." : e.message, el("button", {onclick: again}, "Try again"));

function sessionRow(s) {
  const facts = [NAMES[s.source], s.ours ? "" : s.folder, s.kind === "helper" ? "helper" : "", s.tree, s.eta ? `about ${lasts(s.eta)} left` : ""].filter(Boolean).join(", ");
  return current(el("a", {className: "row", href: here("session", s.id), "data-id": s.id}, el("strong", {}, s.name), when(s.updated, age(s)),
    el("p", {}, el("span", {className: `state ${tone(s)}`}, label(s)), why(s) ? `: ${why(s)}` : ""),
    el("span", {className: "meta"}, s.steps.length ? [el("progress", {max: s.steps.length, value: done(s), "aria-label": "Steps done"}), `${done(s)} of ${s.steps.length} steps, `] : "", facts)), at.id === s.id);
}

function sessionList(words) {
  const fits = data.sessions.filter((s) => (!source || s.source === source) && has(words, s.name, s.why, s.doing, s.tree, s.folder, label(s), NAMES[s.source]));
  const mine = fits.filter((s) => s.ours), others = fits.filter((s) => !s.ours).sort((a, b) => b.updated - a.updated);
  const chips = el("div", {className: "chips"}, el("div", {className: "choice", role: "group", "aria-label": "Whose sessions"}, ...[["", "Both"], ["claude", "Claude"], ["dsh", "DeepSeek"]].map(([key, name]) =>
    el("button", {"data-source": key, "aria-pressed": String(source === key), onclick: () => { source = key; draw(true); }}, name))), scopeButton());
  const rows = (where) => mine.filter((s) => s.place === where).sort((a, b) => b.updated - a.updated);
  const out = [chips], attention = rows("attention"), assistant = rows("assistant"), failed = rows("failed"), earlier = rows("earlier");
  if (attention.length) out.push(part("Needs you", attention.length), ...attention.map(sessionRow));
  else if (!words) out.push(el("p", {className: "calm"}, "Nothing needs you right now."));
  if (!words) out.push(goalBars());
  if (assistant.length) out.push(part("Needs the assistant", assistant.length, "not you"), ...assistant.map(sessionRow));
  if (failed.length) out.push(part("Failed", failed.length), ...failed.map(sessionRow));
  for (const [where, title, note] of [["working", "Working"], ["limit", "Stopped by a usage limit", "nothing to decide"]])
    if (rows(where).length) out.push(part(title, rows(where).length, note), ...rows(where).map(sessionRow));
  if (earlier.length) out.push(part("Earlier", earlier.length), ...(all || words ? earlier : earlier.slice(0, MANY)).map(sessionRow));
  if (earlier.length > MANY && !all && !words) out.push(el("button", {className: "more", onclick: () => { all = true; draw(true); }}, `Show all ${earlier.length}`));
  if (everything && others.length) {  // apart, whatever their state: nothing there is an alarm here
    out.push(part("Other projects", others.length), ...(allOthers || words ? others : others.slice(0, MANY)).map(sessionRow));
    if (others.length > MANY && !allOthers && !words) out.push(el("button", {className: "more", onclick: () => { allOthers = true; draw(true); }}, `Show all ${others.length} of other projects`));
  }
  if (!mine.length && !(everything && others.length)) {
    const hidden = !everything && others.length ? ` All projects shows ${others.length} more.` : "";
    out.push(empty(words ? `No session fits "${words}".${hidden} Press Enter to search inside the conversations.` : `No ${source ? `${NAMES[source]} ` : ""}sessions about WhiskersPilot.${hidden}`));
  }
  return out;
}

function scopeButton() {
  if (data?.only) return "";
  return el("button", {id: "scope", "aria-pressed": String(everything), title: "Off: only WhiskersPilot. On: every project on this computer", onclick: () => {
    everything = !everything;
    try { sessionStorage.setItem("everything", everything ? "1" : "0"); } catch { /* only this page then */ }
    if (at.page === "search") search(); else draw(true);
  }}, "All projects");
}

const checkLine = (t, name, c) => el("div", {className: "check"}, el("span", {className: `state ${!t.newest ? "old" : c.state === "waiting" ? "waiting-check" : c.state}`}, STATES[c.state] || c.state), " ",
  c.log ? el("a", {href: address("tests", "log", t.id, name)}, name) : name, c.why ? el("span", {className: "meta"}, `: ${c.why}`) : "");

function branchList(words) {
  const rows = data.branches.filter((b) => has(words, b.name, b.subject, b.tree)).map((b) => {
    const t = data.tests.find((x) => x.branch === b.name && x.finished), checks = t ? Object.entries(t.checks) : [];
    const count = (state) => checks.filter(([, c]) => c.state === state).length;
    const sum = ["failed", "passed", "waiting"].filter(count).map((s) => `${count(s)} ${s}`).join(", ");
    return el("tr", {}, el("td", {}, b.link ? link(b.link, b.name) : el("strong", {}, b.name), el("div", {className: "meta"}, b.subject)),
      el("td", {}, `${b.ahead} ahead, ${b.behind} behind`, b.pushed ? "" : el("div", {className: "limit"}, "Not pushed")), el("td", {}, b.tree || el("span", {className: "meta"}, "No worktree")), el("td", {}, when(b.at)),
      el("td", {}, t ? [el("a", {href: "#/tests"}, sum), t.newest ? "" : el("div", {className: "meta"}, `for ${t.commit}, not the newest commit`)] : el("span", {className: "meta"}, "Not tested by the pipeline")));
  });
  return rows.length ? [el("table", {}, el("tr", {}, ...["Branch", "Against whiskerspilot", "Worktree", "Last commit", "Tests"].map((h) => el("th", {}, h))), ...rows)] : [empty(words ? `No branch fits "${words}".` : "No branches found.")];
}

function testList(words) {
  const runs = data.tests.filter((t) => has(words, t.branch, t.commit, ...Object.entries(t.checks).flatMap(([n, c]) => [n, c.state, c.why])));
  if (!runs.length) return [empty(words ? `No test run fits "${words}".` : "No test runs yet. `pipeline gate` makes one.")];
  return runs.flatMap((t) => [el("h3", {className: "part"}, t.branch, el("span", {}, t.commit), el("span", {}, ago(t.at)), t.newest ? "" : el("span", {}, "an older commit")),
    el("div", {className: "row"}, el("div", {}, ...(Object.keys(t.checks).length ? Object.entries(t.checks).map(([n, c]) => checkLine(t, n, c)) : [el("span", {className: "meta"}, "Still running, or cut off: no result here.")])))]);
}

function planList(words) {
  if (plans instanceof Error) return [failure(plans, loadPlans)];
  if (!plans) return [skeleton()];
  const fits = plans.filter((p) => has(words, p.title, p.name)), mine = fits.filter(inScope), hidden = fits.length - mine.length;
  const chips = el("div", {className: "chips"}, scopeButton());
  return mine.length ? [chips, ...mine.map((p) => current(el("a", {className: "row", href: here("plan", p.name)}, el("strong", {}, p.title), when(p.updated)), at.id === p.name))] :
    [chips, empty(`${words ? `No plan fits "${words}". Press Enter to search inside them.` : "No plans about WhiskersPilot."}${hidden ? ` All projects shows ${hidden} more.` : ""}`)];
}

function searchList() {
  if (hits instanceof Error) return [failure(hits, search)];
  if (!hits) return [el("p", {className: "calm"}, `Searching for "${at.words}"`), skeleton()];
  const out = [el("div", {className: "chips"}, scopeButton()), el("p", {className: "calm"}, `${hits.hits.length || "Nothing"} found for "${at.words}"${everything ? " in all projects" : " in WhiskersPilot"}.${hits.whole ? "" : " Not everything was searched: it was too much, or is still being looked through for passwords."}`)];
  for (const [kind, title] of [["plan", "Plans"], ["branch", "Branches"], ["test", "Tests"], ["conversation", "Conversations"]]) {
    const mine = hits.hits.filter((h) => h.kind === kind);
    if (!mine.length) continue;
    out.push(part(title, mine.length), ...mine.map((h) => {
      const href = kind === "conversation" ? here("session", h.id, h.open) : kind === "plan" ? here("plan", h.id) : kind === "test" ? here("log", h.id, h.check) : address("branches");
      return current(el("a", {className: "row", href}, el("strong", {}, h.name), when(h.at), el("p", {}, ...marked(h.text, at.words)), h.who ? el("span", {className: "meta"}, WHO[h.who]) : ""), at.id === h.id && at.extra === String(h.open || h.check || ""));
    }));
  }
  return out;
}

// *** what got better: clips from the simulator and from real drives. Nothing of a clip is loaded before it is wanted ***

const HOW = {car: "In your car now", back: "Not in the test version, back with the next one", live: "Live on your phone and PC", next: "In the next versions", testing: "Being built and tested", open: "Not solved yet", later: "Planned for later"};
const TOPICS = {stops: "Stops", cars: "Cars ahead", turns: "Steering", route: "Navigation", night: "Night", screens: "Screen", cloud: "Cloud and phone", workshop: "Workshop"};
const SHORT = {car: "in your car", back: "back with the next version", live: "live", next: "next", testing: "being tested", open: "not solved", later: "for later"};
const KINDS = [["", "All", []], ["car", "In your car", ["car", "live"]], ["next", "Coming next", ["next", "back"]], ["testing", "Being tested", ["testing"]], ["open", "Not solved or later", ["open", "later"]]];
const VIEWS = {new: "Newest first", topic: "By topic", version: "By version"};
const RUN = {passed: "Its tests passed", failed: "Its tests failed", running: "Its tests are running"};
let better = null, betterSign = "", only = "", kind = "", view = "new", target = "";  // only: a topic, kind: of KINDS, target: the improvement one wants to see
const wide = new Set();  // the parts that show all they have
const opened = new Set();  // the improvements that are open, also after a filter

async function loadBetter() {
  let got;
  try { got = await get("/api/improvements"); } catch (e) { got = better && !(better instanceof Error) ? better : e; }
  const sign = got instanceof Error ? got.message : JSON.stringify(got, (k, v) => k === "at" && v === got.at ? undefined : v);
  if (sign === betterSign) { better = got; return; }  // a clip that plays goes on
  better = got;
  betterSign = sign;
  if (at.page === "improvements") draw(true);
}

const badge = (kind) => el("b", {className: `kind ${kind === "SIM" ? "sim" : kind === "REAL DRIVE" ? "real" : ""}`}, kind);

// Looked at again while it is open. Not while a clip plays: it would be gone
setInterval(() => { if (at.page === "improvements" && !document.hidden && ![...document.querySelectorAll("video")].some((v) => !v.paused)) loadBetter(); }, 60000);

function player(c) {
  const facts = `${c.kind}. ${[c.role, c.version, c.when].filter(Boolean).join(", ")}`, shape = {width: c.width, height: c.height};
  const poster = el("img", {loading: "lazy", decoding: "async", ...shape, alt: `${facts}. ${c.caption}`, src: `/media/${c.poster}`});  // lazy before the address, or it is loaded at once
  const frame = el("div", {className: "frame"});
  if (!c.src) frame.append(el("a", {href: `/media/${c.poster}`, target: "_blank"}, poster));
  else {
    const start = el("button", {type: "button", className: "play", "aria-label": `Play: ${facts}`, onclick: () => frame.play()}, poster, el("span", {className: "go", "aria-hidden": "true"}, `${Math.round(c.seconds)} s`));
    frame.append(start);
    frame.play = (again) => {
      let v = frame.querySelector("video");
      if (!v) {
        v = el("video", {src: `/media/${c.src}`, poster: `/media/${c.poster}`, controls: true, preload: "auto", ...shape, "aria-label": facts});
        v.muted = true;  // there is no sound in them, and a phone only starts what is muted
        v.playsInline = true;
        v.setAttribute("playsinline", "");
        v.addEventListener("error", () => { v.replaceWith(start); note.textContent = "That clip didn't load. Try it again."; });
        start.replaceWith(v);
        note.textContent = "";
      }
      if (again) v.currentTime = 0;
      v.play().catch(() => {});  // then its own controls are there
    };
  }
  const note = el("span", {className: "failed", role: "status"});
  const which = {car: `${c.version}, the version in your car`, older: `${c.version}, your car has a newer one`, newer: `${c.version}, not in your car yet`}[c.beside] || c.version || "";
  return el("figure", {className: `clip${c.wide ? " wide" : ""}`}, el("p", {className: "tags"}, ...c.kind.split(" + ").map(badge), el("strong", {}, c.role), which ? el("span", {}, which) : ""),
    frame, el("figcaption", {}, c.caption, el("span", {className: "meta"}, c.when), note));
}

function clips(g) {
  const all_ = g.clips.map(player), moving = all_.filter((_, i) => g.clips[i].src);
  return el("div", {className: "clips"}, el("div", {className: "over"}, el("h4", {}, g.title), moving.length > 1 ? el("button", {type: "button", onclick: () => { for (const f of moving) f.querySelector(".frame").play(true); }}, moving.length > 2 ? "Play all" : "Play both") : ""),
    el("div", {className: "side"}, ...all_));
}

const goTo = (id) => { const there = $(id); there.scrollIntoView({block: "start", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth"}); there.focus({preventScroll: true}); };

// What one wants to know about it at a glance
const stands = (i) => i.off ? "In your car, switched off" : i.status === "car" ? (i.driven ? "In your car" : "In your car, not driven yet") : i.status === "next" && i.comes ? `Comes with ${i.comes}` :
  {live: "Live", next: "Comes next", back: "Back with the next version", testing: "Being tested", open: "Not solved yet", later: "Planned for later"}[i.status];
const dated = (t) => !t ? "" : new Date(t * 1000).toDateString() === new Date().toDateString() ? `today, ${hour(t)}` : new Date(t * 1000).toLocaleDateString([], {month: "short", day: "numeric"});

// Closed it is small, so that many can be seen at a glance. The words and clips are inside, and aren't loaded before it is opened
function card(i) {
  const shown = i.groups.flatMap((g) => g.clips), moving = shown.filter((c) => c.src), pick = moving[moving.length - 1] || shown[shown.length - 1];
  const kinds = ["REAL DRIVE", "SIM", "SCREEN"].filter((k) => shown.some((c) => c.kind.split(" + ").includes(k)));
  const thumb = el("img", {loading: "lazy", decoding: "async", alt: "", width: 640, height: 400});
  if (pick?.kind === "SCREEN") thumb.className = "whole";
  if (pick) thumb.src = `/media/${pick.poster}`;
  const box = el("details", {className: "better", id: `better-${i.id}`, tabIndex: -1, open: opened.has(i.id)}, el("summary", {}, el("span", {className: `thumb${pick ? "" : " none"}`}, pick ? thumb : TOPICS[i.topic], kinds.length ? el("span", {className: "tags"}, ...kinds.map(badge)) : ""),
    el("span", {className: "gist"}, el("h4", {}, i.title), el("span", {className: "short"}, i.short), el("span", {className: "stand"}, el("b", {className: `pill is-${i.off ? "off" : i.status}`}, stands(i)), i.since ? el("span", {}, dated(i.since)) : ""))));
  const fill = () => {
    if (box.children.length > 1) return;
    const later = ["next", "testing", "back"].includes(i.status);
    box.append(el("div", {className: "inside"}, el("p", {className: "result"}, i.result), i.switched ? el("p", {className: "off"}, `${later ? "Will be switched" : "Switched"} ${i.switched} for your drives.`) : "", ...i.groups.map(clips),
      folded(`how-${i.id}`, "How it works, and how it was checked", "", () => [el("p", {}, i.what), el("p", {}, i.proof, i.overtaken ? " Since this was written, the car has been driven with it." : ""),
        i.commits?.length ? el("p", {className: "meta"}, `Came with ${i.commits.join(", ")}.`) : ""])));
  };
  if (box.open) fill();
  // toggle comes a moment later: one would see it grow twice, and a filter pressed right after it would close it again
  box.firstChild.addEventListener("click", () => { fill(); opened[box.open ? "delete" : "add"](i.id); });
  box.addEventListener("toggle", (e) => {
    if (e.target !== box) return;
    opened[box.open ? "add" : "delete"](i.id);
    if (box.open) fill(); else for (const v of box.querySelectorAll("video")) v.pause();
  });
  return box;
}

const tested = (t) => t ? el("a", {href: t.link, target: "_blank", rel: "noreferrer", className: `run ${t.state}`}, RUN[t.state]) : "";
const count = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

function carNow() {
  const v = better.car;
  if (!v) return "";
  const read = !v.asked ? "The 3X hasn't been asked yet, this is from the release's log." : v.silent && now() - v.asked > 600 ? `The 3X last answered ${ago(v.asked)}. It is probably switched off.` : `Read from the 3X itself, ${ago(v.asked)}.`;
  return el("div", {className: `version car${v.trial ? " trial" : ""}`}, el("h3", {}, HOW.car, " ", el("code", {}, v.commit)),
    v.trial ? el("p", {className: "not-for-road"}, "A test version, not for the road. ", v.road ? `The last one for driving was ${v.road}.` : "") : "",
    el("p", {}, `Installed ${clock(v.at)}. `, tested(v.tests)),
    v.driven === false && !v.trial ? el("p", {}, "Not driven yet. Before its first drive: one start in Park, so that its gas and brake and the power steering can be read.") : "",
    el("p", {className: "meta"}, read));
}

function nextOnes(items) {
  if (!better.car) return "";
  if (!better.builds.length) return el("div", {className: "version"}, el("h3", {}, "Next versions"), el("p", {}, "None is chosen yet."));
  const one = (b, n) => {
    const brings = [...items.filter((i) => i.status === "next" && i.comes === (b.name || b.commit)).map((i) => i.title), ...b.undescribed.map((u) => `${u.text} (no entry yet)`)];
    return folded(`build-${b.name || b.commit}`, el("span", {}, `${n + 1}. `, el("b", {}, b.name || b.commit)), brings.length ? `${brings.length} new` : "small changes", () => [el("p", {className: "meta"}, el("code", {}, b.commit), " ", tested(b.tests), b.said === "not ready" ? " Not ready yet." : ""),
      el("ul", {}, ...(brings.length ? brings : [count(b.changes, "smaller change")]).map((t) => el("li", {}, t)))]);
  };
  return el("div", {className: "version next"}, el("h3", {}, "Next versions, in this order"), ...better.builds.map(one));
}

// Where the release's log, the 3X and the words here don't agree
function doubts() {
  const driven = better.items.filter((i) => i.overtaken), all_ = [...better.mismatch, ...better.undescribed.map((u) => `In your car, but without an entry here yet: ${u.text}`),
    ...(driven.length ? [`You have driven with these since their text was written, so it can be out of date: ${driven.map((i) => i.title).join("; ")}.`] : [])];
  return all_.length ? el("div", {className: "note doubts"}, folded("doubts", "Doesn't fit together yet", all_.length, () => [el("ul", {}, ...all_.map((t) => el("li", {}, t)))])) : "";
}

// Long lists stay closed. What is in them is only made when somebody looks
function folded(id, title, n, make, ...more) {
  const box = el("details", {className: "folded", id, open: opened.has(id)}, el("summary", {}, title, n === "" ? "" : el("span", {className: "meta"}, String(n))));
  const fill = () => { if (box.children.length === 1) box.append(el("div", {className: "inside"}, ...make())); };
  if (box.open) fill();
  box.firstChild.addEventListener("click", fill);
  box.addEventListener("toggle", () => { opened[box.open ? "add" : "delete"](id); if (box.open) fill(); });
  return box;
}
const lines = (list) => el("ul", {className: "lines"}, ...list.map((c) => el("li", {}, c.text, " ", el("code", {}, c.commit))));

function workingNow(words) {
  const busy = (data?.sessions || []).filter((s) => s.ours && s.place === "working" && has(words, s.name, s.doing)), trees = better.branches.filter((b) => has(words, b.name, ...b.changes.map((c) => c.text)));
  if (!busy.length && !trees.length) return "";
  const sum = [busy.length && count(busy.length, "session"), trees.length && count(trees.length, "branch", "branches")].filter(Boolean).join(", ");
  return folded("part-now", "Being worked on right now", sum, () => [
    ...busy.map((s) => el("a", {className: "busy", href: address("sessions", "session", s.id)}, el("b", {}, s.name), el("span", {}, s.doing || "Working"))),
    ...trees.map((b) => folded(`branch-${b.name}`, el("span", {}, el("b", {}, b.name.replace("whiskerspilot-", "")), ` ${b.changes[0].text}`), "", () => [
      el("p", {className: "meta"}, `${count(b.changes.length, "change")} not in your car or the next version. Newest ${ago(b.at)}. `, tested(b.tests)), lines(b.changes)]))]);
}

// From anywhere to one improvement
function showBetter(id) {
  opened.add(id);
  target = id;
  only = kind = "";
  $("search").q.value = "";
  if (at.page !== "improvements") location.hash = address("improvements"); else draw(true);
}

function askedFor(words) {
  const byId = Object.fromEntries(better.items.map((i) => [i.id, i])), fits = better.asked.filter((a) => has(words, a.said, a.answer));
  if (!fits.length) return "";
  const show = showBetter;
  return el("section", {}, folded("asked", "Everything you asked for", fits.length, () => fits.map((a) => el("div", {className: "ask"}, el("p", {}, a.n ? el("span", {className: "meta"}, `Note ${a.n}. `) : "", a.said),
    a.answer ? el("p", {className: "meta"}, a.answer) : "", ...(a.items || []).filter((id) => byId[id]).map((id) => el("button", {type: "button", onclick: () => show(id)}, byId[id].title, el("span", {className: `how ${byId[id].status}`}, SHORT[byId[id].status])))))));
}

function betterList(words) {
  if (better instanceof Error) return [failure(better, () => { betterSign = ""; loadBetter(); })];
  if (!better) return [skeleton()];
  if (!better.items.length) return [empty("Nothing to show here yet.")];
  const fits = better.items.filter((i) => has(words, i.title, i.short, i.what, i.result, i.proof, stands(i), TOPICS[i.topic])), states = Object.fromEntries(KINDS.map(([key, , of]) => [key, of]));
  const ofTopic = fits.filter((i) => !only || i.topic === only), items = ofTopic.filter((i) => !kind || states[kind].includes(i.status)).sort((a, b) => b.since - a.since);
  const where = (...some) => items.filter((i) => some.includes(i.status)), plain = !words && !only && !kind;
  // [key, title, its improvements, how many at first]
  let parts;
  if (view === "topic") parts = Object.keys(TOPICS).map((t) => [t, TOPICS[t], items.filter((i) => i.topic === t), 4]);
  else if (view === "version") {
    const came = (i) => i.status === "next" ? `next-${i.comes}` : ["car", "back"].includes(i.status) ? better.versions.find((v) => v.at === i.since)?.commit || "before" : i.status;
    parts = [...better.builds.map((b) => [`next-${b.name || b.commit}`, b.name || b.commit]).reverse(), ...better.versions.map((v) => [v.commit, `In your car since ${clock(v.at)}`]), ["before", "In your car before that"], ["live", "Live on your phone and PC"], ["testing", HOW.testing], ["open", HOW.open], ["later", HOW.later]]
      .map(([key, title]) => [key, title, items.filter((i) => came(i) === key), 4]);
  } else if (!plain) parts = [["found-ones", words ? `Fits "${words}"` : KINDS.find(([key]) => key === kind)[1], items, 12]];
  else {
    const here_ = where("car", "back", "live"), new_ = here_.slice(0, 6);
    parts = [["landed", "Just landed", new_, 6], ["next", "Coming next", where("next"), 6], ["testing", "Being built and tested", where("testing"), 4], ["earlier", "Earlier, and still with you", here_.slice(6), 6], ["open", "Not solved yet, or for later", where("open", "later"), 4]];
  }
  parts = parts.filter(([, , some]) => some.length);
  const section = ([key, title, some, few]) => {
    const all_ = wide.has(key), rest = some.filter((i, n) => all_ || n < few || i.id === target);
    return el("section", {}, el("h3", {className: "how", id: `part-${key}`, tabIndex: -1}, title, el("span", {className: "meta"}, String(some.length))), el("div", {className: "cards"}, ...rest.map(card)),
      rest.length < some.length ? el("button", {type: "button", className: "more", onclick: () => { wide.add(key); draw(true); }}, `Show all ${some.length}`) : "");
  };
  const choose = (label_, value, options, set) => el("select", {"aria-label": label_, onchange: (e) => { set(e.target.value); draw(true); }}, ...options.map(([key, name]) => el("option", {value: key, selected: key === value}, name)));
  const filters = el("div", {className: "filters"}, el("div", {className: "choice", role: "group", "aria-label": "Where it is"}, ...KINDS.map(([key, name, of]) =>
    el("button", {"aria-pressed": String(kind === key), onclick: () => { kind = key; draw(true); }}, name, el("span", {className: "meta"}, String(key ? ofTopic.filter((i) => of.includes(i.status)).length : ofTopic.length))))),
  choose("Topic", only, [["", "All topics"], ...Object.entries(TOPICS)], (v) => { only = v; }), choose("Order", view, Object.entries(VIEWS), (v) => { view = v; }));
  // what one has to know just because it is in the car, and what it doesn't do yet
  const warnings = better.items.filter((i) => i.beware && (i.always || i.status !== "car")), old = now() - better.at > 1200, rank = ["open", "testing", "next", "back", "car"],
    seen = better.found.filter((f) => has(words, f.what, f.state)), faults = rank.flatMap((s) => seen.filter((f) => f.status === s)), checks = seen.filter((f) => !f.status);
  const log = better.versions.map((v) => [v, v.changes.filter((c) => has(words, c.text, c.commit))]).filter(([, c]) => c.length);
  return [el("div", {className: "betters"}, better.at && !old && !better.problems.length ? "" : el("p", {className: "beware"}, better.at ? `This was put together ${ago(better.at)}${better.problems.length ? `, without ${better.problems.join(", ")}` : ""}, so it may be out of date.` : "Where each one is now isn't known at the moment."),
    plain ? el("div", {className: "versions"}, carNow(), nextOnes(better.items)) : "", plain ? doubts() : "",
    plain && warnings.length ? el("div", {className: "note"}, folded("beware", "Be ready to brake or steer yourself", warnings.length, () => [el("ul", {}, ...warnings.map((i) => el("li", {}, i.beware)))])) : "",
    filters, ...parts.map(section), parts.length ? "" : empty(words ? `No improvement fits "${words}".` : "None right now."),
    ...only || kind ? [] : [el("div", {className: "rest"}, el("h3", {className: "how"}, "Look things up"), askedFor(words), workingNow(words),
      log.length ? folded("log", "Every change, by version", log.length, () => log.map(([v, c]) => folded(`version-${v.commit}`, el("span", {}, el("b", {}, clock(v.at)), " ", el("code", {}, v.commit)), c.length, () => [lines(c)]))) : "",
      ...[["found", "Faults we looked for and found ourselves", faults], ["checked", "Checked, with nothing to mend, and notes", checks]].map(([key, title, some]) => some.length ? folded(key, title, some.length,
        () => some.map((f) => el("div", {className: "ask"}, el("p", {}, f.what), el("p", {className: "meta"}, f.status ? el("span", {className: `how ${f.status}`}, `${SHORT[f.status]}. `) : "", f.state)))) : "")), gearCard()],
    el("p", {className: "meta legend"}, badge("REAL DRIVE"), " is your own recording. ", badge("SIM"), ` is simulated, never the car on the road. This page follows the versions by itself. As of ${clock(better.at)}.`))];
}

// *** how far the big things are, on the Sessions page: next to the list, on a phone in it ***

const FAR = [["driven", "Driven with"], ["car", "In your car or live"], ["off", "In the car, switched off"], ["next", "Built, comes next"], ["testing", "Being tested"], ["none", "Not begun"]];
let goals = null, goalSign = "";

async function loadGoals() {
  try { goals = await get("/api/goals"); } catch { return; }  // the list is what matters there. Without them it is as before
  const sign = JSON.stringify(goals.goals);
  if (sign === goalSign) return;
  goalSign = sign;
  if (at.page !== "sessions") return;
  draw(true);
  if (!at.id) openDetail();
}
setInterval(() => { if (at.page === "sessions" && !document.hidden) loadGoals(); }, 60000);

function goalBars() {
  if (!goals?.goals.length) return "";
  const used = FAR.filter(([key]) => goals.goals.some((g) => g.counts[key]));
  const one = (g) => {
    const far = g.counts.driven + g.counts.car, name = (key) => key === "driven" ? "driven with" : key === "car" ? g.done : FAR.find(([k]) => k === key)[1].toLowerCase();
    const box = el("details", {className: "goal", open: opened.has(`goal-${g.id}`)}, el("summary", {}, el("span", {className: "goal-line"}, el("b", {}, g.title), el("span", {}, el("strong", {}, `${far} of ${g.pieces.length}`), ` pieces ${g.done}`)),
      el("span", {className: "track", role: "img", "aria-label": FAR.filter(([key]) => g.counts[key]).map(([key]) => `${g.counts[key]} ${name(key)}`).join(", ")}, ...g.pieces.map((p) => el("i", {className: p.stage})))));
    const fill = () => {
      if (box.children.length === 1) box.append(el("ul", {className: "pieces"}, ...g.pieces.map((p) => el("li", {}, el("i", {className: p.stage, "aria-hidden": "true"}),
        p.items.length ? el("button", {type: "button", onclick: () => showBetter(p.items[0])}, p.text) : el("span", {}, p.text), el("span", {className: "meta"}, p.waits ? "waits for your yes" : name(p.stage))))));
    };
    if (box.open) fill();
    box.firstChild.addEventListener("click", fill);
    box.addEventListener("toggle", () => { opened[box.open ? "add" : "delete"](`goal-${g.id}`); if (box.open) fill(); });
    return box;
  };
  return el("section", {className: "goals", "aria-label": "The big ones"}, el("h2", {}, "The big ones"), el("p", {className: "key"}, ...used.map(([key, text]) => el("span", {}, el("i", {className: key}), text))), ...goals.goals.map(one),
    el("p", {className: "meta"}, `Each block is one piece of the work, some are bigger than others. Driven with means that it was in the car on a drive, not that it is perfect. Counted from the car and the code, ${ago(goals.at)}.`));
}

// Whether something else is to be shown there than the last time: what is made anew under a finger loses the touch, and a selection
const shown = new WeakMap();
function changed(node, ...what) {
  const sign = JSON.stringify(what);
  return shown.get(node) !== sign && Boolean(shown.set(node, sign));
}

function draw(now_) {
  for (const a of document.querySelectorAll("nav a")) a.dataset.page === at.page ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current");
  if (!data && !["search", "plans", "improvements", "hardware"].includes(at.page)) return;
  const words = at.page === "search" ? "" : $("search").q.value.trim();
  document.querySelector("main").classList.toggle("broad", ["branches", "tests", "improvements", "hardware"].includes(at.page) && !at.id);
  // only when something changed, or a label's age did: a list that is made anew under the pointer loses clicks
  const sign = at.page === "improvements" ? JSON.stringify([at, words, only, kind, view, betterSign, data?.sessions.filter((s) => s.ours && s.place === "working").map((s) => [s.id, s.name])]) : at.page === "hardware" ? JSON.stringify([at, words, gearTopic, gearSign]) : JSON.stringify([at, words, source, all, allOthers, everything, plans?.length, hits?.hits?.length, data?.sessions, data?.branches, data?.tests, Math.floor(Date.now() / 30000)]);
  if (now_ || sign !== drawn) {
    drawn = sign;
    const box = $("list"), top = box.scrollTop, focused = box.contains(document.activeElement) ? [...box.querySelectorAll("a, button")].indexOf(document.activeElement) : -1;
    box.replaceChildren(...{sessions: sessionList, branches: branchList, tests: testList, plans: planList, improvements: betterList, hardware: gearList, search: searchList}[at.page](words).flat().filter((x) => x !== ""));
    box.scrollTop = top;
    if (target && $(`better-${target}`)) requestAnimationFrame(() => { if ($(`better-${target}`)) goTo(`better-${target}`); target = ""; });
    if (focused >= 0) box.querySelectorAll("a, button")[focused]?.focus({preventScroll: true});
  }
  if (!data) return;
  if (changed($("alerts"), data.alerts)) $("alerts").replaceChildren(...data.alerts.map((a) => el("li", {className: a.kind}, a.page ? el("a", {href: address(a.page)}, a.text) : a.text)));
  const count = (where) => data.sessions.filter((s) => s.ours && s.place === where).length, asking = count("attention"), working = count("working");
  $("count").hidden = !asking;
  $("count").textContent = asking;
  $("count").setAttribute("aria-label", `${asking} need you`);
  document.title = asking + data.alerts.length ? `(${asking + data.alerts.length}) Whiskers Agents` : "Whiskers Agents";
  if (!lostSince) $("status").replaceChildren(`${working} working`, el("span", {className: "extra"}, data.gaming ? ", live. The game is running" : ", live"));
  if (at.kind === "session" && $("facts")) fillHead();
}

async function loadPlans() {
  try { plans = await get("/api/plans"); } catch (e) { plans = e; }
  if (at.page === "plans") draw(true);
}

async function search() {
  const words = at.words, scope = everything;
  hits = null;
  $("search").q.value = words;
  draw(true);
  let got;
  try { got = await get("/api/search", scope ? {q: words, all: 1} : {q: words}); } catch (e) { got = e; }
  if (at.page !== "search" || at.words !== words || everything !== scope) return;
  hits = got;
  draw(true);
}

// *** details ***

const back = () => el("a", {className: "button back", href: here()}, "Back");
// On a phone the head is this one bar, so that what one came to read has the screen. More shows the rest
const bar = (title, line, ...more) => el("div", {className: "bar"}, back(), el("div", {className: "name"}, title, line), ...more);
const about = (open) => { document.querySelector(".head").classList.toggle("open", open); $("more").setAttribute("aria-expanded", String(open)); $("more").textContent = open ? "Less" : "More"; };
const panel = (...children) => $("detail").replaceChildren(...children);

function openDetail() {
  const mine = ++turn;
  chat = null;
  if (!at.id) return panel(at.page === "sessions" && goals?.goals.length ? el("div", {className: "scroll"}, goalBars(), el("p", {className: "meta"}, "Choose a session from the list to read it here.")) : empty("Choose something from the list to read it here."));
  if (at.kind === "session") return openSession(mine);
  return openText(mine);
}

async function openText(mine) {
  const plan = at.kind === "plan";
  panel(el("div", {className: "head"}, back()), skeleton());
  try {
    const got = await (plan ? get("/api/plan", {name: at.id}) : get("/api/log", {run: at.id, check: at.extra}));
    if (mine !== turn) return;
    const session = plan && (plans instanceof Array ? plans : hits?.hits || []).find((p) => (p.name === at.id || p.id === at.id) && p.session)?.session;
    const first = plan ? got.text.split("\n").find((l) => l.trim()) || "" : "", title = first.replace(/^[#\s]+|[*`]/g, "").trim().slice(0, 140);
    const text = first.startsWith("#") ? got.text.replace(first, () => "") : got.text;  // its heading is the title already
    const box = el("div", {className: "scroll", tabIndex: 0}, el("div", {className: "column"}, plan ? el("div", {className: "text"}, ...rich(text)) : el("pre", {className: "log"}, text || "The log is empty.")));
    panel(el("div", {className: "head"}, bar(el("h2", {}, plan ? title || at.id : `${at.extra} log`), el("p", {className: "meta line"}, plan ? at.id.split("/").pop() : `${at.id}${got.whole ? "" : ", only its end"}`),
      session ? el("a", {className: "button", href: here("session", session)}, "Conversation") : "")), box);
    if (!plan) box.scrollTop = box.scrollHeight;
  } catch (e) {
    if (mine === turn) panel(el("div", {className: "head"}, back()), failure(e, openDetail));
  }
}

const session = () => data?.sessions.find((s) => s.id === at.id.split("/")[0]);

function fillHead() {
  const s = session(), helper = at.id.includes("/");
  if (!s) return $("title").replaceChildren(at.id);
  $("title").textContent = helper ? `A helper of ${s.name}` : s.name;
  $("line").replaceChildren(...(helper ? [el("a", {href: here("session", s.id)}, "Open the session that started it")] : [el("span", {className: `state ${tone(s)}`}, label(s)), `, ${age(s)}. ${NAMES[s.source]}${s.ours ? "" : `, ${s.folder}`}`]));
  $("why").textContent = helper ? "" : ["blocked", "failed", "limit"].includes(s.state) ? why(s) : "";
  if (helper) return;
  const branch = data.branches.find((b) => b.name === s.tree);
  if (!changed($("facts"), s, branch, Math.floor(Date.now() / 30000))) return;
  const eta = s.eta ? `About ${lasts(s.eta)}, at the pace of the steps so far` : s.place === "working" ? "Unknown: too few finished steps to say" : "";
  const list = [["Doing", s.doing], ["Time left", eta], ["Running", s.running.join("; ")], ["Folder", s.folder], ["Branch", branch ? (branch.link ? link(branch.link, branch.name) : branch.name) : s.tree],
    ["Started", clock(s.started)], ["Last message", clock(s.updated)], ["Cost", s.dollars ? `$${s.dollars.toFixed(2)}` : ""], ["Links", s.links.length ? el("span", {}, ...s.links.flatMap((l) => [link(l, l.replace("https://", "")), " "])) : ""]];
  $("facts").replaceChildren(el("dl", {className: "facts"}, ...list.filter(([, v]) => v).flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)])),
    ...(s.steps.length ? [el("h3", {}, `Steps, ${done(s)} of ${s.steps.length} done`), el("ol", {className: "steps"}, ...s.steps.map((x) => el("li", {className: x.state}, x.text)))] : []));
}

// A little Markdown, made of nodes: headings, code, tables, bold and links. Everything else stays as it was written.
function inline(text) {
  return text.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*|https?:\/\/[^\s<>()"'`*]+)/).map((piece, i) => i % 2 === 0 ? piece :
    piece[0] === "`" ? el("code", {}, piece.slice(1, -1)) : piece[0] === "*" ? el("strong", {}, piece.slice(2, -2)) : link(piece, piece)).filter((x) => x !== "");
}
const ITEM = /^(\s*)(?:[-*+]|(\d{1,3})[.)])\s+(\S.*)$/;
function rich(text) {
  const out = [], lines = text.split("\n");
  let words = [], items = null, said = [];
  const item = () => { if (said.length) items.lastElementChild.append(...inline(said.join("\n"))); said = []; };
  const flush = () => { item(); items = null; const t = words.join("\n").trim(); if (t) out.push(el("p", {}, ...inline(t))); words = []; };
  for (let i = 0; i < lines.length; i++) {
    const [, space = "", number, rest] = lines[i].match(ITEM) || [];
    if (rest) {
      const kind = number ? "ol" : "ul";
      if (items?.localName !== kind) { flush(); out.push(items = el(kind)); }
      item();
      items.append(el("li", {className: `deep${Math.min(space.replace(/\t/g, "  ").length >> 1, 3)}`, ...(number ? {value: Number(number)} : {})}));
      said = [rest];
    } else if (/^\s*```/.test(lines[i])) {
      flush();
      const code = [];
      while (++i < lines.length && !/^\s*```/.test(lines[i])) code.push(lines[i]);
      out.push(el("pre", {}, code.join("\n")));
    } else if (/^#{1,6} /.test(lines[i])) {
      flush();
      out.push(el("h3", {}, ...inline(lines[i].replace(/^#+ /, ""))));
    } else if (lines[i].trim().startsWith("|") && /^\s*\|[\s:|-]+\|\s*$/.test(lines[i + 1] || "")) {
      flush();
      const cells = (l) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim()), table = el("table", {}, el("tr", {}, ...cells(lines[i]).map((c) => el("th", {}, ...inline(c)))));
      for (i += 2; i < lines.length && lines[i].trim().startsWith("|"); i++) table.append(el("tr", {}, ...cells(lines[i]).map((c) => el("td", {}, ...inline(c)))));
      i--;
      out.push(el("div", {className: "table"}, table));
    } else if (!lines[i].trim()) flush();
    else (items ? said : words).push(items ? lines[i].trim() : lines[i]);  // an item goes on in the next line
  }
  flush();
  return out;
}

function entry(e) {
  const name = `${WHO[e.who]}${e.tool ? ` ${e.tool}` : ""}`, first = e.text.trim().split("\n")[0].slice(0, 200);
  const props = {className: `entry ${e.who}${e.error ? " error" : ""}`, "data-at": e.at};
  if (["tool", "result"].includes(e.who) || (e.who === "note" && e.text.length > 200))
    return el("article", props, el("details", {}, el("summary", {title: clock(e.at)}, el("b", {}, e.error ? `${name}, error` : name), ` ${first || (e.who === "tool" ? "" : "(empty)")}`), el("pre", {}, e.text || "(empty)")));
  return el("article", props, el("p", {className: "meta"}, el("b", {}, name), ` ${hour(e.at)}`), el("div", {className: "body text"}, ...(e.who === "agent" ? rich(e.text) : [el("p", {}, e.text)])));
}

const wanted = (e) => !quiet || ["person", "agent"].includes(e.who) || e.error;
const isTool = (e) => ["tool", "result"].includes(e.who);
const made = new WeakMap(), unfolded = new WeakSet();  // what is on the page already stays the same node: open parts stay open, a selection stays
const node = (e) => made.get(e) || made.set(e, entry(e)).get(e);

function group(steps) {
  const old = made.get(steps[0])?.group;
  if (old?.count === steps.length) return old.node;
  const calls = steps.filter((e) => e.who === "tool"), wrong = steps.filter((e) => e.error).length, last = calls.at(-1);
  const many = calls.length || steps.length, said = [`${many} ${many === 1 ? "step" : "steps"}`, wrong ? `${wrong} with an error` : ""].filter(Boolean).join(", ");
  const fold = el("details", {className: "steps-done", open: unfolded.has(steps[0]), ontoggle: (e) => { if (e.target === fold) fold.open ? unfolded.add(steps[0]) : unfolded.delete(steps[0]); }},
    el("summary", {}, el("b", {}, said), last ? ` ${steps.length > 2 ? "last: " : ""}${[last.tool, last.text.trim().split("\n")[0].slice(0, 160)].filter(Boolean).join(": ")}` : ""), ...steps.map(node));
  node(steps[0]).group = {count: steps.length, node: fold};
  return fold;
}

function nodes(entries) {
  const out = [];
  let last = "", steps = [];
  const flush = () => { if (steps.length) out.push(group(steps)); steps = []; };
  for (const e of entries.filter(wanted)) {
    if (e.at && day(e.at) !== last) {
      flush();
      out.push(el("p", {className: "day"}, last = day(e.at)));
    }
    if (isTool(e)) steps.push(e);
    else { flush(); out.push(node(e)); }
  }
  flush();
  return out;
}
// Files aren't always in the order of time: after a summary Claude writes older messages again. The sort keeps equal times as they were.
const sorted = (entries) => entries.sort((a, b) => a.at - b.at);
function fillChat() {
  const list = nodes(chat.entries), now_ = [...$("chat").childNodes];
  if (!list.length) return $("chat").replaceChildren(empty(chat.entries.length ? "No messages on this page, only tools. Turn off Only messages to see them." : "Nothing was said yet."));
  let same = 0;
  while (same < list.length && (now_[same] === list[same] || (list[same].className === "day" && now_[same]?.className === "day" && now_[same].textContent === list[same].textContent))) same++;
  for (const n of now_.slice(same)) n.remove();
  $("chat").append(...list.slice(same));
}
const box = () => document.querySelector("#detail .scroll");
const atEnd = () => { const b = box(); return b.scrollHeight - b.scrollTop - b.clientHeight < 60; };
function newestButton() {
  if (!chat || !$("newest")) return;
  if (chat.live && atEnd()) fresh = 0;
  $("newest").hidden = chat.live && atEnd();
  $("newest").textContent = fresh ? `${fresh} new` : "Newest";
}
function toNewest() {
  if (!chat.live) return location.assign(here("session", at.id));
  box().scrollTop = box().scrollHeight;
  newestButton();
}

async function openSession(mine) {
  const id = at.id, before = at.extra;
  fresh = 0;
  const load = el("div", {id: "chat"}, skeleton());
  const only = el("input", {type: "search", placeholder: "Search this chat", "aria-label": "Search this conversation"});
  const older = el("button", {id: "older", hidden: true, onclick: showEarlier}, "Show earlier");
  const more = el("button", {id: "more", type: "button", "aria-expanded": "false", onclick: () => about($("more").getAttribute("aria-expanded") !== "true")}, "More");
  panel(el("div", {className: "head"}, bar(el("h2", {id: "title"}, session()?.name || "Conversation"), el("p", {id: "line", className: "meta line"}), more), el("div", {className: "rest"}, el("p", {id: "why", className: "why soft"}),
    el("details", {className: "about"}, el("summary", {}, "Progress and details"), el("div", {id: "facts"}), el("div", {id: "extras"})),
    el("div", {className: "tools"}, el("form", {role: "search", onsubmit: (e) => { e.preventDefault(); findHere(only.value.trim()); }}, only),
      el("button", {id: "quiet", "aria-pressed": String(quiet), onclick: () => { quiet = !quiet; $("quiet").setAttribute("aria-pressed", String(quiet)); about(false); if (chat) { const end = atEnd(); fillChat(); if (end) toNewest(); } }}, "Only messages")))),
  el("div", {className: "scroll", tabIndex: 0, "aria-label": "Conversation, the newest at the end", onscroll: newestButton}, el("div", {className: "column"}, older, load)),
  el("button", {id: "newest", hidden: true, onclick: toNewest}, "Newest"));
  if (data) fillHead();
  try {
    let got;
    while ((got = await get("/api/chat", before ? {id, before} : {id})).preparing !== undefined) {
      if (mine !== turn) return;
      load.replaceChildren(empty(`Looking through this long conversation for passwords before it is shown: ${Math.round(got.preparing * 100)}%`));
      await new Promise((r) => setTimeout(r, 700));
    }
    if (mine !== turn) return;
    chat = {...got, entries: sorted(got.entries), live: !before};
  } catch (e) {
    if (mine === turn) load.replaceChildren(failure(e, openDetail));
    return;
  }
  older.hidden = !chat.first;
  fillChat();
  box().scrollTop = box().scrollHeight;
  if (before) {  // what the search found is the last one
    for (const d of [$("chat").lastElementChild, ...$("chat").querySelectorAll("article:last-of-type details")]) if (d?.matches("details")) d.open = true;
    box().scrollTop = box().scrollHeight;
  }
  newestButton();
  if (chat.agents?.length) $("extras").append(el("h3", {}, `Helpers it started (${chat.agents.length})`), el("div", {className: "helpers"}, ...chat.agents.map((a) => el("a", {href: here("session", a.id)}, `${a.name}, ${ago(a.updated)}`))));
  const own = (await get("/api/plans").catch(() => [])).filter((p) => p.session === id);
  if (mine === turn && own.length) $("extras").append(el("h3", {}, "Plans"), el("div", {className: "helpers"}, ...own.map((p) => el("a", {href: address("plans", "plan", p.name)}, p.title))));
}

async function showEarlier() {
  const mine = turn, button = $("older");
  button.disabled = true;
  try {
    const more = await get("/api/chat", {id: at.id, before: chat.first});
    if (mine !== turn) return;
    chat.entries = sorted([...more.entries, ...chat.entries]);
    chat.first = more.first;
    const b = box(), fromEnd = b.scrollHeight - b.scrollTop;
    fillChat();
    button.hidden = !chat.first;
    b.scrollTop = b.scrollHeight - fromEnd;  // what was being read stays where it is
    button.textContent = "Show earlier";
  } catch {
    button.textContent = "That didn't work. Try again";
  }
  button.disabled = false;
}

async function findHere(words) {
  if (words.length < 2) return openDetail();
  const mine = ++turn, id = at.id, load = $("chat");
  about(false);
  chat = null;
  $("older").hidden = true;
  $("newest").hidden = true;
  load.replaceChildren(skeleton());
  try {
    const got = await get("/api/search", {q: words, id});
    if (mine !== turn) return;
    box().scrollTop = 0;
    load.replaceChildren(el("p", {className: "soft"}, `${got.hits.length || "Nothing"} found for "${words}", the newest first.${got.whole ? "" : " Not everything was searched."} `, el("button", {onclick: openDetail}, "Back to the conversation")),
      ...got.hits.map((h) => el("a", {className: "row", href: here("session", h.id, h.open)}, el("strong", {}, WHO[h.who]), when(h.at, clock(h.at)), el("p", {}, ...marked(h.text, words)))));
  } catch (e) {
    if (mine === turn) load.replaceChildren(failure(e, openDetail));
  }
}

async function follow() {
  if (!chat?.live || !$("chat")) return;
  const mine = turn, more = await get("/api/chat", {id: at.id, after: chat.last}, 15000), entries = more.entries || [];
  if (mine !== turn || !chat || more.preparing !== undefined) return;
  chat.last = more.last;
  if (!entries.length) return;
  const end = atEnd(), top = box().scrollTop;
  chat.entries = sorted([...chat.entries, ...entries]);
  fillChat();
  box().scrollTop = top;
  if (end) box().scrollTop = box().scrollHeight;
  else fresh += entries.filter((e) => wanted(e) && !isTool(e)).length;
  newestButton();
}

// *** staying up to date ***

// The program can be newer than this tab. The address with the version in it is one that no cache has seen
function renew() {
  let tried = "";
  try { tried = sessionStorage.getItem("renewed"); sessionStorage.setItem("renewed", data.version); } catch { tried = data.version; }
  if (tried === data.version) {
    $("offline").hidden = false;
    $("offline").textContent = "This tab shows an old version of the page. Close it and open it again.";
    return;
  }
  location.replace(`/?v=${data.version}${location.hash}`);
}

// The list is always the last one there is. While the PC has no time to make a new one, this says from when it is
const LATE = 30;  // seconds
let late = false;
function sayLate() {
  if (late || data.age > LATE) $("offline").hidden = !(data.age > LATE);
  late = data.age > LATE;
  if (!late) return;
  $("offline").textContent = `Your PC is very busy right now. What you see is from ${hour(data.at)}, ${ago(data.at)}.`;
  $("status").textContent = "Busy";
}

const LOST = PHONE ? "Your PC can't be reached." : "No connection to the page's program.";
let busy = false, following = false, timer = 0, asked = 0, asking = null, missed = 0;
async function tick() {
  clearTimeout(timer);
  const next = document.hidden ? 20000 : PHONE ? 5000 : 3000;
  if (!busy) {
    busy = true;
    asked = Date.now();
    asking = new AbortController();
    try {
      const got = await get("/api/overview", data?.tag ? {have: data.tag} : {}, 15000, asking);
      missed = 0;
      data = got.same ? {...data, at: got.at, age: got.age} : got;
      if (data.version !== VERSION) renew();
      if (lostSince) {
        lostSince = 0;
        $("offline").hidden = true;
      }
      $("status").className = "";
      document.body.classList.remove("offline");
      draw();
      sayLate();
    } catch (e) {
      busy = false;
      if (e === AGAIN) return tick();
      if (data && !lostSince && ++missed < 2) {  // one lost request is no lost connection, and nothing on the page changes for it
        timer = setTimeout(tick, 1000);
        return;
      }
      const why = e instanceof Slow ? e.message : LOST;
      lostSince ||= data?.at || now();
      $("status").className = "lost";
      $("status").textContent = e instanceof Slow ? "Waiting" : "Not connected";
      document.body.classList.add("offline");
      $("offline").hidden = false;
      $("offline").textContent = data ? `${why} What you see is from ${hour(data.at)}, ${ago(data.at)}.` : e instanceof Slow ? why : PHONE ? `${LOST} It may be off, or your phone has no connection.` : `${LOST} Start it with: pipeline ops`;
      if (!data) $("list").replaceChildren(empty(PHONE ? "Nothing to show yet. It connects by itself as soon as your PC answers." : "Nothing to show yet. It connects by itself as soon as the program runs."));
    }
    busy = false;
    if (!lostSince && !following) {  // by itself: a conversation that takes long must not hold up the list. The next round asks again
      following = true;
      follow().catch(() => {}).finally(() => { following = false; });
    }
  }
  clearTimeout(timer);
  timer = setTimeout(tick, next);
}

// Back from another app, or on another network: a request from before that may never be answered, so it isn't waited for
const AGAIN = new Error("again");
function wake() {
  if (busy && Date.now() - asked > 2000) asking.abort(AGAIN);
  else tick();
}

$("search").addEventListener("submit", (e) => {
  e.preventDefault();
  const words = $("search").q.value.trim();
  if (words.length > 1) location.hash = `#/${encodeURIComponent(`search=${words}`)}`;
});
$("search").q.addEventListener("input", () => { if (at.page !== "search") draw(true); });
window.addEventListener("hashchange", route);
window.addEventListener("online", wake);
document.addEventListener("visibilitychange", () => { if (!document.hidden) wake(); });
document.addEventListener("keydown", (e) => {
  const typing = e.target.closest?.("input");
  if (e.key === "/" && !typing) { e.preventDefault(); $("search").q.focus(); }
  if (e.key === "Escape" && !typing && at.id) location.hash = here();
});
if (PHONE) {
  $("account").hidden = false;
  document.body.classList.add("phone");
  navigator.serviceWorker?.register("/sw.js", {updateViaCache: "none"}).catch(() => {});  // without it, it only can't open while the PC is off
}
if (location.hash === "#/account") location.replace("/account");  // from signing in again
route();
tick();
