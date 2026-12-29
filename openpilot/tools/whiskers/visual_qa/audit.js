// What an eye would complain about on a page, found by measuring. Runs in the page, returns a list of {kind, what, where, more}.
// kinds: sideways, clipped, ellipsis, small, zoom, unnamed, contrast, covered, tiny, broken, raw, offscreen, touching
(options) => {
  const {touch = false, top = 0, bottom = 0} = options || {}, found = [], width = document.documentElement.clientWidth, height = innerHeight;
  const path = (e) => {
    const one = (n) => n.tagName.toLowerCase() + (n.id ? "#" + n.id : "") + (typeof n.className === "string" && n.className.trim() ? "." + n.className.trim().split(/\s+/).slice(0, 2).join(".") : "");
    const up = [];
    for (let n = e; n && n !== document.body && up.length < 3; n = n.parentElement) up.unshift(one(n));
    return up.join(" > ");
  };
  const words = (e) => (e.getAttribute("aria-label") || e.innerText || e.value || e.placeholder || "").trim().replace(/\s+/g, " ").slice(0, 60);
  const add = (kind, e, more) => found.push({kind, what: words(e), where: path(e), more});
  const shown = (e) => e.checkVisibility({opacityProperty: true, visibilityProperty: true, contentVisibilityAuto: true}) && e.getClientRects().length > 0;
  // while a dialog is open, only that can be used
  const modal = document.querySelector("dialog:modal"), all = [...(modal || document.body).querySelectorAll("*")].filter(shown);
  const hiddenForEyes = (e) => { const r = e.getBoundingClientRect(); return r.width <= 1 || r.height <= 1 || r.right <= 0 || r.bottom + scrollY <= 0; };
  const inScroller = (e) => { for (let n = e.parentElement; n && n !== document.body; n = n.parentElement) { const o = getComputedStyle(n).overflowX; if ((o === "auto" || o === "scroll") && n.scrollWidth > n.clientWidth + 1) return true; } return false; };

  if (document.documentElement.scrollWidth > width) {
    const wide = all.filter((e) => e.getBoundingClientRect().right > width + 1).slice(0, 4);
    found.push({kind: "sideways", what: "page is " + document.documentElement.scrollWidth + " wide in " + width, where: wide.map(path).join(" | "), more: ""});
  }
  for (const e of all) {
    const style = getComputedStyle(e), r = e.getBoundingClientRect(), own = [...e.childNodes].some((n) => n.nodeType === 3 && n.data.trim());
    if (hiddenForEyes(e)) continue;
    const field = e.matches("input:not([type=checkbox]):not([type=radio]):not([type=range]), select, textarea");
    if ((own || field) && style.overflowX !== "visible" && e.scrollWidth > e.clientWidth + 1 && !e.matches("pre, code, textarea") && style.overflowX !== "auto" && style.overflowX !== "scroll")
      add(style.textOverflow === "ellipsis" || style.webkitLineClamp !== "none" ? "ellipsis" : "clipped", e, `needs ${e.scrollWidth}, has ${e.clientWidth}`);
    if (own && style.overflowY === "hidden" && e.scrollHeight > e.clientHeight + 3) add(style.webkitLineClamp !== "none" ? "ellipsis" : "clipped", e, `needs ${e.scrollHeight} high, has ${e.clientHeight}`);
    if (own && !inScroller(e)) {  // cut off by something around it, or outside of the page
      const range = document.createRange(); range.selectNodeContents(e);
      const text = range.getBoundingClientRect();
      if (text.width > 2 && (text.right > width + 1 || text.left < -1) && r.right > 0 && r.left < width) add("offscreen", e, `from ${Math.round(text.left)} to ${Math.round(text.right)} of ${width}`);
      for (let n = e.parentElement; n && n !== document.body; n = n.parentElement) {
        const s = getComputedStyle(n);
        if (s.overflowX === "hidden" || s.overflowX === "clip") {
          const box = n.getBoundingClientRect();
          if (text.right > box.right + 1.5 && text.left < box.right && s.textOverflow !== "ellipsis" && style.textOverflow !== "ellipsis") add("clipped", e, `by ${path(n)}, ${Math.round(text.right - box.right)} px`);
          break;
        }
      }
    }
    if (own && parseFloat(style.fontSize) < 11) add("tiny", e, style.fontSize);
    if (field && touch && parseFloat(style.fontSize) < 16) add("zoom", e, `${style.fontSize}: an iPhone zooms in when it is tapped`);
    if (e.tagName === "IMG" && e.complete && !e.naturalWidth && e.getAttribute("src")) add("broken", e, new URL(e.src).pathname);
  }
  const pressable = all.filter((e) => e.matches("a[href], button, input:not([type=hidden]), select, textarea, summary, [role=button], [role=slider], [tabindex='0']"));
  for (const e of pressable) {
    const r = e.getBoundingClientRect(), style = getComputedStyle(e);
    if (!r.width || !r.height || hiddenForEyes(e)) continue;
    let w = r.width, h = r.height;
    const label = e.matches("input[type=checkbox], input[type=radio]") && e.closest("label");
    if (label) { const l = label.getBoundingClientRect(); w = l.width; h = l.height; }
    if (touch) for (const p of ["::before", "::after"]) {  // an enlarged area around it
      const s = getComputedStyle(e, p);
      if (s.content !== "none" && s.position === "absolute" && s.pointerEvents !== "none") { w = Math.max(w, parseFloat(s.width) || 0); h = Math.max(h, parseFloat(s.height) || 0); }
    }
    const inText = e.tagName === "A" && style.display === "inline";
    if (touch && (h < 43.5 || w < 43.5) && !(inText && w >= 43.5)) add("small", e, `${Math.round(w)} x ${Math.round(h)}`);
    else if (!touch && (h < 23.5 || w < 23.5) && !inText) add("small", e, `${Math.round(w)} x ${Math.round(h)} with a mouse`);
    const name = e.getAttribute("aria-label") || e.getAttribute("aria-labelledby") || e.getAttribute("title") || (e.labels && e.labels.length) || (e.innerText || e.textContent || "").trim() || e.querySelector("img[alt]:not([alt='']), svg title");
    if (!name) add("unnamed", e, e.outerHTML.slice(0, 100));
  }
  // under something else: only what is in the window now
  for (const e of pressable) {
    const r = e.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
    if (!r.width || !r.height || hiddenForEyes(e) || x < 0 || y < 0 || x > width || y > height || e.disabled) continue;
    const on = document.elementFromPoint(x, y);
    if (on && !e.contains(on) && !on.contains(e) && !(e.labels && [...e.labels].some((l) => l.contains(on)))) {
      const fixed = (() => { for (let n = on; n; n = n.parentElement) if (["fixed", "sticky"].includes(getComputedStyle(n).position)) return true; return false; })();
      if (!fixed) add("covered", e, "by " + path(on));
    }
    const pinned = (() => { for (let n = e; n && n !== document.body; n = n.parentElement) if (getComputedStyle(n).position === "fixed") return true; return false; })();
    if (pinned && bottom && r.bottom > height - bottom + 1 && r.top < height) add("covered", e, `in the home bar's ${bottom} px`);
    if (top && r.top < top - 1 && r.bottom > 0 && scrollY === 0) add("covered", e, `under the clock, at ${Math.round(r.top)} px`);
  }
  const said = (modal || document.body).innerText;
  for (const raw of [/\bundefined\b/, /\bNaN\b/, /\[object /, /\bnull\b/, /\{\s*"\w+"/, /Invalid Date/, /VERSION/]) if (raw.test(said) && !options?.raw) found.push({kind: "raw", what: said.match(raw)[0], where: "", more: said.slice(Math.max(0, said.search(raw) - 40), said.search(raw) + 40).replace(/\s+/g, " ")});
  const ids = {};
  for (const e of document.querySelectorAll("[id]")) ids[e.id] = (ids[e.id] || 0) + 1;
  // two words or symbols on top of each other in the header: each is fine for itself, so nothing above sees it
  const parts = [...document.querySelectorAll("header *, nav *")].filter((e) => shown(e) && !hiddenForEyes(e) && (e.tagName === "svg" || [...e.childNodes].some((n) => n.nodeType === 3 && n.data.trim()))).map((e) => {
    if (e.tagName === "svg") return [e, e.getBoundingClientRect()];
    const range = document.createRange(); range.selectNodeContents(e); return [e, range.getBoundingClientRect()];
  });
  for (let i = 0; i < parts.length; i++) for (const [b, q] of parts.slice(i + 1)) {
    const [a, r] = parts[i], wide = Math.min(r.right, q.right) - Math.max(r.left, q.left), high = Math.min(r.bottom, q.bottom) - Math.max(r.top, q.top);
    if (wide > 0.5 && high > 2 && !a.contains(b) && !b.contains(a)) add("touching", a, `${Math.round(wide)} px of ${path(b)}`);
  }
  for (const [id, n] of Object.entries(ids)) if (n > 1) found.push({kind: "raw", what: "id " + id + " " + n + " times", where: "", more: ""});
  return found;
}
