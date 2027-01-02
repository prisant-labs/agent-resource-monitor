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
    ["Would free", freeText(r)],
    ["Started", started(r)], ["Last active", lastActive(r)]];
  return [top(status),
    r.problems.length ? el("ul", { class: "cautions" }, ...r.problems.map((p) => el("li", {}, p))) : stopButton(r, "part"),
    el("dl", { class: "facts" }, ...facts.map(([name, value]) => el("div", { title: name === "Last active" ? ACTIVE_NOTE : null }, el("dt", {}, name), el("dd", { class: "num" }, value)))),
    drawFolder(r),
    r.kind === "leftover" ? el("p", { class: "note" }, LEFTOVER) : null,
    el("p", { class: "note" }, "Committed is the memory that was promised to these processes. Would free is about how much RAM a stop gives back. Working sets count shared pages in each process."),
    rowCharts(r, list.id(r)), ...(r.helpers ? drawHelpers(r.helpers) : []), ...drawPrograms(r), ...drawProcesses(r, hits)];
}

// ---------- choosing a row ----------

function select(r) {
  chosen = asChosen(r);
  allOf = "";
  toldOf = null;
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
  if (e.key !== "Escape" || e.repeat || asking || !chosen || view.tab !== "processes" || e.target.matches("input:not([type=checkbox]), select")) return;
  unselect();
});

// ---------- holding still ----------

let pointer = null;       // where the mouse was last seen in the page, as [x, y]
let aimed = "";           // the Stop button or checkbox that it last moved onto, by stopName, or ""
let hinting = 0;          // the timer of the hint about a click that did not count

// Every question has the same button, so its name holds the number of the question, which is `wanted`.
function stopName(node) {
  const button = node?.closest?.("[data-stop], [data-tick], [data-confirm]");
  return !button ? "" : "confirm" in button.dataset ? "confirm" + wanted : button.dataset.focus || "";
}
// Not :hover, which the browser brings up to date only some time after a drawing.
const underPointer = () => pointer && document.elementFromPoint(...pointer);

// Draw, and bring what is under the pointer back to it, because something above may have grown or gone.
function steady(draw) {
  const pointed = underPointer()?.closest("#list [data-hold], #lanes [data-hold], #details [data-hold]"), was = pointed && pointed.getBoundingClientRect().top;
  const box = pointed && pointed.closest("#list, #lanes, #details");
  try {
    draw();
  } finally {  // also after an error, which can leave a part of the page changed
    if (pointed) hold(box, pointed.dataset.hold, was);
  }
}

function hold(box, name, was) {
  const now = [...box.querySelectorAll("[data-hold]")].find((n) => n.dataset.hold === name);
  if (!now) return;
  const off = () => now.getBoundingClientRect().top - was;
  if (box !== $("details")) scrollBy(0, off());
  else {
    // At either end the details cannot scroll any further without more space. The next drawing takes it away again.
    const inner = box.firstElementChild;
    if (off() > 0) inner.style.paddingBottom = off() + "px";
    box.scrollTop += off();
    if (off() < 0) inner.style.marginTop = -off() + "px";
  }
}

// That is a comfort and no protection. The protection is here: a click of the mouse on a Stop button counts only
// when the mouse moved onto that button. Whatever brought another one under a resting pointer, such as a drawing,
// a question that closed, a scroll or a change of the page, a click on it does nothing until the mouse moves.
// The same holds for the checkboxes, because a tick says which row a later stop will end, and for the button that
// confirms a question, which can open right under a resting mouse.
document.addEventListener("pointermove", (e) => {
  if (e.pointerType === "touch") return;  // a finger does not rest anywhere
  if (pointer && pointer[0] === e.clientX && pointer[1] === e.clientY) return;  // a browser may say so when only the page moved
  pointer = [e.clientX, e.clientY];
  aimed = stopName(e.target);
}, true);
document.addEventListener("pointerdown", (e) => { if (e.pointerType !== "mouse") aimed = stopName(e.target); }, true);
document.documentElement.addEventListener("pointerleave", (e) => {
  if (e.pointerType !== "mouse") return;  // a finger leaves before its click arrives
  pointer = null;
  aimed = "";
});
// It lies over the page, so that it moves nothing. An open question covers everything outside of it.
function hint(text) {
  const place = document.querySelector("dialog[open]") || document.body;
  if ($("hint").parentNode !== place) place.append($("hint"));
  $("hint").textContent = text;
  clearTimeout(hinting);
  hinting = setTimeout(() => { $("hint").textContent = ""; }, 4000);
}
// A key gives no detail. The second click of a double click may meet a button that the first one brought there.
// Without its mousedown, a click that does not count does not take the focus there either.
for (const type of ["mousedown", "click"]) {
  document.addEventListener(type, (e) => {
    const name = stopName(e.target);
    if (!name || !e.detail || (e.detail === 1 && name === aimed)) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    if (type === "click" && e.detail === 1) hint(e.target.closest("[data-tick]") ? "Nothing was ticked. Move the mouse onto the box first."
      : (e.target.closest("[data-confirm]") ? "Nothing was stopped." : "Nothing was asked.") + " Move the mouse onto the button first.");
  }, true);
}
