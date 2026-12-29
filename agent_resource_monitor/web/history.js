// The History tab, and the small lines and charts in the list. page.js starts it.
"use strict";

const PAST_MS = 5 * 60_000;  // the recorder stores a sample about this often
const PERIODS = [[1, "24 hours"], [7, "7 days"], [90, "90 days"]];
let past = null;          // the period that is drawn
let pastDays = 1;
let pastAt = 0;           // when it was read
let pastAsked = 0;        // tells the newest question from older ones
let picked = null;        // the start times of the chosen slowdowns
let lines = null;         // the last 24 hours of each row
let linesAt = 0;

function svg(tag, attrs, ...children) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attrs || {})) {
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (value !== null && value !== undefined) node.setAttribute(name, value);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
}

// Our own drawings, and not the logos of the makers. The shape says who makes it, so that colour is never
// the only sign. `named` gives it words, for places that do not name the app beside it.
const SIGNS = {
  claude: [["circle", { cx: 10, cy: 10, r: 8.5, class: "full" }], ["path", { d: "M10 5.5v9M6.1 7.75l7.8 4.5M13.9 7.75l-7.8 4.5", class: "cut" }]],
  codex: [["rect", { x: 2, y: 2, width: 16, height: 16, rx: 3, class: "full" }], ["path", { d: "M6 6.5L9.500 10 6 13.500M11 13.500h3.500", class: "cut" }]],
  chatgpt: [["rect", { x: 2, y: 2, width: 16, height: 16, rx: 3, class: "full" }], ["path", { d: "M5.500 6h9v6.500H10L7 15v-2.500H5.500z", class: "cut" }]],
  browsers: [["rect", { x: 2, y: 3, width: 16, height: 14, rx: 2 }], ["path", { d: "M2 7.500h16" }]],
  leftovers: [["circle", { cx: 10, cy: 10, r: 8, class: "dash" }]],
  other: [["rect", { x: 3, y: 3, width: 14, height: 14, rx: 2 }]],
};

function sign(app, named) {
  const words = named && list.APPS.find(([key]) => key === app)[1];
  return svg("svg", { viewBox: "0 0 20 20", width: 16, height: 16, class: "sign of-" + app, role: words ? "img" : null, "aria-label": words || null, "aria-hidden": words ? null : "true" },
    words ? svg("title", {}, words) : null, ...SIGNS[app].map(([tag, attrs]) => svg(tag, attrs)));
}

// ---------- what each chart shows ----------

const CHARTS = {
  commit: {
    title: "Committed memory", unit: 1024, show: gb, rest: "none", restName: "Not in any program",
    parts: (s) => s.commit, total: (s) => s.commit_used, peak: (s) => s.commit_peak, limit: (s) => s.limit,
  },
  cpu: {
    title: "Processor use", unit: 1, show: pct, rest: "unowned", restName: "Unattributed CPU",
    parts: (s) => s.cpu, total: (s) => s.cpu_used, peak: (s) => s.cpu_peak, limit: null,
  },
  // Some of the same memory once more, so it is a chart of its own. An older sample has no figure, which is a gap.
  codex: {
    title: "ChatGPT and Codex together", unit: 1024, show: gb, layers: ["desktop", "claude", "standalone", "unknown"], names: (layer) => ORIGIN[layer][0],
    parts: (s) => s.codex && s.codex.commit, total: (s) => s.codex && Object.values(s.codex.commit).reduce((a, b) => a + b, 0), peak: null, limit: null,
    first: () => past.codex_first,
    more: (s) => [["copies", "Tool copies", s.codex.copies.toFixed(1)], ["processor", "Processor", s.codex.cpu === null ? "Not known" : pct(s.codex.cpu)],
      ...(s.codex.covered < 0.95 * s.covered ? [["part", "Recorded for", span(s.codex.covered) + " of " + span(s.covered)]] : [])],
  },
};
const APP_LAYERS = [...list.APPS.map(([app]) => app), "none"];
const layersOf = (c) => c.layers || APP_LAYERS;

const partOf = (c, s, layer) => (layer === "none" ? s[c.rest] : c.parts(s)[layer]) || 0;
const layerName = (c, layer) => (c.names ? c.names(layer) : layer === "none" ? c.restName : list.APPS.find(([app]) => app === layer)[1]);

function stepTime(s) {
  const same = new Date(s.from).toDateString() === new Date(s.to).toDateString();
  return clock(s.from, true) + " to " + (same ? new Date(s.to).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : clock(s.to, true));
}

// Everything one step says, as pairs. The readout and the table use the same words.
function stepFacts(c, s) {
  const out = [];
  if (c.total(s) === null) return out;
  out.push(["total", past.step ? "Average" : "In use", c.show(c.total(s))]);
  if (past.step && c.peak) out.push(["peak", "Highest", c.show(c.peak(s))]);
  if (c.limit) out.push(["limit", "Commit limit", c.show(c.limit(s))]);
  if (!c.parts(s)) out.push(["unknown", "The programs could not be read", ""]);
  else for (const layer of layersOf(c)) out.push([layer, layerName(c, layer), c.show(partOf(c, s, layer))]);
  if (c.more) out.push(...c.more(s));
  return out;
}

// ---------- drawing a chart ----------

// Makes a chart readable by pointer and by keyboard. `show(i)` puts step i into the readout, or
// nothing for -1. The chart is one stop for the Tab key. A chart that is drawn again goes on where
// it was read, which `places` remembers as a time.
const places = {};
function readable(box, steps, find, show) {
  const key = box.dataset.focus, count = steps.length;
  let at = -1;
  const go = (i) => {
    at = i;
    if (steps[i]) places[key] = steps[i].from;
    show(i);
  };
  const start = () => (places[key] === undefined ? count - 1 : charts.nearest(steps, places[key]));
  box.addEventListener("pointermove", (e) => go(find(e.clientX - box.getBoundingClientRect().left)));
  box.addEventListener("pointerleave", () => { if (!box.matches(":focus-visible")) go(-1); });
  box.addEventListener("focus", () => { if (at < 0 && box.matches(":focus-visible")) go(start()); });
  box.addEventListener("blur", () => go(-1));
  box.addEventListener("keydown", (e) => {
    const here = at < 0 ? start() : at;
    const to = { ArrowLeft: here - 1, ArrowRight: here + 1, Home: 0, End: count - 1 }[e.key];
    if (to === undefined || !count) return;
    e.preventDefault();
    go(Math.max(0, Math.min(count - 1, to)));
  });
}

function drawChart(kind) {
  const c = CHARTS[kind], box = $(kind + "Chart"), width = box.clientWidth, height = 260;
  const left = 62, right = width - 12, top = 26, bottom = height - 26;
  const steps = past.steps, hatch = "hatch-" + kind;
  if (width < 100) return;
  const highest = Math.max(c.limit ? 4 * c.unit : 1, ...steps.map((s) => Math.max((c.peak || c.total)(s) || 0, c.limit ? c.limit(s) : 0)));
  const scale = kind === "cpu" ? { max: 100, at: [0, 25, 50, 75, 100] } : charts.ticks(highest, c.unit);
  const x = charts.scaleX(past.from, past.to, left, right), y = charts.scaleY(scale.max, top, bottom);
  const picture = svg("svg", { width, height, viewBox: `0 0 ${width} ${height}`, "aria-hidden": "true" },
    svg("defs", {}, svg("pattern", { id: hatch, width: 6, height: 6, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" },
      svg("rect", { width: 6, height: 6, class: "f-paper" }), svg("rect", { width: 3, height: 6, class: "f-other" }))));
  const put = (...nodes) => picture.append(...nodes);
  const text = (at, words, attrs) => svg("text", { x: at[0], y: at[1], ...attrs }, words);

  for (const v of scale.at) {
    put(svg("line", { x1: left, x2: right, y1: y(v), y2: y(v), class: "grid" }),
      text([left - 8, y(v) + 4], kind === "cpu" ? v + "%" : Math.round(v / c.unit) + " GB", { class: "tick", "text-anchor": "end" }));
  }
  let labelled = -Infinity;
  for (const t of charts.times(past.from, past.to, past.days)) {
    if (x(t) < left + 14 || x(t) > right - 14 || x(t) - labelled < 64) continue;
    labelled = x(t);
    const words = past.days === 1 ? new Date(t).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
      : new Date(t).toLocaleDateString([], { month: "short", day: "numeric" });
    put(svg("line", { x1: x(t), x2: x(t), y1: bottom, y2: bottom + 4, class: "grid" }), text([x(t), bottom + 18], words, { class: "tick", "text-anchor": "middle" }));
  }
  // A step without this figure is a gap here too. Left blank, it would look like a zero.
  const thin = steps.length > 1 && x(steps[0].to) - x(steps[0].from) < 3;  // an outline would hide such steps
  for (const g of charts.gaps(steps.filter((s) => c.total(s) !== null), past.from, past.to, c.first ? c.first() : past.first)) {
    const a = x(g.from), b = x(g.to), words = g.before ? "Not recorded yet" : "No figures";
    put(svg("rect", { x: a, y: top, width: b - a, height: bottom - top, class: "gapped" }, svg("title", {}, words + ", " + span(g.to - g.from))));
    if (b - a > 110) put(text([(a + b) / 2, (top + bottom) / 2], words, { class: "tick", "text-anchor": "middle" }));
  }
  for (const run of charts.runs(steps, (s) => c.total(s) !== null && c.parts(s))) {
    const under = new Map(run.map((s) => [s, 0]));
    for (const layer of layersOf(c)) {
      const low = new Map(under);
      for (const s of run) under.set(s, low.get(s) + partOf(c, s, layer));
      if (run.every((s) => under.get(s) === low.get(s))) continue;
      put(svg("path", { d: charts.area(run, (s) => low.get(s), (s) => under.get(s), x, y), class: (thin ? "f-" : "layer f-") + layer,
        fill: layer === "none" ? `url(#${hatch})` : null }));
    }
  }
  // Where only the PC's totals are known, its own line is all there is.
  for (const run of charts.runs(steps, (s) => c.total(s) !== null && !c.parts(s))) put(svg("path", { d: charts.line(run, c.total, x, y), class: "total" }));
  if (past.step && c.peak) for (const run of charts.runs(steps, (s) => c.peak(s) !== null)) put(svg("path", { d: charts.line(run, c.peak, x, y), class: "peak" }));
  if (c.limit && steps.length) {
    for (const run of charts.runs(steps, () => true)) put(svg("path", { d: charts.line(run, c.limit, x, y), class: "limit" }));
  }
  for (const m of charts.marks(past.slowdowns, x, left, right)) {
    const on = picked && m.of.some((s) => picked.includes(s.start_ms));
    put(svg("g", { class: "mark" + (on ? " on" : ""), onclick: () => pick(m.of) },
      svg("rect", { x: m.x, y: top - 12, width: m.width, height: bottom - top + 12, class: "wash" }),
      svg("rect", { x: m.x, y: top - 12, width: m.width, height: 6, rx: 2, class: "flag" }),
      svg("title", {}, m.of.length === 1 ? "Slow: " + slowText(m.of[0]) : many(m.of.length, "slowdown"))));
  }
  if (c.limit && steps.length) {
    const limit = c.limit(steps[steps.length - 1]);
    put(text([right, y(limit) - (y(limit) > top + 18 ? 6 : -15)], "Commit limit " + gb(limit), { class: "tick over", "text-anchor": "end" }));
  }
  const cross = svg("line", { y1: top, y2: bottom, class: "cross", visibility: "hidden" });
  put(cross);

  const fresh = box.cloneNode(false);  // without the listeners of the last drawing
  const readout = el("div", { class: "readout", role: "status", hidden: true });
  fresh.append(picture, readout);
  box.replaceWith(fresh);
  readable(fresh, steps, (px) => charts.nearest(steps, past.from + ((px - left) / (right - left)) * (past.to - past.from)), (i) => {
    readout.hidden = i < 0 || !steps[i];
    cross.setAttribute("visibility", readout.hidden ? "hidden" : "visible");
    if (readout.hidden) return;
    const s = steps[i], middle = x((s.from + s.to) / 2), facts = stepFacts(c, s);
    cross.setAttribute("x1", middle);
    cross.setAttribute("x2", middle);
    readout.replaceChildren(el("p", {}, stepTime(s)), ...(facts.length ? [el("dl", {}, ...facts.flatMap(([key, name, value]) =>
      [el("dt", {}, el("i", { class: "k-" + key }), name), el("dd", { class: "num" }, value)]))] : [el("p", {}, "No figures.")]));
    const wanted = middle > width / 2 ? middle - readout.offsetWidth - 12 : middle + 12;
    readout.style.left = Math.max(0, Math.min(width - readout.offsetWidth, wanted)) + "px";
  });
}

function drawTable(kind) {
  const c = CHARTS[kind], box = $(kind + "Table");
  if (!box.open) return box.lastElementChild.replaceChildren();
  const peak = past.step && c.peak;
  const names = [past.step ? "Average" : "In use", ...(peak ? ["Highest"] : []), ...(c.limit ? ["Limit"] : []), ...layersOf(c).map((layer) => layerName(c, layer))];
  const cells = (s) => {
    const parts = c.parts(s), total = c.total(s);
    return [total, ...(peak ? [c.peak(s)] : []), ...(c.limit ? [c.limit(s)] : []), ...layersOf(c).map((layer) => (parts ? partOf(c, s, layer) : null))];
  };
  return box.lastElementChild.replaceChildren(el("table", {},
    el("thead", {}, el("tr", {}, head("When"), ...names.map((name) => head(name, true)))),
    el("tbody", {}, ...[...past.steps].reverse().map((s) => el("tr", {}, el("td", { class: "num when" }, stepTime(s)),
      ...cells(s).map((v) => cell(v === null ? "–" : c.show(v), true)))))));
}

// ---------- the rest of the tab ----------

const slowText = (s) => clock(s.start_ms, true) + ", " + (s.last_ms - s.start_ms < 60_000 ? "a minute" : span(s.last_ms - s.start_ms)) + ", " + peakText(s);

function pick(some) {
  const starts = some.map((s) => s.start_ms);
  picked = picked && starts.every((t) => picked.includes(t)) && starts.length === picked.length ? null : starts;
  drawPast();
}

const CAUSES = 8;  // rows of the ranking
// Where a program ran, for each kind of owner. The two kinds of browser have names of their own.
const RAN_IN = {
  session: "Claude sessions", leftover: "leftovers", codex: "Codex", "claude-desktop": "the Claude app",
  program: "outside any agent", small: "outside any agent", monitor: "this monitor",
};

function drawCauses() {
  const all = charts.causes(past.slowdowns, past.from), unknown = past.slowdowns.filter((s) => !s.causes.length).length;
  $("pastCausesNote").textContent = "A slowdown keeps up to three causes, and the first one is its main cause." +
    (unknown ? " For " + unknown + " of " + many(past.slowdowns.length, "slowdown") + " no cause is known." : "") +
    (all.length > CAUSES ? " " + many(all.length - CAUSES, "more program") + " took part." : "");
  $("pastCausesNote").hidden = !all.length;
  table("pastCauses", [head("Program, and where it ran"), head("Main cause of", true), head("For", true), head("Share then", true), head("Took part in", true)],
    all.slice(0, CAUSES).map((c) => {
      const starts = c.slowdowns.map((s) => s.start_ms), on = Boolean(picked && starts.length === picked.length && starts.every((t) => picked.includes(t)));
      return el("tr", {}, el("td", { class: "name" },
        el("button", { type: "button", class: "arrowed plain", "data-focus": "cause" + c.of + c.program, "aria-pressed": String(on),
          title: "Mark its slowdowns in the charts, and open them below", onclick: () => pick(c.slowdowns) }, c.program + (c.of === "ram" ? ", by RAM" : "")),
        el("div", { class: "sub" }, c.owners.map((o) => (o.name || RAN_IN[o.kind]) + " (" + o.times + ")").join(", "))),
      cell(c.led ? many(c.led, "slowdown") : "–", true), cell(c.led ? span(c.ms) : "–", true),
      cell(c.led ? causeShare(c) : "–", true), cell(String(c.slowdowns.length), true));
    }), "Nothing slowed it in this period.");
}

// Over the time that was covered. What was not recorded is said, and never counts as nothing.
function drawTools() {
  const t = past.tools;
  $("pastToolsNote").textContent = t.since === null ? "Not recorded yet. The recorder looks for them in every row from its next sample on."
    : "In all rows together: Codex, Claude sessions and leftovers. " + (t.covered ? "The averages cover " + span(t.covered) + " of this period." : "No sample of this period covers it.") +
      (t.whole ? "" : " It is recorded since " + clock(t.since, true) + ", and not known for the time before.") + " It is kept as long as each sample is, and not in the averages of hours.";
  table("pastTools", [head("Tool or program"), head("Copies, average", true), head("Most at once", true), head("When", true), head("Committed then", true), head("Committed, average", true)],
    t.rows.map((r) => el("tr", {}, el("td", { class: "name" }, r.name), cell(r.copies.toFixed(1), true), cell(plain(r.most), true), cell(clock(r.at, true), true),
      cell(gb(r.then), true), cell(gb(r.commit), true))), t.covered ? "Codex started no tools in this period." : "Nothing is known about this period.");
}

function drawPast() {
  const focused = document.activeElement && document.activeElement.dataset.focus;
  $("pastNote").textContent = past.first === null ? "The recorder has not stored anything yet."
    : (past.step ? "Each step is an average over " + (past.step === 3_600_000 ? "one hour" : "6 hours") + ", and the thin line above it is the highest value in that time."
      : "Each step is one sample.") + " A helper whose session has ended counts under Other for its first 30 minutes, and then under Leftovers." +
      " Codex that a Claude session started counts under Claude, and detached Codex under Leftovers." +
      " Unattributed CPU is what no program was seen to use: programs that ended between two samples, those that a sample saw for the first time, and the moments between two readings.";
  $("codexNote").textContent = past.codex_first === null ? "Not recorded yet. The recorder adds it to every sample from its next one on."
    : "Committed memory of the desktop app and of Codex in all rows, by what started it. It is part of the memory in the first chart, so do not add the two. " +
      (past.codex_first > past.from ? "It is recorded since " + clock(past.codex_first, true) + ". Before that it is not known." : "");
  for (const kind of Object.keys(CHARTS)) {
    drawChart(kind);
    drawTable(kind);
  }
  drawCauses();
  drawTools();
  $("pastSlow").replaceChildren(...(past.slowdowns.length ? past.slowdowns.map((s) => {
    const on = Boolean(picked && picked.includes(s.start_ms));
    return el("li", {}, el("button", { type: "button", class: "arrowed", "data-focus": "slow" + s.start_ms, "aria-expanded": String(on), onclick: () => pick([s]) },
      el("span", { class: "arrow" }), slowText(s)), on ? el("div", { class: "causes" }, ...slowCauses(s)) : null);
  }) : [el("li", { class: "empty" }, "None in this period.")]));
  const live = new Map(page.rows.filter((r) => r.kind === "session").map((r) => [r.key, r]));
  table("largest", [head("Session"), head("Highest", true), head("When", true), head("Now", true)], past.largest.map((s) => {
    const now = live.get(s.key), nameless = list.UNNAMED.includes(s.label);
    return el("tr", {}, el("td", { class: "name" }, el("div", { class: "title" }, s.label),
      el("div", { class: "sub", title: s.folder }, list.folderName(s.folder) || (nameless ? "session " + s.key.slice(0, 8) : ""))),
    cell(gb(s.peak), true), cell(s.step ? stepTime({ from: s.at, to: Math.min(s.at + s.step, past.to) }) : clock(s.at, true), true), cell(now ? gb(now.commit) : "Ended", true));
  }), "No session was recorded in this period.");
  again(focused);
}

function choosePeriod(days) {
  pastDays = days;
  for (const button of $("periods").children) button.setAttribute("aria-pressed", String(Number(button.dataset.days) === days));
}

async function loadPast() {
  const mine = ++pastAsked, days = pastDays;
  pastAt = Date.now();  // counted from the question, so that slow answers are not asked for again and again
  $("pastBody").classList.add("waiting");
  try {
    const next = await api.history(days);
    if (mine !== pastAsked) return;
    if (!past || days !== past.days) picked = null;
    past = { ...next, days };
    $("pastWait").hidden = true;
    $("pastError").hidden = true;
    $("pastBody").hidden = false;
    if (view.tab === "history") drawPast();
  } catch (e) {
    if (mine !== pastAsked) return;
    if (past) choosePeriod(past.days);  // what is still drawn
    $("pastWait").hidden = true;
    $("pastError").textContent = e.closed ? "The monitor does not answer." : "The history could not be read: " + e.message;
    $("pastError").hidden = false;
  }
  if (mine === pastAsked) $("pastBody").classList.remove("waiting");
}

// The last day of every row, for the small lines. Asked for with the first reading, and then now and then.
async function loadLines() {
  linesAt = Date.now();
  try {
    lines = await api.lines();
    if (page && !asking) drawList(true);
  } catch { /* the list works without them */ }
}

function pastIfDue() {
  if (document.hidden || asking || !page || closed) return;
  if (view.tab === "history" && Date.now() - pastAt >= PAST_MS) loadPast();
  if (view.tab === "processes" && Date.now() - linesAt >= PAST_MS) loadLines();
}

// ---------- small lines and charts in the list ----------

const lineOf = (r) => (lines && r.kind !== "monitor" && lines.lines[list.id(r)]) || null;

function spark(r) {
  const line = lineOf(r), width = 92, height = 24;
  if (!line) return "";
  const steps = charts.toSteps(line.commit, lines.from, lines.step), known = line.commit.filter((v) => v !== null);
  const x = charts.scaleX(lines.from, lines.from + lines.step * steps.length, 0, width), y = charts.scaleY(Math.max(1, ...known), 2, height - 1);
  const words = "Memory over 24 hours: from " + gb(Math.min(...known)) + " to " + gb(Math.max(...known));
  return svg("svg", { width, height, viewBox: `0 0 ${width} ${height}`, class: "spark", role: "img", "aria-label": words }, svg("title", {}, words),
    ...charts.runs(steps, (s) => s.value !== null).flatMap((run) => [
      svg("path", { d: charts.area(run, () => 0, (s) => s.value, x, y), class: "wash" }), svg("path", { d: charts.line(run, (s) => s.value, x, y), class: "line" })]));
}

// Two charts of one row, side by side.
function rowCharts(r, key) {
  if (r.kind === "monitor") return el("p", { class: "note" }, "The recorder's own figures are stored under this name, not those of this screen, so there is no history here.");
  if (!lines) return el("p", { class: "note" }, "Reading the last 24 hours…");
  const line = lineOf(r);
  if (!line) {
    return el("p", { class: "note" }, r.kind === "program" && Object.keys(lines.lines).length
      ? "No history of its own. Programs this small are recorded together, as Small programs." : "Nothing is recorded about this yet.");
  }
  return el("div", { class: "duo" }, rowChart(line.commit, "Committed memory, last 24 hours", gb, null, "m" + key, r),
    rowChart(line.cpu, "Processor use, last 24 hours", pct, 1, "c" + key, r));
}

function rowChart(values, title, show, least, key, r) {
  const width = 380, height = 84, known = values.filter((v) => v !== null);
  const steps = charts.toSteps(values, lines.from, lines.step), highest = Math.max(least || 1, ...known);
  const x = charts.scaleX(lines.from, lines.from + lines.step * steps.length, 0, width), y = charts.scaleY(highest, 6, height - 2);
  const usual = known.length ? "Highest " + show(Math.max(...known)) : "Not known";
  const said = el("span", { class: "num", role: "status" }, usual);
  const cross = svg("line", { y1: 0, y2: height, class: "cross", visibility: "hidden" });
  const box = el("div", { class: "small-chart", tabindex: "0", role: "group", "data-focus": "chart" + key,
    "aria-label": title + " of " + r.label + ". Left and right arrow keys read the figures." },
  svg("svg", { viewBox: `0 0 ${width} ${height}`, preserveAspectRatio: "none", "aria-hidden": "true" },
    svg("line", { x1: 0, x2: width, y1: height - 1, y2: height - 1, class: "grid" }),
    ...charts.runs(steps, (s) => s.value !== null).flatMap((run) => [
      svg("path", { d: charts.area(run, () => 0, (s) => s.value, x, y), class: "wash" }), svg("path", { d: charts.line(run, (s) => s.value, x, y), class: "line" })]),
    cross));
  readable(box, steps, (px) => charts.nearest(steps, lines.from + (px / box.clientWidth) * lines.step * steps.length), (i) => {
    cross.setAttribute("visibility", i < 0 ? "hidden" : "visible");
    if (i < 0) return void (said.textContent = usual);
    const middle = x((steps[i].from + steps[i].to) / 2);
    cross.setAttribute("x1", middle);
    cross.setAttribute("x2", middle);
    said.textContent = clock(steps[i].from) + ": " + (steps[i].value === null ? "nothing recorded" : show(steps[i].value));
  });
  return el("div", {}, el("div", { class: "bar-head" }, el("span", {}, title), said), box);
}

// ---------- sessions as blocks, and folders ----------

function drawBlocks() {
  const sessions = page.rows.filter((r) => r.kind === "session").sort((a, b) => b.commit - a.commit);
  const total = sessions.reduce((sum, r) => sum + r.commit, 0), idle = sessions.filter((r) => list.state(r, page.idle_hours) === "long");
  $("blocksPart").hidden = !sessions.length;
  $("blocks").replaceChildren(...sessions.map((r) => {
    const block = el("div", { class: list.state(r, page.idle_hours) === "long" ? "long-idle" : null, title: r.label + "\n" + gb(r.commit) + ", " + (STATUS[r.status] || "Unknown"),
      onclick: () => showRow(r) });
    block.style.flexGrow = r.commit;
    return block;
  }));
  $("blocks").setAttribute("aria-label", many(sessions.length, "session") + " with " + gb(total) + ". " + idle.length + " idle for over " + page.idle_hours + " hours.");
  $("blocksTotal").textContent = many(sessions.length, "session") + ", " + gb(total);
  $("blocksIdle").textContent = "Idle over " + page.idle_hours + " h: " + idle.length;
}

// From a block to its row, whatever is filtered now.
function showRow(r) {
  $("search").value = "";
  folder = "";
  drawFolders();
  open.add(list.id(r));
  shut.clear();
  choose({ tab: "processes", app: "all", state: "any" });
  again("open" + list.id(r));
  document.activeElement.scrollIntoView({ block: "center" });
}

function drawFolders() {
  const found = list.folders(page.rows), most = found.length ? found[0].commit : 1;
  $("foldersPart").hidden = !found.length;
  $("foldersName").textContent = "Memory by folder (" + found.length + ")";
  $("folders").replaceChildren(...found.map((f) => {
    const bar = el("i", {});
    bar.style.width = (100 * f.commit) / most + "%";
    return el("li", {}, el("button", { type: "button", "data-focus": "folder" + f.key, "aria-pressed": String(folder === f.key), title: f.path || null, onclick: () => {
      folder = folder === f.key ? "" : f.key;
      drawFolders();
      drawList();
      again("folder" + f.key);
    } }, el("span", { class: "title" }, f.name), el("span", { class: "track" }, bar),
    el("span", { class: "num" }, gb(f.commit)), el("span", { class: "sub" }, many(f.sessions, "session"))));
  }));
}

function startHistory() {
  $("periods").replaceChildren(...PERIODS.map(([days, name]) => el("button", { type: "button", class: "chip", "data-days": String(days),
    onclick: () => {
      choosePeriod(days);
      loadPast();
    } }, name)));
  choosePeriod(pastDays);
  $("pastLegend").replaceChildren(...list.APPS.map(([app, name]) => el("li", {}, el("i", { class: "g-" + app }), name)),
    el("li", {}, el("i", { class: "g-none" }), "Memory in no program, or unattributed CPU"), el("li", {}, el("i", { class: "k-slow" }), "Slowdown"),
    el("li", {}, el("i", { class: "k-gap" }), "No figures, as while the PC sleeps"));
  $("codexLegend").replaceChildren(...CHARTS.codex.layers.map((layer) => el("li", {}, el("i", { class: "k-" + layer }), layerName(CHARTS.codex, layer))));
  for (const kind of Object.keys(CHARTS)) $(kind + "Table").addEventListener("toggle", () => { if (past) drawTable(kind); });
  let width = 0;
  new ResizeObserver(([entry]) => {
    const now = Math.round(entry.contentRect.width);
    if (now && now !== width && past && view.tab === "history") drawPast();
    width = now;
  }).observe($("pastBody"));
  setInterval(pastIfDue, 2_000);
}
