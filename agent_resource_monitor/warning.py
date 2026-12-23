"""When to warn that memory is filling up, and what the warning says. Pure functions.

The text goes into a Windows notification, which Windows keeps in its own store. So it never
holds a session title: sessions are counted together, which also shows what they add up to.
"""

STEP = 5     # warn again after this many more points, and rearm after dropping this far below
NEVER = 100  # the limit that turns warnings off
TRIES = 3    # how many runs try to show one warning
LARGEST = 3
# Owners that only mean something together: kind -> (one, many).
TOGETHER = {
    "session": ("1 Claude session", "%d Claude sessions"),
    "leftover": ("1 leftover", "%d leftovers"),
    "codex": ("Codex", "Codex"),
}
LEFT_OUT = {"small", "monitor"}  # nothing to act on


def share(memory):
    """Committed memory as a percentage of the limit."""
    return 100 * memory["commit_used"] / memory["commit_limit"] if memory["commit_limit"] else 0.0


def is_due(now, limit, warned):
    """Whether to warn. `warned` is the share at the last warning, or None when rearmed."""
    return limit < NEVER and now >= limit and (warned is None or now >= warned + STEP)


def rearmed(now, limit, warned):
    """`warned`, or None once memory has dropped well below the limit."""
    return None if now < limit - STEP else warned


def largest(owners):
    """The biggest holders as (name, MB), from (kind, label, MB) rows."""
    names, held, count = {}, {}, {}
    for kind, label, mb in owners:
        if kind in LEFT_OUT:
            continue
        key = kind if kind in TOGETHER else (kind, label)
        names[key] = label
        held[key] = held.get(key, 0.0) + mb
        count[key] = count.get(key, 0) + 1
    out = []
    for key in sorted(held, key=held.get, reverse=True)[:LARGEST]:
        name = names[key]
        if key in TOGETHER:
            one, many = TOGETHER[key]
            name = one if count[key] == 1 else many % count[key] if "%" in many else many
        out.append((name, held[key]))
    return out


def message(memory, owners, minutes_old=0):
    """(title, text). `minutes_old` says how old the owners' figures are, when not current."""
    title = "Memory is %.0f%% committed" % share(memory)
    text = "%.0f of %.0f GB in use." % (memory["commit_used"] / 1024, memory["commit_limit"] / 1024)
    top = ", ".join("%s %.1f GB" % (name, mb / 1024) for name, mb in largest(owners))
    if top:
        when = " %d min ago" % minutes_old if minutes_old else ""
        text += " Largest%s: %s." % (when, top)
    return title, text
