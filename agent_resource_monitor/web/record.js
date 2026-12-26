// The short recording: 30 seconds of what the PC does, started here by a person. page.js starts it.
"use strict";

let recording = null;     // what the monitor said last
let recordTimer = 0;

const perSecond = (bytes) => gb(bytes / 1_048_576) + "/s";
const FIGURE = {
  cpu: ["Processor", pct], unowned: ["Unattributed CPU", pct], ram_free: ["Free RAM", gb], commit: ["Committed memory", gb],
  pages_in: ["Pages read from disk", (v) => plain(Math.round(v)) + "/s"], pages_out: ["Pages written to disk", (v) => plain(Math.round(v)) + "/s"],
  disk_read: ["Physical disks, read", perSecond], disk_write: ["Physical disks, written", perSecond], disk_ms: ["Time for one disk transfer", (v) => v.toFixed(1) + " ms"],
  reads: ["Read by programs", perSecond], writes: ["Written by programs", perSecond],
};
const STRIPS = ["cpu", "ram_free", "pages_in", "disk_read"];  // the figures with a small chart
const RECORDED = {
  none: "", running: "Recording.", done: "", cancelled: "Cancelled. Nothing was kept.",
  left: "It ended because no page asked for it any more. Nothing was kept.",
  slept: "It ended because the PC slept. Nothing was kept.",
  failed: "It ended because the PC could not be read. Nothing was kept.",
};
const HINT = {
  cpu: "The processor was at 90% or more in some second. Look at the rows with the most CPU.",
  unowned: "At least 10% of the processor use is unattributed. Programs that start and end within a second can be a reason, and so can Windows itself.",
  paging: "Windows read many pages from disk while little RAM was free. Look at the rows that hold the most private RAM.",
  disk: "A disk transfer took 25 ms or more on average in some second. Look at the rows that read and wrote the most.",
  calm: "Nothing stood out in these seconds.",
};
const show = (f, v) => (v === null ? "Not known" : FIGURE[f][1](v));

// One figure over the seconds. A second without a figure is a gap.
function strip(f, steps) {
  const width = 380, height = 84, known = steps.map((s) => s[f]).filter((v) => v !== null), of = [];
  let to = 0;
  for (const s of steps) of.push({ from: to, to: (to += s.s), value: s[f] });
  const x = charts.scaleX(0, to, 0, width), y = charts.scaleY(Math.max(f === "cpu" ? 100 : 1, ...known), 6, height - 2);
  const high = known.length ? "highest " + show(f, Math.max(...known)) + ", lowest " + show(f, Math.min(...known)) : "not known";
  return el("div", {}, el("p", { class: "sub" }, FIGURE[f][0] + ", " + high),
    el("div", { class: "small-chart" }, svg("svg", { viewBox: `0 0 ${width} ${height}`, preserveAspectRatio: "none", role: "img", "aria-label": FIGURE[f][0] + ": " + high },
      ...charts.runs(of, (s) => s.value !== null).flatMap((run) => [
        svg("path", { d: charts.area(run, () => 0, (s) => s.value, x, y), class: "wash" }), svg("path", { d: charts.line(run, (s) => s.value, x, y), class: "line" })]))));
}

// The name comes from the list, so that a title that was forgotten is not shown here either.
function recordedRow(r) {
  const row = page.rows.find((x) => x.kind === r.kind && x.key === r.key);
  const name = row ? row.label : r.kind === "program" ? r.key : r.kind === "session" ? "A session that has ended" : "Something that has ended";
  return el("tr", {}, el("td", { class: "name" }, el("div", { class: "title" }, name)), cell(show("cpu", r.cpu), true), cell(gb(r.reads / 1_048_576), true), cell(gb(r.writes / 1_048_576), true),
    cell(row ? el("button", { class: "btn small", type: "button", "data-focus": "rec" + r.kind + "|" + r.key, "aria-label": "Show the row of " + name, onclick: () => showRow(row) }, "Show row") : "", true));
}

function recordedSeconds(steps) {
  const all = Object.keys(FIGURE);
  return el("table", {}, el("thead", {}, el("tr", {}, head("Until"), ...all.map((f) => head(FIGURE[f][0], true)))),
    el("tbody", {}, ...steps.map((s) => el("tr", {}, el("td", { class: "num when" }, new Date(s.at_ms).toLocaleTimeString() + (s.late ? ", after " + s.s.toFixed(1) + " s" : "")),
      ...all.map((f) => cell(show(f, s[f]), true))))));
}

function drawRecording() {
  const r = recording, running = r !== null && r.state === "running", done = r && r.result;
  const focused = document.activeElement && document.activeElement.dataset.focus;
  $("recordStart").disabled = running || !page;
  $("recordCancel").hidden = !running;
  $("recordSaid").textContent = !r ? "" : running
    ? "Recording, " + Math.round(r.covered_s) + " of " + r.planned_s + " seconds." + (r.last ? " Processor " + show("cpu", r.last.cpu) + ", free RAM " + show("ram_free", r.last.ram_free) + ", disks read " + show("disk_read", r.last.disk_read) + "." : "")
    : done ? "Recorded " + Math.round(r.covered_s) + " seconds until " + new Date(done.steps[done.steps.length - 1].at_ms).toLocaleTimeString() + ". It is dropped " + Math.round(r.kept_s / 60) + " minutes after its end." : RECORDED[r.state];
  $("recorded").hidden = !done;
  if (!done) return void $("recorded").replaceChildren();
  const tools = done.tools.map((t) => el("tr", {}, el("td", { class: "name" }, t.name), cell(plain(t.changed), true), cell(plain(t.same), true), cell(plain(t.unknown), true)));
  $("recorded").replaceChildren(
    el("h3", {}, "What to look at next"),
    el("ul", { class: "plainlist" }, ...done.hints.map((h) => el("li", {}, HINT[h]))),
    el("p", { class: "note" }, "This says what happened in the same seconds, and not what caused it." +
      (done.late ? " " + many(done.late, "step") + " took longer than planned, so a short burst in it looks lower." : "") + " One reading took " + Math.round(done.took_ms) + " ms."),
    el("div", { class: "duo" }, ...STRIPS.map((f) => strip(f, done.steps))),
    el("div", { class: "scroll", role: "region", "aria-label": "Figures of the recording", tabindex: "0" }, el("table", {},
      el("thead", {}, el("tr", {}, head("Figure"), head("Average", true), head("Highest", true), head("Lowest", true), head("Not known for", true))),
      el("tbody", {}, ...Object.keys(FIGURE).map((f) => {
        const v = done.figures[f];
        return el("tr", {}, el("td", { class: "name" }, FIGURE[f][0]), cell(show(f, v.average), true), cell(show(f, v.high), true), cell(show(f, v.low), true), cell(v.missing_s ? Math.round(v.missing_s) + " s" : "–", true));
      })))),
    el("p", { class: "note" }, "What programs read and wrote includes files that were in memory already, the network, and other programs. It is therefore not the same as the physical disks." +
      (done.disks.length ? " The disks one by one, on average: " + done.disks.map((d) => d.name + " read " + perSecond(d.read) + " and written " + perSecond(d.write) + (d.known_s < r.covered_s - 0.5 ? ", known for " + Math.round(d.known_s) + " seconds" : "")).join("; ") + ". The figures above are their total." : "")),
    el("h3", {}, "Rows that did the most"),
    el("div", { class: "scroll", role: "region", "aria-label": "Rows that did the most", tabindex: "0" }, el("table", {},
      el("thead", {}, el("tr", {}, head("Row of the list"), head("CPU, average", true), head("Read", true), head("Written", true), el("td", {}))), el("tbody", {}, ...done.rows.map(recordedRow)))),
    ...(tools.length ? [el("h3", {}, "Tools that Codex started"),
      el("p", { class: "note" }, "Without change means no processor time and nothing read or written in any of these seconds. Such a copy can still be waiting for its next task."),
      el("div", { class: "scroll", role: "region", "aria-label": "Copies with and without change", tabindex: "0" }, el("table", {},
        el("thead", {}, el("tr", {}, head("Tool or program"), head("Copies with a change", true), head("Without change", true), head("Not known", true))), el("tbody", {}, ...tools)))] : []),
    el("details", { class: "figures", id: "recordTable" }, el("summary", {}, "Show every second"), el("div", { class: "scroll tall" }, recordedSeconds(done.steps))));
  again(focused);
}

// Ask while one runs. A page that stops asking ends it.
async function followRecording(work) {
  clearTimeout(recordTimer);
  try {
    recording = await work();
  } catch (e) {
    recording = null;
    drawRecording();
    $("recordSaid").textContent = e.closed ? "The monitor does not answer." : e.message;
    return;
  }
  drawRecording();
  const next = recording.state === "running" ? 1_000 : recording.result ? 60_000 : 0;  // a finished one is dropped after a while
  if (next) recordTimer = setTimeout(() => followRecording(api.recording), next);
}

function startRecord() {
  $("recordStart").addEventListener("click", () => followRecording(() => api.record("start")));
  $("recordCancel").addEventListener("click", async () => {
    await followRecording(() => api.record("cancel", recording && recording.id));
    $("recordStart").focus();
  });
}
