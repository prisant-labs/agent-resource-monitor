"""What may be stopped, and that a stop ends exactly that. Real processes here are started by the test."""

import contextlib
import json
import subprocess
import sys
import time
import unittest
from unittest import mock

from agent_resource_monitor import machine, owners, stop, store

from .helpers import EXPLORER, HEADLESS, MCP, NOW, database, proc, session, table
from .test_records import one

ME = proc(900, 100, "python.exe", 1)
ROOT = proc(301, 100, "claude.exe", priv=300)
KID = proc(302, 301, "cmd.exe", 4, cmd="cmd.exe /c npx -y @playwright/mcp", priv=5)
GRANDKID = proc(303, 302, "node.exe", 3, cmd=MCP, priv=95)
TREE = (ROOT, KID, GRANDKID)
ORPHAN = proc(500, 999, "node.exe", 5, cmd=MCP, priv=40)


class Fake:
    """Processes that remember what was done to them, in order."""

    def __init__(self, gone=(), denied=(), stuck=(), exits=(), refuses=()):
        self.gone, self.denied, self.stuck, self.ended, self.open = set(gone), set(denied), set(stuck), [], set()
        self.exits, self.refuses = set(exits), set(refuses)  # after it was opened

    def hold(self, row):
        pid, fake = row["pid"], self
        if pid in self.denied:
            raise machine.StopError("Windows does not let this tool end %s." % row["name"])
        if pid in self.gone:
            return None
        self.open.add(pid)

        class Held:
            def exited(self, wait_s=0):
                return pid in fake.exits or (pid in fake.ended and pid not in fake.stuck)

            def end(self):
                if pid in fake.refuses:
                    raise machine.StopError("Windows refused (error 5)")
                fake.ended.append(pid)

            def close(self):
                fake.open.discard(pid)
        return Held()


def owned_by(rows, files=(), me=900):
    procs = table(ME, *rows)
    return procs, owners.assign(procs, list(files), NOW, monitor_pid=me)[0]


def find(owned, kind):
    got, = [o for o in owned if o["kind"] == kind]
    return got


class Case(unittest.TestCase):

    def attempt(self, con, rows=TREE, files=None, then_rows=None, then_files=None, fake=None, status=None, target=None, **kw):
        """Draw the page with `then_*`, then try to stop with what is there now."""
        files = [session(ROOT)] if files is None else files
        procs, owned = owned_by(then_rows or rows, files if then_files is None else then_files)
        owner = find(owned, target or "session")
        fake = fake or Fake()
        result = stop.run(con, (owner["kind"], owner["key"]), stop.identity(owner, procs), lambda: owned_by(rows, files),
                          lambda sid: status or ("idle", 1), me=900, hold=fake.hold, uss_of=lambda r: (r["priv"] / 2, False), **kw)
        self.assertEqual(fake.open, set(), "every handle is closed")
        return result, fake

    def refused(self, result, fake, text):
        self.assertEqual((result["outcome"], fake.ended), ("refused", []), text)
        self.assertIn(text, " ".join(result["problems"]))


class WhatIsStopped(Case):

    def test_an_idle_session_ends_children_first_and_is_logged(self):
        with database() as con:
            result, fake = self.attempt(con)
            self.assertEqual((result["outcome"], fake.ended), ("stopped", [303, 302, 301]))
            self.assertEqual((result["ended"], result["commit_mb"], result["free_mb"]), (3, 400, 200))
            row = one(con, "SELECT kind, target_kind, target_key, title, pids, would_free_mb, outcome, checks, detail FROM activity")
            self.assertEqual(row, ("stop", "session", "s1", None, "[301, 302, 303]", 200, "stopped", "[]", None))

    def test_a_leftover_ends(self):
        with database() as con:
            result, fake = self.attempt(con, [ORPHAN], [], target="leftover")
            self.assertEqual((result["outcome"], fake.ended), ("stopped", [500]))

    def test_one_that_exits_on_its_own_is_not_a_failure(self):
        with database() as con:
            result, fake = self.attempt(con, fake=Fake(gone=[302]))
            self.assertEqual((result["outcome"], fake.ended, result["ended"], result["free_mb"]), ("stopped", [303, 301], 2, 197.5))

    def test_one_that_does_not_go_away_is_reported(self):
        with database() as con, mock.patch.object(stop, "WAIT_S", 0):
            result, _ = self.attempt(con, fake=Fake(stuck=[302]))
            self.assertEqual((result["outcome"], result["problems"]), ("partly stopped", ["cmd.exe has not exited yet"]))
            self.assertEqual(one(con, "SELECT outcome, detail FROM activity"), ("partly stopped", "cmd.exe has not exited yet"))

    def test_one_that_windows_refuses_to_end_does_not_save_the_others(self):
        with database() as con:
            result, fake = self.attempt(con, fake=Fake(refuses=[302]))
            self.assertEqual((result["outcome"], result["problems"], fake.ended, result["commit_mb"], {p for p, _ in result["pids"]}),
                             ("partly stopped", ["cmd.exe: Windows refused (error 5)"], [303, 301], 395, {301, 302, 303}))

    def test_one_that_exits_after_it_was_opened(self):
        with database() as con:
            result, fake = self.attempt(con, fake=Fake(exits=[302]))
            self.assertEqual((result["outcome"], fake.ended, result["ended"]), ("stopped", [303, 301], 2))

    def test_a_stop_that_cannot_be_completed_in_the_log_is_still_reported_as_it_was(self):
        with database() as con:
            con.execute("CREATE TRIGGER full BEFORE UPDATE ON activity BEGIN SELECT RAISE(FAIL, 'disk full'); END")
            result, fake = self.attempt(con)
            self.assertEqual((result["outcome"], len(fake.ended), result["problems"]),
                             ("stopped", 3, ["The activity log could not be completed."]))

    def test_nothing_ends_when_the_log_cannot_be_written(self):
        with database() as con:
            con.execute("CREATE TRIGGER full BEFORE INSERT ON activity BEGIN SELECT RAISE(FAIL, 'disk full'); END")
            fake = Fake()
            with self.assertRaises(Exception):
                self.attempt(con, fake=fake)
            self.assertEqual((fake.ended, fake.open), ([], set()))


class WhatIsRefused(Case):

    def test_a_session_that_is_not_idle(self):
        for status, text in (("busy", "working"), ("waiting", "waiting for an answer"), (None, "not known"), ("new", "not one")):
            with database() as con:
                result, fake = self.attempt(con, files=[session(ROOT, status=status)])
                self.refused(result, fake, text)
                self.assertEqual(json.loads(one(con, "SELECT checks FROM activity WHERE outcome = 'refused'")[0]), result["problems"])

    def test_a_session_with_no_file(self):
        bare = proc(301, 100, "claude.exe", cmd="x\\claude-code\\1\\claude.exe --output-format stream-json")
        with database() as con:
            self.refused(*self.attempt(con, [bare], []), "no session file")

    def test_a_change_since_the_page_was_drawn(self):
        new = proc(304, 301, "node.exe", 0.01)
        moved = dict(session(ROOT), status_at_ms=2)
        restarted = dict(ROOT, start=ROOT["start"] + 10**8)
        for kw, text in (({"rows": (*TREE, new), "then_rows": TREE}, "started something"),
                         ({"rows": (ROOT, KID, dict(GRANDKID, pid=304)), "then_rows": TREE}, "started something"),
                         ({"rows": (ROOT, KID, dict(GRANDKID, start=GRANDKID["start"] + 10**8)), "then_rows": TREE}, "started something"),
                         ({"files": [moved], "then_files": [session(ROOT)]}, "status changed after"),
                         ({"rows": [restarted], "files": [session(restarted)], "then_rows": [ROOT],
                           "then_files": [session(ROOT)]}, "restarted"),
                         ({"rows": [EXPLORER], "files": [], "then_rows": TREE, "then_files": [session(ROOT)]}, "not running any more")):
            with database() as con:
                self.refused(*self.attempt(con, **kw), text)

    def test_a_session_that_wakes_up_at_the_last_moment(self):
        for status in (("busy", 5), ("busy", 1), ("idle", 5), (None, None)):
            with database() as con:
                self.refused(*self.attempt(con, status=status), "changed just now")
                self.assertEqual(con.execute("SELECT outcome, checks FROM activity").fetchall(), [("refused", '["Its status changed just now."]')])

    def test_the_last_look_at_the_status_comes_after_the_log_was_written(self):
        with database() as con:
            seen = []

            def status(root):
                seen.append((root, one(con, "SELECT outcome FROM activity")))
                return "idle", 1
            fake, (procs, owned) = Fake(), owned_by(TREE, [session(ROOT)])
            stop.run(con, ("session", "s1"), stop.identity(find(owned, "session"), procs), lambda: (procs, owned), status,
                     me=900, hold=fake.hold, uss_of=lambda r: (1.0, False))
            self.assertEqual(seen, [((301, ROOT["start"]), ("started",))])

    def test_a_word_added_while_the_stop_was_under_way_still_protects(self):
        with database() as con:
            fake, (procs, owned) = Fake(), owned_by(TREE, [session(ROOT)])

            def uss_of(_row):  # the last thing before the log is written
                store.add_never_stop(con, "parser")
                return 1.0, False
            result = stop.run(con, ("session", "s1"), stop.identity(find(owned, "session"), procs), lambda: (procs, owned),
                              lambda root: self.fail("the list is looked at first"), me=900, hold=fake.hold, uss_of=uss_of)
            self.refused(result, fake, "never-stop list")
            self.assertEqual(fake.open, set(), "every handle is closed")
            self.assertEqual(one(con, "SELECT outcome, checks FROM activity WHERE kind = 'stop'"), ("refused", '["It is on your never-stop list."]'))

    def test_a_tree_that_has_gone_by_itself(self):
        with database() as con:
            self.refused(*self.attempt(con, fake=Fake(gone=[301, 302, 303])), "not running any more")

    def test_a_pc_that_cannot_be_read(self):
        with database() as con, self.assertNoLogs():
            def look():
                raise machine.ReadError("ZZMARKERZZ")
            result = stop.run(con, ("session", "s1"), {}, look, None, me=900)
            self.assertEqual((result["outcome"], one(con, "SELECT outcome FROM activity")), ("refused", ("refused",)))
            self.assertNotIn("ZZMARKERZZ", str(con.execute("SELECT * FROM activity").fetchall()))

    def test_a_leftover_that_got_a_parent_again(self):
        with database() as con:
            parent = proc(999, 100, "node.exe", 6)
            self.refused(*self.attempt(con, [ORPHAN, parent], [], then_rows=[ORPHAN], target="leftover"), "in use again")

    def test_one_process_that_cannot_be_opened_saves_them_all(self):
        with database() as con:
            result, fake = self.attempt(con, fake=Fake(denied=[301]))
            self.refused(result, fake, "Windows does not let this tool end claude.exe")

    def test_the_never_stop_list(self):
        for word in ("parser", "DEMO"):  # the title is "Fix the parser" and the folder E:\demo
            with database() as con:
                store.change_setting(con, "never_stop", [word])
                result, fake = self.attempt(con)
                self.refused(result, fake, "never-stop list")
                self.assertNotIn(word, str(result))
        with database() as con:
            store.change_setting(con, "never_stop", ["node"])
            self.refused(*self.attempt(con, [ORPHAN], [], target="leftover"), "never-stop list")

    def test_what_the_never_stop_list_is_compared_with(self):
        def why(rows, files, words, kind):
            procs, owned = owned_by(rows, files)
            return stop.problems(find(owned, kind), owned, procs, words, 900)
        listed = ["It is on your never-stop list."]
        git, app = proc(501, 500, "git.exe", 1), proc(304, 301, "ollama.exe", 1)
        self.assertEqual(why([ORPHAN, git], [], ["GIT"], "leftover"), listed)
        self.assertEqual(why([ORPHAN], [], [find(owned_by([ORPHAN])[1], "leftover")["label"]], "leftover"), listed)
        self.assertEqual(why([*TREE, app], [session(ROOT)], ["ollama"], "session"), listed)
        self.assertEqual(why(TREE, [session(ROOT, title="My PARSER")], ["parser"], "session"), listed)
        self.assertEqual(why(TREE, [session(ROOT)], ["claude"], "session"), [], "every session runs claude.exe")
        self.assertEqual(why(TREE, [dict(session(ROOT), title=None, cwd=None)], ["zz"], "session"), [])

    def test_a_claude_that_has_no_session_file(self):
        for cmd, allowed in (("claude.exe -p hello", False), ("C:\\e\\anthropic.claude-code-2.1\\claude.exe --output-format json", False),
                             ('claude.exe -p "add a --dev-server flag"', False), ("claude.exe --dev-serverless", False),
                             ("C:\\x\\claude.exe --ant-search-server", True), ('"C:\\a b\\claude.exe" --ant-search-server --x', True)):
            for parent, files, kind in ((302, [session(ROOT)], "session"), (500, [], "leftover")):
                procs, owned = owned_by((*TREE, ORPHAN, proc(304, parent, "claude.exe", 1, cmd=cmd)), files)
                why = stop.problems(find(owned, kind), owned, procs, [], 900)
                self.assertEqual(why, [] if allowed else ["Another Claude session may be running inside it."], (cmd, kind))

    def test_a_claude_that_node_runs(self):
        cmd = "node.exe C:\\n\\node_modules\\@anthropic-ai\\claude-code\\cli.js -p x"
        for rows, files, kind in (((*TREE, proc(304, 303, "node.exe", 1, cmd=cmd)), [session(ROOT)], "session"),
                                  ((ORPHAN, proc(501, 500, "node.exe", 1, cmd=cmd)), [], "leftover"),
                                  ((proc(500, 999, "node.exe", cmd=cmd),), [], "leftover")):
            procs, owned = owned_by(rows, files)
            self.assertEqual(stop.problems(find(owned, kind), owned, procs, [], 900), ["Another Claude session may be running inside it."])
        procs, owned = owned_by((dict(ROOT, name="node.exe", cmd=cmd),), [session(ROOT)])
        self.assertEqual(stop.problems(find(owned, "session"), owned, procs, [], 900), [], "the session itself")

    def test_what_the_monitor_runs_inside(self):
        with database() as con:
            inside = dict(ME, ppid=302)
            procs, owned = table(*TREE, inside), None
            owned = owners.assign(procs, [session(ROOT)], NOW, monitor_pid=900)[0]
            why = stop.problems(find(owned, "session"), owned, procs, [], 900)
            self.assertEqual(why, ["This monitor runs inside it."])

    def test_a_session_with_another_one_inside(self):
        inner = proc(310, 303, "claude.exe", 1)
        procs, owned = owned_by((*TREE, inner), [session(ROOT), session(inner, "s2")])
        why = {o["key"]: stop.problems(o, owned, procs, [], 900) for o in owned if o["kind"] == "session"}
        self.assertEqual(why, {"s1": ["Another session runs inside it."], "s2": []})

    def test_a_session_live_twice_is_not_one_tree(self):
        twin = proc(305, 100, "claude.exe", 1)
        procs, owned = owned_by((*TREE, twin), [session(ROOT), session(twin)])
        self.assertIn("Its processes do not form one clear tree.", stop.problems(find(owned, "session"), owned, procs, [], 900))

    def test_your_browser_or_the_claude_app_inside_a_session(self):
        app = "C:\\Program Files\\WindowsApps\\Claude_1\\claude.exe"
        for row, allowed in ((proc(304, 302, "msedge.exe", 1, cmd="msedge.exe https://x"), False), (proc(304, 302, "firefox.exe", 1), False),
                             (proc(304, 302, "chrome.exe", 1, cmd="chrome.exe https://x/a#--headless"), False),
                             (proc(304, 302, "chrome.exe", 1, cmd="chrome.exe https://x/?q=--type=a"), False),
                             (proc(304, 302, "chrome.exe", 1, cmd='chrome.exe "--headless"'), True),
                             (proc(304, 302, "claude.exe", 1, exe=app, cmd=app), False),
                             (proc(304, 302, "claude.exe", 1, exe="C:\\u\\AnthropicClaude\\claude.exe"), False),
                             (proc(304, 302, "firefox.exe", 1, cmd="firefox.exe -no-remote -headless -juggler-pipe"), True),
                             (proc(304, 302, "firefox.exe", 1, cmd="firefox.exe -contentproc 3"), True),
                             (proc(304, 302, "firefox.exe", 1, cmd="firefox.exe C:\\x-headless.html"), False),
                             (proc(304, 302, "chrome-headless-shell.exe", 1), True),
                             (proc(304, 302, "chrome.exe", 1, cmd="chrome.exe --enable-automation --user-data-dir=C:\\Temp\\p"), True),
                             (proc(304, 302, "msedge.exe", 1, cmd=HEADLESS), True),
                             (proc(304, 302, "chrome.exe", 1, cmd="chrome.exe --type=gpu"), True)):
            procs, owned = owned_by((*TREE, row), [session(ROOT)])
            self.assertIn(304, find(owned, "session")["pids"])
            self.assertEqual(stop.problems(find(owned, "session"), owned, procs, [], 900), [] if allowed else
                             ["A browser window or the Claude app was opened from it, and would close too."], row["cmd"])

    def test_anything_that_is_not_a_session_or_a_leftover(self):
        procs, owned = owned_by([proc(400, 100, "codex.exe"), proc(401, 100, "msedge.exe"), proc(402, 100, "a.exe")])
        for o in owned:
            self.assertEqual(len(stop.problems(o, owned, procs, [], 900)), 1, o["kind"])

    def test_the_guard_for_tests(self):
        with database() as con:
            self.refused(*self.attempt(con, only={999}), "test processes")
            self.assertEqual(self.attempt(con, only={301})[0]["outcome"], "stopped")


class Cautions(unittest.TestCase):

    def of(self, kind, rows, files=(), cpu=0):
        procs, owned = owned_by(rows, files)
        return stop.cautions(find(owned, kind), procs, cpu)

    def test_only_what_is_not_a_known_helper(self):
        own = proc(304, 301, "claude.exe", cmd="C:\\x\\claude-code\\2\\claude.exe --ant-search-server")
        self.assertEqual(self.of("session", (*TREE, own), [session(ROOT)]), [])
        work = [proc(305, 301, "bash.exe", cmd="bash -c x"), proc(306, 305, "python.exe", cmd="python train.py"), proc(307, 305, "conhost.exe")]
        got, = self.of("session", (*TREE, *work), [session(ROOT)])
        self.assertIn("running bash.exe, python.exe.", got)

    def test_work_that_only_looks_like_a_helper_is_named(self):
        def named(*rows):
            got = self.of("session", (*TREE, *rows), [session(ROOT)])
            return got[0].split("running ")[1].split(". That")[0] if got else ""
        self.assertEqual(named(proc(305, 301, "python.exe", 1, cmd="python train.py")), "python.exe")
        self.assertEqual(named(proc(305, 301, "python.exe", 1, cmd="python w.py --data-server")), "python.exe")
        self.assertEqual(named(proc(305, 301, "cmd.exe", 1, cmd="cmd.exe /c npx vite"), proc(306, 305, "node.exe", 0.9)), "vite")
        # Below a helper server only what helpers are not made of is named, and nothing is cut off.
        self.assertEqual(named(proc(305, 303, "chrome.exe", 1, cmd=HEADLESS), proc(306, 303, "python3.12.exe", 1)), "")
        self.assertEqual(named(proc(305, 301, "my-mcp.exe", 1, cmd="C:\\t\\my-mcp.exe")), "")
        self.assertEqual(named(proc(305, 303, "cargo.exe", 1), proc(306, 305, "rustc.exe", 0.9)), "cargo.exe, rustc.exe")
        apps = [proc(310 + i, 303, n + ".exe", 1) for i, n in enumerate("abcdefg")]
        self.assertEqual(named(*apps), ", ".join(n + ".exe" for n in "abcdefg"))

    def test_every_kind_of_leftover_has_a_caution(self):
        codex = [proc(500, 999, "node.exe", cmd="node codex.js"), proc(501, 500, "codex.exe", cmd="codex.exe app-server")]
        rows = {"mcp-server": [ORPHAN], "dev-tool": [proc(500, 999, "node.exe")], "shell": [proc(500, 999, "cmd.exe")],
                "headless-browser": [proc(500, 999, "msedge.exe", cmd=HEADLESS)], "codex-runtime": codex}
        self.assertEqual(set(rows), set(owners.LEFTOVER_KINDS))
        self.assertEqual({k: len(self.of("leftover", r)) for k, r in rows.items()}, dict.fromkeys(rows, 1))

    def test_codex_at_work_inside_another_kind_of_leftover(self):
        got = self.of("leftover", [proc(500, 999, "node.exe", cmd="node codex.js"), proc(501, 500, "codex.exe", cmd="codex.exe exec x")])
        self.assertIn("contains codex.exe", got[1])

    def test_leftovers_and_cpu(self):
        shell = proc(500, 999, "cmd.exe", cmd="cmd /k")
        got = self.of("leftover", [shell, proc(501, 500, "code.exe")], cpu=3.4)
        self.assertEqual(len(got), 3)
        self.assertIn("contains code.exe", got[1])
        self.assertIn("3% of this PC", got[2])


class LastMoment(unittest.TestCase):

    def test_only_new_children_of_the_ended_tree_count(self):
        before = {(301, ROOT["start"]), (302, KID["start"])}
        late = proc(700, 302, "node.exe", 0.001)
        older_than_its_parent_number = proc(701, 302, "x.exe", 400)
        self.assertEqual(stop.still_there(before, table(late, older_than_its_parent_number, dict(KID))), 1)


SLEEPER = "import time; time.sleep(60)"
PYTHON = sys._base_executable  # in a virtual environment, sys.executable only starts this one
FAMILY = "import subprocess, sys, time; subprocess.Popen([sys._base_executable, '-c', %r]); print('up', flush=True); time.sleep(60)" % SLEEPER


@contextlib.contextmanager
def family():
    """A real process with one child. Both are ended whatever happens."""
    import psutil
    root = subprocess.Popen([PYTHON, "-c", FAMILY], stdout=subprocess.PIPE, creationflags=machine.NO_WINDOW)
    tree = [psutil.Process(root.pid)]
    try:
        root.stdout.readline()
        tree += tree[0].children(recursive=True)
        yield root, tree
    finally:
        for p in tree:
            with contextlib.suppress(psutil.Error):  # psutil checks the start time too
                p.kill()
        root.wait()
        root.stdout.close()


class RealProcesses(unittest.TestCase):

    def test_exactly_the_tree_ends_and_its_neighbour_does_not(self):
        with family() as (root, tree), family() as (_, neighbour), database() as con:
            def look():
                procs, now = machine.read_processes()
                files = [{**session(procs[root.pid]), "status_at_ms": 1}]
                return procs, owners.assign(procs, files, now, monitor_pid=-1)[0]
            procs, owned = look()
            owner, = [o for o in owned if o["key"] == "s1"]
            self.assertEqual(set(owner["pids"]), {p.pid for p in tree})
            self.assertEqual(sum(p.name().startswith("python") for p in tree), 2)
            result = stop.run(con, ("session", "s1"), stop.identity(owner, procs), look, lambda sid: ("idle", 1), me=-1, only={root.pid})
            self.assertEqual((result["outcome"], result["problems"]), ("stopped", []))
            self.assertEqual({p.is_running() for p in tree}, {False})
            self.assertEqual({p.is_running() for p in neighbour}, {True})

    def test_a_reused_or_foreign_process_is_never_opened_for_ending(self):
        with family() as (root, _):
            start = machine.hold  # the real one
            row = {"pid": root.pid, "name": "python.exe", "start": 1}
            self.assertIsNone(start(row), "the number now belongs to another start time")
            system = proc(4, 0, "system", start=1)
            with self.assertRaises(machine.StopError):
                start(system)
            import psutil
            row["start"] = round((psutil.Process(root.pid).create_time() + machine.FILETIME_EPOCH_S) * 10_000_000)
            with mock.patch.object(machine, "_user_of", side_effect=["me", "someone else"]), self.assertRaises(machine.StopError):
                start(row)
            held = start(row)
            self.assertFalse(held.exited())
            held.end()
            self.assertTrue(held.exited(5))
            held.close()
            time.sleep(0)
            self.assertIsNone(start(row))


class Hold(unittest.TestCase):
    """What happens when Windows answers in ways that a test cannot arrange with a real process."""

    def setUp(self):
        self.api = mock.Mock()
        self.api.OpenProcess.return_value = 77
        self.api.WaitForSingleObject.return_value = 258  # it is running
        self.api.TerminateProcess.return_value = 1
        for target, kw in (("_process_api", {"return_value": self.api}), ("_user_of", {"return_value": "me"})):
            patch = mock.patch.object(machine, target, **kw)
            patch.start()
            self.addCleanup(patch.stop)
        self.set_start(ROOT["start"])

    def set_start(self, start):
        def answer(handle, created, *_):
            created._obj.dwHighDateTime, created._obj.dwLowDateTime = start >> 32, start & 0xFFFFFFFF
            return 1
        self.api.GetProcessTimes.side_effect = answer

    def test_the_right_process_is_opened_ended_and_closed(self):
        held = machine.hold(ROOT)
        held.end()
        held.close()
        self.api.TerminateProcess.assert_called_once_with(77, 1)
        self.api.CloseHandle.assert_called_once_with(77)

    def test_another_start_time_means_another_process(self):
        for ms, same in ((-2, False), (2, False), (-0.5, True), (0.5, True)):
            self.set_start(ROOT["start"] + int(ms * 10_000))
            self.api.CloseHandle.reset_mock()
            self.assertEqual(machine.hold(ROOT) is not None, same, ms)
            self.assertEqual(self.api.CloseHandle.called, not same)

    def test_a_user_that_cannot_be_read_is_not_you(self):
        with mock.patch.object(machine, "_user_of", side_effect=OSError), self.assertRaisesRegex(machine.StopError, "belong to you"):
            machine.hold(ROOT)
        self.api.CloseHandle.assert_called_once_with(77)

    def test_no_handle(self):
        self.api.OpenProcess.return_value = None
        with mock.patch.object(machine.ctypes, "get_last_error", return_value=87):
            self.assertIsNone(machine.hold(ROOT))
        with mock.patch.object(machine.ctypes, "get_last_error", return_value=5), self.assertRaises(machine.StopError):
            machine.hold(ROOT)

    def test_a_refused_end_counts_only_while_it_runs(self):
        held = machine.hold(ROOT)
        self.api.TerminateProcess.return_value = 0
        with self.assertRaises(machine.StopError):
            held.end()
        self.api.WaitForSingleObject.return_value = 0
        held.end()


if __name__ == "__main__":
    unittest.main()
