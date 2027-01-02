"""The screen: one local web page with live figures, and the server behind it.

The server listens on 127.0.0.1 only. Every request for data needs the token made at launch,
which reaches the page in the address after the #, a part that browsers never send anywhere.
It closes itself when no page has asked for anything for a while.
"""

import collections
import contextlib
import hmac
import http.server
import json
import os
import secrets
import select
import socket
import sqlite3
import threading
import time
import webbrowser
from importlib import resources

from . import REPOSITORY, __version__, capture, codex_jobs, collector, history, machine, origins, owners, paths, places, sessions, stop, store, usage

FRESH_S = 3               # two requests within this time share one reading
QUIET_MIN = 10            # close after this long without a request, not counting sleep
CLOSING_S = 90            # how long closing may wait for a stop that is under way
KEPT = 10                 # how many drawn pages can still be acted on, over all open windows
REMEMBERED = 200          # of how many older pages and questions it is still known what they showed, for the log
MAX_BODY = 4096
SLOW_DAYS = 7
RECENT = 12
JOBS_SHOWN = 8            # of each server of the Codex plugin
FILES = {"/": ("page.html", "text/html"), "/page.css": ("page.css", "text/css"),
         **{"/" + name: (name, "text/javascript") for name in (
             "api.js", "ui.js", "list.js", "charts.js", "history.js", "combined.js", "record.js", "settings.js", "places.js", "details.js", "overview.js", "several.js", "page.js")}}
# What a request to open something holds, by what it wants. Anything else in it, such as a path, makes it a bad request.
OPENS = {"folder": {"what": str, "page": str, "kind": str, "key": str}, "program": {"what": str, "page": str, "pid": int}, "data": {"what": str}}
DESCRIBE = {"page": str, "kind": str, "key": str}
ROW, QUESTION = {"kind": str, "key": str}, {"question": str}
SEVERAL_ROWS = {"/api/ask-several": {"page": str, "rows": list}, "/api/stop-several": {"question": str, "rows": list}}
# Why a series ended before its last row had its turn.
SERIES_ENDS = {
    "called-off": "The rest was called off.",
    "page-closed": "The page that confirmed it was closed.",
    "monitor-closing": "The monitor is closing.",
    "unreadable": "This PC could not be read, so nothing further was stopped.",
    "unlogged": "The activity log could not be written, so nothing further was stopped.",
    "failed": "It failed. See collector.log.",
}
TOO_OLD = "This page is too old. Refresh it and try again."
RISKY_ROWS = "Only idle sessions and leftovers without a risk can be stopped together."
OTHER_ROWS = "The page confirmed other rows than it had asked about, so nothing was stopped. Refresh it and try again."
SEVERAL = "several-"  # how the number of a question about several rows begins, so that nothing else passes for one
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                               "img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
    "Cross-Origin-Resource-Policy": "same-origin", "Cross-Origin-Opener-Policy": "same-origin",
}


class Monitor:
    """What the page can ask for. Knows nothing about HTTP."""

    def __init__(self, connect=store.connect, read=machine.read, read_sessions=sessions.read, me=None, only=None,
                 log=lambda text: None, uss_of=None, new_id=lambda: secrets.token_hex(8), read_jobs=codex_jobs.read,
                 files=None, own_files=paths.own_files, shell=paths.shell_exe):
        self.connect, self.read, self.read_sessions = connect, read, read_sessions
        self.me = os.getpid() if me is None else me
        self.shell = shell()  # the app that this copy was installed with, which can never be stopped either
        self.log, self.new_id, self.read_jobs = log, new_id, read_jobs
        self.uss_of = uss_of or (lambda row: machine.uss_mb(row))
        self.only = only  # for tests: nothing but these processes and what is below them may ever be stopped
        self.drawn = collections.OrderedDict()  # {page id: {(kind, key): identity}}
        self.lock = threading.Lock()  # one reading or stop at a time
        self.last = None  # (awake clock, page)
        self.asked = collections.OrderedDict()  # {question id: {(kind, key): identity}}
        self.several = collections.OrderedDict()  # {question about several rows: {(kind, key): identity}}, until it is confirmed
        self.offs = {}  # {question about several rows: the event that calls off what is left}
        self.series = threading.Lock()  # one series at a time. It is tried and never waited for, except when closing
        self.waiting = collections.deque()  # the rows of the present series that have not had their turn
        self.closing = threading.Event()
        self.dropped = collections.OrderedDict()  # {id of a page or question that is gone: {(kind, key): name}}
        self.starts = {}  # {page id: {pid: start}}, for questions about one process
        self.shown = {}  # {page id: ({(kind, key): (folder, [pid])}, {pid: (name, path)})}, for File Explorer and descriptions
        self.files, self.own_files = files or places.Files(), own_files
        self.latest = None  # (stop.Now, usage, time) of the newest page
        self.changes = 0  # how often a setting was changed here
        self.past = history.History()
        self.recording = capture.Capture(log=log)  # its own lock and thread: neither a reading nor a stop waits for it
        self.clock = store.now_ms

    def _look(self, con):
        """Read the PC and say who owns what. Returns (reading, owned)."""
        reading = self.read()
        found, _, _ = self.read_sessions()
        found = found + collector.remembered_sessions(con, reading.procs, found)
        return reading, owners.assign(reading.procs, found, reading.wall_ft, monitor_pid=self.me, shell=self.shell)[0]

    def page(self, fresh=False):
        """Everything the page shows."""
        with self.lock, contextlib.closing(self.connect()) as con:
            last = self.last  # read once, because a changed setting clears it without the lock
            if last and not fresh and 0 <= machine.awake_clock() - last[0] < FRESH_S * 10_000_000:
                page = last[1]
            else:
                page = self._draw(con, *self._look(con))
            return {**page, "view": store.view(con)}

    def theme(self):
        """The chosen theme, one of three fixed words. The page has to open without it as well."""
        try:
            with contextlib.closing(self.connect()) as con:
                return store.view(con)["theme"]
        except Exception as e:
            self.log("screen: theme: %s" % type(e).__name__)
            return store.VIEW["theme"][0]

    def _draw(self, con, reading, owned):
        changes = self.changes
        settings, procs = store.settings(con), reading.procs
        minutes = collector.watched_min(con, settings, reading.awake, reading.boot)
        use = usage.measure(reading, store.previous(con), minutes)
        uss = {p: self.uss_of(procs[p]) for o in owned if o["kind"] in collector.USS_KINDS for p in o["pids"]}
        rows = collector.owner_rows(owned, reading, use, uss)
        now, m = machine.ft_to_ms(reading.wall_ft), reading.memory
        page_id, there = self.new_id(), stop.Now(procs, rows)
        self.drawn[page_id] = {stop.ident(r): stop.identity(r, there) for r in rows if r["kind"] != "monitor"}
        while len(self.drawn) > KEPT:
            old = self._drop(self.drawn)
            self.starts.pop(old)
            self.shown.pop(old, None)
        self.starts[page_id] = {p: r["start"] for p, r in procs.items()}
        self.latest = there, use, now

        groups = dict.fromkeys(owners.APPS, 0.0)
        for r in rows:
            groups[owners.app_of(r["kind"], r["key"])] += r["commit"]
        found = origins.find_safely(procs, rows, there.kids)
        listed = []
        for r in rows:
            row = self._row(r, procs, now, use) | self._target(r, there, now, settings["never_stop"])
            if r["kind"] in collector.USS_KINDS and (helpers := collector.helper_rows(procs, r, use, uss, found)):
                row["helpers"] = helpers
            listed.append(row)
        self.shown[page_id] = ({stop.ident(row): (row.get("folder"), [p["pid"] for p in row["tree"]]) for row in listed},
                               {p["pid"]: (p["name"], procs[p["pid"]]["exe"]) for row in listed for p in row["tree"]})
        last = store.last_sample(con)
        page = {
            "id": page_id, "at_ms": now, "memory": m, "groups": groups,
            "no_process": max(0.0, m["commit_used"] - sum(groups.values())),
            "warn_pct": settings["warn_commit_pct"], "idle_hours": settings["idle_hours"],
            "recorder": {"last_ms": last, "interval_min": minutes,
                         "totals_ms": store.last_totals(con)},
            "cpu": use.machine_cpu,
            "slowdowns": store.slowdowns(con, now - SLOW_DAYS * store.DAY_MS, now),
            "rows": listed,
            "combined": self._combined(con, found, procs, use, uss, rows, now, settings),  # for reading only: a stop knows rows
            "activity": recent(con),
            "about": {"version": __version__, "repository": REPOSITORY},
        }
        self.last = (machine.awake_clock(), page) if changes == self.changes else None
        return page

    def _combined(self, con, found, procs, use, uss, rows, now, settings):
        """ChatGPT and Codex together, or None after an error. The list, and what can be stopped, must not depend on it."""
        failed = found.failed
        if not failed:
            try:
                return origins.view(found, procs, use, uss, machine.ft_to_ms,
                                    self._jobs(con, found, procs, rows, now) if settings["codex_jobs"] else None)
            except Exception as e:
                failed = type(e).__name__
        self.log("ChatGPT and Codex together: %s" % failed)
        return None

    def _jobs(self, con, found, procs, rows, now):
        """The jobs in the project of each server of the Codex plugin: {its process: what the page shows}.

        A name comes only from what this tool knows already, so that a forgotten title stays forgotten.
        """
        servers = {r.broker: (machine.ft_to_ms(procs[r.broker]["start"]), procs[r.broker]["cmd"])
                   for r in found.runtimes if r.broker is not None and procs[r.broker]["start"]}
        live = {r["key"]: (r["label"], (r["session"] or {}).get("cwd")) for r in rows if r["kind"] == "session"}

        def job(j):
            sid = j["session"]
            name, folder = live.get(sid) or (sid and con.execute(
                "SELECT o.label, s.cwd FROM owner o LEFT JOIN session s ON s.session_id = o.key WHERE o.kind = 'session' AND o.key = ?",
                (sid,)).fetchone()) or (None, None)
            return {"name": name, "folder": folder, "live": sid in live, "status": j["status"], "created_ms": j["created_ms"], "changed_ms": j["changed_ms"]}
        return {pid: {"found": r["found"], "jobs": [job(j) for j in r["jobs"][:JOBS_SHOWN]], "more": max(0, len(r["jobs"]) - JOBS_SHOWN)}
                for pid, r in self.read_jobs(servers, now).items()}

    @staticmethod
    def _row(r, procs, now, use):
        """What the list shows about any owner."""
        by_name = r["kind"] in stop.BY_NAME
        pids = sorted(r["pids"], key=lambda p: -procs[p]["priv"]) if by_name else r["pids"]
        depth = {}
        tree = []
        for p in pids:
            parent = None if by_name else owners.linked(procs, p)
            depth[p] = depth.get(parent["pid"], -1) + 1 if parent else 0
            tree.append({"pid": p, "name": procs[p]["name"], "what": owners.package_from_cmdline(procs[p]["cmd"]),
                         "commit": procs[p]["priv"], "cpu": use.cpu_of(p), "depth": depth[p]})
        start = min((procs[p]["start"] for p in pids if procs[p]["start"]), default=None)
        return {
            "kind": r["kind"], "key": r["key"], "label": r["label"], "detail": r["detail"],
            "app": owners.app_of(r["kind"], r["key"]), "commit": r["commit"], "ram": r["ram"], "cpu": r["cpu"],
            "age_ms": max(0, now - machine.ft_to_ms(start)) if start else None, "tree": tree,
        }

    def _target(self, r, there, now, never_stop):
        """What the page needs to know about an owner before it can be stopped."""
        out = {"problems": stop.problems(r, there, never_stop, self.me)}
        if not out["problems"]:
            out |= {"risks": self._risks(r, there), "cautions": stop.cautions(r, there, r["cpu"]), "others": stop.left_out(r, there)}
        if r["kind"] == "program" and r["key"] in places.USUAL:
            out["usual"] = places.USUAL[r["key"]]
        if r["uss"] is not None:
            out |= {"free": r["uss"], "free_estimated": bool(r["uss_estimated"])}
        if r["kind"] in ("session", "leftover"):
            s = r["session"] or {}
            since, start = s.get("status_at_ms"), there.procs[r["pids"][0]]["start"]
            out |= {"folder": s.get("cwd"), "status": s.get("status"), "started_by": s.get("entrypoint"), "status_at_ms": since,
                    "idle_ms": max(0, now - since) if since and s.get("status") == "idle" else None,
                    "age_ms": max(0, now - machine.ft_to_ms(start)) if start else None}
        return out

    @staticmethod
    def _risks(target, there):
        return [{"code": r["code"], "text": r["text"]} for r in stop.risks(target, there)]

    def ask(self, page_id, pid):
        """What a person needs to know before stopping one process of a drawn page, with what is below it."""
        with self.lock, contextlib.closing(self.connect()) as con:
            if page_id not in self.starts:
                raise store.Refused("This page is too old. Refresh it and try again.")
            there, use, now = self.latest  # it may be newer than the page, so the process has to be the same one
            target = there.part(pid) if pid in there.procs and there.procs[pid]["start"] == self.starts[page_id].get(pid) else None
            if target is None:
                raise store.Refused("This process is not running any more.")
            why = stop.problems(target, there, store.settings(con)["never_stop"], self.me)
            question = self.new_id()  # its own, so that another window's question cannot change its terms
            if not why:
                self.asked[question] = {stop.ident(target): stop.identity(target, there)}
                while len(self.asked) > KEPT:
                    self._drop(self.asked)
            freed = [self.uss_of(there.procs[p]) for p in target["pids"]]
            cpu = use.cpu(target["pids"])
            row = {**target, "ram": sum(there.procs[p]["ws"] for p in target["pids"]), "cpu": cpu,
                   "commit": sum(there.procs[p]["priv"] for p in target["pids"])}
            return {**self._row(row, there.procs, now, use), "app": None, "page": question, "pid": pid, "part_of": target["row"]["label"],
                    "folder": (target["row"]["session"] or {}).get("cwd"), "problems": why, "risks": self._risks(target, there),
                    "cautions": stop.cautions(target, there, cpu), "others": stop.left_out(target, there),
                    "free": sum(mb for mb, _ in freed), "free_estimated": any(e for _, e in freed)}

    def stop(self, page_id, kind, key, accept=()):
        """Stop what the person confirmed on a drawn page."""
        target = (kind, key)
        with self.lock, contextlib.closing(self.connect()) as con:
            then = self._confirmed(page_id, target)
            if then is None:
                why, name = ["This page is too old. Refresh it and try again."], self._name(page_id, target)
                if name:
                    stop.log(con, target, "refused", name=name, problems=why)
                return {"outcome": "refused", "problems": why}
            result, after, _ = self._stop_row(con, target, then, accept)
            if after:
                try:
                    self._draw(con, *after)
                except Exception as e:  # the stop is over, and what it did must reach the page
                    self.log("screen, after a stop: %s: %s" % (type(e).__name__, e))
            return result

    def _stop_row(self, con, target, then, accept=()):
        """One stop with everything around it but the drawing. Under `self.lock`.

        Gives the result for the page, the reading after it or None, and why nothing further may be stopped, from SERIES_ENDS, or None.
        """
        seen, failed = {}, False

        def look():
            nonlocal failed
            try:
                seen["reading"], owned = self._look(con)
            except machine.ReadError:
                failed = True
                raise
            return seen["reading"].procs, owned
        result = stop.run(con, target, then, look, self._status_now, self.me, accept, self.only)
        self.last = after = None
        before, seen = result.pop("pids", None), result.pop("seen", None)
        if before:  # look again, both to refresh the page and to see what is left
            result["still_there"] = None  # not known, until the PC has been read
            try:
                after = self._look(con)
                result["still_there"] = stop.still_there(before, seen, after[0].procs)
            except Exception as e:  # the stop is over, and what it did must reach the page
                self.log("screen, after a stop: %s: %s" % (type(e).__name__, e))
                after, failed = None, True
        return result, after, "unlogged" if stop.UNFINISHED in result["problems"] else "unreadable" if failed else None

    # ---------- several rows with one confirmation ----------

    def ask_several(self, page, rows):
        """Keep what a drawn page showed of these rows, under a number of its own. Takes no lock."""
        shown, targets = self.drawn.get(page), [(r["kind"], r["key"]) for r in rows]
        if shown is None or any(t not in shown for t in targets):
            raise store.Refused(TOO_OLD)
        if not targets or len(set(targets)) != len(targets):
            raise store.Refused("A row is missing or named twice.")
        if any(t[0] not in ("session", "leftover") or shown[t]["risks"] for t in targets):
            raise store.Refused(RISKY_ROWS)
        question = SEVERAL + self.new_id()
        self.offs[question] = threading.Event()
        self.several[question] = {t: shown[t] for t in targets}
        while len(self.several) > KEPT:
            self.offs.pop(self._drop(self.several), None)
        return {"question": question}

    def cancel_several(self, question):
        """Record that a person opened the question and said no."""
        terms = self.several.pop(question, None)
        if terms:  # one that is running keeps its event, or nothing could call it off any more
            self.offs.pop(question, None)
        names = {t: then["name"] for t, then in terms.items()} if terms else self._forgotten(question)
        with contextlib.closing(self.connect()) as con:
            self._log_all(con, names, "cancelled")
        return {}

    def _forgotten(self, question):
        """The names in a question about several rows that newer ones have replaced. Each only once."""
        return self.dropped.pop(question, {}) if question.startswith(SEVERAL) else {}

    def call_off(self, question):
        """Let no further row begin. Waits for nothing, neither for a lock nor for the database."""
        off = self.offs.get(question)
        if off:
            off.set()
        return {}

    def stop_several(self, question, rows, say, gone):
        """Stop the rows of a confirmed question, one after the other, and say what happens."""
        if not self.series.acquire(blocking=False):  # the question stays, so that it can be confirmed again
            raise store.Refused("Another series of stops is still running. Wait for its end and try again.")
        try:
            if self.closing.is_set():
                raise store.Refused(SERIES_ENDS["monitor-closing"])
            with contextlib.closing(self.connect()) as con:  # an error here leaves the question as it is
                terms = self.several.pop(question, None)  # whoever takes it out is the only one who can begin it
                if terms is None:
                    self._log_all(con, self._forgotten(question), "refused", problems=[TOO_OLD])
                    raise store.Refused(TOO_OLD)
                try:
                    if list(terms) != [(r["kind"], r["key"]) for r in rows]:  # the page has mixed up two questions
                        self._log_all(con, {t: then["name"] for t, then in terms.items()}, "refused", problems=[OTHER_ROWS])
                        raise store.Refused(OTHER_ROWS)
                    self._series(con, terms, self.offs[question], say, gone)
                finally:
                    self.offs.pop(question, None)
        finally:
            self.series.release()

    def _series(self, con, terms, off, say, gone):
        rows, done, told, end = list(terms), 0, 0, None  # how many rows have had their turn, and of how many the page knows the outcome
        self.waiting.clear()  # write_off leaves nothing here. Should it ever, the rows are not those of this series
        self.waiting.extend((t, terms[t]["name"]) for t in rows)
        try:
            for n, target in enumerate(rows):
                with self.lock:
                    end = ("monitor-closing" if self.closing.is_set() else "page-closed" if gone()
                           else "called-off" if off.is_set() else None)
                    if end:
                        break
                    say({"row": n, "begins": True})
                    self.waiting.popleft()
                    done, before = n + 1, con.total_changes
                    try:
                        result, _, halt = self._stop_row(con, target, terms[target])
                    except Exception as e:
                        self.log("screen, a series: %s" % type(e).__name__)
                        if con.total_changes == before:  # a stop is logged before anything ends, so nothing has ended
                            self.waiting.appendleft((target, terms[target]["name"]))
                            done = n
                        end = "unlogged" if isinstance(e, sqlite3.Error) else "failed"
                        break
                say({"row": n, **result})
                told = n + 1
                if halt:
                    end = halt
                    break
                time.sleep(0.05)  # so that another window can have its turn
        except OSError:  # of `say`, because an error of a row does not get this far: the page is gone
            end = "page-closed"
        except Exception as e:
            self.log("screen, a series: %s" % type(e).__name__)
            end = "failed"
        logged = self.write_off(con)
        if told == len(rows):
            end = None
        with contextlib.suppress(OSError):
            say({"end": end, "text": SERIES_ENDS[end] if end else "", "left": list(range(done, len(rows))), "logged": logged})

    def write_off(self, con=None):
        """Log every row that has not had its turn. Each one once, whoever comes first."""
        names = {}
        with contextlib.suppress(IndexError):
            while True:
                target, name = self.waiting.popleft()
                names[target] = name
        if not names:
            return True
        try:
            with contextlib.closing(self.connect()) if con is None else contextlib.nullcontext(con) as con:
                self._log_all(con, names, "cancelled")
            return True
        except sqlite3.Error as e:
            self.log("screen, a series: %s" % type(e).__name__)
            return False

    @staticmethod
    def _log_all(con, names, outcome, **more):
        if names:
            with store.transaction(con):
                for target, name in names.items():
                    stop.log(con, target, outcome, name=name, **more)

    def _confirmed(self, page_id, target):
        """What a person saw of a target, on a drawn page or in a question about one process."""
        return (self.drawn.get(page_id) or self.asked.get(page_id) or {}).get(target)

    def _drop(self, shown):
        """Let the oldest page or question go, and keep only the names of what it showed. Gives its number."""
        old, targets = shown.popitem(last=False)
        self.dropped[old] = {target: identity["name"] for target, identity in targets.items()}
        while len(self.dropped) > REMEMBERED:
            self.dropped.popitem(last=False)
        return old

    def _name(self, page_id, target):
        """The program of a target that a page or question showed, also when it is too old to act on. None for anything else."""
        then = self._confirmed(page_id, target)
        return then["name"] if then else self.dropped.get(page_id, {}).get(target)

    def _status_now(self, root):
        """By process and not by session ID, because a session that was ended leaves its old file behind."""
        pid, start = root
        for s in self.read_sessions()[0]:
            if s["pid"] == pid and abs(s["start"] - start) <= owners.SAME_START:
                return s["status"], s["status_at_ms"]
        return None, None

    def cancel(self, page_id, kind, key):
        """Record that a person opened the question and said no."""
        with contextlib.closing(self.connect()) as con:
            name = self._name(page_id, (kind, key))
            if name:
                stop.log(con, (kind, key), "cancelled", name=name)
        return {}

    # These two take no lock. They wait for no reading, and no stop waits for them or for the drive that they ask.

    def _on_page(self, page_id):
        shown = self.shown.get(page_id)
        if shown is None:
            raise store.Refused("This page is too old. Refresh it and try again.")
        return shown

    def open(self, what, page=None, kind=None, key=None, pid=None):
        """Show a folder or a program file in File Explorer. A request names what a drawn page showed, and never a path."""
        if what == "data":
            path = self.own_files()["folder"]
        else:
            rows, programs = self._on_page(page)
            path = rows.get((kind, key), (None,))[0] if what == "folder" else programs.get(pid, (None, None))[1]
            if not path:
                raise store.Refused("This page showed no %s for it." % ("folder" if what == "folder" else "file"))
        self.files.open(path, folder=what != "program")
        return {}

    def describe(self, page, kind, key):
        """The programs of one row of a drawn page, each once: its name, where its file is, what it says it is, and its processes."""
        rows, programs = self._on_page(page)
        if (kind, key) not in rows:
            raise store.Refused("This page did not show it.")
        found = {}
        for pid in rows[kind, key][1]:
            name, path = programs[pid]
            path = os.path.normpath(path) if path else ""  # Windows gives some of them with a .. inside
            found.setdefault((name, path.lower()), (name, path, []))[2].append(pid)
        said = iter(self.files.about([path for _, path, _ in found.values() if path]))
        out = []
        for name, path, pids in found.values():
            text, why = next(said) if path else (None, None)
            out.append({"name": name, "path": places.visible(path) or None, "text": text, "usual": None if text else places.USUAL.get(name), "why": why, "pids": pids})
        return {"programs": out}

    def keep_view(self, choices):
        """Remember how the person arranged the page."""
        with contextlib.closing(self.connect()) as con:
            store.keep_view(con, choices)
        return {}

    def history(self, days):
        with contextlib.closing(self.connect()) as con:
            return self.past.period(con, days, self.clock())

    def lines(self):
        with contextlib.closing(self.connect()) as con:
            return self.past.lines(con, self.clock())

    def record(self, do, number=None):
        """Start or cancel a short recording. It takes the rows from the newest page and leaves them as they are."""
        if do == "cancel":
            return self.recording.cancel(number)
        latest = self.latest
        if latest is None:
            raise store.Refused("The page has to be read once before a recording.")
        out = self.recording.start(latest[0])
        if out["state"] != "running":
            raise store.Refused("The last recording has not ended yet. Try again in a moment.")
        return out

    def settings(self):
        """Every setting with what a person needs to know about it, and where the tool keeps its files."""
        with contextlib.closing(self.connect()) as con:
            now = store.settings(con)
        rows = []
        for key, (default, low, high) in store.NUMBER_SETTINGS.items():
            name, unit, text = store.SETTING_TEXT[key]
            rows.append({"key": key, "name": name, "unit": unit, "text": text, "value": now[key], "default": default,
                         "low": low, "high": high, "command_only": key in store.COMMAND_ONLY})
        return {"numbers": rows, "never_stop": now["never_stop"], "never_stop_text": store.SETTING_TEXT["never_stop"][2],
                "files": self.own_files()}

    def change_setting(self, key, value):
        if key not in store.NUMBER_SETTINGS or key in store.COMMAND_ONLY:
            raise store.Refused("This setting cannot be changed here.")
        with contextlib.closing(self.connect()) as con:
            store.change_setting(con, key, value)
        self._changed()
        return self.settings()

    def change_never_stop(self, add, word, confirm):
        """Add or remove one word. The page never sends the whole list, because its copy may be old."""
        if not add and confirm is not True:
            raise store.Refused("Removing a word takes a protection away, so it has to be confirmed.")
        with contextlib.closing(self.connect()) as con:
            (store.add_never_stop if add else store.remove_never_stop)(con, word)
        self._changed()
        return self.settings()

    def _changed(self):
        """What was drawn before may offer a stop that is no longer allowed."""
        self.changes += 1
        self.last = None


def recent(con):
    """The last things done here or noticed by the collector, newest first."""
    rows = con.execute(
        "SELECT a.ts_ms, a.kind, a.outcome, "
        "CASE a.kind WHEN 'setting' THEN a.target_key ELSE COALESCE(s.title, o.label, "
        "CASE WHEN a.target_kind IN ('program', 'process') THEN a.target_key END, a.target_kind, '') END, a.would_free_mb, "
        "COALESCE(NULLIF(a.checks, '[]'), a.detail, '') FROM activity a "
        "LEFT JOIN session s ON a.target_kind = 'session' AND s.session_id = a.target_key "
        "LEFT JOIN owner o ON o.kind = a.target_kind AND o.key = a.target_key "
        "UNION ALL SELECT ts_ms, kind, NULL, '', NULL, COALESCE(detail, '') FROM event "
        "ORDER BY 1 DESC LIMIT ?", (RECENT,)).fetchall()
    return [dict(zip(("ts_ms", "kind", "outcome", "name", "free", "detail"), r)) for r in rows]


# ---------- the server ----------

class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # on Windows, True would let another program share the port

    def __init__(self, monitor, log=lambda text: None, port=0):
        super().__init__(("127.0.0.1", port), Handler)
        self.monitor, self.log = monitor, log
        self.token = secrets.token_urlsafe(32)
        self.host = "127.0.0.1:%d" % self.server_address[1]
        self.origin = "http://" + self.host
        self.asked = machine.awake_clock()
        self.answering = threading.Lock()  # held from the start of a stop until its answer is sent

    def server_bind(self):
        # Windows only: refuse to share the port even with a program that asks for it.
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    @property
    def url(self):
        return "%s/#%s" % (self.origin, self.token)

    def close_when_quiet(self, every_s=15):
        """Shut down once no page has asked for anything for a while."""
        done = threading.Event()

        def watch():
            while not done.wait(every_s):
                self.monitor.recording.expire()
                if machine.awake_clock() - self.asked > QUIET_MIN * usage.MINUTE and not self.monitor.lock.locked() and not self.monitor.series.locked():
                    self.shutdown()
                    return
        threading.Thread(target=watch, daemon=True).start()
        return done


def _fits(data, shape):
    """Whether a request holds exactly these fields, each of the right type."""
    return shape is not None and set(data) == set(shape) and all(type(data[k]) is t for k, t in shape.items())


class Handler(http.server.BaseHTTPRequestHandler):
    server_version, sys_version = "agent-resource-monitor", ""
    timeout = 30

    def log_message(self, *args):
        pass  # there may be no console, and addresses are nobody's business

    def _send(self, code, body, kind):
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for name, value in HEADERS.items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code, data):
        self._send(code, json.dumps(data).encode("utf-8"), "application/json")

    def _allowed(self, post):
        """Whether this request comes from our own page. Another website must never get past here."""
        origin = self.headers.get("Origin")
        if self.headers.get_all("Host") != [self.server.host] or (origin or self.server.origin) != self.server.origin:
            return False
        if post and (origin is None or self.headers.get("Content-Type") != "application/json"):
            return False
        return hmac.compare_digest((self.headers.get("X-Monitor-Token") or "").encode("utf-8"),
                                   self.server.token.encode("utf-8"))

    def _answer(self, work):
        self.server.asked = machine.awake_clock()
        try:
            self._json(200, work())
        except (ConnectionError, TimeoutError):
            pass  # the page was closed meanwhile
        except store.Refused as e:
            self._json(400, {"error": str(e)})
        except Exception as e:
            self.server.log("screen: %s: %s" % (type(e).__name__, e))
            self._json(500, {"error": str(e) if isinstance(e, machine.ReadError) else "It failed. See collector.log."})
        finally:
            self.server.asked = machine.awake_clock()

    def _gone(self):
        """Whether the page has closed its connection. It sends nothing more, so anything to read is its end."""
        try:
            return bool(select.select([self.connection], [], [], 0)[0]) and not self.connection.recv(1, socket.MSG_PEEK)
        except OSError:
            return True

    def _stream(self, question, rows):
        """One line of JSON for each thing that happens. The end of the connection ends the answer."""
        self.server.asked, begun = machine.awake_clock(), False

        def say(line):
            nonlocal begun
            self.server.asked = machine.awake_clock()
            if not begun:
                begun = True
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
                for name, value in HEADERS.items():
                    self.send_header(name, value)
                self.end_headers()
            self.wfile.write(json.dumps(line).encode("utf-8") + b"\n")
        try:
            self.server.monitor.stop_several(question, rows, say, self._gone)
            return
        except store.Refused as e:
            code, why = 400, str(e)
        except Exception as e:
            self.server.log("screen: %s: %s" % (type(e).__name__, e))
            code, why = 500, "It failed. See collector.log."
        if not begun:  # later no other answer can be given, and the page sees that the end is missing
            with contextlib.suppress(OSError):  # the page was closed meanwhile
                self._json(code, {"error": why})

    def do_GET(self):
        if self.path in FILES:  # the page itself holds nothing private
            if self.headers.get_all("Host") != [self.server.host]:
                return self._json(403, {"error": "refused"})
            name, kind = FILES[self.path]
            body = resources.files(__package__).joinpath("web", name).read_bytes()
            if self.path == "/":  # so that it does not change its colours after the first reading
                body = body.replace(b"<html ", b'<html data-theme="%s" ' % self.server.monitor.theme().encode("ascii"), 1)
            return self._send(200, body, kind)
        if not self._allowed(post=False):
            return self._json(403, {"error": "refused"})
        m = self.server.monitor
        work = {"/api/page": m.page, "/api/page?fresh": lambda: m.page(fresh=True), "/api/alive": dict, "/api/lines": m.lines,
                "/api/record": m.recording.status,
                "/api/settings": m.settings, **{"/api/history/%d" % d: lambda d=d: m.history(d) for d in history.PERIODS}}.get(self.path)
        return self._answer(work) if work else self._json(404, {"error": "not found"})

    def do_POST(self):
        # Read what was sent before any answer. Windows cuts the connection off if some is left unread.
        size = self.headers.get("Content-Length") or ""
        size = int(size) if size.isdecimal() and len(size) < 10 else 0
        body = self.rfile.read(min(size, 16 * MAX_BODY))
        if not self._allowed(post=True):
            return self._json(403, {"error": "refused"})
        monitor = self.server.monitor
        work = {"/api/stop": monitor.stop, "/api/ask": monitor.ask, "/api/cancel": monitor.cancel, "/api/view": monitor.keep_view,
                "/api/setting": monitor.change_setting, "/api/never-stop": monitor.change_never_stop,
                "/api/record": monitor.record,
                "/api/ask-several": lambda data: monitor.ask_several(**data), "/api/cancel-several": lambda data: monitor.cancel_several(**data),
                "/api/call-off": lambda data: monitor.call_off(**data), "/api/stop-several": lambda data: self._stream(**data),
                "/api/open": lambda data: monitor.open(**data), "/api/describe": lambda data: monitor.describe(**data)}.get(self.path)
        if work is None:
            return self._json(404, {"error": "not found"})
        try:
            if size > (16 * MAX_BODY if self.path in SEVERAL_ROWS else MAX_BODY):
                raise ValueError
            data = json.loads(body)
            if self.path == "/api/view":
                args = [data]
                if not store.valid_view(data):
                    raise ValueError
            elif self.path == "/api/open":
                args = [data]
                if not _fits(data, OPENS.get(data["what"])):
                    raise ValueError
            elif self.path in SEVERAL_ROWS:
                args = [data]
                if not _fits(data, SEVERAL_ROWS[self.path]) or not all(type(r) is dict and _fits(r, ROW) for r in data["rows"]):
                    raise ValueError
            elif self.path in ("/api/cancel-several", "/api/call-off"):
                args = [data]
                if not _fits(data, QUESTION):
                    raise ValueError
            elif self.path == "/api/describe":
                args = [data]
                if not _fits(data, DESCRIBE):
                    raise ValueError
            elif self.path == "/api/setting":
                args = [data["key"], data["value"]]
                if not isinstance(args[0], str):
                    raise ValueError
            elif self.path == "/api/never-stop":
                args = [data["add"], data["word"], data.get("confirm")]
                if not isinstance(args[0], bool) or not isinstance(args[1], str):
                    raise ValueError
            elif self.path == "/api/record":
                args = [data["do"], data.get("id")]
                if args[0] not in ("start", "cancel") or type(args[1]) not in (int, type(None)):
                    raise ValueError
            elif self.path == "/api/ask":
                args = [data["page"], data["pid"]]
                if not isinstance(args[0], str) or type(args[1]) is not int:
                    raise ValueError
            else:
                args = [data[k] for k in ("page", "kind", "key")]
                accept = data.get("accept", [])
                if not all(isinstance(a, str) for a in args) or not isinstance(accept, list) or not all(isinstance(a, str) for a in accept):
                    raise ValueError
                if self.path == "/api/stop":
                    args.append(accept)
        except (ValueError, KeyError, TypeError, RecursionError):
            return self._json(400, {"error": "bad request"})
        if self.path == "/api/stop-several":  # it writes its own answer, line by line
            return work(*args)
        if self.path not in ("/api/stop", "/api/cancel", "/api/cancel-several"):  # these can wait for the database, and a stop must not wait for them
            return self._answer(lambda: work(*args))
        with self.server.answering:
            return self._answer(lambda: work(*args))


def _when_input_closes(work):
    """Call work once whoever started this program closes its input, or is gone."""
    def wait():
        with contextlib.suppress(OSError):
            while os.read(0, 1024):  # not sys.stdin, whose lock would get in the way at exit
                pass
        work()
    threading.Thread(target=wait, daemon=True).start()


def serve(say, log, browser=True, monitor=None, until_input_closes=False):
    """Run until it is closed, or until no page is open any more."""
    with Server(monitor or Monitor(log=log), log) as server:
        done = server.close_when_quiet()
        say("The screen is at %s" % server.url)
        say("It closes by itself %d minutes after the page is closed. Ctrl+C closes it now." % QUIET_MIN)
        if until_input_closes:
            _when_input_closes(server.shutdown)
        if browser:
            webbrowser.open(server.url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            done.set()
            server.monitor.recording.cancel()
            # Let a stop that is under way finish and reach the page, and let no other begin.
            server.monitor.closing.set()
            until = time.monotonic() + CLOSING_S
            server.answering.acquire(timeout=CLOSING_S)
            if not server.monitor.series.acquire(timeout=max(0, until - time.monotonic())):
                server.monitor.write_off()  # the row under way hangs, and the rest will not have a turn
