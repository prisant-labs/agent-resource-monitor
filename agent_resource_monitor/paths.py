"""Where the tool keeps its data.

The folder is deliberately not under %LOCALAPPDATA%. The Claude desktop app gives the
processes it starts a private copy of new folders there, so a collector run from an agent
session and one run by Task Scheduler would write to two different databases.
"""

import json
import ntpath
import os
import re
from pathlib import Path

ENV_HOME = "AGENT_RESOURCE_MONITOR_HOME"
PACKAGE = os.path.dirname(os.path.abspath(__file__))
# What app\install.json of an installed copy holds, and the form of each word. The name of the app becomes a part of a
# path, and whatever runs from that path can never be stopped, so nothing but a plain file name may pass.
INSTALLED = {"shell": r"[A-Za-z0-9][A-Za-z0-9-]*\.exe", "identifier": r"[A-Za-z0-9][A-Za-z0-9.-]*",
             "task": r"[A-Za-z0-9][A-Za-z0-9-]*", "version": r"[0-9][A-Za-z0-9.-]*"}


def data_dir():
    override = os.environ.get(ENV_HOME)
    return Path(override) if override else Path.home() / ".agent-resource-monitor"


def db_path():
    return data_dir() / "monitor.db"


def log_path():
    return data_dir() / "collector.log"


def lock_path():
    return data_dir() / "collector.lock"


def own_files():
    """The places of the tool's own files, for the Settings page. Full paths, worked out from their text alone."""
    return {"folder": os.path.abspath(data_dir()), "database": os.path.abspath(db_path()), "log": os.path.abspath(log_path())}


def installed(package=PACKAGE):
    """What the build wrote about this installed copy, as {word: text}, or None when this is a project folder.

    A file that does not fit in every point counts as none.
    """
    try:
        with open(os.path.join(os.path.dirname(os.path.normpath(package)), "install.json"), encoding="utf-8") as file:
            words = json.load(file)
    except (OSError, ValueError, RecursionError):
        return None
    fits = isinstance(words, dict) and set(words) == set(INSTALLED) and all(
        isinstance(words[k], str) and re.fullmatch(form, words[k]) for k, form in INSTALLED.items())
    return words if fits else None


def shell_exe(package=PACKAGE):
    """The full path of the app that belongs to this installed copy, in lower case, or None.

    It is worked out from the place of this package alone, two folders up. Windows names a running program by its real
    place, so a link on the way, such as a folder of the user that was moved to another drive, is followed here as well.
    """
    words = installed(package)
    return ntpath.join(ntpath.dirname(ntpath.dirname(os.path.realpath(package))), words["shell"]).lower() if words else None


def codex_jobs_dir():
    """Where the Codex plugin of Claude Code keeps its state, unless it was told to use another place."""
    return Path.home() / ".claude" / "plugins" / "data" / "codex-openai-codex" / "state"


def claude_sessions_dir():
    return Path.home() / ".claude" / "sessions"
