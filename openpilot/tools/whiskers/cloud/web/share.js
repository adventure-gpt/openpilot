"use strict";
// The page of a link: one video, for somebody without an account. It knows only what is below its own address.

const page = document.getElementById("page"), home = location.pathname.replace(/\/+$/, "");
const show = (...children) => fill(page, children);
let connected = navigator.onLine !== false, film = null, about = null, chosen = -1, again = null, left = 0;
window.addEventListener("offline", () => { connected = false; });
window.addEventListener("online", () => { connected = true; film?.feed?.pump?.(); if (!film) begin(); });

const reach = (path, options, patience) => ask(path, options, patience);  // feed.js asks with it
const signIn = () => begin();

const asleep_ = el("img", {src: "/assets/asleep.webp", alt: "", width: 149, height: 160});  // from the start: without a connection it couldn't be had

function said(picture, title, text, ...actions) {
  film?.stop();
  film = null;
  show(el("div", {class: "nothing"}, asleep_, el("h1", {}, title), text ? el("p", {class: "soft"}, text) : null, actions.length ? el("div", {class: "actions"}, actions) : null));
}

function locked() {
  const secret = el("input", {type: "password", id: "secret", maxlength: 128, autocomplete: "off", required: "", autofocus: ""}), problem = el("p", {class: "problem", role: "alert"});
  const open = el("button", {class: "main", type: "submit"}, "Watch");
  film?.stop();
  film = null;
  show(el("div", {class: "gate"}, icon("lock"), el("h1", {}, "This video has a password"), el("p", {class: "soft"}, "Whoever sent you the link knows it."), el("form", {class: "form", onsubmit: async (event) => {
    event.preventDefault();
    open.disabled = true;
    problem.textContent = "";
    try {
      const {ok, answer} = await ask(home + "/open", {method: "POST", headers: {"X-Whiskers": "1"}, body: JSON.stringify({password: secret.value})});
      if (ok) return begin();
      problem.textContent = sentence(answer) || "That didn't work.";
      secret.select();
    } catch (error) { problem.textContent = "There is no connection."; }
    open.disabled = false;
  }}, el("label", {for: "secret"}, "Password"), secret, problem, open)));
  secret.focus();
}

const playable = (v) => v.codec !== "hevc" || HEVC;

async function begin() {
  clearTimeout(again);
  let answer;
  try {
    const got = await ask(home + "/about.json", {}, 40000);
    if (!got.ok) return got.status === 404 ? said("gone", "This link doesn't work anymore", "It has ended, or a part of the address is missing.") :
      said("broken", "This video can't be shown right now", sentence(got.answer) || "Try again in a minute.", el("button", {class: "main", type: "button", onclick: begin}, "Try again"));
    answer = got.answer;
  } catch (error) {
    again = setTimeout(begin, 8000);
    return said("offline", "No connection", "The video needs one.", el("button", {class: "main", type: "button", onclick: begin}, "Try again"));
  }
  if (answer.locked) return locked();
  about = answer;
  left = about.expires ? about.expires - about.now : 0;
  if (about.away) {
    again = setTimeout(begin, 30000);
    return said("away", "Not available right now", about.away, el("button", {class: "main", type: "button", onclick: begin}, "Try again"));
  }
  watch();
}

// the picture before Play. It is made right after the link, so whoever is quick asks a few times
let poster = "", looked = 0;
function look() {
  const address = home + "/poster.jpg" + (looked ? "?" + looked : ""), picture = new Image();
  picture.onload = () => { poster = address; if (film) film.poster = before(); };
  picture.onerror = () => { if (++looked < 20) setTimeout(look, 1500); };
  picture.src = address;
}

// it shows the first format. Another one shows its own first picture, except on an iPhone, where that may only come with Play
const before = () => chosen > 0 && !IPHONE ? "" : poster;

function watch(at = 0, on = false) {
  if (chosen < 0 || chosen >= about.videos.length) chosen = Math.max(0, about.videos.findIndex(playable));
  film?.stop();
  film = cinema("", {title: about.title || "Shared video", poster: before(), waits: "Getting this part ready", keys: true});
  const v = about.videos[chosen], shape = film.box.querySelector(".stage");
  shape.style.aspectRatio = v.width + " / " + v.height;
  film.box.addEventListener("failed", async () => {  // it may have ended meanwhile, or the computer went to sleep
    try {
      const {status, answer} = await ask(home + "/about.json");
      if (status === 404 || answer.locked || answer.away) begin();
    } catch (error) { /* the player says that there is no connection */ }
  });
  const note = el("p", {class: "soft"}), save = el("div", {class: "actions"});
  const formats = about.videos.length > 1 ? el("div", {class: "choices", role: "group", "aria-label": "Format"}, about.videos.map((video, i) => el("button", {type: "button", class: "choice", "aria-pressed": String(i === chosen),
    disabled: playable(video) ? null : "", title: playable(video) ? null : "This browser can't play it", onclick: () => {
      if (i === chosen) return;
      const at = film.feed ? film.feed.position : 0, on = film.playing;
      chosen = i;
      clearTimeout(again);
      watch(at, on);
    }}, video.name, el("small", {}, video.width + " × " + video.height)))) : null;
  const done = () => about.videos[chosen].of > 0 && about.videos[chosen].made === about.videos[chosen].of;  // 0 of 0: the server hasn't begun with it
  const offer = () => {
    const now = about.videos[chosen], ready = done();
    note.textContent = [clock(now.seconds ?? about.seconds), about.sound ? null : "no sound", left ? "can be watched until " + new Date((Date.now() / 1000 + left) * 1000).toLocaleDateString(undefined, {month: "long", day: "numeric"}) : null].filter(Boolean).join(", ");
    fill(save, !about.download ? null : ready ? el("a", {class: "button", href: home + "/" + chosen + "/video.mp4", download: ""}, icon("down"), "Save video", el("span", {class: "muted"}, bytes(now.size))) :
      el("button", {type: "button", disabled: ""}, icon("down"), "Can be saved soon" + (now.of ? ": " + Math.floor(100 * now.made / now.of) + " %" : "")));
    clearTimeout(again);
    if (about.download && !ready) again = setTimeout(async () => {
      try { const {ok, answer} = await ask(home + "/about.json"); if (ok && !answer.locked && !answer.away) about = answer; if (film) { offer(); film.drove(about.videos[chosen]); if (done()) film.finished(); } } catch (error) { offer(); }
    }, 4000);
  };
  show(el("div", {class: "watch"}, el("h1", {}, about.title || "Shared video"), note, film.box, formats, save));
  offer();
  if (!playable(v)) return said("other", "This browser can't play this video", "It is in HEVC. Safari on an iPhone or a Mac plays it, and Edge or Chrome on most computers.",
    about.download ? el("a", {class: "button main", href: home + "/" + chosen + "/video.mp4", download: ""}, icon("down"), "Save it instead") : null);
  film.open(home + "/" + chosen + "/", at, v.tracks?.length && v.made < Math.max(1, v.of) ? v : null);  // an arrangement that isn't made yet is there at once all the same
  film.drove(v);
  if (!poster) { looked = 0; look(); }
  if (on) film.go();
}

begin();
