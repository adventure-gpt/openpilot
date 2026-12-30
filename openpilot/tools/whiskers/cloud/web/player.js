"use strict";
// A drive as one video: every camera that recorded it, in step on one line. feed.js plays each of them, kit.js has the icons and el().
//
// The server cuts the minutes into pieces of six seconds on one timeline (media.py). Apple's browsers play those as HLS by themselves. For the others the
// pieces are fetched here, ahead of time, and put into a MediaSource. A browser that can do neither gets one MP4 of the whole drive.
// "Seconds of the drive" run on through minutes that are missing; a video's own time doesn't. Feed.inside() and Feed.outside() go between them.

const VIEWS = {road: "Road", wide: "Wide", cabin: "Cabin"};
const FULL = {road: "fcamera.hevc", wide: "ecamera.hevc", cabin: "dcamera.hevc"};
const LAYOUTS = {single: ["One camera", "single"], pip: ["Picture in picture", "pip"], side: ["Side by side", "side"], grid: ["Grid", "grid"]};
const listed_ = (cameras, last = " and ") => cameras.map((c) => VIEWS[c]).join(", ").replace(/, ([^,]*)$/, last + "$1");  // Road, Wide and Cabin

// Why there is no video of a camera, for the end of a sentence. at: of the minute that this second of the drive is in, when there is some of others
function whyNot(d, view, at = null) {
  const files = Object.keys(d.files), name = FULL[view], minute = Math.floor(at / 60);
  const some = at !== null && Object.values((d.views || {})[view] || {}).some((n) => n > 0), here_ = some ? files.some((f) => f.includes(minute + "/" + name)) : files.some((f) => f.includes(name));
  if (d.base) return here_ ? "only the original is in the archive, and this browser can't play that" : d.lacks || d.copying ? "not copied to the archive yet" : some ? "this minute isn't in the archive" : "not in the archive";
  if (here_) return some ? "the copy of this minute is still being made" : "its copy is still being made";
  if (d.stripped) return "not here anymore: its room was needed";
  if (some) return "this minute isn't here yet";
  return files.some((f) => f.includes("camera.hevc")) ? "not recorded, or not sent yet" : "not sent by the 3X yet";
}
// how many minutes there are of a camera, whatever they are kept as
const minutesOf = (have = {}) => have.any ?? Math.max(0, ...Object.values(have));

const QUALITY = {auto: "Auto", sd: "Data saver", hd: "HD", original: "Original"};
const chosenLooks = {layout: "single", views: ["road"], quality: "auto", muted: true};
try { Object.assign(chosenLooks, JSON.parse(localStorage.getItem("whiskers-player") || "{}")); } catch (error) { /* then as it comes */ }
if (/^format:/.test(chosenLooks.quality)) Object.assign(chosenLooks, {layout: chosenLooks.quality, quality: "auto"});  // where formats were chosen before
// these look like "One camera" here: they only differ in the size of the file
const ONLY_SMALLER = (f) => ["standard", "small", "best"].includes(f.id) && f.cameras.length === 1 && Math.abs(f.width / f.height - 1.6) < 0.012;

function rememberLooks() {
  try { localStorage.setItem("whiskers-player", JSON.stringify(chosenLooks)); } catch (error) { /* then only while it is open */ }
}

function player(d) {
  const recorded = Object.keys(d.durations).map(Number).filter((m) => d.durations[m] > 0).sort((a, b) => a - b);
  const marks = (Array.isArray(d.record.marks) ? d.record.marks : []).map((m) => ({
    kind: m.kind, at: Number.isFinite(m.seconds) ? m.seconds : (m.segment || 0) * 60, value: m.value, detail: m.detail})).sort((a, b) => a.at - b.at);
  const total = Math.max(d.seconds, 1, ...marks.map((m) => m.at));
  const percent = (s) => Math.min(100, Math.max(0, 100 * s / total)) + "%";
  const recordedAt = (s) => d.durations[Math.floor(s / 60)] > s % 60 + 0.1;
  const has = (view) => Object.values((d.views || {})[view] || {}).some((n) => n > 0);
  const cameras = Object.keys(VIEWS).filter(has), looks = {...chosenLooks};
  looks.views = looks.views.filter((v) => cameras.includes(v));
  if (!looks.views.length) looks.views = cameras.slice(0, 1);
  const feeds = new Map(), tiles = new Map();
  let saved = [];  // the video formats
  const without = (f) => { const lacks = f.cameras.filter((c) => !cameras.includes(c)); return lacks.length ? ", without " + listed_(lacks) : ""; };
  const asked_ = formatList().then((answer) => { saved = answer.formats; }).catch(() => {});
  const ensemble = new Ensemble(() => { 
    hear();
    ground();
    if (!lead_()) return;
    lead_().playing = wants;
    if (wants && lead_().video.paused && lead_().video.getAttribute("src")) lead_().video.play().catch(() => {});
  });
  const lead_ = () => ensemble.lead;
  let position = 0, main = null, nothing = false, dragging = false, rows = [], rate = 1, story = null, wants = false, lock = null, follower = null, told = -1, told_ = false, left = false;

  const tool = (name, label, act) => el("button", {class: "tool", "aria-label": label, title: label, onclick: act}, icon(name));
  const screen = el("div", {class: "screen"});
  const big = el("button", {class: "big", "aria-label": "Play", onclick: () => toggle()}, icon("play"));
  const trouble = el("div", {class: "trouble", hidden: ""}, el("p", {}), el("button", {onclick: () => { trouble.hidden = true; for (const f of feeds.values()) { f.tries = 0; f.failed.clear(); } reload(); }}, "Try again"));
  const why = el("span", {class: "why", role: "status"});
  const stage = el("div", {class: "stage"}, screen, el("i", {class: "spinner"}), why, big, trouble);
  const play = tool("play", "Play", () => toggle());
  const preview = el("i", {class: "preview", hidden: ""}), label = el("span", {});
  const bubble = el("span", {class: "bubble", hidden: ""}, preview, label);
  const sound = tool("mute", "Sound on", () => { looks.muted = chosenLooks.muted = !looks.muted; rememberLooks(); hear(); });
  const speed = el("button", {class: "tool text", "aria-label": "Speed, now 1", title: "Speed", onclick: () => {
    const all = [1, 2, 4, 0.5];
    rate = all[(all.indexOf(rate) + 1) % all.length];
    for (const f of feeds.values()) f.video.playbackRate = f.video.defaultPlaybackRate = rate;
    speed.textContent = String(rate).replace("0.5", "½") + "×";
    speed.setAttribute("aria-label", "Speed, now " + rate);
  }}, "1×");
  const full = tool("full", "Full screen", () => {
    if (document.fullscreenElement) document.exitFullscreen();
    else if (box.requestFullscreen) box.requestFullscreen().catch(() => {});
    else if (shown().length === 1 && lead_()?.video.webkitEnterFullscreen && lead_().video.readyState > 0) lead_().video.webkitEnterFullscreen();
    else document.documentElement.classList.toggle("filled", box.classList.toggle("filled"));  // an iPhone has no full screen for more than one video
  });
  const over = floats ? tool("float", "Small window over other apps", () => { if (lead_()) float(lead_().video, go); }) : null;
  const time = el("span", {class: "time"}), pace = el("span", {class: "pace"}), now = el("div", {class: "now"});

  // *** which cameras, and how ***

  // Or as one of the video formats arranges them. Its cameras play here by themselves, like in the other layouts, so nothing has to be made for it first
  const mine = () => /^format:/.test(looks.layout) && saved.find((f) => "format:" + f.id === looks.layout) || null;
  const shown = () => {
    const format = mine();
    if (!format) return looks.layout === "single" || /^format:/.test(looks.layout) ? looks.views.slice(0, 1) : looks.views;
    const some = format.cameras.filter((c) => cameras.includes(c));
    return some.length ? [...some.filter((c) => c === main), ...some.filter((c) => c !== main)] : cameras.slice(0, 1);
  };
  const quality = el("select", {"aria-label": "Quality", title: "Quality", onchange: () => {
    looks.quality = chosenLooks.quality = quality.value;
    rememberLooks();
    for (const f of feeds.values()) f.failed.clear();
    reload();
  }}, Object.entries(QUALITY).map(([key, name]) => el("option", {value: key}, name)));
  const layouts = el("div", {class: "layouts", role: "group", "aria-label": "Layout"}, Object.entries(LAYOUTS).map(([key, [name, picture]]) =>
    el("button", {class: "tool", "data-layout": key, "aria-label": name, title: name, onclick: () => arrange(key)}, icon(picture))));
  // one's own first: the ones that everybody has are known anyway
  const own = (f) => !["standard", "all-cameras", "upright", "small", "best"].includes(f.id);
  function offerFormats() {
    for (const old of layouts.querySelectorAll(".as-format")) old.remove();
    layouts.append(...[...saved.filter(own), ...saved.filter((f) => !own(f))].filter((f) => !ONLY_SMALLER(f)).map((f) => {
      const some = f.cameras.some((c) => cameras.includes(c)), lacks = f.cameras.filter((c) => !cameras.includes(c));
      return el("button", {class: "tool as-format" + (own(f) ? "" : " known"), "data-layout": "format:" + f.id, "aria-label": f.name, title: f.name + ": " + listed_(f.cameras) + without(f), disabled: some ? null : "", onclick: () => {
        arrange("format:" + f.id);
        if (lacks.length) toast("This drive has no video from " + listed_(lacks) + " here yet, so the format shows the rest.");
      }}, sketch(f, lacks, [34, 24]), el("span", {}, f.name));
    }));
  }
  const chips = el("div", {class: "cameras", role: "group", "aria-label": "Cameras"});

  const reason = (view) => whyNot(d, view);

  function arrange(layout) {
    looks.layout = layout;
    main = null;
    if (LAYOUTS[layout] && layout !== "single" && looks.views.length < 2) looks.views = [...looks.views, ...cameras.filter((v) => !looks.views.includes(v))];
    keepLooks();
    lay();
  }

  function pick(view) {  // choosing cameras by hand leaves a format
    if (/^format:/.test(looks.layout)) Object.assign(looks, {layout: "single", views: [view]});
    else if (looks.layout === "single") looks.views = [view];
    else if (!looks.views.includes(view)) looks.views = [...looks.views, view];
    else if (looks.views.length > 1) looks.views = looks.views.filter((v) => v !== view);
    keepLooks();
    lay();
  }

  function front(view) {  // the large one. In a format only for now: it stays as it was made
    if (mine()) { main = view; return lay(); }
    looks.views = [view, ...looks.views.filter((v) => v !== view)];
    keepLooks();
    lay();
  }

  function keepLooks() {
    Object.assign(chosenLooks, {layout: looks.layout, views: looks.views});
    rememberLooks();
  }

  function tileOf(view) {
    if (!tiles.has(view)) {
      const missing = el("span", {class: "missing", hidden: ""}), feed = new Feed(d.drive, view, heard, d.base);
      feed.any = minutesOf(d.views[view]);
      feeds.set(view, feed);
      const v = feed.video;
      v.poster = view === "road" ? d.base + "/thumb/" + d.drive + ".jpg" : "";
      v.defaultPlaybackRate = rate;
      for (const event of ["play", "pause", "ended"]) v.addEventListener(event, () => { if (feed === lead_()) playing(event); });
      v.addEventListener("timeupdate", () => { if (feed === lead_() && !dragging && !nothing && !v.seeking && v.readyState > 1 && feed.wanted === null) place(ensemble.now()); });
      const small = () => (mine() || looks).layout === "pip" && view !== shown()[0];
      const name = el("button", {class: "name", onclick: (event) => { event.stopPropagation(); if (shown().length > 1) front(view); }}, el("span", {}, VIEWS[view]));
      const tile = el("div", {class: "tile-view", "data-view": view}, v, missing, name);
      tile.addEventListener("click", () => { if (small()) front(view); else toggle(); });
      tile.addEventListener("dblclick", () => { if (looks.layout === "grid" || looks.layout === "side") { looks.views = [view, ...looks.views.filter((o) => o !== view)]; arrange("single"); } else full.click(); });
      tiles.set(view, {tile, missing, name});
    }
    return tiles.get(view);
  }

  function lay() {
    const views = shown(), format = mine();
    nothing = false;
    for (const [view, feed] of feeds) {
      if (views.includes(view)) continue;
      feed.stop();
      feed.loaded = null;
      tiles.get(view).tile.remove();
    }
    stage.dataset.layout = format ? "board" : views.length > 1 ? looks.layout : "single";
    stage.dataset.count = views.length;
    screen.className = format ? "board" : "screen";
    screen.dataset.fit = format ? format.fit : "";
    stage.style.aspectRatio = screen.style.aspectRatio = format ? format.width + " / " + format.height : "";
    screen.style.setProperty("--ratio", format ? format.width / format.height : 1);
    const places = format ? tilesOf({...recipeOf(format), cameras: views, layout: views.length > 1 ? format.layout : "single"}) : null, wide = screen.clientWidth * Math.min(2, window.devicePixelRatio || 1);
    const small = views.length > 1 && looks.layout !== "pip";
    views.forEach((view, i) => {
      const {tile, name} = tileOf(view);
      if (screen.children[i] !== tile) screen.insertBefore(tile, screen.children[i] || null);
      tile.classList.toggle("lead", i === 0);
      name.title = i ? "Make it the large one" : VIEWS[view];
      const [, x, y, w, h] = places ? places[i] : [];
      Object.assign(tile.style, places ? {left: 100 * x / format.width + "%", top: 100 * y / format.height + "%", width: 100 * w / format.width + "%", height: 100 * h / format.height + "%", zIndex: i} :
        {left: "", top: "", width: "", height: "", zIndex: ""});
    });
    ensemble.show(views.map((view) => feeds.get(view)), position);
    views.forEach((view, i) => {
      const feed = feeds.get(view), size = places ? wide * places[i][3] / format.width : small ? wide / 2 : i ? wide / 3 : wide;
      const wanted = looks.quality === "original" && !(d.views[view].original > 0) ? "auto" : looks.quality, wish = wanted + (wanted === "auto" && size < 760 ? " small" : "");
      feed.ahead = i ? 30 : 60;
      if (feed.loaded === wish) return;
      feed.loaded = wish;
      feed.playing = wants;
      feed.load(wanted, wish.endsWith("small"), feed === lead_() && feed.video.getAttribute("src") ? feed.position : position);
    });
    if (follower) clearInterval(follower);
    follower = setInterval(together, 250);
    choices();
    hear();
    if (lead_()?.minutes.length && ensemble.landing(position) === null && recordedAt(position)) empty(position);
    playing();
    if (wants && lead_()?.video.paused) lead_().video.play().catch(() => {});
  }

  function reload() {
    for (const feed of feeds.values()) feed.loaded = null;
    lay();
  }

  function choices() {
    const format = mine(), views = shown();
    fill(chips, Object.entries(VIEWS).map(([view, name]) => el("button", {class: "chip", "aria-pressed": String(views.includes(view)), disabled: cameras.includes(view) ? null : "",
      title: cameras.includes(view) ? name + " camera" : name + " camera: " + reason(view), onclick: () => pick(view)}, name)));
    const now_ = format ? looks.layout : LAYOUTS[looks.layout] ? looks.layout : "single";
    for (const button of layouts.children) {
      const on = button.dataset.layout === now_;
      if (on && button.getAttribute("aria-pressed") !== "true" && layouts.scrollWidth > layouts.clientWidth) layouts.scrollLeft = button.offsetLeft - layouts.offsetLeft - 60;
      button.setAttribute("aria-pressed", String(on));
      if (LAYOUTS[button.dataset.layout]) button.hidden = cameras.length < 2 && button.dataset.layout !== "single";
    }
    layouts.hidden = layouts.querySelectorAll("button:not([hidden])").length < 2;
    more();
    const best = views.some((v) => d.views[v]?.original > 0), hd = views.some((v) => d.views[v]?.hd > 0);
    for (const option of quality.options) option.disabled = option.value === "original" && !best || option.value === "hd" && !hd;
    quality.value = QUALITY[looks.quality] ? looks.quality : "auto";
  }

  function hear() {
    const never = mine()?.sound === false, off = looks.muted || never;
    for (const feed of feeds.values()) feed.video.muted = off || feed !== lead_();
    fill(sound, icon(off ? "mute" : "sound"));
    sound.disabled = never;
    sound.setAttribute("aria-label", off ? "Sound on" : "Sound off");
    sound.title = never ? "“" + mine().name + "” is without sound" : (off ? "Sound on" : "Sound off") + " (M)";
  }

  // what a camera has to say
  function heard(feed, what, more) {
    const {tile, missing} = tiles.get(feed.view) || {};
    if (!tile) return;
    if (what === "busy" || what === "calm") {
      if (feed === lead_()) {
        stage.classList.toggle("busy", what === "busy" && !nothing);
        why.textContent = what === "busy" && more || "";
        if (what === "calm" && feed.shown) trouble.hidden = true;
      }
      tile.classList.toggle("busy", what === "busy");
    } else if (what === "gone") {
      tile.classList.remove("busy");
      missing.textContent = VIEWS[feed.view] + ": " + reason(feed.view);
      missing.hidden = false;
      ensemble.learned();
      if (feed === lead_()) stage.classList.remove("busy");
    } else if (what === "ready") {
      missing.hidden = true;
      if (feed.tries < 6) trouble.hidden = true;
      ensemble.learned();
      if (looks.quality === "original" && feed.way !== "original" && d.views[feed.view].original > 0 && !told_) {
        told_ = true;
        toast(HEVC ? "There is no original of this part. This is the best there is." : "This browser can't play the originals. This is the compressed copy.");
      }
      if (feed !== lead_()) return;
      ground();
      const to = ensemble.landing(position);
      if (to === null && recordedAt(position)) return empty(position);
      nothing = false;
      if (to !== null && Math.abs(to - position) > 0.01) place(to);
    } else if (what === "changed") {
      if (Date.now() - (feed.retold || 0) < 10000) return feed.retry("This part isn't here anymore.", position);
      feed.retold = Date.now();
      feed.load(feed.quality, feed.small, feed.position);
    } else if (what === "failed") {
      tile.classList.remove("busy");
      missing.textContent = more;
      missing.hidden = shown().length < 2;
      ensemble.learned();
      if (feed !== lead_()) return;
      stage.classList.remove("busy");
      trouble.firstChild.textContent = more;
      trouble.hidden = false;
      playing();
    }
  }

  // there is no video of these cameras at this moment, and none after it. Going back to the last picture would look like a video that ends too early
  function empty(s) {
    nothing = true;
    wants = false;
    for (const feed of feeds.values()) { feed.playing = false; feed.video.pause(); }
    stage.classList.remove("busy");
    why.textContent = "";
    place(s);
    ensemble.at = s;
    playing();
    gaps();
  }

  function gaps() {  // what is missing at this moment says so, in its place in the picture
    for (const view of shown()) {
      const feed = feeds.get(view), {missing} = tiles.get(view);
      if (!feed.minutes.length || feed.wanted !== null && !nothing) continue;
      const gap = !feed.has(position) && recordedAt(position);
      if (gap) missing.textContent = VIEWS[view] + ": " + whyNot(d, view, position);
      missing.hidden = !gap;
    }
  }

  function together() {
    if (!lead_()) return;
    gaps();
    if (!nothing) ensemble.together(rate);
  }

  // *** the line below ***

  const slider = el("div", {class: "timeline", role: "slider", tabindex: "0", "aria-label": "Position in the drive", "aria-valuemin": 0, "aria-valuemax": Math.round(total)},
    el("div", {class: "whole"}));
  const bars = el("div", {class: "bars"}), engaged = el("div", {class: "bars"});
  slider.append(bars, engaged);

  function stretch(into, kind, from, to) {
    const bar = el("i", {class: kind});
    bar.style.left = percent(from);
    bar.style.width = percent(to - from);
    into.append(bar);
  }

  function ground() {  // where one of the cameras has something
    fill(bars);
    const all = new Map(ensemble.feeds.flatMap((f) => f.minutes.map((m) => [m[0], m])));
    const minutes = all.size ? [...all.values()].sort((a, b) => a[1] - b[1]) : recorded.map((m) => [m, m * 60, 0, d.durations[m]]);
    let from = null, to = null;
    for (const [, begin, , length] of [...minutes, [0, Infinity, 0, 0]]) {
      if (from !== null && begin > to + 1) { stretch(bars, "have", from, to); from = null; }
      if (from === null) from = begin;
      to = begin + length;
    }
  }

  function place(s) {
    position = s;
    now.style.left = percent(s);
    if (Math.floor(s) !== told) {
      told = Math.floor(s);
      time.textContent = clock(s) + " / " + clock(total);
      slider.setAttribute("aria-valuenow", Math.round(s));
      slider.setAttribute("aria-valuetext", clock(s));
      const near = marks.reduce((found, m, i) => m.at - 3.1 <= s && s < m.at + 10 ? i : found, -1);  // the mark that is being looked at
      rows.forEach((row, i) => { if (row.hasAttribute("aria-current") !== (i === near)) row.toggleAttribute("aria-current", i === near); });
    }
    tell(s);
  }

  // speed, and whether openpilot was driving, in step with the pictures
  const before = (list, s) => {
    let a = 0, b = list.length;
    while (a < b) { const m = (a + b) >> 1; if (list[m][0] <= s) a = m + 1; else b = m; }
    return list[a - 1];
  };
  function tell(s) {
    if (!story) return;
    const v = before(story.speed, s + 0.25), on = before(story.engaged, s);
    fill(pace, v && s - v[0] < 3 ? el("b", {}, Math.round(v[1] * (miles ? 2.23694 : 3.6)) + (miles ? " mph" : " km/h")) : null,
      on && s < on[1] ? el("em", {class: "on"}, "WhiskersPilot") : null);
    box.dispatchEvent(new CustomEvent("moved", {detail: before(story.places, s + 0.5)}));
  }

  function seek(s, start) {
    s = Math.min(total, Math.max(0, s));
    if (!lead_()) return place(s);
    const to = ensemble.landing(s);
    if (to === null && recordedAt(s)) return empty(s);
    s = to ?? Math.max(0, ensemble.end - 0.06);
    nothing = false;
    place(s);
    ensemble.seek(s);
    if (start) go();
  }
  function go() {  // right in the tap: later an iPhone wouldn't allow it
    if (nothing) { const first = Math.min(...ensemble.feeds.flatMap((f) => f.minutes.slice(0, 1).map((m) => m[1]))); return seek(Number.isFinite(first) ? first : 0, true); }
    wants = true;
    for (const view of shown()) {
      const feed = feeds.get(view);
      feed.playing = true;
      if (feed.video.getAttribute("src")) feed.video.play().catch(() => {});
    }
    playing();
  }
  function toggle() {
    const lead = lead_();
    if (!lead) return;
    if (wants && !lead.video.ended) {
      wants = false;
      for (const feed of feeds.values()) { feed.playing = false; feed.video.pause(); }
      playing();
    } else if (lead.video.ended && !nothing) seek(0, true);
    else go();
  }
  async function playing(event) {
    const lead = lead_();
    if (event === "ended" && wants && ensemble.over()) return;  // another camera, or something else, goes on
    if (event === "pause" && lead.video.getAttribute("src") && !lead.video.ended && lead.video.readyState > 2 && !lead.video.seeking) wants = false;  // a headset, or the phone itself
    if (event === "play") wants = true;
    if (event === "ended") {
      wants = false;
      const seen = lead.minutes.length, fresh = await lead.manifest(lead.way === "auto" ? "sd" : lead.way).catch(() => null);
      if (fresh && fresh.minutes.length > seen) return lead.load(lead.quality, lead.small, position);  // more of it has arrived
    }
    const on = wants && Boolean(lead);
    stage.classList.toggle("on", on);
    fill(play, icon(on ? "pause" : "play"));
    for (const button of [play, big]) button.setAttribute("aria-label", on ? "Pause" : "Play");
    play.title = (on ? "Pause" : "Play") + " (Space)";
    if (on && !lock && navigator.wakeLock) {
      lock = navigator.wakeLock.request("screen").catch(() => null);
    } else if (!on && lock) {
      const held = lock;
      lock = null;
      held.then((l) => l?.release()).catch(() => {});
    }
    if ("mediaSession" in navigator) navigator.mediaSession.playbackState = on ? "playing" : "paused";
  }

  // a finger on the line: near a mark it means the mark, and the video starts a little before it
  const under = (event) => {
    const area = slider.getBoundingClientRect();
    return Math.min(total, Math.max(0, total * (event.clientX - area.left) / area.width));
  };
  const closest = (s) => marks.filter((m) => Math.abs(m.at - s) < total * 7 / slider.clientWidth).sort((a, b) => Math.abs(a.at - s) - Math.abs(b.at - s))[0];
  function peek(event) {  // what is there, before anybody goes there
    const s = under(event), near = closest(s), minute = Math.floor(s / 60), there_ = d.durations[minute] > s - minute * 60;
    label.textContent = clock(near ? near.at : s) + (near ? "  " + kindName(near.kind) : "");
    preview.hidden = !there_;
    if (there_) {
      preview.style.backgroundImage = 'url("' + d.base + "/strip/" + d.drive + "/" + minute + '.jpg")';
      preview.style.backgroundPosition = -160 * Math.min(11, Math.floor((s - minute * 60) / 5)) + "px 0";
    }
    bubble.hidden = false;
    const half = bubble.offsetWidth / 2, x = event.clientX - slider.getBoundingClientRect().left;
    bubble.style.left = Math.max(half - 12, Math.min(slider.clientWidth - half + 12, x)) + "px";
  }
  slider.addEventListener("pointerleave", () => { if (!dragging) bubble.hidden = true; });
  slider.addEventListener("pointermove", (event) => {
    if (!dragging && event.pointerType === "mouse") peek(event);
  });
  draggable(slider, (event) => { dragging = true; place(under(event)); peek(event); }, (event) => {
    if (!dragging) return;
    dragging = false;
    if (event.pointerType !== "mouse") bubble.hidden = true;
    const s = under(event), near = closest(s);
    seek(near ? near.at - 3 : s, true);
  });
  slider.addEventListener("keydown", (event) => {
    const step = {ArrowLeft: -5, ArrowRight: 5, ArrowDown: -5, ArrowUp: 5, PageDown: -60, PageUp: 60, Home: -total, End: total}[event.key];
    if (step) seek(position + step, wants);
    else if (event.key === " " || event.key === "Enter") toggle();
    else return;
    event.preventDefault();
  });
  for (const m of marks) {
    const tick = el("i", {class: "mark " + kindColor(m.kind)});
    tick.style.left = percent(m.at);
    slider.append(tick);
  }
  slider.append(now, bubble);

  // *** taking some of it along ***

  function clip() {
    if (!lead_() || document.querySelector("dialog[open]")) return;
    const format = mine(), camera = shown()[0];
    const best = d.views[camera], length = el("select", {id: "clip-length"}, [[15, "15 seconds"], [30, "30 seconds"], [60, "1 minute"], [180, "3 minutes"], [0, "The whole drive"]].map(([s, name]) =>
      el("option", {value: s, selected: s === 30 ? "" : null}, name)));
    const look = el("select", {id: "clip-format"}, el("option", {value: ""}, VIEWS[camera] + " camera, as recorded"), saved.map((f) => el("option", {value: f.id, selected: f === format ? "" : null}, f.name + without(f))));
    const size = el("select", {id: "clip-quality"}, [["sd", "Small"], best.hd ? ["hd", "HD"] : null, best.original ? ["original", "Original (HEVC)"] : null].filter(Boolean).map(([key, name]) =>
      el("option", {value: key, selected: key === "hd" ? "" : null}, name)));
    const sizes = el("div", {class: "form"}, el("label", {for: "clip-quality"}, "Quality"), size);
    const save = el("a", {class: "button main", download: ""}, icon("down"), "Save"), at = position, note = el("p", {class: "soft"}), feed = new Feed(d.drive, camera, () => {}, d.base);
    let asked = 0;
    const update = () => {
      const s = Number(length.value), from = Math.max(0, at - s / 2), to = Math.min(total, from + s);
      const as_ = saved.find((f) => f.id === look.value);
      sizes.hidden = Boolean(as_);  // a format has its own
      const has_ = as_ ? as_.cameras.filter((c) => cameras.includes(c)) : [camera], lacks = as_ ? as_.cameras.filter((c) => !cameras.includes(c)) : [];
      note.textContent = (as_ ? seenBy(has_.length ? has_ : [camera]) + (lacks.length ? " (" + listed_(lacks) + ": no video here yet)" : "") : VIEWS[camera] + " camera") + ", " + (s ? "from " + clock(from) + " to " + clock(to) : "all " + clock(total)) + ", as an MP4" + (as_ && !as_.sound ? " without sound." : " with sound.");
      const mine = ++asked;
      if (as_) return making(as_, s ? from : 0, s ? to : 0, () => mine === asked && dialog.isConnected);
      const address = d.base + "/save/" + d.drive + ".mp4?download=1&view=" + camera + "&quality=" + size.value + (s ? "&from=" + from.toFixed(1) + "&to=" + to.toFixed(1) : "");
      if (!d.base) return save.setAttribute("href", address);
      const words_ = note.textContent, still = () => mine === asked && dialog.isConnected;  // the PC may have to look through it first, and a download can't wait
      save.removeAttribute("href");
      feed.manifest(size.value, still, (text) => { if (still()) note.textContent = words_ + " " + text + "."; }).then((stream) => {
        if (!still()) return;
        note.textContent = words_ + " About " + bytes(stream.bitrate / 8 * (s || stream.seconds)) + ".";
        save.setAttribute("href", address);
      }).catch((error) => { if (still()) note.textContent = error.pc ? error.message : "The video needs a connection."; });
    };
    // in a format it has to be made first
    async function making(f, from, to, still) {
      const words_ = note.textContent, where = d.base + "/cut/" + d.drive + "/" + specOf({...recipeOf(f), start: Math.round(from * 1000) / 1000, end: Math.round(to * 1000) / 1000, muted: []}) + "/";
      save.removeAttribute("href");
      try {
        for (;;) {
          const state = await patiently(() => get(where + "state.json?make=1"), still, (text) => { if (still()) note.textContent = words_ + " " + text + "."; });
          if (!still()) return;
          if (state.problem) { note.textContent = state.problem; return; }
          note.textContent = words_ + (state.made < state.of ? " Being made: " + Math.floor(100 * state.made / state.of) + " %." : " " + bytes(state.size) + ".");
          if (state.made === state.of) return save.setAttribute("href", where + "video.mp4?download=1");
          await wait(700);
        }
      } catch (error) { if (still()) note.textContent = error instanceof Offline ? "The video needs a connection." : error.message; }
    }
    length.addEventListener("change", update);
    look.addEventListener("change", update);
    size.addEventListener("change", update);
    const dialog = el("dialog", {"aria-labelledby": "clip", onclick: (event) => { if (event.target === dialog) dialog.close(); }, onclose: () => dialog.remove()}, el("div", {class: "inside form"},
      el("h2", {id: "clip"}, "Save a video"), note, el("label", {for: "clip-length"}, "Around this moment"), length, saved.length ? [el("label", {for: "clip-format"}, "Format"), look] : null, sizes,
      el("div", {class: "actions"}, el("button", {onclick: () => dialog.close()}, "Cancel"), save)));
    save.addEventListener("click", () => { if (save.hasAttribute("href")) setTimeout(() => dialog.close(), 200); });
    document.body.append(dialog);
    update();
    dialog.showModal();
  }
  const save = el("button", {onclick: clip}, icon("down"), "Save video");

  const box = el("div", {class: "player"}, stage, slider, el("div", {class: "controls"}, play, tool("rewind", "Back 10 seconds", () => seek(position - 10, wants)),
    tool("forward", "Ahead 10 seconds", () => seek(position + 10, wants)), el("span", {class: "said"}, time, pace), speed, sound,
    el("button", {class: "tool shortcuts", "aria-label": "Keyboard shortcuts", title: "Keyboard shortcuts (?)", onclick: shortcuts}, icon("keys")), over, full),
  el("div", {class: "viewing"}, chips, layouts));
  // on a computer the quality is beside the sound, so that the layouts and one's own formats have the row for themselves
  const roomy = matchMedia("(min-width: 1000px)"), seat = () => { if (roomy.matches) sound.before(quality); else box.querySelector(".viewing").append(quality); more(); };
  // more formats than fit: the row fades at its end, and a mouse wheel moves it
  function more() { layouts.classList.toggle("more", layouts.scrollLeft + layouts.clientWidth < layouts.scrollWidth - 4); }
  layouts.addEventListener("scroll", more, {passive: true});
  layouts.addEventListener("wheel", (event) => {
    if (event.deltaX || layouts.scrollWidth <= layouts.clientWidth + 4) return;
    event.preventDefault();
    layouts.scrollLeft += event.deltaY;
  }, {passive: false});
  roomy.addEventListener("change", seat);
  seat();

  rows = marks.map((m) => el("button", {class: "row", disabled: cameras.length ? null : "", onclick: () => { seek(m.at - 3, true); box.scrollIntoView({block: "center", behavior: "smooth"}); }},
    el("i", {class: "dot " + kindColor(m.kind)}),
    el("span", {class: "grow"}, kindName(m.kind) + (m.kind === "hardBraking" && m.value ? " (" + m.value.toFixed(1) + " m/s²)" : ""),
      m.detail ? el("small", {}, m.kind === "modeChanged" ? changes(m.detail) : m.detail) : null),
    el("span", {class: "muted"}, clock(m.at))));

  const reached = () => { if (lead_() && connected) for (const view of shown()) feeds.get(view).wake(); };
  const seen = () => { if (!document.hidden && wants && lead_()?.video.paused && lead_().video.getAttribute("src")) lead_().video.play().catch(() => {}); };
  const leftFull = (event) => { if (event.key === "Escape" && box.classList.contains("filled")) full.click(); };
  if (cameras.length) {
    window.addEventListener("online", reached);
    document.addEventListener("visibilitychange", seen);
    document.addEventListener("keydown", leftFull);
    place(0);
    ground();
    requestAnimationFrame(async () => {
      if (/^format:/.test(looks.layout)) await Promise.race([asked_, wait(3000)]);
      if (box.isConnected) lay();
    });
    asked_.then(() => {
      offerFormats();
      if (box.isConnected && lead_()) lay();
    });
    patiently(() => get(d.base + "/api/story/" + d.drive), () => !left).then((answer) => {
      story = answer;
      for (const [from, to] of story.engaged) stretch(engaged, "engaged", from, to);
      box.dispatchEvent(new CustomEvent("story", {detail: story}));
      tell(position);
    }).catch(() => {});  // then without
    if ("mediaSession" in navigator && window.MediaMetadata) {
      navigator.mediaSession.metadata = new MediaMetadata({title: d.title || dated(d.time), artist: "WhiskersCloud", artwork: [{src: d.base + "/thumb/" + d.drive + ".jpg", sizes: "526x330", type: "image/jpeg"}]});
      for (const [action, act] of [["play", go], ["pause", () => { if (wants) toggle(); }], ["seekbackward", () => seek(position - 10, wants)], ["seekforward", () => seek(position + 10, wants)],
        ["seekto", (e) => seek(lead_().outside(e.seekTime), wants)]]) try { navigator.mediaSession.setActionHandler(action, act); } catch (error) { /* this browser has fewer */ }
    }
  }

  function keys(key) {
    if (!cameras.length) return false;
    const mark = key === "n" ? marks.find((m) => m.at - 3 > position + 0.5) : key === "p" ? marks.filter((m) => m.at - 3 < position - 2).pop() : null;
    if (key === " " || key === "k") toggle();
    else if (key === "ArrowLeft" || key === "ArrowRight") seek(position + (key === "ArrowLeft" ? -5 : 5), wants);
    else if (key === "j" || key === "l") seek(position + (key === "j" ? -10 : 10), wants);
    else if (key === "," || key === ".") { if (wants) toggle(); seek(position + (key === "," ? -0.05 : 0.05)); }
    else if (key === "m") sound.click();
    else if (key === "f") full.click();
    else if (key === "c") clip();
    else if (key === "v") {
      const all = [...layouts.querySelectorAll("button:not(:disabled, [hidden])")].map((b) => b.dataset.layout);
      if (all.length > 1) arrange(all[(all.indexOf(looks.layout) + 1) % all.length]);
    }
    else if (/^[123]$/.test(key)) { const view = Object.keys(VIEWS)[key - 1]; if (cameras.includes(view)) pick(view); }
    else if (key === "n" || key === "p") { if (mark) seek(mark.at - 3, wants); }
    else return false;
    return true;
  }
  return {box: cameras.length ? box : el("div", {class: "stage"}, el("p", {class: "without"}, "No video of this drive here")), save: cameras.length ? save : null, marks: rows, keys, feeds, get position() { return position; },
    stop: () => {
      left = true;
      if (follower) clearInterval(follower);
      roomy.removeEventListener("change", seat);
      window.removeEventListener("online", reached);
      document.removeEventListener("visibilitychange", seen);
      document.removeEventListener("keydown", leftFull);
      document.documentElement.classList.remove("filled");
      wants = false;
      lock?.then((l) => l?.release()).catch(() => {});
      for (const feed of feeds.values()) feed.stop();
    }};
}
