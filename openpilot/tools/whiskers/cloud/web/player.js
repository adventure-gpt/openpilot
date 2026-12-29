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

// why there is no video of a camera, for the end of a sentence
function whyNot(d, view) {
  const files = Object.keys(d.files), name = FULL[view];
  if (d.base) return files.some((f) => f.includes(name)) ? "only the original is in the archive, and this browser can't play that" : d.lacks || d.copying ? "not copied to the archive yet" : "not in the archive";
  if (files.some((f) => f.includes(name))) return "its copy is still being made";
  if (d.stripped) return "not here anymore: its room was needed";
  return files.some((f) => f.includes("camera.hevc")) ? "not recorded, or not sent yet" : "not sent by the 3X yet";
}

const QUALITY = {auto: "Auto", sd: "Data saver", hd: "HD", original: "Original"};
const chosenLooks = {layout: "single", views: ["road"], quality: "auto", muted: true};
try { Object.assign(chosenLooks, JSON.parse(localStorage.getItem("whiskers-player") || "{}")); } catch (error) { /* then as it comes */ }

function rememberLooks() {
  try { localStorage.setItem("whiskers-player", JSON.stringify(chosenLooks)); } catch (error) { /* then only while it is open */ }
}

function player(d) {
  const recorded = Object.keys(d.durations).map(Number).filter((m) => d.durations[m] > 0).sort((a, b) => a - b);
  const marks = (Array.isArray(d.record.marks) ? d.record.marks : []).map((m) => ({
    kind: m.kind, at: Number.isFinite(m.seconds) ? m.seconds : (m.segment || 0) * 60, value: m.value, detail: m.detail})).sort((a, b) => a.at - b.at);
  const total = Math.max(d.seconds, 1, ...marks.map((m) => m.at));
  const percent = (s) => Math.min(100, Math.max(0, 100 * s / total)) + "%";
  const has = (view) => Object.values((d.views || {})[view] || {}).some((n) => n > 0);
  const cameras = Object.keys(VIEWS).filter(has), looks = {...chosenLooks};
  looks.views = looks.views.filter((v) => cameras.includes(v));
  if (!looks.views.length) looks.views = cameras.slice(0, 1);
  const feeds = new Map(), tiles = new Map();
  let saved = [];  // the video formats
  const without = (f) => { const lacks = f.cameras.filter((c) => !cameras.includes(c)); return lacks.length ? ", without " + listed_(lacks) : ""; };
  const asked_ = formatList().then((answer) => { saved = answer.formats; }).catch(() => {});
  let lead = null, position = 0, dragging = false, rows = [], rate = 1, story = null, wants = false, lock = null, follower = null, told = -1, retold = 0, left = false;

  const tool = (name, label, act) => el("button", {class: "tool", "aria-label": label, title: label, onclick: act}, icon(name));
  const screen = el("div", {class: "screen"});
  const big = el("button", {class: "big", "aria-label": "Play", onclick: () => toggle()}, icon("play"));
  const trouble = el("div", {class: "trouble", hidden: ""}, el("p", {}), el("button", {onclick: () => { trouble.hidden = true; for (const f of feeds.values()) f.tries = 0; reload(); }}, "Try again"));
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
    else if (looks.layout === "single" && lead?.video.webkitEnterFullscreen && lead.video.readyState > 0) lead.video.webkitEnterFullscreen();
    else document.documentElement.classList.toggle("filled", box.classList.toggle("filled"));  // an iPhone has no full screen for more than one video
  });
  const over = floats ? tool("float", "Small window over other apps", () => { if (lead) float(lead.video, go); }) : null;
  const time = el("span", {class: "time"}), pace = el("span", {class: "pace"}), now = el("div", {class: "now"});

  // *** which cameras, and how ***

  // or in one of the video formats: then the server puts the cameras together, and it is a single video here
  const mine = () => /^format:/.test(looks.quality) && saved.find((f) => "format:" + f.id === looks.quality) || null;
  const shown = () => mine() ? [looks.quality] : looks.layout === "single" ? looks.views.slice(0, 1) : looks.views;
  const called = (view) => VIEWS[view] || saved.find((f) => "format:" + f.id === view)?.name || "Format";
  const plain = () => { if (mine()) looks.quality = chosenLooks.quality = "auto"; };  // choosing cameras by hand leaves the format
  const quality = el("select", {"aria-label": "Quality", title: "Quality", onchange: () => {
    looks.quality = chosenLooks.quality = quality.value;
    rememberLooks();
    reload();
    const lacks = mine()?.cameras.filter((c) => !cameras.includes(c)) || [];
    if (lacks.length) toast("This drive has no video from " + listed_(lacks) + " here yet, so the format shows the rest.");
  }});
  const layouts = el("div", {class: "layouts", role: "group", "aria-label": "Layout"}, Object.entries(LAYOUTS).map(([key, [name, picture]]) =>
    el("button", {class: "tool", "data-layout": key, "aria-label": name, title: name, onclick: () => arrange(key)}, icon(picture))));
  const chips = el("div", {class: "cameras", role: "group", "aria-label": "Cameras"});

  const reason = (view) => whyNot(d, view);

  function arrange(layout) {
    plain();
    looks.layout = layout;
    if (layout !== "single" && looks.views.length < 2) looks.views = [...looks.views, ...cameras.filter((v) => !looks.views.includes(v))];
    keepLooks();
    lay();
  }

  function pick(view) {
    if (mine()) { plain(); looks.views = [view]; }
    else if (looks.layout === "single") looks.views = [view];
    else if (!looks.views.includes(view)) looks.views = [...looks.views, view];
    else if (looks.views.length > 1) looks.views = looks.views.filter((v) => v !== view);
    keepLooks();
    lay();
  }

  function front(view) {  // the large one, whose sound and time count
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
      const format = saved.find((f) => "format:" + f.id === view), missing = el("span", {class: "missing", hidden: ""});
      const feed = format ? new CutFeed(d.base + "/cut/" + d.drive + "/" + specOf({...recipeOf(format), start: 0, end: 0, muted: []}) + "/", heard, d.base ? "Your PC is making this part" : "Making this part of the video") :
        new Feed(d.drive, view, heard, d.base);
      if (format) feed.view = view;
      feeds.set(view, feed);
      const v = feed.video;
      v.poster = view === "road" || format?.cameras[0] === "road" ? d.base + "/thumb/" + d.drive + ".jpg" : "";
      v.defaultPlaybackRate = rate;
      for (const event of ["play", "pause", "ended"]) v.addEventListener(event, () => { if (feed === lead) playing(event); });
      v.addEventListener("timeupdate", () => { if (feed === lead && !dragging && !v.seeking && v.readyState > 1 && feed.wanted === null) place(feed.position); });
      const name = el("button", {class: "name", onclick: (event) => { event.stopPropagation(); if (looks.layout !== "single") front(view); }}, el("span", {}, called(view)));
      const tile = el("div", {class: "tile-view", "data-view": view}, v, missing, name);
      tile.addEventListener("click", () => { if (looks.layout === "pip" && feed !== lead) front(view); else toggle(); });
      tile.addEventListener("dblclick", () => { if (looks.layout === "grid" || looks.layout === "side") { looks.views = [view, ...looks.views.filter((o) => o !== view)]; arrange("single"); } else full.click(); });
      tiles.set(view, {tile, missing, name});
    }
    return tiles.get(view);
  }

  function lay() {
    const views = shown(), at = position, small = views.length > 1 && (looks.layout !== "pip");
    for (const [view, feed] of feeds) {
      if (views.includes(view)) continue;
      feed.stop();
      feed.loaded = null;
      tiles.get(view).tile.remove();
    }
    stage.dataset.layout = views.length > 1 ? looks.layout : "single";
    const format = mine();
    stage.style.aspectRatio = format ? format.width + " / " + format.height : "";
    stage.dataset.count = views.length;
    views.forEach((view, i) => {
      const {tile, name} = tileOf(view);
      if (screen.children[i] !== tile) screen.insertBefore(tile, screen.children[i] || null);
      tile.classList.toggle("lead", i === 0);
      name.title = i ? "Make it the large one" : called(view);
    });
    lead = feeds.get(views[0]) || null;
    const wide = screen.clientWidth * Math.min(2, window.devicePixelRatio || 1);
    views.forEach((view, i) => {
      const feed = feeds.get(view), size = small ? wide / 2 : i ? wide / 3 : wide;
      if (format) {
        if (feed.loaded === view) return;
        feed.loaded = view;
        feed.playing = wants;
        return feed.load("cut", false, feed.minutes.length && feed.video.getAttribute("src") ? feed.position : at);
      }
      const there_ = d.views[view];
      let own = looks.quality === "original" && !(there_.original > 0) ? "auto" : looks.quality;
      if (own === "auto" && HEVC && view !== "road" && there_.original > there_.hd) own = "original";  // its copies aren't made yet
      const wish = own + (own === "auto" && size < 760 ? " small" : "");
      feed.small = wish.endsWith("small");
      feed.ahead = i ? 30 : 60;
      if (feed.loaded === wish) return;
      feed.loaded = wish;
      feed.playing = wants;
      feed.load(own, feed.small, feed.minutes.length || !at ? feed.video.getAttribute("src") ? feed.position : at : at);
    });
    if (follower) clearInterval(follower);
    follower = views.length > 1 ? setInterval(together, 250) : null;
    choices();
    hear();
    playing();
    if (wants && lead?.video.paused) lead.video.play().catch(() => {});
  }

  function reload() {
    for (const feed of feeds.values()) feed.loaded = null;
    lay();
  }

  function choices() {
    const format = mine(), views = format ? format.cameras : shown();
    fill(chips, Object.entries(VIEWS).map(([view, name]) => el("button", {class: "chip", "aria-pressed": String(views.includes(view)), disabled: cameras.includes(view) ? null : "",
      title: cameras.includes(view) ? name + " camera" : name + " camera: " + reason(view), onclick: () => pick(view)}, name)));
    for (const button of layouts.children) {
      button.setAttribute("aria-pressed", String(button.dataset.layout === (format ? format.layout : looks.layout)));
      button.disabled = cameras.length < 2 && button.dataset.layout !== "single";
    }
    layouts.hidden = cameras.length < 2;
    const best = views.some((v) => d.views[v]?.original > 0), hd = views.some((v) => d.views[v]?.hd > 0);
    const able = saved.filter((f) => f.cameras.some((c) => cameras.includes(c)));
    fill(quality, Object.entries(QUALITY).map(([key, name]) => el("option", {value: key, disabled: key === "original" && !best || key === "hd" && !hd ? "" : null,
      selected: key === looks.quality ? "" : null}, name)), able.length ? el("optgroup", {label: "Your formats"}, able.map((f) => el("option", {value: "format:" + f.id, disabled: f.codec === "hevc" && !HEVC ? "" : null}, f.name + without(f)))) : null);
    quality.value = mine() ? looks.quality : QUALITY[looks.quality] ? looks.quality : "auto";
  }

  function hear() {
    for (const feed of feeds.values()) feed.video.muted = looks.muted || feed !== lead;
    fill(sound, icon(looks.muted ? "mute" : "sound"));
    sound.setAttribute("aria-label", looks.muted ? "Sound on" : "Sound off");
    sound.title = (looks.muted ? "Sound on" : "Sound off") + " (M)";
  }

  // what a camera has to say
  function heard(feed, what, more) {
    const {tile, missing} = tiles.get(feed.view) || {};
    if (!tile) return;
    if (what === "busy" || what === "calm") {
      if (feed === lead) { stage.classList.toggle("busy", what === "busy"); why.textContent = what === "busy" && more || ""; }
      tile.classList.toggle("busy", what === "busy");
    } else if (what === "gone") {
      if (looks.quality === "original") {
        toast("There is no original of this one. This is the best there is.");
        return feed.load("auto", feed.small, position);
      }
      tile.classList.remove("busy");
      missing.textContent = VIEWS[feed.view] ? VIEWS[feed.view] + ": " + reason(feed.view) : "None of this format's cameras has video here";
      missing.hidden = false;
      if (feed === lead) stage.classList.remove("busy");
    } else if (what === "ready") {
      missing.hidden = true;
      trouble.hidden = true;
      if (feed === lead) ground();
      const best = feed.streams.original;
      if (best && !APPLE && !(Source && best.headers.every((h) => Source.isTypeSupported(mime(h, best.sound))))) {
        toast("This browser can't play the originals. This is the compressed copy.");
        looks.quality = "hd";
        setTimeout(reload, 0);
      }
    } else if (what === "changed") {
      if (Date.now() - retold < 10000) return heard(feed, "failed", "This part isn't here anymore.");
      retold = Date.now();
      feed.load(feed.quality, feed.small, feed.position);
    } else if (what === "failed") {
      tile.classList.remove("busy");
      if (feed !== lead) { missing.textContent = more; missing.hidden = false; return; }
      stage.classList.remove("busy");
      trouble.firstChild.textContent = more;
      trouble.hidden = false;
      playing();
    }
  }

  function together() {
    if (!lead) return;
    const s = lead.position, on = !lead.video.paused && !lead.video.seeking && lead.video.readyState > 2;
    for (const view of shown()) {
      const feed = feeds.get(view), {missing} = tiles.get(view);
      if (feed === lead || !feed.minutes.length) continue;
      const here_ = feed.inside(s, true) !== null;
      missing.hidden = here_;
      if (!here_) missing.textContent = VIEWS[view] + ": " + (!d.base && d.files[Math.floor(s / 60) + "/" + FULL[view]] ? "the copy of this minute is still being made" : reason(view));
      feed.follow(s, on, rate);
    }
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

  function ground() {  // where the camera that leads has something
    fill(bars);
    const minutes = lead?.minutes.length ? lead.minutes : recorded.map((m) => [m, m * 60, 0, d.durations[m]]);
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
    if (!lead) return place(s);
    if (lead.minutes.length) s = lead.outside(lead.inside(s) ?? 0) || s;  // over what is missing
    place(s);
    for (const view of shown()) feeds.get(view).seek(s);
    if (start) go();
  }
  function go() {  // right in the tap: later an iPhone wouldn't allow it
    wants = true;
    for (const view of shown()) {
      const feed = feeds.get(view);
      feed.playing = true;
      if (feed.video.getAttribute("src")) feed.video.play().catch(() => {});
    }
    playing();
  }
  function toggle() {
    if (!lead) return;
    if (wants && !lead.video.ended) {
      wants = false;
      for (const feed of feeds.values()) { feed.playing = false; feed.video.pause(); }
      playing();
    } else if (lead.video.ended) seek(0, true);
    else go();
  }
  async function playing(event) {
    if (event === "pause" && lead.video.getAttribute("src") && !lead.video.ended && lead.video.readyState > 2 && !lead.video.seeking) wants = false;  // a headset, or the phone itself
    if (event === "play") wants = true;
    if (event === "ended") {
      wants = false;
      const seen = lead.minutes.length, fresh = await lead.manifest(lead.quality === "auto" ? "sd" : lead.quality).catch(() => null);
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
    if (!lead || document.querySelector("dialog[open]")) return;
    const format = mine(), camera = format ? format.cameras.find((c) => cameras.includes(c)) || cameras[0] : lead.view;
    const best = d.views[camera], length = el("select", {id: "clip-length"}, [[15, "15 seconds"], [30, "30 seconds"], [60, "1 minute"], [180, "3 minutes"], [0, "The whole drive"]].map(([s, name]) =>
      el("option", {value: s, selected: s === 30 ? "" : null}, name)));
    const size = el("select", {id: "clip-quality"}, [["sd", "Small"], best.hd ? ["hd", "HD"] : null, best.original ? ["original", "Original (HEVC)"] : null].filter(Boolean).map(([key, name]) =>
      el("option", {value: key, selected: key === (format ? "" : "hd") ? "" : null}, name)), saved.length ? el("optgroup", {label: "Your formats"}, saved.map((f) =>
      el("option", {value: "format:" + f.id, selected: f === format ? "" : null}, f.name + without(f)))) : null);
    const save = el("a", {class: "button main", download: ""}, icon("down"), "Save"), at = position, note = el("p", {class: "soft"}), feed = format ? new Feed(d.drive, camera, () => {}, d.base) : lead;
    let asked = 0;
    const update = () => {
      const s = Number(length.value), from = Math.max(0, at - s / 2), to = Math.min(total, from + s);
      const as_ = saved.find((f) => "format:" + f.id === size.value);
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
    size.addEventListener("change", update);
    const dialog = el("dialog", {"aria-labelledby": "clip", onclick: (event) => { if (event.target === dialog) dialog.close(); }, onclose: () => dialog.remove()}, el("div", {class: "inside form"},
      el("h2", {id: "clip"}, "Save a video"), note, el("label", {for: "clip-length"}, "Around this moment"), length, el("label", {for: "clip-quality"}, "Quality"), size,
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
  el("div", {class: "viewing"}, chips, layouts, quality));

  rows = marks.map((m) => el("button", {class: "row", disabled: cameras.length ? null : "", onclick: () => { seek(m.at - 3, true); box.scrollIntoView({block: "center", behavior: "smooth"}); }},
    el("i", {class: "dot " + kindColor(m.kind)}),
    el("span", {class: "grow"}, kindName(m.kind) + (m.kind === "hardBraking" && m.value ? " (" + m.value.toFixed(1) + " m/s²)" : ""),
      m.detail ? el("small", {}, m.kind === "modeChanged" ? changes(m.detail) : m.detail) : null),
    el("span", {class: "muted"}, clock(m.at))));

  const reached = () => { if (lead && connected) for (const f of feeds.values()) f.pump?.(); };
  const seen = () => { if (!document.hidden && wants && lead?.video.paused && lead.video.getAttribute("src")) lead.video.play().catch(() => {}); };
  const leftFull = (event) => { if (event.key === "Escape" && box.classList.contains("filled")) full.click(); };
  if (cameras.length) {
    window.addEventListener("online", reached);
    document.addEventListener("visibilitychange", seen);
    document.addEventListener("keydown", leftFull);
    place(0);
    ground();
    requestAnimationFrame(async () => {
      if (/^format:/.test(looks.quality)) await Promise.race([asked_, wait(3000)]);
      if (box.isConnected) lay();
    });
    asked_.then(() => { if (box.isConnected && lead) choices(); });
    patiently(() => get(d.base + "/api/story/" + d.drive), () => !left).then((answer) => {
      story = answer;
      for (const [from, to] of story.engaged) stretch(engaged, "engaged", from, to);
      box.dispatchEvent(new CustomEvent("story", {detail: story}));
      tell(position);
    }).catch(() => {});  // then without
    if ("mediaSession" in navigator && window.MediaMetadata) {
      navigator.mediaSession.metadata = new MediaMetadata({title: d.title || dated(d.time), artist: "WhiskersCloud", artwork: [{src: d.base + "/thumb/" + d.drive + ".jpg", sizes: "526x330", type: "image/jpeg"}]});
      for (const [action, act] of [["play", go], ["pause", () => { if (wants) toggle(); }], ["seekbackward", () => seek(position - 10, wants)], ["seekforward", () => seek(position + 10, wants)],
        ["seekto", (e) => seek(lead.outside(e.seekTime), wants)]]) try { navigator.mediaSession.setActionHandler(action, act); } catch (error) { /* this browser has fewer */ }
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
    else if (key === "v") { if (cameras.length > 1) arrange(Object.keys(LAYOUTS)[(Object.keys(LAYOUTS).indexOf(looks.layout) + 1) % 4]); }
    else if (/^[123]$/.test(key)) { const view = Object.keys(VIEWS)[key - 1]; if (cameras.includes(view)) pick(view); }
    else if (key === "n" || key === "p") { if (mark) seek(mark.at - 3, wants); }
    else return false;
    return true;
  }
  return {box: cameras.length ? box : el("div", {class: "stage"}, el("p", {class: "without"}, "No video of this drive here")), save: cameras.length ? save : null, marks: rows, keys, feeds, get position() { return position; },
    stop: () => {
      left = true;
      if (follower) clearInterval(follower);
      window.removeEventListener("online", reached);
      document.removeEventListener("visibilitychange", seen);
      document.removeEventListener("keydown", leftFull);
      document.documentElement.classList.remove("filled");
      wants = false;
      lock?.then((l) => l?.release()).catch(() => {});
      for (const feed of feeds.values()) feed.stop();
    }};
}
