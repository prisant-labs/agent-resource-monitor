// Tests for web/list.js. tests/test_list.py runs this file with Node.
"use strict";

const assert = require("node:assert/strict");
const list = require("../agent_resource_monitor/web/list.js");

const HOUR = 3_600_000;
const p = (pid, name, depth = 0, what = "") => ({ pid, name, what, depth, commit: 1, cpu: null });
const row = (kind, key, label, app, commit, more) => ({ kind, key, label, detail: null, app, commit, ram: 1, cpu: null, tree: [p(1, "a.exe")], ...more });
const session = (key, label, commit, more) => row("session", key, label, "claude", commit,
  { folder: "C:\\work\\alpha", status: "idle", idle_ms: HOUR, free: 5, tree: [p(10, "claude.exe"), p(11, "node.exe", 1, "@playwright/mcp"), p(12, "firefox.exe", 2), p(13, "cmd.exe", 1)], ...more });

const ROWS = [
  session("s1", "Fix the parser", 300),
  session("s2", "Old work", 200, { idle_ms: 30 * HOUR, folder: "c:/WORK/alpha/", cpu: 4, tree: [p(20, "claude.exe")] }),
  session("s3", "Busy one", 100, { status: "busy", idle_ms: null, folder: "C:\\work\\beta", cpu: 9, tree: [p(30, "claude.exe")] }),
  session("s4", "Asks", 90, { status: "waiting", idle_ms: null, folder: null, tree: [p(40, "claude.exe")] }),
  session("s5", "No status", 80, { status: null, idle_ms: null, folder: "D:\\", tree: [p(50, "claude.exe")] }),
  row("codex", "600-1", "Codex", "codex", 500, { tree: [p(600, "codex.exe"), p(601, "node.exe", 1, "@playwright/mcp")] }),
  row("program", "chatgpt.exe", "chatgpt.exe", "chatgpt", 400, { tree: [p(700, "chatgpt.exe")] }),
  row("browser", "firefox.exe", "Firefox", "browsers", 350, { cpu: 0, tree: [p(800, "firefox.exe"), p(801, "firefox.exe")] }),
  row("leftover", "900-1", "node.exe  mcp-server-x", "leftovers", 50, { detail: "mcp-server", free: 2, tree: [p(900, "node.exe", 0, "mcp-server-x")] }),
  row("monitor", "", "This monitor", "other", 40),
];
const ALL = { app: "all", state: "any", group: "none" };
const look = (view, search = "", sort = { by: "commit", down: true }) => list.arrange(ROWS, { ...ALL, ...view }, search, sort, 24);
const keys = (r) => r.groups.flatMap((g) => g.items.map((i) => i.row.key));

const stopRow = (key, commit, problems, risks, cpu = null) => row("program", key, key, "other", commit, { problems, cpu, ...(problems.length ? {} : { risks }) });
const STOPS = [stopRow("d", 5, [], []), stopRow("a", 50, [], [], 0), stopRow("b", 35, [], []), stopRow("c", 10, [], [], 2),
  stopRow("e", 70, [], [{ code: "unsaved" }], 7), stopRow("f", 40, ["It is part of Windows."])];

const tests = {
  "everything is shown, the largest first"() {
    const r = look({});
    assert.deepEqual([r.shown, r.total, r.groups.length], [10, 10, 1]);
    assert.deepEqual(keys(r), ["600-1", "chatgpt.exe", "firefox.exe", "s1", "s2", "s3", "s4", "s5", "900-1", ""]);
  },
  "each row counts for one app, and the counts follow the search and the state but not the chosen app"() {
    const sum = (c) => list.APPS.reduce((n, [app]) => n + c[app], 0);
    assert.deepEqual(look({}).counts, { all: 10, claude: 5, codex: 1, chatgpt: 1, browsers: 1, leftovers: 1, other: 1 });
    const r = look({ app: "codex" }, "playwright");
    assert.deepEqual([r.shown, r.counts.all, r.counts.claude, r.counts.codex, sum(r.counts)], [1, 2, 1, 1, 2]);
    assert.deepEqual(look({ state: "busy" }).counts, { all: 1, claude: 1, codex: 0, chatgpt: 0, browsers: 0, leftovers: 0, other: 0 });
  },
  "a state holds sessions only"() {
    assert.deepEqual(keys(look({ state: "long" })), ["s2"]);
    assert.deepEqual(keys(look({ state: "busy" })), ["s3"]);
    assert.deepEqual(keys(look({ state: "waiting" })), ["s4"]);
    assert.equal(look({ state: "long", app: "browsers" }).shown, 0);
    const edge = session("e", "Edge", 1, { idle_ms: 24 * HOUR });
    assert.deepEqual([list.state(edge, 24), list.state({ ...edge, idle_ms: 24 * HOUR - 1 }, 24), list.state({ ...edge, idle_ms: null }, 24)], ["long", "idle", "idle"]);
  },
  "search finds titles, folders, programs, packages, kinds and process numbers"() {
    for (const [text, expected] of [["PARSER", ["s1"]], ["beta", ["s3"]], ["chatgpt", ["chatgpt.exe"]], ["playwright", ["600-1", "s1"]],
      ["mcp server", ["900-1"]], ["801", ["firefox.exe"]], ["80", []], ["session s2", ["s2"]], ["  ", keys(look({}))], ["zzz", []], ["[", []]]) {
      assert.deepEqual(keys(look({}, text)), expected, text);
    }
  },
  "a row that matches only through a process says which one"() {
    const r = look({}, "firefox");
    assert.deepEqual(r.groups[0].items.map((i) => [i.row.key, i.hits]), [["firefox.exe", []], ["s1", [12]]]);
    assert.deepEqual(look({}, "parser firefox").groups[0].items.map((i) => [i.row.key, i.hits]), [["s1", [12]]]);
    assert.equal(look({}, "firefox cmd").shown, 0, "two words of one search must be in the same process");
  },
  "a row opened by a search shows what was found and the processes above it"() {
    const pids = (hits) => list.branch(ROWS[0].tree, hits).map((x) => x.pid);
    assert.deepEqual([pids([12]), pids([13]), pids([10]), pids([11, 13])], [[10, 11, 12], [10, 13], [10], [10, 11, 13]]);
    assert.deepEqual(list.branch(ROWS[7].tree, [801]).map((x) => x.pid), [801]);
    const two = [p(1, "a"), p(2, "b", 1), p(3, "c"), p(4, "d", 1), p(5, "e", 2), p(6, "f", 1)];
    assert.deepEqual(list.branch(two, [2, 5]).map((x) => x.pid), [1, 2, 3, 4, 5]);
  },
  "folders are one group however they are written, and other rows have a group of their own"() {
    const names = (r) => r.groups.map((g) => [g.name, g.path, g.items.length]);
    assert.deepEqual(names(look({ group: "folder" })), [["Not a session", "", 5], ["alpha", "C:\\work\\alpha", 2], ["beta", "C:\\work\\beta", 1],
      ["Folder not known", "", 1], ["D:", "D:\\", 1]]);
    assert.deepEqual(names(look({ group: "parent", app: "claude" })), [["work", "C:\\work", 3], ["Folder not known", "", 1], ["D:", "D:\\", 1]]);
    assert.deepEqual(names(look({ group: "state", app: "claude" })).map((g) => g[0]), ["Idle", "Idle over 24 h", "Working", "Waiting for you", "Status not known"]);
    assert.deepEqual(look({ group: "app" }).groups.map((g) => [g.name, g.commit]), [["Claude", 770], ["Codex", 500], ["ChatGPT", 400], ["Browsers", 350], ["Leftovers", 50], ["Other", 40]]);
    const parent = (folder) => list.arrange([session("x", "x", 1, { folder })], { ...ALL, group: "parent" }, "", { by: "commit", down: true }, 24).groups[0].path;
    assert.deepEqual(["C:\\a", "C:\\", "/home/x/", "\\\\nas\\share\\x"].map(parent), ["C:\\", "C:\\", "/home", "\\\\nas\\share"]);
  },
  "a figure that is not known comes last in both directions"() {
    for (const down of [true, false]) {
      const cpu = look({}, "", { by: "cpu", down }).groups[0].items.map((i) => i.row.cpu);
      assert.deepEqual(cpu.slice(0, 3), down ? [9, 4, 0] : [0, 4, 9]);
      assert.ok(cpu.slice(3).every((v) => v === null));
    }
    const some = [row("program", "new", "new", "other", 1, { age_ms: 5, active: { at: 900 } }), row("program", "old", "old", "other", 2, { age_ms: 50, active: { at: 100 } }),
      row("program", "none", "none", "other", 3, { age_ms: null, active: null })];
    for (const by of ["started", "active"]) {
      const sorted = (down) => keys(list.arrange(some, ALL, "", { by, down }, 24));
      assert.deepEqual([sorted(true), sorted(false)], [["new", "old", "none"], ["old", "new", "none"]], by);
    }
    assert.deepEqual(keys(look({}, "", { by: "free", down: false }))[0], "900-1");
  },
  "when a row was last active, and what is not known"() {
    const now = 1_000_000, at = (r, used) => { const a = list.active({ age_ms: 500_000, ...r }, now, used); return a && [a.at, a.now, a.before]; };
    const [s1, , busy, asks, none] = ROWS, program = { ...ROWS[6], cpu: 0 }, leftover = { ...ROWS[8], cpu: 0 }, monitor = ROWS[9], used = { last: 700_000, first: 600_000 };
    assert.deepEqual(at({ ...busy, status_at_ms: 5 }, used), [now, true, false], "its status changed when the work began");
    assert.deepEqual([at({ ...s1, status_at_ms: 5, cpu: 0.9 }, used), at({ ...asks, status_at_ms: 6 }, used)], [[5, false, false], [6, false, false]]);
    assert.deepEqual(at({ ...s1, status_at_ms: 5, cpu: 1 }, used), [now, true, false], "idle, but something in it is at work");
    const calm = { ...none, cpu: 0 };
    assert.deepEqual([at({ ...calm, status_at_ms: 7 }, used), at({ ...calm, status_at_ms: 800_000 }, used), at(calm, used), at(calm)],
      [[700_000, false, false], [800_000, false, false], [700_000, false, false], null], "the later of the two");
    assert.deepEqual([at({ ...leftover, cpu: 0.06 }, used), at({ ...leftover, cpu: 0.05 }, used), at({ ...leftover, cpu: null }, used)], [[now, true, false], [700_000, false, false], null]);
    assert.deepEqual(at({ ...program, age_ms: 100_000 }, used), [900_000, false, false], "an earlier program of this name does not count");
    const quiet = { last: null, first: 600_000 };
    assert.deepEqual([at(leftover, quiet), at(program, quiet), at(leftover), at({ ...monitor, cpu: 0 }, used)], [[600_000, false, true], null, null, null]);
    assert.deepEqual(at({ ...leftover, age_ms: 100_000 }, quiet), [900_000, false, true], "not longer than it runs");
  },
  "a folder can be chosen, and holds its sessions only"() {
    const found = list.folders(ROWS);
    assert.deepEqual(found.map((f) => [f.name, f.commit, f.sessions]), [["alpha", 500, 2], ["beta", 100, 1], ["Folder not known", 90, 1], ["D:", 80, 1]]);
    const r = look({ folder: found[0].key });
    assert.deepEqual([keys(r), r.total, r.counts.all, r.counts.claude], [["s1", "s2"], 10, 2, 2]);
    assert.deepEqual(keys(look({ folder: found[0].key, state: "long" })), ["s2"]);
    assert.equal(look({ folder: "/gone" }).shown, 0);
  },
  "folders of one name show where they are"() {
    const at = (folder) => ({ ...ROWS.find((r) => r.kind === "session"), folder, commit: 1 });
    assert.deepEqual(list.folders([at("E:\\a\\api"), at("E:\\b\\api"), at("E:\\b\\web")]).map((f) => f.name).sort(), ["a\\api", "b\\api", "web"]);
  },
  "a held order stays, and new rows come last"() {
    const held = ["session|s3", "gone|x", "browser|firefox.exe", "session|s1"].map((id) => ({ id, group: ["", "", ""] }));
    const now = list.arrange(ROWS, ALL, "", { by: "commit", down: true }, 24, held);
    assert.deepEqual(keys(now).slice(0, 5), ["s3", "firefox.exe", "s1", "600-1", "chatgpt.exe"]);
  },
  "a row that changes keeps its place in its group, so that no Stop button moves"() {
    const drawn = (r) => r.groups.flatMap((g) => [g.name, ...g.items.map((i) => i.row.key)]);
    const by = { by: "commit", down: true }, view = { ...ALL, group: "state" };
    const before = look({ group: "state" }), held = list.placed(before.groups);
    const later = ROWS.map((r) => (r.key === "s1" ? { ...r, status: "busy", commit: 9999 } : r.key === "s3" ? { ...r, status: "idle", commit: 0 } : r));
    assert.notDeepEqual(drawn(list.arrange(later, view, "", by, 24)), drawn(before), "sorted again, they move");
    assert.deepEqual(drawn(list.arrange(later, view, "", by, 24, held)), drawn(before));
    const more = list.arrange([session("s9", "New", 5000), ...later], view, "", by, 24, held);
    assert.deepEqual(drawn(more), [...drawn(before), "New since the list was sorted", "s9"]);
    assert.deepEqual(drawn(list.arrange([session("s9", "New", 5000), ...later], view, "", by, 24, list.placed(more.groups))), drawn(more), "also the next time");
  },
  "a session is found by the beginning of its number, and not by chance"() {
    const id = "7f3a4242-0000-4000-8000-00000000cafe", find = (text, label = "Fix it") =>
      list.arrange([session(id, label, 1)], ALL, text, { by: "commit", down: true }, 24).shown;
    assert.deepEqual([id, "7F3A4242", "7f3a4242-0000"].map((t) => find(t)), [1, 1, 1]);
    assert.deepEqual(["cafe", "4242", "7f3a"].map((t) => find(t)), [0, 0, 0]);
    assert.equal(find("7f3a", "Untitled session"), 1, "there it can be read in the row");
  },
  "each row stands in the column of what a stop would need, and only the largest are shown"() {
    const [one, two, never] = list.lanes(STOPS, "commit");
    assert.deepEqual([one, two, never].map((l) => [l.lane, l.total, l.few.map((r) => r.key), l.rest.map((r) => r.key)]),
      [["one", 100, ["a", "b"], ["c", "d"]], ["two", 70, ["e"], []], ["never", 40, ["f"], []]]);
    const even = Array.from({ length: 20 }, (_, i) => stopRow("x" + i, 10, [], []));
    assert.deepEqual([list.lanes(even, "commit")[0].few.length, list.lanes(even, "commit")[0].rest.length], [8, 12], "many of one size are not few");
    assert.deepEqual(list.lanes([], "commit").map((l) => [l.total, l.few, l.rest]), Array(3).fill([0, [], []]));
  },
  "a row without a figure, or without use, is in no column of the ranking"() {
    const got = list.lanes(STOPS, "cpu");
    assert.deepEqual(got.map((l) => [...l.few, ...l.rest].map((r) => r.key)), [["c"], ["e"], []]);
  },
  "held, the columns show the same rows in the same places, but never in a column that is wrong"() {
    const held = list.lanesPlaced(list.lanes(STOPS, "commit"));
    const now = [stopRow("new", 900, [], []), ...STOPS.map((r) => (r.key === "a" ? { ...r, commit: 1 } : r.key === "d" ? { ...r, commit: 500 } : r.key === "b" ? { ...r, risks: [{}] } : r))];
    const show = (lanes) => lanes.map((l) => [l.few.map((r) => r.key), l.rest.map((r) => r.key)]);
    const got = list.lanes(now, "commit", held);
    assert.deepEqual(show(got), [[["a"], ["c", "d", "new"]], [["e"], ["b"]], [["f"], []]]);
    assert.deepEqual(show(list.lanes(now, "commit", list.lanesPlaced(got))), show(got), "also the next time");
    assert.deepEqual(show(list.lanes(now, "commit"))[0], [["new", "d"], ["c", "a"]], "sorted again, they move");
  },
  "a sum of unknown figures is not known, although it says 0"() {
    assert.deepEqual([[null, [null]], [0, [null, null]], [0, [null, 0]], [2, [2]]].map(([cpu, parts]) => list.cpuUnknown({ cpu, tree: parts.map((c) => ({ cpu: c })) })), [true, true, false, false]);
  },
  "the program that uses the most of the processor, all of its processes together"() {
    const q = (name, cpu) => ({ name, cpu });
    assert.equal(list.mostly([q("claude.exe", 5), q("node.exe", 3), q("node.exe", 4), q("cmd.exe", null)]), "node.exe");
    assert.equal(list.mostly([q("claude.exe", null)]), "claude.exe");
  },
  "only an idle session or a leftover without a limit and without a risk can be ticked"() {
    const ok = { problems: [], risks: [], cautions: [] };
    const can = (kind, more) => list.canTick(row(kind, "x", "X", "other", 1, { ...ok, ...more }));
    assert.deepEqual([can("session"), can("leftover"), can("session", { cautions: ["It may be in use."] })], [true, true, true], "a warning takes no box away");
    for (const code of ["working", "unknown", "codex", "unsaved", "commands", "below"]) assert.equal(can("session", { risks: [{ code }] }), false, code);
    for (const kind of ["session", "leftover"]) assert.equal(list.canTick(row(kind, "x", "X", "other", 1, { problems: ["It is on your never-stop list."] })), false);
    for (const kind of ["program", "browser", "scripted-browser", "codex", "claude-desktop", "monitor"]) assert.equal(can(kind), false, kind);
  },
  "the box above ticks what is shown and has no warning"() {
    const ok = { problems: [], risks: [], cautions: [] };
    const rows = [session("a", "A", 5, ok), session("b", "B", 4, { ...ok, cautions: ["It used 4% of this PC's processor."] }), session("c", "C", 3, { ...ok, folder: "C:\\work\\beta" }),
      session("d", "D", 2, { ...ok, risks: [{ code: "below" }] }), session("e", "Hidden", 1, ok)];
    const { groups } = list.arrange(rows, { ...ALL, group: "folder" }, "work", { by: "commit", down: true }, 24);
    const plain = (closed) => list.plainRows(groups, closed).map((r) => r.key);
    assert.deepEqual([plain(() => false), plain((g) => g.name === "beta")], [["a", "e", "c"], ["a", "e"]]);
    const found = list.arrange(rows, ALL, "beta", { by: "commit", down: true }, 24).groups;
    assert.deepEqual(list.plainRows(found, () => false).map((r) => r.key), ["c"]);
  },
  "a tick goes when its row is not the same any more, and says why"() {
    const ok = { problems: [], risks: [], cautions: [], status_at_ms: 100 };
    const s = (more) => session("s", "Mine", 1, { ...ok, ...more }), left = row("leftover", "9-1", "node.exe", "leftovers", 1, ok);
    const ticks = new Map([s(), left].map((r) => [list.id(r), list.tickOf(r)]));
    const lost = (...rows) => list.keepTicks(ticks, rows).lost.map((l) => l.name + ": " + l.why);
    assert.deepEqual([...list.keepTicks(ticks, [left, s(), session("new", "New", 1, ok)]).kept.keys()], ["session|s", "leftover|9-1"], "none is added");
    assert.deepEqual(lost(s()), ["node.exe: It is gone, or is in use again."]);
    for (const [now, why] of [[null, "It has ended."], [s({ tree: [p(77, "claude.exe")], problems: ["x"] }), "It was restarted."],
      [s({ problems: ["It is on your never-stop list."], risks: undefined }), "It is on your never-stop list."],
      [s({ risks: [{ code: "working" }], status_at_ms: 200 }), "It is at work, or waits for an answer."],
      [s({ risks: [{ code: "commands" }], status_at_ms: 200 }), "Stopping it could lose work now, so it has to be stopped by itself."],
      [s({ status_at_ms: 200 }), "It has worked since."]]) assert.deepEqual(lost(left, ...(now ? [now] : [])), ["Mine: " + why]);
  },
  "what the ticked rows come to, and how many of them are not shown"() {
    const rows = [session("a", "A", 100), session("b", "B", 50, { free: 7, free_estimated: true }), session("c", "C", 9), session("d", "D", 3, { free: undefined })];
    const ticks = new Map(rows.filter((r) => r.key !== "c").map((r) => [list.id(r), list.tickOf(r)]));
    assert.deepEqual(list.tickSums(ticks, rows, new Set(["session|a", "session|c"])), { count: 3, free: 12, free_estimated: true, commit: 153, hidden: 2 });
    assert.deepEqual(list.tickSums(new Map(), rows, new Set()), { count: 0, free: 0, free_estimated: false, commit: 0, hidden: 0 });
  },
  "the question has the rows with a warning first, and tells apart what reads the same"() {
    const r = (key, label, cautions, more) => session(key, label, 1, { cautions, ...more });
    assert.deepEqual(list.askOrder([r("1", "A", []), r("2", "B", ["x"]), r("3", "C", []), r("4", "D", ["y"])]).map((x) => x.key), ["2", "4", "1", "3"]);
    const rows = [r("11112222-a", "Same", []), r("33334444-b", "Same", []), r("55556666-c", "Same", [], { folder: "D:\\" }), r("77778888-d", "Untitled session", []),
      row("leftover", "5-1", "node.exe  x", "leftovers", 1, { tree: [p(5, "node.exe")] }), row("leftover", "6-1", "node.exe  x", "leftovers", 1, { tree: [p(6, "node.exe")] }), row("leftover", "7-1", "node.exe  y", "leftovers", 1)];
    assert.deepEqual(rows.map((x) => list.told(x, rows)), ["session 11112222", "session 33334444", "", "session 77778888", "number 5", "number 6", ""]);
  },
  "nothing it was given is changed"() {
    const before = JSON.stringify(ROWS);
    look({ group: "folder" }, "firefox", { by: "cpu", down: false });
    assert.equal(JSON.stringify(ROWS), before);
  },
};

for (const [name, run] of Object.entries(tests)) {
  try {
    run();
  } catch (e) {
    console.error("FAILED: " + name + "\n" + e.message);
    process.exitCode = 1;
  }
}
console.log(Object.keys(tests).length + " tests ran");
