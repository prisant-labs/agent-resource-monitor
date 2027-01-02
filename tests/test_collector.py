import contextlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_resource_monitor import __main__ as cli
from agent_resource_monitor import collector as C
from agent_resource_monitor import machine, sessions, store

from .helpers import NOW, SECOND, SHELL_EXE, app, database, proc, reading, session, table, totals

HOUR = store.HOUR_MS
TREE = [proc(301, 100, "claude.exe", priv=300), proc(302, 301, "node.exe", priv=100)]


def take(con, r, files=(), unreadable=0, fields=frozenset(sessions.USED_FIELDS), **kw):
    kw.setdefault("read_totals", lambda: totals(r))
    return C.collect(con, read=lambda: r, read_sessions=lambda: (list(files), unreadable, set(fields)),
                     uss_of=lambda row: (row["ws"], False), monitor_pid=-1, **kw)


def one(con, sql, *args):
    return con.execute(sql, args).fetchone()


class Samples(unittest.TestCase):

    def test_owners_and_unheld_memory_add_up_to_the_machine_total(self):
        with database() as con:
            take(con, reading(table(*TREE, proc(400, 100, "snagit.exe", priv=200)), commit_used=1000), [session(TREE[0])])
            held, = one(con, "SELECT SUM(commit_mb) FROM owner_sample")
            self.assertAlmostEqual(held + one(con, "SELECT no_process_mb FROM sample")[0], 1000)
            self.assertEqual(one(con, "SELECT label, commit_mb, procs FROM owner_sample JOIN owner ON id = owner_id "
                                      "WHERE kind = 'session'"), ("Fix the parser", 400, 2))

    def test_the_second_sample_has_cpu_and_the_first_does_not(self):
        with database() as con:
            take(con, reading(table(proc(400, 100, "big.exe", priv=200))))
            ts = take(con, reading(table(proc(400, 100, "big.exe", priv=200, cpu=600 * SECOND)), at_s=300))
            rows = con.execute("SELECT cpu_pct FROM owner_sample JOIN owner ON id = owner_id WHERE label = 'big.exe' "
                               "ORDER BY ts_ms").fetchall()
            self.assertIsNone(rows[0][0])
            self.assertAlmostEqual(rows[1][0], 20)
            self.assertEqual(one(con, "SELECT weight_ms, elapsed_ms FROM sample WHERE ts_ms = ?", ts), (300_000, 300_000))

    def test_a_sample_after_a_gap_does_not_stand_for_the_gap(self):
        with database() as con:
            take(con, reading(table()))
            ts = take(con, reading(table(), at_s=15 * 60))
            self.assertEqual(one(con, "SELECT weight_ms, elapsed_ms FROM sample WHERE ts_ms = ?", ts), (300_000, 900_000))

    def test_small_programs_share_a_row_and_a_big_one_keeps_its_own_for_a_day(self):
        def labels(con, ts):
            return {r[0] for r in con.execute("SELECT label FROM owner_sample JOIN owner ON id = owner_id WHERE ts_ms = ?", (ts,))}
        with database() as con:
            a = take(con, reading(table(proc(400, 100, "app.exe", priv=60), proc(401, 100, "tiny.exe", priv=5))))
            self.assertIn("app.exe", labels(con, a))
            self.assertIn("Small programs", labels(con, a))
            self.assertNotIn("tiny.exe", labels(con, a))
            shrunk = table(proc(400, 100, "app.exe", priv=5))
            self.assertIn("app.exe", labels(con, take(con, reading(shrunk, at_s=300))))
            self.assertNotIn("app.exe", labels(con, take(con, reading(shrunk, at_s=25 * 3600))))

    def test_a_run_overtaken_by_another_stores_nothing(self):
        with database() as con:
            take(con, reading(table()))

            def read():
                take(con, reading(table(), at_s=200))  # another run finishes while this one reads
                return reading(table(), at_s=203)
            self.assertIsNone(C.collect(con, read=read, read_sessions=lambda: ([], 0, set()), monitor_pid=-1,
                                        read_totals=lambda: totals(reading(table(), at_s=100))))
            self.assertEqual(one(con, "SELECT COUNT(*) FROM sample"), (2,))

    def test_a_clock_moved_back_is_recorded_and_sampling_goes_on(self):
        with database() as con:
            take(con, reading(table(), at_s=6 * 3600, awake_s=0))
            take(con, reading(table(), at_s=300, awake_s=300))
            take(con, reading(table(), at_s=600, awake_s=600))
            self.assertEqual(one(con, "SELECT COUNT(*) FROM sample"), (3,))
            self.assertEqual(one(con, "SELECT COUNT(*) FROM event WHERE kind = 'clock-moved-back'"), (1,))

    def test_no_command_line_reaches_the_database(self):
        with database() as con:
            marker = "ZZMARKERZZ"
            rows = [proc(301, 100, "claude.exe", cmd="claude-code\\ stream-json " + marker, priv=90),
                    proc(500, 999, "python.exe", cmd="python --key %s job.py" % marker, exe="C:\\" + marker, priv=90)]
            take(con, reading(table(*rows)))
            self.assertNotIn(marker, "\n".join(con.iterdump()))


class SessionFiles(unittest.TestCase):

    def test_an_unreadable_file_does_not_split_the_history(self):
        with database() as con:
            procs = table(*TREE)
            take(con, reading(procs), [session(TREE[0])])
            take(con, reading(procs, at_s=300), [], unreadable=1)
            self.assertEqual(con.execute("SELECT kind, key, label FROM owner WHERE kind = 'session'").fetchall(),
                             [("session", "s1", "Fix the parser")])
            self.assertEqual(one(con, "SELECT detail FROM event WHERE kind = 'session-files-unreadable'"), ("1",))

    def test_a_changed_format_is_recorded_once(self):
        with database() as con:
            take(con, reading(table()))
            changed = (set(sessions.USED_FIELDS) - {"status"}) | {"brandNew"}
            for at in (300, 600):
                take(con, reading(table(), at_s=at), fields=changed)
            self.assertEqual(con.execute("SELECT kind, detail FROM event").fetchall(),
                             [("session-fields-new", "brandNew"), ("session-fields-missing", "status")])

    def test_the_slow_way_of_reading_is_noted_once_a_day(self):
        with database() as con:
            for at, error in ((0, ""), (300, "TimeoutError"), (600, "ReadError"), (900, ""), (1200, "ReadError"), (87_000, "ReadError")):
                r = reading(table(), at_s=at)
                r.not_direct = error
                take(con, r)
            self.assertEqual(con.execute("SELECT detail FROM event WHERE kind = 'slow-reading'").fetchall(), [("TimeoutError",), ("ReadError",)])

    def test_malformed_files_are_counted_and_key_files_are_never_opened(self):
        good = {"pid": 5, "procStart": "134", "sessionId": "a", "name": "T", "status": 7}
        with tempfile.TemporaryDirectory() as d:
            for name, text in (("1.json", json.dumps(good)), ("2.json", '{"pid": 5'), ("3.json", "[]"), ("4.json", '"x"'),
                               ("5.json", '{"pid": true, "procStart": "1", "sessionId": "b"}'),
                               ("6.json", '{"pid": 6, "procStart": "soon", "sessionId": "c"}'), ("1.key", "secret")):
                Path(d, name).write_text(text, encoding="utf-8")
            Path(d, "7.json").write_bytes(b"\xff\xfe\x00")
            opened = []
            real = Path.read_text
            with mock.patch.object(Path, "read_text", lambda p, *a, **k: (opened.append(p.suffix), real(p, *a, **k))[1]):
                found, unreadable, _ = sessions.read(Path(d))
        self.assertEqual([(s["session_id"], s["start"], s["status"]) for s in found], [("a", 134, None)])
        self.assertEqual(unreadable, 6)
        self.assertEqual(set(opened), {".json"})

    def test_a_missing_folder_is_not_an_error(self):
        self.assertEqual(sessions.read(Path("Z:/no/such/folder")), ([], 0, set()))


class Due(unittest.TestCase):

    def test_due_at_the_fifth_minute_even_when_the_check_lands_early(self):
        last = (1, NOW, 3600 * SECOND)

        def due(wall_s, awake_s=None):
            awake_s = wall_s if awake_s is None else awake_s
            return C.is_due(last, NOW + int(wall_s * SECOND), int((3600 + awake_s) * SECOND), 5)
        self.assertTrue(C.is_due(None, NOW, 0, 5))
        self.assertFalse(due(239))
        self.assertTrue(due(294))
        self.assertTrue(due(-86400, 60), "a last sample in the future is due")
        self.assertTrue(due(120, -3000), "a reboot is due")
        self.assertTrue(due(28800, 60), "waking from sleep is due")

    def test_the_interval_shortens_near_the_commit_limit_but_never_grows(self):
        def minutes(used, **change):
            return C.interval_min({**store.DEFAULTS, **change}, {"commit_used": used, "commit_limit": 100})
        self.assertEqual((minutes(85), minutes(86)), (5, 1))
        self.assertEqual(minutes(90, interval_min=1, pressure_interval_min=10), 1)

    def test_nothing_is_read_when_no_sample_is_due(self):
        with database() as con:
            take(con, reading(table()))
            self.assertIsNone(C.collect(con, if_due=True, read=lambda: self.fail("read the machine"),
                                        read_totals=lambda: totals(reading(table(), at_s=60))))


class RollUp(unittest.TestCase):

    def add(self, con, ts, weight, commit, cpu, owned=()):
        con.execute("INSERT INTO sample VALUES (?,1,?,?,100,50,200,?,0,?,0,?,?,5,1)", (ts, weight, weight, commit, cpu, cpu, cpu))
        for owner, mb in owned:
            con.execute("INSERT INTO owner_sample VALUES (?,?,1,1,?,NULL,NULL,?,?,?)", (ts, owner, mb, cpu, cpu, cpu))

    def test_uneven_samples_and_absent_owners_average_correctly(self):
        with database() as con:
            # Half an hour at 100 every 5 minutes, then half an hour at 150 every minute.
            for i in range(6):
                self.add(con, i * 300_000, 300_000, 100, 10, [(1, 40)])
            for i in range(30):
                self.add(con, 1_800_000 + i * 60_000, 60_000, 150, None if i < 15 else 80)
            store.roll_up(con, 400 * store.DAY_MS, 90)
            commit, cpu, cpu_weight, n = one(con, "SELECT commit_used_sum / weight_ms, cpu_sum / cpu_weight_ms, cpu_weight_ms, n FROM sample_hour")
            self.assertAlmostEqual(commit, 125)
            self.assertAlmostEqual(cpu, (30 * 10 + 15 * 80) / 45)
            self.assertEqual((cpu_weight, n), (45 * 60_000, 36))
            owner, peak = one(con, "SELECT commit_sum / weight_ms, commit_max FROM owner_hour JOIN sample_hour USING (hour_ms)")
            self.assertAlmostEqual(owner, 20)  # 40 for half of the hour
            self.assertEqual(peak, 40)

    def test_an_hour_keeps_its_lowest_commit_limit(self):
        with database() as con:
            for minute, limit in ((0, 900), (10, 600), (20, 800), (30, 700)):
                self.add(con, minute * 60_000, 1000, 1, 1)
                con.execute("UPDATE sample SET commit_limit_mb = ? WHERE ts_ms = ?", (limit, minute * 60_000))
                if minute != 10:  # three parts of one hour, the lowest in the first or second
                    store.roll_up(con, 400 * store.DAY_MS, 90)
            self.assertEqual(one(con, "SELECT commit_limit_mb, ram_total_mb FROM sample_hour"), (600, 100))

    def test_an_hour_keeps_the_peaks_of_readings_that_failed(self):
        with database() as con:
            self.add(con, 0, 1000, 1, None)
            self.add(con, store.HOUR_MS, 1000, 1, 90)
            for ts, cpu, limit in ((60_000, 70, 150), (120_000, None, 160), (store.HOUR_MS + 1, 80, 300), (5 * store.HOUR_MS, 99, 1)):
                con.execute("INSERT INTO totals VALUES (?,?,100,70,?,140)", (ts, cpu, limit))
            weights = "SELECT SUM(weight_ms), SUM(cpu_weight_ms), SUM(commit_used_sum) FROM sample_hour"
            store.roll_up(con, 400 * store.DAY_MS, 90)
            self.assertEqual(con.execute("SELECT commit_limit_mb, commit_used_max, ram_used_max, cpu_max FROM sample_hour ORDER BY hour_ms").fetchall(),
                             [(150, 140, 70, 70), (200, 140, 70, 90)])
            self.assertEqual(one(con, weights), (2000, 1000, 2000), "no average changes")
            self.assertEqual(con.execute("SELECT ts_ms FROM totals").fetchall(), [(5 * store.HOUR_MS,)], "its hour has no sample to keep it")

    def test_only_whole_old_hours_move_and_the_activity_log_stays(self):
        with database() as con:
            store.change_setting(con, "interval_min", 10)
            now = 200 * store.DAY_MS + 30 * 60_000
            cutoff = 110 * store.DAY_MS
            for ts in (cutoff - 5 * store.DAY_MS, cutoff - 1, cutoff, now):
                self.add(con, ts, 1000, 1, 1, [(1, 1)])
            self.assertEqual(store.roll_up(con, now, 90), 2)
            for t in ("sample", "owner_sample"):
                self.assertEqual([r[0] for r in con.execute("SELECT ts_ms FROM %s ORDER BY 1" % t)], [cutoff, now])
            self.assertEqual(one(con, "SELECT COUNT(*) FROM activity"), (1,))
            self.assertEqual(store.roll_up(con, now, 90), 0)

    def test_rolling_one_hour_in_two_parts_equals_rolling_it_once(self):
        rows = [(i * 300_000, 300_000, 100 + i, None if i % 4 == 0 else i, [(1, i)]) for i in range(12)]
        results = []
        for parts in ([rows], [rows[:5], rows[5:]]):
            with database() as con:
                for part in parts:
                    for r in part:
                        self.add(con, *r)
                    store.roll_up(con, 400 * store.DAY_MS, 90)
                results.append([con.execute("SELECT * FROM " + t).fetchall() for t in ("sample_hour", "owner_hour")])
        self.assertEqual(*results)

    def test_the_daily_roll_up_waits_after_a_jump_in_the_clock(self):
        with database() as con:
            take(con, reading(table()))
            jump = 200 * 86400
            take(con, reading(table(), at_s=jump))
            self.assertEqual(one(con, "SELECT COUNT(*) FROM sample"), (2,))
            take(con, reading(table(), at_s=jump + 300))
            self.assertEqual(one(con, "SELECT (SELECT COUNT(*) FROM sample), n FROM sample_hour"), (2, 1))


class Database(unittest.TestCase):

    def test_settings_are_checked_and_each_change_is_logged(self):
        with database() as con:
            store.change_setting(con, "retention_days", 30)
            store.change_setting(con, "never_stop", ["my project"])
            self.assertEqual(store.settings(con)["retention_days"], 30)
            self.assertEqual(json.loads(one(con, "SELECT detail FROM activity")[0]), {"from": 90, "to": 30})
            for key, bad in (("interval_min", 0), ("interval_min", "5"), ("interval_min", True), ("never_stop", "x"), ("nope", 1)):
                with self.assertRaises(ValueError):
                    store.change_setting(con, key, bad)
            con.execute("UPDATE setting SET value = 'broken' WHERE key = 'retention_days'")
            self.assertEqual(store.settings(con)["retention_days"], 90)

    def test_a_reader_does_not_block_a_sample(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "monitor.db"
            with contextlib.closing(store.connect(path)) as con, contextlib.closing(sqlite3.connect(path)) as page:
                take(con, reading(table()))
                page.execute("BEGIN")
                page.execute("SELECT * FROM owner").fetchone()
                self.assertIsNotNone(take(con, reading(table(), at_s=300)))

    def test_a_newer_database_is_refused_and_left_alone(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "monitor.db"
            with contextlib.closing(store.connect(path)) as con:
                con.execute("PRAGMA user_version = 99")
            with self.assertRaises(store.SchemaError):
                store.connect(path)


class CommandLine(unittest.TestCase):

    def run_cli(self, home, *argv, **patches):
        with mock.patch.dict("os.environ", {"AGENT_RESOURCE_MONITOR_HOME": str(home)}), \
                mock.patch("sys.stdout", None), mock.patch("sys.stderr", None):  # as under pythonw.exe
            try:
                return cli.main(list(argv))
            finally:
                log = cli.logging.getLogger("agent_resource_monitor")
                for h in list(log.handlers):
                    h.close()
                    log.removeHandler(h)

    def test_a_failed_read_stores_nothing_logs_and_exits_1(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(machine, "read_processes", side_effect=machine.ReadError("no table")), \
                    mock.patch.object(machine, "notify"):  # this PC may really be short of memory
                self.assertEqual(self.run_cli(d, "collect"), 1)
            self.assertIn("no table", Path(d, "collector.log").read_text(encoding="utf-8"))
            with contextlib.closing(sqlite3.connect(Path(d) / "monitor.db")) as con:
                self.assertEqual(one(con, "SELECT COUNT(*) FROM sample"), (0,))

    def test_a_corrupt_database_is_logged_and_not_replaced(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "monitor.db").write_bytes(b"not a database" * 100)
            self.assertEqual(self.run_cli(d, "status"), 1)
            self.assertEqual(Path(d, "monitor.db").read_bytes(), b"not a database" * 100)
            self.assertIn("status failed", Path(d, "collector.log").read_text(encoding="utf-8"))


class TheInstalledApp(unittest.TestCase):

    def test_the_recorder_counts_the_app_to_the_monitor(self):
        for shell, procs in ((SHELL_EXE, 9), (None, None)):
            with database() as con, mock.patch.object(C.paths, "shell_exe", lambda: shell):
                take(con, reading(table(*app())))
                row = one(con, "SELECT procs FROM owner_sample JOIN owner ON id = owner_id WHERE kind = 'monitor'")
                self.assertEqual(row and row[0], procs)


if __name__ == "__main__":
    unittest.main()
