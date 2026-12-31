"""What reaches the database, column by column, and what comes back out of it."""

import contextlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from agent_resource_monitor import __main__ as cli
from agent_resource_monitor import collector as C
from agent_resource_monitor import machine, sessions, store

from .helpers import NOW, SECOND, database, proc, reading, session, table, totals

USED = frozenset(sessions.USED_FIELDS)


def take(con, r, files=(), unreadable=0, fields=USED, uss=None, **kw):
    kw.setdefault("monitor_pid", -1)
    kw.setdefault("read_totals", lambda: totals(r))
    return C.collect(con, read=lambda: r, read_sessions=lambda: (list(files), unreadable, set(fields)),
                     uss_of=uss or (lambda row: (row["ws"] / 2, False)), **kw)


def one(con, sql, *args):
    return con.execute(sql, args).fetchone()


def row(con, ts, kind, cols):
    return one(con, "SELECT %s FROM owner_sample JOIN owner ON id = owner_id WHERE ts_ms = ? AND kind = ?" % cols, ts, kind)


ROOT = proc(301, 100, "claude.exe", priv=300, ws=200)
KID = proc(302, 301, "node.exe", priv=100, ws=60)


def gpu(engines=None, mb=None, ok=True):
    return machine.Gpu(ok=ok, engines={k: v * SECOND for k, v in (engines or {}).items()}, process_mb=mb or {},
                       adapter_mb=7.0 if ok else None)


class Stored(unittest.TestCase):

    def test_sample_columns(self):
        with database() as con:
            idle = proc(0, 0, "system idle process", cpu=0, priv=0, ws=0)
            a = take(con, reading(table(ROOT, KID)))
            self.assertEqual(a, 1_800_000_000_000)
            self.assertEqual(one(con, "SELECT weight_ms, ram_total_mb, ram_used_mb, commit_limit_mb, commit_used_mb, "
                                      "process_count FROM sample"), (300_000, 8000, 4000, 10000, 1000, 5))
            busy = dict(KID, cpu=600 * SECOND)
            b = take(con, reading(table(ROOT, busy), at_s=300, idle=2100 * SECOND, total=3000 * SECOND))
            self.assertEqual(one(con, "SELECT cpu_pct, cpu_unowned_pct FROM sample WHERE ts_ms = ?", b), (30, 10))

    def test_owner_columns(self):
        with database() as con:
            take(con, reading(table(ROOT, KID), gpu=gpu()), [session(ROOT)])
            busy = dict(KID, cpu=600 * SECOND)
            flags = iter([(10.0, False), (20.0, True)])
            b = take(con, reading(table(ROOT, busy), at_s=300, gpu=gpu({(302, "e"): 30}, {301: 4.0, 302: 6.0})),
                     [session(ROOT)], uss=lambda r: next(flags))
            self.assertEqual(row(con, b, "session", "ram_mb, commit_mb, uss_mb, uss_estimated, cpu_pct, gpu_pct, gpu_mb"),
                             (260, 400, 30, 1, 20, 10, 10))
            c = take(con, reading(table(ROOT, busy), at_s=600, gpu=gpu(ok=False)), [session(ROOT)])
            self.assertEqual(row(con, c, "session", "gpu_pct, gpu_mb"), (None, None))

    def test_small_row_is_a_sum(self):
        with database() as con:
            rows = table(proc(400, 100, "a.exe", priv=20, ws=3), proc(401, 100, "b.exe", priv=30, ws=4))
            take(con, reading(rows, gpu=gpu()))
            b = take(con, reading(rows, at_s=300, gpu=gpu({(400, "e"): 1}, {400: 1.0, 401: 2.0})))
            # system (10 MB default is 0) and explorer (10 MB) are small too
            self.assertEqual(row(con, b, "small", "procs, commit_mb, ram_mb, gpu_mb"), (4, 60, 15, 3))
            self.assertAlmostEqual(row(con, b, "small", "gpu_pct")[0], 1 / 3)

    def test_busy_cpu_or_gpu_makes_a_program_big_for_a_day(self):
        with database() as con:
            c = proc(400, 100, "cpu.exe", priv=5)
            g = proc(401, 100, "gpu.exe", priv=5)
            take(con, reading(table(c, g), gpu=gpu()))
            b = take(con, reading(table(dict(c, cpu=60 * SECOND), g), at_s=300, gpu=gpu({(401, "e"): 6})))
            for at in (600, 23 * 3600):
                ts = take(con, reading(table(dict(c, cpu=60 * SECOND), g), at_s=at, gpu=gpu({(401, "e"): 6})))
                names = {n for n, in con.execute("SELECT label FROM owner_sample JOIN owner ON id = owner_id "
                                                 "WHERE ts_ms = ?", (ts,))}
                self.assertLessEqual({"cpu.exe", "gpu.exe"}, names, at)

    def test_renamed_session_updates_and_keeps_first_seen(self):
        with database() as con:
            a = take(con, reading(table(ROOT)), [session(ROOT, title="one", status="busy")])
            b = take(con, reading(table(ROOT), at_s=300), [session(ROOT, title="two", status="idle")])
            self.assertEqual(one(con, "SELECT label FROM owner WHERE kind = 'session'"), ("two",))
            self.assertEqual(one(con, "SELECT title, status, first_seen_ms, last_seen_ms FROM session"),
                             ("two", "idle", a, b))

    def test_new_session_id_in_the_same_process_wins_over_memory(self):
        with database() as con:
            take(con, reading(table(ROOT)), [session(ROOT, "old")])
            b = take(con, reading(table(ROOT), at_s=300), [session(ROOT, "new")])
            self.assertEqual(row(con, b, "session", "key"), ("new",))

    def test_a_remembered_session_needs_the_same_start_time(self):
        with database() as con:
            take(con, reading(table(ROOT)), [session(ROOT)])
            other = proc(301, 100, "notepad.exe", 1, priv=90)
            b = take(con, reading(table(other), at_s=300))
            self.assertIsNone(row(con, b, "session", "key"))

    def test_the_default_monitor_is_this_process(self):
        with database() as con:
            me = proc(os.getpid(), 100, "python.exe", 0.01, priv=20)
            a = C.collect(con, read=lambda: reading(table(me)), read_sessions=lambda: ([], 0, set()))
            self.assertEqual(row(con, a, "monitor", "procs"), (1,))

    def test_format_events_only_on_change(self):
        with database() as con:
            take(con, reading(table()), unreadable=1)
            take(con, reading(table(), at_s=300), unreadable=1, fields=frozenset())
            take(con, reading(table(), at_s=600), unreadable=1, fields=USED | {"x"})
            take(con, reading(table(), at_s=900), unreadable=1, fields=USED)
            take(con, reading(table(), at_s=1200), unreadable=1, fields=USED | {"x"})
            self.assertEqual(con.execute("SELECT kind, detail FROM event ORDER BY id").fetchall(),
                             [("session-files-unreadable", "1"), ("session-fields-new", "x")])

    def test_roll_up_uses_the_retention_setting(self):
        with database() as con:
            take(con, reading(table()))
            take(con, reading(table(), at_s=7200))
            take(con, reading(table(), at_s=7500))
            self.assertEqual(one(con, "SELECT COUNT(*) FROM sample"), (3,))

    def test_an_unreadable_file_restores_the_session_seen_last(self):
        with database() as con:
            for at, sid in ((0, "one"), (300, "two"), (600, "one")):
                take(con, reading(table(ROOT), at_s=at), [session(ROOT, sid)])
            ts = take(con, reading(table(ROOT), at_s=900), unreadable=1)
            self.assertEqual(row(con, ts, "session", "key"), ("one",))


class GpuThroughTheDatabase(unittest.TestCase):

    def test_gpu_is_the_change_between_two_stored_runs(self):
        with database() as con:
            p = proc(400, 100, "g.exe", priv=90)
            take(con, reading(table(p), gpu=gpu({(400, "e"): 100, (999, "e"): 5})))
            b = take(con, reading(table(p), at_s=300, gpu=gpu({(400, "e"): 130, (999, "e"): 900})))
            self.assertAlmostEqual(row(con, b, "program", "gpu_pct")[0], 10)
            self.assertAlmostEqual(one(con, "SELECT gpu_pct FROM sample WHERE ts_ms = ?", b)[0], 10)

    def test_a_failed_read_is_remembered(self):
        with database() as con:
            p = proc(400, 100, "g.exe", priv=90)
            take(con, reading(table(p), gpu=gpu(ok=False)))
            b = take(con, reading(table(p), at_s=300, gpu=gpu({(400, "e"): 3000})))
            self.assertEqual(one(con, "SELECT gpu_pct FROM sample WHERE ts_ms = ?", b), (None,))

    def test_a_reused_number_does_not_inherit_the_gpu_counter(self):
        with database() as con:
            take(con, reading(table(proc(400, 100, "g.exe", priv=90)), gpu=gpu({(400, "e"): 100})))
            new = proc(400, 100, "h.exe", priv=90, start=NOW + SECOND)
            b = take(con, reading(table(new), at_s=300, gpu=gpu({(400, "e"): 130})))
            self.assertAlmostEqual(one(con, "SELECT gpu_pct FROM sample WHERE ts_ms = ?", b)[0], 100 * 130 / 300)


class CpuBounds(unittest.TestCase):

    def test_idle_time_is_not_owned_cpu(self):
        with database() as con:
            def t(idle_cpu):
                rows = table()
                rows[0] = dict(rows[0], cpu=idle_cpu)
                return rows
            take(con, reading(t(0)))
            b = take(con, reading(t(2100 * SECOND), at_s=300, idle=2100 * SECOND, total=3000 * SECOND))
            self.assertEqual(one(con, "SELECT cpu_unowned_pct FROM sample WHERE ts_ms = ?", b), (30,))

    def test_percentages_stay_between_0_and_100(self):
        with database() as con:
            p = proc(400, 100, "g.exe", priv=90)
            take(con, reading(table(p), gpu=gpu()))
            b = take(con, reading(table(dict(p, cpu=9000 * SECOND)), at_s=300, idle=3000 * SECOND,
                                  total=3000 * SECOND, gpu=gpu({(400, "e"): 900})))
            self.assertEqual(one(con, "SELECT gpu_pct, cpu_unowned_pct FROM sample WHERE ts_ms = ?", b), (100, 0))
            self.assertEqual(row(con, b, "program", "cpu_pct"), (100,))


class Pressure(unittest.TestCase):

    def test_if_due_samples_after_a_minute_under_pressure(self):
        with database() as con:
            take(con, reading(table()))
            self.assertIsNotNone(take(con, reading(table(), at_s=90, commit_used=9000), if_due=True))

    def test_the_sample_that_notices_pressure_stands_for_all_the_time_before_it(self):
        with database() as con:
            take(con, reading(table()))
            ts = take(con, reading(table(), at_s=240, commit_used=9000))
            self.assertEqual(one(con, "SELECT weight_ms, elapsed_ms FROM sample WHERE ts_ms = ?", ts), (240_000, 240_000))

    def test_pressure_does_not_shrink_the_gap_limit_of_a_long_interval(self):
        with database() as con:
            store.change_setting(con, "interval_min", 30)
            take(con, reading(table()))
            ts = take(con, reading(table(), at_s=1500, commit_used=9000, idle=SECOND, total=2 * SECOND))
            self.assertEqual(one(con, "SELECT weight_ms, cpu_pct FROM sample WHERE ts_ms = ?", ts), (1_500_000, 50))

    def interval(self, *steps, boot=None):
        """Runs and changed intervals, as (minute, new interval or None). Returns (weight, cpu, missed) of the last sample.

        boot: the minute from which on the PC was started again.
        """
        with database() as con:
            ts = None
            for at, minutes in steps:
                if minutes:
                    store.change_setting(con, "interval_min", minutes)
                kw = {"boot": 5, "awake_s": 60 * (at - boot) - 3500} if boot is not None and at >= boot else {}
                ts = take(con, reading(table(), at_s=60 * at, idle=60 * at * SECOND, total=120 * at * SECOND, **kw), if_due=True) or ts
            return (*one(con, "SELECT weight_ms / 60000, cpu_pct FROM sample WHERE ts_ms = ?", ts),
                    one(con, "SELECT COUNT(*) FROM event WHERE kind = 'samples-missed'")[0])

    def test_a_shorter_interval_does_not_shrink_the_time_before_it(self):
        self.assertEqual(self.interval((0, 5), (4, 1)), (4, 50, 0))
        self.assertEqual(self.interval((0, 60), (40, 1)), (40, 50, 0), "also when that time is long for the new interval")

    def test_a_shorter_interval_counts_from_the_next_sample_on(self):
        self.assertEqual(self.interval((0, 5), (4, 1), (8, None)), (1, 50, 1), "4 minutes are a gap now")

    def test_an_interval_that_was_raised_and_lowered_between_two_samples(self):
        self.assertEqual(self.interval((0, 5), (3, 60), (40, 5)), (40, 50, 0))

    def test_a_real_gap_is_noted_although_the_interval_changed(self):
        self.assertEqual(self.interval((0, 5), (19, 1)), (5, 50, 1))

    def test_a_gap_after_the_interval_was_lowered_is_noted(self):
        later = [(m, None) for m in (2, 3, 4)]
        self.assertEqual(self.interval((0, 60), (1, 5), *later, (100, None)), (6, None, 1), "at minute 1 a sample was due by minute 6")
        self.assertEqual(self.interval((0, 5), (1, 60), (2, 5), (100, None)), (7, None, 1))

    def test_a_sample_after_a_restart_stands_for_the_present_interval(self):
        self.assertEqual(self.interval((0, 60), (2, 5), (600, None), boot=600), (5, None, 0))
        self.assertEqual(self.interval((0, 60), (2, 5), (700, None), boot=600), (5, None, 0), "also when it has been up longer than before")


class Small(unittest.TestCase):

    def test_clock_back_onto_the_same_millisecond(self):
        with database() as con:
            take(con, reading(table()))
            take(con, reading(table(), at_s=300))
            take(con, reading(table(), at_s=0, awake_s=600))
            self.assertEqual(one(con, "SELECT COUNT(*) FROM sample"), (3,))

    def test_two_runs_with_the_same_awake_clock(self):
        with database() as con:
            take(con, reading(table()))
            self.assertIsNotNone(take(con, reading(table(), at_s=1, awake_s=0)))

    def test_unheld_memory_is_never_negative(self):
        with database() as con:
            take(con, reading(table(proc(400, 100, "a.exe", priv=2000)), commit_used=1000))
            self.assertEqual(one(con, "SELECT no_process_mb FROM sample"), (0,))

    def test_a_session_id_that_moved_leaves_the_old_process_alone(self):
        with database() as con:
            take(con, reading(table(ROOT)), [session(ROOT)])
            new = proc(310, 100, "claude.exe", 1, priv=90)
            take(con, reading(table(ROOT, new), at_s=300), [session(new)])
            b = take(con, reading(table(ROOT, new), at_s=600), [session(new)])
            # one_session means the old process is not pulled back in from the previous row
            self.assertEqual(row(con, b, "session", "procs"), (1,))

    def test_a_field_that_returns_is_not_new_again(self):
        with database() as con:
            for at, extra in ((0, {"x"}), (300, {"y"}), (600, {"x", "y"})):
                take(con, reading(table(), at_s=at), fields=USED | extra)
            self.assertEqual(con.execute("SELECT detail FROM event WHERE kind = 'session-fields-new'").fetchall(),
                             [("y",)])


class RollUpColumns(unittest.TestCase):

    def add(self, con, ts, weight, k, owner_rows):
        con.execute("INSERT INTO sample VALUES (?,1,?,?,?,?,?,?,?,?,?,?,?,5,1)",
                    (ts, weight, weight, 100 * k, 10 * k, 200 * k, 20 * k, 3 * k, 4 * k, 2 * k,
                     None if k == 3 else 5 * k, None if k == 3 else 6 * k))
        for owner, m in owner_rows:
            con.execute("INSERT INTO owner_sample VALUES (?,?,1,?,?,?,0,?,?,?)",
                        (ts, owner, 1 * m, 2 * m, 3 * m, 4 * m, 5 * m, 6 * m))

    def test_every_column_every_owner_every_hour(self):
        with database() as con:
            self.add(con, 0, 10, 1, [(1, 1), (2, 7)])
            self.add(con, 1000, 30, 3, [(1, 3)])
            self.add(con, 3_600_000, 10, 2, [(1, 2)])
            store.roll_up(con, 400 * store.DAY_MS, 90)
            got = one(con, "SELECT weight_ms, cpu_weight_ms, gpu_weight_ms, gpu_mb_weight_ms, ram_used_sum, commit_used_sum,"
                           " no_process_sum, cpu_sum, cpu_unowned_sum, gpu_sum, gpu_mb_sum FROM sample_hour WHERE hour_ms = 0")
            self.assertEqual(got, (40, 40, 10, 10, 10 * 10 + 30 * 30, 20 * 10 + 60 * 30, 3 * 10 + 9 * 30,
                                   4 * 10 + 12 * 30, 2 * 10 + 6 * 30, 50, 60))
            self.assertEqual(con.execute("SELECT hour_ms, owner_id, n, ram_sum, commit_sum, uss_sum, cpu_sum, gpu_sum,"
                                         " gpu_mb_sum FROM owner_hour ORDER BY 1, 2").fetchall(),
                             [(0, 1, 2, 100, 200, 300, 400, 500, 600), (0, 2, 1, 70, 140, 210, 280, 350, 420),
                              (3_600_000, 1, 1, 20, 40, 60, 80, 100, 120)])

    def test_a_maximum_survives_a_later_part_that_is_smaller_or_unknown(self):
        with database() as con:
            self.add(con, 0, 10, 2, [])
            store.roll_up(con, 400 * store.DAY_MS, 90)
            self.add(con, 1000, 10, 1, [])
            store.roll_up(con, 400 * store.DAY_MS, 90)
            self.add(con, 2000, 10, 3, [])
            store.roll_up(con, 400 * store.DAY_MS, 90)
            self.assertEqual(one(con, "SELECT ram_used_max, gpu_max FROM sample_hour"), (30, 10))


class Wheres(unittest.TestCase):

    def test_only_old_samples_reach_the_hourly_tables(self):
        with database() as con:
            add = RollUpColumns().add
            now = 200 * store.DAY_MS
            add(con, 0, 10, 1, [(1, 1)])
            add(con, now, 10, 1, [(1, 1)])
            store.roll_up(con, now, 90)
            for t in ("sample_hour", "owner_hour"):
                self.assertEqual(con.execute("SELECT hour_ms FROM " + t).fetchall(), [(0,)], t)

    def test_status_lists_only_the_last_sample(self):
        with tempfile.TemporaryDirectory() as d:
            with contextlib.closing(store.connect(Path(d) / "monitor.db")) as con:
                take(con, reading(table(proc(400, 100, "gone.exe", priv=90))))
                take(con, reading(table(), at_s=300))
            _, text = CommandLineOutput().run_cli(d, "status", "--top", "50")
        self.assertEqual(text.count("Small programs"), 1)


class Store(unittest.TestCase):

    def test_a_failure_inside_the_write_stores_nothing(self):
        with database() as con:
            with mock.patch.object(C, "_note_format", side_effect=RuntimeError("x")):
                with self.assertRaises(RuntimeError):
                    take(con, reading(table()))
            self.assertEqual(one(con, "SELECT COUNT(*) FROM sample"), (0,))

    def test_the_transaction_takes_the_write_lock_at_once(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "m.db"
            with contextlib.closing(store.connect(p)) as con, \
                    contextlib.closing(sqlite3.connect(p, timeout=0, isolation_level=None)) as other:
                with store.transaction(con):
                    with self.assertRaises(sqlite3.OperationalError):
                        other.execute("BEGIN IMMEDIATE")

    def test_a_sample_waits_for_another_writer(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "m.db"
            with contextlib.closing(store.connect(p)) as con, \
                    contextlib.closing(sqlite3.connect(p, isolation_level=None, check_same_thread=False)) as other:
                other.execute("BEGIN IMMEDIATE")
                t = threading.Timer(0.5, lambda: other.execute("COMMIT"))
                t.start()
                try:
                    self.assertIsNotNone(take(con, reading(table())))
                finally:
                    t.join()

    def test_invalid_stored_values_fall_back(self):
        with database() as con:
            con.execute("INSERT INTO setting VALUES ('interval_min', '\"5\"')")
            self.assertEqual(store.settings(con)["interval_min"], 5)

    def test_setting_limits(self):
        for key, bad in (("interval_min", 61), ("never_stop", [""]), ("never_stop", [1])):
            self.assertFalse(store.valid_setting(key, bad), (key, bad))

    def test_the_log_holds_the_value_that_was_replaced(self):
        with database() as con:
            store.change_setting(con, "retention_days", 30)
            store.change_setting(con, "retention_days", 40)
            self.assertEqual(json.loads(one(con, "SELECT detail FROM activity ORDER BY id DESC")[0]),
                             {"from": 30, "to": 40})

    def test_processes_that_open_a_new_database_together_all_succeed(self):
        code = "import sys; from pathlib import Path; from agent_resource_monitor import store; store.connect(Path(sys.argv[1]))"
        with tempfile.TemporaryDirectory() as d:
            runs = [subprocess.Popen([sys.executable, "-c", code, str(Path(d) / "m.db")], stderr=subprocess.PIPE) for _ in range(6)]
            self.assertEqual([r.communicate()[1] for r in runs], [b""] * 6)


class NothingPrivateIsStored(unittest.TestCase):

    def test_no_command_line_or_path_from_any_kind_of_owner(self):
        m = "ZZMARKERZZ"
        rows = [proc(500, 999, "bash.exe", cmd="bash -c " + m, priv=90),
                proc(501, 100, "app.exe", cmd="app.exe " + m, exe="C:\\%s\\app.exe" % m, priv=90)]
        with database() as con:
            take(con, reading(table(*rows)))
            self.assertNotIn(m, "\n".join(con.iterdump()))


class SessionParsing(unittest.TestCase):

    def test_every_field_lands_where_it_belongs(self):
        raw = {"pid": 5, "procStart": "134", "sessionId": "a", "name": "T", "cwd": "D", "entrypoint": "E",
               "status": "idle", "statusUpdatedAt": 11, "updatedAt": 22}
        self.assertEqual(sessions.parse(raw), {"pid": 5, "start": 134, "session_id": "a", "title": "T", "cwd": "D",
                                               "entrypoint": "E", "status": "idle", "status_at_ms": 11})

    def test_utf8_and_empty_ids(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "1.json").write_bytes(json.dumps({"pid": 5, "procStart": "1", "sessionId": "a",
                                                      "name": "caf\u00e9 \u201cq\u201d"}, ensure_ascii=False).encode("utf-8"))
            Path(d, "2.json").write_text('{"pid": 6, "procStart": "1", "sessionId": ""}')
            found, unreadable, _ = sessions.read(Path(d))
        self.assertEqual(([s["title"] for s in found], unreadable), (["caf\u00e9 \u201cq\u201d"], 1))

    def test_a_file_that_vanishes_is_not_unreadable(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "1.json").write_text("{}")
            with mock.patch.object(Path, "read_text", side_effect=FileNotFoundError):
                self.assertEqual(sessions.read(Path(d))[1], 0)

    def test_values_that_sqlite_cannot_store_do_not_stop_the_sample(self):
        base = {"pid": 301, "procStart": str(ROOT["start"]), "sessionId": "a", "name": "T"}
        for bad in ({"name": "cut \ud83d"}, {"cwd": "D:\\\ud83d"}, {"statusUpdatedAt": 10**20}, {"new\ud83d": 1}):
            with tempfile.TemporaryDirectory() as d, database() as con:
                Path(d, "1.json").write_text(json.dumps({**base, **bad}))
                Path(d, "2.json").write_text("[" * 200_000)
                take(con, reading(table(ROOT)))
                ts = C.collect(con, read=lambda: reading(table(ROOT), at_s=300), read_sessions=lambda: sessions.read(Path(d)),
                               uss_of=lambda r: (1.0, False), monitor_pid=-1)
                self.assertEqual(row(con, ts, "session", "key"), ("a",), bad)


class CommandLineOutput(unittest.TestCase):

    def run_cli(self, home, *argv):
        out = []
        with mock.patch.dict("os.environ", {"AGENT_RESOURCE_MONITOR_HOME": str(home)}), \
                mock.patch.object(cli, "say", out.append), mock.patch("sys.stderr", None):
            try:
                return cli.main(list(argv)), "\n".join(out)
            finally:
                log = cli.logging.getLogger("agent_resource_monitor")
                for h in list(log.handlers):
                    h.close()
                    log.removeHandler(h)

    def test_status_shows_the_last_run_and_unknown_as_unknown(self):
        with tempfile.TemporaryDirectory() as d:
            with contextlib.closing(store.connect(Path(d) / "monitor.db")) as con:
                take(con, reading(table(), at_s=9000, awake_s=0, commit_used=2000))
                take(con, reading(table(), at_s=300, awake_s=300, commit_used=3072))
            code, text = self.run_cli(d, "status")
        self.assertEqual(code, 0)
        self.assertIn("Committed 3.0 GB of 9.8 GB (31%). CPU -. GPU -.", text)
        head, *rows = text.split("\n\n")[1].splitlines()
        self.assertEqual(head.split("  ")[0] + "|" + " ".join(head.split()[1:]), "kind|procs committed working sets CPU GPU owner")
        self.assertTrue(rows and all(len(r[:head.index("CPU")].split()) == 6 for r in rows if not r.startswith("(")), text)

    def test_settings_takes_json_and_if_due_is_passed_on(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.run_cli(d, "settings", "interval_min", "10")[0], 0)
            with mock.patch.object(C, "collect", return_value=None) as collect:
                self.run_cli(d, "collect", "--if-due")
            self.assertTrue(collect.call_args.kwargs["if_due"])

    def test_the_log_falls_back_to_temp(self):
        with tempfile.TemporaryDirectory() as d:
            blocker = Path(d, "file")
            blocker.write_text("x")
            with mock.patch.object(cli.tempfile, "gettempdir", return_value=d):
                self.run_cli(blocker / "home", "status")
            self.assertTrue(Path(d, "agent-resource-monitor.log").exists())

    def test_a_plain_name_works_for_never_stop(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.run_cli(d, "settings", "never_stop", "my project"), (0, 'never_stop = ["my project"]'))
            self.assertEqual(self.run_cli(d, "settings", "interval_min", "soon")[0], 1)
            self.assertEqual(self.run_cli(d, "settings", "never_stop", "[one,two]")[0], 1)


if __name__ == "__main__":
    unittest.main()
