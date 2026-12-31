// Folders and program files: the buttons that open File Explorer, and what the programs of a row are. A request
// names the row or the process that the page shows, and never a path. Nothing here can stop anything.
"use strict";

const OPENED = "File Explorer shows it. Its window can be behind this one.";
const AGAIN_MS = 1000;  // the same thing does not open again within this time, so that a double click opens one window
const HELD_MS = 300;    // and not while a key is held down, which clicks again and again

let opening = { name: "", until: 0 };  // what was opened last, and until when it does not open again
let toldOf = null;                     // {id, spot, text, fresh}: why something in the details was not opened

// Ask for a window. Gives null when it opens, a text when it does not, and undefined for the second half of a double click.
async function openPlace(name, what) {
  const now = performance.now();
  if (opening.name === name && now < opening.until) {
    opening.until = Math.max(opening.until, now + HELD_MS);
    return undefined;
  }
  const mine = opening = { name, until: Infinity };
  try {
    await api.open(what);
    return null;
  } catch (e) {
    return e.closed ? "The monitor does not answer, so nothing was opened." : "Not opened. " + e.message;
  } finally {
    mine.until = performance.now() + AGAIN_MS;
  }
}

// `spot` says which button of the details it was, so that a refusal can stand beside it.
async function openFor(id, spot, what) {
  const text = await openPlace(id + "|" + spot, what);
  if (text === undefined || !chosen || chosen.id !== id) return;
  if (text === null) hint(OPENED);
  if (toldOf || text) {
    toldOf = text && { id, spot, text, fresh: true };
    steady(() => drawList(true));
  }
}

function toldHere(id, spot) {
  if (!toldOf || toldOf.id !== id || toldOf.spot !== spot) return null;
  const role = toldOf.fresh ? "alert" : null;  // a screen reader reads it once, and not again with each drawing
  toldOf.fresh = false;
  return el("p", { class: "told", role }, toldOf.text);
}

// Where a row of the list works, with a button that opens the folder. The button uses the page that the list
// shows, as the Stop buttons do.
function drawFolder(r) {
  const id = list.id(r), at = where(r);
  if (!at) return null;
  return el("div", { class: "place" }, el("p", { class: "where" }, at),
    r.folder ? el("button", { class: "btn small", type: "button", "data-focus": "folder" + id, "aria-label": "Open folder of " + r.label + " in File Explorer",
      onclick: () => openFor(id, "folder", { what: "folder", page: listed, kind: r.kind, key: r.key }) }, "Open folder") : null,
    toldHere(id, "folder"));
}

// ---------- what the programs of a row are ----------

let about = null;        // {id, page, programs} of the row in the details, or {id, page, error}
let aboutAsked = "";     // the row and the page that were asked about last
let aboutWaits = false;  // an answer came while a question was open

// Ask about the row in the details, and only while a person looks at it. Each new reading asks again, because the
// server knows a page only for a while. What it said before stays there until the answer.
async function askAbout() {
  const r = chosen && view.tab === "processes" && page.rows.find(isChosen);
  if (!r) return;
  const id = list.id(r), at = listed, mine = at + "|" + id;
  if (mine === aboutAsked) return;
  aboutAsked = mine;
  let got;
  try {
    got = { programs: (await api.describe(at, r)).programs };
  } catch (e) {
    got = { error: e.closed ? "The monitor does not answer." : e.message };
  }
  if (aboutAsked !== mine) return;  // another row, or a newer page
  const same = about && about.id === id && JSON.stringify([about.programs, about.error]) === JSON.stringify([got.programs, got.error]);
  if (same) about.page = at;  // the buttons that are drawn use it too
  else {
    about = { id, page: at, ...got };
    showAbout();
  }
}

// Never under an open question: closing it gives the focus back to the button that opened it.
function showAbout() {
  aboutWaits = asking !== null;
  if (aboutWaits) return;
  try {
    steady(() => drawList(true));
  } catch (e) {
    notice("This page could not be updated: " + e.message);
  }
}

function drawProgram(p, i, id) {
  const spot = "file" + i + p.name, from = about;
  return el("li", {},
    el("div", { class: "title" }, p.name, p.pids.length > 1 ? el("span", { class: "sub" }, " " + plain(p.pids.length) + " processes") : null),
    el("div", { class: "says" }, p.text || (p.usual ? "Usually " + p.usual + "." : "What it is, is not known. Its file does not say it, or could not be read.")),
    el("div", { class: "sub path" }, p.path || "Where its file is, is not known. Windows does not give that to this tool."),
    p.why ? el("div", { class: "sub" }, "This tool does not open or read the file. " + p.why) : null,
    p.path && !p.why ? el("button", { class: "btn small", type: "button", "data-focus": spot + id, "aria-label": "Show file of " + p.name + " in File Explorer",
      onclick: () => openFor(id, spot, { what: "program", page: from.page, pid: p.pids[0] }) }, "Show file") : null,
    toldHere(id, spot));
}

function drawPrograms(r) {
  const id = list.id(r), known = about && about.id === id;
  return [el("h3", {}, "What its programs are"),
    !known ? el("p", { class: "note" }, "Reading what they are…")
      : about.error ? el("p", { class: "note" }, "This could not be read. " + about.error)
      : el("ul", { class: "programs", "aria-label": "Programs of " + r.label }, ...about.programs.map((p, i) => drawProgram(p, i, id))),
    known && about.programs?.some((p) => p.text) ? el("p", { class: "note" }, "This is what each file says about itself. Any program can say anything.") : null];
}
