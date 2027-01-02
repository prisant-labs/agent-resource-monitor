"""The sample PC: an invented Windows PC for the demo, the pictures and the checks.

Everything here is made up: people, projects, folders, titles and figures. Nothing is read from the
PC that runs this. The processes and sessions are described here, and the tool's own recorder turns
them into the sample database, so a new feature sees them the way it would see a real PC.

`tests/test_demo.py` fails when a kind of row, risk, limit, event, setting or field has no example
here. Add one, then run `python demo/build.py`.

No trigonometry and no logarithm: those can differ in the last digit from one PC to another.
"""

import contextlib
import datetime
import random
import stat
import time
import types
import uuid

from agent_resource_monitor import capture, codex_jobs, collector, machine, owners, places, screen, stop, store

SECOND = owners.SECOND
MINUTE = 60 * SECOND
HOUR = 60 * MINUTE
# The moment that the demo shows. The page moves it to the present when it opens.
AT_MS = int(datetime.datetime(2026, 12, 16, 14, 40, 20, tzinfo=datetime.timezone.utc).timestamp() * 1000)

CPUS = 16
RAM_MB, LIMIT_MB, OLD_LIMIT_MB = 32_510.0, 49_150.0, 42_800.0
NO_PROCESS_MB = 2_900.0     # Windows itself and shared memory
SHARED_RAM_MB = 1_400.0
RECORDED_H = 26             # the last hours are recorded sample by sample, by the recorder itself
KEEPS_DAYS = 7              # in the sample, older samples are rolled up into hours
DAYS = 92

USER = "C:\\Users\\demo"
WORK = "C:\\work"
CLAUDE_CODE = USER + "\\AppData\\Roaming\\Claude\\claude-code\\2.1.0\\claude.exe"
CLAUDE_APP = USER + "\\AppData\\Local\\AnthropicClaude\\app-1.0\\claude.exe"
CODEX = USER + "\\AppData\\Local\\Programs\\codex\\codex.exe"
NODE = "C:\\Program Files\\nodejs\\node.exe"
MODULES = USER + "\\AppData\\Roaming\\npm\\node_modules\\"
CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"
EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"
FIREFOX = "C:\\Program Files\\Mozilla Firefox\\firefox.exe"
SHELL = USER + "\\AppData\\Local\\ms-playwright\\chromium_headless_shell-1200\\chrome-headless-shell.exe"
SYSTEM32 = "C:\\Windows\\System32\\"

# Where the tool keeps its files on this PC, and what it answers when a person wants to open something.
# What the program files of this PC say about themselves. Those that are not here say nothing, as many small tools do.
SAYS = {
    "bash.exe": "GNU Bourne-Again SHell", "bun.exe": "Bun JavaScript runtime", "chatgpt.exe": "ChatGPT", "chrome.exe": "Google Chrome", "chrome-headless-shell.exe": "Google Chrome for Testing", "claude.exe": "Claude",
    "cmd.exe": "Windows Command Processor", "code.exe": "Visual Studio Code", "codex-app.exe": "Codex", "com.docker.backend.exe": "Docker Desktop Backend", "conhost.exe": "Console Window Host",
    "ctfmon.exe": "CTF Loader", "docker desktop.exe": "Docker Desktop", "dwm.exe": "Desktop Window Manager", "excel.exe": "Microsoft Excel", "explorer.exe": "Windows Explorer", "firefox.exe": "Firefox",
    "msedge.exe": "Microsoft Edge", "msedgewebview2.exe": "Microsoft Edge WebView2", "ms-teams.exe": "Microsoft Teams", "node.exe": "Node.js JavaScript Runtime", "notepad.exe": "Notepad", "obsidian.exe": "Obsidian",
    "onedrive.exe": "Microsoft OneDrive", "outlook.exe": "Microsoft Outlook", "postgres.exe": "PostgreSQL Server", "powershell.exe": "Windows PowerShell", "python.exe": "Python", "pythonw.exe": "Python (no console)",
    "runtimebroker.exe": "Runtime Broker", "searchindexer.exe": "Microsoft Windows Search Indexer", "sihost.exe": "Shell Infrastructure Host", "slack.exe": "Slack", "snippingtool.exe": "Snipping Tool",
    "spoolsv.exe": "Spooler SubSystem App", "spotify.exe": "Spotify", "svchost.exe": "Host Process for Windows Services", "taskhostw.exe": "Host Process for Windows Tasks", "timeout.exe": "timeout (Git for Windows)",
    "windowsterminal.exe": "Windows Terminal Host",
}
OWN_FILES = {"folder": USER + "\\.agent-resource-monitor", "database": USER + "\\.agent-resource-monitor\\monitor.db", "log": USER + "\\.agent-resource-monitor\\collector.log"}
NOTHING_OPENS = "This PC is invented, so nothing opens here. On your own PC, File Explorer would show it."

# The words of the never-stop list in the sample. They protect one session, and the app that it was started from.
NEVER_STOP = ["payroll"]


def _id(rnd):
    return str(uuid.UUID(int=rnd.getrandbits(128), version=4))


class PC:
    """The invented processes and sessions, and what each of them does over the last day."""

    def __init__(self, at_ms=AT_MS):
        self.now = machine.FILETIME_EPOCH_S * SECOND + at_ms * 10_000
        self.at_ms = at_ms
        self.boot = self.now - 218 * HOUR
        self.rnd = random.Random(20261216)
        self.rows, self.sessions, self.gpu, self.pid = [], [], {}, 1000
        self.unowned = []  # (from, to, percent): processor use of programs too short-lived to be seen
        self.used = {}     # {pid: processor time so far}
        self.clock = None  # until when `used` has been counted
        self.busy_time = 0.0
        self._describe()

    # ---------- the building blocks ----------

    def add(self, parent, name, priv, cmd="", exe="", hours=30.0, load=0.0, until=0.0, ram=0.62, bursts=(), grows=0.0, start=None, bash=None):
        """One process. hours: how long ago it started. until: how long ago it ended, 0 when it still runs.

        load: percent of the whole PC. bursts: (from, to, load) in hours before now. grows: the part of
        its memory that it did not have yet when it started, or a day ago. bash: the shell of Git Bash that
        started it. Windows names a parent that is gone then, so `parent` stays None.
        """
        self.pid += 4 * self.rnd.randint(1, 9)
        exe = exe or "C:\\Program Files\\%s\\%s" % (name.rsplit(".", 1)[0], name)
        self.rows.append({
            "pid": self.pid, "ppid": parent["pid"] if parent else 900, "name": name,
            "start": int(self.now - hours * HOUR) if start is None else start, "end": self.now - until * HOUR if until else None,
            "priv": priv, "ram": ram, "cmd": cmd or '"%s"' % exe, "exe": "" if exe == "-" else exe,
            "load": load, "bursts": bursts, "grows": grows, "bash": bash and bash["pid"]})
        return self.rows[-1]

    def helper(self, parent, package, priv, copies=1, hours=30.0, load=0.0):
        """An MCP server the way it is started on Windows: a shell with npx, and node below it."""
        for _ in range(copies):
            shell = self.add(parent, "cmd.exe", 3.2, SYSTEM32 + "cmd.exe /d /s /c npx -y %s@latest" % package, SYSTEM32 + "cmd.exe", hours)
            self.add(shell, "node.exe", priv * self.rnd.uniform(0.9, 1.15),
                     '"%s" "%s%s\\dist\\index.js"' % (NODE, MODULES, package.replace("/", "\\")), NODE, hours, load)

    def session(self, title, folder, status, hours, priv, *, idle=None, parent=None, started_by="claude-desktop", helpers=(), load=0.0,
                sid=None, file=True, grows=0.3, until=0.0, bursts=()):
        """A Claude session. idle: hours since its status changed."""
        options = "--output-format stream-json --verbose" if started_by == "claude-desktop" or not file else ""
        root = self.add(parent or self.claude, "claude.exe", priv, ('"%s" %s' % (CLAUDE_CODE, options)).strip(), CLAUDE_CODE, hours, load, grows=grows,
                        until=until, bursts=bursts)
        for package, mb in helpers:
            self.helper(root, package, mb, hours=hours - 0.01)
        if file:
            self.sessions.append({
                "pid": root["pid"], "start": root["start"], "session_id": sid or _id(self.rnd), "title": title,
                "cwd": folder and WORK + "\\" + folder, "entrypoint": started_by, "status": status,
                "status_at_ms": self.at_ms - int((hours if idle is None else idle) * 3_600_000)})
        return root

    # ---------- the PC ----------

    def _describe(self):
        add = self.add
        self.rows += [
            {"pid": 0, "ppid": 0, "name": "system idle process", "start": self.boot, "end": None, "priv": 0.0, "ram": 0, "cmd": "", "exe": "",
             "load": 0, "bursts": (), "grows": 0},
            {"pid": 4, "ppid": 0, "name": "system", "start": self.boot, "end": None, "priv": 0.2, "ram": 0.9, "cmd": "", "exe": "", "load": 0.4,
             "bursts": (), "grows": 0}]
        up = 217.0
        explorer = add(None, "explorer.exe", 212, exe="C:\\Windows\\explorer.exe", hours=up, load=0.2)
        services = add(None, "services.exe", 12, exe="-", hours=up)

        self._programs(explorer, services, up)
        self.claude = add(explorer, "claude.exe", 330, '"%s"' % CLAUDE_APP, CLAUDE_APP, 74, 0.5)
        for kind, mb in (("gpu-process", 210), ("utility --utility-sub-type=network.mojom.NetworkService", 48), ("renderer", 640), ("renderer", 170)):
            add(self.claude, "claude.exe", mb, '"%s" --type=%s' % (CLAUDE_APP, kind), CLAUDE_APP, 74, 0.2)
        self.gpu[self.pid] = ("3D", 1.1, 140.0)
        self._sessions(explorer)
        self._codex(explorer)
        self._browsers(explorer)
        self._leftovers()
        self._scripted()
        self._git_bash()
        self._more_codex()

    def _programs(self, explorer, services, up):
        add, rnd = self.add, self.rnd
        for i in range(46):
            add(services, "svchost.exe", rnd.uniform(3, 38), SYSTEM32 + "svchost.exe -k netsvcs -p", SYSTEM32 + "svchost.exe", up, 0.02)
        add(None, "csrss.exe", 4, exe="-", hours=up)
        add(None, "dwm.exe", 190, exe=SYSTEM32 + "dwm.exe", hours=up, load=0.9)
        self.gpu[self.pid] = ("3D", 3.4, 410.0)
        add(services, "msmpeng.exe", 402, exe="-", hours=up, load=0.8, bursts=((7.2, 7.0, 16),))
        add(services, "searchindexer.exe", 96, exe=SYSTEM32 + "searchindexer.exe", hours=up, load=0.1)
        add(services, "vmmem", 2_240, exe="-", hours=52, load=0.7)
        for name, mb, load in (("runtimebroker.exe", 14, 0), ("taskhostw.exe", 16, 0), ("sihost.exe", 13, 0), ("ctfmon.exe", 18, 0),
                               ("spoolsv.exe", 11, 0), ("audiodg.exe", 21, 0.2), ("fontdrvhost.exe", 7, 0)):
            add(services, name, mb, exe=SYSTEM32 + name, hours=up, load=load)
        for name, sizes, load in (
                ("code.exe", (310, 540, 880, 420, 160, 95, 60), 0.3), ("slack.exe", (140, 410, 90, 60), 0.1),
                ("ms-teams.exe", (260, 330), 0.2), ("msedgewebview2.exe", (180, 240, 130, 70, 55), 0.1), ("outlook.exe", (620,), 0.2),
                ("excel.exe", (384,), 0), ("onedrive.exe", (132,), 0.1), ("spotify.exe", (150, 210, 45), 0.2), ("obsidian.exe", (120, 260, 60), 0.1),
                ("docker desktop.exe", (190, 120), 0.1), ("com.docker.backend.exe", (240,), 0.2), ("postgres.exe", (22, 14, 12, 12, 11, 9), 0),
                ("everything.exe", (88,), 0), ("snippingtool.exe", (64,), 0), ("notepad.exe", (31,), 0), ("chatgpt.exe", (180, 460, 240, 70), 0.2)):
            first, exe = None, "Z:\\Tools\\everything.exe" if name == "everything.exe" else ""  # started from another computer
            for mb in sizes:
                row = add(first or explorer, name, mb, exe=exe, hours=rnd.uniform(20, 70) if first is None else 20, load=load)
                first = first or row
        # The monitor itself, below the tray program that started it.
        tray = add(explorer, "agentresourcemonitor.exe", 19, hours=3, exe=USER + "\\tools\\AgentResourceMonitor.exe")
        self.me = add(tray, "pythonw.exe", 58, "pythonw.exe -m agent_resource_monitor screen", "C:\\Python312\\pythonw.exe", 3, 0.2)["pid"]

    def _sessions(self, explorer):
        add, session = self.add, self.session
        playwright, context7, memory, github = ("@playwright/mcp", 92), ("@upstash/context7-mcp", 74), ("@modelcontextprotocol/server-memory", 51), \
            ("@modelcontextprotocol/server-github", 58)

        # At work: the one whose test browsers keep the PC busy.
        checkout = session("Fix the checkout flow", "storefront\\web", "busy", 5.2, 720, idle=0.25, helpers=(playwright, context7), load=1.6)
        run = add(checkout, "node.exe", 240, '"%s" run-e2e.js --workers=6' % NODE, NODE, 0.3, 7.5)
        for i in range(6):
            browser = add(run, "chrome-headless-shell.exe", 128, '"%s" --headless --remote-debugging-pipe --user-data-dir=%s\\AppData\\Local\\Temp\\pw-%d' % (
                SHELL, USER, i), SHELL, 0.28, 2.1)
            for mb, load in ((290, 6.2), (84, 2.6)):
                add(browser, "chrome-headless-shell.exe", mb + 9 * i, '"%s" --type=%s' % (SHELL, "renderer" if mb > 100 else "gpu-process"), SHELL, 0.27, load)

        docs = session("Write the release notes", "storefront\\docs", "busy", 2.4, 510, idle=0.02, helpers=(context7,), load=1.1)
        add(docs, "claude.exe", 95, '"%s" --chrome-devtools-mcp-server' % CLAUDE_CODE, CLAUDE_CODE, 2.3)
        session("Choose a chart library", "field-guide\\app", "waiting", 3.1, 455, idle=0.9, helpers=(context7, github))
        session("Rename the export settings", "field-guide\\api", "waiting", 26, 430, idle=2.2, helpers=(memory,))

        # Idle, some for days.
        session("Add dark mode to the reader", "field-guide\\app", "idle", 51, 640, idle=46, helpers=(playwright, context7, memory), grows=0.1)
        session("Compare three print layouts", "field-guide\\app", "idle", 73, 585, idle=70, helpers=(playwright, context7), grows=0.1)
        session("Import last year's orders", "storefront\\api", "idle", 47, 705, idle=31, helpers=(github, context7), grows=0.1)
        session("Clean up old test data", "storefront\\api", "idle", 40, 390, idle=27, helpers=(github,))
        dev = session("Speed up the search page", "storefront\\web", "idle", 21, 560, idle=6.5, helpers=(playwright, context7))
        vite = add(dev, "node.exe", 310, '"%s" "%s\\storefront\\web\\node_modules\\vite\\bin\\vite.js"' % (NODE, WORK), NODE, 20, 0.3)
        add(vite, "esbuild.exe", 88, exe=WORK + "\\storefront\\web\\node_modules\\@esbuild\\win32-x64\\esbuild.exe", hours=20)
        session("Sketch the garden sensor", "garden-sensor", "idle", 12, 340, idle=4.1, helpers=(memory,))
        preview = session("Preview the landing page", "storefront\\web", "idle", 9, 420, idle=1.8, helpers=(context7,))
        window = add(preview, "chrome.exe", 160, '"%s" --new-window http://localhost:5173' % CHROME, CHROME, 7)
        add(window, "chrome.exe", 190, '"%s" --type=renderer' % CHROME, CHROME, 7)
        session("Close the payroll month", "back-office", "idle", 28, 470, idle=3.4, helpers=(memory,))
        session("", "garden-sensor", "idle", 6, 305, idle=5.2)

        # The harder cases: no readable status, a status that is new to the tool, no file, and one session that runs twice.
        self.unreadable = session("Port the build script", "tools", "idle", 8.5, 360, idle=1, helpers=(memory,))["pid"]
        session("Audit the image sizes", "storefront\\web", "compacting", 4.4, 520, idle=0.1, helpers=(context7,), load=0.2)
        session(None, None, None, 15, 280, file=False)
        twice = _id(self.rnd)
        session("Draft the workshop plan", "workshop", "idle", 33, 330, idle=30, sid=twice)
        session("Draft the workshop plan", "workshop", "idle", 11, 350, idle=9, sid=twice)

        # Started in a terminal, and one that another session started.
        terminal = add(explorer, "windowsterminal.exe", 118, hours=60, load=0.1)
        shells = []
        for hours in (60, 29):
            shell = add(terminal, "powershell.exe", 74, exe=SYSTEM32 + "WindowsPowerShell\\v1.0\\powershell.exe", hours=hours)
            add(shell, "conhost.exe", 9, exe=SYSTEM32 + "conhost.exe", hours=hours)
            shells.append(shell)
        self.shell = shell
        parent = session("Review the open pull requests", "tools", "idle", 28.5, 410, idle=2.6, parent=shell, started_by="cli", helpers=(github,))
        bash = add(parent, "bash.exe", 8, "bash.exe -c \"claude -p 'Check the links'\"", "C:\\Program Files\\Git\\bin\\bash.exe", 0.6)
        session("Check the links", "tools", "busy", 0.6, 260, idle=0.01, parent=bash, started_by="sdk-cli", load=0.7)
        # It reads like one that the Claude app started, so only its ID tells the two apart. No message in the app starts this one again.
        session("Clean up old test data", "storefront\\api", "idle", 18, 350, idle=16, parent=shells[0], started_by="cli")

        # Ended during the last day.
        session("Tune the nightly backup", "tools", "idle", 25, 540, until=9, helpers=(memory,), load=0.4)
        session("Resize the product photos", "storefront\\web", "idle", 22, 880, until=5.5, helpers=(playwright,), load=0.5, bursts=((13.9, 13.4, 34),), grows=0.6)

    def _codex(self, explorer):
        add = self.add
        host = add(explorer, "codex-app.exe", 260, exe=USER + "\\AppData\\Local\\Programs\\codex\\codex-app.exe", hours=49, load=0.2)
        root = add(host, "codex.exe", 420, '"%s" app-server' % CODEX, CODEX, 49, 1.3)
        add(root, "conhost.exe", 7, exe=SYSTEM32 + "conhost.exe", hours=49)
        for package, mb, copies in (("@upstash/context7-mcp", 71, 9), ("@playwright/mcp", 88, 7), ("@modelcontextprotocol/server-memory", 49, 6)):
            for i in range(copies):
                self.helper(root, package, mb, hours=48 - 5 * i)
        add(root, "python.exe", 64, "python.exe -m notes_mcp", "C:\\Python312\\python.exe", 14)
        # A second one, started inside a session at work.
        asked = self.session("Ask Codex for a second opinion", "field-guide\\api", "busy", 1.9, 380, idle=0.05, load=0.5)
        add(asked, "codex.exe", 210, '"%s" exec "Review the parser"' % CODEX, CODEX, 0.4, 1.0)

    def _browsers(self, explorer):
        add, rnd = self.add, self.rnd
        for name, exe, hours, tabs, load in (("chrome.exe", CHROME, 46, 17, 0.25), ("msedge.exe", EDGE, 19, 6, 0.1), ("firefox.exe", FIREFOX, 31, 5, 0.1)):
            first = add(explorer, name, 340, '"%s"' % exe, exe, hours, 0.6)
            for i in range(tabs):
                part = "-contentproc" if name == "firefox.exe" else "--type=" + ("gpu-process" if i == 0 else "renderer")
                add(first, name, rnd.uniform(60, 330), '"%s" %s' % (exe, part), exe, hours * rnd.uniform(0.1, 1), load, grows=0.2)
                if i == 0:
                    self.gpu[self.pid] = ("3D", {"chrome.exe": 4.2}.get(name, 0.6), {"chrome.exe": 520.0}.get(name, 110.0))
            if name == "chrome.exe":
                self.gpu[self.pid] = ("VideoDecode", 1.5, 60.0)

    def _leftovers(self):
        """Their starting programs have exited."""
        add = self.add
        for hours, load in ((61, 0.0), (44, 0.0), (18, 0.0)):
            add(None, "node.exe", 66, '"%s" "%s@modelcontextprotocol\\server-memory\\dist\\index.js"' % (NODE, MODULES), NODE, hours, load)
        old = add(None, "chrome.exe", 150, '"%s" --headless=new --remote-debugging-port=0 --user-data-dir=%s\\AppData\\Local\\Temp\\check-1' % (CHROME, USER),
                  CHROME, 57, 0.6)
        for kind, mb in (("gpu-process", 90), ("renderer", 410), ("renderer", 230)):
            add(old, "chrome.exe", mb, '"%s" --type=%s' % (CHROME, kind), CHROME, 57, 0.3)
        runtime = add(None, "node.exe", 85, '"%s" "%s\\.codex\\plugins\\review\\broker.js"' % (NODE, USER), NODE, 25)
        add(add(runtime, "codex.exe", 230, '"%s" app-server' % CODEX, CODEX, 25), "python.exe", 77, "python.exe -m notes_mcp", "C:\\Python312\\python.exe", 24)
        add(None, "node.exe", 205, '"%s" "%s\\field-guide\\app\\watch.mjs"' % (NODE, WORK), NODE, 37, 0.2)
        shell = add(None, "bash.exe", 9, "bash.exe -l", "C:\\Program Files\\Git\\bin\\bash.exe", 16)
        add(shell, "python.exe", 118, "python.exe resize.py", "C:\\Python312\\python.exe", 16)
        # A browser that a script left behind with its window open, so it is not called headless.
        window = add(None, "chrome.exe", 96, '"%s" --remote-debugging-port=9222 --user-data-dir=%s\\AppData\\Local\\Temp\\preview' % (CHROME, USER), CHROME, 14)
        add(window, "chrome.exe", 140, '"%s" --type=renderer' % CHROME, CHROME, 14)
        add(None, "conhost.exe", 8, exe=SYSTEM32 + "conhost.exe", hours=21)  # a console window that nobody can stop

    def _scripted(self):
        """Browsers that scripts run, and that no session started. The second one has a window, and a profile that its tool keeps."""
        script = self.add(self.shell, "python.exe", 71, "python.exe check_prices.py", "C:\\Python312\\python.exe", 0.25)
        first = self.add(script, "chrome.exe", 118, '"%s" --headless=new --remote-debugging-pipe --user-data-dir=%s\\AppData\\Local\\Temp\\prices' % (
            CHROME, USER), CHROME, 0.24, 0.4)
        for kind, mb in (("gpu-process", 74), ("renderer", 205)):
            self.add(first, "chrome.exe", mb, '"%s" --type=%s' % (CHROME, kind), CHROME, 0.24, 0.5)
        runner = self.add(self.shell, "bunx.exe", 6, '"%s\\tools\\bunx.exe" @playwright/mcp' % USER, USER + "\\tools\\bunx.exe", 1.7)
        server = self.add(runner, "bun.exe", 88, '"%s\\tools\\bun.exe" server' % USER, USER + "\\tools\\bun.exe", 1.7, 0.1)
        window = self.add(server, "chrome.exe", 124, '"%s" --remote-debugging-pipe --user-data-dir=%s\\AppData\\Local\\ms-playwright-mcp\\mcp-chrome-0a1b2c3 about:blank' % (
            CHROME, USER), CHROME, 1.6, 0.1)
        for kind, mb in (("gpu-process", 81), ("renderer", 236)):
            self.add(window, "chrome.exe", mb, '"%s" --type=%s' % (CHROME, kind), CHROME, 1.6, 0.1)

    def _git_bash(self):
        """A command that an idle session left running through Git Bash. Only Git Bash's list ties it to the session."""
        session = next(r for s in self.sessions if s["title"] == "Import last year's orders" for r in self.rows if r["pid"] == s["pid"])
        shell = self.add(session, "bash.exe", 8, "bash.exe -c \"timeout 90000 python import_orders.py & wait\"", "C:\\Program Files\\Git\\usr\\bin\\bash.exe", 31.2)
        limit = self.add(None, "timeout.exe", 5, "timeout.exe 90000 python import_orders.py", "C:\\Program Files\\Git\\usr\\bin\\timeout.exe", 31.1, bash=shell)
        self.add(limit, "python.exe", 34, "python.exe import_orders.py", "C:\\Python312\\python.exe", 31.1, 0.1)

    def _more_codex(self):
        """Codex and ChatGPT in the rows of others: what one page shows together, and the list in many places."""
        add = self.add

        def tool(parent, starter, package, program, priv, hours):
            """A helper that is not started with npx: these have a small starter of their own."""
            first = add(parent, starter, 6, '"%s\\tools\\%s" %s' % (USER, starter, package), USER + "\\tools\\" + starter, hours)
            return add(first, program, priv, '"%s\\tools\\%s" server' % (USER, program), USER + "\\tools\\" + program, hours)

        # The desktop app: one of its small helpers, and a program that it opened for the person.
        chatgpt = next(r for r in self.rows if r["name"] == "chatgpt.exe")
        add(add(chatgpt, "node.exe", 44, '"%s" local-bridge.js' % NODE, NODE, 0.4), "conhost.exe", 6, exe=SYSTEM32 + "conhost.exe", hours=0.4)
        add(chatgpt, "notepad.exe", 27, exe=SYSTEM32 + "notepad.exe", hours=3)
        # What the plugin of Claude Code keeps after its work. A shell stands between the two.
        broker = add(None, "node.exe", 61, '"%s" "%s\\.claude\\plugins\\codex\\scripts\\app-server-broker.mjs" serve --endpoint pipe:\\\\.\\pipe\\cxc-sample-codex-app-server' % (NODE, USER), NODE, 6.5)
        shell = add(broker, "cmd.exe", 4, SYSTEM32 + 'cmd.exe /d /s /c "codex app-server"', SYSTEM32 + "cmd.exe", 6.4)
        server = add(shell, "codex.exe", 190, '"%s" app-server' % CODEX, CODEX, 6.4, 0.1)
        tool(server, "bunx.exe", "@playwright/mcp", "bun.exe", 84, 6)
        add(tool(server, "bunx.exe", "@playwright/mcp", "bun.exe", 86, 5), "chrome-headless-shell.exe", 132, '"%s" --headless --remote-debugging-pipe' % SHELL, SHELL, 0.4, 0.4)
        # Below a session, and one of its tools started only a moment ago.
        asked = next(r for s in self.sessions if s["title"] == "Ask Codex for a second opinion" for r in self.rows if r["ppid"] == s["pid"] and r["name"] == "codex.exe")
        tool(asked, "bunx.exe", "@playwright/mcp", "bun.exe", 81, 0.39)
        tool(asked, "uvx.exe", "mcp-server-git", "python.exe", 47, 10 / 3600)
        # One that a person started in a terminal.
        tool(add(self.shell, "codex.exe", 240, '"%s"' % CODEX, CODEX, 2.2, 0.3), "uvx.exe", "mcp-server-git", "python.exe", 52, 2.1)

    # ---------- what it says about itself at a moment ----------

    def _load(self, r, ago):
        """Percent of the whole PC that a process uses, `ago` hours before now."""
        return next((load for start, end, load in r["bursts"] if end <= ago < start), r["load"])

    def _run_until(self, ft):
        """Let the processes use the processor up to a moment. Totals only grow, as on a real PC."""
        if self.clock is None:
            self.clock = ft
            self.used = {r["pid"]: int(r["load"] * 40 * SECOND) for r in self.rows}
        step = ft - self.clock
        if step <= 0:
            return
        ago = (self.now - ft) / HOUR
        whole = 0.0
        for r in self.rows:
            alive = min(ft, r["end"] or ft) - max(self.clock, r["start"])
            if alive > 0 and r["pid"]:
                time = int(self._load(r, ago) * self.rnd.uniform(0.7, 1.3) * alive * CPUS / 100)
                self.used[r["pid"]] = self.used.get(r["pid"], 0) + time
                whole += time
        extra = next((load for start, end, load in self.unowned if end <= ago < start), 1.5)
        self.busy_time += min(0.995 * CPUS * step, whole + extra * CPUS * step / 100)
        self.clock = ft

    def _memory(self, r, ft):
        full = r["priv"]
        if not r["grows"]:
            return full
        born = max(r["start"], self.now - 24 * HOUR)
        return full * (1 - r["grows"] * min(1.0, max(0.0, (self.now - ft) / max(1, self.now - born))))

    def procs(self, ft):
        out = {}
        for r in self.rows:
            if r["start"] <= ft and (r["end"] is None or ft < r["end"]):
                priv = self._memory(r, ft)
                out[r["pid"]] = {"pid": r["pid"], "ppid": r["ppid"], "name": r["name"], "start": r["start"], "ws": priv * r["ram"], "priv": priv,
                                 "cpu": self.used.get(r["pid"], 0), "cmd": r["cmd"], "exe": r["exe"]}
        owners.adopt(out, {r["pid"]: r["bash"] for r in self.rows if r.get("bash")})
        return out

    def _awake(self, ft):
        return ft - self.boot

    def _totals(self, procs, ft, tight=0.0):
        """tight: RAM and committed memory that something outside the list holds for a while."""
        used = sum(p["priv"] for p in procs.values()) + NO_PROCESS_MB + tight
        return {"ram_total": RAM_MB, "ram_used": min(0.99 * RAM_MB, sum(p["ws"] for p in procs.values()) + SHARED_RAM_MB + tight),
                "commit_limit": LIMIT_MB, "commit_used": min(LIMIT_MB, used)}

    def reading(self, ft, tight=0.0):
        self._run_until(ft)
        procs = self.procs(ft)
        whole = int(self._awake(self.clock) * CPUS)
        engines = {(p, e): int(load / 100 * self._awake(ft)) for p, (e, load, _) in self.gpu.items() if p in procs}
        return machine.Reading(procs=procs, wall_ft=ft, awake=self._awake(ft), boot=self.boot, idle=whole - int(self.busy_time), total=whole, cpus=CPUS,
                               memory=self._totals(procs, ft, tight),
                               gpu=machine.Gpu(ok=True, engines=engines, process_mb={p: mb for p, (_, _, mb) in self.gpu.items() if p in procs}, adapter_mb=1_480.0))

    def totals(self, ft, tight=0.0):
        r = self.reading(ft, tight)
        return machine.Totals(at_ms=machine.ft_to_ms(ft), wall_ft=ft, awake=r.awake, boot_ms=machine.ft_to_ms(r.boot), idle=r.idle, total=r.total,
                              memory=r.memory)

    def codex_jobs(self, servers, now):
        """What the Codex plugin wrote down, as codex_jobs.read gives it."""
        ids = {s["title"]: s["session_id"] for s in self.sessions}
        given = (("Write the release notes", "running", 2.3, 0.1), ("Resize the product photos", "completed", 6.2, 5.8),
                 ("Resize the product photos", "failed", 6.6, 6.4), (None, "cancelled", 6.1, 6.0), ("Write the release notes", "archived", 2.2, 1.9),
                 ("Resize the product photos", "completed", 30, 29))

        def at(hours):
            return datetime.datetime.fromtimestamp((self.at_ms - int(hours * 3_600_000)) / 1000, datetime.timezone.utc).isoformat()
        notes = {"version": 1, "jobs": [{"id": "task-%d" % i, "sessionId": ids[title] if title else str(uuid.UUID(int=7 * 2 ** 100, version=4)), "status": status,
                                         "createdAt": at(created), "updatedAt": at(changed), "title": "Codex Task", "summary": "A piece of an invented task"}
                                        for i, (title, status, created, changed) in enumerate(given)]}
        return {pid: {"found": "linked", "jobs": codex_jobs._jobs(notes, start, now)} for pid, (start, _) in servers.items()}

    def recorder(self, real_time):
        """The short recording of this PC: 30 seconds in which the test browsers read a lot. Nothing of the real PC is read."""
        rnd, mb = random.Random(30), 1024 * 1024
        at = {"clock": 0.0, "awake": 0.0, "looks": 0, "busy": 0.0}
        rows = [r for r in self.rows if r["pid"] and (r["end"] is None or r["end"] > self.now)]
        sums = {r["pid"]: [self.used.get(r["pid"], 0), r["pid"] * 1000, r["pid"] * 300] for r in rows}
        leaves = rows[-1]["pid"]

        def look(_):
            at["looks"] += 1
            n, awake = at["looks"], time.monotonic() if real_time else at["awake"]
            s, burst = awake - at.get("last", awake), 12 <= n <= 18
            at["last"] = awake
            for r in rows:
                load, own = self._load(r, 0), sums[r["pid"]]
                fast = burst and r["name"] == "chrome-headless-shell.exe"
                spent = load * rnd.uniform(0.7, 1.3) * (1.3 if fast else 0.4) / 100 * CPUS * s
                own[0] += int(spent * SECOND)
                own[1] += int(load * (9 if fast else 0.4) * mb * s)
                own[2] += int(load * 0.2 * mb * s)
                at["busy"] += spent
            at["busy"] += 0.02 * CPUS * s
            total = int(awake * CPUS * SECOND)
            memory = {**self.reading(self.now).memory}
            memory["ram_used"] += 2_000 if burst else 0
            c, d = (190 * mb if burst else 3 * mb) * rnd.uniform(0.8, 1.2), 1.5 * mb * rnd.uniform(0.5, 1.5)
            disks = {"0 C:": {"read": c, "write": d, "transfers": c / 65_536, "seconds": 0.031 if burst else 0.0008},
                     "1 E:": {"read": 0.0, "write": 0.0, "transfers": 0.0, "seconds": 0.0}}
            disks["_Total"] = dict(disks["0 C:"])
            rates = {"pages_in": None if n == 6 else 2_400.0 if burst else 30.0, "pages_out": None if n == 6 else 4.0 * (n % 3), "disks": disks}
            procs = {r["pid"]: (r["start"], *sums[r["pid"]], r["ppid"], r["name"]) for r in rows if r["pid"] != leaves or n < 25}
            return capture.Moment(time.monotonic() if real_time else at["clock"], int(awake * SECOND), self.at_ms + int(1000 * (awake - at.setdefault("first", awake))),
                                  total - int(at["busy"] * SECOND), total, memory, procs, rates, 21.0)

        def wait(_, s):
            s += 0.9 if at["looks"] == 21 else 0  # one step is late
            at["clock"] += s
            at["awake"] += s
            made.heard = at["clock"]
            return False

        class Rates:
            def close(self):
                at.update(looks=0)
        made = capture.Capture(look, Rates) if real_time else capture.Capture(look, Rates, clock=lambda: at["clock"], wait=wait)
        return made

    def session_files(self, ft):
        """What reading the session files gives. One file cannot be read any more since an hour ago."""
        broken = ft > self.now - HOUR
        found = [dict(s) for s in self.sessions if s["start"] <= ft and not (broken and s["pid"] == self.unreadable)]
        return found, int(broken), {"pid", "procStart", "sessionId", "name", "cwd", "entrypoint", "status", "statusUpdatedAt", "updatedAt"}

    @staticmethod
    def uss(row):
        """RAM that would be free after an end. It is estimated for one helper in ten, as it is for programs that cannot be asked."""
        return row["ws"] * 0.72, row["pid"] % 40 == 0


def files():
    """The drives of this PC, with Z: on another one. Every folder and program that it names is there, and nothing of the real PC is looked at."""
    def look(at):
        return types.SimpleNamespace(st_mode=stat.S_IFREG if at.lower().endswith(".exe") else stat.S_IFDIR, st_file_attributes=0, st_size=1, st_mtime_ns=1)

    def start(path, select):
        raise store.Refused(NOTHING_OPENS)
    return places.Files(drive_of=lambda letter: "network" if letter == "Z" else "fixed", look=look, leads_to=None, describe=lambda path: SAYS.get(path.rsplit("\\", 1)[-1].lower()), start=start)


# ---------- what the recorder stored ----------

@contextlib.contextmanager
def _time(at):
    """Let the activity log see the sample's time instead of this PC's."""
    real, store.now_ms = store.now_ms, lambda: int(at)
    try:
        yield
    finally:
        store.now_ms = real


def fill(con, pc):
    """Fill an empty database with 92 days of history that end at the sample's present."""
    _older(con, pc)
    _log(con, pc)
    _last_day(con, pc)


def _last_day(con, pc):
    """Let the recorder take its samples: every five minutes, and every minute while the PC is slow."""
    tight = ((8.9, 8.2, 7_600.0), (15.1, 14.85, 9_000.0))  # hours before now: a virtual machine that grew, and a big export
    pc.unowned = [(15.1, 14.85, 91.0)]
    minutes = {m for m in range(0, RECORDED_H * 60, 5)} | {m for m in range(0, 18)} | set(range(888, 908))
    minutes -= {m for m in minutes if 640 <= m < 690}  # the recorder was stopped for a while, so these samples are missing
    failed = {896, 897}                                 # Windows did not answer in time, so only the PC's totals are known
    for m in sorted(minutes, reverse=True):
        ft = pc.now - m * MINUTE - 20 * SECOND
        more = next((mb for start, end, mb in tight if end <= m / 60 < start), 0.0)

        def read():
            if m in failed:
                raise machine.ReadError("the process query took too long")
            return pc.reading(ft, more)
        with contextlib.suppress(machine.ReadError), _time(machine.ft_to_ms(ft)):
            collector.collect(con, read=read, read_sessions=lambda: pc.session_files(ft), uss_of=pc.uss, monitor_pid=pc.me,
                              read_totals=lambda: pc.totals(ft, more), notify=lambda title, text: None)


# How much of the day's work goes on in each hour, from 0 to 23.
DAY = (0.35, 0.3, 0.3, 0.3, 0.3, 0.35, 0.45, 0.6, 0.8, 0.95, 1, 1, 0.85, 0.95, 1, 1, 0.95, 0.85, 0.75, 0.7, 0.7, 0.65, 0.55, 0.45)
# (kind, key, label): (committed at work, processor at work), in MB and percent
STEADY = {
    ("browser", "chrome.exe", "Google Chrome"): (3_900, 2.6), ("browser", "msedge.exe", "Microsoft Edge"): (1_250, 0.5),
    ("claude-desktop", "", "Claude desktop app"): (1_380, 1.2), ("program", "code.exe", "code.exe"): (2_300, 1.7),
    ("program", "chatgpt.exe", "chatgpt.exe"): (900, 0.5), ("program", "vmmem", "vmmem"): (2_100, 0.9),
    ("program", "outlook.exe", "outlook.exe"): (600, 0.2), ("program", "slack.exe", "slack.exe"): (690, 0.2), ("small", "", "Small programs"): (2_700, 1.6),
}
PAST = (  # sessions that ended before the last day: title, folder, highest memory, days ago it started and ended
    ("Move the shop to the new server", "storefront\\api", 6_240, 88, 81), ("Collect the field notes", "field-guide\\app", 1_420, 85, 84),
    ("Rebuild the image gallery", "storefront\\web", 3_870, 79, 74), ("Test the sensor batteries", "garden-sensor", 980, 76, 70),
    ("Translate the help pages", "field-guide\\docs", 2_150, 71, 66), ("Find the slow query", "storefront\\api", 4_480, 63, 60),
    ("Plan the spring workshop", "workshop", 760, 62, 55), ("Write the setup guide", "tools", 1_130, 57, 54),
    ("Upgrade the page framework", "storefront\\web", 5_310, 50, 44), ("Sort the photo archive", "field-guide\\app", 2_020, 46, 41),
    ("Check every invoice", "back-office", 1_640, 39, 36), ("Convert the old database", "storefront\\api", 7_120, 33, 28),
    ("Redraw the map tiles", "field-guide\\app", 3_300, 27, 23), ("Try a new form layout", "storefront\\web", 1_890, 21, 17),
    ("Prepare the winter sale", "storefront\\web", 4_050, 15, 9), ("Read the sensor manual", "garden-sensor", 690, 12, 8),
    ("Fix the broken links", "field-guide\\docs", 1_260, 7, 3), ("Sum up the user survey", "workshop", 1_510, 5, 2),
)


def _owner(con, kind, key, label, first, last, detail=None):
    return con.execute("INSERT INTO owner (kind, key, label, detail, first_seen_ms, last_seen_ms, last_big_ms) VALUES (?,?,?,?,?,?,?) RETURNING id",
                       (kind, key, label, detail, first, last, last if kind == "program" else None)).fetchone()[0]


def _older(con, pc):
    """One sample for each hour, written as the recorder would have. Most of them are then rolled up by the tool."""
    rnd, end = random.Random(7), pc.at_ms - RECORDED_H * store.HOUR_MS
    start = (pc.at_ms - DAYS * store.DAY_MS) // store.HOUR_MS * store.HOUR_MS
    steady = {_owner(con, *who, start, end): what for who, what in STEADY.items()}
    codex = _owner(con, "codex", "880-1", "Codex", start, end, "codex-app.exe")
    leftover = _owner(con, "leftover", "884-1", "node.exe  @modelcontextprotocol/server-memory", start, end, "mcp-server")
    past = []
    for i, (title, folder, peak, since, until) in enumerate(PAST):
        sid, first, last = _id(rnd), pc.at_ms - since * store.DAY_MS, pc.at_ms - until * store.DAY_MS
        past.append((_owner(con, "session", sid, title, first, last), peak, first, last))
        con.execute("INSERT INTO session VALUES (?,?,?,?,?,?,?,?,?,?)", (
            sid, 2000 + i, 1, title, WORK + "\\" + folder, "claude-desktop", "idle", last, first, last))
    drawn = list(steady)[:2]  # the browsers also use the graphics card
    samples, parts = [], []
    for run, ts in enumerate(range(start + store.HOUR_MS, end, store.HOUR_MS), 1):
        days = (pc.at_ms - ts) / store.DAY_MS
        hour = ts // store.HOUR_MS % 24
        if ts // store.DAY_MS % 7 in (2, 3) and hour in (1, 2, 3, 4, 5, 6) or 47.2 < days < 49.5:
            continue  # the PC was off
        work = DAY[hour] * rnd.uniform(0.85, 1.1)
        rows = [(o, mb * (0.55 + 0.45 * work), cpu * work) for o, (mb, cpu) in steady.items()]
        # Codex and the leftovers pile up until the PC is started again, about every twelve days.
        piled = (92 - days) % 12.5 / 12.5
        rows += [(codex, 500 + 7_400 * piled, 0.6 + 2.2 * work), (leftover, 120 + 1_900 * piled, 0.1)]
        for o, peak, first, last in past:
            if first <= ts < last:
                rows.append((o, peak * (0.3 + 0.7 * (ts - first) / (last - first)) * rnd.uniform(0.94, 1), 3.4 * work * rnd.uniform(0.2, 1)))
        busy = 71 if 28.05 < days < 28.4 or 60.02 < days < 60.4 or 9.0 < days < 9.3 else 0
        cpu, limit = sum(c for _, _, c in rows) + 1.4 + busy * rnd.uniform(0.85, 1), OLD_LIMIT_MB if days > 38 else LIMIT_MB
        used = sum(mb for _, mb, _ in rows) + NO_PROCESS_MB
        samples.append((ts, run, store.HOUR_MS, store.HOUR_MS, RAM_MB, min(0.97 * RAM_MB, used * 0.8), limit, min(limit, used), NO_PROCESS_MB, cpu,
                        1.4 + busy * 0.2, 2.5 * work, 900.0, 260 + len(rows), 1_900))
        parts += [(ts, o, 4, mb * 0.8, mb, mb * 0.6 if o not in steady else None, 0 if o not in steady else None, c + (busy * 0.8 if i == len(rows) - 1 else 0),
                   2.4 * work if o in drawn else 0.0, 380.0 if o in drawn else 0.0) for i, (o, mb, c) in enumerate(rows)]
    with store.transaction(con):
        con.executemany("INSERT INTO sample VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", samples)
        con.executemany("INSERT INTO owner_sample VALUES (?,?,?,?,?,?,?,?,?,?)", parts)
    # The recorder has kept these figures for 40 days only, so the longest period begins without them.
    of_codex = [(ts, origin, procs, copies, mb, c) for ts, o, _, _, mb_all, *_, c_all, _, _ in parts if o == codex and pc.at_ms - ts < 40 * store.DAY_MS
                for origin, procs, copies, mb, c in (("desktop", 40, 18, mb_all + 1_100, c_all), ("claude", 5, 2, 260.0, 0.2), ("standalone", 0, 0, 0.0, 0.0),
                                                     ("unknown", 9, 3, 0.12 * mb_all, 0.1))]
    with store.transaction(con):
        con.executemany("INSERT INTO origin_sample VALUES (?,?,?,?,?,?)", of_codex)
    for days, minutes, why, cpu, ram, main in ((28.2, 95, ["cpu"], 99.0, 78.0, 11), (60.1, 42, ["cpu", "ram"], 97.0, 97.0, 5), (9.2, 24, ["ram"], 71.0, 98.0, 14)):
        at = int(pc.at_ms - days * store.DAY_MS)
        state = {"start_ms": at, "end_ms": at + minutes * 60_000, "why": why, "cpu": cpu, "ram": ram}
        store.save_slowdown(con, state)
        store.add_causes(con, state["id"], minutes * 60_000, 6.0, [(past[main][0], "node.exe", "import-orders.js", 58.0, 21.0),
                                                                   (past[main][0], "postgres.exe", "", 14.0, 30.0), (codex, "node.exe", "", 5.0, 8.0)])
        store.end_slowdown(con, state)
    store.roll_up(con, pc.at_ms, KEEPS_DAYS)


def _log(con, pc):
    """What was done with the tool, and what the recorder noticed. The last day adds its own."""
    def at(days):
        return int(pc.at_ms - days * store.DAY_MS)
    session = con.execute("SELECT key FROM owner WHERE label = 'Fix the broken links'").fetchone()[0]
    for days, kind, detail in ((64, "clock-moved-back", "3600 s"), (52, "titles-not-scrubbed", "the database was in use, or the disk is nearly full"),
                               (31, "session-fields-new", "contextUsage"), (30.5, "session-fields-missing", "statusUpdatedAt"),
                               (30.1, "session-fields-missing", "none"), (26, "slow-reading", "TimeoutError"), (24, "summary-failed", "KeyError"), (20, "samples-missed", "34 min without a sample while the PC was awake"),
                               (9.2, "memory-warning", "Memory is 86% committed. 41 of 48 GB in use. Largest: 9 Claude sessions 14.2 GB, Codex 7.7 GB."),
                               (9.2, "warning-not-shown", "Windows is set not to show notifications.")):
        store.add_event(con, at(days), kind, detail)
    for key, value, days in (("slow_cpu_pct", 85, 40), ("idle_hours", 12, 12)):
        with _time(at(days)):
            store.change_setting(con, key, value)
    with _time(at(53)):
        store.forget_titles(con, at(69), days=16)
    with _time(at(2.1)):
        for word in NEVER_STOP:
            store.add_never_stop(con, word)
    for days, target, outcome, more in (
            (6.1, ("program", "excel.exe"), "cancelled", {"name": "excel.exe"}),
            (4.4, ("codex", "880-1"), "partly stopped", {"name": "codex.exe", "pids": [880, 884], "would_free": 3_120.0,
                                                         "detail": "Accepted: codex; node.exe has not exited yet"}),
            (2.9, ("session", session), "stopped", {"name": "claude.exe", "pids": [2016], "would_free": 912.0}),
            (1.6, ("program", "spotify.exe"), "stopped", {"name": "spotify.exe", "pids": [5120], "would_free": 288.0, "detail": "Accepted: unsaved"}),
            (0.9, ("process", "7300-1"), "stopped", {"name": "chrome-headless-shell.exe", "pids": [7300, 7304], "would_free": 341.0}),
            (0.35, ("claude-desktop", ""), "refused", {"name": "claude.exe", "problems": [stop.LIMITS["never-stop-below"]]}),
            (0.12, ("leftover", "884-1"), "stopped", {"name": "node.exe", "pids": [884], "would_free": 48.0}),
            (45, ("process", "7412-1"), "started", {"name": "node.exe", "pids": [7412], "would_free": 61.0})):
        with _time(at(days)):
            stop.log(con, target, outcome, **more)


# ---------- the tool on this PC ----------

def monitor(pc, connect, present=None):
    """The real answers of the tool about the sample PC. Nothing can be stopped with it.

    present: gives the FILETIME of now. Without it, time stands still, and the same question has the same answer.
    """
    count = iter(range(1, 1 << 30))
    now = present or (lambda: pc.now)
    m = screen.Monitor(connect=connect, read=lambda: pc.reading(now()), read_sessions=lambda: pc.session_files(now()), me=pc.me, only=set(),
                       uss_of=pc.uss, new_id=lambda: "%016x" % next(count), read_jobs=pc.codex_jobs, files=files(), own_files=lambda: dict(OWN_FILES))
    m.clock = lambda: machine.ft_to_ms(now())
    m.recording = pc.recorder(present is not None)
    return m
