"use strict";
// Making a video of a part of a drive: from when to when on one line, which cameras, where nothing may be heard, in which format, and for whom.
// While somebody is choosing, the cameras' own videos are arranged in the page (Board in formats.js). "Result" plays what the server makes of it, and that
// is what a link shows and a file holds, piece for piece.

const FRAME = 0.05, LONGEST_LINK = 3 * 3600;
const ENDS = [[86400, "1 day"], [7 * 86400, "1 week"], [30 * 86400, "30 days"], [90 * 86400, "90 days"], [0, "Never"]];

const tenths = (s) => { const t = Math.round(s * 10) / 10; return clock(t) + "." + Math.round(t * 10) % 10; };
function readTime(text) {  // 1:02:03.5, 2:03 or 12.5
  const parts = String(text).trim().split(":").map((p) => p.trim() === "" ? NaN : Number(p));
  return parts.length > 3 || parts.some((n) => !Number.isFinite(n) || n < 0) ? null : parts.reduce((sum, n) => sum * 60 + n, 0);
}
const framed = (s) => Math.round(s / FRAME) * FRAME;
const pointSpan = (s) => Math.round(s * 1000) / 1000;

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

// cut: {start, end, muted}, changed in place. say("seek", s), say("change"), say("done")
// more: what stands beside the small line of the whole drive
function filmLine(d, cut, say, more) {
  const total = Math.max(1, d.seconds), marks = (Array.isArray(d.record?.marks) ? d.record.marks : []).map((m) => Number.isFinite(m.seconds) ? m.seconds : (m.segment || 0) * 60);
  const view = {from: 0, to: total}, strips = new Map(), waves = new Map(), later = inTurns(3);
  let head = cut.start, queued = false, silent = false, stopped = false, held = null, panning = null;
  const film = el("canvas", {class: "film"}), wave = el("canvas", {class: "wave"}), ruler = el("div", {class: "ruler", "aria-hidden": "true"}), parts = el("div", {class: "parts"});
  const dims = [el("i", {class: "dim"}), el("i", {class: "dim"})], frame = el("i", {class: "chosen"}), now = el("i", {class: "head"});
  const grip = (which, label) => el("button", {type: "button", class: "grip " + which, role: "slider", "aria-label": label, "aria-valuemin": 0, "aria-valuemax": Math.round(total)}, el("i", {}));
  const from = grip("from", "Start of the video"), to = grip("to", "End of the video");
  const quiet = el("p", {class: "no-sound", hidden: ""}, "This drive was recorded without sound");
  const main = el("div", {class: "line"}, ruler, film, wave, quiet, parts, dims, frame, from, to, now);
  const part = el("i", {class: "window"}), piece = el("i", {class: "piece"}), over = el("div", {class: "over", title: "The whole drive"}, piece, part);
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

  function strip(minute) {
    if (!strips.has(minute)) {
      strips.set(minute, null);
      later(() => new Promise((done) => {
        if (stopped) return done();
        const picture = new Image();
        picture.onload = () => { strips.set(minute, picture); draw(); done(); };
        picture.onerror = () => done();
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
        waves.set(minute, await patiently(() => get(d.base + "/wave/" + d.drive + "/" + minute + ".json"), () => !stopped));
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

  const inMuted = (s) => cut.muted.some(([a, b]) => s >= a && s < b);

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
      const heard = !silent && known.sound && a >= cut.start && a < cut.end && !inMuted(a), h = known.sound ? Math.max(2, Math.sqrt(loud / 100) * (tall - 8)) : 1;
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
    const left = Math.max(-60, x(cut.start)), right = Math.min(w + 60, x(cut.end));
    dims[0].style.width = Math.max(0, left) + "px";
    dims[1].style.left = Math.max(0, right) + "px";
    frame.style.left = left + "px";
    frame.style.width = Math.max(1, right - left) + "px";
    from.style.left = left + "px";
    to.style.left = right + "px";
    for (const [handle, s] of [[from, cut.start], [to, cut.end]]) {
      handle.setAttribute("aria-valuenow", Math.round(s));
      handle.setAttribute("aria-valuetext", tenths(s));
    }
    if (parts.children.length !== cut.muted.length) fill(parts, cut.muted.map((_, i) => el("span", {class: "muted-part", "data-part": i}, el("i", {"data-edge": 0}), icon("mute"), el("i", {"data-edge": 1}))));
    cut.muted.forEach(([a, b], i) => {
      parts.children[i].style.left = x(a) + "px";
      parts.children[i].style.width = Math.max(2, x(b) - x(a)) + "px";
    });
    part.style.left = 100 * view.from / total + "%";
    part.style.width = 100 * span() / total + "%";
    part.hidden = span() > total - 0.01;
    piece.style.left = 100 * cut.start / total + "%";
    piece.style.width = 100 * (cut.end - cut.start) / total + "%";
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
    const best = [head, ...marks, 0, total].filter((m) => Math.abs(m - s) < near).sort((a, b) => Math.abs(a - s) - Math.abs(b - s))[0];
    return best ?? s;
  }

  function moved(px) {
    let s = Math.min(total, Math.max(0, at(px)));
    if (held.what === "head") {
      head = framed(s);
      point();
      return say("seek", head);
    }
    if (held.what === "from" || held.what === "to") {
      s = framed(sticks(s - held.off));
      if (held.what === "from") cut.start = pointSpan(Math.max(0, Math.min(s, cut.end - 0.5)));
      else cut.end = pointSpan(Math.min(total, Math.max(s, cut.start + 0.5)));
      head = held.what === "from" ? cut.start : Math.max(cut.start, cut.end - FRAME);
    } else {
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
    held = handle ? {what: handle === from ? "from" : "to", off: at(px) - (handle === from ? cut.start : cut.end)} :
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

  for (const handle of [from, to]) handle.addEventListener("keydown", (event) => {
    const step = {ArrowLeft: -FRAME, ArrowRight: FRAME, ArrowDown: -1, ArrowUp: 1, PageDown: -10, PageUp: 10}[event.key];
    if (!step) return;
    event.preventDefault();
    event.stopPropagation();
    held = {what: handle === from ? "from" : "to", off: 0};
    if (handle === from) cut.start = pointSpan(Math.max(0, Math.min(framed(cut.start + step), cut.end - 0.5)));
    else cut.end = pointSpan(Math.min(total, Math.max(framed(cut.end + step), cut.start + 0.5)));
    head = handle === from ? cut.start : Math.max(cut.start, cut.end - FRAME);
    held = null;
    show_(head);
    say("seek", head);
    say("change");
    say("done");
  });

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
    fit: () => { const more = Math.max(1, (cut.end - cut.start) * 0.15); look(cut.start - more, cut.end + more); },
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
  const [d, {formats, favorite}] = await Promise.all([get(base + "/api/drives/" + name), formatList()]);
  if (!alive()) return;
  d.base = base;
  const total = Math.max(1, d.seconds), has = (camera) => Object.values((d.views || {})[camera] || {}).some((n) => n > 0);
  if (!Object.keys(VIEWS).some(has)) return lost("There is no video of this drive here.");

  // what is being made. All of it is in cut and f, and every step of it can be undone
  const asked = Number(new URLSearchParams(query).get("at")), around = Number.isFinite(asked) && asked > 0 ? asked : null;
  const start = around === null ? 0 : Math.max(0, Math.min(around - 10, total - 30)), cut = {start: pointSpan(framed(start)), end: pointSpan(Math.min(total, start + (around === null ? 60 : 30))), muted: [], quiet: false};
  const first = formats.find((x) => x.id === favorite) || formats[0], f = recipeOf(first);  // with all its cameras, also those that this drive has nothing from
  let format = first.id, extra = [], position = cut.start, result = null, stale = 0, gone = false, whole = null, told = null, timer = null, looping = null;
  const lacks = (value) => value.cameras.filter((c) => !has(c));
  // What is asked for: the server leaves out a camera that there is nothing from, and says so. With none of them there is still the drive to be seen
  const among = (x, cameras) => { const some = x.cameras.filter((c) => cameras.includes(c)); return {...recipeOf(x), cameras: some.length ? some : cameras.slice(0, 1), ...(some.length < 2 ? {layout: "single"} : {})}; };
  const fits = (value) => value.cameras.some(has) ? value : {...value, cameras: [Object.keys(VIEWS).find(has)], layout: "single"};
  let touched = false, picked = false;  // whether anything was changed here, and whether the format was chosen here before
  // What somebody changed here is still there after a reload. The format only if it was chosen here, and since then no other one was made the first one
  try {
    const kept = around === null && JSON.parse(sessionStorage.getItem(here_) || "null");
    if (kept && kept.cut.end <= total + 0.1) {
      Object.assign(cut, kept.cut);
      position = cut.start;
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

  const past = [], future = [], state = () => JSON.stringify({cut, f, format});
  let present = state();
  const back = (into, out) => () => {
    if (!out.length) return;
    into.push(present);
    present = out.pop();
    const was = JSON.parse(present);
    Object.assign(cut, was.cut);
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
    const inPart = cut.muted.findIndex(([a, b]) => s >= a && s < b);
    muting.classList.toggle("on", inPart >= 0);
    fill(muting, icon(inPart >= 0 ? "sound" : "mute"), el("span", {}, inPart >= 0 ? "Unmute" : "Mute part"));
    if (board.silent !== inPart >= 0) { board.silent = inPart >= 0; board.hear(); }
  }
  function loop() {  // while it plays: the line moves with every picture, and the end is the end
    looping = requestAnimationFrame(loop);
    if (!board.lead || holding || board.lead.wanted !== null || board.lead.video.seeking) return;
    const s = board.lead.position;
    if (position < cut.end && s >= cut.end - 0.02) {
      board.pause();
      board.seek(Math.max(cut.start, cut.end - FRAME));
      return tell(Math.max(cut.start, cut.end - FRAME));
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
    if (position >= cut.end - 2 * FRAME && position <= cut.end + 0.01) go(cut.start);
    board.play();
  }

  const play = button("play", "Play", toggle), time = el("output", {class: "at"}, tenths(position));
  const muting = button("mute", "Mute a part, or unmute it (M)", () => {
    const at_ = cut.muted.findIndex(([a, b]) => position >= a && position < b);
    if (at_ >= 0) cut.muted.splice(at_, 1);
    else {
      const long_ = Math.max(1, Math.min(5, (line.view.to - line.view.from) / 8));  // at the end of the video it is the end that is meant, not the nothing after it
      const last = Math.max(cut.start, ...cut.muted.map(([, x]) => x).filter((x) => x <= position)), a = Math.max(last, Math.min(position, cut.end - long_));
      const next = Math.min(cut.end, ...cut.muted.map(([x]) => x).filter((x) => x > a));
      if (next - a < 0.2) return;
      cut.muted.push([pointSpan(a), pointSpan(Math.min(next, a + long_))]);
      cut.muted.sort((p, q) => p[0] - q[0]);
    }
    f.sound = true;
    cut.quiet = false;
    changed();
  }, "Mute part");
  const setIn = () => { cut.start = pointSpan(Math.min(position, total - 0.5)); if (cut.end < cut.start + 0.5) cut.end = pointSpan(Math.min(total, cut.start + 30)); changed(); };
  const setOut = () => { cut.end = pointSpan(Math.max(position, 0.5)); if (cut.start > cut.end - 0.5) cut.start = pointSpan(Math.max(0, cut.end - 30)); changed(); };
  const undo = button("undo", "Undo (Ctrl+Z)", back(future, past)), redo = button("refresh", "Redo (Ctrl+Y)", back(past, future));
  const bench = el("div", {class: "transport"},
    el("div", {}, button("rewind", "To the start of the video", () => go(cut.start)), play, button("back", "One picture back (,)", () => { board.pause(); go(position - FRAME); }), time,
      button("next", "One picture on (.)", () => { board.pause(); go(position + FRAME); })),
    el("div", {}, undo, redo));
  const tools = el("div", {class: "transport"}, el("div", {}, button("from", "Start here (I)", setIn, "Start here"), button("to", "End here (O)", setOut, "End here"), muting));

  const field = (label, act) => {
    const input = el("input", {type: "text", inputmode: "decimal", autocomplete: "off", "aria-label": label, onchange: () => { const s = readTime(input.value); if (s !== null) act(s); changed(); }, onfocus: () => input.select()});
    return input;
  };
  const starts = field("Start", (s) => { cut.start = pointSpan(Math.max(0, Math.min(s, total - 0.5))); if (cut.end < cut.start + 0.5) cut.end = pointSpan(Math.min(total, cut.start + 30)); });
  const ends = field("End", (s) => { cut.end = pointSpan(Math.min(total, Math.max(0.5, s))); if (cut.start > cut.end - 0.5) cut.start = pointSpan(Math.max(0, cut.end - 30)); });
  const lasts = el("b", {});
  function fields() {
    if (document.activeElement !== starts) starts.value = tenths(cut.start);
    if (document.activeElement !== ends) ends.value = tenths(cut.end);
    lasts.textContent = tenths(cut.end - cut.start);
  }

  // *** the exact result ***

  const recipe = (value = f) => ({...value, start: cut.start, end: cut.end, muted: cut.muted.map(([a, b]) => [a, b])});
  const address = (value = f) => base + "/cut/" + name + "/" + specOf(recipe(fits(value))) + "/";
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
    const where = address(), mine = result = {view: cinema(where, {title: "Result", poster: where + "still.jpg", waits: base ? "Your PC is making this part" : "Making this part of the video"})};
    board.box.hidden = bench.hidden = true;
    picture.append(mine.view.box);
    modes.forEach((m, i) => m.setAttribute("aria-pressed", String(Boolean(i))));
    mine.view.open(where, cut.start);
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
      facts_(now_);
      fill(progress, done ? el("span", {}, "This is exactly what gets sent: " + bytes(now_.size) + ".") : el("span", {}, "It plays while it is being made: " + Math.floor(100 * now_.made / now_.of) + " %."),
        done ? el("a", {class: "button", href: where + "video.mp4?download=1", download: ""}, icon("down"), "Save as a file") : meter(now_.made / now_.of, "Made"));
      if (done) return;
      await wait(1000);
      if (!still()) return;
    }
  }

  // *** what it comes to ***

  const summary = el("div", {class: "summary"}), warning = el("p", {class: "problem", role: "alert"});
  function facts_(now_) {
    told = now_;
    const muted = !f.sound ? "no sound" : !now_.hasSound ? "no sound: none was recorded" : !now_.sound ? "no sound: all of it is muted" : cut.muted.length ? "sound, with " + count(cut.muted.length, "muted part") : "with sound";
    const missing = now_.seconds < cut.end - cut.start - 1 ? " (" + long(cut.end - cut.start - now_.seconds) + " of it wasn't recorded)" : "";
    fill(summary, el("p", {class: "large"}, tenths(now_.seconds), el("span", {class: "muted"}, "about " + bytes(now_.size))),
      el("p", {class: "soft"}, seenBy(now_.cameras) + ", " + muted + ". " + now_.width + " × " + now_.height + (f.codec === "hevc" ? ", HEVC" : "") + missing + "."));
    const alarms = [now_.cameras.includes("cabin") ? "The cabin camera shows who is in the car." : null, now_.sound ? "What was said in the car can be heard." : null,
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
      const now_ = await patiently(() => get(address() + "state.json"), still, (text) => fill(summary, el("p", {class: "soft"}, text)));
      if (still()) facts_(now_);
    } catch (error) {
      if (!still()) return;
      fill(summary, el("p", {class: "soft"}, error instanceof Offline ? "No connection at the moment." : error.message));
      make.disabled = !(error instanceof Offline);
    }
  }

  function changed() {  // one step of the user is over
    const next = state();
    touched = true;
    if (next !== present) { past.push(present); present = next; future.length = 0; if (past.length > 200) past.shift(); }
    after();
  }
  function after() {
    if (result) back_();
    if (touched) try {  // who only looked keeps nothing, or a format that is used first from now on wouldn't be
      const mine = whole.find((x) => x.id === format);
      sessionStorage.setItem(here_, JSON.stringify({cut, f, format, first: first.id, chosen: picked || JSON.stringify([f, format]) !== begun, own: !(mine && same(mine))}));
    } catch (error) { /* then it is gone after a reload */ }
    undo.disabled = !past.length;
    redo.disabled = !future.length;
    fields();
    line.mute(!f.sound);
    line.draw();
    board.arrange(fits(f));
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
      Object.assign(f, recipeOf(x));
      if (cut.quiet) f.sound = false;  // who left the sound out doesn't get it back with another format
      parts.draw();
      changed();
    }}, sketch(x, lacks(x)), el("span", {}, x.name, el("small", {}, x.id === format && !as_ ? "changed" : lacks(x).length ? "without " + listed_(lacks(x)) : x.width + " × " + x.height)))),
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
        whole = answer.formats;
        format = answer.saved;
        changed();
        toast("Saved as a format.");
      } catch (error) { toast(error.message); }
    }}, icon("plus"), "Save as a format"), mine ? el("button", {type: "button", onclick: () => { Object.assign(f, recipeOf(mine)); parts.draw(); changed(); }}, icon("undo"), "Back to “" + mine.name + "”") : null]);
    fill(others, whole.filter((x) => x.id !== format).map((x) => el("button", {type: "button", class: "choice", "aria-pressed": String(extra.includes(x.id)), onclick: (event) => {
      if (extra.includes(x.id)) extra = extra.filter((id) => id !== x.id);
      else if (extra.length < 3) extra.push(x.id);
      else return toast("Three more is the most.");
      event.currentTarget.setAttribute("aria-pressed", String(extra.includes(x.id)));
    }}, x.name)));
    extra = extra.filter((id) => id !== format && whole.some((x) => x.id === id));
    gaps();
  }
  const parts = controls(f, changed, {views: d.views, inEditor: true});
  whole = formats;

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
  const download = el("input", {type: "checkbox", id: "link-download", checked: ""}), others = el("div", {class: "choices"}), privacy = el("p", {class: "privacy", hidden: ""}), make = el("button", {class: "main wide", type: "submit"}, icon("link"), "Create link");
  const form = el("form", {class: "panel form link-form", onsubmit: async (event) => {
    event.preventDefault();
    warning.textContent = "";
    make.disabled = true;
    try {
      const chosen_ = whole.find((x) => x.id === format), videos = [{name: chosen_ && same(chosen_) ? chosen_.name : "Video", recipe: recipe(fits(f))},
        ...extra.map((id) => whole.find((x) => x.id === id)).filter(Boolean).map((x) => ({name: x.name, recipe: recipe(fits(among(x, f.cameras)))}))];
      const answer = await patiently(() => post("/api/shares", {source, drive: name, title: title.value, expires: Number(until.value), password: password.value, download: download.checked, videos}), () => !gone);
      try { sessionStorage.removeItem(here_); } catch (error) { /* then it is offered once more */ }
      if (alive()) linkReady(answer.share, answer.site, password.value);
    } catch (error) { warning.textContent = error instanceof Offline ? "No connection, so there is no link yet." : error.message; }
    make.disabled = false;
  }}, el("h2", {}, "Link"), summary, el("label", {for: "link-title"}, "Title, seen by whoever has the link"), title,
  el("div", {class: "pair"}, el("div", {}, el("label", {for: "link-until"}, "Works for"), until), el("div", {}, el("label", {for: "link-password"}, "Password"), password)),
  el("label", {class: "check", for: "link-download"}, download, el("span", {}, "They can save the video")),
  el("details", {class: "fold"}, el("summary", {}, "Offer other formats too"), el("p", {class: "muted"}, "Whoever has the link can switch between them. They show the same part, and never a camera or sound that you left out."), others),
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
    else if (key === "," || key === ".") { board.pause(); go(position + (key === "," ? -FRAME : FRAME)); }
    else if (key === "ArrowLeft" || key === "ArrowRight") go(position + (key === "ArrowLeft" ? -1 : 1));
    else if (key === "j" || key === "l") go(position + (key === "j" ? -10 : 10));
    else if (key === "Home") go(cut.start);
    else if (key === "End") go(cut.end - FRAME);
    else if (key === "+" || key === "=") line.zoom(1 / 1.7);
    else if (key === "-") line.zoom(1.7);
    else return false;
    return true;
  };

  const shown = el("div", {class: "segments", role: "group", "aria-label": "What is shown"}, modes);
  show(el("div", {class: "crumbs"}, el("a", {class: "back", href: from.drive + name}, icon("back"), "The drive"), shown, el("div", {class: "heading"}, el("div", {}, el("h1", {}, "Make a video"),
    el("p", {class: "soft"}, [d.title, dated(d.time || d.added), source === "archive" ? "archive" : null].filter(Boolean).join(", "))))),
  el("div", {class: "bench editor"}, el("div", {class: "showing"},
    picture, progress, bench, line.box,
    el("div", {class: "under"}, tools, el("div", {class: "trim"}, el("label", {}, "Start", starts), el("label", {}, "End", ends), el("p", {}, "Length", lasts)))),
  el("div", {class: "editing"}, el("section", {class: "panel"}, el("h2", {}, "Format"), picks, gap, more, parts.front, el("details", {class: "fold"}, el("summary", {}, "Size, quality and codec"), parts.rest)),
    panel("Sound", sound), form)));
  if (total <= 300) line.look(0, total);
  else line.look(cut.start - (cut.end - cut.start), cut.end + (cut.end - cut.start));
  after();
  board.seek(position);
}
