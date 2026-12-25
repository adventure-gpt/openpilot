"use strict";

const at = (id) => document.getElementById(id);
const again = location.search === "?again";
const FRESH = 4 * 60000;  // the server takes a challenge for five minutes
let options = null, optionsAt = 0;

function say(text) {
  at("problem").textContent = text;
}

async function post(path, body) {
  const {ok, answer} = await ask(path, {method: "POST", headers: {"X-Whiskers": "1"}, body: JSON.stringify(body || {})});
  if (!ok) throw new Error(answer.wait ? "Too many tries. Wait " + Math.ceil(answer.wait / 60) + " min, or use a passkey." : answer.error || "The server can't be reached.");
  return answer;
}

// asked for ahead of the tap: an iPhone only shows its passkey sheet right after one, and a slow connection would use up that moment
async function challenge() {
  if (options && Date.now() - optionsAt < FRESH) return options;
  options = await post("/api/login/passkey/options");
  optionsAt = Date.now();
  return options;
}

async function attempt(button, work) {
  say("");
  at("submit").disabled = at("passkey").disabled = true;
  button.classList.add("busy");
  try {
    await work();
    location.replace(again ? "/#/account" : "/");
  } catch (error) {
    say(error instanceof Offline ? "No connection to the server. What you typed is still here: try again in a moment." :
      error.name === "NotAllowedError" ? "No passkey was used. Try again, or sign in with the password and add one under Account." : error.message);
    at("submit").disabled = at("passkey").disabled = false;
    button.classList.remove("busy");
  }
}

// off until here: pressed before this script had arrived, the browser would send the form by itself, which isn't allowed and stops the page from loading
at("submit").disabled = false;
at("form").addEventListener("submit", (event) => {
  event.preventDefault();
  attempt(at("submit"), () => post("/api/login", {name: at("name").value, password: at("password").value}));
});

at("passkey").addEventListener("click", () => attempt(at("passkey"), async () => {
  const asked = await challenge();
  options = null;  // each counts once
  let given;
  try {
    given = await navigator.credentials.get({publicKey: {...asked, challenge: raw(asked.challenge)}});
  } finally {
    challenge().catch(() => {});  // for the next tap
  }
  const {id, response} = given;
  await post("/api/login/passkey", {id, clientDataJSON: b64(response.clientDataJSON), authenticatorData: b64(response.authenticatorData),
    signature: b64(response.signature), userHandle: response.userHandle ? b64(response.userHandle) : ""});
}));

at("reveal").addEventListener("click", () => {
  const shown = at("password").type === "password";
  at("password").type = shown ? "text" : "password";
  at("reveal").textContent = shown ? "Hide" : "Show";
  at("reveal").setAttribute("aria-pressed", shown);
});

if (again) {
  at("title").textContent = "Sign in again to change passkeys";
  at("lead").textContent = "This keeps someone who finds your phone unlocked from adding a key of their own.";
}

async function start() {
  try {
    const {answer: session} = await ask("/api/session");
    if (session.signedIn && !again) return location.replace("/");  // a link from another site arrives without the cookie
    at("passkeys").hidden = !(session.passkeys && window.PublicKeyCredential);
    if (at("problem").dataset.offline) say("");
    delete at("problem").dataset.offline;
    if (!at("passkeys").hidden) challenge().catch(() => {});
  } catch (error) {
    say("No connection to the server. This page goes on by itself when there is one.");
    at("problem").dataset.offline = "1";
    setTimeout(start, 5000);
  }
}

document.addEventListener("visibilitychange", () => {
  if (!document.hidden && !at("passkeys").hidden) challenge().catch(() => {});  // a web app can lie in the background for days
});
start();
