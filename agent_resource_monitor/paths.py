"""Where the tool keeps its data.

The folder is deliberately not under %LOCALAPPDATA%. The Claude desktop app gives the
processes it starts a private copy of new folders there, so a collector run from an agent
session and one run by Task Scheduler would write to two different databases.
"""

import os
from pathlib import Path

ENV_HOME = "AGENT_RESOURCE_MONITOR_HOME"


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


def codex_jobs_dir():
    """Where the Codex plugin of Claude Code keeps its state, unless it was told to use another place."""
    return Path.home() / ".claude" / "plugins" / "data" / "codex-openai-codex" / "state"


def claude_sessions_dir():
    return Path.home() / ".claude" / "sessions"
