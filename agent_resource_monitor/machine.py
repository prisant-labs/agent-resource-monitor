"""Reads this PC, and shows a notification. Nothing here changes or ends another program.

The process table comes from one CIM query rather than psutil: psutil reads each process on
its own, which took about three minutes for 1,800 processes where the query took seconds.
"""

import ctypes
import json
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from xml.sax.saxutils import escape

from .owners import SAME_START

MB = 1024 * 1024
FILETIME_EPOCH_S = 11644473600
QUERY_TIMEOUT_S = 60
NOTIFY_TIMEOUT_S = 20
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
# only shows notifications from a registered app, so they appear under PowerShell's name.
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
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app)
$notifier.Show($toast)
"$($notifier.Setting)"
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


def read_processes():
    return parse_processes(_powershell(PS_QUERY, "the process query", QUERY_TIMEOUT_S, ReadError), os.getpid())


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
                          env={**os.environ, "AGENT_RESOURCE_MONITOR_TOAST": toast}).strip()
    if setting != "Enabled":
        raise NotificationsOff("Windows has notifications turned off (%s)" % (setting[:100] or "no answer"))


def read():
    """One reading of the whole machine."""
    procs, done = read_processes()
    awake, now = awake_clock(), wall_ft()
    idle, total = cpu_totals()
    memory = memory_totals()
    # Move the awake clock back to the moment the table was read.
    lag = min(max(now - done, 0), QUERY_TIMEOUT_S * 10_000_000)
    return Reading(
        procs=procs, wall_ft=now - lag, awake=awake - lag, boot=procs.get(4, {}).get("start", 0),
        idle=idle, total=total, cpus=os.cpu_count() or 1, memory=memory, gpu=read_gpu())
