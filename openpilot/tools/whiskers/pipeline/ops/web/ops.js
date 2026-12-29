"use strict";
// Everything from a conversation is put in as text, never as HTML.
const $ = (id) => document.getElementById(id);
const STATES = {blocked: "Needs you", failed: "Failed", working: "Working", idle: "Idle", done: "Done", stopped: "Stopped", passed: "Passed", waiting: "Waiting"};
const WHO = {person: "You", agent: "Agent", tool: "Tool", result: "Result", note: "Note"};
let page = "sessions", data = null, open = null, chat = null, quiet = false, asked = 0;

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k in node && k !== "list") node[k] = v;
    else node.setAttribute(k, v);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined && c !== ""));
  return node;
}

async function get(path, query = {}) {
  const answer = await fetch(`${path}?${new URLSearchParams(query)}`);
  if (!answer.ok) throw new Error(answer.status === 404 ? "It isn't there anymore." : "The page's program had a problem.");
  return answer.json();
}

const ago = (at) => {
  const s = Math.max(Date.now() / 1000 - at, 0);
  return s < 60 ? "just now" : s < 3600 ? `${Math.floor(s / 60)} min ago` : s < 86400 ? `${Math.floor(s / 3600)} h ago` : `${Math.floor(s / 86400)} d ago`;
};
const clock = (at) => at ? new Date(at * 1000).toLocaleString([], {month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"}) : "";
const lasts = (s) => s < 5400 ? `${Math.max(Math.round(s / 60), 1)} min` : `${(s / 3600).toFixed(1)} h`;
const state = (s) => el("span", {className: `state ${s}`}, STATES[s] || s);
const link = (href, text) => /^(https:\/\/|http:\/\/127\.0\.0\.1:)/.test(href) ? el("a", {href, target: "_blank", rel: "noreferrer"}, text) : el("span", {}, text);
const done = (s) => s.steps.filter((x) => x.state === "completed").length;

function sessionRow(s) {
  const facts = [s.source === "dsh" ? "DeepSeek" : "Claude", s.tree, s.steps.length ? `${done(s)} of ${s.steps.length} steps` : "", s.eta ? `about ${lasts(s.eta)} left` : "", ago(s.updated)];
  return el("button", {className: "row", "aria-current": String(open === s.id), onclick: () => show(s.id)},
    state(s.state), el("strong", {}, s.name), el("p", {}, s.why || s.doing), el("span", {className: "meta"}, facts.filter(Boolean).join(", ")));
}

function sessionList() {
  const recent = (s) => Date.now() / 1000 - s.updated < 2 * 86400;
  const attention = data.sessions.filter((s) => ["blocked", "failed"].includes(s.state) && recent(s));
  const working = data.sessions.filter((s) => s.state === "working");
  const rest = data.sessions.filter((s) => !attention.includes(s) && !working.includes(s)).sort((a, b) => b.updated - a.updated);
  const part = (title, rows) => rows.length ? [el("h3", {}, `${title} (${rows.length})`), ...rows.map(sessionRow)] : [];
  return [...part("Needs you", attention), ...part("Working", working), ...part("Earlier", rest)];
}

function branchList() {
  const tests = Object.fromEntries(data.tests.map((t) => [t.branch, t]));
  const rows = data.branches.map((b) => {
    const t = tests[b.name];
    const checks = t ? Object.entries(t.checks).map(([name, c]) => el("div", {}, state(c.state), name, c.why ? el("span", {className: "meta"}, `: ${c.why}`) : "")) : [];
    const old = t && !t.commit.startsWith(b.commit) ? el("div", {className: "meta"}, `Checked at ${t.commit}, not the newest commit`) : "";
    return el("tr", {}, el("td", {}, b.link ? link(b.link, b.name) : b.name, el("div", {className: "meta"}, b.subject)),
      el("td", {}, `${b.ahead} ahead, ${b.behind} behind`, b.pushed ? "" : el("div", {className: "waiting"}, "Not pushed")), el("td", {}, b.tree || "none"),
      el("td", {}, ago(b.at)), el("td", {}, ...(checks.length ? [...checks, old] : ["No checks yet"])));
  });
  return [el("div", {className: "wide"}, el("table", {}, el("tr", {}, ...["Branch", "Against whiskerspilot", "Worktree", "Last commit", "Checks"].map((h) => el("th", {}, h))), ...rows))];
}

function draw() {
  if (!data) return;
  const inList = (a) => page === "sessions" && ["blocked", "failed"].includes(data.sessions.find((s) => s.id === a.session)?.state);
  const alerts = data.alerts.filter((a) => !inList(a)).map((a) => el("li", {}, a.session ? el("button", {className: a.kind, onclick: () => show(a.session)}, a.text) : el("span", {className: a.kind}, a.text)));
  $("alerts").replaceChildren(...alerts);
  document.title = data.alerts.length ? `(${data.alerts.length}) Agents` : "Agents";
  const working = data.sessions.filter((s) => s.state === "working").length;
  $("status").className = "";
  $("status").replaceChildren(`${working} working, updated ${clock(data.at)}. ${data.gaming ? "The game is running. " : ""}`, link(data.dsh, "Open DeepSeek"));
  const at = $("list").scrollTop, focused = [...$("list").querySelectorAll("button")].indexOf(document.activeElement);
  if (page === "sessions") $("list").replaceChildren(...sessionList());
  if (page === "branches") $("list").replaceChildren(...branchList());
  $("list").scrollTop = at;
  if (focused >= 0) $("list").querySelectorAll("button")[focused]?.focus({preventScroll: true});
  if (open && $("facts")) $("facts").replaceChildren(...facts(data.sessions.find((s) => s.id === open)));
}

function facts(s) {
  if (!s) return [];
  const branch = data.branches.find((b) => s.tree && (b.name === s.tree || b.name === `whiskerspilot-${s.tree}`));
  const eta = s.eta ? `About ${lasts(s.eta)}, at the pace of the steps so far` : s.state === "working" ? "Not enough finished steps to say" : "";
  const list = [["State", el("span", {}, state(s.state), s.why)], ["Doing", s.doing], ["Time left", eta], ["Running", s.running.join("; ")], ["Folder", s.folder],
    ["Branch", branch ? (branch.link ? link(branch.link, branch.name) : branch.name) : s.tree], ["Started", clock(s.started)], ["Cost", s.dollars ? `$${s.dollars.toFixed(2)}` : ""],
    ["Links", s.links.length ? el("span", {}, ...s.links.flatMap((l) => [link(l, l.replace("https://", "")), " "])) : ""]];
  const steps = s.steps.length ? [el("h3", {}, `Steps, ${done(s)} of ${s.steps.length} done`), el("ol", {className: "steps"}, ...s.steps.map((x) => el("li", {className: x.state}, x.text)))] : [];
  return [el("dl", {className: "facts"}, ...list.filter(([, v]) => v).flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)])), ...steps];
}

const entry = (e) => el("article", {className: `entry ${e.who}${e.error ? " error" : ""}`},
  el("span", {className: "meta"}, `${WHO[e.who]}${e.tool ? ` ${e.tool}` : ""}, ${clock(e.at)}`), el("pre", {}, e.text || "(empty)"));

function shown() {
  const kinds = quiet ? ["person", "agent", "note"] : Object.keys(WHO);
  return chat.entries.filter((e) => kinds.includes(e.who)).map(entry);
}

function openPanel(...children) {
  $("detail").hidden = false;
  document.querySelector("main").classList.add("open");
  $("detail").replaceChildren(el("button", {className: "back", onclick: close}, "Back to the list"), ...children);
  $("detail").scrollTop = 0;
}

function close() {
  open = null;
  $("detail").hidden = true;
  document.querySelector("main").classList.remove("open");
  draw();
}

async function show(id, before) {
  const turn = ++asked;
  open = id;
  const s = data.sessions.find((x) => x.id === id);
  openPanel(el("p", {}, "Reading the conversation"));
  try {
    const got = await get("/api/chat", before ? {id, before} : {id});
    if (turn !== asked) return;
    chat = got;
    chat.live = !before;
  } catch (e) {
    if (turn === asked) openPanel(el("p", {className: "failed"}, e.message));
    return;
  }
  const older = el("button", {onclick: async () => {
    const more = await get("/api/chat", {id, before: chat.first});
    if (turn !== asked) return;
    chat.entries = [...more.entries, ...chat.entries];
    chat.first = more.first;
    older.hidden = !chat.first;
    $("chat").replaceChildren(...shown());
  }}, "Show earlier");
  older.hidden = !chat.first;
  const only = el("input", {type: "search", placeholder: "Search this conversation", "aria-label": "Search this conversation"});
  const tools = el("div", {className: "tools"},
    el("form", {onsubmit: (e) => { e.preventDefault(); find(only.value, id); }}, only),
    el("button", {"aria-pressed": String(quiet), onclick: (e) => { quiet = !quiet; e.target.setAttribute("aria-pressed", String(quiet)); $("chat").replaceChildren(...shown()); }}, "Without tools"),
    el("button", {onclick: () => $("detail").scrollTo(0, $("detail").scrollHeight)}, "Newest"));
  const plans = (await get("/api/plans").catch(() => [])).filter((p) => p.session === id);
  if (turn !== asked) return;
  openPanel(el("h2", {}, s ? s.name : id), el("div", {id: "facts"}, ...facts(s)),
    ...(plans.length ? [el("h3", {}, "Plans"), ...plans.map((p) => el("button", {onclick: () => showPlan(p)}, p.title))] : []),
    ...(chat.agents?.length ? [el("details", {}, el("summary", {}, `Helpers it started (${chat.agents.length})`), ...chat.agents.map((a) => el("button", {onclick: () => show(a.id)}, `${a.name}, ${ago(a.updated)}`)))] : []),
    el("h3", {}, "Conversation"), tools, older, el("div", {id: "chat"}, ...shown()));
  draw();
}

async function follow() {
  if (!open || !chat?.live || !$("chat")) return;
  const turn = asked, more = await get("/api/chat", {id: open, after: chat.last});
  if (turn !== asked || !$("chat")) return;
  chat.last = more.last;
  if (!more.entries.length) return;
  const box = $("detail"), atEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
  chat.entries.push(...more.entries);
  $("chat").replaceChildren(...shown());
  if (atEnd) box.scrollTo(0, box.scrollHeight);
}

async function find(words, id) {
  const turn = ++asked;
  open = null;
  openPanel(el("p", {}, "Searching"));
  try {
    const got = await get("/api/search", id ? {q: words, id} : {q: words});
    if (turn !== asked) return;
    openPanel(el("h2", {}, `${got.hits.length} found for "${words}"`),
      got.whole ? "" : el("p", {className: "meta"}, "Not everything was searched: it was too much, or is still being looked through for passwords."),
      ...got.hits.map((h) => el("button", {className: "row", onclick: () => show(h.id, h.open)}, el("strong", {}, h.name || WHO[h.who]), el("p", {}, h.text), el("span", {className: "meta"}, `${WHO[h.who]}, ${clock(h.at)}`))));
  } catch (e) {
    if (turn === asked) openPanel(el("p", {className: "failed"}, e.message));
  }
}

async function showPlan(p) {
  const turn = ++asked;
  open = null;
  const got = await get("/api/plan", {name: p.name});
  if (turn === asked) openPanel(el("h2", {}, p.title), p.session ? el("button", {onclick: () => show(p.session)}, "Open its conversation") : "", el("pre", {className: "plan"}, got.text));
}

async function plansPage() {
  const plans = await get("/api/plans");
  if (page === "plans") $("list").replaceChildren(...(plans.length ? plans.map((p) => el("button", {className: "row", onclick: () => showPlan(p)}, el("strong", {}, p.title), el("p", {}, ago(p.updated)))) : [el("p", {}, "No plans yet.")]));
}

for (const b of document.querySelectorAll("nav button")) b.addEventListener("click", () => {
  page = b.dataset.page;
  for (const other of document.querySelectorAll("nav button")) other.setAttribute("aria-pressed", String(other === b));
  close();
  if (page === "plans") plansPage();
});
$("search").addEventListener("submit", (e) => { e.preventDefault(); find(new FormData(e.target).get("q"), null); });

async function tick() {
  if (!document.hidden || !data) {
    try {
      data = await get("/api/overview");
      draw();
      await follow();
    } catch {
      $("status").className = "lost";
      $("status").textContent = "No connection to the page's program. What is shown may be old.";
    }
  }
  setTimeout(tick, 3000);
}
tick();
document.addEventListener("visibilitychange", () => { if (!document.hidden && data) get("/api/overview").then((d) => { data = d; draw(); }).catch(() => {}); });
