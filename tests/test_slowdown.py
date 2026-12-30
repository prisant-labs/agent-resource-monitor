"""Slowdowns: when one opens and closes, what caused it, and that the recorder survives one."""

import contextlib
import itertools
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from agent_resource_monitor import __main__ as cli
from agent_resource_monitor import collector, machine, owners, screen, slowdown, store

from .helpers import SECOND, database, proc, reading, session, table, totals
from .test_records import CommandLineOutput, one, take

ROOT = proc(301, 100, "claude.exe", priv=300, ws=200)
LOAD = proc(302, 301, "node.exe", cmd="node E:\\ZZFOLDERZZ\\simulate.cjs --key ZZARGZZ", ws=80)
MIN = 60


class Pc:
    """A PC with 10 processors that is moved on a minute at a time."""

    def __init__(self, con, *rows):
        self.con, self.rows, self.files = con, {r["pid"]: dict(r) for r in rows}, []
        self.at_s = self.idle = self.total = 0
        self.ram = 4000.0
        self.fails, self.reading_s, self.reading_cpu = False, 0, 0  # how long a full reading takes, and at what use
        self.run()

    def reading(self):
        r = reading(table(*(dict(row) for row in self.rows.values())), at_s=self.at_s, idle=int(self.idle), total=int(self.total))
        r.memory["ram_used"] = self.ram
        return r

    def pass_time(self, cpu, seconds=MIN, **used):
        """Let time pass at `cpu` percent. used: {"p302": percent of the whole PC}."""
        whole = seconds * 10 * SECOND
        self.at_s += seconds
        self.total += whole
        self.idle += whole * (100 - cpu) / 100
        for pid, pct in used.items():
            self.rows[int(pid[1:])]["cpu"] += int(whole * pct / 100)

    def run(self):
        """What the scheduled task does once a minute. Returns whether a full sample was stored."""
        before = self.at_s
        try:
            stored = collector.collect(self.con, if_due=True, read=self.read, read_totals=lambda: totals(self.reading()),
                                       read_sessions=lambda: (self.files, 0, set()), monitor_pid=-1,
                                       uss_of=lambda row: (row["ws"], False))
        except machine.ReadError:
            stored = None
        self.spent = self.at_s - before
        return stored is not None

    def read(self):
        r = self.reading()
        if self.reading_s:
            self.pass_time(self.reading_cpu, self.reading_s)
        if self.fails:
            raise machine.ReadError("the process query took longer than 60 seconds")
        return r

    def minutes(self, n, cpu, **used):
        for _ in range(n):
            self.pass_time(cpu, MIN - self.spent, **used)
            self.run()

    def slowdowns(self):
        now = totals(self.reading()).at_ms
        return store.slowdowns(self.con, now - 7 * store.DAY_MS, now)

    def ms(self, minute):
        return 1_800_000_000_000 + minute * 60_000


def row(con):
    return one(con, "SELECT start_ms, end_ms, why, cpu_peak_pct, ram_peak_pct FROM slowdown")


@unittest.skipUnless(sys.platform == "win32", "needs Windows priorities")
class KeepsRecording(unittest.TestCase):
    """AC-1. Below normal, the collector gets no processor time while others use every thread."""

    def test_the_task_starts_at_normal_priority(self):
        script = (Path(__file__).parent.parent / "scripts" / "register-task.ps1").read_text(encoding="utf-8")
        self.assertRegex(script, r"New-ScheduledTaskSettingsSet[^\n]* -Priority 4 ")  # 4 to 6 are normal

    def test_the_totals_are_stored_within_seconds_while_a_load_uses_the_same_threads(self):
        import psutil
        cpus = psutil.Process().cpu_affinity()[-2:]
        spinning = "import time\nend = time.time() + 30\nwhile time.time() < end: pass"
        started = []
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
            with contextlib.closing(store.connect(Path(home) / "monitor.db")) as con:
                store.change_setting(con, "warn_commit_pct", 100)  # this PC may really be short of memory

            def start(*args, **kw):
                p = subprocess.Popen([sys.executable, *args], creationflags=machine.NO_WINDOW | subprocess.NORMAL_PRIORITY_CLASS,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)
                started.append(p)
                psutil.Process(p.pid).cpu_affinity(cpus)  # two threads only, so that this PC stays usable
            try:
                for _ in range(4):
                    start("-c", spinning)
                start("-m", "agent_resource_monitor", "collect", env={**os.environ, "AGENT_RESOURCE_MONITOR_HOME": home})
                stored, give_up = 0, time.monotonic() + 25
                while not stored and time.monotonic() < give_up:
                    time.sleep(0.2)
                    with contextlib.suppress(sqlite3.OperationalError), \
                            contextlib.closing(sqlite3.connect("file:%s/monitor.db?mode=ro" % Path(home).as_posix(), uri=True)) as con:
                        stored = one(con, "SELECT (SELECT COUNT(*) FROM totals) + (SELECT COUNT(*) FROM sample)")[0]
                self.assertTrue(stored)
            finally:
                with contextlib.suppress(psutil.Error):  # the query that the collector started
                    for p in psutil.Process(started[-1].pid).children(recursive=True):
                        p.kill()
                for p in started:
                    p.kill()
                    p.wait()

    def test_it_leaves_a_low_priority_and_takes_what_it_starts_along(self):
        code = ("import subprocess, sys, psutil; from agent_resource_monitor import machine; machine.leave_low_priority(); "
                "print(psutil.Process().nice() + 0, subprocess.check_output([sys.executable, '-c', 'import psutil; print(psutil.Process().nice() + 0)'], text=True))")
        for given, expected in ((subprocess.BELOW_NORMAL_PRIORITY_CLASS, "32 32"), (subprocess.ABOVE_NORMAL_PRIORITY_CLASS, "32768 32")):
            out = subprocess.run([sys.executable, "-c", code], creationflags=machine.NO_WINDOW | given, capture_output=True, text=True, timeout=60)
            self.assertEqual(" ".join(out.stdout.split()), expected, out.stderr)

    def test_the_collect_command_does_so_before_anything_else(self):
        order = []
        with mock.patch.object(machine, "leave_low_priority", lambda: order.append("priority")), \
                mock.patch.object(cli.collector, "collect", lambda *a, **k: order.append("collect")), tempfile.TemporaryDirectory() as d:
            CommandLineOutput().run_cli(d, "collect", "--if-due")
        self.assertEqual(order, ["priority", "collect"])

    def test_a_minutes_check_uses_under_a_second_of_processor_time(self):
        with database() as con:
            began = time.process_time()
            for _ in range(20):
                collector._watch(con, machine.totals(), store.settings(con))
            self.assertLess((time.process_time() - began) / 20, 0.1)


class WithoutOwners(unittest.TestCase):
    """AC-2. What is left when a full reading fails or never ends."""

    def test_a_failed_reading_leaves_the_totals_of_that_moment(self):
        with database() as con:
            pc = Pc(con, ROOT)
            pc.fails, pc.ram = True, 5000.0
            pc.minutes(5, 80)
            self.assertIsNone(self.notice(pc), "one that is under way is not yet a failure")
            self.assertEqual(con.execute("SELECT * FROM totals").fetchall(), [(pc.ms(5), 80, 8000, 5000, 10000, 1000)])
            self.assertEqual(one(con, "SELECT COUNT(*) FROM sample"), (1,))
            pc.minutes(4, 80)
            self.assertEqual(self.notice(pc), pc.ms(5), "the first of a row of failures")
            pc.fails = False
            pc.minutes(1, 80)
            self.assertEqual((one(con, "SELECT COUNT(*) FROM sample"), store.last_totals(con)), ((2,), None))

    def notice(self, pc):
        """What the page goes by: since when readings have failed, once that is over three minutes ago."""
        since = store.last_totals(pc.con)
        return since if since and pc.ms(pc.at_s // MIN) - since > 3 * 60_000 else None

    def test_the_totals_are_on_disk_before_the_reading_begins(self):
        """Windows ends a run after two minutes, and such a run cannot store anything any more."""
        with database() as con:
            seen = []

            def read():
                self.assertFalse(con.in_transaction)
                seen.append(one(con, "SELECT COUNT(*) FROM totals"))
                raise SystemExit
            r = reading(table())
            with self.assertRaises(SystemExit):
                collector.collect(con, read=read, read_totals=lambda: totals(r))
            self.assertEqual((seen, one(con, "SELECT COUNT(*), cpu_pct FROM totals")), ([(1,)], (1, None)))

    def test_a_full_sample_leaves_no_totals_and_they_go_with_old_samples(self):
        with database() as con:
            pc = Pc(con, ROOT)
            self.assertEqual(one(con, "SELECT COUNT(*) FROM totals"), (0,))
            pc.fails = True
            pc.minutes(6, 50)
            store.roll_up(con, pc.ms(0), 90)
            self.assertEqual(one(con, "SELECT COUNT(*) FROM totals"), (2,))
            store.roll_up(con, pc.ms(0) + 91 * store.DAY_MS, 90)
            self.assertEqual(one(con, "SELECT COUNT(*) FROM totals"), (0,))


class OpensAndCloses(unittest.TestCase):

    def test_it_opens_within_three_minutes_of_reaching_the_processor_limit(self):
        """AC-3. The load may begin at any moment between two runs."""
        for before in (0, 1, 30, 59):
            with database() as con:
                pc = Pc(con, ROOT)
                pc.minutes(3, 20)
                pc.pass_time(20, before)
                pc.pass_time(95, MIN - before)
                pc.run()
                opened = MIN - before
                while not pc.slowdowns():
                    pc.minutes(1, 95)
                    opened += MIN
                self.assertLessEqual(opened, 180, before)
                self.assertTrue(pc.slowdowns()[0]["running"])

    def test_the_few_seconds_of_a_reading_neither_hide_nor_prolong_one(self):
        for between, during, expected in ((95, 60, True), (20, 100, False)):
            with database() as con:
                pc = Pc(con, ROOT)
                pc.reading_s, pc.reading_cpu = 3, during
                pc.minutes(4, between)
                self.assertEqual(len(pc.slowdowns()), expected)
                pc.minutes(4, 20)
                self.assertFalse(any(s["running"] for s in pc.slowdowns()))

    def test_it_opens_in_time_however_long_a_reading_takes(self):
        real = store.save_slowdown
        for interval, reading_s, before in itertools.product((1, 5), (3, 29, 35, 45, 55), (0, 2, 16)):
            with database() as con:
                store.change_setting(con, "interval_min", interval)
                pc, opened = Pc(con, ROOT), []
                pc.reading_s, pc.reading_cpu = reading_s, 20
                pc.minutes(3, 20)
                calm = min(before, MIN - pc.spent)
                pc.pass_time(20, calm)
                began, pc.reading_cpu = pc.at_s, 95
                pc.pass_time(95, MIN - pc.spent - calm)
                with mock.patch.object(store, "save_slowdown", lambda *a: (opened.append(pc.at_s), real(*a))):
                    pc.run()
                    while not opened:
                        pc.minutes(1, 95)
                self.assertLessEqual(opened[0] - began, 180, (interval, reading_s, before))

    def test_the_time_of_a_long_reading_counts(self):
        """No other run starts until it ends, so its end is a chance to notice a slowdown."""
        with database() as con:
            pc = Pc(con, ROOT)
            pc.minutes(4, 20)
            pc.reading_s = pc.reading_cpu = 95
            pc.pass_time(95)
            pc.run()
            self.assertEqual((len(pc.slowdowns()), pc.at_s), (1, 5 * MIN + 95))

    def test_a_reading_that_fails_at_once_does_not_hide_one(self):
        with database() as con:
            pc = Pc(con, ROOT)
            pc.fails = True
            pc.minutes(3, 100)
            self.assertEqual(len(pc.slowdowns()), 1)
        hot = slowdown.Span(60_000, 60_000, 95, 50, False)
        state, _ = slowdown.step(None, hot, 90, 95)
        after, _ = slowdown.step(state, slowdown.Span(61_000, 60_000, None, 50, False), 90, 95)
        self.assertEqual(after["over_ms"], 60_000, "not known is not calm")

    def test_a_database_that_is_busy_after_the_reading_does_not_cost_the_sample(self):
        with database() as con:
            r, calls, real = reading(table()), [], collector._watch

            def watch(*args):
                calls.append(1)
                if len(calls) == 2:
                    raise sqlite3.OperationalError("database is locked")
                return real(*args)
            with mock.patch.object(collector, "_watch", watch):
                self.assertIsNotNone(take(con, r))
            self.assertEqual(len(calls), 2)

    def test_the_limits_are_reached_and_not_passed_and_can_be_changed(self):
        for cpu, settings, expected in ((90, {}, 1), (89.9, {}, 0), (60, {"slow_cpu_pct": 60}, 1), (100, {"slow_cpu_pct": 100}, 0)):
            with database() as con:
                for key, value in settings.items():
                    store.change_setting(con, key, value)
                pc = Pc(con, ROOT)
                pc.minutes(3, cpu)
                self.assertEqual(len(pc.slowdowns()), expected, cpu)

    def test_ram_alone_opens_one(self):
        """AC-4."""
        for ram, expected in ((7600, [("ram", 95.0)]), (7590, [])):
            with database() as con:
                pc = Pc(con, ROOT)
                pc.ram = ram
                pc.minutes(3, 10)
                self.assertEqual([(s["why"], s["ram_peak"]) for s in pc.slowdowns()], expected)

    def test_ram_says_nothing_about_a_gap_before_it_was_read(self):
        with database() as con:
            pc = Pc(con, ROOT)
            pc.pass_time(10, 26 * 3600)
            pc.ram = 7800
            pc.run()
            self.assertEqual(pc.slowdowns(), [])
            pc.minutes(2, 10)
            self.assertEqual(pc.slowdowns()[0]["start_ms"], pc.ms(26 * 60))

    def test_a_busy_minute_or_a_slowdown_before_a_gap_does_not_reach_over_it(self):
        for busy, expected in ((1, 1), (3, 2)):
            with database() as con:
                pc = Pc(con, ROOT)
                pc.minutes(busy, 95)
                pc.pass_time(10, 26 * 3600)
                pc.ram = 7800
                pc.run()
                pc.minutes(2, 10)
                found = pc.slowdowns()
                self.assertEqual((len(found), found[0]["start_ms"]), (expected, pc.ms(busy + 26 * 60)))
                if busy == 3:
                    self.assertEqual((found[1]["last_ms"], found[1]["running"]), (pc.ms(3), False))

    def test_it_closes_after_two_calm_minutes_with_its_start_end_and_peak(self):
        """AC-5."""
        with database() as con:
            pc = Pc(con, ROOT)
            pc.minutes(2, 20)
            pc.minutes(3, 92)
            pc.minutes(1, 99)
            pc.minutes(1, 20)
            self.assertIsNone(row(con)[1], "one calm minute is not the end")
            pc.minutes(1, 95)
            pc.minutes(1, 20)
            self.assertIsNone(row(con)[1])
            pc.minutes(1, 20)
            self.assertEqual(row(con), (pc.ms(2), pc.ms(8), "cpu", 99, 50))
            self.assertFalse(pc.slowdowns()[0]["running"])
            pc.minutes(3, 95)
            self.assertEqual(len(pc.slowdowns()), 2)

    def test_one_busy_minute_is_not_a_slowdown(self):
        with database() as con:
            pc = Pc(con, ROOT)
            for _ in range(4):
                pc.minutes(1, 100)
                pc.minutes(1, 20)
            self.assertEqual(pc.slowdowns(), [])

    def test_both_limits_have_to_be_left(self):
        with database() as con:
            pc = Pc(con, ROOT)
            pc.minutes(3, 95)
            pc.ram = 7900
            pc.minutes(5, 20)
            self.assertEqual((row(con)[1], row(con)[2]), (None, "cpu+ram"))

    def test_it_is_noticed_when_no_full_reading_succeeds(self):
        with database() as con:
            pc = Pc(con, ROOT)
            pc.fails = True
            pc.minutes(3, 97)
            s, = pc.slowdowns()
            self.assertEqual((s["running"], s["causes"]), (True, []))

    def test_a_gap_without_any_run_still_counts(self):
        """As on the afternoon that this was built for: 30 minutes at full load, and nothing recorded."""
        with database() as con:
            pc = Pc(con, ROOT)
            pc.minutes(1, 20)
            pc.pass_time(98, 30 * MIN)
            pc.run()
            self.assertEqual((row(con)[0], pc.slowdowns()[0]["running"]), (pc.ms(1), True))

    def test_sleep_or_a_reboot_ends_it_when_it_was_last_seen(self):
        for change in ({"at_ms": 9 * store.HOUR_MS}, {"at_ms": 9 * store.HOUR_MS, "boot_ms": 9 * store.HOUR_MS, "awake": -200 * SECOND}):
            state, ended, before = None, None, slowdown.totals(totals(reading(table())))
            for minute in range(1, 4):
                t = slowdown.totals(totals(reading(table(), at_s=60 * minute, total=600 * SECOND * minute)))
                state, ended = slowdown.step(state, slowdown.between(before, t), 90, 95)
                before = t
            self.assertTrue(state["open"])
            later = {**before, **{k: before[k] + v for k, v in change.items()}}
            later["awake"] += 60 * SECOND
            state, ended = slowdown.step(state, slowdown.between(before, later), 90, 95)
            self.assertEqual((state, ended["end_ms"]), (None, 1_800_000_180_000))

    def test_totals_out_of_order_change_nothing(self):
        now = slowdown.totals(totals(reading(table(), at_s=60)))
        self.assertIsNone(slowdown.between(now, slowdown.totals(totals(reading(table())))))
        self.assertIsNone(slowdown.between(now, now))

    def test_a_run_every_minute_while_it_lasts(self):
        with database() as con:
            pc = Pc(con, ROOT)
            stored = []
            for cpu in (20, 95, 95, 95, 20, 20, 20):
                pc.pass_time(cpu)
                stored.append(pc.run())
            self.assertEqual(stored, [False, True, True, True, True, False, False])

    def test_a_silent_one_is_not_shown_as_running(self):
        with database() as con:
            pc = Pc(con, ROOT)
            pc.minutes(3, 95)
            now = pc.ms(3) + store.SILENT_MS
            self.assertFalse(store.slowdowns(con, 0, now)[0]["running"])


class Causes(unittest.TestCase):
    """AC-6 and AC-7."""

    def test_the_main_cause_has_its_owner_program_script_and_average_share(self):
        with database() as con:
            pc = Pc(con, ROOT, LOAD, proc(400, 100, "other.exe", priv=90))
            pc.files = [session(ROOT, title="ZZTITLEZZ")]
            pc.minutes(1, 20)
            pc.minutes(2, 100, p302=80, p400=10)
            pc.minutes(2, 100, p302=60, p400=30)
            s, = pc.slowdowns()
            self.assertEqual([(c["kind"], c["owner"], c["program"], c["script"], c["of"]) for c in s["causes"]],
                             [("session", "ZZTITLEZZ", "node.exe", "simulate.cjs", "cpu"), ("program", "other.exe", "other.exe", "", "cpu")])
            # The first of the four minutes is part of the sample that found the PC busy, not of the slowdown's.
            self.assertAlmostEqual(s["causes"][0]["share"], (80 + 60 + 60) / 3)
            self.assertAlmostEqual(s["causes"][1]["share"], (10 + 30 + 30) / 3)
            self.assertAlmostEqual(s["unowned"], 10)

    def test_a_calm_reading_does_not_cost_the_cause(self):
        """The sample is about the time before the reading, however calm the reading itself was."""
        with database() as con:
            pc = Pc(con, ROOT, LOAD)
            pc.reading_s, pc.reading_cpu = 40, 10
            pc.minutes(1, 20)
            pc.pass_time(95, 120, p302=90)
            pc.run()
            s, = pc.slowdowns()
            self.assertEqual([c["script"] for c in s["causes"]], ["simulate.cjs"])
            shares = [c["share"] for c in s["causes"]]
            pc.reading_s = 0
            pc.minutes(4, 10, p302=5)
            self.assertEqual([c["share"] for c in pc.slowdowns()[0]["causes"]], shares, "calm samples do not count")

    def test_only_three_and_only_they_keep_the_name_of_a_script(self):
        with database() as con:
            kids = [proc(500 + i, 301, "python.exe", cmd="python job%d.py" % i) for i in range(5)]
            pc = Pc(con, ROOT, *kids)
            pc.files = [session(ROOT)]

            def named():
                return {s for s, in con.execute("SELECT script FROM slowdown_cause WHERE script IS NOT NULL")}
            pc.minutes(3, 100, p500=30, p501=25, p502=20, p503=15, p504=10)
            self.assertEqual(named(), {"job0.py", "job1.py", "job2.py"})
            pc.minutes(6, 100, p503=3, p504=95)
            self.assertEqual(named(), {"job4.py", "job0.py", "job1.py"}, "a later one takes the place of the third")
            self.assertEqual(pc.slowdowns()[0]["causes"][0]["script"], "job4.py")
            before = pc.slowdowns()[0]["causes"]
            pc.minutes(2, 10)
            self.assertEqual(pc.slowdowns()[0]["causes"], before)
            self.assertEqual(con.execute("SELECT COUNT(*), COUNT(hash) FROM slowdown_cause").fetchall(), [(3, 0)])

    def test_memory_is_the_share_that_counts_when_memory_was_the_limit(self):
        with database() as con:
            pc = Pc(con, ROOT, proc(400, 100, "fat.exe", ws=4000, priv=4000), proc(401, 100, "busy.exe", priv=90))
            pc.ram = 7900
            pc.minutes(4, 40, p401=30)
            causes = pc.slowdowns()[0]["causes"]
            self.assertEqual([(c["program"], c["of"], round(c["share"])) for c in causes], [("fat.exe", "ram", 50), ("claude.exe", "ram", 2)])

    def test_nothing_private_is_stored(self):
        with database() as con:
            pc = Pc(con, ROOT, LOAD)
            pc.minutes(4, 100, p302=90)
            self.assertEqual(pc.slowdowns()[0]["causes"][0]["script"], "simulate.cjs")
            dump = "\n".join(con.iterdump())
            for marker in ("ZZFOLDERZZ", "ZZARGZZ", "--key"):
                self.assertNotIn(marker, dump)

    def test_no_title_in_a_slowdown(self):
        with database() as con:
            pc = Pc(con, ROOT, LOAD)
            pc.files = [session(ROOT, title="ZZTITLEZZ")]
            pc.minutes(4, 100, p302=90)
            for name in ("slowdown", "slowdown_cause", "note", "event"):
                self.assertNotIn("ZZTITLEZZ", str(con.execute("SELECT * FROM " + name).fetchall()))

    def test_script_names(self):
        for cmd, expected in (
                ("node simulate.cjs 8 60", "simulate.cjs"), ("node --max-old-space-size=99 a.js", "a.js"),
                ('"C:\\Program Files\\nodejs\\node.exe" --max-old-space-size=4096 "E:\\my work\\load it.cjs" x.py', "load it.cjs"),
                ("node -r dotenv/config app.js", "app.js"),
                ("python -X utf8 -u C:/a/run.py --key K", "run.py"),
                ("powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\\x\\Go.ps1 -Token abc", "Go.ps1"),
                ("deno run -A x.ts", "x.ts"), ("bash -e ./build.sh all", "build.sh")):
            self.assertEqual(owners.script_from_cmdline(cmd), expected, cmd)

    def test_an_argument_a_folder_or_a_key_is_never_a_script_name(self):
        for cmd in ("node --eval=main() secret.js", "node --print=1 secret.js", "bun --eval=x secret.ts", "node --title=x secret.js",
                    'powershell.exe -NoProfile "& C:\\aa\\run.ps1 -Customer secret.ps1"', 'powershell "Remove-Item secret.ps1"',
                    "powershell.exe -NoProfile \"& 'C:\\t\\run.ps1' -Config C:\\c\\secret.ps1\"", "powershell secret.ps1",
                    'powershell -File "C:\\a\\run.ps1 -Customer secret.ps1"', "node sk-proj-AbC1_dEf2-GhI3jKl4.js",
                    "node --inspect-brk a.js secret.py", "node --title x.js", "python -m pytest secret.py", 'python -c "x" secret.py',
                    "bash -c ./secret.sh", "powershell -Command secret.ps1", "node TOKEN=secret.js", "python https://u:secret@h/x.py",
                    "python C:\\secret folder\\run.py", "node sk-ABCDEFGH12345678.js", "node 123e4567-e89b-12d3-a456-426614174000.js",
                    "node C:\\secret\\", "prettier.exe secret.js", "node " + "x" * 70 + ".js", "node secret", "node", ""):
            self.assertEqual(owners.script_from_cmdline(cmd), "", cmd)


class OnThePage(unittest.TestCase):

    def page(self, pc):
        path = Path(pc.con.execute("PRAGMA database_list").fetchone()[2])
        uss = machine.uss_mb
        machine.uss_mb = lambda row: (row["ws"], False)
        self.addCleanup(setattr, machine, "uss_mb", uss)
        return screen.Monitor(connect=lambda: store.connect(path), read=pc.reading,
                              read_sessions=lambda: (pc.files, 0, set()), me=-1, only=set()).page()

    def test_the_figures_for_the_ranking_by_processor(self):
        """AC-8."""
        with database() as con:
            pc = Pc(con, ROOT, LOAD, *(proc(400 + i, 100, "app%d.exe" % i, priv=90) for i in range(3)))
            pc.files = [session(ROOT)]
            pc.pass_time(100, p302=50, p400=5, p401=20, p402=10)
            page = self.page(pc)
            busiest = sorted(page["rows"], key=lambda r: -r["cpu"])[:3]
            self.assertEqual([(r["label"], max(r["tree"], key=lambda p: p["cpu"])["name"], round(r["cpu"])) for r in busiest],
                             [("Fix the parser", "node.exe", 50), ("app1.exe", "app1.exe", 20), ("app2.exe", "app2.exe", 10)])
            self.assertEqual(page["cpu"], 100)

    def test_unknown_is_not_zero(self):
        with database() as con:
            pc = Pc(con, ROOT)
            con.execute("DELETE FROM run_state")
            page = self.page(pc)
            self.assertEqual(({r["cpu"] for r in page["rows"]}, page["cpu"]), ({None}, None))

    def test_a_running_slowdown_and_those_of_the_last_seven_days(self):
        """AC-9."""
        with database() as con:
            pc = Pc(con, ROOT, LOAD)
            pc.minutes(3, 95, p302=90)
            pc.minutes(3, 10)
            pc.pass_time(10, 7 * 24 * 3600 - 60 * MIN)
            pc.minutes(4, 95, p302=90)
            page = self.page(pc)
            self.assertEqual([s["running"] for s in page["slowdowns"]], [True, False])
            self.assertNotIn("ZZ", json.dumps(page["slowdowns"]))
            pc.pass_time(10, 60 * MIN)
            self.assertEqual(len(self.page(pc)["slowdowns"]), 1)

    def test_a_reading_that_failed_is_reported(self):
        with database() as con:
            pc = Pc(con, ROOT)
            self.assertIsNone(self.page(pc)["recorder"]["totals_ms"])
            pc.fails = True
            pc.minutes(5, 50)
            self.assertEqual(self.page(pc)["recorder"]["totals_ms"], pc.ms(5))


class Forgetting(unittest.TestCase):
    """AC-10."""

    def test_only_old_script_names_go_and_nothing_is_left_in_the_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "monitor.db"
            with contextlib.closing(store.connect(path)) as con:
                pc = Pc(con, ROOT, dict(LOAD, cmd="node ZZOLDZZ.cjs"))
                pc.minutes(3, 95, p302=90)
                pc.minutes(2, 10)
                pc.rows[302]["cmd"] = "node ZZNEWZZ.cjs"
                pc.pass_time(10, 40 * 24 * 3600)
                pc.minutes(4, 95, p302=90)
                before = store.titles_before(30, pc.ms(0) + 40 * store.DAY_MS)
                self.assertEqual(store.count_scripts(con, before), 1)
                self.assertEqual(store.forget_titles(con, before, 30), (0, 1))
                self.assertTrue(store.scrub(con))
                old = one(con, "SELECT COUNT(*), SUM(cpu_sum) > 0 FROM slowdown_cause WHERE script IS NULL AND program = 'node.exe'")
                self.assertEqual(old, (1, 1), "the figures stay")
            data = b"".join(f.read_bytes() for f in Path(d).iterdir())
            self.assertNotIn(b"ZZOLDZZ", data)
            self.assertIn(b"ZZNEWZZ", data)

    def test_the_command_counts_and_deletes_them(self):
        with tempfile.TemporaryDirectory() as d:
            with contextlib.closing(store.connect(Path(d) / "monitor.db")) as con:
                pc = Pc(con, ROOT, LOAD)
                pc.minutes(4, 95, p302=90)
            run = CommandLineOutput().run_cli
            self.assertRegex(run(d, "forget-titles", "0")[1], r"name 1 scripts")
            self.assertRegex(run(d, "forget-titles", "0", "--yes")[1], r"and 1 script names")
            self.assertRegex(run(d, "forget-titles", "0")[1], r"name 0 scripts")


if __name__ == "__main__":
    unittest.main()
