"""Decides what may be stopped and at what risk, and stops it.

docs/safety-model.md holds the rules. The order matters: read the PC again, check everything,
open every process, check the session once more, write down what is about to happen, and only
then end anything. Whatever the page sent is compared with what is true now, never acted on.

There are limits that nobody can lift (`problems`) and risks that a person can accept (`risks`).
A stop ends processes of one row only. What was started from them but belongs to another row is
named, and goes on.
"""

import collections
import functools
import json
import re
import sqlite3
import time

from . import machine, owners, store

BY_NAME = ("program", "browser", "scripted-browser")  # rows that gather processes of one name, which are no tree
APPS = ("session", "codex", "browser", "claude-desktop")  # rows that hold a person's work
CONSOLES = {"conhost.exe", "openconsole.exe"}
# Every risk that a person can accept, and every way a stop can end. tests/test_words.py fails when
# the code uses one that is not here.
RISKS = ("working", "unknown", "codex", "unsaved", "commands", "below")
OUTCOMES = ("started", "stopped", "partly stopped", "refused", "cancelled")
# Every reason why something can never be stopped. They are logged, so none quotes a title or a folder.
LIMITS = {
    "monitor": "This is the monitor itself.",
    "session-itself": "This is the session itself. Use the button of its row.",
    "monitor-inside": "This monitor runs inside it.",
    "no-clear-tree": "Its processes do not form one clear tree.",
    "console": "Every program in its window could end too.",
    "protected": "Windows protects it, or it is not yours.",
    "windows": "It is part of Windows.",
    "never-stop": "It is on your never-stop list.",
    "never-stop-below": "Something that was started from it is on your never-stop list.",
}
# Texts of the question that hang on single processes of a target. The demo takes them apart again.
CLAUDE_INSIDE = "A Claude session without a readable session file may be running here. It would end too."
WINDOW_OF_APP = "A browser window was opened from it, and would close too."
WINDOW_INSIDE = "A browser window or the Claude app was opened from it, and would close too."
TAB_INSIDE = "It is part of a browser window or of the Claude app. Unsaved work in it is lost, and this tool cannot see whether there is any."
PART_OF_CODEX = "It is part of Codex. A task may be using it, and this tool cannot see that."
CODEX_INSIDE = "Codex is running here. A task may be using it, and this tool cannot see that."
BASH_STARTED = "Git Bash started programs for it. They would end too, and what they are doing is lost."
ALSO_RUNNING = "It is also running %s. That can be background work, and it would end too."
ALSO_HOLDS = "It also contains %s, which would close."
SCRIPT_USES_IT = "A running script or session may still be using it."
USED = "It used %.0f%% of this PC's processor since the last sample."
GROWS = {"working", "unknown", "codex", "unsaved"}  # with one of these, new processes are to be expected
UNFINISHED = "The activity log could not be completed."  # a stop that ended, whose row still says "started"
WAIT_S = 5  # how long to wait for ended processes to disappear
# What helper servers are made of. Build tools are left out, because below a helper they are work.
_PLUMBING = owners.SHELLS | owners.CHROMIUM | {
    "node.exe", "python.exe", "pythonw.exe", "uv.exe", "uvx.exe", "npm.exe", "npx.exe", "pnpm.exe", "bun.exe", "deno.exe",
    "claude.exe"}


# ---------- what may be stopped ----------

def roots(procs, pids):
    """The processes in a tree whose parent is not in it. A sound tree has one."""
    inside = set(pids)
    return [p for p in pids if (owners.linked(procs, p) or {"pid": None})["pid"] not in inside]


def ident(owner):
    return owner["kind"], owner["key"]


class Now:
    """One reading of the PC: every process, its row, and what was started from what."""

    def __init__(self, procs, owned):
        self.procs, self.owned = procs, owned
        self.of = {p: o for o in owned for p in o["pids"]}

    @functools.cached_property
    def kids(self):
        return owners.children_map(self.procs)

    @functools.cached_property
    def newest(self):
        """When the youngest process of this reading started. Whatever is older was running by then."""
        return max((r["start"] for r in self.procs.values()), default=0)

    @functools.cached_property
    def _elsewhere(self):
        """For each row, the processes that were started from it and belong to other rows."""
        out = collections.defaultdict(set)
        for pid, mine in self.of.items():
            for above in owners.ancestry(self.procs, pid):
                row = self.of.get(above, mine)
                if row is not mine:
                    out[ident(row)].add(pid)
        return out

    def others(self, target):
        """The processes that were started from a target and do not end with it."""
        row = self.of[target["pids"][0]]
        if ident(row) == ident(target) and len(row["pids"]) == len(target["pids"]):
            return self._elsewhere[ident(target)]  # a whole row, which has been worked out already
        inside = set(target["pids"])
        return {p for p in self.of if p not in inside and not inside.isdisjoint(owners.ancestry(self.procs, p))}

    def apps_below(self, target):
        """The other rows with a person's work that were started from a target."""
        return {ident(self.of[p]) for p in self.others(target) if self.of[p]["kind"] in APPS} - {ident(row_of(target))}

    def guests(self, target):
        """The apps of a person, Codex, and the possible Claude sessions, that would end with a target of another kind."""
        row, found = row_of(target), set()
        for p in target["pids"]:
            r = self.procs[p]
            session = _other_claude(r) and not (row["kind"] == "session" and p == row["pids"][0])  # not the session itself
            app = owners.may_hold_work(r) and not (r["name"] == "claude.exe" and re.search(r"\s--type=", r["cmd"]))  # a part of it
            # Codex starts itself again, so only the topmost one counts.
            codex = r["name"] == "codex.exe" and row["kind"] != "codex" and not any(
                a != p and self.of.get(a) is row and self.procs[a]["name"] == "codex.exe" for a in owners.ancestry(self.procs, p))
            if row["kind"] in BY_NAME:  # its own processes are of that kind themselves
                session, app = session and r["name"] != "claude.exe", False
            elif row["kind"] == "claude-desktop":
                app = app and r["name"] != "claude.exe"
            if session or app or codex:
                found.add((p, r["start"]))
        return found

    def part(self, pid):
        """A target for one process, with everything below it in the same row."""
        row = self.of.get(pid)
        if row is None:
            return None
        pids = owners.subtree(self.kids, pid, stop=set(self.procs) - set(row["pids"]))
        what = owners.package_from_cmdline(self.procs[pid]["cmd"])
        return {"kind": "process", "key": "%d-%d" % (pid, self.procs[pid]["start"]), "detail": None, "session": None,
                "label": self.procs[pid]["name"] + ("  " + what if what else ""), "pids": pids, "row": row}


def row_of(target):
    """The row of the list that a target is, or is a part of."""
    return target.get("row") or target


def texts(target, now, alone=False):
    """What the never-stop list is compared with: titles, folders and programs of a target and of
    anything started from it. alone: of the target only."""
    texts = set()
    for p in {*target["pids"], *(() if alone else now.others(target))}:
        row, name = now.of[p], now.procs[p]["name"]
        s = row["session"]
        texts |= {s["title"], s["cwd"]} if s else {row["label"]}
        # Every session holds its own claude.exe and its helpers, so that name says nothing about this one.
        if not (s and name == "claude.exe" and (p == now.of[p]["pids"][0] or _claude_helper(now.procs[p]))):
            texts.add(name)
    return {t for t in texts if t}


def on_never_stop_list(target, now, words, alone=False):
    """Whether one of the words stands in the `texts` of a target."""
    return bool(words) and any(w.lower() in t.lower() for t in texts(target, now, alone) for w in words)


def _claude_helper(row):
    """Whether this is one of the servers that a Claude session starts from its own program.

    Only the first argument counts. The same words can stand in a prompt.
    """
    return row["name"] == "claude.exe" and re.match(r'\s*(?:"[^"]*"|\S+)\s+--[\w-]+-server(?=\s|$)', row["cmd"]) is not None


def _other_claude(row):
    """Whether this may be a whole Claude session, as its own program or run by node."""
    if row["name"] == "claude.exe":
        return not _claude_helper(row) and not owners.is_own_app(row)
    return owners.package_from_cmdline(row["cmd"]).lower() == "@anthropic-ai/claude-code"


def problems(target, now, never_stop, me):
    """Every reason why this can never be stopped, as sentences from LIMITS. An empty list means that it may be."""
    procs, pids, row = now.procs, target["pids"], row_of(target)
    if row["kind"] == "monitor":
        return [LIMITS["monitor"]]
    if target is not row and row["kind"] == "session" and [pids[0]] == roots(procs, row["pids"]):
        return [LIMITS["session-itself"]]
    out = []
    if not owners.ancestry(procs, me).isdisjoint(pids):
        out.append(LIMITS["monitor-inside"])
    if row["kind"] in ("session", "leftover", "codex") and len(roots(procs, row["pids"])) != 1 \
            or any(not procs[p]["start"] for p in pids):
        out.append(LIMITS["no-clear-tree"])
    chosen = pids if row is target and row["kind"] in BY_NAME else pids[:1]  # in a tree, the one at its top
    if any(procs[p]["name"] in CONSOLES for p in chosen):
        out.append(LIMITS["console"])
    elif row["kind"] in BY_NAME:
        if any(not procs[p]["exe"] for p in chosen):
            out.append(LIMITS["protected"])
        elif any(re.match(r"[a-z]:\\windows\\", procs[p]["exe"].lower()) and procs[p]["name"] not in owners.SHELLS for p in chosen):
            out.append(LIMITS["windows"])
    if on_never_stop_list(target, now, never_stop):
        out.append(LIMITS["never-stop" if on_never_stop_list(target, now, never_stop, alone=True) else "never-stop-below"])
    return out


def risks(target, now):
    """What a person has to accept before this is stopped: [{"code", "why", "text"}].

    `why` is what a refusal says, and it is logged. `text` is what the question says.
    """
    procs, pids, row = now.procs, target["pids"], row_of(target)
    part, kind, out = row is not target, row["kind"], []
    above = [procs[a] for a in owners.ancestry(procs, pids[0]) if a != pids[0] and now.of.get(a) is row] if part else []

    def add(code, why, text):
        out.append({"code": code, "why": why, "text": text})

    if kind == "session":
        s = row["session"]
        status = s["status"] if s else None
        if status in ("busy", "waiting"):
            add("working", "It is working." if status == "busy" else "It is waiting for an answer.",
                "The session it belongs to is at work. That work may fail, or start it again." if part
                else "It is working. What it is doing right now is lost." if status == "busy"
                else "It is waiting for your answer. What it was about to do is lost.")
        elif status != "idle":
            add("unknown", "It has no session file, so nothing confirms what it is." if s is None
                else "Its status is not known, because its session file could not be read." if status is None
                else "Its status is not one this tool knows.",
                "Nothing says whether this session is working. If it is, that work is lost.")
    if any(_other_claude(procs[p]) for p in (pids[1:] if kind == "session" and not part else pids)):
        add("unknown", "Another Claude session may be running inside it.", CLAUDE_INSIDE)
    if kind == "codex":
        add("codex", "Codex may be working.",
            PART_OF_CODEX if part
            else "This tool cannot see whether Codex is working. Any task that is running ends.")
    if kind == "session" and part and any(procs[p]["name"] == "codex.exe" for p in pids):
        add("codex", "Codex may be working.", CODEX_INSIDE)  # for a whole session, a caution names it
    elif kind == "session" and any(r["name"] == "codex.exe" for r in above):
        add("codex", "Codex may be working.", PART_OF_CODEX)
    itself = kind == "leftover" and owners.may_hold_work(procs[pids[0]])  # a browser that a script left behind
    if kind in (*BY_NAME, "claude-desktop") or itself:
        add("unsaved", "It may hold unsaved work.",
            "It ends at once, without being asked to close. Unsaved work is lost, and this tool cannot see whether there is any.")
    if kind == "claude-desktop" and any(owners.may_hold_work(procs[p]) and procs[p]["name"] != "claude.exe" for p in pids):
        add("unsaved", WINDOW_OF_APP, WINDOW_OF_APP)
    elif kind not in (*BY_NAME, "claude-desktop"):
        tab = not itself and any(r["name"] == procs[pids[0]]["name"] and owners.may_hold_work(r) for r in above)
        if tab:
            add("unsaved", "It may hold unsaved work.", TAB_INSIDE)
        # What was chosen is named by now if it is a browser or a tab. Another browser below it is not.
        if any(owners.may_hold_work(procs[p]) for p in (pids[1:] if itself or tab else pids)):
            add("unsaved", WINDOW_INSIDE, WINDOW_INSIDE)
    # Windows does not know that these belong to it, so a person may not expect them here either. A session
    # at work starts commands all the time, and its own risk speaks of that already.
    quiet = kind == "leftover" or bool(row["session"]) and row["session"]["status"] == "idle"
    if quiet and owners.through_bash(procs, pids):
        add("commands", "Git Bash started programs for it that are still running.", BASH_STARTED)
    below = collections.Counter(k for k, _ in now.apps_below(target))
    if below:
        names = [("%d Claude session" + ("s" if below["session"] > 1 else "")) % below["session"]] if below["session"] else []
        names += [name for k, name in (("codex", "Codex"), ("browser", "a browser"), ("claude-desktop", "the Claude app")) if below[k]]
        add("below", "Another session or app was started from it.",
            "%s was started from it, and may end too or be left running." % " and ".join(names) if len(names) == 1 and below["session"] < 2
            else "%s were started from it, and may end too or be left running." % " and ".join(names))
    return out


def left_out(target, now):
    """Names of what was started from a target and does not end with it, for the question. They can be titles."""
    count = collections.Counter()
    for key, row in {ident(now.of[p]): now.of[p] for p in now.others(target)}.items():
        if key[1] not in CONSOLES:
            count[(row["kind"] not in APPS, row["label"])] += 1
    return [name + (" (%d)" % n if n > 1 else "") for (_, name), n in sorted(count.items())]


def _running(target, now):
    """What a session started that is not a known helper server, and any app below one that is: {name: [pid]}."""
    procs, out, of = now.procs, collections.defaultdict(list), {}
    for p in target["pids"][1:]:
        parent = owners.linked(procs, p)
        top = of.get(parent["pid"], p) if parent else p
        of[p] = top
        name, package = procs[p]["name"], owners.package_from_cmdline(procs[top]["cmd"]).lower()
        helper = _claude_helper(procs[top]) or "mcp" in package or "modelcontextprotocol" in package
        if package and not helper:
            out[package].append(p)
        if not (helper or package) or not (name in _PLUMBING or "mcp" in name or re.match(r"python[\d.]*\.exe", name)):
            out[name].append(p)
    out.pop("conhost.exe", None)
    return out


def _holds(target, now):
    """The programs in a leftover that a person may not expect there: {name: [pid]}."""
    out = collections.defaultdict(list)
    for p in target["pids"]:
        name = now.procs[p]["name"]
        if name not in owners.DEV_TOOLS and name not in owners.CHROMIUM and not (row_of(target)["detail"] == "codex-runtime" and name == "codex.exe"):
            out[name].append(p)  # for a runtime, its question speaks of Codex already
    return out


def named(target, now):
    """The caution that names single programs of a target, as (text, {name: [pid]}), or None."""
    row = row_of(target)
    if row["kind"] == "session" and row is target:
        text, names = ALSO_RUNNING, _running(target, now)
    elif row["kind"] == "leftover":
        text, names = ALSO_HOLDS, _holds(target, now)
    else:
        return None
    return (text, names) if names else None


def cautions(target, now, cpu):
    """What a person should know before confirming. None of these prevents a stop."""
    row, names, out = row_of(target), named(target, now), []
    if row is not target:
        if row["kind"] == "session" and row["session"] and row["session"]["status"] == "idle":
            out.append("An idle session started it. The session may miss it, or start it again.")
    if row["kind"] == "leftover":
        out.append({
            "shell": "A shell can look like a leftover while it is still in use. Check what it runs.",
            "codex-runtime": "Any Codex task still running in it would end.",
            "dev-tool": "Some tools run like this on purpose. Check what it is.",
            "mcp-server": "A running session may still be using it.",
            "headless-browser": SCRIPT_USES_IT,
        }.get(row["detail"], ""))
    if names:
        out.append(names[0] % _listed(names[1]))
    if row["kind"] == "browser":
        out.append("This page may be open in it.")
    if row["kind"] == "scripted-browser":
        out.append(SCRIPT_USES_IT)
    if (cpu or 0) >= 1:
        out.append(USED % cpu)
    return [c for c in out if c]


def _listed(names):
    return ", ".join(sorted(names))


def identity(target, now):
    """What must not change between drawing the page and stopping, and the risks that the question named."""
    procs, row = now.procs, row_of(target)
    s, start = row["session"], lambda p: (p, procs[p]["start"])
    return {"row": ident(row), "newest": now.newest, "name": procs[target["pids"][0]]["name"], "root": None if target["kind"] in BY_NAME else start(target["pids"][0]),
            "pids": {start(p) for p in target["pids"]},
            "commands": {start(p) for p in owners.through_bash(procs, target["pids"])},
            "session": start(row["pids"][0]) if s else None,
            "idle": bool(s) and s["status"] == "idle",
            "status_at": s["status_at_ms"] if s else None,
            "apps_below": now.apps_below(target), "guests": now.guests(target), "risks": {r["code"] for r in risks(target, now)}}


def find(now, key, then):
    """The target as it is now, or None when it is gone."""
    if key[0] == "process":
        pid, start = then["root"]
        return now.part(pid) if pid in now.procs and now.procs[pid]["start"] == start else None
    target = next((o for o in now.owned if ident(o) == key), None)
    if target and key[0] in BY_NAME:  # one of that name that somebody else started since is none of our business
        pids = [p for p in target["pids"]
                if any((a, now.procs[a]["start"]) in then["pids"] for a in owners.ancestry(now.procs, p))]
        target = {**target, "pids": pids} if pids else None
    return target


def changes(then, now, accepted):
    """Reasons that what the person confirmed is no longer what is there."""
    if then["root"] != now["root"]:
        return ["It was restarted after this page was drawn."]
    if then["row"] != now["row"]:  # the question gave the terms of another row
        return ["It belongs to something else than when this page was drawn."]
    out = []
    if then["idle"] and then["status_at"] != now["status_at"]:
        out.append("Its status changed after this page was drawn.")
    new = now["pids"] - then["pids"]
    if "commands" in accepted:  # a loop in Git Bash starts its next command at any moment, but nothing else is to be expected
        new -= now["commands"]
    if new and accepted.isdisjoint(GROWS):
        out.append("It started something after this page was drawn. If this keeps happening, it is still doing work.")
    # Whoever accepts new processes accepts what the target starts, and not what ran elsewhere before.
    if any(start <= then["newest"] for _, start in now["pids"] - then["pids"]):
        out.append("Something that was running already belongs to it only since this page was drawn.")
    if now["apps_below"] - then["apps_below"] or now["guests"] - then["guests"]:
        out.append("Another session or app was started from it after this page was drawn.")
    return out


# ---------- the stop ----------

def log(con, target, outcome, **more):
    """Add a row to the activity log and return its number. Titles never go in."""
    kind, key = target
    if kind == "process":  # its numbers say nothing to a person
        key = more["name"]
    return con.execute(
        "INSERT INTO activity (ts_ms, kind, target_kind, target_key, pids, would_free_mb, outcome, checks, detail) "
        "VALUES (?, 'stop', ?, ?, ?, ?, ?, ?, ?)",
        (store.now_ms(), kind, key, json.dumps(more.get("pids", [])), more.get("would_free"), outcome,
         json.dumps(more.get("problems", [])), more.get("detail"))).lastrowid


def in_order(procs, pids, parents_first):
    """The processes in the order in which they end.

    Children first leaves no orphan behind when it stops half-way. A program at work would
    start its children again, so there the parents go first.
    """
    inside = set(pids)
    depth = {p: len(owners.ancestry(procs, p) & inside) for p in pids}
    return sorted(pids, key=depth.get, reverse=not parents_first)


def outside(procs, pids, only):
    """The processes that are neither in `only` nor below one that is. For the guard that tests use."""
    return [p for p in pids if owners.ancestry(procs, p).isdisjoint(only)]


def run(con, key, then, look, status_now, me, accept=(), only=None, hold=machine.hold, uss_of=machine.uss_mb):
    """Stop one row of the list, or one process of a row. Returns {"outcome", "problems", ...} for the page.

    key: its (kind, key). then: the `identity` the person confirmed. accept: the risks that the
    person accepted, by code. look() reads the PC and gives (procs, owned). status_now((pid, start))
    reads the session files again, as (status, status_at_ms).
    only: for tests. When given, nothing but these processes and what is below them can ever be stopped.
    """
    accepted = set(accept) & then["risks"]  # nobody can accept what the question did not name
    # Work that was accepted includes its commands. They get a risk of their own once the session is idle.
    covered = accepted | ({"commands"} if accepted & {"working", "unknown"} else set())

    def note(outcome, **more):
        return log(con, key, outcome, name=then["name"], **more)

    def agreed(codes):
        return ["Accepted: %s" % ", ".join(sorted(codes))] if codes else []

    def refuse(why, **more):
        note("refused", problems=why, detail="; ".join(agreed(accepted)) or None, **more)
        return {"outcome": "refused", "problems": why}

    def settle(row, outcome, checks=(), detail=()):
        """Finish a row that says "started". The stop is over, so a failure here is only reported."""
        try:
            con.execute("UPDATE activity SET outcome = ?, checks = ?, detail = ? WHERE id = ?",
                        (outcome, json.dumps(list(checks)), "; ".join(detail) or None, row))
            return []
        except sqlite3.Error:
            return [UNFINISHED]

    try:
        now = Now(*look())
    except machine.ReadError:
        return refuse(["This PC could not be read, so nothing was stopped."])
    procs, target = now.procs, find(now, key, then)
    if target is None:
        return refuse(["It is gone, or is in use again." if key[0] == "leftover" else "It is not running any more."])
    pids = target["pids"]
    there = risks(target, now)
    why = [*problems(target, now, store.settings(con)["never_stop"], me), *changes(then, identity(target, now), accepted),
           *(r["why"] for r in there if r["code"] not in covered)]
    if only is not None and outside(procs, pids, only):
        why.append("This copy of the monitor may only stop its own test processes.")
    if why:
        return refuse(why, pids=pids)

    said = agreed({r["code"] for r in there} & accepted)
    held = {}
    try:
        try:
            for p in pids:
                held[p] = hold(procs[p])  # None when it has exited since
        except machine.StopError as e:
            return refuse([str(e)], pids=pids)
        if not any(held.values()):
            return refuse(["It is not running any more."], pids=pids)
        # From here no number in the tree can be reused.
        free = sum(uss_of(procs[p])[0] for p in pids if held[p])
        row = note("started", pids=pids, would_free=free, detail="; ".join(said) or None)  # if this fails, nothing is ended
        # These two come last, because writing the row can wait for the database.
        if on_never_stop_list(target, now, store.settings(con)["never_stop"]):
            why = [LIMITS["never-stop"]]
            return {"outcome": "refused", "problems": why + settle(row, "refused", why, said)}
        # Has the session begun to work? Whatever else was accepted, that was not.
        if then["idle"] and status_now(then["session"]) != ("idle", then["status_at"]):
            why = ["Its status changed just now."]
            return {"outcome": "refused", "problems": why + settle(row, "refused", why, said)}
        ended, failed = [], []
        for p in in_order(procs, pids, parents_first=bool(there)):
            if held[p] is None or held[p].exited():
                continue
            try:
                held[p].end()
                ended.append(p)
            except machine.StopError as e:
                failed.append("%s: %s" % (procs[p]["name"], e))
        give_up = time.monotonic() + WAIT_S
        for p in ended:
            if not held[p].exited(max(0, give_up - time.monotonic())):
                failed.append("%s has not exited yet" % procs[p]["name"])
    finally:
        for h in held.values():
            if h is not None:
                h.close()
    outcome = "partly stopped" if failed else "stopped"
    left = sum(1 for p, start in then["pids"] if p not in held and p in procs and procs[p]["start"] == start)
    if left:  # such as when Git Bash's list could not be read this time
        failed.append("%d of the processes in the question no longer belonged to it and went on." % left)
    unlogged = settle(row, outcome, detail=said + failed)
    return {"outcome": outcome, "problems": failed + unlogged, "ended": len(ended), "free_mb": free,
            "commit_mb": sum(procs[p]["priv"] for p in ended), "pids": {(p, procs[p]["start"]) for p in pids},
            "seen": {(p, r["start"]) for p, r in procs.items()}}


def still_there(before, seen, procs):
    """How many processes a stopped target started at the last moment, which nobody has checked.

    before: the processes that were to end. seen: every process at that time.
    """
    old = {p: start for p, start in before}
    return sum(1 for pid, r in procs.items()
               if r["ppid"] in old and r["start"] >= old[r["ppid"]] and (pid, r["start"]) not in seen)
