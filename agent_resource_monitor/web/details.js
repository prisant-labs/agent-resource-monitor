// The details beside the list: everything about one row, with a Stop button for it and for each of
// its processes. page.js draws them together with the list, from the same reading.
"use strict";

let chosen = null;        // {id, label, app} of the row in the details. Never stored
let allOf = "";           // the row whose processes are all shown, although a search found only some

const isChosen = (r) => chosen !== null && chosen.id === list.id(r);
const asChosen = (r) => ({ id: list.id(r), label: r.label, app: r.app });

// ---------- times ----------

const started = (r) => (r.age_ms === null || r.age_ms === undefined ? "Not known" : clock(page.at_ms - r.age_ms));

function lastActive(r) {
  if (!r.active) return "Not known";
  if (r.active.now) return "Now";
  return r.active.before ? "Over " + span(page.at_ms - r.active.at) + " ago" : clock(r.active.at);
}

const ACTIVE_NOTE = "When its status last changed, or when it last used the processor. It does not mean that it is not needed.";

// ---------- one row ----------

// Rows that gather processes of one name, which are no tree.
const byName = (kind) => ["program", "browser", "scripted-browser"].includes(kind);

// One process. Where it is all there is to the row, the row's own button does the same.
// A row can hold a thousand processes, so the buttons are copies, and one listener serves them all.
const PART = el("td", { class: "r" }, el("button", { class: "btn small stop", type: "button", "data-stop": true }, "Stop…"));

function stopPart(r, p) {
  const all = r.tree.length === 1 || (!byName(r.kind) && !p.depth && r.tree.filter((q) => !q.depth).length === 1);
  if (all || r.kind === "monitor") return cell("", true);
  const out = PART.cloneNode(true), button = out.firstChild;
  button.disabled = closed;
  button.dataset.pid = p.pid;
  button.dataset.focus = "stop" + list.id(r) + "|" + p.pid;
  button.ariaLabel = "Stop " + p.name + ", number " + p.pid + ", of " + r.label;
  return out;
}

$("details").addEventListener("click", (e) => {
  const button = e.target.closest("[data-pid]");
  if (button) askPart(Number(button.dataset.pid));
});

function drawProcesses(r, hits) {
  const key = list.id(r), some = hits.length && allOf !== key ? list.branch(r.tree, hits) : r.tree, marked = new Set(hits);
  const out = [el("h3", {}, many(r.tree.length, "process", "processes") + (some.length < r.tree.length ? ", " + plain(some.length) + " shown" : "")),
    el("div", { class: "scroll" }, el("table", { class: "procs", "aria-label": "Processes of " + r.label },
      el("thead", {}, el("tr", {}, head("Process"), head("Number", true), head("Committed", true), head("CPU", true), el("td", {}))),
      el("tbody", {}, ...some.map((p) => {
        const name = el("td", {}, marked.has(p.pid) ? el("mark", {}, p.name) : p.name, p.what ? el("div", { class: "sub" }, p.what) : null);
        if (p.depth) name.style.paddingLeft = 10 + Math.min(p.depth, 6) * 10 + "px";
        return el("tr", { "data-hold": String(p.pid) }, name, cell(String(p.pid), true), cell(gb(p.commit), true), cell(pct(p.cpu), true), stopPart(r, p));
      }))))];
  if (some.length < r.tree.length) {
    out.push(el("button", { class: "btn small", type: "button", "data-focus": "all" + key, onclick: () => {
      allOf = key;
      drawList(true);
      $("details").focus({ preventScroll: true });
    } }, "Show all " + plain(r.tree.length) + " processes"));
  }
  return out;
}

function drawHelpers(helpers) {
  return [el("h3", {}, "Tools that Codex started"), el("div", { class: "scroll" }, el("table", { class: "procs", "aria-label": "Tools that Codex started" },
    el("thead", {}, el("tr", {}, head("Tool"), head("Copies", true), head("Processes", true), head("Committed", true),
      head("Private RAM", true), head("CPU", true), head("Newest", true), head("Oldest", true))),
    el("tbody", {}, ...[...helpers].sort((a, b) => b.commit - a.commit).map((h) => el("tr", {},
      el("td", {}, h.name), cell(plain(h.copies), true), cell(plain(h.procs), true), cell(gb(h.commit), true), cell(helperRam(h), true),
      cell(pct(h.cpu), true), cell(lastTime(h.newest), true), cell(lastTime(h.oldest), true))))))];
}

// What the details hold now. The row may be filtered out of the list, and is shown all the same.
// A row that is gone leaves its name behind, so that nothing else moves under the pointer.
function drawDetails(hits) {
  const r = page.rows.find(isChosen);
  const close = el("button", { class: "close", type: "button", "data-focus": "close", "aria-label": "Close the details", title: "Close (Esc)", onclick: () => unselect() }, "✕");
  const top = (sub) => el("div", { class: "details-head" }, el("div", {}, el("h2", {}, sign(chosen.app, true), r ? r.label : chosen.label), sub ? el("p", { class: "sub" }, sub) : null), close);
  if (!r) return [top(""), el("p", {}, "This is not running any more.")];
  const status = r.kind === "session" ? "Claude session, " + (STATUS[r.status] || "status not known").toLowerCase() + (r.idle_ms ? " for " + span(r.idle_ms) : "") : subText(r);
  const facts = [["Committed", gb(r.commit)], ["Processor", pct(r.cpu)], ["Working sets", gb(r.ram)],
    ["Would free", r.free === undefined || r.free === null ? "Not known" : (r.free_estimated ? "~" : "") + gb(r.free) + " of RAM"],
    ["Started", started(r)], ["Last active", lastActive(r)]];
  return [top(status),
    r.problems.length ? el("ul", { class: "cautions" }, ...r.problems.map((p) => el("li", {}, p))) : stopButton(r, "part"),
    el("dl", { class: "facts" }, ...facts.map(([name, value]) => el("div", { title: name === "Last active" ? ACTIVE_NOTE : null }, el("dt", {}, name), el("dd", { class: "num" }, value)))),
    where(r) ? el("p", { class: "where" }, where(r)) : null,
    r.kind === "leftover" ? el("p", { class: "note" }, LEFTOVER) : null,
    el("p", { class: "note" }, "Working sets count shared pages in each process."),
    rowCharts(r, list.id(r)), ...(r.helpers ? drawHelpers(r.helpers) : []), ...drawProcesses(r, hits)];
}

// ---------- choosing a row ----------

function select(r) {
  chosen = asChosen(r);
  allOf = "";
  steady(() => drawList(true));
  $("details").scrollTop = 0;
}

// The focus goes back to the row, or to the list when the row is not there.
function unselect() {
  if (!chosen) return;
  const { id } = chosen;
  chosen = null;
  drawList(true);
  if (!again("open" + id)) $("list").focus({ preventScroll: true });
}

$("list").addEventListener("keydown", (e) => {
  const step = { ArrowUp: -1, ArrowDown: 1 }[e.key];
  if (!step || !e.target.dataset.row) return;
  e.preventDefault();
  const rows = [...$("list").querySelectorAll("[data-row]")], next = rows[rows.indexOf(e.target) + step];
  if (!next) return;
  const { row, focus } = next.dataset, r = page.rows.find((o) => list.id(o) === row);
  next.focus();
  if (chosen && r) {  // the details follow
    select(r);
    again(focus);
  }
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || e.repeat || $("ask").open || !chosen || view.tab !== "processes" || e.target.matches("input, select")) return;
  unselect();
});

// ---------- holding still ----------

let slipped = false;      // something else may lie under the pointer now, and the pointer has not moved since
let pointer = null;       // where it was last seen, as [x, y]

// The Stop button that lies under the pointer, by its name.
const stopUnder = () => (pointer && document.elementFromPoint(...pointer)?.closest("[data-stop]")?.dataset.focus) || "";

// Draw. When that brings another Stop button under a resting pointer, a click on it does nothing until the pointer moves.
function guarded(draw) {
  const was = stopUnder();
  try {
    draw();
  } finally {
    const now = stopUnder();
    if (now && now !== was) slipped = true;
  }
}

// Draw, and bring what is under the pointer back to it. Something above may have grown or gone, and the
// next click must not land on the button of another process. Where that cannot be done, a click on
// a Stop button does nothing until the pointer moves.
function steady(draw) {
  const box = ["details", "lanes"].map($).find((part) => part.matches(":hover")) || $("list");
  const pointed = [...box.querySelectorAll("[data-hold]:hover")].pop(), was = pointed && pointed.getBoundingClientRect();
  guarded(() => {
    try {
      draw();
    } finally {  // also after an error, which can leave a part of the page changed
      if (pointed && !hold(box, pointed.dataset.hold, was)) slipped = true;
    }
  });
}

function hold(box, name, was) {
  const now = [...box.querySelectorAll("[data-hold]")].find((n) => n.dataset.hold === name);
  if (!now) return false;
  const off = () => now.getBoundingClientRect().top - was.top;
  if (box !== $("details")) scrollBy(0, off());
  else {
    // At either end the details cannot scroll any further without more space. The next drawing takes it away again.
    const inner = box.firstElementChild;
    if (off() > 0) inner.style.paddingBottom = off() + "px";
    box.scrollTop += off();
    if (off() < 0) inner.style.marginTop = -off() + "px";
  }
  return Math.abs(off()) < 2 && Math.abs(now.getBoundingClientRect().left - was.left) < 2;  // it can also be in another column now
}

for (const type of ["pointermove", "pointerdown"]) {
  document.addEventListener(type, (e) => {
    pointer = [e.clientX, e.clientY];
    if (type === "pointermove" || e.pointerType !== "mouse") slipped = false;
  }, true);
}
// A key gives no detail. The second click of a double click may meet a button that the first one brought there.
document.addEventListener("click", (e) => {
  if (e.detail && (slipped || e.detail > 1) && e.target.closest("[data-stop]")) {
    e.preventDefault();
    e.stopImmediatePropagation();
  }
}, true);
