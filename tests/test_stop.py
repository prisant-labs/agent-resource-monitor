"""What may be stopped, and that a stop ends exactly that. Real processes here are started by the test."""

import contextlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from agent_resource_monitor import machine, owners, screen, stop, store

from .helpers import EXPLORER, HEADLESS, MCP, NOW, SHELL_EXE, app, database, proc, session, table
from .test_records import one

ME = proc(900, 100, "python.exe", 1)
ROOT = proc(301, 100, "claude.exe", priv=300)
KID = proc(302, 301, "cmd.exe", 4, cmd="cmd.exe /c npx -y @playwright/mcp", priv=5)
GRANDKID = proc(303, 302, "node.exe", 3, cmd=MCP, priv=95)
TREE = (ROOT, KID, GRANDKID)
ORPHAN = proc(500, 999, "node.exe", 5, cmd=MCP, priv=40)
TOOL = "C:\\Users\\x\\.gemini\\cli-browser-profile"  # where a tool keeps the profile of its own browser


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
    got, = [o for o in owned if o["kind"] == kind or o["key"] == kind + ".exe"]
    return got


def every(owner, owned, procs, words=()):
    """All that stands in the way of a stop to which nobody has agreed yet."""
    now = stop.Now(procs, owned)
    return stop.problems(owner, now, words, 900) + [r["why"] for r in stop.risks(owner, now)]


def codes(owner, owned, procs):
    return [r["code"] for r in stop.risks(owner, stop.Now(procs, owned))]


class Case(unittest.TestCase):

    def attempt(self, con, rows=TREE, files=None, then_rows=None, then_files=None, fake=None, status=None, target=None, part=None, **kw):
        """Draw the page with `then_*`, then try to stop with what is there now."""
        files = [session(ROOT)] if files is None else files
        procs, owned = owned_by(then_rows or rows, files if then_files is None else then_files)
        then = stop.Now(procs, owned)
        owner = then.part(part) if part else find(owned, target or "session")
        fake = fake or Fake()
        result = stop.run(con, stop.ident(owner), stop.identity(owner, then), lambda: owned_by(rows, files),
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
            stop.run(con, ("session", "s1"), stop.identity(find(owned, "session"), stop.Now(procs, owned)), lambda: (procs, owned), status,
                     me=900, hold=fake.hold, uss_of=lambda r: (1.0, False))
            self.assertEqual(seen, [((301, ROOT["start"]), ("started",))])

    def test_a_word_added_while_the_stop_was_under_way_still_protects(self):
        with database() as con:
            fake, (procs, owned) = Fake(), owned_by(TREE, [session(ROOT)])

            def uss_of(_row):  # the last thing before the log is written
                store.add_never_stop(con, "parser")
                return 1.0, False
            result = stop.run(con, ("session", "s1"), stop.identity(find(owned, "session"), stop.Now(procs, owned)), lambda: (procs, owned),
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
            result = stop.run(con, ("session", "s1"), {"name": "claude.exe", "risks": set()}, look, None, me=900)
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
            return every(find(owned, kind), owned, procs, words)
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
                why = every(find(owned, kind), owned, procs)
                self.assertEqual(why, [] if allowed else ["Another Claude session may be running inside it."], (cmd, kind))

    def test_a_claude_that_node_runs(self):
        cmd = "node.exe C:\\n\\node_modules\\@anthropic-ai\\claude-code\\cli.js -p x"
        for rows, files, kind in (((*TREE, proc(304, 303, "node.exe", 1, cmd=cmd)), [session(ROOT)], "session"),
                                  ((ORPHAN, proc(501, 500, "node.exe", 1, cmd=cmd)), [], "leftover"),
                                  ((proc(500, 999, "node.exe", cmd=cmd),), [], "leftover")):
            procs, owned = owned_by(rows, files)
            self.assertEqual(every(find(owned, kind), owned, procs), ["Another Claude session may be running inside it."])
        procs, owned = owned_by((dict(ROOT, name="node.exe", cmd=cmd),), [session(ROOT)])
        self.assertEqual(every(find(owned, "session"), owned, procs), [], "the session itself")

    def test_what_the_monitor_runs_inside(self):
        with database() as con:
            inside = dict(ME, ppid=302)
            procs, owned = table(*TREE, inside), None
            owned = owners.assign(procs, [session(ROOT)], NOW, monitor_pid=900)[0]
            why = every(find(owned, "session"), owned, procs)
            self.assertEqual(why, ["This monitor runs inside it."])

    def test_a_session_with_another_one_inside(self):
        inner = proc(310, 303, "claude.exe", 1)
        procs, owned = owned_by((*TREE, inner), [session(ROOT), session(inner, "s2")])
        why = {o["key"]: every(o, owned, procs) for o in owned if o["kind"] == "session"}
        self.assertEqual(why, {"s1": ["Another session or app was started from it."], "s2": []})

    def test_a_session_live_twice_is_not_one_tree(self):
        twin = proc(305, 100, "claude.exe", 1)
        procs, owned = owned_by((*TREE, twin), [session(ROOT), session(twin)])
        self.assertIn("Its processes do not form one clear tree.", every(find(owned, "session"), owned, procs))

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
            self.assertEqual(every(find(owned, "session"), owned, procs), [] if allowed else
                             ["A browser window or the Claude app was opened from it, and would close too."], row["cmd"])

    def test_the_guard_for_tests(self):
        with database() as con:
            result, fake = self.attempt(con, only=set())
            self.assertEqual((result["outcome"], fake.ended), ("refused", []))
            result, fake = self.attempt(con, only={GRANDKID["pid"]})  # not all of the tree
            self.assertEqual((result["outcome"], fake.ended), ("refused", []))
            result, fake = self.attempt(con, only={ROOT["pid"]})
            self.assertEqual((result["outcome"], len(fake.ended)), ("stopped", 3))

    def test_the_guard_for_tests_looks_at_every_process_and_not_at_the_first(self):
        mine, other = proc(301, 100, "python.exe"), proc(400, 100, "python.exe")
        self.assertEqual(stop.outside(table(mine, other), [301, 400], {301}), [400])
        self.assertEqual(stop.outside(table(mine, proc(302, 301, "x.exe", 1)), [301, 302], {301}), [])
        self.assertEqual(stop.outside(table(mine), [301], set()), [301])


PAGE = "C:\\Program Files\\App\\app.exe"
CHROME = proc(320, 303, "chrome-headless-shell.exe", 0.5, priv=50)
TAB = proc(321, 320, "chrome-headless-shell.exe", 0.4, priv=30)
WORKING = (*TREE, CHROME, TAB)


class Risks(Case):
    """What was refused before, and now needs a person to accept what can be lost."""

    def test_a_working_session_ends_only_when_that_was_accepted(self):
        for status in ("busy", "waiting"):
            files = [session(ROOT, status=status)]
            with database() as con:
                self.refused(*self.attempt(con, files=files, accept=["unsaved", "below", "x"]), "It is wa" if status == "waiting" else "working")
                result, fake = self.attempt(con, files=files, accept=["working"])
                self.assertEqual((result["outcome"], fake.ended), ("stopped", [301, 302, 303]), "parents first")
                self.assertEqual(con.execute("SELECT outcome, checks, detail FROM activity").fetchall()[1:], [("stopped", "[]", "Accepted: working")])

    def test_a_working_session_may_change_until_then_but_not_be_another_one(self):
        busy, later = session(ROOT, status="busy"), dict(session(ROOT, status="busy"), status_at_ms=9)
        with database() as con:
            result, fake = self.attempt(con, WORKING, [later], TREE, [busy], accept=["working"])
            self.assertEqual((result["outcome"], fake.ended), ("stopped", [301, 302, 303, 320, 321]))
            restarted = dict(ROOT, start=ROOT["start"] + 10**8)
            self.refused(*self.attempt(con, [restarted], [session(restarted, status="busy")], [ROOT], [busy], accept=["working"]), "restarted")

    def test_nobody_can_accept_what_the_question_did_not_say(self):
        with database() as con:
            result, fake = self.attempt(con, files=[session(ROOT, status="busy")], then_files=[session(ROOT)], accept=["working"])
            self.refused(result, fake, "It is working.")

    def test_an_idle_session_that_wakes_up_is_safe_whatever_else_was_accepted(self):
        browser = proc(304, 302, "msedge.exe", 1, cmd="msedge.exe https://x")
        rows, moved = (*TREE, browser), dict(session(ROOT), status_at_ms=2)
        with database() as con:
            self.refused(*self.attempt(con, rows, [moved], rows, [session(ROOT)], accept=["unsaved"]), "status changed after")
            self.refused(*self.attempt(con, rows, status=("busy", 5), accept=["unsaved"]), "changed just now")
            tab = proc(305, 304, "msedge.exe", 0.1, cmd="msedge.exe --type=renderer")
            result, fake = self.attempt(con, (*rows, tab), then_rows=rows, accept=["unsaved"])
            self.assertEqual((result["outcome"], len(fake.ended)), ("stopped", 5), "a browser opens tabs all the time")

    def test_accepting_one_guest_does_not_accept_the_next(self):
        window = proc(304, 302, "msedge.exe", 1, cmd="msedge.exe https://x")
        app = proc(305, 302, "claude.exe", 0.1, exe="C:\\Program Files\\WindowsApps\\Claude_1\\claude.exe")
        bare = proc(306, 302, "claude.exe", 0.1, cmd="claude.exe -p x")
        odd = [session(ROOT, status="compacting")]
        with database() as con:
            self.refused(*self.attempt(con, (*TREE, window, app), then_rows=(*TREE, window), accept=["unsaved"]), "after this page was drawn")
            self.refused(*self.attempt(con, (*TREE, bare), odd, TREE, odd, accept=["unknown"]), "after this page was drawn")
            self.assertEqual(self.attempt(con, (*TREE, bare), odd, accept=["unknown"])[0]["outcome"], "stopped", "this one was in the question")

    def test_guests_of_the_claude_app_and_its_own_new_parts(self):
        exe = "C:\\Program Files\\WindowsApps\\Claude_1\\claude.exe"
        app, part = proc(400, 100, "claude.exe", 6, exe=exe), proc(401, 400, "claude.exe", 0.1, exe=exe, cmd="claude.exe --type=renderer")
        window, cli = proc(402, 400, "msedge.exe", 0.1, cmd="msedge.exe https://x"), proc(403, 400, "claude.exe", 0.1, cmd="claude.exe -p x")
        with database() as con:
            go = lambda *rows, **kw: self.attempt(con, rows, [], target="claude-desktop", accept=["unsaved", "unknown"], **kw)
            self.assertEqual(go(app, part, then_rows=[app])[0]["outcome"], "stopped")
            self.refused(*go(app, window, then_rows=[app]), "after this page was drawn")
            self.refused(*go(app, cli, then_rows=[app]), "after this page was drawn")
            self.assertEqual(go(app, window)[0]["outcome"], "stopped", "it was in the question")
            inside = dict(app, ppid=302)
            result, _ = self.attempt(con, (*TREE, inside, part), then_rows=(*TREE, inside), accept=["unsaved"])
            self.assertEqual(result["outcome"], "stopped", "an app that was in the question starts parts all the time")
        procs, owned = owned_by([app, window])
        self.assertIn("browser window", str(stop.risks(find(owned, "claude-desktop"), stop.Now(procs, owned))))

    def test_another_session_below(self):
        inner, third = proc(310, 303, "claude.exe", 1), proc(311, 303, "claude.exe", 0.5)
        files = [session(ROOT), session(inner, "s2", "Second")]
        with database() as con:
            def go(rows, files, **kw):
                procs, owned = owned_by((*TREE, inner), [session(ROOT), session(inner, "s2", "Second")])
                now, fake = stop.Now(procs, owned), Fake()
                target = now.of[301]
                result = stop.run(con, stop.ident(target), stop.identity(target, now), lambda: owned_by(rows, files), lambda root: ("idle", 1),
                                  me=900, hold=fake.hold, uss_of=lambda r: (1.0, False), **kw)
                return result, fake
            self.refused(*go((*TREE, inner), files), "Another session or app")
            self.refused(*go((*TREE, inner, third), [*files, session(third, "s3")], accept=["below"]), "after this page was drawn")
            self.refused(*go((*TREE, inner, proc(306, 303, "x.exe", 0.1)), files, accept=["below"]), "started something")
            result, fake = go((*TREE, inner), files, accept=["below"])
            self.assertEqual((result["outcome"], fake.ended), ("stopped", [301, 302, 303]), "the other session is left alone")

    def test_which_risks_there_are(self):
        app = proc(400, 100, "claude.exe", exe="C:\\Program Files\\WindowsApps\\Claude_1\\claude.exe")
        under = dict(ROOT, ppid=400)
        for rows, files, kind, expected in (
                (TREE, [session(ROOT)], "session", []), ([ORPHAN], [], "leftover", []),
                ([proc(401, 100, "codex.exe")], [], "codex", ["codex"]), ([proc(402, 100, "msedge.exe", exe=PAGE)], [], "browser", ["unsaved"]),
                ([proc(405, 100, "chrome.exe", exe=PAGE, cmd=HEADLESS)], [], "scripted-browser", ["unsaved"]),
                ([proc(403, 100, "a.exe", exe=PAGE)], [], "program", ["unsaved"]), ([app], [], "claude-desktop", ["unsaved"]),
                ([app, under], [session(under)], "claude-desktop", ["unsaved", "below"]),
                ([proc(404, 100, "claude.exe", exe=PAGE)], [], "program", ["unknown", "unsaved"])):
            procs, owned = owned_by(rows, files)
            self.assertEqual(codes(find([o for o in owned if o["key"] not in ("explorer.exe", "system", "python.exe")], kind), owned, procs), expected, kind)

    def test_no_reason_that_is_logged_holds_a_title_or_a_folder(self):
        inner = proc(310, 303, "claude.exe", 1)
        with database() as con:
            procs, owned = owned_by((*TREE, inner), [session(ROOT, title="ZZTITLE", status="busy"), session(inner, "s2", "ZZTITLE")])
            now = stop.Now(procs, owned)
            for target in (now.of[301], now.part(303)):
                then, fake = stop.identity(target, now), Fake()
                for accept in ((), then["risks"]):
                    stop.run(con, stop.ident(target), then, lambda: (procs, owned), None, me=900, accept=accept, hold=fake.hold, uss_of=lambda r: (1.0, False))
            text = str(con.execute("SELECT * FROM activity").fetchall())
            self.assertIn("Accepted: below, working", text)
            for private in ("ZZTITLE", "demo"):
                self.assertNotIn(private, text)
            self.assertEqual(stop.left_out(now.of[301], now), ["ZZTITLE"], "the question may name it")


class ByName(Case):
    """A row that gathers every process of one name."""
    OLD, OTHER = proc(601, 100, "tool.exe", 5, exe=PAGE), proc(602, 100, "tool.exe", 4, exe=PAGE)

    def test_only_what_was_on_the_page_and_what_that_has_started(self):
        child, stranger = proc(603, 601, "tool.exe", 0.1, exe=PAGE), proc(604, 100, "tool.exe", 0.1, exe=PAGE)
        with database() as con:
            result, fake = self.attempt(con, [self.OLD, child, stranger], [], [self.OLD, self.OTHER], target="tool", accept=["unsaved"])
            self.assertEqual((result["outcome"], fake.ended), ("stopped", [601, 603]))
            self.refused(*self.attempt(con, [stranger], [], [self.OLD], target="tool", accept=["unsaved"]), "not running any more")
            again = dict(self.OLD, start=self.OLD["start"] + 10**8)
            self.refused(*self.attempt(con, [again], [], [self.OLD], target="tool", accept=["unsaved"]), "not running any more")
            self.refused(*self.attempt(con, [self.OLD], [], target="tool"), "unsaved work")
            self.assertEqual(one(con, "SELECT DISTINCT target_kind, target_key FROM activity"), ("program", "tool.exe"))

    def test_a_new_process_that_windows_lists_first_changes_nothing(self):
        cli = proc(607, 100, "node.exe", 5, exe=PAGE, cmd="node.exe C:\\n\\node_modules\\@anthropic-ai\\claude-code\\cli.js -p x")
        first = proc(608, 100, "node.exe", 0.1, exe=PAGE)
        with database() as con:
            result, fake = self.attempt(con, [first, cli], [], [cli], part=607, accept=["unsaved", "unknown"])
            self.assertEqual((result["outcome"], fake.ended), ("stopped", [607]))

    def test_what_a_launcher_started_goes_on(self):
        opened, console = proc(605, 601, "editor.exe", 1, exe=PAGE), proc(606, 601, "conhost.exe", 1)
        with database() as con:
            result, fake = self.attempt(con, [self.OLD, opened, console], [], target="tool", accept=["unsaved"])
            self.assertEqual((result["outcome"], fake.ended), ("stopped", [601]))
        procs, owned = owned_by([self.OLD, opened, console])
        self.assertEqual(stop.left_out(find(owned, "tool"), stop.Now(procs, owned)), ["editor.exe"])

    def test_what_can_never_be_stopped(self):
        system = "C:\\Windows\\System32\\"
        for name, exe, text in (("svchost.exe", "", "Windows protects it"), ("explorer2.exe", "c:\\WINDOWS\\explorer2.exe", "part of Windows"),
                                ("notes.exe", system + "notes.exe", "part of Windows"), ("cmd.exe", system + "cmd.exe", None),
                                ("powershell.exe", system + "WindowsPowerShell\\v1.0\\powershell.exe", None), ("conhost.exe", system + "conhost.exe", "in its window"),
                                ("openconsole.exe", PAGE, "in its window"), ("a.exe", "D:\\windows.old\\a.exe", None)):
            procs, owned = owned_by([proc(610, 100, name, 0.1, exe=exe), proc(611, 100, name, 0.1, exe=PAGE)])
            row = next(o for o in owned if 610 in o["pids"])
            why = stop.problems(row, stop.Now(procs, owned), [], 900)
            self.assertEqual(len(why), 1 if text else 0, (name, why))
            self.assertIn(text or "", "".join(why))

    def test_the_monitor(self):
        host = proc(620, 100, "tray.exe", 6, exe=PAGE)
        procs = table(host, dict(ME, ppid=620))
        owned = owners.assign(procs, [], NOW, monitor_pid=900)[0]
        now = stop.Now(procs, owned)
        self.assertEqual(stop.problems(now.of[620], now, [], 900), ["This monitor runs inside it."])
        self.assertEqual(stop.problems(now.of[900], now, [], 900), ["This is the monitor itself."])
        self.assertEqual(stop.problems(now.part(900), now, [], 900), ["This is the monitor itself."])

    def test_the_never_stop_list_also_protects_what_was_started_from_it(self):
        app = proc(400, 100, "claude.exe", 6, exe="C:\\Program Files\\WindowsApps\\Claude_1\\claude.exe")
        under = dict(ROOT, ppid=400)
        procs, owned = owned_by([app, under, KID, GRANDKID], [session(under)])
        now = stop.Now(procs, owned)
        self.assertEqual(stop.problems(now.of[400], now, ["parser"], 900), ["Something that was started from it is on your never-stop list."])
        self.assertEqual(stop.problems(now.of[400], now, ["desktop app"], 900), ["It is on your never-stop list."])
        self.assertEqual(stop.problems(now.of[400], now, ["other"], 900), [])


class Part(Case):
    """One process of a row, with what is below it."""

    def test_the_browsers_of_a_working_session_end_and_the_session_goes_on(self):
        files = [session(ROOT, status="busy")]
        with database() as con:
            self.refused(*self.attempt(con, WORKING, files, part=320), "It is working.")
            result, fake = self.attempt(con, WORKING, files, part=320, accept=["working"])
            self.assertEqual((result["outcome"], fake.ended, result["commit_mb"]), ("stopped", [320, 321], 80))
            self.assertEqual(con.execute("SELECT DISTINCT target_kind, target_key, title FROM activity").fetchall(),
                             [("process", "chrome-headless-shell.exe", None)])

    def test_a_process_of_an_idle_session_needs_no_second_yes_but_keeps_the_checks(self):
        with database() as con:
            self.assertEqual(self.attempt(con, part=302)[1].ended, [303, 302])
            self.refused(*self.attempt(con, part=302, status=("busy", 1)), "changed just now")
            self.refused(*self.attempt(con, part=302, files=[dict(session(ROOT), status_at_ms=2)], then_files=[session(ROOT)]), "status changed after")
            self.refused(*self.attempt(con, (*TREE, proc(307, 303, "x.exe", 0.1)), then_rows=TREE, part=302), "started something")
            self.refused(*self.attempt(con, [ROOT, dict(KID, start=KID["start"] + 10**8)], then_rows=TREE, part=302), "not running any more")

    def test_what_protects_the_row_protects_its_parts(self):
        procs, owned = owned_by(TREE, [session(ROOT)])
        now = stop.Now(procs, owned)
        for word in ("parser", "demo", "cmd"):
            self.assertEqual(stop.problems(now.part(302), now, [word], 900), ["It is on your never-stop list."], word)
        self.assertEqual(stop.problems(now.part(301), now, [], 900), ["This is the session itself. Use the button of its row."])
        self.assertIsNone(now.part(12345))

    def test_a_part_never_leaves_its_row(self):
        inner = proc(310, 303, "claude.exe", 1)
        procs, owned = owned_by((*TREE, inner), [session(ROOT), session(inner, "s2")])
        now = stop.Now(procs, owned)
        self.assertEqual((now.part(302)["pids"], codes(now.part(302), owned, procs)), ([302, 303], ["below"]))

    def test_a_part_of_a_session_that_is_live_twice(self):
        old, new = proc(401, 100, "claude.exe", 6), proc(301, 100, "claude.exe", 1)
        procs, owned = owned_by([old, new, proc(402, 401, "node.exe", 1)], [session(old, status="busy"), session(new)])
        now = stop.Now(procs, owned)
        for pid in (402, 401, 301):
            self.assertEqual(stop.problems(now.part(pid), now, [], 900), ["Its processes do not form one clear tree."], pid)

    def test_a_windows_tool_that_a_session_started(self):
        tool = proc(330, 301, "robocopy.exe", 1, exe="C:\\Windows\\System32\\robocopy.exe")
        with database() as con:
            self.assertEqual(self.attempt(con, (*TREE, tool), part=330)[1].ended, [330])

    def test_a_part_of_codex(self):
        from .test_helpers_and_titles import TREE as CODEX_TREE
        procs, owned = owned_by(CODEX_TREE)
        row = find(owned, "codex")
        self.assertEqual(codes(stop.Now(procs, owned).part(row["pids"][-1]), owned, procs), ["codex"])


class GitBash(Case):
    """Programs that only Git Bash's list ties to a session, and two readings that do not agree about them."""

    SHELL = proc(304, 301, "bash.exe", 3, priv=5)
    LOST = proc(305, 9999, "node.exe", 2, cmd="node watch.js", priv=50)
    BELOW = proc(306, 305, "esbuild.exe", 2, priv=5)
    LINKED = dict(LOST, bash_parent=304)
    WITH, WITHOUT = (*TREE, SHELL, LINKED, BELOW), (*TREE, SHELL, LOST, BELOW)
    BUSY = [session(ROOT, status="busy")]

    def test_it_ends_with_an_idle_session_after_a_second_yes_and_parents_first(self):
        with database() as con:
            self.refused(*self.attempt(con, self.WITH), "Git Bash started programs for it")
            result, fake = self.attempt(con, self.WITH, accept=["commands"])
            self.assertEqual((result["outcome"], result["problems"]), ("stopped", []))
            self.assertEqual(sorted(fake.ended), [301, 302, 303, 304, 305, 306])
            order = [fake.ended.index(p) for p in (301, 304, 305, 306)]
            self.assertEqual(order, sorted(order), "a loop in the shell would start its command again")

    def test_the_question_speaks_of_it(self):
        procs, owned = owned_by(self.WITH, [session(ROOT)])
        now = stop.Now(procs, owned)
        self.assertIn("node.exe", stop.cautions(find(owned, "session"), now, 0)[0])
        self.assertEqual({p: [r["code"] for r in stop.risks(now.part(p), now)] for p in (302, 304, 305)}, {302: [], 304: ["commands"], 305: []})
        self.assertEqual(stop.roots(procs, find(owned, "session")["pids"]), [301])
        procs, owned = owned_by(self.WITH, self.BUSY)
        self.assertEqual(codes(find(owned, "session"), owned, procs), ["working"], "a session at work starts commands all the time")

    def test_a_loop_in_the_background_does_not_prevent_every_stop(self):
        again = proc(307, 9998, "sleep.exe", 0, start=NOW + 1, bash=304)
        with database() as con:
            self.assertIn(307, self.attempt(con, (*self.WITH, again), then_rows=self.WITH, accept=["commands"])[1].ended)
            self.refused(*self.attempt(con, (*self.WITH, again), then_rows=self.WITHOUT, accept=["commands"]), "belongs to it only since")
            for parent in (301, 302):  # nobody agreed to these
                self.refused(*self.attempt(con, (*self.WITH, proc(308, parent, "node.exe", 0, start=NOW + 1)), then_rows=self.WITH, accept=["commands"]),
                             "It started something")
            below = proc(308, 305, "node.exe", 0, start=NOW + 1)
            self.assertIn(308, self.attempt(con, (*self.WITH, below), then_rows=self.WITH, accept=["commands"])[1].ended)

    def test_a_link_that_is_lost_until_the_stop_ends_less(self):
        with database() as con:
            result, fake = self.attempt(con, self.WITHOUT, then_rows=self.WITH, accept=["commands"])
            self.assertEqual((result["outcome"], sorted(fake.ended)), ("stopped", [301, 302, 303, 304]))
            self.assertEqual(result["problems"], ["2 of the processes in the question no longer belonged to it and went on."])
            self.assertIn("went on", one(con, "SELECT detail FROM activity")[0])

    def test_a_link_that_appears_until_the_stop_prevents_it_whatever_was_accepted(self):
        with database() as con:
            self.refused(*self.attempt(con, self.WITH, then_rows=self.WITHOUT), "belongs to it only since")
            result = self.attempt(con, self.WITH, self.BUSY, then_rows=self.WITHOUT, accept=list(stop.RISKS))
            self.refused(*result, "belongs to it only since")
            new = proc(308, 304, "git.exe", 0, start=NOW + 1)
            self.assertEqual(self.attempt(con, (*self.WITH, new), self.BUSY, then_rows=self.WITH, accept=["working"])[0]["outcome"], "stopped",
                             "what a working session starts meanwhile may end, as before")

    def test_a_link_that_appears_takes_a_leftover_or_a_program_out_of_reach(self):
        with database() as con:
            self.refused(*self.attempt(con, self.WITH, then_rows=self.WITHOUT, target="leftover"), "in use again")
            young = [dict(r, start=NOW - 60 * 10_000_000) for r in (self.LOST, self.LINKED)]
            other = proc(309, 100, "node.exe", 1, exe="C:\\x\\node.exe")
            then, rows = [(*TREE, self.SHELL, dict(r, exe="C:\\x\\node.exe"), other) for r in young]
            result, fake = self.attempt(con, rows, then_rows=then, target="node", accept=list(stop.RISKS))
            self.assertEqual((result["outcome"], fake.ended), ("stopped", [309]), "the one that belongs to a session now goes on")

    def test_one_process_that_changed_its_row_is_refused(self):
        with database() as con:
            for then, rows in ((self.WITHOUT, self.WITH), (self.WITH, self.WITHOUT)):
                self.refused(*self.attempt(con, rows, then_rows=then, part=305, accept=list(stop.RISKS)), "belongs to something else")

    def test_a_session_whose_work_ended_after_it_was_accepted(self):
        with database() as con:
            for status in ("busy", "compacting"):  # its command in the background goes on
                code = "working" if status == "busy" else "unknown"
                result, fake = self.attempt(con, self.WITH, [session(ROOT)], self.WITH, [session(ROOT, status=status)], accept=[code])
                self.assertEqual((result["outcome"], sorted(fake.ended)), ("stopped", [301, 302, 303, 304, 305, 306]))
            self.assertEqual({d for (d,) in con.execute("SELECT detail FROM activity")}, {None}, "nobody accepted a risk that is still there")

    def test_the_monitor_below_git_bash_protects_its_session(self):
        me = dict(ME, ppid=9998)
        for claimed, inside in (({}, False), ({900: 304}, True)):
            procs = table(*(dict(r) for r in (me, *TREE, self.SHELL)))
            owners.adopt(procs, claimed)
            owned = owners.assign(procs, [session(ROOT)], NOW, monitor_pid=900)[0]
            now = stop.Now(procs, owned)
            self.assertEqual(find(owned, "monitor")["pids"], [900])
            for target in (find(owned, "session"), now.part(304)):
                self.assertEqual(stop.LIMITS["monitor-inside"] in stop.problems(target, now, [], 900), inside)

    def test_the_browser_of_a_person_goes_on_and_is_named(self):
        window = proc(310, 9998, "chrome.exe", 1, cmd="chrome.exe https://x", bash=304)
        tab = proc(311, 310, "chrome.exe", 1, cmd="chrome.exe --type=renderer")
        rows = (*TREE, self.SHELL, window, tab)
        procs, owned = owned_by(rows, [session(ROOT)])
        target, now = find(owned, "session"), stop.Now(procs, owned)
        self.assertEqual((codes(target, owned, procs), stop.left_out(target, now)), (["below"], ["Google Chrome"]))
        with database() as con:
            self.refused(*self.attempt(con, rows), "started from it")
            self.assertEqual(sorted(self.attempt(con, rows, accept=["below"])[1].ended), [301, 302, 303, 304])
            self.refused(*self.attempt(con, rows, then_rows=(*TREE, self.SHELL, dict(window, bash_parent=None), tab), accept=list(stop.RISKS)),
                         "Another session or app")

    def test_the_never_stop_list_reaches_through_git_bash(self):
        for rows, word, protected in ((self.WITH, "esbuild", True), (self.WITHOUT, "esbuild", False)):
            procs, owned = owned_by(rows, [session(ROOT)])
            self.assertEqual(stop.problems(find(owned, "session"), stop.Now(procs, owned), [word], 900) == [stop.LIMITS["never-stop"]], protected)


class Cautions(Case):

    def of(self, kind, rows, files=(), cpu=0):
        procs, owned = owned_by(rows, files)
        return stop.cautions(find(owned, kind), stop.Now(procs, owned), cpu)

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

    def test_browsers_that_scripts_run_are_no_app_of_a_person(self):
        rows = [proc(500, 100, "python.exe", exe=PAGE), proc(501, 500, "chrome.exe", exe=PAGE, cmd=HEADLESS),
                proc(502, 501, "chrome.exe", exe=PAGE, cmd="chrome.exe --type=renderer"), proc(510, 100, "chrome.exe", exe=PAGE, cmd=HEADLESS)]
        procs, owned = owned_by(rows, [])
        now, row = stop.Now(procs, owned), find(owned, "scripted-browser")
        self.assertEqual(stop.problems(row, now, [], 1), [], "two browsers are not one tree, and can still be stopped")
        self.assertIn(stop.SCRIPT_USES_IT, stop.cautions(row, now, 0))
        self.assertEqual(sorted(now.part(501)["pids"]), [501, 502])
        script = next(o for o in owned if o["key"] == "python.exe")
        self.assertEqual(now.apps_below(script), set())
        self.assertEqual(stop.left_out(script, now), ["Google Chrome, run by a script"])

    def test_the_window_of_a_tool_that_keeps_its_profile_can_hold_work(self):
        driven, exe = "chrome.exe --remote-debugging-pipe --user-data-dir=", "C:\\Program Files\\WindowsApps\\Claude_1\\claude.exe"
        window, hidden, thrown_away = driven + TOOL, driven + TOOL + " --headless", driven + "C:\\Users\\x\\AppData\\Local\\Temp\\p"
        at_once = "It ends at once, without being asked to close."
        for cmd, says in ((window, True), (hidden, False), (thrown_away, False)):
            def texts(kind, parent, *rows, part=None):
                """What the question needs a yes for, when this browser and a tab of it are below something."""
                procs, owned = owned_by((*rows, proc(410, parent, "chrome.exe", 2, cmd), proc(411, 410, "chrome.exe", 1, "chrome.exe --type=renderer")), [session(ROOT)])
                now = stop.Now(procs, owned)
                return [r["text"].split(" Unsaved")[0] for r in stop.risks(now.part(part) if part else find(owned, kind), now) if r["code"] == "unsaved"]
            with self.subTest(cmd):
                self.assertEqual(texts("session", 302, *TREE), [stop.WINDOW_INSIDE] * says)
                self.assertEqual(texts(None, 302, *TREE, part=410), [stop.WINDOW_INSIDE] * says)
                self.assertEqual(texts(None, 302, *TREE, part=411), [stop.TAB_INSIDE.split(" Unsaved")[0]] * says)
                self.assertEqual(texts("codex", 700, proc(700, 100, "codex.exe")), [stop.WINDOW_INSIDE] * says)
                self.assertEqual(texts("claude-desktop", 700, proc(700, 100, "claude.exe", exe=exe)), [at_once] + [stop.WINDOW_OF_APP] * says)
                self.assertEqual(texts("leftover", 500, ORPHAN), [stop.WINDOW_INSIDE] * says)
                self.assertEqual(texts("leftover", 9999), [at_once] * says, "it is the leftover itself")
                mine = proc(420, 410, "chrome.exe", 1, "chrome.exe D:\\a.html")
                self.assertEqual(texts("leftover", 9999, mine), [at_once] * says + [stop.WINDOW_INSIDE], "and one of a person below it is named as well")
                # A tab from which something started the browser of a person, and that browser alone.
                helper = proc(419, 411, "openwith.exe", 1)
                self.assertEqual(texts("leftover", 9999, helper, dict(mine, ppid=419), part=411), [stop.TAB_INSIDE.split(" Unsaved")[0]] * says + [stop.WINDOW_INSIDE])
                self.assertEqual(texts("leftover", 9999, mine, part=420), [at_once])

    def test_the_window_of_a_tool_that_opened_after_the_question_was_not_in_it(self):
        cmd = "chrome.exe --remote-debugging-pipe --user-data-dir=" + TOOL
        shell, waits, first = proc(304, 301, "bash.exe", 3), proc(305, 9998, "sleep.exe", 2, bash=304), proc(400, 302, "chrome.exe", 2, cmd)
        with database() as con:
            for late in (proc(410, 9999, "chrome.exe", start=NOW + 1, cmd=cmd, bash=304), proc(410, 302, "chrome.exe", start=NOW + 1, cmd=cmd)):
                was = (*TREE, shell, waits, first)
                self.assertEqual(self.attempt(con, was, accept=["commands", "unsaved"])[0]["outcome"], "stopped")
                self.refused(*self.attempt(con, (*was, late), then_rows=was, accept=["commands", "unsaved"]), "after this page was drawn")
                self.refused(*self.attempt(con, (*TREE, shell, waits, late), then_rows=(*TREE, shell, waits), accept=["commands"]), "browser window")

    def test_a_stop_ends_the_browser_of_a_tool_and_leaves_the_one_of_a_person(self):
        """The tool keeps the folder of its browser. The person gave theirs a folder and a port too."""
        shell, tab, driven = proc(304, 301, "bash.exe", 3), "chrome.exe --type=renderer", "chrome.exe --enable-automation --remote-debugging-pipe --user-data-dir=" + TOOL

        def pc(below, mine="chrome.exe --remote-debugging-port=9222 --user-data-dir=D:\\mine", **bash):
            return (*TREE, shell, proc(400, below, "chrome.exe", 2, mine, exe=PAGE, **bash), proc(401, 400, "chrome.exe", 1, tab, exe=PAGE),
                    proc(410, below, "chrome.exe", 2, driven, exe=PAGE, **bash), proc(411, 410, "chrome.exe", 1, tab, exe=PAGE))
        with database() as con:
            result, fake = self.attempt(con, pc(9999, bash=304), accept=["below", "commands", "unsaved"])
            self.assertEqual((result["outcome"], sorted(fake.ended)), ("stopped", [301, 302, 303, 304, 410, 411]))
            self.refused(*self.attempt(con, pc(9999, bash=304), accept=["below", "commands"]), "browser window")
            for kind, ended in (("browser", [400, 401]), ("scripted-browser", [410, 411])):
                self.refused(*self.attempt(con, pc(100), target=kind), "unsaved work")
                self.assertEqual(sorted(self.attempt(con, pc(100), target=kind, accept=["unsaved"])[1].ended), ended)
            # A person's browser that was opened out of the one of the tool is named, and goes on.
            rows = (*pc(100)[:-2], proc(410, 100, "chrome.exe", 2, driven, exe=PAGE), proc(420, 410, "chrome.exe", 1, "chrome.exe D:\\a.html", exe=PAGE))
            self.assertEqual(self.attempt(con, rows, target="scripted-browser", accept=["unsaved", "below"])[1].ended, [410])
        procs, owned = owned_by(rows, [session(ROOT)])
        now, row = stop.Now(procs, owned), find(owned, "scripted-browser")
        self.assertEqual((codes(row, owned, procs), stop.left_out(row, now)), (["unsaved", "below"], ["Google Chrome"]))

    def test_a_console_window_is_never_stopped_on_its_own_not_even_as_a_leftover(self):
        console = proc(500, 999, "conhost.exe")
        with database() as con:
            self.refused(*self.attempt(con, [console], [], target="leftover"), "in its window")
            for rows, files, kind in (([proc(500, 999, "cmd.exe"), proc(501, 500, "conhost.exe")], [], "leftover"),
                                      ([*TREE, proc(304, 302, "conhost.exe", 1)], None, "session")):
                self.assertEqual(self.attempt(con, rows, files, target=kind)[0]["outcome"], "stopped", "it only holds one")

    def test_a_tab_of_a_window_that_a_session_opened_can_hold_unsaved_work(self):
        window, tab = proc(304, 302, "chrome.exe", 1, cmd="chrome.exe https://x"), proc(305, 304, "chrome.exe", 1, cmd="chrome.exe --type=renderer")
        hidden, part = proc(306, 302, "chrome.exe", 1, cmd=HEADLESS), proc(307, 306, "chrome.exe", 1, cmd="chrome.exe --type=renderer")
        rows = (*TREE, window, tab, hidden, part)
        procs, owned = owned_by(rows, [session(ROOT)])
        now = stop.Now(procs, owned)
        self.assertEqual({p: [r["code"] for r in stop.risks(now.part(p), now)] for p in (304, 305, 306, 307)},
                         {304: ["unsaved"], 305: ["unsaved"], 306: [], 307: []})
        with database() as con:
            self.refused(*self.attempt(con, rows, part=305), "unsaved work")
            self.assertEqual(self.attempt(con, rows, part=305, accept=["unsaved"])[1].ended, [305])
        exe = "C:\\Program Files\\WindowsApps\\Claude_1\\claude.exe"
        app, inner = proc(304, 302, "claude.exe", 1, exe=exe), proc(305, 304, "claude.exe", 1, exe=exe, cmd="claude.exe --type=renderer")
        procs, owned = owned_by((*TREE, app, inner), [session(ROOT)])
        now = stop.Now(procs, owned)
        self.assertEqual([[r["text"] for r in stop.risks(now.part(p), now)] for p in (304, 305)], [[stop.WINDOW_INSIDE], [stop.TAB_INSIDE]])

    def test_a_screen_that_a_session_started_leaves_that_session_as_it_was(self):
        helper, screen = proc(310, 301, "node.exe", 1), proc(900, 302, "python.exe", 0.1)
        window, tab = proc(910, 900, "chrome.exe", 0.1, cmd="chrome.exe http://127.0.0.1"), proc(911, 910, "chrome.exe", 0.1, cmd="chrome.exe --type=renderer")
        rows = {r["pid"]: r for r in (*TREE, helper, screen, window, tab)}
        owned = owners.assign(rows, [session(ROOT)], NOW, monitor_pid=900)[0]
        self.assertEqual({o["kind"]: sorted(o["pids"]) for o in owned}, {"session": [301, 302, 303, 310], "monitor": [900], "browser": [910, 911]})
        now = stop.Now(rows, owned)
        self.assertEqual(stop.problems(now.part(310), now, [], 900), [])
        self.assertIn("This monitor runs inside it.", stop.problems(find(owned, "session"), now, [], 900))

    def test_codex_inside_a_session(self):
        shell, codex = proc(304, 302, "bash.exe", 1), proc(305, 304, "codex.exe", 1, cmd="codex.exe exec x")
        again = proc(306, 305, "codex.exe", 0.5, cmd="codex.exe exec x")
        busy = [session(ROOT, status="busy")]
        procs, owned = owned_by((*TREE, shell, codex), [session(ROOT)])
        now = stop.Now(procs, owned)
        self.assertEqual([[r["code"] for r in stop.risks(now.part(p), now)] for p in (303, 304, 305)], [[], ["codex"], ["codex"]])
        procs, owned = owned_by((*TREE, shell, codex, proc(306, 305, "node.exe", 0.5)), [session(ROOT)])
        now = stop.Now(procs, owned)
        self.assertEqual([r["code"] for r in stop.risks(now.part(306), now)], ["codex"], "what Codex started is a part of it")
        with database() as con:
            self.refused(*self.attempt(con, (*TREE, shell, codex), busy, (*TREE, shell), accept=["working"]), "after this page was drawn")
            result, _ = self.attempt(con, (*TREE, shell, codex, again), busy, (*TREE, shell, codex), accept=["working"])
            self.assertEqual(result["outcome"], "stopped", "Codex was in the question, and starts itself again")

    def test_the_word_claude_protects_what_is_not_the_session_itself(self):
        app = proc(304, 302, "claude.exe", 1, exe="C:\\Program Files\\WindowsApps\\Claude_1\\claude.exe")
        bare, helper = proc(304, 302, "claude.exe", 1, cmd="claude.exe -p x"), proc(304, 302, "claude.exe", 1, cmd="claude.exe --x-mcp-server")
        for extra, held in ((app, True), (bare, True), (helper, False)):
            procs, owned = owned_by((*TREE, extra), [session(ROOT)])
            now = stop.Now(procs, owned)
            for target in (find(owned, "session"), now.part(302)):
                self.assertEqual(stop.LIMITS["never-stop"] in stop.problems(target, now, ["claude"], 900), held, extra["cmd"])

    def test_a_refusal_keeps_what_was_accepted_in_the_log(self):
        rows = (*TREE, proc(304, 302, "msedge.exe", 1, cmd="msedge.exe https://x"))
        with database() as con:
            self.attempt(con, rows, status=("busy", 5), accept=["unsaved"])       # at the last moment
            self.attempt(con, rows, [dict(session(ROOT), status_at_ms=2)], rows, [session(ROOT)], accept=["unsaved"])  # by the checks
            self.attempt(con, rows)
            self.assertEqual(con.execute("SELECT outcome, detail FROM activity").fetchall(),
                             [("refused", "Accepted: unsaved"), ("refused", "Accepted: unsaved"), ("refused", None)])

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
        known = proc(702, 302, "editor.exe", 0.5)  # it was there before, and goes on
        seen = before | {(702, known["start"])}
        self.assertEqual(stop.still_there(before, seen, table(late, older_than_its_parent_number, known, dict(KID))), 1)


BASH = Path(os.environ.get("ProgramFiles", "C:\\Program Files")) / "Git" / "usr" / "bin" / "bash.exe"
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
            result = stop.run(con, ("session", "s1"), stop.identity(owner, stop.Now(procs, owned)), look, lambda sid: ("idle", 1), me=-1, only={root.pid})
            self.assertEqual((result["outcome"], result["problems"]), ("stopped", []))
            self.assertEqual({p.is_running() for p in tree}, {False})
            self.assertEqual({p.is_running() for p in neighbour}, {True})

    def test_a_series_ends_its_trees_and_no_other(self):
        with family() as (first, one_tree), family() as (second, other_tree), family() as (_, neighbour), tempfile.TemporaryDirectory() as folder:
            procs = machine.read_processes()[0]
            files = [{**session(procs[p.pid], sid), "status_at_ms": 1} for p, sid in ((first, "s1"), (second, "s2"))]
            monitor = screen.Monitor(connect=lambda: store.connect(Path(folder) / "monitor.db"), read_sessions=lambda: (files, 0, set()),
                                     me=-1, only={first.pid, second.pid})
            rows, lines = [{"kind": "session", "key": sid} for sid in ("s1", "s2")], []
            page = monitor.page()
            self.assertEqual([set(p["pid"] for p in r["tree"]) for r in sorted(page["rows"], key=lambda r: r["key"]) if r["kind"] == "session" and r["key"] in ("s1", "s2")],
                             [{p.pid for p in tree} for tree in (one_tree, other_tree)])
            monitor.stop_several(monitor.ask_several(page["id"], rows)["question"], rows, lines.append, lambda: False)
            self.assertEqual([(x["outcome"], x["problems"], x["ended"], x["still_there"]) for x in lines if "outcome" in x],
                             [("stopped", [], len(tree), 0) for tree in (one_tree, other_tree)])
            self.assertEqual({p.is_running() for p in one_tree + other_tree}, {False})
            self.assertEqual({p.is_running() for p in neighbour}, {True})

    @unittest.skipUnless(BASH.is_file(), "needs Git for Windows")
    # On a busy PC the list can take longer than its limit, and a reading then rightly goes on without it.
    @mock.patch.object(machine, "BASH_TIMEOUT_S", 30)
    def test_what_git_bash_started_ends_with_its_session(self):
        import psutil
        script = '"$BASH" -c \'"$0" -u -c "$1"; true\' "$0" "$1" & wait'  # Windows loses the inner bash
        root = subprocess.Popen([str(BASH), "-c", script, PYTHON, "import os; print(os.getpid()); " + SLEEPER], stdout=subprocess.PIPE,
                                creationflags=machine.NO_WINDOW)
        started = [psutil.Process(root.pid)]
        try:
            pid = int(root.stdout.readline())
            started.append(psutil.Process(pid))
            for _ in range(50):  # until the process in between has exited
                if root.pid not in owners.ancestry(machine.read_processes()[0], pid):
                    break
                time.sleep(0.1)

            def look():
                procs, now = machine.read_processes()
                names = machine.bash_parents(procs)
                self.assertNotIn(root.pid, owners.ancestry(procs, pid), "Windows does not know who started it")
                owners.adopt(procs, names)
                self.assertIn(root.pid, owners.ancestry(procs, pid))
                return procs, owners.assign(procs, [{**session(procs[root.pid]), "status_at_ms": 1}], now, monitor_pid=-1)[0]
            procs, owned = look()
            owner, = [o for o in owned if o["key"] == "s1"]
            self.assertLessEqual({procs[p]["name"] for p in owner["pids"]}, {"bash.exe", procs[pid]["name"], "conhost.exe"})
            started = [psutil.Process(p) for p in owner["pids"]]
            then = stop.identity(owner, stop.Now(procs, owned))
            self.assertEqual(then["risks"], {"commands"})
            with database() as con:
                result = stop.run(con, ("session", "s1"), then, look, lambda sid: ("idle", 1), me=-1, accept=["commands"], only={root.pid})
            self.assertEqual((result["outcome"], result["problems"]), ("stopped", []))
            self.assertEqual({p.is_running() for p in started}, {False})
        finally:
            for p in started:
                with contextlib.suppress(psutil.Error):
                    p.kill()
            root.wait()
            root.stdout.close()

    def test_a_program_that_starts_its_helper_again_and_the_guard(self):
        import psutil
        again = "import subprocess, sys\nprint('up', flush=True)\nfor _ in range(60): subprocess.run([sys._base_executable, '-c', %r])" % SLEEPER
        root = subprocess.Popen([PYTHON, "-c", again], stdout=subprocess.PIPE, creationflags=machine.NO_WINDOW)
        me = psutil.Process(root.pid)
        try:
            root.stdout.readline()
            for _ in range(50):
                if any(c.name().startswith("python") for c in me.children()):
                    break
                time.sleep(0.1)

            def look():
                procs, now = machine.read_processes()
                return procs, owners.assign(procs, [], now, monitor_pid=-1)[0]
            now = stop.Now(*look())
            row = now.of[root.pid]
            if row["kind"] == "program":  # holds every python.exe of this PC, and the one that runs this test
                self.assertIn(os.getpid(), row["pids"])
                with database() as con:
                    result = stop.run(con, stop.ident(row), stop.identity(row, now), lambda: (now.procs, now.owned), None, me=-1,
                                      accept=["unsaved", "below", "unknown"], only={root.pid}, hold=lambda r: self.fail("nothing may be opened"))
                    self.assertIn("test processes", result["problems"][-1])
            part = now.part(root.pid)
            with database() as con:
                then = stop.identity(part, now)
                result = stop.run(con, stop.ident(part), then, look, lambda root: ("idle", None), me=-1, accept=then["risks"], only={root.pid})
            self.assertEqual((result["outcome"], result["problems"]), ("stopped", []))
            time.sleep(0.3)
            procs, _ = machine.read_processes()
            self.assertEqual(stop.still_there(result["pids"], result["seen"], procs), 0, "it had no time to start another")
        finally:
            for q in [*(me.children(recursive=True) if root.poll() is None else []), me]:
                with contextlib.suppress(psutil.Error):
                    q.kill()
            root.wait()
            root.stdout.close()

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
        self.set_critical(0)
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

    def set_critical(self, value, known=1):
        def answer(handle, critical):
            critical._obj.value = value
            return known
        self.api.IsProcessCritical.side_effect = answer

    def test_a_process_that_windows_needs_is_never_opened_for_ending(self):
        for value, known in ((1, 1), (0, 0)):  # it is critical, or Windows does not say
            self.set_critical(value, known)
            self.api.CloseHandle.reset_mock()
            with self.assertRaisesRegex(machine.StopError, "Windows needs"):
                machine.hold(ROOT)
            self.api.CloseHandle.assert_called_once_with(77)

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


class TheInstalledApp(unittest.TestCase):
    """Nothing of the app can be stopped, as a row or as one process, and nothing else gains that protection."""

    OTHER = (proc(700, 100, "widgets.exe", exe=PAGE), proc(701, 700, "msedgewebview2.exe", exe=PAGE))

    def now(self, *rows, shell=SHELL_EXE):
        procs = table(*rows)
        return stop.Now(procs, owners.assign(procs, [], NOW, monitor_pid=801, shell=shell)[0])

    def test_it_can_never_be_stopped(self):
        now = self.now(*app(), *self.OTHER)
        for pid in range(800, 809):
            for target in (now.of[pid], now.part(pid)):
                self.assertEqual(stop.problems(target, now, [], 801), [stop.LIMITS["monitor"]], pid)
        for pid in (700, 701):
            for target in (now.of[pid], now.part(pid)):
                self.assertEqual(stop.problems(target, now, [], 801), [], pid)

    def stop(self, drawn, then, key, accept=("unsaved",)):
        """Draw one table, confirm one target of it, and find another table at the moment of the stop."""
        target = drawn.part(key[1]) if key[0] == "process" else next(o for o in drawn.owned if stop.ident(o) == key)
        fake = Fake()
        with database() as con:
            result = stop.run(con, stop.ident(target), stop.identity(target, drawn), lambda: (then.procs, then.owned), lambda root: (None, None), 801,
                              accept, hold=fake.hold, uss_of=lambda row: (row["ws"], False))
        return result, fake.ended

    def test_an_engine_that_is_known_as_the_app_only_at_the_stop_goes_on(self):
        # Windows did not give the path of the app when the page was drawn. Its engine was in the row by name then.
        hidden = self.now({**app()[0], "exe": ""}, *app()[1:], *self.OTHER)
        seen, both = self.now(*app(), *self.OTHER), self.now(*app())
        by_name = ("program", "msedgewebview2.exe")
        self.assertEqual(self.stop(hidden, seen, by_name)[1], [701], "only the engine of the other program")
        for key, then in ((by_name, both), (("process", 803), seen), (("process", 800), seen), (("program", "agent-resource-monitor.exe"), seen)):
            result, ended = self.stop(hidden, then, key)
            self.assertEqual((result["outcome"], ended), ("refused", []), key)


if __name__ == "__main__":
    unittest.main()
