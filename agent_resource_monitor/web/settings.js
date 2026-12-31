// The settings page. It is filled when it opens. After a save only the part that was saved is
// drawn again, so that nothing a person typed elsewhere gets lost. page.js starts it.
"use strict";

const EAGER = ["pressure_commit_pct", "slow_cpu_pct", "slow_ram_pct"];
const FOR_THE_PAGE = ["idle_hours", "codex_jobs"];  // the recorder does not use these
const DELETES = {
  retention_days: "A lower value deletes older samples for good, so this is changed on the command line: ",
  title_days: "Any value but 0 deletes titles, folders and script names for good, so this is changed on the command line: ",
};

function settingsSay(text, bad) {
  $("settingsSaid").textContent = text;
  $("settingsSaid").className = bad ? "bad" : "good";
}

// Run a change, show what came of it, and draw the list again, because a Stop button may have to go.
async function settingsChange(work, redrawn, done) {
  try {
    redrawn(await work());
    settingsSay(done, false);
    load(true);
    return true;
  } catch (e) {
    settingsSay(e.closed ? "The monitor does not answer, so nothing was saved." : e.message, true);
    return false;
  }
}

function numberRow(s) {
  const id = "set-" + s.key;
  const range = "From " + plain(s.low) + " to " + plain(s.high) + ". " + (s.value === s.default ? "This is the default." : "The default is " + plain(s.default) + ".");
  const about = el("div", { class: "sub", id: id + "-text" }, s.text + " " + range);
  const name = el("label", { for: id }, s.name);
  if (s.command_only) {
    return el("div", { class: "setting" }, el("div", {}, el("div", { class: "title" }, s.name), about,
      el("div", { class: "sub" }, DELETES[s.key], el("code", {}, "python -m agent_resource_monitor settings " + s.key + " " + s.value))),
    el("div", { class: "num" }, plain(s.value) + " " + s.unit));
  }
  const input = el("input", { type: "number", id, min: s.low, max: s.high, step: 1, value: s.value, "aria-describedby": id + "-text" });
  const eager = el("div", { class: "sub caution", hidden: true }, "At a value this low the PC nearly always counts as busy, and the recorder reads it every minute.");
  const save = el("button", { class: "btn small", type: "submit", disabled: true, "aria-label": "Save: " + s.name }, "Save");
  const redrawn = (now) => $(id).closest(".setting").replaceWith(numberRow(now.numbers.find((n) => n.key === s.key)));
  const uses = FOR_THE_PAGE.includes(s.key) ? " This page uses it now." : " The recorder uses it from its next run.";
  const reset = s.value === s.default ? null : el("button", { class: "btn small", type: "button", "aria-label": "Reset to " + plain(s.default) + ": " + s.name, onclick: async () => {
    if (await settingsChange(() => api.setting(s.key, s.default), redrawn, s.name + ": back to its default." + uses)) $(id).focus();
  } }, "Reset to " + plain(s.default));
  const look = () => {
    eager.hidden = !EAGER.includes(s.key) || input.value === "" || Number(input.value) >= 50;
    save.disabled = input.value === String(s.value);
  };
  input.addEventListener("input", look);
  look();
  return el("form", { class: "setting", novalidate: true, onsubmit: async (e) => {
    e.preventDefault();
    if (save.disabled) return;
    // An empty or broken field is sent as it is, so that one place decides what is allowed.
    const value = input.value === "" ? null : Number(input.value);
    if (await settingsChange(() => api.setting(s.key, value), redrawn, s.name + ": saved." + uses)) $(id).focus();
    else input.focus();
  } }, el("div", {}, el("div", { class: "title" }, name), about, eager), el("div", { class: "entry" }, input, el("span", { class: "sub" }, s.unit), save, reset));
}

// Where the tool keeps its files. Each path can be copied.
function drawFiles(files) {
  $("files").replaceChildren(...["folder", "database", "log"].map((name) => {
    const path = el("div", { class: "path" }, files[name]);
    return el("li", {}, el("div", {}, el("div", { class: "sub" }, name[0].toUpperCase() + name.slice(1)), path),
      el("button", { class: "btn small", type: "button", "aria-label": "Copy the path of the " + name, onclick: () => copyPath(name, path) }, "Copy path"));
  }));
}

async function copyPath(name, path) {
  try {
    await navigator.clipboard.writeText(path.textContent);
    settingsSay("The path of the " + name + " is copied.", false);
  } catch {  // a browser may not let a page copy
    getSelection().selectAllChildren(path);
    settingsSay("The browser did not let this page copy. The path of the " + name + " is selected now. Press Ctrl+C to copy it.", true);
  }
}

function drawSettings(now) {
  $("numbers").replaceChildren(...now.numbers.map(numberRow));
  drawWords(now);
  drawProtected();
  drawFiles(now.files);
}

function drawWords(now) {
  $("wordsText").textContent = now.never_stop_text + " A word stays readable under Activity after it is removed.";
  $("words").replaceChildren(...(now.never_stop.length ? now.never_stop.map((word) => {
    const row = el("li", {});
    const ask = () => {
      const asked = performance.now();
      const no = el("button", { class: "btn small", type: "button", onclick: usual }, "Keep it");
      const yes = el("button", { class: "btn small danger", type: "button", onclick: async () => {
        if (performance.now() - asked < 700) return;  // the second half of a double click on "Remove…"
        if (await settingsChange(() => api.neverStop(false, word, true), wordsChanged, "Removed. Sessions with this word can be stopped again.")) $("word").focus();
      } }, "Remove the protection");
      row.replaceChildren(el("span", {}, "Remove “" + word + "”?"), yes, no);
      no.focus();
    };
    const usual = (e) => {
      const button = el("button", { class: "btn small", type: "button", "aria-label": "Remove " + word, onclick: ask }, "Remove…");
      row.replaceChildren(el("span", { class: "title" }, word), button);
      if (e) button.focus();
    };
    usual();
    return row;
  }) : [el("li", { class: "sub" }, "The list is empty.")]));
}

function wordsChanged(now) {
  drawWords(now);
  $("wordsNow").textContent = "Counting what it protects…";  // the reading that follows knows
}

// How many rows the list protects now, which shows at once when a word fits nothing or everything.
function drawProtected() {
  if (!page) return;
  const held = page.rows.filter((r) => r.problems.some((p) => p.includes("never-stop list")));
  $("wordsNow").textContent = "Right now it protects " + held.length + " of the " + many(page.rows.length, "row") + " in the list.";
}

async function openSettings() {
  settingsSay("", false);
  try {
    drawSettings(await api.settings());
  } catch (e) {
    settingsSay(e.closed ? "The monitor does not answer." : e.message, true);
  }
}

function startSettings() {
  $("openData").addEventListener("click", async () => {
    const text = await openPlace("data", { what: "data" });
    if (text !== undefined) settingsSay(text || OPENED, text !== null);
  });
  $("addWord").addEventListener("submit", async (e) => {
    e.preventDefault();
    const word = $("word").value;
    if (await settingsChange(() => api.neverStop(true, word), wordsChanged, "Added.")) $("word").value = "";
    $("word").focus();
  });
}
