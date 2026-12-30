// The start page's three columns: what a stop would need, and the few rows of each that matter most.
// page.js draws them together with the list, from the same reading, because they have Stop buttons too.
"use strict";

let rank = "commit";         // or "cpu". Never stored
let laneOrder = null;        // the rows of the columns as they were last drawn
const openLanes = new Set(); // the columns that show every row. Never stored

const LANE = {
  one: ["One yes", "Idle sessions and leftovers."],
  two: ["A second yes", "Work can be lost. The question says what."],
  never: ["Cannot be stopped", "Not as a whole. Each one says why."],
};
const LEFTOVER = "A leftover is a helper or a browser that has run for over 30 minutes although the program that started it has exited. " +
  "Often nothing needs it any more, but a running session may still be using it.";

const amount = (v) => (rank === "commit" ? gb(v) : pct(v));

// What a row of a column says under its name.
function laneText(r, lane) {
  if (lane === "never") return r.problems[0];
  const text = r.kind === "session" ? [(STATUS[r.status] || "Status not known") + (r.idle_ms ? " for " + span(r.idle_ms) : ""), list.folderName(r.folder)].filter(Boolean).join(", ")
    : r.kind === "leftover" ? "Leftover, running for " + span(r.age_ms) : subText(r) || many(r.tree.length, "process", "processes");
  return text + (rank === "cpu" && !byName(r.kind) ? ", mostly " + list.mostly(r.tree) : "");
}

function laneRow(r, lane, most) {
  const key = list.id(r), bar = el("i", { class: "g-" + r.app });
  bar.style.width = (100 * r[rank]) / most + "%";
  return el("li", { "data-hold": key }, sign(r.app, true),
    el("div", { class: "what" },
      el("button", { type: "button", class: "title pick", "data-focus": "go" + key, title: r.label, "aria-label": [r.label, where(r)].filter(Boolean).join(", ") + ", show its details", onclick: () => showRow(r) }, r.label),
      el("div", { class: "sub", title: lane === "never" ? r.problems.join("\n") : r.kind === "leftover" ? subText(r) : where(r) || null }, laneText(r, lane)),
      el("div", { class: "track" }, bar)),
    el("b", { class: "num" }, amount(r[rank])), lane === "never" ? null : stopButton(r, "lane"));
}

function drawLane({ lane, total, few, rest }, most, explains) {
  const [name, text] = LANE[lane], isOpen = openLanes.has(lane), shown = isOpen ? [...few, ...rest] : few;
  const left = rest.reduce((sum, r) => sum + r[rank], 0);
  return el("section", { class: "lane", "aria-label": name },
    el("header", {}, el("h3", {}, name, el("b", { class: "num" }, amount(total))), el("p", { class: "sub" }, text)),
    shown.length ? el("ol", {}, ...shown.map((r) => laneRow(r, lane, most)))
      : rest.length ? null : el("p", { class: "empty" }, rank === "commit" ? "Nothing here." : page.cpu === null ? "Not known." : page.rows.some((r) => list.laneOf(r) === lane && list.cpuUnknown(r)) ? "Nothing here is known to have used the processor." : "Nothing here used the processor."),
    rest.length ? el("button", { class: "btn small", type: "button", "data-hold": "more" + lane, "data-focus": "more" + lane, "aria-expanded": String(isOpen), onclick: () => {
      flip(openLanes, lane);
      drawList(true);
    } }, isOpen ? "Show only the largest" : "Show " + plain(rest.length) + " more, " + amount(left)) : null,
    explains ? el("p", { class: "note leftover" }, sign("leftovers"), LEFTOVER) : null);
}

// Makes the columns and shows nothing yet. While the pointer or the focus is in them, every row keeps its place.
function makeLanes() {
  const box = $("lanes"), focused = document.activeElement;
  const still = laneOrder !== null && (box.matches(":hover") || (box.contains(focused) && focused !== box));
  const rows = rank === "cpu" && page.cpu === null ? [] : page.rows;
  const now = list.lanes(rows, rank, still ? laneOrder : null);
  const most = Math.max(...now.flatMap((l) => [...l.few, ...l.rest].map((r) => r[rank])), 0) || 1;
  const told = now.find((l) => [...l.few, ...l.rest].some((r) => r.kind === "leftover"));
  return { still, order: list.lanesPlaced(now), nodes: now.map((l) => drawLane(l, most, l === told)) };
}

function showLanes({ still, order, nodes }) {
  laneOrder = order;
  $("lanes").replaceChildren(...nodes);
  $("lanesPart").hidden = false;
  $("lanesResort").hidden = !still;
  for (const button of $("rank").children) button.setAttribute("aria-pressed", String(button.dataset.rank === rank));
  $("lanesNote").textContent = laneNote();
}

function laneNote() {
  if (rank === "commit") return "Each column shows its largest rows, until they reach 80% of its committed memory, and at most " + list.FEW + ".";
  if (page.cpu === null) return "Processor use is not known until the next sample.";
  const unknown = page.rows.filter(list.cpuUnknown).length;
  return "Share of the whole processor since the last sample, " + agoText(page.at_ms - page.recorder.last_ms) + ". All programs together: " + whole(page.cpu) +
    ". Each column shows its busiest rows, until they reach 80% of its use, and at most " + list.FEW + ". Rows that used none are left out" +
    (unknown ? ", and so " + (unknown === 1 ? "is 1" : "are " + plain(unknown)) + " whose use is not known." : ".");
}

function sortLanes() {
  laneOrder = null;
  drawList(true);
}

function startOverview() {
  for (const button of $("rank").children) {
    button.addEventListener("click", () => {
      rank = button.dataset.rank;
      sortLanes();
    });
  }
  $("lanesResort").addEventListener("click", () => {
    sortLanes();
    $("lanes").focus({ preventScroll: true });
  });
  $("slowRecord").addEventListener("click", () => {  // it only leads there, and starts nothing
    choose({ tab: "overview" });
    $("recordPart").scrollIntoView({ block: "center" });
    $("recordStart").focus({ preventScroll: true });
  });
}
