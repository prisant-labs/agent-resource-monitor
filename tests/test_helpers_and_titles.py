"""What is inside a Codex tree, forgetting titles, and upgrading a version 1 database."""

import contextlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from agent_resource_monitor import owners as O
from agent_resource_monitor import store

from .helpers import MCP, SECOND, database, proc, reading, session, table
from .test_records import CommandLineOutput, one, take

SCHEMA_V1 = Path(__file__).with_name("schema_v1.sql")
SCHEMA_V2 = Path(__file__).with_name("schema_v2.sql")
SCHEMA_V3 = Path(__file__).with_name("schema_v3.sql")
NPX = "cmd.exe /d /s /c \"npx -y @playwright/mcp@latest\""
APP = proc(600, 100, "chatgpt.exe", 9)
CODEX = proc(601, 600, "codex.exe", 8, cmd="codex.exe app-server", priv=100, ws=10)
CONSOLE = proc(602, 601, "conhost.exe", 8, priv=1)


def copy_of(pid, age_h, cmd=NPX):
    """One helper as npx starts it: cmd, its console, then node."""
    return [proc(pid, 601, "cmd.exe", age_h, cmd=cmd, priv=5), proc(pid + 1, pid, "conhost.exe", age_h, priv=1),
            proc(pid + 2, pid, "node.exe", age_h, cmd="node.exe other.js", priv=94)]


TREE = [APP, CODEX, CONSOLE, *copy_of(610, 7), *copy_of(620, 2), proc(630, 601, "git.exe", 1, cmd="git status", priv=3)]


class Helpers(unittest.TestCase):

    def split(self, *rows):
        procs = table(*rows)
        owned, _ = O.assign(procs, [], procs[4]["start"] + 10**13)
        codex, = [o for o in owned if o["kind"] == "codex"]
        return {name: {top: sorted(pids) for top, pids in copies.items()}
                for name, copies in O.helpers(procs, codex["pids"]).items()}

    def test_a_copy_is_what_codex_started_with_everything_below_it(self):
        self.assertEqual(self.split(*TREE), {
            O.CODEX_ITSELF: {None: [601, 602]},
            "@playwright/mcp": {610: [610, 611, 612], 620: [620, 621, 622]},
            "git.exe": {630: [630]}})

    def test_codex_inside_codex_is_still_codex(self):
        inner = proc(603, 601, "codex.exe", 7, cmd="codex.exe app-server")
        below = proc(604, 603, "node.exe", 6, cmd=MCP)
        self.assertEqual(self.split(APP, CODEX, inner, below),
                         {O.CODEX_ITSELF: {None: [601, 603]}, "@modelcontextprotocol/server-memory": {604: [604]}})

    def test_codex_below_a_helper_is_codex_and_what_it_starts_is_another_copy(self):
        inner = proc(613, 610, "codex.exe", 6, cmd="codex.exe exec")
        self.assertEqual(self.split(APP, CODEX, *copy_of(610, 7), inner, proc(614, 613, "cmd.exe", 5, cmd=NPX)), {
            O.CODEX_ITSELF: {None: [601, 613]}, "@playwright/mcp": {610: [610, 611, 612], 614: [614]}})

    def test_a_name_from_the_users_work_is_not_stored(self):
        for name, cmd in (("python.exe", "python.exe C:\\clients\\x\\ZZMARKERZZ.py"), ("git.exe", "git add ZZMARKERZZ.py"),
                          ("cmd.exe", "cmd.exe /d /s /c \"rg foo ZZMARKERZZ.js\""),
                          ("node.exe", "node C:\\work\\@ZZMARKERZZ\\bid\\run.js"),
                          ("rg.exe", "rg -n TODO E:\\clients\\ZZMARKERZZ-mcp"), ("git.exe", "git add ZZMARKERZZ-mcp.docx"),
                          ("python.exe", "python.exe C:\\x\\bid_for_ZZMARKERZZ_mcp.py"), ("uv.exe", "uv run ZZMARKERZZ_mcp.py"),
                          ("cmd.exe", "cmd.exe /d /s /c \"cd /d E:\\ZZMARKERZZ-mcp-app && npm test\""),
                          ("git.exe", "git add @ZZMARKERZZ\\bid\\notes.md"), ("node.exe", "node ZZMARKERZZ-mcp\\index.js"),
                          ("npx.exe", "npx ./ZZMARKERZZ-mcp/run.js"), ("npx.exe", "npx ZZMARKERZZ.ts"),
                          ("python.exe", "python.exe -m ZZMARKERZZ.app"),
                          ("python.exe", "python.exe ZZMARKERZZ-mcp"), ("code.exe", "code E:\\a\\node_modules\\ZZMARKERZZ")):
            self.assertEqual(set(self.split(APP, CODEX, proc(605, 601, name, 6, cmd=cmd))), {O.CODEX_ITSELF, name}, cmd)

    def test_the_usual_ways_to_start_an_mcp_server_have_a_name(self):
        node = '"C:\\Program Files\\nodejs\\node.exe" '
        for cmd, name in (
                (NPX, "@playwright/mcp"), ("npx.cmd -y mcp-remote@latest https://x/y", "mcp-remote"),
                (node + '"C:\\Program Files\\nodejs\\node_modules\\npm\\bin\\npx-cli.js" -y @a/b@1.2', "@a/b"),
                (node + '"C:\\Program Files\\nodejs\\node_modules\\npm\\bin\\npm-cli.js" exec tool-mcp', "tool-mcp"),
                (MCP, "@modelcontextprotocol/server-memory"), ("node C:\\x\\node_modules\\exa-mcp\\cli.js", "exa-mcp"),
                ("cmd.exe /d /s /c mcp-server-github", "mcp-server-github"), ("pnpm dlx @a/b", "@a/b"), ("bunx a-mcp", "a-mcp"),
                ("uvx mcp-server-git", "mcp-server-git"), ("uv tool run mcp-server-git", "mcp-server-git"),
                ("uv run my-mcp", "my-mcp"), ("python.exe -m mcp_server_time", "mcp_server_time"),
                ("C:\\bin\\github-mcp-server.exe stdio", "github-mcp-server"), ("npm run mcp", ""), ("", "")):
            self.assertEqual(O.package_from_cmdline(cmd), name, cmd)

    def test_a_helper_name_never_holds_a_secret(self):
        kid = proc(605, 601, "node.exe", 6, cmd="node.exe --token ZZMARKERZZ https://x/ZZMARKERZZ KEY=ZZMARKERZZ")
        self.assertEqual(set(self.split(APP, CODEX, kid)), {O.CODEX_ITSELF, "node.exe"})

    def test_what_is_stored(self):
        with database() as con:
            take(con, reading(table(*TREE)))
            busy = [dict(p, cpu=600 * SECOND) if p["pid"] == 612 else p for p in TREE]
            ts = take(con, reading(table(*busy), at_s=300))
            got = one(con, "SELECT copies, procs, ram_mb, commit_mb, uss_mb, cpu_pct, (? - oldest_ms) / 60000, "
                           "(? - newest_ms) / 60000 FROM helper_sample WHERE ts_ms = ? AND name = '@playwright/mcp'",
                      ts, ts, ts)
            self.assertEqual(got, (2, 6, 48, 200, 24, 20, 7 * 60 + 5, 2 * 60 + 5))
            for sql in ("SUM(procs)", "SUM(commit_mb)", "SUM(cpu_pct)"):
                column = sql[4:-1]
                self.assertEqual(one(con, "SELECT %s FROM helper_sample WHERE ts_ms = ?" % sql, ts),
                                 one(con, "SELECT %s FROM owner_sample JOIN owner ON id = owner_id "
                                          "WHERE kind = 'codex' AND ts_ms = ?" % column, ts), sql)

    def test_a_copy_is_as_old_as_its_first_process(self):
        with database() as con:
            ts = take(con, reading(table(APP, CODEX, *copy_of(610, 7), proc(613, 612, "node.exe", 1))))
            self.assertEqual(one(con, "SELECT (? - newest_ms) / 3600000 FROM helper_sample WHERE name = '@playwright/mcp'",
                                 ts), (7,))

    def test_unknown_is_not_zero(self):
        with database() as con:
            no_start = proc(640, 601, "git.exe", cmd="git", start=0)
            with mock.patch.object(O, "linked", side_effect=lambda procs, pid: procs.get(procs[pid]["ppid"])):
                take(con, reading(table(APP, CODEX, no_start)))
            self.assertEqual(one(con, "SELECT cpu_pct, oldest_ms, newest_ms FROM helper_sample WHERE name = 'git.exe'"),
                             (None, None, None))

    def test_only_codex_has_them_and_they_go_with_their_sample(self):
        with database() as con:
            take(con, reading(table(proc(301, 100, "claude.exe", priv=90))), [session(proc(301, 100, "claude.exe"))])
            self.assertEqual(one(con, "SELECT COUNT(*) FROM helper_sample"), (0,))
            ts = take(con, reading(table(*TREE), at_s=300))
            self.assertEqual(one(con, "SELECT COUNT(*) FROM helper_sample"), (3,))
            store.roll_up(con, ts, 1)
            self.assertEqual(one(con, "SELECT COUNT(*) FROM helper_sample"), (3,))
            store.roll_up(con, ts + 3 * store.DAY_MS, 1)
            self.assertEqual(one(con, "SELECT COUNT(*) FROM helper_sample"), (0,))

    def test_a_roll_up_leaves_recent_ones(self):
        with database() as con:
            take(con, reading(table(*TREE)))
            ts = take(con, reading(table(*TREE), at_s=3 * 86400))
            store.roll_up(con, ts, 1)
            self.assertEqual(con.execute("SELECT DISTINCT ts_ms FROM helper_sample").fetchall(), [(ts,)])

    def test_status_lists_the_largest_of_the_last_sample(self):
        with tempfile.TemporaryDirectory() as d:
            with contextlib.closing(store.connect(Path(d) / "monitor.db")) as con:
                take(con, reading(table(*TREE)))
                take(con, reading(table(*TREE), at_s=300))
            _, text = CommandLineOutput().run_cli(d, "status", "--top", "1")
        line = text.split("Inside Codex\n")[1].splitlines()[1:]
        self.assertEqual([x.split()[:4] for x in line], [["2", "6", "200", "MB"]])

    def test_status_lists_them(self):
        with tempfile.TemporaryDirectory() as d:
            with contextlib.closing(store.connect(Path(d) / "monitor.db")) as con:
                take(con, reading(table(*TREE)))
            _, text = CommandLineOutput().run_cli(d, "status")
        line, = [x.split() for x in text.splitlines() if x.endswith("@playwright/mcp")]
        self.assertEqual(line, ["2", "6", "200", "MB", "-", "2", "h", "7", "h", "@playwright/mcp"])


TITLE, FOLDER = "ZZTITLEZZ", "E:\\ZZFOLDERZZ"


def raw(folder):
    return b"".join(p.read_bytes() for p in sorted(Path(folder).glob("monitor.db*")))


class Titles(unittest.TestCase):
    ROOTS = [proc(301, 100, "claude.exe", priv=90), proc(302, 100, "claude.exe", priv=90)]

    def fill(self, con, runs=6):
        """An old session, then a new one, with a title long enough to be moved about."""
        old, new = (dict(session(p, sid, t), cwd=c) for p, sid, t, c in (
            (self.ROOTS[0], "old", TITLE * 9, FOLDER * 9), (self.ROOTS[1], "new", "Kept title", "E:\\kept")))
        for i in range(runs):  # every sample writes the rows again, which leaves stale copies in the file
            old["title"] = TITLE * (9 + i % 3)
            take(con, reading(table(*self.ROOTS), at_s=300 * i), [old, new])
        return take(con, reading(table(self.ROOTS[1]), at_s=40 * 86400), [new])

    def state(self, con):
        return (con.execute("SELECT session_id, title, cwd FROM session ORDER BY 1 DESC").fetchall(),
                con.execute("SELECT key, label FROM owner WHERE kind = 'session' ORDER BY 1 DESC").fetchall())

    def test_only_old_sessions_are_forgotten_and_their_figures_stay(self):
        with database() as con:
            ts = self.fill(con)
            before = store.titles_before(30, ts)
            figures = con.execute("SELECT * FROM owner_sample ORDER BY 1, 2").fetchall()
            self.assertEqual(store.count_titles(con, before), 1)
            self.assertEqual(store.forget_titles(con, before, 30), (1, 0))
            self.assertEqual(self.state(con), ([("old", None, None), ("new", "Kept title", "E:\\kept")],
                                               [("old", store.FORGOTTEN), ("new", "Kept title")]))
            self.assertEqual(con.execute("SELECT * FROM owner_sample ORDER BY 1, 2").fetchall(), figures)
            self.assertEqual(json.loads(one(con, "SELECT detail FROM activity WHERE kind = 'forget-titles'")[0]),
                             {"not_seen_for_days": 30, "sessions": 1, "scripts": 0})

    def test_no_byte_of_the_text_is_left_in_any_file(self):
        with tempfile.TemporaryDirectory() as d:
            with contextlib.closing(store.connect(Path(d) / "monitor.db")) as con:
                ts = self.fill(con)
                self.assertIn(b"ZZTITLEZZ", raw(d))
                store.forget_titles(con, store.titles_before(30, ts))
                self.assertIn(b"ZZTITLEZZ", raw(d), "the premise: an update alone leaves the text behind")
                self.assertTrue(store.scrub(con))
                self.assertNotIn(b"ZZTITLEZZ", raw(d))
                self.assertNotIn(b"ZZFOLDERZZ", raw(d))
                self.assertIn(b"Kept title", raw(d))

    def test_a_reader_delays_the_scrub_and_the_next_daily_clean_up_finishes_it(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "monitor.db"
            with contextlib.closing(store.connect(path)) as con, contextlib.closing(sqlite3.connect(path)) as page:
                ts = self.fill(con)
                con.execute("PRAGMA busy_timeout = 50")
                page.execute("BEGIN")
                page.execute("SELECT * FROM session").fetchall()
                store.forget_titles(con, store.titles_before(30, ts))
                self.assertFalse(store.scrub(con))
                page.execute("ROLLBACK")
                take(con, reading(table(self.ROOTS[1]), at_s=40 * 86400 + 300), [])
                self.assertNotIn(b"ZZTITLEZZ", raw(d))

    def test_a_second_forget_during_a_scrub_is_not_ticked_off(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "monitor.db"
            with contextlib.closing(store.connect(path)) as a, contextlib.closing(store.connect(path)) as b:
                ts = self.fill(a)
                store.forget_titles(a, store.titles_before(30, ts))
                real = store.transaction

                def second_forget_first(con):
                    if con is a:
                        with mock.patch.object(store, "transaction", real):
                            store.forget_titles(b, store.titles_before(0, 0))
                    return real(con)
                with mock.patch.object(store, "transaction", second_forget_first):
                    self.assertTrue(store.scrub(a))
                self.assertIn(b"Kept title", raw(d), "the premise: the second text is still there")
                self.assertTrue(store.scrub(b))
                self.assertNotIn(b"Kept title", raw(d))

    def test_a_slow_scrub_does_not_undo_or_borrow_a_later_one(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "monitor.db"
            with contextlib.closing(store.connect(path)) as a, contextlib.closing(store.connect(path)) as b:
                ts = self.fill(a)
                store.forget_titles(a, store.titles_before(30, ts))
                real = store.transaction

                def b_scrubs_and_forgets_first(con):
                    if con is a:
                        with mock.patch.object(store, "transaction", real):
                            store.scrub(b)
                            store.forget_titles(b, store.titles_before(0, 0))
                    return real(con)
                with mock.patch.object(store, "transaction", b_scrubs_and_forgets_first):
                    store.scrub(a)
                self.assertTrue(store.scrub(b))
                self.assertNotIn(b"Kept title", raw(d))
                self.assertEqual(store.note(b, "scrub_done"), store.note(b, "scrub_asked"))

    def test_a_scrub_that_cannot_get_the_file_says_so(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "monitor.db"
            with contextlib.closing(store.connect(path)) as con, \
                    contextlib.closing(sqlite3.connect(path, isolation_level=None)) as other:
                self.fill(con)
                store.forget_titles(con, store.titles_before(0, 0))
                con.execute("PRAGMA busy_timeout = 50")
                other.execute("BEGIN IMMEDIATE")
                self.assertFalse(store.scrub(con))
                other.execute("ROLLBACK")
                self.assertTrue(store.scrub(con))

    def test_a_failed_scrub_is_reported_by_the_command_and_the_daily_clean_up(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(store, "scrub", return_value=False):
            with contextlib.closing(store.connect(Path(d) / "monitor.db")) as con:
                self.fill(con)
                con.execute("DELETE FROM event")
                take(con, reading(table(self.ROOTS[1]), at_s=40 * 86400 + 300))
                self.assertEqual(one(con, "SELECT COUNT(*) FROM event WHERE kind = 'titles-not-scrubbed'"), (1,))
            self.assertEqual(CommandLineOutput().run_cli(d, "forget-titles", "0", "--yes")[0], 1)

    def test_a_folder_without_a_title_goes_and_other_owners_keep_their_names(self):
        with database() as con:
            bare = proc(303, 100, "claude.exe", cmd="claude-code\\2\\claude.exe stream-json", priv=90)
            take(con, reading(table(*self.ROOTS, bare, proc(400, 100, "a.exe", priv=90))), [session(self.ROOTS[0], title=None)])
            labels = "SELECT kind, label FROM owner WHERE key != 's1' ORDER BY 1, 2"
            before = con.execute(labels).fetchall()
            self.assertIn(("session", "Session with no file"), before)
            self.assertIn(("program", "a.exe"), before)
            self.assertEqual(store.forget_titles(con, store.titles_before(0, 0)), (1, 0))
            self.assertEqual(one(con, "SELECT cwd FROM session"), (None,))
            self.assertEqual(con.execute(labels).fetchall(), before)

    def test_the_daily_clean_up_leaves_recent_titles(self):
        with database() as con:
            self.fill(con)
            store.change_setting(con, "title_days", 30)
            for s in (300, 86400 + 600):  # neither session runs any more, so nothing can restore a title
                take(con, reading(table(), at_s=40 * 86400 + s))
            self.assertEqual(self.state(con)[0], [("old", None, None), ("new", "Kept title", "E:\\kept")])
            store.change_setting(con, "title_days", 0)  # and it can be turned off again

    def test_the_command_counts_in_days(self):
        with tempfile.TemporaryDirectory() as d:
            with contextlib.closing(store.connect(Path(d) / "monitor.db")) as con:
                self.fill(con)
                con.execute("UPDATE session SET last_seen_ms = ? WHERE session_id = 'old'", (69 * store.DAY_MS,))
                con.execute("UPDATE session SET last_seen_ms = ? WHERE session_id = 'new'", (71 * store.DAY_MS,))
            with mock.patch.object(store, "now_ms", return_value=100 * store.DAY_MS):
                CommandLineOutput().run_cli(d, "forget-titles", "30", "--yes")
            with contextlib.closing(sqlite3.connect(Path(d) / "monitor.db")) as con:
                self.assertEqual(con.execute("SELECT session_id FROM session WHERE title IS NULL").fetchall(), [("old",)])

    def test_a_running_session_gets_its_title_back(self):
        with database() as con:
            self.fill(con)
            self.assertEqual(store.forget_titles(con, store.titles_before(0, 0)), (2, 0))
            take(con, reading(table(self.ROOTS[1]), at_s=40 * 86400 + 300), [session(self.ROOTS[1], "new", "Back")])
            self.assertEqual(self.state(con)[1], [("old", store.FORGOTTEN), ("new", "Back")])

    def test_the_setting_is_off_by_default_and_works_once_set(self):
        with database() as con:
            self.fill(con)
            later = lambda s: take(con, reading(table(self.ROOTS[1]), at_s=40 * 86400 + s), [])
            later(300)
            self.assertEqual(self.state(con)[0][0][1][:9], TITLE)
            store.change_setting(con, "title_days", 30)
            later(86400 - 300)
            later(86400 + 600)
            self.assertEqual(self.state(con)[0][0], ("old", None, None))
            self.assertIsNone(one(con, "SELECT 1 FROM activity WHERE kind = 'forget-titles'"))
            self.assertEqual(store.note(con, "scrub_done"), 1)

    def test_the_command_only_counts_until_told_yes(self):
        with tempfile.TemporaryDirectory() as d:
            with contextlib.closing(store.connect(Path(d) / "monitor.db")) as con:
                self.fill(con)
            cli = CommandLineOutput()
            code, text = cli.run_cli(d, "forget-titles", "0")
            self.assertEqual((code, text[:10], b"ZZTITLEZZ" in raw(d)), (0, "2 sessions", True))
            code, text = cli.run_cli(d, "forget-titles", "0", "--yes")
            self.assertEqual((code, b"ZZTITLEZZ" in raw(d)), (0, False))
            self.assertIn("of 2 sessions", text)
            with contextlib.closing(sqlite3.connect(Path(d) / "monitor.db")) as con:
                self.assertEqual(one(con, "SELECT COUNT(*) FROM activity WHERE kind = 'forget-titles'"), (1,))
            for bad in ("-1", "3651", "soon"):
                with self.assertRaises(SystemExit), contextlib.redirect_stdout(io.StringIO()):
                    cli.run_cli(d, "forget-titles", bad)


class Upgrade(unittest.TestCase):

    def old(self, path):
        with contextlib.closing(sqlite3.connect(path)) as con:
            con.executescript(SCHEMA_V1.read_text(encoding="utf-8") + "PRAGMA user_version = 1; PRAGMA journal_mode = WAL;")
            con.execute("INSERT INTO sample VALUES (1,1,1,1,1,1,1,1,1,1,1,1,1,1,1)")
            con.execute("INSERT INTO setting VALUES ('interval_min', '10')")
            con.commit()

    def shape(self, con):
        return {name: (kind, con.execute("SELECT * FROM pragma_table_info(?)", (name,)).fetchall())
                for name, kind in con.execute("SELECT name, type FROM sqlite_master")}

    def test_an_upgraded_database_equals_a_new_one_and_keeps_its_history(self):
        with tempfile.TemporaryDirectory() as d, database() as new:
            path = Path(d) / "monitor.db"
            self.old(path)
            with contextlib.closing(store.connect(path)) as con:
                self.assertEqual(self.shape(con), self.shape(new))
                self.assertEqual(one(con, "PRAGMA user_version"), (store.SCHEMA_VERSION,))
                self.assertEqual(one(con, "SELECT COUNT(*) FROM sample"), (1,))
                self.assertEqual(store.settings(con)["interval_min"], 10)
                self.assertIsNotNone(take(con, reading(table(*TREE))))

    def test_an_upgrade_from_versions_2_and_3_keeps_every_row(self):
        for version, schema in ((2, SCHEMA_V2), (3, SCHEMA_V3)):
            with self.subTest(version):
                self.upgrade(version, schema)

    def upgrade(self, version, schema):
        with tempfile.TemporaryDirectory() as d, database() as new:
            path = Path(d) / "monitor.db"
            with contextlib.closing(sqlite3.connect(path)) as con:
                con.executescript(schema.read_text(encoding="utf-8") + "PRAGMA user_version = %d;" % version)
                tables = [name for name, in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
                for name in tables:
                    columns = con.execute("SELECT COUNT(*) FROM pragma_table_info(?)", (name,)).fetchone()[0]
                    con.execute("INSERT INTO %s VALUES (%s)" % (name, ",".join("1" * columns)))
                con.commit()
                before = {name: con.execute("SELECT * FROM " + name).fetchall() for name in tables}
            with contextlib.closing(store.connect(path)) as con:
                self.assertEqual({name: con.execute("SELECT * FROM " + name).fetchall() for name in tables}, before)
                self.assertEqual(con.execute("SELECT (SELECT COUNT(*) FROM origin_sample), (SELECT COUNT(*) FROM origin_hour)").fetchone(), (0, 0),
                                 "nothing is made up about the time before")
                self.assertEqual(self.shape(con), self.shape(new))

    def test_an_upgrade_done_by_another_run_meanwhile_is_not_done_twice(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "monitor.db"
            self.old(path)
            real = store.transaction

            def other_run_first(con):
                with mock.patch.object(store, "transaction", real):
                    store.connect(path).close()
                return real(con)
            with mock.patch.object(store, "transaction", other_run_first):
                store.connect(path).close()

    def test_a_failed_upgrade_changes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "monitor.db"
            self.old(path)
            with mock.patch.dict(store.MIGRATIONS, {1: store.HELPER_SAMPLE + "CREATE TABLE broken ("}):
                with self.assertRaises(sqlite3.OperationalError):
                    store.connect(path)
            with contextlib.closing(sqlite3.connect(path)) as con:
                self.assertEqual(one(con, "PRAGMA user_version"), (1,))
                self.assertIsNone(one(con, "SELECT 1 FROM sqlite_master WHERE name = 'helper_sample'"))

    def test_there_is_a_step_from_every_older_version(self):
        self.assertEqual(sorted(store.MIGRATIONS), list(range(1, store.SCHEMA_VERSION)))


class CopyBeforeAnUpgrade(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "monitor.db"

    def old(self, version=3, mb=0):
        """A history of an older form, with a word to find it by and some bulk."""
        schema = Path(__file__).with_name("schema_v%d.sql" % version).read_text(encoding="utf-8")
        with contextlib.closing(sqlite3.connect(self.path)) as con:
            con.executescript(schema + "PRAGMA user_version = %d; PRAGMA journal_mode = WAL;" % version)
            con.execute("INSERT INTO note VALUES ('word', '\"first\"')")
            con.execute("WITH RECURSIVE n (i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < ?) "
                        "INSERT INTO event (ts_ms, kind, detail) SELECT i, 'x', randomblob(1000) FROM n", (1 + 1000 * mb,))
            con.commit()

    def names(self):
        return sorted(p.name for p in self.folder.iterdir())

    def look(self, name):
        """(form, the word, whether the file is sound) of a database, without changing it."""
        with contextlib.closing(sqlite3.connect(self.folder / name)) as con:
            return (one(con, "PRAGMA user_version")[0], store.note(con, "word"), one(con, "PRAGMA integrity_check")[0])

    def refused(self):
        with self.assertRaises(store.SchemaError) as caught:
            store.connect(self.path)
        self.assertIn("could not be made, so the history was not changed", str(caught.exception))
        self.assertEqual(self.look("monitor.db"), (3, "first", "ok"))
        return str(caught.exception)

    def test_an_upgrade_leaves_a_copy_of_the_old_form(self):
        for version in (1, 2, 3):
            with self.subTest(version):
                self.path.unlink(missing_ok=True)
                self.old(version)
                store.connect(self.path).close()
                self.assertEqual(self.look("monitor.db"), (store.SCHEMA_VERSION, "first", "ok"))
                self.assertEqual(self.look("monitor-before-form-%d.db" % version), (version, "first", "ok"))
        self.assertEqual(self.names(), ["monitor-before-form-%d.db" % v for v in (1, 2, 3)] + ["monitor.db"])

    def test_a_new_or_a_current_history_is_not_copied(self):
        for _ in range(2):
            store.connect(self.path).close()
            self.assertEqual(self.names(), ["monitor.db"])

    def test_the_copy_holds_what_another_program_has_just_written(self):
        """What is still in the write-ahead log counts too, so copying the file alone would not do."""
        self.old()
        with contextlib.closing(sqlite3.connect(self.path)) as other:
            other.execute("UPDATE note SET value = '\"second\"'")
            other.commit()
            self.assertGreater((self.folder / "monitor.db-wal").stat().st_size, 0)
            store.connect(self.path).close()
        self.assertEqual(self.look("monitor-before-form-3.db"), (3, "second", "ok"))

    def test_an_earlier_copy_stays_and_the_new_one_is_current(self):
        for word in ("first", "second", "third"):
            self.path.unlink(missing_ok=True)
            self.old()
            with contextlib.closing(sqlite3.connect(self.path)) as con:
                store.set_note(con, "word", word)
                con.commit()
            store.connect(self.path).close()
        self.assertEqual(self.names(), ["monitor-before-form-3-newer.db", "monitor-before-form-3.db", "monitor.db"])
        self.assertEqual(self.look("monitor-before-form-3.db"), (3, "first", "ok"))
        self.assertEqual(self.look("monitor-before-form-3-newer.db"), (3, "third", "ok"))

    def test_without_a_copy_nothing_is_changed(self):
        self.old()
        (self.folder / "monitor-before-form-3.db.part").mkdir()
        self.refused()

    def test_a_full_disk_changes_nothing_and_leaves_no_piece(self):
        self.old(mb=1)
        real = sqlite3.connect

        def small_disk(path, **more):
            con = real(path, **more)
            if str(path).endswith(".part"):
                con.execute("CREATE TABLE piece (x)")
                con.execute("PRAGMA max_page_count = 20")  # SQLite then reports what it reports on a full disk
            return con
        with mock.patch.object(store.sqlite3, "connect", small_disk):
            self.assertIn("full", self.refused())
        self.assertEqual(self.names(), ["monitor.db"])
        store.connect(self.path).close()  # and with room again it works
        self.assertEqual(self.look("monitor-before-form-3.db"), (3, "first", "ok"))

    def test_a_copy_that_was_cut_short_is_made_again(self):
        self.old()
        for end in ("", "-journal", "-wal", "-shm"):
            (self.folder / ("monitor-before-form-3.db.part" + end)).write_bytes(b"half a copy" * 1000)
        store.connect(self.path).close()
        self.assertEqual(self.names(), ["monitor-before-form-3.db", "monitor.db"])
        self.assertEqual(self.look("monitor-before-form-3.db"), (3, "first", "ok"))

    def test_what_sqlite_left_beside_a_piece_goes_with_it(self):
        """A journal that is still valid would be played back into the new copy."""
        part = self.folder / "monitor-before-form-3.db.part"
        for end in ("", "-journal", "-wal", "-shm"):
            part.with_name(part.name + end).write_bytes(b"x")
        store._drop(part)
        self.assertEqual(self.names(), [])

    def test_a_copy_that_stays_busy_ends(self):
        patience = store._Patience(-1)
        patience(sqlite3.SQLITE_DONE, 0, 1)  # one that took long and worked is not thrown away
        with self.assertRaises(sqlite3.OperationalError):
            patience(sqlite3.SQLITE_BUSY, 1, 1)

    def test_several_programs_at_the_same_moment_make_one_copy(self):
        self.old(mb=5)
        code = "import pathlib, sys; from agent_resource_monitor import store; store.connect(pathlib.Path(sys.argv[1])).close()"
        runs = [subprocess.Popen([sys.executable, "-c", code, str(self.path)], stderr=subprocess.PIPE,
                                 cwd=Path(__file__).parents[1]) for _ in range(4)]
        self.assertEqual([(run.communicate(timeout=60)[1], run.returncode) for run in runs], [(b"", 0)] * 4)
        self.assertEqual(self.names(), ["monitor-before-form-3.db", "monitor.db"])
        self.assertEqual(self.look("monitor-before-form-3.db"), (3, "first", "ok"))
        self.assertEqual(self.look("monitor.db"), (store.SCHEMA_VERSION, "first", "ok"))

    def test_a_history_of_50_mb_is_copied_in_time(self):
        self.old(mb=50)
        began = time.monotonic()
        store.connect(self.path).close()
        took = time.monotonic() - began
        self.assertGreater((self.folder / "monitor-before-form-3.db").stat().st_size, 50_000_000)
        self.assertLess(took, 10)

    def test_the_daily_clean_up_deletes_copies_after_30_days_and_nothing_else(self):
        now = store.now_ms()
        goes = ["monitor-before-form-3.db", "monitor-before-form-3-newer.db", "monitor-before-form-12.db.part",
                "monitor-before-form-12.db.part-journal"]
        stays = ["monitor-before-v0.7.0.db", "monitor-before-form-3.db.bak", "my monitor-before-form-3.db",
                 "monitor-before-form-x.db", "monitor.db.bak", "collector.log"]
        with contextlib.closing(store.connect(self.path)) as con:
            for days, left in ((29, goes + stays), (31, stays)):
                for name in goes + stays:
                    (self.folder / name).write_bytes(b"x")
                    os.utime(self.folder / name, (now / 1000 - days * 86400,) * 2)
                store.drop_old_copies(con, now)
                self.assertEqual([n for n in self.names() if not n.startswith("monitor.db") or n.endswith(".bak")], sorted(left))

    def test_the_clean_up_is_part_of_a_run(self):
        copy = self.folder / "monitor-before-form-3.db"
        with contextlib.closing(store.connect(self.path)) as con:
            copy.write_bytes(b"x")
            os.utime(copy, (1, 1))
            take(con, reading(table(*TREE)))
            self.assertTrue(copy.exists(), "the first run of all does not clean up")
            take(con, reading(table(*TREE), at_s=600))
        self.assertFalse(copy.exists())


if __name__ == "__main__":
    unittest.main()
