// Folders and program files: the buttons that open File Explorer. A request names the row or the process
// that the page shows, and never a path. Nothing here can stop anything.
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
