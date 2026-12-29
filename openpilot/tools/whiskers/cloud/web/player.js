"use strict";
// A drive as one video: every camera that recorded it, in step on one line. app.js has the words, the icons and el().
//
// The server cuts the minutes into pieces of six seconds on one timeline (media.py). Apple's browsers play those as HLS by themselves. For the others the
// pieces are fetched here, ahead of time, and put into a MediaSource. A browser that can do neither gets one MP4 of the whole drive.
// "Seconds of the drive" run on through minutes that are missing; a video's own time doesn't. Feed.inside() and Feed.outside() go between them.

const VIEWS = {road: "Road", wide: "Wide", cabin: "Cabin"};
const FULL = {road: "fcamera.hevc", wide: "ecamera.hevc", cabin: "dcamera.hevc"};
const LAYOUTS = {single: ["One camera", "single"], pip: ["Small beside large", "pip"], side: ["Side by side", "side"], grid: ["Grid", "grid"]};
const QUALITY = {auto: "Auto", sd: "Data saver", hd: "HD", original: "Original"};
const APPLE = /^Apple/.test(navigator.vendor || "") && Boolean(document.createElement("video").canPlayType("application/vnd.apple.mpegurl"));
const Source = window.MediaSource || window.ManagedMediaSource;
const HEVC = APPLE || Boolean(Source?.isTypeSupported('video/mp4; codecs="hvc1.1.6.L150.B0,mp4a.40.2"'));  // the originals
const net = {rate: 0};  // bits a second, as measured with the pieces
const chosenLooks = {layout: "single", views: ["road"], quality: "auto", muted: true};
try { Object.assign(chosenLooks, JSON.parse(localStorage.getItem("whiskers-player") || "{}")); } catch (error) { /* then as it comes */ }

function rememberLooks() {
  try { localStorage.setItem("whiskers-player", JSON.stringify(chosenLooks)); } catch (error) { /* then only while it is open */ }
}

const mime = (header, sound) => 'video/mp4; codecs="' + [header.codec, sound].filter(Boolean).join(",") + '"';

// one camera: a video element, and what feeds it
class Feed {
  constructor(drive, view, say, root) {
    this.drive = drive;
    this.root = root;  // nothing, or /archive for what is on the PC
    this.view = view;
    this.say = say;  // (feed, "ready", "busy", "calm", "failed", "gone" or "changed", why)
    this.base = root + "/play/" + drive + "/";
    this.video = el("video", {playsinline: "", preload: "auto", tabindex: "-1", disableremoteplayback: APPLE ? null : ""});
    this.video.muted = true;
    this.minutes = [];
    this.streams = {};
    this.turn = 0;
    this.tries = 0;
    this.wanted = null;
    this.synced = 0;
    this.lag = 0.15;
    const v = this.video;
    // an iPhone gets no pictures before somebody taps Play, so until then there is nothing to wait for
    const ready = () => APPLE && !this.playing && !this.shown && v.readyState > 0;
    for (const event of ["waiting", "seeking"]) v.addEventListener(event, () => this.say(this, ready() ? "calm" : "busy"));
    for (const event of ["playing", "canplay", "seeked", "loadeddata"]) v.addEventListener(event, () => { this.shown = true; this.tries = 0; this.say(this, "calm"); });
    v.addEventListener("loadedmetadata", () => { if (ready()) this.say(this, "calm"); });
    for (const event of ["seeking", "timeupdate", "waiting"]) v.addEventListener(event, () => this.pump?.());
    v.addEventListener("error", () => { if (v.getAttribute("src")) this.broken(); });
  }

  inside(s, strict) {
    let near = null;
    for (const [, begin, at, length] of this.minutes) {
      if (s < begin - 0.01) return strict ? null : at;
      if (s < begin + length) return at + Math.max(0, s - begin);
      near = at + length - 0.06;
    }
    return strict ? null : near;
  }

  outside(t) {
    let found = 0;
    for (const [, begin, at, length] of this.minutes) {
      if (t < at) break;
      found = begin + Math.min(length, t - at);
    }
    return found;
  }

  get position() { return this.wanted ?? this.outside(this.video.currentTime); }

  manifest(quality, still, say) {
    const mine = this.turn;
    return patiently(async () => {
      const {ok, status, answer} = await reach(this.base + this.view + "/" + quality + ".json");
      if (!ok) throw refusal(status, answer);
      return answer;
    }, still || (() => mine === this.turn), say || ((text) => { if (mine === this.turn) this.say(this, "busy", text); }));
  }

  // quality: auto, sd, hd or original. small: the picture is so small that more than "sd" can't be seen
  async load(quality, small, at) {
    const mine = ++this.turn;
    this.stop(true);
    this.quality = quality;
    this.wanted = at;
    this.shown = false;
    this.say(this, "busy");
    const names = quality === "auto" ? (small ? ["sd"] : ["sd", "hd"]) : [quality];
    let streams;
    try {
      streams = await Promise.all(names.map((name) => this.manifest(name)));
    } catch (error) {
      if (mine === this.turn) this.say(this, "failed", error instanceof Offline ? "The video needs a connection." : error.message);
      return;
    }
    if (mine !== this.turn) return;
    this.streams = Object.fromEntries(names.map((name, i) => [name, streams[i]]));
    const first = streams.find((s) => s.pieces.length);
    this.minutes = first ? first.minutes : [];
    if (!first) return this.say(this, "gone");
    this.say(this, "ready");
    const playable = Source && streams.every((s) => s.headers.every((h) => Source.isTypeSupported(mime(h, s.sound))));
    if (APPLE && this.tries < 3) this.native(names.length > 1 ? "master" : names[0]);
    else if (playable && !APPLE) this.engine();
    else this.whole(names[names.length - 1]);
    if (this.playing) this.video.play().catch(() => {});
  }

  settle() {  // where it should be, once the browser knows how long the video is
    const v = this.video, mine = this.turn;
    v.addEventListener("loadedmetadata", () => {
      if (mine !== this.turn) return;
      const to = this.inside(this.wanted ?? 0);
      if (to) v.currentTime = to;
      this.wanted = null;
      v.playbackRate = v.defaultPlaybackRate;
    }, {once: true});
  }

  native(name) {
    this.settle();
    this.video.src = this.base + this.view + "/" + name + ".m3u8";
  }

  whole(name) {
    this.settle();
    this.video.src = this.root + "/save/" + this.drive + ".mp4?view=" + this.view + "&quality=" + name;
  }

  engine() {
    const media = new Source(), v = this.video, mine = this.turn, alive = () => mine === this.turn;
    const all = Object.entries(this.streams), first = all[0][1], sound = first.sound;
    let buffer = null, header = null, going = null, timer = null, spare = 1, failures = 0, taken = {}, ended = false;
    this.settle();
    v.src = URL.createObjectURL(media);
    const url = v.src;

    const idle = () => new Promise((done) => buffer.updating ? buffer.addEventListener("updateend", done, {once: true}) : done());
    const until = (t) => {
      for (let i = 0; i < v.buffered.length; i++) if (v.buffered.start(i) <= t + 0.12 && t < v.buffered.end(i) + 0.02) return v.buffered.end(i);
      return t;
    };
    const place = () => this.wanted === null ? v.currentTime : this.inside(this.wanted) || 0;
    const pick = () => {
      if (all.length < 2 || !all[1][1].pieces.length) return all[0];
      const [low, high] = all, ahead = until(place()) - place();
      return net.rate > high[1].bitrate * (ahead > 15 ? 1.3 : 2) ? high : low;
    };
    const room = async (t) => {  // what was seen half a minute ago goes
      await idle();
      if (v.buffered.length && v.buffered.start(0) < t - 40) { buffer.remove(0, t - 30); await idle(); }
    };

    async function append(data) {
      for (let i = 0; ; i++) {
        await idle();
        try {
          buffer.appendBuffer(data);
          return await idle();
        } catch (error) {
          if (error.name !== "QuotaExceededError" || i > 3) throw error;
          spare = Math.max(0.2, spare / 2);
          const t = v.currentTime;
          if (v.buffered.length && v.buffered.start(0) < t - 5) buffer.remove(0, t - 5);
          else if (v.buffered.length && v.buffered.end(v.buffered.length - 1) > t + 15) buffer.remove(t + 15, Infinity);
          else await wait(1000);
        }
      }
    }

    const load = async (path, stop) => {
      const response = await fetch(this.base + path, {signal: stop.signal});
      if (response.status === 401) return signIn();
      if (!response.ok) throw Object.assign(new Error("The server said " + response.status + "."), {status: response.status});
      return response.arrayBuffer();
    };

    this.pump = async () => {
      if (!alive() || !buffer || media.readyState === "closed") return;
      const t = place();
      if (going) {
        if (t >= going.from - 1 && t <= going.to + 90 || until(t) > t + 1) return;
        going.stop.abort();  // somebody jumped elsewhere: what is under way is of no use
        return;
      }
      const [name, stream] = pick(), limit = spare * Math.min(this.ahead || 60, 4.5e8 / Math.max(1, stream.bitrate));
      let from = until(t);
      const here_ = stream.pieces.findLast?.((p) => p[0] <= t + 0.01);
      if (v.paused && here_ && name === "hd" && taken[Math.round(here_[0])] === "sd" && t - here_[0] < 5.9) from = t;  // nobody has seen it yet: take the better one
      if (from - t >= limit) return;
      // where this camera has nothing more, its last piece opens the video: a video that ends before it began is broken for good
      const piece = stream.pieces.find((p) => p[0] + p[1] > from + 0.06) || (header === null ? stream.pieces[stream.pieces.length - 1] : null);
      if (!piece) {
        if (!ended && media.readyState === "open" && !buffer.updating) { ended = true; try { media.endOfStream(); } catch (error) { /* it is being filled again */ } }
        return;
      }
      ended = false;
      const stop = new AbortController(), began = performance.now();
      going = {from: piece[0], to: piece[0] + piece[1], stop};
      timer = setTimeout(() => stop.abort(), 30000);
      let next = 0;
      try {
        const kind = stream.headers[piece[3]], wantedHeader = name + kind.url;
        const [head, data] = await Promise.all([header === wantedHeader ? null : load(kind.url, stop), load(piece[2], stop)]);
        const seconds = (performance.now() - began) / 1000, rate = 8 * data.byteLength / Math.max(0.01, seconds);
        net.rate = net.rate ? 0.6 * net.rate + 0.4 * rate : rate;
        if (!alive() || media.readyState === "closed") return;
        await room(v.currentTime);
        if (head) {
          if (buffer.changeType) buffer.changeType(mime(kind, sound));
          await append(head);
          header = wantedHeader;
        }
        await append(data);
        taken[Math.round(piece[0])] = name;
        failures = 0;
        if (!alive()) return;
        if (this.stuck) { this.stuck = false; this.say(this, "calm"); }
      } catch (error) {
        if (!alive()) return;
        if (error.status === 404) return this.say(this, "changed");  // its room was needed meanwhile: ask what there is now
        if (error.name === "InvalidStateError") return;  // the video itself failed, and says so
        if (error.name !== "AbortError" || until(place()) - place() < 1) failures++;
        if (failures > 2 && until(place()) - place() < 0.5) {
          this.stuck = true;
          this.say(this, "busy", this.root ? "Waiting for your PC" : "Waiting for the connection");
        }
        next = Math.min(8000, 300 * 2 ** failures);
      } finally {
        clearTimeout(timer);
        going = null;
        if (alive()) setTimeout(() => this.pump?.(), next);
      }
    };

    media.addEventListener("sourceopen", async () => {
      URL.revokeObjectURL(url);
      if (!alive() || buffer) return;
      try {
        media.duration = first.seconds;
        buffer = media.addSourceBuffer(mime(first.headers[0], sound));
        this.pump();
      } catch (error) {
        this.whole(all[0][0]);
      }
    });
    this.end = () => { going?.stop.abort(); clearTimeout(timer); };
  }

  broken() {
    const at = this.position;
    this.tries++;
    if (this.tries > 5) return this.say(this, "failed", connected ? "The video can't be played right now." : "The video needs a connection.");
    const mine = this.turn;
    setTimeout(() => { if (mine === this.turn) this.load(this.tries > 1 && this.quality === "original" ? "hd" : this.quality, this.small, at); }, 400 * this.tries);
  }

  seek(s) {
    const to = this.inside(s);
    if (to === null) return;
    if (this.video.readyState < 1 || this.wanted !== null) { this.wanted = s; this.pump?.(); }
    else this.video.currentTime = to;
  }

  // stays with the one that leads: a little faster or slower, and a jump if it is far off
  follow(s, playing, rate) {
    const v = this.video, to = this.inside(s, true);
    this.playing = playing && to !== null;
    if (to === null || this.wanted !== null || v.readyState < 1) { if (to === null && !v.paused) v.pause(); else if (this.wanted !== null) this.wanted = s; return; }
    const off = to - v.currentTime;
    if (!playing) {
      if (!v.paused) v.pause();
      if (Math.abs(off) > 0.03 && !v.seeking) v.currentTime = to;
      return;
    }
    if (v.paused) v.play().catch(() => {});
    if (v.seeking) return;
    if (this.jumped && v.readyState > 2) { this.lag = Math.min(1.5, Math.max(0, this.lag + 0.7 * off / rate)); this.jumped = false; }
    if (Math.abs(off) > 0.4) {
      if (performance.now() - this.synced < 1500) return;
      this.synced = performance.now();
      this.jumped = true;
      v.currentTime = Math.min(to + this.lag * rate, v.duration || Infinity);
    } else {
      const wanted = Math.abs(off) < 0.025 ? rate : rate * (1 + Math.max(-0.12, Math.min(0.12, off * 0.6)));
      if (Math.abs(v.playbackRate - wanted) > 0.004) v.playbackRate = wanted;
    }
  }

  stop(quiet) {
    this.end?.();
    this.end = this.pump = null;
    if (!quiet) { this.turn++; this.playing = false; }
    if (!this.video.getAttribute("src")) return;
    this.video.pause();
    this.video.removeAttribute("src");
    this.video.load();
  }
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
  const time = el("span", {class: "time"}), pace = el("span", {class: "pace"}), now = el("div", {class: "now"});

  // *** which cameras, and how ***

  const shown = () => looks.layout === "single" ? looks.views.slice(0, 1) : looks.views;
  const quality = el("select", {"aria-label": "Quality", title: "Quality", onchange: () => {
    looks.quality = chosenLooks.quality = quality.value;
    rememberLooks();
    reload();
  }});
  const layouts = el("div", {class: "layouts", role: "group", "aria-label": "Layout"}, Object.entries(LAYOUTS).map(([key, [name, picture]]) =>
    el("button", {class: "tool", "data-layout": key, "aria-label": name, title: name, onclick: () => arrange(key)}, icon(picture))));
  const chips = el("div", {class: "cameras", role: "group", "aria-label": "Cameras"});

  function reason(view) {
    const files = Object.keys(d.files), name = FULL[view];
    if (d.base) return files.some((f) => f.includes(name)) ? "only the original is in the archive, and this browser can't play that" : d.lacks || d.copying ? "not copied to the archive yet" : "not in the archive";
    if (files.some((f) => f.includes(name))) return "its copy is still being made";
    if (d.stripped && !files.some((f) => f.includes(name))) return "not here anymore: its room was needed";
    return files.some((f) => f.includes("camera.hevc")) ? "not recorded, or not sent yet" : "not sent by the 3X";
  }

  function arrange(layout) {
    looks.layout = layout;
    if (layout !== "single" && looks.views.length < 2) looks.views = [...looks.views, ...cameras.filter((v) => !looks.views.includes(v))];
    keepLooks();
    lay();
  }

  function pick(view) {
    if (looks.layout === "single") looks.views = [view];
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
      const feed = new Feed(d.drive, view, heard, d.base), missing = el("span", {class: "missing", hidden: ""});
      feeds.set(view, feed);
      const v = feed.video;
      v.poster = view === "road" ? d.base + "/thumb/" + d.drive + ".jpg" : "";
      v.defaultPlaybackRate = rate;
      for (const event of ["play", "pause", "ended"]) v.addEventListener(event, () => { if (feed === lead) playing(event); });
      v.addEventListener("timeupdate", () => { if (feed === lead && !dragging && !v.seeking && v.readyState > 1 && feed.wanted === null) place(feed.position); });
      const name = el("button", {class: "name", onclick: (event) => { event.stopPropagation(); if (looks.layout !== "single") front(view); }}, el("span", {}, VIEWS[view]));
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
    stage.dataset.count = views.length;
    views.forEach((view, i) => {
      const {tile, name} = tileOf(view);
      if (screen.children[i] !== tile) screen.insertBefore(tile, screen.children[i] || null);
      tile.classList.toggle("lead", i === 0);
      name.title = i ? "Make it the large one" : VIEWS[view];
    });
    lead = feeds.get(views[0]) || null;
    const wide = screen.clientWidth * Math.min(2, window.devicePixelRatio || 1);
    views.forEach((view, i) => {
      const feed = feeds.get(view), size = small ? wide / 2 : i ? wide / 3 : wide;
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
    fill(chips, Object.entries(VIEWS).map(([view, name]) => el("button", {class: "chip", "aria-pressed": String(shown().includes(view)), disabled: cameras.includes(view) ? null : "",
      title: cameras.includes(view) ? name + " camera" : name + " camera: " + reason(view), onclick: () => pick(view)}, name)));
    for (const button of layouts.children) {
      button.setAttribute("aria-pressed", String(button.dataset.layout === looks.layout));
      button.disabled = cameras.length < 2 && button.dataset.layout !== "single";
    }
    layouts.hidden = cameras.length < 2;
    const best = shown().some((v) => d.views[v].original > 0), hd = shown().some((v) => d.views[v].hd > 0);
    fill(quality, Object.entries(QUALITY).map(([key, name]) => el("option", {value: key, disabled: key === "original" && !best || key === "hd" && !hd ? "" : null,
      selected: key === looks.quality ? "" : null}, name)));
    quality.value = looks.quality;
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
      missing.textContent = VIEWS[feed.view] + ": " + reason(feed.view);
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
  slider.addEventListener("pointerdown", (event) => { dragging = true; slider.setPointerCapture(event.pointerId); place(under(event)); peek(event); });
  slider.addEventListener("pointermove", (event) => {
    if (dragging) place(under(event));
    if (dragging || event.pointerType === "mouse") peek(event);
  });
  slider.addEventListener("pointercancel", () => { dragging = false; bubble.hidden = true; });
  slider.addEventListener("pointerup", (event) => {
    if (!dragging) return;
    dragging = false;
    if (event.pointerType !== "mouse") bubble.hidden = true;
    const s = under(event), near = closest(s);
    seek(near ? near.at - 3 : s, true);
  });
  slider.addEventListener("keydown", (event) => {
    const step = {ArrowLeft: -5, ArrowRight: 5, PageDown: -60, PageUp: 60, Home: -total, End: total}[event.key];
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
    const best = d.views[lead.view], length = el("select", {id: "clip-length"}, [[15, "15 seconds"], [30, "30 seconds"], [60, "1 minute"], [180, "3 minutes"], [0, "The whole drive"]].map(([s, name]) =>
      el("option", {value: s, selected: s === 30 ? "" : null}, name)));
    const size = el("select", {id: "clip-quality"}, [["sd", "Small"], best.hd ? ["hd", "HD"] : null, best.original ? ["original", "Original (HEVC)"] : null].filter(Boolean).map(([key, name]) =>
      el("option", {value: key, selected: key === "hd" ? "" : null}, name)));
    const save = el("a", {class: "button main", download: ""}, icon("down"), "Save"), at = position, note = el("p", {class: "soft"}), feed = lead;
    let asked = 0;
    const update = () => {
      const s = Number(length.value), from = Math.max(0, at - s / 2), to = Math.min(total, from + s);
      note.textContent = VIEWS[lead.view] + " camera, " + (s ? "from " + clock(from) + " to " + clock(to) : "all " + clock(total)) + ", as an MP4 with sound.";
      const mine = ++asked, address = d.base + "/save/" + d.drive + ".mp4?download=1&view=" + lead.view + "&quality=" + size.value + (s ? "&from=" + from.toFixed(1) + "&to=" + to.toFixed(1) : "");
      if (!d.base) return save.setAttribute("href", address);
      const words_ = note.textContent, still = () => mine === asked && dialog.isConnected;  // the PC may have to look through it first, and a download can't wait
      save.removeAttribute("href");
      feed.manifest(size.value, still, (text) => { if (still()) note.textContent = words_ + " " + text + "."; }).then((stream) => {
        if (!still()) return;
        note.textContent = words_ + " About " + bytes(stream.bitrate / 8 * (s || stream.seconds)) + ".";
        save.setAttribute("href", address);
      }).catch((error) => { if (still()) note.textContent = error.pc ? error.message : "The video needs a connection."; });
    };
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
    el("button", {class: "tool shortcuts", "aria-label": "Keyboard shortcuts", title: "Keyboard shortcuts (?)", onclick: shortcuts}, icon("keys")), full),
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
    requestAnimationFrame(() => { if (box.isConnected) lay(); });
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
  return {box: cameras.length ? box : el("div", {class: "stage"}, el("p", {class: "without"}, "No video of this drive here")), save: cameras.length ? save : null, marks: rows, keys, feeds,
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
