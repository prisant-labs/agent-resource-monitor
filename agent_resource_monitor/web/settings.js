// The settings panel. It is filled when it opens and after a save, and never by a refresh, so that
// nothing a person is typing gets lost. page.js starts it.
"use strict";

const EAGER = ["pressure_commit_pct", "slow_cpu_pct", "slow_ram_pct"];

function settingsSay(text, bad) {
  $("settingsSaid").textContent = text;
  $("settingsSaid").className = bad ? "bad" : "good";
}

// Run a change, show what came of it, and draw the list again, because a Stop button may have to go.
async function settingsChange(work, done) {
  try {
    const now = await work();
    drawSettings(now);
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
      el("div", { class: "sub" }, "A lower value deletes history for good, so this is changed on the command line: ", el("code", {}, "python -m agent_resource_monitor settings " + s.key + " " + s.value))),
    el("div", { class: "num" }, plain(s.value) + " " + s.unit));
  }
  const input = el("input", { type: "number", id, min: s.low, max: s.high, step: 1, value: s.value, "aria-describedby": id + "-text" });
  const eager = el("div", { class: "sub caution", hidden: true }, "At a value this low the PC nearly always counts as busy, and the recorder reads it every minute.");
  const save = el("button", { class: "btn small", type: "submit", disabled: true, "aria-label": "Save: " + s.name }, "Save");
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
    if (await settingsChange(() => api.setting(s.key, value), s.name + ": saved. The recorder uses it from its next run.")) $(id).focus();
    else input.focus();
  } }, el("div", {}, el("div", { class: "title" }, name), about, eager), el("div", { class: "entry" }, input, el("span", { class: "sub" }, s.unit), save));
}

function drawSettings(now) {
  $("numbers").replaceChildren(...now.numbers.map(numberRow));
  $("wordsText").textContent = now.never_stop_text + " A word stays readable under Activity after it is removed.";
  $("words").replaceChildren(...(now.never_stop.length ? now.never_stop.map((word) => {
    const row = el("li", {});
    const ask = () => {
      const no = el("button", { class: "btn small", type: "button", onclick: usual }, "Keep it");
      const yes = el("button", { class: "btn small danger", type: "button", onclick: async () => {
        if (await settingsChange(() => api.neverStop(false, word, true), "Removed. Sessions with this word can be stopped again.")) $("word").focus();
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
  drawProtected();
}

// How many rows the list protects now, which shows at once when a word fits nothing or everything.
function drawProtected() {
  if (!page) return;
  const can = page.rows.filter((r) => r.problems), held = can.filter((r) => r.problems.some((p) => p.includes("never-stop list")));
  $("wordsNow").textContent = "Right now it protects " + held.length + " of " + many(can.length, "session or leftover", "sessions and leftovers") + ".";
}

async function openSettings() {
  settingsSay("", false);
  $("settings").showModal();
  try {
    drawSettings(await api.settings());
  } catch (e) {
    settingsSay(e.closed ? "The monitor does not answer." : e.message, true);
  }
}

function startSettings() {
  $("openSettings").addEventListener("click", openSettings);
  $("closeSettings").addEventListener("click", () => $("settings").close());
  $("addWord").addEventListener("submit", async (e) => {
    e.preventDefault();
    const word = $("word").value;
    if (await settingsChange(() => api.neverStop(true, word), "Added.")) $("word").value = "";
    $("word").focus();
  });
}
