"""The web server's defences, and what it tells the page. No test here ends a process."""

import contextlib
import http.client
import json
import os
import re
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from agent_resource_monitor import machine, places, screen, store

from .helpers import SECOND, SHELL_EXE, app, proc, reading, session, table
from .test_helpers_and_titles import TREE as CODEX_TREE
from .test_places import Asked
from .test_records import one, take
from .test_stop import KID, ORPHAN, ROOT, Fake

TITLE = "<img src=x onerror=alert(1)> \u201cq\u201d"


def of_kind(page, kind):
    return [r for r in page["rows"] if r["kind"] == kind]


class Case(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "monitor.db"
        self.rows, self.files = [ROOT, KID, ORPHAN, *CODEX_TREE], [session(ROOT, title=TITLE)]
        self.reads, self.places = 0, Asked()
        self.monitor = screen.Monitor(connect=lambda: store.connect(self.path), read=self.read, files=self.places.files(),
                                      own_files=lambda: {"folder": folder.name, "database": str(self.path), "log": folder.name + "\\collector.log"},
                                      read_sessions=lambda: (list(self.files), 0, set()), me=-1, only=set())
        self.server = screen.Server(self.monitor)
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        uss = mock.patch.object(machine, "uss_mb", lambda row: (row["ws"] / 2, False))
        uss.start()
        self.addCleanup(uss.stop)

    def read(self):
        self.reads += 1
        return reading(table(*self.rows), at_s=self.reads)

    def ask(self, method, path, body=None, **headers):
        """One request. A header given as None is left out."""
        all_headers = {"Host": self.server.host, "X-Monitor-Token": self.server.token}
        if method == "POST":
            all_headers |= {"Origin": self.server.origin, "Content-Type": "application/json"}
        all_headers |= {k.replace("_", "-"): v for k, v in headers.items()}
        con = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        with contextlib.closing(con):
            con.putrequest(method, path, skip_host=True)
            raw = b"" if body is None else body if isinstance(body, bytes) else json.dumps(body).encode()
            for k, v in all_headers.items():
                if v is not None:
                    con.putheader(k, v)
            if body is not None and "Content-Length" not in all_headers:
                con.putheader("Content-Length", str(len(raw)))
            con.endheaders(raw)
            answer = con.getresponse()
            text = answer.read()
            return answer.status, json.loads(text) if answer.getheader("Content-Type").startswith("application/json") else text, answer

    def activity(self):
        with contextlib.closing(store.connect(self.path)) as con:
            return con.execute("SELECT outcome, target_kind, target_key FROM activity ORDER BY id").fetchall()


class Defences(Case):

    def test_data_needs_the_token_the_host_and_no_other_origin(self):
        self.assertEqual(self.ask("GET", "/api/page")[0], 200)
        for bad in ({"X_Monitor_Token": None}, {"X_Monitor_Token": "x"}, {"X_Monitor_Token": "\u00e9"}, {"Host": "evil.example"},
                    {"Host": "localhost:%d" % self.server.server_address[1]}, {"Host": None}, {"Origin": "https://evil.example"},
                    {"Origin": "null"}):
            before = self.reads
            self.assertEqual((self.ask("GET", "/api/page", **bad)[0], self.reads), (403, before), bad)

    def test_a_stop_needs_all_of_it_and_json(self):
        page = self.ask("GET", "/api/page")[1]["id"]
        body = {"page": page, "kind": "session", "key": "s1"}
        for path in ("/api/stop", "/api/cancel", "/api/ask", "/api/ask-several", "/api/stop-several", "/api/cancel-several", "/api/call-off"):
            for bad in ({"X_Monitor_Token": None}, {"Host": "evil.example"}, {"Origin": None}, {"Origin": "https://evil.example"},
                        {"Content_Type": "text/plain"}, {"Content_Type": None}):
                self.assertEqual(self.ask("POST", path, body, **bad)[0], 403, bad)
            self.assertIn(self.ask("GET", path)[0], (403, 404))
        self.assertEqual(self.activity(), [])

    def test_a_malformed_stop_is_refused(self):
        good = {"page": "x", "kind": "session", "key": "s1"}
        for bad in (b"", b"{", b"[]", b"1", {"page": "x"}, {**good, "key": 5}, {**good, "key": ["s1"]}, {**good, "key": "x" * 5000}, b"[" * 4000):
            self.assertEqual(self.ask("POST", "/api/stop", bad)[0], 400, bad)
        self.assertEqual(self.ask("POST", "/api/stop", good, Content_Length="-5")[0], 400)
        self.assertEqual(self.ask("POST", "/api/other", good)[0], 404)

    def test_the_page_itself_holds_nothing_private_and_loads_nothing_from_elsewhere(self):
        for path in screen.FILES:
            status, text, answer = self.ask("GET", path, X_Monitor_Token=None)
            self.assertEqual(status, 200)
            self.assertNotIn(self.server.token.encode(), text)
            text = text.replace(b"http://www.w3.org/2000/svg", b"")  # the name of a format, which nothing opens
            self.assertNotRegex(text, rb"https?://|innerHTML|insertAdjacentHTML|document\.write|eval\(")
            self.assertIn("default-src 'none'", answer.getheader("Content-Security-Policy"))
            self.assertNotIn("unsafe", answer.getheader("Content-Security-Policy"))
            self.assertEqual((answer.getheader("Cache-Control"), answer.getheader("Access-Control-Allow-Origin")), ("no-store", None))
        for path in ("/../store.py", "/web/page.js", "/api", "//evil.example", "/page.js?x"):
            self.assertEqual(self.ask("GET", path)[0], 404, path)
        self.assertEqual(self.ask("GET", "/", Host="evil.example")[0], 403)
        self.assertEqual((answer.getheader("X-Content-Type-Options"), answer.getheader("Referrer-Policy")), ("nosniff", "no-referrer"))
        self.assertEqual(answer.getheader("Content-Security-Policy"), "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "connect-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")

    def test_a_refusal_arrives_even_when_the_body_is_late(self):
        for size in (10, 5000):
            with socket.create_connection(self.server.server_address, timeout=10) as s:
                s.sendall(b"POST /api/stop HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n" % size)
                time.sleep(0.05)
                s.sendall(b"x" * size)
                self.assertIn(b" 403 ", s.makefile("rb").readline())

    def test_it_listens_on_this_pc_only_and_shares_its_port_with_nobody(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        with self.assertRaises(OSError):
            screen.Server(self.monitor, port=self.server.server_address[1])

    def test_an_error_says_nothing_about_the_inside(self):
        lines = []
        self.server.log = lines.append
        with mock.patch.object(self.monitor, "page", side_effect=RuntimeError("E:\\secret")):
            status, data, _ = self.ask("GET", "/api/page")
        self.assertEqual((status, "secret" in str(data), len(lines)), (500, False, 1))


class Page(Case):

    def get(self):
        return self.ask("GET", "/api/page?fresh")[1]

    def test_what_it_holds(self):
        page = self.get()
        s, = of_kind(page, "session")
        self.assertEqual((s["key"], s["label"], s["folder"], s["status"], s["commit"], s["problems"]),
                         ("s1", TITLE, "E:\\demo", "idle", 305, []))
        self.assertEqual([(p["name"], p["what"], p["depth"]) for p in s["tree"]], [("claude.exe", "", 0), ("cmd.exe", "@playwright/mcp", 1)])
        self.assertEqual([x["detail"] for x in of_kind(page, "leftover")], ["mcp-server"])
        self.assertEqual({h["name"]: h["copies"] for r in of_kind(page, "codex") for h in r["helpers"]}["@playwright/mcp"], 2)
        self.assertAlmostEqual(sum(page["groups"].values()), sum(r["priv"] for r in table(*self.rows).values()))
        for app, mb in page["groups"].items():  # one colour and one filter for each
            self.assertAlmostEqual(mb, sum(r["commit"] for r in page["rows"] if r["app"] == app))
        self.assertIsNone(page["recorder"]["last_ms"])
        self.assertIsNone(s["cpu"])

    def test_the_list_holds_every_owner_and_adds_up_to_the_headline(self):
        self.rows += [proc(700, 100, "chatgpt.exe", priv=0.4), proc(701, 700, "chatgpt.exe", priv=7), proc(702, 100, "firefox.exe", priv=3),
                      proc(703, 100, "tiny.exe", priv=0.01)]
        self.monitor.me = 703
        page = self.get()
        everyone = table(*self.rows)
        self.assertEqual(sorted(p["pid"] for r in page["rows"] for p in r["tree"]), sorted(set(everyone) - {0}))
        held = sum(r["commit"] for r in page["rows"])
        self.assertAlmostEqual(held, sum(p["commit"] for r in page["rows"] for p in r["tree"]))
        self.assertGreater(page["no_process"], 0)
        self.assertAlmostEqual(held + page["no_process"], page["memory"]["commit_used"])
        self.assertEqual({(r["label"], r["app"]) for r in page["rows"] if r["kind"] not in ("session", "leftover", "codex")},
                         {("chatgpt.exe", "chatgpt"), ("Firefox", "browsers"), ("This monitor", "other"), ("explorer.exe", "other"), ("system", "other")})
        chat, = (r for r in page["rows"] if r["label"] == "chatgpt.exe")
        self.assertEqual([(p["pid"], p["depth"]) for p in chat["tree"]], [(600, 0), (701, 0), (700, 0)], "processes of one name are no tree")

    def test_memory_that_was_read_before_the_total_can_exceed_it(self):
        self.rows.append(proc(700, 100, "huge.exe", priv=5000))
        page = self.get()
        self.assertEqual(page["no_process"], 0)
        self.assertGreater(sum(r["commit"] for r in page["rows"]), page["memory"]["commit_used"])

    def test_every_row_can_be_stopped_or_says_why_not(self):
        self.rows.append(proc(800, 100, "editor.exe", exe="C:\\Program Files\\E\\editor.exe"))
        rows = self.get()["rows"]
        self.assertTrue(all(r["problems"] or "risks" in r for r in rows))
        risks = {r["key"] if r["kind"] == "program" else r["kind"]: [q["code"] for q in r["risks"]] for r in rows if not r["problems"]}
        self.assertEqual({k: risks[k] for k in ("session", "leftover", "codex", "editor.exe")},
                         {"session": [], "leftover": [], "codex": ["codex"], "editor.exe": ["unsaved"]})
        self.assertNotIn("explorer.exe", risks)
        self.assertNotIn("free", next(r for r in rows if r["key"] == "editor.exe"), "not known, and never shown as 0")

    def test_no_command_line_reaches_the_page(self):
        for pid, parent in ((700, 301), (701, 100)):  # in a session, and on its own
            self.rows.append(proc(pid, parent, "python.exe", cmd="python.exe C:\\ZZMARKERZZ\\ZZMARKERZZ.py --key ZZMARKERZZ", exe="C:\\ZZMARKERZZ\\python.exe"))
        self.assertNotIn("ZZMARKERZZ", json.dumps(self.get()))

    def test_the_figures_a_person_decides_by(self):
        page = self.get()
        s, now = of_kind(page, "session")[0], page["at_ms"]
        self.assertEqual((s["free"], s["free_estimated"], s["started_by"]), (ROOT["ws"] / 2 + KID["ws"] / 2, False, session(ROOT)["entrypoint"]))
        self.assertEqual(s["idle_ms"], now - 1 if session(ROOT)["status_at_ms"] == 1 else now - session(ROOT)["status_at_ms"])
        self.assertEqual(s["status_at_ms"], session(ROOT)["status_at_ms"])
        self.assertEqual([p["commit"] for p in s["tree"]], [ROOT["priv"], KID["priv"]])
        self.assertEqual(s["age_ms"], now - machine.ft_to_ms(ROOT["start"]))
        self.assertEqual(page["idle_hours"], 24)
        self.files = [session(ROOT, status="busy", title="  ")]
        s, = of_kind(self.get(), "session")
        self.assertEqual((s["idle_ms"], [r["code"] for r in s["risks"]], s["label"]), (None, ["working"], "Untitled session"))
        self.assertEqual(s["status_at_ms"], session(ROOT)["status_at_ms"], "also without a time of being idle")

    def test_what_the_page_offers_no_button_for(self):
        with contextlib.closing(store.connect(self.path)) as con:
            store.change_setting(con, "never_stop", ["demo"])
        self.assertEqual(of_kind(self.get(), "session")[0]["problems"], ["It is on your never-stop list."])
        self.rows.append(proc(900, 302, "python.exe", 1))
        self.monitor.me = 900
        s, = of_kind(self.get(), "session")
        self.assertIn("This monitor runs inside it.", s["problems"])
        self.assertNotIn(900, [p["pid"] for p in s["tree"]])

    def test_the_names_in_the_activity_list(self):
        with contextlib.closing(store.connect(self.path)) as con:
            store.change_setting(con, "idle_hours", 12)
        self.assertEqual([(a["kind"], a["name"]) for a in self.get()["activity"]], [("setting", "idle_hours")])

    def test_requests_close_together_share_a_reading_unless_asked(self):
        self.ask("GET", "/api/page")
        self.ask("GET", "/api/page")
        self.assertEqual(self.reads, 1)
        self.monitor.last = (self.monitor.last[0] - (screen.FRESH_S + 1) * SECOND, self.monitor.last[1])
        self.ask("GET", "/api/page")
        self.assertEqual(self.reads, 2, "an old reading is not shown again")
        self.reads = 1
        self.get()
        self.assertEqual(self.reads, 2)

    def test_cpu_is_since_the_last_sample_and_nothing_is_stored(self):
        with contextlib.closing(store.connect(self.path)) as con:
            take(con, reading(table(*self.rows)), self.files)
            before = con.execute("SELECT (SELECT COUNT(*) FROM sample), (SELECT cpu FROM proc_counter WHERE pid = 301)").fetchone()
            self.rows[0] = dict(ROOT, cpu=5 * SECOND)
            s, = of_kind(self.get(), "session")
            self.assertEqual((s["cpu"], [p["cpu"] for p in s["tree"]]), (50, [50, 0]))
            con.execute("DELETE FROM proc_counter WHERE pid = 302")
            s, = of_kind(self.get(), "session")
            self.assertEqual([p["cpu"] for p in s["tree"]], [25, None], "not known is not zero")
            self.assertEqual(con.execute("SELECT (SELECT COUNT(*) FROM sample), (SELECT cpu FROM proc_counter WHERE pid = 301)").fetchone(), before)

    def test_a_read_that_fails_says_so(self):
        with mock.patch.object(self.monitor, "read", side_effect=machine.ReadError("the process query took too long")):
            self.assertEqual(self.ask("GET", "/api/page")[:2], (500, {"error": "the process query took too long"}))


class Combined(Case):

    def test_nobody_can_stop_the_summary_or_read_it_without_the_token(self):
        page = self.ask("GET", "/api/page")[1]
        self.assertTrue(page["combined"]["procs"])
        for kind, key in (("combined", ""), ("combined", "desktop"), ("desktop", ""), ("codex", "desktop"), ("unknown", "")):
            status, answer, _ = self.ask("POST", "/api/stop", {"page": page["id"], "kind": kind, "key": key, "accept": ["codex", "unsaved", "below"]})
            self.assertEqual((status, answer["outcome"], answer["problems"]), (200, "refused", ["This page is too old. Refresh it and try again."]))
        self.assertEqual(self.activity(), [], "what no page ever showed leaves no trace")
        self.assertEqual(self.ask("GET", "/api/page", X_Monitor_Token=None)[0], 403)

    def test_the_list_and_its_targets_do_not_depend_on_it(self):
        def plain(page):
            return json.loads(json.dumps([{k: v for k, v in r.items() if k != "helpers"} for r in page["rows"]]))
        whole, logged = self.monitor.page(fresh=True), []
        self.monitor.log = logged.append
        for broken in ("find", "view"):
            self.reads = 0  # the same moment again
            with mock.patch.object(screen.origins, broken, side_effect=KeyError("CANARY")):
                page = self.monitor.page(fresh=True)
            self.assertIsNone(page["combined"])
            self.assertEqual(plain(page), plain(whole))
            self.assertEqual(set(self.monitor.drawn[page["id"]]), set(self.monitor.drawn[whole["id"]]))
        self.assertEqual(logged, ["ChatGPT and Codex together: KeyError"] * 2)

    def test_it_holds_no_number_of_a_process_and_no_command(self):
        def keys(value):
            if isinstance(value, dict):
                return {k for k in value} | {k for v in value.values() for k in keys(v)}
            return {k for v in value for k in keys(v)} if isinstance(value, list) else set()
        combined = self.ask("GET", "/api/page")[1]["combined"]
        self.assertFalse({"pid", "pids", "tree", "cmd", "exe", "start", "problems", "risks", "session", "label"} & keys(combined))
        self.assertNotIn("app-server", json.dumps(combined))


class View(Case):

    CHOSEN = {"tab": "activity", "app": "chatgpt", "state": "long", "group": "parent", "rows": "compact", "theme": "dark", "nav": "narrow"}

    def view(self):
        return self.ask("GET", "/api/page")[1]["view"]

    def test_the_choices_are_there_after_a_restart_and_in_a_page_that_was_already_drawn(self):
        self.assertEqual(self.view(), {"tab": "overview", "app": "all", "state": "any", "group": "none", "rows": "comfortable", "theme": "windows", "nav": "wide"})
        self.assertEqual(self.ask("POST", "/api/view", self.CHOSEN)[:2], (200, {}))
        self.assertEqual((self.view(), self.reads), (self.CHOSEN, 1))
        self.monitor.last = None
        again = screen.Monitor(connect=self.monitor.connect, read=self.read, read_sessions=self.monitor.read_sessions, me=-1, only=set())
        self.assertEqual(again.page()["view"], self.CHOSEN)
        self.assertEqual(self.activity(), [], "an arrangement is not an action")

    def test_only_known_words_are_kept(self):
        for bad in (b"", b"[]", {}, {**self.CHOSEN, "search": "secret"}, {**self.CHOSEN, "tab": "secret"}, {**self.CHOSEN, "app": ["all"]},
                    {**self.CHOSEN, "rows": None}):
            self.assertEqual(self.ask("POST", "/api/view", bad)[0], 400, bad)
        with contextlib.closing(store.connect(self.path)) as con:
            self.assertIsNone(store.note(con, "view"))
            for kept in ("text", {"tab": "now"}, {"tab": "gone", "app": ["x"], "group": "app"}):
                store.set_note(con, "view", kept)
                self.assertEqual(self.view()["tab"], "overview")
        self.assertEqual(self.view()["group"], "app")

    def test_the_page_opens_in_the_chosen_theme(self):
        def opened():
            status, text, _ = self.ask("GET", "/", X_Monitor_Token=None)
            self.assertEqual(status, 200)
            return re.findall(rb'<html data-theme="([^"]*)" lang="en">', text)
        self.assertEqual(opened(), [b"windows"])
        self.ask("POST", "/api/view", {"theme": "dark"})
        self.assertEqual((opened(), self.reads), ([b"dark"], 0))
        with contextlib.closing(store.connect(self.path)) as con:
            store.set_note(con, "view", {"theme": '"><script>'})
        self.assertEqual(opened(), [b"windows"], "only known words get into the page")

        def broken():
            raise OSError("no database")
        self.monitor.connect = broken
        self.assertEqual(opened(), [b"windows"], "the page has to open so that it can say what is wrong")

    def test_two_windows_keep_each_others_choices(self):
        self.ask("POST", "/api/view", {"group": "folder", "rows": "compact"})
        self.ask("POST", "/api/view", {"app": "codex"})
        self.assertEqual(self.view(), {"tab": "overview", "app": "codex", "state": "any", "group": "folder", "rows": "compact", "theme": "windows", "nav": "wide"})

    def test_it_does_not_hold_up_a_stop(self):
        with self.server.answering:
            self.assertEqual(self.ask("POST", "/api/view", self.CHOSEN)[0], 200)

    def test_it_needs_what_a_stop_needs(self):
        for bad in ({"X_Monitor_Token": None}, {"Host": "evil.example"}, {"Origin": None}, {"Origin": "https://evil.example"}, {"Content_Type": "text/plain"}):
            self.assertEqual(self.ask("POST", "/api/view", self.CHOSEN, **bad)[0], 403, bad)


class Charts(Case):

    def test_what_the_page_asks_for(self):
        with contextlib.closing(store.connect(self.path)) as con:
            ts = take(con, reading(table(*self.rows)), self.files)
        self.monitor.clock = lambda: ts + 1000
        for days in (1, 7, 90):
            status, got, _ = self.ask("GET", "/api/history/%d" % days)
            self.assertEqual((status, len(got["steps"]), got["largest"][0]["label"]), (200, 1, TITLE))
        self.assertIn("session|s1", self.ask("GET", "/api/lines")[1]["lines"])
        self.assertEqual(self.reads, 0, "no chart reads the PC")
        for path in ("/api/history", "/api/history/2", "/api/history/1?x", "/api/history/"):
            self.assertEqual(self.ask("GET", path)[0], 404, path)
        for path in ("/api/history/1", "/api/lines", "/api/settings"):
            self.assertEqual(self.ask("GET", path, X_Monitor_Token=None)[0], 403, path)

    def test_a_chart_waits_for_no_reading_and_no_stop(self):
        with self.monitor.lock, self.server.answering:
            self.assertEqual(self.ask("GET", "/api/history/90")[0], 200)
            self.assertEqual(self.ask("GET", "/api/lines")[0], 200)


class Settings(Case):

    def send(self, path, **body):
        return self.ask("POST", path, body)[:2]

    def stored(self):
        with contextlib.closing(store.connect(self.path)) as con:
            return store.settings(con)

    def log(self):
        with contextlib.closing(store.connect(self.path)) as con:
            return [(k, json.loads(d)) for k, d in con.execute("SELECT target_key, detail FROM activity ORDER BY id")]

    def test_every_setting_is_explained(self):
        got = self.ask("GET", "/api/settings")[1]
        self.assertEqual({r["key"] for r in got["numbers"]} | {"never_stop"}, set(store.DEFAULTS))
        self.assertEqual(set(store.SETTING_TEXT), set(store.DEFAULTS))
        self.assertTrue(all(r["name"] and r["unit"] and r["text"] and r["low"] <= r["value"] <= r["high"] for r in got["numbers"]))
        self.assertEqual({r["key"] for r in got["numbers"] if r["command_only"]}, {"retention_days", "title_days"})

    def test_the_files_of_the_tool_are_named(self):
        folder = str(self.path.parent)
        self.assertEqual(self.ask("GET", "/api/settings")[1]["files"], {"folder": folder, "database": folder + "\\monitor.db", "log": folder + "\\collector.log"})

    def test_a_number_is_changed_at_once_and_logged_once(self):
        page = self.ask("GET", "/api/page")[1]
        self.assertEqual(page["idle_hours"], 24)
        status, got = self.send("/api/setting", key="idle_hours", value=2)
        self.assertEqual((status, next(r["value"] for r in got["numbers"] if r["key"] == "idle_hours")), (200, 2))
        self.assertEqual(self.ask("GET", "/api/page")[1]["idle_hours"], 2, "the next page is not the old one")
        self.send("/api/setting", key="idle_hours", value=2)
        self.assertEqual(self.log(), [("idle_hours", {"from": 24, "to": 2})])

    def test_an_interval_from_before_a_restart_does_not_count(self):
        with contextlib.closing(store.connect(self.path)) as con:
            take(con, reading(table(*self.rows), boot=5), self.files)
            store.set_note(con, "watched_min", 45)
        self.reads = 40 * 60 - 1
        self.assertEqual(self.ask("GET", "/api/page?fresh")[1]["recorder"]["interval_min"], 5)

    def test_a_shorter_interval_does_not_make_the_recorder_look_late(self):
        self.send("/api/setting", key="interval_min", value=60)
        with contextlib.closing(store.connect(self.path)) as con:
            take(con, reading(table(*self.rows)), self.files)
        self.send("/api/setting", key="interval_min", value=5)
        self.reads = 40 * 60 - 1  # the next reading comes 40 minutes after the sample
        self.assertEqual(self.ask("GET", "/api/page?fresh")[1]["recorder"]["interval_min"], 45)

    def test_a_value_out_of_range_is_refused_with_the_range(self):
        for value in (0, 61, 5.5, 5.0, True, "7", None, [], -1):
            self.assertEqual(self.send("/api/setting", key="interval_min", value=value),
                             (400, {"error": "interval_min must be a whole number from 1 to 60."}), value)
        self.assertEqual((self.stored(), self.log()), (store.DEFAULTS, []))

    def test_what_deletes_history_cannot_be_changed_here(self):
        for key in ("retention_days", "title_days", "never_stop", "nonsense", ""):
            self.assertEqual(self.send("/api/setting", key=key, value=1), (400, {"error": "This setting cannot be changed here."}))
        self.assertEqual((self.stored(), self.log()), (store.DEFAULTS, []))

    def test_a_word_protects_from_the_next_page_on(self):
        self.assertEqual(of_kind(self.ask("GET", "/api/page")[1], "session")[0]["problems"], [])
        status, got = self.send("/api/never-stop", add=True, word="  Demo ")
        self.assertEqual((status, got["never_stop"]), (200, ["Demo"]))
        self.assertEqual(of_kind(self.ask("GET", "/api/page")[1], "session")[0]["problems"], ["It is on your never-stop list."])
        self.send("/api/never-stop", add=True, word="demo")
        self.assertEqual(self.log(), [("never_stop", {"added": "Demo"})], "the same word is not added twice")

    def test_a_page_with_an_old_copy_of_the_list_removes_nobody_elses_word(self):
        with contextlib.closing(store.connect(self.path)) as con:
            store.change_setting(con, "never_stop", ["one"])
            self.ask("GET", "/api/settings")
            store.add_never_stop(con, "two")
        self.send("/api/never-stop", add=True, word="three")
        self.assertEqual(self.stored()["never_stop"], ["one", "two", "three"])

    def test_a_word_is_removed_only_when_that_is_confirmed(self):
        self.send("/api/never-stop", add=True, word="demo")
        for confirm in (None, False, 1, "true"):
            status, got = self.send("/api/never-stop", add=False, word="demo", confirm=confirm)
            self.assertEqual((status, "confirmed" in got["error"], self.stored()["never_stop"]), (400, True, ["demo"]))
        self.assertEqual(self.send("/api/never-stop", add=False, word="demo", confirm=True)[1]["never_stop"], [])
        self.assertEqual(self.log()[-1], ("never_stop", {"removed": "demo"}))

    def test_words_that_would_protect_nothing_or_everything(self):
        for word in ("", "   ", "a\nb", "\x00", "x" * 101):
            self.assertEqual(self.send("/api/never-stop", add=True, word=word)[0], 400, word)
        for body in ({"add": True}, {"add": "yes", "word": "x"}, {"add": True, "word": 5}, {"word": "x"}):
            self.assertEqual(self.ask("POST", "/api/never-stop", body)[0], 400, body)
        self.assertEqual(self.stored()["never_stop"], [])

    def test_a_change_needs_what_a_stop_needs_and_does_not_hold_one_up(self):
        for path, body in (("/api/setting", {"key": "idle_hours", "value": 3}), ("/api/never-stop", {"add": True, "word": "x"})):
            for bad in ({"X_Monitor_Token": None}, {"Host": "evil.example"}, {"Origin": None}, {"Origin": "https://evil.example"}, {"Content_Type": "text/plain"}):
                self.assertEqual(self.ask("POST", path, body, **bad)[0], 403, bad)
            self.assertEqual(self.log(), [])
        with self.server.answering:
            self.assertEqual(self.ask("POST", "/api/setting", {"key": "idle_hours", "value": 3})[0], 200)

    def test_a_change_in_the_middle_of_a_page_does_no_harm(self):
        self.monitor.page()
        real, monitor = screen.machine.awake_clock, self.monitor

        def clock():
            monitor._changed()
            return real()
        with mock.patch.object(screen.machine, "awake_clock", clock):
            self.assertIn("rows", monitor.page())

    def test_a_reading_that_began_before_a_change_is_not_shown_again(self):
        real, monitor = self.monitor.read_sessions, self.monitor

        def change():
            monitor.read_sessions = real
            monitor.change_setting("idle_hours", 5)
            return real()
        before = screen.store.settings

        def settings(con):  # the change comes right after the page has read the settings
            got = before(con)
            if screen.store.settings is settings:
                screen.store.settings = before
                change()
            return got
        with mock.patch.object(screen.store, "settings", settings):
            self.assertEqual(monitor.page()["idle_hours"], 24)
        self.assertIsNone(monitor.last)
        self.assertEqual(monitor.page()["idle_hours"], 5)


class Opening(Case):
    """File Explorer opens what a drawn page showed, and nothing else."""
    EDITOR = proc(800, 100, "editor.exe", exe="C:\\Apps\\E, 2\\editor.exe")

    def setUp(self):
        super().setUp()
        self.rows += [self.EDITOR, proc(801, 100, "hidden.exe")]
        self.places.there["C:\\Apps\\E, 2\\editor.exe"] = types.SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0, st_size=1, st_mtime_ns=1)

    def draw(self):
        return self.ask("GET", "/api/page?fresh")[1]["id"]

    def open(self, **body):
        return self.ask("POST", "/api/open", body)[:2]

    def test_the_folder_of_a_row_a_program_and_the_data(self):
        page = self.draw()
        self.assertEqual(self.open(what="folder", page=page, kind="session", key="s1"), (200, {}))
        self.assertEqual(self.open(what="program", page=page, pid=800), (200, {}))
        self.assertEqual(self.open(what="data"), (200, {}))
        self.assertEqual(self.places.opened, [("E:\\demo", False), ("C:\\Apps\\E, 2\\editor.exe", True), (self.monitor.own_files()["folder"], False)])
        self.assertEqual(self.activity(), [], "it is no action on anything that runs")

    def test_a_request_of_another_shape_or_with_a_path(self):
        page = self.draw()
        folder, program, data = {"what": "folder", "page": page, "kind": "session", "key": "s1"}, {"what": "program", "page": page, "pid": 800}, {"what": "data"}
        for good in (folder, program, data):
            for bad in ({**good, "path": "C:\\Windows"}, {**good, "folder": "C:\\Windows"}, {**good, "accept": []}, {**good, "what": "file"}, {**good, "what": None}, {**good, "what": ["data"]},
                        *({k: v for k, v in good.items() if k != left} for left in good)):
                self.assertEqual(self.ask("POST", "/api/open", bad)[:2], (400, {"error": "bad request"}), bad)
        for bad in ({**folder, "page": 5}, {**folder, "key": ["s1"]}, {**folder, "kind": None}, {**folder, "pid": 301}, {**program, "pid": "800"}, {**program, "pid": True}, {**program, "pid": 800.0},
                    {**program, "kind": "program", "key": "editor.exe"}, b"", b"[]", b"1", b'"data"', b"null", b"["):
            self.assertEqual(self.ask("POST", "/api/open", bad)[:2], (400, {"error": "bad request"}), bad)
        self.assertEqual((self.places.opened, self.places.looked), ([], []))

    def test_what_no_page_showed_is_refused(self):
        page = self.draw()
        self.rows.append(proc(900, 100, "later.exe", exe="C:\\Apps\\later.exe"))
        self.draw()
        old, missing = "This page is too old. Refresh it and try again.", "This page showed no %s for it."
        for body, why in (({"page": "made-up", "kind": "session", "key": "s1"}, old), ({"page": page, "kind": "session", "key": "s2"}, missing), ({"page": page, "kind": "program", "key": "editor.exe"}, missing),
                          ({"page": page, "kind": "folder", "key": "E:\\demo"}, missing), ({"page": page, "kind": "leftover", "key": "500-%d" % ORPHAN["start"]}, missing)):
            self.assertEqual(self.open(what="folder", **body), (400, {"error": why.replace("%s", "folder")}), body)
        for body, why in (({"page": "made-up", "pid": 800}, old), ({"page": page, "pid": 900}, missing), ({"page": page, "pid": 801}, missing), ({"page": page, "pid": 0}, missing), ({"page": page, "pid": 99}, missing)):
            self.assertEqual(self.open(what="program", **body), (400, {"error": why.replace("%s", "file")}), body)
        self.assertEqual((self.places.opened, self.places.looked), ([], []))

    def test_it_is_the_place_that_the_page_showed_also_when_it_changed_since(self):
        first = self.draw()
        self.files = [{**session(ROOT), "cwd": "E:\\other"}]
        self.rows[-2] = {**self.EDITOR, "exe": "C:\\Apps\\other.exe"}
        second = self.draw()
        for page in (first, second):
            self.open(what="folder", page=page, kind="session", key="s1")
        self.open(what="program", page=first, pid=800)
        self.assertEqual([path for path, _ in self.places.opened], ["E:\\demo", "E:\\other", "C:\\Apps\\E, 2\\editor.exe"])
        for _ in range(screen.KEPT):
            self.draw()
        self.assertEqual(self.open(what="folder", page=first, kind="session", key="s1")[0], 400)
        self.assertEqual(set(self.monitor.shown), set(self.monitor.drawn), "what is too old to act on is not kept")

    def test_a_refusal_says_why_and_logs_no_path(self):
        lines = []
        self.server.log = self.monitor.log = lines.append
        page, folder = self.draw(), {"what": "folder", "kind": "session", "key": "s1"}
        self.places.there["E:\\demo"] = PermissionError(13, "no", "E:\\demo")
        self.assertEqual(self.open(**folder, page=page), (400, {"error": "Windows does not let this tool look at it."}))
        self.places.there.clear()
        self.files = [{**session(ROOT), "cwd": "\\\\server\\share"}]
        self.assertEqual(self.open(**folder, page=self.draw()), (400, {"error": "It is on another computer or on a network drive."}))
        with mock.patch.object(self.monitor.files, "start", side_effect=OSError(5, "no", "E:\\demo")):
            self.assertEqual(self.open(**folder, page=page), (400, {"error": "File Explorer could not be started."}))
        self.assertEqual((self.places.opened, lines), ([], []))

    def test_it_needs_what_a_stop_needs(self):
        page = self.draw()
        for path, body in (("/api/open", {"what": "data"}), ("/api/describe", {"page": page, "kind": "session", "key": "s1"})):
            for bad in ({"X_Monitor_Token": None}, {"X_Monitor_Token": "x"}, {"Host": "evil.example"}, {"Origin": None}, {"Origin": "https://evil.example"}, {"Content_Type": "text/plain"}):
                self.assertEqual(self.ask("POST", path, body, **bad)[0], 403, bad)
            self.assertEqual(self.ask("GET", path)[0], 404)
        self.assertEqual((self.places.opened, self.places.looked), ([], []))

    def test_it_waits_for_no_reading_and_no_stop(self):
        page = self.draw()
        with self.monitor.lock, self.server.answering:
            self.assertEqual(self.open(what="folder", page=page, kind="session", key="s1")[0], 200)
            self.assertEqual(self.describe(page, "session", "s1")[0], 200)

    def describe(self, page, kind, key):
        return self.ask("POST", "/api/describe", {"page": page, "kind": kind, "key": key})[:2]

    def test_each_program_of_a_row_once(self):
        node, other = "c:\\apps\\node.exe", "c:\\apps\\other\\node.exe"
        for path in (node, other):
            self.places.there[path] = types.SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0, st_size=1, st_mtime_ns=1)
        self.monitor.files.describe = {node: "Node <b>runtime</b>\u202e\n" + "x" * 10_000}.get
        self.rows += [proc(700, 301, "node.exe", exe=node), proc(701, 301, "node.exe", exe="c:\\apps\\sub\\..\\node.exe"), proc(702, 301, "node.exe", exe=other),
                      proc(703, 301, "far.exe", exe="\\\\server\\share\\far\u202e.exe"), proc(704, 301, "msmpeng.exe"), proc(705, 301, "none.exe")]
        code, got = self.describe(self.draw(), "session", "s1")
        by = {(p["name"], p["path"]): p for p in got["programs"]}
        self.assertEqual((code, len(by)), (200, len(got["programs"])))
        said = by.pop(("node.exe", node))
        self.assertEqual((sorted(said["pids"]), said["text"][:21], len(said["text"]), said["usual"], said["why"]), ([700, 701], "Node <b>runtime</b> x", places.MAX_TEXT, None, None))
        self.assertEqual({k: (p["text"], p["usual"], p["why"], p["pids"]) for k, p in by.items()}, {
            ("claude.exe", None): (None, None, None, [301]), ("cmd.exe", None): (None, None, None, [302]), ("none.exe", None): (None, None, None, [705]),
            ("node.exe", other): (None, None, None, [702]), ("msmpeng.exe", None): (None, places.USUAL["msmpeng.exe"], None, [704]),
            ("far.exe", "\\\\server\\share\\far\ufffd.exe"): (None, None, places.WHY["network"], [703])})

    def test_only_a_row_of_a_drawn_page_is_described(self):
        page = self.draw()
        for body, why in ((("made-up", "session", "s1"), "This page is too old. Refresh it and try again."), ((page, "session", "s2"), "This page did not show it."), ((page, "process", "800-1"), "This page did not show it.")):
            self.assertEqual(self.describe(*body), (400, {"error": why}))
        good = {"page": page, "kind": "session", "key": "s1"}
        for bad in ({**good, "path": "C:\\x"}, {**good, "pid": 1}, {**good, "key": 1}, {"page": page, "kind": "session"}, b"[]", b"null", b"1", b""):
            self.assertEqual(self.ask("POST", "/api/describe", bad)[:2], (400, {"error": "bad request"}), bad)
        self.assertEqual(self.places.looked, [])

    def test_windows_defender_says_what_it_is_although_windows_gives_no_path(self):
        self.rows.append(proc(850, 100, "msmpeng.exe"))
        page = self.ask("GET", "/api/page?fresh")[1]
        rows = {r["key"]: r.get("usual") for r in of_kind(page, "program")}
        self.assertEqual((rows["msmpeng.exe"], rows["editor.exe"]), (places.USUAL["msmpeng.exe"], None))
        got, = self.describe(page["id"], "program", "msmpeng.exe")[1]["programs"]
        self.assertEqual((got["path"], got["usual"]), (None, places.USUAL["msmpeng.exe"]))
        self.assertEqual(self.places.looked, [], "without a path there is nothing to look at")

    def test_no_path_and_no_description_is_kept_anywhere(self):
        """AC-11 of the plan: not in the database, not in the log, and not in the page. Also after an error, whose text would hold the path."""
        lines, mark = [], "ZZMARKERZZ"
        self.server.log = self.monitor.log = lines.append
        exe = "C:\\%s\\editor.exe" % mark
        self.rows[-2] = {**self.EDITOR, "exe": exe, "cmd": '"%s"' % exe}
        self.places.there[exe] = types.SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0, st_size=1, st_mtime_ns=1)
        self.monitor.files.describe = lambda path: "It is " + mark + " itself"
        with contextlib.closing(store.connect(self.path)) as con:
            take(con, reading(table(*self.rows)), self.files)  # as the recorder does
        page = self.draw()
        self.assertIn(mark, json.dumps(self.describe(page, "program", "editor.exe")[1]))
        self.assertEqual(self.open(what="program", page=page, pid=800)[0], 200)
        self.assertEqual(self.places.opened, [(exe, True)])
        for broken in (PermissionError(13, "no", exe), OSError(121, "no", exe), ValueError(exe)):
            self.places.there[exe] = broken
            self.assertEqual(self.open(what="program", page=page, pid=800)[0], 400)
            self.assertEqual(self.describe(page, "program", "editor.exe")[0], 200)
        del self.places.there[exe]
        with mock.patch.object(self.monitor.files, "start", side_effect=OSError(5, "no", exe)):
            self.places.there[exe] = types.SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0, st_size=2, st_mtime_ns=1)
            self.assertEqual(self.open(what="program", page=page, pid=800)[0], 400)
        for fresh in ("/api/page?fresh", "/api/page"):
            self.assertNotIn(mark, json.dumps(self.ask("GET", fresh)[1]))
        self.assertNotIn(mark, "\n".join(lines))
        held = b"".join(p.read_bytes() for p in self.path.parent.iterdir())
        self.assertGreater(len(held), 10_000, "the database is there")
        for form in ("utf-8", "utf-16-le"):
            self.assertNotIn(mark.encode(form), held)


class Stopping(Case):

    def stop(self, page, key="s1", kind="session"):
        return self.ask("POST", "/api/stop", {"page": page["id"], "kind": kind, "key": key})[1]

    def draw(self):
        return self.ask("GET", "/api/page?fresh")[1]

    def test_the_whole_way(self):
        fake = Fake()
        self.monitor.only = {301}
        page = self.draw()
        ending = self.read

        def read():  # what the PC looks like once the tree has gone
            if fake.ended:
                self.rows = [ORPHAN, proc(777, 302, "node.exe", 0.001)]
                self.files = []
            return ending()
        self.monitor.read = read
        with mock.patch.object(screen.stop.run, "__defaults__", (None, fake.hold, lambda row: (1.0, False))):
            result = self.stop(page)
        self.assertEqual((result["outcome"], result["ended"], result["still_there"], fake.ended), ("stopped", 2, 1, [302, 301]))
        self.assertNotIn("pids", result)
        reads = self.reads
        after = self.ask("GET", "/api/page")[1]
        self.assertEqual((of_kind(after, "session"), self.reads), ([], reads), "the page after a stop is already there")
        self.assertEqual((after["activity"][0]["kind"], after["activity"][0]["outcome"]), ("stop", "stopped"))

    def test_a_pc_that_cannot_be_read_after_a_stop(self):
        ending = self.read
        for error in (machine.ReadError("busy"), sqlite3.OperationalError("locked")):
            self.monitor.read, lines = ending, []
            fake, self.monitor.only, self.monitor.log, page = Fake(), {301}, lines.append, self.draw()

            def read():
                if fake.ended:
                    raise error
                return ending()
            self.monitor.read = read
            with mock.patch.object(screen.stop.run, "__defaults__", (None, fake.hold, lambda row: (1.0, False))):
                result = self.stop(page)
            self.assertEqual((result["outcome"], result["still_there"], self.monitor.last, len(lines)), ("stopped", None, None, 1))

    def test_the_status_is_read_again_for_the_right_process(self):
        idle, root = session(ROOT), (301, ROOT["start"])
        old = dict(idle, pid=666, status="busy", status_at_ms=9)  # left behind by a session that was ended
        other = session(KID, "s2", status="busy")
        for files, expected in (([old, other, idle], ("idle", idle["status_at_ms"])), ([dict(idle, status="busy")], ("busy", idle["status_at_ms"])),
                                ([dict(idle, start=1)], (None, None)), ([], (None, None))):
            self.files = files
            self.assertEqual(self.monitor._status_now(root), expected)

    def test_the_guard_and_an_unknown_target(self):
        page = self.draw()
        self.assertIn("test processes", self.stop(page)["problems"][0])
        for kw in ({"key": "nope"}, {"kind": "codex", "key": "601"}, {"kind": "monitor", "key": ""}, {"kind": "process", "key": "302-1"}):
            self.assertIn("too old", self.stop(page, **kw)["problems"][0])
        self.assertEqual(self.activity(), [("refused", "session", "s1")])
        self.assertIn("Windows protects it", self.stop(page, kind="program", key="explorer.exe")["problems"][0])

    def part(self, page, pid):
        return self.ask("POST", "/api/ask", {"page": page["id"], "pid": pid})[:2]

    def test_one_process_the_whole_way(self):
        fake, self.monitor.only = Fake(), {301}
        self.files = [session(ROOT, title=TITLE, status="busy")]
        page = self.draw()
        code, asked = self.part(page, 302)
        self.assertEqual((code, asked["kind"], [p["pid"] for p in asked["tree"]], [r["code"] for r in asked["risks"]], asked["problems"], asked["others"]),
                         (200, "process", [302], ["working"], [], []))
        self.assertEqual((asked["commit"], asked["free"]), (KID["priv"], KID["ws"] / 2))
        self.assertNotIn("cmd.exe /c", json.dumps(asked), "no command line reaches the page")
        with mock.patch.object(screen.stop.run, "__defaults__", ((), None, fake.hold, lambda row: (1.0, False))):
            target = {"page": asked["page"], "kind": "process", "key": asked["key"]}
            self.assertEqual(self.ask("POST", "/api/stop", target)[1]["problems"], ["It is working."])
            self.assertEqual(self.ask("POST", "/api/stop", {**target, "accept": ["working"]})[1]["outcome"], "stopped")
        self.assertEqual(fake.ended, [302])
        self.assertEqual([(a["outcome"], a["name"]) for a in self.draw()["activity"]], [("stopped", "cmd.exe"), ("refused", "cmd.exe")])

    def test_a_question_about_a_process_of_an_older_page(self):
        old = self.draw()
        self.rows[1] = dict(KID, start=KID["start"] + 10**8)  # the number now belongs to another process
        self.rows.append(proc(303, 301, "node.exe", 1))
        page = self.draw()
        self.assertEqual([self.part(p, 302)[0] for p in (old, {"id": "made-up"}, page)], [400, 400, 200])
        self.assertEqual([self.part(p, 303)[0] for p in (old, page)], [400, 200], "it was not on the older page")
        code, asked = self.part(old, 500)
        self.assertEqual((code, asked["key"]), (200, "500-%d" % ORPHAN["start"]))
        self.assertIn("test processes", self.stop({"id": asked["page"]}, kind="process", key=asked["key"])["problems"][-1], "the older page may still be acted on")
        self.assertEqual(self.part(page, 99999)[0], 400)
        code, asked = self.part(page, 301)
        self.assertEqual((code, asked["problems"]), (200, ["This is the session itself. Use the button of its row."]))
        self.assertEqual(self.activity(), [("refused", "process", "node.exe")], "a question is not logged until it is answered")

    def test_two_windows_ask_about_the_same_process(self):
        fake, self.monitor.only = Fake(), {301}
        page = self.draw()
        mine = self.part(page, 302)[1]
        self.rows.append(proc(304, 302, "node.exe", 0.01))
        self.draw()
        other = self.part(page, 302)[1]
        self.assertNotEqual(mine["page"], other["page"])
        with mock.patch.object(screen.stop.run, "__defaults__", ((), None, fake.hold, lambda row: (1.0, False))):
            self.assertIn("started something", self.stop({"id": mine["page"]}, kind="process", key=mine["key"])["problems"][0])
            self.assertEqual(fake.ended, [])
            self.assertEqual(self.stop({"id": other["page"]}, kind="process", key=other["key"])["outcome"], "stopped")
        self.assertIn("too old", self.stop(page, kind="process", key=mine["key"])["problems"][0], "only a question can be answered")

    def test_a_question_or_an_answer_of_another_shape(self):
        page = self.draw()["id"]
        for body in ({"page": page}, {"page": page, "pid": "302"}, {"page": page, "pid": True}, {"page": 1, "pid": 302}, [], None):
            self.assertEqual(self.ask("POST", "/api/ask", body)[0], 400, body)
        for accept in ("working", ["working", 1], {"working": 1}, None):
            self.assertEqual(self.ask("POST", "/api/stop", {"page": page, "kind": "session", "key": "s1", "accept": accept})[0], 400, accept)

    def test_an_old_page_cannot_stop_anything(self):
        page = self.draw()
        for _ in range(screen.KEPT):
            self.draw()
        self.assertIn("too old", self.stop(page)["problems"][0])
        self.assertIn("too old", self.stop({"id": "made-up"})["problems"][0])
        self.assertIn("too old", self.stop(page, key="nope")["problems"][0])
        self.assertEqual(self.outcomes(), [("refused", "session", "s1")], "what was shown is logged, however old, and nothing else is")

    def outcomes(self):
        with contextlib.closing(store.connect(self.path)) as con:
            return con.execute("SELECT outcome, target_kind, target_key FROM activity ORDER BY id").fetchall()

    def test_an_answer_to_an_old_question_is_logged(self):
        page = self.draw()
        asked = self.part(page, 302)[1]
        with mock.patch.object(screen, "KEPT", 1):
            self.draw()
            self.part(self.draw(), 303)
        self.ask("POST", "/api/cancel", {"page": page["id"], "kind": "session", "key": "s1"})
        self.ask("POST", "/api/cancel", {"page": asked["page"], "kind": "process", "key": asked["key"]})
        self.assertEqual(self.outcomes(), [("cancelled", "session", "s1"), ("cancelled", "process", "cmd.exe")])

    def test_saying_no_is_logged_once_and_only_for_something_real(self):
        page = self.draw()
        for key in ("s1", "nope"):
            self.assertEqual(self.ask("POST", "/api/cancel", {"page": page["id"], "kind": "session", "key": key})[0], 200)
        self.assertEqual(self.activity(), [("cancelled", "session", "s1")])

    def test_a_forgotten_title_leaves_old_stops_too(self):
        with contextlib.closing(store.connect(self.path)) as con:
            take(con, reading(table(*self.rows)), self.files)
            page = self.draw()
            self.stop(page)
            self.assertEqual(self.draw()["activity"][0]["name"], TITLE)
            store.forget_titles(con, store.titles_before(0, 0))
            self.assertEqual(self.draw()["activity"][0]["name"], store.FORGOTTEN)


class SeriesCase(Case):
    """Sessions that can be stopped together. Every process is invented, and ends only in `self.fake`."""

    def many(self, count, children=()):
        """Draw a page with so many idle sessions, s0 and on, as if nothing had ended before."""
        roots = [proc(1000 + 10 * n, 1, "claude.exe", 9000 + n) for n in range(count)]
        self.rows, self.files = [*roots, *children], [session(r, "s%d" % n, title="Secret %d" % n) for n, r in enumerate(roots)]
        self.monitor.only, self.fake, self.lines = {r["pid"] for r in roots}, Fake(), []
        self.monitor.log = self.server.log = self.lines.append
        self.readings, self.fails, self.at_the_end = [], {}, lambda row: None  # what had ended when each reading began

        def read():
            self.readings.append(len(self.fake.ended))
            if len(self.readings) in self.fails:
                raise self.fails[len(self.readings)]
            self.rows = [r for r in self.rows if r["pid"] not in self.fake.ended]
            return self.read()

        def uss_of(row):  # the last thing that is asked before a stop is logged
            self.at_the_end(row)
            return 1.0, False
        self.monitor.read = read
        patch = mock.patch.object(screen.stop.run, "__defaults__", (None, lambda row: self.fake.hold(row), uss_of))
        patch.start()
        self.addCleanup(patch.stop)
        page = self.ask("GET", "/api/page?fresh")[1]
        self.readings.clear()
        self.before = len(self.activity())
        return page

    @staticmethod
    def named(names):
        return [{"kind": "session", "key": k} for k in names]

    def question(self, page, names):
        status, answer, _ = self.ask("POST", "/api/ask-several", {"page": page["id"], "rows": self.named(names)})
        self.assertEqual(status, 200, answer)
        return answer["question"]

    def confirm(self, question, names):
        """Every line of the series, or why it did not begin."""
        status, text, answer = self.ask("POST", "/api/stop-several", {"question": question, "rows": self.named(names)})
        if status != 200:
            return text["error"]
        self.assertEqual((answer.getheader("Content-Type"), answer.getheader("Cache-Control")), ("application/x-ndjson; charset=utf-8", "no-store"))
        return [json.loads(line) for line in text.splitlines()]

    def in_background(self, question, names):
        out = []
        t = threading.Thread(target=lambda: out.append(self.confirm(question, names)))
        t.start()
        self.addCleanup(t.join, 10)
        return t, out

    def by_hand(self, question, names):
        """Confirm on a connection that the test can close."""
        con = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        con.request("POST", "/api/stop-several", json.dumps({"question": question, "rows": self.named(names)}), {
            "X-Monitor-Token": self.server.token, "Origin": self.server.origin, "Content-Type": "application/json"})
        return con

    def slow(self):
        """Let the next row wait at its first process, until the test says so."""
        begun, finish, hold = threading.Event(), threading.Event(), self.fake.hold

        def wait(row):
            begun.set()
            finish.wait(10)
            return hold(row)
        self.fake.hold = wait
        self.addCleanup(finish.set)
        return begun, finish

    def is_over(self):
        for _ in range(200):
            if not self.monitor.series.locked():
                return
            time.sleep(0.05)
        self.fail("the series goes on")

    def logged(self):
        """The rows of the log since the page was drawn: {session: outcome}. One for each session, or the test fails."""
        rows = self.activity()[self.before:]
        self.assertEqual(len({key for _, _, key in rows}), len(rows), rows)
        return {key: outcome for outcome, _, key in rows}

    @staticmethod
    def outcomes(lines):
        return [x["outcome"] for x in lines if "outcome" in x]


class Several(SeriesCase):

    def test_each_row_is_read_after_the_one_before(self):
        page = self.many(3)
        drawn, names = list(self.monitor.drawn), ["s0", "s1", "s2"]
        lines = self.confirm(self.question(page, names), names)
        self.assertEqual([x["row"] for x in lines if x.get("begins")], [0, 1, 2])
        self.assertEqual(self.outcomes(lines), ["stopped"] * 3)
        self.assertEqual(self.readings, [0, 1, 1, 2, 2, 3], "two for each row, the first one after the row before has ended")
        self.assertEqual(lines[-1], {"end": None, "text": "", "left": [], "logged": True})
        self.assertEqual(lines[1], {"row": 0, "outcome": "stopped", "problems": [], "ended": 1, "free_mb": 1.0, "commit_mb": 10.0, "still_there": 0})
        self.assertEqual(list(self.monitor.drawn), drawn, "no page is drawn")
        self.assertEqual(self.logged(), dict.fromkeys(names, "stopped"))

    def test_a_row_that_changed_since_the_question(self):
        window = "chrome.exe --remote-debugging-pipe --user-data-dir=C:\\Users\\x\\.gemini\\cli-browser-profile"
        page = self.many(8, [proc(1061, 1060, "chrome.exe", 5, window + " --headless")])
        names = ["s%d" % n for n in range(8)]
        question = self.question(page, names)
        self.files[1] = dict(self.files[1], status_at_ms=2)  # it has worked, and is idle again
        self.rows.append(proc(1021, 1020, "node.exe", 0.001))
        again = self.rows[3] = proc(1030, 1, "claude.exe", 1)
        self.files[3] = dict(self.files[3], start=again["start"])
        self.files[4] = dict(self.files[4], status="busy")
        self.files[5] = dict(self.files[5], title="Secret keepme")
        self.assertEqual(self.ask("POST", "/api/never-stop", {"add": True, "word": "keepme"})[0], 200)
        self.rows = [dict(r, cmd=window) if r["pid"] == 1061 else r for r in self.rows]
        self.monitor.page(fresh=True)  # another window draws what is there now
        self.before = len(self.activity())
        lines = self.confirm(question, names)
        for n, why in ((1, "status changed"), (2, "started something"), (3, "restarted"), (4, "It is working"), (5, "never-stop list"), (6, "browser window")):
            self.assertIn(why, " ".join(lines[2 * n + 1]["problems"]), n)
        self.assertEqual(self.outcomes(lines), ["stopped", *["refused"] * 6, "stopped"])
        self.assertEqual((self.fake.ended, lines[-1]["end"]), ([1000, 1070], None))
        self.assertEqual(list(self.logged().values()), self.outcomes(lines))

    def test_the_last_look_is_made_for_each_row(self):
        page, names = self.many(4), ["s0", "s1", "s2", "s3"]

        def late(row):
            if row["pid"] == 1010:
                self.files[1] = dict(self.files[1], status="busy")
            if row["pid"] == 1020:
                self.files[2] = dict(self.files[2], title="Secret keepme")
                self.monitor.change_never_stop(True, "secret 2", None)
        self.at_the_end = late
        lines = self.confirm(self.question(page, names), names)
        self.assertEqual(self.outcomes(lines), ["stopped", "refused", "refused", "stopped"])
        self.assertEqual((lines[3]["problems"], lines[5]["problems"]), (["Its status changed just now."], ["It is on your never-stop list."]))
        self.assertEqual(self.fake.ended, [1000, 1030])

    def test_one_that_fails_does_not_save_the_others(self):
        page, names = self.many(6, [proc(1021, 1020, "node.exe")]), ["s%d" % n for n in range(6)]
        question = self.question(page, names)
        self.fake.denied, self.fake.refuses, self.fake.exits = {1010}, {1020}, {1030}
        self.rows = [r for r in self.rows if r["pid"] != 1040]  # it has ended by itself before its turn
        lines = self.confirm(question, names)
        self.assertEqual(self.outcomes(lines), ["stopped", "refused", "partly stopped", "stopped", "refused", "stopped"])
        self.assertEqual([x["ended"] for x in lines if "ended" in x], [1, 1, 0, 1])
        self.assertEqual((self.fake.ended, self.fake.open, lines[-1]["end"]), ([1000, 1021, 1050], set(), None))
        self.assertEqual(list(self.logged().values()), self.outcomes(lines))

    def test_nothing_further_ends_without_a_reading_or_a_log(self):
        names = ["s0", "s1", "s2"]
        # The first row is read at 1 and 2, and the second one at 3.
        for at, error, end, left, log in (
                (2, machine.ReadError("busy"), "unreadable", [1, 2], ["stopped", "cancelled", "cancelled"]),
                (2, PermissionError("Secret"), "unreadable", [1, 2], ["stopped", "cancelled", "cancelled"]),
                (3, machine.ReadError("busy"), "unreadable", [2], ["stopped", "refused", "cancelled"]),
                (3, PermissionError("Secret"), "failed", [1, 2], ["stopped", "cancelled", "cancelled"])):  # and not "page-closed"
            with self.subTest(at=at, error=type(error).__name__):
                question = self.question(self.many(3), names)
                self.fails = {at: error}
                lines = self.confirm(question, names)
                self.assertEqual((lines[-1]["end"], lines[-1]["left"], lines[-1]["logged"], self.fake.ended), (end, left, True, [1000]))
                self.assertEqual(lines[-1]["text"], screen.SERIES_ENDS[end])
                self.assertEqual(list(self.logged().values()), log)
        with self.subTest("the log fails before anything has ended"):
            question = self.question(self.many(3), names)
            with mock.patch.object(screen.stop, "log", side_effect=sqlite3.OperationalError("locked")):
                lines = self.confirm(question, names)
            self.assertEqual((lines[-1]["end"], lines[-1]["left"], lines[-1]["logged"], self.fake.ended), ("unlogged", [0, 1, 2], False, []))
        with self.subTest("a finished stop cannot be completed in the log"), contextlib.closing(store.connect(self.path)) as con:
            question = self.question(self.many(3), names)
            con.execute("CREATE TRIGGER full BEFORE UPDATE ON activity BEGIN SELECT RAISE(ABORT, 'disk full'); END")
            lines = self.confirm(question, names)
            con.execute("DROP TRIGGER full")
            self.assertEqual((lines[1]["outcome"], lines[-1]["end"], lines[-1]["left"], self.fake.ended), ("stopped", "unlogged", [1, 2], [1000]))
            self.assertEqual(list(self.logged().values()), ["started", "cancelled", "cancelled"])

    def test_calling_off_waits_for_nothing(self):
        names = ["s0", "s1", "s2"]
        question = self.question(self.many(3), names)
        begun, finish = self.slow()
        t, out = self.in_background(question, names)
        self.assertTrue(begun.wait(5))
        with self.server.answering:
            self.assertTrue(self.monitor.lock.locked())
            at = time.perf_counter()
            self.assertEqual(self.ask("POST", "/api/call-off", {"question": question})[:2], (200, {}))
            self.assertLess(time.perf_counter() - at, 1)
        finish.set()
        t.join(10)
        self.assertEqual((out[0][-1]["end"], out[0][-1]["left"], self.fake.ended), ("called-off", [1, 2], [1000]), "the one under way is finished")
        self.assertEqual(list(self.logged().values()), ["stopped", "cancelled", "cancelled"])
        self.assertEqual(self.ask("POST", "/api/call-off", {"question": "made-up"})[:2], (200, {}))

    def test_a_question_that_was_called_off_before_it_began_stops_nothing(self):
        question = self.question(self.many(2), ["s0", "s1"])
        self.ask("POST", "/api/call-off", {"question": question})
        lines = self.confirm(question, ["s0", "s1"])
        self.assertEqual((lines, self.fake.ended, self.readings), ([{"end": "called-off", "text": "The rest was called off.", "left": [0, 1], "logged": True}], [], []))

    def test_a_page_that_closes_during_a_row_and_between_two(self):
        names = ["s0", "s1", "s2"]
        for between in (False, True):
            with self.subTest(between=between):
                question = self.question(self.many(3), names)
                begun, finish = self.slow()
                con = self.by_hand(question, names)
                self.assertTrue(begun.wait(5))
                if between:
                    held, release = threading.Event(), threading.Event()

                    def other():  # another window has its turn between the two rows
                        with self.monitor.lock:
                            held.set()
                            release.wait(10)
                    window = threading.Thread(target=other)
                    window.start()
                    finish.set()
                    self.assertTrue(held.wait(5))
                    answer = con.getresponse()
                    self.assertEqual([json.loads(answer.readline())["row"] for _ in range(2)], [0, 0])
                    answer.close()
                    con.close()
                    time.sleep(0.2)
                    release.set()
                    window.join(5)
                else:
                    con.sock.close()
                    con.close()
                    finish.set()
                self.is_over()
                self.assertEqual(self.fake.ended, [1000])
                self.assertEqual(list(self.logged().values()), ["stopped", "cancelled", "cancelled"])

    def test_no_way_to_end_a_series_logs_a_title(self):
        names, ends = ["s0", "s1", "s2"], set()

        def run(error=None, gone=lambda: False, meanwhile=lambda row: None, **patches):
            question, said = self.question(self.many(3), names), []
            self.fails, self.at_the_end = {3: error} if error else {}, meanwhile
            with contextlib.ExitStack() as stack:
                for name, value in patches.items():
                    stack.enter_context(mock.patch.object(screen.stop, name, side_effect=value))
                self.monitor.stop_several(question, self.named(names), said.append, gone)
            self.monitor.closing.clear()
            ends.add(said[-1]["end"])
            self.assertEqual(set(self.logged()), set(names))
            self.assertNotIn("Secret", json.dumps(said) + "".join(self.lines))
            self.assertEqual((len(self.monitor.waiting), self.monitor.offs), (0, {}))
            return said
        run()
        run(gone=lambda: bool(self.fake.ended))
        run(meanwhile=lambda row: self.monitor.closing.set())
        run(meanwhile=lambda row: [off.set() for off in self.monitor.offs.values()])
        run(machine.ReadError("Secret"))
        said = run(ValueError("Secret"))
        self.assertEqual((said[-1]["left"], self.logged()["s1"]), ([1, 2], "cancelled"), "nothing was logged for it, so nothing of it has ended")
        # An error after a row was logged, and before anything of it has ended: it keeps its one row, and is not called off.
        said = run(on_never_stop_list=[False, sqlite3.OperationalError("Secret")])
        self.assertEqual((said[-1]["end"], said[-1]["left"], self.fake.ended, self.logged()["s0"]), ("unlogged", [1, 2], [], "started"))
        # The same in the last row: nothing is left, and the page still has to hear that it did not go well.
        said = run(on_never_stop_list=[False] * 5 + [sqlite3.OperationalError("Secret")])
        self.assertEqual((said[-1]["end"], said[-1]["left"], self.fake.ended), ("unlogged", [], [1000, 1010]))
        self.assertEqual(list(self.logged().values()), ["stopped", "stopped", "started"])
        self.assertEqual(ends, {None, *screen.SERIES_ENDS})
        with contextlib.closing(store.connect(self.path)) as con:
            self.assertNotIn("Secret", str(con.execute("SELECT * FROM activity").fetchall()))

    def test_writing_off_nothing_needs_no_database(self):
        self.monitor.connect = None
        self.assertIs(self.monitor.write_off(), True)

    def test_saying_no_and_a_question_that_is_too_old(self):
        page, names = self.many(3), ["s0", "s1", "s2"]
        question = self.question(page, names)
        for _ in range(2):
            self.assertEqual(self.ask("POST", "/api/cancel-several", {"question": question})[:2], (200, {}))
        self.assertEqual(self.logged(), dict.fromkeys(names, "cancelled"))
        self.assertEqual(self.confirm(question, names), screen.TOO_OLD)
        self.before += 3
        old = self.question(page, ["s0"])
        for _ in range(screen.KEPT):
            self.question(page, ["s1"])
        self.assertEqual((len(self.monitor.several), len(self.monitor.offs)), (screen.KEPT, screen.KEPT))
        for _ in range(2):
            self.assertEqual(self.confirm(old, ["s0"]), screen.TOO_OLD)
        self.assertEqual(self.logged(), {"s0": "refused"}, "once")
        for _ in range(screen.KEPT):
            self.monitor.page(fresh=True)
        self.assertIn(page["id"], self.monitor.dropped)
        self.ask("POST", "/api/cancel-several", {"question": page["id"]})
        self.assertEqual(self.confirm(page["id"], names), screen.TOO_OLD)
        self.assertEqual(self.logged(), {"s0": "refused"}, "the number of a page is no question")
        self.assertEqual(self.fake.ended, [])

    def test_a_late_no_does_not_change_a_series_that_runs(self):
        names = ["s0", "s1", "s2"]
        question = self.question(self.many(3), names)
        begun, finish = self.slow()
        t, out = self.in_background(question, names)
        self.assertTrue(begun.wait(5))
        self.ask("POST", "/api/cancel-several", {"question": question})
        self.assertEqual(self.logged(), {})
        self.ask("POST", "/api/call-off", {"question": question})
        finish.set()
        t.join(10)
        self.assertEqual((out[0][-1]["end"], self.fake.ended), ("called-off", [1000]), "it can still be called off")

    def test_what_a_question_may_not_hold(self):
        self.many(3)
        self.files[1] = dict(self.files[1], status="busy")
        page = self.ask("GET", "/api/page?fresh")[1]
        ask = lambda body: self.ask("POST", "/api/ask-several", body)[:2]  # noqa: E731
        for names in ([], ["s0", "s0"], ["nope"], ["s0", "s1"]):
            self.assertEqual(ask({"page": page["id"], "rows": self.named(names)})[0], 400, names)
        program = next(r["key"] for r in page["rows"] if r["kind"] == "program")
        self.assertIn("without a risk", ask({"page": page["id"], "rows": [{"kind": "program", "key": program}]})[1]["error"])
        self.assertIn("too old", ask({"page": "made-up", "rows": self.named(["s0"])})[1]["error"])
        # Without the kinds, a row that shows no risk would pass, and the list of kinds has to hold by itself.
        self.monitor.drawn[page["id"]]["program", program]["risks"] = set()
        self.assertIn("without a risk", ask({"page": page["id"], "rows": [{"kind": "program", "key": program}]})[1]["error"])
        self.assertEqual((self.activity()[self.before:], self.monitor.several, self.monitor.offs), ([], {}, {}))

    def test_a_row_with_a_limit_is_refused_at_its_turn(self):
        self.monitor.change_never_stop(True, "secret 1", None)
        names = ["s0", "s1", "s2"]
        lines = self.confirm(self.question(self.many(3), names), names)
        self.assertEqual((self.outcomes(lines), self.fake.ended), (["stopped", "refused", "stopped"], [1000, 1020]))

    def test_forty_rows_while_other_windows_draw(self):
        page, names = self.many(40), ["s%d" % n for n in range(40)]
        question = self.question(page, names)
        for _ in range(12):
            self.monitor.page(fresh=True)
        self.assertNotIn(page["id"], self.monitor.drawn)
        done = threading.Event()

        def other():
            while not done.is_set():
                self.monitor.page(fresh=True)
        window = threading.Thread(target=other)
        window.start()
        try:
            lines = self.confirm(question, names)
        finally:
            done.set()
            window.join()
        self.assertEqual((self.outcomes(lines), lines[-1]["end"]), (["stopped"] * 40, None))

    def test_a_second_series_is_refused_at_once(self):
        page = self.many(2)
        first, second = self.question(page, ["s0"]), self.question(page, ["s1"])
        begun, finish = self.slow()
        t, out = self.in_background(first, ["s0"])
        self.assertTrue(begun.wait(5))
        at = time.perf_counter()
        self.assertIn("Another series", self.confirm(second, ["s1"]))
        self.assertLess(time.perf_counter() - at, 1)
        finish.set()
        t.join(10)
        self.is_over()
        self.assertEqual(self.outcomes(out[0] + self.confirm(second, ["s1"])), ["stopped"] * 2, "it can be confirmed afterwards")

    def test_a_question_can_be_confirmed_once(self):
        names = ["s0", "s1"]
        question = self.question(self.many(2), names)
        good, self.monitor.connect = self.monitor.connect, mock.Mock(side_effect=sqlite3.OperationalError("locked"))
        self.assertEqual(self.confirm(question, names), "It failed. See collector.log.")
        self.monitor.connect = good  # nothing began, so the same question can be confirmed again
        self.assertEqual(self.outcomes(self.confirm(question, names)), ["stopped"] * 2)
        self.assertEqual(self.confirm(question, names), screen.TOO_OLD)
        self.assertEqual(self.logged(), dict.fromkeys(names, "stopped"))

    def test_the_rows_that_were_shown_have_to_be_those_of_the_question(self):
        page = self.many(3)
        for wrong in (["s1"], ["s0", "s2", "s1"], ["s0", "s1"], []):
            self.before = len(self.activity())
            question = self.question(page, ["s0", "s1", "s2"])
            self.assertEqual(self.confirm(question, wrong), screen.OTHER_ROWS)
            self.assertEqual(self.logged(), dict.fromkeys(["s0", "s1", "s2"], "refused"))
            self.assertEqual(self.confirm(question, ["s0", "s1", "s2"]), screen.TOO_OLD)
        self.assertEqual((self.fake.ended, self.readings), ([], []))

    def test_requests_of_another_shape(self):
        page, row = self.many(1)["id"], {"kind": "session", "key": "s0"}
        for path, name in (("/api/ask-several", "page"), ("/api/stop-several", "question")):
            for bad in ([], None, "rows", {name: page}, {"rows": [row]}, {name: 1, "rows": [row]}, {name: page, "rows": row}, {name: page, "rows": ["s0"]},
                        {name: page, "rows": [{"kind": "session"}]}, {name: page, "rows": [{**row, "key": 1}]}, {name: page, "rows": [{**row, "pid": 1}]},
                        {name: page, "rows": [row], "accept": ["working"]}, {name: page, "rows": [{**row, "key": "x" * 70000}]}):
                self.assertEqual(self.ask("POST", path, bad)[:2], (400, {"error": "bad request"}), str(bad)[:80])
            longer = {name: "made-up", "rows": self.named(["x" * 36] * 200)}
            self.assertNotEqual(self.ask("POST", path, longer)[1], {"error": "bad request"}, "a long series has to fit")
        for path in ("/api/cancel-several", "/api/call-off"):
            for bad in ([], ["question"], None, {}, {"question": 1}, {"question": page, "page": page}, {"question": "x" * 5000}):
                self.assertEqual(self.ask("POST", path, bad)[:2], (400, {"error": "bad request"}), str(bad)[:80])
        self.assertEqual(self.activity(), [])


class Closing(SeriesCase):

    def test_it_closes_after_a_while_without_requests_but_not_before(self):
        with mock.patch.object(self.server, "shutdown") as shutdown:
            done = self.server.close_when_quiet(every_s=0.01)
            before = self.server.asked = machine.awake_clock() - (screen.QUIET_MIN - 1) * 60 * SECOND
            self.ask("GET", "/api/alive")
            self.assertGreater(self.server.asked, before)
            threading.Event().wait(0.1)
            shutdown.assert_not_called()
            self.server.asked = machine.awake_clock() - (screen.QUIET_MIN + 1) * 60 * SECOND
            threading.Event().wait(0.3)
            done.set()
            shutdown.assert_called_once()

    def test_the_command(self):
        said = []
        with mock.patch.object(screen.Server, "serve_forever", side_effect=KeyboardInterrupt), \
                mock.patch.object(screen.webbrowser, "open") as browser:
            screen.serve(said.append, print, browser=False, monitor=self.monitor)
            browser.assert_not_called()
            screen.serve(said.append, print, monitor=screen.Monitor(only=set()))
            with mock.patch.object(screen, "Monitor") as made:
                screen.serve(said.append, print, browser=False)
        made.assert_called_once_with(log=print)
        self.assertRegex(browser.call_args.args[0], r"^http://127\.0\.0\.1:\d+/#.{40,}$")


    def test_it_closes_when_its_starter_closes_the_input(self):
        with tempfile.TemporaryDirectory() as home:
            p = subprocess.Popen([sys.executable, "-u", "-m", "agent_resource_monitor", "screen", "--no-browser", "--until-input-closes"],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                 env={**os.environ, "AGENT_RESOURCE_MONITOR_HOME": home}, creationflags=machine.NO_WINDOW)
            try:
                self.assertRegex(p.stdout.readline(), r"^The screen is at http://127\.0\.0\.1:\d+/#\S{40,}$")  # the tray reads this
                self.assertIsNone(p.poll())
                _, errors = p.communicate(timeout=20)  # closes the input
                self.assertEqual((p.returncode, errors), (0, ""))
            finally:
                p.kill()
                p.wait()

    def test_a_screen_that_was_given_up_while_it_starts_ends_by_itself(self):
        # Whoever started it ends no process, so without this it would stay for as long as the start takes.
        slow = ("import sys, time\nfrom agent_resource_monitor import __main__ as cli, store\n"
                "def wait():\n    print('waiting', flush=True)\n    time.sleep(60)\nstore.connect = wait\n"
                "sys.exit(cli.main(['screen', '--no-browser'] + sys.argv[1:]))")
        with tempfile.TemporaryDirectory() as home:
            p = subprocess.Popen([sys.executable, "-c", slow, "--until-input-closes"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                 env={**os.environ, "AGENT_RESOURCE_MONITOR_HOME": home}, creationflags=machine.NO_WINDOW)
            try:
                self.assertEqual(p.stdout.readline(), "waiting\n")
                self.assertIsNone(p.poll())
                p.stdin.close()
                self.assertEqual(p.wait(10), 0)
            finally:
                p.kill()
                p.wait()
                p.stdout.close()

    def test_closing_waits_for_a_stop_that_is_under_way(self):
        begun, finish, answers = threading.Event(), threading.Event(), []

        def slow(*target):
            begun.set()
            finish.wait(10)
            return {"outcome": "stopped"}
        self.monitor.stop = slow
        asking = threading.Thread(target=lambda: answers.append(
            self.ask("POST", "/api/stop", {"page": "p", "kind": "session", "key": "s1"})[:2]))
        asking.start()
        self.assertTrue(begun.wait(10))
        with mock.patch.object(screen, "Server") as made, mock.patch.object(self.server, "serve_forever"):
            made.return_value.__enter__.return_value = self.server
            closing = threading.Thread(target=screen.serve, args=(str, print, False))
            closing.start()
            closing.join(0.2)
            self.assertTrue(closing.is_alive())
            finish.set()
            closing.join(10)
        self.assertFalse(closing.is_alive())
        asking.join(10)
        self.assertEqual(answers, [(200, {"outcome": "stopped"})])
        self.assertTrue(self.server.answering.locked(), "no other stop can begin")

    def test_closing_calls_off_the_rest_of_a_series(self):
        names = ["s0", "s1", "s2"]
        for hangs in (False, True):
            with self.subTest(hangs=hangs), mock.patch.object(screen, "CLOSING_S", 0.5 if hangs else 10):
                question = self.question(self.many(3), names)
                begun, finish = self.slow()
                series, out = self.in_background(question, names)
                self.assertTrue(begun.wait(5))
                with mock.patch.object(screen, "Server") as made, mock.patch.object(self.server, "serve_forever"):
                    made.return_value.__enter__.return_value = self.server
                    closing = threading.Thread(target=screen.serve, args=(str, print, False))
                    closing.start()
                    closing.join(5 if hangs else 0.2)
                    self.assertEqual(closing.is_alive(), not hangs, "it waits for the row under way, but not for ever")
                    if hangs:
                        self.assertEqual(self.logged(), {"s1": "cancelled", "s2": "cancelled"}, "they are logged before the monitor is gone")
                    finish.set()
                    closing.join(10)
                series.join(10)
                end = out[0][-1]
                self.assertEqual((end["end"], end["left"], end["logged"], self.fake.ended), ("monitor-closing", [1, 2], True, [1000]))
                self.assertEqual(self.logged(), {"s0": "stopped", "s1": "cancelled", "s2": "cancelled"})
                self.assertEqual(self.monitor.series.locked(), not hangs, "no other series can begin")
                self.assertTrue(self.monitor.closing.is_set())
                # As if it had not been closed, for the other case.
                self.monitor.closing.clear()
                self.server.answering.release()
                if not hangs:
                    self.monitor.series.release()

    def test_no_series_begins_once_it_is_closing(self):
        question = self.question(self.many(1), ["s0"])
        self.monitor.closing.set()
        self.assertEqual(self.confirm(question, ["s0"]), "The monitor is closing.")
        self.assertEqual(self.fake.ended, [])

    def test_it_stays_open_while_a_series_runs(self):
        with mock.patch.object(self.server, "shutdown") as shutdown, self.monitor.series:
            self.server.asked = machine.awake_clock() - (screen.QUIET_MIN + 1) * 60 * SECOND
            done = self.server.close_when_quiet(every_s=0.01)
            threading.Event().wait(0.2)
            done.set()
            shutdown.assert_not_called()


class MissingSamples(unittest.TestCase):

    def test_a_gap_while_awake_is_noted_and_sleep_or_a_reboot_is_not(self):
        for at_s, kw, expected in ((330, {}, []), (510, {}, []), (570, {}, ["10 min without a sample while the PC was awake"]), (660, {}, ["11 min without a sample while the PC was awake"]),
                                   (7200, {"awake_s": 300}, []), (660, {"boot": 5}, [])):
            with tempfile.TemporaryDirectory() as d, contextlib.closing(store.connect(Path(d) / "m.db")) as con:
                take(con, reading(table()))
                take(con, reading(table(), at_s=at_s, **kw))
                self.assertEqual([x for x, in con.execute("SELECT detail FROM event WHERE kind = 'samples-missed'")], expected, (at_s, kw))
                self.assertIsNotNone(one(con, "SELECT 1 FROM sample"))


class TheInstalledApp(Case):

    def test_its_window_has_no_button_and_a_stop_of_it_is_refused(self):
        self.rows += app()
        self.monitor.me, self.monitor.shell = 801, SHELL_EXE
        page = self.ask("GET", "/api/page?fresh")[1]
        monitor, = of_kind(page, "monitor")
        self.assertEqual((sorted(p["pid"] for p in monitor["tree"]), monitor["problems"]), (list(range(800, 809)), ["This is the monitor itself."]))
        self.assertNotIn("msedgewebview2.exe", [r["key"] for r in page["rows"]])
        for pid in (800, 803, 808):
            asked = self.ask("POST", "/api/ask", {"page": page["id"], "pid": pid})[1]
            self.assertEqual(asked["problems"], ["This is the monitor itself."], pid)
            self.assertEqual(self.ask("POST", "/api/stop", {"page": asked["page"], "kind": "process", "key": asked["key"], "accept": []})[1]["outcome"], "refused")
        self.assertEqual(self.ask("POST", "/api/stop", {"page": page["id"], "kind": "monitor", "key": "", "accept": []})[1]["outcome"], "refused")

    def test_the_screen_asks_where_the_app_is(self):
        with mock.patch.object(screen.paths, "installed", lambda package=None: {"shell": "x.exe"}):
            self.assertTrue(screen.Monitor().shell.endswith("\\x.exe"))
        self.assertIsNone(screen.Monitor().shell, "there is no app in a project folder")


if __name__ == "__main__":
    unittest.main()
