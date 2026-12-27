"""A short recording of what the PC does, second by second, that a person starts on the page.

It keeps sums and one line for each second in memory, and the process table of one second only. It
writes nothing and holds no titles: a row is named by its kind and key. docs/safety-model.md has the rules.
"""

import collections
import threading
import time
from dataclasses import dataclass

from . import machine, origins, owners

SECONDS = 30
EVERY_S = 1.0
LATE = 1.5            # a step this many times as long as planned is marked
MOST_STEPS = 60
LEFT_S = 10           # without a question from the page for so long, nobody is waiting for it
SLEPT_S = 2           # how far the clock may run ahead of the one that stops during sleep
KEPT_S = 600
STILL_S = 2
ROWS = 10
TICK = 10_000_000     # Windows counts processor time in units of 100 ns

STATES = ("none", "running", "done", "cancelled", "left", "slept", "failed")
# What each second says. None is not known. Bytes and pages are for each second.
FIGURES = ("cpu", "unowned", "ram_free", "commit", "pages_in", "pages_out", "disk_read", "disk_write", "disk_ms", "reads", "writes")
CHANGES = ("changed", "same", "unknown")
# What a person may want to look at next. None of them says what caused what.
HINTS = ("cpu", "unowned", "paging", "disk", "calm")


@dataclass
class Moment:
    clock: float      # seconds, also during sleep
    awake: int        # 100 ns, not during sleep
    at_ms: int
    idle: int
    total: int
    memory: dict
    procs: dict       # as machine.activity gives it
    rates: dict       # as machine.Rates gives it
    took_ms: float


def look(rates):
    """Read one moment."""
    began, clock = time.perf_counter(), time.monotonic()
    procs = machine.activity()
    awake, (idle, total), now = machine.awake_clock(), machine.cpu_totals(), machine.wall_ft()
    return Moment(clock, awake, machine.ft_to_ms(now), idle, total, machine.memory_totals(), procs, rates.read(), 1000 * (time.perf_counter() - began))


def used(before, after):
    """{pid: (processor time, bytes read, bytes written)} between two tables. None for a process whose figures make no sense.

    A process that began in between counts from its start. One that ended is missing, because nobody saw its last figures.
    """
    out = {}
    for pid, (start, *now) in after.items():
        was = before.get(pid)
        then = was[1:4] if was and was[0] == start else (0, 0, 0)
        gone = tuple(b - a for a, b in zip(then, now[:3]))
        out[pid] = None if min(gone) < 0 else gone
    return out


def step(before, after, deltas):
    """One line of the recording."""
    s = (after.awake - before.awake) / TICK
    whole = after.total - before.total
    known = [d for pid, d in deltas.items() if d and pid != 0]
    cpu = max(0.0, min(100.0, 100 * (1 - (after.idle - before.idle) / whole))) if whole > 0 else None
    disk = after.rates["disks"].get("_Total", {})
    busy = disk.get("transfers")
    return {
        "at_ms": after.at_ms, "s": s, "late": s > LATE * EVERY_S, "took_ms": after.took_ms,
        "cpu": cpu, "unowned": None if cpu is None else max(0.0, cpu - 100 * sum(d[0] for d in known) / whole),
        "ram_free": after.memory["ram_total"] - after.memory["ram_used"], "commit": after.memory["commit_used"],
        "pages_in": after.rates["pages_in"], "pages_out": after.rates["pages_out"],
        "disk_read": disk.get("read"), "disk_write": disk.get("write"),
        "disk_ms": 1000 * disk["seconds"] if busy and "seconds" in disk else None,  # without a transfer there is no time for one
        "reads": sum(d[1] for d in known) / s, "writes": sum(d[2] for d in known) / s,
    }


class Sums:
    """What the rows and the tools of Codex used over the whole recording."""

    def __init__(self, there):
        """there: the stop.Now of the page. It is only read."""
        self.owner, self.copy, self.rows, self.disks = {}, {}, collections.defaultdict(lambda: [0, 0, 0]), {}
        self.total, self.s = 0, 0.0
        for row in there.owned:
            for pid in row["pids"]:
                self.owner[pid, there.procs[pid]["start"]] = row["kind"], row["key"]
        found = origins.find(there.procs, there.owned)
        for pid, m in found.members.items():
            if m.role == "helper":
                self.copy[pid, there.procs[pid]["start"]] = m.name, m.copy
        self.state = dict.fromkeys(self.copy.values(), "same")

    def _place(self, pid, procs, seen=()):
        """(row, copy) of a process that the page did not know. It belongs to what started it, or counts by its name."""
        me = pid, procs[pid][0]
        if me not in self.owner:
            start, *_, ppid, name = procs[pid]
            parent = procs.get(ppid)
            row = copy = None
            if parent and pid != ppid and ppid not in seen and 0 < parent[0] <= start + owners.SECOND:
                row, copy = self._place(ppid, procs, (*seen, pid))
            if row is None or row[0] in ("program", "claude-desktop") or row[0] == "browser" and parent[5] != name:
                row, copy = ("program", name), None
            self.owner[me] = row
            if copy:
                self.copy[me] = copy
                self.state[copy] = "changed"  # it started something
        return self.owner[me], self.copy.get(me)

    def add(self, before, after, deltas):
        self.total += after.total - before.total
        self.s += (after.awake - before.awake) / TICK
        there = set()
        for pid, d in deltas.items():
            if pid == 0:
                continue
            row, copy = self._place(pid, after.procs)
            if d:
                sums = self.rows[row]
                for i in range(3):
                    sums[i] += d[i]
            if copy:
                there.add((pid, after.procs[pid][0]))
                if d and any(d):
                    self.state[copy] = "changed"
                elif not d and self.state[copy] == "same":
                    self.state[copy] = "unknown"
        for me, copy in self.copy.items():
            if me not in there and self.state[copy] == "same":
                self.state[copy] = "unknown"  # a part of it ended, or was never there
        for disk, of in after.rates["disks"].items():
            if disk != "_Total" and "read" in of and "write" in of:
                s, sums = (after.awake - before.awake) / TICK, self.disks.setdefault(disk, [0.0, 0.0, 0.0])
                for i, v in enumerate((of["read"] * s, of["write"] * s, s)):
                    sums[i] += v

    def result(self):
        io = max(1, sum(r + w for _, r, w in self.rows.values()))
        share = {row: max(cpu / max(1, self.total), (r + w) / io) for row, (cpu, r, w) in self.rows.items()}
        most = sorted(share, key=lambda row: (-share[row], row))[:ROWS]
        tools = {}
        for (name, _), state in self.state.items():
            tools.setdefault(name, dict.fromkeys(CHANGES, 0))[state] += 1
        return {
            "rows": [{"kind": row[0], "key": row[1], "cpu": 100 * self.rows[row][0] / self.total if self.total else None,
                      "reads": self.rows[row][1], "writes": self.rows[row][2]} for row in most if share[row] > 0],
            "tools": [{"name": name, **of} for name, of in sorted(tools.items())],
            "disks": [{"name": name, "read": r / s, "write": w / s, "known_s": s} for name, (r, w, s) in sorted(self.disks.items())],
        }


def summary(steps):
    """Average, highest and lowest of each figure, and for how many seconds it is not known."""
    out = {}
    for f in FIGURES:
        known = [(x["s"], x[f]) for x in steps if x[f] is not None]
        s = sum(k for k, _ in known)
        out[f] = {"average": sum(k * v for k, v in known) / s if s else None, "high": max((v for _, v in known), default=None),
                  "low": min((v for _, v in known), default=None), "missing_s": sum(x["s"] for x in steps if x[f] is None)}
    return out


def hints(steps, of, memory):
    """Which figures stood out. A threshold here only decides what is mentioned."""
    def high(f, limit):
        return of[f]["high"] is not None and of[f]["high"] >= limit
    out = [word for word, stands_out in (
        ("cpu", high("cpu", 90)), ("unowned", (of["unowned"]["average"] or 0) >= 10),
        ("paging", any((x["pages_in"] or 0) >= 1000 and x["ram_free"] < 0.1 * memory["ram_total"] for x in steps)),
        ("disk", any((x["disk_ms"] or 0) >= 25 for x in steps))) if stands_out]
    return out or ["calm"]


class Capture:
    """One recording at a time, on a thread of its own. It shares no lock with a reading or a stop."""

    def __init__(self, look=look, rates=machine.Rates, log=lambda text: None, clock=time.monotonic, wait=None):
        self.look, self.rates, self.log, self.clock = look, rates, log, clock
        self.wait = wait or (lambda stop, s: stop.wait(s))
        self.lock = threading.Lock()  # for the fields below, never held during a reading
        self.count, self.state, self.steps, self.result = 0, "none", [], None
        self.thread, self.stop, self.heard, self.ended, self.began = None, None, 0.0, 0.0, 0.0

    def start(self, there):
        """Begin one, unless one is running already. Gives what `status` gives, and that says whether one runs."""
        sums, last = Sums(there), self.thread  # the page itself holds titles, so the thread does not get it
        if last is not None and self.state != "running":
            last.join(STILL_S)  # one that was cancelled ends within a reading
        with self.lock:
            if self.thread is None or not self.thread.is_alive():
                self.count += 1
                self.state, self.steps, self.result = "running", [], None
                self.stop, self.heard, self.began = threading.Event(), self.clock(), self.clock()
                self.thread = threading.Thread(target=self._run, args=(sums, self.stop), daemon=True, name="short-recording")
                self.thread.start()
        return self.status()

    def cancel(self, number=None):
        """End the one that runs. A page that names an older one changes nothing."""
        with self.lock:
            if self.state == "running" and number in (None, self.count):
                self._end("cancelled")
        return self.status()

    def expire(self):
        """Drop a recording that ended a while ago, also when no page asks any more."""
        with self.lock:
            self._expire(self.clock())

    def _expire(self, now):
        if self.state not in ("running", "none") and now - self.ended > KEPT_S:
            self.state, self.result = "none", None

    def status(self):
        with self.lock:
            now = self.heard = self.clock()
            self._expire(now)
            running = self.state == "running"
            return {"id": self.count, "state": self.state, "planned_s": SECONDS, "kept_s": KEPT_S,
                    "covered_s": sum(x["s"] for x in self.steps) if running else self.result["covered_s"] if self.result else 0,
                    "last": self.steps[-1] if running and self.steps else None, "result": self.result}

    def _end(self, state, result=None):
        """Only the first end counts. The lock is held."""
        if self.state == "running":
            self.state, self.result, self.steps, self.ended = state, result, [], self.clock()
            self.stop.set()

    def _run(self, sums, stop):
        rates = None
        try:
            rates = self.rates()
            before = self.look(rates)
            began, n, state = before, 0, None
            while state is None:
                n += 1
                if self.wait(stop, max(0.0, began.clock + n * EVERY_S - self.clock())):
                    return
                after = self.look(rates)
                with self.lock:
                    alone = self.clock() - self.heard > LEFT_S
                if (after.clock - before.clock) - (after.awake - before.awake) / TICK > SLEPT_S:
                    state = "slept"
                elif alone:
                    state = "left"
                elif after.awake > before.awake:
                    deltas = used(before.procs, after.procs)
                    line = step(before, after, deltas)
                    sums.add(before, after, deltas)
                    with self.lock:
                        if self.state != "running" or self.stop is not stop:
                            return
                        self.steps.append(line)
                        steps = list(self.steps)  # a cancel empties the other one
                    n = max(n, int((after.clock - began.clock) / EVERY_S))  # a late step is not made up for
                    if (after.awake - began.awake) / TICK >= SECONDS - EVERY_S / 2 or len(steps) >= MOST_STEPS:
                        state = "done"
                    before = after
            result = None
            if state == "done":
                of = summary(steps)
                result = {"steps": steps, "figures": of, "hints": hints(steps, of, before.memory), "covered_s": sum(x["s"] for x in steps),
                          "late": sum(x["late"] for x in steps), "took_ms": sum(x["took_ms"] for x in steps) / len(steps),
                          "limit": before.memory["commit_limit"], "ram_total": before.memory["ram_total"], **sums.result()}
            with self.lock:
                self._end(state, result)
        except Exception as e:
            self.log("short recording: %s" % type(e).__name__)
            with self.lock:
                self._end("failed")
        finally:
            if rates is not None:
                rates.close()
