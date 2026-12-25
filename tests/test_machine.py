"""The reader. The Live tests read this PC and start one short-lived child of their own."""

import ctypes
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

from agent_resource_monitor import machine as M

from .helpers import SECOND, proc


def output(*rows, **extra):
    base = {"ppid": 1, "name": "A.EXE", "ws": M.MB, "priv": 2 * M.MB, "cpu": 3, "start": 4, "exe": None, "cmd": None}
    return json.dumps({"done": 5, "procs": [{**base, **r} for r in rows], **extra})


class Parsing(unittest.TestCase):

    def test_a_row(self):
        procs, done = M.parse_processes(output({"pid": 7}), own_pid=7)
        self.assertEqual(done, 5)
        self.assertEqual(procs[7], {"pid": 7, "ppid": 1, "name": "a.exe", "start": 4, "ws": 1, "priv": 2, "cpu": 3,
                                    "exe": "", "cmd": ""})

    def test_an_empty_partial_or_broken_table_is_an_error_that_quotes_nothing(self):
        for text in ('{"done": 5, "procs": {}}', '{"done": 5, "procs": []}', output({"pid": 8}), "", "WARNING: x",
                     output({"pid": 7})[:-5], '{"procs": []}', '{"done": 5, "procs": [{"cmd": "HIDDEN"}]}'):
            with self.assertRaises(M.ReadError) as caught:
                M.parse_processes(text, own_pid=7)
            self.assertNotIn("HIDDEN", str(caught.exception))


class GpuRead(unittest.TestCase):

    def test_processes_adapters_and_engines(self):
        data = {"Running Time": {"pid_7_luid_1_eng_0_engtype_3D": 9, "pid_7_luid_2_eng_0_engtype_3D": 4, "pid_8_luid_1_eng_0": 0},
                "Local Usage": {"pid_7_luid_1": M.MB, "pid_7_luid_2": M.MB}, "Dedicated Usage": {"luid_1": 3 * M.MB, "luid_2": M.MB}}
        gpu = M.read_gpu(lambda path: data[path.split("\\")[-1]])
        self.assertTrue(gpu.ok)
        self.assertEqual(gpu.engines, {(7, "luid_1_eng_0_engtype_3D"): 9, (7, "luid_2_eng_0_engtype_3D"): 4})
        self.assertEqual((gpu.process_mb, gpu.adapter_mb), ({7: 2}, 4))

    def test_no_counters_is_not_the_same_as_no_use(self):
        def missing(path):
            raise OSError("no such counter")
        self.assertEqual(M.read_gpu(missing), M.Gpu(ok=False))
        self.assertTrue(M.read_gpu(lambda path: {}).ok)


LIST = """      PID    PPID    PGID     WINPID   TTY         UID    STIME COMMAND
     1201       1    1201      15484  ?         197609   Dec 24 /usr/bin/bash
S    1202    1201    1201       7002  pty0      197609 09:15:02 /c/Program Files/nodejs/node
     1203    1202    1201       7003  ?         197609 09:15:02 <defunct>
"""


class GitBash(unittest.TestCase):
    """The list of Git Bash, without starting anything."""

    FOLDER = "C:\\Program Files\\Git\\usr\\bin"

    def test_a_list(self):
        self.assertEqual(M.parse_bash(LIST), {7002: ("node", 15484, "bash"), 7003: ("<defunct>", 7002, "node")})

    def test_one_odd_line_makes_it_worthless(self):
        header, first, second, _ = LIST.splitlines()
        for text in ("", "\n", first, LIST.replace("WINPID", "PID"), LIST + "ps: unknown", LIST + first, LIST.replace("7002", "x7002"),
                     LIST.replace("     1203    1202", "     1202    1202"), LIST.replace("7003", "7002"), LIST.replace("Dec 24", "24-12"),
                     "\n".join([header, "", second])):
            self.assertEqual(M.parse_bash(text), {}, text)

    def parents(self, text=LIST, started=None, run=None, exe=FOLDER + "\\bash.exe", **names):
        """bash_parents with everything of Windows faked. Gives (parents, the calls that would start a program)."""
        procs = {p: {"pid": p, "name": names.get("p%d" % p, name), "start": start, "exe": exe if p == 15484 else "C:\\x\\node.exe"}
                 for p, name, start in ((15484, "bash.exe", 100_000), (7002, "node.exe", 200_000), (7003, "node.exe", 300_000))}
        now = {p: r["start"] for p, r in procs.items()} | (started or {})
        done = run or {"return_value": subprocess.CompletedProcess([], 0, text.encode(), b"")}
        with mock.patch.object(M, "_program_files", return_value=["C:\\Program Files"]), mock.patch("os.path.isfile", return_value=True), \
                mock.patch.object(M, "_started", side_effect=now.get), mock.patch("subprocess.run", **done) as ran:
            return M.bash_parents(procs), ran

    def test_the_parent_that_windows_lost(self):
        got, ran = self.parents()
        self.assertEqual(got, {7002: 15484}, "and never one for a program that has ended")
        self.assertEqual((ran.call_args.args[0], ran.call_count), ([self.FOLDER.lower() + "\\ps.exe", "-l"], 1))
        kw = ran.call_args.kwargs
        self.assertEqual((set(kw["env"]), kw["creationflags"], kw["cwd"]), ({"SystemRoot", "LC_ALL"}, M.NO_WINDOW, self.FOLDER.lower()))
        self.assertLessEqual(kw["timeout"], M.BASH_TIMEOUT_S)

    def test_a_number_that_belongs_to_another_program_by_now(self):
        for kw in ({"p7002": "excel.exe"}, {"p15484": "excel.exe"}, {"started": {7002: 900_000}}, {"started": {15484: 900_000}}, {"started": {7002: None}}):
            self.assertEqual(self.parents(**kw)[0], {}, kw)

    def test_two_installations_have_a_list_each(self):
        other = LIST.replace("15484", "25484").replace("7002", "8002").replace("7003", "8003")
        procs = {p: {"pid": p, "name": name, "start": p, "exe": "C:\\Program Files\\%s\\usr\\bin\\%s" % (folder, name)} for p, name, folder in (
            (15484, "bash.exe", "Git"), (7002, "node.exe", "Git"), (25484, "bash.exe", "msys64"), (8002, "node.exe", "msys64"))}
        for lists, want in (((LIST, other), {7002: 15484, 8002: 25484}), ((LIST, ""), {7002: 15484}),
                            ((LIST, LIST.replace("15484", "25484")), {})):  # both claim 7002, so neither is believed
            answers = [subprocess.CompletedProcess([], 0, text.encode(), b"") for text in lists]
            with mock.patch.object(M, "_program_files", return_value=["C:\\Program Files"]), mock.patch("os.path.isfile", return_value=True), \
                    mock.patch.object(M, "_started", side_effect=lambda pid: pid), mock.patch("subprocess.run", side_effect=answers) as ran:
                self.assertEqual(M.bash_parents(procs), want)
            self.assertEqual([c.args[0][0] for c in ran.call_args_list], ["c:\\program files\\%s\\usr\\bin\\ps.exe" % f for f in ("git", "msys64")])

    def test_nothing_is_started_from_a_folder_that_others_can_change(self):
        for exe in ("E:\\project\\Git\\usr\\bin\\bash.exe", "C:\\Program Files\\..\\project\\usr\\bin\\bash.exe", "C:\\Program Files Mine\\usr\\bin\\bash.exe",
                    "C:\\Program Files\\Git\\bin\\bash.exe", "usr\\bin\\bash.exe", ""):
            got, ran = self.parents(exe=exe)
            self.assertEqual((got, ran.call_count), ({}, 0), exe)
        self.assertEqual(self.parents(exe="C:\\Program Files\\Git\\bin\\..\\usr\\bin\\bash.exe")[0], {7002: 15484}, "how Windows often gives it")

    def test_whatever_goes_wrong_the_reading_goes_on_without_it(self):
        for run in ({"side_effect": subprocess.TimeoutExpired("x", 2)}, {"side_effect": OSError}, {"side_effect": RuntimeError},
                    {"return_value": subprocess.CompletedProcess([], 1, LIST.encode(), b"")}, {"return_value": subprocess.CompletedProcess([], 0, LIST.encode(), b"odd")},
                    {"return_value": subprocess.CompletedProcess([], 0, b"\xff\xfe", b"")}):
            self.assertEqual(self.parents(run=run)[0], {}, run)

    def test_the_place_of_program_files_does_not_come_from_the_environment(self):
        real = M._program_files()
        self.assertTrue(real and all(os.path.isdir(f) for f in real))
        with mock.patch.dict(os.environ, {"ProgramFiles": "E:\\project", "ProgramFiles(x86)": "E:\\project"}):
            self.assertEqual(M._program_files(), real)

    def test_a_reading_of_the_machine_takes_the_links_in(self):
        rows = {r["pid"]: r for r in (proc(4, 0, "system", 9), proc(10, 4, "bash.exe", 5), proc(11, 999, "timeout.exe", 4))}
        with mock.patch.object(M, "read_processes", return_value=(rows, 5)), mock.patch.object(M, "read_gpu", return_value=M.Gpu()), \
                mock.patch.object(M, "bash_parents", return_value={11: 10}):
            self.assertEqual(M.read().procs[11]["bash_parent"], 10)


@unittest.skipUnless(sys.platform == "win32", "reads Windows")
class Live(unittest.TestCase):

    def test_the_real_query_survives_quotes_and_accents_in_a_command_line(self):
        text = "\u201ccurly\u201d \uff02wide\uff02 \uff3c caf\u00e9 \u65e5\u672c"
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", text])
        try:
            procs, _ = M.read_processes()
            self.assertIn(text, procs[child.pid]["cmd"])
            self.assertEqual(procs[child.pid]["ppid"], os.getpid())
            row = procs[os.getpid()]
            self.assertFalse(M.uss_mb(row)[1], "the start time from the query must match psutil's")
            self.assertTrue(M.uss_mb({**row, "start": row["start"] + 20_000})[1], "a reused number is only estimated")
        finally:
            child.kill()
            child.wait()

    def test_figures_agree_with_psutil(self):
        import psutil
        # Commit 200 MB without touching it, so committed memory and RAM cannot be mistaken for each other.
        alloc = ctypes.WinDLL("kernel32").VirtualAlloc
        alloc.restype, alloc.argtypes = ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong, ctypes.c_ulong]
        self.assertTrue(alloc(None, 200 * M.MB, 0x3000, 0x04))
        end = time.process_time() + 0.5
        while time.process_time() < end:
            pass
        procs, done = M.read_processes()
        me, mine = procs[os.getpid()], psutil.Process()
        used = mine.cpu_times()
        self.assertLess(abs(me["cpu"] / SECOND - used.user - used.system), 1)
        self.assertLess(abs(me["priv"] - mine.memory_info().private / M.MB), 30)
        self.assertGreater(me["priv"] - me["ws"], 100)
        self.assertLess(abs(M.wall_ft() - done), 60 * SECOND)
        self.assertLess(abs(M.uss_mb(me)[0] - mine.memory_full_info().uss / M.MB), 10)
        vm, times = psutil.virtual_memory(), psutil.cpu_times()
        self.assertLess(abs(M.memory_totals()["ram_used"] - (vm.total - vm.available) / M.MB), 4000)
        want = (times.idle + times.system + times.user) * SECOND
        self.assertLess(abs(M.cpu_totals()[1] - want) / want, 0.02)

    def test_totals_and_clocks(self):
        m = M.memory_totals()
        self.assertTrue(0 < m["ram_used"] < m["ram_total"] <= m["commit_limit"])
        self.assertTrue(0 < m["commit_used"] <= m["commit_limit"])
        idle, total = M.cpu_totals()
        self.assertTrue(0 < idle < total)
        first = M.awake_clock()
        self.assertGreaterEqual(M.awake_clock(), first)


class Read(unittest.TestCase):
    """M.read() with the readers faked."""

    def read(self):
        now = 10_000_000 * SECOND
        with mock.patch.object(M, "read_processes",
                               return_value=({4: {"start": 77}}, now - 2 * SECOND)), \
                mock.patch.object(M, "awake_clock", return_value=500 * SECOND), \
                mock.patch.object(M, "wall_ft", return_value=now), \
                mock.patch.object(M, "cpu_totals", return_value=(3, 9)), \
                mock.patch.object(M, "memory_totals", return_value={}), \
                mock.patch.object(M, "read_gpu", return_value=M.Gpu()), \
                mock.patch.object(M, "bash_parents", return_value={}), \
                mock.patch("os.cpu_count", return_value=12):
            return M.read(), now

    def test_clocks_boot_and_totals(self):
        r, now = self.read()
        self.assertEqual((r.wall_ft, r.awake, r.boot, r.idle, r.total, r.cpus),
                         (now - 2 * SECOND, 498 * SECOND, 77, 3, 9, 12))

    def test_adapter_memory_comes_from_the_adapter_counter(self):
        data = {r"\GPU Adapter Memory(*)\Dedicated Usage": {"a": M.MB}}
        self.assertEqual(M.read_gpu(lambda p: data.get(p, {})).adapter_mb, 1)

    def test_the_query_has_a_time_limit(self):
        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("x", 60)) as run:
            with self.assertRaises(M.ReadError):
                M.read_processes()
        self.assertEqual(run.call_args.kwargs["timeout"], 60)

    def test_a_long_error_message_is_cut(self):
        done = subprocess.CompletedProcess([], 1, b"", b"x" * 5000)
        with mock.patch("subprocess.run", return_value=done), self.assertRaises(M.ReadError) as caught:
            M.read_processes()
        self.assertLess(len(str(caught.exception)), 300)

    def test_memory_totals_use_the_current_commit_and_not_the_peak(self):
        class Fake:
            @staticmethod
            def K32GetPerformanceInfo(ref, size):
                info = ref._obj
                info.CommitTotal, info.CommitLimit, info.CommitPeak = 512, 1024, 900
                info.PhysicalTotal, info.PhysicalAvailable, info.PageSize = 768, 256, 4096
                return 1
        with mock.patch.object(M, "_kernel32", Fake):
            self.assertEqual(M.memory_totals(), {"ram_total": 3, "ram_used": 2, "commit_limit": 4, "commit_used": 2})


if __name__ == "__main__":
    unittest.main()
