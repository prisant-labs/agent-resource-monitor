"""One collector run: read the machine, decide who owns what, store one sample.

It reads the machine and can show a warning. It ends no process and makes no network call.
"""

import contextlib
import os
import sqlite3
import time

from . import machine, origins, owners, paths, sessions, slowdown, store, usage, warning

# A program gets its own row at any of these, and keeps it for a day after it drops below.
BIG_COMMIT_MB = 50
BIG_PCT = 1.0
STAYS_BIG_MS = 24 * store.HOUR_MS
# The scheduled task ticks once a minute, and a check lands a moment short of the interval.
DUE_EARLY_S = 30
# Owners whose processes can be stopped as one, so "would free" matters.
USS_KINDS = {"session", "leftover", "codex"}
SUMMED = ("procs", "ram", "commit", "cpu", "gpu_mb")


def interval_min(settings, memory, slow=False):
    """Minutes between samples. Shorter while the PC is slow or committed memory is near its limit."""
    if slow or warning.share(memory) > settings["pressure_commit_pct"]:
        return min(settings["interval_min"], settings["pressure_interval_min"])
    return settings["interval_min"]


def watched_min(con, settings, awake, boot=None):
    """How many minutes may lie between the last sample and the next one, by every setting since.

    A longer interval that applied since then still counts, or the time would look like a gap. But
    from the moment it was lowered, the next sample is due within the new one.
    boot: the start time of PID 4, where it is known. Without it, a restart shows only while the PC
    has been up for less time than at the last sample.
    """
    now, last = settings["interval_min"], store.last_run(con)
    gone = awake - last[2] if last else -1
    if boot is not None and boot != store.last_boot(con):
        return now
    if gone < 0:  # the first sample, or the PC was started again
        return now
    return max(now, min(store.note(con, "watched_min", 0), -(-gone // usage.MINUTE) + now))


def is_due(last, wall_ft, awake, minutes):
    """Whether a sample is due. Any clock that moved back means the answer is yes."""
    if last is None:
        return True
    _, last_wall, last_awake = last
    wait = minutes * usage.MINUTE - DUE_EARLY_S * 10_000_000
    return any(gap < 0 or gap >= wait for gap in (wall_ft - last_wall, awake - last_awake))


def remembered_sessions(con, procs, found):
    """Sessions that are still running but whose file could not be read this time.

    Without this, one half-written file would move a session's history to a second owner.
    """
    have = {(s["pid"], s["start"]) for s in found}
    ids = {s["session_id"] for s in found}
    out = []
    for sid, pid, start, title, cwd, entry in con.execute(
            "SELECT session_id, pid, start_ft, title, cwd, entrypoint FROM session "
            "ORDER BY last_seen_ms"):  # the most recent one wins when a process has had several
        row = procs.get(pid)
        if row is None or sid in ids or (pid, start) in have or abs(row["start"] - start) > owners.SAME_START:
            continue
        out.append({"pid": pid, "start": start, "session_id": sid, "title": title, "cwd": cwd,
                    "entrypoint": entry, "status": None, "status_at_ms": None})
    return out


def owner_rows(owned, reading, use, uss):
    """One dict of figures per owner."""
    rows = []
    for o in owned:
        procs = [reading.procs[p] for p in o["pids"]]
        freed = [uss[p] for p in o["pids"]] if o["kind"] in USS_KINDS else None
        rows.append({
            **o, "procs": len(procs), "ram": sum(p["ws"] for p in procs), "commit": sum(p["priv"] for p in procs),
            "uss": sum(mb for mb, _ in freed) if freed else None,
            "uss_estimated": int(any(e for _, e in freed)) if freed else None,
            "cpu": use.cpu(o["pids"]), "gpu": use.gpu(o["pids"]),
            "gpu_mb": sum(reading.gpu.process_mb.get(p, 0.0) for p in o["pids"]) if reading.gpu.ok else None,
            "big": False,
        })
    return rows


def helper_rows(procs, owner, use, uss, found):
    """One dict of figures per kind of helper that Codex started inside an owner. Copies of one name are one row.

    found: what origins.find gave. A session or a leftover can hold more than one Codex, or none.
    """
    return [origins.helper_figures(name, copies, procs, use, uss, machine.ft_to_ms, found)
            for name, copies in found.helpers(procs, owner).items()]


def fold_small(rows, recently_big, use):
    """Merge programs too small to matter into one "Small programs" row."""
    out, small = [], []
    for r in rows:
        if r["kind"] == "program":
            r["big"] = r["commit"] >= BIG_COMMIT_MB or (r["cpu"] or 0) >= BIG_PCT or (r["gpu"] or 0) >= BIG_PCT
            if not r["big"] and r["key"] not in recently_big:
                small.append(r)
                continue
        out.append(r)
    if small:
        pids = [p for r in small for p in r["pids"]]
        merged = {"kind": "small", "key": "", "label": "Small programs", "detail": None, "session": None,
                  "pids": pids, "uss": None, "uss_estimated": None, "big": False, "gpu": use.gpu(pids)}
        for f in SUMMED:
            merged[f] = None if small[0][f] is None else sum(r[f] for r in small)
        out.append(merged)
    return out


def _write(con, ts, run, reading, rows, use, uss, found, minutes, prev, took_ms):
    gap = usage.elapsed(reading, prev, minutes)
    interval_ms = minutes * 60_000
    # A sample stands for the time since the last one, but never for a gap nobody watched.
    weight = interval_ms if gap is None else min(gap // 10_000, interval_ms)
    m = reading.memory
    held = sum(r["commit"] for r in rows)
    con.execute("INSERT INTO sample VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
        ts, run, max(1, weight), None if gap is None else gap // 10_000,
        m["ram_total"], m["ram_used"], m["commit_limit"], m["commit_used"], max(0.0, m["commit_used"] - held),
        use.machine_cpu, use.unowned_cpu, use.machine_gpu, reading.gpu.adapter_mb, len(reading.procs), took_ms))
    try:
        sums = [] if found.failed else origins.stored(found, reading.procs, use)
    except Exception as e:
        sums, found.failed = [], type(e).__name__
    # Since when every sample holds what Codex started in rows of every kind. A sample that another
    # version of the recorder stored in between breaks this, so it counts from here again.
    if not found.failed:  # otherwise nothing is known, which is not the same as none
        kept = store.note(con, "helpers")
        since = kept["since"] if kept and kept["last"] == store.last_sample(con) else ts
        store.set_note(con, "helpers", {"since": since, "last": ts})
        con.executemany("INSERT INTO origin_sample VALUES (?,?,?,?,?,?)", [(ts, *of) for of in sums])
    for r in rows:
        owner_id = con.execute(
            "INSERT INTO owner (kind, key, label, detail, first_seen_ms, last_seen_ms, last_big_ms) "
            "VALUES (?,?,?,?,?,?,?) ON CONFLICT (kind, key) DO UPDATE SET label = excluded.label, "
            "detail = excluded.detail, last_seen_ms = excluded.last_seen_ms, "
            "last_big_ms = COALESCE(excluded.last_big_ms, last_big_ms) RETURNING id",
            (r["kind"], r["key"], r["label"], r["detail"], ts, ts, ts if r["big"] else None)).fetchone()[0]
        r["id"] = owner_id
        con.execute("INSERT INTO owner_sample VALUES (?,?,?,?,?,?,?,?,?,?)", (
            ts, owner_id, r["procs"], r["ram"], r["commit"], r["uss"], r["uss_estimated"],
            r["cpu"], r["gpu"], r["gpu_mb"]))
        if r["kind"] in USS_KINDS:
            con.executemany("INSERT INTO helper_sample VALUES (?,?,?,?,?,?,?,?,?,?,?)", [
                (ts, owner_id, h["name"], h["copies"], h["procs"], h["ram"], h["commit"], h["uss"], h["cpu"],
                 h["oldest"], h["newest"]) for h in helper_rows(reading.procs, r, use, uss, found)])
        s = r["session"]
        if s:
            con.execute(
                "INSERT INTO session VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT (session_id) DO UPDATE SET "
                "pid = excluded.pid, start_ft = excluded.start_ft, title = excluded.title, cwd = excluded.cwd, "
                "entrypoint = excluded.entrypoint, status = excluded.status, status_at_ms = excluded.status_at_ms, "
                "last_seen_ms = excluded.last_seen_ms",
                (s["session_id"], s["pid"], s["start"], s["title"], s["cwd"], s["entrypoint"], s["status"],
                 s["status_at_ms"], ts, ts))


def _watch(con, totals, settings):
    """Compare the PC's totals with those of the last run, and open, update or close a slowdown.

    Returns (slow, cpu): whether the PC is at a limit now or in a slowdown, and its processor use
    since the last run. This has to stay cheap, because it runs every minute.
    """
    with store.transaction(con):
        now, before, state = slowdown.totals(totals), store.note(con, "totals"), store.note(con, "slow")
        span = slowdown.between(before, now)
        if span is None:  # another run was here meanwhile
            return state is not None, None
        after, ended = slowdown.step(state, span, settings["slow_cpu_pct"], settings["slow_ram_pct"])
        opens = after and after["open"] and not (state and state["open"])
        if span.ms < slowdown.SHORT_MS and not span.broken and not opens:
            # Not stored, so the next span starts where this one did and nothing is lost.
            return state is not None, span.cpu
        store.set_note(con, "totals", now)
        if ended:
            store.end_slowdown(con, ended)
        if after and after["open"]:
            store.save_slowdown(con, after)
        if after != state:
            store.set_note(con, "slow", after)
    return after is not None, span.cpu


def _watch_after_reading(con, totals, settings):
    """A full reading can take a minute on a slow PC, and until it ends no other run starts.

    The sample or the warning that comes next matters more, so a busy database does not stop it.
    """
    with contextlib.suppress(sqlite3.OperationalError):
        _watch(con, totals, settings)


def _add_causes(con, ts, reading, rows, use, gap):
    """Add this sample's largest users to the slowdown that is under way, if there is one."""
    state = store.note(con, "slow")
    if not state or not state["open"] or use.machine_cpu is None or state["end_ms"] <= ts - gap // 10_000:
        return  # the last one also when no limit was reached since the sample before
    # The figures are averages since the last sample, which may have been before it began.
    weight = min(gap // 10_000, ts - state["start_ms"])
    if weight <= 0:
        return
    groups = []
    for r in rows:
        together = {}
        for p in r["pids"] if r["kind"] != "small" else ():
            row = reading.procs[p]
            together.setdefault((row["name"] or "unknown", owners.script_from_cmdline(row["cmd"])), []).append(p)
        for (program, script), pids in together.items():
            cpu, ram = use.cpu(pids), 100 * sum(reading.procs[p]["ws"] for p in pids) / reading.memory["ram_total"]
            if cpu >= store.LEAST_PCT or ram >= store.LEAST_PCT:
                groups.append((r["id"], program, script, cpu, ram))
    store.add_causes(con, state["id"], weight, use.unowned_cpu, groups)


def _note_format(con, ts, unreadable, fields):
    """Record an event when Claude Code's session files stop looking the way they did."""
    known = store.note(con, "session_fields")
    if fields:
        new = sorted(fields - set(known or ()))
        if new:
            store.set_note(con, "session_fields", sorted(fields | set(known or ())))
            if known is not None:
                store.add_event(con, ts, "session-fields-new", ", ".join(new))
        missing = sorted(set(sessions.USED_FIELDS) - fields)
        if missing != store.note(con, "session_fields_missing", []):
            store.set_note(con, "session_fields_missing", missing)
            store.add_event(con, ts, "session-fields-missing", ", ".join(missing) or "none")
    if unreadable != store.note(con, "session_files_unreadable", 0):
        store.set_note(con, "session_files_unreadable", unreadable)
        store.add_event(con, ts, "session-files-unreadable", str(unreadable))


def _note_way(con, ts, error):
    """Record, at most once a day, that PowerShell had to read the process table. Otherwise nobody would notice."""
    if error and not 0 <= ts - store.note(con, "slow_reading_ms", 0) < store.DAY_MS:
        store.set_note(con, "slow_reading_ms", ts)
        store.add_event(con, ts, "slow-reading", error)


def _note_summary(con, ts, error):
    """Record, at most once a day, that what ChatGPT and Codex use could not be worked out."""
    if error and not 0 <= ts - store.note(con, "summary_failed_ms", 0) < store.DAY_MS:
        store.set_note(con, "summary_failed_ms", ts)
        store.add_event(con, ts, "summary-failed", error)


def _note_missing(con, ts, gap, minutes):
    """Record an event when at least one sample is missing although the PC was awake."""
    if gap > 1.8 * minutes * usage.MINUTE:
        store.add_event(con, ts, "samples-missed",
                        "%.0f min without a sample while the PC was awake" % (gap / usage.MINUTE))


def _warn(con, ts, memory, held, settings, notify, minutes_old=0):
    """Warn when committed memory has reached the limit, once per step up.

    The event is stored first, so a warning that Windows does not show still leaves a trace. Each
    try is counted before it is made, so the next run tries again even if this one is cut short.
    """
    now, limit = warning.share(memory), settings["warn_commit_pct"]
    title, text = warning.message(memory, held, minutes_old)
    with store.transaction(con):
        warned = _rearm(con, now, limit)
        tries = store.note(con, "warning_tries", 0)
        if warning.is_due(now, limit, warned):
            store.add_event(con, ts, "memory-warning", "%s. %s" % (title, text))
            store.set_note(con, "warned_pct", now)
            tries = warning.TRIES
        store.set_note(con, "warning_tries", 0 if notify is None else max(0, tries - 1))
    if not tries or notify is None:
        return
    try:
        notify(title, text)
    except machine.NotifyError as e:
        with store.transaction(con):
            store.add_event(con, ts, "warning-not-shown", str(e))
        if not isinstance(e, machine.NotificationsOff):
            return
    store.set_note(con, "warning_tries", 0)


def _rearm(con, now, limit):
    """The share at the last warning, forgotten once memory has dropped well below the limit.

    A warning that nobody has seen yet is forgotten as soon as memory is below the limit at all.
    """
    before = store.note(con, "warned_pct")
    warned = warning.rearmed(now, limit, before)
    if now < limit and store.note(con, "warning_tries", 0):
        warned = None
        store.set_note(con, "warning_tries", 0)
    if warned != before:
        store.set_note(con, "warned_pct", warned)
    return warned


def _warn_without_a_sample(con, totals, settings, notify):
    """The process table could not be read, which is likeliest when memory is nearly full."""
    memory, now = totals.memory, totals.at_ms
    ts = store.last_sample(con)
    held = con.execute(
        "SELECT kind, label, commit_mb FROM owner_sample JOIN owner ON owner_id = id WHERE ts_ms = ?", (ts,)).fetchall()
    _warn(con, now, memory, held, settings, notify, 0 if ts is None else max(1, round((now - ts) / 60_000)))


def collect(con, if_due=False, read=machine.read, read_sessions=sessions.read, uss_of=machine.uss_mb,
            monitor_pid=None, notify=None, read_totals=machine.totals):
    """Take and store one sample. Returns its timestamp, or None when nothing was stored.

    The PC's totals are stored before the full reading begins, and taken out again once it is
    stored. If it fails, or Windows ends this run because it takes too long, they are what is left.
    notify(title, text) shows a warning. Without it a warning is only stored as an event.
    """
    began = time.perf_counter()
    settings = store.settings(con)
    last = store.last_run(con)
    totals = read_totals()
    slow, cpu = _watch(con, totals, settings)
    memory = totals.memory
    # Not the shorter pressure interval: the time up to this sample was watched at the normal one.
    minutes = watched_min(con, settings, totals.awake)
    if minutes != store.note(con, "watched_min"):
        store.set_note(con, "watched_min", minutes)  # the setting may change again before the next sample
    if if_due:
        # A new warning does not wait for the interval: it needs a sample to name the largest owners.
        now, limit = warning.share(memory), settings["warn_commit_pct"]
        new_warning = warning.is_due(now, limit, _rearm(con, now, limit)) or store.note(con, "warning_tries", 0)
        if not new_warning and not is_due(last, totals.wall_ft, totals.awake, interval_min(settings, memory, slow)):
            return None

    con.execute("INSERT OR REPLACE INTO totals VALUES (?,?,?,?,?,?)", (
        totals.at_ms, cpu, memory["ram_total"], memory["ram_used"], memory["commit_limit"], memory["commit_used"]))
    try:
        reading = read()
    except machine.ReadError:
        totals = read_totals()
        _watch_after_reading(con, totals, settings)
        _warn_without_a_sample(con, totals, settings, notify)
        raise
    _watch_after_reading(con, read_totals(), settings)
    found, unreadable, fields = read_sessions()
    found = found + remembered_sessions(con, reading.procs, found)
    owned, _ = owners.assign(reading.procs, found, reading.wall_ft,
                             monitor_pid=os.getpid() if monitor_pid is None else monitor_pid, shell=paths.shell_exe())
    uss = {p: uss_of(reading.procs[p]) for o in owned if o["kind"] in USS_KINDS for p in o["pids"]}

    ts = machine.ft_to_ms(reading.wall_ft)
    with store.transaction(con):
        con.execute("DELETE FROM totals WHERE ts_ms = ?", (totals.at_ms,))
        prev = store.previous(con)
        if (prev.run if prev else None) != (last[0] if last else None):
            return None  # another run stored a sample meanwhile, covering the same time
        while con.execute("SELECT 1 FROM sample WHERE ts_ms = ?", (ts,)).fetchone():
            ts += 1  # only after the wall clock moved back onto an earlier sample
        if prev and prev.boot != reading.boot:
            minutes = settings["interval_min"]  # nothing from before the restart counts, and only the reading shows it for certain
        use = usage.measure(reading, prev, minutes)
        recent = {k for k, in con.execute(
            "SELECT key FROM owner WHERE kind = 'program' AND last_big_ms > ?", (ts - STAYS_BIG_MS,))}
        found_codex = origins.find_safely(reading.procs, owned)
        rows = fold_small(owner_rows(owned, reading, use, uss), recent, use)
        run = prev.run + 1 if prev else 1
        _write(con, ts, run, reading, rows, use, uss, found_codex, minutes, prev, round((time.perf_counter() - began) * 1000))
        _add_causes(con, ts, reading, rows, use, usage.elapsed(reading, prev, minutes))
        _note_format(con, ts, unreadable, fields)
        _note_way(con, ts, reading.not_direct)
        _note_summary(con, ts, found_codex.failed)
        if prev and prev.boot == reading.boot:
            _note_missing(con, ts, reading.awake - prev.awake, minutes)
        if prev and reading.wall_ft < prev.wall_ft:
            store.add_event(con, ts, "clock-moved-back", "%d s" % ((prev.wall_ft - reading.wall_ft) // 10_000_000))
        store.save_state(con, run, reading)
        store.set_note(con, "watched_min", settings["interval_min"])

    _warn(con, ts, reading.memory, [(r["kind"], r["label"], r["commit"]) for r in rows], settings, notify)
    _clean_up_daily(con, ts, prev, settings)
    return ts


def _clean_up_daily(con, ts, prev, settings):
    # After a day without samples the clock may be wrong, so wait for the next run to agree.
    if prev is None or not 0 <= ts - machine.ft_to_ms(prev.wall_ft) < store.DAY_MS:
        return
    if 0 <= ts - store.note(con, "rolled_up_ms", 0) < store.DAY_MS:
        return
    store.drop_old_copies(con, ts)  # first, because it makes room for the rest
    store.roll_up(con, ts, settings["retention_days"])
    if settings["title_days"]:
        store.forget_titles(con, store.titles_before(settings["title_days"], ts))
    with store.transaction(con):
        store.set_note(con, "rolled_up_ms", ts)
    if not store.scrub(con):
        store.add_event(con, ts, "titles-not-scrubbed", "the database was in use, or the disk is nearly full")
