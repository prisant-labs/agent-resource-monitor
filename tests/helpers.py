"""Builders for synthetic machines."""

import contextlib
import tempfile
from pathlib import Path

from agent_resource_monitor import machine, store

SECOND = 10_000_000
HOUR = 3600 * SECOND
NOW = (machine.FILETIME_EPOCH_S + 1_800_000_000) * SECOND
BOOT = NOW - 500 * HOUR
MCP = "node C:\\x\\node_modules\\@modelcontextprotocol\\server-memory\\dist\\index.js"
SESSION_CMD = "C:\\Users\\x\\AppData\\Roaming\\Claude\\claude-code\\2.1\\claude.exe --output-format stream-json"
HEADLESS = 'msedge.exe --headless --remote-debugging-port=0 --user-data-dir="C:\\Users\\x\\AppData\\Local\\Temp\\hm-1"'


def proc(pid, ppid, name, age_h=5.0, cmd="", priv=10.0, ws=8.0, cpu=0, exe="", start=None, bash=None):
    """bash: the parent that only Git Bash knows, as `owners.adopt` leaves it in a row."""
    return {"pid": pid, "ppid": ppid, "name": name, "start": int(NOW - age_h * HOUR) if start is None else start,
            "ws": ws, "priv": priv, "cpu": cpu, "cmd": cmd, "exe": exe, **({"bash_parent": bash} if bash else {})}


INSTALLED = "C:\\Users\\x\\AppData\\Local\\Agent Resource Monitor\\"  # where the app lies in tests, and its file
SHELL_EXE = (INSTALLED + "agent-resource-monitor.exe").lower()


def app(pid=800, ppid=100, folder=INSTALLED, window=True):
    """The app with its server, and with its window: the tree that scripts/measure-app.py found on a real PC.

    The server is pid + 1, and the main process of the engine pid + 3.
    """
    engine = "C:\\Program Files (x86)\\Microsoft\\EdgeWebView\\Application\\160.0\\msedgewebview2.exe"
    rows = [proc(pid, ppid, "agent-resource-monitor.exe", 2, exe=folder + "agent-resource-monitor.exe"),
            proc(pid + 1, pid, "python.exe", 1, "python.exe -m agent_resource_monitor screen", exe=folder + "python\\python.exe"),
            proc(pid + 2, pid + 1, "conhost.exe", 1, exe="C:\\Windows\\System32\\conhost.exe")]
    main = pid + 3
    parts = [(main, pid, ""), (pid + 4, main, " --type=crashpad-handler"), (pid + 5, pid + 4, " --type=crashpad-handler"),
             (pid + 6, main, " --type=gpu-process"), (pid + 7, main, " --type=utility"), (pid + 8, main, " --type=renderer")]
    return rows + [proc(p, above, "msedgewebview2.exe", 1, "msedgewebview2.exe --embedded-browser-webview=1" + kind, exe=engine)
                   for p, above, kind in parts if window]


IDLE = proc(0, 0, "system idle process", start=BOOT, priv=0, ws=0)
SYSTEM = proc(4, 0, "system", start=BOOT, priv=0, ws=0)
EXPLORER = proc(100, 50, "explorer.exe", 499)  # its parent has exited, as on a real PC


def table(*rows):
    return {r["pid"]: r for r in (IDLE, SYSTEM, EXPLORER) + rows}


def session(p, sid="s1", title="Fix the parser", status="idle"):
    return {"pid": p["pid"], "start": p["start"], "session_id": sid, "title": title, "cwd": "E:\\demo",
            "entrypoint": "claude-desktop", "status": status, "status_at_ms": 1}


def reading(procs, at_s=0, boot=BOOT, awake_s=None, idle=0, total=0, gpu=None, commit_used=1000.0, limit=10000.0):
    """The machine `at_s` seconds after NOW, with 10 logical processors."""
    return machine.Reading(
        procs=procs, wall_ft=NOW + int(at_s * SECOND),
        awake=int((3600 + (at_s if awake_s is None else awake_s)) * SECOND), boot=boot, idle=idle, total=total,
        cpus=10, gpu=gpu or machine.Gpu(ok=True, adapter_mb=0.0),
        memory={"ram_total": 8000.0, "ram_used": 4000.0, "commit_limit": limit, "commit_used": commit_used})


def totals(r, **memory):
    """The PC's totals at the moment of a reading, so that no test depends on how busy this PC is."""
    at_ms = machine.ft_to_ms(r.wall_ft)
    return machine.Totals(at_ms=at_ms, wall_ft=r.wall_ft, awake=r.awake, boot_ms=machine.ft_to_ms(r.boot),
                          idle=r.idle, total=r.total, memory={**r.memory, **memory})


@contextlib.contextmanager
def database():
    with tempfile.TemporaryDirectory() as d:
        with contextlib.closing(store.connect(Path(d) / "monitor.db")) as con:
            yield con
