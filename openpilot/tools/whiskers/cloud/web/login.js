"use strict";

const at = (id) => document.getElementById(id);
const again = location.search === "?again";
const raw = (text) => Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
const b64 = (buffer) => btoa(String.fromCharCode(...new Uint8Array(buffer))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

async function post(path, body) {
  const response = await fetch(path, {method: "POST", headers: {"X-Whiskers": "1"}, body: JSON.stringify(body || {})});
  const answer = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(answer.wait ? "Too many tries. Wait " + Math.ceil(answer.wait / 60) + " min, or use a passkey." : answer.error || "The server can't be reached.");
  return answer;
}

async function attempt(work) {
  at("problem").textContent = "";
  at("submit").disabled = at("passkey").disabled = true;
  try {
    await work();
    location.replace(again ? "/#/account" : "/");
  } catch (error) {
    at("problem").textContent = error.name === "NotAllowedError" ? "No passkey was used. Add one under Account after signing in with the password." : error.message;
    at("submit").disabled = at("passkey").disabled = false;
  }
}

at("form").addEventListener("submit", (event) => {
  event.preventDefault();
  attempt(() => post("/api/login", {name: at("name").value, password: at("password").value}));
});

at("passkey").addEventListener("click", () => attempt(async () => {
  const options = await post("/api/login/passkey/options");
  options.challenge = raw(options.challenge);
  const {id, response} = await navigator.credentials.get({publicKey: options});
  await post("/api/login/passkey", {id, clientDataJSON: b64(response.clientDataJSON), authenticatorData: b64(response.authenticatorData),
    signature: b64(response.signature), userHandle: response.userHandle ? b64(response.userHandle) : ""});
}));

if (again) at("title").textContent = "Sign in again to change passkeys";
fetch("/api/session", {cache: "no-store"}).then((r) => r.json()).then((session) => {
  if (session.signedIn && !again) location.replace("/");  // a link from another site arrives without the cookie
  at("passkeys").hidden = !(session.passkeys && window.PublicKeyCredential);
}).catch(() => {});
