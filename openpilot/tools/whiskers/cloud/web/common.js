"use strict";
// What signing in and the viewer share: asking the server over a connection that may be bad, and what is kept for when there is none.

const DATA = "whiskers-data";
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const raw = (text) => Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
const b64 = (buffer) => btoa(String.fromCharCode(...new Uint8Array(buffer))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

class Offline extends Error {
  constructor() {
    super("No connection to the server.");
    this.name = "Offline";
  }
}

// Offline: no answer at all, or only Tailscale's, which stands in front of the server. Anything else is the server's own word
async function ask(path, options, patience = 20000) {
  const stop = new AbortController(), timer = setTimeout(() => stop.abort(), patience);
  try {
    const response = await fetch(path, {cache: "no-store", ...options, signal: stop.signal});
    if ([502, 503, 504].includes(response.status)) throw new Offline();
    const text = await response.text();  // still under the timer: a connection can also die in the middle
    let answer = {};
    try { answer = JSON.parse(text || "{}"); } catch (error) { /* not from this server's api */ }
    return {status: response.status, ok: response.ok, answer};
  } catch (error) {
    throw new Offline();
  } finally {
    clearTimeout(timer);
  }
}

const shelf = () => window.caches ? caches.open(DATA).catch(() => null) : Promise.resolve(null);  // there is none over plain HTTP

async function remember(path, answer) {
  try {
    await (await shelf())?.put(path, new Response(JSON.stringify({at: Date.now(), answer}), {headers: {"Content-Type": "application/json"}}));
  } catch (error) { /* no room: then without */ }
}

async function remembered(path) {
  try {
    return await (await (await shelf())?.match(path))?.json() || null;
  } catch (error) {
    return null;
  }
}

async function forget() {
  try { if (window.caches) await caches.delete(DATA); } catch (error) { /* nothing was kept */ }
}

// not for whoever only opened a link: nothing of this site stays with them
if ("serviceWorker" in navigator && !("link" in document.documentElement.dataset)) navigator.serviceWorker.register("/sw.js", {updateViaCache: "none"}).catch(() => {});
