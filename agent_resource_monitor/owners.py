"""Decides which owner each process belongs to. Pure functions on a process table.

A process table is {pid: row}, where a row has pid, ppid, name (lower case), start (creation
time as an integer Windows FILETIME), ws and priv (MB), cpu (100 ns units), cmd and exe. A row that
`adopt` has given a parent from Git Bash's list has bash_parent too.
Command lines are used here to classify and to derive short labels, and go no further.
"""

import ntpath
import re
from collections import defaultdict

SECOND = 10_000_000          # FILETIME units
SAME_START = 10_000          # 1 ms: CIM cuts creation times to microseconds
PARENT_SLACK = SECOND        # a clock correction can make a child look slightly older
MIN_LEFTOVER_AGE_S = 30 * 60

# Program names live in these tables so that another machine's tools are easy to add.
BROWSERS = {
    "msedge.exe": "Microsoft Edge", "chrome.exe": "Google Chrome", "chromium.exe": "Chromium",
    "brave.exe": "Brave", "firefox.exe": "Firefox", "vivaldi.exe": "Vivaldi", "opera.exe": "Opera",
}
CHROMIUM = {"msedge.exe", "chrome.exe", "chromium.exe", "brave.exe", "chrome-headless-shell.exe",
            "headless_shell.exe"}
# The folders that tools make for a browser of their own and keep, from their published code. An entry has to match the
# end of the path, with whole names. A tool belongs here only if the name of its folder is certain.
TOOL_PROFILES = (
    r"\.gemini\\cli-browser-profile",  # Gemini CLI
    r"\.cache\\chrome-devtools-mcp(?:-cli)?\\chrome-profile(?:-(?:beta|dev|canary))?",  # chrome-devtools-mcp
    # Playwright's MCP server: the browser, and seven digits for the project. Before version 1.61, beside its browsers.
    r"ms-playwright(?:-mcp)?\\mcp-(?:chromium|chrome-for-testing|(?:chrome|msedge)(?:-(?:beta|dev|canary))?)-[0-9a-f]{7}",
)
SESSION_PROGRAMS = {"claude.exe", "node.exe"}  # what can run a Claude session
SHELLS = {"bash.exe", "sh.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "conhost.exe"}
DEV_TOOLS = SHELLS | {
    "node.exe", "python.exe", "pythonw.exe", "cargo.exe", "rustc.exe", "rust-analyzer.exe",
    "java.exe", "esbuild.exe", "pnpm.exe", "npm.exe", "npx.exe", "git.exe", "adb.exe", "tsc.exe",
    "vite.exe", "uv.exe", "uvx.exe", "deno.exe", "bun.exe",
}
DESKTOP_FOLDERS = ("\\windowsapps\\", "\\anthropicclaude\\")
# Every kind of row and of leftover. tests/test_words.py fails when the code uses one that is not here.
KINDS = ("session", "leftover", "codex", "claude-desktop", "browser", "scripted-browser", "program", "small", "monitor")
LEFTOVER_KINDS = ("headless-browser", "codex-runtime", "mcp-server", "dev-tool", "shell")


# ---------- labels ----------

# Options that take no value, so the word after them is still a program or package name.
_BARE_OPTIONS = {"-y", "--yes", "-q", "--quiet", "/d", "/s", "--no-warnings", "--enable-source-maps"}
_PYTHON_BARE = {"-m", "-u", "-b"}
# One argument with its quotes, so that a quoted value stays one word.
# A quote that is never closed runs to the end, as it does in Windows.
_ARGUMENT = re.compile(r"""(?:\\"|"(?:\\"|[^"])*(?:"|$)|[^\s"])+""")
_SHELL_ARGUMENT = re.compile(r"""(?:\\"|"(?:\\"|[^"])*(?:"|$)|'[^']*(?:'|$)|[^\s"'])+""")
_VERSION = re.compile(r"(?<=[\w.-])(?:@[\w.^~-]+|==[\w.]+)$")
_RUNS_A_COMMAND = re.compile(r"""^\s*"?(?:[^"]*[/\\])?(cmd|bash|sh)(?:\.exe)?"?\s(?:.*?\s)??([/-][ck])\s+(.*)$""", re.I | re.S)
# Sixteen or more letters and digits in a row, with at least one digit: a key, not a name.
_KEY_SHAPED = re.compile(r"(?=[A-Za-z0-9]*[0-9])[A-Za-z0-9]{16,}")
MAX_HINT = 48


def _program_words(cmd, split=_ARGUMENT):
    """The words of a command line that name programs, scripts or packages.

    Leaves out options, option values, assignments, URLs and anything shaped like a key.
    """
    shell = _RUNS_A_COMMAND.match(cmd)
    if shell:  # what follows is itself a command line
        inner = shell.group(3).strip()
        if inner[:1] in "\"'" and inner[:1] == inner[-1:]:
            inner = inner[1:-1]
        return _program_words(inner.replace("^", ""), _SHELL_ARGUMENT)
    found = [w.strip("\"'^") for w in split.findall(cmd)]
    python = bool(found) and re.split(r"[/\\]", found[0])[-1].lower().startswith("py")
    words, value_next = [], False
    for word in found:
        if word.startswith("-") or re.fullmatch(r"/[a-zA-Z]", word):
            low = word.lower()
            value_next = "=" not in word and low not in _BARE_OPTIONS and not (python and low in _PYTHON_BARE)
            continue
        if value_next:
            value_next = False
            continue
        if re.search(r"\s", word) and not re.match(r"[A-Za-z]:[/\\]", word):
            continue
        word = _VERSION.sub("", word)
        if not re.search(r"://|[=?:]@|=|\?", word) and not _KEY_SHAPED.search(re.split(r"[/\\]", word)[-1]):
            words.append(word)
    return words


def hint_from_cmdline(cmd):
    """A short label for what a helper runs, such as `@playwright/mcp`, or an empty string.

    Labels are stored, so this must never return an argument that could be a secret.
    """
    words = _program_words(cmd)
    for word in words:
        # A package, not any folder that happens to start with @.
        m = re.search(r"(?:^|node_modules[/\\])(@[\w.-]+)[/\\]([\w.-]+)", word)
        if m:
            return (m.group(1) + "/" + m.group(2))[:MAX_HINT]
    for word in words:
        m = re.search(r"node_modules[/\\](?!npm[/\\])(\w[\w.-]*)", word)
        if m:
            return m.group(1)[:MAX_HINT]
    names = [re.split(r"[/\\]", word)[-1] for word in words]
    for name in names:
        if "mcp" in name.lower() and re.fullmatch(r"[\w.-]+", name):
            return name[:MAX_HINT]
    for name in names:
        if re.fullmatch(r"[\w.-]+\.(?:js|mjs|cjs|py)", name):
            return name[:MAX_HINT]
    return ""


_RUNNERS = {("npx",), ("pnpx",), ("bunx",), ("uvx",), ("npm", "exec"), ("npm", "x"), ("pnpm", "dlx"),
            ("yarn", "dlx"), ("bun", "x"), ("pipx", "run"), ("uv", "tool", "run")}
_PACKAGE = re.compile(r"(?:@[\w.-]+/)?\w[\w.-]*")
_SCRIPT = re.compile(r".+\.(?:[cm]?[jt]sx?|py|sh|ps1|cmd|bat)", re.I)


def _program(word):
    return re.sub(r"\.(?:exe|cmd|bat|ps1)$", "", re.split(r"[/\\]", word)[-1].lower())


def package_from_cmdline(cmd):
    """The package or MCP server that a command runs, or an empty string.

    For commands that an agent may run on the user's own files. It looks only at what is being
    run and never at the arguments, so it cannot return the name of a file or folder.
    """
    words = _program_words(cmd)
    if not words:
        return ""
    run = [_program(words[0]), *words[1:]]
    if run[0] in ("node", "bun", "deno") and len(run) > 1:
        installed = re.match(r".*node_modules[/\\]((?:@[\w.-]+[/\\])?\w[\w.-]*)", run[1])
        if installed and installed.group(1) != "npm":
            return installed.group(1).replace("\\", "/")[:MAX_HINT]
        if _program(run[1]) in ("npx-cli.js", "npm-cli.js"):  # how npx and npm start on Windows
            run = [_program(run[1])[:3], *run[2:]]
    for length in (1, 2, 3):
        if tuple(run[:length]) in _RUNNERS and len(run) > length:
            name = run[length]
            return name[:MAX_HINT] if _PACKAGE.fullmatch(name) and not _SCRIPT.fullmatch(name) else ""
    module = None
    if run[0].startswith("py") and re.search(r"\s-m\s", cmd):
        module = run[1:2]
    elif run[:2] == ["uv", "run"]:
        module = run[2:3]
    # These also run the user's own code, so only a name that says it is an MCP server counts.
    if module and "mcp" in module[0].lower() and re.fullmatch(r"[\w.-]+", module[0]) and not _SCRIPT.fullmatch(module[0]):
        return module[0][:MAX_HINT]
    return run[0][:MAX_HINT] if "mcp" in run[0] and re.fullmatch(r"[\w.-]+", run[0]) else ""


# Programs that run a script: options without a value, options whose value is the next word, and
# options that hold their value. After any other option the script cannot be told from an argument.
_NODE = ({"--inspect", "--no-warnings", "--enable-source-maps", "--expose-gc", "--trace-warnings", "--no-deprecation", "--watch"},
         {"-r", "--require", "--import", "--loader", "--experimental-loader", "-C", "--conditions"},
         r"--(?:max-old-space-size|max-semi-space-size|stack-size|stack-trace-limit|inspect|inspect-brk|env-file|import|"
         r"require|loader|experimental-loader|conditions|unhandled-rejections)=.*")
_PYTHON = ({"-u", "-b", "-bb", "-B", "-d", "-E", "-i", "-I", "-O", "-OO", "-P", "-q", "-s", "-S", "-v", "-3"}, {"-W", "-X"}, "")
_POWERSHELL = ({"-noprofile", "-nop", "-noninteractive", "-nologo", "-sta"}, {"-executionpolicy", "-ep", "-ex"}, "")
_BASH = ({"-l", "--login", "-e", "-u", "-x"}, set(), "")
_RUNS_SCRIPTS = {"node": _NODE, "bun": _NODE, "deno": ({"-A", "--allow-all", "--watch"}, set(), r"--allow-[a-z]+=.*"),
                 "python": _PYTHON, "pythonw": _PYTHON, "py": _PYTHON, "powershell": _POWERSHELL, "pwsh": _POWERSHELL,
                 "bash": _BASH, "sh": _BASH}
_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
_KEY_PREFIX = re.compile(r"(?:^|[^a-z])(?:[spr]k|gh[opsu]|github_pat|xox[a-z])[-_]", re.I)
MAX_SCRIPT = 64


def _script_word(words):
    """The word that names the script, or an empty string when that is not certain."""
    program = _program(words[0]) if words else ""
    if program not in _RUNS_SCRIPTS:
        return ""
    bare, valued, holds_value = _RUNS_SCRIPTS[program]
    powershell = bare is _POWERSHELL[0]
    rest = iter(words[1:])
    for word in rest:
        option = word.lower() if powershell else word
        if powershell and option in ("-file", "-f"):
            return next(rest, "")
        if option in valued:
            next(rest, None)
        elif not word.startswith("-"):
            if word == "run" and program in ("bun", "deno"):
                continue
            return "" if powershell else word  # without -File, PowerShell takes it as a command
        elif option not in bare and not (holds_value and re.fullmatch(holds_value, word, re.S)):
            return ""
    return ""


def script_from_cmdline(cmd):
    """The file name of the script that a command runs, or an empty string.

    Only the first word after the program and its options can be the script. When that word is not
    certain the answer is empty, because it could be an argument, and those must never be stored.
    """
    script = _script_word([w.strip("\"'") for w in _ARGUMENT.findall(cmd)])
    name = re.split(r"[/\\]", script)[-1]
    if "://" in script or len(name) > MAX_SCRIPT or not _SCRIPT.fullmatch(name) or not re.fullmatch(r"[\w .()+-]+", name):
        return ""
    if re.search(r"\s-|\.\w+\s", name):  # several words in one pair of quotes
        return ""
    return "" if any(shape.search(name) for shape in (_KEY_SHAPED, _KEY_PREFIX, _UUID)) else name


# ---------- apps ----------

APPS = ("claude", "codex", "chatgpt", "browsers", "leftovers", "other")
_KIND_APP = {"session": "claude", "claude-desktop": "claude", "codex": "codex", "browser": "browsers",
             "scripted-browser": "browsers", "leftover": "leftovers"}


def app_of(kind, key):
    """The one app that an owner is listed under. A plain program is told by its name, which is its key."""
    if kind == "program":
        return next((app for app in ("claude", "codex", "chatgpt") if key.startswith(app)), "other")
    return _KIND_APP.get(kind, "other")


# ---------- the tree ----------

def linked(procs, pid):
    """The live parent of pid, or None when it exited or its number was reused.

    Windows' parent comes first. Where it has none, the one that `adopt` took from Git Bash's list counts.
    """
    row = procs[pid]
    parent = procs.get(row["ppid"])
    if parent is None or row["ppid"] == pid or parent["start"] > row["start"] + PARENT_SLACK:
        return procs.get(row.get("bash_parent"))
    return parent


def adopt(procs, claimed):
    """Give processes the parent that Git Bash names, where Windows has none that is alive.

    claimed: {pid: parent's pid}. Everything that follows parents goes through `linked`, so the
    owners, the tree on the page and the stop all see the same link.
    """
    for pid, above in claimed.items():
        row, parent = procs.get(pid), procs.get(above)
        # Windows is right wherever it names a live parent, so the list may only fill a gap.
        if row is None or parent is None or linked(procs, pid) is not None:
            continue
        # A number that was given to another program since belongs to a younger process, which cannot be
        # the parent. No slack here: a missing link costs a name, a wrong one could end a stranger.
        if not 0 < parent["start"] < row["start"]:
            continue
        # Windows' links allow a second of slack, so together with them a circle is possible. It would
        # leave a tree without a top.
        if pid in ancestry(procs, above):
            continue
        row["bash_parent"] = above


def by_bash(procs, pid):
    """Whether the parent of pid is known from Git Bash's list only."""
    return procs[pid].get("bash_parent") in procs


def children_map(procs):
    kids = defaultdict(list)
    for pid in procs:
        parent = linked(procs, pid)
        if parent is not None:
            kids[parent["pid"]].append(pid)
    return kids


def subtree(kids, root, stop=()):
    """root and its descendants. Does not enter any PID in `stop`, and survives a cycle."""
    out, seen, stack = [], {root}, [root]
    while stack:
        pid = stack.pop()
        out.append(pid)
        for kid in kids.get(pid, ()):
            if kid not in seen and kid not in stop:
                seen.add(kid)
                stack.append(kid)
    return out


def ancestry(procs, pid):
    """pid and every live ancestor."""
    seen = set()
    while pid in procs and pid not in seen:
        seen.add(pid)
        parent = linked(procs, pid)
        if parent is None:
            break
        pid = parent["pid"]
    return seen


def through_bash(procs, tree):
    """The processes of a tree that Git Bash started from inside it, with everything below them.

    tree must list each parent before its children, as `subtree` does.
    """
    inside, out = set(tree), set()
    for pid in tree:
        above = (linked(procs, pid) or {"pid": None})["pid"]
        if above in out or above in inside and by_bash(procs, pid):
            out.add(pid)
    return out


def tree_of(procs, kids, root, stop=()):
    """What ends with root: its subtree, without any app of a person that Git Bash opened in it.

    Such a browser had a row of its own before Git Bash's list was read, and a stop of the session
    left it open. It still does. The question names it as something that goes on.
    """
    tree = subtree(kids, root, stop)
    apps = {p for p in through_bash(procs, tree) if is_own_app(procs[p])}
    return subtree(kids, root, {*stop, *apps}) if apps else tree


_PIECE = re.compile(r'(\\*)("+)|([ \t]+)|(\\+|[^ \t"\\]+)')


def arguments(cmd):
    """The arguments of a command line after the name of the program, one by one, split as Windows does it."""
    cmd = cmd.strip()
    word, quoted = None, False
    for piece in _PIECE.finditer(cmd, re.match(r'"[^"]*"?|[^ \t]*', cmd).end()):
        slashes, quotes, space, plain = piece.groups("")
        if quotes:  # after an odd number of backslashes, the first quote is only a character
            literal = len(slashes) % 2
            count = quoted + len(quotes) - literal  # and so is every third one of a row
            word = (word or "") + slashes[:len(slashes) // 2] + '"' * (literal + count // 3)
            quoted = count % 3 == 1
        elif space and not quoted:
            if word is not None:
                yield word
            word = None
        else:
            word = (word or "") + space + plain
    if word is not None:
        yield word


def _options(row):
    """The options of a Chromium browser, one by one in lower case, as the browser itself finds them.

    An address or a file can have the text of an option in its name, so only a whole argument counts. After
    `--` there are no options, nor after `--single-argument`, which Windows writes before a file that a person opens.
    """
    for word in arguments(row["cmd"].lower()):
        if word == "--" or re.fullmatch(r"(?:--?|/)single-argument(?:=.*)?", word, re.S):
            return
        if word.startswith("--"):
            yield word


def _has_option(row, option):
    """Whether a Chromium browser has an option that starts like this."""
    return any(o.startswith(option) for o in _options(row))


def _is_part(row):
    """Whether this is a part of a browser, such as a tab, and not its main process."""
    return "-contentproc" in arguments(row["cmd"]) if row["name"] == "firefox.exe" else _has_option(row, "--type=")


def _is_headless(row):
    """Whether a browser was started without a window."""
    if row["name"] == "firefox.exe":
        return any(re.fullmatch(r"--?headless(?:=.*)?", word, re.S) for word in arguments(row["cmd"]))
    return "headless" in row["name"] or _has_option(row, "--headless")


def _profile(row):
    """The folder that a Chromium browser keeps its profile in, as its command line has it. When it has two, the last one counts."""
    return ([""] + [o.partition("=")[2] for o in _options(row) if o.startswith("--user-data-dir=")])[-1]


def _is_kept_by_a_tool(row):
    """Whether a tool started this browser with the profile that it keeps for a browser of its own.

    A person can open that folder too, such as to sign in there, and can add a port for a tool to connect to. So a
    port says nothing. The pipe only works for the program that started the browser.
    """
    return row["name"] in CHROMIUM and (_has_option(row, "--remote-debugging-pipe") or _has_option(row, "--enable-automation")) \
        and re.fullmatch(r".*\\(?:%s)" % "|".join(TOOL_PROFILES), ntpath.normpath(_profile(row)), re.S) is not None


def is_automated(row):
    """Whether the main process of a browser was started by a script and not by a person.

    When that is not certain, the answer is no: a stop of a session leaves the browser of a person open, and
    closes one that a script runs.
    """
    if _is_headless(row) or row["name"] == "firefox.exe":
        return _is_headless(row)
    profile = _profile(row)
    folder = ntpath.normpath(profile)  # `..` can lead out of a folder again
    if ("\\temp\\" in profile or "/tmp/" in profile) and ("\\temp\\" in folder or "\\tmp\\" in folder):
        return _has_option(row, "--remote-debugging") or _has_option(row, "--enable-automation")
    return _is_kept_by_a_tool(row)


def is_scripted(row):
    """Whether this is the main process of a browser that a script runs, in any of the browsers known here."""
    return (row["name"] in CHROMIUM or row["name"] == "firefox.exe") and not _is_part(row) and is_automated(row)


def is_own_app(row):
    """Whether this is a browser a person uses, or the Claude desktop app. Never true together with `is_scripted`.

    A program opened from a session is part of its tree, and must not be closed with it.
    """
    if row["name"] in CHROMIUM or row["name"] in BROWSERS:
        return not _is_part(row) and not is_automated(row)
    return row["name"] == "claude.exe" and any(f in row["exe"].lower() for f in DESKTOP_FOLDERS)


def may_hold_work(row):
    """Whether work of a person can be lost here: in their browser, in the Claude app, or in the window of a tool.

    A person can sign in and type in the window of a tool. That counts where the tool keeps the profile, and not where it is thrown away.
    """
    return is_own_app(row) or is_scripted(row) and _is_kept_by_a_tool(row) and not _is_headless(row)


# ---------- leftovers ----------

def leftover_kind(procs, kids, pid):
    """The kind of an orphaned root, or None. Many normal programs have an exited parent."""
    row = procs[pid]
    name, low = row["name"], row["cmd"].lower()
    if name in CHROMIUM:
        if _has_option(row, "--type="):
            return None
        return "headless-browser" if is_automated(row) else None
    if name not in DEV_TOOLS and name != "codex.exe":
        return None
    tree = [procs[p] for p in subtree(kids, pid)]
    if any(t["name"] == "codex.exe" and "app-server" in t["cmd"].lower() for t in tree):
        return "codex-runtime"
    if name == "codex.exe":
        return None
    if "mcp" in hint_from_cmdline(row["cmd"]).lower() or "@modelcontextprotocol" in low:
        return "mcp-server"
    return "shell" if name in SHELLS else "dev-tool"


def leftover_label(procs, kids, pid, kind):
    row = procs[pid]
    if kind == "headless-browser":
        return BROWSERS.get(row["name"], row["name"]) + (" (headless)" if _is_headless(row) else " (started by a script)")
    if kind == "shell":
        below = sorted({procs[p]["name"] for p in subtree(kids, pid)[1:]} - {"conhost.exe"})
        return row["name"] + (" running " + ", ".join(below[:4]) if below else "")
    hint = hint_from_cmdline(row["cmd"])
    return row["name"] + ("  " + hint if hint else "")


# ---------- what is inside a Codex tree ----------

CODEX_ITSELF = "Codex itself"


def helpers(procs, pids):
    """Split a Codex tree into the helpers Codex started, as {name: {copy's root PID: [pid]}}.

    Each process that codex.exe starts is one copy of a helper, with everything below it. A
    codex.exe further down counts as Codex too, so the copies it starts are counted as well.
    `pids` must list each parent before its children, as `subtree` does.
    """
    root = {}  # {pid: the copy it belongs to, or None for Codex itself}
    for pid in pids:
        row, parent = procs[pid], linked(procs, pid)
        above = root.get(parent["pid"]) if parent is not None else None
        if above is not None and row["name"] != "codex.exe":
            root[pid] = above
        else:  # Codex, or started by Codex
            root[pid] = None if row["name"] in ("codex.exe", "conhost.exe") else pid
    out = defaultdict(lambda: defaultdict(list))
    for pid, top in root.items():
        if top is None:
            name = CODEX_ITSELF
        else:
            name = package_from_cmdline(procs[top]["cmd"]) or procs[top]["name"] or "unknown"
        out[name][top].append(pid)
    return out


# ---------- owners ----------

def _pid_key(row):
    return "%d-%d" % (row["pid"], row["start"])


def shells(procs, shell):
    """The processes that are the app of this installed copy. Only the full path of its file counts, never a name.

    Windows does not give every path, and an empty one matches nothing.
    """
    return [p for p, row in procs.items() if shell and row["exe"].lower() == shell.lower()]


def assign(procs, session_files, now, monitor_pid=None, shell=None):
    """Give every process except PID 0 exactly one owner.

    now: FILETIME of the reading. monitor_pid: the collector, which with its children is an
    owner of its own and whose ancestors never count as a leftover. shell: the full path of the app of this installed copy, from
    `paths.shell_exe`, which belongs to the monitor with its window and everything else below it.
    Returns (owners, stale), where `stale` counts session files with no matching process. Each owner has
    kind, key, label, detail, pids, session.
    """
    kids = children_map(procs)
    claimed = {0}
    owners = {}

    def claim(kind, key, label, pids, detail=None, session=None):
        pids = [p for p in pids if p not in claimed]
        if not pids:
            return
        claimed.update(pids)
        owner = owners.setdefault((kind, key), {
            "kind": kind, "key": key, "label": label, "detail": detail, "session": session, "pids": []})
        owner["pids"].extend(pids)

    # Sessions. A session can start another one, so each tree stops at the next session's root.
    roots, stale = {}, 0
    for s in session_files:
        row = procs.get(s["pid"])
        if row is None or abs(row["start"] - s["start"]) > SAME_START:
            stale += 1
        else:
            roots[s["pid"]] = s
    for pid, row in procs.items():
        low = row["cmd"].lower()
        if pid not in roots and row["name"] == "claude.exe" and "claude-code\\" in low and "stream-json" in low:
            roots[pid] = None

    # The app comes first, because the screen is below it. The recorder is not, so its samples have two trees here.
    monitor = [*shells(procs, shell), *([monitor_pid] if monitor_pid in procs else [])]
    if monitor:
        # What a person works with is never the monitor, whatever started it: the browser that shows the page, a session,
        # and what was opened in a window of File Explorer. Here it would have no row and no button of its own.
        # A session file is not trusted: one that names a part of the app must not take it out of here.
        theirs = {p for p in roots if procs[p]["name"] in SESSION_PROGRAMS} | {p for p in procs if procs[p]["name"] == "explorer.exe" for p in kids.get(p, ())} | {p for p in procs if is_own_app(procs[p])}
        for root in monitor:
            claim("monitor", "", "This monitor", subtree(kids, root, stop=theirs))

    # Newest first: when one session ID is live twice, the newer process describes it.
    for pid, s in sorted(roots.items(), key=lambda r: -procs[r[0]]["start"]):
        tree = tree_of(procs, kids, pid, stop=roots.keys() | claimed)  # not through the monitor to the browser it opened
        if s is not None:
            claim("session", s["session_id"], (s["title"] or "").strip() or "Untitled session", tree, session=s)
        else:
            claim("session", _pid_key(procs[pid]), "Session with no file", tree, detail="no-file")

    # Leftovers, after sessions: a session under an orphaned shell is a session.
    protect = claimed | ancestry(procs, monitor_pid)
    for pid, row in procs.items():
        if pid in (0, 4) or pid in claimed or linked(procs, pid) is not None:
            continue
        if now - row["start"] < MIN_LEFTOVER_AGE_S * SECOND:
            continue
        kind = leftover_kind(procs, kids, pid)
        if kind is None:
            continue
        tree = tree_of(procs, kids, pid)
        if protect.isdisjoint(tree):
            claim("leftover", _pid_key(row), leftover_label(procs, kids, pid, kind), tree, detail=kind)

    # Codex trees in use. Only the topmost codex.exe starts one.
    for pid, row in procs.items():
        if row["name"] != "codex.exe" or pid in claimed:
            continue
        above = ancestry(procs, pid) - {pid}
        if any(procs[a]["name"] == "codex.exe" and a not in claimed for a in above):
            continue
        parent = linked(procs, pid)
        claim("codex", _pid_key(row), "Codex", tree_of(procs, kids, pid, stop=claimed),
              detail=parent["name"] if parent else None)

    for pid, row in procs.items():
        if row["name"] == "claude.exe" and pid not in claimed and any(f in row["exe"].lower() for f in DESKTOP_FOLDERS):
            claim("claude-desktop", "", "Claude desktop app", tree_of(procs, kids, pid, stop=claimed))

    # Browsers that a script runs, apart from the browser of a person. Only parts of the browser itself
    # go with it, because the row gathers processes of one name. A file that was opened out of one can start
    # the browser of a person below it, and the question about this row would not name that.
    scripted = [pid for pid, row in procs.items() if pid not in claimed and is_scripted(row)]
    # Worked out once for each name: there can be many of them, and each has to read its command line.
    own = {name: {p for p, r in procs.items() if r["name"] == name and is_own_app(r)} for name in {procs[p]["name"] for p in scripted}}
    for pid in scripted:
        if pid not in claimed:  # one that another one started went with that
            name = procs[pid]["name"]
            claim("scripted-browser", name, BROWSERS.get(name, name) + ", run by a script",
                  [p for p in subtree(kids, pid, stop=claimed | own[name]) if procs[p]["name"] == name])

    for pid, row in procs.items():
        if pid not in claimed:
            name = row["name"] or "unknown"
            if name in BROWSERS:
                claim("browser", name, BROWSERS[name], [pid])
            else:
                claim("program", name, name, [pid])
    return list(owners.values()), stale
