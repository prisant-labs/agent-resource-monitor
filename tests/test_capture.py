"""The short recording: its arithmetic, how it ends, and that it leaves nothing behind."""

import contextlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import weakref
from pathlib import Path
from unittest import mock

from agent_resource_monitor import capture as K
from agent_resource_monitor import machine, owners, screen, stop, store

from .helpers import NOW, SECOND, proc, session, table
from .test_origins import CLAUDE, DESKTOP, FILES, OTHER, PC
from .test_screen import Case

MB = 1024 * 1024
CPUS = 8
RATES = {"pages_in": 5.0, "pages_out": 0.0, "disks": {"_Total": {"read": 3 * MB, "write": MB, "transfers": 10.0, "seconds": 0.002},
         "0 C:": {"read": 2 * MB, "write": MB, "transfers": 9.0, "seconds": 0.002}, "1 D:": {"read": MB, "write": 0.0, "transfers": 1.0, "seconds": 0.002}}}


def there(rows=PC, files=FILES):
    procs = table(*rows)
    return stop.Now(procs, owners.assign(procs, list(files), NOW)[0])


def used(rows, **more):
    """The table of a moment: {pid: (start, cpu, read, written, parent, name)}. more: p510=(cpu seconds, read, written)."""
    return {p: (r["start"], *(int(x * f) for x, f in zip(more.get("p%d" % p, (0, 0, 0)), (SECOND, 1, 1))), r["ppid"], r["name"])
            for p, r in table(*rows).items()}


def moment(s, procs, busy=0.0, rates=RATES, clock=None, ram=4000.0):
    """`s` awake seconds after the beginning, with `busy` seconds of processor time used until then."""
    total = int(s * CPUS * SECOND)
    return K.Moment(clock=s if clock is None else clock, awake=int(s * SECOND), at_ms=1_800_000_000_000 + int(1000 * s), idle=total - int(busy * SECOND),
                    total=total, memory={"ram_total": 8000.0, "ram_used": ram, "commit_limit": 10000.0, "commit_used": 5000.0}, procs=procs, rates=rates, took_ms=20.0)


def lines(*moments, of=None):
    sums, steps = K.Sums(of or there()), []
    for a, b in zip(moments, moments[1:]):
        deltas = K.used(a.procs, b.procs)
        steps.append(K.step(a, b, deltas))
        sums.add(a, b, deltas)
    return steps, sums


class Arithmetic(unittest.TestCase):

    def test_a_late_step_divides_by_the_time_that_really_passed(self):
        line, = lines(moment(0, used(PC)), moment(2, used(PC, p600=(1.6, 12 * MB, 4 * MB)), busy=2.4))[0]
        self.assertEqual((line["s"], line["late"], line["reads"], line["writes"]), (2, True, 6 * MB, 2 * MB))
        self.assertAlmostEqual(line["cpu"], 15)
        self.assertAlmostEqual(line["unowned"], 5, msg="1.6 of 16 seconds are 10%, and nobody was seen to use the rest")
        self.assertEqual((line["disk_read"], line["disk_write"], line["disk_ms"]), (3 * MB, MB, 2.0), "the total once, not with its disks")

    def test_what_is_denied_is_not_known_and_never_zero(self):
        none = {"pages_in": None, "pages_out": None, "disks": {"_Total": {"read": 0.0, "write": 0.0, "transfers": 0.0, "seconds": 0.0}}}
        steps, _ = lines(moment(0, used(PC)), moment(1, used(PC), rates=none), moment(2, used(PC), rates={**none, "disks": {}}), moment(3, used(PC)))
        self.assertEqual([(x["pages_in"], x["disk_read"], x["disk_ms"]) for x in steps], [(None, 0, None), (None, None, None), (5, 3 * MB, 2)])
        of = K.summary(steps)
        self.assertEqual((of["pages_in"]["average"], of["pages_in"]["missing_s"]), (5, 2))
        self.assertEqual((of["disk_read"]["average"], of["disk_read"]["missing_s"], of["disk_ms"]["missing_s"]), (1.5 * MB, 1, 2))

    def test_an_average_weights_each_step_by_its_time(self):
        steps, _ = lines(moment(0, used(PC)), moment(1, used(PC), busy=8), moment(4, used(PC), busy=8))
        of = K.summary(steps)["cpu"]
        self.assertAlmostEqual(of["average"], 25)
        self.assertEqual((of["high"], of["low"]), (100, 0))

    def test_new_ended_and_reused_numbers(self):
        a = {1: (10, 5, 5, 5, 0, "a"), 2: (10, 5, 5, 5, 0, "b"), 3: (10, 5, 5, 5, 0, "c"), 4: (10, 5, 5, 5, 0, "d")}
        b = {1: (10, 7, 5, 6, 0, "a"), 2: (99, 1, 2, 3, 0, "x"), 4: (10, 4, 9, 9, 0, "d"), 5: (99, 8, 0, 0, 0, "e")}
        self.assertEqual(K.used(a, b), {1: (2, 0, 1), 2: (1, 2, 3), 4: None, 5: (8, 0, 0)})

    def test_rows_get_what_they_and_their_new_children_used(self):
        new = proc(551, 510, "git.exe", start=NOW + SECOND)
        chrome, tab = proc(700, 100, "chrome.exe", 3), proc(701, 700, "chrome.exe", start=NOW + SECOND)
        opened = proc(702, 700, "notepad.exe", start=NOW + SECOND)
        rows = [*PC, chrome]
        _, sums = lines(moment(0, used(rows)), moment(1, used([*rows, new, tab, opened], p510=(1, 0, 0), p551=(2, 0, 0), p600=(0, 9, 0), p701=(1, 0, 0), p702=(0.5, 0, 0)), busy=5),
                        of=there(rows))
        by = {(r["kind"], r["key"]): r for r in sums.result()["rows"]}
        self.assertAlmostEqual(by["session", "sample-claude"]["cpu"], 100 * 3 / 8)
        self.assertEqual((by["program", "node.exe"]["reads"], by["program", "node.exe"]["cpu"]), (9, 0))
        self.assertAlmostEqual(next(r for (kind, _), r in by.items() if kind == "browser")["cpu"], 100 / 8)
        self.assertAlmostEqual(by["program", "notepad.exe"]["cpu"], 100 * 0.5 / 8)

    def test_a_circle_of_parents_ends(self):
        a, b = proc(801, 802, "a.exe", start=NOW + SECOND), proc(802, 801, "b.exe", start=NOW + SECOND)
        _, sums = lines(moment(0, used(PC)), moment(1, used([*PC, a, b], p801=(1, 0, 0))))
        self.assertIn(("program", "a.exe"), sums.rows)

    def test_no_change_needs_every_figure_of_every_second(self):
        def tools(*tables):
            _, sums = lines(*(moment(i, t) for i, t in enumerate(tables)))
            return {t["name"]: (t["changed"], t["same"], t["unknown"]) for t in sums.result()["tools"]}["@playwright/mcp"]
        still = used(PC)
        self.assertEqual(tools(still, still, still), (0, 3, 0), "the copy of Claude itself is not one of them")
        self.assertEqual(tools(still, still, used(PC, p222=(0, 1, 0))), (1, 2, 0), "one byte is a change")
        gone = {p: r for p, r in still.items() if p != 321}
        self.assertEqual(tools(still, gone, still), (0, 2, 1), "a part of it could not be seen for a second")
        less = used(PC, p522=(1, 0, 0))
        self.assertEqual(tools(less, still, still), (0, 2, 1), "a counter that went back says nothing")
        self.assertEqual(tools(still, used([*PC, proc(323, 322, "git.exe", start=NOW + SECOND)])), (1, 2, 0), "it started something")

    def test_devices_stay_apart_from_their_total(self):
        _, sums = lines(moment(0, used(PC)), moment(1, used(PC)), moment(4, used(PC), rates={**RATES, "disks": {"0 C:": {"read": 0.0, "write": 4.0 * MB}}}))
        self.assertEqual(sums.result()["disks"], [{"name": "0 C:", "read": 0.5 * MB, "write": 3.25 * MB, "known_s": 4}, {"name": "1 D:", "read": MB, "write": 0, "known_s": 1}],
                         "a second without a figure is not a second without use")

    def test_hints_name_what_stood_out_and_no_cause(self):
        def of(ram=4000.0, busy=0.0, **rates):
            steps, _ = lines(moment(0, used(PC)), moment(1, used(PC), busy=busy, ram=ram, rates={**RATES, **rates}))
            return K.hints(steps, K.summary(steps), {"ram_total": 8000.0})
        slow = {"_Total": {"read": 1.0, "write": 1.0, "transfers": 2.0, "seconds": 0.05}}
        self.assertEqual(of(), ["calm"])
        self.assertEqual(of(busy=8), ["cpu", "unowned"])
        self.assertEqual((of(pages_in=5000.0), of(pages_in=5000.0, ram=7600.0)), (["calm"], ["paging"]))
        self.assertEqual(of(disks=slow), ["disk"])
        steps, _ = lines(moment(0, used(PC)), moment(1, used(PC), rates={**RATES, "pages_in": 5000.0}), moment(2, used(PC), ram=7600.0))
        self.assertEqual(K.hints(steps, K.summary(steps), {"ram_total": 8000.0}), ["calm"], "not in the same second")
        self.assertEqual({w for w in K.HINTS}, {"cpu", "unowned", "paging", "disk", "calm"})


class Fake:
    """A clock and a PC that only move when the recording waits."""

    def __init__(self, rows=PC, late=0.0, fail_at=None, sleep_at=None, on_wait=None):
        self.now, self.awake, self.looks, self.closed, self.most = 1000.0, 0.0, 0, 0, 0
        self.rows, self.late, self.fail_at, self.sleep_at, self.on_wait = rows, late, fail_at, sleep_at, on_wait
        self.logged = []
        self.capture = K.Capture(look=self.look, rates=lambda: self, log=self.logged.append, clock=lambda: self.now, wait=self.wait)

    def look(self, rates):
        assert rates is self
        self.looks += 1
        self.most = max(self.most, sum(t.name == "short-recording" for t in threading.enumerate()))
        if self.looks == self.fail_at:
            raise machine.ReadError("CANARY detail")
        return moment(self.awake, used(self.rows), clock=self.now)

    def wait(self, stop_it, s):
        if self.on_wait:
            self.on_wait(self)
        s += self.late
        self.now += s
        self.awake += s
        if self.looks == self.sleep_at:
            self.now += 3600
        return stop_it.is_set()

    def close(self):
        self.closed += 1

    def finish(self):
        self.capture.thread.join(10)
        return self.capture.status()


def polled(fake):
    fake.capture.heard = fake.now


class Life(unittest.TestCase):

    def test_a_whole_one(self):
        f = Fake(on_wait=polled)
        self.assertEqual(f.capture.status()["state"], "none")
        f.capture.start(there())
        done = f.finish()
        self.assertEqual((done["state"], len(done["result"]["steps"]), done["covered_s"], f.closed, f.looks), ("done", 30, 30, 1, 31))
        self.assertEqual((f.capture.steps, f.most), ([], 1))
        json.dumps(done, allow_nan=False)
        f.now += K.KEPT_S + 1
        self.assertEqual((f.capture.status()["state"], f.capture.status()["result"], f.capture.result), ("none", None, None))

    def test_late_steps_end_it_after_the_same_time(self):
        f = Fake(late=1.6, on_wait=polled)
        f.capture.start(there())
        done = f.finish()["result"]
        self.assertGreaterEqual(done["late"], 10)
        self.assertLess(len(done["steps"]), 20)
        self.assertAlmostEqual(done["covered_s"], 30, delta=2)

    def test_nobody_listens(self):
        f = Fake()
        f.capture.start(there())
        self.assertEqual((f.finish()["state"], f.capture.result, f.closed), ("left", None, 1))
        self.assertLess(f.looks, 14)

    def test_the_pc_sleeps(self):
        f = Fake(sleep_at=5, on_wait=polled)
        f.capture.start(there())
        self.assertEqual((f.finish()["state"], f.capture.result, f.looks, f.closed), ("slept", None, 6, 1))

    def test_an_error_ends_it_and_says_only_its_kind(self):
        for at in (1, 4):
            f = Fake(fail_at=at, on_wait=polled)
            f.capture.start(there())
            self.assertEqual((f.finish()["state"], f.capture.result, f.closed, f.logged), ("failed", None, 1, ["short recording: ReadError"]))
            f.capture.start(there())
            self.assertEqual(f.finish()["state"], "done", "it can be started again")

    def test_cancel_start_again_and_an_old_number(self):
        gate, held = threading.Event(), threading.Event()

        def hold(fake):
            polled(fake)
            if fake.looks == 3:
                held.set()
                gate.wait(10)
        f = Fake(on_wait=hold)
        first = f.capture.start(there())
        self.assertTrue(held.wait(10))
        again = f.capture.start(there())
        self.assertEqual((first["id"], again["id"], again["state"], again["last"] is not None), (1, 1, "running", True), "a second start joins the first")
        self.assertEqual(f.capture.cancel(7)["state"], "running")
        self.assertEqual((f.capture.cancel(1)["state"], f.capture.steps, f.capture.result), ("cancelled", [], None))
        self.assertEqual(f.capture.cancel(1)["state"], "cancelled")
        with mock.patch.object(K, "STILL_S", 0.01):
            self.assertEqual(f.capture.start(there())["id"], 1, "not while the old thread is still there")
        gate.set()
        f.capture.thread.join(10)
        self.assertEqual(f.closed, 1)
        self.assertEqual(f.capture.start(there())["id"], 2)
        self.assertEqual((f.finish()["state"], f.most, f.closed), ("done", 1, 2))

    def test_a_cancel_right_after_the_last_step(self):
        f, real = Fake(on_wait=polled), K.summary

        def late(steps):
            f.capture.cancel()
            return real(steps)
        with mock.patch.object(K, "summary", late):
            f.capture.start(there())
            self.assertEqual((f.finish()["state"], f.capture.result, f.logged), ("cancelled", None, []))

    def test_it_is_dropped_also_when_no_page_asks(self):
        f = Fake(on_wait=polled)
        f.capture.start(there())
        f.finish()
        f.capture.expire()
        self.assertIsNotNone(f.capture.result)
        f.now += K.KEPT_S + 1
        f.capture.expire()
        self.assertEqual((f.capture.state, f.capture.result), ("none", None))

    def test_the_thread_does_not_hold_the_page(self):
        f, now = Fake(on_wait=lambda fake: (polled(fake), kept.append(ref() is not None))), there()
        ref, kept = weakref.ref(now), []
        started = threading.Event()
        look = f.capture.look
        f.capture.look = lambda rates: (started.wait(10), look(rates))[1]
        f.capture.start(now)
        del now
        started.set()
        f.finish()
        self.assertEqual(set(kept), {False})

    def test_the_rows_of_the_page_are_left_as_they_are(self):
        now = there()
        before = json.dumps([now.procs, now.owned], default=sorted, sort_keys=True)
        f = Fake(on_wait=polled)
        f.capture.start(now)
        f.finish()
        self.assertEqual(json.dumps([now.procs, now.owned], default=sorted, sort_keys=True), before)


class OnTheScreen(Case):

    def setUp(self):
        super().setUp()
        self.fake = Fake(rows=self.rows, on_wait=polled)
        self.monitor.recording = self.fake.capture

    def test_the_token_the_origin_and_the_words(self):
        self.ask("GET", "/api/page")
        for body in ({"do": "start"}, {"do": "cancel"}):
            for bad in ({"X_Monitor_Token": None}, {"X_Monitor_Token": "x"}, {"Origin": None}, {"Origin": "https://evil.example"}, {"Host": "evil.example"}, {"Content_Type": "text/plain"}):
                self.assertEqual(self.ask("POST", "/api/record", body, **bad)[0], 403, bad)
        self.assertEqual(self.ask("GET", "/api/record", X_Monitor_Token=None)[0], 403)
        for bad in ({}, {"do": "stop"}, {"do": ["start"]}, {"do": "cancel", "id": "1"}, {"do": "cancel", "id": True}, [], 5):
            self.assertEqual(self.ask("POST", "/api/record", bad)[0], 400, bad)
        self.assertEqual(self.fake.looks, 0)

    def test_it_needs_a_page_and_leaves_no_trace(self):
        self.assertEqual(self.ask("POST", "/api/record", {"do": "start"})[0], 400)
        page = self.ask("GET", "/api/page")[1]
        with contextlib.closing(store.connect(self.path)) as con:
            before = list(con.iterdump())
        with self.monitor.lock, self.server.answering:  # as during a stop
            self.assertEqual(self.ask("POST", "/api/record", {"do": "start"})[1]["state"], "running")
            self.fake.capture.thread.join(10)
            done = self.ask("GET", "/api/record")[1]
        self.assertEqual(done["state"], "done")
        with contextlib.closing(store.connect(self.path)) as con:
            self.assertEqual(list(con.iterdump()), before)
        self.assertNotIn("onerror", json.dumps(done), "no title")
        self.assertEqual(page["rows"], self.ask("GET", "/api/page")[1]["rows"])
        self.assertEqual(self.activity(), [])


class OnThisPc(unittest.TestCase):
    """The real counters, on a program that this test starts."""

    def test_bytes_and_time_of_a_program_agree_with_what_it_did(self):
        with tempfile.TemporaryDirectory() as folder:
            code = ("import sys\nf = open(sys.argv[1], 'wb', buffering=0)\nsys.stdin.readline()\n"
                    "for _ in range(64): f.write(b'x' * 65536)\nf.close()\nf = open(sys.argv[1], 'rb', buffering=0)\nn = 0\n"
                    "while n < 64 * 65536: n += len(f.read(65536))\nprint('done', flush=True)\nsys.stdin.readline()\n")
            kid = subprocess.Popen([sys.executable, "-c", code, os.path.join(folder, "file")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   creationflags=machine.NO_WINDOW)
            try:
                while machine.activity()[kid.pid][2] == 0:
                    time.sleep(0.05)
                time.sleep(0.5)
                a = machine.activity()
                kid.stdin.write(b"\n")
                kid.stdin.flush()
                kid.stdout.readline()
                b = machine.activity()
                delta = K.used(a, b)[kid.pid]
                self.assertEqual((a[kid.pid][0], a[kid.pid][4]), (b[kid.pid][0], os.getpid()))
                self.assertTrue(all(0 <= x - 64 * 65536 < 65536 for x in delta[1:]), delta)
            finally:
                kid.stdin.close()
                kid.wait(10)
                kid.stdout.close()

    def test_one_real_second(self):
        rates = machine.Rates()
        try:
            a = K.look(rates)
            time.sleep(0.5)
            b = K.look(rates)
        finally:
            rates.close()
            rates.close()
        line = K.step(a, b, K.used(a.procs, b.procs))
        self.assertTrue(0.4 < line["s"] < 10)
        self.assertTrue(0 <= line["cpu"] <= 100 and 0 <= line["unowned"] <= line["cpu"])
        self.assertIn(os.getpid(), b.procs)

    def test_a_pc_without_counters(self):
        with mock.patch.dict(sys.modules, {"win32pdh": None}):
            rates = machine.Rates()
        self.assertEqual(rates.read(), {"pages_in": None, "pages_out": None, "disks": {}})
        rates.close()


if __name__ == "__main__":
    unittest.main()
