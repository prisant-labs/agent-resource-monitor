"""The figures behind the charts, compared with averages worked out by hand."""

import contextlib
import unittest
from pathlib import Path
from unittest import mock

from agent_resource_monitor import history, origins, owners, store

from .helpers import database, proc, reading, session, table
from .test_origins import FILES, PC
from .test_records import take

HOUR, MIN = store.HOUR_MS, 60_000
NOW = 500_000 * HOUR + 30 * MIN  # half past, so that the last step is not a whole one


def owner(con, kind, key, label=None, seen=NOW):
    return con.execute("INSERT INTO owner (kind, key, label, first_seen_ms, last_seen_ms) VALUES (?,?,?,0,?) RETURNING id",
                       (kind, key, label or key, seen)).fetchone()[0]


def sample(con, ts, weight=5 * MIN, cpu=None, unowned=None, limit=1000.0, none=10.0, **owned):
    """One stored sample. owned: name=(id, memory, processor)."""
    used = none + sum(mb for _, mb, _ in owned.values())
    con.execute("INSERT INTO sample VALUES (?,1,?,?,2000,500,?,?,?,?,?,1,100,50,900)",
                (ts, weight, weight, limit, used, none, cpu, 0.0 if cpu is not None and unowned is None else unowned))
    for i, mb, share in owned.values():
        con.execute("INSERT INTO owner_sample VALUES (?,?,1,?,?,NULL,NULL,?,1,1)", (ts, i, mb / 2, mb, share))


def helper(con, ts, owner_id, name, copies, mb):
    con.execute("INSERT INTO helper_sample VALUES (?,?,?,?,?,?,?,NULL,NULL,1,1)", (ts, owner_id, name, copies, 3 * copies, mb / 2, mb))


class Tools(unittest.TestCase):
    """What Codex started, over a period. 100 MB for 1 minute and nothing for 4 minutes are 20 MB on average."""

    def tools(self, con, days, now=NOW):
        return history.History().period(con, days, now)["tools"]

    def test_an_absent_tool_held_nothing_only_where_it_was_looked_for(self):
        with database() as con:
            s, c, at = owner(con, "session", "s"), owner(con, "codex", "c"), 499_999 * HOUR
            sample(con, at - MIN, 60 * MIN, c=(c, 900, 1.0))
            helper(con, at - MIN, c, "@playwright/mcp", 9, 900)  # by an older version, which looked at Codex's own row only
            sample(con, at + 5 * MIN, 1 * MIN, s=(s, 100, 1.0), c=(c, 50, 1.0))
            for i, copies, mb in ((s, 1, 60), (c, 2, 40)):
                helper(con, at + 5 * MIN, i, "@playwright/mcp", copies, mb)
            helper(con, at + 5 * MIN, c, owners.CODEX_ITSELF, 1, 10)
            sample(con, at + 9 * MIN, 4 * MIN, s=(s, 100, 1.0))
            con.execute("INSERT INTO totals VALUES (?, 99, 2000, 1900, 1000, 990)", (at + 10 * MIN,))  # nothing about owners
            store.set_note(con, "helpers", {"since": at + 5 * MIN, "last": at + 9 * MIN})
            for days in history.PERIODS:
                found = self.tools(con, days)
                one, = found["rows"]
                self.assertEqual((found["since"], found["covered"], found["whole"]), (at + 5 * MIN, 5 * MIN, False), days)
                self.assertEqual((one["name"], one["most"], one["at"], one["then"]), ("@playwright/mcp", 3, at + 5 * MIN, 100))
                self.assertAlmostEqual(one["commit"], 20)
                self.assertAlmostEqual(one["copies"], 3 / 5)

    def test_nothing_is_known_before_the_first_full_look(self):
        with database() as con:
            c = owner(con, "codex", "c")
            sample(con, NOW - 5 * MIN, c=(c, 900, 1.0))
            helper(con, NOW - 5 * MIN, c, "@playwright/mcp", 9, 900)
            self.assertEqual(self.tools(con, 1), {"since": None, "covered": 0, "whole": False, "rows": []})

    def test_the_recorder_starts_again_after_a_sample_of_another_version(self):
        with database() as con:
            r = [reading(table(), at_s=300 * i) for i in range(4)]
            first, second = take(con, r[0]), take(con, r[1])
            self.assertEqual(store.note(con, "helpers"), {"since": first, "last": second})
            kept = store.note(con, "helpers")
            take(con, r[2])
            store.set_note(con, "helpers", kept)  # as if an older version had stored the third
            last = take(con, r[3])
            self.assertEqual(store.note(con, "helpers"), {"since": last, "last": last})

    def test_hours_know_nothing_of_tools_and_say_so(self):
        with database() as con:
            c, at = owner(con, "codex", "c"), 499_950 * HOUR
            for i in range(24):
                sample(con, at + (5 * i + 5) * MIN - 1, c=(c, 100, 1.0))
                helper(con, at + (5 * i + 5) * MIN - 1, c, "@playwright/mcp", 1 + i // 12, 50)
            store.set_note(con, "helpers", {"since": at, "last": at})
            asked = history.History()
            self.assertEqual(asked.period(con, 7, NOW)["tools"]["covered"], 120 * MIN)
            store.roll_up(con, at + store.DAY_MS + HOUR, 1)
            found = self.tools(con, 7)
            self.assertEqual((found["covered"], found["rows"][0]["copies"], found["rows"][0]["commit"]), (60 * MIN, 2, 50))
            store.set_note(con, "helpers", {"since": NOW, "last": NOW})
            self.assertEqual(asked.period(con, 7, NOW)["tools"]["covered"], 0, "what was kept is not used when it began later")


def origins_of(con, ts, cpu=None, **mb):
    """What a sample of version 4 holds: a row for every origin."""
    for name in origins.ORIGINS:
        con.execute("INSERT INTO origin_sample VALUES (?,?,1,?,?,?)", (ts, name, int(mb.get(name, 0) > 0), mb.get(name, 0), cpu))


class Together(unittest.TestCase):
    """ChatGPT and Codex by what started them, over a period."""

    def steps(self, con, days=7):
        return history.History().period(con, days, NOW)

    def test_only_samples_that_looked_for_them_count_and_none_there_is_zero(self):
        with database() as con:
            c, at = owner(con, "codex", "c"), 499_999 * HOUR
            sample(con, at + 1 * MIN, 1 * MIN, cpu=10, c=(c, 100, 1.0))
            origins_of(con, at + 1 * MIN, cpu=2.0, desktop=60, claude=40)
            sample(con, at + 5 * MIN, 4 * MIN, cpu=10)
            origins_of(con, at + 5 * MIN, cpu=None)
            sample(con, at + 9 * MIN, 4 * MIN, cpu=10, c=(c, 900, 9.0))  # by an older version
            con.execute("INSERT INTO totals VALUES (?, 99, 2000, 1900, 1000, 990)", (at + 10 * MIN,))
            before = self.steps(con)
            step, = before["steps"]
            self.assertEqual((step["covered"], step["codex"]["covered"], before["codex_first"]), (9 * MIN, 5 * MIN, at + MIN))
            self.assertAlmostEqual(sum(step["codex"]["commit"].values()), 20)
            self.assertEqual({o: round(v, 9) for o, v in step["codex"]["commit"].items()}, {"desktop": 12, "claude": 8, "standalone": 0, "unknown": 0})
            self.assertAlmostEqual(step["codex"]["copies"], 2 / 5)
            self.assertAlmostEqual(step["codex"]["cpu"], 8, msg="2% for each of four origins, over the minute that is known")
            for days in (1, 90):
                self.assertTrue(any(s["codex"] for s in self.steps(con, days)["steps"]))
            store.roll_up(con, at + 3 * store.DAY_MS, 1)
            self.assertEqual(con.execute("SELECT (SELECT COUNT(*) FROM origin_sample), (SELECT COUNT(*) FROM origin_hour)").fetchone(), (0, 4))
            rolled, = self.steps(con)["steps"]
            self.assertEqual(rolled["codex"]["covered"], 5 * MIN)
            for key in ("copies", "cpu"):
                self.assertAlmostEqual(rolled["codex"][key], step["codex"][key])
            for name, mb in step["codex"]["commit"].items():
                self.assertAlmostEqual(rolled["codex"]["commit"][name], mb)

    def test_two_parts_of_an_hour_add_up(self):
        with database() as con:
            at = 499_950 * HOUR
            for i in range(12):
                sample(con, at + (5 * i + 5) * MIN - 1)
                origins_of(con, at + (5 * i + 5) * MIN - 1, cpu=i, unknown=10 * i)
            whole, = self.steps(con)["steps"]
            with mock.patch.object(store, "HOUR_MS", 30 * MIN):  # the first half hour goes first
                store.roll_up(con, at + store.DAY_MS + 30 * MIN, 1)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM sample").fetchone(), (6,))
            half, = self.steps(con)["steps"]
            store.roll_up(con, at + 2 * store.DAY_MS, 1)
            hour, = self.steps(con)["steps"]
        for other in (half, hour):
            self.assertAlmostEqual(other["codex"]["commit"]["unknown"], whole["codex"]["commit"]["unknown"])
            self.assertAlmostEqual(other["codex"]["cpu"], whole["codex"]["cpu"])
            self.assertEqual(other["codex"]["covered"], HOUR)

    def test_history_from_before_is_not_known(self):
        with database() as con:
            sample(con, NOW - 5 * MIN, c=(owner(con, "codex", "c"), 900, 1.0))
            found = self.steps(con)
            self.assertEqual((found["codex_first"], [s["codex"] for s in found["steps"]]), (None, [None]))

    def test_an_error_in_the_summary_costs_no_sample(self):
        for broken in ("find", "stored"):
            with self.subTest(broken), database() as con:
                with mock.patch.object(origins, broken, side_effect=KeyError("CANARY")):
                    for s in (0, 300):
                        self.assertIsNotNone(take(con, reading(table(*PC), at_s=s), FILES))
                counts = [con.execute("SELECT COUNT(*) FROM " + t).fetchone()[0] for t in ("sample", "origin_sample")]
                self.assertEqual((counts, store.note(con, "helpers")), ([2, 0], None))
                self.assertEqual(con.execute("SELECT kind, detail FROM event").fetchall(), [("summary-failed", "KeyError")], "once a day")
                self.assertGreater(con.execute("SELECT COUNT(*) FROM helper_sample").fetchone()[0], 0, "the row of Codex is split up as ever")
                after = take(con, reading(table(*PC), at_s=600), FILES)
                self.assertEqual(store.note(con, "helpers"), {"since": after, "last": after})

    def test_what_the_recorder_stores_adds_up_to_the_summary_of_the_page(self):
        with database() as con:
            ts = take(con, reading(table(*PC)), FILES)
            rows = con.execute("SELECT origin, procs, copies, commit_mb, cpu_pct FROM origin_sample WHERE ts_ms = ?", (ts,)).fetchall()
        self.assertEqual({o: (n, c, mb) for o, n, c, mb, _ in rows}, {"desktop": (6, 1, 60), "claude": (4, 1, 40), "standalone": (0, 0, 0), "unknown": (5, 1, 50)})
        self.assertEqual({cpu for *_, cpu in rows}, {None}, "the first sample knows no processor use")


class Steps(unittest.TestCase):

    def period(self, con, days, now=NOW):
        return history.History().period(con, days, now)

    def test_an_average_weights_each_sample_and_an_absent_owner_held_nothing(self):
        with database() as con:
            s, b = owner(con, "session", "s"), owner(con, "browser", "x.exe")
            at = 499_999 * HOUR
            sample(con, at + 5 * MIN, 5 * MIN, cpu=40, unowned=10, a=(s, 100, 30.0))
            sample(con, at + 20 * MIN, 15 * MIN, cpu=80, unowned=20, a=(s, 300, 20.0), b=(b, 40, 40.0))
            step, = self.period(con, 7)["steps"]
        self.assertEqual((step["from"], step["to"], step["covered"]), (at, at + HOUR, 20 * MIN))
        self.assertEqual(step["commit"], {"claude": (100 * 5 + 300 * 15) / 20, "browsers": 40 * 15 / 20})
        self.assertEqual((step["none"], step["commit_used"], step["commit_peak"]), (10, (110 * 5 + 350 * 15) / 20, 350))
        self.assertEqual(step["cpu"], {"claude": (30 * 5 + 20 * 15) / 20, "browsers": 40 * 15 / 20})
        self.assertEqual((step["unowned"], step["cpu_used"], step["cpu_peak"]), ((10 * 5 + 20 * 15) / 20, (40 * 5 + 80 * 15) / 20, 80))
        for whole, parts, rest in (("commit_used", "commit", "none"), ("cpu_used", "cpu", "unowned")):
            self.assertAlmostEqual(step[whole], sum(step[parts].values()) + step[rest], msg="the stack ends at the PC's figure")

    def test_an_unknown_processor_figure_is_left_out_and_never_zero(self):
        with database() as con:
            s, at = owner(con, "session", "s"), 499_998 * HOUR
            sample(con, at + 5 * MIN, cpu=None, a=(s, 100, None))
            sample(con, at + 60 * MIN - 1, 55 * MIN, cpu=40, a=(s, 100, 40.0))
            sample(con, at + HOUR + 5 * MIN, cpu=None, a=(s, 200, None))
            known, unknown = self.period(con, 7)["steps"]
        self.assertEqual((known["cpu_used"], known["cpu"]), (40, {"claude": 40}))
        self.assertEqual((unknown["cpu_used"], unknown["cpu"], unknown["unowned"], unknown["cpu_peak"]), (None, None, None, None))
        self.assertEqual((unknown["commit_used"], unknown["commit"]), (210, {"claude": 200}))

    def test_hours_that_were_rolled_up_give_the_same_figures(self):
        with database() as con:
            s, at = owner(con, "session", "s"), 499_950 * HOUR
            for i in range(24):  # two hours, the second one half known
                sample(con, at + (5 * i + 5) * MIN - 1, cpu=None if i > 17 else i, unowned=None if i > 17 else i / 2, limit=1000 + i,
                       a=(s, 100 + i, None if i > 17 else i / 2))
            before = self.period(con, 7)
            store.roll_up(con, at + store.DAY_MS + HOUR, 1)  # only the first hour is old enough
            self.assertEqual(con.execute("SELECT (SELECT COUNT(*) FROM sample), (SELECT COUNT(*) FROM sample_hour)").fetchone(), (12, 1))
            after = self.period(con, 7)
            store.roll_up(con, at + 2 * store.DAY_MS, 1)
            last = self.period(con, 7)
            quarter, = self.period(con, 90)["steps"]
        for other in (after, last):
            for a, b in zip(before["steps"], other["steps"], strict=True):
                for key in a.keys() - {"commit", "cpu"}:
                    self.assertAlmostEqual(a[key], b[key], msg=key)
                self.assertAlmostEqual(a["commit"]["claude"], b["commit"]["claude"])
                self.assertAlmostEqual(a["cpu"]["claude"], b["cpu"]["claude"])
            self.assertEqual(before["largest"], other["largest"])
        self.assertAlmostEqual(quarter["cpu_used"], sum(range(18)) / 18)
        self.assertAlmostEqual(quarter["commit"]["claude"], 100 + 23 / 2)

    def test_an_hour_with_failed_readings_only_stays_in_the_charts(self):
        with database() as con:
            s, at = owner(con, "session", "s"), 499_950 * HOUR
            sample(con, at + 10 * MIN, a=(s, 100, None))
            for minute in (20, 70, 80):  # one beside a sample, and two in an hour of their own
                con.execute("INSERT INTO totals VALUES (?, 97, 2000, 1900, 900, 880)", (at + minute * MIN,))
            before = self.period(con, 7)["steps"]
            for _ in range(2):  # the clean-up runs every day
                store.roll_up(con, at + 3 * store.DAY_MS, 1)
                self.assertEqual(self.period(con, 7)["steps"], before)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM totals").fetchone(), (2,), "the hour with a sample holds its own peak")
            self.assertEqual([(s["covered"] > 0, s["commit_used"], s["commit_peak"]) for s in before], [(True, 110, 880), (False, 880, 880)])

    def test_a_day_shows_each_sample_for_the_time_it_stands_for(self):
        for minutes in (1, 5, 60):
            with self.subTest(minutes=minutes), database() as con:
                s, late = owner(con, "session", "s"), [7_000, 0, 12_000]  # samples are never evenly spaced
                n = min(200, 1380 // minutes)
                times = [NOW - (n - 1 - i) * minutes * MIN - late[i % 3] for i in range(n)]
                for a, b in zip([times[0] - minutes * MIN, *times], times):
                    sample(con, b, min(b - a, minutes * MIN), a=(s, 100, None))
                got = self.period(con, 1)["steps"]
                self.assertEqual(len(got), n)
                self.assertTrue(all(a["to"] == b["from"] for a, b in zip(got, got[1:])), "no false gaps")

    def test_sleep_is_a_gap_and_the_first_sample_is_known(self):
        with database() as con:
            s = owner(con, "session", "s")
            sample(con, NOW - 9 * HOUR, a=(s, 100, None))
            sample(con, NOW - HOUR, a=(s, 100, None))
            got = self.period(con, 1)
        self.assertEqual(got["first"], NOW - 9 * HOUR)
        self.assertEqual([(s["from"], s["to"]) for s in got["steps"]], [(NOW - 9 * HOUR - 5 * MIN, NOW - 9 * HOUR), (NOW - HOUR - 5 * MIN, NOW - HOUR)])

    def test_moments_with_totals_only_show_the_pc_and_no_programs(self):
        with database() as con:
            s = owner(con, "session", "s")
            sample(con, NOW - 60 * MIN, a=(s, 100, None))
            con.execute("INSERT INTO totals VALUES (?, 97, 2000, 1900, 900, 880)", (NOW - 50 * MIN,))
            sample(con, NOW - 45 * MIN, a=(s, 100, None))
            day = self.period(con, 1)["steps"]
            week = self.period(con, 7)["steps"]
        self.assertEqual([(s["commit_used"], s["commit"], s["cpu_used"]) for s in day], [(110, {"claude": 100}, None), (880, None, 97), (110, {"claude": 100}, None)])
        self.assertEqual([(s["commit_used"], s["commit_peak"], s["cpu_peak"], s["limit"]) for s in week], [(110, 880, 97, 900)])

    def test_a_sample_reaches_around_a_moment_with_totals_only(self):
        for minutes in (5, 60):
            with self.subTest(minutes=minutes), database() as con:
                s, t0 = owner(con, "session", "s"), NOW - 3 * HOUR
                sample(con, t0, a=(s, 100, None))
                con.execute("INSERT INTO totals VALUES (?, 97, 2000, 1900, 900, 880)", (t0 + minutes * MIN,))
                sample(con, t0 + (minutes + 1) * MIN, minutes * MIN, a=(s, 200, None))
                got = [((a["from"] - t0) // MIN, (a["to"] - t0) // MIN, a["commit_used"]) for a in self.period(con, 1)["steps"]]
                self.assertEqual(got, [(-5, 0, 110), (1, minutes - 1, 210), (minutes - 1, minutes, 880), (minutes, minutes + 1, 210)])

    def test_the_first_of_equal_peaks_is_the_one_shown(self):
        with database() as con:
            s = owner(con, "session", "s")
            for h in (30, 20, 10):
                sample(con, NOW - h * HOUR, a=(s, 100, None))
            self.assertEqual(self.period(con, 7)["largest"][0]["at"], (NOW - 30 * HOUR) // HOUR * HOUR)

    def test_the_lowest_limit_counts(self):
        with database() as con:
            s, at = owner(con, "session", "s"), 499_990 * HOUR
            sample(con, at + MIN, limit=600.0, a=(s, 1, None))
            sample(con, at + 9 * MIN, limit=900.0, a=(s, 1, None))
            self.assertEqual(self.period(con, 7)["steps"][0]["limit"], 600)

    def test_an_empty_database(self):
        with database() as con:
            for days in history.PERIODS:
                got = self.period(con, days)
                self.assertEqual((got["steps"], got["first"], got["largest"], got["slowdowns"]), ([], None, [], []))
            self.assertEqual(history.History().lines(con, NOW)["lines"], {})

    def test_small_programs_and_the_monitor_are_other(self):
        with database() as con:
            sample(con, NOW - MIN, a=(owner(con, "small", ""), 5, None), b=(owner(con, "monitor", ""), 6, None), c=(owner(con, "program", "chatgpt.exe"), 7, None))
            self.assertEqual(self.period(con, 1)["steps"][0]["commit"], {"other": 11, "chatgpt": 7})


class Kept(unittest.TestCase):

    def test_settled_steps_are_not_read_again_and_new_samples_still_count(self):
        with database() as con:
            s, past = owner(con, "session", "s", "One"), history.History()
            for h in range(40, 0, -1):
                sample(con, NOW - h * HOUR, a=(s, 100 + h, None))
            first = past.period(con, 7, NOW)
            with mock.patch.object(history, "steps", wraps=history.steps) as steps:
                self.assertEqual(past.period(con, 7, NOW), first)
                self.assertEqual(steps.call_args.args[1:], (500_000 * HOUR, NOW + 1, HOUR))
                sample(con, NOW + 10 * MIN, a=(s, 900, None))
                later = past.period(con, 7, NOW + 20 * MIN)
            self.assertEqual(later["largest"][0]["peak"], 900)
            self.assertEqual(later, history.History().period(con, 7, NOW + 20 * MIN), "the same as without anything kept")
            much_later = NOW + 6 * store.DAY_MS
            self.assertEqual(past.period(con, 7, much_later), history.History().period(con, 7, much_later), "old steps drop out")

    def test_a_title_that_was_forgotten_is_gone_from_the_next_answer(self):
        with database() as con:
            root, past = proc(301, 100, "claude.exe", priv=400), history.History()
            ts = take(con, reading(table(root)), [session(root, title="ZZSECRETZZ")])
            now = ts + 3 * HOUR
            self.assertIn("ZZSECRETZZ", str(past.period(con, 7, now)))
            store.forget_titles(con, store.titles_before(0, now))
            got = past.period(con, 7, now)
            self.assertNotIn("ZZSECRETZZ", str(got))
            self.assertEqual((got["largest"][0]["label"], got["largest"][0]["folder"], got["largest"][0]["peak"]), (store.FORGOTTEN, None, 400))

    def test_a_reader_sees_one_moment_while_samples_move_into_hours(self):
        with database() as con:
            s, at = owner(con, "session", "s"), 499_950 * HOUR
            sample(con, at + MIN, a=(s, 100, None))
            path = Path(con.execute("PRAGMA database_list").fetchone()[2])
            real = store.slowdowns

            def move(*args):
                with contextlib.closing(store.connect(path)) as other:
                    store.roll_up(other, NOW, 1)
                return real(*args)
            with mock.patch.object(history.store, "slowdowns", move):
                history.History().period(con, 7, NOW)
            self.assertFalse(con.in_transaction)
            self.assertEqual(history.History().period(con, 7, NOW)["steps"][0]["commit_used"], 110)


class Lines(unittest.TestCase):

    def test_half_hours_of_every_owner_that_is_still_there(self):
        with database() as con:
            s, gone = owner(con, "session", "s"), owner(con, "session", "old", seen=NOW - 5 * HOUR)
            sample(con, NOW - 2 * HOUR - 20 * MIN, 5 * MIN, cpu=10, a=(s, 100, 2.0), b=(gone, 50, 1.0))
            sample(con, NOW - 2 * HOUR - 10 * MIN, 10 * MIN, cpu=None, a=(s, 400, None))
            sample(con, NOW - MIN, a=(s, 70, None))
            got = history.History().lines(con, NOW)
        self.assertEqual(list(got["lines"]), ["session|s"])
        line = got["lines"]["session|s"]
        at = {i: v for i, v in enumerate(line["commit"]) if v is not None}
        self.assertEqual((len(line["commit"]), at), (48, {42: 300, 46: 70}))
        self.assertEqual((line["cpu"][42], line["cpu"][46]), (2, None))
        self.assertEqual(got["from"] + 48 * got["step"], NOW + 30 * MIN)

    def test_when_an_owner_last_used_the_processor(self):
        with database() as con:
            ids = {k: owner(con, "leftover", k) for k in ("worked", "quiet", "unknown", "edge", "yesterday")}
            gone = owner(con, "leftover", "gone", seen=NOW - 3 * HOUR)
            sample(con, NOW - 25 * HOUR, cpu=5, yesterday=(ids["yesterday"], 1, 9.0), quiet=(ids["quiet"], 1, 9.0))
            sample(con, NOW - 9 * HOUR, cpu=5, worked=(ids["worked"], 1, 2.0), quiet=(ids["quiet"], 1, None), unknown=(ids["unknown"], 1, None), gone=(gone, 1, 5.0))
            sample(con, NOW - 8 * HOUR, cpu=5, worked=(ids["worked"], 1, 0.06), quiet=(ids["quiet"], 1, 0.0), edge=(ids["edge"], 1, history.ACTIVE_PCT))
            sample(con, NOW, cpu=5, worked=(ids["worked"], 1, 0.0), quiet=(ids["quiet"], 1, 0.01), unknown=(ids["unknown"], 1, None))
            self.assertEqual(history.History().lines(con, NOW)["active"], {
                "leftover|worked": {"last": NOW - 8 * HOUR, "first": NOW - 9 * HOUR},
                "leftover|quiet": {"last": None, "first": NOW - 8 * HOUR}, "leftover|edge": {"last": None, "first": NOW - 8 * HOUR}})
            sample(con, NOW - 5 * HOUR, worked=(ids["worked"], 1, None))  # nobody knows what happened before it
            got = history.History().lines(con, NOW)["active"]
            self.assertEqual([got["leftover|" + k] for k in ("worked", "quiet")], [{"last": None, "first": NOW - 5 * HOUR}] * 2)

    def test_a_sample_counts_in_every_half_hour_that_it_reaches_into(self):
        with database() as con:
            s = owner(con, "session", "s")
            sample(con, NOW - 70 * MIN, 45 * MIN, cpu=10, a=(s, 100, 10.0))  # 25 minutes in one half hour, 20 in the next
            sample(con, NOW - 60 * MIN, 10 * MIN, cpu=40, a=(s, 400, 40.0))
            line = history.History().lines(con, NOW)["lines"]["session|s"]
        self.assertEqual({i: v for i, v in enumerate(line["commit"]) if v is not None}, {43: 100, 44: (100 * 20 + 400 * 10) / 30})
        self.assertEqual((line["cpu"][43], line["cpu"][44]), (10, (10 * 20 + 40 * 10) / 30))

    def test_long_intervals_leave_no_holes(self):
        for minutes in (1, 31, 45, 60):
            with self.subTest(minutes=minutes), database() as con:
                s = owner(con, "session", "s")
                for i in range(26 * 60 // minutes):
                    sample(con, NOW - i * minutes * MIN, minutes * MIN, a=(s, 100, None))
                commit = history.History().lines(con, NOW)["lines"]["session|s"]["commit"]
                self.assertEqual(commit[:47], [100] * 47)


if __name__ == "__main__":
    unittest.main()
