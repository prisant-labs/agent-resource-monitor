"""CPU and GPU averages between two readings. Pure functions.

Windows keeps running totals of CPU and GPU time per process. The change in a total between
two runs, divided by the time between them, is the average over the whole interval. None
means "not known" and is never replaced by zero.
"""

from collections import defaultdict
from dataclasses import dataclass, field

from .owners import SAME_START

MINUTE = 60 * 10_000_000  # 100 ns units
MIN_GAP_LIMIT = 20 * MINUTE


@dataclass
class Previous:
    """What the last run stored, to measure change against."""
    run: int
    wall_ft: int
    awake: int
    boot: int
    idle: int
    total: int
    gpu_ok: bool
    cpu: dict = field(default_factory=dict)  # {pid: (start, cpu)}
    gpu: dict = field(default_factory=dict)  # {(pid, engine): (start, running)}


def elapsed(reading, prev, interval_min):
    """Awake time since the previous run in 100 ns units, or None when it is no baseline.

    A reboot, a wall clock that moved back or a long gap all make the change meaningless.
    """
    if prev is None or prev.boot != reading.boot or reading.wall_ft < prev.wall_ft:
        return None
    gap = reading.awake - prev.awake
    return gap if 0 < gap <= max(MIN_GAP_LIMIT, 3 * interval_min * MINUTE) else None


def _percent(part, whole):
    return min(100.0, max(0.0, 100.0 * part / whole))


def cpu_change(reading, prev):
    """{pid: CPU time used since the previous run}. Leaves out processes with no baseline."""
    out = {}
    for pid, row in reading.procs.items():
        if pid == 0:
            continue
        before = prev.cpu.get(pid)
        if before is not None and abs(before[0] - row["start"]) <= SAME_START:
            out[pid] = max(0, row["cpu"] - before[1])
        elif row["start"] >= prev.wall_ft:
            out[pid] = row["cpu"]  # it started since, so all of its time is new
    return out


def gpu_change(reading, prev):
    """{(pid, engine): GPU time used since the previous run}.

    An engine's total restarts when the process reopens the GPU, and first appears when the
    process first uses it, so a missing or higher stored value means counting from zero.
    """
    out = {}
    for (pid, engine), running in reading.gpu.engines.items():
        row = reading.procs.get(pid)
        if row is None:
            continue
        start, before = prev.gpu.get((pid, engine), (None, 0))
        same = start is not None and abs(start - row["start"]) <= SAME_START
        out[pid, engine] = running - before if same and running >= before else running
    return out


@dataclass
class Usage:
    machine_cpu: float | None = None
    unowned_cpu: float | None = None
    machine_gpu: float | None = None
    _cpu: dict | None = None
    _gpu: dict | None = None
    _cpu_whole: int = 1
    _gpu_whole: int = 1
    window_ms: int | None = None                 # the awake time that all of this covers
    _both: frozenset = frozenset()               # processes whose counter was read at both ends of it

    def cpu(self, pids):
        """Percent of the whole machine, 0 to 100."""
        if self._cpu is None:
            return None
        return _percent(sum(self._cpu.get(p, 0) for p in pids), self._cpu_whole)

    def cpu_of(self, pid):
        """The same for one process, and None when only this process has no baseline."""
        return self.cpu([pid]) if self._cpu and pid in self._cpu else None

    def known(self, pids):
        """For how many of these processes the processor time is known."""
        return sum(p in self._cpu for p in pids) if self._cpu is not None else 0

    def activity(self, pids):
        """Whether some processes used the processor in this time: active, quiet or unknown.

        Quiet needs a counter from both ends for every one of them. It says nothing about what they read
        or wrote, and a program that waits for its next task is just as quiet as one that nobody needs.
        """
        if any((self._cpu or {}).get(p) for p in pids):
            return "active"
        return "quiet" if pids and all(p in self._both for p in pids) else "unknown"

    def gpu(self, pids):
        """Percent of the busiest engine, as Task Manager shows it. Owners do not add up."""
        if self._gpu is None:
            return None
        engines = defaultdict(int)
        for pid in pids:
            for engine, used in self._gpu.get(pid, ()):
                engines[engine] += used
        return _percent(max(engines.values(), default=0), self._gpu_whole)


def measure(reading, prev, interval_min):
    """Usage since the previous run. Every figure is None without a usable baseline."""
    gap = elapsed(reading, prev, interval_min)
    if gap is None:
        return Usage()
    u = Usage(_cpu=cpu_change(reading, prev), _cpu_whole=gap * reading.cpus, _gpu_whole=gap, window_ms=gap // 10_000,
              _both=frozenset(p for p, r in reading.procs.items() if p in prev.cpu and abs(prev.cpu[p][0] - r["start"]) <= SAME_START
                              and r["cpu"] >= prev.cpu[p][1]))  # a counter that fell says nothing
    total = reading.total - prev.total
    if total > 0:
        u.machine_cpu = _percent(total - (reading.idle - prev.idle), total)
        # What is left belongs to no owner: programs that ended in between, those without a baseline, and the moments between two readings.
        u.unowned_cpu = max(0.0, u.machine_cpu - _percent(sum(u._cpu.values()), u._cpu_whole))
    if reading.gpu.ok and prev.gpu_ok:
        u._gpu = defaultdict(list)
        engines = defaultdict(int)
        for (pid, engine), used in gpu_change(reading, prev).items():
            u._gpu[pid].append((engine, used))
            engines[engine] += used
        u.machine_gpu = _percent(max(engines.values(), default=0), gap)
    return u
