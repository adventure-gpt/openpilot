"use strict";
// The video formats: which cameras, how they are arranged, size, quality, codec, pictures a second, sound. What is set here is seen at once on a real drive,
// and a moment later as the video that the server really makes of it.

const ARRANGED = {single: ["One camera", "single"], pip: ["Picture in picture", "pip"], side: ["Side by side", "side"], stack: ["Stacked", "stack"], grid: ["Large on top", "large"]};
const SHAPES = {  // width to height, and the widths on offer
  camera: ["As recorded", 16 / 10, [1920, 1280, 960, 640]], wide: ["Wide, 16:9", 16 / 9, [1920, 1280, 854, 640]], tall: ["Upright, 9:16", 9 / 16, [1080, 720, 540, 360]],
  square: ["Square", 1, [1080, 720, 480]], beside: ["Two side by side", 32 / 10, [2560, 1920, 1280]], below: ["Two stacked", 16 / 20, [1080, 720, 480]],
};
const BEST = 18, WORST = 36;
const CORNERS = {"top-left": "Top left", "top-right": "Top right", "bottom-left": "Bottom left", "bottom-right": "Bottom right"};
const PLAIN = {layout: "single", cameras: ["road"], width: 1280, height: 800, fps: 20, codec: "h264", quality: 24, kbps: 0, fit: "fill", corner: "bottom-right", inset: 28, sound: true};

const even = (n) => Math.floor(Math.floor(n) / 2) * 2;
const recipeOf = (f) => Object.fromEntries(Object.keys(PLAIN).map((key) => [key, Array.isArray(f[key]) ? [...f[key]] : f[key] ?? PLAIN[key]]));
const specOf = (value) => b64(new TextEncoder().encode(JSON.stringify(value)));

// where each camera's picture goes, as cut.py works it out: a test compares them
function tilesOf({width, height, cameras, layout, inset, corner}) {
  const n = cameras.length;
  if (n === 1 || layout === "single") return [[cameras[0], 0, 0, width, height]];
  if (layout === "side" || layout === "stack") {
    const whole = layout === "side" ? width : height, edges = [...cameras.map((_, i) => even(whole * i / n)), whole];
    return cameras.map((c, i) => layout === "side" ? [c, edges[i], 0, edges[i + 1] - edges[i], height] : [c, 0, edges[i], width, edges[i + 1] - edges[i]]);
  }
  if (layout === "grid") {
    const top = even(height * 2 / 3), edges = [...cameras.slice(1).map((_, i) => even(width * i / (n - 1))), width];
    return [[cameras[0], 0, 0, width, top], ...cameras.slice(1).map((c, i) => [c, edges[i], top, edges[i + 1] - edges[i], height - top])];
  }
  const wide = even(width * inset / 100), high = Math.min(even(wide * 1208 / 1928), even(height * 45 / 100)), margin = even(Math.min(width, height) * 2 / 100);
  const [down, across] = corner.split("-"), y = down === "top" ? margin : even(height - high - margin), ends = {left: margin, right: even(width - wide - margin)};
  return [[cameras[0], 0, 0, width, height], ...cameras.slice(1).map((c, i) => [c, ends[i ? across === "right" ? "left" : "right" : across], y, wide, high])];
}

// about how many bits a second, as cut.py guesses it before anything was made
function rateOf(f) {
  if (f.kbps) return 1000 * f.kbps;
  const area = f.width * f.height;
  return Math.round(area * f.fps * 0.085 * 2 ** ((23 - f.quality) / 6) * (1024000 / area) ** 0.2 * (20 / f.fps) ** 0.4 * (f.codec === "hevc" ? 0.75 : 1));
}

const seenBy = (cameras) => cameras.map((c) => VIEWS[c]).join(", ");
const inWords = (f) => [f.width + " × " + f.height, seenBy(f.cameras), f.codec === "hevc" ? "HEVC" : "H.264", f.fps === 20 ? null : f.fps + " pictures a second", f.sound ? "sound" : "no sound"].filter(Boolean).join(" · ");
const perMinute = (f) => "about " + bytes((rateOf(f) + (f.sound ? 32000 : 0)) * 60 / 8) + " a minute";
const playsHevc = () => HEVC;

// a small drawing of an arrangement. lacks: cameras that a drive has nothing from
function sketch(f, lacks = [], most = [96, 60]) {
  const box = el("span", {class: "sketch", "aria-hidden": "true"}), scale = Math.min(most[0] / f.width, most[1] / f.height);
  const inner = el("span", {}, tilesOf(f).map(([camera, x, y, w, h]) => {
    const tile = el("i", {class: "of-" + camera + (lacks.includes(camera) ? " lacking" : "")});
    Object.assign(tile.style, {left: 100 * x / f.width + "%", top: 100 * y / f.height + "%", width: 100 * w / f.width + "%", height: 100 * h / f.height + "%"});
    return tile;
  }));
  Object.assign(inner.style, {width: f.width * scale + "px", height: f.height * scale + "px"});
  box.append(inner);
  return box;
}

// *** what is kept on the server ***

const FORMATS = "/api/formats";
async function formatList() {
  try {
    return await get(FORMATS);
  } catch (error) {
    const known = memory.get(FORMATS) || await remembered(FORMATS);
    if (known) return known.answer;
    throw error;
  }
}
function learnFormats(answer) {
  memory.set(FORMATS, {at: Date.now(), answer});
  remember(FORMATS, answer);
  return answer;
}

// *** a drive's cameras, arranged as a format says, while somebody is still choosing: nothing is made for it ***

class Board {
  constructor(d, say) {
    this.d = d;
    this.say = say || (() => {});
    this.feeds = new Map();
    this.ensemble = new Ensemble(() => this.hear());
    this.position = 0;
    this.wants = false;
    this.rate = 1;
    this.why = el("span", {class: "why", role: "status"});
    this.inner = el("div", {class: "board"});
    this.box = el("div", {class: "stage", "data-layout": "board"}, this.inner, el("i", {class: "spinner"}), this.why);
    this.timer = setInterval(() => this.together(), 250);
  }

  has(camera) { return Object.values((this.d.views || {})[camera] || {}).some((n) => n > 0); }
  get lead() { return this.ensemble.lead; }  // the one whose time and sound count

  arrange(recipe) {
    this.recipe = recipe;
    const cameras = recipe.cameras.filter((c) => this.has(c)), shown = cameras.length ? {...recipe, cameras} : recipe, tiles = tilesOf(shown);
    const wide = Math.max(200, this.inner.clientWidth || this.box.clientWidth || 600) * Math.min(2, devicePixelRatio || 1);
    this.box.style.aspectRatio = this.inner.style.aspectRatio = recipe.width + " / " + recipe.height;
    this.inner.style.setProperty("--ratio", recipe.width / recipe.height);
    this.inner.dataset.fit = recipe.fit;
    for (const [camera, feed] of this.feeds) {
      if (tiles.some(([c]) => c === camera)) continue;
      feed.stop();
      feed.tile.remove();
      this.feeds.delete(camera);
    }
    tiles.forEach(([camera, x, y, w, h], i) => {
      let feed = this.feeds.get(camera);
      const fresh = !feed;
      if (fresh) {
        feed = new Feed(this.d.drive, camera, (from, what, more) => this.heard(from, what, more), this.d.base);
        feed.peeks = true;
        feed.missing = el("span", {class: "missing", hidden: ""});
        feed.tile = el("div", {class: "tile-view"}, feed.video, feed.missing);
        const v = feed.video;
        if (camera === "road") v.poster = this.d.base + "/thumb/" + this.d.drive + ".jpg";
        v.addEventListener("timeupdate", () => { if (feed === this.lead && !v.seeking && v.readyState > 1 && feed.wanted === null) this.at(this.ensemble.now()); });
        v.addEventListener("ended", () => { if (feed === this.lead && !(this.wants && this.ensemble.over())) this.pause(); });
        this.feeds.set(camera, feed);
      }
      Object.assign(feed.tile.style, {left: 100 * x / recipe.width + "%", top: 100 * y / recipe.height + "%", width: 100 * w / recipe.width + "%", height: 100 * h / recipe.height + "%", zIndex: i});
      if (this.inner.children[i] !== feed.tile) this.inner.insertBefore(feed.tile, this.inner.children[i] || null);
      const small = wide * w / recipe.width < 760, there_ = (this.d.views || {})[camera] || {};
      if (feed.wish !== small) {
        feed.wish = small;
        feed.ahead = 20;
        feed.any = minutesOf(there_);
        feed.playing = this.wants;
        feed.missing.hidden = this.has(camera);
        feed.missing.textContent = "No video from the " + VIEWS[camera].toLowerCase() + " camera in this drive";
        if (this.has(camera)) feed.load("auto", small, this.position);
        else feed.none = true;
      }
    });
    this.ensemble.show(tiles.map(([camera]) => this.feeds.get(camera)), this.position);
    this.hear();
  }

  heard(feed, what, more) {
    if (what === "peeked") return this.hear();
    if (what === "ready") feed.missing.hidden = true;
    if (what === "changed") return feed.load(feed.quality, feed.small, feed.position);
    if (what === "failed" || what === "gone") {
      feed.missing.textContent = what === "gone" ? VIEWS[feed.view] + ": " + whyNot(this.d, feed.view, this.position) : more;
      feed.missing.hidden = false;
    }
    if (["ready", "failed", "gone"].includes(what)) this.ensemble.learned();
    if (feed !== this.lead) return;
    this.box.classList.toggle("busy", what === "busy");
    this.why.textContent = what === "busy" && more || "";
  }

  at(s) {
    this.position = s;
    this.say("moved", s);
  }

  together() {
    for (const feed of this.feeds.values()) {
      if (!feed.minutes.length || feed.wanted !== null && feed !== this.lead) continue;
      const gap = !feed.has(this.position) && this.position < this.d.seconds - 1;
      if (gap) feed.missing.textContent = VIEWS[feed.view] + ": " + whyNot(this.d, feed.view, this.position);
      feed.missing.hidden = !gap;
    }
    this.ensemble.together(this.rate);
  }

  // where it lands: a minute that wasn't recorded can't be shown
  seek(s) {
    s = this.ensemble.landing(s) ?? (this.d.durations[Math.floor(s / 60)] > s % 60 ? s : Math.min(s, Math.max(0, this.ensemble.end - 0.06)));
    this.position = s;
    this.ensemble.seek(s);
    return s;
  }

  hear() { for (const feed of this.feeds.values()) feed.video.muted = feed.peeking !== null || this.silent || feed !== this.lead || !this.recipe?.sound; }

  play() {
    this.wants = true;
    for (const feed of this.feeds.values()) feed.peeking = null;
    this.hear();
    for (const feed of this.feeds.values()) {
      feed.playing = true;
      if (feed.video.getAttribute("src")) feed.video.play().catch(() => {});
    }
    this.say("playing", true);
  }
  pause() {
    this.wants = false;
    for (const feed of this.feeds.values()) { feed.playing = false; if (feed.peeking === null) feed.video.pause(); }
    this.say("playing", false);
  }

  stop() {
    clearInterval(this.timer);
    this.pause();
    for (const feed of this.feeds.values()) feed.stop();
  }
}

// *** the controls of a format ***

// f: what is changed in place. changed(): it was. views: how many minutes a drive has of each camera, to say which ones are missing in it. inEditor: the
// sound is chosen elsewhere, and size and quality are put away
function controls(f, changed, {views, inEditor} = {}) {
  const front = el("div", {class: "controls-of"}), rest = el("div", {class: "controls-of"}), box = el("div", {}, front, rest), missing = (camera) => views && !Object.values(views[camera] || {}).some((n) => n > 0);
  const press = (on, act, ...inside) => el("button", {type: "button", class: "choice", "aria-pressed": String(on), onclick: () => { act(); draw(); changed(); }}, inside);
  const field = (title, more, ...inside) => el("div", {class: "field"}, el("div", {class: "field-title"}, el("h3", {}, title), more ? el("span", {class: "muted"}, more) : null), inside);
  const shapeOf = () => Object.keys(SHAPES).find((key) => Math.abs(SHAPES[key][1] - f.width / f.height) < 0.012) || "own";
  let shape = shapeOf(), own = shape === "own" || !SHAPES[shape][2].includes(f.width), byRate = f.kbps > 0;

  function resize(ratio, width) {
    let height = even(width / ratio);
    while (width * height > 1920 * 1200) { width = even(width * 0.95); height = even(width / ratio); }
    Object.assign(f, {width, height});
  }

  function toggle(camera) {
    if (f.layout === "single") f.cameras = [camera];
    else if (!f.cameras.includes(camera)) f.cameras.push(camera);
    else if (f.cameras.length > 1) f.cameras = f.cameras.filter((c) => c !== camera);
    if (f.cameras.length < 2 && f.layout !== "single") f.layout = "single";
  }

  function layout(key) {
    f.layout = key;
    if (key === "single") f.cameras = f.cameras.slice(0, 1);
    else if (f.cameras.length < 2) f.cameras.push(...Object.keys(VIEWS).filter((c) => !f.cameras.includes(c) && !missing(c)).slice(0, key === "side" || key === "stack" ? 1 : 2));
    if (f.cameras.length < 2 && key !== "single") f.cameras.push(Object.keys(VIEWS).find((c) => !f.cameras.includes(c)));
  }

  const slide = (name, value, low, high, act, ends) => {
    const input = el("input", {type: "range", min: low, max: high, value, "aria-label": name, oninput: () => { act(Number(input.value)); changed(); }, onchange: () => draw()});
    return el("div", {class: "slide"}, el("span", {class: "muted"}, ends[0]), input, el("span", {class: "muted"}, ends[1]));
  };
  const number_ = (name, value, low, high, step, act) => {
    const input = el("input", {type: "number", inputmode: "numeric", min: low, max: high, step, value, "aria-label": name, onchange: () => {
      const n = Math.min(high, Math.max(low, Math.round(Number(input.value) / step) * step || value));
      input.value = n;
      act(n);
      draw();
      changed();
    }});
    return input;
  };

  function draw() {
    const at = document.activeElement, name = front.contains(at) || rest.contains(at) ? at.getAttribute("aria-label") || at.textContent : null;
    const sizes = own ? [] : SHAPES[shape][2];
    fill(front,
      field("Cameras", f.cameras.length > 1 ? VIEWS[f.cameras[0]] + " is the main one" : null, el("div", {class: "choices"}, Object.keys(VIEWS).map((camera) => press(f.cameras.includes(camera), () => toggle(camera),
        el("i", {class: "swatch of-" + camera}), VIEWS[camera], missing(camera) ? el("small", {}, "not here") : null))),
      f.cameras.length > 1 ? el("div", {class: "order"}, f.cameras.map((camera, i) => el("span", {}, el("i", {class: "swatch of-" + camera}), VIEWS[camera],
        i ? el("button", {type: "button", class: "tool", "aria-label": "Move " + VIEWS[camera] + " forward", title: "Move forward", onclick: () => {
          [f.cameras[i - 1], f.cameras[i]] = [f.cameras[i], f.cameras[i - 1]];
          draw();
          changed();
        }}, icon("back")) : null))) : null),
      field("Arrangement", null, el("div", {class: "choices pictures"}, Object.entries(ARRANGED).map(([key, [title, picture]]) => press(f.layout === key, () => layout(key), icon(picture), el("span", {}, title)))),
        f.layout === "pip" ? [el("div", {class: "choices corners"}, Object.entries(CORNERS).map(([key, title]) => press(f.corner === key, () => { f.corner = key; }, title))),
          slide("Size of the small pictures", f.inset, 15, 45, (n) => { f.inset = n; }, ["Small", "Large"])] : null));
    fill(rest,
      field("Shape and size", f.width + " × " + f.height, el("div", {class: "choices"}, [...Object.entries(SHAPES).map(([key, [title, ratio, widths]]) => press(!own && shape === key, () => {
        shape = key;
        own = false;
        const now_ = Math.sqrt(f.width * f.height);  // about as large as before
        resize(ratio, widths.reduce((a, b) => Math.abs(b / Math.sqrt(ratio) - now_) < Math.abs(a / Math.sqrt(ratio) - now_) ? b : a));
      }, el("i", {class: "shape is-" + key}), title)), press(own, () => { own = true; }, "Own size")]),
      own ? el("div", {class: "own"}, number_("Width", f.width, 160, 2560, 2, (n) => { f.width = n; f.height = Math.min(f.height, even(1920 * 1200 / n)); }), "×", number_("Height", f.height, 160, 2560, 2, (n) => { f.height = n; f.width = Math.min(f.width, even(1920 * 1200 / n)); })) :
        el("div", {class: "choices"}, sizes.map((width) => { const height = even(width / SHAPES[shape][1]); return press(f.width === width, () => resize(SHAPES[shape][1], width), width + " × " + height); })),
      el("div", {class: "choices"}, press(f.fit === "fill", () => { f.fit = "fill"; }, "Fill, edges are cut off"), press(f.fit === "fit", () => { f.fit = "fit"; }, "Whole picture, black around it"))),
      field("Quality", perMinute(f), el("div", {class: "choices"}, press(!byRate, () => { byRate = false; f.kbps = 0; }, "Steady quality"), press(byRate, () => { byRate = true; f.kbps = Math.min(20000, Math.max(150, Math.round(rateOf(f) / 1e5) * 100)); }, "Fixed data rate")),
        byRate ? el("div", {class: "own"}, number_("Kilobits a second", f.kbps || 2000, 150, 20000, 50, (n) => { f.kbps = n; }), "kbit/s") :
          slide("Quality", BEST + WORST - f.quality, BEST, WORST, (n) => { f.quality = BEST + WORST - n; }, ["Small file", "Best"])),
      field("Pictures a second", "The cameras record 20", el("div", {class: "choices"}, [20, 10, 5].map((n) => press(f.fps === n, () => { f.fps = n; }, String(n))))),
      field("Codec", null, el("div", {class: "choices"}, press(f.codec === "h264", () => { f.codec = "h264"; }, "H.264"), press(f.codec === "hevc", () => { f.codec = "hevc"; }, "HEVC")),
        el("p", {class: "muted"}, f.codec === "h264" ? "Plays everywhere." : "A smaller file, but not every browser plays it" + (playsHevc() ? "" : ", this one included") + ", and it takes several times as long to make.")),
      inEditor ? null : field("Sound", null, el("div", {class: "choices"}, press(f.sound, () => { f.sound = true; }, icon("sound"), "With sound"), press(!f.sound, () => { f.sound = false; }, icon("mute"), "Without"))));
    if (name) [...front.querySelectorAll("button, input"), ...rest.querySelectorAll("button, input")].find((e) => (e.getAttribute("aria-label") || e.textContent) === name)?.focus({preventScroll: true});
  }
  draw();
  return {box, front, rest, draw: () => { shape = shapeOf(); own = shape === "own" || !SHAPES[shape][2].includes(f.width); byRate = f.kbps > 0; draw(); }};
}

// a word for how long making it takes, from how long the sample took
const speedWords = (pace) => pace === null || pace === undefined ? "" : pace < 1.4 ? "Plays right away." : pace < 4 ? "Takes a moment before it plays." : "Has to be made first: about " + Math.round(pace / 2) + " seconds for each second.";

// *** the pages ***

const shareTabs = (now_) => el("div", {class: "segments", role: "group", "aria-label": "Share"}, [["#/links", "Links"], ["#/formats", "Video formats"]].map(([href, name]) =>
  el("a", {href, "aria-current": href === now_ ? "page" : null}, name)));

async function formatsPage(alive) {
  const {formats, favorite, missing} = await formatList();
  if (!alive()) return;
  const act = (path, body) => async (event) => {
    event.currentTarget.disabled = true;
    try { learnFormats(await post(FORMATS + path, body)); } catch (error) { toast(error.message); }
    if (alive()) route();
  };
  const one = (f) => el("article", {class: "panel format"}, sketch(f),
    el("div", {class: "grow"}, el("h2", {}, f.name, f.id === favorite ? el("em", {class: "tag cyan"}, "Used first") : null), el("p", {class: "soft"}, inWords(f)), el("p", {class: "muted"}, perMinute(f)[0].toUpperCase() + perMinute(f).slice(1))),
    el("div", {class: "actions"}, el("a", {class: "button", href: "#/formats/" + f.id}, icon("edit"), "Edit"),
      el("a", {class: "button", href: "#/formats/new?like=" + f.id}, icon("copy"), "Duplicate"),
      f.id === favorite ? null : el("button", {onclick: act("/" + f.id + "/favorite"), title: "Used first in the editor"}, icon("star"), "Use first"),
      formats.length > 1 ? el("button", {class: "danger", "aria-label": "Delete " + f.name, onclick: async (event) => {
        const button = event.currentTarget;
        if (await question({title: "Delete “" + f.name + "”?", text: "Links that were made with it keep working as they are.", action: "Delete", danger: true})) act("/" + f.id + "/remove")({currentTarget: button});
      }}, icon("trash"), "Delete") : null));
  show(heading("Share", "How videos look: in the player, in the editor and behind a link. A new video begins with the one that is used first."), el("div", {class: "between"}, shareTabs("#/formats"),
    el("a", {class: "button main", href: "#/formats/new"}, icon("plus"), "New format")),
  el("div", {class: "formats"}, formats.map(one)),
  missing ? el("div", {class: "actions after"}, el("button", {onclick: act("/restore")}, icon("undo"), "Bring back the original formats")) : null);
}

// A drive to try a format on: the newest with every camera. The list only knows which ones have originals, and of an older drive there may be only the
// copies, so a few are looked at. The one that was sent last often has nothing but the small video of the road, and would show no arrangement at all
async function sampleDrive() {
  const list = memory.get(CLOUD.list)?.answer || await get(CLOUD.list).catch(async () => (await remembered(CLOUD.list))?.answer);
  const able = (list?.drives || []).filter((d) => d.video && d.seconds > 10);
  let best = null, most = 0;
  for (const one of [...able.filter((d) => d.originals >= 3), ...able.filter((d) => !(d.originals >= 3))].slice(0, 8)) {
    const d = await get("/api/drives/" + one.drive).catch((error) => { if (best) return null; throw error; });
    const n = d ? Object.keys(VIEWS).filter((c) => Object.values(d.views?.[c] || {}).some((minutes) => minutes > 0)).length : 0;
    if (n > most) { best = d; most = n; }
    if (n === Object.keys(VIEWS).length) break;
  }
  if (!best) return null;
  best.base = "";
  return {d: best, able};
}

async function formatPage(alive, which, query) {
  const {formats} = await formatList(), like = new URLSearchParams(query).get("like");
  const known = formats.find((f) => f.id === which), base = known || formats.find((f) => f.id === like);
  if (!alive()) return;
  if (which !== "new" && !known) return lost("This format was removed.");
  const f = base ? recipeOf(base) : recipeOf(PLAIN), first = JSON.stringify(f);
  const name = el("input", {type: "text", id: "format-name", maxlength: 40, autocomplete: "off", placeholder: "For example: Cabin and road", value: known ? known.name : base ? base.name + " 2" : ""});
  const picture = el("div", {class: "try trying"}), said = el("p", {class: "soft measured", role: "status"}), facts_ = el("p", {class: "large"});
  const save = el("button", {class: "main", type: "submit"}, known ? "Save changes" : "Save format"), problem = el("p", {class: "problem", role: "alert"});
  name.addEventListener("input", () => { problem.textContent = ""; });
  let board = null, sample = null, timer = null, turn_ = 0, drive_ = null, position = 20, gone = false;

  const quiet = () => { clearTimeout(timer); turn_++; sample?.stop(); sample?.box.remove(); sample = null; };
  here.leave = () => { gone = true; quiet(); board?.stop(); };

  // the arrangement at once; the real video when nothing changed for a moment
  function changed() {
    fill(facts_, f.width + " × " + f.height, el("span", {class: "muted"}, perMinute(f)));
    quiet();
    if (!drive_) return;
    board.arrange(f);
    said.textContent = "Making a real sample…";
    timer = setTimeout(real, 700);
  }

  async function real() {
    const mine = ++turn_, still = () => mine === turn_ && !gone, start = Math.max(0, Math.min(position, drive_.seconds - 4));
    const value = {...f, start: Math.round(start * 1000) / 1000, end: Math.round((start + 3) * 1000) / 1000, muted: []}, address = "/cut/" + drive_.drive + "/" + specOf(value) + "/";
    try {
      let state = null;
      for (;;) {
        const {ok, status, answer} = await reach(address + "state.json?make=1");
        if (!still()) return;
        if (!ok) throw refusal(status, answer);
        state = answer;
        if (state.problem) throw new Error(state.problem);
        if (state.made === state.of) break;
        await wait(400);
        if (!still()) return;
      }
      const lacking = state.lacking.length ? " This drive has no video from " + listed_(state.lacking) + "." : "";
      said.textContent = "A real sample of 3 seconds: " + bytes(state.size) + ", " + bytes(state.bitrate * 60 / 8) + " a minute. " + speedWords(state.pace) + lacking;
      sample = cinema(address, {title: "Sample", poster: address + "still.jpg", quiet: true});  // with sound it could neither start by itself nor go round and round
      const one = sample, on = () => { if (still()) one.box.classList.add("on"); };
      one.box.classList.add("sample");
      one.box.querySelector(".stage").style.aspectRatio = f.width + " / " + f.height;
      one.box.addEventListener("refused", on);  // to save power: then its own picture, with Play on it
      one.box.addEventListener("failed", () => { if (still()) { one.stop(); one.box.hidden = true; said.textContent += f.codec === "hevc" ? " This browser can't play it." : ""; } });
      picture.append(one.box);
      one.open(address, start);
      one.feed.video.loop = true;
      one.feed.video.addEventListener("playing", on);
      one.go();
    } catch (error) {
      if (still()) said.textContent = error instanceof Offline ? "The real sample needs a connection." : error.message;
    }
  }

  const parts = controls(f, changed);
  const form = el("form", {class: "editing", onsubmit: async (event) => {
    event.preventDefault();
    problem.textContent = "";
    save.disabled = true;
    try {
      learnFormats(await post(FORMATS + (known ? "/" + known.id : ""), {...f, name: name.value}));
      toast("Saved. It can be chosen wherever a video plays.");
      location.hash = "#/formats";
    } catch (error) {
      problem.textContent = error instanceof Offline ? "No connection, so it isn't saved yet." : error.message;
      save.disabled = false;
      if (name.value.trim()) return problem.scrollIntoView({block: "nearest"});
      name.focus({preventScroll: true});  // the message is below the name, and both can be out of view
      name.scrollIntoView({block: "nearest"});
    }
    save.disabled = false;
  }}, el("div", {class: "panel"}, el("label", {for: "format-name", class: "soft"}, "Name"), name, problem), el("div", {class: "panel"}, el("h2", {class: "unseen"}, "Settings"), parts.box),
  el("div", {class: "saving"}, save, el("a", {class: "button", href: "#/formats", onclick: async (event) => {
    if (JSON.stringify(f) === first) return;
    event.preventDefault();
    if (await question({title: "Leave without saving?", text: "What you changed in this format is lost.", action: "Leave", danger: true})) location.hash = "#/formats";
  }}, "Cancel")));
  const where = el("div", {class: "where"});
  show(el("div", {class: "crumbs"}, el("a", {class: "back", href: "#/formats"}, icon("back"), "Video formats"), el("div", {class: "heading"}, el("h1", {}, known ? known.name : "New format"))),
    el("div", {class: "bench"}, el("div", {class: "showing"}, picture, where, el("div", {class: "panel"}, facts_, said)), form));
  changed();

  const found = await sampleDrive().catch(() => null);
  if (!alive()) return;
  if (!found) { said.textContent = "The preview needs a drive with video."; return; }
  const pick = async (drive) => {
    quiet();
    board?.stop();
    drive_ = drive;
    position = Math.min(position, Math.max(0, drive.seconds / 2));
    board = new Board(drive);
    board.silent = true;
    board.position = position;
    fill(picture, board.box);
    const slider = el("input", {type: "range", min: 0, max: Math.max(1, Math.floor(drive.seconds) - 1), step: 1, value: position, "aria-label": "Moment of the drive", oninput: () => {
      quiet();
      position = Number(slider.value);
      time.textContent = clock(position);
      board.seek(position);
      clearTimeout(timer);
      timer = setTimeout(real, 900);
    }}), time = el("span", {class: "muted"}, clock(position));
    const choose = el("select", {"aria-label": "Drive to try it on", onchange: async () => {
      try { const next = await get("/api/drives/" + choose.value); next.base = ""; if (alive()) pick(next); } catch (error) { toast(error.message); }
    }}, found.able.slice(0, 30).map((d) => el("option", {value: d.drive, selected: d.drive === drive.drive ? "" : null}, d.title || dated(d.time || d.added))));
    fill(where, choose, slider, time);
    changed();
  };
  pick(found.d);
}
