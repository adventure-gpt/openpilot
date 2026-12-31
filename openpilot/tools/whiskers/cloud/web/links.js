"use strict";
// The links that were made: what each shows, how often it was opened, and ending it.

const placed = (site, token) => (site || location.origin) + "/s/" + token;

// button: says it itself, because a message could lie over what comes next, or under a dialog
async function copied(text, button, field) {
  try {
    await navigator.clipboard.writeText(text);
  } catch (error) {  // over plain HTTP there is no clipboard for pages
    if (!field) return toast(text);
    field.focus();
    field.select();
    try { document.execCommand("copy"); } catch (again) { return toast("Copy it from the field."); }
  }
  fill(button, icon("check"), "Copied");
  button.setAttribute("aria-live", "polite");
  clearTimeout(button.back);
  button.back = setTimeout(() => fill(button, icon("copy"), "Copy link"), 2500);
}

const send = (title, url) => navigator.share ? el("button", {type: "button", onclick: () => navigator.share({title: title || "Shared video", url}).catch(() => {})}, icon("send"), "Send") : null;

function linkReady(share_, site, password) {
  const url = placed(site, share_.token), field = el("input", {type: "text", readonly: "", value: url, "aria-label": "Link", onfocus: () => field.select()});
  const box = el("dialog", {class: "ready", "aria-labelledby": "ready", onclick: (event) => { if (event.target === box) box.close(); }, onclose: () => { box.remove(); location.hash = "#/links"; }},
    el("div", {class: "inside"}, el("h2", {id: "ready"}, "Your link is ready"), field,
      el("p", {class: "soft"}, "Whoever has it can watch" + (password ? ", with the password “" + password + "”. It isn't shown again." : ". No account is needed.")),
      el("div", {class: "actions"}, el("button", {class: "main", type: "button", onclick: (event) => copied(url, event.currentTarget, field)}, icon("copy"), "Copy link"), send(share_.title, url),
        el("a", {class: "button", href: url, target: "_blank", rel: "noopener"}, icon("open"), "Open"), el("button", {type: "button", onclick: () => box.close()}, "Done"))));
  document.body.append(box);
  box.showModal();
}

const ended_ = {expired: "Its time was over", ended: "You ended it", deleted: "Its drive was deleted"};

async function linksPage(alive) {
  const top = () => [heading("Share", "Links to a part of a drive, for anybody without an account."), el("div", {class: "between"}, shareTabs("#/links"),
    el("a", {class: "button main", href: "#/edit"}, icon("plus"), "New link"))];
  const list = el("div", {class: "links"}), old = el("div", {});
  show(top(), list, old);
  fill(list, el("div", {class: "waiting", role: "status", "aria-label": "Loading"}, [1, 2].map(() => el("i", {}))));
  let timer = null, data = null, gone = false, formats = [];
  here.leave = () => { gone = true; clearTimeout(timer); };
  formatList().then((answer) => { formats = answer.formats; }).catch(() => {});

  const act = (path, body, said) => async (event) => {
    const button = event?.currentTarget;
    if (button) button.disabled = true;
    try {
      await post("/api/shares/" + path, body);
      if (said) toast(said);
    } catch (error) { toast(error instanceof Offline ? "No connection, so nothing has changed." : error.message); }
    if (button) button.disabled = false;
    await load();
  };

  function change(s) {
    const title = el("input", {type: "text", id: "change-title", maxlength: 80, value: s.title, placeholder: "Shared video", autocomplete: "off"});
    const until = el("select", {id: "change-until"}, el("option", {value: ""}, s.expires ? "Until " + dated(s.expires) : "Never ends"), ENDS.map(([seconds, text]) => el("option", {value: seconds}, seconds ? text + " from now" : "Never ends")));
    const format = el("select", {id: "change-format"}, el("option", {value: ""}, "As it is: " + s.videos.map((v) => v.name).join(", ")), formats.map((f) => el("option", {value: f.id}, f.name)));
    const effect = el("p", {class: "lacks", hidden: ""});
    format.addEventListener("change", () => {
      const f = formats.find((x) => x.id === format.value);
      effect.hidden = !f;
      if (f) effect.textContent = "Its video is made again, with " + listed_(f.cameras) + " as far as the drive has them. Whoever has the link sees the new one." + (f.cameras.includes("cabin") ? " The cabin camera shows who is in the car." : "");
    });
    const shows = el("input", {type: "checkbox", id: "change-engaged"});
    const download = el("input", {type: "checkbox", id: "change-download"}), secret = el("select", {id: "change-secret"}, (s.password ? [["", "Keep the password"], ["new", "Another password"], ["none", "No password"]] : [["", "No password"], ["new", "Set a password"]])
      .map(([key, text]) => el("option", {value: key}, text)));
    const password = el("input", {type: "text", id: "change-password", maxlength: 128, autocomplete: "off", autocapitalize: "none", placeholder: "At least 6 characters", "aria-label": "New password", hidden: ""});
    download.checked = s.download;
    shows.checked = s.engaged !== false;
    const marks = el("input", {type: "checkbox", id: "change-touches"});
    marks.checked = Boolean(s.touches);
    secret.addEventListener("change", () => { password.hidden = secret.value !== "new"; });
    const problem = el("p", {class: "problem", role: "alert"});
    const box = el("dialog", {"aria-labelledby": "change", onclick: (event) => { if (event.target === box) box.close(); }, onclose: () => box.remove()}, el("form", {class: "inside form", onsubmit: async (event) => {
      event.preventDefault();
      const fields = {title: title.value, download: download.checked, engaged: shows.checked, touches: marks.checked};
      if (until.value !== "") fields.expires = Number(until.value);
      if (secret.value) fields.password = secret.value === "new" ? password.value : "";
      if (secret.value === "new" && !password.value) { problem.textContent = "Type the new password."; return; }
      try {
        await post("/api/shares/" + s.id, fields);
        const f = formats.find((x) => x.id === format.value);
        const made = f && await post("/api/shares/" + s.id + "/again", {videos: [{name: f.name, recipe: recipeOf(f)}]});
        box.close();
        toast(made?.share.videos.some((v) => v.made < v.of || !v.of) ? "Saved. Its video is being made again." : "Saved.");
        load();
      } catch (error) { problem.textContent = error instanceof Offline ? "No connection, so it isn't saved." : error.message; }
    }}, el("h2", {id: "change"}, "Edit this link"),
    el("a", {class: "button", href: "#/edit/" + s.source + "/" + s.drive + "?link=" + s.id, onclick: () => box.close()}, icon("film"), "Change the part or cameras"),
    el("label", {for: "change-title"}, "Title"), title, el("label", {for: "change-until"}, "Works until"), until,
    el("label", {for: "change-secret"}, "Password"), secret, password, formats.length ? [el("label", {for: "change-format"}, "Format"), format, effect] : null, el("label", {class: "check", for: "change-download"}, download, el("span", {}, "They can save the video")),
    el("label", {class: "check", for: "change-engaged"}, shows, el("span", {}, "They see where WhiskersPilot was on")),
    el("label", {class: "check", for: "change-touches"}, marks, el("span", {}, "They see where you touched the wheel, gas or brake")), problem,
    el("div", {class: "actions"}, el("button", {type: "button", onclick: () => box.close()}, "Cancel"), el("button", {class: "main", type: "submit"}, "Save"))));
    document.body.append(box);
    box.showModal();
  }

  const what = (s) => [seenBy(s.cameras), s.sound ? s.muted.length ? "sound, partly muted" : "sound" : s.hasSound ? "no sound" : "recorded without sound"].join(", ");

  // a camera that the drive didn't have yet when the link was made: said, and put right with one press when it is here
  function incomplete(s) {
    const lacking = Object.keys(VIEWS).filter((c) => s.videos.some((v) => v.lacking?.includes(c))), come = s.come || [];
    if (!lacking.length) return null;
    return el("div", {class: "lacks"}, el("b", {}, "Without " + listed_(lacking) + ". "), come.length ? "Video from " + listed_(come) + " is here now. " : s.source === "cloud" ? "The drive had no video from there yet when the link was made. When it arrives, it can be added here." : "The drive had no video from there when the link was made.",
      come.length ? el("button", {type: "button", onclick: async (event) => {
        const button = event.currentTarget;
        if (await question({title: "Add " + listed_(come) + "?", text: "The link stays the same, and its video is made again. Whoever has the link sees the new one." + (come.includes("cabin") ? " The cabin camera shows who is in the car." : ""), action: "Add"})) act(s.id + "/again", {}, "Its video is being made again.")({currentTarget: button});
      }}, icon("plus"), "Add " + listed_(come)) : null);
  }

  function being(s) {
    const videos = s.videos, trouble = videos.find((v) => v.problem), left = videos.filter((v) => !v.of || v.made < v.of);
    if (s.source === "archive") return el("p", {class: "muted"}, "Plays from your PC, while that is on.");
    if (s.lost) return el("div", {class: "lacks"}, "Its video was lost with the old server, so whoever has the link can't watch it. When the drive is back, make it again. ",
      el("button", {type: "button", onclick: act(s.id + "/again", {}, "Its video is being made again.")}, icon("film"), "Make it again"));
    if (trouble) return el("p", {class: "problem"}, trouble.problem);
    if (!left.length) return null;
    const made = videos.reduce((sum, v) => sum + (v.of ? v.made / v.of : 0), 0) / videos.length;
    return el("div", {class: "being"}, el("p", {class: "muted"}, "Being made: " + Math.floor(100 * made) + " %. It can be watched already."), meter(made, "Made"));
  }

  const moment = (t) => tenths(t).replace(/\.0$/, "");

  // what stays the same for a link stays on the page while its video is being made: no picture loads twice, and no button goes away under a finger
  function one(first) {
    let s = first, missing = 0;
    const url = placed(data.site, s.token), from = s.source === "archive" ? ARCHIVE : CLOUD, about = el("div", {class: "about-link"});
    const picture = el("div", {class: "picture"}), ask_ = () => fill(picture, s.password ? el("span", {class: "without"}, icon("lock")) : el("img", {src: "/s/" + s.token + "/poster.jpg", alt: "",
      onload: () => { missing = 0; }, onerror: (event) => { missing++; event.target.replaceWith(el("span", {class: "without"}, icon("film"))); }}), el("span", {class: "length"}, clock(s.seconds)));
    ask_();
    const update = (now_) => {
      if (missing && missing < 20 || Boolean(now_.password) !== Boolean(s.password)) { s = now_; ask_(); }
      s = now_;
      fill(about, el("h2", {}, s.title || "Shared video"), el("p", {class: "soft"}, el("a", {href: from.drive + s.drive}, driveName(s)), ", " + (s.then?.length ? count(s.then.length + 1, "part") + " from " + moment(s.start) + " to " + moment(s.then[s.then.length - 1][1]) : moment(s.start) + " to " + moment(s.end))),
      el("p", {class: "muted"}, what(s) + ". " + s.videos.map((v) => v.name + ([v.parts ? clock(v.seconds) + " with cuts of its own" : null, v.size ? bytes(v.size) : null].filter(Boolean).join(", ").replace(/.+/, " ($&)"))).join(", ") + "."),
      el("div", {class: "tags"}, el("em", {class: "tag" + (s.source === "archive" ? "" : " cyan")}, s.source === "archive" ? "Archive" : "Cloud"), s.password ? el("em", {class: "tag"}, "Password") : null, s.download ? null : el("em", {class: "tag"}, "Only watching"),
        el("em", {class: "tag"}, s.expires ? "Until " + dated(s.expires) : "Never ends"), s.touches ? el("em", {class: "tag"}, "Shows touches") : null, el("em", {class: "tag"}, s.views ? "Opened " + count(s.views, "time") + ", last " + ago(s.seen, data.now) : "Not opened yet")), incomplete(s), being(s));
    };
    update(first);
    const node = el("article", {class: "panel link"}, picture, el("div", {class: "grow"}, about,
      el("div", {class: "actions"}, el("button", {class: "main", type: "button", onclick: (event) => copied(url, event.currentTarget)}, icon("copy"), "Copy link"), send(s.title, url), el("a", {class: "button", href: url, target: "_blank", rel: "noopener"}, icon("open"), "Open"),
        el("button", {type: "button", onclick: () => change(s)}, icon("edit"), "Edit"),
        el("button", {class: "danger", type: "button", onclick: async () => {
          if (await question({title: "End this link?", text: "It stops working at once, also for who is watching right now. This can't be undone.", action: "End link", danger: true})) act(s.id + "/end", null, "The link has ended.")();
        }}, icon("close"), "End link"))));
    return {node, update};
  }
  const cards = new Map();

  const names = new Map();
  const driveName = (s) => names.get(s.drive) || "the drive";

  function draw() {
    const going = data.shares.filter((s) => !s.ended), over = data.shares.filter((s) => s.ended);
    for (const id of [...cards.keys()]) if (!going.some((s) => s.id === id)) cards.delete(id);
    for (const s of going) if (cards.has(s.id)) cards.get(s.id).update(s); else cards.set(s.id, one(s));
    const nodes = going.map((s) => cards.get(s.id).node);
    if (!nodes.length || nodes.some((node, i) => list.children[i] !== node) || list.children.length !== nodes.length) fill(list, nodes.length ? nodes : el("div", {class: "nothing"}, asleep(), el("h2", {}, over.length ? "No links at the moment" : "No links yet"),
      el("p", {class: "soft"}, "Pick a drive, choose the part, the cameras and the sound, and send the link. You can end it whenever you like."), el("div", {class: "actions"}, el("a", {class: "button main", href: "#/edit"}, icon("plus"), "New link"))));
    const open = old.querySelector("details")?.open;
    fill(old, over.length ? el("details", {class: "panel fold", open: open ? "" : null}, el("summary", {}, "Ended links", el("span", {class: "muted"}, String(over.length))), el("div", {class: "rows"}, over.map((s) => el("div", {class: "row"},
      el("span", {class: "grow"}, s.title || "Shared video", el("small", {}, (ended_[s.ended.why] || "Ended") + ", " + dated(s.ended.at) + ". Opened " + count(s.views, "time") + ".")),
      el("button", {class: "tool", type: "button", "aria-label": "Take it off this list", title: "Take it off this list", onclick: act(s.id + "/forget")}, icon("trash")))))) : null,
    data.used ? el("p", {class: "muted after"}, "The videos behind the links take " + bytes(data.used) + ". They stay when a drive is deleted, until the link ends.") : null);
  }

  async function load() {
    clearTimeout(timer);
    const answer = await get("/api/shares");
    if (gone || !alive()) return;
    data = answer;
    for (const from of [CLOUD, ARCHIVE]) for (const d of memory.get(from.list)?.answer.drives || (await remembered(from.list))?.answer.drives || []) if (!names.has(d.drive)) names.set(d.drive, d.title || dated(d.time || d.added));
    if (gone || !alive()) return;
    draw();
    const busy = data.shares.some((s) => !s.ended && s.source === "cloud" && s.videos.some((v) => !v.of || v.made < v.of));
    timer = setTimeout(() => load().catch(() => {}), busy ? 2500 : 30000);
  }
  here.refresh = () => load().catch(() => {});
  await load();
}
