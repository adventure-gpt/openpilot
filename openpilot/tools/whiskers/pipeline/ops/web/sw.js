"use strict";
// Lets the page on the Home Screen open while the PC is off, and say so. It keeps only the page itself, never what is in the sessions.

const V = "VERSION", SHELL = `agents-${V}`;  // the server puts in the version: it changes with any of these files
const PARTS = [...["ops.css", "ops.js", "hardware.js", "common.js", "login.js", "account.js"].map((n) => `/${n}?v=${V}`), "/login", "/account", "/badge.webp", "/inter.woff2", "/driving.webp", "/night.webp", "/icon.png"];
const PATIENCE = 6000;

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    const shell = await caches.open(SHELL);
    await Promise.all(PARTS.map(async (path) => {
      const got = await fetch(path, {cache: "no-cache"});
      if (!got.ok) throw new Error(path);
      await shell.put(path, got);
    }));
    await main(shell).catch(() => {});
    await self.skipWaiting();
  })());
});

async function main(shell) {  // the page itself is only for who is signed in; otherwise this ends at the sign-in, which must not be kept as this
  const got = await fetch("/", {cache: "no-cache"});
  if (got.ok && !got.redirected) await shell.put("/", got);
}

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    for (const name of await caches.keys()) if (name.startsWith("agents-") && name !== SHELL) await caches.delete(name);
    await self.clients.claim();
  })());
});

// a page comes from the PC if it answers. So a new version is there at once, and the kept one is only for when there is no answer
async function page(request, path) {
  const shell = await caches.open(SHELL), stop = new AbortController(), timer = setTimeout(() => stop.abort(), PATIENCE);
  try {
    const got = await fetch(request, {signal: stop.signal});
    if (got.status >= 500) throw new Error("only Tailscale answers");
    if (path === "/" && got.ok && !got.redirected) await shell.put("/", got.clone());
    return got;
  } catch (error) {
    return await shell.match(path) || await shell.match("/login") || Response.error();
  } finally {
    clearTimeout(timer);
  }
}

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== location.origin || url.pathname.startsWith("/api/")) return;
  if (event.request.mode === "navigate") event.respondWith(page(event.request, url.pathname));
  else if (PARTS.includes(url.pathname + url.search)) event.respondWith(caches.open(SHELL).then((s) => s.match(event.request)).then((kept) => kept || fetch(event.request)));
});
