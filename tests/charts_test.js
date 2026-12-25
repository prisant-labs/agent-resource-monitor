// Tests for web/charts.js. tests/test_list.py runs this file with Node.
"use strict";

const assert = require("node:assert/strict");
const charts = require("../agent_resource_monitor/web/charts.js");

const step = (from, to, value = 1) => ({ from, to, value });
const HOUR = 3_600_000;
const slow = (start_ms, last_ms) => ({ start_ms, last_ms });
const id = (v) => v;

const tests = {
  "scales reach both ends, and a value above the top is cut off there"() {
    const x = charts.scaleX(100, 200, 10, 110), y = charts.scaleY(50, 20, 120);
    assert.deepEqual([x(100), x(150), x(200), y(0), y(25), y(50), y(80)], [10, 60, 110, 120, 70, 20, 20]);
  },
  "ticks are round and reach the highest value"() {
    assert.deepEqual(charts.ticks(188 * 1024, 1024), { max: 200 * 1024, at: [0, 50, 100, 150, 200].map((v) => v * 1024) });
    assert.deepEqual(charts.ticks(200, 1).at, [0, 50, 100, 150, 200]);
    assert.deepEqual(charts.ticks(7, 1).at, [0, 2, 4, 6, 8]);
    for (const top of [0.3, 1, 3, 33, 64, 99, 101, 512, 4097]) {
      const t = charts.ticks(top, 1);
      assert.ok(t.max >= top * 0.999 && t.max <= top * 2.6 && t.at.length >= 2 && t.at.length <= 6, JSON.stringify([top, t]));
    }
  },
  "a run ends at a gap and at a figure that is not known"() {
    const all = [step(0, 5), step(5, 9), step(12, 15), step(15, 20, null), step(20, 25)];
    assert.deepEqual(charts.runs(all, (s) => s.value !== null).map((r) => r.map((s) => s.from)), [[0, 5], [12], [20]]);
    assert.deepEqual(charts.runs([], id), []);
  },
  "steps are drawn flat"() {
    const run = [step(0, 10, 4), step(10, 20, 6)];
    assert.equal(charts.area(run, () => 1, (s) => s.value, id, id), "M0,4 10,4 10,6 20,6 20,1 10,1 10,1 0,1Z");
    assert.equal(charts.line(run, (s) => s.value, id, id), "M0,4 10,4 10,6 20,6");
  },
  "time without steps is a gap, and time before the first sample is told apart"() {
    assert.deepEqual(charts.gaps([step(10, 20), step(20, 30), step(40, 50)], 0, 60, 10),
      [{ from: 0, to: 10, before: true }, { from: 30, to: 40, before: false }, { from: 50, to: 60, before: false }]);
    assert.deepEqual(charts.gaps([step(10, 60)], 0, 60, -5), [{ from: 0, to: 10, before: false }]);
    assert.deepEqual(charts.gaps([step(0, 60)], 0, 60, -5), []);
    assert.deepEqual(charts.gaps([], 0, 60, null), [{ from: 0, to: 60, before: true }]);
    assert.deepEqual(charts.gaps([], 0, 60, 20), [{ from: 0, to: 20, before: true }, { from: 20, to: 60, before: false }]);
  },
  "slowdowns are wide enough to hit, stay inside, and join when they would overlap"() {
    const marks = (...s) => charts.marks(s, id, 0, 1000).map((m) => [m.x, m.width, m.of.length]);
    assert.deepEqual(marks(slow(500, 501)), [[496.5, 8, 1]]);
    assert.deepEqual(marks(slow(100, 300)), [[100, 200, 1]]);
    assert.deepEqual(marks(slow(999, 1000), slow(0, 1)), [[0, 8, 1], [992, 8, 1]]);
    assert.deepEqual(marks(slow(506, 507), slow(500, 501), slow(700, 701)), [[496.5, 14, 2], [696.5, 8, 1]]);
    assert.deepEqual(marks(slow(-50, 40)), [[0, 40, 1]], "one that began before the period");
  },
  "causes are added up by program, whoever ran it, and the one that led longest comes first"() {
    const cause = (program, kind, share, of = "cpu", owner = kind + " x") => ({ program, kind, share, of, owner });
    const slowdowns = [
      { ...slow(0, 100), causes: [cause("scan.exe", "program", 20), cause("shell.exe", "session", 9), cause("shell.exe", "session", 8)] },
      { ...slow(1000, 1400), causes: [cause("shell.exe", "program", 30), cause("scan.exe", "program", 10)] },
      { ...slow(2000, 2050), causes: [cause("shell.exe", "session", 50), cause("chrome.exe", "browser", 5, "cpu", "Google Chrome")] },
      { ...slow(3000, 3500), causes: [cause("shell.exe", "session", 60, "ram")] },
      { ...slow(4000, 4100), causes: [] }];
    const got = charts.causes(slowdowns, 1100);
    assert.deepEqual(got.map((c) => [c.program, c.of, c.led, c.ms, c.share, c.slowdowns.length]),
      [["shell.exe", "ram", 1, 500, 60, 1], ["shell.exe", "cpu", 2, 350, 40, 3], ["scan.exe", "cpu", 1, 0, 20, 2], ["chrome.exe", "cpu", 0, 0, null, 1]],
      "time before the period does not count");
    assert.deepEqual(got[1].owners, [{ kind: "session", name: null, times: 2 }, { kind: "program", name: null, times: 1 }], "two sessions in one slowdown count once");
    assert.deepEqual(got[3].owners, [{ kind: "browser", name: "Google Chrome", times: 1 }]);
    assert.deepEqual(charts.causes([], 0), []);
  },
  "labels fall on local clock times, also when the clocks change"() {
    const at = (...parts) => new Date(...parts).getTime();
    const day = charts.times(at(2026, 11, 23, 9, 33), at(2026, 11, 24, 9, 33), 1).map((t) => new Date(t).getHours());
    assert.deepEqual(day, [12, 16, 20, 0, 4, 8]);
    for (const month of [2, 3, 9, 10]) {  // the months in which clocks change somewhere
      const week = charts.times(at(2026, month, 1, 6), at(2026, month, 31, 6), 7);
      assert.ok(week.length >= 29 && week.every((t) => new Date(t).getHours() === 0));
      const one = charts.times(at(2026, month, 7, 22), at(2026, month, 8, 22), 1);
      assert.ok(one.length >= 5 && new Set(one).size === one.length);
    }
    const quarter = charts.times(at(2026, 0, 1), at(2026, 2, 31), 90);
    assert.ok(quarter.length >= 6 && quarter.every((t) => new Date(t).getDay() === 1));
  },
  "the nearest step is found inside, between and outside"() {
    const all = [step(0, 10), step(10, 20), step(40, 50)];
    assert.deepEqual([-5, 3, 15, 24, 38, 99].map((t) => charts.nearest(all, t)), [0, 0, 1, 1, 2, 2]);
    assert.deepEqual(all.map((s) => charts.nearest(all, s.from)), [0, 1, 2], "the start of a step finds that step again");
    assert.equal(charts.nearest([], 5), -1);
  },
  "points with holes become steps"() {
    assert.deepEqual(charts.toSteps([1, null], HOUR, HOUR), [{ from: HOUR, to: 2 * HOUR, value: 1 }, { from: 2 * HOUR, to: 3 * HOUR, value: null }]);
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
