"use strict";
// Making a video of a drive: which parts of it on one line, which cameras, where nothing may be heard, in which format, and for whom.
// While somebody is choosing, the cameras' own videos are arranged in the page (Board in formats.js). "Result" plays what the server makes of it, and that
// is what a link shows and a file holds, piece for piece.

const FRAME = 0.05, LONGEST_LINK = 3 * 3600;
const LEAST = 0.5, NEW = 30, MOST_PARTS = 40;  // seconds that a part of the video has at least, and at first
const HOME = 120;  // the first and the last minutes of a drive can show where somebody lives
const ENDS = [[86400, "1 day"], [7 * 86400, "1 week"], [30 * 86400, "30 days"], [90 * 86400, "90 days"], [0, "Never"]];

const tenths = (s) => { const t = Math.round(s * 10) / 10; return clock(t) + "." + Math.round(t * 10) % 10; };
function readTime(text) {  // 1:02:03.5, 2:03 or 12.5
  const parts = String(text).trim().split(":").map((p) => p.trim() === "" ? NaN : Number(p));
  return parts.length > 3 || parts.some((n) => !Number.isFinite(n) || n < 0) ? null : parts.reduce((sum, n) => sum * 60 + n, 0);
}
const framed = (s) => Math.round(s / FRAME) * FRAME;
const pointSpan = (s) => Math.round(s * 1000) / 1000;
const marksOf = (d) => (Array.isArray(d.record?.marks) ? d.record.marks : []).map((m) => Number.isFinite(m.seconds) ? m.seconds : (m.segment || 0) * 60);
const lengthOf = (parts) => parts.reduce((sum, [a, b]) => sum + b - a, 0);
// in order, and those that touch are one
const joined = (parts) => [...parts].sort((p, q) => p[0] - q[0]).reduce((all, [a, b]) => {
  const last = all[all.length - 1];
  if (last && a - last[1] < FRAME / 2) last[1] = Math.max(last[1], b); else all.push([a, b]);
  return all;
}, []);

// a few at a time, and what somebody looks at now first
function inTurns(most) {
  let going = 0;
  const waiting_ = [];
  const next = () => {
    if (going >= most || !waiting_.length) return;
    going++;
    waiting_.pop()().catch(() => {}).finally(() => { going--; next(); });
  };
  return (job) => { waiting_.push(job); next(); };
}

// *** the line: pictures, sound, what is chosen, what is muted ***

// cut: {parts, muted}, both pairs of seconds, changed in place. What isn't in one of the parts is left out. say("seek", s), say("change"), say("done")
// more: what stands beside the small line of the whole drive
function filmLine(d, cut, say, more) {
  const total = Math.max(1, d.seconds), marks = marksOf(d);
  const view = {from: 0, to: total}, strips = new Map(), waves = new Map(), failed = new Map(), later = inTurns(3);
  let head = cut.parts[0][0], queued = false, silent = false, stopped = false, held = null, panning = null;
  const film = el("canvas", {class: "film"}), wave = el("canvas", {class: "wave"}), ruler = el("div", {class: "ruler", "aria-hidden": "true"}), parts = el("div", {class: "parts"});
  const clips = el("div", {class: "clips"}), pieces = el("div", {class: "pieces"}), now = el("i", {class: "head"});
  let shown = [];  // for each part of the video: its frame, its two handles, and its place on the small line
  const grip = (clip, end) => el("button", {type: "button", class: "grip " + (end ? "to" : "from"), role: "slider", "data-clip": clip, "data-end": end, "aria-valuemin": 0, "aria-valuemax": Math.round(total),
    onkeydown: (event) => keyed(event, clip, end)}, el("i", {}));
  const quiet = el("p", {class: "no-sound", hidden: ""}, "This drive was recorded without sound");
  const main = el("div", {class: "line"}, ruler, film, wave, quiet, parts, clips, now);
  const part = el("i", {class: "window"}), over = el("div", {class: "over", title: "The whole drive"}, pieces, part);
  const box = el("div", {class: "film-line"}, el("div", {class: "over-row"}, over, more), main);
  // the ends of what is looked at are a little inside, so that the handles always have their place
  const RIM = 20, span = () => view.to - view.from, width = () => main.clientWidth || 600, room = () => Math.max(60, width() - 2 * RIM);
  const x = (s) => RIM + (s - view.from) / span() * room(), at = (px) => view.from + (px - RIM) / room() * span();

  for (const [minute, length] of Object.entries(d.durations)) {
    const bar = el("i", {class: "have"});
    bar.style.left = 100 * minute * 60 / total + "%";
    bar.style.width = 100 * length / total + "%";
    over.prepend(bar);
  }

  const recorded = (s) => { const m = Math.floor(s / 60); return d.durations[m] > s - 60 * m; };
  // a computer that is busy, or a connection that breaks for a moment: once more, a few times, and slower each time
  function anew(known, minute) {
    const key = (known === strips ? "strip" : "wave") + minute, times = (failed.get(key) || 0) + 1;
    failed.set(key, times);
    if (times < 7) setTimeout(() => { known.delete(minute); if (!stopped) draw(); }, 1500 * 2 ** times);
  }

  function strip(minute) {
    if (!strips.has(minute)) {
      strips.set(minute, null);
      later(() => new Promise((done) => {
        if (stopped) return done();
        const picture = new Image();
        picture.onload = () => { strips.set(minute, picture); draw(); done(); };
        picture.onerror = () => { anew(strips, minute); done(); };
        picture.src = d.base + "/strip/" + d.drive + "/" + minute + ".jpg";
      }));
    }
    return strips.get(minute);
  }

  function sounds(minute) {
    if (!waves.has(minute)) {
      waves.set(minute, null);
      later(async () => {
        if (stopped) return;
        try {
          waves.set(minute, await patiently(() => get(d.base + "/wave/" + d.drive + "/" + minute + ".json"), () => !stopped));
        } catch (error) { return anew(waves, minute); }
        const all = Object.keys(d.durations), known = all.map((m) => waves.get(Number(m)));
        quiet.hidden = !(known.every(Boolean) && known.every((w) => !w.sound));
        draw();
      });
    }
    return waves.get(minute);
  }

  function sized(canvas) {
    const scale = Math.min(2, devicePixelRatio || 1), w = Math.round(canvas.clientWidth * scale), h = Math.round(canvas.clientHeight * scale);
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    const c = canvas.getContext("2d");
    c.setTransform(scale, 0, 0, scale, 0, 0);
    c.clearRect(0, 0, canvas.clientWidth, canvas.clientHeight);
    return c;
  }

  const inMuted = (s) => cut.muted.some(([a, b]) => s >= a && s < b), inVideo = (s) => cut.parts.some(([a, b]) => s >= a && s < b);

  function lay() {  // a frame with two handles for each part, and what is left out around them
    if (shown.length === cut.parts.length) return;
    const on = clips.contains(document.activeElement) ? document.activeElement.dataset : null;
    shown = cut.parts.map((_, i) => ({dim: el("i", {class: "dim"}), frame: el("i", {class: "chosen"}), ends: [grip(i, 0), grip(i, 1)], piece: el("i", {class: "piece"})}));
    fill(clips, shown.map((one) => [one.dim, one.frame, ...one.ends]), el("i", {class: "dim"}));
    fill(pieces, shown.map((one) => one.piece));
    if (on) shown[Math.min(shown.length - 1, Number(on.clip))].ends[Number(on.end)].focus({preventScroll: true});
  }

  function paint() {
    queued = false;
    if (stopped || !main.isConnected) return;
    const w = width(), high = film.clientHeight, wide = high * 1.6, seconds = wide / room() * span(), first = Math.max(0, at(0)), last = Math.min(total, at(w));
    let c = sized(film);
    for (let i = Math.floor(first / seconds); i * seconds < last; i++) {
      const middle = (i + 0.5) * seconds, minute = Math.floor(middle / 60), picture = middle < total && recorded(middle) ? strip(minute) : null;
      if (picture) c.drawImage(picture, 160 * Math.min(11, Math.floor((middle - 60 * minute) / 5)), 0, 160, 100, x(i * seconds), 0, wide, high);
    }
    c = sized(wave);
    const tall = wave.clientHeight, step = 3, color = getComputedStyle(box);
    const [on, off] = ["--cyan", "--edge"].map((name) => color.getPropertyValue(name).trim());
    for (let px = 0; px < w; px += step) {
      const a = at(px), b = at(px + step), minute = Math.floor(a / 60), known = a >= 0 && a < total && recorded(a) ? sounds(minute) : null;
      if (!known) continue;
      let loud = 0;
      for (let i = Math.floor((a - 60 * minute) * 10); i <= (b - 60 * minute) * 10 && i < known.loud.length; i++) loud = Math.max(loud, known.loud[i]);
      const heard = !silent && known.sound && inVideo(a) && !inMuted(a), h = known.sound ? Math.max(2, Math.sqrt(loud / 100) * (tall - 8)) : 1;
      c.fillStyle = heard ? on : off;
      c.fillRect(px, (tall - h) / 2, step - 1, h);
    }
    // the ruler: as many times as there is room for
    const every = [0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1200, 1800, 3600].find((s) => s / span() * room() > 64) || 7200, times = [];
    for (let s = Math.ceil(first / every) * every; s <= last; s += every) {
      const tick = el("span", {}, every < 1 ? tenths(s) : clock(s));
      tick.style.left = x(s) + "px";
      times.push(tick);
    }
    for (const s of marks) {
      if (s < first || s > last) continue;
      const tick = el("i", {class: "mark"});
      tick.style.left = x(s) + "px";
      times.push(tick);
    }
    fill(ruler, times);
    lay();
    const seen = (s) => Math.min(w + 60, Math.max(-60, x(s))), place = (one, a, b) => { one.style.left = a + "px"; one.style.width = Math.max(0, b - a) + "px"; };
    let before = -60;
    shown.forEach(({dim, frame, ends, piece}, i) => {
      const [a, b] = cut.parts[i], left = seen(a), right = seen(b);
      place(dim, before, left);
      place(frame, left, Math.max(left + 1, right));
      ends.forEach((handle, end) => {
        const s = cut.parts[i][end], name = end ? "End" : "Start";
        handle.style.left = (end ? right : left) + "px";
        handle.setAttribute("aria-label", name + (shown.length > 1 ? " of part " + (i + 1) : " of the video"));
        handle.setAttribute("aria-valuenow", Math.round(s));
        handle.setAttribute("aria-valuetext", tenths(s));
      });
      piece.style.left = 100 * a / total + "%";
      piece.style.width = 100 * (b - a) / total + "%";
      before = right;
    });
    place(clips.lastChild, before, w + 60);
    if (parts.children.length !== cut.muted.length) fill(parts, cut.muted.map((_, i) => el("span", {class: "muted-part", "data-part": i}, el("i", {"data-edge": 0}), icon("mute"), el("i", {"data-edge": 1}))));
    cut.muted.forEach(([a, b], i) => {
      parts.children[i].style.left = x(a) + "px";
      parts.children[i].style.width = Math.max(2, x(b) - x(a)) + "px";
    });
    part.style.left = 100 * view.from / total + "%";
    part.style.width = 100 * span() / total + "%";
    part.hidden = span() > total - 0.01;
    point();
  }
  function draw() {
    if (!queued) { queued = true; requestAnimationFrame(paint); }
  }
  function point() {
    const px = x(head);
    now.style.left = px + "px";
    now.hidden = px < -2 || px > width() + 2;
  }

  function look(a, b) {
    const least = 2, wanted = Math.min(total, Math.max(least, b - a));
    a = Math.min(Math.max(0, a + (b - a - wanted) / 2), total - wanted);
    Object.assign(view, {from: a, to: a + wanted});
    draw();
  }
  const zoom = (by, around = head >= view.from && head <= view.to ? head : (view.from + view.to) / 2) => look(around - (around - view.from) * by, around + (view.to - around) * by);

  // *** a finger or a mouse ***

  const fingers = new Map();
  let pinch = null;

  function sticks(s) {  // to the playhead, to a mark and to the ends
    const near = 7 / room() * span();
    const best = [head, ...marks, 0, total, ...cut.parts.flat().filter((m) => m !== cut.parts[held?.clip]?.[held?.end])].filter((m) => Math.abs(m - s) < near).sort((a, b) => Math.abs(a - s) - Math.abs(b - s))[0];
    return best ?? s;
  }

  // An end goes as far as the other end of its part and the part beside it. Two parts that touch are one when it is let go
  function pull(clip, end, s) {
    const one = cut.parts[clip], low = cut.parts[clip - 1]?.[1] ?? 0, high = cut.parts[clip + 1]?.[0] ?? total;
    one[end] = pointSpan(end ? Math.min(high, Math.max(s, one[0] + LEAST)) : Math.max(low, Math.min(s, one[1] - LEAST)));
    return end ? Math.max(one[0], one[1] - FRAME) : one[0];
  }

  function moved(px) {
    let s = Math.min(total, Math.max(0, at(px)));
    if (held.what === "head") {
      head = framed(s);
      point();
      return say("seek", head);
    }
    if (held.what === "end") head = pull(held.clip, held.end, framed(sticks(s - held.off)));
    else {
      const one = cut.muted[held.part];
      if (!one) return;
      s = framed(sticks(s));
      one[held.edge] = pointSpan(held.edge ? Math.min(total, Math.max(s, one[0] + 0.2)) : Math.max(0, Math.min(s, one[1] - 0.2)));
      head = one[held.edge];
    }
    held.changed = true;
    draw();
    say("seek", head);
    say("change");
  }

  main.addEventListener("pointerdown", (event) => {
    if (event.button) return;
    const px = event.clientX - main.getBoundingClientRect().left;
    fingers.set(event.pointerId, px);
    main.setPointerCapture(event.pointerId);
    if (fingers.size === 2) {
      const [a, b] = [...fingers.values()].sort((p, q) => p - q);
      if (held?.changed) say("done");
      held = null;
      pinch = {a: at(a), b: at(Math.max(b, a + 20))};
      return;
    }
    const target = event.target, handle = target.closest(".grip"), edge = target.closest("[data-edge]");
    held = handle ? {what: "end", clip: Number(handle.dataset.clip), end: Number(handle.dataset.end), off: at(px) - cut.parts[handle.dataset.clip][handle.dataset.end]} :
      edge ? {what: "part", part: Number(edge.parentNode.dataset.part), edge: Number(edge.dataset.edge)} : {what: "head"};
    held.px = px;
    say("hold");
    if (held.what === "head") moved(px);
    else (handle || edge).focus?.({preventScroll: true, focusVisible: false});  // the frame around it is for the keyboard
    clearInterval(panning);
    panning = setInterval(() => {  // near the end of what is seen, the line goes along
      const rim = 28, w = width();
      if (!held || span() >= total || (held.px > rim && held.px < w - rim) || !held.went) return;
      const by = span() * 0.015 * (held.px <= rim ? -1 : 1);
      look(view.from + by, view.to + by);
      moved(held.px);
    }, 30);
  });
  main.addEventListener("pointermove", (event) => {
    if (!fingers.has(event.pointerId)) return;
    const px = event.clientX - main.getBoundingClientRect().left;
    if (held && Math.abs(px - held.px) > 2) held.went = true;
    fingers.set(event.pointerId, px);
    if (pinch && fingers.size === 2) {
      const [a, b] = [...fingers.values()].sort((p, q) => p - q), per = (pinch.b - pinch.a) / Math.max(20, b - a), from_ = pinch.a - (a - RIM) * per;
      return look(from_, from_ + room() * per);
    }
    if (held) { held.px = px; moved(px); }
  });
  const ended = (event) => {
    if (!fingers.delete(event.pointerId)) return;
    if (!fingers.size) pinch = null;
    clearInterval(panning);
    if (held) say(held.changed ? "done" : "let go", head);
    held = null;
  };
  main.addEventListener("pointerup", ended);
  main.addEventListener("pointercancel", ended);
  main.addEventListener("wheel", (event) => {
    const across = event.shiftKey ? event.deltaY : Math.abs(event.deltaX) > Math.abs(event.deltaY) ? event.deltaX : 0;
    if (event.ctrlKey || event.metaKey || event.altKey) zoom(Math.exp(Math.max(-0.5, Math.min(0.5, event.deltaY * 0.004))), at(event.clientX - main.getBoundingClientRect().left));
    else if (across && span() < total) look(view.from + across / room() * span(), view.to + across / room() * span());
    else return;
    event.preventDefault();
  }, {passive: false});

  let carried = null;
  const overAt = (event) => { const area = over.getBoundingClientRect(); return total * Math.min(1, Math.max(0, (event.clientX - area.left) / area.width)); };
  over.addEventListener("pointerdown", (event) => {
    over.setPointerCapture(event.pointerId);
    const s = overAt(event);
    carried = s >= view.from && s <= view.to ? s - (view.from + view.to) / 2 : 0;
    look(s - carried - span() / 2, s - carried + span() / 2);
  });
  over.addEventListener("pointermove", (event) => { if (carried !== null) { const s = overAt(event) - carried; look(s - span() / 2, s + span() / 2); } });
  for (const end of ["pointerup", "pointercancel"]) over.addEventListener(end, () => { carried = null; });

  function keyed(event, clip, end) {
    const step = {ArrowLeft: -FRAME, ArrowRight: FRAME, ArrowDown: -1, ArrowUp: 1, PageDown: -10, PageUp: 10}[event.key];
    if (!step) return;
    event.preventDefault();
    event.stopPropagation();
    head = pull(clip, end, framed(cut.parts[clip][end] + step));
    show_(head);
    say("seek", head);
    say("change");
    say("done");
  }

  function show_(s) {  // brings a moment into view
    if (s < view.from || s > view.to) look(s - span() / 2, s + span() / 2);
    draw();
  }

  const watcher = new ResizeObserver(draw);
  watcher.observe(main);
  return {
    box, draw, zoom, look, view, total,
    get head() { return head; },
    move(s, follow) { head = s; if (follow && (s > view.to || s < view.from) && !held) look(s - span() * 0.1, s + span() * 0.9); point(); },
    reveal: show_,
    mute(off) { if (silent !== off) { silent = off; draw(); } },
    fit: () => { const a = cut.parts[0][0], b = cut.parts[cut.parts.length - 1][1], more = Math.max(1, (b - a) * 0.15); look(a - more, b + more); },
    stop: () => { stopped = true; watcher.disconnect(); clearInterval(panning); },
  };
}

// *** which drive ***

async function choosePage(alive, source) {
  const from = source === "archive" ? ARCHIVE : CLOUD;
  const tabs = session.archive ? el("div", {class: "segments", role: "group", "aria-label": "Where the drive is"}, [["cloud", "Cloud"], ["archive", "Archive on your PC"]].map(([key, name]) =>
    el("a", {href: "#/edit/" + key, "aria-current": key === source ? "page" : null}, name))) : null;
  const text = el("input", {type: "search", placeholder: "Search", "aria-label": "Search drives", autocomplete: "off", enterkeyhint: "search"}), list = el("div", {class: "drives"}), state = el("div", {});
  let data = null;
  const draw = () => {
    const wanted = text.value.toLowerCase().split(/\s+/).filter(Boolean);
    const found = data.drives.filter((d) => d.video && wanted.every((w) => [d.title, d.note, d.drive, d.driver, dated(d.time), day(d.time)].join(" ").toLowerCase().includes(w)));
    fill(list, found.map((d) => {
      const one = card(d, from);
      one.setAttribute("href", "#/edit/" + source + "/" + d.drive);
      return one;
    }));
    if (!found.length) fill(list, el("p", {class: "soft"}, data.drives.length ? "No drive with video matches." : "No drives here yet."));
  };
  text.addEventListener("input", () => { if (data) draw(); });
  show(el("div", {class: "crumbs"}, el("a", {class: "back", href: "#/links"}, icon("back"), "Share"), el("div", {class: "heading"}, el("div", {}, el("h1", {}, "Which drive?"), el("p", {class: "soft"}, "Then choose the part of it, the cameras and the sound.")))),
    el("div", {class: "between"}, tabs, el("label", {class: "search"}, icon("search"), text)), state, list);
  await listed(alive, (answer) => {
    data = answer;
    fill(state, from === ARCHIVE && answer.available === false ? el("div", {class: "bar calm"}, el("span", {}, el("b", {}, answer.says || "Your PC is away."), " A video can be made of it when it is back.")) : null);
    draw();
  }, from);
}

// *** the editor ***

const DRAFTS = "whiskers-edit:";

async function editorPage(alive, source, name, query) {
  const from = source === "archive" ? ARCHIVE : CLOUD, base = from.base, here_ = DRAFTS + source + "/" + name;
  const editing = new URLSearchParams(query).get("link");  // a link that is changed: the editor begins as the link is, and saves to it
  const [d, {formats, favorite}, links] = await Promise.all([get(base + "/api/drives/" + name), formatList(), editing ? get("/api/shares") : null]);
  if (!alive()) return;
  const link = editing ? links.shares.find((s) => s.id === editing && !s.ended && s.source === source && s.drive === name) : null;
  if (editing && !link) return lost("This link isn't there anymore.");
  // the link's own videos can be chosen like formats, so that none of them is lost by saving
  const theirs_ = link ? link.videos.map((v, i) => ({...recipeOf(v.recipe), id: "link-" + i, name: v.name})) : [];
  const partsOf = (value) => [[value.start, value.end], ...(value.then || [])];
  d.base = base;
  const total = Math.max(1, d.seconds), has = (camera) => Object.values((d.views || {})[camera] || {}).some((n) => n > 0);
  if (!Object.keys(VIEWS).some(has)) return lost("There is no video of this drive here.");

  // what is being made. All of it is in cut and f, and every step of it can be undone
  const asked = Number(new URLSearchParams(query).get("at")), around = Number.isFinite(asked) && asked > 0 ? asked : null;
  // Without a moment it begins at the first mark, or else in the middle: the beginning of a drive shows where the car was parked, and mostly that is at home
  function begin() {
    const mark = around ?? marksOf(d).find((m) => m > HOME && m < total - HOME), length = mark === undefined ? Math.min(60, Math.max(10, total / 3)) : NEW;
    let a = mark === undefined ? (total - length) / 2 : mark - 10;
    if (!(d.durations[Math.floor(a / 60)] > a % 60)) a = 60 * (Object.keys(d.durations).map(Number).sort((p, q) => Math.abs(p * 60 + 30 - a) - Math.abs(q * 60 + 30 - a))[0] ?? 0);
    a = pointSpan(framed(Math.max(0, Math.min(a, total - length))));
    return [a, pointSpan(Math.min(total, a + length))];
  }
  const cut = {parts: [begin()], muted: [], quiet: false};
  let cuts = {"": cut.parts}, aim = "";  // the parts of the first video, and of the other formats that have their own. aim: whose are on the line now
  const first = theirs_[0] || formats.find((x) => x.id === favorite) || formats[0], f = recipeOf(first);  // with all its cameras, also those that this drive has nothing from
  let format = first.id, extra = [], position = cut.parts[0][0], result = null, stale = 0, gone = false, whole = null, told = null, timer = null, looping = null;
  const lacks = (value) => value.cameras.filter((c) => !has(c));
  // What is asked for: the server leaves out a camera that there is nothing from, and says so. With none of them there is still the drive to be seen
  const among = (x, cameras) => { const some = x.cameras.filter((c) => cameras.includes(c)); return {...recipeOf(x), cameras: some.length ? some : cameras.slice(0, 1), ...(some.length < 2 ? {layout: "single"} : {})}; };
  if (link) {
    const had = link.videos[0].recipe;
    cuts = {"": partsOf(had)};
    link.videos.forEach((v, i) => {
      if (!i) return;
      extra.push("link-" + i);
      if (v.own) cuts["link-" + i] = partsOf(v.recipe);
    });
    Object.assign(cut, {parts: cuts[""], muted: (had.muted || []).map((one) => [...one]), quiet: !had.sound});
    f.sound = had.sound;
    position = cut.parts[0][0];
  }
  const fits = (value) => value.cameras.some(has) ? value : {...value, cameras: [Object.keys(VIEWS).find(has)], layout: "single"};
  let touched = false, picked = false;  // whether anything was changed here, and whether the format was chosen here before
  // What somebody changed here is still there after a reload. The format only if it was chosen here, and since then no other one was made the first one
  try {
    const kept = !link && around === null && JSON.parse(sessionStorage.getItem(here_) || "null");
    if (kept && !kept.cuts && kept.cut) kept.cuts = {"": [[kept.cut.start, kept.cut.end]]};  // from before there were several parts
    if (kept && Object.values(kept.cuts).every((all) => all.length && all.every(([a, b]) => a < b && b <= total + 0.1))) {
      Object.assign(cut, {muted: kept.cut.muted || [], quiet: Boolean(kept.cut.quiet), parts: kept.cuts[""]});
      cuts = kept.cuts;
      position = cut.parts[0][0];
      extra = (kept.extra || []).filter((id) => formats.some((x) => x.id === id));
      const known_ = formats.find((x) => x.id === kept.format);
      if (kept.first === first.id && known_ && kept.chosen) {
        format = kept.format;
        Object.assign(f, recipeOf(kept.own ? kept.f : known_), {sound: Boolean(kept.f.sound)});
        picked = true;
      }
      if (cut.quiet) f.sound = false;
    }
  } catch (error) { /* then from the beginning */ }
  const begun = JSON.stringify([f, format]);

  const past = [], future = [], state = () => JSON.stringify({muted: cut.muted, quiet: cut.quiet, cuts, aim, extra, f, format});
  let present = state();
  const back = (into, out) => () => {
    if (!out.length) return;
    into.push(present);
    present = out.pop();
    const was = JSON.parse(present);
    ({cuts, aim, extra} = was);
    Object.assign(cut, {muted: was.muted, quiet: was.quiet, parts: cuts[aim]});
    for (const key of Object.keys(f)) f[key] = was.f[key];
    format = was.format;
    parts.draw();
    after();
  };

  const button = (picture, label, act, text) => el("button", {type: "button", class: "tool", title: label, "aria-label": text ? null : label, onclick: act}, icon(picture), text ? el("span", {}, text) : null);

  // *** what is seen ***

  const board = new Board(d, (what, value) => {
    if (what === "moved") { if (!holding && !board.wants) tell(value); }
    else if (what === "playing") playing();
  });
  board.position = position;
  let holding = false;
  const line = filmLine(d, cut, (what, s) => {
    if (what === "hold") { holding = true; if (board.wants) { board.pause(); line.paused = true; } }
    if (what === "seek") { position = s; time.textContent = tenths(s); seekSoon(s); }
    if (what === "change") fields();
    if (what === "done" || what === "let go") {
      holding = false;
      board.seek(position);
      if (what === "done") changed();
      if (line.paused && what === "let go") { line.paused = false; board.play(); }
      line.paused = false;
    }
  }, el("span", {}, button("minus", "Show more of the drive (-)", () => line.zoom(1.7)), button("plus", "Look closer (+)", () => line.zoom(1 / 1.7)), button("full", "Show the chosen part", () => line.fit()),
    button("film", "Show the whole drive", () => line.look(0, total))));
  let soon = null;
  const seekSoon = (s) => { if (!soon) soon = setTimeout(() => { soon = null; if (!gone) board.seek(position); }, 90); };

  function tell(s) {
    position = s;
    time.textContent = tenths(s);
    line.move(s, board.wants);
    const silent = cut.muted.some(([a, b]) => s >= a && s < b);
    says(muting, silent ? "sound" : "mute", silent ? "Unmute" : "Mute part", silent);
    const gap = gapAt(s);
    says(cutting, gap ? gap.short ? "undo" : "plus" : "cut", gap ? gap.short ? "Bring back" : "Add part" : "Cut out", Boolean(gap));
    if (at_part !== partFor(s)) fields();
    if (board.silent !== silent) { board.silent = silent; board.hear(); }
  }
  // what a button does here. Only when it changes, as this runs with every picture
  function says(which, picture_, text, on) {
    if (which.dataset.says === text) return;
    which.dataset.says = text;
    which.classList.toggle("on", on);
    fill(which, icon(picture_), el("span", {}, text));
  }
  const inPart = (s) => cut.parts.findIndex(([a, b]) => s >= a - 0.001 && s < b - 0.001);
  const away = (s, [a, b]) => Math.max(a - s, s - b, 0);
  function partFor(s) {  // the part that is meant: the one at the playhead, or else the nearest
    const i = inPart(s);
    return i >= 0 ? i : cut.parts.reduce((best, one, n) => away(s, one) < away(s, cut.parts[best]) ? n : best, 0);
  }
  function gapAt(s) {  // what is left out around this moment. short: between two parts, and little enough to be brought back as a whole
    if (inPart(s) >= 0) return null;
    const after = cut.parts.findIndex(([a]) => a > s), n = after < 0 ? cut.parts.length : after, a = cut.parts[n - 1]?.[1] ?? 0, b = cut.parts[n]?.[0] ?? total;
    return {n, a, b, short: n > 0 && n < cut.parts.length && b - a <= NEW};
  }
  function loop() {  // while it plays: the line moves with every picture, and the end is the end
    looping = requestAnimationFrame(loop);
    if (!board.lead || holding || board.lead.wanted !== null || board.lead.video.seeking) return;
    const s = board.ensemble.now(), i = cut.parts.findIndex(([, b]) => position < b && s >= b - 0.02);
    if (i >= 0 && cut.parts[i + 1]) return tell(board.seek(cut.parts[i + 1][0]));  // over what is left out
    if (i >= 0) {
      const last = Math.max(cut.parts[i][0], cut.parts[i][1] - FRAME);
      board.pause();
      board.seek(last);
      return tell(last);
    }
    tell(s);
  }
  function playing() {
    cancelAnimationFrame(looping);
    if (board.wants) looping = requestAnimationFrame(loop);
    fill(play, icon(board.wants ? "pause" : "play"));
    play.setAttribute("aria-label", board.wants ? "Pause" : "Play");
  }
  function go(s) {
    if (result) back_();
    position = Math.min(total, Math.max(0, s));
    tell(board.seek(position));
    line.reveal(position);
  }
  function toggle() {
    if (result) return result.view.playing ? result.view.pause() : result.view.go();
    if (board.wants) return board.pause();
    const end = cut.parts[cut.parts.length - 1][1];
    if (position >= end - 2 * FRAME && position <= end + 0.01) go(cut.parts[0][0]);
    board.play();
  }

  const play = button("play", "Play", toggle), time = el("output", {class: "at"}, tenths(position));
  const muting = button("mute", "Mute a part, or unmute it (M)", () => {
    const at_ = cut.muted.findIndex(([a, b]) => position >= a && position < b);
    if (at_ >= 0) cut.muted.splice(at_, 1);
    else {
      const long_ = few(), [begin_, end_] = cut.parts[partFor(position)];  // at the end of the video it is the end that is meant, not the nothing after it
      const last = Math.max(begin_, ...cut.muted.map(([, x]) => x).filter((x) => x <= position)), a = Math.max(last, Math.min(position, end_ - long_));
      const next = Math.min(end_, ...cut.muted.map(([x]) => x).filter((x) => x > a));
      if (next - a < 0.2) return;
      cut.muted.push([pointSpan(a), pointSpan(Math.min(next, a + long_))]);
      cut.muted.sort((p, q) => p[0] - q[0]);
    }
    f.sound = true;
    cut.quiet = false;
    changed();
  }, "Mute part");
  // seconds that are cut out or muted at first: enough of them to see and to take hold of
  function few() { return Math.max(1, Math.min(5, (line.view.to - line.view.from) / 8)); }
  // The part at the playhead begins here. In what is left out it is the next one; after the last one another part begins, unless there is only one
  const between = (i) => [cut.parts[i - 1]?.[1] ?? 0, cut.parts[i + 1]?.[0] ?? total];
  function setIn() {
    const gap = gapAt(position), i = gap ? Math.min(gap.n, cut.parts.length - 1) : inPart(position);
    if (gap && gap.n === cut.parts.length && gap.n > 1) return add(position);
    const [, high] = between(i), one = cut.parts[i];
    one[0] = pointSpan(Math.min(position, high - LEAST));
    if (one[1] < one[0] + LEAST) one[1] = pointSpan(Math.min(high, one[0] + NEW));
    changed();
  }
  function setOut() {
    const gap = gapAt(position), i = gap ? Math.max(gap.n - 1, 0) : inPart(position);
    if (gap && gap.n === 0 && cut.parts.length > 1) return add(position - NEW);
    const [low] = between(i), one = cut.parts[i];
    one[1] = pointSpan(Math.max(position, low + LEAST));
    if (one[0] > one[1] - LEAST) one[0] = pointSpan(Math.max(low, one[1] - NEW));
    changed();
  }
  function add(s) {  // one more part, in what is left out there
    const gap = gapAt(position);
    if (!gap || cut.parts.length >= MOST_PARTS) return toast(MOST_PARTS + " parts are the most.");
    const a = Math.max(gap.a, Math.min(s, gap.b - LEAST)), b = Math.min(gap.b, a + NEW);
    if (b - a < LEAST) return;
    cut.parts.push([pointSpan(a), pointSpan(b)]);
    changed();
  }
  const cutting = button("cut", "Cut out a part here, bring it back, or add another one (X)", () => {
    const gap = gapAt(position);
    if (gap?.short) { cut.parts.push([gap.a, gap.b]); return changed(); }
    if (gap) return add(position);
    const i = inPart(position), [a, b] = cut.parts[i], long_ = few();
    let from_ = Math.max(a, Math.min(position, b - long_)), to_ = Math.min(b, from_ + long_);
    if (from_ - a < LEAST) from_ = a;
    if (b - to_ < LEAST) to_ = b;
    if (from_ === a && to_ === b && cut.parts.length === 1) return toast("Something has to stay in the video.");
    const left = [[a, from_], [to_, b]].filter(([p, q]) => q > p).map((one) => one.map(pointSpan));
    if (cut.parts.length + left.length - 1 > MOST_PARTS) return toast(MOST_PARTS + " parts are the most.");
    cut.parts.splice(i, 1, ...left);
    changed();
  }, "Cut out");
  const undo = button("undo", "Undo (Ctrl+Z)", back(future, past)), redo = button("refresh", "Redo (Ctrl+Y)", back(past, future));
  const bench = el("div", {class: "transport"},
    el("div", {}, button("rewind", "To the start of the video", () => go(cut.parts[0][0])), play, button("back", "One picture back (,)", () => { board.pause(); go(position - FRAME); }), time,
      button("next", "One picture on (.)", () => { board.pause(); go(position + FRAME); })),
    el("div", {}, undo, redo));
  const tools = el("div", {class: "transport"}, el("div", {}, button("from", "Start here (I)", setIn, "Start here"), button("to", "End here (O)", setOut, "End here"), cutting, muting));

  const field = (label, act) => {
    const input = el("input", {type: "text", inputmode: "decimal", autocomplete: "off", "aria-label": label, onchange: () => { const s = readTime(input.value); if (s !== null) act(s); changed(); }, onfocus: () => input.select()});
    return input;
  };
  let at_part = 0;  // whose start and end are in the fields
  const starts = field("Start", (s) => {
    const one = cut.parts[at_part], [low, high] = between(at_part);
    one[0] = pointSpan(Math.max(low, Math.min(s, high - LEAST)));
    if (one[1] < one[0] + LEAST) one[1] = pointSpan(Math.min(high, one[0] + NEW));
    position = one[0];
  });
  const ends = field("End", (s) => {
    const one = cut.parts[at_part], [low, high] = between(at_part);
    one[1] = pointSpan(Math.min(high, Math.max(low + LEAST, s)));
    if (one[0] > one[1] - LEAST) one[0] = pointSpan(Math.max(low, one[1] - NEW));
    if (away(position, one) > 0) position = Math.max(one[0], one[1] - FRAME);
  });
  const lasts = el("b", {}), names_ = [el("span", {}), el("span", {}), el("span", {})], list = el("div", {class: "rows parts-list", role: "group", "aria-label": "Parts of the video"});
  function fields() {
    at_part = partFor(position);
    const [a, b] = cut.parts[at_part], many = cut.parts.length > 1;
    if (document.activeElement !== starts) starts.value = tenths(a);
    if (document.activeElement !== ends) ends.value = tenths(b);
    lasts.textContent = tenths(lengthOf(cut.parts));
    names_.forEach((one, i) => { one.textContent = [many ? "Start of part " + (at_part + 1) : "Start", many ? "End of part " + (at_part + 1) : "End", many ? "Length of all" : "Length"][i]; });
    list.hidden = !many;
    // while something is dragged the rows stay, and only what they say changes
    const rows = many ? cut.parts.map(([p, q], i) => [i, "Part " + (i + 1), tenths(p) + " to " + tenths(q), long(q - p)]) : [];
    if (list.children.length !== rows.length) fill(list, rows.map(([i]) => el("div", {class: "row"},
      el("button", {type: "button", class: "grow plain", title: "Go there", onclick: () => go(cut.parts[i][0])}, el("b", {}), el("span", {})), el("span", {class: "muted"}),
      el("button", {type: "button", class: "tool", "aria-label": "Leave part " + (i + 1) + " out", title: "Leave it out", onclick: () => { cut.parts.splice(i, 1); changed(); }}, icon("close")))));
    rows.forEach(([i, name_, when, much]) => {
      const row = list.children[i];
      row.querySelector("b").textContent = name_;
      row.querySelector(".plain span").textContent = when;
      row.querySelector(".muted").textContent = much;
      if (i === at_part) row.setAttribute("aria-current", "true"); else row.removeAttribute("aria-current");
    });
  }

  // *** cuts of its own for another format ***

  const nameOf = (id) => whole.find((x) => x.id === (id || format))?.name || "Video";
  const shownNow = () => { const other = aim && whole.find((x) => x.id === aim); return fits(other ? among(other, f.cameras) : f); };
  const whose = el("div", {class: "whose", hidden: ""});
  function take(id) {  // whose parts are on the line
    if (id === aim || !cuts[id]) return;
    aim = id;
    cut.parts = cuts[id];
    changed();
    go(cut.parts[0][0]);
  }
  function owners() {
    for (const id of Object.keys(cuts)) if (id && !extra.includes(id)) delete cuts[id];
    if (!cuts[aim]) aim = "";
    cut.parts = cuts[aim];
    const ids = Object.keys(cuts);
    whose.hidden = ids.length < 2;
    fill(whose, ids.length < 2 ? null : [el("span", {class: "muted"}, "Parts of"), el("div", {class: "segments", role: "group", "aria-label": "Whose parts are on the line"}, ids.map((id) =>
      el("button", {type: "button", "aria-pressed": String(id === aim), onclick: () => take(id)}, nameOf(id))))]);
  }

  // *** the exact result ***

  const recipe = (value, [[start, end], ...then] = cuts[""]) => ({...value, start, end, muted: cut.muted, ...(then.length ? {then} : {})});
  const address = (value, all) => base + "/cut/" + name + "/" + specOf(recipe(value, all)) + "/";
  const picture = el("div", {class: "try"}, board.box), progress = el("div", {class: "progress", hidden: ""});
  const modes = ["Edit", "Result"].map((text, i) => el("button", {type: "button", "aria-pressed": String(!i), onclick: () => i ? forward() : back_()}, text));

  function back_() {
    if (!result) return;
    const at_ = result.view.feed ? result.view.feed.position : position;
    result.view.stop();
    result.view.box.remove();
    result = null;
    progress.hidden = true;
    board.box.hidden = bench.hidden = false;
    modes.forEach((m, i) => m.setAttribute("aria-pressed", String(!i)));
    tell(board.seek(Math.min(total, at_)));
  }

  function forward() {
    if (result) return;
    board.pause();
    const where = address(shownNow(), cut.parts), mine = result = {view: cinema(where, {title: "Result", poster: where + "still.jpg", waits: base ? "Your PC is making this part" : "Making this part of the video"})};
    board.box.hidden = bench.hidden = true;
    picture.append(mine.view.box);
    modes.forEach((m, i) => m.setAttribute("aria-pressed", String(Boolean(i))));
    mine.view.open(where, cut.parts[0][0], told?.where === where && told.made < told.of ? told : null);
    mine.view.go();
    follow(where, () => mine === result && !gone);
  }

  // keeps the server making it for as long as somebody waits for it
  async function follow(where, still) {
    progress.hidden = false;
    for (;;) {
      let now_;
      try {
        now_ = await patiently(() => get(where + "state.json?make=1"), still, (text) => fill(progress, el("span", {}, text)));
      } catch (error) {
        if (still()) fill(progress, el("span", {}, error instanceof Offline ? "Waiting for a connection." : error.message));
        if (!still() || !(error instanceof Offline)) return;
        await wait(3000);
        continue;
      }
      if (!still()) return;
      if (now_.problem) return fill(progress, el("span", {}, now_.problem));
      const done = now_.made === now_.of;
      if (!aim) facts_(now_, where);
      result.view.drove(seen_(now_));  // as whoever has the link sees it
      if (done) result.view.finished();
      const far = Math.floor(100 * now_.made / now_.of) + " %.";
      fill(progress, el("span", {}, done ? "This is exactly what gets sent: " + bytes(now_.size) + "." : result.view.arranged ? "This is how it looks. The file is being made: " + far : "It plays while it is being made: " + far),
        done ? el("a", {class: "button", href: where + "video.mp4?download=1", download: ""}, icon("down"), "Save as a file") : meter(now_.made / now_.of, "Made"));
      if (done) return;
      await wait(1000);
      if (!still()) return;
    }
  }

  // *** what it comes to ***

  const summary = el("div", {class: "summary"}), warning = el("p", {class: "problem", role: "alert"});
  function facts_(now_, where) {
    told = {...now_, where};
    const muted = !f.sound ? "no sound" : !now_.hasSound ? "no sound: none was recorded" : !now_.sound ? "no sound: all of it is muted" : cut.muted.length ? "sound, with " + count(cut.muted.length, "muted part") : "with sound";
    const all = cuts[""], wanted = lengthOf(all), missing = now_.seconds < wanted - 1 ? " (" + long(wanted - now_.seconds) + " of it wasn't recorded)" : "";
    fill(summary, el("p", {class: "large"}, tenths(now_.seconds) + (all.length > 1 ? " in " + count(all.length, "part") : ""), el("span", {class: "muted"}, "about " + bytes(now_.size))),
      el("p", {class: "soft"}, seenBy(now_.cameras) + ", " + muted + ". " + now_.width + " × " + now_.height + (f.codec === "hevc" ? ", HEVC" : "") + missing + "."));
    const parts_ = Object.values(cuts).flat(), early = parts_.some(([a]) => a < HOME), late = parts_.some(([, b]) => b > total - HOME);
    const alarms = [early || late ? "It shows the " + (early && late ? "first and the last" : early ? "first" : "last") + " two minutes of the drive, and so perhaps where you live or park. The picture that chats show for a link stays there, also when the link has ended." : null,
      now_.cameras.includes("cabin") ? "The cabin camera shows who is in the car." : null, now_.sound ? "What was said in the car can be heard." : null,
      now_.lacking.length ? "This part has no video from: " + seenBy(now_.lacking) + "." : null].filter(Boolean);
    fill(privacy, alarms.map((text) => el("span", {}, text)));
    privacy.hidden = !alarms.length;
    line.mute(!f.sound);
    warning.textContent = now_.seconds > LONGEST_LINK ? "A link can show at most 3 hours. Choose a shorter part." : "";
    make.disabled = now_.seconds > LONGEST_LINK;
  }
  async function estimate() {
    const mine = ++stale, still = () => mine === stale && !gone;
    try {
      const where = address(fits(f)), now_ = await patiently(() => get(where + "state.json"), still, (text) => fill(summary, el("p", {class: "soft"}, text)));
      if (still()) facts_(now_, where);
    } catch (error) {
      if (!still()) return;
      fill(summary, el("p", {class: "soft"}, error instanceof Offline ? "No connection at the moment." : error.message));
      make.disabled = !(error instanceof Offline);
      timer = setTimeout(estimate, 6000);  // a computer that is busy answers later, and nobody should have to change something for that
    }
  }

  function changed() {  // one step of the user is over
    cut.parts = cuts[aim] = joined(cut.parts);
    const next = state();
    touched = true;
    if (next !== present) { past.push(present); present = next; future.length = 0; if (past.length > 200) past.shift(); }
    after();
  }
  function after() {
    if (result) back_();
    if (touched && !link) try {  // who only looked keeps nothing, or a format that is used first from now on wouldn't be
      const mine = whole.find((x) => x.id === format);
      sessionStorage.setItem(here_, JSON.stringify({cut: {muted: cut.muted, quiet: cut.quiet}, cuts, extra, f, format, first: first.id, chosen: picked || JSON.stringify([f, format]) !== begun, own: !(mine && same(mine))}));
    } catch (error) { /* then it is gone after a reload */ }
    undo.disabled = !past.length;
    redo.disabled = !future.length;
    owners();
    fields();
    line.mute(!f.sound);
    line.draw();
    board.arrange(shownNow());
    tell(position);
    known();
    sounds_();
    clearTimeout(timer);
    timer = setTimeout(estimate, 350);
  }

  // *** the format ***

  const picks = el("div", {class: "picks", role: "group", "aria-label": "Video format"}), more = el("div", {class: "actions"});
  const same = (x) => JSON.stringify({...recipeOf(x), sound: true}) === JSON.stringify({...recipeOf(f), sound: true});  // the sound is chosen below
  const gap = el("p", {class: "lacks", role: "status", hidden: ""});
  function gaps() {  // in front of everybody, and not only in the picture: this isn't what the format is meant to show
    const none = lacks(f), rest = f.cameras.filter(has);
    gap.hidden = !none.length;
    if (!none.length) return;
    const why = [...new Set(none.map((c) => whyNot(d, c)))].join("; "), later_ = source === "cloud" && /yet|still/.test(why);
    fill(gap, el("b", {}, "No video from " + listed_(none) + " here"), " (" + why + "). ", rest.length ? "So this video shows only " + listed_(rest) + ". " : "So this video shows " + VIEWS[fits(f).cameras[0]] + " instead. ",
      later_ ? "The 3X sends the full videos over Wi-Fi, unless it is set to send only the small ones. A link that you make now can get them later: Share says when they are here." : null);
  }
  function known() {
    const mine = whole.find((x) => x.id === format), as_ = mine && same(mine);
    const before = picks.scrollLeft, here_ = picks.contains(document.activeElement);
    fill(picks, whole.map((x) => el("button", {type: "button", class: "pick", "aria-pressed": String(x.id === format), onclick: () => {
      format = x.id;
      aim = "";
      cut.parts = cuts[""];
      Object.assign(f, recipeOf(x));
      if (cut.quiet) f.sound = false;  // who left the sound out doesn't get it back with another format
      parts.draw();
      changed();
    }}, sketch(x, lacks(x)), el("span", {}, x.name, el("small", {}, x.id === format && !as_ ? "changed" : x.id.startsWith("link-") ? "as in the link" : lacks(x).length ? "without " + listed_(lacks(x)) : x.width + " × " + x.height)))),
    el("a", {class: "pick", href: "#/formats/new"}, el("span", {class: "sketch"}, icon("plus")), el("span", {}, "New format")));
    picks.scrollLeft = before;
    if (here_) picks.querySelector("[aria-pressed=true]")?.focus({preventScroll: true});
    requestAnimationFrame(() => {  // on a phone the row is wider than the screen
      const on = picks.querySelector("[aria-pressed=true]")?.getBoundingClientRect(), all = picks.getBoundingClientRect();
      if (on && all.width) picks.scrollLeft += Math.max(0, on.right + 40 - all.right) - Math.max(0, all.left + 40 - on.left);
    });
    fill(more, as_ ? null : [el("button", {type: "button", onclick: async () => {
      const called = await question({title: "Save as a format", text: "It can then be chosen wherever a video plays.", action: "Save", value: mine ? mine.name + " 2" : "My format"});
      if (!called) return;
      try {
        const answer = learnFormats(await post(FORMATS, {...f, name: called}));
        whole = [...theirs_, ...answer.formats];
        format = answer.saved;
        changed();
        toast("Saved as a format.");
      } catch (error) { toast(error.message); }
    }}, icon("plus"), "Save as a format"), mine ? el("button", {type: "button", onclick: () => { Object.assign(f, recipeOf(mine)); parts.draw(); changed(); }}, icon("undo"), "Back to “" + mine.name + "”") : null]);
    if (extra.some((id) => id === format || !whole.some((x) => x.id === id))) { extra = extra.filter((id) => id !== format && whole.some((x) => x.id === id)); owners(); }
    fill(others, whole.filter((x) => x.id !== format).map((x) => el("button", {type: "button", class: "choice", "aria-pressed": String(extra.includes(x.id)), onclick: () => {
      if (extra.includes(x.id)) extra = extra.filter((id) => id !== x.id);
      else if (extra.length < 3) extra = [...extra, x.id];
      else return toast("Three more is the most.");
      changed();
    }}, x.name)));
    fill(theirs, extra.map((id) => el("div", {class: "row"}, el("span", {class: "grow"}, nameOf(id), el("small", {}, cuts[id] ? count(cuts[id].length, "part") + " of its own, " + tenths(lengthOf(cuts[id])) : "The same parts of the drive")),
      el("button", {type: "button", onclick: () => {
        if (cuts[id]) { delete cuts[id]; if (aim === id) { aim = ""; cut.parts = cuts[""]; } return changed(); }
        cuts[id] = cuts[""].map((one) => [...one]);
        take(id);
        line.box.scrollIntoView({block: "center", behavior: "smooth"});
        toast("What you cut now is only for “" + nameOf(id) + "”.");
      }}, cuts[id] ? "Same as the first" : "Own cuts"))));
    gaps();
  }
  const parts = controls(f, () => { aim = ""; cut.parts = cuts[""]; changed(); }, {views: d.views, inEditor: true});
  whole = [...theirs_, ...formats];

  // *** the sound ***

  const sound = el("div", {class: "sound"});
  function sounds_() {
    const none = told && !told.hasSound;
    fill(sound, el("div", {class: "choices"}, [[true, "sound", "With sound"], [false, "mute", "Without"]].map(([on, picture_, text]) =>
      el("button", {type: "button", class: "choice", "aria-pressed": String(f.sound === on), onclick: () => { f.sound = on; cut.quiet = !on; changed(); }}, icon(picture_), text))),
    none ? el("p", {class: "problem"}, "This drive was recorded without sound, so the video has none.") :
      !f.sound ? el("p", {class: "muted"}, "The video gets no sound track at all.") :
        cut.muted.length ? el("div", {class: "rows"}, cut.muted.map(([a, b], i) => el("div", {class: "row"}, icon("mute"), el("button", {type: "button", class: "grow plain", title: "Go there", onclick: () => go(a)}, "Muted from " + tenths(a) + " to " + tenths(b)),
          el("button", {type: "button", class: "tool", "aria-label": "Remove this muted part", title: "Remove", onclick: () => { cut.muted.splice(i, 1); changed(); }}, icon("close"))))) :
          el("p", {class: "muted"}, "To silence only a part of it, go there on the line and press “Mute part”. Its ends can be dragged."));
  }

  // *** the link ***

  const title = el("input", {type: "text", id: "link-title", maxlength: 80, autocomplete: "off", placeholder: "Shared video"});
  const until = el("select", {id: "link-until"}, ENDS.map(([s, text]) => el("option", {value: s, selected: s === 30 * 86400 ? "" : null}, text)));
  const password = el("input", {type: "text", id: "link-password", maxlength: 128, autocomplete: "off", autocapitalize: "none", spellcheck: "false", placeholder: "None"});
  const redraw = () => { if (result) result.view.drove(seen_(told)); };
  const shows = el("input", {type: "checkbox", id: "link-engaged", checked: "", onchange: redraw}), marks = el("input", {type: "checkbox", id: "link-touches", onchange: redraw});
  const seen_ = (now_) => now_ && (shows.checked || marks.checked) ? {engaged: shows.checked ? now_.engaged : null, touches: marks.checked ? now_.touches : null, unsure: now_.unsure} : null;
  const download = el("input", {type: "checkbox", id: "link-download", checked: ""}), others = el("div", {class: "choices"}), theirs = el("div", {class: "rows"}), privacy = el("p", {class: "privacy", hidden: ""}), make = el("button", {class: "main wide", type: "submit"}, icon("link"), link ? "Save the link" : "Create link");
  const unprotect = el("input", {type: "checkbox", id: "link-unprotect"});
  if (link) {
    title.value = link.title;
    fill(until, el("option", {value: ""}, link.expires ? "Until " + dated(link.expires) : "Never ends"), ENDS.map(([s, text]) => el("option", {value: s}, s ? text + " from now" : "Never ends")));
    password.placeholder = link.password ? "Unchanged" : "None";
    download.checked = link.download;
    shows.checked = link.engaged;
    marks.checked = link.touches;
  }
  const form = el("form", {class: "panel form link-form", onsubmit: async (event) => {
    event.preventDefault();
    warning.textContent = "";
    make.disabled = true;
    try {
      const chosen_ = whole.find((x) => x.id === format), videos = [{name: chosen_ && same(chosen_) ? chosen_.name : "Video", recipe: recipe(fits(f))},
        ...extra.map((id) => whole.find((x) => x.id === id)).filter(Boolean).map((x) => ({name: x.name, recipe: recipe(fits(among(x, f.cameras)), cuts[x.id]), ...(cuts[x.id] ? {own: true} : {})}))];
      const settings = {title: title.value, download: download.checked, engaged: shows.checked, touches: marks.checked};
      if (link) {
        if (until.value !== "") settings.expires = Number(until.value);
        if (password.value || unprotect.checked) settings.password = unprotect.checked ? "" : password.value;
        await patiently(() => post("/api/shares/" + link.id, {...settings, sound: videos[0].recipe.sound, videos}), () => !gone);
        if (alive()) { toast("Saved. The address is the same."); location.hash = "#/links"; }
      } else {
        const answer = await patiently(() => post("/api/shares", {source, drive: name, ...settings, expires: Number(until.value), password: password.value, videos}), () => !gone);
        try { sessionStorage.removeItem(here_); } catch (error) { /* then it is offered once more */ }
        if (alive()) linkReady(answer.share, answer.site, password.value);
      }
    } catch (error) { warning.textContent = error instanceof Offline ? (link ? "No connection, so nothing is saved." : "No connection, so there is no link yet.") : error.message; }
    make.disabled = false;
  }}, el("h2", {}, link ? "Change the link" : "Link"), summary, el("label", {for: "link-title"}, "Title, seen by whoever has the link"), title,
  el("div", {class: "pair"}, el("div", {}, el("label", {for: "link-until"}, "Works for"), until), el("div", {}, el("label", {for: "link-password"}, "Password"), password)),
  link?.password ? el("label", {class: "check", for: "link-unprotect"}, unprotect, el("span", {}, "Remove the password")) : null,
  el("label", {class: "check", for: "link-download"}, download, el("span", {}, "They can save the video")),
  el("label", {class: "check", for: "link-engaged"}, shows, el("span", {}, "They see where WhiskersPilot was on")),
  el("label", {class: "check", for: "link-touches"}, marks, el("span", {}, "They see where you touched the wheel, gas or brake")),
  el("details", {class: "fold"}, el("summary", {}, "Offer other formats too"), el("p", {class: "muted"}, "Whoever has the link can switch between them. They never show a camera or sound that you left out, and the same parts of the drive unless you cut one differently."), others, theirs),
  privacy, warning, make, el("p", {class: "muted"}, source === "archive" ? "It plays from your PC, so only while that is on. You can end it at any time under Share." : "It plays from the cloud at any time, also when the drive is deleted. You can end it at any time under Share."));

  here.leave = () => { gone = true; stale++; clearTimeout(timer); clearTimeout(soon); cancelAnimationFrame(looping); result?.view.stop(); board.stop(); line.stop(); };
  here.control = (key, shift) => {  // with Ctrl or the Command key
    if (key !== "z" && key !== "y") return false;
    (key === "y" || shift ? redo : undo).click();
    return true;
  };
  here.keys = (key) => {
    if (key === " " || key === "k") toggle();
    else if (key === "i") setIn();
    else if (key === "o") setOut();
    else if (key === "m") muting.click();
    else if (key === "x") cutting.click();
    else if (key === "," || key === ".") { board.pause(); go(position + (key === "," ? -FRAME : FRAME)); }
    else if (key === "ArrowLeft" || key === "ArrowRight") go(position + (key === "ArrowLeft" ? -1 : 1));
    else if (key === "j" || key === "l") go(position + (key === "j" ? -10 : 10));
    else if (key === "Home") go(cut.parts[0][0]);
    else if (key === "End") go(cut.parts[cut.parts.length - 1][1] - FRAME);
    else if (key === "+" || key === "=") line.zoom(1 / 1.7);
    else if (key === "-") line.zoom(1.7);
    else return false;
    return true;
  };

  const shown = el("div", {class: "segments", role: "group", "aria-label": "What is shown"}, modes);
  show(el("div", {class: "crumbs"}, el("a", {class: "back", href: from.drive + name}, icon("back"), "The drive"), shown, el("div", {class: "heading"}, el("div", {}, el("h1", {}, link ? "Change a link" : "Make a video"),
    el("p", {class: "soft"}, [d.title, dated(d.time || d.added), source === "archive" ? "archive" : null].filter(Boolean).join(", "))))),
  el("div", {class: "bench editor"}, el("div", {class: "showing"},
    picture, progress, bench, whose, line.box,
    el("div", {class: "under"}, tools, el("div", {class: "trim"}, el("label", {}, names_[0], starts), el("label", {}, names_[1], ends), el("p", {}, names_[2], lasts))), list),
  el("div", {class: "editing"}, el("section", {class: "panel"}, el("h2", {}, "Format"), picks, gap, more, parts.front, el("details", {class: "fold"}, el("summary", {}, "Size, quality and codec"), parts.rest)),
    panel("Sound", sound), form)));
  if (total <= 300) line.look(0, total);
  else { const a = cut.parts[0][0], b = cut.parts[cut.parts.length - 1][1]; line.look(a - (b - a), b + (b - a)); }
  after();
  board.seek(position);
}
