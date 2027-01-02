"""Measures the Windows app: the memory of its window and of its tray program, and its connections.

    python scripts/measure-app.py gate --exe EXE --work DIR --report FILE
                                       every run of the gate. It opens windows on the screen for some minutes
    python scripts/measure-app.py report --work DIR --report FILE
                                       write the report again from the stored results

EXE is the test copy of the app, a release build:
    cargo build --release --features test-copy --bin agent-resource-monitor-test

It measures the real shell with the real page and the real server, on the sample PC of demo/pc.py with invented
programs added. It ends only what it started. Several copies run side by side, because committed memory belongs to
each process, and their windows do not cover each other.
"""

import argparse
import collections
import concurrent.futures
import contextlib
import ctypes
import functools
import ipaddress
import json
import ntpath
import os
import pickle
import queue
import re
import secrets
import shutil
import socket
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "demo")]

from agent_resource_monitor import machine, owners, store  # noqa: E402

ROWS = 350
OPEN_MB, CLOSED_MB = 300, 15
SIZE = (1360, 860)
AT_S = (20, 40, 60)                # after the rows are on the page
TAURIS = ("msWebOOUI", "msPdfOOUI", "msSmartScreenProtection")  # what Tauri turns off itself
ENGINE = "msedgewebview2.exe"
TEST_COPY = json.loads((ROOT / "shell" / "tauri.test.conf.json").read_text("utf-8"))
TITLE = TEST_COPY["productName"]
JOB = secrets.token_hex(4)          # in the name of each copy, so that two measurements at the same time stay apart
# The engine asks Windows whether there is a way to this address. It sent no packet for that on 2027-01-01.
ASKS_FOR_A_WAY = {"[2603:1020:201:10::10f]:443"}
PAGES = ("overview", "processes", "history", "activity", "settings", "about")
STATES = {"overview": "Overview", "processes": "Processes", "details": "Processes, details open", "visited": "Processes, after every page"}
# The start options to try: a name, the options, and the features they turn off.
QUIET = ("--disable-background-networking", "--disable-component-update", "--disable-sync", "--no-first-run")
OPTIONS = {
    "no-gpu": (("--disable-gpu",), ()),
    "gpu-inside": (("--in-process-gpu",), ()),
    "one-renderer": (("--renderer-process-limit=1",), ()),
    "no-spare": ((), ("SpareRendererForSitePerProcess",)),
    "quiet": (QUIET, ()),
    "this-pc-only": (('--host-resolver-rules="MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"', "--no-proxy-server"), ()),
    "small-heap": (("--js-flags=--max-old-space-size=128",), ()),
}


LOG = " --log-net-log="            # the engine's own log. Each run adds the place of its file


def engine(*names):
    """The start options of the engine, with one list of features, because only the last one counts."""
    words = [w for n in names for w in OPTIONS[n][0]]
    return " ".join(["--disable-features=" + ",".join([*TAURIS, *(f for n in names for f in OPTIONS[n][1])]), *words])


def kept():
    """The start options that the app itself has."""
    text = (ROOT / "shell" / "src" / "names.rs").read_text("utf-8")
    inside = re.search(r"pub const ENGINE: &str = concat!\((.+?)\n\);", text, re.S)[1]
    return "".join(json.loads(part) for part in re.findall(r'"(?:[^"\\]|\\.)*"', inside))


# ---------- the page's server, for the app to start ----------

def padded(rows, at_ms):
    """The sample PC with invented programs added, until the list has this many rows."""
    import pc as sample
    pc = sample.PC(at_ms)
    explorer = next(r for r in pc.rows if r["name"] == "explorer.exe")

    def count():
        found, _, _ = pc.session_files(pc.now)
        return len(owners.assign(pc.procs(pc.now), found, pc.now, monitor_pid=pc.me)[0])
    have = count()
    if have > rows:
        raise SystemExit("The sample PC has %d rows already." % have)
    kinds = ("service", "helper", "updater", "agent", "host", "tray", "sync", "broker")
    for i in range(rows - have):  # as on a real PC, most programs are one process, and some are several
        name = "sample-%s-%03d.exe" % (kinds[i % len(kinds)], i)
        for _ in range(4 if i % 23 == 0 else 2 if i % 7 == 0 else 1):
            pc.add(explorer, name, pc.rnd.uniform(3, 90), hours=pc.rnd.uniform(1, 200), load=0.05 if i % 11 == 0 else 0.0)
    if count() != rows:
        raise SystemExit("The list has %d rows, and not %d." % (count(), rows))
    return pc


def prepare(rows, folder):
    """Write the sample PC and its history once, so that no server holds the memory of making them."""
    import pc as sample
    folder.mkdir(parents=True, exist_ok=True)
    pc = padded(rows, store.now_ms())
    with contextlib.closing(store.connect(folder / "monitor.db")) as con:
        sample.fill(con, pc)
    (folder / "pc.pickle").write_bytes(pickle.dumps(pc))


def serve_sample(folder):
    import pc as sample
    from agent_resource_monitor import screen
    pc = pickle.loads((folder / "pc.pickle").read_bytes())  # written by `prepare` a moment ago
    began = time.monotonic()
    m = sample.monitor(pc, lambda: store.connect(folder / "monitor.db"), lambda: pc.now + int((time.monotonic() - began) * owners.SECOND))
    screen.serve(print, lambda text: print(text, file=sys.stderr), browser=False, monitor=m, until_input_closes=True)


def serve_real(folder):
    """The real reading of this PC, with a history of its own. Nothing can be stopped with it."""
    from agent_resource_monitor import screen
    m = screen.Monitor(connect=lambda: store.connect(folder / "monitor.db"), only=set())
    screen.serve(print, lambda text: print(text, file=sys.stderr), browser=False, monitor=m, until_input_closes=True)


# ---------- looking at this PC ----------

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def is_here(address):
    return ipaddress.ip_address(address.partition("%")[0]).is_loopback


def is_test_copy(exe):
    """Whether a file is the test copy by its name. The installed app shares its signal and its task with the real one."""
    return exe.is_file() and exe.name.lower() == TEST_COPY["mainBinaryName"].lower() + ".exe"


def has_its_data_in(row, folder):
    """Whether a process of the engine keeps its data below this folder. Only the option itself counts, with whole names."""
    data = owners._profile(row)
    return row["name"] == ENGINE and bool(data) and ntpath.normpath(data).startswith(ntpath.normpath(str(folder)).lower() + "\\")


def part(row):
    """What a process of the app is, in a word."""
    if row["name"] != ENGINE:
        return "server" if row["name"].startswith("python") else "console" if row["name"] == "conhost.exe" else row["name"]
    kind = re.search(r"--type=([\w-]+)", row["cmd"])
    what = re.search(r"--utility-sub-type=([\w.]+)", row["cmd"])
    return "engine: " + (what[1].rsplit(".", 1)[-1] if what else kind[1] if kind else "main")


class Counters(ctypes.Structure):
    """PROCESS_MEMORY_COUNTERS_EX2 of Windows."""
    _fields_ = [("size", ctypes.c_ulong), ("faults", ctypes.c_ulong), *((n, ctypes.c_size_t) for n in (
        "peak_ws", "ws", "peak_paged", "paged", "peak_nonpaged", "nonpaged", "pagefile", "peak_pagefile", "private", "private_ws")), ("shared", ctypes.c_uint64)]


kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.OpenProcess.restype = ctypes.c_void_p


def shared_mb(pid):
    """Committed memory that a process shares with others. It is not in the limit, and two that share a part both count it."""
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return 0.0
    try:
        c = Counters(size=ctypes.sizeof(Counters))
        return c.shared / 2 ** 20 if kernel32.K32GetProcessMemoryInfo(ctypes.c_void_p(handle), ctypes.byref(c), c.size) else 0.0
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(handle))


class Watch(threading.Thread):
    """Reads the process table and the connections every two seconds, once for all runs."""

    def __init__(self):
        super().__init__(daemon=True)
        self.new = threading.Condition()
        self.procs, self.at, self.runs, self.failed, self.over = {}, 0.0, [], None, False

    def run(self):
        import psutil
        while not self.over:
            began = time.monotonic()
            try:
                procs = machine.read_processes()[0]
                connections = psutil.net_connections("inet")
            except Exception as e:  # without it nothing can be measured, so every run has to hear of it
                with self.new:
                    self.failed = e
                    self.new.notify_all()
                return
            with self.new:
                self.procs, self.at = procs, began
                for run in self.runs:
                    run.saw(procs, connections)
                self.new.notify_all()
            time.sleep(max(0.0, 2 - (time.monotonic() - began)))

    def after(self, moment):
        """The first table that was read after this moment."""
        with self.new:
            self.new.wait_for(lambda: self.at >= moment or self.failed, 60)
            if self.failed or self.at < moment:
                raise RuntimeError("The process table could not be read: %s" % self.failed)
            return self.procs


user32 = ctypes.WinDLL("user32", use_last_error=True)


def windows_of(pid):
    """The windows of the app that a person can see. It also has others, which no click reaches."""
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def each(handle, _):
        owner = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(ctypes.c_void_p(handle), ctypes.byref(owner))
        title = ctypes.create_unicode_buffer(100)
        user32.GetWindowTextW(ctypes.c_void_p(handle), title, 100)
        if owner.value == pid and title.value == TITLE and user32.IsWindowVisible(ctypes.c_void_p(handle)):
            found.append(handle)
        return True
    user32.EnumWindows(each, None)
    return found


def seen():
    """Whether a person could see the windows now. Behind a screen saver or the lock screen nobody can, and the engine does not notice."""
    user32.OpenInputDesktop.restype = ctypes.c_void_p
    desktop = user32.OpenInputDesktop(0, False, 1)
    if not desktop:
        return False
    name = ctypes.create_unicode_buffer(100)
    user32.GetUserObjectInformationW(ctypes.c_void_p(desktop), 2, name, 200, None)
    user32.CloseDesktop(ctypes.c_void_p(desktop))
    return name.value == "Default"


def uncovered(handle):
    """Whether nothing lies over a window, at nine points of it. The engine stops drawing in a covered one."""
    class Rect(ctypes.Structure):
        _fields_ = [(n, ctypes.c_long) for n in ("left", "top", "right", "bottom")]

    class Point(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
    user32.WindowFromPoint.argtypes, user32.WindowFromPoint.restype = [Point], ctypes.c_void_p
    user32.GetAncestor.argtypes, user32.GetAncestor.restype = [ctypes.c_void_p, ctypes.c_uint], ctypes.c_void_p
    r = Rect()
    if user32.IsIconic(ctypes.c_void_p(handle)) or not user32.GetWindowRect(ctypes.c_void_p(handle), ctypes.byref(r)):
        return False
    spots = [Point(r.left + (r.right - r.left) * x // 10, r.top + (r.bottom - r.top) * y // 10) for x in (1, 5, 9) for y in (1, 5, 9)]
    return all(user32.GetAncestor(user32.WindowFromPoint(spot), 2) == handle for spot in spots)


def places(side_by_side):
    """Where the windows go: at the right edge of a screen that holds them all, and not of the main one if another does."""
    class Info(ctypes.Structure):
        _fields_ = [("size", ctypes.c_ulong), ("screen", ctypes.c_long * 4), ("work", ctypes.c_long * 4), ("flags", ctypes.c_ulong)]
    screens = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    def each(monitor, *_):
        info, dpi = Info(size=ctypes.sizeof(Info)), ctypes.c_uint()
        user32.GetMonitorInfoW(ctypes.c_void_p(monitor), ctypes.byref(info))
        ctypes.WinDLL("shcore").GetDpiForMonitor(ctypes.c_void_p(monitor), 0, ctypes.byref(dpi), ctypes.byref(ctypes.c_uint()))
        screens.append((info.flags & 1, dpi.value, tuple(info.work)))
        return True
    user32.EnumDisplayMonitors(None, None, each, None)
    wide, high = SIZE[0] + 20, SIZE[1] + 50  # with the frame
    fitting = []
    for main, dpi, (left, top, right, bottom) in screens:
        grid = [(right - wide * (c + 1), top + high * r) for r in range((bottom - top) // high) for c in range((right - left) // wide)]
        if dpi == 96 and grid:
            fitting.append((len(grid) < side_by_side, main, grid))
    if not fitting:
        raise SystemExit("No screen with a scale of 100% has room for the window.")
    return min(fitting)[2][:side_by_side]


# ---------- one start of the app ----------

class Run:
    """The app, from its start to its end. Everything that it registers has a number of its own."""

    def __init__(self, watch, exe, folder, at, number, *, page="overview", rows=ROWS, options=None, port=True, real=False, data=None):
        self.watch, self.exe, self.folder, self.rows, self.real = watch, exe, folder, rows, real
        self.port = free_port() if port else None
        folder.mkdir(parents=True)
        if data:
            for file in data.iterdir():
                shutil.copy(file, folder)
        with contextlib.closing(store.connect(folder / "monitor.db")) as con:
            store.keep_view(con, {"tab": page})
        command = [sys.executable, "-B", "-u", str(Path(__file__).resolve()), "serve-real" if real else "serve-sample", "--work", str(folder)]
        self.env = {**os.environ, "AGENT_RESOURCE_MONITOR_HOME": str(folder), "AGENT_RESOURCE_MONITOR_TEST_SERVER": json.dumps(command),
                    "AGENT_RESOURCE_MONITOR_TEST_AT": "%d,%d" % at, "AGENT_RESOURCE_MONITOR_TEST_NUMBER": str(number)}
        if options is not None:
            self.env["AGENT_RESOURCE_MONITOR_TEST_ENGINE"] = options.replace(LOG, LOG + str(folder / "net.json"))
        if self.port:
            self.env["AGENT_RESOURCE_MONITOR_TEST_PORT"] = str(self.port)
        self.tree, self.elsewhere, self.silent, self.apart = {}, set(), set(), set()
        self.looks, self.app = 0, None

    def __enter__(self):
        self.errors = (self.folder / "shell.txt").open("wb")
        self.began = time.monotonic()
        self.app = subprocess.Popen([str(self.exe)], env=self.env, stdin=subprocess.DEVNULL, stdout=self.errors, stderr=self.errors)
        with self.watch.new:
            self.watch.runs.append(self)
        return self

    def __exit__(self, *_):
        """Let it leave by itself, and end only this one process if it does not. Its server then sees that its input closed."""
        try:
            if self.app.poll() is None:
                self.start_again("--exit")
                self.app.wait(40)
        except subprocess.TimeoutExpired:
            self.app.kill()
            print("It did not leave by itself and was ended.", file=sys.stderr)
        finally:
            with self.watch.new:
                self.watch.runs.remove(self)
            self.errors.close()

    def start_again(self, *words):
        """A second start, which has to end by itself and leave the rest to the first one."""
        subprocess.run([str(self.exe), *words], env=self.env, stdin=subprocess.DEVNULL, stdout=self.errors, stderr=self.errors, timeout=30, check=True)

    def mine(self, procs):
        """Every process of this app, from two sides: what is below the shell, and every engine with its data folder."""
        below = set(owners.subtree(owners.children_map(procs), self.app.pid)) if self.app.pid in procs else set()
        return below, {p for p, r in procs.items() if has_its_data_in(r, self.folder)}

    def left(self):
        """What still runs of this app, but for the shell itself."""
        return set.union(*self.mine(self.watch.after(time.monotonic()))) - {self.app.pid}

    def on_the_screen(self):
        """Whether a person could see the whole window now."""
        found = windows_of(self.app.pid)
        return seen() and len(found) == 1 and uncovered(found[0])

    def answers(self):
        """Whether the engine of this app holds the debugging port. The port was free before the start, and any program could take it."""
        import psutil
        holders = {c.pid for c in psutil.net_connections("tcp") if c.status == psutil.CONN_LISTEN and c.laddr.port == self.port}
        return bool(holders) and holders <= set.union(*self.mine(self.watch.procs))

    def saw(self, procs, connections):
        below, named = self.mine(procs)
        self.looks += 1
        self.apart |= {part(procs[p]) for p in named - below}
        for p in below | named:
            row = procs[p]
            parent = procs.get(row["ppid"])
            words = sorted(set(re.findall(r"(?<!\S)--([\w-]+)", row["cmd"]))) if row["name"] == ENGINE else []
            self.tree[p] = {"part": "shell" if p == self.app.pid else part(row), "name": row["name"], "options": words,
                            "parent": "shell" if row["ppid"] == self.app.pid else part(parent) if parent and row["ppid"] in below | named else None}
        for c in connections:
            if c.pid in below | named:
                if c.raddr and not is_here(c.raddr.ip):
                    self.elsewhere.add("%s to %s port %d" % (part(procs[c.pid]), c.raddr.ip, c.raddr.port))
                elif c.type == socket.SOCK_DGRAM:
                    self.silent.add("%s, UDP port %s" % (part(procs[c.pid]), c.laddr.port if c.laddr.port < 49152 else "of its own"))

    def memory(self, moment):
        """{part: committed MB} at the first look after this moment."""
        procs = self.watch.after(moment)
        out = collections.Counter()
        below, named = self.mine(procs)
        for p in below | named:
            out["shell" if p == self.app.pid else part(procs[p])] += procs[p]["priv"]
        return dict(out)

    def cpu(self):
        """Seconds of processor time that the app has used so far."""
        procs = self.watch.after(time.monotonic())
        below, named = self.mine(procs)
        return sum(procs[p]["cpu"] for p in below | named) / 1e7

    def window(self, there=True, within=40):
        end = time.monotonic() + within
        while bool(found := windows_of(self.app.pid)) != there:
            if time.monotonic() > end or self.app.poll() is not None:
                raise RuntimeError("The window is %s. %s" % ("missing" if there else "still there", (self.folder / "shell.txt").read_text("utf-8", "replace")))
            time.sleep(0.05)
        return found

    def close(self):
        """What a click on the X sends."""
        for handle in self.window():
            user32.PostMessageW(ctypes.c_void_p(handle), 0x0010, 0, 0)
        self.window(there=False)
        return time.monotonic()

    @contextlib.contextmanager
    def page(self):
        """The page in the window, through the engine's debugging port. It lets go before anything is measured."""
        from playwright.sync_api import Error, sync_playwright
        with sync_playwright() as playwright:
            end, why = time.monotonic() + 40, "its engine does not hold the port"
            while True:
                try:
                    if self.answers():
                        browser = playwright.chromium.connect_over_cdp("http://127.0.0.1:%d" % self.port)
                        if browser.contexts and browser.contexts[0].pages:
                            break
                        why = "it shows no page"
                        browser.close()
                except Error as e:
                    why = str(e)
                if time.monotonic() > end:
                    raise RuntimeError("The page cannot be looked into: %s" % why)
                time.sleep(0.1)
            try:
                page = browser.contexts[0].pages[0]
                page.set_default_timeout(40_000)
                yield page
            finally:
                browser.close()

    def rows_shown(self, page, state="processes"):
        """Wait for the rows, and make sure that they are all there and that the engine draws them."""
        page.wait_for_function("() => document.querySelectorAll('#list [data-row]').length > 0")
        found = page.evaluate("""() => ({rows: document.querySelectorAll('#list [data-row]').length, visible: document.visibilityState,
            size: [innerWidth, innerHeight], scale: devicePixelRatio, closed: document.getElementById('fresh').textContent,
            tab: document.querySelector('#tabs [aria-selected=true]').dataset.tab})""")
        if not self.real and found["rows"] != self.rows:
            raise RuntimeError("The page has %d rows, and not %d." % (found["rows"], self.rows))
        if found["visible"] != "visible" or found["scale"] != 1 or found["size"] != list(SIZE):
            raise RuntimeError("The window is not as it has to be: %s" % found)
        if found["tab"] != ("overview" if state == "overview" else "processes"):
            raise RuntimeError("The window shows %s." % found["tab"])
        return found["rows"]


FEWER = """(most) => {
  const all = list.arrange;
  list.arrange = (...given) => {
    const out = all(...given);
    let left = most;
    for (const g of out.groups) { g.items = g.items.slice(0, left); left -= g.items.length; }
    return out;
  };
  drawList();
}"""


def measure(run, state, fewer=None):
    """Bring the page into a state, and read the memory 20, 40 and 60 seconds later."""
    out = {"state": state}
    if run.port:
        with run.page() as page:
            run.rows_shown(page, "overview" if state == "overview" else "processes")
            out["open_s"] = round(time.monotonic() - run.began, 1)
            if fewer:
                page.evaluate(FEWER, fewer)
            if state == "details":
                page.click("#list [data-row] >> nth=0")
                page.wait_for_selector("#details table.procs")
            if state == "visited":
                for tab in (*PAGES, "processes"):
                    page.click("#tab-" + tab)
                    page.wait_for_timeout(1_200)
    else:
        run.window()
        time.sleep(4)  # nothing can look into the page, and its rows are there after about two seconds
    shown = time.monotonic()
    looks, shared, visible = [], [], run.on_the_screen()
    for s in AT_S:
        while (left := shown + s - time.monotonic()) > 0:  # all the time, because a window that was covered holds less for a while
            time.sleep(min(1, left))
            visible = visible and run.on_the_screen()
        looks.append(run.memory(shown + s))
        visible = visible and run.on_the_screen()
        shared.append(round(sum(shared_mb(p) for p in set.union(*run.mine(run.watch.procs))), 1))
    out |= {"looks": looks, "mb": [round(sum(one.values()), 1) for one in looks], "shared": shared, "seen": visible}
    if run.port:
        with run.page() as page:
            out["rows"] = run.rows_shown(page, state) if not fewer else page.evaluate("document.querySelectorAll('#list [data-row]').length")
            if state == "processes" and not fewer:
                out["scroll_cpu_s"] = scroll(run, page)
    return out


def scroll(run, page):
    """Processor time for five seconds of scrolling through the list."""
    before = run.cpu()
    page.mouse.move(700, 600)
    for i in range(100):
        page.mouse.wheel(0, 400 if i // 25 % 2 == 0 else -400)
        page.wait_for_timeout(50)
    return round(run.cpu() - before, 2)


def rights(run):
    """What the page may not do, tried in the real window. Every answer has to be a refusal."""
    with run.page() as page:
        run.rows_shown(page)
        before = page.url
        called = page.evaluate("""async () => {
          const inside = window.__TAURI_INTERNALS__;
          if (!inside) return ["there is nothing to call"];
          const out = [];
          for (const [name, given] of [["plugin:app|version", {}], ["plugin:window|close", {label: inside.metadata?.currentWindow?.label ?? "page-1"}], ["plugin:webview|create_webview_window", {options: {label: "other"}}]]) {
            out.push(await Promise.race([inside.invoke(name, given).then((a) => name + " ANSWERED " + JSON.stringify(a), () => name + " refused"),
              new Promise((end) => setTimeout(() => end(name + " no answer"), 4000))]));
          }
          return out;
        }""")
        opened = page.evaluate("window.open('/') === null")
        page.evaluate("() => { setTimeout(() => { location.href = location.origin.replace('127.0.0.1', 'localhost') + '/'; }, 0); }")
        page.wait_for_timeout(1_500)
        stayed = page.url == before and page.evaluate("document.querySelectorAll('#list [data-row]').length") == run.rows
        return {"calls": called, "another window is refused": opened, "another address is refused": stayed, "windows": len(windows_of(run.app.pid))}


def asked_for(run):
    """Which hosts the engine asks for in two minutes, from its own network log. This sees what a look at connections can miss."""
    run.window()
    time.sleep(AT_S[-1] * 2)
    closed = run.close()
    while run.left():  # the log is complete when the engine has ended
        if time.monotonic() > closed + 60:
            raise RuntimeError("Something still runs a minute after the window was closed.")
    log = (run.folder / "net.json").read_text("utf-8", "replace")
    hosts = collections.Counter(re.findall(r'"url":"(?:https?|wss?)://([^/":]+)', log))
    names = set(re.findall(r'"host":"(?:https?://)?([^/":]+)', log))
    return {"state": "asked for", "size": len(log), "hosts": dict(hosts), "names": sorted(names - set(hosts)),
            "connected": sorted(set(re.findall(r'"(?:remote_)?address(?:_list)?":\[?"([^"]+)"', log)))}


def closing(run):
    """The memory after the window was closed once, and after five more rounds of opening and closing."""
    out = {"state": "closed", "opened_s": []}

    def look(closed, seconds):
        time.sleep(max(0, closed + seconds - time.monotonic()))
        one = run.memory(closed + seconds)
        return {"after_s": seconds, "parts": one, "processes": len(set.union(*run.mine(run.watch.after(closed + seconds)))), "mb": round(sum(one.values()), 1)}
    with run.page() as page:
        run.rows_shown(page)
        page.wait_for_timeout(5_000)
    out["rights"] = rights(run)
    closed = run.close()
    out["once"] = [look(closed, 30), look(closed, 60)]
    for _ in range(5):
        began = time.monotonic()
        run.start_again()
        run.window()
        with run.page() as page:
            run.rows_shown(page)
            out["opened_s"].append(round(time.monotonic() - began, 1))
        closed = run.close()
        while run.left():  # the next round is a new start of the server
            if time.monotonic() > closed + 60:
                raise RuntimeError("Something still runs a minute after the window was closed.")
        out.setdefault("gone_s", []).append(round(time.monotonic() - closed, 1))
    out["five times"] = [look(closed, 30), look(closed, 60)]
    return out


# ---------- every run ----------

def jobs_of(phase):
    """What to run, as (name, state, job). The name says what the report does with it."""
    def run(state, **more):
        page = "overview" if state == "overview" else "processes"
        fewer = more.pop("fewer", None)
        return {"page": page, **more}, functools.partial(measure, state=state, fewer=fewer)
    if phase in ("first", "last"):  # with Tauri's own options, and with those of the app
        own = {"options": engine()} if phase == "first" else {}
        out = [("closed", "closed", ({"page": "processes", **own}, closing)),  # the longest first
               ("asked for", "asked for", ({"options": (engine() if phase == "first" else kept()) + LOG}, asked_for))]
        out += [("gate", s, run(s, **own)) for s in STATES for _ in range(3)]
        out += [("without the port", "overview", run("overview", port=False, **own))]
        out += [("%d rows" % n, s, run(s, rows=n, **own)) for n in (198, 224) for s in ("overview", "processes")]
        return out + [("this PC", s, run(s, real=True, **own)) for s in ("overview", "processes")]
    if phase == "short":  # every check of the gate once, for CI
        return [("closed", "closed", ({"page": "processes"}, closing)), ("asked for", "asked for", ({"options": kept() + LOG}, asked_for))] + [
            ("gate", s, run(s)) for s in ("overview", "processes")]
    if phase == "closed":
        return [("closed", "closed", ({"page": "processes"}, closing))]
    if phase == "trial":
        return [(phase, s, run(s)) for s in STATES] + [(phase, "overview", run("overview", port=False)), (phase, "processes", run("processes", real=True))]
    if phase == "options":
        return [(name + " asked for", "asked for", ({"options": engine(name) + LOG}, asked_for)) for name in ("quiet", "this-pc-only")] + [
            (name, s, run(s, options=engine(name))) for name in OPTIONS for s in ("overview", "processes") for _ in range(2)]
    if phase == "trims":
        return [("the first %d rows" % n, s, run(s, fewer=n)) for n in (150, 40) for s in ("details", "visited") for _ in range(2)]
    return [("alone", s, run(s)) for s in ("overview", "processes")] + [("this PC", "overview", run("overview", real=True))]  # one at a time


def measured(args, phase):
    """Run one phase, and store each result as soon as it is there."""
    spots = queue.Queue()
    side_by_side = 1 if phase == "alone" else args.side_by_side
    for spot in enumerate(places(side_by_side)):
        spots.put(spot)
    work = args.work / phase
    if work.exists():
        raise SystemExit("%s is there already. Give another folder, or delete it." % work)
    jobs = jobs_of(phase)
    sizes = {job[0].get("rows", ROWS) for _, _, job in jobs}
    with concurrent.futures.ThreadPoolExecutor(len(sizes)) as pool:
        for done in [pool.submit(subprocess.run, [sys.executable, "-B", __file__, "prepare", "--rows", str(n), "--work", str(args.work / "data" / str(n))], check=True)
                     for n in sizes if not (args.work / "data" / str(n) / "pc.pickle").exists()]:
            done.result()
    watch = Watch()
    watch.start()
    lock, results = threading.Lock(), args.work / "results.jsonl"

    def one(i, name, state, job):
        spot, at = spots.get()
        given, work_on = job
        began = time.monotonic()
        try:
            data = None if given.get("real") else args.work / "data" / str(given.get("rows", ROWS))
            with Run(watch, args.exe, work / str(i), at, "%d-%s" % (spot, JOB), data=data, **given) as run:
                out = work_on(run)
            out |= {"elsewhere": sorted(run.elsewhere), "udp": sorted(run.silent), "apart": sorted(run.apart), "looks_at_connections": run.looks,
                    "tree": [t for _, t in sorted(run.tree.items())]}
        except Exception as e:
            out = {"state": state, "failed": "%s: %s" % (type(e).__name__, e)}
        finally:
            spots.put((spot, at))
        out |= {"phase": phase, "name": name, "options": given.get("options"), "took_s": round(time.monotonic() - began)}
        with lock, results.open("a", encoding="utf-8") as file:
            file.write(json.dumps(out) + "\n")
        print("%-8s %-20s %-10s %s" % (phase, name, state, out.get("failed") or out.get("mb") or out.get("hosts") or [x["mb"] for x in out.get("once", []) + out.get("five times", [])]), flush=True)
    try:
        with concurrent.futures.ThreadPoolExecutor(side_by_side) as pool:
            for done in [pool.submit(one, i, *job) for i, job in enumerate(jobs)]:
                done.result()
    finally:
        watch.over = True
        watch.join(10)


# ---------- the report ----------

def read_results(work):
    return [json.loads(line) for line in (work / "results.jsonl").read_text("utf-8").splitlines()]


def largest(results, **like):
    """The largest figure of each run that fits, or nothing when none does."""
    return [max(r["mb"]) for r in results if "mb" in r and all(r.get(k) == v for k, v in like.items())]


def refused(rights):
    """Whether the page could do nothing that it may not do."""
    calls = rights.get("calls") or []
    return bool(calls) and all(c.endswith(" refused") or c == "there is nothing to call" for c in calls) and rights.get("windows") == 1 \
        and rights.get("another window is refused") is True and rights.get("another address is refused") is True


def went_out(run):
    """What the engine's own log names that is not this PC. A way that it only asked for is left out."""
    def here(text):
        host = re.sub(r":\d+$", "", text).strip("[]") if text.count(":") == 1 or text.startswith("[") else text
        try:
            return is_here(host)
        except ValueError:  # a name
            return False
    return sorted(x for x in {*run["hosts"], *run["names"], *run["connected"]} - ASKS_FOR_A_WAY if not here(x))


def verdict(results, phase):
    """{limit: (figure, whether it holds)} for AC-1 to AC-3, from one phase. Only windows that could be seen count.

    What was not measured does not hold.
    """
    out = {}
    for state in ("overview", "processes"):
        runs = largest(results, phase=phase, name="gate", state=state, seen=True)
        out[state] = (max(runs, default=None), len(runs) >= (1 if phase == "short" else 3) and max(runs) <= OPEN_MB)
    closed = [r for r in results if r["phase"] == phase and r["name"] == "closed" and "once" in r]
    last = [look for r in closed for look in (r["once"][-1], r["five times"][-1])]
    out["closed"] = (max((x["mb"] for x in last), default=None), bool(last) and all(x["mb"] <= CLOSED_MB and x["processes"] == 1 for x in last))
    of_phase = [r for r in results if r["phase"] == phase]
    elsewhere = sorted({e for r in of_phase for e in r.get("elsewhere", ())})
    out["network"] = (elsewhere, bool(of_phase) and not elsewhere)
    logs = [r for r in of_phase if r.get("size") and "hosts" in r]
    out["the engine's log"] = (sorted({x for r in logs for x in went_out(r)}), bool(logs) and not any(map(went_out, logs)))
    tried = [r.get("rights") or {} for r in closed]
    out["rights of the page"] = (tried, bool(tried) and all(map(refused, tried)))
    out["failed"] = ([r["failed"] for r in of_phase if "failed" in r], not any("failed" in r for r in of_phase))
    return out


def report(work, to):
    """The figures, as tables. What they mean is added by hand."""
    results = read_results(work)
    lines = ["# The gate of E-10 (the Windows app): figures", "", "Made by `scripts/measure-app.py`. All figures are committed memory in MB. "
             "The limit is %d MB with the window open and %d MB with it closed." % (OPEN_MB, CLOSED_MB), ""]
    phases = list(dict.fromkeys(r["phase"] for r in results))

    def table(heads, rows):
        lines.extend(["| %s |" % " | ".join(heads), "|%s" % ("---|" * len(heads)), *("| %s |" % " | ".join(map(str, r)) for r in rows), ""])
    for phase in phases:
        mine = [r for r in results if r["phase"] == phase]
        lines += ["## Runs: %s" % phase, ""]
        groups = collections.OrderedDict()
        for r in mine:
            groups.setdefault((r["name"], r["state"]), []).append(r)
        rows = []
        for (name, state), runs in groups.items():
            tops = [max(r["mb"]) for r in runs if "mb" in r]
            if tops:
                cpu = [r["scroll_cpu_s"] for r in runs if "scroll_cpu_s" in r]
                rows.append([name, STATES.get(state, state), runs[0].get("rows", "not seen"), "**%.1f**" % max(tops), ", ".join("%.1f" % t for t in tops), "%.1f" % (max(tops) - min(tops)),
                             max((x for r in runs for x in r.get("shared", ())), default="-"), "yes" if all(r.get("seen") for r in runs) else "**no**", "%.2f" % statistics.median(cpu) if cpu else "-"])
        if rows:
            table(("What", "State", "Rows", "Largest", "Each run", "Spread", "Shared, not counted", "On the screen", "Processor seconds for 5 s of scrolling"), rows)
        for r in mine:
            if "failed" in r:
                lines += ["**Failed:** %s, %s: %s" % (r["name"], r["state"], r["failed"]), ""]
        for r in mine:
            if "once" in r:
                table(("Window closed", "Seconds after", "MB", "Processes"), [[when, x["after_s"], x["mb"], x["processes"]] for when in ("once", "five times") for x in r[when]])
                lines += ["Opening took %s s, until the rows were there. After closing, everything below the shell was gone within %s s." % (
                    ", ".join(map(str, r["opened_s"])), ", ".join(map(str, r["gone_s"]))), "", "What the page may not do: `%s`" % json.dumps(r["rights"]), ""]
        for r in mine:
            if "hosts" in r:
                lines += ["The engine's own network log (%d KB) has requests to: %s. Other names in it: %s. Addresses: %s." % (
                    r["size"] // 1024, ", ".join("%s (%d)" % h for h in sorted(r["hosts"].items())) or "nothing", ", ".join(r["names"]) or "none", ", ".join(r["connected"]) or "none"), ""]
        gate = [r for r in mine if r["name"] in ("gate", "this PC", "alone") and "looks" in r]
        if gate:
            lines += ["### Where the memory is, in the largest look of the largest run", ""]
            best = {}
            for r in gate:
                key = (r["name"], r["state"])
                if key not in best or max(r["mb"]) > max(best[key]["mb"]):
                    best[key] = r
            parts = sorted({p for r in best.values() for look in r["looks"] for p in look})
            table(("Part", *("%s: %s" % (n, STATES[s]) for n, s in best)),
                  [[p, *("%.1f" % r["looks"][r["mb"].index(max(r["mb"]))].get(p, 0) for r in best.values())] for p in parts])
        looks = sum(r.get("looks_at_connections", 0) for r in mine)
        elsewhere = sorted({e for r in mine for e in r.get("elsewhere", ())})
        lines += ["Connections: %d looks. To another computer: %s. UDP: %s." % (looks, "; ".join(elsewhere) or "none", "; ".join(sorted({u for r in mine for u in r.get("udp", ())})) or "none"),
                  "Engine processes that Windows does not place below the shell: %s." % (", ".join(sorted({a for r in mine for a in r.get("apart", ())})) or "none"), ""]
    trees = [r["tree"] for r in results if r.get("tree")]
    if trees:
        lines += ["## The processes of the app", ""]
        seen = collections.OrderedDict()
        for tree in trees:
            for t in tree:
                seen.setdefault((t["part"], t["name"], t["parent"]), set()).update(t["options"])
        table(("Part", "Program", "Started by", "Names of its options"), [[p, n, up or "-", ", ".join("`%s`" % o for o in sorted(options)) or "-"] for (p, n, up), options in sorted(seen.items(), key=str)])
    to.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("do", choices=("gate", "report", "prepare", "serve-sample", "serve-real"))
    parser.add_argument("--exe", type=Path, help="the test copy of the app")
    parser.add_argument("--work", type=Path, required=True, help="a folder for the results and for what the app stores")
    parser.add_argument("--report", type=Path, help="the file to write")
    parser.add_argument("--rows", type=int, default=ROWS)
    parser.add_argument("--phase", choices=("short", "trial", "first", "options", "last", "trims", "alone", "closed"), default="last",
                        help="last is the gate, with the start options of the app, and short has every check of it once. The others are for trying something out")
    parser.add_argument("--unseen", action="store_true", help="measure behind a screen saver too. Such runs do not count")
    parser.add_argument("--seconds", help="when to look after the rows are there, such as 5,10. Only for the phase trial")
    parser.add_argument("--side-by-side", type=int, default=4, help="how many copies run at the same time")
    args = parser.parse_args()
    if args.seconds:
        if args.phase != "trial":
            parser.error("--seconds is for --phase trial only, because the gate has fixed times.")
        global AT_S
        AT_S = tuple(int(s) for s in args.seconds.split(","))
    if args.do == "prepare":
        return prepare(args.rows, args.work)
    if args.do == "serve-sample":
        return serve_sample(args.work)
    if args.do == "serve-real":
        return serve_real(args.work)
    args.work = args.work.resolve()
    args.work.mkdir(parents=True, exist_ok=True)
    if args.do == "gate":
        if not args.exe or not is_test_copy(args.exe):
            raise SystemExit("--exe has to name the test copy of the app, %s.exe, and never the app itself." % TEST_COPY["mainBinaryName"])
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        if not seen():
            if not args.unseen:
                raise SystemExit("A screen saver or the lock screen covers everything, so no window can be seen. --unseen measures all the same, and nothing then counts.")
        else:
            kernel32.SetThreadExecutionState(0x80000003)  # no screen saver until this program ends
        measured(args, args.phase)
    results = report(args.work, args.report or args.work / "report.md")
    found = verdict(results, args.phase)
    print(json.dumps(found, indent=1))
    return 0 if args.phase not in ("last", "short") or all(holds for _, holds in found.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
