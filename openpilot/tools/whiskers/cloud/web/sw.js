"use strict";
// Lets the web app open without a connection. It keeps the pages' own files and the drives' pictures. What the server said about the drives is
// kept by common.js, which can tell the reader how old it is. Nothing that changes something goes through here.

const SHELL = "whiskers-shell-__VERSION__", DATA = "whiskers-data";  // the server puts in the version: it changes with any of these files
const LOOKS = ["/login", "/login.js", "/common.js", "/style.css", "/manifest.webmanifest", "/assets/inter.woff2", "/assets/badge.webp", "/assets/asleep.webp",
  "/assets/driving.webp", "/assets/night.webp", "/assets/icon-192.png"];
const INSIDE = ["/", "/app.js", "/player.js"];  // only for who is signed in
const PICTURES = 300;

async function keep(paths) {
  const shell = await caches.open(SHELL);
  await Promise.all(paths.map(async (path) => {
    if (await shell.match(path)) return;
    const response = await fetch(path, {cache: "no-cache"});
    if (!response.ok || response.redirected) throw new Error(path);  // redirected: to the sign-in page, which must not be kept as this one
    await shell.put(path, response);
  }));
}

self.addEventListener("install", (event) => {
  event.waitUntil(keep(LOOKS).then(() => keep(INSIDE).catch(() => {})).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    for (const name of await caches.keys()) if (name.startsWith("whiskers-shell-") && name !== SHELL) await caches.delete(name);
    await self.clients.claim();
  })());
});

self.addEventListener("message", (event) => {
  if (event.data === "signed in") event.waitUntil(keep(INSIDE).catch(() => {}));
});

async function own(request, path) {
  const kept = await (await caches.open(SHELL)).match(path);
  return kept || fetch(request);
}

async function picture(request) {
  const data = await caches.open(DATA), kept = await data.match(request);
  if (kept) return kept;
  const response = await fetch(request);
  if (response.status === 200) {
    const copy = response.clone();
    data.keys().then(async (all) => {
      const pictures = all.filter((r) => new URL(r.url).pathname.startsWith("/thumb/"));
      for (const old of pictures.slice(0, Math.max(0, pictures.length - PICTURES))) await data.delete(old);
      await data.put(request, copy);
    }).catch(() => {});  // no room: then without
  }
  return response;
}

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== location.origin) return;
  if ([...LOOKS, ...INSIDE].includes(url.pathname) && !url.searchParams.has("token")) event.respondWith(own(event.request, url.pathname));
  else if (url.pathname.startsWith("/thumb/")) event.respondWith(picture(event.request));
});
