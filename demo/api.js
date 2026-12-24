// Answers the page's requests in the demo, in place of agent_resource_monitor/web/api.js. The data
// comes from the tool itself, see build.py. What happens after a click is imitated here, and
// tests/test_demo.py compares that with the answers of the real server.
"use strict";

const sample = (data, clock) => {
  const copy = (value) => JSON.parse(JSON.stringify(value));
  const procs = new Map(data.procs.map(([pid, parent, ram, free, estimated]) => [pid, { pid, parent, ram, free, estimated }]));
  const id = (r) => r.kind + "|" + r.key;
  let rows = copy(data.page.rows);
  const memory = { ...data.page.memory }, view = { ...data.page.view }, settings = copy(data.settings), ended = new Set();
  const number = (key) => settings.numbers.find((s) => s.key === key).value;
  const sum = (items, of) => items.reduce((all, item) => all + (of(item) || 0), 0);

  // Every time is a number this large, and nothing else is. Moved by the age of the sample, they
  // stay as far from the present as they were.
  function moved(value, by) {
    if (typeof value === "number") return value > 1e12 ? value + by : value;
    if (Array.isArray(value)) return value.map((v) => moved(v, by));
    if (value === null || typeof value !== "object") return value;
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, moved(v, by)]));
  }
  const present = (value) => moved(value, Math.round(clock()) - data.page.at_ms);

  // ---------- what can be stopped ----------

  // The never-stop list, compared with the texts that stop.py named for each target.
  function guarded(key) {
    const found = (texts) => texts.some((i) => settings.never_stop.some((w) => data.texts[i].toLowerCase().includes(w.toLowerCase())));
    const [own, below] = data.guard[key];
    return found(own) ? [data.limits.own] : found(below) ? [data.limits.below] : [];
  }

  const goesOn = (others) => others.filter((name) => !ended.has(name) || rows.some((r) => r.label === name));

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
    const row = rows.find((r) => r.tree.some((p) => p.pid === pid));
    if (!row) throw new Error("This process is not running any more.");
    const kept = copy(data.ask[pid]), tree = branch(row, pid);
    return { ...kept, ...figures(tree), page: "demo", tree, others: goesOn(kept.others), problems: [...kept.problems, ...guarded(String(pid))] };
  }

  function shown(row) {
    const out = { ...row, problems: [...row.problems, ...guarded(id(row))] };
    if (out.others) out.others = goesOn(out.others);
    return out;
  }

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
      if (!left.length) {
        ended.add(row.label);
        return [];
      }
      const { free, free_estimated, ...now } = figures(left);
      return [{ ...row, ...now, ...("free" in row ? { free, free_estimated } : {}), ...(row.helpers ? { helpers: helpersLeft(row, gone) } : {}), tree: left }];
    });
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
    return present({ ...data.page, memory, groups, busiest, view, warn_pct: number("warn_commit_pct"), idle_hours: number("idle_hours"), rows: rows.map(shown) });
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
