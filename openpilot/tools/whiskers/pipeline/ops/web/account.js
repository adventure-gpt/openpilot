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

function list(passkeys) {
  at("keys").replaceChildren(...passkeys.map((p) => {
    const row = document.createElement("li"), name = document.createElement("span"), remove = document.createElement("button");
    name.textContent = p.title;
    remove.textContent = "Remove";
    let sure = false;
    remove.addEventListener("click", () => {
      if (!sure) { sure = true; remove.textContent = "Really remove"; return; }
      act(remove, async () => { const got = await talk("/api/account/passkeys/remove", {id: p.id}); if (got) list(got.passkeys); });
    });
    row.append(name, remove);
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
    prepare().catch(() => {});  // for the next tap
  }
  const device = navigator.userAgent.match(/iPhone|iPad|Android|Mac|Windows/);
  const got = await talk("/api/account/passkeys/add", {title: `${device ? device[0] : "Passkey"}, ${new Date().toLocaleDateString()}`,
    clientDataJSON: b64(made.response.clientDataJSON), attestationObject: b64(made.response.attestationObject)});
  if (got) list(got.passkeys);
}));

for (const [id, path] of [["out", "/api/logout"], ["everywhere", "/api/account/logout-all"]])
  at(id).addEventListener("click", () => act(at(id), async () => { await talk(path, {}); location.replace("/login"); }));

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
    at("who").textContent = session.name;
    at("home").hidden = matchMedia("(display-mode: standalone)").matches || !/iPhone|iPad/.test(navigator.userAgent);
    const can = session.passkeys && window.PublicKeyCredential;
    at("add").hidden = !can;
    at("cannot").hidden = Boolean(can);
    list((await talk("/api/account")).passkeys);
    at("health").replaceChildren(...lines(await talk("/api/health")).map((text) => Object.assign(document.createElement("li"), {textContent: text})));
    if (can) prepare().catch(() => {});
  } catch (error) {
    at("problem").textContent = "Your PC can't be reached. This goes on by itself when it can.";
    setTimeout(start, 5000);
  }
}
start();
