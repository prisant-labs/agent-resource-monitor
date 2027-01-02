"""The rules of scripts/measure-app.py that need no window: whose process is whose, and what counts as passed."""

import contextlib
import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from .helpers import proc

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "measure-app.py"


def load():
    spec, before = importlib.util.spec_from_file_location("measure_app", SCRIPT), list(sys.path)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = before
    return module


M = load()
RIGHTS = {"calls": ["plugin:app|version refused", "plugin:window|close refused"], "another window is refused": True, "another address is refused": True, "windows": 1}
LOOK = {"after_s": 60, "processes": 1, "mb": 8.0}
ASKED = {"phase": "last", "name": "asked for", "size": 1000, "hosts": {"127.0.0.1": 81}, "names": [], "connected": ["127.0.0.1:62251", "[2603:1020:201:10::10f]:443"]}


def results(**changed):
    """The results of a gate that passes, with parts replaced."""
    closed = {"phase": "last", "name": "closed", "once": [LOOK, LOOK], "five times": [LOOK, LOOK], "rights": RIGHTS}
    gate = [{"phase": "last", "name": "gate", "state": s, "seen": True, "mb": [150.0, 160.0]} for s in ("overview", "processes") for _ in range(3)]
    return [*gate, {**closed, **changed.get("closed", {})}, {**ASKED, **changed.get("asked", {})}]


class Verdict(unittest.TestCase):

    def fails(self, found):
        return [name for name, (_, holds) in M.verdict(found, "last").items() if not holds]

    def test_a_good_gate_passes(self):
        self.assertEqual(self.fails(results()), [])

    def test_something_that_the_page_could_do_fails_it(self):
        for change in ({"calls": ['plugin:app|version ANSWERED "1"']}, {"calls": ["plugin:app|version refused", "plugin:window|close no answer"]}, {"calls": []},
                       {"another window is refused": False}, {"another address is refused": False}, {"windows": 2}):
            self.assertEqual(self.fails(results(closed={"rights": {**RIGHTS, **change}})), ["rights of the page"], change)
        self.assertEqual(self.fails(results(closed={"rights": None})), ["rights of the page"])

    def test_the_log_of_the_engine_counts(self):
        for change in ({"hosts": {"127.0.0.1": 1, "edge.example.com": 1}}, {"names": ["wpad"]}, {"connected": ["192.0.2.7:443"]}, {"connected": ["[2001:db8::1]:443"]}, {"connected": ["192.0.2.7"]}, {"size": 0}):
            self.assertEqual(self.fails(results(asked=change)), ["the engine's log"], change)
        self.assertEqual(self.fails(results(asked={"connected": ["[::1]:80", "127.0.0.1"]})), [])

    def test_what_was_not_measured_fails_it(self):
        self.assertEqual(self.fails([r for r in results() if r["name"] != "asked for"]), ["the engine's log"])
        self.assertEqual(self.fails([r for r in results() if r["name"] != "closed"]), ["closed", "rights of the page"])
        self.assertEqual(self.fails([r if r["name"] != "gate" else {**r, "seen": False} for r in results()]), ["overview", "processes"])

    def test_the_short_gate_needs_every_check_too(self):
        def short(found):
            return [name for name, (_, holds) in M.verdict([{**r, "phase": "short"} for r in found], "short").items() if not holds]
        once = results()[2:4] + results()[6:]  # one window of each page
        self.assertEqual(short(once), [])
        self.assertEqual(short(once[2:]), ["overview", "processes"])
        self.assertEqual(short([{**r, "mb": [301.0]} if r["name"] == "gate" else r for r in once]), ["overview", "processes"])
        self.assertEqual({job[0] for job in M.jobs_of("short")}, {"closed", "asked for", "gate"})

    def test_the_program_ends_with_an_error(self):
        for found, code in ((results(), 0), (results(asked={"names": ["wpad"]}), 1)):
            with tempfile.TemporaryDirectory() as folder, mock.patch.object(M, "report", lambda *_, found=found: found), \
                    mock.patch.object(sys, "argv", ["x", "report", "--work", folder]), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(M.main(), code)


class WhatItStarts(unittest.TestCase):

    def test_only_the_test_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, may in (("agent-resource-monitor-test.exe", True), ("Agent-Resource-Monitor-Test.EXE", True), ("agent-resource-monitor.exe", False), ("other.exe", False)):
                file = Path(folder) / name
                file.write_bytes(b"")
                self.assertEqual(M.is_test_copy(file), may, name)
                file.unlink()
                self.assertFalse(M.is_test_copy(file), "it has to be there")

    def test_the_times_of_the_gate_are_fixed(self):
        for phase in ("last", "first", "alone"):
            with mock.patch.object(sys, "argv", ["x", "gate", "--work", "w", "--phase", phase, "--seconds", "1"]), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                M.main()
        self.assertEqual(M.AT_S, (20, 40, 60))

    def test_two_measurements_at_once_have_names_of_their_own(self):
        self.assertNotEqual(load().JOB, M.JOB)


class WhoseEngine(unittest.TestCase):

    def test_the_folder_counts_as_a_whole(self):
        folder = Path("E:\\Work\\last\\1")
        for cmd, mine in ((r'x --user-data-dir="E:\Work\last\1\window\EBWebView" --type=renderer', True), (r"x --user-data-dir=e:\work\last\1\window", True),
                          (r'x --user-data-dir="E:\Work\last\10\window\EBWebView"', False), (r'x --user-data-dir="E:\Work\last\1\..\2\window"', False),
                          (r'x --note="E:\Work\last\1\window"', False), (r"x E:\Work\last\1\window", False), ("x", False)):
            self.assertEqual(M.has_its_data_in(proc(5, 4, "msedgewebview2.exe", cmd=cmd), folder), mine, cmd)
        self.assertFalse(M.has_its_data_in(proc(5, 4, "msedge.exe", cmd=r"x --user-data-dir=E:\Work\last\1\window"), folder))

    def test_the_port_has_to_belong_to_the_app(self):
        import psutil
        run = object.__new__(M.Run)
        run.port, run.folder, run.app = 5000, Path("E:\\Work\\1"), mock.Mock(pid=800)
        run.watch = mock.Mock(procs={800: proc(800, 1, "agent-resource-monitor-test.exe"), 803: proc(803, 800, "msedgewebview2.exe"), 900: proc(900, 1, "other.exe")})

        def listener(pid, port=5000, status=psutil.CONN_LISTEN):
            return mock.Mock(pid=pid, status=status, laddr=mock.Mock(port=port))
        for found, mine in (([listener(803)], True), ([listener(900)], False), ([listener(803), listener(900)], False), ([], False), ([listener(803, 5001)], False),
                            ([listener(803, status=psutil.CONN_ESTABLISHED)], False)):
            with mock.patch.object(psutil, "net_connections", lambda kind, found=found: found):
                self.assertEqual(run.answers(), mine)


if __name__ == "__main__":
    unittest.main()
