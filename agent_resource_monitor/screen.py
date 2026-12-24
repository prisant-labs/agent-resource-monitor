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
import socket
import threading
import webbrowser
from importlib import resources

from . import collector, machine, owners, sessions, stop, store, usage

FRESH_S = 3               # two requests within this time share one reading
QUIET_MIN = 10            # close after this long without a request, not counting sleep
CLOSING_S = 90            # how long closing may wait for a stop that is under way
KEPT = 5                  # how many drawn pages can still be acted on
MAX_BODY = 4096
PROGRAMS = 8
BUSIEST = 3
SLOW_DAYS = 7
RECENT = 12
FILES = {"/": ("page.html", "text/html"), "/page.css": ("page.css", "text/css"),
         "/api.js": ("api.js", "text/javascript"), "/page.js": ("page.js", "text/javascript")}
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                               "img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
    "Cross-Origin-Resource-Policy": "same-origin", "Cross-Origin-Opener-Policy": "same-origin",
}
# The parts of the bar: owner kind -> group.
GROUPS = {"session": "sessions", "codex": "codex", "claude-desktop": "desktop", "browser": "browsers",
          "leftover": "leftovers"}


class Monitor:
    """What the page can ask for. Knows nothing about HTTP."""

    def __init__(self, connect=store.connect, read=machine.read, read_sessions=sessions.read, me=None, only=None,
                 log=lambda text: None):
        self.connect, self.read, self.read_sessions = connect, read, read_sessions
        self.me = os.getpid() if me is None else me
        self.log = log
        self.only = only  # for tests: the only root processes that may ever be stopped
        self.drawn = collections.OrderedDict()  # {page id: {(kind, key): identity}}
        self.lock = threading.Lock()  # one reading or stop at a time
        self.last = None  # (awake clock, page)

    def _look(self, con):
        """Read the PC and say who owns what. Returns (reading, owned)."""
        reading = self.read()
        found, _, _ = self.read_sessions()
        found = found + collector.remembered_sessions(con, reading.procs, found)
        return reading, owners.assign(reading.procs, found, reading.wall_ft, monitor_pid=self.me)[0]

    def page(self, fresh=False):
        """Everything the page shows."""
        with self.lock, contextlib.closing(self.connect()) as con:
            if self.last and not fresh and 0 <= machine.awake_clock() - self.last[0] < FRESH_S * 10_000_000:
                return self.last[1]
            return self._draw(con, *self._look(con))

    def _draw(self, con, reading, owned):
        settings, procs = store.settings(con), reading.procs
        use = usage.measure(reading, store.previous(con), settings["interval_min"])
        uss = {p: machine.uss_mb(procs[p]) for o in owned if o["kind"] in collector.USS_KINDS for p in o["pids"]}
        rows = collector.owner_rows(owned, reading, use, uss)
        now, m = machine.ft_to_ms(reading.wall_ft), reading.memory
        page_id = secrets.token_hex(8)
        self.drawn[page_id] = {(o["kind"], o["key"]): stop.identity(o, procs) for o in owned if o["kind"] in stop.KINDS}
        while len(self.drawn) > KEPT:
            self.drawn.popitem(last=False)

        groups = dict.fromkeys([*GROUPS.values(), "programs"], 0.0)
        for r in rows:
            groups[GROUPS.get(r["kind"], "programs")] += r["commit"]
        targets = {"session": [], "leftover": []}
        for r in rows:
            if r["kind"] in targets:
                why = stop.problems(r, owned, procs, settings["never_stop"], self.me)
                targets[r["kind"]].append(self._target(r, procs, now, why))
        helpers = collections.defaultdict(list)
        for r in rows:
            if r["kind"] == "codex":
                for h in collector.helper_rows(procs, r, use, uss):
                    helpers[h["name"]].append(h)
        programs = sorted((r for r in rows if r["kind"] in ("program", "browser", "claude-desktop")),
                          key=lambda r: -r["commit"])[:PROGRAMS]
        busiest = sorted((r for r in rows if r["cpu"]), key=lambda r: -r["cpu"])[:BUSIEST]
        last = store.last_sample(con)
        page = {
            "id": page_id, "at_ms": now, "memory": m, "groups": groups,
            "no_process": max(0.0, m["commit_used"] - sum(groups.values())),
            "warn_pct": settings["warn_commit_pct"], "idle_hours": settings["idle_hours"],
            "recorder": {"last_ms": last, "interval_min": settings["interval_min"],
                         "totals_ms": store.last_totals(con)},
            "cpu": use.machine_cpu,
            "busiest": [{"kind": r["kind"], "name": r["label"], "cpu": r["cpu"],
                         "program": _busiest_program(r["pids"], procs, use)} for r in busiest],
            "slowdowns": store.slowdowns(con, now - SLOW_DAYS * store.DAY_MS, now),
            "sessions": targets["session"], "leftovers": targets["leftover"],
            "codex": [_together(name, hs) for name, hs in helpers.items()],
            "programs": [{"name": r["label"], "commit": r["commit"], "ram": r["ram"], "cpu": r["cpu"],
                          "procs": r["procs"]} for r in programs],
            "activity": recent(con),
        }
        self.last = (machine.awake_clock(), page)
        return page

    @staticmethod
    def _target(r, procs, now, why):
        s = r["session"] or {}
        depth = {}
        tree = []
        for p in r["pids"]:
            parent = owners.linked(procs, p)
            depth[p] = depth.get(parent["pid"], -1) + 1 if parent else 0
            tree.append({"pid": p, "name": procs[p]["name"], "what": owners.package_from_cmdline(procs[p]["cmd"]),
                         "commit": procs[p]["priv"], "depth": depth[p]})
        since = s.get("status_at_ms")
        start = procs[r["pids"][0]]["start"]
        return {
            "kind": r["kind"], "key": r["key"], "label": r["label"], "detail": r["detail"], "folder": s.get("cwd"),
            "status": s.get("status"), "app": s.get("entrypoint"),
            "idle_ms": max(0, now - since) if since and s.get("status") == "idle" else None,
            "age_ms": max(0, now - machine.ft_to_ms(start)) if start else None,
            "commit": r["commit"], "ram": r["ram"], "free": r["uss"], "free_estimated": bool(r["uss_estimated"]),
            "cpu": r["cpu"], "tree": tree, "problems": why, "cautions": stop.cautions(r, procs, r["cpu"]),
        }

    def stop(self, page_id, kind, key):
        """Stop what the person confirmed on a drawn page."""
        target = (kind, key)
        with self.lock, contextlib.closing(self.connect()) as con:
            then = self.drawn.get(page_id, {}).get(target)
            if then is None:
                return {"outcome": "refused", "problems": ["This page is too old. Refresh it and try again."]}
            seen = {}

            def look():
                seen["reading"], owned = self._look(con)
                return seen["reading"].procs, owned
            result = stop.run(con, target, then, look, self._status_now, self.me, self.only)
            self.last = None
            before = result.pop("pids", None)
            if before:  # look again, both to refresh the page and to see what is left
                result["still_there"] = None  # not known, until the PC has been read
                try:
                    reading, owned = self._look(con)
                    result["still_there"] = stop.still_there(before, reading.procs)
                    self._draw(con, reading, owned)
                except Exception as e:  # the stop is over, and what it did must reach the page
                    self.log("screen, after a stop: %s: %s" % (type(e).__name__, e))
            return result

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
            if (kind, key) in self.drawn.get(page_id, {}):
                stop.log(con, (kind, key), "cancelled")
        return {}


def _busiest_program(pids, procs, use):
    """The name of the program that uses the most processor time among some processes."""
    names = collections.defaultdict(list)
    for p in pids:
        names[procs[p]["name"]].append(p)
    return max(names, key=lambda name: use.cpu(names[name]))


def _together(name, rows):
    """One helper over every Codex tree."""
    cpu = [h["cpu"] for h in rows if h["cpu"] is not None]
    return {"name": name, **{k: sum(h[k] for h in rows) for k in ("copies", "procs", "commit", "ram")},
            "cpu": sum(cpu) if cpu else None,
            "oldest_ms": min((h["oldest"] for h in rows if h["oldest"] is not None), default=None),
            "newest_ms": max((h["newest"] for h in rows if h["newest"] is not None), default=None)}


def recent(con):
    """The last things done here or noticed by the collector, newest first."""
    rows = con.execute(
        "SELECT a.ts_ms, a.kind, a.outcome, "
        "CASE a.kind WHEN 'setting' THEN a.target_key ELSE COALESCE(s.title, o.label, a.target_kind, '') END, a.would_free_mb, "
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
                if machine.awake_clock() - self.asked > QUIET_MIN * usage.MINUTE and not self.monitor.lock.locked():
                    self.shutdown()
                    return
        threading.Thread(target=watch, daemon=True).start()
        return done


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
        except Exception as e:
            self.server.log("screen: %s: %s" % (type(e).__name__, e))
            self._json(500, {"error": str(e) if isinstance(e, machine.ReadError) else "It failed. See collector.log."})
        finally:
            self.server.asked = machine.awake_clock()

    def do_GET(self):
        if self.path in FILES:  # the page itself holds nothing private
            if self.headers.get_all("Host") != [self.server.host]:
                return self._json(403, {"error": "refused"})
            name, kind = FILES[self.path]
            return self._send(200, resources.files(__package__).joinpath("web", name).read_bytes(), kind)
        if not self._allowed(post=False):
            return self._json(403, {"error": "refused"})
        m = self.server.monitor
        work = {"/api/page": m.page, "/api/page?fresh": lambda: m.page(fresh=True), "/api/alive": dict}.get(self.path)
        return self._answer(work) if work else self._json(404, {"error": "not found"})

    def do_POST(self):
        # Read what was sent before any answer. Windows cuts the connection off if some is left unread.
        size = self.headers.get("Content-Length") or ""
        size = int(size) if size.isdecimal() and len(size) < 10 else 0
        body = self.rfile.read(min(size, 16 * MAX_BODY))
        if not self._allowed(post=True):
            return self._json(403, {"error": "refused"})
        work = {"/api/stop": self.server.monitor.stop, "/api/cancel": self.server.monitor.cancel}.get(self.path)
        if work is None:
            return self._json(404, {"error": "not found"})
        try:
            if size > MAX_BODY:
                raise ValueError
            data = json.loads(body)
            args = [data[k] for k in ("page", "kind", "key")]
            if not all(isinstance(a, str) for a in args):
                raise ValueError
        except (ValueError, KeyError, TypeError, RecursionError):
            return self._json(400, {"error": "bad request"})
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
            # Let a stop that is under way finish and reach the page, and let no other begin.
            server.answering.acquire(timeout=CLOSING_S)
