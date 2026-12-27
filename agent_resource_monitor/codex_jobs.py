"""The jobs of a project since the Codex plugin's server for it started. Off unless the setting `codex_jobs` is 1.

A job names its session. It does not say whether this server did it: while that is busy, the plugin starts
another Codex for the job and writes nothing about it.

The format is the plugin's own and can change with any version, so nothing here trusts it: what does not
look right is left out. docs/safety-model.md says what may be read. Titles and texts of tasks stand in the
same file, and none of them leaves `_jobs`.
"""

import datetime
import json
import os
import pathlib
import re
import stat
import time

from . import owners, paths

STATUSES = ("queued", "running", "completed", "failed", "cancelled")  # any other counts as unknown
FOUND = ("linked", "no-record", "unclear")
MAX_FOLDERS = 200
MAX_BYTES = 1 << 20
MAX_JOBS = 50      # the plugin keeps no more
TIME_S = 0.5
EARLY_MS = 1000    # how much older than its server a record may look
_SESSION = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def endpoint(cmd):
    """The address that a server of the plugin was started with, or None when that is not clear."""
    words = [w.strip("\"'") for w in owners._ARGUMENT.findall(cmd)]
    found = [b for a, b in zip(words, words[1:]) if a == "--endpoint"]
    return found[0] if len(found) == 1 and found[0] and not found[0].startswith("--") else None


def _plain(path, kind):
    """The state of a real folder or file, not of a link or any other redirection. Raises OSError otherwise."""
    s = os.lstat(path)
    if not kind(s.st_mode) or getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise OSError("a redirection")
    return s


def _load(path):
    """(content, when it was written in ms) of a small file that did not change meanwhile. Raises OSError or ValueError."""
    before = _plain(path, stat.S_ISREG)
    with open(path, "rb") as f:
        opened = os.fstat(f.fileno())
        if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino) or opened.st_size > MAX_BYTES:
            raise OSError("another file, or too large")
        text = f.read(MAX_BYTES + 1)
        after = os.fstat(f.fileno())
    if len(text) != opened.st_size or (after.st_size, after.st_mtime_ns) != (opened.st_size, opened.st_mtime_ns):
        raise OSError("it changed")
    data = json.loads(text.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError
    return data, opened.st_mtime_ns // 1_000_000


def _time(text, now):
    """A moment in ms, or None for anything that is not a date in this tool's lifetime."""
    if not isinstance(text, str) or len(text) > 40:
        return None
    try:
        at = datetime.datetime.fromisoformat(text)
        ms = int(at.timestamp() * 1000) if at.tzinfo else 0
    except (ValueError, OverflowError, OSError):
        return None
    return ms if 1_600_000_000_000 <= ms <= now + EARLY_MS else None


def _jobs(data, start, now):
    """The jobs that a server which started at `start` can have worked on, newest first. Each may also have run elsewhere.

    The plugin writes a job down before it starts the server for it, so the last change counts.
    """
    out, given = [], data.get("jobs")
    for job in given[:MAX_JOBS] if isinstance(given, list) else ():
        if not isinstance(job, dict):
            continue
        session, status = job.get("sessionId"), job.get("status")
        created, changed = _time(job.get("createdAt"), now), _time(job.get("updatedAt"), now)
        if changed is None or changed < start - EARLY_MS:
            continue
        out.append({"session": session if isinstance(session, str) and _SESSION.fullmatch(session) else None,
                    "status": status if isinstance(status, str) and status in STATUSES else "unknown", "created_ms": created, "changed_ms": changed})
    return sorted(out, key=lambda j: -j["changed_ms"])


def read(servers, now, folder=None, clock=time.monotonic):
    """What the plugin wrote down about some of its servers: {pid: {"found": one of FOUND, "jobs": [...]}}.

    servers: {pid: (when it started in ms, its command line)}. Without any, nothing is opened.
    """
    if not servers:
        return {}
    out = {pid: {"found": "no-record", "jobs": []} for pid in servers}
    addresses = {pid: endpoint(cmd) for pid, (_, cmd) in servers.items()}
    folder, give_up, fits = str(paths.codex_jobs_dir() if folder is None else folder), clock() + TIME_S, {}
    try:
        for path in (folder, *map(str, pathlib.Path(folder).parents[:3])):  # up to "plugins"
            _plain(path, stat.S_ISDIR)
        real = os.path.realpath(folder, strict=True)
        if real.startswith("\\\\"):  # on another computer
            return out
        with os.scandir(real) as entries:
            for i, entry in enumerate(entries):
                if i >= MAX_FOLDERS or clock() > give_up:  # what was not looked at could fit as well
                    return {pid: {"found": "unclear", "jobs": []} for pid in servers}
                try:
                    _plain(entry.path, stat.S_ISDIR)
                    data, written = _load(os.path.join(entry.path, "broker.json"))
                except (OSError, ValueError, RecursionError):
                    continue
                pid = data.get("pid")
                if type(pid) is int and pid in servers and addresses[pid] and data.get("endpoint") == addresses[pid] and written >= servers[pid][0] - EARLY_MS:
                    fits.setdefault(pid, []).append(entry.path)
    except OSError:
        return out
    for pid, places in fits.items():
        if len(places) > 1 or clock() > give_up:
            out[pid]["found"] = "unclear"
            continue
        try:
            out[pid] = {"found": "linked", "jobs": _jobs(_load(os.path.join(places[0], "state.json"))[0], servers[pid][0], now)}
        except (OSError, ValueError, RecursionError):
            out[pid]["found"] = "unclear"
    return out
