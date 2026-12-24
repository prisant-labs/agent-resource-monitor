"""Decides whether a session or a leftover may be stopped, and stops it.

docs/safety-model.md holds the rules. The order matters: read the PC again, check everything,
open every process, check the session once more, write down what is about to happen, and only
then end anything. Whatever the page sent is compared with what is true now, never acted on.
"""

import json
import re
import sqlite3
import time

from . import machine, owners, store

KINDS = ("session", "leftover")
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


def on_never_stop_list(owner, procs, words):
    s = owner["session"]
    # Every session holds claude.exe, so that name says nothing about this one.
    texts = [*([s["title"], s["cwd"]] if s else [owner["label"]]),
             *(procs[p]["name"] for p in owner["pids"] if not s or procs[p]["name"] != "claude.exe")]
    return any(w.lower() in t.lower() for w in words for t in texts if t)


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


def problems(owner, owned, procs, never_stop, me):
    """Every reason not to stop this owner, as sentences. An empty list means it may be stopped.

    The reasons are stored in the activity log, so none of them quotes a title or a folder.
    """
    out = []
    if owner["kind"] not in KINDS:
        return ["Only sessions and leftovers can be stopped here."]
    pids, tree = owner["pids"], set(owner["pids"])
    if owner["kind"] == "session":
        s = owner["session"]
        if s is None:
            out.append("It has no session file, so nothing confirms what it is.")
        elif s["status"] is None:
            out.append("Its status is not known, because its session file could not be read.")
        elif s["status"] != "idle":
            out.append("It is working." if s["status"] == "busy" else "It is waiting for an answer."
                       if s["status"] == "waiting" else "Its status is not one this tool knows.")
    if tree & owners.ancestry(procs, me):
        out.append("This monitor runs inside it.")
    if any(tree & owners.ancestry(procs, p) for o in owned for p in o["pids"]
           if o["kind"] == "session" and (owner["kind"], o["key"]) != ("session", owner["key"])):
        out.append("Another session runs inside it.")
    elif any(_other_claude(procs[p]) for p in (pids[1:] if owner["kind"] == "session" else pids)):
        out.append("Another Claude session may be running inside it.")  # it has no readable session file
    if len(roots(procs, pids)) != 1 or any(not procs[p]["start"] for p in pids):
        out.append("Its processes do not form one clear tree.")
    if any(owners.is_own_app(procs[p]) for p in pids):
        out.append("A browser window or the Claude app was opened from it, and would close too.")
    if on_never_stop_list(owner, procs, never_stop):
        out.append("It is on your never-stop list.")
    return out


def cautions(owner, procs, cpu):
    """What a person should know before confirming. None of these prevents a stop."""
    out, pids = [], owner["pids"]
    names = set()
    if owner["kind"] == "session":
        # Whatever the session started that is not a known helper server, and any app below one that is.
        of = {}
        for p in pids[1:]:
            parent = owners.linked(procs, p)
            top = of.get(parent["pid"], p) if parent else p
            of[p] = top
            name, package = procs[p]["name"], owners.package_from_cmdline(procs[top]["cmd"]).lower()
            helper = _claude_helper(procs[top]) or "mcp" in package or "modelcontextprotocol" in package
            if package and not helper:
                names.add(package)
            if not (helper or package) or not (name in _PLUMBING or "mcp" in name or re.match(r"python[\d.]*\.exe", name)):
                names.add(name)
        names -= {"conhost.exe"}
        if names:
            out.append("It is also running %s. That can be background work, and it would end too." % _listed(names))
    else:
        out.append({
            "shell": "A shell can look like a leftover while it is still in use. Check what it runs.",
            "codex-runtime": "Any Codex task still running in it would end.",
            "dev-tool": "Some tools run like this on purpose. Check what it is.",
            "mcp-server": "A running session may still be using it.",
            "headless-browser": "A running script or session may still be using it.",
        }.get(owner["detail"], ""))
        names = {procs[p]["name"] for p in pids} - owners.DEV_TOOLS - owners.CHROMIUM
        if owner["detail"] == "codex-runtime":
            names -= {"codex.exe"}  # said above
        if names:
            out.append("It also contains %s, which would close." % _listed(names))
    if (cpu or 0) >= 1:
        out.append("It used %.0f%% of this PC's processor since the last sample." % cpu)
    return [c for c in out if c]


def _listed(names):
    return ", ".join(sorted(names))


def identity(owner, procs):
    """What must not change between drawing the page and stopping."""
    s = owner["session"]
    return {"root": (owner["pids"][0], procs[owner["pids"][0]]["start"]),
            "pids": {(p, procs[p]["start"]) for p in owner["pids"]},
            "status_at": s["status_at_ms"] if s else None}


def changes(then, now):
    """Reasons that what the person confirmed is no longer what is there."""
    if then["root"] != now["root"]:
        return ["It was restarted after this page was drawn."]
    out = []
    if then["status_at"] != now["status_at"]:
        out.append("Its status changed after this page was drawn.")
    if now["pids"] - then["pids"]:
        out.append("It started something after this page was drawn. If this keeps happening, it is still doing work.")
    return out


# ---------- the stop ----------

def log(con, target, outcome, **more):
    """Add a row to the activity log and return its number. Titles never go in."""
    kind, key = target
    return con.execute(
        "INSERT INTO activity (ts_ms, kind, target_kind, target_key, pids, would_free_mb, outcome, checks, detail) "
        "VALUES (?, 'stop', ?, ?, ?, ?, ?, ?, ?)",
        (store.now_ms(), kind, key, json.dumps(more.get("pids", [])), more.get("would_free"), outcome,
         json.dumps(more.get("problems", [])), more.get("detail"))).lastrowid


def children_first(procs, pids):
    """The tree with the deepest processes first, so that nothing is orphaned on the way."""
    depth = {}
    for p in pids:  # parents come before their children
        parent = owners.linked(procs, p)
        depth[p] = depth.get(parent["pid"], -1) + 1 if parent else 0
    return sorted(pids, key=lambda p: -depth[p])


def run(con, target, then, look, status_now, me, only=None, hold=machine.hold, uss_of=machine.uss_mb):
    """Stop one session or leftover. Returns {"outcome", "problems", ...} for the page.

    then: the `identity` the person confirmed. look() reads the PC and gives (procs, owned).
    status_now((pid, start)) reads the session files again, as (status, status_at_ms).
    only: for tests. When given, nothing outside these root processes can ever be stopped.
    """
    def refuse(why, **more):
        log(con, target, "refused", problems=why, **more)
        return {"outcome": "refused", "problems": why}

    def settle(row, outcome, checks=(), detail=None):
        """Finish a row that says "started". The stop is over, so a failure here is only reported."""
        try:
            con.execute("UPDATE activity SET outcome = ?, checks = ?, detail = ? WHERE id = ?",
                        (outcome, json.dumps(list(checks)), detail, row))
            return []
        except sqlite3.Error:
            return ["The activity log could not be completed."]

    try:
        procs, owned = look()
    except machine.ReadError:
        return refuse(["This PC could not be read, so nothing was stopped."])
    owner = next((o for o in owned if (o["kind"], o["key"]) == target), None)
    if owner is None:
        return refuse(["It is not running any more." if target[0] == "session" else "It is gone, or is in use again."])
    pids = owner["pids"]
    why = problems(owner, owned, procs, store.settings(con)["never_stop"], me) + changes(then, identity(owner, procs))
    if only is not None and pids[0] not in only:
        why.append("This copy of the monitor may only stop its own test processes.")
    if why:
        return refuse(why, pids=pids)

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
        row = log(con, target, "started", pids=pids, would_free=free)  # if this fails, nothing is ended
        # These two come last, because writing the row can wait for the database.
        if on_never_stop_list(owner, procs, store.settings(con)["never_stop"]):
            why = ["It is on your never-stop list."]
            return {"outcome": "refused", "problems": why + settle(row, "refused", why)}
        # Has the session begun to work?
        if owner["session"] and status_now(then["root"]) != ("idle", then["status_at"]):
            why = ["Its status changed just now."]
            return {"outcome": "refused", "problems": why + settle(row, "refused", why)}
        ended, failed = [], []
        for p in children_first(procs, pids):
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
    unlogged = settle(row, outcome, detail="; ".join(failed) or None)
    return {"outcome": outcome, "problems": failed + unlogged, "ended": len(ended), "free_mb": free,
            "commit_mb": sum(procs[p]["priv"] for p in ended), "pids": {(p, procs[p]["start"]) for p in pids}}


def still_there(before, procs):
    """How many processes a stopped tree started at the last moment, which nobody has checked."""
    old = {p: start for p, start in before}
    return sum(1 for pid, r in procs.items()
               if r["ppid"] in old and r["start"] >= old[r["ppid"]] and (pid, r["start"]) not in before)
