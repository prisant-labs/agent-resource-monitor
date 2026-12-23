"""The SQLite database: schema, settings, and rolling old samples up into hours."""

import contextlib
import json
import sqlite3
import time

from . import paths
from .usage import Previous

SCHEMA_VERSION = 2
BUSY_TIMEOUT_S = 30
HOUR_MS = 3_600_000
DAY_MS = 24 * HOUR_MS

HELPER_SAMPLE = """
CREATE TABLE helper_sample (           -- what a Codex tree consists of. Not rolled up into hours
  ts_ms INTEGER NOT NULL, owner_id INTEGER NOT NULL, name TEXT NOT NULL,
  copies INTEGER NOT NULL, procs INTEGER NOT NULL,
  ram_mb REAL NOT NULL, commit_mb REAL NOT NULL, uss_mb REAL, cpu_pct REAL,
  oldest_ms INTEGER, newest_ms INTEGER,  -- when the oldest and the newest copy started
  PRIMARY KEY (ts_ms, owner_id, name)) WITHOUT ROWID;
"""

SCHEMA = """
CREATE TABLE sample (
  ts_ms INTEGER PRIMARY KEY, run INTEGER NOT NULL,
  weight_ms INTEGER NOT NULL,          -- how much time this sample stands for in an average
  elapsed_ms INTEGER,                  -- awake time CPU and GPU cover, NULL without a baseline
  ram_total_mb REAL NOT NULL, ram_used_mb REAL NOT NULL,
  commit_limit_mb REAL NOT NULL, commit_used_mb REAL NOT NULL,
  no_process_mb REAL NOT NULL,         -- committed memory that no process holds
  cpu_pct REAL, cpu_unowned_pct REAL, gpu_pct REAL, gpu_mb REAL,
  process_count INTEGER NOT NULL, took_ms INTEGER NOT NULL);

CREATE TABLE owner (
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, key TEXT NOT NULL, label TEXT NOT NULL, detail TEXT,
  first_seen_ms INTEGER NOT NULL, last_seen_ms INTEGER NOT NULL,
  last_big_ms INTEGER,                 -- when a program last passed the size threshold
  UNIQUE (kind, key));

CREATE TABLE owner_sample (
  ts_ms INTEGER NOT NULL, owner_id INTEGER NOT NULL, procs INTEGER NOT NULL,
  ram_mb REAL NOT NULL, commit_mb REAL NOT NULL, uss_mb REAL, uss_estimated INTEGER,
  cpu_pct REAL, gpu_pct REAL, gpu_mb REAL,
  PRIMARY KEY (ts_ms, owner_id)) WITHOUT ROWID;

CREATE TABLE session (
  session_id TEXT PRIMARY KEY, pid INTEGER NOT NULL, start_ft INTEGER NOT NULL, title TEXT, cwd TEXT,
  entrypoint TEXT, status TEXT, status_at_ms INTEGER,
  first_seen_ms INTEGER NOT NULL, last_seen_ms INTEGER NOT NULL);

CREATE TABLE sample_hour (
  hour_ms INTEGER PRIMARY KEY, n INTEGER NOT NULL,
  weight_ms INTEGER NOT NULL, cpu_weight_ms INTEGER NOT NULL, gpu_weight_ms INTEGER NOT NULL,
  gpu_mb_weight_ms INTEGER NOT NULL,
  ram_total_mb REAL NOT NULL, commit_limit_mb REAL NOT NULL,
  ram_used_sum REAL NOT NULL, commit_used_sum REAL NOT NULL, no_process_sum REAL NOT NULL,
  cpu_sum REAL NOT NULL, cpu_unowned_sum REAL NOT NULL, gpu_sum REAL NOT NULL, gpu_mb_sum REAL NOT NULL,
  ram_used_max REAL, commit_used_max REAL, cpu_max REAL, gpu_max REAL, gpu_mb_max REAL);

CREATE TABLE owner_hour (
  hour_ms INTEGER NOT NULL, owner_id INTEGER NOT NULL, n INTEGER NOT NULL,
  ram_sum REAL NOT NULL, commit_sum REAL NOT NULL, uss_sum REAL NOT NULL,
  cpu_sum REAL NOT NULL, gpu_sum REAL NOT NULL, gpu_mb_sum REAL NOT NULL,
  ram_max REAL, commit_max REAL, uss_max REAL, cpu_max REAL, gpu_max REAL, gpu_mb_max REAL,
  PRIMARY KEY (hour_ms, owner_id)) WITHOUT ROWID;

CREATE TABLE run_state (
  id INTEGER PRIMARY KEY CHECK (id = 1), run INTEGER NOT NULL, wall_ft INTEGER NOT NULL,
  awake INTEGER NOT NULL, boot INTEGER NOT NULL, idle INTEGER NOT NULL, total INTEGER NOT NULL,
  gpu_ok INTEGER NOT NULL);
CREATE TABLE proc_counter (pid INTEGER PRIMARY KEY, start_ft INTEGER NOT NULL, cpu INTEGER NOT NULL);
CREATE TABLE gpu_counter (
  pid INTEGER NOT NULL, engine TEXT NOT NULL, start_ft INTEGER NOT NULL, running INTEGER NOT NULL,
  PRIMARY KEY (pid, engine)) WITHOUT ROWID;

CREATE TABLE activity (                -- what was done in this tool. Rows are never deleted
  id INTEGER PRIMARY KEY, ts_ms INTEGER NOT NULL, kind TEXT NOT NULL, target_kind TEXT, target_key TEXT,
  title TEXT, pids TEXT, would_free_mb REAL, outcome TEXT, checks TEXT, detail TEXT);
CREATE TABLE event (id INTEGER PRIMARY KEY, ts_ms INTEGER NOT NULL, kind TEXT NOT NULL, detail TEXT);
CREATE TABLE setting (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE note (key TEXT PRIMARY KEY, value TEXT NOT NULL);  -- the collector's own memory
""" + HELPER_SAMPLE

# What brings a database of each older version up to the next one.
MIGRATIONS = {1: HELPER_SAMPLE}


class SchemaError(Exception):
    pass


def now_ms():
    return time.time_ns() // 1_000_000


@contextlib.contextmanager
def transaction(con):
    """Take the write lock at once, so what is read inside cannot change before the write."""
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
    except BaseException:
        con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")


def _run_all(con, sql):
    # executescript would commit first, so run the statements one by one.
    code = "\n".join(line.split("--")[0] for line in sql.splitlines())
    for statement in code.split(";"):
        if statement.strip():
            con.execute(statement)


def _upgrade(con):
    """Create the tables, or bring an older database up to date, all in one transaction."""
    with transaction(con):
        version = _version(con)  # read again: another run may have done it while this one waited
        if version == 0:
            _run_all(con, SCHEMA)
            version = SCHEMA_VERSION
        while version < SCHEMA_VERSION:
            _run_all(con, MIGRATIONS[version])
            version += 1
        con.execute("PRAGMA user_version = %d" % version)


def connect(path=None):
    """Open the database, creating or upgrading it if needed. WAL lets the page read during a write."""
    path = paths.db_path() if path is None else path
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=BUSY_TIMEOUT_S, isolation_level=None)
    try:
        _use_wal(con)
        con.execute("PRAGMA synchronous = NORMAL")
        if 0 <= _version(con) < SCHEMA_VERSION:
            _upgrade(con)
        if _version(con) != SCHEMA_VERSION:
            raise SchemaError("%s has schema version %d, but this version of the tool needs %d" % (
                path, _version(con), SCHEMA_VERSION))
    except BaseException:
        con.close()
        raise
    return con


def _use_wal(con):
    # SQLite ignores the busy timeout for this one statement, so two first runs can collide.
    give_up = time.monotonic() + BUSY_TIMEOUT_S
    while True:
        try:
            con.execute("PRAGMA journal_mode = WAL")
            return
        except sqlite3.OperationalError as e:
            if "locked" not in str(e) or time.monotonic() > give_up:
                raise
            time.sleep(0.05)


def _version(con):
    return con.execute("PRAGMA user_version").fetchone()[0]


# ---------- settings and notes ----------

# name: (default, smallest, largest)
NUMBER_SETTINGS = {
    "interval_min": (5, 1, 60),
    "pressure_interval_min": (1, 1, 60),
    "pressure_commit_pct": (85, 1, 100),
    "warn_commit_pct": (85, 1, 100),  # 100 turns the warning off
    "retention_days": (90, 1, 3650),
    "title_days": (0, 0, 3650),       # 0 keeps session titles and folders
    "idle_hours": (24, 1, 8760),
}
DEFAULTS = {**{k: v[0] for k, v in NUMBER_SETTINGS.items()}, "never_stop": []}


def valid_setting(key, value):
    if key in NUMBER_SETTINGS:
        _, low, high = NUMBER_SETTINGS[key]
        return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high
    return key == "never_stop" and isinstance(value, list) and all(isinstance(v, str) and v for v in value)


def settings(con):
    """Every setting. A stored value that is not valid falls back to its default."""
    out = dict(DEFAULTS)
    for key, text in con.execute("SELECT key, value FROM setting"):
        with contextlib.suppress(ValueError):
            value = json.loads(text)
            if valid_setting(key, value):
                out[key] = value
    return out


def change_setting(con, key, value):
    """Store one setting and record the change in the activity log."""
    if not valid_setting(key, value):
        raise ValueError("not a valid value for %s: %r" % (key, value))
    with transaction(con):
        old = settings(con)[key]
        con.execute("INSERT INTO setting VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                    (key, json.dumps(value)))
        con.execute("INSERT INTO activity (ts_ms, kind, target_kind, target_key, outcome, detail) "
                    "VALUES (?, 'setting', 'setting', ?, 'changed', ?)",
                    (now_ms(), key, json.dumps({"from": old, "to": value})))


def note(con, key, default=None):
    row = con.execute("SELECT value FROM note WHERE key = ?", (key,)).fetchone()
    return default if row is None else json.loads(row[0])


def set_note(con, key, value):
    con.execute("INSERT INTO note VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value)))


def add_event(con, ts_ms, kind, detail):
    con.execute("INSERT INTO event (ts_ms, kind, detail) VALUES (?, ?, ?)", (ts_ms, kind, detail))


# ---------- forgetting titles ----------

FORGOTTEN = "Forgotten session"
_OLD_TITLES = "last_seen_ms < ? AND (title IS NOT NULL OR cwd IS NOT NULL)"


def titles_before(days, now):
    """The moment before which a session counts as not seen for `days`. 0 means every session."""
    return now - days * DAY_MS if days else 2**63 - 1


def count_titles(con, before_ms):
    return con.execute("SELECT COUNT(*) FROM session WHERE " + _OLD_TITLES, (before_ms,)).fetchone()[0]


def forget_titles(con, before_ms, days=None):
    """Drop the title and folder of sessions last seen before a moment. Returns how many.

    Their figures stay. Call `scrub` afterwards, because the old text is still in the file.
    `days` is what a person asked for, and puts the action in the activity log.
    """
    with transaction(con):
        count = con.execute("UPDATE session SET title = NULL, cwd = NULL WHERE " + _OLD_TITLES, (before_ms,)).rowcount
        con.execute("UPDATE owner SET label = ? WHERE kind = 'session' AND detail IS NULL AND last_seen_ms < ?",
                    (FORGOTTEN, before_ms))
        if count:  # numbered, so a scrub already under way cannot count as this one's
            set_note(con, "scrub_asked", note(con, "scrub_asked", 0) + 1)
        if days is not None:
            con.execute("INSERT INTO activity (ts_ms, kind, target_kind, outcome, detail) "
                        "VALUES (?, 'forget-titles', 'session', 'done', ?)",
                        (now_ms(), json.dumps({"not_seen_for_days": days, "sessions": count})))
    return count


def scrub(con):
    """Rewrite the file without the text that forgotten titles left in it. Returns whether it worked.

    SQLite keeps old text in unused parts of its file and in the write-ahead log. Until this
    succeeds the request stays open, so the daily clean-up tries again.
    """
    asked = note(con, "scrub_asked", 0)
    if note(con, "scrub_done", 0) >= asked:
        return True
    try:
        con.execute("VACUUM")
        busy = con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
    except sqlite3.OperationalError:  # in use, or no room for the copy that VACUUM makes
        return False
    if busy:
        return False
    with transaction(con):
        set_note(con, "scrub_done", max(asked, note(con, "scrub_done", 0)))
    return True


# ---------- the previous run ----------

def last_run(con):
    """(run, wall_ft, awake), or None before the first sample."""
    return con.execute("SELECT run, wall_ft, awake FROM run_state").fetchone()


def last_sample(con):
    """The time of the last run's sample, or None. Not the newest time: the clock can move back."""
    row = con.execute("SELECT ts_ms FROM sample JOIN run_state USING (run) ORDER BY ts_ms DESC LIMIT 1").fetchone()
    return None if row is None else row[0]


def previous(con):
    row = con.execute("SELECT run, wall_ft, awake, boot, idle, total, gpu_ok FROM run_state").fetchone()
    if row is None:
        return None
    return Previous(
        *row[:6], gpu_ok=bool(row[6]),
        cpu={pid: (start, cpu) for pid, start, cpu in con.execute("SELECT pid, start_ft, cpu FROM proc_counter")},
        gpu={(pid, engine): (start, running) for pid, engine, start, running in con.execute(
            "SELECT pid, engine, start_ft, running FROM gpu_counter")})


def save_state(con, run, reading):
    """Replace the stored counters with this run's."""
    con.execute("INSERT OR REPLACE INTO run_state VALUES (1, ?, ?, ?, ?, ?, ?, ?)", (
        run, reading.wall_ft, reading.awake, reading.boot, reading.idle, reading.total, int(reading.gpu.ok)))
    con.execute("DELETE FROM proc_counter")
    con.executemany("INSERT INTO proc_counter VALUES (?, ?, ?)",
                    [(p["pid"], p["start"], p["cpu"]) for p in reading.procs.values()])
    con.execute("DELETE FROM gpu_counter")
    con.executemany("INSERT INTO gpu_counter VALUES (?, ?, ?, ?)", [
        (pid, engine, reading.procs[pid]["start"], running)
        for (pid, engine), running in reading.gpu.engines.items() if pid in reading.procs])


# ---------- roll-up ----------

# Each hour keeps weighted sums, not averages, so two partial roll-ups of one hour simply add.
# An owner's average is its sum divided by the hour's weight in sample_hour, not by its own
# sample count: an owner that ran for half the hour used half as much on average.
_ROLL_SAMPLE = """
INSERT INTO sample_hour
SELECT ts_ms / 3600000 * 3600000 AS hour, COUNT(*), SUM(weight_ms),
  TOTAL(weight_ms * (cpu_pct IS NOT NULL)), TOTAL(weight_ms * (gpu_pct IS NOT NULL)),
  TOTAL(weight_ms * (gpu_mb IS NOT NULL)),
  MAX(ram_total_mb), MAX(commit_limit_mb),
  TOTAL(ram_used_mb * weight_ms), TOTAL(commit_used_mb * weight_ms), TOTAL(no_process_mb * weight_ms),
  TOTAL(cpu_pct * weight_ms), TOTAL(cpu_unowned_pct * weight_ms), TOTAL(gpu_pct * weight_ms),
  TOTAL(gpu_mb * weight_ms),
  MAX(ram_used_mb), MAX(commit_used_mb), MAX(cpu_pct), MAX(gpu_pct), MAX(gpu_mb)
FROM sample WHERE ts_ms >= ? AND ts_ms < ? GROUP BY hour
"""
_ROLL_OWNER = """
INSERT INTO owner_hour
SELECT o.ts_ms / 3600000 * 3600000 AS hour, o.owner_id, COUNT(*),
  TOTAL(o.ram_mb * s.weight_ms), TOTAL(o.commit_mb * s.weight_ms), TOTAL(o.uss_mb * s.weight_ms),
  TOTAL(o.cpu_pct * s.weight_ms), TOTAL(o.gpu_pct * s.weight_ms), TOTAL(o.gpu_mb * s.weight_ms),
  MAX(o.ram_mb), MAX(o.commit_mb), MAX(o.uss_mb), MAX(o.cpu_pct), MAX(o.gpu_pct), MAX(o.gpu_mb)
FROM owner_sample o JOIN sample s USING (ts_ms) WHERE o.ts_ms >= ? AND o.ts_ms < ? GROUP BY hour, o.owner_id
"""


def _merge(con, table, keys):
    """The ON CONFLICT clause that adds counts and sums and keeps the larger maximum."""
    parts = []
    for (name,) in con.execute("SELECT name FROM pragma_table_info(?)", (table,)):
        if name in keys:
            continue
        if name.endswith("_max") or name in ("ram_total_mb", "commit_limit_mb"):
            parts.append("{0} = MAX(COALESCE({0}, excluded.{0}), COALESCE(excluded.{0}, {0}))".format(name))
        else:
            parts.append("{0} = {0} + excluded.{0}".format(name))
    return " ON CONFLICT (%s) DO UPDATE SET %s" % (", ".join(keys), ", ".join(parts))


def roll_up(con, now, retention_days):
    """Move whole hours older than the retention into the hourly tables, one day at a time.

    Returns how many samples moved. The activity log is not touched.
    """
    cutoff = (now - retention_days * DAY_MS) // HOUR_MS * HOUR_MS
    owner_sql = _ROLL_OWNER + _merge(con, "owner_hour", ("hour_ms", "owner_id"))
    sample_sql = _ROLL_SAMPLE + _merge(con, "sample_hour", ("hour_ms",))
    moved = 0
    while True:
        first = con.execute("SELECT MIN(ts_ms) FROM sample WHERE ts_ms < ?", (cutoff,)).fetchone()[0]
        if first is None:
            return moved
        span = (first, min(first // DAY_MS * DAY_MS + DAY_MS, cutoff))
        with transaction(con):
            con.execute(owner_sql, span)
            con.execute(sample_sql, span)
            con.execute("DELETE FROM owner_sample WHERE ts_ms >= ? AND ts_ms < ?", span)
            con.execute("DELETE FROM helper_sample WHERE ts_ms >= ? AND ts_ms < ?", span)
            moved += con.execute("DELETE FROM sample WHERE ts_ms >= ? AND ts_ms < ?", span).rowcount
