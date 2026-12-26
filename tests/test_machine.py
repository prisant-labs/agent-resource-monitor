"""The reader. The Live tests read this PC and start one short-lived child of their own."""

import ctypes
import json
import os
import struct
import subprocess
import sys
import time
import threading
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


BASE = 0x7FF000000000  # where Windows wrote the table, as far as its texts say


def entry(pid, name, ppid=1, start=44, user=5, kernel=6, ws=M.MB, priv=2 * M.MB, threads=((5, 6),), at=0, last=False):
    """One process as Windows writes it into its table, `at` bytes from the beginning."""
    text = name.encode("utf-16-le")
    size = 256 + 80 * len(threads) + len(text) + -len(text) % 8
    out = bytearray(size)
    struct.pack_into("<II", out, 0, 0 if last else size, len(threads))
    struct.pack_into("<3q", out, 32, start, user, kernel)
    struct.pack_into("<HH4xQ", out, 56, len(text), len(text), BASE + at + 256 + 80 * len(threads) if text else 0)
    struct.pack_into("<2Q", out, 80, pid, ppid)
    struct.pack_into("<Q", out, 144, ws)
    struct.pack_into("<Q", out, 200, priv)
    for n, thread in enumerate(threads):
        struct.pack_into("<II", out, 256 + 80 * n + 68, *thread)
    out[256 + 80 * len(threads):256 + 80 * len(threads) + len(text)] = text
    return bytes(out)


def table_of(*entries):
    """The bytes of a table. An entry is (pid, name) and what else is not as usual."""
    out = b""
    for n, (pid, name, more) in enumerate(entries):
        out += entry(pid, name, at=len(out), last=n == len(entries) - 1, **more)
    return out


class DirectTable(unittest.TestCase):

    def test_a_row_means_the_same_as_one_from_the_query(self):
        start = 134_000_000_000_000_017
        data = table_of((0, "", {"ppid": 0}), (7, "Caf\u00e9.EXE", {"start": start}))
        procs, starts, asleep = M.parse_table(data, BASE)
        text = output({"pid": 7, "name": "Caf\u00e9.EXE", "cpu": 11, "start": start - 7})
        self.assertEqual(procs[7], M.parse_processes(text, own_pid=7)[0][7])
        self.assertEqual((starts[7], asleep), (start, set()))
        self.assertEqual(procs[0]["name"], "system idle process", "Windows gives it no name")

    def test_only_a_program_that_has_never_run_is_asleep(self):
        suspended, waits = (5, 5), (5, 6)
        data = table_of((1, "a.exe", {"user": 0, "threads": [suspended]}), (2, "b.exe", {"user": 1, "threads": [suspended]}),
                        (3, "c.exe", {"user": 0, "threads": [suspended, waits]}), (4, "d.exe", {"user": 0, "threads": []}))
        self.assertEqual(M.parse_table(data, BASE)[2], {1})

    def test_a_table_that_looks_wrong_is_an_error(self):
        good = table_of((7, "a.exe", {}), (8, "b.exe", {}))
        M.parse_table(good, BASE)
        for data, base in ((b"", BASE), (good[:-150], BASE), (good, BASE + 4096), (good, BASE - 4096),
                           (table_of((7, "a.exe", {}), (7, "a.exe", {})), BASE),  # one number twice
                           (struct.pack("<I", 90) + good[4:], BASE),  # the next one begins inside this one
                           (good[:4] + struct.pack("<I", 9) + good[8:], BASE)):  # more threads than there is room for
            with self.assertRaises((M.ReadError, struct.error)):
                M.parse_table(data, base)


class DirectAsk(unittest.TestCase):

    def ask(self, *statuses, need=100):
        sizes = []

        def call(buffer, size, length):
            sizes.append(size)
            length._obj.value = need
            return statuses[min(len(sizes), len(statuses)) - 1]
        with mock.patch.object(M, "wall_ft", side_effect=range(1, 99)):
            return M._ask(call, 8), sizes

    def test_a_buffer_that_is_too_small_grows_and_the_moment_is_that_of_the_last_call(self):
        (data, _, moment), sizes = self.ask(0xC0000004 - (1 << 32), 0)
        self.assertEqual((len(data), moment, sizes), (100, 2, [8, 112]))

    def test_it_gives_up(self):
        for status in (0xC0000004, 0xC0000022):  # always too small, and refused
            with self.assertRaises(M.ReadError):
                self.ask(status)


class DirectProcess(unittest.TestCase):
    """The path and the command line of one process, with a Windows that answers as told."""

    def read(self, opens=True, start=44, status=0, path="C:\\x\\a.exe", fails=False):
        text = 'a.exe "\u65e5\u672c"\0hidden'.encode("utf-16-le")
        self.rights, self.closed = [], []

        def open_process(rights, inherit, pid):
            self.rights.append(rights)
            return 5 if opens else None

        def times(handle, created, *others):
            created._obj.dwLowDateTime = start
            return 1

        def query(handle, kind, buffer, size, need):
            if fails:
                raise OSError("something nobody thought of")
            struct.pack_into("<H6xQ", buffer, 0, len(text), ctypes.addressof(buffer) + 16)
            buffer[16:16 + len(text)] = text
            need._obj.value = 16 + len(text)
            return status

        def image(handle, flags, buffer, size):
            buffer.value = path
            return bool(path)
        api = mock.Mock(OpenProcess=open_process, GetProcessTimes=times, CloseHandle=self.closed.append, QueryFullProcessImageNameW=image)
        return M._path_and_command(api, mock.Mock(NtQueryInformationProcess=query), 7, 44)

    def test_both_come_through_one_handle_that_can_only_read(self):
        self.assertEqual(self.read(), ("C:\\x\\a.exe", 'a.exe "\u65e5\u672c"'))
        self.assertEqual((self.rights, self.closed), ([0x410], [5]))  # to query, and to read memory, which is never done

    def test_a_process_that_may_not_be_read_has_neither_and_no_lesser_right_is_tried(self):
        self.assertEqual(self.read(opens=False), ("", ""))
        self.assertEqual((self.rights, self.closed), ([0x410], []))

    def test_nothing_comes_from_another_process_or_one_that_is_ending(self):
        for case in ({"start": 45}, {"status": 0xC000010A}):  # a number in use again, even within the same microsecond
            self.assertEqual(self.read(**case), ("", ""))
            self.assertEqual(self.closed, [5])

    def test_a_missing_path_leaves_the_command_line(self):
        self.assertEqual(self.read(path=""), ("", 'a.exe "\u65e5\u672c"'))

    def test_the_handle_is_closed_after_an_error_too(self):
        with self.assertRaises(OSError):
            self.read(fails=True)
        self.assertEqual(self.closed, [5])


class DirectRead(unittest.TestCase):
    """The whole direct reading, and every way back to PowerShell."""

    def setUp(self):
        self.me = os.getpid()
        self.asked = []
        self.data = table_of((0, "", {}), (4, "System", {}), (self.me, "python.exe", {}), (9_000_002, "LSASS.exe", {}),
                             (9_000_001, "new.exe", {"user": 0, "threads": [(5, 5)]}), *((n, "a.exe", {}) for n in range(9_000_003, 9_000_006)))
        for name, value in (("_is_admin", lambda: False), ("query_processes", lambda: "PowerShell"), ("_reader_api", lambda: (None, mock.Mock())),
                            ("_ask", lambda call, size: (self.data, BASE, 77)), ("_path_and_command", self.describe)):
            patch = mock.patch.object(M, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def describe(self, api, nt, pid, start):
        self.asked.append((pid, start))
        return "C:\\x.exe", "x"

    def test_the_direct_table(self):
        procs, done = M.read_processes()
        self.assertEqual((done, len(procs)), (77, 8))
        self.assertEqual(self.asked[:2], [(self.me, 44), (9_000_001, 44)], "Windows itself is not opened")
        self.assertEqual((procs[9_000_002]["exe"], procs[9_000_002]["cmd"]), ("", ""), "and neither is the sign-in")
        self.assertEqual([(procs[p]["exe"], procs[p]["cmd"]) for p in (4, self.me, 9_000_001)],
                         [("", ""), ("C:\\x.exe", "x"), ("", "x")], "a program that has never run has no path")

    def test_powershell_reads_when_the_direct_way_fails_or_looks_odd(self):
        refused, me = M.ReadError("no"), self.me
        for why, patch in {
            "an administrator": {"_is_admin": lambda: True},
            "nobody can say whether it is one": {"_is_admin": mock.Mock(side_effect=OSError)},
            "the table was refused": {"_ask": mock.Mock(side_effect=refused)},
            "a function is missing": {"_reader_api": mock.Mock(side_effect=AttributeError)},
            "an unknown error with one process": {"_path_and_command": mock.Mock(side_effect=OSError)},
            "a broken table": {"_ask": lambda call, size: (self.data[:300], BASE, 77)},
            "this program is missing": {"_ask": lambda call, size: (table_of((4, "System", {})), BASE, 77)},
            "Windows is missing": {"_ask": lambda call, size: (table_of((me, "python.exe", {})), BASE, 77)},
            "not even this program could be read": {"_path_and_command": lambda *a: ("", "")},
            "only this program could be read": {"_path_and_command": lambda api, nt, pid, start: ("C:\\x.exe", "x") if pid == me else ("", "")},
            "no memory figure for this program": {"_ask": lambda call, size: (table_of((4, "System", {}), (me, "python.exe", {"priv": 0})), BASE, 77)},
        }.items():
            with self.subTest(why), mock.patch.multiple(M, **patch):
                failed = []
                self.assertEqual(M.read_processes(failed), "PowerShell")
                self.assertEqual(len(failed), why != "an administrator", "for whom the slow way is meant")
        with mock.patch("ctypes.sizeof", return_value=4):
            self.assertEqual(M.read_processes(), "PowerShell")

    def test_a_drive_that_never_answers(self):
        answers = threading.Event()
        self.addCleanup(answers.set)
        asked = mock.Mock(side_effect=lambda *a: answers.wait(30) and ("C:\\x.exe", "x"))
        with mock.patch.multiple(M, _path_and_command=asked, DIRECT_TIMEOUT_S=0.05):
            for _ in range(3):
                failed = []
                self.assertEqual((M.read_processes(failed), failed), ("PowerShell", ["TimeoutError"]))
            self.assertEqual(asked.call_count, 1, "no second thread waits beside the first one")
            answers.set()
            M._reader.join(5)
        self.assertEqual(M.read_processes()[1], 77, "the direct way works again")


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

    def test_a_folder_name_cannot_forge_a_line(self):
        for odd in "\u2028\u2029\x85\x0b\x0c\x1c\r":
            row = "     1204    1201    1201       7004  ?         197609   Dec 24 /c/a%s     1205    1201    1201       7005  ?         197609   Dec 24 x/tool" % odd
            self.assertNotIn(7005, M.parse_bash(LIST + row + "\n"), repr(odd))
        self.assertIn(7002, M.parse_bash(LIST.replace("\n", "\r\n")))

    def parents(self, text=LIST, started=None, run=None, exe=FOLDER + "\\bash.exe", install="C:\\Program Files\\Git", real=None, **names):
        """bash_parents with everything of Windows faked. Gives (parents, the calls that would start a program)."""
        procs = {p: {"pid": p, "name": names.get("p%d" % p, name), "start": start, "exe": exe if p == 15484 else "C:\\x\\node.exe"}
                 for p, name, start in ((15484, "bash.exe", 100_000), (7002, "node.exe", 200_000), (7003, "node.exe", 300_000))}
        now = {p: r["start"] for p, r in procs.items()} | (started or {})
        done = run or {"return_value": subprocess.CompletedProcess([], 0, text.encode(), b"")}
        entry = {"return_value": (install, 1)} if install else {"side_effect": OSError}
        with mock.patch.object(M, "_program_files", return_value=["C:\\Program Files"]), mock.patch("os.path.isfile", return_value=True), \
                mock.patch("winreg.OpenKey"), mock.patch("winreg.QueryValueEx", **entry), mock.patch("os.path.realpath", side_effect=lambda p: real or p), \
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

    def test_nothing_is_started_from_a_folder_that_others_can_change(self):
        for exe in ("E:\\project\\Git\\usr\\bin\\bash.exe", "C:\\Program Files\\..\\project\\usr\\bin\\bash.exe", "C:\\Program Files Mine\\usr\\bin\\bash.exe",
                    "C:\\Program Files\\Git\\bin\\bash.exe", "usr\\bin\\bash.exe", "C:\\Program Files\\Open to all\\usr\\bin\\bash.exe", ""):
            got, ran = self.parents(exe=exe)
            self.assertEqual((got, ran.call_count), ({}, 0), exe)
        for kw in ({"install": None}, {"install": "E:\\project\\Git", "exe": "E:\\project\\Git\\usr\\bin\\bash.exe"}, {"real": "e:\\project\\usr\\bin"},
                   {"install": "C:\\Program Files\\..\\project", "exe": "C:\\project\\usr\\bin\\bash.exe"}):
            got, ran = self.parents(**kw)
            self.assertEqual((got, ran.call_count), ({}, 0), kw)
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
            for way in (M.query_processes, M.read_directly):
                procs, _ = way()
                self.assertIn(text, procs[child.pid]["cmd"])
                self.assertEqual(procs[child.pid]["ppid"], os.getpid())
                row = procs[os.getpid()]
                self.assertFalse(M.uss_mb(row)[1], "the start time must match psutil's")
                self.assertTrue(M.uss_mb({**row, "start": row["start"] + 20_000})[1], "a reused number is only estimated")
        finally:
            child.kill()
            child.wait()

    def test_both_ways_agree_on_what_this_test_started(self):
        sleeps, suspended = [sys.executable, "-c", "import time; print('up', flush=True); time.sleep(120)", "two  blanks ", ""], 0x4
        runs = subprocess.Popen(sleeps, stdout=subprocess.PIPE)
        never_ran = subprocess.Popen(sleeps, creationflags=suspended)
        try:
            runs.stdout.readline()
            before, asked = M.read_directly()[0], M.query_processes()[0]
            after = M.read_directly()[0]
            for pid in (runs.pid, never_ran.pid, 0, 4):
                for field in ("pid", "ppid", "name", "start", "cmd"):
                    self.assertEqual(before[pid][field], asked[pid][field], field)
                self.assertLessEqual(before[pid]["cpu"], asked[pid]["cpu"])
                self.assertLessEqual(asked[pid]["cpu"], after[pid]["cpu"])
            for field in ("ws", "priv"):
                self.assertLess(abs(before[runs.pid][field] - asked[runs.pid][field]), 5)
            self.assertTrue(os.path.samefile(before[runs.pid]["exe"], asked[runs.pid]["exe"]))
            self.assertEqual((before[never_ran.pid]["exe"], asked[never_ran.pid]["exe"]), ("", ""))
        finally:
            for child in (runs, never_ran):
                child.kill()
                child.wait()
            runs.stdout.close()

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
        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("x", 60)) as run, \
                mock.patch.object(M, "read_directly", side_effect=M.ReadError):
            with self.assertRaises(M.ReadError):
                M.read_processes()
        self.assertEqual(run.call_args.kwargs["timeout"], 60)

    def test_a_long_error_message_is_cut(self):
        done = subprocess.CompletedProcess([], 1, b"", b"x" * 5000)
        with mock.patch("subprocess.run", return_value=done), self.assertRaises(M.ReadError) as caught:
            M.query_processes()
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
