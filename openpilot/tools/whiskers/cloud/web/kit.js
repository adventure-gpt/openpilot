"use strict";
// What every page is made of: elements, icons, numbers in words, and what the server refuses. For the viewer (app.js) and for whoever has only a link (share.js).

const ICONS = {
  play: "M8 5v14l11-7z", pause: "M8 5v14M16 5v14", back: "M15 5l-7 7 7 7", search: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM20 20l-4-4",
  star: "M12 4l2.5 5.100 5.500.800-4 3.900 1 5.600-5-2.700-5 2.700 1-5.600-4-3.900 5.500-.800z", trash: "M5 7h14M9 7V4h6v3M7 7l1 13h8l1-13",
  down: "M12 4v11M7 11l5 5 5-5M5 20h14", rewind: "M4 5v5h5M4.600 10A8 8 0 1 1 4 13", forward: "M20 5v5h-5M19.400 10A8 8 0 1 0 20 13",
  refresh: "M20 5v5h-5M19.400 10A8 8 0 1 0 20 13", full: "M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5",
  cut: "M9 7a3 3 0 1 1-6 0 3 3 0 0 1 6 0zM9 17a3 3 0 1 1-6 0 3 3 0 0 1 6 0zM8.500 8.700L20 17.500M8.500 15.300L20 6.500",
  sound: "M4 10v4h3l5 4V6L7 10zM16 9a4 4 0 0 1 0 6M18.500 6.500a8 8 0 0 1 0 11", mute: "M4 10v4h3l5 4V6L7 10zM16 10l4 4M20 10l-4 4",
  grid: "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z", list: "M4 6h16M4 12h16M4 18h16", next: "M9 5l7 7-7 7",
  single: "M3 6h18v12H3z", pip: "M3 5h18v14H3zM13 12h6v5h-6z", side: "M3 6h8v12H3zM13 6h8v12h-8z", edit: "M5 19h4L19 9l-4-4L5 15z", check: "M5 12l5 5 9-10", undo: "M9 7L4 12l5 5M4 12h11a5 5 0 0 1 0 10h-3",
  pc: "M3 5h18v11H3zM9 20h6M12 16v4",
  stack: "M4 3h16v8H4zM4 13h16v8H4z", large: "M3 4h18v10H3zM3 16h8v5H3zM13 16h8v5h-8z", link: "M10 14a4 4 0 0 0 6 0l3-3a4 4 0 0 0-6-6l-1 1M14 10a4 4 0 0 0-6 0l-3 3a4 4 0 0 0 6 6l1-1",
  cut: "M6 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM6 21a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM8.500 7.800L20 18M8.500 16.200L20 6", copy: "M9 9h11v11H9zM5 15H4V4h11v1", plus: "M12 5v14M5 12h14", minus: "M5 12h14",
  close: "M6 6l12 12M18 6L6 18", send: "M12 15V4M8 8l4-4 4 4M5 12v8h14v-8", open: "M14 4h6v6M20 4l-9 9M18 14v6H4V6h6", clock: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7v5l3 2",
  film: "M3 5h18v14H3zM7 5v14M17 5v14M3 9.700h4M3 14.300h4M17 9.700h4M17 14.300h4", lock: "M6 11h12v9H6zM8.500 11V8a3.500 3.500 0 0 1 7 0v3", from: "M8 4H4v16h4M20 12H9M13 8l-4 4 4 4", to: "M16 4h4v16h-4M4 12h11M11 8l4 4-4 4",
  up: "M6 15l6-6 6 6", swap: "M7 4v13M3.500 13.500L7 17l3.500-3.500M17 20V7M13.500 10.500L17 7l3.500 3.500",
  float: "M21 10V5H3v14h7M13 13h8v6h-8zM6 8l4 4M10 8.500V12H6.500",
  keys: "M3 6h18v12H3zM7 10v0M11 10v0M15 10v0M18 14v0M6 14v0M9 14h6",
  key: "M15 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0zM3 20c.700-3.400 3.800-5.500 8-5.500M18 12.500a2.500 2.500 0 1 1 0 5 2.500 2.500 0 0 1 0-5zM18 17.500V22M18 20h2",
};
const SVG = new Set(["svg", "path", "polyline", "circle", "defs", "linearGradient", "stop"]);

const there = (c) => c !== null && c !== undefined && c !== false;

function el(tag, attributes, ...children) {
  const node = SVG.has(tag) ? document.createElementNS("http://www.w3.org/2000/svg", tag) : document.createElement(tag);
  for (const [name, value] of Object.entries(attributes || {})) {
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (there(value)) node.setAttribute(name, value);
  }
  node.append(...children.flat(3).filter(there));
  return node;
}

// el() leaves out what isn't there, but the browser's own replaceChildren would write "null"
const fill = (node, ...children) => node.replaceChildren(...children.flat(3).filter(there));
const icon = (name) => el("svg", {class: "icon i-" + name, viewBox: "0 0 24 24", "aria-hidden": "true"}, el("path", {d: ICONS[name]}));

// *** numbers in words ***

const pad = (n) => String(n).padStart(2, "0");
const clock = (s) => (s >= 3600 ? Math.floor(s / 3600) + ":" + pad(Math.floor(s / 60) % 60) : Math.floor(s / 60)) + ":" + pad(Math.floor(s % 60));
const long = (s) => {
  const m = Math.round(s / 60);
  return s < 59.5 ? Math.round(s) + " sec" : m < 60 ? m + " min" : Math.floor(m / 60) + " h " + m % 60 + " min";
};
const bytes = (n) => n >= 1e12 ? (n / 1e12).toFixed(1) + " TB" : n >= 1e9 ? (n / 1e9).toFixed(n % 1e9 ? 1 : 0) + " GB" : n >= 1e6 ? (n / 1e6).toFixed(n >= 1e7 ? 0 : 1) + " MB" : Math.ceil(n / 1e3) + " kB";
const count = (n, one, many) => n + " " + (n === 1 ? one : many || one + "s");

// *** asking for what isn't ready yet ***

// what the server says in whole sentences is meant for people
const sentence = (answer) => /^[A-Z].*[.!]$/.test(answer.error || "") ? answer.error : null;
// pc: the archive's PC can't answer, and why, in the server's words. preparing: it can in a moment
const refusal = (status, answer) => Object.assign(new Error(answer.pc ? answer.error : sentence(answer) || (status === 404 ? "That isn't here (anymore)." : "The server said " + status + ".")),
  {status, pc: answer.pc, state: answer.state, preparing: answer.preparing, of: answer.of});

// from the archive: the PC looks through a video before it can be played, and says how far it is
async function patiently(ask_, still, say) {
  for (;;) {
    try {
      return await ask_();
    } catch (error) {
      if (error.preparing === undefined || !still()) throw error;
      say?.("Your PC is getting this ready: " + (error.of - error.preparing) + " of " + error.of);
      await wait(700);
    }
  }
}

function toast(text) {
  const note = el("p", {class: "toast"}, text);
  fill(document.getElementById("toasts"), note);
  setTimeout(() => note.remove(), 5000);
}
