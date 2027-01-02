"""The SQLite database: schema, settings, and rolling old samples up into hours."""

import contextlib
import hashlib
import json
import os
import re
import sqlite3
import time

from . import paths
from .owners import APPS
from .usage import Previous

SCHEMA_VERSION = 4
BUSY_TIMEOUT_S = 30
HOUR_MS = 3_600_000
DAY_MS = 24 * HOUR_MS

HELPER_SAMPLE = """
CREATE TABLE helper_sample (           -- what Codex started in a row of any kind. Not rolled up into hours
  ts_ms INTEGER NOT NULL, owner_id INTEGER NOT NULL, name TEXT NOT NULL,
  copies INTEGER NOT NULL, procs INTEGER NOT NULL,
  ram_mb REAL NOT NULL, commit_mb REAL NOT NULL, uss_mb REAL, cpu_pct REAL,
  oldest_ms INTEGER, newest_ms INTEGER,  -- when the oldest and the newest copy started
  PRIMARY KEY (ts_ms, owner_id, name)) WITHOUT ROWID;
"""

SLOWDOWN = """
CREATE TABLE totals (                  -- a moment when a full reading was tried and failed, so its owners are not known
  ts_ms INTEGER PRIMARY KEY, cpu_pct REAL,
  ram_total_mb REAL NOT NULL, ram_used_mb REAL NOT NULL,
  commit_limit_mb REAL NOT NULL, commit_used_mb REAL NOT NULL);
CREATE TABLE slowdown (
  id INTEGER PRIMARY KEY, start_ms INTEGER NOT NULL,
  last_ms INTEGER NOT NULL,            -- the last time a limit was reached
  end_ms INTEGER,                      -- NULL while it lasts
  why TEXT NOT NULL,                   -- which limits were reached: cpu, ram or cpu+ram
  cpu_peak_pct REAL, ram_peak_pct REAL NOT NULL,
  weight_ms INTEGER NOT NULL,          -- how much of it the samples behind its causes cover
  unowned_sum REAL NOT NULL);          -- processor use that no owner was found for, times the weight
CREATE TABLE slowdown_cause (          -- three for each slowdown, and more candidates while it lasts
  id INTEGER PRIMARY KEY, slowdown_id INTEGER NOT NULL, owner_id INTEGER NOT NULL,
  hash TEXT,                           -- tells candidates apart. NULL once the slowdown is over
  program TEXT NOT NULL,
  script TEXT,                         -- a file name, for the three main causes only
  cpu_sum REAL NOT NULL, ram_sum REAL NOT NULL,
  UNIQUE (slowdown_id, owner_id, hash));
"""

# Every sample since version 4 has a row for each origin, also when it used nothing. A sample without rows
# was stored by an older version, so nobody looked: that is not the same as none.
ORIGINS = """
CREATE TABLE origin_sample (           -- what ChatGPT and Codex used together, by what started them
  ts_ms INTEGER NOT NULL, origin TEXT NOT NULL, procs INTEGER NOT NULL, copies INTEGER NOT NULL,
  commit_mb REAL NOT NULL, cpu_pct REAL,
  PRIMARY KEY (ts_ms, origin)) WITHOUT ROWID;
CREATE TABLE origin_hour (             -- its weights are those of the samples that have such rows
  hour_ms INTEGER NOT NULL, origin TEXT NOT NULL, weight_ms INTEGER NOT NULL, cpu_weight_ms INTEGER NOT NULL,
  procs_sum REAL NOT NULL, copies_sum REAL NOT NULL, commit_sum REAL NOT NULL, cpu_sum REAL NOT NULL,
  commit_max REAL, cpu_max REAL,
  PRIMARY KEY (hour_ms, origin)) WITHOUT ROWID;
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
""" + HELPER_SAMPLE + SLOWDOWN + ORIGINS

# Every kind of event and of activity. tests/test_words.py fails when the code uses one that is not here.
EVENTS = ("memory-warning", "warning-not-shown", "samples-missed", "clock-moved-back", "session-files-unreadable",
          "session-fields-missing", "session-fields-new", "titles-not-scrubbed", "slow-reading", "summary-failed")
ACTIVITIES = ("stop", "setting", "forget-titles")

# What brings a database of each older version up to the next one.
MIGRATIONS = {1: HELPER_SAMPLE, 2: SLOWDOWN, 3: ORIGINS}

# The copy that is made before such a step, named after the old version. It holds session titles, so it is not kept
# for good. The pattern also fits a copy that was cut short, and the files that SQLite puts beside one.
COPY_DAYS = 30
_COPY = re.compile(r"monitor-before-form-[0-9]+(-newer)?\.db(\.part)?(-journal|-wal|-shm)?")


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


def _upgrade(con, path):
    """Create the tables, or bring an older database up to date, all in one transaction.

    An older database is copied first. Without a copy nothing is changed.
    """
    with transaction(con):
        version = _version(con)  # read again: another run may have done it while this one waited
        if version == 0:
            _run_all(con, SCHEMA)
            version = SCHEMA_VERSION
        if version < SCHEMA_VERSION:
            _copy_first(path, version)
        while version < SCHEMA_VERSION:
            _run_all(con, MIGRATIONS[version])
            version += 1
        con.execute("PRAGMA user_version = %d" % version)


def _copy_first(path, version):
    """Copy the database beside itself. Call this with the write lock held, so that the copy is what will be changed.

    It gets its name when it is complete, so a run that is cut short never leaves half a copy under that name. An
    earlier copy stays as it is, because it may be the only one of its time. The new one then gets a second name.
    """
    target = path.with_name("monitor-before-form-%d.db" % version)
    if target.exists():
        target = path.with_name("monitor-before-form-%d-newer.db" % version)
    part = target.with_name(target.name + ".part")
    try:
        _drop(part)  # a journal left beside it would be taken for the journal of the new file
        # Not through the connection that holds the lock: SQLite then reports "busy" for ever.
        with contextlib.closing(sqlite3.connect(path, timeout=BUSY_TIMEOUT_S)) as source, \
                contextlib.closing(sqlite3.connect(part)) as copy:
            source.backup(copy, progress=_Patience(BUSY_TIMEOUT_S))
            if _version(copy) != version:
                raise sqlite3.DatabaseError("the copy is not complete")
        os.replace(part, target)
    except (sqlite3.Error, OSError) as e:
        raise SchemaError("This version changes the form of the history and makes a copy first. The copy could not be "
                          "made, so the history was not changed: %s" % e) from e
    finally:
        with contextlib.suppress(OSError):
            _drop(part)


class _Patience:
    """Ends a backup that stays busy. By itself it would try again without end, and keep everyone else locked out."""

    def __init__(self, seconds):
        self.until = time.monotonic() + seconds

    def __call__(self, status, left, total):
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) and time.monotonic() > self.until:
            raise sqlite3.OperationalError("the database stayed locked")


def _drop(part):
    for end in ("", "-journal", "-wal", "-shm"):
        part.with_name(part.name + end).unlink(missing_ok=True)


def drop_old_copies(con, now):
    """Delete the copies made before a change of form that are older than COPY_DAYS. Every other file stays.

    The folder is that of the open database, so that a test can never reach the real one.
    """
    file = con.execute("SELECT file FROM pragma_database_list WHERE name = 'main'").fetchone()[0]
    if not file:
        return
    with contextlib.suppress(OSError), os.scandir(os.path.dirname(file)) as entries:
        for entry in entries:
            # One that is in use stays until the next day.
            with contextlib.suppress(OSError):
                if _COPY.fullmatch(entry.name) and entry.is_file(follow_symlinks=False) \
                        and now - entry.stat(follow_symlinks=False).st_mtime * 1000 > COPY_DAYS * DAY_MS:
                    os.unlink(entry.path)


def connect(path=None):
    """Open the database, creating or upgrading it if needed. WAL lets the page read during a write."""
    path = paths.db_path() if path is None else path
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=BUSY_TIMEOUT_S, isolation_level=None)
    try:
        _use_wal(con)
        con.execute("PRAGMA synchronous = NORMAL")
        if 0 <= _version(con) < SCHEMA_VERSION:
            _upgrade(con, path)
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
    "slow_cpu_pct": (90, 1, 100),     # processor use that makes a slowdown. 100 turns it off
    "slow_ram_pct": (95, 1, 100),     # the same for RAM in use
    "retention_days": (90, 1, 3650),
    "title_days": (0, 0, 3650),       # 0 keeps session titles and folders
    "idle_hours": (24, 1, 8760),
    "codex_jobs": (0, 0, 1),          # 1 lets the screen read which sessions gave jobs to the Codex plugin
}
DEFAULTS = {**{k: v[0] for k, v in NUMBER_SETTINGS.items()}, "never_stop": []}
# What a person reads about each: a name, the unit, and what it does.
SETTING_TEXT = {
    "interval_min": ("Time between samples", "minutes", "How often the recorder stores what uses this PC."),
    "pressure_interval_min": ("Time between samples when it is tight", "minutes",
                              "Used while memory is nearly full, and during a slowdown."),
    "pressure_commit_pct": ("Memory counts as nearly full at", "% of the commit limit", "From here on, samples come more often."),
    "warn_commit_pct": ("Warn about memory at", "% of the commit limit", "Shows a Windows notification. 100 turns it off."),
    "slow_cpu_pct": ("A slowdown starts at", "% processor use", "Recorded after about two minutes at this level. 100 turns it off."),
    "slow_ram_pct": ("A slowdown also starts at", "% RAM in use", "Recorded after about two minutes at this level. 100 turns it off."),
    "idle_hours": ("A session is idle for long after", "hours", "Marks sessions on this page. Nothing is stopped by itself."),
    "codex_jobs": ("Read the jobs of the Codex plugin", "0 for no, 1 for yes",
                   "Shows which Claude sessions gave jobs to the Codex plugin since its server started. The file that says so also holds a piece of each task, which is not kept."),
    "retention_days": ("Keep every sample for", "days", "After that, only an average for each hour is kept."),
    "title_days": ("Forget session titles after", "days", "Deletes titles, folders and script names. 0 keeps them."),
    "never_stop": ("Never stop", "", "Nothing with one of these words in its title, folder or program names can be stopped. Whatever it was started from is protected too."),
}
# These can delete what cannot be brought back, so they are changed with the command only.
COMMAND_ONLY = ("retention_days", "title_days")
MAX_WORD = 100


class Refused(ValueError):
    """A change that was not made, with the reason as a sentence for the person who asked."""


def valid_setting(key, value):
    if key in NUMBER_SETTINGS:
        _, low, high = NUMBER_SETTINGS[key]
        return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high
    return key == "never_stop" and isinstance(value, list) and all(isinstance(v, str) and v for v in value)


def refusal(key, value):
    """Why a value cannot be stored, as a sentence, or None."""
    if valid_setting(key, value):
        return None
    if key in NUMBER_SETTINGS:
        return "%s must be a whole number from %d to %d." % (key, *NUMBER_SETTINGS[key][1:])
    return "not a valid value for %s: %r" % (key, value)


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
    if refusal(key, value):
        raise Refused(refusal(key, value))
    with transaction(con):
        old = settings(con)[key]
        if value != old:
            _keep_setting(con, key, value, {"from": old, "to": value})


def _keep_setting(con, key, value, change):
    con.execute("INSERT INTO setting VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value)))
    con.execute("INSERT INTO activity (ts_ms, kind, target_kind, target_key, outcome, detail) "
                "VALUES (?, 'setting', 'setting', ?, 'changed', ?)", (now_ms(), key, json.dumps(change)))


def add_never_stop(con, word):
    """Protect one more word. The list is read and written in one step, so that no other change is lost."""
    word = word.strip()
    if not word or len(word) > MAX_WORD or not word.isprintable():
        raise Refused("A word needs 1 to %d ordinary characters." % MAX_WORD)
    with transaction(con):
        words = settings(con)["never_stop"]
        if word.lower() not in (w.lower() for w in words):
            _keep_setting(con, "never_stop", [*words, word], {"added": word})


def remove_never_stop(con, word):
    with transaction(con):
        words = settings(con)["never_stop"]
        if word in words:
            _keep_setting(con, "never_stop", [w for w in words if w != word], {"removed": word})


def note(con, key, default=None):
    row = con.execute("SELECT value FROM note WHERE key = ?", (key,)).fetchone()
    return default if row is None else json.loads(row[0])


def set_note(con, key, value):
    con.execute("INSERT INTO note VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value)))


def add_event(con, ts_ms, kind, detail):
    con.execute("INSERT INTO event (ts_ms, kind, detail) VALUES (?, ?, ?)", (ts_ms, kind, detail))


# ---------- how the page looks ----------

# What the page may keep between two starts. Only fixed words are ever stored: never a search or
# a folder, which `forget-titles` could not delete here. The first word of each is the default.
VIEW = {
    "tab": ("overview", "processes", "history", "activity", "settings", "about"),
    "app": ("all", *APPS),
    "state": ("any", "long", "busy", "waiting"),
    "group": ("none", "app", "folder", "parent", "state"),
    "rows": ("comfortable", "compact"),
    "theme": ("windows", "light", "dark"),
    "nav": ("wide", "narrow"),
}


def valid_view(choices):
    """Whether these are one or more choices, all of them known words."""
    return isinstance(choices, dict) and bool(choices) and all(k in VIEW and choices[k] in VIEW[k] for k in choices)


def keep_view(con, choices):
    """Change some choices and leave the others, which another window may have changed."""
    with transaction(con):
        set_note(con, "view", {**view(con), **choices})


def view(con):
    """The choices to start the page with."""
    kept = note(con, "view")
    kept = kept if isinstance(kept, dict) else {}
    return {k: kept[k] if kept.get(k) in words else words[0] for k, words in VIEW.items()}


# ---------- forgetting titles ----------

FORGOTTEN = "Forgotten session"
_OLD_TITLES = "last_seen_ms < ? AND (title IS NOT NULL OR cwd IS NOT NULL)"


def titles_before(days, now):
    """The moment before which a session counts as not seen for `days`. 0 means every session."""
    return now - days * DAY_MS if days else 2**63 - 1


def count_titles(con, before_ms):
    return con.execute("SELECT COUNT(*) FROM session WHERE " + _OLD_TITLES, (before_ms,)).fetchone()[0]


_OLD_SCRIPTS = "script IS NOT NULL AND slowdown_id IN (SELECT id FROM slowdown WHERE last_ms < ?)"


def count_scripts(con, before_ms):
    return con.execute("SELECT COUNT(*) FROM slowdown_cause WHERE " + _OLD_SCRIPTS, (before_ms,)).fetchone()[0]


def forget_titles(con, before_ms, days=None):
    """Drop the title and folder of sessions last seen before a moment, and the script names of
    slowdowns that were over by then. Returns how many sessions and how many script names.

    Their figures stay. Call `scrub` afterwards, because the old text is still in the file.
    `days` is what a person asked for, and puts the action in the activity log.
    """
    with transaction(con):
        count = con.execute("UPDATE session SET title = NULL, cwd = NULL WHERE " + _OLD_TITLES, (before_ms,)).rowcount
        con.execute("UPDATE owner SET label = ? WHERE kind = 'session' AND detail IS NULL AND last_seen_ms < ?",
                    (FORGOTTEN, before_ms))
        scripts = con.execute("UPDATE slowdown_cause SET script = NULL WHERE " + _OLD_SCRIPTS, (before_ms,)).rowcount
        if count or scripts:
            _ask_for_a_scrub(con)
        if days is not None:
            con.execute("INSERT INTO activity (ts_ms, kind, target_kind, outcome, detail) "
                        "VALUES (?, 'forget-titles', 'session', 'done', ?)",
                        (now_ms(), json.dumps({"not_seen_for_days": days, "sessions": count, "scripts": scripts})))
    return count, scripts


def _ask_for_a_scrub(con):
    """Have the daily clean-up rewrite the file, which still holds text that was just deleted."""
    # Numbered, so a scrub already under way cannot count as this one's.
    set_note(con, "scrub_asked", note(con, "scrub_asked", 0) + 1)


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


def last_boot(con):
    """The start time of PID 4 at the last sample, which tells one start of the PC from another, or None."""
    row = con.execute("SELECT boot FROM run_state").fetchone()
    return row and row[0]


def last_sample(con):
    """The time of the last run's sample, or None. Not the newest time: the clock can move back."""
    row = con.execute("SELECT ts_ms FROM sample JOIN run_state USING (run) ORDER BY ts_ms DESC LIMIT 1").fetchone()
    return None if row is None else row[0]


def last_totals(con):
    """Since when full readings have been tried without success, or None when the last one succeeded."""
    row = con.execute("SELECT MIN(ts_ms) FROM totals WHERE ts_ms > ?", (last_sample(con) or 0,)).fetchone()
    return row[0]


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
  MAX(ram_total_mb), MIN(commit_limit_mb),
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
_ROLL_ORIGIN = """
INSERT INTO origin_hour
SELECT o.ts_ms / 3600000 * 3600000 AS hour, o.origin, SUM(s.weight_ms), TOTAL(s.weight_ms * (o.cpu_pct IS NOT NULL)),
  TOTAL(o.procs * s.weight_ms), TOTAL(o.copies * s.weight_ms), TOTAL(o.commit_mb * s.weight_ms), TOTAL(o.cpu_pct * s.weight_ms),
  MAX(o.commit_mb), MAX(o.cpu_pct)
FROM origin_sample o JOIN sample s USING (ts_ms) WHERE o.ts_ms >= ? AND o.ts_ms < ? GROUP BY hour, o.origin
"""


# Moments with totals only add no weight and no owners, but an hour keeps their peaks and limit.
_ROLL_TOTALS = """
UPDATE sample_hour SET commit_limit_mb = MIN(commit_limit_mb, t.limit_mb),
  commit_used_max = MAX(commit_used_max, t.used), ram_used_max = MAX(ram_used_max, t.ram),
  cpu_max = MAX(COALESCE(cpu_max, t.cpu), COALESCE(t.cpu, cpu_max))
FROM (SELECT ts_ms / 3600000 * 3600000 AS hour, MIN(commit_limit_mb) AS limit_mb, MAX(commit_used_mb) AS used,
        MAX(ram_used_mb) AS ram, MAX(cpu_pct) AS cpu FROM totals WHERE ts_ms < ? GROUP BY hour) t
WHERE hour_ms = t.hour
"""


def _merge(con, table, keys):
    """The ON CONFLICT clause that adds counts and sums, and keeps the larger maximum and the lower commit limit."""
    parts = []
    for (name,) in con.execute("SELECT name FROM pragma_table_info(?)", (table,)):
        if name in keys:
            continue
        if name == "commit_limit_mb":
            parts.append("{0} = MIN({0}, excluded.{0})".format(name))
        elif name.endswith("_max") or name == "ram_total_mb":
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
    origin_sql = _ROLL_ORIGIN + _merge(con, "origin_hour", ("hour_ms", "origin"))
    sample_sql = _ROLL_SAMPLE + _merge(con, "sample_hour", ("hour_ms",))
    moved = 0
    while True:
        first = con.execute("SELECT MIN(ts_ms) FROM sample WHERE ts_ms < ?", (cutoff,)).fetchone()[0]
        if first is None:
            # Not part of the hourly averages: the next full sample already covers this time. An hour
            # without any sample has no row to keep them in, so they stay here, where the charts find them.
            with transaction(con):
                con.execute(_ROLL_TOTALS, (cutoff,))
                con.execute("DELETE FROM totals WHERE ts_ms < ? AND ts_ms / 3600000 * 3600000 IN (SELECT hour_ms FROM sample_hour)", (cutoff,))
            return moved
        span = (first, min(first // DAY_MS * DAY_MS + DAY_MS, cutoff))
        with transaction(con):
            con.execute(owner_sql, span)
            con.execute(origin_sql, span)
            con.execute(sample_sql, span)
            con.execute("DELETE FROM owner_sample WHERE ts_ms >= ? AND ts_ms < ?", span)
            con.execute("DELETE FROM helper_sample WHERE ts_ms >= ? AND ts_ms < ?", span)
            con.execute("DELETE FROM origin_sample WHERE ts_ms >= ? AND ts_ms < ?", span)
            moved += con.execute("DELETE FROM sample WHERE ts_ms >= ? AND ts_ms < ?", span).rowcount


# ---------- slowdowns ----------

MAIN_CAUSES = 3
LEAST_PCT = 1.0          # a smaller share is not a cause
SILENT_MS = 10 * 60_000  # without news for this long, a slowdown is not shown as running

# The share that matters is that of the limit that was reached, and the larger one when both were.
_SHARE = "CASE s.why WHEN 'cpu' THEN c.cpu_sum WHEN 'ram' THEN c.ram_sum ELSE MAX(c.cpu_sum, c.ram_sum) END / MAX(s.weight_ms, 1)"
_MAIN = ("SELECT c.id FROM slowdown_cause c JOIN slowdown s ON s.id = c.slowdown_id WHERE s.id = :id AND %s >= %g "
         "ORDER BY %s DESC, c.id LIMIT %d" % (_SHARE, LEAST_PCT, _SHARE, MAIN_CAUSES))


def save_slowdown(con, state):
    """Store an open slowdown from its state, and give the state its `id`."""
    why = "+".join(state["why"])
    if "id" in state:
        con.execute("UPDATE slowdown SET last_ms = ?, why = ?, cpu_peak_pct = ?, ram_peak_pct = ? WHERE id = ?",
                    (state["end_ms"], why, state["cpu"], state["ram"], state["id"]))
    else:
        state["id"] = con.execute(
            "INSERT INTO slowdown (start_ms, last_ms, why, cpu_peak_pct, ram_peak_pct, weight_ms, unowned_sum) "
            "VALUES (?,?,?,?,?,0,0)", (state["start_ms"], state["end_ms"], why, state["cpu"], state["ram"])).lastrowid


def end_slowdown(con, state):
    """Close a slowdown, and keep only its main causes."""
    con.execute("UPDATE slowdown SET end_ms = last_ms WHERE id = ?", (state["id"],))
    others = "slowdown_id = :id AND id NOT IN (%s)" % _MAIN
    if con.execute("SELECT 1 FROM slowdown_cause WHERE script IS NOT NULL AND " + others, {"id": state["id"]}).fetchone():
        _ask_for_a_scrub(con)
    con.execute("DELETE FROM slowdown_cause WHERE " + others, {"id": state["id"]})
    con.execute("UPDATE slowdown_cause SET hash = NULL WHERE slowdown_id = ?", (state["id"],))


def add_causes(con, slowdown_id, weight_ms, unowned_pct, groups):
    """Add one sample to a slowdown. groups: (owner_id, program, script, cpu, ram), shares in percent."""
    con.execute("UPDATE slowdown SET weight_ms = weight_ms + ?, unowned_sum = unowned_sum + ? WHERE id = ?",
                (weight_ms, unowned_pct * weight_ms, slowdown_id))
    scripts = {}
    for owner_id, program, script, cpu, ram in groups:
        name = hashlib.blake2b(json.dumps([program, script]).encode("utf-8"), digest_size=8).hexdigest()
        row_id = con.execute(
            "INSERT INTO slowdown_cause (slowdown_id, owner_id, hash, program, cpu_sum, ram_sum) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT (slowdown_id, owner_id, hash) DO UPDATE SET cpu_sum = cpu_sum + excluded.cpu_sum, "
            "ram_sum = ram_sum + excluded.ram_sum RETURNING id",
            (slowdown_id, owner_id, name, program, cpu * weight_ms, ram * weight_ms)).fetchone()[0]
        scripts[row_id] = script or None
    # Only the main causes may keep the name of a script. Sums only grow, so a cause joins them in
    # a sample that it is part of, and its name is known here. The exception is a slowdown that
    # reaches a second limit, which changes the order: a name can then be missing until its next sample.
    main = [i for i, in con.execute(_MAIN, {"id": slowdown_id})]
    dropped = con.execute("UPDATE slowdown_cause SET script = NULL WHERE script IS NOT NULL AND slowdown_id = :id "
                          "AND id NOT IN (%s)" % _MAIN, {"id": slowdown_id}).rowcount
    if dropped:
        _ask_for_a_scrub(con)
    con.executemany("UPDATE slowdown_cause SET script = ? WHERE id = ?", [(scripts[i], i) for i in main if i in scripts])


def slowdowns(con, since_ms, now):
    """Slowdowns that lasted until after a moment, newest first, each with its main causes."""
    out = []
    for sid, start, last, end, why, cpu, ram, weight, unowned in con.execute(
            "SELECT id, start_ms, last_ms, end_ms, why, cpu_peak_pct, ram_peak_pct, weight_ms, unowned_sum FROM slowdown "
            "WHERE last_ms >= ? ORDER BY start_ms DESC, id DESC", (since_ms,)).fetchall():
        causes = con.execute(
            "SELECT o.kind, o.label, c.program, c.script, c.cpu_sum / ?1, c.ram_sum / ?1 FROM slowdown_cause c "
            "JOIN owner o ON o.id = c.owner_id JOIN slowdown s ON s.id = c.slowdown_id "
            "WHERE c.id IN (%s) ORDER BY %s DESC, c.id" % (_MAIN.replace(":id", "?2"), _SHARE), (max(weight, 1), sid)).fetchall()
        out.append({
            "start_ms": start, "last_ms": last, "running": end is None and now - last < SILENT_MS, "why": why,
            "cpu_peak": cpu, "ram_peak": ram, "unowned": unowned / weight if weight else None, "sampled": weight > 0,
            "causes": [{"kind": k, "owner": label, "program": program, "script": script or "",
                        "of": of, "share": c if of == "cpu" else r}
                       for k, label, program, script, c, r in causes
                       for of in ["cpu" if why == "cpu" or (why != "ram" and c >= r) else "ram"]]})
    return out
