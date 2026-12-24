// Decides which rows the list shows, in what order and under which heading. Nothing here touches
// the page, so tests/list_test.js can run it without a browser.
"use strict";

const list = (() => {
  const HOUR = 3_600_000;
  const APPS = [["claude", "Claude"], ["codex", "Codex"], ["chatgpt", "ChatGPT"], ["browsers", "Browsers"],
    ["leftovers", "Leftovers"], ["other", "Other"]];
  const APP = Object.fromEntries(APPS);
  const KIND = { "headless-browser": "Browser started by a script", "codex-runtime": "Codex plugin runtime",
    "mcp-server": "MCP server", "dev-tool": "Developer tool", shell: "Command line" };

  const id = (r) => r.kind + "|" + r.key;
  const parts = (path) => path.split(/[\\/]+/).filter(Boolean);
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

  // ---------- search ----------

  const terms = (text) => text.toLowerCase().split(/\s+/).filter(Boolean);
  const about = (r) => [r.label, r.folder, APP[r.app], KIND[r.detail], r.kind === "session" ? "session " + r.key : ""]
    .filter(Boolean).join("\n").toLowerCase();

  // Every word has to be found: in what the row says about itself, or else all remaining words in
  // one of its processes. Gives null, or the numbers of the processes that made the row match.
  function match(r, words) {
    if (!words.length) return [];
    const own = about(r);
    const rest = words.filter((w) => !own.includes(w));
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

  const SORT = { commit: (r) => r.commit, cpu: (r) => r.cpu, idle: (r) => r.idle_ms, free: (r) => r.free };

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

  // What to draw. `view` holds app, state and group, as they are stored. Gives the groups with
  // their rows, how many rows there are and are shown, and how many each app filter would show.
  // `held` is the order to keep, as a list of row IDs. New rows then come last.
  function arrange(rows, view, search, sort, idleHours, held) {
    const words = terms(search), counts = { all: 0 }, shown = [];
    for (const [app] of APPS) counts[app] = 0;
    for (const r of rows) {
      if (view.state !== "any" && state(r, idleHours) !== view.state) continue;
      const hits = match(r, words);
      if (!hits) continue;
      counts.all++;
      counts[r.app]++;
      if (view.app === "all" || view.app === r.app) shown.push({ row: r, hits });
    }
    const order = compare(sort), groups = new Map();
    const place = held && new Map(held.map((key, i) => [key, i]));
    const at = (item) => place.get(id(item.row)) ?? held.length;
    shown.sort((a, b) => (held && at(a) - at(b)) || order(a.row, b.row));
    for (const item of shown) {
      const [key, name, path] = view.group === "none" ? ["", "", ""] : groupOf(item.row, view.group, idleHours);
      if (!groups.has(key)) groups.set(key, { key, name, path, commit: 0, items: [] });
      const g = groups.get(key);
      g.items.push(item);
      g.commit += item.row.commit;
    }
    const all = [...groups.values()];
    if (!held) all.sort((a, b) => b.commit - a.commit || a.key.localeCompare(b.key));
    return { groups: all,
      shown: shown.length, total: rows.length, counts };
  }

  return { APPS, KIND, id, folderName, state, arrange, branch };
})();

if (typeof module !== "undefined") module.exports = list;
