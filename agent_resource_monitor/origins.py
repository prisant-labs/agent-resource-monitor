"""What ChatGPT and Codex use together, in whichever rows their processes are. Pure functions.

owners.py gives each process one owner, and everything that can be stopped, stored or protected hangs
on that. This is a second look at the same processes, for reading only: it says which of them belong
to ChatGPT or Codex, and what started them. One owner can hold several Codex trees, or a tree and
programs that have nothing to do with it. Nothing here changes an owner, and stop.py never sees it.

What started a process is not the same as who uses it now. This says only the first.
"""

import re
from collections import defaultdict
from dataclasses import dataclass, field

from . import owners

# What started a part of ChatGPT and Codex. tests/test_words.py fails when the code uses one that is not here.
ORIGINS = ("desktop", "claude", "standalone", "unknown")
# What a process is in it, and what it does in the copy of a helper.
ROLES = ("app", "bridge", "codex", "wrapper", "helper")
PARTS = ("server", "launcher", "browser")
ACTIVITY = ("active", "quiet", "unknown")

HOSTS = {"chatgpt.exe", "codex-app.exe"}  # desktop apps, by their exact names. The sample PC has the second one
_TERMINALS = {"windowsterminal.exe", "openconsole.exe", "explorer.exe"}
_BROKER = "app-server-broker.mjs"
_CLI = "@openai/codex"
_BRIDGE = re.compile(r"node\.exe|conhost\.exe|codex-[\w-]+\.exe")
_FETCHES = {"npx-cli.js", "npm-cli.js"}
_FETCHERS = {"npx.exe", "npm.exe", "pnpm.exe", "uvx.exe", "bunx.exe"}


@dataclass(frozen=True)
class Member:
    """One process that belongs to ChatGPT or Codex."""
    origin: str
    role: str
    runtime: int            # the topmost codex.exe it belongs to, or itself for the desktop app
    copy: int | None = None  # the first process of the helper it is part of
    name: str = ""          # what that helper is called


@dataclass
class Runtime:
    """One Codex that no other Codex started."""
    pid: int
    origin: str
    launcher: int | None     # the process that started it, past its own wrappers. None when that is not known
    broker: int | None = None  # the plugin's broker in front of it
    pids: list = field(default_factory=list)


@dataclass
class Found:
    members: dict = field(default_factory=dict)   # {pid: Member}
    runtimes: list = field(default_factory=list)
    opened: dict = field(default_factory=dict)    # {pid: origin} of what was started from here and is not counted
    of: dict = field(default_factory=dict)        # {pid: owner}
    # What was worked out from a command line. Copies of a tool share one, and it takes a while. For this reading only.
    _packages: dict = field(default_factory=dict, repr=False)
    _starters: dict = field(default_factory=dict, repr=False)
    failed: str | None = None                     # the kind of an error, and then the rest is empty

    def package(self, cmd):
        if cmd not in self._packages:
            self._packages[cmd] = owners.package_from_cmdline(cmd)
        return self._packages[cmd]

    def helpers(self, procs, owner):
        """What Codex started inside one owner, as owners.helpers gives it. Empty when no Codex is in it."""
        if owner["kind"] == "codex" and any(pid not in self.members for pid in owner["pids"]):
            return owners.helpers(procs, owner["pids"])
        out = defaultdict(lambda: defaultdict(list))
        for pid in owner["pids"]:
            m = self.members.get(pid)
            if m and m.role in ("codex", "helper"):
                out[m.name][m.copy].append(pid)
        return out


def _is_broker(row):
    """Whether this is the server that the Codex plugin of Claude Code keeps between its jobs."""
    words = [w.strip("\"'") for w in owners._ARGUMENT.findall(row["cmd"])]
    return row["name"] == "node.exe" and owners.script_from_cmdline(row["cmd"]) == _BROKER and any(
        re.split(r"[/\\]", a)[-1] == _BROKER and b == "serve" for a, b in zip(words[1:], words[2:]))


def _is_cli(row):
    """Whether this is the small program with which npm starts Codex."""
    return row["name"] == "node.exe" and owners.package_from_cmdline(row["cmd"]) == _CLI


def _apart(row):
    """A program that goes its own way, whatever started it."""
    return row["name"] == "claude.exe" or owners.is_own_app(row)


def _nested(procs, of, pid):
    """Whether another Codex in the same row started this one."""
    seen, mine = {pid}, of[pid]
    while True:
        parent = owners.linked(procs, pid)
        if parent is None or parent["pid"] in seen or of.get(parent["pid"]) is not mine or _apart(parent):
            return False
        if parent["name"] == "codex.exe":
            return True
        pid = parent["pid"]
        seen.add(pid)


def _wrappers(procs, kids, pid):
    """([pid], broker): what stands between a Codex and whatever started it, and is there only for it.

    A shell counts only below a wrapper that is known, because a shell further up can be anybody's.
    """
    sure, maybe, broker, below = [], [], None, pid
    while True:
        row = owners.linked(procs, below)
        if row is None or row["pid"] in {pid, *sure, *maybe}:
            break
        others = [k for k in kids.get(row["pid"], ()) if k != below]
        if any(procs[k]["name"] != "conhost.exe" for k in others):
            break  # it serves something else too
        maybe += [row["pid"], *others]
        if _is_broker(row) or _is_cli(row):
            sure += maybe
            maybe = []
            broker = row["pid"] if _is_broker(row) else broker
        elif row["name"] not in owners.SHELLS:
            break
        below = row["pid"]
        if broker:
            break
    return sure, broker


def _launch(procs, of, below):
    """(origin, pid of what started it) for what comes above a Codex and its wrappers."""
    seen, by_hand = {below}, _is_cli(procs[below])
    if of[below]["kind"] == "session":
        return "claude", of[below]["pids"][0]
    while True:
        row = owners.linked(procs, below)
        if row is None or row["pid"] in seen:
            return "unknown", None
        below = row["pid"]
        seen.add(below)
        if row["name"] in HOSTS:
            return "desktop", below
        if row["name"] == "claude.exe" or of.get(below, {}).get("kind") == "session":
            return "claude", below
        if row["name"] in owners.SHELLS or _is_cli(row):
            by_hand = True
        elif row["name"] in _TERMINALS:
            return ("standalone" if by_hand else "unknown"), below
        else:
            return "unknown", below


def find_safely(procs, owned, kids=None):
    """The same as `find`, but an error leaves it empty and named. A summary must not cost the list or a sample."""
    try:
        return find(procs, owned, kids)
    except Exception as e:
        return Found(failed=type(e).__name__)


def find(procs, owned, kids=None):
    """Which processes belong to ChatGPT and Codex, and what started them.

    owned: what owners.assign gave for the same processes. Every process is counted at most once.
    """
    kids = owners.children_map(procs) if kids is None else kids
    out = Found(of={p: o for o in owned for p in o["pids"]})
    of, members = out.of, out.members

    def free(pid):
        return pid in of and of[pid]["kind"] != "monitor" and pid not in members

    for pid in sorted(p for p, r in procs.items() if r["name"] == "codex.exe"):
        if not free(pid) or _nested(procs, of, pid):
            continue
        wrappers, broker = _wrappers(procs, kids, pid)
        wrappers = [p for p in wrappers if free(p)]
        origin, launcher = _launch(procs, of, broker or pid)
        run = Runtime(pid, origin, launcher, broker, [*wrappers])
        out.runtimes.append(run)
        for p in wrappers:
            members[p] = Member(origin, "wrapper", pid)
        stack, seen = [(pid, None)], {pid, *wrappers}
        while stack:  # with the copy that each process belongs to, by the rules of owners.helpers
            p, top = stack.pop()
            run.pids.append(p)
            if top is None:
                members[p] = Member(origin, "codex", pid, None, owners.CODEX_ITSELF)
            else:
                members[p] = Member(origin, "helper", pid, top, out.package(procs[top]["cmd"]) or procs[top]["name"] or "unknown")
            for kid in kids.get(p, ()):
                if kid in seen:
                    continue
                if of.get(kid) is of[pid] and not _apart(procs[kid]):
                    seen.add(kid)
                    name = procs[kid]["name"]
                    stack.append((kid, None if name == "codex.exe" or top is None and name == "conhost.exe" else top or kid))
                elif kid in of and procs[kid]["name"] not in ("codex.exe", "conhost.exe"):
                    out.opened[kid] = origin

    # The windows of the desktop app, and the few programs that are known to belong to it.
    for pid, row in procs.items():
        if row["name"] not in HOSTS or not free(pid):
            continue
        members[pid] = Member("desktop", "app", pid)
        stack = [pid]
        while stack:
            for kid in kids.get(stack.pop(), ()):
                if not free(kid) or procs[kid]["name"] in HOSTS:
                    continue
                if of[kid]["kind"] == "program" and _BRIDGE.fullmatch(procs[kid]["name"]):
                    members[kid] = Member("desktop", "bridge", pid)
                    stack.append(kid)
                else:
                    out.opened[kid] = "desktop"
    out.opened = {p: origin for p, origin in out.opened.items() if p not in members}
    return out


# ---------- figures ----------

def part_of(procs, pids, seen=None):
    """{pid: server, launcher or browser} for the processes of one copy of a helper.

    A shell or a downloader only launches when there is something in the copy that it can have launched.
    seen: remembers what a command line says, from one call to the next.
    """
    seen = {} if seen is None else seen

    def launches(row):
        if row["name"] != "node.exe":
            return row["name"] in owners.SHELLS or row["name"] in _FETCHERS
        if row["cmd"] not in seen:
            seen[row["cmd"]] = not _FETCHES.isdisjoint(re.split(r"[/\\]", w)[-1].lower() for w in owners._program_words(row["cmd"])[:2])
        return seen[row["cmd"]]
    out = {p: "browser" if procs[p]["name"] in owners.CHROMIUM or procs[p]["name"] in owners.BROWSERS
           else "launcher" if launches(procs[p]) else "server" for p in pids}
    if "server" not in out.values():
        out = {p: "server" if part == "launcher" else part for p, part in out.items()}
    return out


def figures(pids, procs, use, uss):
    """The sums over some processes. Each figure that was not measured for all of them says for how many it was.

    uss: {pid: (MB, estimated)}, for the processes that were asked. The others are missing, not zero.
    """
    asked = [uss[p] for p in pids if p in uss]
    return {
        "procs": len(pids), "commit": sum(procs[p]["priv"] for p in pids), "ws": sum(procs[p]["ws"] for p in pids),
        "private": sum(mb for mb, estimated in asked if not estimated), "private_estimated": sum(mb for mb, estimated in asked if estimated),
        "measured": sum(not estimated for _, estimated in asked), "estimated": sum(bool(estimated) for _, estimated in asked),
        "cpu": use.cpu(pids), "cpu_known": use.known(pids),
    }


def helper_figures(name, copies, procs, use, uss, ms, found):
    """One row for a kind of helper. copies: {first process: [pid]}. ms: turns a start time into milliseconds."""
    pids = [p for tree in copies.values() for p in tree]
    # Codex itself has no copies to date, so its age is that of its first process.
    starts = [ms(s) for s in (procs[top or tree[0]]["start"] for top, tree in copies.items()) if s]
    f = figures(pids, procs, use, uss)
    parts = {}
    for top, tree in copies.items():
        parts |= part_of(procs, tree, found._starters) if top is not None else {}
    states = [use.activity(tree) for tree in copies.values()]
    return {
        "name": name, "copies": len(copies), "procs": f["procs"], "ram": f["ws"], "commit": f["commit"],
        "uss": f["private"] + f["private_estimated"], "uss_estimated": f["estimated"],
        "cpu": f["cpu"], "oldest": min(starts, default=None), "newest": max(starts, default=None),
        "package": bool(name != owners.CODEX_ITSELF and found.package(procs[next(iter(copies))]["cmd"])),
        **{"%ss" % part: sum(x == part for x in parts.values()) for part in ("launcher", "browser")},
        **{"%s_commit" % part: sum(procs[p]["priv"] for p, x in parts.items() if x == part) for part in ("launcher", "browser")},
        **{state: states.count(state) for state in ACTIVITY},
    }


def stored(found, procs, use):
    """(origin, processes, copies of tools, committed memory, processor use) for every origin, also for those without a process."""
    out = []
    for origin in ORIGINS:
        pids = [p for p, m in found.members.items() if m.origin == origin]
        tops = {found.members[p].copy for p in pids if found.members[p].role == "helper"}
        out.append((origin, len(pids), sum(bool(found.package(procs[top]["cmd"])) for top in tops),
                    sum(procs[p]["priv"] for p in pids), use.cpu(pids)))
    return out


def view(found, procs, use, uss, ms, jobs=None):
    """What the page shows: one total, and what it consists of. For reading only.

    It names a row of the list by its kind and key, so that the page can lead there, and holds nothing
    that a stop would accept. `of` is how many processes that row has in all.
    jobs: {process of a server: what is known about its jobs}, or None when that was not read.
    """
    members = found.members
    by_origin, helpers = defaultdict(list), defaultdict(dict)
    for p, m in sorted(members.items()):
        by_origin[m.origin].append(p)
        if m.role == "helper":
            helpers[m.name].setdefault(m.copy, []).append(p)

    def copies(pids):
        return {members[p].copy for p in pids if members[p].role == "helper"}

    def named(pids):
        return sum(bool(found.package(procs[top]["cmd"])) for top in copies(pids))

    def rows_of(pids):
        rows = defaultdict(list)
        for p in pids:
            rows[found.of[p]["kind"], found.of[p]["key"]].append(p)
        out = [{"kind": kind, "key": key, "of": len(found.of[some[0]]["pids"]), "copies": named(some), **figures(some, procs, use, uss)}
               for (kind, key), some in rows.items()]
        return sorted(out, key=lambda r: (-r["commit"], r["kind"], r["key"]))

    def origin(name):
        pids = by_origin[name]
        parts = [(role, [p for p in pids if members[p].role == role]) for role in ROLES]
        opened = sorted({procs[p]["name"] for p, of in found.opened.items() if of == name})
        return {
            "origin": name, **figures(pids, procs, use, uss), "copies": named(pids), "runtimes": sum(r.origin == name for r in found.runtimes),
            "servers": sum(r.origin == name and r.broker is not None for r in found.runtimes),
            "parts": [{"role": role, "procs": len(some), "commit": sum(procs[p]["priv"] for p in some)} for role, some in parts if some],
            "rows": rows_of(pids), "opened": opened,
            "jobs": None if jobs is None else [
                {"kind": found.of[r.broker]["kind"], "key": found.of[r.broker]["key"], **jobs[r.broker]}
                for r in found.runtimes if r.origin == name and r.broker in jobs],
        }
    repeated = []
    for name, of in helpers.items():
        row = helper_figures(name, of, procs, use, uss, ms, found)
        row["origins"] = {o: n for o in ORIGINS if (n := sum(members[top].origin == o for top in of))}
        repeated.append(row)
    return {
        **figures(sorted(members), procs, use, uss), "copies": named(members), "roots": len(copies(members)), "runtimes": len(found.runtimes),
        "window_ms": use.window_ms, "origins": [origin(o) for o in ORIGINS if by_origin[o]],
        "helpers": sorted(repeated, key=lambda h: (-h["commit"], h["name"])),
    }
