"use strict";
// Lets the web app open without a connection. It keeps the pages' own files and the drives' pictures. What the server said about the drives is
// kept by common.js, which can tell the reader how old it is. Nothing that changes something goes through here.

const VERSION = "__VERSION__", SHELL = "whiskers-shell-" + VERSION, DATA = "whiskers-data";  // the server puts in the version, it changes with any file
const LOOKS = ["/login", "/login.js", "/common.js", "/kit.js", "/feed.js", "/share.js", "/style.css", "/manifest.webmanifest", "/assets/inter.woff2", "/assets/emblem.webp", "/assets/asleep.webp",
  "/assets/driving.webp", "/assets/night.webp", "/assets/icon-cloud-192.png"];
const INSIDE = ["/", "/app.js", "/player.js", "/formats.js", "/editor.js", "/links.js"];  // only for who is signed in
const PICTURES = 300, THUMB = /^\/(archive\/)?thumb\//;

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
    for (const page of await self.clients.matchAll({type: "window"})) page.postMessage({version: VERSION});
  })());
});

self.addEventListener("message", (event) => {
  if (event.data === "signed in") event.waitUntil(keep(INSIDE).catch(() => {}));
  if (event.data === "version") event.source.postMessage({version: VERSION});
});

async function own(request, path) {
  const kept = await (await caches.open(SHELL)).match(path);
  return kept || fetch(request);
}

// A new picture is made when it is first asked for, and a browser may have only six connections: two stay free for what a page says
let going = 0;
const queue = [];

async function inTurn(request) {
  if (going >= 4) await new Promise((next) => queue.push(next));
  else going++;
  try {
    return await fetch(request);
  } finally {
    if (queue.length) queue.pop()();  // the newest first: that is the page that somebody looks at now
    else going--;
  }
}

async function picture(request) {
  const data = await caches.open(DATA), kept = await data.match(request);
  if (kept) return kept;
  const response = await inTurn(request);
  if (response.status === 200) {
    const copy = response.clone();
    data.keys().then(async (all) => {
      const pictures = all.filter((r) => THUMB.test(new URL(r.url).pathname));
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
  else if (THUMB.test(url.pathname)) event.respondWith(picture(event.request));
});
