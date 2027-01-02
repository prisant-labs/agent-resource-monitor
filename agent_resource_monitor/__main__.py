"""Command line: python -m agent_resource_monitor [--home FOLDER] collect | status | screen | settings |
forget-titles | test-warning | history-form
"""

import argparse
import contextlib
import json
import logging
import logging.handlers
import os
import sqlite3
import sys
import tempfile
import threading
from pathlib import Path

from . import __version__, collector, machine, paths, screen, store


def _logger():
    """The scheduled task has no window, so failures must reach a file."""
    log = logging.getLogger("agent_resource_monitor")
    if not log.handlers:
        fallback = Path(tempfile.gettempdir()) / "agent-resource-monitor.log"
        for path in (paths.log_path(), fallback):
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                handler = logging.handlers.RotatingFileHandler(
                    path, maxBytes=512 * 1024, backupCount=1, encoding="utf-8")
            except OSError:
                continue
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
            log.addHandler(handler)
            break
    return log


def say(text):
    if sys.stdout is not None:  # None under pythonw.exe
        print(text)


def gb(mb):
    return "%.1f GB" % (mb / 1024) if mb >= 1024 else "%.0f MB" % mb


def pct(value):
    return "    -" if value is None else "%4.1f%%" % value


def cmd_collect(con, args):
    machine.leave_low_priority()
    ts = collector.collect(con, if_due=args.if_due, notify=machine.notify)
    if ts is None:
        say("No sample stored: none is due, or another run stored one meanwhile.")
        return
    owners, took = con.execute(
        "SELECT (SELECT COUNT(*) FROM owner_sample o WHERE o.ts_ms = s.ts_ms), took_ms FROM sample s WHERE ts_ms = ?",
        (ts,)).fetchone()
    say("Stored one sample with %d owners in %.1f seconds." % (owners, took / 1000))


def ago(ms):
    minutes = ms / 60_000
    return "%.0f min" % minutes if minutes < 90 else "%.0f h" % (minutes / 60)


def say_events(con):
    for when, kind, detail in con.execute(
            "SELECT datetime(ts_ms / 1000, 'unixepoch', 'localtime'), kind, detail FROM event ORDER BY id DESC LIMIT 5"):
        say("Event %s %s: %s" % (when, kind, detail))


def cmd_status(con, args):
    row = con.execute(
        "SELECT ts_ms, ram_used_mb, ram_total_mb, commit_used_mb, commit_limit_mb, no_process_mb, cpu_pct, gpu_pct, "
        "process_count, (SELECT COUNT(*) FROM sample) FROM sample JOIN run_state USING (run) "
        "ORDER BY ts_ms DESC LIMIT 1").fetchone()
    if row is None:
        say("No samples yet. Run: python -m agent_resource_monitor collect")
        say_events(con)
        return
    ts, ram, ram_total, commit, limit, unheld, cpu, gpu, procs, count = row
    say("Last sample %.0f minutes ago. %d samples stored in %s" % (
        (store.now_ms() - ts) / 60_000, count, paths.db_path()))
    say("RAM %s of %s. Committed %s of %s (%.0f%%). CPU %s. GPU %s. %d processes." % (
        gb(ram), gb(ram_total), gb(commit), gb(limit), 100 * commit / limit, pct(cpu).strip(), pct(gpu).strip(), procs))
    say("\n%-15s %6s %10s %12s %6s %6s  %s" % ("kind", "procs", "committed", "working sets", "CPU", "GPU", "owner"))
    for r in con.execute(
            "SELECT kind, procs, commit_mb, ram_mb, cpu_pct, gpu_pct, label FROM owner_sample JOIN owner ON owner_id = id "
            "WHERE ts_ms = ? ORDER BY commit_mb DESC LIMIT ?", (ts, args.top)):
        say("%-15s %6d %10s %12s %6s %6s  %s" % (r[0], r[1], gb(r[2]), gb(r[3]), pct(r[4]), pct(r[5]), r[6]))
    say("%-15s %6s %10s" % ("(no process)", "", gb(unheld)))
    helpers = con.execute(
        "SELECT name, SUM(copies), SUM(procs), SUM(commit_mb), SUM(cpu_pct), MIN(oldest_ms), MAX(newest_ms) "
        "FROM helper_sample WHERE ts_ms = ? GROUP BY name ORDER BY 4 DESC LIMIT ?", (ts, args.top)).fetchall()
    if helpers:
        say("\nInside Codex\n%6s %6s %10s %6s %8s %8s  %s" % (
            "copies", "procs", "committed", "CPU", "newest", "oldest", "helper"))
    for name, copies, procs, commit, cpu, oldest, newest in helpers:
        say("%6d %6d %10s %6s %8s %8s  %s" % (
            copies, procs, gb(commit), pct(cpu), "-" if newest is None else ago(ts - newest),
            "-" if oldest is None else ago(ts - oldest), name))
    say_events(con)


def cmd_settings(con, args):
    if args.key is None:
        for key, value in store.settings(con).items():
            say("%s = %s" % (key, json.dumps(value)))
        return
    if args.value is None:
        raise ValueError("give a value for %s" % args.key)
    try:
        value = json.loads(args.value)
    except ValueError:
        if args.key != "never_stop" or args.value.startswith("["):  # a list that lost its quotes
            raise ValueError("not valid JSON: %s" % args.value) from None
        value = [args.value]  # Windows PowerShell strips the quotes a JSON list needs
    store.change_setting(con, args.key, value)
    say("%s = %s" % (args.key, json.dumps(value)))


def _days(text):
    days = int(text)
    if not 0 <= days <= 3650:
        raise argparse.ArgumentTypeError("give a number of days from 0 to 3650")
    return days


def cmd_forget_titles(con, args):
    before = store.titles_before(args.days, store.now_ms())
    which = "not seen for %d days" % args.days if args.days else "of any age"
    if not args.yes:
        say("%d sessions %s have a title or folder stored, and slowdowns from that time name %d scripts. "
            "Add --yes to delete those. This cannot be undone." % (
                store.count_titles(con, before), which, store.count_scripts(con, before)))
        return
    count, scripts = store.forget_titles(con, before, args.days)
    say("Deleted the titles and folders of %d sessions %s, and %d script names. Their figures stay." % (
        count, which, scripts))
    if not store.scrub(con):
        raise RuntimeError("old copies of the text may still be in the file, because the database was in use "
                           "or the disk is nearly full. The next daily clean-up tries again")


def _leave_when_left_alone():
    """End this program when its input closes before the page is served. Returns the event that says it is served.

    Opening the history can wait for a long time, and whoever started this may have given up meanwhile. No stop can be
    under way by then, so there is nothing to wait for. Afterwards `screen.serve` watches the input by itself.
    """
    served = threading.Event()

    def watch():
        with contextlib.suppress(OSError):
            while os.read(0, 1024):
                pass
        if not served.is_set():
            os._exit(0)
    threading.Thread(target=watch, daemon=True).start()
    return served


def cmd_screen(con, args):
    con.close()  # the server opens the database for each request

    def tell(text):
        args.served.set()  # the first thing it says is where the page is
        say(text)
    screen.serve(tell, lambda text: _logger().error("%s", text), browser=not args.no_browser,
                 until_input_closes=args.until_input_closes)


def cmd_test_warning(con, args):
    machine.notify("Test from Agent Resource Monitor", "Warnings about memory will look like this.")
    say("Sent a test notification. If none appeared, check Do not disturb in Windows.")


def cmd_history_form(args):
    """Say which form the history has, and which one this version knows. Every other command would upgrade it."""
    path, form = paths.db_path(), None
    if path.exists():
        with contextlib.closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=store.BUSY_TIMEOUT_S)) as con:
            form = con.execute("PRAGMA user_version").fetchone()[0]
    say(json.dumps({"history": form, "known": store.SCHEMA_VERSION}))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="agent_resource_monitor", description="Records who is using this PC.")
    ap.add_argument("--version", action="version", version=__version__)
    ap.add_argument("--home", metavar="FOLDER", help="keep the history in this folder. For a scheduled task, which has no environment of its own")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect", help="take and store one sample")
    c.add_argument("--if-due", action="store_true", help="do nothing until the sampling interval has passed")
    s = sub.add_parser("status", help="show the last sample")
    s.add_argument("--top", type=int, default=15, help="how many owners to list")
    w = sub.add_parser("screen", help="open the screen, where sessions and programs can be stopped")
    w.add_argument("--no-browser", action="store_true", help="only print the address")
    w.add_argument("--until-input-closes", action="store_true", help="also close when the program that started it does")
    t = sub.add_parser("settings", help="show the settings, or change one")
    t.add_argument("key", nargs="?", choices=sorted(store.DEFAULTS))
    t.add_argument("value", nargs="?", help='the new value, such as 10, or "my project" for never_stop')
    f = sub.add_parser("forget-titles", help="delete the stored titles and folders of old sessions")
    f.add_argument("days", type=_days, help="sessions not seen for this many days. 0 means all of them")
    f.add_argument("--yes", action="store_true", help="delete them. Without this, only count them")
    sub.add_parser("test-warning", help="show a test notification")
    sub.add_parser("history-form", help="show the form of the history file, without changing it. null means that there is none")
    args = ap.parse_args(argv)
    if args.home is not None:
        if not args.home.strip():
            ap.error("--home needs a folder")
        os.environ[paths.ENV_HOME] = os.path.abspath(args.home)  # before anything asks where the history is
    if sys.stdout is not None:
        with contextlib.suppress(AttributeError):
            sys.stdout.reconfigure(errors="replace")  # titles can hold characters the console lacks
    args.served = _leave_when_left_alone() if getattr(args, "until_input_closes", False) else threading.Event()
    try:
        if args.cmd == "history-form":
            cmd_history_form(args)
            return 0
        with contextlib.closing(store.connect()) as con:
            {"collect": cmd_collect, "status": cmd_status, "settings": cmd_settings, "screen": cmd_screen,
             "forget-titles": cmd_forget_titles, "test-warning": cmd_test_warning}[args.cmd](con, args)
    except Exception as e:
        _logger().error("%s failed: %s: %s", args.cmd, type(e).__name__, e)
        if sys.stderr is not None:
            print("%s failed: %s" % (args.cmd, e), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
