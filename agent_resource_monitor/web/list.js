// Decides which rows the list shows, in what order and under which heading. Nothing here touches
// the page, so tests/list_test.js can run it without a browser.
"use strict";

const list = (() => {
  const HOUR = 3_600_000;
  const ACTIVE_PCT = 0.05;  // the same as in history.py
  const BUSY_PCT = 1;  // from here on, a session that says it is idle has something at work
  const APPS = [["claude", "Claude"], ["codex", "Codex"], ["chatgpt", "ChatGPT"], ["browsers", "Browsers"],
    ["leftovers", "Leftovers"], ["other", "Other"]];
  const APP = Object.fromEntries(APPS);
  const KIND = { "headless-browser": "Browser started by a script", "codex-runtime": "Detached Codex server, launcher not known",
    "mcp-server": "MCP server", "dev-tool": "Developer tool", shell: "Command line" };

  const id = (r) => r.kind + "|" + r.key;
  const parts = (path) => path.split(/[\\/]+/).filter(Boolean);
  const UNNAMED = ["Untitled session", "Forgotten session"];
  const folderName = (path) => (path ? parts(path).pop() || path : "");

  function parentOf(path) {
    const cut = path.replace(/[\\/]+$/, "").replace(/[\\/]+[^\\/]*$/, "");
    return /^[A-Za-z]:$/.test(cut) ? cut + "\\" : cut || path;
  }

  // "long" is idle for at least as many hours as the setting says.
  function state(r, idleHours) {
    if (r.kind !== "session") return "none";
    if (r.status === "idle") return r.idle_ms >= idleHours * HOUR ? "long" : "idle";
    return r.status === "busy" || r.status === "waiting" ? r.status : "unknown";
  }

  // When a row was last active: {at, now, before}, or null if that is not known. `before` means that
  // it did nothing since then, so it was some time earlier. It never means "not in use".
  function active(r, now, used) {
    const at = (time, more) => ({ at: time, now: false, before: false, ...more });
    if (r.kind === "session" && r.status === "busy") return at(now, { now: true });
    const said = r.kind === "session" && ["idle", "waiting"].includes(r.status) && r.status_at_ms;
    if (r.cpu !== null && (said ? r.cpu >= BUSY_PCT : r.cpu > ACTIVE_PCT)) return at(now, { now: true });
    if (said) return at(r.status_at_ms);
    const from = Math.max(r.age_ms === null ? 0 : now - r.age_ms, r.status_at_ms || 0);  // a program of this name may have run before
    // The recorder is stored under the name of the screen. Without a figure now, nobody knows what happened since the last sample.
    if (r.kind === "monitor" || !used || r.cpu === null) return null;
    if (used.last) return at(Math.max(used.last, from));
    // A small program has gaps in its samples, so nobody saw what it did in between.
    return r.kind === "program" ? null : at(Math.max(used.first, from), { before: true });
  }

  // ---------- search ----------

  const terms = (text) => text.toLowerCase().split(/\s+/).filter(Boolean);
  const about = (r) => [r.label, r.folder, APP[r.app], KIND[r.detail], r.usual, r.kind === "session" ? "session" : "",
    UNNAMED.includes(r.label) ? r.key.slice(0, 8) : ""]
    .filter(Boolean).join("\n").toLowerCase();

  // The number of a session, from its beginning. A few of its characters say nothing about it.
  const isId = (r, w) => r.kind === "session" && w.length >= Math.min(8, r.key.length) && r.key.toLowerCase().startsWith(w);

  // Every word has to be found: in what the row says about itself, or else all remaining words in
  // one of its processes. Gives null, or the numbers of the processes that made the row match.
  function match(r, words) {
    if (!words.length) return [];
    const own = about(r);
    const rest = words.filter((w) => !own.includes(w) && !isId(r, w));
    if (!rest.length) return [];
    const hits = r.tree.filter((p) => {
      const text = (p.name + "\n" + p.what).toLowerCase();
      return rest.every((w) => text.includes(w) || String(p.pid) === w);
    }).map((p) => p.pid);
    return hits.length ? hits : null;
  }

  // The processes to show in a row that a search opened: the ones found, and those above them.
  function branch(tree, hits) {
    const wanted = new Set(hits), out = [];
    let above = -1;  // the depth of the parent that the process below still needs
    for (let i = tree.length - 1; i >= 0; i--) {
      const p = tree[i];
      if (wanted.has(p.pid) || p.depth === above) {
        out.push(p);
        above = p.depth - 1;
      }
    }
    return out.reverse();
  }

  // ---------- order and groups ----------

  const SORT = { commit: (r) => r.commit, cpu: (r) => r.cpu, free: (r) => r.free,
    started: (r) => (r.age_ms === null || r.age_ms === undefined ? null : -r.age_ms), active: (r) => (r.active ? r.active.at : null) };

  // An unknown figure is not a zero, so it comes last in both directions.
  function compare(sort) {
    const value = SORT[sort.by];
    return (a, b) => {
      const x = value(a) ?? null, y = value(b) ?? null;
      if (x === null || y === null) return (x === null) - (y === null) || b.commit - a.commit || id(a).localeCompare(id(b));
      return (sort.down ? y - x : x - y) || id(a).localeCompare(id(b));
    };
  }

  function groupOf(r, by, idleHours) {
    if (by === "app") return [r.app, APP[r.app], ""];
    if (r.kind !== "session") return ["", "Not a session", ""];
    if (by === "state") {
      const s = state(r, idleHours);
      return [s, { long: "Idle over " + idleHours + " h", idle: "Idle", busy: "Working", waiting: "Waiting for you", unknown: "Status not known" }[s], ""];
    }
    if (!r.folder) return ["?", "Folder not known", ""];
    const path = by === "parent" ? parentOf(r.folder) : r.folder;
    return ["/" + parts(path).join("/").toLowerCase(), folderName(path), path];
  }

  // The folders of the running sessions, the one with the most memory first.
  function folders(rows) {
    const found = new Map();
    for (const r of rows) {
      if (r.kind !== "session") continue;
      const [key, name, path] = groupOf(r, "folder", 0);
      if (!found.has(key)) found.set(key, { key, name, path, commit: 0, sessions: 0 });
      const f = found.get(key);
      f.commit += r.commit;
      f.sessions++;
    }
    const all = [...found.values()], names = all.map((f) => f.name);
    // Two folders of one name also show the folder they are in.
    for (const f of all) if (f.path && names.filter((n) => n === f.name).length > 1) f.name = parts(f.path).slice(-2).join("\\");
    return all.sort((a, b) => b.commit - a.commit || a.key.localeCompare(b.key));
  }

  // What to draw. `view` holds app, state and group, as they are stored, and the key of a folder,
  // which never is. Gives the groups with their rows, how many rows there are and are shown, and
  // how many each app filter would show. `held` is what placed() gave for the last drawing: each
  // row then stays where it was, also in its group, and new rows come last.
  function arrange(rows, view, search, sort, idleHours, held) {
    const words = terms(search), counts = { all: 0 }, shown = [];
    for (const [app] of APPS) counts[app] = 0;
    for (const r of rows) {
      if (view.state !== "any" && state(r, idleHours) !== view.state) continue;
      if (view.folder && (r.kind !== "session" || groupOf(r, "folder", idleHours)[0] !== view.folder)) continue;
      const hits = match(r, words);
      if (!hits) continue;
      counts.all++;
      counts[r.app]++;
      if (view.app === "all" || view.app === r.app) shown.push({ row: r, hits });
    }
    const order = compare(sort), groups = new Map();
    const place = held && new Map(held.map((h, i) => [h.id, { ...h, i }]));
    const at = (item) => place.get(id(item.row))?.i ?? held.length;
    shown.sort((a, b) => (held && at(a) - at(b)) || order(a.row, b.row));
    for (const item of shown) {
      const [key, name, path] = view.group === "none" ? ["", "", ""]
        : !held ? groupOf(item.row, view.group, idleHours)
        : place.get(id(item.row))?.group ?? ["+new", "New since the list was sorted", ""];
      if (!groups.has(key)) groups.set(key, { key, name, path, commit: 0, items: [] });
      const g = groups.get(key);
      g.items.push(item);
      g.commit += item.row.commit;
    }
    const all = [...groups.values()];
    if (!held) all.sort((a, b) => b.commit - a.commit || a.key.localeCompare(b.key));
    return { groups: all, shown: shown.length, total: rows.length, counts };
  }

  // ---------- what a stop would need ----------

  const ENOUGH = 0.8;  // a column shows its largest rows up to this share of the whole,
  const FEW = 8;       // and never more than this many
  const LANES = ["one", "two", "never"];
  // The server decided it. A row that can never be stopped comes without risks.
  const laneOf = (r) => (r.problems.length ? "never" : r.risks.length ? "two" : "one");

  // ---------- several rows at once ----------

  // Idle sessions and leftovers without a risk can be stopped together. The server checks the same again.
  const canTick = (r) => (r.kind === "session" || r.kind === "leftover") && laneOf(r) === "one";

  // What a tick remembers of its row, to notice later that it is not the same any more.
  const tickOf = (r) => ({ name: r.label, kind: r.kind, pid: r.tree[0].pid, status_at_ms: r.status_at_ms });

  // The rows that the box above the list ticks. One with a warning needs a tick of its own, and one in a
  // closed group is not on the screen.
  const plainRows = (groups, closed) => groups.filter((g) => !closed(g)).flatMap((g) => g.items.map((item) => item.row)).filter((r) => canTick(r) && !r.cautions.length);

  function lostWhy(was, r) {
    if (!r) return was.kind === "leftover" ? "It is gone, or is in use again." : "It has ended.";
    if (r.tree[0].pid !== was.pid) return "It was restarted.";
    if (r.problems.length) return r.problems[0];
    if (r.risks.some((risk) => risk.code === "working")) return "It is at work, or waits for an answer.";
    if (r.risks.length) return "Stopping it could lose work now, so it has to be stopped by itself.";
    return r.status_at_ms !== was.status_at_ms ? "It has worked since." : "";
  }

  // The ticks that are still right for these rows, and why the others are not. No tick is ever added.
  function keepTicks(ticks, rows) {
    const now = new Map(rows.map((r) => [id(r), r])), kept = new Map(), lost = [];
    for (const [key, was] of ticks) {
      const why = lostWhy(was, now.get(key));
      if (why) lost.push({ name: was.name, why });
      else kept.set(key, was);
    }
    return { kept, lost };
  }

  // What the ticked rows come to. `shown` holds the IDs of the rows that stand in the list now.
  function tickSums(ticks, rows, shown) {
    const some = rows.filter((r) => ticks.has(id(r)));
    return { count: some.length, free: some.reduce((sum, r) => sum + (r.free || 0), 0), free_estimated: some.some((r) => r.free_estimated),
      commit: some.reduce((sum, r) => sum + r.commit, 0), hidden: some.filter((r) => !shown.has(id(r))).length };
  }

  // A warning must not drown among many rows, so those with one come first.
  const askOrder = (rows) => [...rows.filter((r) => r.cautions.length), ...rows.filter((r) => !r.cautions.length)];

  // What tells a row apart from the others of the list that read the same, or "".
  function told(r, rows) {
    const same = rows.filter((o) => o.kind === r.kind && o.label === r.label && (o.folder || "") === (r.folder || "")).length > 1;
    if (r.kind === "session") return same || UNNAMED.includes(r.label) ? "session " + r.key.slice(0, 8) : "";
    return same ? "number " + r.tree[0].pid : "";
  }

  // A row adds up its processes, and comes to 0 when no figure of any of them is known.
  const cpuUnknown = (r) => r.cpu === null || r.tree.every((p) => p.cpu === null);

  // The rows by what a stop would need: one yes, a second one, or never. Each column has its few largest
  // rows and the rest. Rows without a figure, or with 0, are in neither. `held` is what lanesPlaced()
  // gave for the last drawing: what was shown then stays where it was, and nothing new is shown.
  function lanes(rows, by, held) {
    const order = compare({ by, down: true }), value = SORT[by], was = new Map((held || []).map((h, i) => [h.lane + "|" + h.id, { ...h, i }]));
    return LANES.map((lane) => {
      const before = (r) => was.get(lane + "|" + id(r)), at = (r) => before(r)?.i ?? was.size;
      const all = rows.filter((r) => laneOf(r) === lane && value(r) > 0).sort((a, b) => at(a) - at(b) || order(a, b));
      const total = all.reduce((sum, r) => sum + value(r), 0);
      let sum = 0;
      const few = all.filter((r, i) => {
        if (held) return Boolean(before(r)?.few);
        const wanted = i < FEW && sum < ENOUGH * total;
        sum += value(r);
        return wanted;
      });
      return { lane, total, few, rest: all.filter((r) => !few.includes(r)) };
    });
  }

  const lanesPlaced = (now) => now.flatMap((l) => [...l.few.map((r) => ({ id: id(r), lane: l.lane, few: true })), ...l.rest.map((r) => ({ id: id(r), lane: l.lane, few: false }))]);

  // The name of the program that uses the most of the processor among some processes.
  function mostly(tree) {
    const by = new Map();
    for (const p of tree) by.set(p.name, (by.get(p.name) || 0) + (p.cpu || 0));
    return [...by].reduce((best, one) => (one[1] > best[1] ? one : best))[0];
  }

  // Where each row stands now, to keep it there.
  const placed = (groups) => groups.flatMap((g) => g.items.map((item) => ({ id: id(item.row), group: [g.key, g.name, g.path] })));

  return { APPS, KIND, id, folderName, state, active, folders, arrange, placed, laneOf, lanes, lanesPlaced, cpuUnknown, mostly, branch, UNNAMED,
    canTick, tickOf, plainRows, keepTicks, tickSums, askOrder, told };
})();

if (typeof module !== "undefined") module.exports = list;
