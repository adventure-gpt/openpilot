"use strict";
// The viewer. Everything from the server is put in with textContent, never as HTML.

const page = document.getElementById("page");
const KINDS = {  // everything that researchd marks
  bookmark: ["Bookmark", ""], openpilotWarning: ["WhiskersPilot's collision warning", "amber"], factoryWarning: ["Car's collision warning", "amber"],
  factoryBraking: ["Car braked by itself", "red"], factoryAebLost: ["Car's emergency braking was lost", "red"], hardBraking: ["Hard braking", "amber"],
  takeControl: ["Asked you to take over", "amber"], strongTakeover: ["Sudden take-over", "amber"], jolt: ["Hard jolt", "amber"],
  modeChanged: ["A setting changed", ""], recordingIncomplete: ["Part of the recording is missing", ""],
};

function el(tag, attributes, ...children) {
  const node = tag === "svg" || tag === "polyline" || tag === "circle" ? document.createElementNS("http://www.w3.org/2000/svg", tag) : document.createElement(tag);
  for (const [name, value] of Object.entries(attributes || {})) {
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (value !== false && value !== null && value !== undefined) node.setAttribute(name, value);
  }
  node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

// el() takes nested lists and leaves out what isn't there, but the browser's own replaceChildren would write "null"
function show(...children) {
  page.replaceChildren(...children.flat(3).filter((c) => c !== null && c !== undefined && c !== false));
}

let session = {};  // over Tailscale there is a token instead, and no account

function signIn(again) {
  location.replace("/login" + (again ? "?again" : ""));
  return new Promise(() => {});  // the page is about to go
}

async function get(path) {
  const response = await fetch(path, {cache: "no-store"});
  if (response.status === 401 && session.public) return signIn();
  if (!response.ok) throw new Error(response.status === 404 ? "That isn't here (anymore)." : "The server said " + response.status + ".");
  return response.json();
}

async function post(path, body) {
  const response = await fetch(path, {method: "POST", headers: {"X-Whiskers": "1", "X-CSRF": session.csrf || ""}, body: JSON.stringify(body || {})});
  if (response.status === 401 && session.public) return signIn();
  const answer = await response.json().catch(() => ({}));
  if (answer.again) return signIn(true);
  if (!response.ok) throw new Error(path.startsWith("/api/account") && answer.error || "The server said " + response.status + ".");
  return answer;
}

const pad = (n) => String(n).padStart(2, "0");
const clock = (s) => (s >= 3600 ? Math.floor(s / 3600) + ":" + pad(Math.floor(s / 60) % 60) : Math.floor(s / 60)) + ":" + pad(Math.floor(s % 60));
const long = (s) => {
  const m = Math.round(s / 60);
  return s < 59.5 ? Math.round(s) + " sec" : m < 60 ? m + " min" : Math.floor(m / 60) + " h " + m % 60 + " min";
};
const bytes = (n) => n >= 1e9 ? (n / 1e9).toFixed(n % 1e9 ? 1 : 0) + " GB" : n >= 1e6 ? (n / 1e6).toFixed(n >= 1e7 ? 0 : 1) + " MB" : Math.ceil(n / 1e3) + " kB";
const dated = (t) => t ? new Date(t * 1000).toLocaleString(undefined, {weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit"}) : "Unknown date";
const words = (key) => String(key).replace(/^Whiskers/, "").replace(/([A-Z])/g, " $1").trim().toLowerCase().replace(/^./, (c) => c.toUpperCase())
  .replace(/\bgps\b/, "GPS").replace(/^Openpilot longitudinal/, "WhiskersPilot's gas and brake");
const changes = (text) => String(text).replace(/\bWhiskers\w+/g, words).replace(/\bTrue\b/g, "on").replace(/\bFalse\b/g, "off");  // as researchd writes them
const kindName = (kind) => (KINDS[kind] || [words(kind)])[0];
const kindColor = (kind) => (KINDS[kind] || ["", ""])[1];

function ago(t, now) {
  if (!t) return "never";
  const s = Math.max(0, now - t);
  return s < 90 ? "just now" : s < 5400 ? Math.round(s / 60) + " min ago" : s < 129600 ? Math.round(s / 3600) + " hours ago" : Math.round(s / 86400) + " days ago";
}

function stat(label, value, extra) {
  return el("div", {class: "stat"}, el("small", {}, label), el("b", {}, value), extra);
}

async function home() {
  const data = await get("/api/drives");
  const device = data.device || {};
  const meter = el("i", {});
  meter.style.width = Math.min(100, 100 * data.used / data.quota) + "%";
  const status = el("div", {class: "status"},
    stat("3X last heard from", ago(device.seen, data.now), device.waiting ? el("small", {}, device.waiting + " files waiting") : null),
    stat("Used here", bytes(data.used) + " of " + bytes(data.quota), el("div", {class: "meter"}, meter)),
    stat("Free on the 3X", typeof device.free === "number" ? bytes(device.free) : "not known"),
    stat("Version", device.version || "not known", device.branch ? el("small", {}, device.branch) : null),
    stat("Settings backup", data.settings.length ? dated(data.settings[0]) : "none yet",
      data.settings.length ? el("small", {}, data.settings.length + " kept") : null));
  const cards = data.drives.map((d) => el("a", {class: "drive", href: "#/drive/" + d.drive},
    d.video ? el("img", {class: "thumb", src: "/thumb/" + d.drive + ".jpg", alt: "", loading: "lazy"}) : el("span", {class: "thumb"}),
    el("div", {}, el("b", {}, dated(d.time)),
      el("span", {}, long(d.seconds) + " · " + bytes(d.size)),
      d.keep ? el("em", {class: "tag keep"}, "Kept") : null,
      d.marks ? el("em", {class: "tag"}, d.marks + (d.marks === 1 ? " mark" : " marks")) : null,
      d.report ? el("em", {class: "tag"}, "Report") : null)));
  show(status, el("h2", {}, data.drives.length ? data.drives.length + (data.drives.length === 1 ? " drive" : " drives") : "No drives yet"),
    el("div", {class: "drives"}, cards),
    data.drives.length ? null : el("p", {class: "muted"}, "The 3X sends them while parked, when Your Own Cloud is on in Settings, Whiskers, Drives."));
}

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
  const end = (p, color) => el("circle", {cx: p[0], cy: p[1], r: 16, fill: color});
  return el("svg", {class: "track", viewBox: [-60, -60, width + 120, height + 120].join(" "), preserveAspectRatio: "xMidYMid meet"},
    el("polyline", {points: at.map((p) => p.join(",")).join(" "), fill: "none", stroke: "#22d3ee", "stroke-width": 4, "vector-effect": "non-scaling-stroke",
      "stroke-linejoin": "round"}), end(at[0], "#f0f4fc"), end(at[at.length - 1], "#ec3cc4"));
}

function player(d) {
  const minutes = Object.keys(d.durations).map(Number).filter((m) => d.durations[m] > 0).sort((a, b) => a - b);
  const marks = (Array.isArray(d.record.marks) ? d.record.marks : []).map((m) => ({
    kind: m.kind, at: Number.isFinite(m.seconds) ? m.seconds : (m.segment || 0) * 60, value: m.value, detail: m.detail}));
  const total = Math.max(d.seconds, 1, ...marks.map((m) => m.at));
  const percent = (s) => Math.min(100, Math.max(0, 100 * s / total)) + "%";
  const video = minutes.length ? el("video", {controls: "", playsinline: "", muted: "", preload: "metadata"}) : null;
  const now = el("div", {class: "now"}), time = el("span", {}, "0:00");
  let current = null;

  function load(minute, offset, play) {
    if (current !== minute) {
      current = minute;
      video.src = "/video/" + d.drive + "/" + minute + ".mp4";
      video.addEventListener("loadedmetadata", () => { video.currentTime = offset; if (play) video.play().catch(() => {}); }, {once: true});
    } else {
      video.currentTime = offset;
      if (play) video.play().catch(() => {});
    }
    place(minute * 60 + offset);
  }
  function place(s) {
    now.style.left = percent(s);
    time.textContent = clock(s);
  }
  function seek(s, play) {
    place(s);
    if (!video) return;
    const minute = minutes.filter((m) => m * 60 <= s).pop() ?? minutes[0];
    load(minute, Math.min(Math.max(0, s - minute * 60), Math.max(0, d.durations[minute] - 0.1)), play);
  }
  if (video) {
    video.addEventListener("timeupdate", () => place(current * 60 + video.currentTime));
    video.addEventListener("ended", () => { const next = minutes.find((m) => m > current); if (next !== undefined) load(next, 0, true); });
    load(minutes[0], 0, false);
  }

  const line = el("div", {class: "timeline", onclick: (e) => {
    const box = line.getBoundingClientRect();
    seek(total * (e.clientX - box.left) / box.width, true);
  }}, el("div", {class: "bar"}));
  for (const m of minutes) {
    const have = el("div", {class: "have"});
    have.style.left = percent(m * 60);
    have.style.width = percent(d.durations[m]);
    line.append(have);
  }
  line.append(now);
  for (const m of marks) {
    const dot = el("button", {class: "mark " + kindColor(m.kind), title: kindName(m.kind), "aria-label": kindName(m.kind) + " at " + clock(m.at),
      onclick: (e) => { e.stopPropagation(); seek(Math.max(0, m.at - 3), true); }});
    dot.style.left = percent(m.at);
    line.append(dot);
  }
  const rows = marks.map((m) => el("button", {class: "row", onclick: () => { seek(Math.max(0, m.at - 3), true); window.scrollTo({top: 0, behavior: "smooth"}); }},
    el("span", {class: "dot " + kindColor(m.kind)}),
    el("span", {class: "grow"}, kindName(m.kind) + (m.kind === "hardBraking" && m.value ? " (" + m.value.toFixed(1) + " m/s²)" : "") + (m.detail ? ": " + (m.kind === "modeChanged" ? changes(m.detail) : m.detail) : "")),
    el("span", {class: "right"}, clock(m.at))));
  return {video: video || el("div", {class: "novideo"}, "No video of this drive here"), timeline: line,
    times: el("div", {class: "times"}, time, el("span", {}, clock(total))), marks: rows};
}

function files(d) {
  const minutes = new Map(), whole = [];
  for (const [rel, size] of Object.entries(d.files)) {
    const [first, second] = rel.split("/");
    const link = el("a", {href: "/files/" + d.drive + "/" + rel, download: ""}, (second || first) + " (" + bytes(size) + ")");
    if (second === undefined) whole.push(link);
    else minutes.set(Number(first), [...(minutes.get(Number(first)) || []), link]);
  }
  return el("div", {class: "list"},
    whole.length ? el("div", {class: "row files"}, el("span", {class: "grow"}, whole)) : null,
    [...minutes.keys()].sort((a, b) => a - b).map((m) => el("div", {class: "row files"}, el("span", {class: "right"}, "Minute " + (m + 1)),
      el("span", {class: "grow"}, minutes.get(m)))));
}

function shareDriven(summary) {
  const {seconds, meters, engagedMeters} = summary || {};
  if (!(meters > 0)) return null;
  const miles = /^en-(US|GB)$/i.test(navigator.language), distance = meters / (miles ? 1609.344 : 1000);
  return distance.toFixed(1) + (miles ? " mi" : " km") + " in " + long(seconds) + ", " + Math.round(100 * (engagedMeters || 0) / meters) + "% by WhiskersPilot";
}

// every setting that the drive was made with, folded away
function settings(mode) {
  let features = {};
  try { features = JSON.parse(mode.features || "{}"); } catch (error) { /* an older or damaged record */ }
  const value = (v) => v === true ? "on" : v === false ? "off" : v === "" || v === null ? "none" : String(v);
  const all = Object.entries({...mode, ...features}).filter(([key]) => key !== "features" && !key.endsWith("DEPRECATED"));
  if (!all.length) return null;
  return el("details", {class: "list"}, el("summary", {}, "Settings on this drive (" + all.length + ")"),
    all.map(([key, v]) => el("div", {class: "row"}, el("span", {class: "grow"}, words(key)), el("span", {class: "right"}, value(v)))));
}

async function drive(name) {
  const d = await get("/api/drives/" + name);
  const p = player(d);
  const keep = el("button", {class: d.keep ? "on" : "", onclick: async () => {
    await post("/api/drives/" + name + "/keep", {keep: !d.keep});
    route();
  }}, d.keep ? "Kept" : "Keep");
  const remove = el("button", {class: "danger", onclick: async () => {
    if (!window.confirm("Delete this drive from the cloud? The 3X keeps its own copy, and won't send it again.")) return;
    await post("/api/drives/" + name + "/delete");
    location.hash = "#/";
  }}, "Delete");
  const record = d.record, mode = record.mode || {}, about = record.state || {};
  const facts = [["Driven", shareDriven(record.summary)],
    ["Gas and brake", mode.openpilotLongitudinal === undefined ? null : mode.openpilotLongitudinal ? "WhiskersPilot" : "The car's own cruise control"],
    ["Car", about.car], ["Version", [about.forkVersion, (about.commit || "").slice(0, 9)].filter(Boolean).join(", ")],
    ["Size here", bytes(d.size)], ["Drive", d.drive]].filter((f) => f[1]);
  const map = track(record.track || (d.reportData || {}).track);
  show(
    el("p", {}, el("a", {href: "#/"}, "‹ All drives")),
    el("h1", {}, dated(d.time)), el("p", {class: "soft"}, long(d.seconds) + (d.keep ? " · kept" : "")),
    el("div", {class: "columns"},
      el("div", {}, p.video, p.timeline, p.times, el("div", {class: "actions"}, keep, remove)),
      el("div", {},
        el("h2", {}, p.marks.length ? "Marks" : "No marks"), p.marks.length ? el("div", {class: "list"}, p.marks) : null,
        map ? [el("h2", {}, "Track"), map] : null,
        el("h2", {}, "About"), el("div", {class: "list"}, facts.map(([k, v]) => el("div", {class: "row"}, el("span", {class: "right"}, k), el("span", {class: "grow"}, String(v))))), settings(mode))),
    d.files["report.html"] ? [el("h2", {}, "Drive report"), el("iframe", {src: "/report/" + name, sandbox: "", title: "Drive report"})] :
      d.files["report.json"] ? [el("h2", {}, "Drive report"), el("pre", {}, JSON.stringify(d.reportData, null, 1))] : null,
    el("h2", {}, "Files"), files(d));
}

// *** the account ***

const raw = (text) => Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
const b64 = (buffer) => btoa(String.fromCharCode(...new Uint8Array(buffer))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

async function addPasskey() {
  const options = await post("/api/account/passkeys/options");
  options.challenge = raw(options.challenge);
  options.user.id = raw(options.user.id);
  options.excludeCredentials = options.excludeCredentials.map((c) => ({...c, id: raw(c.id)}));
  const made = await navigator.credentials.create({publicKey: options});
  const device = /iPhone|iPad|Android|Windows|Mac|Linux/.exec(navigator.userAgent);
  await post("/api/account/passkeys/add", {title: (device ? device[0] : "Passkey") + ", " + new Date().toLocaleDateString(),
    clientDataJSON: b64(made.response.clientDataJSON), attestationObject: b64(made.response.attestationObject)});
}

async function account() {
  const {passkeys} = await get("/api/account");
  const problem = el("p", {class: "warn", role: "alert"});
  const act = (work) => async (event) => {
    event.preventDefault();
    problem.textContent = "";
    try {
      await work(event);
    } catch (error) {
      problem.textContent = error.name === "InvalidStateError" ? "This device has a passkey already." :
        error.name === "NotAllowedError" ? "Canceled, or it took too long." : error.message;
      problem.scrollIntoView({block: "center"});  // the button can be far below it
    }
  };
  const can = session.passkeys && window.PublicKeyCredential;
  const current = el("input", {type: "password", autocomplete: "current-password", required: "", id: "current"});
  const fresh = el("input", {type: "password", autocomplete: "new-password", required: "", minlength: 12, maxlength: 256, id: "fresh"});
  show(el("p", {}, el("a", {href: "#/"}, "‹ All drives")), el("h1", {}, "Account"), el("p", {class: "soft"}, session.name), problem,
    el("h2", {}, "Passkeys"),
    el("p", {class: "soft"}, "Sign in with your face, fingerprint or PIN instead of the password. Add one on each device you use."),
    passkeys.length ? el("div", {class: "list"}, passkeys.map((p) => el("div", {class: "row key"},
      el("span", {class: "grow"}, p.title, el("small", {class: "muted block"}, p.used ? "Last used " + dated(p.used) : "Not used yet")),
      el("span", {class: "both"}, el("button", {onclick: act(async () => {
        const title = window.prompt("Name of this passkey", p.title);
        if (title && title.trim()) { await post("/api/account/passkeys/rename", {id: p.id, title: title.trim()}); await account(); }
      })}, "Rename"),
      el("button", {class: "danger", onclick: act(async () => {
        if (!window.confirm("Remove " + p.title + "? Where it was used to sign in is signed out.")) return;
        await post("/api/account/passkeys/remove", {id: p.id});
        await account();
      })}, "Remove"))))) : null,
    el("div", {class: "actions"}, can ? el("button", {class: "on", onclick: act(async () => { await addPasskey(); await account(); })}, "Add a passkey") :
      el("span", {class: "muted"}, "This browser or the server can't use passkeys.")),
    el("h2", {}, "Password"),
    el("form", {class: "form", onsubmit: act(async () => {
      await post("/api/account/password", {current: current.value, new: fresh.value});
      session = await get("/api/session");
      await account();
      page.prepend(el("p", {class: "good", role: "status"}, "The password is changed. Every other device is signed out."));
      window.scrollTo(0, 0);
    })}, el("input", {type: "text", autocomplete: "username", value: session.name, hidden: ""}),
      el("label", {for: "current"}, "Current password"), current, el("label", {for: "fresh"}, "New password, at least 12 characters"), fresh,
      el("button", {type: "submit"}, "Change password")),
    el("h2", {}, "Sign out"),
    el("div", {class: "actions"},
      el("button", {onclick: act(async () => { await post("/api/logout"); await signIn(); })}, "Sign out"),
      el("button", {onclick: act(async () => { await post("/api/account/logout-all"); await signIn(); })}, "Sign out everywhere")));
}

async function route() {
  const match = location.hash.match(/^#\/drive\/([\w-]+)$/);
  try {
    await (match ? drive(match[1]) : location.hash === "#/account" && session.public ? account() : home());
  } catch (error) {
    show(el("p", {class: "warn"}, error.message || "The server can't be reached."), el("p", {}, el("a", {href: "#/", onclick: route}, "Try again")));
  }
}

window.addEventListener("hashchange", () => { window.scrollTo(0, 0); route(); });
(async () => {
  session = await get("/api/session").catch(() => ({}));
  document.getElementById("account").hidden = !session.public;
  route();
})();
