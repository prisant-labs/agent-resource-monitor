"""When a warning is shown, what it says, and what happens when it cannot be shown."""

import contextlib
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree

from agent_resource_monitor import __main__ as cli
from agent_resource_monitor import collector, machine, store, warning

from .helpers import SECOND, database, proc, reading, session, table
from .test_records import CommandLineOutput, one, take

ROOT = proc(301, 100, "claude.exe", priv=3000, ws=200)
ROOT2 = proc(302, 100, "claude.exe", priv=2000, ws=200)


def events(con, kind="memory-warning"):
    return [d for d, in con.execute("SELECT detail FROM event WHERE kind = ? ORDER BY id", (kind,))]


class Rules(unittest.TestCase):

    def test_once_at_the_limit_then_every_five_points(self):
        self.assertFalse(warning.is_due(84.9, 85, None))
        self.assertTrue(warning.is_due(85, 85, None))
        self.assertFalse(warning.is_due(89.9, 85, 85))
        self.assertTrue(warning.is_due(90, 85, 85))

    def test_it_rearms_only_well_below_the_limit(self):
        self.assertEqual(warning.rearmed(80, 85, 91), 91)
        self.assertIsNone(warning.rearmed(79.9, 85, 91))

    def test_a_limit_of_100_is_off(self):
        self.assertFalse(warning.is_due(100, 100, None))

    def test_an_unknown_limit_is_not_pressure(self):
        self.assertEqual(warning.share({"commit_used": 5, "commit_limit": 0}), 0)


class Text(unittest.TestCase):

    def test_two_programs_stay_apart(self):
        self.assertEqual(warning.largest([("program", "a", 2), ("program", "b", 1)]), [("a", 2), ("b", 1)])

    def test_sessions_are_counted_together_and_outrank_a_bigger_single_program(self):
        got = warning.largest([("program", "a.exe", 900), ("session", "one", 500), ("session", "two", 500),
                               ("small", "Small programs", 9999), ("monitor", "This monitor", 9999),
                               ("codex", "Codex", 300), ("codex", "Codex", 1), ("leftover", "node.exe", 200)])
        self.assertEqual(got, [("2 Claude sessions", 1000), ("a.exe", 900), ("Codex", 301)])

    def test_one_of_a_kind(self):
        self.assertEqual([n for n, _ in warning.largest([("session", "x", 2), ("leftover", "y", 1)])],
                         ["1 Claude session", "1 leftover"])

    def test_the_whole_message(self):
        memory = {"commit_used": 87 * 1024, "commit_limit": 100 * 1024}
        self.assertEqual(warning.message(memory, [("codex", "Codex", 2048)]),
                         ("Memory is 87% committed", "87 of 100 GB in use. Largest: Codex 2.0 GB."))
        self.assertEqual(warning.message(memory, [("codex", "Codex", 2048)], 3)[1],
                         "87 of 100 GB in use. Largest 3 min ago: Codex 2.0 GB.")
        self.assertEqual(warning.message(memory, [])[1], "87 of 100 GB in use.")


class Collected(unittest.TestCase):

    def test_each_step_is_shown_once_and_dropping_rearms_it(self):
        with database() as con:
            shown = []
            for i, used in enumerate((8400, 8600, 8700, 9100, 8600, 7900, 8600)):
                take(con, reading(table(), at_s=300 * i, commit_used=used), notify=lambda *a: shown.append(a[0]))
            self.assertEqual(shown, ["Memory is %d%% committed" % n for n in (86, 91, 86)])
            self.assertEqual(len(events(con)), 3)

    def test_no_session_title_reaches_the_notification_or_the_event(self):
        with database() as con:
            shown = []
            take(con, reading(table(ROOT, ROOT2), commit_used=9000),
                 [session(ROOT, "a", "ZZSECRETZZ"), session(ROOT2, "b", "ZZSECRETZZ")], notify=lambda *a: shown.append(a))
            self.assertIn("2 Claude sessions 4.9 GB", shown[0][1])
            self.assertNotIn("ZZSECRETZZ", str(shown) + str(events(con)))

    def test_a_warning_windows_refuses_does_not_lose_the_sample_or_repeat(self):
        with database() as con:
            notify = mock.Mock(side_effect=machine.NotificationsOff("off"))
            for i in range(3):
                self.assertIsNotNone(take(con, reading(table(), at_s=60 * i, commit_used=9000), notify=notify))
            self.assertEqual((notify.call_count, len(events(con)), events(con, "warning-not-shown")), (1, 1, ["off"]))

    def test_a_warning_that_failed_is_tried_on_the_next_runs_and_then_given_up(self):
        slow = machine.NotifyError("slow")
        for effects, calls in (([slow, None], 2), ([slow] * 9, 3), ([SystemExit, None], 2)):  # the last is a run cut short
            with database() as con:
                notify = mock.Mock(side_effect=effects)
                for i in range(6):
                    try:
                        take(con, reading(table(), at_s=60 * i, commit_used=9000 + i), notify=notify)
                    except SystemExit:
                        pass
                self.assertEqual((notify.call_count, len(events(con))), (calls, 1))
                self.assertEqual(len(events(con, "warning-not-shown")), effects[:calls].count(slow))

    def test_a_dip_starts_over_a_warning_nobody_saw_but_not_one_that_was_shown(self):
        for first, shares in ((machine.NotifyError("slow"), [90, 87]), (SystemExit, [90, 87]), (None, [90]),
                              (machine.NotificationsOff("off"), [90])):
            with database() as con:
                notify = mock.Mock(side_effect=[first, None, None])
                for i, used in enumerate((9000, 8400, 8700, 8800)):
                    try:
                        take(con, reading(table(), at_s=60 * i, commit_used=used), notify=notify)
                    except SystemExit:
                        pass
                self.assertEqual([c.args[0] for c in notify.call_args_list],
                                 ["Memory is %d%% committed" % n for n in shares], first)

    def test_a_second_try_does_not_wait_for_the_interval(self):
        with database() as con:
            store.change_setting(con, "warn_commit_pct", 60)
            notify = mock.Mock(side_effect=[machine.NotifyError("slow"), None])
            with mock.patch.object(machine, "memory_totals", return_value={"commit_used": 70, "commit_limit": 100}):
                for i, stored in enumerate((True, True, False)):
                    r = reading(table(), at_s=60 * i, commit_used=7000)
                    with mock.patch.object(machine, "wall_ft", return_value=r.wall_ft), \
                            mock.patch.object(machine, "awake_clock", return_value=r.awake):
                        self.assertEqual(take(con, r, if_due=True, notify=notify) is not None, stored, i)
            self.assertEqual(notify.call_count, 2)

    def test_a_run_that_cannot_show_warnings_leaves_none_waiting(self):
        with database() as con:
            take(con, reading(table(), commit_used=9000))
            self.assertEqual(store.note(con, "warning_tries"), 0)

    def test_a_dip_seen_only_between_samples_rearms_it(self):
        with database() as con:
            r = reading(table(), commit_used=9100)
            r.wall_ft, r.awake = machine.wall_ft() - 5 * SECOND, machine.awake_clock() - 5 * SECOND
            take(con, r)
            r = reading(table(), commit_used=8900)
            r.wall_ft, r.awake = machine.wall_ft(), machine.awake_clock()
            for used, stored in ((60, False), (89, True)):
                with mock.patch.object(machine, "memory_totals", return_value={"commit_used": used, "commit_limit": 100}):
                    self.assertEqual(take(con, r, if_due=True) is not None, stored, used)
            self.assertEqual(len(events(con)), 2)

    def test_the_setting_moves_the_limit(self):
        with database() as con:
            store.change_setting(con, "warn_commit_pct", 100)
            take(con, reading(table(), commit_used=9990))
            self.assertEqual(events(con), [])
            store.change_setting(con, "warn_commit_pct", 50)
            take(con, reading(table(), at_s=300, commit_used=5000))
            self.assertEqual(len(events(con)), 1)

    def test_a_new_warning_does_not_wait_for_the_interval(self):
        with database() as con:
            store.change_setting(con, "warn_commit_pct", 60)
            first = reading(table())
            first.wall_ft, first.awake = machine.wall_ft() - 70 * SECOND, machine.awake_clock() - 70 * SECOND
            take(con, first)
            memory = {"commit_used": 70, "commit_limit": 100}
            now = reading(table(), commit_used=7000)
            now.wall_ft, now.awake = machine.wall_ft(), machine.awake_clock()
            with mock.patch.object(machine, "memory_totals", return_value=memory):
                self.assertIsNotNone(take(con, now, if_due=True))
                self.assertEqual(len(events(con)), 1)
                self.assertIsNone(take(con, now, if_due=True))  # warned already, so back to the interval

    def test_a_failed_read_still_warns_with_the_last_figures(self):
        with database() as con:
            r = reading(table(ROOT))
            r.wall_ft = machine.wall_ft() - 240 * SECOND
            take(con, r, [session(ROOT)])
            shown = []
            memory = {"commit_used": 95 * 1024, "commit_limit": 100 * 1024}

            def fail():
                raise machine.ReadError("no table")
            with mock.patch.object(machine, "memory_totals", return_value=memory):
                for _ in range(2):
                    with self.assertRaises(machine.ReadError):
                        collector.collect(con, read=fail, notify=lambda *a: shown.append(a))
            self.assertEqual(len(shown), 1)
            self.assertIn("Largest 4 min ago: 1 Claude session 2.9 GB", shown[0][1])
            self.assertEqual(one(con, "SELECT COUNT(*) FROM sample"), (1,))


    def test_the_last_figures_are_those_of_the_last_run_even_after_the_clock_moved_back(self):
        with database() as con:
            now = machine.wall_ft()
            for ago_s, mb in ((600, 1024), (-6 * 3600, 9999), (5, 2048)):
                r = reading(table(dict(ROOT, priv=mb)), at_s=1000 - ago_s)
                r.wall_ft = now - ago_s * SECOND
                take(con, r, [session(ROOT)])
            shown = []
            with mock.patch.object(machine, "memory_totals", return_value={"commit_used": 95, "commit_limit": 100}):
                collector._warn_without_a_sample(con, store.settings(con), lambda *a: shown.append(a[1]))
            self.assertIn("Largest 1 min ago: 1 Claude session 2.0 GB", shown[0])

    def test_a_warning_before_the_first_sample_shows_in_status(self):
        with tempfile.TemporaryDirectory() as d:
            with contextlib.closing(store.connect(Path(d) / "monitor.db")) as con:
                with mock.patch.object(machine, "memory_totals", return_value={"commit_used": 95, "commit_limit": 100}):
                    collector._warn_without_a_sample(con, store.settings(con), None)
            self.assertIn("Memory is 95% committed", CommandLineOutput().run_cli(d, "status")[1])


class Notification(unittest.TestCase):

    def test_the_script_has_no_window_and_no_profile(self):
        call = self.run_with()
        self.assertEqual(call.kwargs["creationflags"], subprocess.CREATE_NO_WINDOW)
        self.assertIn("-NoProfile", call.args[0])

    def test_turned_off_is_told_apart(self):
        with self.assertRaises(machine.NotificationsOff):
            self.run_with(out=b"DisabledForUser")
        with self.assertRaises(machine.NotifyError) as caught:
            self.run_with(code=1)
        self.assertNotIsInstance(caught.exception, machine.NotificationsOff)

    def run_with(self, title="T", text="x", code=0, out=b"Enabled\r\n"):
        done = subprocess.CompletedProcess([], code, out, b"bad thing\nmore")
        with mock.patch("subprocess.run", return_value=done) as run:
            machine.notify(title, text)
        return run.call_args

    def test_text_travels_beside_the_script_and_never_in_it(self):
        text = "a'b\"c $(calc) `x & <y> \u201cq\u201d \x07\ud83d."
        call = self.run_with("ZZTITLE", text)
        self.assertNotIn("ZZTITLE", " ".join(call.args[0]))
        toast = ElementTree.fromstring(call.kwargs["env"]["AGENT_RESOURCE_MONITOR_TOAST"])
        self.assertEqual([t.text for t in toast.iter("text")],
                         ["ZZTITLE", "a'b\"c $(calc) `x & <y> \u201cq\u201d ."])
        self.assertEqual(call.kwargs["timeout"], 20)
        self.assertEqual(call.kwargs["env"].get("PATH"), os.environ.get("PATH"))

    def test_every_way_it_can_fail_is_one_error(self):
        for kw in ({"code": 1}, {"out": b"DisabledForUser"}, {"out": b""}):
            with self.assertRaises(machine.NotifyError, msg=kw):
                self.run_with(**kw)
        for error in (OSError("x"), subprocess.TimeoutExpired("x", 1)):
            with mock.patch("subprocess.run", side_effect=error), self.assertRaises(machine.NotifyError):
                machine.notify("T", "x")


class CommandLine(unittest.TestCase):

    def test_collect_can_show_warnings(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(cli.collector, "collect", return_value=None) as c:
            CommandLineOutput().run_cli(d, "collect", "--if-due")
        self.assertIs(c.call_args.kwargs["notify"], machine.notify)

    def test_test_warning(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(machine, "notify") as notify:
                self.assertEqual(CommandLineOutput().run_cli(d, "test-warning")[0], 0)
            notify.assert_called_once()
            with mock.patch.object(machine, "notify", side_effect=machine.NotifyError("off")):
                self.assertEqual(CommandLineOutput().run_cli(d, "test-warning")[0], 1)
            self.assertIn("off", Path(d, "collector.log").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
