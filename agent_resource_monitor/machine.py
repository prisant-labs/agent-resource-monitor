"""Reads this PC, shows a notification, opens File Explorer for places.py only and, for stop.py only, ends a process.

The process table comes from one call to Windows and a short look at each process, which takes
about 0.2 seconds for 1,900 processes. When that fails, one CIM query through PowerShell gives the same table in seconds.
psutil would read each process on its own, which took about three minutes.
"""

import ctypes
import ctypes.wintypes
import json
import os
import re
import struct
import subprocess
import threading
import time
import uuid
import winreg
from dataclasses import dataclass, field
from xml.sax.saxutils import escape

from . import fileinfo, paths
from .owners import SAME_START, adopt

MB = 1024 * 1024
FILETIME_EPOCH_S = 11644473600
QUERY_TIMEOUT_S = 60
DIRECT_TIMEOUT_S = 20
FEWEST_READABLE = 5
NOTIFY_TIMEOUT_S = 20
BASH_TIMEOUT_S = 2
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# PowerShell 5.1 writes redirected output in the console's old code page. That turns a curly
# quote in any command line into a plain one and breaks the JSON, hence the first line.
# Done is the moment the query returned, before the slower conversion to JSON.
PS_QUERY = r"""
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
$ErrorActionPreference = 'Stop'
$rows = Get-CimInstance Win32_Process -Property ProcessId, ParentProcessId, Name, WorkingSetSize, PrivatePageCount, KernelModeTime, UserModeTime, CreationDate, ExecutablePath, CommandLine
$done = [DateTime]::UtcNow.ToFileTimeUtc()
$procs = foreach ($p in $rows) {
  [pscustomobject]@{
    pid = $p.ProcessId; ppid = $p.ParentProcessId; name = $p.Name; ws = $p.WorkingSetSize
    priv = $p.PrivatePageCount; cpu = $p.KernelModeTime + $p.UserModeTime
    start = $(if ($p.CreationDate) { $p.CreationDate.ToFileTimeUtc() } else { 0 })
    exe = $p.ExecutablePath; cmd = $p.CommandLine
  }
}
[pscustomobject]@{ done = $done; procs = @($procs) } | ConvertTo-Json -Compress -Depth 3
"""


# The text arrives in an environment variable and never becomes part of the script. Windows
# only shows notifications from a registered app. That is the installed copy, whose setup file registers its
# identifier. From a project folder they appear under PowerShell's name.
# The tag makes a later warning replace the earlier one.
PS_NOTIFY = r"""
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
$ErrorActionPreference = 'Stop'
$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$null = [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml($env:AGENT_RESOURCE_MONITOR_TOAST)
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
$toast.Tag = 'memory'
$toast.Group = 'agent-resource-monitor'
$powershell = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
$app = if ($env:AGENT_RESOURCE_MONITOR_APP) { $env:AGENT_RESOURCE_MONITOR_APP } else { $powershell }
$setting = $null
try {
  $notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app)
  $setting = "$($notifier.Setting)"
} catch { if ($app -eq $powershell) { throw } }
if (-not $setting) {  # Windows does not know the name, for example without the entry in the Start menu
  $notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($powershell)
  $setting = "$($notifier.Setting)"
}
$notifier.Show($toast)
$setting
"""


class ReadError(Exception):
    """The machine could not be read, so there is no sample to store."""


class NotifyError(Exception):
    """A notification could not be shown this time."""


class NotificationsOff(NotifyError):
    """Windows is set not to show it, so trying again is no use."""


@dataclass
class Gpu:
    """ok is False when the counters could not be read, which is not the same as no use."""
    ok: bool = False
    engines: dict = field(default_factory=dict)    # {(pid, engine): cumulative 100 ns}
    process_mb: dict = field(default_factory=dict)  # {pid: MB}
    adapter_mb: float | None = None


@dataclass
class Reading:
    """Everything one run reads from the machine."""
    procs: dict
    wall_ft: int      # when the process table was read
    awake: int        # the awake clock at that same moment, 100 ns
    boot: int         # start time of PID 4, which identifies the boot
    idle: int         # machine idle and total CPU time, read together, 100 ns
    total: int
    cpus: int
    memory: dict
    gpu: Gpu
    not_direct: str = ""  # the kind of error that made PowerShell read the process table


@dataclass
class Totals:
    """What can be read in microseconds, however busy the PC is."""
    at_ms: int
    wall_ft: int
    awake: int
    boot_ms: int      # moves with the wall clock, so compare it loosely
    idle: int
    total: int
    memory: dict


# ---------- clocks and totals ----------

def _kernel32():
    return ctypes.WinDLL("kernel32", use_last_error=True)


def wall_ft():
    """Now, as a Windows FILETIME."""
    return time.time_ns() // 100 + FILETIME_EPOCH_S * 10_000_000


def ft_to_ms(ft):
    return ft // 10_000 - FILETIME_EPOCH_S * 1000


def awake_clock():
    """Time since boot that does not advance while the PC sleeps, in 100 ns units."""
    value = ctypes.c_ulonglong()
    if not _kernel32().QueryUnbiasedInterruptTime(ctypes.byref(value)):
        raise ReadError("QueryUnbiasedInterruptTime failed")
    return value.value


def cpu_totals():
    """(idle, total) CPU time of all processors together, in 100 ns units."""
    idle, kernel, user = (ctypes.c_ulonglong() for _ in range(3))
    if not _kernel32().GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        raise ReadError("GetSystemTimes failed")
    return idle.value, kernel.value + user.value  # kernel time already includes idle time


class _PerformanceInformation(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_ulong)] + [(n, ctypes.c_size_t) for n in (
        "CommitTotal", "CommitLimit", "CommitPeak", "PhysicalTotal", "PhysicalAvailable",
        "SystemCache", "KernelTotal", "KernelPaged", "KernelNonpaged", "PageSize")] + [
        (n, ctypes.c_ulong) for n in ("HandleCount", "ProcessCount", "ThreadCount")]


def memory_totals():
    """RAM and committed memory of the whole machine, in MB. Costs microseconds."""
    info = _PerformanceInformation()
    info.cb = ctypes.sizeof(info)
    if not _kernel32().K32GetPerformanceInfo(ctypes.byref(info), info.cb):
        raise ReadError("GetPerformanceInfo failed")

    def mb(pages):
        return pages * info.PageSize / MB
    return {
        "ram_total": mb(info.PhysicalTotal), "ram_used": mb(info.PhysicalTotal - info.PhysicalAvailable),
        "commit_limit": mb(info.CommitLimit), "commit_used": mb(info.CommitTotal),
    }


def totals():
    kernel = _kernel32()
    kernel.GetTickCount64.restype = ctypes.c_ulonglong
    now, idle_total = wall_ft(), cpu_totals()
    return Totals(ft_to_ms(now), now, awake_clock(), ft_to_ms(now) - kernel.GetTickCount64(), *idle_total, memory_totals())


def leave_low_priority():
    """Work at normal priority, and so does what this process starts.

    Below normal, a program gets no processor time at all while others use every thread. This
    cannot help a process that gets none before its first line, so the task starts at normal too.
    """
    kernel = _kernel32()
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    kernel.GetPriorityClass.argtypes = [ctypes.c_void_p]
    kernel.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    normal, idle, below_normal = 0x20, 0x40, 0x4000
    if kernel.GetPriorityClass(kernel.GetCurrentProcess()) in (idle, below_normal):
        kernel.SetPriorityClass(kernel.GetCurrentProcess(), normal)


# ---------- processes ----------

def parse_processes(text, own_pid):
    """(procs, done) from the query's output. Raises ReadError unless it is a full table."""
    try:
        data = json.loads(text.lstrip("\ufeff"))
        done = int(data["done"])
        procs = {}
        for r in data["procs"]:
            pid = int(r["pid"])
            procs[pid] = {
                "pid": pid, "ppid": int(r["ppid"] or 0), "name": (r["name"] or "").lower(),
                "start": int(r["start"] or 0), "ws": (r["ws"] or 0) / MB, "priv": (r["priv"] or 0) / MB,
                "cpu": int(r["cpu"] or 0), "exe": r["exe"] or "", "cmd": r["cmd"] or "",
            }
    except (ValueError, KeyError, TypeError) as e:
        # The message must not quote the output, which holds command lines.
        raise ReadError("the process query returned something unreadable (%s)" % type(e).__name__) from None
    if own_pid not in procs:
        raise ReadError("the process query returned an incomplete table (%d rows)" % len(procs))
    return procs, done


def _powershell(script, what, timeout, error, env=None):
    """What a script printed. Raises `error` when it fails or takes too long."""
    powershell = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                              "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    try:
        run = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-Command", script], stdin=subprocess.DEVNULL,
            capture_output=True, timeout=timeout, creationflags=NO_WINDOW, env=env)
    except subprocess.TimeoutExpired:
        raise error("%s took longer than %d seconds" % (what, timeout)) from None
    except OSError as e:
        raise error("PowerShell could not start: %s" % e) from None
    if run.returncode != 0:
        first = run.stderr.decode("utf-8", "replace").strip().splitlines()[:1]
        raise error("%s failed: %s" % (what, first[0][:200] if first else "no message"))
    return run.stdout.decode("utf-8", "replace")


def query_processes():
    """(procs, done) from PowerShell. It takes seconds, and is there for when the direct way fails."""
    return parse_processes(_powershell(PS_QUERY, "the process query", QUERY_TIMEOUT_S, ReadError), os.getpid())


# Where the fields are in Windows' SYSTEM_PROCESS_INFORMATION and in the SYSTEM_THREAD_INFORMATION
# records that follow it, for 64 bit. The query gives the same figures, only its times are cut.
_NEXT_AND_THREADS, _TIMES, _NAME, _NUMBERS, _WORKING_SET, _PRIVATE, _THREADS = 0, 32, 56, 80, 144, 200, 256
_THREAD_SIZE, _THREAD_STATE = 80, 68
_SUSPENDED = (5, 5)  # it waits, and the reason is that it is suspended


def _text(data, base, at):
    """The text of a UNICODE_STRING inside `data`, which was at the address `base`."""
    length, address = struct.unpack_from("<H6xQ", data, at)
    begin = address - base
    if length and not 0 <= begin <= len(data) - length:
        raise ReadError("a text lies outside of what Windows returned")
    return data[begin:begin + length].decode("utf-16-le", "replace") if length else ""


def parse_table(data, base):
    """(procs, starts, asleep) from the bytes of Windows' process table, which was at the address `base`.

    The rows have no path and no command line yet. starts: {pid: start time, not cut}. asleep: the
    processes that are suspended and have used no measurable time, such as one that has never run.
    """
    procs, starts, asleep, at, more = {}, {}, set(), 0, True
    while more:
        more, threads = struct.unpack_from("<II", data, at + _NEXT_AND_THREADS)
        start, user, kernel = struct.unpack_from("<3q", data, at + _TIMES)
        pid, ppid = struct.unpack_from("<2Q", data, at + _NUMBERS)
        (ws,), (priv,) = struct.unpack_from("<Q", data, at + _WORKING_SET), struct.unpack_from("<Q", data, at + _PRIVATE)
        if pid in procs or _THREADS + threads * _THREAD_SIZE > (more or len(data) - at):
            raise ReadError("the process table does not look as expected")
        procs[pid] = {
            "pid": pid, "ppid": ppid, "name": _text(data, base, at + _NAME).lower() if pid else "system idle process",
            "start": start // 10 * 10,  # cut to microseconds like in the query, because rows are matched across both ways
            "ws": ws / MB, "priv": priv / MB, "cpu": kernel + user, "exe": "", "cmd": "",
        }
        starts[pid] = start
        if threads and not user and all(
                struct.unpack_from("<II", data, at + _THREADS + n * _THREAD_SIZE + _THREAD_STATE) == _SUSPENDED for n in range(threads)):
            asleep.add(pid)
        at += more
    return procs, starts, asleep


def _ask(call, size):
    """What an Nt function wrote into a buffer that is large enough: (bytes, their address, the moment of the call)."""
    too_small = (0xC0000004, 0xC0000023, 0x80000005)
    for _ in range(5):
        buffer, need, moment = ctypes.create_string_buffer(size), ctypes.c_ulong(), wall_ft()
        status = call(buffer, size, ctypes.byref(need)) & 0xFFFFFFFF
        if status == 0:
            return buffer.raw[:need.value], ctypes.addressof(buffer), moment
        if status not in too_small:
            break
        size = need.value + need.value // 8  # more processes may start before the next try
    raise ReadError("Windows refused (status %08X)" % status)


def _reader_api():
    from ctypes import wintypes as w
    api, nt = _process_api(), ctypes.WinDLL("ntdll")
    api.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
    nt.NtQuerySystemInformation.argtypes = [ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p]
    nt.NtQueryInformationProcess.argtypes = [w.HANDLE, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p]
    return api, nt


def _path_and_command(api, nt, pid, start):
    """(exe, cmd) of the process with this number and exact start time. Both are empty when it may not be read.

    Less than these two rights would show the path of many programs of Windows and of other users.
    The query gives none for them, and stop.py protects what has no path, so this must not either.
    Windows itself looks up the command line. Nothing here reads memory, although one right allows it.
    """
    query, read_memory, command_line = 0x400, 0x10, 60
    handle = api.OpenProcess(query | read_memory, False, pid)
    if not handle:
        return "", ""
    held = Held(handle, api)
    try:
        if held.start() != start:
            return "", ""  # the number belongs to another process by now
        data, base, _ = _ask(lambda *out: nt.NtQueryInformationProcess(handle, command_line, *out), 2048)
        size = ctypes.wintypes.DWORD(32768)
        path = ctypes.create_unicode_buffer(size.value)
        found = api.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size))
        return path.value if found else "", _text(data, base, 0).split("\0")[0]
    except (StopError, ReadError):  # it is ending
        return "", ""
    finally:
        held.close()


def _is_admin():
    return bool(ctypes.WinDLL("shell32").IsUserAnAdmin())


def read_directly():
    """(procs, done) from Windows itself. Raises when anything about the answer is odd."""
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        raise ReadError("the process table is only known for 64 bit")
    api, nt = _reader_api()
    process_table = 5
    # Done is the moment before the call. A process that is missing in the table then started later.
    data, base, done = _ask(lambda *out: nt.NtQuerySystemInformation(process_table, *out), 4 * MB)
    procs, starts, asleep = parse_table(data, base)
    for pid, row in procs.items():
        # Windows refuses lsass.exe, which holds the secrets of the sign-in, and security software may report the attempt.
        if pid not in (0, 4) and row["name"] != "lsass.exe":
            row["exe"], row["cmd"] = _path_and_command(api, nt, pid, starts[pid])
    for pid in asleep:
        procs[pid]["exe"] = ""  # the query has none before a program has run, see _path_and_command
    if sum(1 for row in procs.values() if row["cmd"]) < FEWEST_READABLE:
        raise ReadError("hardly any process could be read")
    me = procs.get(os.getpid())
    if 4 not in procs or not me or not all(me[f] for f in ("ppid", "name", "ws", "priv", "exe", "cmd")):
        raise ReadError("the process table is incomplete (%d rows)" % len(procs))
    return procs, done


_reader = None  # the thread of the last direct reading


def _within(seconds):
    """read_directly, but not for longer than this.

    To give a path, Windows asks the drive that the program is on. If that never answers, the thread
    stays behind, and no other one is started as long as it waits.
    """
    global _reader
    if _reader is not None and _reader.is_alive():
        raise TimeoutError
    out = []

    def work():
        try:
            out.append((read_directly(), None))
        except Exception as e:
            out.append((None, e))
    _reader = threading.Thread(target=work, daemon=True)
    _reader.start()
    _reader.join(seconds)
    if not out:
        raise TimeoutError
    result, error = out[0]
    if error is not None:
        raise error
    return result


def read_processes(failed=None):
    """(procs, done): every process of this PC, and the moment when the table was read.

    failed: a list that takes the kind of error when the direct way did not work.
    """
    try:
        if not _is_admin():  # for an administrator, nobody has compared what the two ways may see
            return _within(DIRECT_TIMEOUT_S)
    except Exception as e:  # a table that takes seconds is better than none
        if failed is not None:
            failed.append(type(e).__name__)
    return query_processes()


# ---------- for the short recording ----------

_TRANSFERS = 232  # bytes read and written since the start, of files, pipes and the network together


def parse_activity(data, base):
    """{pid: (start, processor time, bytes read, bytes written, parent, name)} from the bytes of the process table."""
    out, at, more = {}, 0, True
    while more:
        more, threads = struct.unpack_from("<II", data, at + _NEXT_AND_THREADS)
        start, user, kernel = struct.unpack_from("<3q", data, at + _TIMES)
        pid, ppid = struct.unpack_from("<2Q", data, at + _NUMBERS)
        if pid in out or _THREADS + threads * _THREAD_SIZE > (more or len(data) - at):
            raise ReadError("the process table does not look as expected")
        out[pid] = (start // 10 * 10, kernel + user, *struct.unpack_from("<2Q", data, at + _TRANSFERS), ppid,
                    _text(data, base, at + _NAME).lower() if pid else "system idle process")
        at += more
    return out


def activity():
    """What every process has used since it started, in one call to Windows. No process is opened."""
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        raise ReadError("the process table is only known for 64 bit")
    nt = ctypes.WinDLL("ntdll")
    nt.NtQuerySystemInformation.argtypes = [ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p]
    data, base, _ = _ask(lambda *out: nt.NtQuerySystemInformation(5, *out), 4 * MB)
    return parse_activity(data, base)


class Rates:
    """Paging and the physical disks, as averages that Windows makes between two calls of `read`.

    A counter that this PC does not have or does not give is None, which is not the same as 0.
    """
    SINGLE = {"pages_in": r"\Memory\Pages Input/sec", "pages_out": r"\Memory\Pages Output/sec"}
    DISKS = {"read": r"\PhysicalDisk(*)\Disk Read Bytes/sec", "write": r"\PhysicalDisk(*)\Disk Write Bytes/sec",
             "transfers": r"\PhysicalDisk(*)\Disk Transfers/sec", "seconds": r"\PhysicalDisk(*)\Avg. Disk sec/Transfer"}

    def __init__(self):
        self.query, self.counters = None, {}
        try:
            import win32pdh
            self.pdh, self.query = win32pdh, win32pdh.OpenQuery()
        except Exception:  # no pywin32 or no counters: the rest is still worth having
            return
        for name, path in {**self.SINGLE, **self.DISKS}.items():
            try:
                self.counters[name] = win32pdh.AddEnglishCounter(self.query, path)
            except win32pdh.error:
                pass

    def read(self):
        """{pages_in, pages_out: per second, disks: {name: {read, write: bytes per second, transfers, seconds}}}"""
        out = {**dict.fromkeys(self.SINGLE), "disks": {}}
        if self.query is None:
            return out
        try:
            self.pdh.CollectQueryData(self.query)
        except self.pdh.error:
            return out
        for name, counter in self.counters.items():
            try:
                if name in self.SINGLE:
                    out[name] = self.pdh.GetFormattedCounterValue(counter, self.pdh.PDH_FMT_DOUBLE)[1]
                else:
                    for disk, value in self.pdh.GetFormattedCounterArray(counter, self.pdh.PDH_FMT_DOUBLE).items():
                        out["disks"].setdefault(disk, {})[name] = value
            except self.pdh.error:
                pass  # the first call has nothing to compare with
        return out

    def close(self):
        if self.query is not None:
            self.pdh.CloseQuery(self.query)
            self.query = None


# ---------- GPU ----------

PDH_NO_DATA = 0x800007D5


def _counter(path):
    """One read of a wildcard counter as {instance: integer}. Raises when it does not exist."""
    import win32pdh
    query = win32pdh.OpenQuery()
    try:
        counter = win32pdh.AddEnglishCounter(query, path)
        try:
            win32pdh.CollectQueryData(query)
            return win32pdh.GetFormattedCounterArray(counter, win32pdh.PDH_FMT_LARGE)
        except win32pdh.error as e:
            if (e.winerror & 0xFFFFFFFF) == PDH_NO_DATA:
                return {}  # the counter exists and nothing is using the GPU
            raise
    finally:
        win32pdh.CloseQuery(query)


def read_gpu(counter=_counter):
    """GPU time and memory by process. A PC without these counters gives ok=False.

    Running Time is cumulative, so two runs give an average over the whole interval.
    Local Usage is memory the process holds now. Dedicated Usage is not used per process,
    because it can report gigabytes for a process that has released them.
    """
    gpu = Gpu()
    try:
        for name, value in counter(r"\GPU Engine(*)\Running Time").items():
            m = re.match(r"pid_(\d+)_(.+)", name)
            if m and value > 0:
                gpu.engines[int(m.group(1)), m.group(2)] = value
        for name, value in counter(r"\GPU Process Memory(*)\Local Usage").items():
            m = re.match(r"pid_(\d+)_", name)
            if m:
                pid = int(m.group(1))
                gpu.process_mb[pid] = gpu.process_mb.get(pid, 0.0) + value / MB
        gpu.adapter_mb = sum(counter(r"\GPU Adapter Memory(*)\Dedicated Usage").values()) / MB
        gpu.ok = True
    except Exception:  # no driver, no counters, no pywin32: the sample is still worth having
        return Gpu()
    return gpu


# ---------- memory that stopping would free ----------

def uss_mb(row):
    """(MB, estimated): the memory freed if this process exits.

    Falls back to 70 percent of its working set when it exited or cannot be read.
    """
    try:
        import psutil
        proc = psutil.Process(row["pid"])
        start = round((proc.create_time() + FILETIME_EPOCH_S) * 10_000_000)
        if abs(start - row["start"]) <= SAME_START:
            read = getattr(proc, "memory_footprint", None) or proc.memory_full_info
            return read().uss / MB, False
    except Exception:  # psutil.Error, OSError, ImportError
        pass
    return row["ws"] * 0.7, True


# ---------- notifications ----------

def notify(title, text):
    """Show a Windows notification. Raises NotifyError when Windows did not take it."""
    # XML has no way to write most control characters, not even escaped.
    lines = ["".join(c for c in s if c.isprintable()) for s in (title, text)]
    toast = '<toast><visual><binding template="ToastGeneric">%s</binding></visual></toast>' % "".join(
        "<text>%s</text>" % escape(line) for line in lines)
    setting = _powershell(PS_NOTIFY, "the notification", NOTIFY_TIMEOUT_S, NotifyError,
                          env={**os.environ, "AGENT_RESOURCE_MONITOR_TOAST": toast,
                               "AGENT_RESOURCE_MONITOR_APP": (paths.installed() or {}).get("identifier", "")}).strip()
    if setting != "Enabled":
        raise NotificationsOff("Windows has notifications turned off (%s)" % (setting[:100] or "no answer"))


# ---------- folders and program files ----------

def drive_sort(letter):
    """What a drive letter stands for: "fixed", "network" or "other".

    Windows keeps the meaning of each letter in a list of its own, so the first question asks no drive. A drive
    of this PC stands there as one device. A network place has the path to it behind that, and a letter that
    stands for a folder names no device. That folder could lead through a link, so such a letter is "other".
    """
    kernel, meaning = _kernel32(), ctypes.create_unicode_buffer(1024)
    kernel.QueryDosDeviceW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_ulong]
    kernel.GetDriveTypeW.argtypes = [ctypes.c_wchar_p]
    if not kernel.QueryDosDeviceW(letter + ":", meaning, len(meaning)):
        return "other"
    if not re.fullmatch(r"\\Device\\[^\\]+", meaning.value):
        return "network" if re.match(r"\\Device\\|\\\?\?\\UNC\\", meaning.value, re.I) else "other"
    return {3: "fixed", 4: "network"}.get(kernel.GetDriveTypeW(letter + ":\\"), "other")


def file_description(path):
    """The FileDescription of a program file, as it stands there, or None. places.py has to check the path first.

    It opens this file and no other. Windows' own function also opens a language file, which nobody checked.
    """
    with open(path, "rb") as f:
        return fileinfo.description(f)


def start_explorer(path, select=False):
    """Open a folder in File Explorer, or select a file in its folder. places.py has to check the path first.

    File Explorer reads its command line itself and takes a comma for the end of a word. In quotation marks a
    path stays whole, and no path that passes the checks holds one. No shell, and nothing that could start the file.
    """
    folder = ctypes.create_unicode_buffer(260)
    if not 0 < _kernel32().GetSystemWindowsDirectoryW(folder, len(folder)) < len(folder):
        raise OSError("Windows did not name its folder")
    program = os.path.join(folder.value, "explorer.exe")
    run = subprocess.Popen('"%s" %s"%s"' % (program, "/select," if select else "", path), executable=program, cwd=folder.value,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # It hands over to the File Explorer that runs already and ends with 1 when that worked, so its answer says nothing.
    threading.Thread(target=run.wait, daemon=True).start()


# ---------- ending a process ----------

class StopError(Exception):
    """A process may not or could not be ended. The text is for the person who asked."""


def _process_api():
    from ctypes import wintypes as w
    k = _kernel32()
    k.OpenProcess.argtypes, k.OpenProcess.restype = [w.DWORD, w.BOOL, w.DWORD], w.HANDLE
    k.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
    k.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
    k.WaitForSingleObject.argtypes, k.WaitForSingleObject.restype = [w.HANDLE, w.DWORD], w.DWORD
    k.CloseHandle.argtypes = [w.HANDLE]
    k.IsProcessCritical.argtypes = [w.HANDLE, ctypes.POINTER(w.BOOL)]
    return k


class Held:
    """A process held open. Windows cannot give its number to another one until `close`."""

    def __init__(self, handle, api):
        self._handle, self._api = handle, api

    def exited(self, wait_s=0.0):
        return self._api.WaitForSingleObject(self._handle, round(wait_s * 1000)) == 0

    def start(self):
        times = [ctypes.wintypes.FILETIME() for _ in range(4)]
        if not self._api.GetProcessTimes(self._handle, *map(ctypes.byref, times)):
            raise StopError("Windows did not say when one of its processes started.")
        return times[0].dwHighDateTime << 32 | times[0].dwLowDateTime

    def end(self):
        if not self._api.TerminateProcess(self._handle, 1) and not self.exited(1):
            raise StopError("Windows refused (error %d)" % ctypes.get_last_error())

    def close(self):
        self._api.CloseHandle(self._handle)


def _user_of(handle):
    import win32security
    token = win32security.OpenProcessToken(handle, win32security.TOKEN_QUERY)
    return win32security.GetTokenInformation(token, win32security.TokenUser)[0]


def hold(row):
    """Open a process so that it can be ended, or None when it has exited already.

    Raises StopError unless it is certainly the process in `row`, belongs to this user and is not
    one whose end would stop Windows itself.
    """
    api = _process_api()
    terminate, limited, synchronize, no_such_process = 0x1, 0x1000, 0x100000, 87
    handle = api.OpenProcess(terminate | limited | synchronize, False, row["pid"])
    if not handle:
        if ctypes.get_last_error() == no_such_process:
            return None
        raise StopError("Windows does not let this tool end %s." % row["name"])
    held = Held(handle, api)
    try:
        if held.exited() or abs(held.start() - row["start"]) > SAME_START:
            held.close()  # it exited, and its number may already belong to something else
            return None
        try:
            own = _user_of(handle) == _user_of(api.GetCurrentProcess())
        except Exception:  # pywintypes.error, or no pywin32
            own = False
        if not own:
            raise StopError("%s does not belong to you." % row["name"])
        critical = ctypes.wintypes.BOOL(True)
        if not api.IsProcessCritical(handle, ctypes.byref(critical)) or critical.value:
            raise StopError("Windows needs %s to keep running." % row["name"])
        return held
    except StopError:
        held.close()
        raise


# ---------- what Git Bash started ----------

_BASH_HEADER = "PID PPID PGID WINPID TTY UID STIME COMMAND".split()
# A state, the four numbers, the terminal, the user, the start, and the path of the program.
_BASH_ROW = re.compile(r"[ SIO] *(\d+) +(\d+) +\d+ +(\d+) +\S+ +\d+ +(?:\d\d:\d\d:\d\d|[A-Z][a-z]{2} +\d+) (.+)", re.ASCII)
_PROGRAM_FILES = ("905e63b6-c1bf-494e-b29c-65b732d3d21a", "7c5a40ef-a0fb-4bfc-874a-c0f2e0b9fa8e")  # and the one for 32 bit


def parse_bash(text):
    """{Windows pid: (program, parent's Windows pid, parent's program)} from the output of ps.exe -l.

    One line that looks different makes the whole list worthless, because then the columns may have
    changed. A program that has ended is called <defunct> there, which matches no process.
    """
    # Not splitlines(), which also breaks at characters that a folder name may hold. Such a name could forge a line.
    lines = text.replace("\r\n", "\n").removesuffix("\n").split("\n")
    found = [_BASH_ROW.fullmatch(line) for line in lines[1:]]
    if lines[0].split() != _BASH_HEADER or not all(found):
        return {}
    rows = {int(m[1]): (int(m[2]), int(m[3]), m[4].rsplit("/", 1)[-1].lower()) for m in found}
    if len(rows) != len(found) or len({win for _, win, _ in rows.values()}) != len(found):
        return {}
    return {win: (name, *rows[ppid][1:]) for ppid, win, name in rows.values() if ppid in rows}


def _program_files():
    """Where Windows keeps installed programs. Not from the environment, which whoever starts this tool can set."""
    shell, ole, out = ctypes.WinDLL("shell32"), ctypes.WinDLL("ole32"), []
    ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    for folder in _PROGRAM_FILES:
        path = ctypes.c_wchar_p()
        if shell.SHGetKnownFolderPath(uuid.UUID(folder).bytes_le, 0, None, ctypes.byref(path)) == 0:
            out.append(path.value)
        ole.CoTaskMemFree(path)
    return out


def _bash_folder(procs):
    """The usr\\bin folder of Git for Windows whose ps.exe may be started, or None.

    Only the Git that its installer entered for the whole PC, which takes an administrator, and only
    below Program Files. A program that merely runs from a folder there does not make it trusted,
    because some programs leave their folder open for everybody to write.
    """
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\GitForWindows", access=winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            folder = os.path.normpath(os.path.join(winreg.QueryValueEx(key, "InstallPath")[0], "usr", "bin")).lower()
    except OSError:
        return None
    if not folder.startswith(tuple(os.path.join(f, "").lower() for f in _program_files())) or os.path.realpath(folder).lower() != folder:
        return None  # the second one is a folder that leads somewhere else
    # Windows gives some of these paths with a .. in them.
    running = any(os.path.dirname(os.path.normpath(r["exe"])).lower() == folder for r in procs.values() if r["exe"])
    return folder if running and all(os.path.isfile(os.path.join(folder, name)) for name in ("ps.exe", "msys-2.0.dll")) else None


def _bash_list(folder):
    """What ps.exe prints, or an empty text when anything about it is odd."""
    try:
        # Without -a it lists the programs of this user only, and without -f it reads no arguments.
        run = subprocess.run(
            [os.path.join(folder, "ps.exe"), "-l"], stdin=subprocess.DEVNULL, capture_output=True, timeout=BASH_TIMEOUT_S,
            creationflags=NO_WINDOW, cwd=folder, env={"SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"), "LC_ALL": "C.UTF-8"})
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return "" if run.returncode or run.stderr else run.stdout.decode("utf-8", "replace")


def _started(pid):
    """The start time of the process that has this number now, or None."""
    api = _process_api()
    limited, synchronize = 0x1000, 0x100000
    handle = api.OpenProcess(limited | synchronize, False, pid)
    if not handle:
        return None
    held = Held(handle, api)
    try:
        return None if held.exited() else held.start()
    except StopError:
        return None
    finally:
        held.close()


def bash_parents(procs):
    """{pid: parent's pid} as Git Bash knows them, for `owners.adopt`. Empty when nothing is certain.

    When Git Bash starts one of its own programs, such as timeout.exe or another bash.exe, a process
    in between exits at once, and Windows then names a parent that is gone.
    """
    try:
        folder = _bash_folder(procs)
        claims = parse_bash(_bash_list(folder)) if folder else {}

        def same(pid, program):
            # The list keeps a number until Git Bash notices that its program has ended, and Windows may
            # have given it to another one by then. The name shows that. And the list is younger than the
            # table, so only a start time read after both proves that they mean the same process.
            row = procs.get(pid)
            if row is None or program not in (row["name"], row["name"].removesuffix(".exe")):
                return False
            start = _started(pid)
            return start is not None and abs(start - row["start"]) <= SAME_START
        return {pid: c[1] for pid, c in claims.items() if same(pid, c[0]) and same(c[1], c[2])}
    except Exception:  # the reading is worth having without it, as it is without the GPU
        return {}


def read():
    """One reading of the whole machine."""
    failed = []
    procs, done = read_processes(failed)
    awake, now = awake_clock(), wall_ft()
    idle, total = cpu_totals()
    memory = memory_totals()
    # Move the awake clock back to the moment the table was read.
    lag = min(max(now - done, 0), QUERY_TIMEOUT_S * 10_000_000)
    adopt(procs, bash_parents(procs))
    return Reading(
        procs=procs, wall_ft=now - lag, awake=awake - lag, boot=procs.get(4, {}).get("start", 0),
        idle=idle, total=total, cpus=os.cpu_count() or 1, memory=memory, gpu=read_gpu(),
        not_direct="".join(failed))
