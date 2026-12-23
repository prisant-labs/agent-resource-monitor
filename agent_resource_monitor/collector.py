"""One collector run: read the machine, decide who owns what, store one sample.

It reads the machine and can show a warning. It ends no process and makes no network call.
"""

import os
import time

from . import machine, owners, sessions, store, usage, warning

# A program gets its own row at any of these, and keeps it for a day after it drops below.
BIG_COMMIT_MB = 50
BIG_PCT = 1.0
STAYS_BIG_MS = 24 * store.HOUR_MS
# The scheduled task ticks once a minute, and a check lands a moment short of the interval.
DUE_EARLY_S = 30
# Owners whose processes can be stopped as one, so "would free" matters.
USS_KINDS = {"session", "leftover", "codex"}
SUMMED = ("procs", "ram", "commit", "cpu", "gpu_mb")


def interval_min(settings, memory):
    """Minutes between samples. Shorter while committed memory is near its limit."""
    if warning.share(memory) > settings["pressure_commit_pct"]:
        return min(settings["interval_min"], settings["pressure_interval_min"])
    return settings["interval_min"]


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


def helper_rows(procs, owner, use, uss):
    """One dict of figures per kind of helper inside a Codex tree."""
    rows = []
    for name, copies in owners.helpers(procs, owner["pids"]).items():
        pids = [p for tree in copies.values() for p in tree]
        # Codex itself has no copies to date, so its age is that of its first process.
        starts = [procs[top or tree[0]]["start"] for top, tree in copies.items()]
        known = [machine.ft_to_ms(s) for s in starts if s]
        rows.append({
            "name": name, "copies": len(copies), "procs": len(pids), "ram": sum(procs[p]["ws"] for p in pids),
            "commit": sum(procs[p]["priv"] for p in pids), "uss": sum(uss[p][0] for p in pids), "cpu": use.cpu(pids),
            "oldest": min(known, default=None), "newest": max(known, default=None),
        })
    return rows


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


def _write(con, ts, run, reading, rows, use, uss, minutes, prev, took_ms):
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
    for r in rows:
        owner_id = con.execute(
            "INSERT INTO owner (kind, key, label, detail, first_seen_ms, last_seen_ms, last_big_ms) "
            "VALUES (?,?,?,?,?,?,?) ON CONFLICT (kind, key) DO UPDATE SET label = excluded.label, "
            "detail = excluded.detail, last_seen_ms = excluded.last_seen_ms, "
            "last_big_ms = COALESCE(excluded.last_big_ms, last_big_ms) RETURNING id",
            (r["kind"], r["key"], r["label"], r["detail"], ts, ts, ts if r["big"] else None)).fetchone()[0]
        con.execute("INSERT INTO owner_sample VALUES (?,?,?,?,?,?,?,?,?,?)", (
            ts, owner_id, r["procs"], r["ram"], r["commit"], r["uss"], r["uss_estimated"],
            r["cpu"], r["gpu"], r["gpu_mb"]))
        if r["kind"] == "codex":
            con.executemany("INSERT INTO helper_sample VALUES (?,?,?,?,?,?,?,?,?,?,?)", [
                (ts, owner_id, h["name"], h["copies"], h["procs"], h["ram"], h["commit"], h["uss"], h["cpu"],
                 h["oldest"], h["newest"]) for h in helper_rows(reading.procs, r, use, uss)])
        s = r["session"]
        if s:
            con.execute(
                "INSERT INTO session VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT (session_id) DO UPDATE SET "
                "pid = excluded.pid, start_ft = excluded.start_ft, title = excluded.title, cwd = excluded.cwd, "
                "entrypoint = excluded.entrypoint, status = excluded.status, status_at_ms = excluded.status_at_ms, "
                "last_seen_ms = excluded.last_seen_ms",
                (s["session_id"], s["pid"], s["start"], s["title"], s["cwd"], s["entrypoint"], s["status"],
                 s["status_at_ms"], ts, ts))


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


def _warn_without_a_sample(con, settings, notify):
    """The process table could not be read, which is likeliest when memory is nearly full."""
    memory, now = machine.memory_totals(), machine.ft_to_ms(machine.wall_ft())
    ts = store.last_sample(con)
    held = con.execute(
        "SELECT kind, label, commit_mb FROM owner_sample JOIN owner ON owner_id = id WHERE ts_ms = ?", (ts,)).fetchall()
    _warn(con, now, memory, held, settings, notify, 0 if ts is None else max(1, round((now - ts) / 60_000)))


def collect(con, if_due=False, read=machine.read, read_sessions=sessions.read, uss_of=machine.uss_mb,
            monitor_pid=None, notify=None):
    """Take and store one sample. Returns its timestamp, or None when nothing was stored.

    notify(title, text) shows a warning. Without it a warning is only stored as an event.
    """
    began = time.perf_counter()
    settings = store.settings(con)
    last = store.last_run(con)
    if if_due:
        memory = machine.memory_totals()
        # A new warning does not wait for the interval: it needs a sample to name the largest owners.
        now, limit = warning.share(memory), settings["warn_commit_pct"]
        new_warning = warning.is_due(now, limit, _rearm(con, now, limit)) or store.note(con, "warning_tries", 0)
        if not new_warning and not is_due(
                last, machine.wall_ft(), machine.awake_clock(), interval_min(settings, memory)):
            return None

    try:
        reading = read()
    except machine.ReadError:
        _warn_without_a_sample(con, settings, notify)
        raise
    # Not the shorter pressure interval: the time up to this sample was watched at the normal one.
    minutes = settings["interval_min"]
    found, unreadable, fields = read_sessions()
    found = found + remembered_sessions(con, reading.procs, found)
    owned, _ = owners.assign(reading.procs, found, reading.wall_ft,
                             monitor_pid=os.getpid() if monitor_pid is None else monitor_pid)
    uss = {p: uss_of(reading.procs[p]) for o in owned if o["kind"] in USS_KINDS for p in o["pids"]}

    ts = machine.ft_to_ms(reading.wall_ft)
    with store.transaction(con):
        prev = store.previous(con)
        if (prev.run if prev else None) != (last[0] if last else None):
            return None  # another run stored a sample meanwhile, covering the same time
        while con.execute("SELECT 1 FROM sample WHERE ts_ms = ?", (ts,)).fetchone():
            ts += 1  # only after the wall clock moved back onto an earlier sample
        use = usage.measure(reading, prev, minutes)
        recent = {k for k, in con.execute(
            "SELECT key FROM owner WHERE kind = 'program' AND last_big_ms > ?", (ts - STAYS_BIG_MS,))}
        rows = fold_small(owner_rows(owned, reading, use, uss), recent, use)
        run = prev.run + 1 if prev else 1
        _write(con, ts, run, reading, rows, use, uss, minutes, prev, round((time.perf_counter() - began) * 1000))
        _note_format(con, ts, unreadable, fields)
        if prev and prev.boot == reading.boot:
            _note_missing(con, ts, reading.awake - prev.awake, minutes)
        if prev and reading.wall_ft < prev.wall_ft:
            store.add_event(con, ts, "clock-moved-back", "%d s" % ((prev.wall_ft - reading.wall_ft) // 10_000_000))
        store.save_state(con, run, reading)

    _warn(con, ts, reading.memory, [(r["kind"], r["label"], r["commit"]) for r in rows], settings, notify)
    _clean_up_daily(con, ts, prev, settings)
    return ts


def _clean_up_daily(con, ts, prev, settings):
    # After a day without samples the clock may be wrong, so wait for the next run to agree.
    if prev is None or not 0 <= ts - machine.ft_to_ms(prev.wall_ft) < store.DAY_MS:
        return
    if 0 <= ts - store.note(con, "rolled_up_ms", 0) < store.DAY_MS:
        return
    store.roll_up(con, ts, settings["retention_days"])
    if settings["title_days"]:
        store.forget_titles(con, store.titles_before(settings["title_days"], ts))
    with store.transaction(con):
        store.set_note(con, "rolled_up_ms", ts)
    if not store.scrub(con):
        store.add_event(con, ts, "titles-not-scrubbed", "the database was in use, or the disk is nearly full")
