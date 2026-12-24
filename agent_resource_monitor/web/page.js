// Draws the page. Titles and names come from other programs, so all text is set as text and
// never as HTML.
"use strict";

const REFRESH_MS = 60_000;
const $ = (id) => document.getElementById(id);

let page = null;          // what is drawn now
let busy = false;         // a reading is under way
let closed = false;       // the server did not answer the last time
let asking = null;        // {target, page, at} while the question is open
let missed = false;       // a newer reading came while the question was open
let sort = { by: "commit", down: true };

// ---------- small helpers ----------

function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (name === "class") node.className = value;
    else if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value === true ? "" : value);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
}

const gb = (mb) => (mb >= 1024 ? (mb / 1024).toFixed(1) + " GB" : mb > 0 && mb < 1 ? "<1 MB" : Math.round(mb) + " MB");
const pct = (v) => (v === null ? "–" : v.toFixed(1) + "%");
const many = (n, one, more) => n + " " + (n === 1 ? one : more || one + "s");

function span(ms) {
  if (ms === null || ms === undefined) return "–";
  const min = ms / 60_000;
  if (min < 1) return "under a minute";
  if (min < 90) return Math.round(min) + " min";
  if (min < 48 * 60) return Math.round(min / 60) + " h";
  return Math.round(min / 1440) + " days";
}

function folderName(path) {
  return path ? path.split(/[\\/]/).filter(Boolean).pop() || path : "";
}

// ---------- the parts ----------

const GROUPS = [["sessions", "Claude sessions"], ["codex", "Codex"], ["desktop", "Claude desktop app"],
  ["browsers", "Browsers"], ["leftovers", "Leftovers"], ["programs", "Other programs"], ["none", "Not in any program"]];

function drawTop() {
  const m = page.memory;
  const share = m.commit_limit ? (100 * m.commit_used) / m.commit_limit : 0;
  const strong = el("b", {}, gb(m.commit_used));
  $("headline").replaceChildren(strong, " of " + gb(m.commit_limit) + " committed");
  $("headline").classList.toggle("high", share >= page.warn_pct);
  const idle = page.sessions.filter((s) => s.idle_ms >= page.idle_hours * 3_600_000);
  const parts = [Math.round(share) + "% of the limit. RAM in use is " + gb(m.ram_used) + " of " + gb(m.ram_total) + "."];
  if (idle.length) {
    const free = idle.reduce((sum, s) => sum + s.commit, 0);
    parts.push(many(idle.length, "session has", "sessions have") + " been idle for over " + many(page.idle_hours, "hour") +
      " and hold" + (idle.length === 1 ? "s " : " ") + gb(free) + ".");
  }
  $("summary").textContent = parts.join(" ");

  const sizes = { ...page.groups, none: page.no_process };
  const limit = m.commit_limit || 1;
  $("barLimit").textContent = gb(Math.max(0, m.commit_limit - m.commit_used)) + " left";
  $("bar").replaceChildren(...GROUPS.filter(([key]) => sizes[key] > 0).map(([key, name]) => {
    const part = el("div", { class: "g-" + key, title: name + ": " + gb(sizes[key]) });
    part.style.width = (100 * sizes[key]) / limit + "%";
    return part;
  }));
  $("bar").setAttribute("aria-label", GROUPS.map(([key, name]) => name + " " + gb(sizes[key])).join(", "));
  $("legend").replaceChildren(...GROUPS.map(([key, name]) =>
    el("li", {}, el("i", { class: "g-" + key }), name + " ", el("b", { class: "num" }, gb(sizes[key])))));
  $("barPanel").hidden = false;
}

function table(id, heads, rows, empty) {
  const box = $(id);
  if (!rows.length) {
    box.replaceChildren(el("p", { class: "empty" }, empty));
    return;
  }
  box.replaceChildren(el("table", {},
    el("thead", {}, el("tr", {}, ...heads)),
    el("tbody", {}, ...rows)));
}

const head = (text, right) => el("th", { scope: "col", class: right ? "r" : null }, text);
const cell = (value, right, cls) => el("td", { class: [right ? "r num" : "", cls || ""].join(" ").trim() || null }, value);

function sortHead(text, by) {
  const on = sort.by === by;
  return el("th", { scope: "col", class: "r", "aria-sort": on ? (sort.down ? "descending" : "ascending") : "none" },
    el("button", { type: "button", "data-focus": "sort-" + by, onclick: () => {
      sort = { by, down: on ? !sort.down : true };
      redraw();
    } }, text + (on ? (sort.down ? " ↓" : " ↑") : "")));
}

// Two sessions can share a title, so the folder goes with it, and the ID where there is no title.
const where = (t) => [t.folder, t.label === "Untitled session" ? "session " + t.key.slice(0, 8) : ""].filter(Boolean).join(" · ");

const STATUS = { idle: "Idle", busy: "Working", waiting: "Waiting for you" };

function stopCell(t) {
  if (t.problems.length) return cell(el("span", { class: "why" }, t.problems[0]), true);
  return cell(el("button", { class: "btn small", type: "button", "data-focus": t.kind + t.key,
    "aria-label": ["Stop " + t.label, where(t)].filter(Boolean).join(", "), onclick: () => ask(t) }, "Stop…"), true);
}

function drawSessions() {
  const value = { commit: (s) => s.commit, idle: (s) => (s.idle_ms === null ? -1 : s.idle_ms), free: (s) => s.free }[sort.by];
  const list = [...page.sessions].sort((a, b) => (value(b) - value(a)) * (sort.down ? 1 : -1) || a.key.localeCompare(b.key));
  const count = (status) => page.sessions.filter((s) => s.status === status).length;
  $("sessionsCount").textContent = list.length;
  const unknown = list.length - count("idle") - count("busy") - count("waiting");
  $("sessionsNote").textContent = gb(page.groups.sessions) + " together. " + count("idle") + " idle, " + count("busy") +
    " working, " + count("waiting") + " waiting for you" + (unknown ? ", " + unknown + " unknown." : ".");
  table("sessions",
    [head("Session"), head("Status"), sortHead("Idle for", "idle"), sortHead("Committed", "commit"),
      sortHead("Would free", "free"), head("CPU", true), head("", true)],
    list.map((s) => el("tr", {},
      el("td", { class: "name" }, el("div", { class: "title" }, s.label),
        el("div", { class: "sub", title: where(s) }, folderName(s.folder) || where(s))),
      el("td", {}, el("span", { class: "status s-" + (STATUS[s.status] ? s.status : "unknown") }, STATUS[s.status] || "Unknown")),
      cell(span(s.idle_ms), true, s.idle_ms >= page.idle_hours * 3_600_000 ? "long" : ""),
      cell(gb(s.commit), true),
      cell((s.free_estimated ? "~" : "") + gb(s.free), true),
      cell(pct(s.cpu), true), stopCell(s))),
    "No Claude session is running.");
}

const KIND = { "headless-browser": "Browser started by a script", "codex-runtime": "Codex plugin runtime",
  "mcp-server": "MCP server", "dev-tool": "Developer tool", shell: "Command line" };

function drawLeftovers() {
  const list = [...page.leftovers].sort((a, b) => b.commit - a.commit);
  $("leftoversCount").textContent = list.length;
  table("leftovers",
    [head("Leftover"), head("Running for", true), head("Processes", true), head("Committed", true),
      head("Would free", true), head("CPU", true), head("", true)],
    list.map((s) => el("tr", {},
      el("td", { class: "name" }, el("div", { class: "title" }, s.label), el("div", { class: "sub" }, KIND[s.detail] || s.detail)),
      cell(span(s.age_ms), true), cell(s.tree.length, true), cell(gb(s.commit), true),
      cell((s.free_estimated ? "~" : "") + gb(s.free), true), cell(pct(s.cpu), true), stopCell(s))),
    "Nothing was left behind.");
}

// ---------- slowdowns and the processor ----------

const OWNER = { session: "Claude session", leftover: "Leftover", codex: "Codex", monitor: "This monitor", "claude-desktop": "Claude desktop app" };
const whole = (v) => Math.round(v) + "%";

// What an owner is called beside the name of its program. A plain program has nothing to add.
function ownerText(kind, name) {
  if (kind === "session" || kind === "leftover") return OWNER[kind] + ": " + name;
  return OWNER[kind] || (kind === "browser" ? name : "");
}

function clock(ms, day) {
  const at = new Date(ms);
  const time = at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return day || at.toDateString() !== new Date(page.at_ms).toDateString()
    ? at.toLocaleDateString([], { month: "short", day: "numeric" }) + ", " + time : time;
}

const causeName = (c) => c.program + (c.script ? " running " + c.script : "");
const causeShare = (c) => whole(c.share) + (c.of === "ram" ? " of RAM" : " of the processor");

function peakText(s) {
  const parts = [];
  if (s.why !== "ram" && s.cpu_peak !== null) parts.push("processor " + whole(s.cpu_peak));
  if (s.why !== "cpu") parts.push("RAM " + whole(s.ram_peak));
  return parts.join(", ");
}

// Processes that start and end between two samples belong to nobody, and can be most of the load.
const unseen = (s) => (s.why !== "ram" && s.unowned >= 10
  ? "Another " + whole(s.unowned) + " of the processor went to programs too short-lived to name." : "");

function drawSlow() {
  const s = page.slowdowns.find((x) => x.running);
  $("slow").hidden = !s;
  if (!s) return $("slow").replaceChildren();
  const [main, ...others] = s.causes;
  const lines = [el("p", {}, el("b", {}, "Slow since " + clock(s.start_ms) + "."),
    main ? " Main cause: " + causeName(main) + ", " + causeShare(main) + "." : s.sampled ? " No single program stands out." : " The cause is not known yet.",
    " Peak: " + peakText(s) + ".")];
  const owner = main && ownerText(main.kind, main.owner);
  if (owner) lines.push(el("p", {}, owner));
  if (others.length) lines.push(el("p", {}, "Also: " + others.map((c) => causeName(c) + ", " + causeShare(c)).join("; ") + "."));
  if (unseen(s)) lines.push(el("p", {}, unseen(s)));
  return $("slow").replaceChildren(...lines);
}

function drawBusiest() {
  const since = page.recorder.last_ms === null ? null : page.at_ms - page.recorder.last_ms;
  $("busiestNote").textContent = page.cpu === null ? "Processor use is not known until the next sample."
    : "Share of the whole processor since the last sample, " + agoText(since) + ". All programs together: " + whole(page.cpu) + ".";
  $("busiest").replaceChildren(...page.busiest.map((b) => {
    const known = ["session", "leftover"].includes(b.kind) ? OWNER[b.kind] + ", mostly " + b.program : "";
    return el("li", {}, el("div", { class: "num" }, pct(b.cpu)), el("div", { class: "title" }, b.name),
      known ? el("div", { class: "sub" }, known) : null);
  }));
}

function drawSlowdowns() {
  table("slowdowns", [head("When"), head("Peak"), head("Main causes")],
    page.slowdowns.map((s) => {
      const end = s.running ? "now" : new Date(s.start_ms).toDateString() === new Date(s.last_ms).toDateString()
        ? new Date(s.last_ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : clock(s.last_ms, true);
      const causes = s.causes.map((c) => {
        const owner = ownerText(c.kind, c.owner);
        return el("div", { class: "cause" }, causeName(c) + ", " + causeShare(c), owner ? el("div", { class: "sub" }, owner) : null);
      });
      if (!causes.length) causes.push(s.sampled ? "No single program stood out." : s.running ? "Not known yet." : "Not known. No sample was stored while it lasted.");
      if (unseen(s)) causes.push(el("div", { class: "cause sub" }, unseen(s)));
      return el("tr", {}, el("td", { class: "num when" }, clock(s.start_ms, true) + " to " + end),
        el("td", { class: "num" }, peakText(s)), el("td", { class: "name wide" }, ...causes));
    }), "None. A slowdown is about two minutes at the processor or RAM limit.");
}

function drawRest() {
  const ago = (ms) => (ms === null ? "–" : span(page.at_ms - ms));
  $("codexPart").hidden = !page.codex.length;
  table("codex",
    [head("Helper"), head("Copies", true), head("Processes", true), head("Committed", true), head("CPU", true),
      head("Newest", true), head("Oldest", true)],
    [...page.codex].sort((a, b) => b.commit - a.commit).map((h) => el("tr", {},
      el("td", { class: "name" }, h.name), cell(h.copies, true), cell(h.procs, true), cell(gb(h.commit), true),
      cell(pct(h.cpu), true), cell(ago(h.newest_ms), true), cell(ago(h.oldest_ms), true))), "");
  table("programs",
    [head("Program"), head("Processes", true), head("Committed", true), head("RAM", true), head("CPU", true)],
    page.programs.map((p) => el("tr", {}, el("td", { class: "name" }, p.name), cell(p.procs, true),
      cell(gb(p.commit), true), cell(gb(p.ram), true), cell(pct(p.cpu), true))), "");
  table("activity", [head("When"), head("What"), head("Details")],
    page.activity.map((a) => el("tr", {},
      el("td", { class: "num when" }, new Date(a.ts_ms).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })),
      el("td", {}, ...activityWhat(a)), el("td", { class: "sub" }, activityDetail(a)))),
    "Nothing yet. Stops, refusals and warnings appear here.");
}

const OUTCOME = { stopped: "Stopped", "partly stopped": "Partly stopped", refused: "Refused to stop",
  cancelled: "Cancelled stopping", started: "Began to stop" };
const EVENT = { "memory-warning": "Memory warning", "warning-not-shown": "A warning could not be shown",
  "samples-missed": "Samples are missing", "clock-moved-back": "The clock moved back", setting: "Setting changed",
  "forget-titles": "Titles deleted", "session-files-unreadable": "Session files that could not be read",
  "session-fields-missing": "Session files lack a field this tool uses",
  "session-fields-new": "Session files have a new field", "titles-not-scrubbed": "Deleted titles are still in the file" };

function activityWhat(a) {
  if (a.kind === "setting") return ["Setting changed: ", el("b", {}, a.name)];
  if (a.kind !== "stop") return [EVENT[a.kind] || a.kind];
  return [(OUTCOME[a.outcome] || a.outcome) + " ", el("b", {}, a.name)];
}

function activityDetail(a) {
  let text = a.detail;
  if (a.kind.startsWith("session-f") && (text === "0" || text === "none")) return "Back to normal.";
  if (text.startsWith("[")) {
    try { text = JSON.parse(text).join(" "); } catch { /* shown as it is */ }
  } else if (text.startsWith("{")) {
    try {
      const d = JSON.parse(text);
      text = "to" in d ? "From " + JSON.stringify(d.from) + " to " + JSON.stringify(d.to) + "."
        : many(d.sessions, "session") + ("scripts" in d ? " and " + many(d.scripts, "script name") : "") + ".";
    } catch { /* shown as it is */ }
  }
  if (a.outcome === "stopped" && a.free) return "Would free " + gb(a.free) + ". " + text;
  return text;
}

function redraw() {
  const focused = document.activeElement && document.activeElement.dataset.focus;
  drawSlow();
  drawTop();
  drawBusiest();
  drawSessions();
  drawLeftovers();
  drawSlowdowns();
  drawRest();
  for (const id of ["busiestPart", "sessionsPart", "leftoversPart", "programsPart", "activityPart"]) $(id).hidden = false;
  if (focused) {
    const again = [...document.querySelectorAll("[data-focus]")].find((n) => n.dataset.focus === focused);
    if (again) again.focus({ preventScroll: true });
  }
  tick();
}

// ---------- reading and freshness ----------

function notice(text) {
  $("notice").textContent = text || "";
  $("notice").hidden = !text;
}

function gone() {
  closed = true;
  notice("The monitor does not answer. Press Refresh to try again. If it has closed, start it with: python -m agent_resource_monitor screen");
  document.querySelectorAll("main button").forEach((b) => { b.disabled = true; });
  tick();
}

async function load(fresh) {
  if (busy) return;
  busy = true;
  tick();
  try {
    const next = await api.page(fresh);
    if (!asking) {  // never change the page under an open question
      closed = false;
      page = next;
      notice(recorderNotice());
      redraw();
    } else missed = true;
  } catch (e) {
    if (e.closed) gone();
    else notice(e.message);
  }
  busy = false;
  tick();
}

function recorderNotice() {
  const r = page.recorder;
  if (r.last_ms === null) return "The recorder has not stored anything yet, so CPU use is not known and there is no history.";
  const late = page.at_ms - r.last_ms;
  // A reading that is under way right now also shows up here, so give it time to finish.
  if (r.totals_ms !== null && page.at_ms - r.totals_ms > 3 * 60_000) {
    return "Since " + clock(r.totals_ms) + " the recorder could only store the PC's totals. What used them is not known.";
  }
  return late > Math.max(3 * r.interval_min, 10) * 60_000
    ? "The recorder has not stored a sample for " + span(late) + ". CPU figures may be missing." : "";
}

function tick() {
  const text = busy ? "Reading this PC…" : closed ? "No answer" : page ? "Updated " + agoText(Date.now() - page.at_ms) : "";
  if ($("fresh").textContent !== text) $("fresh").textContent = text;
}

const agoText = (ms) => (ms < 60_000 ? "just now" : span(ms) + " ago");

// ---------- the question ----------

function fact(name, value) {
  return [el("dt", {}, name), el("dd", { class: "num" }, value)];
}

function ask(t) {
  asking = { target: t, page: page.id, at: performance.now() };
  const session = t.kind === "session";
  $("askTitle").textContent = session ? "Stop this session?" : "Stop this leftover?";
  $("askWhat").textContent = t.label;
  $("askWhere").textContent = where(t);
  $("askWhere").hidden = !where(t);
  $("askFacts").replaceChildren(
    ...fact("Would free", (t.free_estimated ? "about " : "") + gb(t.free) + " of RAM"),
    ...fact("Committed", gb(t.commit)),
    ...fact("Processes", String(t.tree.length)),
    ...(session ? fact("Idle for", span(t.idle_ms)) : fact("Running for", span(t.age_ms))));
  $("askCautions").replaceChildren(...t.cautions.map((c) => el("li", {}, c)));
  $("askCautions").hidden = !t.cautions.length;
  $("askAfter").textContent = !session ? "This cannot be undone. The program that started it has exited, but another one may still be using it."
    : t.app === "claude-desktop" ? "The conversation is kept. It stays in the Claude app, and a new message starts it again."
      : "The conversation is kept, but this session was not started by the Claude app. Whatever started it will see it end.";
  const [summary, tree] = $("askTree").children;
  summary.textContent = "Show the " + many(t.tree.length, "process", "processes") + " that will end";
  tree.replaceChildren(...t.tree.map((p) => {
    const row = el("div", {}, el("span", {}, p.name + (p.what ? "  " + p.what : "")), el("span", { class: "num" }, gb(p.commit)));
    row.firstChild.style.paddingLeft = Math.min(p.depth, 8) * 14 + "px";
    return row;
  }));
  $("askTree").open = false;
  $("askTree").hidden = false;
  $("askResult").replaceChildren();
  $("askGo").textContent = session ? "Stop session" : "Stop leftover";
  $("askGo").hidden = false;
  $("askGo").disabled = false;
  $("askCancel").textContent = "Cancel";
  $("askCancel").disabled = false;
  $("ask").showModal();
  $("askCancel").focus();
}

async function go() {
  if (performance.now() - asking.at < 700) return;  // the second half of a double click on the row's button
  const mine = asking, { target, page: id } = asking;
  asking.answered = true;
  $("askGo").disabled = $("askCancel").disabled = true;
  $("askResult").replaceChildren(el("p", {}, "Checking again, then stopping…"));
  let lines, bad = true;
  try {
    const r = await api.stop(id, target);
    if (r.outcome === "stopped") {
      bad = false;
      lines = ["Stopped. " + many(r.ended, "process", "processes") + " ended, which held " + gb(r.commit_mb) + " of committed memory.", ...r.problems];
    } else if (r.outcome === "partly stopped") {
      lines = ["Only part of it was stopped.", ...r.problems];
    } else {
      lines = ["Nothing was stopped.", ...r.problems];
    }
    if (r.still_there) lines.push(many(r.still_there, "process", "processes") + " started at the last moment and may still be running.");
    if (r.still_there === null) lines.push("This PC could not be read afterwards, so anything it started at the last moment was not checked.");
  } catch (e) {
    lines = [e.closed ? "The monitor closed before it answered. Open the screen again to see what happened." : e.message];
  }
  if (asking !== mine) return load(false);  // the question was closed meanwhile, and another may be open
  $("askResult").replaceChildren(...lines.map((text, i) => el("p", { class: (bad ? "bad" : "good") + (i ? " more" : "") }, text)));
  $("askGo").hidden = true;
  $("askTree").hidden = true;
  $("askCancel").textContent = "Close";
  $("askCancel").disabled = false;
  $("askCancel").focus();
}

function closed_question() {
  const was = asking;
  asking = null;
  if (!was) return;
  if (!was.answered) api.cancel(was.page, was.target).catch(() => {});
  if (was.answered || missed) {
    missed = false;
    load(false);
  }
}

$("askGo").addEventListener("click", go);
$("askCancel").addEventListener("click", () => $("ask").close());
$("ask").addEventListener("cancel", (e) => { if ($("askCancel").disabled) e.preventDefault(); });
$("ask").addEventListener("close", closed_question);
$("refresh").addEventListener("click", () => load(true));

setInterval(() => { if (!document.hidden && !asking) load(false); }, REFRESH_MS);
// A hidden page reads nothing, but it still says it is there, or the monitor would close.
setInterval(() => { if (document.hidden || asking) api.alive().catch((e) => { if (e.closed) gone(); }); }, REFRESH_MS);
setInterval(tick, 5_000);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && !asking && page && Date.now() - page.at_ms > REFRESH_MS) load(false);
});
load(false);
