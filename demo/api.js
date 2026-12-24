// Answers the page's requests in the demo, in place of agent_resource_monitor/web/api.js. The data
// comes from the tool itself, see build.py. What happens after a click is imitated here, and
// tests/test_demo.py compares that with the answers of the real server.
"use strict";

const sample = (data, clock) => {
  const copy = (value) => JSON.parse(JSON.stringify(value));
  const procs = new Map(data.procs.map(([pid, parent, ram, free, estimated]) => [pid, { pid, parent, ram, free, estimated }]));
  const id = (r) => r.kind + "|" + r.key;
  let rows = copy(data.page.rows);
  const memory = { ...data.page.memory }, view = { ...data.page.view }, settings = copy(data.settings);
  const number = (key) => settings.numbers.find((s) => s.key === key).value;
  const sum = (items, of) => items.reduce((all, item) => all + (of(item) || 0), 0);

  // Every time is a number this large, and nothing else is. All are moved by the age of the sample
  // when the demo opens. Only the page's own time goes on after that.
  function moved(value, by) {
    if (typeof value === "number") return value > 1e12 ? value + by : value;
    if (Array.isArray(value)) return value.map((v) => moved(v, by));
    if (value === null || typeof value !== "object") return value;
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, moved(v, by)]));
  }
  const age = Math.round(clock()) - data.page.at_ms;
  const present = (value) => moved(value, age);

  // ---------- what can be stopped ----------

  let kids, rowOf;  // of what is running now
  function look() {
    rowOf = new Map(rows.flatMap((r) => r.tree.map((p) => [p.pid, r])));
    kids = new Map();
    for (const pid of rowOf.keys()) {
      const { parent } = procs.get(pid);
      if (rowOf.has(parent)) kids.set(parent, [...(kids.get(parent) || []), pid]);
    }
  }
  look();

  // Whatever was started from some processes, and does not end with them.
  function started(tree) {
    const inside = new Set(tree.map((p) => p.pid)), seen = new Set(inside), next = [...inside];
    while (next.length) {
      for (const kid of kids.get(next.pop()) || []) {
        if (!seen.has(kid)) next.push(kid);
        seen.add(kid);
      }
    }
    return [...seen].filter((pid) => !inside.has(pid));
  }

  // The never-stop list, compared with what stop.py names for each process.
  function guarded(problems, tree, others) {
    if (data.limits.alone.includes(problems[0])) return [];  // for these the tool gives no second reason
    const words = settings.never_stop.map((w) => w.toLowerCase());
    const found = (pids) => pids.some((pid) => data.says[pid].some((i) => words.some((w) => data.texts[i].toLowerCase().includes(w))));
    return found(tree.map((p) => p.pid)) ? [data.limits.own] : found(others) ? [data.limits.below] : [];
  }

  function goesOn(others) {
    const names = new Map();
    for (const r of new Set(others.map((pid) => rowOf.get(pid)))) {
      if (data.consoles.includes(r.key)) continue;
      const key = (data.apps.includes(r.kind) ? "0" : "1") + r.label;
      names.set(key, (names.get(key) || 0) + 1);
    }
    return [...names].sort(([a], [b]) => (a < b ? -1 : 1)).map(([key, n]) => key.slice(1) + (n > 1 ? " (" + n + ")" : ""));
  }

  function risks(kept, tree, others, row) {
    const here = new Set(tree.map((p) => p.pid));
    const apps = [...new Set(others.map((pid) => rowOf.get(pid)))].filter((r) => data.apps.includes(r.kind) && r !== row);
    const sessions = apps.filter((r) => r.kind === "session").length;
    const names = sessions ? [sessions + " Claude session" + (sessions > 1 ? "s" : "")] : [];
    for (const [kind, name] of [["codex", "Codex"], ["browser", "a browser"], ["claude-desktop", "the Claude app"]]) {
      if (apps.some((r) => r.kind === kind)) names.push(name);
    }
    const text = names.join(" and ") + (names.length === 1 && sessions < 2 ? " was" : " were") + " started from it, and may end too or be left running.";
    return kept.flatMap(({ of, ...r }) => (r.code === "below" ? (names.length ? [{ ...r, text }] : [])
      : of && !of.some((pid) => here.has(pid)) ? [] : [r]));
  }

  function cautions(kept, tree, cpu) {
    const here = new Set(tree.map((p) => p.pid));
    const out = kept.flatMap((c) => {
      if (typeof c === "string") return [c];
      const names = Object.keys(c.of).filter((name) => c.of[name].some((pid) => here.has(pid))).sort((a, b) => (a < b ? -1 : 1));
      return names.length ? [c.text.replace("{}", names.join(", "))] : [];
    });
    return cpu >= 1 ? [...out, data.used.replace("{}", cpu.toFixed(0))] : out;
  }

  // What the page needs to know before something is stopped, from what is running now.
  function judged(kept, tree, cpu, row) {
    const others = started(tree), problems = [...kept.problems, ...guarded(kept.problems, tree, others)];
    return kept.risks ? { problems, risks: risks(kept.risks, tree, others, row), cautions: cautions(kept.cautions, tree, cpu), others: goesOn(others) } : { problems };
  }

  function figures(tree) {
    const of = tree.map((p) => procs.get(p.pid));
    return { commit: sum(tree, (p) => p.commit), ram: sum(of, (p) => p.ram), cpu: Math.min(100, sum(tree, (p) => p.cpu)),
      free: sum(of, (p) => p.free), free_estimated: of.some((p) => p.estimated) };
  }

  // One process with what is below it in the same row, in the order in which the tool lists them.
  function branch(row, pid) {
    const tree = new Map(row.tree.map((p) => [p.pid, p])), out = [];
    const visit = (at, depth) => {
      out.push({ ...tree.get(at), depth });
      data.procs.filter(([kid, parent]) => parent === at && tree.has(kid)).reverse().forEach(([kid]) => visit(kid, depth + 1));
    };
    visit(pid, 0);
    return out;
  }

  function part(pid) {
    const row = rowOf.get(pid);
    if (!row) throw new Error("This process is not running any more.");
    const kept = data.ask[pid], tree = branch(row, pid), now = figures(tree);
    return { ...copy(kept), ...now, ...judged(kept, tree, now.cpu, row), page: "demo", tree };
  }

  const shown = (row) => ({ ...row, ...judged(row, row.tree, row.cpu, row) });

  // ---------- after a stop ----------

  function helpersLeft(row, gone) {
    const of = new Map(data.helpers[id(row)].map(([pid, name, top]) => [pid, { name, top }]));
    for (const p of row.tree) {
      const h = gone.has(p.pid) && of.has(p.pid) && row.helpers.find((x) => x.name === of.get(p.pid).name);
      if (!h) continue;
      h.copies -= of.get(p.pid).top === p.pid ? 1 : 0;
      h.procs -= 1;
      h.commit -= p.commit;
      h.cpu = Math.max(0, h.cpu - (p.cpu || 0));
      h.ram -= procs.get(p.pid).ram;
      h.uss -= procs.get(p.pid).free;
    }
    return row.helpers.filter((h) => h.procs > 0);
  }

  function end(tree) {
    const gone = new Set(tree.map((p) => p.pid)), was = figures(tree);
    rows = rows.flatMap((row) => {
      const left = row.tree.filter((p) => !gone.has(p.pid));
      if (left.length === row.tree.length) return [row];
      if (!left.length) return [];
      const { free, free_estimated, ...now } = figures(left);
      return [{ ...row, ...now, ...("free" in row ? { free, free_estimated } : {}), ...(row.helpers ? { helpers: helpersLeft(row, gone) } : {}), tree: left }];
    });
    look();
    memory.commit_used -= was.commit;
    memory.ram_used -= was.ram;
    return { outcome: "stopped", problems: [], ended: tree.length, free_mb: was.free, commit_mb: was.commit, still_there: 0 };
  }

  function program(tree) {  // the one that uses the most of the processor
    const by = new Map();
    for (const p of tree) by.set(p.name, (by.get(p.name) || 0) + (p.cpu || 0));
    return [...by].reduce((best, one) => (one[1] > best[1] ? one : best))[0];
  }

  function page() {
    const groups = Object.fromEntries(Object.keys(data.page.groups).map((app) => [app, sum(rows.filter((r) => r.app === app), (r) => r.commit)]));
    const busiest = rows.filter((r) => r.cpu).sort((a, b) => b.cpu - a.cpu).slice(0, data.page.busiest.length)
      .map((r) => ({ kind: r.kind, name: r.label, cpu: r.cpu, program: program(r.tree) }));
    const at_ms = Math.round(clock()), out = present({ ...data.page, memory, groups, busiest, view, warn_pct: number("warn_commit_pct"),
      idle_hours: number("idle_hours"), rows: rows.map(shown) });
    return { ...out, at_ms, recorder: { ...out.recorder, last_ms: at_ms - (data.page.at_ms - data.page.recorder.last_ms) } };
  }

  // ---------- the requests ----------

  const refuse = (text) => { throw new Error(text); };

  return {
    page: async () => copy(page()),
    alive: async () => ({}),
    ask: async (_, pid) => present(part(pid)),
    stop: async (_, target) => {
      const row = target.kind === "process" ? null : rows.find((r) => id(r) === id(target));
      if (target.kind !== "process" && !row) return { outcome: "refused", problems: ["It is not running any more."] };
      const now = row ? shown(row) : part(target.pid);
      return now.problems.length ? { outcome: "refused", problems: now.problems } : end(now.tree);
    },
    cancel: async () => ({}),
    view: async (choices) => { Object.assign(view, choices); return {}; },
    history: async (days) => present(data.history[days]),
    lines: async () => present(data.lines),
    settings: async () => copy(settings),
    setting: async (key, value) => {
      const s = settings.numbers.find((n) => n.key === key);
      if (!s || s.command_only) refuse("This setting cannot be changed here.");
      if (!Number.isInteger(value) || value < s.low || value > s.high) refuse(key + " must be a whole number from " + s.low + " to " + s.high + ".");
      s.value = value;
      return copy(settings);
    },
    neverStop: async (add, word, confirm) => {
      const words = settings.never_stop;
      if (!add && confirm !== true) refuse("Removing a word takes a protection away, so it has to be confirmed.");
      if (!add) settings.never_stop = words.filter((w) => w !== word);
      else {
        word = word.trim();
        if (!word || word.length > data.limits.word) refuse("A word needs 1 to " + data.limits.word + " ordinary characters.");
        if (!words.some((w) => w.toLowerCase() === word.toLowerCase())) words.push(word);
      }
      return copy(settings);
    },
  };
};

if (typeof module !== "undefined") module.exports = sample;
