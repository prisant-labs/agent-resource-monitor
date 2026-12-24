"""When the PC counts as slow, and since when. Pure functions.

Each run compares the PC's totals with those of the run before it, which costs next to nothing.
A slowdown opens after about two minutes at or above a limit, and closes after about two minutes
below both. Runs start a few seconds early or late, hence "about".
"""

from dataclasses import dataclass

NEVER = 100              # the limit that turns a check off
TWO_MINUTES_MS = 105_000
SHORT_MS = 30_000        # a span below this says too little, and becomes part of the next one
REBOOT_MS = 60_000       # two boot times further apart are two boots, or a clock that was changed
SLEEP_MS = 5 * 60_000    # a longer sleep ends a slowdown


@dataclass
class Span:
    """The time between two runs."""
    at_ms: int           # when it ended
    ms: int              # how long the PC was awake in it, 0 when that is not known
    cpu: float | None    # average processor use, or None when it is not known
    ram: float           # RAM in use at its end, in percent
    broken: bool         # whether the PC was off or asleep, so that what came before is over


def between(before, now):
    """The Span between two totals, or None when `now` is not later. Both are dicts from `totals`."""
    ram = 100 * now["ram_used"] / now["ram_total"] if now["ram_total"] else 0.0
    if before is None or abs(now["boot_ms"] - before["boot_ms"]) > REBOOT_MS:
        return Span(now["at_ms"], 0, None, ram, True)
    awake = (now["awake"] - before["awake"]) // 10_000
    if awake <= 0:
        return None
    total, idle = now["total"] - before["total"], now["idle"] - before["idle"]
    cpu = min(100.0, max(0.0, 100.0 * (total - idle) / total)) if total > 0 else None
    return Span(now["at_ms"], awake, cpu, ram, now["at_ms"] - before["at_ms"] - awake > SLEEP_MS)


def totals(t):
    """What has to be remembered of a machine.Totals until the next run."""
    return {"at_ms": t.at_ms, "awake": t.awake, "boot_ms": t.boot_ms, "idle": t.idle, "total": t.total,
            "ram_used": t.memory["ram_used"], "ram_total": t.memory["ram_total"]}


def reached(span, cpu_limit, ram_limit):
    """Which limits were reached: any of "cpu" and "ram"."""
    out = []
    if cpu_limit < NEVER and span.cpu is not None and span.cpu >= cpu_limit:
        out.append("cpu")
    if ram_limit < NEVER and span.ram >= ram_limit:
        out.append("ram")
    return out


def step(was, span, cpu_limit, ram_limit):
    """(state, ended) after one more span.

    A state is None while all is well. It is a dict from the first span at a limit, but only
    `open` makes it a slowdown. `ended` is the state of a slowdown that is over, or None.
    """
    ended = None
    if was and span.broken:
        ended, was = was if was["open"] else None, None
    why = reached(span, cpu_limit, ram_limit)
    if not why:
        if was is None or (span.cpu is None and cpu_limit < NEVER):
            return was and {**was, "ram_high": False}, ended  # not known to be calm
        calm = was["calm_ms"] + span.ms
        if was["open"] and calm < TWO_MINUTES_MS:
            return {**was, "calm_ms": calm, "ram_high": False}, ended
        return None, was if was["open"] else ended

    # Processor use is an average over the whole span. RAM is read at its end, and says nothing
    # about the time before unless it was at the limit then too.
    covered = span.ms if "cpu" in why or (was and was["ram_high"]) else 0
    if was and not covered and not (was["open"] and was["calm_ms"] + span.ms < TWO_MINUTES_MS):
        ended, was = was if was["open"] else None, None
    now = dict(was or {"start_ms": span.at_ms - covered, "over_ms": 0, "why": [], "cpu": None, "ram": 0.0,
                       "open": False})
    now.update(end_ms=span.at_ms, over_ms=now["over_ms"] + covered, calm_ms=0, ram_high="ram" in why,
               why=sorted({*now["why"], *why}), ram=max(now["ram"], span.ram))
    if span.cpu is not None:
        now["cpu"] = max(now["cpu"] or 0.0, span.cpu)
    now["open"] = now["open"] or now["over_ms"] >= TWO_MINUTES_MS
    return now, ended
