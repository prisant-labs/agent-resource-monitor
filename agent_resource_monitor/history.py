"""What the recorder stored, as figures for the charts. It only reads.

A period is a row of steps, oldest first. Over 24 hours each sample is a step of its own, as long
as the time it stands for. Longer periods use steps of whole hours. An average weights each sample
by that time. Processor averages leave out the samples whose figure is not known, and a step
without any known figure holds None, never 0.
"""

import contextlib
import threading

from . import owners, store

MINUTE_MS = 60_000
PERIODS = {1: 0, 7: store.HOUR_MS, 90: 6 * store.HOUR_MS}  # days: length of a step, 0 for each sample
SETTLED_MS = 15 * MINUTE_MS  # a step this old gets no more samples
LARGEST = 10
LINE_STEP_MS = 30 * MINUTE_MS
LINE_STEPS = 48
ACTIVE_PCT = 0.05          # above this share of the processor, an owner did something

# For each step: weight, weight with a known processor figure, weighted sums, the highest and the lowest.
_WHOLE = ("SUM(weight_ms), TOTAL(weight_ms * (cpu_pct IS NOT NULL)), TOTAL(commit_used_mb * weight_ms), TOTAL(no_process_mb * weight_ms), "
          "TOTAL(cpu_pct * weight_ms), TOTAL(cpu_unowned_pct * weight_ms), MAX(commit_used_mb), MAX(cpu_pct), MIN(commit_limit_mb)")
_WHOLE_HOURS = ("SUM(weight_ms), SUM(cpu_weight_ms), SUM(commit_used_sum), SUM(no_process_sum), SUM(cpu_sum), SUM(cpu_unowned_sum), "
                "MAX(commit_used_max), MAX(cpu_max), MIN(commit_limit_mb)")


@contextlib.contextmanager
def _one_moment(con):
    """Every query inside sees the same database, even while the recorder moves samples into hours."""
    con.execute("BEGIN")
    try:
        yield
    finally:
        con.execute("ROLLBACK")


def _step(time, size):
    return "%s / %d * %d" % (time, size, size) if size else time


def _add(old, new):
    """Two parts of one step: sums add up, then come two maxima and a minimum."""
    if old is None:
        return list(new)
    known = [x for x in (old[7], new[7]) if x is not None]
    return [a + b for a, b in zip(old[:6], new[:6])] + [max(old[6], new[6]), max(known, default=None), min(old[8], new[8])]


def steps(con, start, end, size):
    """The steps from start up to end. Returns ({time: step}, {time: {session's owner: highest memory}})."""
    owner = {i: (kind, owners.app_of(kind, key)) for i, kind, key in con.execute("SELECT id, kind, key FROM owner")}
    whole, parts, peaks = {}, {}, {}
    sources = [("sample", "ts_ms", _WHOLE,
                "SELECT %s, o.owner_id, TOTAL(o.commit_mb * s.weight_ms), TOTAL(o.cpu_pct * s.weight_ms * (s.cpu_pct IS NOT NULL)), MAX(o.commit_mb) "
                "FROM sample s JOIN owner_sample o ON o.ts_ms = s.ts_ms WHERE s.ts_ms >= ? AND s.ts_ms < ? GROUP BY 1, 2" % _step("s.ts_ms", size))]
    if size:
        sources.append(("sample_hour", "hour_ms", _WHOLE_HOURS,
                        "SELECT %s, owner_id, SUM(commit_sum), SUM(cpu_sum), MAX(commit_max) FROM owner_hour "
                        "WHERE hour_ms >= ? AND hour_ms < ? GROUP BY 1, 2" % _step("hour_ms", size)))
    for table, time, figures, by_owner in sources:
        for t, *row in con.execute("SELECT %s, %s FROM %s WHERE %s >= ? AND %s < ? GROUP BY 1" % (
                _step(time, size), figures, table, time, time), (start, end)):
            whole[t] = _add(whole.get(t), row)
        for t, owner_id, commit, cpu, peak in con.execute(by_owner, (start, end)):
            kind, app = owner[owner_id]
            sums = parts.setdefault(t, {}).setdefault(app, [0.0, 0.0])
            sums[0] += commit
            sums[1] += cpu
            if kind == "session":
                of = peaks.setdefault(t, {})
                of[owner_id] = max(peak, of.get(owner_id, 0.0))

    out = {}
    for t, (weight, known, commit, none, cpu, unowned, commit_peak, cpu_peak, limit) in whole.items():
        apps = parts.get(t, {})
        out[t] = {
            "from": t if size else t - weight, "to": t + size if size else t, "covered": weight,
            "codex": None, "commit": {a: v[0] / weight for a, v in apps.items()}, "none": none / weight, "commit_used": commit / weight,
            "commit_peak": commit_peak, "limit": limit,
            "cpu": {a: v[1] / known for a, v in apps.items()} if known else None, "unowned": unowned / known if known else None,
            "cpu_used": cpu / known if known else None, "cpu_peak": cpu_peak,
        }
    for t, codex in _together(con, start, end, size).items():
        out[t]["codex"] = codex
    # Moments at which only the PC's totals could be read. They say nothing about owners.
    for t, commit, cpu, commit_peak, cpu_peak, limit in con.execute(
            "SELECT %s, AVG(commit_used_mb), AVG(cpu_pct), MAX(commit_used_mb), MAX(cpu_pct), MIN(commit_limit_mb) "
            "FROM totals WHERE ts_ms >= ? AND ts_ms < ? GROUP BY 1" % _step("ts_ms", size), (start, end)):
        step = out.get(t)
        if step is None:
            out[t] = {"from": t if size else t - MINUTE_MS, "to": t + size if size else t, "covered": 0, "codex": None, "commit": None, "none": None,
                      "commit_used": commit, "commit_peak": commit_peak, "limit": limit, "cpu": None, "unowned": None,
                      "cpu_used": cpu, "cpu_peak": cpu_peak}
        else:
            step["commit_peak"] = max(step["commit_peak"], commit_peak)
            step["cpu_peak"] = max((x for x in (step["cpu_peak"], cpu_peak) if x is not None), default=None)
            step["limit"] = min(step["limit"], limit)
    return out, peaks


def _together(con, start, end, size):
    """ChatGPT and Codex, by what started them, for each step that has such figures.

    An average divides by the time of the samples that looked for them, and `covered` says how much that is.
    """
    sums = {}
    parts = [("SELECT %s, o.origin, SUM(s.weight_ms), TOTAL(s.weight_ms * (o.cpu_pct IS NOT NULL)), TOTAL(o.commit_mb * s.weight_ms), "
              "TOTAL(o.cpu_pct * s.weight_ms), TOTAL(o.copies * s.weight_ms) FROM origin_sample o JOIN sample s ON s.ts_ms = o.ts_ms "
              "WHERE o.ts_ms >= ? AND o.ts_ms < ? GROUP BY 1, 2" % _step("o.ts_ms", size))]
    if size:
        parts.append("SELECT %s, origin, SUM(weight_ms), SUM(cpu_weight_ms), SUM(commit_sum), SUM(cpu_sum), SUM(copies_sum) FROM origin_hour "
                     "WHERE hour_ms >= ? AND hour_ms < ? GROUP BY 1, 2" % _step("hour_ms", size))
    for sql in parts:
        for t, origin, *row in con.execute(sql, (start, end)):
            old = sums.setdefault(t, {}).setdefault(origin, [0] * 5)
            old[:] = [a + b for a, b in zip(old, row)]
    out = {}
    for t, of in sums.items():
        weight, known = (max(v[i] for v in of.values()) for i in (0, 1))
        out[t] = {"covered": weight, "commit": {o: v[2] / weight for o, v in of.items()}, "copies": sum(v[4] for v in of.values()) / weight,
                  "cpu": sum(v[3] for v in of.values()) / known if known else None}
    return out


def tools(con, start, end, size):
    """What Codex started in rows of every kind, for each step: {time: [weight, {name: figures}]}.

    figures: weighted copies, weighted memory, the most copies at one moment, when that was, and the memory then.
    Only samples that looked for it in every row count. In these, a tool without a row was not there.
    Hours hold nothing about tools, so this ends where the samples end.
    """
    since = (store.note(con, "helpers") or {}).get("since")
    if since is None:
        return {}
    span = (max(start, since), end)
    out = {t: [weight, {}] for t, weight in con.execute(
        "SELECT %s, SUM(weight_ms) FROM sample WHERE ts_ms >= ? AND ts_ms < ? GROUP BY 1" % _step("ts_ms", size), span)}
    for t, name, *figures in con.execute(
            "WITH one AS (SELECT ts_ms AS t, name, SUM(copies) AS copies, SUM(commit_mb) AS mb FROM helper_sample "
            "WHERE ts_ms >= ? AND ts_ms < ? AND name <> ? GROUP BY 1, 2) "
            # Next to one MAX, SQLite takes the other columns from the row that holds it.
            "SELECT %s, name, TOTAL(copies * weight_ms), TOTAL(mb * weight_ms), MAX(copies), t, mb "
            "FROM one JOIN sample ON ts_ms = t GROUP BY 1, 2" % _step("t", size), (*span, owners.CODEX_ITSELF)):
        out[t][1][name] = figures
    return out


def _tools_together(con, found, start):
    """One row for each tool over the whole period, the one with the most memory first."""
    covered, names = sum(weight for weight, _ in found.values()), {}
    for _, (_, of) in sorted(found.items()):
        for name, (copies, mb, most, at, then) in of.items():
            row = names.setdefault(name, {"name": name, "copies": 0.0, "commit": 0.0, "most": 0, "at": None, "then": None})
            row["copies"] += copies / covered
            row["commit"] += mb / covered
            if most > row["most"]:
                row.update(most=most, at=at, then=then)
    since = (store.note(con, "helpers") or {}).get("since")
    return {"since": since, "covered": covered, "whole": since is not None and since <= start,
            "rows": sorted(names.values(), key=lambda r: (-r["commit"], r["name"]))}


def _joined(found, start, end):
    """The steps in order, cut to the period, without overlaps and without gaps too short to matter.

    A moment with totals only can lie inside the time that the next sample stands for. The sample
    is then drawn around it, in pieces.
    """
    out = []

    def add(step, begin, finish):
        before = out[-1]["to"] if out else start
        if begin - before < MINUTE_MS:
            begin = before
        if finish > begin:
            out.append({**step, "from": begin, "to": finish})

    for _, step in sorted(found.items()):
        begin, inside = step["from"], []
        while step["covered"] and out and not out[-1]["covered"] and out[-1]["to"] > begin:
            inside.append(out.pop())
        for moment in reversed(inside):
            add(step, begin, moment["from"])
            add(moment, moment["from"], moment["to"])
            begin = moment["to"]
        add(step, begin, min(step["to"], end))
    return out


class History:
    """Answers for the page. Steps that get no more samples are kept, because 90 days take seconds to add up."""

    def __init__(self):
        self.lock = threading.Lock()  # its own, so that a chart never holds up a stop
        self.kept = {}  # {days: (until when, {time: step}, {time: peaks}, {time: tools}, since when tools are complete)}

    def period(self, con, days, now):
        size = PERIODS[days]
        start = now - days * store.DAY_MS
        if size:
            start = start // size * size
        with self.lock, _one_moment(con):
            since = (store.note(con, "helpers") or {}).get("since")
            nothing = (start, {}, {}, {}, since)
            until, found, peaks, used, complete = self.kept.get(days, nothing)
            if not start <= until <= now or complete != since:  # too long ago, or the clock was moved back
                until, found, peaks, used, _ = nothing
            fresh, fresh_peaks = steps(con, until, now + 1, size)
            found = {t: s for t, s in found.items() if t >= start} | fresh
            peaks = {t: p for t, p in peaks.items() if t >= start} | fresh_peaks
            used = {t: u for t, u in used.items() if t >= start} | tools(con, until, now + 1, size)
            if size:
                settled = max(start, (now - SETTLED_MS) // size * size)
                self.kept[days] = (settled, {t: s for t, s in found.items() if t < settled}, {t: p for t, p in peaks.items() if t < settled},
                                   {t: u for t, u in used.items() if t < settled}, since)
            first = con.execute("SELECT MIN(t) FROM (SELECT MIN(ts_ms) t FROM sample UNION ALL SELECT MIN(hour_ms) FROM sample_hour)").fetchone()[0]
            codex = con.execute("SELECT MIN(t) FROM (SELECT MIN(ts_ms) t FROM origin_sample UNION ALL SELECT MIN(hour_ms) FROM origin_hour)").fetchone()[0]
            return {"from": start, "to": now, "first": first, "codex_first": codex, "step": size, "steps": _joined(found, start, now),
                    "largest": largest(con, peaks, size), "tools": _tools_together(con, used, start), "slowdowns": store.slowdowns(con, start, now)}

    def lines(self, con, now):
        with _one_moment(con):
            return lines(con, now)


def largest(con, peaks, size):
    """The sessions that held the most memory at one moment, with when that was."""
    best = {}
    for t, of in sorted(peaks.items()):  # of equal peaks the first one counts
        for owner_id, mb in of.items():
            if mb > best.get(owner_id, (0.0, 0))[0]:
                best[owner_id] = (mb, t)
    out = []
    for owner_id, (mb, t) in sorted(best.items(), key=lambda x: (-x[1][0], x[0]))[:LARGEST]:
        key, label, folder, seen = con.execute(
            "SELECT o.key, o.label, s.cwd, o.last_seen_ms FROM owner o LEFT JOIN session s ON s.session_id = o.key WHERE o.id = ?", (owner_id,)).fetchone()
        out.append({"key": key, "label": label, "folder": folder, "peak": mb, "at": t, "step": size, "seen": seen})
    return out


def lines(con, now):
    """The last 24 hours of every owner that is still there, as averages over half an hour.

    A sample counts in every half hour that its time reaches into, by how much of it lies there.

    None means that nothing was recorded about it: the owner did not run, the PC was not watched,
    or a program was so small that it was counted under "Small programs".
    """
    start = (now // LINE_STEP_MS - LINE_STEPS + 1) * LINE_STEP_MS
    out = {}
    for at, kind, key, commit, cpu in con.execute(
            "WITH RECURSIVE half(i, a, b) AS (SELECT 0, ?2, ?2 + ?1 UNION ALL SELECT i + 1, b, b + ?1 FROM half WHERE i + 1 < ?5), "
            "part AS (SELECT i, s.ts_ms AS ts_ms, MIN(s.ts_ms, b) - MAX(s.ts_ms - s.weight_ms, a) AS ms FROM half "
            "JOIN sample s ON s.ts_ms > a AND s.ts_ms < b + ?6 AND s.ts_ms - s.weight_ms < b AND s.ts_ms <= ?3) "
            "SELECT p.i, w.kind, w.key, SUM(o.commit_mb * p.ms) / SUM(p.ms), SUM(o.cpu_pct * p.ms) / SUM(CASE WHEN o.cpu_pct IS NOT NULL THEN p.ms END) "
            "FROM part p CROSS JOIN owner_sample o ON o.ts_ms = p.ts_ms JOIN owner w ON w.id = o.owner_id "
            "WHERE w.last_seen_ms >= ?3 - ?4 GROUP BY 1, o.owner_id",
            (LINE_STEP_MS, start, now, 2 * store.HOUR_MS, LINE_STEPS, store.HOUR_MS)):
        line = out.setdefault(kind + "|" + key, {"commit": [None] * LINE_STEPS, "cpu": [None] * LINE_STEPS})
        line["commit"][at] = round(commit, 1)
        line["cpu"][at] = None if cpu is None else round(cpu, 2)
    return {"from": start, "step": LINE_STEP_MS, "lines": out, "active": active(con, now)}


def active(con, now):
    """When every owner that is still there last used the processor, within the last 24 hours.

    `first` is its first sample with a known figure. Without a `last` it did nothing since then, as
    far as the samples show. An owner without any known figure is left out: that is not the same.

    A figure covers all awake time since the sample before. A sample without one therefore hides what
    happened until then, and nothing older than the newest of them can say when the last use was.
    """
    hidden = con.execute("SELECT MAX(ts_ms) FROM sample WHERE ts_ms > ? AND ts_ms <= ? AND cpu_pct IS NULL", (now - store.DAY_MS, now)).fetchone()[0] or 0
    return {kind + "|" + key: {"last": last if last and last > hidden else None, "first": max(first, hidden)} for kind, key, last, first in con.execute(
        "SELECT w.kind, w.key, MAX(CASE WHEN o.cpu_pct > ?1 THEN o.ts_ms END), MIN(o.ts_ms) FROM owner_sample o JOIN owner w ON w.id = o.owner_id "
        "WHERE o.ts_ms > ?2 AND o.ts_ms <= ?3 AND o.cpu_pct IS NOT NULL AND w.last_seen_ms >= ?4 GROUP BY o.owner_id",
        (ACTIVE_PCT, now - store.DAY_MS, now, now - 2 * store.HOUR_MS))}
