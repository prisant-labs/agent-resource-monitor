// Several rows with one confirmation: the ticks, the bar that adds them up, the question, its progress and its result.
// Each row is a stop of its own, and the server makes every check for each of them. Nothing here is stored.
"use strict";

let ticks = new Map();       // {id of a row: what list.tickOf gave when it was ticked}
let lostTicks = [];          // [{name, why}] of the ticks that a reading took away, until a person has seen it
let listedRows = [];         // the rows that the list shows, set together with `listed`. `page` can be newer after an error
let listedShown = new Set(); // the IDs of those that stand in the list, and are neither filtered out nor in a closed group
let listedPlain = [];        // those that the box in the head ticks
let series = null;           // the AbortController of the series that runs. Aborting it calls off the rest

const CALL_OFF_MS = 1000;    // after this long without an answer, the request of the series is ended instead
const TWICE_MS = 700;        // a second click within this time belongs to the first one

// ---------- ticks ----------

// The boxes get their state from drawTicks, and not here.
function tickCell(r) {
  const key = list.id(r);
  return el("td", { class: "tick" }, list.canTick(r)
    ? el("input", { type: "checkbox", "data-tick": key, "data-focus": "tick" + key, "aria-label": ["Tick " + r.label, placeOf(r, page.rows)].filter(Boolean).join(", ") }) : null);
}

const tickHead = () => el("th", { scope: "col", class: "tick" }, el("input", { type: "checkbox", "data-tick": "all", "data-focus": "tickall",
  "aria-label": "Tick every row shown that has no warning", title: "Every row shown that can be stopped with others and has no warning" }));

// Where a row works, and what tells it apart from another one that reads the same.
const placeOf = (r, rows) => [r.folder && visible(r.folder), list.told(r, rows)].filter(Boolean).join(" · ");

// What the list shows from now on. drawList calls it in the moment in which the list changes.
function tickRows(rows, groups, isClosed, { kept, lost }) {
  listedRows = rows;
  listedShown = new Set(groups.filter((g) => !isClosed(g)).flatMap((g) => g.items.map((item) => list.id(item.row))));
  listedPlain = list.plainRows(groups, isClosed);
  ticks = kept;
  lostTicks.push(...lost);
  drawTicks();
}

function drawTicks() {
  for (const box of $("list").querySelectorAll("[data-tick]")) box.checked = ticks.has(box.dataset.tick);
  const above = $("list").querySelector('[data-tick="all"]'), on = listedPlain.filter((r) => ticks.has(list.id(r))).length;
  if (above) Object.assign(above, { checked: on > 0 && on === listedPlain.length, indeterminate: on > 0 && on < listedPlain.length, disabled: !listedPlain.length });
  const sums = list.tickSums(ticks, listedRows, listedShown);
  document.documentElement.classList.toggle("ticking", sums.count > 0 || lostTicks.length > 0);
  $("tickLine").hidden = !sums.count;
  $("tickCount").textContent = plain(sums.count) + " ticked";
  $("tickFree").textContent = freeText(sums);
  $("tickCommit").textContent = gb(sums.commit);
  $("tickHidden").hidden = !sums.hidden;
  $("tickHiddenText").textContent = plain(sums.hidden) + " of them " + (sums.hidden === 1 ? "is" : "are") + " not in the list now.";
  $("tickStop").textContent = "Stop " + plain(sums.count) + "…";
  $("tickStop").disabled = closed || !sums.count;
  const text = lostTicks.map((t) => t.name + " is not ticked any more. " + t.why);
  if ([...$("tickLostText").children].map((p) => p.textContent).join("\n") !== text.join("\n")) {  // a screen reader reads every change
    $("tickLostText").replaceChildren(...text.map((t) => el("p", {}, t)));
  }
  $("tickLostClose").hidden = !text.length;
}

function untick(r) {
  if (ticks.delete(list.id(r))) drawTicks();
}

function tickBox(box) {
  const some = box.dataset.tick === "all" ? listedPlain : listedRows.filter((r) => list.id(r) === box.dataset.tick);
  for (const r of some) {
    if (box.checked) ticks.set(list.id(r), list.tickOf(r));
    else ticks.delete(list.id(r));
  }
  lostTicks = [];
  drawTicks();
}

function showTicked() {
  const all = { ...view, app: "all", state: "any", folder: "" };
  for (const g of list.arrange(page.rows, all, "", sort, page.idle_hours).groups) {
    if (g.items.some((item) => ticks.has(list.id(item.row)))) shut.delete(groupId(g));
  }
  clearFilters();
  const first = [...$("list").querySelectorAll("[data-tick]")].find((box) => ticks.has(box.dataset.tick));
  if (first) first.focus();
}

// ---------- the question ----------

const WORD = { stopped: "Stopped", "partly stopped": "Partly stopped", refused: "Refused" };
const named = (rows) => rows.map(({ kind, key }) => ({ kind, key }));
const say = (...lines) => $("severalSaid").replaceChildren(...lines);

// What stays, once for all rows with the same text. Each text names its rows, but for the sessions that the Claude app
// starts again after a message: of those, the number is enough.
function afterParts(rows, text) {
  const by = new Map();
  for (const r of rows) by.set(text(r), [...(by.get(text(r)) || []), r]);
  return [...by].map(([said, some]) => {
    const usual = some.every((r) => r.kind === "session" && r.started_by === "claude-desktop" && !r.others.length);
    const who = usual ? many(some.length, "session") + " of the Claude app" : some.map((r) => [r.label, list.told(r, listedRows)].filter(Boolean).join(", ")).join("; ");
    return el("p", {}, el("b", {}, who + ": "), said);
  });
}

function rowPart(r, i) {
  const at = placeOf(r, listedRows);
  return el("div", { class: "one", "data-one": String(i) },
    el("details", {},
      el("summary", {}, el("span", { class: "title" }, r.label), at ? el("span", { class: "sub" }, at) : null,
        el("div", { class: "figures-line sub" }, el("span", {}, "Would free " + freeText(r)),
          el("span", {}, r.kind === "session" && r.idle_ms !== null ? "Idle for " + span(r.idle_ms) : "Running for " + span(r.age_ms)), el("span", { class: "state" }))),
      el("div", { class: "tree" }, ...treeLines(r)),
      r.others.length ? el("p", { class: "sub" }, "Goes on: " + r.others.join(", ") + ".") : null),
    r.cautions.length ? el("ul", { class: "cautions" }, ...r.cautions.map((c) => el("li", {}, c))) : null,
    el("div", { class: "lines" }));
}

const onePart = (i) => $("severalRows").children[i];

function drawSums(first, sums) {
  $("severalFacts").replaceChildren(...first, ...fact("Would free", freeText(sums)), ...fact("Committed", gb(sums.commit)));
}

// The buttons. Stop keeps its place when it goes, or a double click on it would hit the one beside it.
function buttons(cancel, stop, go = $("severalGo").textContent) {
  $("severalCancel").textContent = cancel || $("severalCancel").textContent;
  $("severalCancel").disabled = !cancel;
  $("severalGo").textContent = go;
  $("severalGo").disabled = stop !== true;
  $("severalGo").classList.toggle("away", stop === null);
}

async function askSeveral() {
  if (asking || !ticks.size) return;
  const rows = list.askOrder(listedRows.filter((r) => ticks.has(list.id(r))));
  wanted++;  // an answer about one process that is still under way opens nothing any more
  const mine = asking = { several: true, rows, state: "asking", at: Infinity, said: rows.map(() => null), end: null };
  aboutAsked = "";  // a browser has few connections to one server. Without this line the details would say that it took too long
  if (aboutUntil) aboutUntil.abort();
  const go = "Stop " + plain(rows.length), leftovers = rows.filter((r) => r.kind === "leftover").length;
  $("severalTitle").textContent = "Stop " + (rows.length === 1 ? "this one" : "these " + plain(rows.length)) + "?";
  drawSums(fact("Rows", plain(rows.length)), list.tickSums(ticks, rows, listedShown));
  $("severalLead").hidden = !leftovers;
  $("severalLead").textContent = leftovers ? "Stopping " + (leftovers === 1 ? "a leftover" : many(leftovers, "leftover")) + " cannot be undone." : "";
  $("severalRows").replaceChildren(...rows.map(rowPart));
  $("severalAfter").replaceChildren(...afterParts(rows, askText));
  say();
  buttons("Cancel", false, "Preparing…");
  $("several").showModal();
  $("severalBody").scrollTop = 0;
  $("severalCancel").focus();
  let question;
  try {
    ({ question } = await api.askSeveral(listed, named(rows)));
  } catch (e) {
    if (asking !== mine) return;
    mine.answered = true;  // there is nothing to say no to
    say(el("p", { class: "bad" }, e.closed ? "The monitor does not answer, so nothing was asked." : e.message));
    buttons("Close", null);
    return;
  }
  if (asking !== mine) {  // the question was closed, and another one may be open
    api.cancelSeveral(question).catch(() => {});
    return;
  }
  Object.assign(mine, { question, state: "asked", at: performance.now() });
  buttons("Cancel", true, go);
}

// ---------- the series ----------

async function goSeveral() {
  const mine = asking;
  if (!mine || mine.state !== "asked" || performance.now() - mine.at < TWICE_MS) return;
  Object.assign(mine, { state: "confirmed", answered: true });
  const ending = series = new AbortController();
  buttons("Stop no more", false);
  $("severalCancel").focus();
  say(el("p", {}, "Checking again, then stopping…"));
  let error = null;
  try {
    await api.stopSeveral(mine.question, named(mine.rows), (line) => heard(mine, line), ending);
  } catch (e) {
    error = e;
  }
  if (series === ending) series = null;
  if (mine.state === "confirmed" && error?.refused && asking === mine) {  // nothing has begun, so the question is still there
    Object.assign(mine, { state: "asked", answered: false, at: performance.now() });
    say(el("p", { class: "bad" }, error.message));
    buttons(mine.off ? "Close" : "Cancel", mine.off ? null : true);  // the server keeps that it was called off
    $("severalCancel").focus();
    return;
  }
  mine.state = "over";
  mine.at = performance.now();
  if (asking === mine) return drawResult(mine, error);
  const { title, lines } = resultOf(mine, error);  // the question was closed meanwhile
  late = [title, ...lines].join(" ");
  notice(page ? recorderNotice() : "");
  load(false);
}

// One line of the series. It belongs to one question, and another one may be open by now.
function heard(mine, line) {
  const first = mine.state === "confirmed";
  if (first) mine.state = "running";
  if ("end" in line) mine.end = line;
  else mine.said[line.row] = line;
  if (asking !== mine) return;
  if (first) {  // and not before, because a confirmation can still be refused
    ticks.clear();
    drawTicks();
    $("severalTitle").textContent = "Stopping " + many(mine.rows.length, "row");
    $("severalLead").hidden = true;
    if (mine.off) finishing();
    else buttons("Stop no more", null);
    $("severalCancel").focus();
  }
  if ("end" in line) return;
  onePart(line.row).querySelector(".state").textContent = line.begins ? "Stopping…" : WORD[line.outcome];
  if (line.begins) {
    const all = mine.rows.length, done = line.row;
    say(el("p", {}, "Stopping " + plain(done + 1) + " of " + plain(all) + ": " + plain(done) + " done, " + plain(all - done - 1) + " to go."),
      el("p", { class: "more" }, mine.rows[done].label));
  }
}

// Let no further row begin. When the browser has no connection left for it, ending the series' own request does the same.
function callOff(mine, ending) {
  api.callOff(mine.question, AbortSignal.timeout(CALL_OFF_MS)).catch(() => ending.abort());
}

function finishing() {
  buttons("", null);
  $("severalCancel").textContent = "Finishing the one under way…";
}

// What came of it, in words: for the whole, and for each row.
function resultOf(mine, error) {
  const { rows, said, end } = mine, stopped = rows.filter((r, i) => said[i]?.outcome === "stopped");
  const unknown = "Not known. The next reading shows whether it still runs.";
  const each = rows.map((r, i) => {
    if (said[i]?.outcome) return { word: WORD[said[i].outcome], lines: resultText(r, said[i], false) };
    if (end && end.left.includes(i)) return { word: end.end === "called-off" ? "Called off" : "Not begun", lines: [end.text] };
    return { word: "Not known", lines: [unknown] };
  });
  const lines = [];
  if (!end) {
    const lost = rows.filter((r, i) => !said[i]?.outcome).map((r) => r.label);
    lines.push(error?.closed ? "The monitor closed before it answered." : "The answer was cut off, so the rest was called off.",
      ...(lost.length ? ["What came of these is not known: " + lost.join("; ") + ". The next reading shows which of them still run."] : []));
  } else {
    if (end.end) lines.push(end.text);
    if (!end.logged) lines.push("The rows that were not begun are missing in the activity log, because it could not be written.");
  }
  // "stopped" says that what was told to end has ended. Something else of the row can have gone on, or the log is not complete. Its own line says so, and is easily missed in a long list.
  const unclean = stopped.filter((r) => { const got = said[rows.indexOf(r)]; return got.problems.length || got.still_there !== 0; });
  if (unclean.length) lines.push("Not everything went as planned with " + (unclean.length === 1 ? "this one" : "these") + ": " + unclean.map((r) => r.label).join("; ") + ".");
  // One that ended by itself was not freed by this, although it carries a figure. Only the question knows what is estimated.
  const ended = rows.map((r, i) => ({ r, got: said[i] })).filter(({ got }) => got?.outcome === "stopped" && got.ended);
  const sums = { free: ended.reduce((sum, { got }) => sum + got.free_mb, 0), free_estimated: ended.some(({ r }) => r.free_estimated), commit: ended.reduce((sum, { got }) => sum + got.commit_mb, 0) };
  return { title: "Stopped " + plain(stopped.length) + " of " + plain(rows.length) + ".", stopped, each, lines, sums, good: stopped.length === rows.length && !lines.length,
    calm: each.every(({ word }) => ["Stopped", "Called off"].includes(word)) };  // a person wanted it to end there
}

function drawResult(mine, error) {
  const { title, stopped, each, lines, sums, good, calm } = resultOf(mine, error);
  $("severalTitle").textContent = "What was stopped";
  $("severalLead").hidden = true;
  drawSums(fact("Stopped", plain(stopped.length) + " of " + plain(mine.rows.length)), sums);
  say(el("p", { class: good ? "good" : calm ? null : "bad" }, title), ...lines.map((text) => el("p", { class: "more" }, text)));
  each.forEach(({ word, lines: of }, i) => {
    const part = onePart(i);
    part.querySelector(".state").textContent = word;
    part.querySelector(".lines").replaceChildren(...of.map((text) => el("p", {}, text)));
    const warned = part.querySelector(".cautions");
    if (warned) warned.hidden = true;  // it was about the question
  });
  $("severalAfter").replaceChildren(...afterParts(stopped, afterText));
  buttons("Close", null);
  $("severalCancel").focus();
  if (error?.closed) gone();
}

// The one button that is there at every moment: Cancel, then Stop no more, then Close.
function cancelSeveral() {
  const mine = asking;
  if (["confirmed", "running"].includes(mine?.state)) {
    mine.off = true;
    if (mine.state === "running") finishing();
    else {
      buttons("", false);
      $("severalCancel").textContent = "Calling it off…";
    }
    callOff(mine, series);
  } else if (mine?.state !== "over" || performance.now() - mine.at >= TWICE_MS) $("several").close();
}

function closedSeveral() {
  const was = asking;
  asking = null;
  if (!was) return;
  if (["confirmed", "running"].includes(was.state)) callOff(was, series);  // closed in a way that nobody foresaw
  else if (!was.answered && was.question) api.cancelSeveral(was.question).catch(() => {});
  questionOver(was);
}

// While something is being stopped, no key closes the question. See the same lines for one target in page.js.
// A key that was meant for the series must not close its result unread either.
const mustStay = () => asking?.several && (["confirmed", "running"].includes(asking.state) || (asking.state === "over" && performance.now() - asking.at < TWICE_MS));

function startSeveral() {
  $("list").addEventListener("change", (e) => { if (e.target.dataset.tick) tickBox(e.target); });
  $("tickClear").addEventListener("click", () => {
    ticks.clear();
    lostTicks = [];
    drawTicks();
    $("list").focus({ preventScroll: true });
  });
  $("tickLostClose").addEventListener("click", () => {
    lostTicks = [];
    drawTicks();
    $("list").focus({ preventScroll: true });
  });
  $("tickShow").addEventListener("click", showTicked);
  $("tickStop").addEventListener("click", askSeveral);
  $("severalGo").addEventListener("click", goSeveral);
  $("severalCancel").addEventListener("click", cancelSeveral);
  $("several").addEventListener("cancel", (e) => { if (mustStay()) e.preventDefault(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && mustStay()) e.preventDefault(); }, true);
  $("several").addEventListener("close", closedSeveral);
  addEventListener("pagehide", () => { if (series) series.abort(); });  // the server notices, and calls off the rest
}
