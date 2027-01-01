"use strict";
// What plays a video: one that was recorded, or one that is made in a video format while it is watched. player.js and share.js put it on a page.

const APPLE = /^Apple/.test(navigator.vendor || "") && Boolean(document.createElement("video").canPlayType("application/vnd.apple.mpegurl"));
const IPHONE = APPLE && navigator.maxTouchPoints > 1;  // or an iPad
const Source = window.MediaSource || window.ManagedMediaSource;
let HEVC = APPLE || Boolean(Source?.isTypeSupported('video/mp4; codecs="hvc1.1.6.L150.B0,mp4a.40.2"'));  // the originals. A browser may only find out that it can't when it tries
const net = {rate: 0};  // bits a second, as measured with the pieces

const mime = (header, sound) => 'video/mp4; codecs="' + [header.codec, sound].filter(Boolean).join(",") + '"';

// *** a line that is dragged with a finger or a mouse, and a video over other apps ***

// move(event, begins): the line goes along. drop(event): let go, or taken away by the browser, and then with where it was last. So the line never stays
// at a moment that the video isn't at
function draggable(line, move, drop) {
  let who = null, last = null;
  line.addEventListener("mousedown", (event) => event.preventDefault());  // or it marks text, and the next press carries the text away and not the line
  line.addEventListener("pointerdown", (event) => {
    if (who !== null || event.button) return;  // a second finger, or another button
    line.focus({preventScroll: true, focusVisible: false});
    who = event.pointerId;
    last = event;
    line.setPointerCapture(who);
    move(event, true);
  });
  line.addEventListener("pointermove", (event) => { if (event.pointerId === who) { last = event; move(event, false); } });
  for (const end of ["pointerup", "pointercancel", "lostpointercapture"]) line.addEventListener(end, (event) => {
    if (event.pointerId !== who) return;
    who = null;
    drop(end === "pointerup" ? event : last);
  });
}

// in a small window that stays over other pages and apps: the browser's own, where it has one
const floats = (() => {
  const v = document.createElement("video");
  return v.webkitSupportsPresentationMode ? Boolean(v.webkitSupportsPresentationMode("picture-in-picture")) : Boolean(document.pictureInPictureEnabled && v.requestPictureInPicture);
})();
async function float(video, start) {
  try {
    if (video.readyState < 1) {  // it can only float once it is there
      const there_ = new Promise((done) => video.addEventListener("loadedmetadata", done, {once: true}));
      start();
      await there_;
    }
    if (video.webkitSupportsPresentationMode) video.webkitSetPresentationMode(video.webkitPresentationMode === "picture-in-picture" ? "inline" : "picture-in-picture");
    else if (document.pictureInPictureElement === video) await document.exitPictureInPicture();
    else await video.requestPictureInPicture();
  } catch (error) { toast(error.name === "NotAllowedError" ? "Press it once more, now that the video is there." : "This browser doesn't let the video float."); }
}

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
    this.any = 0;  // how many minutes there are of this camera, whatever can play them
    this.none = false;  // whether there is nothing of it, or nothing that can be played
    this.failed = new Set();  // what the browser couldn't play
    this.looked = new Map();  // minutes that aren't in what is played -> when something else was looked for
    this.wanted = null;
    this.peeks = false;  // whether it should show a picture before anybody plays it
    this.peeking = null;  // where, while it is played for that
    this.woken = false;  // whether it has played since it was loaded: from then on it is enough to send it somewhere
    this.rests = null;  // where it was last sent while nothing plays
    this.synced = 0;
    this.lag = 0.15;
    this.held = false;
    const v = this.video;
    // an iPhone gets no pictures before somebody taps Play, so until then there is nothing to wait for
    const ready = () => APPLE && !this.playing && this.peeking === null && !this.shown && v.readyState > 0;
    for (const event of ["waiting", "seeking"]) v.addEventListener(event, () => this.say(this, ready() ? "calm" : "busy"));
    for (const event of ["playing", "canplay", "seeked", "loadeddata"]) v.addEventListener(event, () => {
      this.shown = true;
      if (performance.now() - this.loaded_ > 4000) this.tries = 0;  // not before: a video can break again and again after its first picture
      this.say(this, "calm");
    });
    v.addEventListener("loadedmetadata", () => { if (ready()) this.say(this, "calm"); });
    v.addEventListener("playing", () => { this.woken = true; });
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

  has(s) { return this.inside(s, true) !== null; }

  // until when it goes on from here without anything missing
  until(s) {
    let to = null;
    for (const [, begin, , length] of this.minutes) {
      if (to === null ? s >= begin - 0.01 && s < begin + length + 0.1 : begin < to + 0.6) to = begin + length;
      else if (to !== null) break;
    }
    return to ?? s;
  }

  // whether there may be video of this moment that isn't in what is played: only some minutes have copies yet, or originals still
  lacks(s) {
    if (this.has(s) || this.any <= this.minutes.length || this.none) return false;
    return !(performance.now() - this.looked.get(Math.floor(s / 60)) < 30000);
  }
  look(s) {
    this.looked.set(Math.floor(s / 60), performance.now());
    return this.load(this.quality, this.small, s);
  }

  outside(t) {
    let found = 0;
    for (const [, begin, at, length] of this.minutes) {
      if (t < at) break;
      found = begin + Math.min(length, t - at);
    }
    return found;
  }

  // below which address: the camera's own videos, or one that the server makes of whatever it has of this camera
  root_(name) {
    return name === "made" ? this.root + "/cut/" + this.drive + "/" + specOf({...PLAIN, cameras: [this.view], width: this.small ? 640 : 1280, height: this.small ? 400 : 800, start: 0, end: 0, muted: []}) + "/" : this.base;
  }
  address(name, kind) { return this.root_(name) + (name === "made" ? "video" : this.view + "/" + name) + "." + kind; }
  file(name) { return name === "made" ? this.address(name, "mp4") : this.root + "/save/" + this.drive + ".mp4?view=" + this.view + "&quality=" + name; }

  // What was asked for, and what else could show this camera. A minute whose original is cleared while somebody watches, a copy that isn't made yet or a browser
  // that doesn't decode the originals must not end in an empty picture
  ways(quality) {
    const all = quality === "original" ? ["original", "auto", "made"] : [quality, "original", "made"], left = all.filter((way) => !this.failed.has(way) && (way !== "original" || HEVC));
    if (left.length) return left;
    this.failed.clear();
    return all.filter((way) => way !== "original" || HEVC);
  }

  get position() { return this.wanted ?? this.peeking ?? this.outside(this.video.currentTime); }

  manifest(quality, still, say) {
    const mine = this.turn;
    return patiently(async () => {
      const {ok, status, answer} = await reach(this.address(quality, "json"), undefined, this.patience);
      if (!ok) throw refusal(status, answer);
      return answer;
    }, still || (() => mine === this.turn), say || ((text) => { if (mine === this.turn) this.say(this, "busy", text); }));
  }

  // quality: auto, sd, hd or original. small: the picture is so small that more than "sd" can't be seen
  async load(quality, small, at) {
    const mine = ++this.turn;
    this.stop(true);
    Object.assign(this, {quality, small, wanted: at, rests: null, shown: false, woken: false, none: false});
    this.say(this, "busy");
    let best = null, problem = null;
    for (const way of this.ways(quality)) {
      const names = way === "auto" ? (small ? ["sd"] : ["sd", "hd"]) : [way];
      try {
        const streams = await Promise.all(names.map((name) => this.manifest(name))), first = streams.find((s) => s.pieces.length);
        if (mine !== this.turn) return;
        if (!first) continue;
        const plays = APPLE || Boolean(Source) && streams.every((s) => s.headers.every((h) => Source.isTypeSupported(mime(h, s.sound))));
        const found = {way, names, streams, first, plays}, there_ = first.minutes.some(([, begin, , length]) => at >= begin - 0.01 && at < begin + length);
        if (!best || plays && !best.plays || plays === best.plays && first.minutes.length > best.first.minutes.length || there_ && plays) best = found;
        if (there_ && plays) break;
      } catch (error) {
        if (mine !== this.turn) return;
        if (error.status === 404) { problem ??= error; continue; }
        if (!best) problem = error;
        break;
      }
    }
    if (!best) {
      this.minutes = [];
      this.none = true;
      if (!problem || problem.status === 404 && this.view !== "cut") return this.say(this, "gone");
      if (problem.status === 404) return this.say(this, "failed", problem.message);
      return this.retry(problem instanceof Offline ? "The video needs a connection." : problem.message, at);
    }
    const {way, names, streams, first, plays} = best;
    this.way = way;
    this.streams = Object.fromEntries(names.map((name, i) => [name, streams[i]]));
    this.minutes = first.minutes;
    this.loaded_ = performance.now();
    this.waits = way === "made" ? (this.root ? "Your PC is making this part" : "Making this part of the video") : this.waiting_;
    this.say(this, "ready");
    if (mine !== this.turn) return;  // what it said led somewhere else
    // Apple's player gets the whole file now and then, when it doesn't get along with the pieces
    if (APPLE && (this.tries < 3 || this.tries % 2 === 0)) this.native(names.length > 1 ? "master" : names[0]);
    else if (plays && !APPLE) this.engine();
    else this.whole(names[names.length - 1]);
    if (this.playing) this.video.play().catch((error) => { if (error.name === "NotAllowedError") this.say(this, "refused"); });
    if (this.waits && !APPLE) setTimeout(() => { if (mine === this.turn && !this.shown) this.say(this, "busy", this.waits); }, 1200);
  }

  // Something went wrong that may be over in a moment: the server is started anew, a tunnel, a computer that is busy. It goes on by itself, however long it takes
  retry(why, at) {
    const mine = this.turn, soon = this.tries < (connected ? 4 : 0);
    this.tries++;
    if (soon) this.say(this, "busy", this.root ? "Waiting for your PC" : "Waiting for the connection");
    else this.say(this, "failed", why);
    const again = () => {
      if (mine !== this.turn) return;
      if (document.hidden && !soon) return this.timer_ = setTimeout(again, 3000);
      this.load(this.quality, this.small, this.wanted ?? at);
    };
    this.timer_ = setTimeout(again, soon ? 500 * 2 ** (this.tries - 1) : 10000);
    this.now_ = () => { clearTimeout(this.timer_); again(); };
  }

  // the connection is back, or somebody pressed "Try again"
  wake() {
    if (this.now_ && !this.video.getAttribute("src")) this.now_();
    else this.pump?.();
  }

  settle() {  // where it should be, once the browser knows how long the video is
    const v = this.video, mine = this.turn;
    v.addEventListener("loadedmetadata", () => {
      if (mine !== this.turn) return;
      const to = this.inside(this.wanted ?? 0);
      if (to) v.currentTime = to;
      this.wanted = null;
      v.playbackRate = v.defaultPlaybackRate;
      this.peek();
    }, {once: true});
  }

  // An iPhone may load nothing of a video that never played, and looking around in it would show nothing. Without sound it may start by itself, which it
  // does for one picture. To save power the iPhone may refuse that; then the first touch that goes somewhere does it. Once is enough: starting and
  // stopping it at every step of a finger would only be in the way of the pictures.
  peek() {
    const v = this.video, mine = this.turn;
    if (!IPHONE || !this.peeks || this.woken || this.playing || this.peeking !== null || v.readyState > 1 || !v.getAttribute("src")) return;
    this.peeking = this.position;
    v.muted = true;
    this.say(this, "busy");
    const done = () => {
      if (mine !== this.turn || this.peeking === null) return;
      const to = this.inside(this.peeking);
      this.peeking = null;
      v.pause();
      if (to !== null && v.readyState > 0) v.currentTime = to;
      this.say(this, "calm");
      this.say(this, "peeked");
    };
    v.play().then(done, done);
  }

  native(name) {
    this.settle();
    this.video.src = this.address(name, "m3u8");
  }

  whole(name) {
    this.settle();
    this.video.src = this.file(name);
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

    const root = this.root_(this.way), load = async (path, stop) => {
      const response = await fetch(root + path, {signal: stop.signal});
      if (response.status === 401) return signIn();
      if (!response.ok) throw Object.assign(new Error("The server said " + response.status + "."), {status: response.status, unmade: (await response.json().catch(() => ({}))).unmade});
      return response.arrayBuffer();
    };

    this.pump = async () => {
      if (!alive() || !buffer || media.readyState === "closed") return;
      const t = place();
      if (going) {
        if (t >= going.from - 1 && t <= going.to + 90 || until(t) > t + 1) return;
        going.jumped = true;  // somebody went elsewhere: what is under way is of no use
        going.stop.abort();
        return;
      }
      const [name, stream] = pick(), limit = spare * Math.min(this.ahead || 60, 4.5e8 / Math.max(1, stream.bitrate));
      let from = until(t);
      const here_ = stream.pieces.findLast?.((p) => p[0] <= t + 0.01);
      if (v.paused && here_ && name === "hd" && taken[Math.round(here_[0])] === "sd" && t - here_[0] < 5.9) from = t;  // nobody has seen it yet: take the better one
      if (from - t >= limit) return;
      // At its end, or where this camera has nothing more, the last piece has to be there before the end is announced: the browser cuts the video off at
      // what it has, and nobody could go further anymore. A video that ends before it began is broken for good
      const last = stream.pieces[stream.pieces.length - 1], middle = last ? last[0] + last[1] / 2 : 0;
      const piece = stream.pieces.find((p) => p[0] + p[1] > from + 0.06) || (header !== null && until(middle) > middle ? null : last);
      if (!piece) {
        if (!ended && media.readyState === "open" && !buffer.updating) { ended = true; try { media.endOfStream(); } catch (error) { /* it is being filled again */ } }
        return;
      }
      ended = false;
      const stop = new AbortController(), began = performance.now(), mine_ = going = {from: piece[0], to: piece[0] + piece[1], stop, jumped: false};
      timer = setTimeout(() => stop.abort(), this.way === "made" ? 100000 : this.patience || 30000);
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
        if (mine_.jumped) return;  // that isn't the connection's fault, and nobody has to wait for it
        if (error.name !== "AbortError" || until(place()) - place() < 1) failures++;
        if (error.status >= 500 && failures > (error.unmade ? 1 : 3) && this.way === "made" && until(place()) - place() < 0.5) return this.useless();  // it can't be made
        if (failures > 2 && until(place()) - place() < 0.5) {
          this.stuck = true;
          this.say(this, "busy", this.waits || (this.root ? "Waiting for your PC" : "Waiting for the connection"));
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

  // the browser can't play this one: something else may show the camera
  useless() {
    const at = this.position;
    this.failed.add(this.way);
    if (++this.tries <= 5) return this.load(this.quality, this.small, at);
    this.stop(true);
    this.retry("The video can't be played right now.", at);
  }

  broken() {
    const at = this.position, mine = this.turn, undecoded = this.video.error?.code === 3;
    this.tries++;
    if (this.view !== "cut" && connected && this.tries > (undecoded ? 1 : 3) && !this.failed.has(this.way)) {
      if (this.way === "original" && !APPLE) HEVC = false;
      this.failed.add(this.way);
    }
    if (this.tries > 5) {
      this.stop(true);
      return this.retry(connected ? "The video can't be played right now." : "The video needs a connection.", at);
    }
    setTimeout(() => { if (mine === this.turn) this.load(this.quality, this.small, at); }, 400 * this.tries);
  }

  seek(s) {
    const to = this.inside(s);
    this.free();
    if (to === null) return;
    if (this.video.readyState < 1 || this.wanted !== null) { this.wanted = s; this.pump?.(); }
    else this.video.currentTime = to;
    if (this.peeking !== null) this.peeking = s;
    else this.peek();
  }

  // at its own speed again
  free() { if (this.held) { this.held = false; this.video.playbackRate = this.video.defaultPlaybackRate; } }

  // stays with the one that leads: a little faster or slower, and a jump if it is far behind. One that is ahead, as after a jump that took less time than
  // the one before, nearly stands still until the others are there: another jump could miss again. Not quite, or Apple's player may call it paused
  follow(s, playing, rate) {
    const v = this.video, to = this.inside(s, true);
    if (this.peeking !== null) { this.peeking = s; return; }
    this.playing = playing && to !== null;
    if (to === null || this.wanted !== null || v.readyState < 1) { if (to === null && !v.paused) v.pause(); else if (this.wanted !== null) this.wanted = s; return; }
    const off = to - v.currentTime;
    if (!playing) {
      this.free();
      if (!v.paused) v.pause();
      // once: Apple's player may stop at the picture before, and asked again and again it would never show any
      if (Math.abs(off) > 0.03 && !v.seeking && this.rests !== to) { this.rests = to; v.currentTime = to; }
      return;
    }
    this.rests = null;
    if (v.paused) v.play().catch(() => {});
    if (v.seeking) return;
    if (this.jumped && v.readyState > 2) { this.lag = Math.min(1.5, Math.max(0, this.lag + 0.7 * off / rate)); this.jumped = false; }
    if (off < (this.held ? -0.1 : -0.4) * rate && off > -3 * rate) {
      this.held = true;
      v.playbackRate = 0.1 * rate;
      return;
    }
    this.free();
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
    this.end = this.pump = this.now_ = null;
    clearTimeout(this.timer_);
    this.peeking = null;
    if (!quiet) { this.turn++; this.playing = false; }
    if (!this.video.getAttribute("src")) return;
    this.video.pause();
    this.video.removeAttribute("src");
    this.video.load();
  }
}

// a video in one of the formats: a drive or a part of it with its cameras arranged, or what a link shows. base: the address that video.json and the pieces are below
class CutFeed extends Feed {
  constructor(base, say, waits) {
    super("", "cut", say, "");
    this.base = base;
    this.waiting_ = waits || "Making this part of the video";
    this.patience = 100000;  // it may be made only now
    this.ahead = 24;
  }

  root_() { return this.base; }
  address(name, kind) { return this.base + "video." + kind; }
  file() { return this.base + "video.mp4"; }
  ways() { return ["cut"]; }
}

// Several cameras on one line. The time is that of the one that leads: the first that has video at that moment. A drive can have all of the road and a single
// minute of another camera, and what one of them lacks must not stop the others.
class Ensemble {
  constructor(changed) {
    this.changed = changed;  // another one leads
    this.feeds = [];  // those that are shown, the main one first
    this.lead = null;
    this.at = 0;
  }

  show(feeds, s) {
    this.feeds = feeds;
    this.at = s;
    if (!feeds.includes(this.lead)) this.lead = null;
    this.choose(s);
  }

  choose(s) {
    const next = this.feeds.find((f) => !f.none && (!f.minutes.length || f.has(s))) || this.feeds.find((f) => f.minutes.length) || this.feeds[0] || null;
    if (next === this.lead) return;
    this.lead = next;
    next?.free();
    this.changed(next);
  }

  // one of them has learned what there is, or that there is nothing
  learned() { if (!this.lead || this.lead.none || this.lead.minutes.length && !this.lead.has(this.at)) this.choose(this.at); }

  // Where somebody lands who goes there: over what none of them has, forwards. Nothing if there is no more after it
  landing(s) {
    const known = this.feeds.filter((f) => f.minutes.length);
    if (known.length < this.feeds.filter((f) => !f.none).length || known.some((f) => f.has(s) || f.lacks(s))) return s;
    const next = Math.min(...known.flatMap((f) => f.minutes.map((m) => m[1]).filter((begin) => begin > s)));
    return Number.isFinite(next) ? next : null;
  }
  get end() { return Math.max(0, ...this.feeds.flatMap((f) => f.minutes.slice(-1).map((m) => m[1] + m[3]))); }

  seek(s) {
    this.at = s;
    this.choose(s);
    for (const feed of this.feeds) if (feed.lacks(s)) feed.look(s); else feed.seek(s);
  }

  // the one that leads has nothing after this second: something else may have it, or another camera
  bridge(s) {
    if (this.lead.lacks(s)) { this.lead.look(s); return true; }
    const next = this.feeds.find((f) => f !== this.lead && f.has(s));
    if (!next) return false;
    const old = this.lead;
    this.lead = next;
    old.playing = false;
    old.video.pause();
    next.playing = true;
    next.seek(s);
    this.changed(next);
    return true;
  }

  // where it is. A video runs on over what is missing in it, and that is where another one takes over
  now() {
    const s = this.lead.position, end = this.lead.until(this.at);
    this.at = s > end + 0.5 && s < end + 3700 && this.lead.playing && this.bridge(end + 0.1) ? end + 0.1 : s;
    return this.at;
  }

  // after the last picture of the one that leads
  over() { return this.lead.minutes.length > 0 && this.bridge(this.lead.outside(Infinity) + 0.1); }

  together(rate) {
    const lead = this.lead;
    if (!lead?.minutes.length) return;
    const s = lead.position, on = lead.peeking === null && !lead.video.paused && !lead.video.seeking && lead.video.readyState > 2;
    for (const feed of this.feeds) {
      if (feed === lead || !feed.minutes.length) continue;
      if (feed.lacks(s)) { feed.playing = lead.playing; feed.look(s); } else feed.follow(s, on, rate);
    }
  }
}

// *** a video of its own, with what it takes to watch it: the result in the editor, and the page of a link ***

// quiet: without sound, whatever the video has
// An arrangement of several cameras takes the server longer to make than somebody takes to watch it. Until it is made, each camera is played by itself, out of
// what the server has anyway, and they are put where they belong here: so another format is there at once.
let legends = 0;
function cinema(base, {title, poster, waits, keys, quiet} = {}) {
  const tool = (name, label, act) => el("button", {class: "tool", type: "button", "aria-label": label, title: label, onclick: act}, icon(name));
  const why = el("span", {class: "why", role: "status"}), big = el("button", {class: "big", type: "button", "aria-label": "Play", onclick: () => toggle()}, icon("play"));
  const trouble = el("div", {class: "trouble", hidden: ""}, el("p", {}), el("button", {type: "button", onclick: () => { trouble.hidden = true; feed.tries = 0; load(feed.position); }}, "Try again"));
  // it tries again by itself as well, and then goes on as it was
  let feed = null, total = 0, wants = false, dragging = false, told = -1, retold = 0, muted = Boolean(quiet), target = 0, following = null, sought = 0;
  let flashing = null;
  let ways = null, on_ = null, touch_ = "";  // where WhiskersPilot was driving, in seconds of this video, and whether it is at this moment; what the driver touches then
  let sides = [], place_ = "", keeping = null, made = false;  // the cameras beside the first one, below which address all of it is, and whether the video itself is made by now

  const time = el("span", {class: "time"}), now = el("div", {class: "now"}), seen = el("div", {class: "have seen"});
  const by = el("span", {class: "by-now", hidden: ""}), legend = el("p", {class: "legend", id: "legend" + ++legends, hidden: ""}), bubble = el("span", {class: "bubble", hidden: ""});
  const bars = el("div", {class: "bars"}), past = el("div", {class: "bars past"});  // the same ones, brighter up to where the video is
  const marks = el("div", {class: "bars touches"});  // where the driver touched the wheel or a pedal
  const slider = el("div", {class: "timeline", role: "slider", tabindex: "0", "aria-label": "Position", "aria-valuemin": 0}, el("div", {class: "whole"}), seen, bars, past, marks, now, bubble);
  const play = tool("play", "Play", () => toggle()), sound = tool("sound", "Sound off", () => { muted = !muted; hear(); });
  const full = tool("full", "Full screen", () => {
    if (document.fullscreenElement) document.exitFullscreen();
    else if (box.requestFullscreen) box.requestFullscreen().catch(() => {});
    else if (sides.length || box.classList.contains("filled")) document.documentElement.classList.toggle("filled", box.classList.toggle("filled"));  // an iPhone has no full screen for more than one video
    else if (feed?.video.webkitEnterFullscreen && feed.video.readyState > 0) feed.video.webkitEnterFullscreen();
  });
  const over = floats ? tool("float", "Small window over other apps", () => { if (feed) float(feed.video, go); }) : null;
  const flashed = el("div", {class: "flashed", "aria-hidden": "true"});  // what the driver touches now; the word beside the time says it to a screen reader
  const screen = el("div", {class: "screen"}), stage = el("div", {class: "stage", "data-layout": "cut"}, screen, el("i", {class: "spinner"}), why, flashed, big, trouble);
  const box = el("div", {class: "player cinema"}, stage, slider, legend, el("div", {class: "controls"}, play, el("span", {class: "said"}, time, by), sound, over, full));

  function heard(from, what, more) {
    if (sides.length && (what === "failed" || what === "gone") && [feed, ...sides].includes(from)) return whole();
    if (sides.includes(from) && what === "changed") from.load("cut", false, feed.position);
    if (from !== feed) return;
    if (what === "busy" || what === "calm") {
      stage.classList.toggle("busy", what === "busy");
      why.textContent = what === "busy" && more || "";
    } else if (what === "ready") {
      const stream = feed.streams.cut, head = stream.headers[0];
      total = stream.seconds;
      if (!sides.length) stage.style.aspectRatio = head.width + " / " + head.height;
      sound.disabled = !stream.sound;
      sound.title = stream.sound ? "Sound" : "This video has no sound";
      slider.setAttribute("aria-valuemax", Math.round(total));
      paint();
      trouble.hidden = true;
      place(at());
      hear();
      box.dispatchEvent(new CustomEvent("ready", {detail: stream}));
    } else if (what === "refused") {  // by the browser: nobody pressed Play, or the phone saves power
      wants = feed.playing = false;
      shown();
      box.dispatchEvent(new CustomEvent("refused"));
    } else if (what === "peeked") {
      hear();
    } else if (what === "changed" && Date.now() - retold > 10000) {
      retold = Date.now();
      load(feed.position);
    } else if (what === "failed" || what === "gone" || what === "changed") {
      stage.classList.remove("busy");
      why.textContent = "";
      trouble.firstChild.textContent = what === "failed" ? more : "This video isn't here anymore.";
      trouble.hidden = false;
      box.dispatchEvent(new CustomEvent("failed", {detail: more}));
    }
  }

  function hear() {
    const off = muted || sound.disabled;
    if (feed) feed.video.muted = off || feed.peeking !== null;
    fill(sound, icon(off ? "mute" : "sound"));
    sound.setAttribute("aria-label", off ? "Sound on" : "Sound off");
  }

  // *** where WhiskersPilot was driving ***

  const among = (stretches, t) => stretches.some(([a, b]) => t >= a && t < b);
  // true, false, or null where nobody can say
  const driven = (t) => !ways?.engaged || among(ways.unsure, t) ? null : among(ways.engaged, t);
  // steering: kept with a link before it said which way; left and right: the way the driver pushed the wheel
  const TOUCHES = {left: ["Wheel nudged left", "wheel left", "◀ Wheel nudge left"], right: ["Wheel nudged right", "wheel right", "Wheel nudge right ▶"],
    steering: ["Wheel nudged", "wheel", "Wheel nudge"], gas: ["Gas", "gas", "Gas"], brake: ["Brake", "brake", "Brake"]};
  const touching = (t) => (ways?.touches || []).filter(([a, b]) => t >= a - 0.05 && t < b + 0.05).map(([, , kind]) => TOUCHES[kind]?.[1]).filter(Boolean).join(" and ");
  // on the picture, around the moment: a nudge is over too soon to be read, so it stays a little
  const SHOWN_BEFORE = 0.2, SHOWN_AT_LEAST = 1.5, SHOWN_AFTER = 0.3;
  function flash(t) {
    const here_ = (ways?.touches || []).filter(([a, b]) => t >= a - SHOWN_BEFORE && t < Math.max(b, a + SHOWN_AT_LEAST) + SHOWN_AFTER);
    const kinds = [...new Set(here_.map((one) => one[2]))].filter((kind) => TOUCHES[kind]);
    flashed.classList.toggle("shown", kinds.length > 0);
    const key_ = kinds.join();
    if (!kinds.length || flashed.dataset.kinds === key_) return;  // while it fades out it keeps its words
    flashed.dataset.kinds = key_;
    fill(flashed, kinds.map((kind) => el("span", {class: "flash-of " + kind}, TOUCHES[kind][2])));
  }
  const word = (on) => on === null ? "" : on ? "WhiskersPilot on" : "WhiskersPilot off";
  const sample = (kind) => el("i", {class: "sample-of " + kind, "aria-hidden": "true"});

  function paint() {
    const known = ways && total > 0, stretch = (kind) => ([a, b]) => {
      const bar = el("i", {class: kind});
      bar.style.left = 100 * a / total + "%";
      bar.style.width = 100 * (Math.min(b, total) - a) / total + "%";
      return bar;
    };
    const touches = known ? ways.touches || [] : [];
    fill(bars, known ? [...ways.unsure.map(stretch("unsure")), ...(ways.engaged || []).map(stretch("engaged"))] : null);
    fill(past, known ? (ways.engaged || []).map(stretch("engaged")) : null);
    fill(marks, touches.map(([a, b, kind]) => stretch("touch " + kind)([a, Math.max(a, b)])));
    const sum = (stretches) => stretches.reduce((all, [a, b]) => all + b - a, 0);
    const missing = known ? sum(ways.unsure) : 0;
    legend.hidden = by.hidden = !known || missing > total - 1;  // no log at all: then nothing is said
    const counted = Object.entries(TOUCHES).map(([kind, [name]]) => [kind, name, touches.filter((t) => t[2] === kind).length]).filter(([, , n]) => n);
    if (known) fill(legend, !ways.engaged ? null : ways.engaged.length ? el("span", {}, sample("engaged"), "WhiskersPilot on, " + clock(sum(ways.engaged)) + " of " + clock(total)) : el("span", {}, "WhiskersPilot wasn't on in this video"),
      !ways.touches ? null : counted.length ? counted.map(([kind, name, n]) => el("span", {}, sample("touch " + kind), name + " " + n + "×")) : el("span", {}, "No wheel or pedal touches while it was on"),
      missing ? el("span", {}, sample("unsure"), "Not recorded, " + clock(missing)) : null);
    box.classList.toggle("told", !legend.hidden);
    if (legend.hidden) slider.removeAttribute("aria-describedby"); else slider.setAttribute("aria-describedby", legend.id);
    told = -1;
  }

  function peek(event) {  // what is there, before anybody goes there
    const t = under(event), said_ = [word(driven(t)), touching(t)].filter(Boolean).join(", ");
    bubble.textContent = clock(t) + (said_ ? "  " + said_ : "");
    bubble.hidden = !total;
    const half = bubble.offsetWidth / 2, x = event.clientX - slider.getBoundingClientRect().left;
    bubble.style.left = Math.max(half - 12, Math.min(slider.clientWidth - half + 12, x)) + "px";
  }

  // times here are those of the video itself, from its beginning
  function place(t) {
    const on = driven(t), touch = touching(t);
    flash(t);
    now.style.left = seen.style.width = (total ? Math.min(100, 100 * t / total) : 0) + "%";
    slider.style.setProperty("--at", now.style.left);
    if (Math.floor(t + 0.01) !== told || on !== on_ || touch !== touch_) {
      told = Math.floor(t + 0.01);
      on_ = on;
      touch_ = touch;
      time.textContent = clock(t) + " / " + clock(total);
      by.textContent = [word(on), touch].filter(Boolean).join(", ");
      by.classList.toggle("on", Boolean(on));
      slider.setAttribute("aria-valuenow", told);
      slider.setAttribute("aria-valuetext", [clock(t), word(on), touch].filter(Boolean).join(", "));
    }
    box.dispatchEvent(new CustomEvent("moved", {detail: feed ? feed.outside(t) : 0}));
  }
  const at = () => (feed.wanted ?? feed.peeking) !== null ? feed.inside(feed.wanted ?? feed.peeking) || 0 : feed.video.currentTime;
  function seek(t) {
    t = Math.min(Math.max(0, t), Math.max(0, total - 0.05));
    place(t);
    if (!feed?.minutes.length) return;
    const s = feed.outside(t);
    for (const one of [feed, ...sides]) {
      one.peeks = true;  // on an iPhone too, what is there is seen before anybody pressed Play
      one.seek(s);
    }
  }

  function shown() {
    stage.classList.toggle("on", wants);
    fill(play, icon(wants ? "pause" : "play"));
    for (const button of [play, big]) button.setAttribute("aria-label", wants ? "Pause" : "Play");
  }
  function go() {
    const mine = feed;
    wants = feed.playing = true;
    feed.peeking = null;
    hear();
    if (feed.video.ended) seek(0);
    for (const one of sides) {  // in the press itself too: a phone that saves power starts nothing later
      one.playing = true;
      one.peeking = null;
      one.video.play().catch(() => {});
    }
    // also when its address isn't known yet: Apple's browsers allow sound only to a video that was started in the press itself, and remember that
    feed.video.play().catch((error) => { if (error.name === "NotAllowedError" && mine === feed && feed.video.getAttribute("src")) heard(feed, "refused"); });
    shown();
  }
  function toggle() {
    if (!feed) return;
    if (wants) { wants = feed.playing = false; feed.video.pause(); shown(); settle(); } else go();
  }

  function keep() {  // the other cameras stay with the first one
    const v = feed.video, on = feed.peeking === null && !v.paused && !v.seeking && v.readyState > 2;
    for (const one of sides) if (one.minutes.length) one.follow(feed.position, on, 1);
  }
  function quit() {
    clearInterval(keeping);
    for (const one of [feed, ...sides]) if (one) { one.stop(); one.video.remove(); }
    sides = [];
  }
  // from now on the video as the server made it, or makes it: one of the cameras can't be had, or it is finished
  function whole() {
    const at_ = feed.position, on = wants;
    open(place_, at_);
    if (on) go();
  }
  function settle() { if (made && sides.length && !wants && !dragging) whole(); }  // not while somebody watches

  function load(from = 0) {
    if (!feed) return;
    feed.playing = wants;
    feed.load("cut", false, from);
  }

  // Shows what is below another address, from this second of the drive on. arranged: {tracks, fit, width, height}, as the server said it, if the video isn't made yet
  function open(address, from, arranged) {
    quit();
    const tracks = arranged?.tracks?.length > 1 ? arranged.tracks : null;
    place_ = address;
    made = false;
    const mine = feed = new CutFeed(tracks ? address + tracks[0].view + "/" : address, heard, waits), v = feed.video;
    screen.className = tracks ? "board" : "screen";
    screen.style.cssText = "";
    if (over) over.hidden = Boolean(tracks);
    if (tracks) {
      sides = tracks.slice(1).map((track) => new CutFeed(address + track.view + "/", heard, waits));
      const ratio = arranged.width / arranged.height;
      stage.style.aspectRatio = screen.style.aspectRatio = arranged.width + " / " + arranged.height;
      screen.style.setProperty("--ratio", ratio);
      screen.dataset.fit = arranged.fit;
      if (poster) screen.style.background = '#000 url("' + poster + '") center / 100% 100% no-repeat';
      [feed, ...sides].forEach((one, i) => {
        const [x, y, w, h] = tracks[i].at.map((part) => 100 * part + "%");
        Object.assign(one.video.style, {position: "absolute", inset: "auto", left: x, top: y, width: w, height: h});
      });
      keeping = setInterval(keep, 250);
    } else if (poster) v.poster = poster;
    v.addEventListener("timeupdate", () => { if (mine === feed && !dragging && !v.seeking && v.readyState > 1 && feed.wanted === null && feed.peeking === null) place(v.currentTime); });
    v.addEventListener("ended", () => { if (mine === feed) { wants = feed.playing = false; shown(); settle(); } });
    v.addEventListener("pause", () => { if (mine === feed && !dragging && v.getAttribute("src") && v.paused && !v.ended && !v.seeking && v.readyState > 2) { wants = feed.playing = false; shown(); } });
    v.addEventListener("play", () => { if (mine === feed && !dragging && feed.peeking === null && !v.paused) { wants = feed.playing = true; shown(); } });
    v.addEventListener("click", toggle);
    v.addEventListener("dblclick", () => full.click());
    for (const one of sides) one.video.addEventListener("click", toggle);
    screen.append(v, ...sides.map((one) => one.video));
    hear();
    load(from);
    for (const one of sides) one.load("cut", false, from);
  }

  const under = (event) => { const area = slider.getBoundingClientRect(); return Math.min(total, Math.max(0, total * (event.clientX - area.left) / area.width)); };
  // the picture goes along with the finger, as fast as the pictures come
  function follow() {
    following = null;
    if (!dragging || !feed) return;
    if (!feed.video.seeking) { if (Math.abs(target - at()) > 0.04) { sought = performance.now(); seek(target); } }
    else following = performance.now() - sought < 700 ? setTimeout(follow, 60) : -1;  // it still has to be made or fetched: then only where the finger lets go
  }
  draggable(slider, (event, begins) => {
    if (!feed || !total) return;
    if (begins) {
      dragging = true;
      if (wants) { feed.playing = false; feed.video.pause(); }  // it goes on when the finger lets go
    }
    place(target = under(event));
    peek(event);
    following ??= setTimeout(follow, 90);
  }, (event) => {
    if (event.pointerType !== "mouse") bubble.hidden = true;
    if (!dragging) return;
    clearTimeout(following);
    following = null;
    dragging = false;
    seek(under(event));
    if (wants) go();
  });
  slider.addEventListener("pointermove", (event) => { if (!dragging && event.pointerType === "mouse") peek(event); });
  slider.addEventListener("pointerleave", () => { if (!dragging) bubble.hidden = true; });
  const key = (event) => {
    if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey || !feed || document.querySelector("dialog[open]")) return false;
    const step = {ArrowLeft: -5, ArrowRight: 5, j: -10, l: 10, Home: -total, End: total, ",": -0.05, ".": 0.05}[event.key] ||
      (event.currentTarget === slider ? {ArrowDown: -5, ArrowUp: 5, PageDown: -60, PageUp: 60}[event.key] : 0);  // elsewhere they move the page
    if (step) seek(at() + step);
    else if (event.key === " " || event.key === "k") toggle();
    else if (event.key === "m") sound.click();
    else if (event.key === "f") full.click();
    else return false;
    return true;
  };
  slider.addEventListener("keydown", (event) => { if (key(event)) event.preventDefault(); });
  const everywhere = (event) => { if (!document.activeElement?.matches("input, select, textarea, button, a, summary, [role=slider]") && key(event)) event.preventDefault(); };
  if (keys) document.addEventListener("keydown", everywhere);
  if (title && "mediaSession" in navigator && window.MediaMetadata) navigator.mediaSession.metadata = new MediaMetadata({title, artist: "WhiskersCloud"});
  // {engaged, unsure, touches}: stretches in seconds of the video. Without engaged or touches nothing is said about that
  function drove(told_) {
    const next = told_?.engaged || told_?.touches ? {engaged: told_.engaged || null, touches: told_.touches || null, unsure: told_.unsure || []} : null;
    if (JSON.stringify(next) === JSON.stringify(ways)) return;
    ways = next;
    paint();
    clearInterval(flashing);  // the video tells the time only four times a second
    if (ways?.touches?.length) flashing = setInterval(() => { if (feed && !feed.video.paused && !dragging && !feed.video.seeking) flash(feed.video.currentTime); }, 100);
    if (feed) place(feed.minutes.length ? at() : 0);
  }
  return {box, open, go, drove, finished: () => { made = true; settle(); }, get arranged() { return sides.length > 0; },
    set poster(address) { poster = address; if (sides.length) screen.style.background = '#000 url("' + address + '") center / 100% 100% no-repeat'; else if (feed) feed.video.poster = address; }, pause: () => { if (wants) toggle(); }, get feed() { return feed; }, get playing() { return wants; },
    stop: () => {
      document.removeEventListener("keydown", everywhere);
      clearTimeout(following);
      clearInterval(keeping);
      clearInterval(flashing);
      dragging = false;
      if (box.classList.contains("filled")) document.documentElement.classList.remove("filled");
      for (const one of [feed, ...sides]) one?.stop();
    }};
}
