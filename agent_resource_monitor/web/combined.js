// ChatGPT and Codex together, wherever their processes are in the list. For reading only: nothing
// here can stop anything, and every row leads to the row of the list where that is decided.
"use strict";

const ORIGIN = {
  desktop: ["ChatGPT and Codex app", "Started by the desktop app."],
  claude: ["Started through Claude", "Claude started it, in a session or from its desktop app. This does not say who uses it now."],
  standalone: ["Started in a terminal", "A person or a script started it from a command line."],
  unknown: ["Launcher not known", "What started it has ended, or is no program that this tool knows. It can still be in use, also by several sessions at once."],
};
const ROLE = { app: "the app", bridge: "its small helpers", codex: "Codex itself", wrapper: "what keeps Codex running", helper: "tools that Codex started" };
// What the plugin wrote down about a job, and how well its notes fit a server.
const JOB = { queued: "Queued", running: "Running", completed: "Completed", failed: "Failed", cancelled: "Cancelled", unknown: "Not known" };
const FITS = {
  linked: "The plugin wrote down these jobs for its project since it started. A job can also have run on another Codex, because the plugin starts one while this server is busy. A status is the last one written down, and does not say what runs now.",
  "no-record": "The plugin wrote down nothing that fits it.",
  unclear: "What the plugin wrote down does not clearly fit it, so no session is named.",
};
const openOrigins = new Set();  // never stored

// Private RAM, with how much of it was estimated and for how many processes it is not known.
function privateText(f) {
  const known = f.measured + f.estimated;
  if (!known) return "Not known";
  return (f.estimated ? "~" : "") + gb(f.private + f.private_estimated) + (known < f.procs ? " for " + plain(known) + " of " + plain(f.procs) : "");
}

const usedText = (f) => pct(f.cpu) + (f.cpu !== null && f.cpu_known < f.procs ? " for " + plain(f.cpu_known) + " of " + plain(f.procs) : "");
const helperRam = (h) => (h.uss_estimated ? "~" : "") + gb(h.uss);
const lastly = (ms) => (ms < 60_000 ? many(Math.max(1, Math.round(ms / 1000)), "second") : span(ms));
const lastTime = (ms) => (ms === null ? "–" : span(page.at_ms - ms));

// How many copies used the processor. A copy without a figure from both ends of the time is not quiet, but unknown.
function activityText(h) {
  const parts = [[h.active, " active"], [h.quiet, " without use"], [h.unknown, " not known"]].filter(([n]) => n).map(([n, words]) => plain(n) + words);
  return parts.join(", ");
}

function originRow(r) {
  const row = page.rows.find((x) => x.kind === r.kind && x.key === r.key), others = r.of - r.procs;
  if (!row) return null;
  const says = r.kind === "session" ? "Claude session, " + (STATUS[row.status] || "status not known").toLowerCase() + (row.idle_ms === null ? "" : " for " + span(row.idle_ms))
    : r.kind === "leftover" ? "Leftover: " + (list.KIND[row.detail] || row.detail) : r.kind === "codex" ? "Codex" + (row.detail ? ", started by " + row.detail : "") : "All programs of this name";
  return el("tr", {}, el("td", { class: "name" }, el("div", { class: "title" }, row.label), el("div", { class: "sub", title: where(row) || null }, says)),
    el("td", {}, plain(r.procs) + " of " + plain(r.of), others ? el("div", { class: "sub" }, "The row also holds " + many(others, "other process", "other processes")) : null),
    cell(plain(r.copies), true), cell(gb(r.commit), true), cell(privateText(r), true),
    cell(el("button", { class: "btn small", type: "button", "data-focus": "to" + r.kind + "|" + r.key, "aria-label": "Show the row of " + row.label, onclick: () => showRow(row) }, "Show row"), true));
}

function originInside(o) {
  const parts = o.parts.map((p) => many(p.procs, "process", "processes") + " and " + gb(p.commit) + " for " + ROLE[p.role]);
  const out = [el("p", { class: "note" }, ORIGIN[o.origin][1] + " " + parts.join(", ") + ". Working sets " + gb(o.ws) + ", with shared pages counted in each process.")];
  if (o.servers) out.push(el("p", { class: "note" }, plain(o.servers) + (o.servers === 1 ? " looks like a server" : " look like servers") + " of the Codex plugin of Claude Code. Such a server can stay after its work is done." +
    (o.jobs ? "" : " Which sessions gave jobs to the plugin is not read. A setting turns that on.")));
  if (o.opened.length) out.push(el("p", { class: "note" }, "Started from here and not counted: " + o.opened.join(", ") + "."));
  out.push(el("table", { "aria-label": "Rows of the list that hold it" },
    el("thead", {}, el("tr", {}, head("Row of the list"), head("Processes counted here"), head("Tool copies", true), head("Committed", true), head("Private RAM", true), el("td", {}))),
    el("tbody", {}, ...o.rows.map(originRow).filter(Boolean))));
  if (o.jobs) out.push(...o.jobs.flatMap(serverJobs));
  return out;
}

// The jobs that the plugin wrote down for the project of a server.
function serverJobs(s) {
  const row = page.rows.find((x) => x.kind === s.kind && x.key === s.key), title = "Jobs of " + (row ? row.label : "a server");
  const out = [el("p", { class: "note" }, el("strong", {}, title + ". "), s.found === "linked" && !s.jobs.length ? "The plugin wrote down no job since it started." : FITS[s.found])];
  if (s.jobs.length) {
    out.push(el("table", { "aria-label": title },
      el("thead", {}, el("tr", {}, head("Claude session"), head("Session now"), head("Last status of the job"), head("Written", true))),
      el("tbody", {}, ...s.jobs.map((j) => el("tr", {},
        el("td", { class: "name" }, el("div", { class: "title" }, j.name || "A session that this monitor does not know"), el("div", { class: "sub", title: j.folder }, list.folderName(j.folder) || "")),
        el("td", {}, j.live ? "Open" : j.name ? "Ended" : "Not known"), el("td", {}, JOB[j.status]), cell(clock(j.changed_ms), true))))));
  }
  if (s.more) out.push(el("p", { class: "note" }, many(s.more, "older job is", "older jobs are") + " not shown."));
  return out;
}

// An error here must not keep the list from being drawn: its Stop buttons would then ask about an older page.
function drawCombined() {
  try {
    if (page.combined) return drawTogether(page.combined);
  } catch { /* said below */ }
  $("combinedPart").hidden = false;
  $("combinedSum").textContent = "not known";
  $("combinedNote").textContent = "This could not be worked out. The list under Processes does not depend on it.";
  for (const id of ["combinedFacts", "combined", "repeated"]) $(id).replaceChildren();
  $("repeatedName").textContent = "Tools that Codex started (not known)";
  $("repeatedNote").textContent = "";
}

function drawTogether(c) {
  const focused = document.activeElement && document.activeElement.dataset.focus;
  $("combinedPart").hidden = !c.procs;
  if (!c.procs) return;
  $("combinedSum").textContent = gb(c.commit);
  $("combinedNote").textContent = "Read " + clock(page.at_ms) + ". Every process counts once here, and is also in a row of the list under Processes, so do not add the two. " +
    (c.window_ms === null ? "Processor use is not known until the next sample." : "Processor use is an average over the last " + lastly(c.window_ms) + ".");
  $("combinedFacts").replaceChildren(...fact("Committed", gb(c.commit)), ...fact("Private RAM", privateText(c)), ...fact("Working sets, shared pages included", gb(c.ws)),
    ...fact("Processor", usedText(c)), ...fact("Processes", plain(c.procs)), ...fact("Tool copies", plain(c.copies)));
  $("combined").replaceChildren(el("table", {},
    el("thead", {}, el("tr", {}, head("What started it"), head("Processes", true), head("Tool copies", true), head("Committed", true), head("Private RAM", true), head("CPU", true))),
    el("tbody", {}, ...c.origins.flatMap((o) => {
      const isOpen = openOrigins.has(o.origin), id = "origin-" + o.origin;
      const toggle = () => {
        flip(openOrigins, o.origin);
        drawCombined();
      };
      return [el("tr", { class: isOpen ? "opened" : null },
        el("td", { class: "name" }, el("div", { class: "opener" }, el("button", { type: "button", class: "arrow", "data-focus": "origin" + o.origin, "aria-expanded": String(isOpen),
          "aria-controls": isOpen ? id : null, "aria-label": "Rows of " + ORIGIN[o.origin][0], onclick: toggle }),
        el("div", {}, el("div", { class: "title" }, ORIGIN[o.origin][0]), el("div", { class: "sub" }, many(o.runtimes, "Codex", "Codex") + ", in " + many(o.rows.length, "row") + " of the list")))),
        cell(plain(o.procs), true), cell(plain(o.copies), true), cell(gb(o.commit), true), cell(privateText(o), true), cell(usedText(o), true)),
      isOpen ? el("tr", { class: "inside", id }, el("td", { colspan: 6 }, ...originInside(o))) : null].filter(Boolean);
    }))));
  drawRepeated(c);
  again(focused);
}

function drawRepeated(c) {
  $("repeatedName").textContent = "Tools that Codex started (" + many(c.roots, "copy", "copies") + " of " + many(c.helpers.length, "tool") + ")";
  $("repeatedNote").textContent = "A copy is one start of a tool, with the shells and downloaders that it was started through. A tool that waits for its next task uses no processor, " +
    "so no use does not mean that a copy is not needed. Reads and writes are not checked here.";
  table("repeated", [head("Tool or program"), head("Copies", true), head("Processes", true), head("Committed", true), head("Private RAM", true), head("CPU", true),
    head("Copies in " + (c.window_ms === null ? "the last minutes" : "the last " + lastly(c.window_ms))), head("Newest", true), head("Oldest", true)],
  c.helpers.map((h) => el("tr", {},
    el("td", { class: "name" }, el("div", { class: "title" }, h.name), el("div", { class: "sub" }, (h.package ? "" : "No package name is known. ") +
      Object.entries(h.origins).map(([o, n]) => ORIGIN[o][0] + ": " + plain(n)).join(", "))),
    cell(plain(h.copies), true),
    el("td", { class: "r" }, el("span", { class: "num" }, plain(h.procs)), h.launchers ? el("div", { class: "sub" }, plain(h.launchers) + " to start it") : null,
      h.browsers ? el("div", { class: "sub" }, plain(h.browsers) + " for a browser it drives") : null),
    el("td", { class: "r" }, el("span", { class: "num" }, gb(h.commit)), h.launchers ? el("div", { class: "sub" }, gb(h.launcher_commit) + " to start it") : null,
      h.browsers ? el("div", { class: "sub" }, gb(h.browser_commit) + " in the browser") : null),
    cell(helperRam(h), true), cell(pct(h.cpu), true), el("td", {}, activityText(h)), cell(lastTime(h.newest), true), cell(lastTime(h.oldest), true))),
  "Codex runs no tools now.");
}
