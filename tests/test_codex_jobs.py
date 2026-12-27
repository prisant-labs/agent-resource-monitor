"""The jobs that the Codex plugin wrote down. Every file here is invented, in a folder of the test."""

import _winapi
import contextlib
import datetime
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_resource_monitor import codex_jobs as J
from agent_resource_monitor import machine, screen, store

from .helpers import NOW, database, proc, reading, session, table
from .test_records import take

NOW_MS = machine.ft_to_ms(NOW)
HOUR_MS = 3_600_000
START = NOW_MS - 4 * HOUR_MS
PIPE = "pipe:\\\\.\\pipe\\cxc-CANARYpipe-codex-app-server"
COMMAND = '"C:\\node\\node.exe" "C:\\p\\app-server-broker.mjs" serve --endpoint %s --cwd "E:\\CANARYcwd" --pid-file C:\\t\\broker.pid' % PIPE
ONE, TWO = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
LOST = "33333333-3333-4333-8333-333333333333"


def at(hours_ago):
    return datetime.datetime.fromtimestamp(NOW_MS / 1000 - hours_ago * 3600, datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def job(session_id=ONE, status="completed", created=3.0, changed=2.0, **more):
    return {"id": "task-1", "sessionId": session_id, "status": status, "createdAt": at(created), "updatedAt": at(changed), "title": "CANARYtitle",
            "summary": "CANARYsummary", "logFile": "C:\\CANARYlog", "workspaceRoot": "E:\\CANARYroot", "pid": 1, **more}


class Files(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name) / "state"
        self.base.mkdir()

    def project(self, name="web-0123456789abcdef", jobs=(), pid=300, address=PIPE, written=START + 2000, **more):
        """What the plugin leaves for one project. `jobs` may also be the text of the file."""
        place = self.base / name
        place.mkdir()
        (place / "broker.json").write_text(json.dumps({"pid": pid, "endpoint": address, "logFile": "C:\\CANARYlog", "sessionDir": "C:\\CANARYdir", **more}))
        os.utime(place / "broker.json", (written / 1000, written / 1000))
        (place / "state.json").write_text(jobs if isinstance(jobs, str) else json.dumps({"version": 1, "config": {}, "jobs": list(jobs)}))
        return place

    def read(self, servers=None, **kw):
        return J.read({300: (START, COMMAND)} if servers is None else servers, NOW_MS, self.base, **kw)

    def found(self, **kw):
        return self.read(**kw)[300]


class Reading(Files):

    def test_several_sessions_of_one_server(self):
        self.project(jobs=[job(), job(TWO, "running", 1, 0.5), job(ONE, "failed", 3.5, 3)])
        found = self.found()
        self.assertEqual(found["found"], "linked")
        self.assertEqual([(j["session"], j["status"], NOW_MS - j["changed_ms"]) for j in found["jobs"]],
                         [(TWO, "running", HOUR_MS // 2), (ONE, "completed", 2 * HOUR_MS), (ONE, "failed", 3 * HOUR_MS)])
        self.assertEqual({k for j in found["jobs"] for k in j}, {"session", "status", "created_ms", "changed_ms"})

    def test_the_job_that_started_the_server_counts_and_one_of_an_older_server_does_not(self):
        self.project(jobs=[job(created=4.001, changed=3.9), job(TWO, created=9, changed=8)])
        self.assertEqual([j["session"] for j in self.found()["jobs"]], [ONE])

    def test_a_record_has_to_fit_in_all_three_ways(self):
        for wrong in ({"pid": 301}, {"address": PIPE + "x"}, {"address": None}, {"written": START - 60_000}, {"pid": "300"}, {"pid": True}):
            with self.subTest(wrong):
                place = self.project(jobs=[job()], **wrong)
                self.assertEqual(self.found(), {"found": "no-record", "jobs": []})
                for f in place.iterdir():
                    f.unlink()
                place.rmdir()
        self.project(jobs=[job()])
        for cmd in ("", COMMAND.replace("--endpoint", "--other"), COMMAND + " --endpoint x", "node.exe a.mjs serve --endpoint"):
            self.assertEqual(self.found(servers={300: (START, cmd)})["found"], "no-record", cmd)
        self.assertEqual(self.found(servers={300: (NOW_MS, COMMAND)})["found"], "no-record", "the number was given to a newer process")

    def test_two_records_for_one_server_name_nobody(self):
        self.project("a", jobs=[job()])
        self.project("b", jobs=[job(TWO)])
        self.assertEqual(self.found(), {"found": "unclear", "jobs": []})

    def test_broken_files_name_nobody(self):
        whole = json.dumps({"jobs": [job()]})
        for i, bad in enumerate(("", whole[:-20], "[]", "7", "[" * 100_000, '{"jobs": "' + "x" * J.MAX_BYTES + '"}')):
            with self.subTest(bad[:20]):
                place = self.project("p%d" % i, bad)
                self.assertEqual(self.found(), {"found": "unclear", "jobs": []})
                (place / "broker.json").write_text(bad)
                self.assertEqual(self.found(), {"found": "no-record", "jobs": []})
        self.project("last", jobs="{}")
        self.assertEqual(self.found(), {"found": "linked", "jobs": []})

    def test_odd_jobs_are_left_out_or_unknown(self):
        good = job()
        self.project(jobs=json.dumps({"jobs": [
            None, 5, [], {**good, "updatedAt": None}, {**good, "updatedAt": 12}, {**good, "updatedAt": "yesterday"}, {**good, "updatedAt": "2027-01-15T07:00:00"},
            {**good, "updatedAt": "9" * 5000}, {**good, "updatedAt": at(-48)}, {**good, "sessionId": "<b>", "status": "CANARYstatus"},
            {**good, "sessionId": 5, "status": ["running"]}, {**good, "createdAt": None}]}))
        self.assertEqual([(j["session"], j["status"], j["created_ms"] is None) for j in self.found()["jobs"]],
                         [(None, "unknown", False), (None, "unknown", False), (ONE, "completed", True)])

    def test_no_more_jobs_than_the_plugin_keeps(self):
        self.project(jobs=[job()] * (J.MAX_JOBS + 20))
        self.assertEqual(len(self.found()["jobs"]), J.MAX_JOBS)


class Refusing(Files):

    def test_nothing_is_opened_without_a_server(self):
        with mock.patch.object(J, "os", None), mock.patch.object(J, "paths", None):
            self.assertEqual(J.read({}, NOW_MS), {})

    def test_only_two_files_of_the_project_are_opened(self):
        self.project(jobs=[job()])
        self.project("other", pid=999, jobs=[job(TWO)])
        (self.base / "web-0123456789abcdef" / "jobs").mkdir()
        (self.base / "stray.json").write_text("{}")
        opened = []

        def note(path, *a, **k):
            opened.append(Path(path).relative_to(os.path.realpath(self.base)).as_posix())
            return open(path, *a, **k)
        with mock.patch.object(J, "open", note, create=True):
            self.assertEqual(self.found()["found"], "linked")
        self.assertEqual(sorted(opened), ["other/broker.json", "web-0123456789abcdef/broker.json", "web-0123456789abcdef/state.json"])

    def test_links_are_not_followed(self):
        real = self.project(jobs=[job()])
        outside = self.base.parent / "outside"
        real.rename(outside)
        _winapi.CreateJunction(str(outside), str(self.base / "web"))
        self.assertEqual(self.found()["found"], "no-record", "a project that is a link")
        os.rmdir(self.base / "web")
        outside.rename(real)
        self.assertEqual(self.found()["found"], "linked")
        for depth in (1, 2):  # the folder itself, and one above it
            top = self.base.parent / ("link%d" % depth)
            _winapi.CreateJunction(str(self.base if depth == 1 else self.base.parent), str(top))
            self.addCleanup(os.rmdir, top)
            self.assertEqual(J.read({300: (START, COMMAND)}, NOW_MS, top if depth == 1 else top / "state")[300]["found"], "no-record")

    def test_a_file_that_is_a_link_is_not_opened(self):
        self.project(jobs=[job()])
        lstat = os.lstat

        class Link:
            def __init__(self, s):
                self.st_mode, self.st_dev, self.st_ino, self.st_file_attributes = s.st_mode, s.st_dev, s.st_ino, J.stat.FILE_ATTRIBUTE_REPARSE_POINT
        with mock.patch.object(J.os, "lstat", lambda p: Link(lstat(p)) if str(p).endswith("state.json") else lstat(p)):
            self.assertEqual(self.found()["found"], "unclear")

    def test_a_folder_on_another_computer(self):
        self.project(jobs=[job()])
        with mock.patch.object(J.os.path, "realpath", lambda p, strict=False: "\\\\server\\share\\state"), mock.patch.object(J.os, "scandir", side_effect=AssertionError):
            self.assertEqual(self.found()["found"], "no-record")

    def test_a_file_that_changes_while_it_is_read(self):
        self.project(jobs=[job()])
        sizes = iter(range(10))
        real = os.fstat

        class Grown:
            def __init__(self, s):
                self.st_dev, self.st_ino, self.st_size, self.st_mtime_ns = s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns + next(sizes)
        with mock.patch.object(J.os, "fstat", lambda n: Grown(real(n))):
            self.assertEqual(self.found()["found"], "no-record")

    def test_it_ends_in_time_and_after_so_many_projects(self):
        self.project("zz", jobs=[job()])
        ticks = iter([0.0, *[J.TIME_S + 1] * 9])
        self.assertEqual(self.found(clock=lambda: next(ticks)), {"found": "unclear", "jobs": []})
        self.project("zzz", jobs=[job()], address="another")
        self.assertEqual(self.found()["found"], "linked")
        with mock.patch.object(J, "MAX_FOLDERS", 1):  # it fits, but the other one was not looked at
            self.assertEqual(self.found(), {"found": "unclear", "jobs": []})
        self.assertEqual(J.read({300: (START, COMMAND)}, NOW_MS, self.base / "missing")[300]["found"], "no-record")


CLAUDE = proc(500, 100, "claude.exe", 6)
PLUGIN = [proc(300, 9999, "node.exe", 4, COMMAND), proc(310, 300, "codex.exe", 3.9, "codex.exe app-server")]


class OnThePage(Files):

    def monitor(self, con, read_jobs=None):
        path = con.execute("PRAGMA database_list").fetchone()[2]
        return screen.Monitor(connect=lambda: store.connect(Path(path)), read=lambda: reading(table(CLAUDE, *PLUGIN)), me=-1, only=set(),
                              read_sessions=lambda: ([session(CLAUDE, ONE, title="Catalogue cleanup")], 0, set()), uss_of=lambda row: (1.0, False),
                              **({"read_jobs": read_jobs} if read_jobs else {}))

    def servers(self, page):
        return [s for o in page["combined"]["origins"] for s in o["jobs"] or ()]

    def test_it_is_off_until_a_person_turns_it_on(self):
        with database() as con, mock.patch.object(J, "_plain", side_effect=AssertionError("a file was looked at")) as looked:
            m = self.monitor(con)
            self.assertEqual({o["jobs"] is None for o in m.page()["combined"]["origins"]}, {True})
            take(con, reading(table(CLAUDE, *PLUGIN)))  # the recorder never reads them, whatever the setting says
            store.change_setting(con, "codex_jobs", 1)
            take(con, reading(table(CLAUDE, *PLUGIN), at_s=300))
            looked.assert_not_called()

    def test_names_come_only_from_what_is_known_and_nothing_else_gets_out(self):
        self.project(jobs=[job(), job(TWO, "failed", 3, 2.5), job(LOST, "CANARYstatus", 3, 2.6), *[job(changed=3)] * 9])
        ended = proc(700, 100, "claude.exe", 9)
        logged = []
        with database() as con:
            take(con, reading(table(ended)), [session(ended, TWO, title="Old atlas")])
            store.change_setting(con, "codex_jobs", 1)
            m = self.monitor(con, lambda servers, now: J.read(servers, now, self.base))
            m.log = logged.append
            page = m.page()
            server, = self.servers(page)
            self.assertEqual((server["kind"], server["found"], server["more"]), ("leftover", "linked", 4))
            self.assertEqual([(j["name"], j["folder"], j["live"], j["status"]) for j in server["jobs"][:3]], [
                ("Catalogue cleanup", "E:\\demo", True, "completed"), ("Old atlas", "E:\\demo", False, "failed"), (None, None, False, "unknown")])
            unknown, = [o for o in page["combined"]["origins"] if o["jobs"]]
            self.assertEqual((unknown["procs"], page["combined"]["procs"]), (2, 2), "one server counts once, whoever used it")
            said = json.dumps([page, m.settings(), m.history(1)])
            self.assertNotIn(LOST, said)
            self.assertNotIn("CANARY", said)
            self.assertNotIn("CANARY", "\n".join(con.iterdump()) + str(logged))
            self.assertNotIn(LOST, "\n".join(con.iterdump()))
            store.forget_titles(con, NOW_MS + 1)
            self.assertNotIn("Old atlas", json.dumps(m.page(fresh=True)))

    def test_a_job_changes_nothing_that_can_be_stopped(self):
        self.project(jobs=[job()])
        with database() as con:
            m = self.monitor(con, lambda servers, now: J.read(servers, now, self.base))
            off = m.page()
            before = next(iter(m.drawn.values()))
            store.change_setting(con, "codex_jobs", 1)
            on = m.page(fresh=True)
            self.assertEqual(before, m.drawn[on["id"]])
            self.assertEqual(off["rows"], on["rows"])
            self.assertTrue(self.servers(on))


if __name__ == "__main__":
    unittest.main()
