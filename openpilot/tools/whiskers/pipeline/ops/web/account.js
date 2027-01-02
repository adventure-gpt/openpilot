"use strict";
// Passkeys and signing out. What asks the server is shared with the sign-in page: common.js

const at = (id) => document.getElementById(id);
let csrf = "", options = null, optionsAt = 0;

async function talk(path, body) {
  const {status, ok, answer} = await ask(path, body ? {method: "POST", headers: {"X-Whiskers": "1", "X-CSRF": csrf}, body: JSON.stringify(body)} : {});
  if (answer.again) return location.replace("/login?again");
  if (status === 401) return location.replace("/login");
  if (!ok) throw new Error(answer.error || "That didn't work.");
  return answer;
}

// asked for ahead of the tap: an iPhone only shows its passkey sheet right after one
async function prepare() {
  const {status, ok, answer} = await ask("/api/account/passkeys/options", {method: "POST", headers: {"X-Whiskers": "1", "X-CSRF": csrf}, body: "{}"});
  options = ok ? answer : null;
  optionsAt = Date.now();
  return status;
}

async function act(button, work) {
  at("problem").textContent = "";
  button.disabled = true;
  try {
    await work();
  } catch (error) {
    at("problem").textContent = error.name === "InvalidStateError" ? "This device has a passkey already." : error.name === "NotAllowedError" ? "Canceled, or it took too long." : error.message;
  }
  button.disabled = false;
}

const make = (tag, props, ...children) => { const node = Object.assign(document.createElement(tag), props); node.append(...children); return node; };
const date = (t) => new Date(t * 1000).toLocaleDateString([], {month: "short", day: "numeric", year: "numeric"});
const since = (t) => Date.now() / 1000 - t < 60 ? "just now" : `${span(Date.now() / 1000 - t)} ago`;
let names = new Set();

function list(passkeys) {
  names = new Set(passkeys.map((p) => p.title));
  at("keys").replaceChildren(...passkeys.map((p) => {
    const row = make("li", {}), press = (text, work) => make("button", {type: "button", textContent: text, onclick: work});
    const change = (button, what, more = {}) => act(button, async () => { const got = await talk(`/api/account/passkeys/${what}`, {id: p.id, ...more}); if (got) list(got.passkeys); });
    const show = (...parts) => row.replaceChildren(...parts);
    const plainly = () => show(make("div", {className: "grow"}, make("strong", {textContent: p.title}), make("span", {className: "meta", textContent: `Added ${date(p.added)}. ${p.used ? `Last used ${since(p.used)}` : "Not used yet"}.`})),
      press("Rename", () => {
        const field = make("input", {value: p.title, maxLength: 60, className: "grow"}), save = press("Save", () => { if (field.value.trim()) change(save, "rename", {title: field.value.trim()}); });
        field.setAttribute("aria-label", "Name of this passkey");
        field.onkeydown = (e) => { if (e.key === "Enter") save.click(); if (e.key === "Escape") plainly(); };
        show(field, save, press("Cancel", plainly));
        field.select();
      }),
      press("Remove", () => {
        const sure = press("Remove", () => change(sure, "remove"));
        show(make("p", {className: "grow", textContent: `Remove "${p.title}"? Whoever signed in with it is signed out.`}), sure, press("Keep", plainly));
      }));
    plainly();
    return row;
  }));
}

at("add").addEventListener("click", () => act(at("add"), async () => {
  if (!options || Date.now() - optionsAt > 240000) if (await prepare() === 403) return location.replace("/login?again");
  const o = options;
  options = null;  // each counts once
  if (!o) throw new Error("No connection to your PC.");
  let made;
  try {
    made = await navigator.credentials.create({publicKey: {...o, challenge: raw(o.challenge), user: {...o.user, id: raw(o.user.id)}, excludeCredentials: o.excludeCredentials.map((c) => ({...c, id: raw(c.id)}))}});
  } finally {
    if (!made) prepare().catch(() => {});  // for the next tap
  }
  const device = navigator.userAgent.match(/iPhone|iPad|Android|Mac|Windows/), base = device ? device[0] : "Passkey";
  let title = base;
  for (let n = 2; names.has(title); n++) title = `${base} ${n}`;
  try {
    const got = await talk("/api/account/passkeys/add", {title, clientDataJSON: b64(made.response.clientDataJSON), attestationObject: b64(made.response.attestationObject)});
    if (got) list(got.passkeys);
  } finally {
    prepare().catch(() => {});  // only now: before, the PC couldn't tell the phone that it has one already
  }
}));

for (const [id, path] of [["out", "/api/logout"], ["everywhere", "/api/account/logout-all"]])
  at(id).addEventListener("click", () => act(at(id), async () => { await talk(path, {}); location.replace("/login"); }));

// *** a key that can only read ***

async function readonly() {
  const got = await talk("/api/account/readonly");
  at("rostate").textContent = got.key ? `On since ${date(got.made)}.` : "Off.";
  at("rokey").textContent = got.key || "";
  at("roon").hidden = Boolean(got.key);
  at("roff").hidden = !got.key;
}
at("roon").addEventListener("click", () => act(at("roon"), async () => { await talk("/api/account/readonly", {on: true}); await readonly(); }));
at("roff").addEventListener("click", () => act(at("roff"), async () => { await talk("/api/account/readonly", {on: false}); await readonly(); }));

// *** how the connection has been, as keeper.py on the PC saw it ***

const span = (s) => s < 90 ? `${Math.round(s)} s` : s < 5400 ? `${Math.round(s / 60)} min` : s < 129600 ? `${Math.round(s / 3600)} h` : `${Math.round(s / 86400)} days`;
const moment = (t) => new Date(t * 1000).toLocaleString([], {month: "short", day: "numeric", hour: "numeric", minute: "2-digit"});

const plain = (text) => text.replace(/^door:/, "The page:").replace(/^reader:/, "Reading your sessions:").replace(/ \(-?\d+\)/, "");

function lines({now, age, kept}) {
  const {parts = {}, outside, events = [], at: seen = 0} = kept, out = [];
  if (parts.door) out.push(`The page has been running on your PC for ${span(now - parts.door.since)}.`);
  out.push(age === null ? "It hasn't read your sessions yet." : `Your sessions were last read ${span(age)} ago.`);
  if (now - seen > 60) out.push("Nothing watches over it at the moment.");
  if (outside?.at) out.push(outside.problem ? `From the internet, ${span(now - outside.at)} ago: ${outside.problem}` : `From the internet it answered ${span(now - outside.at)} ago, in ${outside.seconds} s.`);
  return [...out, ...events.slice(-5).reverse().map((e) => `${moment(e.at)}. ${plain(e.text)}`)];
}

async function start() {
  try {
    const {answer: session} = await ask("/api/session");
    if (!session.signedIn) return location.replace("/login");
    csrf = session.csrf;
    at("problem").textContent = "";
    at("who").replaceChildren(...session.name.split(/(?=@)/).flatMap((part, i) => i ? [document.createElement("wbr"), part] : [part]));  // breaks there, if it must
    at("home").hidden = matchMedia("(display-mode: standalone)").matches || !/iPhone|iPad/.test(navigator.userAgent);
    const can = session.passkeys && window.PublicKeyCredential;
    at("add").hidden = !can;
    at("cannot").hidden = Boolean(can);
    list((await talk("/api/account")).passkeys);
    await readonly();
    at("health").replaceChildren(...lines(await talk("/api/health")).map((text) => Object.assign(document.createElement("li"), {textContent: text})));
    if (can) prepare().catch(() => {});
  } catch (error) {
    at("problem").textContent = "Your PC can't be reached. This goes on by itself when it can.";
    setTimeout(start, 5000);
  }
}
start();
