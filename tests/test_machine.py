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

from .helpers import SECOND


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
