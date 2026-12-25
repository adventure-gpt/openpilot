"use strict";
// The viewer. Everything from the server is put in with textContent, never as HTML.

const page = document.getElementById("page");
const KINDS = {  // everything that researchd marks
  bookmark: ["Bookmark", ""], openpilotWarning: ["WhiskersPilot's collision warning", "amber"], factoryWarning: ["Car's collision warning", "amber"],
  factoryBraking: ["Car braked by itself", "red"], factoryAebLost: ["Car's emergency braking was lost", "red"], hardBraking: ["Hard braking", "amber"],
  takeControl: ["Asked you to take over", "amber"], strongTakeover: ["Sudden take-over", "amber"], jolt: ["Hard jolt", "amber"],
  modeChanged: ["A setting changed", ""], recordingIncomplete: ["Part of the recording is missing", ""],
};
const FILES = {qcamera: "Road video, small", qlog: "Short log", rlog: "Full log", fcamera: "Road video, full size", ecamera: "Wide road video",
  dcamera: "Cabin video", record: "Drive record", report: "Drive report"};
const ICONS = {
  play: "M8 5v14l11-7z", pause: "M8 5v14M16 5v14", back: "M15 5l-7 7 7 7", search: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM20 20l-4-4",
  star: "M12 4l2.5 5.100 5.500.800-4 3.900 1 5.600-5-2.700-5 2.700 1-5.600-4-3.900 5.500-.800z", trash: "M5 7h14M9 7V4h6v3M7 7l1 13h8l1-13",
  down: "M12 4v11M7 11l5 5 5-5M5 20h14", rewind: "M4 5v5h5M4.600 10A8 8 0 1 1 4 13", forward: "M20 5v5h-5M19.400 10A8 8 0 1 0 20 13",
  refresh: "M20 5v5h-5M19.400 10A8 8 0 1 0 20 13", full: "M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5",
  sound: "M4 10v4h3l5 4V6L7 10zM16 9a4 4 0 0 1 0 6M18.500 6.500a8 8 0 0 1 0 11", mute: "M4 10v4h3l5 4V6L7 10zM16 10l4 4M20 10l-4 4",
  grid: "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z", list: "M4 6h16M4 12h16M4 18h16", next: "M9 5l7 7-7 7",
  keys: "M3 6h18v12H3zM7 10v0M11 10v0M15 10v0M18 14v0M6 14v0M9 14h6",
  key: "M15 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0zM3 20c.700-3.400 3.800-5.500 8-5.500M18 12.500a2.500 2.500 0 1 1 0 5 2.500 2.500 0 0 1 0-5zM18 17.500V22M18 20h2",
};
const SVG = new Set(["svg", "path", "polyline", "circle", "defs", "linearGradient", "stop"]);

const there = (c) => c !== null && c !== undefined && c !== false;

function el(tag, attributes, ...children) {
  const node = SVG.has(tag) ? document.createElementNS("http://www.w3.org/2000/svg", tag) : document.createElement(tag);
  for (const [name, value] of Object.entries(attributes || {})) {
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (there(value)) node.setAttribute(name, value);
  }
  node.append(...children.flat(3).filter(there));
  return node;
}

// el() leaves out what isn't there, but the browser's own replaceChildren would write "null"
const fill = (node, ...children) => node.replaceChildren(...children.flat(3).filter(there));
const show = (...children) => fill(page, children);
const icon = (name) => el("svg", {class: "icon i-" + name, viewBox: "0 0 24 24", "aria-hidden": "true"}, el("path", {d: ICONS[name]}));

// *** words and numbers ***

const pad = (n) => String(n).padStart(2, "0");
const clock = (s) => (s >= 3600 ? Math.floor(s / 3600) + ":" + pad(Math.floor(s / 60) % 60) : Math.floor(s / 60)) + ":" + pad(Math.floor(s % 60));
const long = (s) => {
  const m = Math.round(s / 60);
  return s < 59.5 ? Math.round(s) + " sec" : m < 60 ? m + " min" : Math.floor(m / 60) + " h " + m % 60 + " min";
};
const bytes = (n) => n >= 1e9 ? (n / 1e9).toFixed(n % 1e9 ? 1 : 0) + " GB" : n >= 1e6 ? (n / 1e6).toFixed(n >= 1e7 ? 0 : 1) + " MB" : Math.ceil(n / 1e3) + " kB";
const count = (n, one, many) => n + " " + (n === 1 ? one : many || one + "s");
const local = (t, how) => new Date(t * 1000).toLocaleString(undefined, how);
const dated = (t) => t ? local(t, {weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit"}) : "Unknown date";
const hour = (t) => t ? local(t, {hour: "numeric", minute: "2-digit"}) : "Unknown time";
const words = (key) => String(key).replace(/^Whiskers/, "").replace(/([a-z\d])([A-Z])/g, "$1 $2").toLowerCase().replace(/^./, (c) => c.toUpperCase())
  .replace(/\bgps\b/i, "GPS").replace(/^Openpilot longitudinal/, "WhiskersPilot's gas and brake");
const changes = (text) => String(text).replace(/\bWhiskers\w+/g, words).replace(/\bTrue\b/g, "on").replace(/\bFalse\b/g, "off");  // as researchd writes them
const kindName = (kind) => (KINDS[kind] || [words(kind)])[0];
const kindColor = (kind) => (KINDS[kind] || ["", ""])[1];
const carName = (car) => String(car || "").toLowerCase().replace(/_/g, " ").replace(/\b[a-z]/g, (c) => c.toUpperCase());
const miles = /^en-(US|GB)$/i.test(navigator.language);
const distance = (meters) => (meters / (miles ? 1609.344 : 1000)).toFixed(1) + (miles ? " mi" : " km");
const share = (d) => d.meters > 0 ? Math.min(100, Math.round(100 * (d.engagedMeters || 0) / d.meters)) : null;

function day(t, short) {
  if (!t) return "Unknown date";
  const date = new Date(t * 1000), midnight = new Date();
  midnight.setHours(0, 0, 0, 0);
  if (date >= midnight && date - midnight < 864e5) return "Today";
  const yesterday = new Date(midnight);
  yesterday.setDate(yesterday.getDate() - 1);
  if (date >= yesterday && date < midnight) return "Yesterday";
  const how = short ? "short" : "long";
  return date.toLocaleDateString(undefined, {weekday: how, month: how, day: "numeric", year: date.getFullYear() === midnight.getFullYear() ? undefined : "numeric"});
}

function ago(t, now) {
  if (!t) return "never";
  const s = Math.max(0, now - t);
  return s < 90 ? "just now" : s < 5400 ? Math.round(s / 60) + " min ago" : s < 129600 ? count(Math.round(s / 3600), "hour") + " ago" : count(Math.round(s / 86400), "day") + " ago";
}

// *** the server, and what is there without it ***

let session = {};  // over Tailscale there is a token instead, and no account
let connected = true, copyFrom = null;  // copyFrom: when what is on the page was loaded, if that is old
const memory = new Map();  // path -> {at, answer}, so that going back is immediate

async function signIn(again) {
  if (!again) await forget();  // signed out, perhaps from elsewhere because this phone was lost
  location.replace("/login" + (again ? "?again" : ""));
  return new Promise(() => {});  // the page is about to go
}

function connection(is) {
  if (connected === is) return;
  connected = is;
  notice();
}

async function reach(path, options) {
  let result;
  try {
    result = await ask(path, options);
  } catch (error) {
    connection(false);
    throw error;
  }
  connection(true);
  return result.status === 401 && session.public !== false ? signIn() : result;
}

async function get(path) {
  const {ok, status, answer} = await reach(path);
  if (!ok) throw new Error(status === 404 ? "That isn't here (anymore)." : "The server said " + status + ".");
  if (path !== "/api/session") {
    memory.set(path, {at: Date.now(), answer});
    remember(path, answer);
  }
  return answer;
}

async function learnSession() {
  const answer = await get("/api/session");
  if (answer.public && !answer.signedIn) return signIn();
  session = answer;
  remember("/api/session", {public: answer.public, name: answer.name, passkeys: answer.passkeys});  // not its secret
}

async function post(path, body) {
  if (session.public !== false && !session.csrf) await learnSession();  // opened without a connection
  const send = () => reach(path, {method: "POST", headers: {"X-Whiskers": "1", "X-CSRF": session.csrf || ""}, body: JSON.stringify(body || {})});
  let {ok, status, answer} = await send();
  if (status === 403 && answer.error === "not from this site") {  // signed in again in another window
    await learnSession();
    ({ok, status, answer} = await send());
  }
  if (answer.again) return signIn(true);
  if (!ok) throw Object.assign(new Error(path.startsWith("/api/account") && answer.error || "The server said " + status + "."), {status});
  return answer;
}

// *** keeping and deleting, also without a connection: they wait in line, and survive closing the app ***

let line = [], sending = false, done = 0;  // [{drive, keep} or {drive, remove: true}, and what went wrong]
try { line = JSON.parse(localStorage.getItem("whiskers-line") || "[]"); } catch (error) { /* start with none */ }

const waiting = (drive) => line.find((job) => job.drive === drive);

function setLine(jobs) {
  line = jobs;
  try { localStorage.setItem("whiskers-line", JSON.stringify(line)); } catch (error) { /* then only while it is open */ }
  notice();
  here.redraw?.();
}

async function change(job) {
  setLine([...line.filter((other) => other.drive !== job.drive), job]);
  await sendLine();
}

async function sendLine() {
  if (sending) return;
  sending = true;
  try {
    for (let job; (job = line.find((j) => !j.problem));) {
      let problem = null;
      try {
        await post("/api/drives/" + job.drive + (job.remove ? "/delete" : "/keep"), job.remove ? {} : {keep: job.keep});
      } catch (error) {
        if (error instanceof Offline) break;
        if (error.status !== 404) problem = error.message;  // 404: deleted elsewhere, so there is nothing left to do
      }
      if (!problem) applied(job);
      setLine(line.flatMap((j) => j !== job ? [j] : problem ? [{...j, problem}] : []));  // one that was changed meanwhile is another
    }
  } finally {
    sending = false;
    notice();
  }
}

// into what was loaded before, so that nothing jumps back until the server is asked again
function applied(job) {
  done++;
  const list = memory.get("/api/drives"), one = memory.get("/api/drives/" + job.drive);
  if (list) {
    list.answer.drives = list.answer.drives.filter((d) => !(job.remove && d.drive === job.drive));
    for (const d of list.answer.drives) if (d.drive === job.drive) d.keep = job.keep;
    remember("/api/drives", list.answer);
  }
  if (one && !job.remove) one.answer.keep = job.keep;
  if (job.remove) memory.delete("/api/drives/" + job.drive);
}

function notice() {
  const failed = line.filter((job) => job.problem), rest = line.length - failed.length;
  const again = async () => {
    setLine(line.map((job) => job.remove ? {drive: job.drive, remove: true} : {drive: job.drive, keep: job.keep}));
    await wake();
  };
  const bars = [];
  if (failed.length) {
    bars.push(el("div", {class: "bar red"}, el("span", {}, count(failed.length, "change") + " didn't go through. " + failed[0].problem),
      el("span", {class: "both"}, el("button", {onclick: again}, "Try again"), el("button", {onclick: () => setLine(line.filter((job) => !job.problem))}, "Discard"))));
  }
  if (!connected) {
    bars.push(el("div", {class: "bar"}, el("span", {}, el("b", {}, "No connection. "), rest ? count(rest, "change") + " will be sent when there is one." :
      copyFrom ? "This is from " + ago(copyFrom / 1000, Date.now() / 1000).replace("just now", "a moment ago") + "." : "Trying again by itself."),
    el("button", {onclick: again}, "Try now")));
  }
  fill(document.getElementById("notice"), bars);
}

function toast(text) {
  const note = el("p", {class: "toast"}, text);
  fill(document.getElementById("toasts"), note);
  setTimeout(() => note.remove(), 5000);
}

// a question in the page itself. Gives what was typed, true, or null
function question({title, text, action, danger, value}) {
  return new Promise((done) => {
    const input = value === undefined ? null : el("input", {type: "text", value, maxlength: 60, "aria-label": title, autocomplete: "off"});
    const yes = () => {
      if (input && !input.value.trim()) return;
      box.returnValue = "yes";
      box.close("yes");
    };
    const box = el("dialog", {"aria-labelledby": "question", onclick: (event) => { if (event.target === box) box.close(""); }, onclose: () => {
      box.remove();
      done(box.returnValue !== "yes" ? null : input ? input.value.trim() : true);
    }}, el("div", {class: "inside"}, el("h2", {id: "question"}, title), text ? el("p", {class: "soft"}, text) : null, input,
      el("div", {class: "actions"}, el("button", {onclick: () => box.close("")}, "Cancel"), el("button", {class: danger ? "danger" : "main", onclick: yes}, action))));
    input?.addEventListener("keydown", (event) => { if (event.key === "Enter") yes(); });
    document.body.append(box);
    box.showModal();
    input?.select();
  });
}

const SHORTCUTS = [["Drives", [["/", "Search"], ["← ↑ ↓ →", "From drive to drive"], ["Enter", "Open"]]],
  ["One drive", [["Space", "Play or pause"], ["← →", "5 seconds"], ["J L", "10 seconds"], ["P N", "Previous or next mark"], ["Shift+P Shift+N", "Previous or next drive"],
    ["F", "Full screen"], ["M", "Sound"], ["S", "Keep"]]]];

function shortcuts() {
  if (document.querySelector("dialog[open]")) return;
  const box = el("dialog", {class: "help", "aria-labelledby": "help", onclick: (event) => { if (event.target === box) box.close(); }, onclose: () => box.remove()},
    el("div", {class: "inside"}, el("h2", {id: "help"}, "Keyboard shortcuts"), SHORTCUTS.map(([title, keys]) => [el("h3", {}, title), el("dl", {class: "facts"}, keys.map(([key, what]) =>
      el("div", {}, el("dt", {}, what), el("dd", {}, key.split(" ").map((k) => el("kbd", {}, k))))))]),
    el("div", {class: "actions"}, el("button", {class: "main", onclick: () => box.close()}, "Close"))));
  document.body.append(box);
  box.showModal();
}

// a key for the page that is open, unless it is typed somewhere, belongs to the browser, or presses the button that has the focus
document.addEventListener("keydown", (event) => {
  if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey || document.querySelector("dialog[open]")) return;
  const at = document.activeElement, typing = at?.matches("input, select, textarea");
  if (typing && !(at.type === "search" && event.key === "ArrowDown")) return;
  if ((event.key === " " || event.key === "Enter") && at?.matches("a, button, summary")) return;
  if (event.key === "?") shortcuts();
  else if (event.key === "/") {
    const search = page.querySelector("input[type=search]");
    if (!search) return;
    search.focus();
    search.select();
  } else {
    const key = event.key.length > 1 || event.shiftKey ? event.key : event.key.toLowerCase();
    if (!here.keys?.(key)) return;
  }
  event.preventDefault();
});

// *** pages ***

let here = {};  // the page that is open. refresh: ask the server again. redraw: a change of the line shows. leave: it goes. keys: what a key does there
const looks = {text: "", only: "all", order: "newest", view: "cards"};  // of the drive list
try { if (localStorage.getItem("whiskers-view") === "list") looks.view = "list"; } catch (error) { /* then cards */ }
let opened = null;  // the drive that was looked at last, to go on from there with the keyboard
const places = new Map();  // address -> how far it was scrolled

const heading = (title, more, ...right) => el("div", {class: "heading"}, el("div", {}, el("h1", {}, title), more ? el("p", {class: "soft"}, more) : null), right);
const panel = (title, ...children) => el("section", {class: "panel"}, title ? el("h2", {}, title) : null, children);
const facts = (rows) => el("dl", {class: "facts"}, rows.filter((r) => there(r[1]) && r[1] !== "").map(([k, v]) => el("div", {}, el("dt", {}, k), el("dd", {}, v))));

function meter(part, label) {
  const bar = el("i", {});
  bar.style.width = Math.min(100, Math.max(0, 100 * part)) + "%";
  return el("div", {class: "meter", role: "img", "aria-label": label}, bar);
}

function lost(message, offline) {
  show(el("div", {class: "nothing"}, el("img", {src: "/assets/asleep.webp", alt: "", width: 149, height: 160}), el("h1", {}, offline ? "No connection" : message),
    offline ? el("p", {class: "soft"}, "There is no copy of this page on this device.") : null,
    el("div", {class: "actions"}, el("button", {class: "main", onclick: route}, "Try again"), el("a", {class: "button", href: "#/"}, "All drives"))));
}

// what was loaded before at once, then what the server says now
async function listed(alive, draw) {
  const path = "/api/drives";
  const old = memory.get(path) || await remembered(path);
  if (!alive()) return;
  if (old) {
    memory.set(path, old);
    copyFrom = old.at;
    draw(old.answer);
    notice();
  }
  here.refresh = async () => {
    try {
      const before = done, fresh = await get(path);
      if (!alive()) return;
      if (before !== done) return here.refresh();  // asked before something was deleted or kept: it would bring that back
      copyFrom = null;
      draw(fresh);
    } catch (error) {
      if (!alive()) return;
      if (!memory.has(path)) return lost(error.message, error instanceof Offline);
      if (!(error instanceof Offline)) toast(error.message);
    }
  };
  here.redraw = () => { if (alive() && memory.has(path)) draw(memory.get(path).answer); };
  await here.refresh();
}

function card(d) {
  const job = waiting(d.drive), kept = job && !job.remove ? job.keep : d.keep, going = job && job.remove;
  const by = share(d), marks = {red: 0, amber: 0, "": 0};
  for (const [kind, n] of Object.entries(d.kinds || {})) marks[kindColor(kind)] += n;
  const picture = d.video ? el("img", {src: "/thumb/" + d.drive + ".jpg", alt: "", loading: "lazy", width: 526, height: 330,
    onerror: (event) => event.target.replaceWith(el("span", {class: "without"}, "No picture"))}) : el("span", {class: "without"}, "No video");
  const tag = (text, color) => el("em", {class: "tag " + (color || "")}, text);
  return el("a", {class: "drive" + (going ? " going" : ""), href: "#/drive/" + d.drive},
    el("div", {class: "picture"}, picture, el("span", {class: "length"}, clock(d.seconds)),
      kept ? el("span", {class: "kept"}, icon("star"), el("span", {}, "Kept")) : null),
    el("div", {class: "about"},
      el("span", {class: "when"}, day(d.time, true)), el("b", {}, hour(d.time)),
      el("span", {class: "soft"}, d.meters > 0 ? distance(d.meters) + " · " + long(d.seconds) : long(d.seconds) + " · " + bytes(d.size)),
      by === null ? null : [el("span", {class: "by"}, by + "% by WhiskersPilot"), meter(by / 100, by + "% of the way by WhiskersPilot")],
      el("span", {class: "tags"}, going ? tag(job.problem ? "Not deleted" : "Being deleted", "red") : [
        marks.red ? tag(count(marks.red, "alert"), "red") : null, marks.amber ? tag(count(marks.amber, "warning"), "amber") : null,
        marks[""] ? tag(count(marks[""], "mark")) : null, d.report ? tag("Report") : null]),
      el("span", {class: "size muted"}, bytes(d.size))));
}

const ONLY = {all: ["All", () => true], kept: ["Kept", (d) => waiting(d.drive)?.keep ?? d.keep], marks: ["With marks", (d) => d.marks > 0],
  report: ["With a report", (d) => d.report]};
const ORDER = {newest: ["Newest first"], oldest: ["Oldest first"], longest: ["Longest first", (d) => d.seconds], largest: ["Largest first", (d) => d.size]};

function chosen(drives) {
  const wanted = looks.text.toLowerCase().split(/\s+/).filter(Boolean);
  const text = (d) => [d.drive, day(d.time), d.time ? local(d.time, {weekday: "long", month: "long", day: "numeric", year: "numeric"}) : "", dated(d.time),
    ...Object.keys(d.kinds || {}).map(kindName)].join(" ").toLowerCase();
  const found = drives.filter(ONLY[looks.only][1]).filter((d) => !wanted.length || wanted.every((w) => text(d).includes(w)));
  const by = ORDER[looks.order][1];
  return by ? found.sort((a, b) => by(b) - by(a)) : looks.order === "oldest" ? found.reverse() : found;  // the server sends the newest first
}

async function home(alive) {
  const strip = el("div", {}), results = el("div", {class: "results"}), title = el("div", {});
  const search = el("input", {type: "search", placeholder: "Search", "aria-label": "Search drives", value: looks.text, enterkeyhint: "search",
    autocomplete: "off", oninput: () => { looks.text = search.value; again(); }});
  const order = el("select", {"aria-label": "Order", onchange: () => { looks.order = order.value; again(); }},
    Object.entries(ORDER).map(([key, [name]]) => el("option", {value: key, selected: key === looks.order ? "" : null}, name)));
  const only = el("div", {class: "chips", role: "group", "aria-label": "Show"});
  const view = el("div", {class: "view", role: "group", "aria-label": "Show as"}, [["cards", "grid", "Cards"], ["list", "list", "List"]].map(([key, picture, name]) =>
    el("button", {class: "tool", "data-view": key, "aria-label": name, title: name, onclick: () => {
      looks.view = key;
      try { localStorage.setItem("whiskers-view", key); } catch (error) { /* then only while it is open */ }
      again();
    }}, icon(picture))));
  const tools = el("div", {class: "tools"}, el("label", {class: "search"}, icon("search"), search, el("kbd", {"aria-hidden": "true"}, "/")), only, order, view);
  let data = null, drawn = "";

  function choose(key) {
    looks.only = key;
    again();
    only.querySelector("[aria-pressed=true]").focus({preventScroll: true});
  }

  function again() {
    const left = only.scrollLeft, focused = results.contains(document.activeElement) ? document.activeElement.getAttribute("href") : null;
    for (const button of view.children) button.setAttribute("aria-pressed", String(button.dataset.view === looks.view));
    fill(only, Object.entries(ONLY).map(([key, [name]]) => el("button", {class: "chip", "aria-pressed": String(key === looks.only), onclick: () => choose(key)}, name)));
    only.scrollLeft = left;
    const found = chosen(data.drives), groups = new Map();
    for (const d of found) {
      const name = ORDER[looks.order][1] ? "" : d.time ? local(d.time, {month: "long", year: "numeric"}) : "Unknown date";
      groups.set(name, [...(groups.get(name) || []), d]);
    }
    fill(results, found.length ? [...groups].map(([name, drives]) => el("section", {}, groups.size > 1 ? el("h2", {class: "day"}, name) : null, el("div", {class: "drives" + (looks.view === "list" ? " list" : "")}, drives.map(card)))) :
      el("div", {class: "nothing small"}, el("h2", {}, "No drive matches"),
        el("button", {onclick: () => { looks.text = search.value = ""; choose("all"); }}, "Show all drives")));
    if (focused) results.querySelector('[href="' + focused + '"]')?.focus({preventScroll: true});
  }

  here.keys = (key) => {
    const cards = [...results.querySelectorAll(".drive")], at = cards.indexOf(document.activeElement);
    if (key === "ArrowDown" && document.activeElement === search && cards.length) return cards[0].focus() ?? true;
    if (at < 0 || !/^(Arrow(Up|Down|Left|Right)|Home|End)$/.test(key)) return false;
    const across = (c) => { const r = c.getBoundingClientRect(); return r.left + r.width / 2; };
    let to = {ArrowLeft: cards[at - 1], ArrowRight: cards[at + 1], Home: cards[0], End: cards[cards.length - 1]}[key];
    if (key === "ArrowUp" || key === "ArrowDown") {  // the nearest one in the next row, also across months
      const down = key === "ArrowDown", top = (c) => Math.round(c.getBoundingClientRect().top), from = top(cards[at]);
      const beyond = cards.filter((c) => down ? top(c) > from : top(c) < from);
      const row = beyond.length ? top(down ? beyond[0] : beyond[beyond.length - 1]) : 0;
      to = beyond.filter((c) => top(c) === row).sort((a, b) => Math.abs(across(a) - across(cards[at])) - Math.abs(across(b) - across(cards[at])))[0];
      if (!to && !down) to = search;
    }
    to?.focus();
    return true;
  };

  show(heading("Drives"), el("div", {class: "waiting", role: "status", "aria-label": "Loading"}, [1, 2, 3].map(() => el("i", {}))));
  await listed(alive, (fresh) => {
    data = fresh;
    const {drives} = data, device = data.device || {}, meters = drives.reduce((sum, d) => sum + (d.meters || 0), 0);
    fill(title, heading("Drives", drives.length ? count(drives.length, "drive") + (meters ? ", " + distance(meters) + " in all" : "") : null));
    fill(strip, el("a", {class: "strip", href: "#/status"}, el("i", {class: "dot" + (device.seen && data.now - device.seen < 86400 ? " green" : " grey")}),
      el("span", {}, device.seen ? "3X seen " + ago(device.seen, data.now) : "The 3X hasn't called yet"),
      el("span", {class: "muted"}, device.waiting ? count(device.waiting, "file") + " waiting" : device.seen ? "All sent" : "")));
    const now = JSON.stringify([drives, line]);
    if (now === drawn) return;
    drawn = now;
    if (drives.length) {
      const first = !tools.isConnected;
      if (first) show(el("div", {class: "overview"}, title, strip), tools, results);
      again();
      if (first && opened) results.querySelector('[href="#/drive/' + opened + '"]')?.focus({preventScroll: true});
      if (first) opened = null;
    } else {
      show(el("div", {class: "overview"}, title, strip), el("div", {class: "nothing"}, el("img", {class: "wide", src: "/assets/driving.webp", alt: "", width: 1024, height: 774}), el("h2", {}, "No drives yet"),
        el("p", {class: "soft"}, "The 3X sends each drive once the car is parked. There is nothing to do here."),
        el("p", {class: "muted"}, "If one is missing, look on the 3X: Settings, Whiskers, Drives, Your Own Cloud.")));
    }
  });
}

// *** one drive ***

// the drive's own track, if the record or report has one: a line on a plain card, no map service involved
function track(points) {
  const good = (Array.isArray(points) ? points : []).filter((p) => Array.isArray(p) && isFinite(p[0]) && isFinite(p[1]));
  if (good.length < 2) return null;
  const k = Math.cos(good[0][0] * Math.PI / 180);
  const xy = good.map(([lat, lon]) => [lon * k, -lat]);
  const xs = xy.map((p) => p[0]), ys = xy.map((p) => p[1]);
  const minX = Math.min(...xs), minY = Math.min(...ys), span = Math.max(Math.max(...xs) - minX, Math.max(...ys) - minY) || 1e-5;
  const at = xy.map(([x, y]) => [(x - minX) / span * 1000, (y - minY) / span * 1000]);
  const width = (Math.max(...xs) - minX) / span * 1000, height = (Math.max(...ys) - minY) / span * 1000;
  const first = at[0], last = at[at.length - 1];
  const end = (p, color) => el("circle", {cx: p[0], cy: p[1], r: 22, fill: color});
  return [el("svg", {class: "track", viewBox: [-60, -60, width + 120, height + 120].join(" "), preserveAspectRatio: "xMidYMid meet", role: "img",
    "aria-label": "The way that was driven"},
  el("defs", {}, el("linearGradient", {id: "way", gradientUnits: "userSpaceOnUse", x1: first[0], y1: first[1], x2: last[0], y2: last[1]},
    el("stop", {offset: 0, "stop-color": "#22d3ee"}), el("stop", {offset: 1, "stop-color": "#ec3cc4"}))),
  el("polyline", {points: at.map((p) => p.join(",")).join(" "), fill: "none", stroke: "url(#way)", "stroke-width": 4, "vector-effect": "non-scaling-stroke",
    "stroke-linejoin": "round", "stroke-linecap": "round"}), end(first, "#22d3ee"), end(last, "#ec3cc4")),
  el("p", {class: "ends"}, el("span", {}, el("i", {class: "dot"}), "Start"), el("span", {}, el("i", {class: "dot magenta"}), "End"))];
}

function player(d) {
  const minutes = Object.keys(d.durations).map(Number).filter((m) => d.durations[m] > 0).sort((a, b) => a - b);
  const marks = (Array.isArray(d.record.marks) ? d.record.marks : []).map((m) => ({
    kind: m.kind, at: Number.isFinite(m.seconds) ? m.seconds : (m.segment || 0) * 60, value: m.value, detail: m.detail})).sort((a, b) => a.at - b.at);
  const total = Math.max(d.seconds, 1, ...marks.map((m) => m.at));
  const percent = (s) => Math.min(100, Math.max(0, 100 * s / total)) + "%";
  let current = null, position = 0, dragging = false, rows = [];

  const tool = (name, label, act) => el("button", {class: "tool", "aria-label": label, title: label, onclick: act}, icon(name));
  const video = el("video", {playsinline: "", preload: "metadata", poster: "/thumb/" + d.drive + ".jpg", tabindex: "-1"});
  video.muted = true;
  const big = el("button", {class: "big", "aria-label": "Play", onclick: () => toggle()}, icon("play"));
  const trouble = el("div", {class: "trouble", hidden: ""}, el("p", {}), el("button", {onclick: () => { const s = position; current = null; seek(s, true); }}, "Try again"));
  const stage = el("div", {class: "stage"}, video, el("i", {class: "spinner"}), big, trouble);
  const play = tool("play", "Play", () => toggle());
  const bubble = el("span", {class: "bubble", hidden: ""});
  const sound = tool("mute", "Sound on", () => { video.muted = !video.muted; });
  const speed = el("button", {class: "tool text", "aria-label": "Speed, now 1", onclick: () => {
    const all = [1, 2, 4, 0.5];
    video.playbackRate = video.defaultPlaybackRate = all[(all.indexOf(video.playbackRate) + 1) % all.length];
  }}, "1×");
  const full = tool("full", "Full screen", () => {
    if (document.fullscreenElement) document.exitFullscreen();
    else if (box.requestFullscreen) box.requestFullscreen().catch(() => {});
    else video.webkitEnterFullscreen?.();  // an iPhone only does this with the video itself
  });
  const time = el("span", {class: "time"}), now = el("div", {class: "now"});
  const save = el("a", {class: "button", download: ""}, icon("down"), "Save minute");

  function load(minute, offset, start) {
    trouble.hidden = true;
    if (current !== minute) {
      current = minute;
      stage.classList.add("busy");
      video.src = save.href = "/video/" + d.drive + "/" + minute + ".mp4";
      save.download = d.drive + "--" + minute + ".mp4";
      video.addEventListener("loadedmetadata", () => { if (current === minute && offset) video.currentTime = offset; }, {once: true});
    } else {
      video.currentTime = offset;
    }
    if (start) video.play().catch(() => {});  // right in the tap: later an iPhone wouldn't allow it
  }
  function place(s) {
    position = s;
    now.style.left = percent(s);
    time.textContent = clock(s) + " / " + clock(total);
    slider.setAttribute("aria-valuenow", Math.round(s));
    slider.setAttribute("aria-valuetext", clock(s));
    const near = marks.findLastIndex?.((m) => m.at - 3.1 <= s && s < m.at + 10) ?? -1;  // the mark that is being looked at
    rows.forEach((row, i) => { if (row.hasAttribute("aria-current") !== (i === near)) row.toggleAttribute("aria-current", i === near); });
  }
  function seek(s, start) {
    s = Math.min(total, Math.max(0, s));
    place(s);
    if (!minutes.length) return;
    const minute = minutes.filter((m) => m * 60 <= s).pop() ?? minutes[0];
    load(minute, Math.min(Math.max(0, s - minute * 60), Math.max(0, d.durations[minute] - 0.1)), start);
  }
  function toggle() {
    if (!video.paused) video.pause();
    else if (video.ended) seek(0, true);
    else video.play().catch(() => {});
  }
  function playing() {
    const on = !video.paused;
    stage.classList.toggle("on", on);
    fill(play, icon(on ? "pause" : "play"));
    for (const button of [play, big]) button.setAttribute("aria-label", on ? "Pause" : "Play");
    play.title = (on ? "Pause" : "Play") + " (Space)";
  }

  // a finger on the line: near a mark it means the mark, and the video starts a little before it
  const slider = el("div", {class: "timeline", role: "slider", tabindex: "0", "aria-label": "Position in the drive", "aria-valuemin": 0, "aria-valuemax": Math.round(total)},
    el("div", {class: "whole"}));
  const under = (event) => {
    const area = slider.getBoundingClientRect();
    return Math.min(total, Math.max(0, total * (event.clientX - area.left) / area.width));
  };
  const closest = (s) => marks.filter((m) => Math.abs(m.at - s) < total * 7 / slider.clientWidth).sort((a, b) => Math.abs(a.at - s) - Math.abs(b.at - s))[0];
  slider.addEventListener("pointermove", (event) => {  // a mouse gets told what is there before it clicks
    if (event.pointerType !== "mouse") return;
    const s = under(event), near = closest(s);
    bubble.textContent = clock(near ? near.at : s) + (near ? "  " + kindName(near.kind) : "");
    bubble.hidden = false;
    const half = bubble.offsetWidth / 2, x = event.clientX - slider.getBoundingClientRect().left;
    bubble.style.left = Math.max(half - 12, Math.min(slider.clientWidth - half + 12, x)) + "px";
  });
  slider.addEventListener("pointerleave", () => { bubble.hidden = true; });
  slider.addEventListener("pointerdown", (event) => { dragging = true; slider.setPointerCapture(event.pointerId); place(under(event)); });
  slider.addEventListener("pointermove", (event) => { if (dragging) place(under(event)); });
  slider.addEventListener("pointercancel", () => { dragging = false; });
  slider.addEventListener("pointerup", (event) => {
    if (!dragging) return;
    dragging = false;
    const s = under(event), near = closest(s);
    seek(near ? near.at - 3 : s, true);
  });
  slider.addEventListener("keydown", (event) => {
    const step = {ArrowLeft: -5, ArrowRight: 5, PageDown: -60, PageUp: 60, Home: -total, End: total}[event.key];
    if (step) seek(position + step, !video.paused);
    else if (event.key === " " || event.key === "Enter") toggle();
    else return;
    event.preventDefault();
  });
  for (const m of minutes) {
    const have = el("div", {class: "have"});
    have.style.left = percent(m * 60);
    have.style.width = percent(d.durations[m]);
    slider.append(have);
  }
  for (const m of marks) {
    const tick = el("i", {class: "mark " + kindColor(m.kind)});
    tick.style.left = percent(m.at);
    slider.append(tick);
  }
  slider.append(now, bubble);

  const box = el("div", {class: "player"}, stage, slider, el("div", {class: "controls"}, play, tool("rewind", "Back 10 seconds", () => seek(position - 10, !video.paused)),
    tool("forward", "Ahead 10 seconds", () => seek(position + 10, !video.paused)), time, speed, sound,
    el("button", {class: "tool shortcuts", "aria-label": "Keyboard shortcuts", title: "Keyboard shortcuts (?)", onclick: shortcuts}, icon("keys")), full));
  video.addEventListener("click", toggle);
  video.addEventListener("dblclick", () => full.click());
  for (const event of ["play", "pause", "ended"]) video.addEventListener(event, playing);
  video.addEventListener("waiting", () => stage.classList.add("busy"));
  for (const event of ["playing", "canplay", "loadeddata"]) video.addEventListener(event, () => stage.classList.remove("busy"));
  video.addEventListener("timeupdate", () => { if (!dragging && !video.seeking && video.readyState > 1) place(current * 60 + video.currentTime); });
  video.addEventListener("ratechange", () => {
    speed.textContent = String(video.playbackRate).replace("0.5", "½") + "×";
    speed.setAttribute("aria-label", "Speed, now " + video.playbackRate);
  });
  video.addEventListener("volumechange", () => {
    fill(sound, icon(video.muted ? "mute" : "sound"));
    sound.setAttribute("aria-label", video.muted ? "Sound on" : "Sound off");
    sound.title = (video.muted ? "Sound on" : "Sound off") + " (M)";
  });
  video.addEventListener("ended", () => { const next = minutes.find((m) => m > current); if (next !== undefined) load(next, 0, true); });
  video.addEventListener("error", async () => {
    if (!video.getAttribute("src")) return;  // the page was left
    stage.classList.remove("busy");
    trouble.firstChild.textContent = "The video can't be played right now.";
    trouble.hidden = false;
    playing();
    await reach("/api/session").catch(() => { trouble.firstChild.textContent = "The video needs a connection."; });
  });
  place(0);
  playing();
  sound.title = "Sound on (M)";
  if (minutes.length) load(minutes[0], 0, false);

  rows = marks.map((m) => el("button", {class: "row", disabled: minutes.length ? null : "", onclick: () => { seek(m.at - 3, true); box.scrollIntoView({block: "center", behavior: "smooth"}); }},
    el("i", {class: "dot " + kindColor(m.kind)}),
    el("span", {class: "grow"}, kindName(m.kind) + (m.kind === "hardBraking" && m.value ? " (" + m.value.toFixed(1) + " m/s²)" : ""),
      m.detail ? el("small", {}, m.kind === "modeChanged" ? changes(m.detail) : m.detail) : null),
    el("span", {class: "muted"}, clock(m.at))));
  function keys(key) {
    if (!minutes.length) return false;
    const mark = key === "n" ? marks.find((m) => m.at - 3 > position + 0.5) : key === "p" ? marks.findLast?.((m) => m.at - 3 < position - 2) : null;
    if (key === " " || key === "k") toggle();
    else if (key === "ArrowLeft" || key === "ArrowRight") seek(position + (key === "ArrowLeft" ? -5 : 5), !video.paused);
    else if (key === "j" || key === "l") seek(position + (key === "j" ? -10 : 10), !video.paused);
    else if (key === "m") sound.click();
    else if (key === "f") full.click();
    else if (key === "n" || key === "p") { if (mark) seek(mark.at - 3, !video.paused); }
    else return false;
    return true;
  }
  return {box: minutes.length ? box : el("div", {class: "stage"}, el("p", {class: "without"}, "No video of this drive here")), save: minutes.length ? save : null, marks: rows, keys,
    stop: () => { video.pause(); video.removeAttribute("src"); video.load(); }};
}

function files(d) {
  const minutes = new Map(), whole = [];
  const link = (href, name, more) => el("a", {class: "file", href, download: ""}, icon("down"), el("span", {}, name, el("small", {}, more)));
  for (const [rel, size] of Object.entries(d.files)) {
    const [first, second] = rel.split("/"), name = second || first;
    const one = link("/files/" + d.drive + "/" + rel, FILES[name.split(".")[0]] || name, name + ", " + bytes(size));
    if (second === undefined) whole.push(one);
    else minutes.set(Number(first), [...(minutes.get(Number(first)) || []), one]);
  }
  for (const [m, links] of minutes) if (d.durations[m] > 0) links.unshift(link("/video/" + d.drive + "/" + m + ".mp4", "Video for a phone", "MP4"));
  const group = (title, links) => el("details", {class: "fold"}, el("summary", {}, title, el("span", {class: "muted"}, count(links.length, "file"))), el("div", {class: "files"}, links));
  return [whole.length ? el("div", {class: "files"}, whole) : null, [...minutes.keys()].sort((a, b) => a - b).map((m) => group("Minute " + (m + 1), minutes.get(m)))];
}

const plain = (v) => v === true ? "On" : v === false ? "Off" : v === "" || v === null || v === undefined ? "None" : String(v);

// every setting that the drive was made with, folded away
function settings(mode) {
  let features = {};
  try { features = JSON.parse(mode.features || "{}"); } catch (error) { /* an older or damaged record */ }
  const all = Object.entries({...mode, ...features}).filter(([key]) => key !== "features" && !key.endsWith("DEPRECATED"));
  if (!all.length) return null;
  return el("details", {class: "panel fold settings"}, el("summary", {}, "Settings on this drive", el("span", {class: "muted"}, String(all.length))),
    el("dl", {class: "facts"}, all.map(([key, v]) => el("div", {}, el("dt", {}, words(key)), el("dd", {class: v === true ? "good" : v === false ? "muted" : ""}, plain(v))))));
}

// a report that came without its page: what it says, as rows
function reportRows(value, name = "", deep = 0) {
  if (Array.isArray(value)) return [[name, value.length && value.length < 12 && value.every((v) => typeof v !== "object") ? value.map(plain).join(", ") : count(value.length, "entry", "entries")]];
  if (value && typeof value === "object") return deep > 2 ? [] : Object.entries(value).flatMap(([k, v]) => reportRows(v, (name ? name + ", " : "") + words(k), deep + 1));
  return [[name, typeof value === "number" ? String(Math.round(value * 100) / 100) : plain(value)]];
}

async function drive(alive, name) {
  const path = "/api/drives/" + name;
  const old = memory.get(path) || await remembered(path);
  const asking = get(path);
  asking.catch(() => {});
  let d = null;
  try {
    d = await (old ? Promise.race([asking, wait(2500).then(() => null)]) : asking);
  } catch (error) {
    if (!old || !(error instanceof Offline)) throw error;
  }
  if (!alive()) return;
  if (!d) {
    d = old.answer;
    copyFrom = old.at;
    memory.set(path, old);
  }
  notice();

  const record = d.record = d.record || {}, mode = record.mode || {}, about = record.state || {}, driven = record.summary || {};
  const p = player(d);
  here.leave = p.stop;
  const keep = el("button", {class: "keep", onclick: async () => {
    d.keep = !(waiting(name)?.keep ?? d.keep);
    await change({drive: name, keep: d.keep});
    if (waiting(name) && !connected) toast("Saved when there is a connection.");
  }});
  const remove = el("button", {class: "danger", onclick: async () => {
    if (!await question({title: "Delete this drive?", text: "It goes from the cloud for good. The 3X keeps its own copy, and won't send it again.", action: "Delete", danger: true})) return;
    change({drive: name, remove: true});
    location.hash = "#/";
  }}, icon("trash"), "Delete");
  const undo = el("div", {});
  here.redraw = () => {
    const job = waiting(name), on = job && !job.remove ? job.keep : d.keep;
    fill(keep, icon("star"), on ? "Kept" : "Keep");
    keep.setAttribute("aria-pressed", String(Boolean(on)));
    remove.disabled = Boolean(job && job.remove);
    fill(undo, job && job.remove ? el("div", {class: "bar red"}, el("span", {}, "Deleted when there is a connection."),
      el("button", {onclick: () => setLine(line.filter((j) => j !== job))}, "Undo")) : null);
  };
  here.redraw();

  // the drives next to this one, in the order of the list that it was opened from
  opened = name;
  const beside = el("div", {class: "beside"}), sides = {};
  const neighbors = (list) => {
    const all = chosen(list.drives), at = all.findIndex((other) => other.drive === name);
    if (at < 0) return;
    Object.assign(sides, {N: all[at + 1], P: all[at - 1]});
    fill(beside, [["P", "back", "Previous drive"], ["N", "next", "Next drive"]].map(([key, picture, text]) => sides[key] ?
      el("a", {class: "button", href: "#/drive/" + sides[key].drive, "aria-label": text + ", " + dated(sides[key].time), title: text + ", " + dated(sides[key].time) + " (Shift+" + key + ")"},
        icon(picture)) : el("button", {disabled: "", "aria-label": text}, icon(picture))));
  };
  (async () => {
    const list = memory.get("/api/drives")?.answer || (await remembered("/api/drives"))?.answer || await get("/api/drives");
    if (alive()) neighbors(list);
  })().catch(() => {});  // then without them
  here.keys = (key) => {
    if (sides[key]) location.hash = "#/drive/" + sides[key].drive;
    else if (key === "s") keep.click();
    else return p.keys(key);
    return true;
  };

  const by = share(driven), map = track(record.track || (d.reportData || {}).track);
  const tile = (value, label, more) => el("div", {class: "tile"}, el("b", {}, value), el("span", {}, label), more);
  show(
    undo,
    el("div", {class: "crumbs"}, el("a", {class: "back", href: "#/"}, icon("back"), "All drives"), beside, heading(day(d.time), hour(d.time))),
    el("div", {class: "columns"},
      el("div", {}, p.box, el("div", {class: "actions"}, keep, p.save, remove),
        el("div", {class: "tiles"}, driven.meters > 0 ? tile(distance(driven.meters), "driven") : null, tile(long(d.seconds), "long"),
          by === null ? null : tile(by + "%", "by WhiskersPilot", meter(by / 100, by + "%")), Number.isFinite(driven.stops) ? tile(driven.stops, driven.stops === 1 ? "stop" : "stops") : null),
        map ? panel("Track", map) : null),
      el("div", {},
        panel(p.marks.length ? count(p.marks.length, "mark") : "No marks", p.marks.length ? el("div", {class: "rows marks"}, p.marks) :
          el("p", {class: "soft"}, "Bookmarks, warnings and hard braking would be listed here.")),
        panel("About", facts([["Gas and brake", mode.openpilotLongitudinal === undefined ? null : mode.openpilotLongitudinal ? "WhiskersPilot" : "The car's own cruise control"],
          ["Car", carName(about.car)], ["Version", [about.forkVersion, (about.commit || "").slice(0, 9)].filter(Boolean).join(", ")],
          ["Size here", bytes(d.size)], ["Drive", el("code", {}, d.drive)]])),
        settings(mode))),
    d.files["report.html"] ? panel("Drive report", el("iframe", {src: "/report/" + name, sandbox: "", title: "Drive report", loading: "lazy"})) :
      d.files["report.json"] ? panel("Drive report", facts(reportRows(d.reportData).slice(0, 80))) : null,
    panel("Files", files(d)));
}

// *** status ***

const installed = () => navigator.standalone === true || matchMedia("(display-mode: standalone)").matches;

async function statusPage(alive) {
  show(heading("Status"), el("div", {class: "waiting", role: "status", "aria-label": "Loading"}, [1, 2].map(() => el("i", {}))));
  await listed(alive, (data) => {
    const device = data.device || {}, backups = data.settings || [], open = page.querySelector("details[open]");
    const refresh = el("button", {class: "tool", "aria-label": "Refresh", title: "Refresh", onclick: () => { refresh.classList.add("busy"); wake().finally(() => refresh.classList.remove("busy")); }},
      icon("refresh"));
    show(heading("Status", null, refresh), el("div", {class: "cards"},
      panel("Your 3X", el("p", {class: "large"}, el("i", {class: "dot" + (device.seen && data.now - device.seen < 86400 ? " green" : " grey")}),
        device.seen ? "Seen " + ago(device.seen, data.now) : "Not heard from yet"),
      facts([["To be sent", device.waiting ? count(device.waiting, "file") : device.seen ? "Nothing, all sent" : null], ["Free space", typeof device.free === "number" ? bytes(device.free) : null],
        ["Version", device.version], ["Branch", device.branch]]),
      el("p", {class: "muted"}, "It calls in while the car is parked.")),
      panel("Cloud storage", el("p", {class: "large"}, bytes(data.used) + " of " + bytes(data.quota)), meter(data.used / data.quota, "Storage used"),
        facts([["Drives", String(data.drives.length)], ["Kept", String(data.drives.filter(ONLY.kept[1]).length)], ["Free on the server", bytes(data.free)]]),
        el("p", {class: "muted"}, "When it is full, the oldest drives that you don't keep make room.")),
      panel("Settings backups", el("p", {class: "large"}, backups.length ? dated(backups[0]) : "None yet"),
        backups.length > 1 ? el("details", {class: "fold", open: open ? "" : null}, el("summary", {}, "Earlier ones", el("span", {class: "muted"}, String(backups.length - 1))),
          el("ul", {}, backups.slice(1).map((t) => el("li", {}, dated(t))))) : null,
        el("p", {class: "muted"}, "The 3X saves its settings here whenever they change.")),
      panel("This app", el("p", {class: "large"}, installed() ? "On your Home Screen" : "In a browser"),
        installed() ? null : el("p", {class: "soft"}, "On an iPhone, tap Share, then Add to Home Screen. It opens in its own window then, and asks you to sign in once. " +
          "On a computer, Chrome and Edge can install it from the address bar."),
        el("p", {class: "muted"}, window.caches ? "What you have looked at stays readable without a connection. Videos need one." : "At this address nothing is kept for when there is no connection."),
        el("div", {class: "actions shortcuts"}, el("button", {onclick: shortcuts}, icon("keys"), "Keyboard shortcuts")))));
  });
}

// *** the account ***

// asked for ahead of the tap, as in login.js. quiet: only try, without going to the sign-in page
let creation = null;
async function creationOptions(quiet) {
  if (creation && Date.now() - creation.at < 4 * 60000) return creation.options;
  const path = "/api/account/passkeys/options";
  let answer;
  if (quiet) {
    const tried = await ask(path, {method: "POST", headers: {"X-Whiskers": "1", "X-CSRF": session.csrf || ""}, body: "{}"});
    if (!tried.ok) return null;
    answer = tried.answer;
  } else {
    answer = await post(path);
  }
  creation = {at: Date.now(), options: answer};
  return answer;
}

async function addPasskey() {
  const asked = await creationOptions();
  creation = null;  // each counts once
  const made = await navigator.credentials.create({publicKey: {...asked, challenge: raw(asked.challenge), user: {...asked.user, id: raw(asked.user.id)},
    excludeCredentials: asked.excludeCredentials.map((c) => ({...c, id: raw(c.id)}))}});
  const device = /iPhone|iPad|Android|Windows|Mac|Linux/.exec(navigator.userAgent);
  await post("/api/account/passkeys/add", {title: (device ? device[0] : "Passkey") + ", " + new Date().toLocaleDateString(),
    clientDataJSON: b64(made.response.clientDataJSON), attestationObject: b64(made.response.attestationObject)});
}

async function account(alive) {
  let answer;
  try {
    answer = await get("/api/account");
  } catch (error) {
    const old = memory.get("/api/account") || await remembered("/api/account");
    if (!old || !(error instanceof Offline)) throw error;
    copyFrom = old.at;
    answer = old.answer;
  }
  if (!alive()) return;
  notice();
  const can = session.passkeys && window.PublicKeyCredential;
  const ahead = () => { if (can && connected && alive()) creationOptions(true).catch(() => {}); };
  const problem = el("p", {class: "problem", role: "alert"}), list = el("div", {});
  const act = (work) => async (event) => {
    event.preventDefault();
    const button = event.submitter || event.currentTarget;
    problem.textContent = "";
    button.disabled = true;
    button.classList.add("busy");
    try {
      await work();
    } catch (error) {
      problem.textContent = error instanceof Offline ? "No connection to the server, so this may not have been changed. What you typed is still here." :
        error.name === "InvalidStateError" ? "This device has a passkey already." : error.name === "NotAllowedError" ? "Canceled, or it took too long." : error.message;
      problem.scrollIntoView({block: "center"});  // the button can be far below it
    } finally {
      button.disabled = false;
      button.classList.remove("busy");
      ahead();
    }
  };
  function draw() {  // only the passkeys: what is typed below stays
    fill(list, answer.passkeys.length ? el("div", {class: "rows"}, answer.passkeys.map((p) => el("div", {class: "row key"}, icon("key"),
      el("span", {class: "grow"}, p.title, el("small", {}, p.used ? "Last used " + dated(p.used) : "Not used yet")),
      el("span", {class: "both"}, el("button", {onclick: act(async () => {
        const title = await question({title: "Name of this passkey", action: "Save", value: p.title});
        if (title) { await post("/api/account/passkeys/rename", {id: p.id, title}); await again(); }
      })}, "Rename"),
      el("button", {class: "danger", onclick: act(async () => {
        if (!await question({title: "Remove this passkey?", text: p.title + ". Where it was used to sign in is signed out.", action: "Remove it", danger: true})) return;
        await post("/api/account/passkeys/remove", {id: p.id});
        await again();
      })}, "Remove"))))) : null);
  }
  const again = async () => { answer = await get("/api/account"); draw(); };
  draw();
  const secret = (id, name, extra) => el("input", {type: "password", autocomplete: name, required: "", id, maxlength: 256, ...extra});
  const current = secret("current", "current-password"), fresh = secret("fresh", "new-password", {minlength: 12});
  const leave = (path) => act(async () => {
    if (line.length && !await question({title: "Sign out now?", text: "What waits for a connection is lost: " + count(line.length, "change") + ".", action: "Sign out now", danger: true})) return;
    await post(path);
    setLine([]);
    await signIn();
  });
  show(heading("Account", session.name), problem, el("div", {class: "cards"},
    panel("Passkeys", el("p", {class: "soft"}, "Sign in with your face, fingerprint or PIN instead of the password. Add one on each device you use."), list,
      el("div", {class: "actions"}, can ? el("button", {class: "main", onclick: act(async () => { await addPasskey(); await again(); toast("The passkey is added."); })}, "Add a passkey") :
        el("span", {class: "muted"}, "This browser or the server can't use passkeys."))),
    panel("Password", el("form", {class: "form", onsubmit: act(async () => {
      await post("/api/account/password", {current: current.value, new: fresh.value});
      current.value = fresh.value = "";
      creation = null;
      session.csrf = "";  // this is a new session
      toast("The password is changed. Every other device is signed out.");
      await learnSession();
    })}, el("input", {type: "text", autocomplete: "username", value: session.name || "", hidden: ""}),
    el("label", {for: "current"}, "Current password"), current, el("label", {for: "fresh"}, "New password, at least 12 characters"), fresh,
    el("button", {type: "submit"}, "Change password"))),
    panel("Sign out", el("p", {class: "soft"}, "This also takes the copies for offline off this device."), el("div", {class: "actions"},
      el("button", {onclick: leave("/api/logout")}, "Sign out"), el("button", {onclick: leave("/api/account/logout-all")}, "Sign out everywhere")))));
  ahead();
}

// *** getting around ***

let turn = 0, address = null;

async function route() {
  const mine = ++turn, alive = () => mine === turn, match = location.hash.match(/^#\/drive\/([\w-]+)$/);
  const name = location.hash === "#/status" ? "status" : location.hash === "#/account" && session.public ? "account" : "drives";
  here.leave?.();
  here = {};
  copyFrom = null;
  for (const tab of document.querySelectorAll("#tabs a")) {
    if (tab.dataset.tab === name) tab.setAttribute("aria-current", "page");
    else tab.removeAttribute("aria-current");
  }
  if (address !== location.hash) show(el("p", {class: "loading"}, el("i", {class: "spinner"}), "Loading"));
  address = location.hash;
  const place = places.get(address) || 0;
  window.scrollTo(0, 0);
  setTimeout(() => { if (alive() && place) window.scrollTo(0, place); }, 0);  // what is in memory is drawn by then
  try {
    await (match ? drive(alive, match[1]) : {status: statusPage, account, drives: home}[name](alive));
  } catch (error) {
    if (alive()) lost(error.message || "Something went wrong.", error instanceof Offline);
  }
}

window.addEventListener("scroll", () => { if (address === location.hash) places.set(address, window.scrollY); }, {passive: true});
window.addEventListener("hashchange", () => {
  if (location.hash.startsWith("#/drive/")) places.delete(location.hash);
  route();
});

async function wake() {
  if (!session.csrf && session.public !== false) await learnSession().catch(() => {});
  if (line.some((job) => !job.problem)) await sendLine();
  if (here.refresh) await here.refresh();
  else if (!connected) await get("/api/session").catch(() => {});
}
let awake = Date.now();
document.addEventListener("visibilitychange", () => {  // a web app has no reload button, and lies in the background for days
  if (!document.hidden && Date.now() - awake > 20000) { awake = Date.now(); wake(); }
});
window.addEventListener("online", wake);
window.addEventListener("offline", () => connection(false));
setInterval(() => { if (!document.hidden && (!connected || !sending && line.some((job) => !job.problem))) wake(); }, 15000);

(async () => {
  const known = await remembered("/api/session");
  const learned = learnSession().then(() => true, () => false);
  await (known ? Promise.race([learned, wait(1500)]) : learned);
  if (session.public === undefined && known) session = {...known.answer};
  const tab = () => { document.getElementById("account").hidden = !session.public; };
  tab();
  route();
  if (await learned) {
    tab();
    navigator.serviceWorker?.ready.then((worker) => worker.active.postMessage("signed in"));
    if (line.length) sendLine();
  }
})();
