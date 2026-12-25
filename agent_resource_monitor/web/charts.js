// The geometry of the charts: where things go, as numbers and path texts. Nothing here touches the
// page, so tests/charts_test.js can run it without a browser.
"use strict";

const charts = (() => {
  const DAY = 86_400_000;
  const MIN_MARK = 8;  // pixels, so that a short slowdown can be seen and hit

  // Two straight scales: x from times to pixels, y from values to pixels, with zero at the bottom.
  const scaleX = (from, to, left, right) => (t) => left + ((t - from) / (to - from)) * (right - left);
  const scaleY = (max, top, bottom) => (v) => bottom - (Math.min(v, max) / max) * (bottom - top);

  // A round highest value and the ticks up to it, in units of `unit` (such as 1,024 MB for one GB).
  function ticks(highest, unit, count = 4) {
    const top = Math.max(highest / unit, 0.001);
    const power = 10 ** Math.floor(Math.log10(top / count));
    const step = [1, 2, 5, 10].map((n) => n * power).find((s) => s * count >= top * 0.999);
    const n = Math.ceil(top / step - 0.001);
    return { max: n * step * unit, at: Array.from({ length: n + 1 }, (_, i) => i * step * unit) };
  }

  // Steps in a row without a gap, for which `known` is true.
  function runs(steps, known) {
    const out = [];
    let last = null;
    for (const s of steps) {
      if (known(s)) {
        if (last && last[last.length - 1].to === s.from) last.push(s);
        else out.push(last = [s]);
      } else last = null;
    }
    return out;
  }

  const n = (v) => Math.round(v * 10) / 10;

  // The outline between two values of each step. A step is flat, because it is one average.
  function area(run, low, high, x, y) {
    const up = run.map((s) => `${n(x(s.from))},${n(y(high(s)))} ${n(x(s.to))},${n(y(high(s)))}`);
    const back = [...run].reverse().map((s) => `${n(x(s.to))},${n(y(low(s)))} ${n(x(s.from))},${n(y(low(s)))}`);
    return "M" + [...up, ...back].join(" ") + "Z";
  }

  const line = (run, value, x, y) =>
    "M" + run.map((s) => `${n(x(s.from))},${n(y(value(s)))} ${n(x(s.to))},${n(y(value(s)))}`).join(" ");

  // The parts of the period that no step covers.
  function gaps(steps, from, to, first) {
    const out = [];
    let at = from;
    if (first === null || first > from) {
      at = first === null ? to : Math.min(first, steps.length ? steps[0].from : to);
      if (at > from) out.push({ from, to: at, before: true });
    }
    for (const s of steps) {
      if (s.from > at) out.push({ from: at, to: s.from, before: false });
      at = Math.max(at, s.to);
    }
    if (to > at) out.push({ from: at, to, before: false });
    return out;
  }

  // Slowdowns as marks wide enough to hit. Those that would overlap become one.
  function marks(slowdowns, x, left, right) {
    const out = [];
    for (const s of [...slowdowns].sort((a, b) => a.start_ms - b.start_ms)) {
      const a = Math.max(left, x(s.start_ms)), b = Math.min(right, x(s.last_ms));
      const wide = Math.max(MIN_MARK, b - a), start = Math.max(left, Math.min(right - wide, (a + b - wide) / 2));
      const before = out[out.length - 1];
      if (before && start < before.x + before.width + 1) {
        before.width = Math.max(before.width, start + wide - before.x);
        before.of.push(s);
      } else out.push({ x: start, width: wide, of: [s] });
    }
    return out;
  }

  // The programs behind the slowdowns of a period, those that led for the longest time first.
  // A program counts once for each slowdown, whoever ran it, because the same test browser can
  // belong to a session, to a leftover or to nobody. Processor and RAM are apart: their shares do not add up.
  function causes(slowdowns, from) {
    const found = new Map();
    for (const s of slowdowns) {
      const seen = new Set();
      s.causes.forEach((c, i) => {
        const key = c.of + "|" + c.program;
        if (!found.has(key)) found.set(key, { program: c.program, of: c.of, led: 0, ms: 0, shares: 0, slowdowns: [], owners: new Map() });
        const one = found.get(key);
        if (i === 0) {
          one.led += 1;
          one.ms += Math.max(0, s.last_ms - Math.max(s.start_ms, from));
          one.shares += c.share;
        }
        const named = c.kind === "browser" || c.kind === "scripted-browser" ? c.owner : null;  // the others count by kind
        const owner = c.kind + "|" + (named || "");
        if (!seen.has(key + "|" + owner)) {
          seen.add(key + "|" + owner);
          const was = one.owners.get(owner);
          one.owners.set(owner, { kind: c.kind, name: named, times: (was ? was.times : 0) + 1 });
        }
        if (!seen.has(key)) {
          seen.add(key);
          one.slowdowns.push(s);
        }
      });
    }
    return [...found.values()].map(({ shares, owners, ...one }) => ({ ...one, share: one.led ? shares / one.led : null,
      owners: [...owners.values()].sort((a, b) => b.times - a.times) }))
      .sort((a, b) => b.ms - a.ms || b.led - a.led || b.slowdowns.length - a.slowdowns.length || (a.program < b.program ? -1 : 1));
  }

  // Local clock times to label. Days are counted by the calendar, because not every day has 24 hours.
  function times(from, to, days) {
    const out = [], at = new Date(from);
    if (days === 1) {
      at.setHours(Math.ceil((at.getHours() + 0.001) / 4) * 4, 0, 0, 0);
      for (; at.getTime() <= to; at.setHours(at.getHours() + 4)) out.push(at.getTime());
      return out.filter((t, i) => t >= from && t !== out[i - 1]);
    }
    at.setHours(24, 0, 0, 0);
    if (days > 7) while (at.getDay() !== 1) at.setDate(at.getDate() + 1);
    for (; at.getTime() <= to; at.setDate(at.getDate() + (days > 7 ? 14 : 1))) out.push(at.getTime());
    return out;
  }

  // The step at a time, or else the nearest one. The end of a step belongs to the next step.
  function nearest(steps, t) {
    let best = -1, far = Infinity;
    steps.forEach((s, i) => {
      const away = t < s.from ? s.from - t : t < s.to ? 0 : t - s.to + 1;
      if (away < far) [best, far] = [i, away];
    });
    return best;
  }

  // Points with holes, as steps. For the small lines in the list.
  const toSteps = (values, from, step) =>
    values.map((value, i) => ({ from: from + i * step, to: from + (i + 1) * step, value }));

  return { DAY, scaleX, scaleY, ticks, runs, area, line, gaps, marks, causes, times, nearest, toSteps };
})();

if (typeof module !== "undefined") module.exports = charts;
