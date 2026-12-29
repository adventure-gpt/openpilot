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
  single: "M3 6h18v12H3z", pip: "M3 5h18v14H3zM13 12h6v5h-6z", side: "M3 6h8v12H3zM13 6h8v12h-8z", edit: "M5 19h4L19 9l-4-4L5 15z", check: "M5 12l5 5 9-10", undo: "M9 7L4 12l5 5M4 12h11a5 5 0 0 1 0 10h-3",
  pc: "M3 5h18v11H3zM9 20h6M12 16v4",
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
const bytes = (n) => n >= 1e12 ? (n / 1e12).toFixed(1) + " TB" : n >= 1e9 ? (n / 1e9).toFixed(n % 1e9 ? 1 : 0) + " GB" : n >= 1e6 ? (n / 1e6).toFixed(n >= 1e7 ? 0 : 1) + " MB" : Math.ceil(n / 1e3) + " kB";
const count = (n, one, many) => n + " " + (n === 1 ? one : many || one + "s");
const local = (t, how) => new Date(t * 1000).toLocaleString(undefined, how);
const named = (d) => d.time ? dated(d.time) : d.added ? "Added " + dated(d.added) : "Unknown date";  // the 3X hadn't got the time yet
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

// pc: the archive's PC can't answer, and why, in the server's words. preparing: it can in a moment
const refusal = (status, answer) => Object.assign(new Error(answer.pc ? answer.error : status === 404 ? "That isn't here (anymore)." : "The server said " + status + "."),
  {status, pc: answer.pc, preparing: answer.preparing, of: answer.of});

// from the archive: the PC looks through a video before it can be played, and says how far it is
async function patiently(ask_, still, say) {
  for (;;) {
    try {
      return await ask_();
    } catch (error) {
      if (error.preparing === undefined || !still()) throw error;
      say?.("Your PC is getting this ready: " + (error.of - error.preparing) + " of " + error.of);
      await wait(700);
    }
  }
}

async function get(path) {
  const {ok, status, answer} = await reach(path);
  if (!ok) throw refusal(status, answer);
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
  remember("/api/session", {public: answer.public, name: answer.name, passkeys: answer.passkeys, archive: answer.archive});  // not its secret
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
    [", .", "One picture back or ahead"], ["1 2 3", "Road, wide or cabin camera"], ["V", "Layout"], ["C", "Save a video"], ["F", "Full screen"], ["M", "Sound"], ["S", "Keep"]]]];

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
const looks = {view: "cards"};  // of the lists of drives
try { if (localStorage.getItem("whiskers-view") === "list") looks.view = "list"; } catch (error) { /* then cards */ }
// where drives are: on this server, and in the archive on the PC, which has the same addresses below /archive. opened: the drive that was looked at last
const CLOUD = {base: "", list: "/api/drives", page: "#/", drive: "#/drive/", title: "Drives", all: "All drives", looks: {text: "", only: "all", order: "newest"}, opened: null};
const ARCHIVE = {base: "/archive", list: "/archive/api/drives", page: "#/archive", drive: "#/archive/", title: "Archive", all: "The whole archive",
  looks: {text: "", only: "all", order: "newest"}, opened: null};
const places = new Map();  // address -> how far it was scrolled

const heading = (title, more, ...right) => el("div", {class: "heading"}, el("div", {}, el("h1", {}, title), more ? el("p", {class: "soft"}, more) : null), right);
const panel = (title, ...children) => el("section", {class: "panel"}, title ? el("h2", {}, title) : null, children);
const facts = (rows) => el("dl", {class: "facts"}, rows.filter((r) => there(r[1]) && r[1] !== "").map(([k, v]) => el("div", {}, el("dt", {}, k), el("dd", {}, v))));

function meter(part, label) {
  const bar = el("i", {});
  bar.style.width = Math.min(100, Math.max(0, 100 * part)) + "%";
  return el("div", {class: "meter", role: "img", "aria-label": label}, bar);
}

const asleep = () => el("img", {src: "/assets/asleep.webp", alt: "", width: 149, height: 160});

function lost(message, offline) {
  show(el("div", {class: "nothing"}, asleep(), el("h1", {}, offline ? "No connection" : message),
    offline ? el("p", {class: "soft"}, "There is no copy of this page on this device.") : null,
    el("div", {class: "actions"}, el("button", {class: "main", onclick: route}, "Try again"), el("a", {class: "button", href: "#/"}, "All drives"))));
}

// a drive of the archive while the PC is away: nothing is broken, it is only somewhere else
async function away(error, name, alive) {
  const list = memory.get(ARCHIVE.list) || await remembered(ARCHIVE.list), known = (list?.answer.drives || []).find((d) => d.drive === name);
  if (!alive()) return;
  show(el("div", {class: "nothing"}, asleep(), el("h1", {}, "Only on your PC"), el("p", {class: "soft"}, error.message + " This drive can be watched when it is back."),
    el("div", {class: "actions"}, known?.cloud ? el("a", {class: "button main", href: CLOUD.drive + name}, "Watch the cloud's copy") : null,
      el("button", {onclick: route}, "Try again"), el("a", {class: "button", href: ARCHIVE.page}, ARCHIVE.all))));
}

// what was loaded before at once, then what the server says now
async function listed(alive, draw, from = CLOUD) {
  const path = from.list;
  let old = memory.get(path) || await remembered(path);
  if (!old && from === ARCHIVE) {  // the server knows what the PC said the last time, and doesn't have to wait for it
    const answer = await get(path + "?known=1").catch(() => null);
    if (answer?.at) old = {at: Date.now(), answer};
  }
  if (!alive()) return;
  if (old) {
    memory.set(path, old);
    copyFrom = old.at;
    draw(old.answer, true);
    notice();
  }
  here.refresh = async () => {
    try {
      const before = done, fresh = await get(path);
      if (!alive()) return;
      if (before !== done) return here.refresh();  // asked before something was deleted or kept: it would bring that back
      copyFrom = null;
      here.away = from === ARCHIVE && fresh.set && !fresh.available;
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

const person = (name) => String(name).replace(/(^|\s)\S/g, (c) => c.toUpperCase());

function card(d, from) {
  const here_ = from === CLOUD, job = here_ && waiting(d.drive), kept = job && !job.remove ? job.keep : d.keep, going = job && job.remove;
  const coming = here_ && (memory.get("/api/drives")?.answer.arriving || {})[d.drive];
  const by = share(d), marks = {red: 0, amber: 0, "": 0};
  for (const [kind, n] of Object.entries(d.kinds || {})) marks[kindColor(kind)] += n;
  const picture = d.video ? el("img", {src: from.base + "/thumb/" + d.drive + ".jpg", alt: "", loading: "lazy", width: 526, height: 330,
    onerror: (event) => event.target.replaceWith(el("span", {class: "without"}, "No picture"))}) : el("span", {class: "without"}, "No video");
  const tag = (text, color) => el("em", {class: "tag " + (color || "")}, text);
  return el("a", {class: "drive" + (going ? " going" : ""), href: from.drive + d.drive},
    el("div", {class: "picture"}, picture, el("span", {class: "length"}, clock(d.seconds)),
      kept ? el("span", {class: "kept", title: d.saved ? "Kept, and saved on your PC" : "Kept"}, icon("star"), el("span", {}, d.saved ? "Kept, on your PC" : "Kept")) : null),
    el("div", {class: "about"},
      el("span", {class: "when"}, d.time ? day(d.time, true) + (d.title ? ", " + hour(d.time) : "") : "Added " + day(d.added, true)), el("b", {}, d.title || hour(d.time || d.added)),
      el("span", {class: "soft"}, d.meters > 0 ? distance(d.meters) + " · " + long(d.seconds) : long(d.seconds) + " · " + bytes(d.size)),
      by === null ? null : [el("span", {class: "by"}, by + "% by WhiskersPilot"), meter(by / 100, by + "% of the way by WhiskersPilot")],
      el("span", {class: "tags"}, going ? tag(job.problem ? "Not deleted" : "Being deleted", "red") : [
        coming ? tag("Arriving, " + Math.floor(100 * coming[0] / Math.max(1, coming[1])) + "%") : null,
        here_ ? null : [d.copying ? tag("Being copied", "cyan") : d.lacks ? tag(count(d.lacks, "file") + " to come") : null, d.cloud ? null : tag("Only on the PC"), d.driver ? tag(person(d.driver)) : null],
        marks.red ? tag(count(marks.red, "alert"), "red") : null, marks.amber ? tag(count(marks.amber, "warning"), "amber") : null,
        marks[""] ? tag(count(marks[""], "mark")) : null, d.report ? tag("Report") : null]),
      el("span", {class: "size muted"}, bytes(d.size))));
}

CLOUD.only = {all: ["All", () => true], kept: ["Kept", (d) => waiting(d.drive)?.keep ?? d.keep], marks: ["With marks", (d) => d.marks > 0],
  report: ["With a report", (d) => d.report]};
ARCHIVE.only = {all: CLOUD.only.all, pc: ["Only on the PC", (d) => !d.cloud], originals: ["Original video", (d) => d.originals > 0], marks: CLOUD.only.marks};
const ORDER = {newest: ["Newest first"], oldest: ["Oldest first"], longest: ["Longest first", (d) => d.seconds], largest: ["Largest first", (d) => d.size]};

function chosen(drives, from) {
  const {looks: {text: typed, only, order}} = from, wanted = typed.toLowerCase().split(/\s+/).filter(Boolean);
  const text = (d) => [d.drive, d.title, d.note, d.driver, day(d.time), d.time ? local(d.time, {weekday: "long", month: "long", day: "numeric", year: "numeric"}) : "", dated(d.time),
    ...Object.keys(d.kinds || {}).map(kindName)].join(" ").toLowerCase();
  const found = drives.filter(from.only[only][1]).filter((d) => !wanted.length || wanted.every((w) => text(d).includes(w)));
  const by = ORDER[order][1];
  return by ? found.sort((a, b) => by(b) - by(a)) : order === "oldest" ? found.reverse() : found;  // the server sends the newest first
}

const AWAY = {off: "Your PC is away", stopped: "Not running on your PC", disk: "The disk isn't connected", refused: "Your PC refuses", broken: "Your PC doesn't answer", busy: "Your PC is busy"};

// what is above the list of the archive: whether the PC is there, and if not, what that means
function archiveState(data, old) {
  const on = data.available && !old;
  const strip = el("a", {class: "strip", href: "#/status"}, el("i", {class: "dot" + (on ? " green" : " grey")}),
    el("span", {}, old ? "Looking for your PC" : on ? "Your PC is on" : AWAY[data.why] || AWAY.broken),
    el("span", {class: "muted"}, on && data.free ? bytes(data.free) + " free there" : data.at && !old ? "Seen " + ago(data.at, data.now) : ""));
  const bar = old || on || !data.drives.length ? null : el("div", {class: "bar calm"}, el("span", {}, el("b", {}, data.says), " This is what was in the archive ",
    ago(data.at, data.now).replace("just now", "a moment ago") + ". ", data.drives.some((d) => d.cloud) ? "Drives that are also in the cloud play there." : ""),
  el("button", {onclick: (event) => { event.currentTarget.classList.add("busy"); wake(); }}, "Look again"));
  return [strip, bar];
}

function emptyArchive(data, old) {
  if (data.available) return [el("img", {class: "wide", src: "/assets/driving.webp", alt: "", width: 1024, height: 774}), el("h2", {}, "Nothing in the archive yet"),
    el("p", {class: "soft"}, "Drives come here when your PC copies them to its archive.")];
  if (old) return [el("i", {class: "spinner"}), el("p", {class: "soft"}, "Looking for your PC")];
  return [asleep(), el("h2", {}, data.set ? AWAY[data.why] || AWAY.broken : "No archive yet"),
    el("p", {class: "soft"}, data.set ? data.says + " The archive shows up here by itself when it is back." : "Your PC can keep every drive in full, and show them here while it is on."),
    el("div", {class: "actions"}, data.set ? el("button", {class: "main", onclick: (event) => { event.currentTarget.classList.add("busy"); wake(); }}, "Look again") : null,
      el("a", {class: "button", href: "#/"}, "Drives in the cloud"))];
}

const archive = (alive) => home(alive, ARCHIVE);

async function home(alive, from = CLOUD) {
  const strip = el("div", {}), results = el("div", {class: "results"}), title = el("div", {}), state = el("div", {}), wish = from.looks, ONLY = from.only;
  const search = el("input", {type: "search", placeholder: "Search", "aria-label": "Search drives", value: wish.text, enterkeyhint: "search",
    autocomplete: "off", oninput: () => { wish.text = search.value; again(); }});
  const order = el("select", {"aria-label": "Order", onchange: () => { wish.order = order.value; again(); }},
    Object.entries(ORDER).map(([key, [name]]) => el("option", {value: key, selected: key === wish.order ? "" : null}, name)));
  const only = el("div", {class: "chips", role: "group", "aria-label": "Show"});
  const view = el("div", {class: "view", role: "group", "aria-label": "Show as"}, [["cards", "grid", "Cards"], ["list", "list", "List"]].map(([key, picture, name]) =>
    el("button", {class: "tool", "data-view": key, "aria-label": name, title: name, onclick: () => {
      looks.view = key;
      try { localStorage.setItem("whiskers-view", key); } catch (error) { /* then only while it is open */ }
      again();
    }}, icon(picture))));
  const tools = el("div", {class: "tools"}, el("label", {class: "search"}, icon("search"), search, el("kbd", {"aria-hidden": "true"}, "/")), only, order, view);
  const opens = new Set();
  let data = null, drawn = "";

  function choose(key) {
    wish.only = key;
    again();
    only.querySelector("[aria-pressed=true]").focus({preventScroll: true});
  }

  function again() {
    const left = only.scrollLeft, focused = results.contains(document.activeElement) ? document.activeElement.getAttribute("href") : null;
    for (const button of view.children) button.setAttribute("aria-pressed", String(button.dataset.view === looks.view));
    fill(only, Object.entries(ONLY).map(([key, [name]]) => el("button", {class: "chip", "aria-pressed": String(key === wish.only), onclick: () => choose(key)}, name)));
    only.scrollLeft = left;
    const found = chosen(data.drives, from), groups = new Map();
    for (const d of found) {
      const name = ORDER[wish.order][1] ? "" : d.time ? local(d.time, {month: "long", year: "numeric"}) : "Unknown date";
      groups.set(name, [...(groups.get(name) || []), d]);
    }
    const grid = (drives) => el("div", {class: "drives" + (looks.view === "list" ? " list" : "") + (from === ARCHIVE && !data.available ? " away" : "")}, drives.map((d) => card(d, from)));
    const brief = (d) => d.seconds < 200 && d.meters === 0 && !d.keep && !d.marks && !d.title;  // it only stood there with the car on
    fill(results, found.length ? [...groups].map(([name, drives]) => {
      const some = found.length > 3 && !wish.text && wish.only === "all" && !ORDER[wish.order][1] ? drives.filter(brief) : [], rest = drives.filter((d) => !some.includes(d));
      const folded = some.length ? el("details", {class: "parked", open: opens.has(name) || some.some((d) => d.drive === from.opened) ? "" : null,
        ontoggle: (event) => { opens[event.target.open ? "add" : "delete"](name); }},
      el("summary", {}, count(some.length, "short recording") + " without driving"), grid(some)) : null;
      return el("section", {}, groups.size > 1 ? el("h2", {class: "day"}, name) : null, rest.length ? grid(rest) : null, folded);
    }) :
      el("div", {class: "nothing small"}, el("h2", {}, "No drive matches"),
        el("button", {onclick: () => { wish.text = search.value = ""; choose("all"); }}, "Show all drives")));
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

  show(heading(from.title), el("div", {class: "waiting", role: "status", "aria-label": "Loading"}, [1, 2, 3].map(() => el("i", {}))));
  await listed(alive, (fresh, old) => {
    data = fresh;
    const {drives} = data, device = data.device || {}, meters = drives.reduce((sum, d) => sum + (d.meters || 0), 0), size = drives.reduce((sum, d) => sum + d.size, 0);
    fill(title, heading(from.title, drives.length ? [count(drives.length, "drive"), meters ? distance(meters) + " in all" : null, from === ARCHIVE ? bytes(size) : null].filter(Boolean).join(", ") : null));
    if (from === ARCHIVE) {
      const [line_, bar] = archiveState(data, old);
      fill(strip, data.set || old ? line_ : null);
      fill(state, bar);
    } else fill(strip, el("a", {class: "strip", href: "#/status"}, el("i", {class: "dot" + (device.seen && data.now - device.seen < 86400 ? " green" : " grey")}),
      el("span", {}, device.seen ? "3X seen " + ago(device.seen, data.now) : "The 3X hasn't called yet"),
      el("span", {class: "muted"}, device.waiting ? count(device.waiting, "file") + " waiting" : device.seen ? "All sent" : "")));
    const now = JSON.stringify([drives, line, data.arriving, data.available, drives.length ? 0 : old]);
    if (now === drawn) return;
    drawn = now;
    if (drives.length) {
      const first = !tools.isConnected;
      if (first) show(el("div", {class: "overview"}, title, strip), state, tools, results);
      again();
      if (first && from.opened) results.querySelector('[href="' + from.drive + from.opened + '"]')?.focus({preventScroll: true});
      if (first) from.opened = null;
    } else if (from === ARCHIVE) {
      show(el("div", {class: "overview"}, title, strip), el("div", {class: "nothing"}, emptyArchive(data, old)));
    } else {
      show(el("div", {class: "overview"}, title, strip), el("div", {class: "nothing"}, el("img", {class: "wide", src: "/assets/driving.webp", alt: "", width: 1024, height: 774}), el("h2", {}, "No drives yet"),
        el("p", {class: "soft"}, "The 3X sends each drive once the car is parked. There is nothing to do here."),
        data.trash ? el("a", {class: "button", href: "#/status"}, "Recently deleted") : null,
        el("p", {class: "muted"}, "If one is missing, look on the 3X: Settings, Whiskers, Drives, Your Own Cloud.")));
    }
  }, from);
}

// *** one drive ***

// the drive's own track, if the record or report has one: a line on a plain card, no map service involved
function track(points, box) {
  const good = (Array.isArray(points) ? points : []).filter((p) => Array.isArray(p) && isFinite(p[0]) && isFinite(p[1]));
  if (good.length < 2) return null;
  const k = Math.cos(good[0][0] * Math.PI / 180);
  const xy = good.map(([lat, lon]) => [lon * k, -lat]);
  const xs = xy.map((p) => p[0]), ys = xy.map((p) => p[1]);
  const minX = Math.min(...xs), minY = Math.min(...ys), span = Math.max(Math.max(...xs) - minX, Math.max(...ys) - minY) || 1e-5;
  if (span < 5e-4) return null;  // some fifty meters: it stood, and only the GPS moved
  const at = xy.map(([x, y]) => [(x - minX) / span * 1000, (y - minY) / span * 1000]);
  const width = (Math.max(...xs) - minX) / span * 1000, height = (Math.max(...ys) - minY) / span * 1000;
  const first = at[0], last = at[at.length - 1];
  const car = el("circle", {class: "car", r: 26, cx: first[0], cy: first[1]});
  box?.addEventListener("moved", (event) => {
    if (!event.detail) return;
    const [, lat, lon] = event.detail;
    car.setAttribute("cx", (lon * k - minX) / span * 1000);
    car.setAttribute("cy", (-lat - minY) / span * 1000);
  });
  const end = (p, color) => el("circle", {cx: p[0], cy: p[1], r: 22, fill: color});
  return [el("svg", {class: "track", viewBox: [-60, -60, width + 120, height + 120].join(" "), preserveAspectRatio: "xMidYMid meet", role: "img",
    "aria-label": "The way that was driven"},
  el("defs", {}, el("linearGradient", {id: "way", gradientUnits: "userSpaceOnUse", x1: first[0], y1: first[1], x2: last[0], y2: last[1]},
    el("stop", {offset: 0, "stop-color": "#22d3ee"}), el("stop", {offset: 1, "stop-color": "#ec3cc4"}))),
  el("polyline", {points: at.map((p) => p.join(",")).join(" "), fill: "none", stroke: "url(#way)", "stroke-width": 4, "vector-effect": "non-scaling-stroke",
    "stroke-linejoin": "round", "stroke-linecap": "round"}), end(first, "#22d3ee"), end(last, "#ec3cc4"), car),
  el("p", {class: "ends"}, el("span", {}, el("i", {class: "dot"}), "Start"), el("span", {}, el("i", {class: "dot magenta"}), "End"))];
}

function files(d) {
  const minutes = new Map(), whole = [];
  const link = (href, name, more, sha) => el("a", {class: "file", href: d.base + href, download: "", title: sha ? "SHA-256 " + sha : null}, icon("down"), el("span", {}, name, el("small", {}, more)));
  for (const [rel, size] of Object.entries(d.files)) {
    const [first, second] = rel.split("/"), name = second || first, sha = (d.hashes || {})[rel];
    const one = link("/files/" + d.drive + "/" + rel, FILES[name.split(".")[0]] || name, name + ", " + bytes(size) + (sha ? ", checked" : ""), sha);
    if (second === undefined) whole.push(one);
    else minutes.set(Number(first), [...(minutes.get(Number(first)) || []), one]);
  }
  for (const [m, links] of minutes) if (d.durations[m] > 0) links.unshift(link("/save/" + d.drive + ".mp4?download=1&from=" + m * 60 + "&to=" + (m * 60 + 60), "Video for a phone", "MP4"));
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

// what there is of each camera, in minutes
function available(d) {
  const all = Object.keys(d.durations).length, part = (n) => n >= all ? "All" : n ? n + " of " + all + " min" : null;
  const rows = Object.entries(d.views || {}).map(([view, n]) => [VIEWS[view], [["Original", n.original], ["HD copy", n.hd], [view === "road" ? "Small, with sound" : "Small", n.sd]]
    .map(([name, minutes]) => part(minutes) && name + ": " + part(minutes).toLowerCase()).filter(Boolean).join(", ") || (d.base ? "Not in the archive" : d.stripped ? "Not here anymore" : "Not sent")]);
  return all ? el("details", {class: "panel fold"}, el("summary", {}, "Cameras"), facts(rows),
    d.base ? el("p", {class: "muted"}, "The archive has what the 3X recorded, in full, and the HD copies that WhiskersCloud made of it." + (d.pruned ? " The oldest originals made room for newer ones." : "")) :
      d.originals ? el("p", {class: "muted"}, "HD copies are made after a drive arrives, the newest first. Originals make room when it is needed, those of kept drives only once they are on your PC.") : null) : null;
}

function about_(d) {
  return new Promise((done) => {
    const title = el("input", {id: "title", maxlength: 80, value: d.title || "", autocomplete: "off"}), note = el("textarea", {id: "note", maxlength: 500, rows: 4}, d.note || "");
    const box = el("dialog", {"aria-labelledby": "about", onclick: (event) => { if (event.target === box) box.close(""); }, onclose: () => {
      box.remove();
      done(box.returnValue === "yes" ? {title: title.value.trim(), note: note.value.trim()} : null);
    }}, el("form", {class: "inside form", onsubmit: (event) => { event.preventDefault(); box.close("yes"); }}, el("h2", {id: "about"}, "Name and note"), el("label", {for: "title"}, "Name"), title,
      el("label", {for: "note"}, "Note"), note, el("div", {class: "actions"}, el("button", {type: "button", onclick: () => box.close("")}, "Cancel"), el("button", {class: "main", type: "submit"}, "Save"))));
    document.body.append(box);
    box.showModal();
  });
}

async function drive(alive, name, from) {
  const path = from.base + "/api/drives/" + name;
  const old = memory.get(path) || await remembered(path);
  const asking = get(path);
  asking.catch(() => {});
  let d = null, gone = null;  // gone: the archive's PC is, and this is what was known of the drive
  try {
    d = await (old ? Promise.race([asking, wait(from === ARCHIVE ? 5000 : 2500).then(() => null)]) : asking);
  } catch (error) {
    if (error.pc && !old && alive()) return away(error, name, alive);
    if (!old || !(error instanceof Offline || error.pc)) throw error;
    gone = error.pc ? error : null;
  }
  if (!alive()) return;
  if (!d) {
    d = old.answer;
    copyFrom = old.at;
    memory.set(path, old);
  }
  notice();
  d.base = from.base;

  const inArchive = from === ARCHIVE;
  const record = d.record = d.record || {}, mode = record.mode || {}, about = record.state || {}, driven = record.summary || {};
  const p = player(d);
  here.leave = p.stop;
  const keep = el("button", {class: "keep", onclick: async () => {
    d.keep = !(waiting(name)?.keep ?? d.keep);
    await change({drive: name, keep: d.keep});
    if (waiting(name) && !connected) toast("Saved when there is a connection.");
  }});
  const remove = el("button", {class: "danger", onclick: async () => {
    if (!await question({title: "Delete this drive?", text: "It can be brought back for a week, under Status. The 3X keeps its own copy, and won't send it again." + (d.saved ? " The copy on your PC stays." : ""), action: "Delete", danger: true})) return;
    change({drive: name, remove: true});
    location.hash = "#/";
  }}, icon("trash"), "Delete");
  const undo = el("div", {}), title = el("h1", {}), edit = el("button", {class: "tool", "aria-label": "Name and note", title: "Name and note", onclick: async () => {
    const said = await about_(d);
    if (!said) return;
    try {
      await post(path + "/about", said);
      Object.assign(d, said);
      for (const {list} of [CLOUD, ARCHIVE]) {
        const listed_ = memory.get(list)?.answer.drives.find((other) => other.drive === name);
        if (listed_) Object.assign(listed_, said);
      }
      naming();
    } catch (error) { toast(error instanceof Offline ? "No connection, so the name isn't saved." : error.message); }
  }}, icon("edit"));
  const moment = el("p", {class: "soft"}), note = el("p", {class: "note"});
  const naming = () => {
    title.textContent = d.title || (d.time ? day(d.time) : "Added " + day(d.added));
    moment.textContent = d.title ? named(d) : hour(d.time || d.added);
    note.textContent = d.note || "";
    note.hidden = !d.note;
  };
  naming();
  const elsewhere = inArchive && d.cloud ? el("a", {class: "button", href: CLOUD.drive + name}, icon("next"), "In the cloud") : null;
  if (inArchive) {
    fill(undo, gone ? el("div", {class: "bar calm"}, el("span", {}, el("b", {}, gone.message), " Its videos play when it is back."), el("button", {onclick: route}, "Look again")) : null);
  } else here.redraw = () => {
    const job = waiting(name), on = job && !job.remove ? job.keep : d.keep;
    fill(keep, icon("star"), on ? "Kept" : "Keep");
    keep.setAttribute("aria-pressed", String(Boolean(on)));
    remove.disabled = Boolean(job && job.remove);
    fill(undo, job && job.remove ? el("div", {class: "bar red"}, el("span", {}, "Deleted when there is a connection."),
      el("button", {onclick: () => setLine(line.filter((j) => j !== job))}, "Undo")) : null);
  };
  here.redraw?.();

  // the drives next to this one, in the order of the list that it was opened from
  from.opened = name;
  const beside = el("div", {class: "beside"}), sides = {};
  const neighbors = (list) => {
    const all = chosen(list.drives, from), at = all.findIndex((other) => other.drive === name);
    if (at < 0) return;
    Object.assign(sides, {N: all[at + 1], P: all[at - 1]});
    fill(beside, [["P", "back", "Previous drive"], ["N", "next", "Next drive"]].map(([key, picture, text]) => sides[key] ?
      el("a", {class: "button", href: from.drive + sides[key].drive, "aria-label": text + ", " + dated(sides[key].time), title: text + ", " + dated(sides[key].time) + " (Shift+" + key + ")"},
        icon(picture)) : el("button", {disabled: "", "aria-label": text}, icon(picture))));
  };
  (async () => {
    const list = memory.get(from.list)?.answer || (await remembered(from.list))?.answer || await get(from.list);
    if (alive()) neighbors(list);
  })().catch(() => {});  // then without them
  here.keys = (key) => {
    if (sides[key]) location.hash = from.drive + sides[key].drive;
    else if (key === "s" && !inArchive) keep.click();
    else return p.keys(key);
    return true;
  };

  const by = share(driven), map = el("div", {}), drawMap = (points) => { const drawn = track(points, p.box); if (drawn) fill(map, panel("Track", drawn)); };
  drawMap(record.track || (d.reportData || {}).track);
  p.box.addEventListener("story", (event) => { if (event.detail.places.length > 1) drawMap(event.detail.places.map((q) => q.slice(1))); });
  const tile = (value, label, more) => el("div", {class: "tile"}, el("b", {}, value), el("span", {}, label), more);
  show(
    undo,
    el("div", {class: "crumbs"}, el("a", {class: "back", href: from.page}, icon("back"), from.all), beside, el("div", {class: "heading"}, el("div", {}, title, moment), edit)),
    el("div", {class: "columns"},
      el("div", {}, p.box, el("div", {class: "actions"}, inArchive ? [p.save, elsewhere] : [keep, p.save, remove]), note,
        el("div", {class: "tiles"}, driven.meters > 0 ? tile(distance(driven.meters), "driven") : null, tile(long(d.seconds), "long"),
          by === null ? null : tile(by + "%", "by WhiskersPilot", meter(by / 100, by + "%")), Number.isFinite(driven.stops) ? tile(driven.stops, driven.stops === 1 ? "stop" : "stops") : null),
        map),
      el("div", {},
        panel(p.marks.length ? count(p.marks.length, "mark") : "No marks", p.marks.length ? el("div", {class: "rows marks"}, p.marks) :
          el("p", {class: "soft"}, "Bookmarks, warnings and hard braking would be listed here.")),
        panel("About", facts([["Gas and brake", mode.openpilotLongitudinal === undefined ? null : mode.openpilotLongitudinal ? "WhiskersPilot" : "The car's own cruise control"],
          ["Car", carName(about.car)], ["Version", [about.forkVersion, (about.commit || "").slice(0, 9)].filter(Boolean).join(", ")],
          ["Driver", d.driver ? person(d.driver) : null], [inArchive ? "Size in the archive" : "Size here", bytes(d.size)],
          ...inArchive ? [["Copied and checked", d.copying ? "Still being copied" : d.checked >= d.all ? "All " + count(d.all, "file") : d.checked + " of " + count(d.all, "file")],
            ["Still to come", d.lacks ? count(d.lacks, "file") : null], ["In the cloud", d.cloud ? "Yes" : "Not anymore"]] :
            [["On your PC", d.saved ? "Yes, checked" : d.keep ? d.saving ? "Being saved" : "Not yet" : null], ["Archive", d.archived ? el("a", {href: ARCHIVE.drive + name}, "Also on your PC") : null]],
          ["Drive", el("code", {}, d.drive)]])),
        available(d), settings(mode))),
    d.files["report.html"] ? panel("Drive report", el("iframe", {src: d.base + "/report/" + name, sandbox: "", title: "Drive report", loading: "lazy"})) :
      d.files["report.json"] ? panel("Drive report", facts(reportRows(d.reportData).slice(0, 80))) : null,
    panel("Files", files(d)));
}

// *** status ***

const installed = () => navigator.standalone === true || matchMedia("(display-mode: standalone)").matches;

function happened(e) {
  const which = e.time ? "the drive of " + dated(e.time) : e.drive ? "a drive" : "";
  const what = {originals: "full-size videos", uncopied: "full-size videos", hd: "HD copies", logs: "full logs"}[e.what];
  return ({arrived: "Received " + which, kept: "You keep " + which, unkept: "No longer kept: " + which, deleted: "Deleted " + which, restored: "Brought back " + which,
    pruned: "Made room: " + which + " is gone", emptied: "A deleted drive is gone for good", saved: "Saved on your PC: " + which, damaged: "A damaged file in " + which + " is asked for again",
    cleaned: "Made room: " + bytes(e.bytes || 0) + " of " + what + " from " + which})[e.kind] || e.kind;
}

async function statusPage(alive) {
  show(heading("Status"), el("div", {class: "waiting", role: "status", "aria-label": "Loading"}, [1, 2].map(() => el("i", {}))));
  const store = el("div", {}), pc_ = async () => {
    for (const path of session.archive ? [ARCHIVE.list + "?known=1", ARCHIVE.list] : []) {
      const said = await get(path), old = path !== ARCHIVE.list;
      if (!alive()) return;
      fill(store, panel("Archive on your PC", el("p", {class: "large"}, el("i", {class: "dot" + (said.available ? " green" : " grey")}), said.available ? "On" : old ? "Looking for it" : AWAY[said.why] || AWAY.broken),
        said.available || old ? null : el("p", {class: "soft"}, said.says),
        facts([["Drives", String(said.drives.length)], ["Size", bytes(said.drives.reduce((sum, d) => sum + d.size, 0))], ["Free there", said.free ? bytes(said.free) + " of " + bytes(said.total) : null],
          ["Still to be copied", said.available ? count(said.drives.reduce((sum, d) => sum + d.lacks, 0), "file") : null], ["Being looked through", said.available && said.preparing ? count(said.preparing, "video") : null],
          ["Seen", said.available ? null : said.at ? ago(said.at, said.now) : "never"]]),
        el("p", {class: "muted"}, "Every drive in full, on a disk of its own. It can be watched here while the PC is on.")));
    }
  };
  const room = el("div", {}), doings = panel("Activity", el("p", {class: "muted"}, "Loading")), bin = el("div", {}), health = el("div", {});
  const more = async () => {
    const [storage, {events}, {drives}, well] = await Promise.all(["/api/storage", "/api/events", "/api/trash", "/api/health"].map(get));
    if (!alive()) return;
    fill(room, facts([["Small videos", storage.small], ["Originals", storage.originals], ["HD copies", storage.copies], ["Logs", storage.logs], ["Recently deleted", storage.trash], ["Of it kept", storage.kept]]
      .filter(([, n]) => n).map(([name, n]) => [name, bytes(n)])));
    fill(doings, el("h2", {}, "Activity"), events.length ? el("ul", {class: "events"}, events.slice(0, 40).map((e) => el("li", {}, el("span", {}, happened(e)), el("small", {class: "muted"}, dated(e.at))))) :
      el("p", {class: "muted"}, "Nothing yet."));
    fill(health, well.problems.map((text) => el("div", {class: "bar"}, el("span", {}, text))));
    fill(bin, drives.length ? panel("Recently deleted", el("p", {class: "muted"}, "They go for good after a week, or when their room is needed."), el("div", {class: "rows"}, drives.map((d) => el("div", {class: "row"},
      el("span", {class: "grow"}, d.title || named(d), el("small", {}, long(d.seconds) + ", " + bytes(d.size) + ", deleted " + ago(d.deleted, well.now))),
      el("button", {onclick: async (event) => {
        event.currentTarget.disabled = true;
        try {
          await post("/api/drives/" + d.drive + "/restore");
          toast("It is back in your drives.");
        } catch (error) { toast(error.message); }
        wake();
      }}, icon("undo"), "Restore"))))) : null);
  };
  await listed(alive, (data) => {
    const pc = data.pc || {}, encoder = data.encoder || {}, kept = data.drives.filter(CLOUD.only.kept[1]);
    const device = data.device || {}, backups = data.settings || [], open = page.querySelector("details.earlier[open]");
    const refresh = el("button", {class: "tool", "aria-label": "Refresh", title: "Refresh", onclick: () => { refresh.classList.add("busy"); wake().finally(() => refresh.classList.remove("busy")); }},
      icon("refresh"));
    more().catch(() => {});
    pc_().catch(() => {});
    show(heading("Status", null, refresh), health, bin, el("div", {class: "cards"},
      panel("Your 3X", el("p", {class: "large"}, el("i", {class: "dot" + (device.seen && data.now - device.seen < 86400 ? " green" : " grey")}),
        device.seen ? "Seen " + ago(device.seen, data.now) : "Not heard from yet"),
      facts([["To be sent", device.waiting ? count(device.waiting, "file") : device.seen ? "Nothing, all sent" : null], ["Free space", typeof device.free === "number" ? bytes(device.free) : null],
        ["Version", device.version], ["Branch", device.branch]]),
      el("p", {class: "muted"}, "It calls in while the car is parked.")),
      panel("Cloud storage", el("p", {class: "large"}, bytes(data.used) + " of " + bytes(data.quota)), meter(data.used / data.quota, "Storage used"),
        facts([["Drives", String(data.drives.length)], ["Kept", String(kept.length)], ["Free on the server", bytes(data.free)]]),
        room, el("p", {class: "muted"}, "When it is full, the oldest full-size videos make room first: their HD copies stay. Whole drives go last, and never one that you keep.")),
      panel("Kept drives on your PC", el("p", {class: "large"}, el("i", {class: "dot" + (pc.problem ? " amber" : pc.seen && data.now - pc.seen < 172800 ? " green" : " grey")}),
        pc.seen ? "Seen " + ago(pc.seen, data.now) : "Not set up"),
      pc.problem ? el("p", {class: "problem"}, pc.problem) : null,
      facts([["Kept drives saved", kept.length ? kept.filter((d) => d.saved).length + " of " + kept.length : "None kept yet"], ["Folder", pc.folder], ["Size there", typeof pc.used === "number" ? bytes(pc.used) : null],
        ["Free there", typeof pc.free === "number" ? bytes(pc.free) : null], ["Now", pc.paused || null]]),
      el("p", {class: "muted"}, "Every drive that you keep is copied to it, and stays there whatever happens here.")),
      store,
      panel("Video copies", el("p", {class: "large"}, encoder.left ? count(encoder.left, "camera minute") + " to go" : encoder.at ? "All made" : "Not running"),
        facts([["Now", encoder.at ? data.now - encoder.at > 3600 ? "Stopped" : encoder.state && encoder.state[0].toUpperCase() + encoder.state.slice(1) : null],
          ["At this pace", encoder.left && encoder.average ? "about " + long(encoder.left * encoder.average / 2) : null]]),
        el("p", {class: "muted"}, "Smaller HD copies of the full-size videos, for phones and for several cameras at once. The server makes them when it has nothing else to do.")),
      doings,
      panel("Settings backups", el("p", {class: "large"}, backups.length ? dated(backups[0]) : "None yet"),
        backups.length > 1 ? el("details", {class: "fold earlier", open: open ? "" : null}, el("summary", {}, "Earlier ones", el("span", {class: "muted"}, String(backups.length - 1))),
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
  const mine = ++turn, alive = () => mine === turn, match = location.hash.match(/^#\/(drive|archive)\/([\w-]+)$/);
  const name = location.hash === "#/status" ? "status" : location.hash === "#/account" && session.public ? "account" : /^#\/archive(\/|$)/.test(location.hash) ? "archive" : "drives";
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
    await (match ? drive(alive, match[2], match[1] === "archive" ? ARCHIVE : CLOUD) : {status: statusPage, account, archive, drives: (alive_) => home(alive_)}[name](alive));
  } catch (error) {
    if (alive()) lost(error.message || "Something went wrong.", error instanceof Offline);
  }
}

window.addEventListener("scroll", () => { if (address === location.hash) places.set(address, window.scrollY); }, {passive: true});
window.addEventListener("hashchange", () => {
  if (/^#\/(drive|archive)\/./.test(location.hash)) places.delete(location.hash);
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
setInterval(() => { if (!document.hidden && (!connected || here.away || !sending && line.some((job) => !job.problem))) wake(); }, 15000);

(async () => {
  const known = await remembered("/api/session");
  const learned = learnSession().then(() => true, () => false);
  await (known ? Promise.race([learned, wait(1500)]) : learned);
  if (session.public === undefined && known) session = {...known.answer};
  const tab = () => {
    document.getElementById("account").hidden = !session.public;
    document.getElementById("archive").hidden = !session.archive;
  };
  tab();
  route();
  if (await learned) {
    tab();
    navigator.serviceWorker?.ready.then((worker) => worker.active.postMessage("signed in"));
    if (line.length) sendLine();
  }
})();
