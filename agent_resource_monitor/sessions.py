"""Reads the small file Claude Code writes for each running session.

The format is undocumented and can change in any Claude Code release, so nothing here
trusts it: a file or a field that does not look right is skipped and reported, never fatal.
Only `*.json` is opened. The `.key` files in the same folder are never read.
"""

import json

from . import paths

# Fields the tool uses, with the type each must have to be believed.
USED_FIELDS = {
    "pid": int, "procStart": str, "sessionId": str, "name": str, "cwd": str,
    "entrypoint": str, "status": str, "statusUpdatedAt": int, "updatedAt": int,
}
# Without these three a file cannot be tied to a process and a session.
REQUIRED = ("pid", "procStart", "sessionId")
STATUSES = ("idle", "busy", "waiting")  # the ones this tool knows. Any other counts as unknown
MAX_INT = 2**63 - 1  # the largest number SQLite stores


def _clean(text):
    """Text that SQLite can store. A title cut in the middle of an emoji leaves half a character."""
    return text.encode("utf-8", "replace").decode("utf-8")


def _typed(raw, field):
    value = raw.get(field)
    # bool is a subclass of int, and True is not a process ID.
    if not isinstance(value, USED_FIELDS[field]) or isinstance(value, bool):
        return None
    if isinstance(value, str):
        return _clean(value)
    return value if 0 <= value <= MAX_INT else None


def parse(raw):
    """One session as a plain dict, or None when it cannot be tied to a process."""
    if not isinstance(raw, dict):
        return None
    s = {f: _typed(raw, f) for f in USED_FIELDS}
    if any(s[f] in (None, "") for f in REQUIRED):
        return None
    try:
        start = int(s["procStart"])
    except ValueError:
        return None
    if not 0 <= start <= MAX_INT:
        return None
    return {
        "pid": s["pid"], "start": start, "session_id": s["sessionId"],
        "title": s["name"], "cwd": s["cwd"], "entrypoint": s["entrypoint"],
        "status": s["status"], "status_at_ms": s["statusUpdatedAt"] or s["updatedAt"],
    }


def read(folder=None):
    """Every readable session file.

    Returns (sessions, unreadable, fields): `unreadable` counts files that could not be
    used, and `fields` is every field name seen, so that a format change can be noticed.
    """
    folder = paths.claude_sessions_dir() if folder is None else folder
    sessions, unreadable, fields = [], 0, set()
    try:
        files = sorted(folder.glob("*.json"))
    except OSError:
        return sessions, unreadable, fields
    for f in files:
        try:
            raw = json.loads(f.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue  # the session ended between listing and reading
        except (OSError, ValueError, RecursionError):
            unreadable += 1
            continue
        if isinstance(raw, dict):
            fields.update(map(_clean, raw))
        s = parse(raw)
        if s is None:
            unreadable += 1
        else:
            sessions.append(s)
    return sessions, unreadable, fields
