// Draws the page. Titles and names come from other programs, so all text is set as text and
// never as HTML.
"use strict";

const REFRESH_MS = 30_000;
const ALIVE_MS = 60_000;

let page = null;          // the newest reading
let listed = null;        // the number of the page that the list shows. An error can leave an older list there
let busy = false;         // a reading is under way
let closed = false;       // the server did not answer the last time
let asking = null;        // {target, page, at} while the question is open
let missed = false;       // a newer reading came while the question was open
let looked = 0;           // when the last reading ended, whether or not it worked
let took = 0;             // how long it took
let sort = { by: "commit", down: true };
let folder = "";          // the chosen folder. Never stored, because forget-titles could not delete it
let rush = false;         // a reading was asked for while another was under way
let view = null;          // the page, filters, grouping, row height, theme and navigation, which the monitor remembers
let saving = Promise.resolve();
const open = new Set();   // the rows and groups a person opened or closed. Never stored
const shut = new Set();
const unopened = new Set();  // rows and groups that the search opened and the person closed again
let order = null;         // the rows as they were last drawn

// ---------- the parts ----------

const GROUPS = [...list.APPS, ["none", "Not in any program"]];

function drawTop() {
  const m = page.memory;
  const share = m.commit_limit ? (100 * m.commit_used) / m.commit_limit : 0;
  const strong = el("b", {}, gb(m.commit_used));
  $("headline").replaceChildren(strong, " of " + gb(m.commit_limit) + " committed");
  $("headline").classList.toggle("high", share >= page.warn_pct);
  const idle = page.rows.filter((r) => list.state(r, page.idle_hours) === "long");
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
  for (const bar of [$("bar"), $("slimBar")]) {
    bar.replaceChildren(...GROUPS.filter(([key]) => sizes[key] > 0).map(([key, name]) => {
      const part = el("div", { class: "g-" + key, title: name + ": " + gb(sizes[key]) });
      part.style.width = (100 * sizes[key]) / limit + "%";
      return part;
    }));
    bar.setAttribute("aria-label", GROUPS.map(([key, name]) => name + " " + gb(sizes[key])).join(", "));
  }
  $("slimText").textContent = gb(m.commit_used) + " of " + gb(m.commit_limit) + " committed";
  $("slimLeft").textContent = $("barLimit").textContent;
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
  return el("th", { scope: "col", class: "r", "aria-sort": on ? (sort.down ? "descending" : "ascending") : null },
    el("button", { type: "button", "data-focus": "sort-" + by, onclick: () => {
      sort = { by, down: on ? !sort.down : true };
      drawList();
    } }, text + (on ? (sort.down ? " ↓" : " ↑") : "")));
}

// Two sessions can share a title, so the folder goes with it, and the ID where there is no title.
const where = (t) => [t.folder, t.label === "Untitled session" ? "session " + t.key.slice(0, 8) : ""].filter(Boolean).join(" · ");

const STATUS = { idle: "Idle", busy: "Working", waiting: "Waiting for you" };

// ---------- about, and what this tool uses itself ----------

const LINKS = [["The code and the README", ""], ["What it may read, store and stop", "/blob/main/docs/safety-model.md"], ["What changed in each version", "/blob/main/CHANGELOG.md"],
  ["Report a problem", "/issues"], ["The licence, MIT", "/blob/main/LICENSE"]];

function drawOwn() {
  const own = page.rows.find((r) => r.kind === "monitor");
  const uses = own ? gb(own.commit) + " of committed memory" + (own.cpu === null ? "" : " and " + pct(own.cpu) + " of the processor") : "";
  $("own").textContent = own ? "This tool: " + gb(own.commit) + (own.cpu === null ? "" : ", " + pct(own.cpu) + " CPU") : "";
  $("own").title = "The program behind this page. The recorder is not in it.";
  $("aboutOwn").textContent = (own ? "The program behind this page uses " + uses + " now." : "What the program behind this page uses is not known.") +
    " The browser that shows the page is not in it. The recorder runs for a few seconds with each sample, and what it uses then is not known here.";
}

function drawAbout() {
  $("aboutFacts").replaceChildren(...fact("Version", page.about.version));
  $("aboutLinks").replaceChildren(...LINKS.map(([name, path]) =>
    el("li", {}, el("a", { href: page.about.repository + path, target: "_blank", rel: "noopener noreferrer" }, name + " ↗"))));
  $("aboutSigns").replaceChildren(...list.APPS.map(([app, name]) => el("li", {}, sign(app), name)));
}

// ---------- the list ----------

const COLUMNS = 9;

function stopCell(t) {
  if (t.problems.length) return cell(el("span", { class: "why" }, t.problems[0]), true);
  return cell(el("button", { class: "btn small", type: "button", "data-stop": true, disabled: closed, "data-focus": "stop" + list.id(t),
    "aria-label": ["Stop " + t.label, where(t)].filter(Boolean).join(", "), onclick: () => ask(t, listed) }, "Stop…"), true);
}

// Rows that gather processes of one name, which are no tree.
const byName = (kind) => ["program", "browser", "scripted-browser"].includes(kind);

// One process of an open row. Where it is all there is to the row, the row's own button does the same.
// A search can open rows with a thousand processes, so the buttons are copies, and one listener serves them all.
const PART = cell(el("button", { class: "btn small", type: "button", "data-stop": true }, "Stop…"), true);

function stopPart(r, p) {
  const whole = r.tree.length === 1 || (!byName(r.kind) && !p.depth && r.tree.filter((q) => !q.depth).length === 1);
  if (whole || r.kind === "monitor") return cell("", true);
  const out = PART.cloneNode(true), button = out.firstChild;
  button.disabled = closed;
  button.dataset.pid = p.pid;
  button.dataset.focus = "stop" + list.id(r) + "|" + p.pid;
  button.ariaLabel = "Stop " + p.name + ", number " + p.pid + ", of " + r.label;
  return out;
}

$("list").addEventListener("click", (e) => {
  const button = e.target.closest("[data-pid]");
  if (button) askPart(Number(button.dataset.pid));
});

function flip(set, key) {
  if (!set.delete(key)) set.add(key);
}

// What a row says under its name.
function subText(r) {
  if (r.kind === "session") return list.folderName(r.folder) || where(r);
  if (r.kind === "leftover") return "Leftover: " + (list.KIND[r.detail] || r.detail) + ", running for " + span(r.age_ms);
  return r.kind === "codex" && r.detail ? "Started by " + r.detail : "";
}

// One or two letters match a process in nearly every row, so they open none.
const opens = () => /^\d+$|\S{3}/.test($("search").value.trim());

function drawRow({ row: r, hits }, number) {
  const key = list.id(r);
  const found = hits.length > 0 && opens() && !unopened.has(key);
  const isOpen = open.has(key) || found;
  const toggle = () => {
    if (isOpen) {
      open.delete(key);
      if (hits.length) unopened.add(key);
    } else open.add(key);
    drawList(true);
  };
  const inside = "inside" + number;
  const out = [el("tr", { class: isOpen ? "opened" : null },
    el("th", { class: "name", scope: "row" }, el("div", { class: "opener" },
      el("button", { type: "button", class: "arrow", "data-focus": "open" + key, "aria-expanded": String(isOpen),
        "aria-controls": isOpen ? inside : null, "aria-label": "Processes of " + r.label, onclick: toggle }),
      el("div", {}, el("div", { class: "title" }, sign(r.app, true), r.label), el("div", { class: "sub", title: where(r) || null }, subText(r))))),
    el("td", {}, r.kind === "session"
      ? el("span", { class: "status s-" + (STATUS[r.status] ? r.status : "unknown") }, STATUS[r.status] || "Unknown") : ""),
    cell(r.kind === "session" ? span(r.idle_ms) : "", true, list.state(r, page.idle_hours) === "long" ? "long" : ""),
    cell(plain(r.tree.length), true), cell(gb(r.commit), true), el("td", {}, r.kind === "session" ? spark(r) : ""),
    cell(r.free === undefined || r.free === null ? "" : (r.free_estimated ? "~" : "") + gb(r.free), true),
    cell(pct(r.cpu), true), stopCell(r))];
  if (isOpen) out.push(el("tr", { class: "inside", id: inside }, el("td", { colspan: COLUMNS }, ...drawInside(r, open.has(key) ? null : hits, hits, key))));
  return out;
}

// The inside of an open row. `only` limits it to what a search found.
function drawInside(r, only, hits, key) {
  const facts = ["Working sets " + gb(r.ram) + ", with shared pages counted in each process", r.age_ms === null ? "" : "running for " + span(r.age_ms), where(r)].filter(Boolean);
  const out = [el("p", { class: "note" }, facts.join(" · "))];
  if (!only) out.push(rowCharts(r, key));  // a search can open many rows at once, and those show only what it found
  if (r.helpers) out.push(drawHelpers(r.helpers));
  const some = only ? list.branch(r.tree, only) : r.tree, marked = new Set(hits);
  out.push(el("table", { class: "procs", "aria-label": "Processes of " + r.label },
    el("thead", {}, el("tr", {}, head("Process"), head("Runs"), head("Number", true), head("Committed", true), head("CPU", true), el("td", {}))),
    el("tbody", {}, ...some.map((p) => {
      const name = el("td", {}, marked.has(p.pid) ? el("mark", {}, p.name) : p.name);
      if (p.depth) name.style.paddingLeft = 12 + Math.min(p.depth, 8) * 14 + "px";
      return el("tr", {}, name, el("td", { class: "sub" }, p.what), cell(String(p.pid), true), cell(gb(p.commit), true), cell(pct(p.cpu), true), stopPart(r, p));
    }))));
  if (some.length < r.tree.length) {
    out.push(el("button", { class: "btn small", type: "button", "data-focus": "all" + key, onclick: () => {
      open.add(key);
      drawList(true);
      again("open" + key);
    } }, "Show all " + plain(r.tree.length) + " processes"));
  }
  return out;
}

function drawHelpers(helpers) {
  return el("table", { class: "procs", "aria-label": "Helpers that Codex started" },
    el("thead", {}, el("tr", {}, head("Helper"), head("Copies", true), head("Processes", true), head("Committed", true),
      head("Private RAM", true), head("CPU", true), head("Newest", true), head("Oldest", true))),
    el("tbody", {}, ...[...helpers].sort((a, b) => b.commit - a.commit).map((h) => el("tr", {},
      el("td", {}, h.name), cell(plain(h.copies), true), cell(plain(h.procs), true), cell(gb(h.commit), true), cell(helperRam(h), true),
      cell(pct(h.cpu), true), cell(lastTime(h.newest), true), cell(lastTime(h.oldest), true)))));
}

const groupId = (g) => view.group + "|" + g.key;
// A search opens every group that it finds something in. A group closed after that stays closed.
const closedGroups = () => ($("search").value.trim() ? unopened : shut);

function drawGroup(g, number) {
  const key = groupId(g), isOpen = !closedGroups().has(key);
  return el("tr", { class: "group" }, el("th", { colspan: COLUMNS, scope: "rowgroup" }, el("button", { type: "button", "data-focus": "group" + key,
    "aria-expanded": String(isOpen), "aria-controls": "group" + number, title: g.path || null, onclick: () => {
      flip(closedGroups(), key);
      drawList(true);
    } }, el("span", { class: "arrow" }), el("b", {}, g.name), el("span", { class: "num" }, many(g.items.length, "row") + ", " + gb(g.commit)),
  g.path ? el("span", { class: "sub" }, g.path) : null)));
}

// `hold` keeps the rows where they are, so that no other Stop button moves under the pointer.
function drawList(hold) {
  const focused = document.activeElement && document.activeElement.dataset.focus;
  const inside = $("list").contains(document.activeElement);
  const now = list.arrange(page.rows, { ...view, folder }, $("search").value, sort, page.idle_hours, hold ? order : null);
  order = list.placed(now.groups);
  if (!hold) $("resort").hidden = true;
  const grouped = view.group !== "none";
  $("chips").replaceChildren(...[["all", "All"], ...list.APPS].map(([app, name]) =>
    el("button", { type: "button", class: "chip", "data-focus": "app" + app, "aria-pressed": String(view.app === app),
      onclick: () => choose({ app }) }, app === "all" ? null : sign(app), name + " ", el("span", { class: "num" }, plain(now.counts[app])))));
  const shown = "Showing " + (now.shown < now.total ? plain(now.shown) + " of " + plain(now.total) : "all " + plain(now.total)) +
    (folder ? ", in one folder" : "") + ".";
  if ($("shown").textContent !== shown) $("shown").textContent = shown;  // a screen reader reads every change
  $("clear").hidden = !$("search").value && !folder && view.app === "all" && view.state === "any";
  $("expand").hidden = $("collapse").hidden = !grouped || !now.shown;
  $("list").classList.toggle("compact", view.rows === "compact");
  let number = 0;
  const bodies = now.groups.map((g, i) => el("tbody", { id: grouped ? "group" + i : null }, grouped ? drawGroup(g, i) : null,
    ...(grouped && closedGroups().has(groupId(g)) ? [] : g.items.flatMap((item) => drawRow(item, number++)))));
  $("list").replaceChildren(now.shown ? el("table", { class: "owners" },
    el("thead", {}, el("tr", {}, head("Name"), head("Status"), sortHead("Idle for", "idle"), head("Processes", true),
      sortHead("Committed", "commit"), head("Last 24 h"), sortHead("Would free", "free"), sortHead("CPU", "cpu"), el("td", {}))), ...bodies)
    : el("p", { class: "empty" }, "Nothing matches."));
  listed = page.id;  // only now, so that a Stop button never sends a newer number than its row shows
  // When its row is gone, the focus must not land on another row's button.
  if (!again(focused) && inside) $("list").focus({ preventScroll: true });
}

// Give the keyboard focus back to the button that was drawn again.
function again(focused) {
  const node = focused && [...document.querySelectorAll("[data-focus]")].find((n) => n.dataset.focus === focused);
  if (node) node.focus({ preventScroll: true });
  return Boolean(node);
}

function drawListNote() {
  const sessions = page.rows.filter((r) => r.kind === "session");
  const count = (status) => sessions.filter((s) => s.status === status).length;
  const unknown = sessions.length - count("idle") - count("busy") - count("waiting");
  $("listNote").textContent = many(sessions.length, "Claude session") + ": " + count("idle") + " idle, " + count("busy") + " working, " +
    count("waiting") + " waiting for you" + (unknown ? ", " + unknown + " unknown." : ".") +
    " Leftovers are helpers and browsers that have run for over 30 minutes and whose starting program has exited.";
  $("rest").textContent = page.no_process ? "Not in any program: " + gb(page.no_process) + ". Windows itself and shared memory use it."
    : "The rows add up to more than the headline, because the two were read a few seconds apart.";
  $("state").options[1].textContent = "Idle over " + page.idle_hours + " h";
}

// ---------- what the monitor remembers ----------

function choose(change) {
  const was = view.tab;
  view = { ...view, ...change };
  // Only what was changed, because another window may have changed the rest. One after the other,
  // so that the last choice wins. A choice that cannot be kept is not worth a message.
  saving = saving.then(() => api.view(change)).catch(() => {});
  drawView();
  if (view.tab !== was) {
    scrollTo(0, 0);
    if (view.tab === "history" && past) drawPast();
    if (view.tab === "settings") openSettings();
    refreshIfDue();
    pastIfDue();
  }
  if (["app", "state", "group", "rows"].some((key) => key in change)) drawList();
}

function drawView() {
  document.documentElement.dataset.theme = view.theme;
  $("theme").value = view.theme;
  $("themePart").hidden = false;
  for (const tab of $("tabs").children) {
    const on = tab.dataset.tab === view.tab;
    tab.setAttribute("aria-selected", String(on));
    tab.tabIndex = on ? 0 : -1;
    $(tab.getAttribute("aria-controls")).hidden = !on;
  }
  $("tabs").hidden = false;
  const narrow = view.nav === "narrow";
  $("frame").classList.toggle("narrow", narrow);
  for (const tab of $("tabs").children) tab.title = narrow ? tab.textContent : "";
  $("fold").ariaLabel = $("fold").title = narrow ? "Show the names of the pages" : "Show only the icons of the pages";
  $("state").value = view.state;
  $("group").value = view.group;
  $("compact").checked = view.rows === "compact";
}

// ---------- slowdowns and the processor ----------

const OWNER = { session: "Claude session", leftover: "Leftover", codex: "Codex", monitor: "This monitor", "claude-desktop": "Claude desktop app" };
const whole = (v) => Math.round(v) + "%";

// What an owner is called beside the name of its program. A plain program has nothing to add.
function ownerText(kind, name) {
  if (kind === "session" || kind === "leftover") return OWNER[kind] + ": " + name;
  return OWNER[kind] || (kind === "browser" || kind === "scripted-browser" ? name : "");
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

// Programs that start and end between two samples are the usual reason, but not the only one.
const unseen = (s) => (s.why !== "ram" && s.unowned >= 10
  ? "Another " + whole(s.unowned) + " of the processor could not be attributed. Programs that ended between two samples are the usual reason." : "");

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

function slowCauses(s) {
  const causes = s.causes.map((c) => {
    const owner = ownerText(c.kind, c.owner);
    return el("div", { class: "cause" }, causeName(c) + ", " + causeShare(c), owner ? el("div", { class: "sub" }, owner) : null);
  });
  if (!causes.length) causes.push(s.sampled ? "No single program stood out." : s.running ? "Not known yet." : "Not known. No sample was stored while it lasted.");
  if (unseen(s)) causes.push(el("div", { class: "cause sub" }, unseen(s)));
  return causes;
}

function drawSlowdowns() {
  table("slowdowns", [head("When"), head("Peak"), head("Main causes")],
    page.slowdowns.map((s) => {
      const end = s.running ? "now" : new Date(s.start_ms).toDateString() === new Date(s.last_ms).toDateString()
        ? new Date(s.last_ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : clock(s.last_ms, true);
      return el("tr", {}, el("td", { class: "num when" }, clock(s.start_ms, true) + " to " + end),
        el("td", { class: "num" }, peakText(s)), el("td", { class: "name wide" }, ...slowCauses(s)));
    }), "None. A slowdown is about two minutes at the processor or RAM limit.");
}

function drawActivity() {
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
  "session-fields-new": "Session files have a new field", "titles-not-scrubbed": "Deleted titles are still in the file",
  "slow-reading": "The fast reading of the processes failed, and the slow one was used",
  "summary-failed": "ChatGPT and Codex together could not be worked out. The rest of the sample was stored" };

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
      text = "added" in d ? "Added " + JSON.stringify(d.added) + "." : "removed" in d ? "Removed " + JSON.stringify(d.removed) + "."
        : "to" in d ? "From " + JSON.stringify(d.from) + " to " + JSON.stringify(d.to) + "."
        : many(d.sessions, "session") + ("scripts" in d ? " and " + many(d.scripts, "script name") : "") + ".";
    } catch { /* shown as it is */ }
  }
  if (a.outcome === "stopped" && a.free) return "Would free " + gb(a.free) + ". " + text;
  return text;
}

function redraw() {
  // The innermost row that has a button. In an open row, the row around its processes is under the pointer too.
  const pointed = [...$("list").querySelectorAll("tr:hover")].reverse().map((r) => r.querySelector("[data-focus]")).find(Boolean);
  const was = pointed && pointed.getBoundingClientRect().top;
  drawSlow();
  drawTop();
  drawOwn();
  drawAbout();
  drawBlocks();
  drawCombined();
  if (folder && !list.folders(page.rows).some((f) => f.key === folder)) folder = "";  // its last session is gone
  const focused = document.activeElement && document.activeElement.dataset.focus;
  drawFolders();
  again(focused);
  if (!rush) drawProtected();  // otherwise the list changed since, and another reading follows
  drawBusiest();
  drawListNote();
  // The list itself has the focus after "Sort again", which must not hold the order at once.
  const busyHere = ["list", "resort"].some((id) => $(id).matches(":hover") || $(id).contains(document.activeElement)) &&
    !(document.activeElement === $("list") && !$("list").matches(":hover"));
  drawList(busyHere);
  $("resort").hidden = !busyHere;
  // Something above may have grown or gone, so bring the row back under the pointer.
  const now = pointed && [...$("list").querySelectorAll("[data-focus]")].find((n) => n.dataset.focus === pointed.dataset.focus);
  if (now) scrollBy(0, now.getBoundingClientRect().top - was);
  drawSlowdowns();
  drawActivity();
  if ($("recordPart").hidden) followRecording(api.recording);  // one may run already, started before a reload
  for (const id of ["busiestPart", "recordPart", "listPart", "activityPart"]) $(id).hidden = false;
  tick();
}

// ---------- reading and freshness ----------

let late = "";  // the result of a stop whose question was closed before the answer came

function notice(text) {
  const all = [late, text].filter(Boolean).join(" ");
  $("notice").textContent = all;
  $("notice").hidden = !all;
}

function gone() {
  closed = true;
  notice("The monitor does not answer. Press Refresh to try again. If it has closed, start it with: python -m agent_resource_monitor screen");
  document.querySelectorAll("[data-stop]").forEach((b) => { b.disabled = true; });  // the rest works on what is here
  tick();
}

async function load(fresh) {
  if (busy) {
    rush = rush || fresh;
    return;
  }
  busy = true;
  const began = Date.now();
  tick();
  try {
    const next = await api.page(fresh);
    if (!asking) {  // never change the page under an open question
      closed = false;
      page = next;
      if (!view) {  // later, what is on the page is newer than what was stored
        view = next.view;
        drawView();
        if (view.tab === "settings") openSettings();
      }
      notice(recorderNotice());
      redraw();
    } else missed = true;
  } catch (e) {
    if (e.closed) gone();
    else notice("This page could not be updated: " + e.message);
    $("wordsNow").textContent = "What it protects right now is not known, because this PC could not be read.";
  }
  busy = false;
  looked = Date.now();
  took = looked - began;
  tick();
  if (rush) {
    rush = false;
    load(true);
  } else pastIfDue();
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
  const text = busy ? "Reading this PC…" : closed ? "No answer" : page ? "Read at " + clock(page.at_ms) + ", " + agoText(Date.now() - page.at_ms) : "";
  if ($("fresh").textContent !== text) $("fresh").textContent = text;
}

const agoText = (ms) => (ms < 60_000 ? "just now" : span(ms) + " ago");

// ---------- the question ----------

function fact(name, value) {
  return [el("dt", {}, name), el("dd", { class: "num" }, value)];
}

// What the question calls a target, and what it says about afterwards.
const TARGET = {
  session: ["this session", "Stop session"],
  leftover: ["this leftover", "Stop leftover", "This cannot be undone. The program that started it has exited, but another one may still be using it."],
  codex: ["Codex", "Stop Codex", "This cannot be undone. Whatever still needs Codex may start it again."],
  browser: ["this browser", "Stop browser", "This cannot be undone. You can start it again as usual."],
  "scripted-browser": ["this browser", "Stop browser", "This cannot be undone. The script that runs it may fail, or start it again."],
  "claude-desktop": ["the Claude app", "Stop the app", "This cannot be undone. You can start it again as usual."],
  program: ["this program", "Stop program", "This cannot be undone. You can start it again as usual, and some programs start again by themselves."],
  process: ["this process", "Stop process", "This cannot be undone. Whatever started it may fail, or start it again."],
};
let wanted = 0;  // the newest question about one process, because its answer takes a moment

async function askPart(pid) {
  const mine = ++wanted;
  let target;
  try {
    target = await api.ask(listed, pid);
  } catch (e) {
    if (mine !== wanted || asking) return;
    if (e.closed) return gone();
    target = { kind: "process", label: "", problems: [e.message], tree: [], commit: null };
  }
  if (mine === wanted && !asking) ask(target, target.page);
}

function ask(t, drawn) {
  wanted++;
  asking = { target: t, page: drawn, at: performance.now() };
  const session = t.kind === "session", never = t.problems.length > 0;
  $("askTitle").textContent = never ? "This cannot be stopped" : "Stop " + TARGET[t.kind][0] + "?";
  $("askWhat").textContent = t.label + (t.pid ? ", number " + t.pid : "");
  $("askWhere").textContent = t.part_of ? "Part of " + [t.part_of, t.folder].filter(Boolean).join(", ") : where(t);
  $("askWhere").hidden = !$("askWhere").textContent;
  $("askFacts").hidden = !t.tree.length;
  $("askFacts").replaceChildren(
    ...(typeof t.free === "number" ? fact("Would free", (t.free_estimated ? "about " : "") + gb(t.free) + " of RAM") : []),
    ...fact("Committed", gb(t.commit)),
    ...fact("Processes", String(t.tree.length)),
    ...(session && t.idle_ms !== null ? fact("Idle for", span(t.idle_ms)) : fact("Running for", span(t.age_ms))));
  const cautions = never ? t.problems : t.cautions;
  $("askCautions").replaceChildren(...cautions.map((c) => el("li", {}, c)));
  $("askCautions").hidden = !cautions.length;
  const risky = !never && t.risks.length > 0;
  $("askRisks").hidden = !risky;
  $("askRisks").firstElementChild.replaceChildren(...(risky ? t.risks.map((r) => el("li", {}, r.text)) : []));
  $("askSure").checked = false;
  $("askSure").disabled = false;
  $("askAfter").hidden = never;
  $("askAfter").textContent = !session ? TARGET[t.kind][2] : t.started_by === "claude-desktop" ? "The conversation is kept. It stays in the Claude app, and a new message starts it again."
      : !t.started_by ? "Nothing says what started this session, or whether its conversation can be continued."
      : "The conversation is kept, but this session was not started by the Claude app. Whatever started it will see it end.";
  const [summary, tree] = $("askTree").children;
  summary.textContent = "Show the " + many(t.tree.length, "process", "processes") + " that will end" +
    (risky && t.risks.some((r) => r.code !== "below") ? ", with whatever they start " +
      (byName(t.kind) ? "under the same name" : "in this row") + " until then" : "");
  tree.replaceChildren(...t.tree.map((p) => {
    const row = el("div", {}, el("span", {}, p.name + (p.what ? "  " + p.what : "") + ", number " + p.pid), el("span", { class: "num" }, gb(p.commit)));
    row.firstChild.style.paddingLeft = Math.min(p.depth, 8) * 14 + "px";
    return row;
  }));
  $("askTree").open = false;
  $("askTree").hidden = never;
  const others = never ? [] : t.others;
  $("askOthers").firstElementChild.textContent = "Show what goes on (" + plain(others.length) + ")";
  $("askOthers").lastElementChild.replaceChildren(...others.map((name) => el("div", {}, name)));
  $("askOthers").open = false;
  $("askOthers").hidden = $("askGoesOn").hidden = !others.length;
  $("askResult").replaceChildren();
  $("askGo").textContent = TARGET[t.kind][1];
  $("askGo").hidden = never;
  $("askGo").disabled = risky;
  $("askCancel").textContent = never ? "Close" : "Cancel";
  if (never) asking.answered = true;  // there is nothing to say no to
  $("askCancel").disabled = false;
  $("ask").showModal();
  $("askCancel").focus();
}

async function go() {
  if (performance.now() - asking.at < 700) return;  // the second half of a double click on the row's button
  const mine = asking, { target, page: id } = asking;
  asking.answered = true;
  $("askGo").disabled = $("askCancel").disabled = $("askSure").disabled = true;
  $("askResult").replaceChildren(el("p", {}, "Checking again, then stopping…"));
  let lines, bad = true;
  try {
    const r = await api.stop(id, target, target.risks.map((r) => r.code));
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
  if (asking !== mine || !$("ask").open) {  // the question was closed meanwhile, and another may be open
    late = target.label + ": " + lines.join(" ");
    notice(recorderNotice());
    return load(false);
  }
  $("askResult").replaceChildren(...lines.map((text, i) => el("p", { class: (bad ? "bad" : "good") + (i ? " more" : "") }, text)));
  $("askGo").hidden = true;
  $("askTree").hidden = $("askOthers").hidden = $("askGoesOn").hidden = $("askRisks").hidden = true;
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
$("askSure").addEventListener("change", (e) => { $("askGo").disabled = !e.target.checked; });
$("askCancel").addEventListener("click", () => $("ask").close());
$("ask").addEventListener("cancel", (e) => { if ($("askCancel").disabled) e.preventDefault(); });
// A browser closes a dialog when Escape is pressed again, whatever the line above says. The key goes to
// the document, because nothing in the question can have the focus while its buttons are disabled.
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && $("ask").open && $("askCancel").disabled) e.preventDefault(); }, true);
$("ask").addEventListener("close", closed_question);
$("refresh").addEventListener("click", () => {
  late = "";
  pastAt = linesAt = 0;
  load(true);
});

for (const tab of $("tabs").children) tab.addEventListener("click", () => choose({ tab: tab.dataset.tab }));
$("tabs").addEventListener("keydown", (e) => {
  const tabs = [...$("tabs").children], at = tabs.indexOf(document.activeElement);
  const to = { ArrowUp: at - 1, ArrowLeft: at - 1, ArrowDown: at + 1, ArrowRight: at + 1, Home: 0, End: tabs.length - 1 }[e.key];
  if (at < 0 || to === undefined) return;
  e.preventDefault();
  const next = tabs[(to + tabs.length) % tabs.length];
  choose({ tab: next.dataset.tab });
  next.focus();
});
$("fold").addEventListener("click", () => choose({ nav: view.nav === "narrow" ? "wide" : "narrow" }));
$("search").addEventListener("input", () => {
  unopened.clear();
  drawList();
});
$("state").addEventListener("change", (e) => choose({ state: e.target.value }));
$("group").addEventListener("change", (e) => choose({ group: e.target.value }));
$("theme").addEventListener("change", (e) => choose({ theme: e.target.value }));
$("compact").addEventListener("change", (e) => choose({ rows: e.target.checked ? "compact" : "comfortable" }));
$("clear").addEventListener("click", () => {
  $("search").value = "";
  folder = "";
  unopened.clear();
  choose({ app: "all", state: "any" });
  drawFolders();
  $("search").focus();
});
const everyGroup = () => list.arrange(page.rows, { ...view, folder }, $("search").value, sort, page.idle_hours).groups.map(groupId);
$("expand").addEventListener("click", () => {
  everyGroup().forEach((key) => closedGroups().delete(key));
  drawList(true);
});
$("collapse").addEventListener("click", () => {
  everyGroup().forEach((key) => closedGroups().add(key));
  drawList(true);
});
$("resort").addEventListener("click", () => {
  drawList();
  $("list").focus({ preventScroll: true });
});

// Counted from the end of a reading, and longer when readings are slow, so that a slow PC is not kept busy by this page.
const reads = () => !document.hidden && !asking;
function refreshIfDue() {
  const wait = view && view.tab === "history" ? PAST_MS : REFRESH_MS;  // its charts change that seldom
  if (reads() && Date.now() - looked >= Math.max(wait, 10 * took)) load(false);
}
setInterval(refreshIfDue, 2_000);
document.addEventListener("visibilitychange", refreshIfDue);
// A page that reads nothing still says it is there, or the monitor would close.
setInterval(() => { if (!reads() || Date.now() - looked > ALIVE_MS) api.alive().catch((e) => { if (e.closed) gone(); }); }, ALIVE_MS);
setInterval(tick, 5_000);
startHistory();
startSettings();
startRecord();
load(false);
