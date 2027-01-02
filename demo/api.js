// Answers the page's requests in the demo, in place of agent_resource_monitor/web/api.js. The data
// comes from the tool itself, see build.py. What happens after a click is imitated here, and
// tests/test_demo.py compares that with the answers of the real server.
"use strict";

// `pause`: how long each row of a series takes, in milliseconds, so that a person can see it go on.
const sample = (data, clock, pause = 0) => {
  const copy = (value) => JSON.parse(JSON.stringify(value));
  const procs = new Map(data.procs.map(([pid, parent, ram, free, estimated, start, state]) => [pid, { pid, parent, ram, free, estimated, start, state }]));
  const id = (r) => r.kind + "|" + r.key;
  let rows = copy(data.page.rows);
  let together = data.page.combined;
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

  // The kinds of helpers among some processes, as origins.py adds them up. `some` holds
  // [pid, name, first process of its copy, what it does there, whether the name is a package].
  function helperRows(some, tree) {
    const names = new Map();
    for (const one of some) if (tree.has(one[0])) names.set(one[1], [...(names.get(one[1]) || []), one]);
    return [...names].map(([name, of]) => {
      const all = of.map(([pid]) => tree.get(pid)), info = of.map(([pid]) => procs.get(pid)), copies = new Map();
      for (const [pid, , top] of of) copies.set(top, [...(copies.get(top) || []), pid]);
      const starts = [...copies].map(([top, pids]) => procs.get(top || pids[0]).start).filter(Boolean);
      const states = [...copies.values()].map((pids) => pids.map((pid) => procs.get(pid).state))
        .map((s) => (s.includes("active") ? "active" : s.every((x) => x === "quiet") ? "quiet" : "unknown"));
      const part = (what) => of.filter((one) => one[3] === what).map(([pid]) => tree.get(pid));
      return { name, copies: copies.size, procs: of.length, ram: sum(info, (p) => p.ram), commit: sum(all, (p) => p.commit), uss: sum(info, (p) => p.free),
        uss_estimated: sum(info, (p) => p.estimated), cpu: Math.min(100, sum(all, (p) => p.cpu)), oldest: Math.min(...starts), newest: Math.max(...starts),
        package: of[0][4] === 1, launchers: part("launcher").length, browsers: part("browser").length,
        launcher_commit: sum(part("launcher"), (p) => p.commit), browser_commit: sum(part("browser"), (p) => p.commit),
        active: states.filter((s) => s === "active").length, quiet: states.filter((s) => s === "quiet").length, unknown: states.filter((s) => s === "unknown").length };
    });
  }

  // ChatGPT and Codex together, from what is running now.
  function combined() {
    const tree = new Map(rows.flatMap((r) => r.tree.map((p) => [p.pid, p])));
    const members = data.together.filter(([pid, , , , , , , runtime]) => tree.has(pid) && tree.has(runtime));
    const asked = (pid) => "free" in rowOf.get(pid);  // private RAM is read for these rows only
    const add = (some) => {
      const all = some.map(([pid]) => tree.get(pid)), known = some.filter(([pid]) => asked(pid)).map(([pid]) => procs.get(pid));
      return { procs: some.length, commit: sum(all, (p) => p.commit), ws: sum(some, ([pid]) => procs.get(pid).ram),
        private: sum(known.filter((p) => !p.estimated), (p) => p.free), private_estimated: sum(known.filter((p) => p.estimated), (p) => p.free),
        measured: known.filter((p) => !p.estimated).length, estimated: known.filter((p) => p.estimated).length,
        cpu: Math.min(100, sum(all, (p) => p.cpu)), cpu_known: all.filter((p) => p.cpu !== null).length };
    };
    const named = (some) => new Set(some.filter((one) => one[4]).map((one) => one[2])).size;
    const by = (some, key) => some.reduce((all, one) => all.set(key(one), [...(all.get(key(one)) || []), one]), new Map());
    const runtimes = data.runtimes.filter(([pid]) => tree.has(pid));
    const origins = data.origins.filter((o) => members.some((one) => one[5] === o)).map((origin) => {
      const some = members.filter((one) => one[5] === origin), mine = runtimes.filter((r) => r[1] === origin);
      return { origin, ...add(some), copies: named(some), runtimes: mine.length, servers: mine.filter((r) => tree.has(r[2])).length,
        parts: data.roles.map((role) => [role, some.filter((one) => one[6] === role)]).filter(([, of]) => of.length)
          .map(([role, of]) => ({ role, procs: of.length, commit: sum(of, ([pid]) => tree.get(pid).commit) })),
        rows: [...by(some, ([pid]) => rowOf.get(pid))].map(([row, of]) => ({ kind: row.kind, key: row.key, of: row.tree.length, copies: named(of), ...add(of) }))
          .sort((a, b) => b.commit - a.commit),
        opened: [...new Set(Object.keys(data.opened).filter((pid) => data.opened[pid] === origin && tree.has(Number(pid)) && tree.has(procs.get(Number(pid)).parent)).map((pid) => tree.get(Number(pid)).name))].sort() };
    });
    const helpers = members.filter((one) => one[6] === "helper"), tops = new Map(helpers.map((one) => [one[2], one]));
    return { ...add(members), copies: named(members), roots: tops.size, runtimes: runtimes.length, window_ms: data.page.combined.window_ms, origins,
      helpers: helperRows(helpers, tree).map((h) => ({ ...h, origins: Object.fromEntries([...by([...tops.values()].filter((one) => one[1] === h.name), (one) => one[5])]
        .map(([o, of]) => [o, of.length])) })).sort((a, b) => b.commit - a.commit) };
  }

  function end(tree) {
    const gone = new Set(tree.map((p) => p.pid)), was = figures(tree);
    rows = rows.flatMap((row) => {
      const left = row.tree.filter((p) => !gone.has(p.pid));
      if (left.length === row.tree.length) return [row];
      if (!left.length) return [];
      const { free, free_estimated, ...now } = figures(left);
      return [{ ...row, ...now, ...("free" in row ? { free, free_estimated } : {}), tree: left }];
    });
    look();
    for (const row of rows) {
      const some = row.helpers && helperRows(data.helpers[id(row)], new Map(row.tree.map((p) => [p.pid, p])));
      if (some && some.length) row.helpers = some;
      else delete row.helpers;
    }
    together = combined();
    memory.commit_used -= was.commit;
    memory.ram_used -= was.ram;
    return { outcome: "stopped", problems: [], ended: tree.length, free_mb: was.free, commit_mb: was.commit, still_there: 0 };
  }

  // The jobs in the project of a server of the Codex plugin. Only a setting shows it, as in the tool.
  function jobsOf(origin) {
    if (!number("codex_jobs")) return null;
    return data.jobs.filter(([pid, of]) => of === origin && rowOf.has(pid)).map(([, , kind, key, server]) => ({ kind, key, ...server,
      jobs: server.jobs.map(({ session, ...job }) => ({ ...job, live: rows.some((r) => r.kind === "session" && r.key === session) })) }));
  }

  function page() {
    const groups = Object.fromEntries(Object.keys(data.page.groups).map((app) => [app, sum(rows.filter((r) => r.app === app), (r) => r.commit)]));
    const at_ms = Math.round(clock()), out = present({ ...data.page, memory, groups, view, warn_pct: number("warn_commit_pct"),
      idle_hours: number("idle_hours"), rows: rows.map(shown),
      combined: { ...together, origins: together.origins.map((o) => ({ ...o, jobs: jobsOf(o.origin) })) } });
    return { ...out, at_ms, recorder: { ...out.recorder, last_ms: at_ms - (data.page.at_ms - data.page.recorder.last_ms) } };
  }

  // What the programs of a row are, each once, from what is running now.
  function described(row) {
    const found = new Map();
    for (const { pid } of row.tree) found.set(data.program_of[pid], [...(found.get(data.program_of[pid]) || []), pid]);
    return { programs: [...found].map(([i, pids]) => ({ ...data.programs[i], pids })) };
  }

  // The recording is always the same one. Its seconds appear one after the other.
  const took = { id: 0, state: "none", begun: 0 };
  function recorded() {
    const { result, ...of } = present(data.recording), none = { ...of, id: took.id, state: took.state, covered_s: 0, last: null, result: null };
    if (took.state === "running" && clock() - took.begun >= 1000 * of.covered_s) took.state = "done";
    if (took.state === "done") return clock() - took.begun > 1000 * (of.covered_s + of.kept_s) ? { ...none, state: (took.state = "none") } : { ...of, id: took.id, result };
    if (took.state !== "running") return none;
    const seen = [];
    let s = 0;
    for (const step of result.steps) if ((s += step.s) <= (clock() - took.begun) / 1000) seen.push(step);
    return { ...none, covered_s: sum(seen, (step) => step.s), last: seen[seen.length - 1] || null };
  }

  // ---------- several rows with one confirmation ----------

  const questions = new Map();  // {number: whether what is left was called off}
  let asked = 0;

  async function series(question, some, say, ending) {
    if (!questions.has(question)) throw Object.assign(new Error(data.several.too_old), { refused: true });
    const lines = [], tell = (line) => {
      lines.push(line);
      if (say) say(line);
    };
    let n = 0, why = null;
    for (; n < some.length; n++) {
      why = ending?.signal.aborted ? "page-closed" : questions.get(question) ? "called-off" : null;
      if (why) break;
      tell({ row: n, begins: true });
      if (pause) await new Promise((done) => { setTimeout(done, pause); });
      const row = rows.find((r) => id(r) === id(some[n])), now = row && shown(row);
      const problems = !row ? ["It is not running any more."] : now.problems.length ? now.problems : now.risks.map((r) => r.text);  // nobody was asked about a risk
      tell({ row: n, ...(problems.length ? { outcome: "refused", problems } : end(now.tree)) });
    }
    questions.delete(question);
    tell({ end: why, text: why ? data.several.ends[why] : "", left: some.map((_, i) => i).slice(n), logged: true });
    return lines;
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
    askSeveral: async (_, some) => {
      const found = some.map((t) => rows.find((r) => id(r) === id(t)));
      if (found.some((r) => !r)) refuse(data.several.too_old);
      if (!found.every((r) => ["session", "leftover"].includes(r.kind) && !(shown(r).risks || []).length)) refuse(data.several.risky);
      questions.set("several-" + ++asked, false);
      return { question: "several-" + asked };
    },
    cancelSeveral: async (question) => { questions.delete(question); return {}; },
    callOff: async (question) => { if (questions.has(question)) questions.set(question, true); return {}; },
    stopSeveral: series,
    view: async (choices) => { Object.assign(view, choices); return {}; },
    history: async (days) => present(data.history[days]),
    lines: async () => present(data.lines),
    recording: async () => recorded(),
    record: async (what) => {
      if (what === "start" && recorded().state !== "running") Object.assign(took, { id: took.id + 1, state: "running", begun: clock() });
      if (what === "cancel" && recorded().state === "running") took.state = "cancelled";
      return recorded();
    },
    open: async () => refuse(data.opens_nothing),
    describe: async (_, target) => copy(described(rows.find((r) => id(r) === id(target)) || refuse("This page did not show it."))),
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
