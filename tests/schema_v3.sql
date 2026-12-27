-- Schema version 3, from version 0.3.0. Upgrade tests start here. Never edit it.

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
CREATE TABLE helper_sample (           -- what a Codex tree consists of. Not rolled up into hours
  ts_ms INTEGER NOT NULL, owner_id INTEGER NOT NULL, name TEXT NOT NULL,
  copies INTEGER NOT NULL, procs INTEGER NOT NULL,
  ram_mb REAL NOT NULL, commit_mb REAL NOT NULL, uss_mb REAL, cpu_pct REAL,
  oldest_ms INTEGER, newest_ms INTEGER,  -- when the oldest and the newest copy started
  PRIMARY KEY (ts_ms, owner_id, name)) WITHOUT ROWID;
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
