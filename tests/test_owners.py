import ctypes
import random
import unittest
from ctypes import wintypes
from unittest import mock

from agent_resource_monitor import origins, stop
from agent_resource_monitor import owners as O

from .helpers import HEADLESS, HOUR, INSTALLED, MCP, NOW, SECOND, SESSION_CMD, SHELL_EXE, app, proc, session, table

APP = proc(200, 100, "claude.exe", 9, exe="C:\\Program Files\\WindowsApps\\Claude_1\\claude.exe")


def assign(rows, files=(), **kw):
    found, stale = O.assign(table(*rows), list(files), NOW, **kw)
    return {(o["kind"], o["key"]): o for o in found}, stale


def pids_by_owner(rows, files=()):
    return {k: sorted(o["pids"]) for k, o in assign(rows, files)[0].items()}


def of_kind(found, kind):
    return [o for (k, _), o in found.items() if k == kind]


class Sessions(unittest.TestCase):

    def test_a_session_owns_its_whole_tree(self):
        root = proc(301, 100, "claude.exe", cmd=SESSION_CMD)
        found, stale = assign([root, proc(302, 301, "cmd.exe"), proc(303, 302, "node.exe", cmd=MCP)], [session(root)])
        self.assertEqual(sorted(found["session", "s1"]["pids"]), [301, 302, 303])
        self.assertEqual(stale, 0)

    def test_a_file_whose_process_exited_or_was_replaced_is_stale(self):
        old = proc(301, 100, "claude.exe", 9)
        reused = proc(302, 100, "notepad.exe", 1)
        found, stale = assign([reused], [session(old), session({**reused, "start": reused["start"] - HOUR}, "s2")])
        self.assertEqual((of_kind(found, "session"), stale), ([], 2))

    def test_start_time_may_differ_by_a_millisecond_and_no_more(self):
        root = proc(301, 100, "claude.exe")
        for shift, count in ((10_000, 1), (10_001, 0)):
            found, _ = assign([root], [session({**root, "start": root["start"] + shift})])
            self.assertEqual(len(of_kind(found, "session")), count, shift)

    def test_a_nested_session_keeps_its_own_processes_in_any_file_order(self):
        outer, inner = proc(301, 100, "claude.exe"), proc(310, 302, "claude.exe", 2)
        rows = [outer, proc(302, 301, "bash.exe"), inner, proc(311, 310, "node.exe", 2)]
        files = [session(outer, "outer"), session(inner, "inner")]
        for order in (files, files[::-1]):
            found, _ = assign(rows, order)
            self.assertEqual(sorted(found["session", "outer"]["pids"]), [301, 302])
            self.assertEqual(sorted(found["session", "inner"]["pids"]), [310, 311])

    def test_one_session_id_live_twice_is_one_owner_described_by_the_newer_process(self):
        a, b = proc(301, 100, "claude.exe", 9), proc(310, 100, "claude.exe", 1)
        found, _ = assign([a, b], [session(a, title="old"), session(b, title="new")])
        self.assertEqual(sorted(found["session", "s1"]["pids"]), [301, 310])
        self.assertEqual(found["session", "s1"]["session"]["pid"], 310)

    def test_a_session_process_with_no_file_is_still_a_session(self):
        found, _ = assign([proc(301, 100, "claude.exe", cmd=SESSION_CMD)])
        self.assertEqual(of_kind(found, "session")[0]["detail"], "no-file")

    def test_a_session_under_an_orphaned_shell_is_not_a_leftover(self):
        root = proc(301, 300, "claude.exe")
        found, _ = assign([proc(300, 999, "bash.exe", 10), root], [session(root)])
        self.assertEqual(of_kind(found, "leftover"), [])


class Leftovers(unittest.TestCase):

    def kinds(self, rows, **kw):
        return sorted(o["detail"] for o in of_kind(assign(rows, **kw)[0], "leftover"))

    def test_each_kind_is_recognised(self):
        self.assertEqual(self.kinds([proc(200, 999, "msedge.exe", cmd=HEADLESS)]), ["headless-browser"])
        self.assertEqual(self.kinds([proc(200, 999, "node.exe", cmd=MCP)]), ["mcp-server"])
        self.assertEqual(self.kinds([proc(200, 999, "python.exe", cmd="python serve.py")]), ["dev-tool"])
        self.assertEqual(self.kinds([proc(200, 999, "conhost.exe")]), ["shell"])
        self.assertEqual(self.kinds([proc(200, 999, "node.exe", cmd="node broker.mjs"), proc(201, 200, "bash.exe"),
                                     proc(202, 201, "codex.exe", cmd="codex.exe app-server")]), ["codex-runtime"])
        self.assertEqual(self.kinds([proc(200, 999, "codex.exe", cmd="codex.exe app-server")]), ["codex-runtime"])
        self.assertEqual(self.kinds([proc(200, 999, "codex.exe", cmd="codex.exe")]), [])

    def test_headless_children_go_with_the_root_and_not_with_the_real_browser(self):
        found, _ = assign([proc(200, 999, "msedge.exe", cmd=HEADLESS),
                           proc(201, 200, "msedge.exe", cmd="msedge.exe --type=renderer"),
                           proc(400, 100, "msedge.exe", cmd="msedge.exe")])
        self.assertEqual(sorted(of_kind(found, "leftover")[0]["pids"]), [200, 201])
        self.assertEqual(found["browser", "msedge.exe"]["pids"], [400])

    def test_ordinary_programs_with_an_exited_parent_are_not_leftovers(self):
        self.assertEqual(self.kinds([proc(300, 999, "msedge.exe", cmd="msedge.exe --no-startup-window"),
                                     proc(301, 999, "msedge.exe", cmd="msedge.exe --type=renderer --headless"),
                                     proc(310, 999, "snagiteditor.exe", 100)]), [])

    def test_a_living_parent_or_a_young_tree_is_not_a_leftover(self):
        self.assertEqual(self.kinds([proc(400, 100, "node.exe", cmd=MCP), proc(401, 999, "node.exe", 0.4, MCP)]), [])

    def test_a_reused_parent_number_counts_as_exited(self):
        self.assertEqual(self.kinds([proc(500, 100, "notepad.exe", 1), proc(501, 500, "node.exe", 9, MCP)]), ["mcp-server"])

    def test_the_monitor_owns_its_children_and_its_ancestors_are_not_leftovers(self):
        rows = [proc(600, 999, "bash.exe", 9), proc(601, 600, "python.exe", 0.01), proc(602, 601, "powershell.exe", 0.01)]
        found, _ = assign(rows, monitor_pid=601)
        self.assertEqual(sorted(found["monitor", ""]["pids"]), [601, 602])
        self.assertEqual(of_kind(found, "leftover"), [])


    def test_a_browser_that_the_screen_opened_is_not_the_monitor(self):
        rows = [proc(601, 100, "python.exe", 0.01), proc(602, 601, "chrome.exe", 0.01, "chrome.exe http://127.0.0.1"),
                proc(603, 602, "chrome.exe", 0.01, "chrome.exe --type=renderer"), proc(604, 601, "powershell.exe", 0.01)]
        found, _ = assign(rows, monitor_pid=601)
        self.assertEqual((sorted(found["monitor", ""]["pids"]), sorted(found["browser", "chrome.exe"]["pids"])), ([601, 604], [602, 603]))


class OtherOwners(unittest.TestCase):

    def test_codex_desktop_browser_and_programs(self):
        found, _ = assign([
            proc(700, 100, "chatgpt.exe"), proc(701, 700, "codex.exe"), proc(702, 701, "cmd.exe"), proc(703, 702, "codex.exe"),
            proc(710, 100, "claude.exe", exe="C:\\Program Files\\WindowsApps\\Claude_1\\claude.exe"),
            proc(711, 710, "claude.exe", cmd="claude.exe --type=gpu"), proc(720, 100, "firefox.exe")])
        self.assertEqual([sorted(o["pids"]) for o in of_kind(found, "codex")], [[701, 702, 703]])
        self.assertEqual(of_kind(found, "codex")[0]["detail"], "chatgpt.exe")
        self.assertEqual(sorted(found["claude-desktop", ""]["pids"]), [710, 711])
        self.assertIn(("browser", "firefox.exe"), found)
        self.assertIn(("program", "chatgpt.exe"), found)

    def test_every_process_has_exactly_one_owner_on_random_tables(self):
        names = ["claude.exe", "codex.exe", "node.exe", "msedge.exe", "bash.exe", "notepad.exe", "python.exe"]
        cmds = ["", SESSION_CMD, HEADLESS, MCP, "codex.exe app-server"]
        rng = random.Random(7)
        for _ in range(300):
            # Parents are random, so there are cycles, dead parents and children older than parents.
            rows = [proc(p, rng.randint(1, 40), rng.choice(names), rng.uniform(0, 9), rng.choice(cmds)) for p in range(5, 35)]
            files = [session(r, "s%d" % rng.randint(0, 3)) for r in rng.sample(rows, 4)]
            t = table(*rows)
            found, _ = O.assign(t, files, NOW, monitor_pid=rng.randint(5, 34))
            self.assertEqual(sorted(p for o in found for p in o["pids"]), sorted(set(t) - {0}))
            self.assertEqual(len({(o["kind"], o["key"]) for o in found}), len(found))


class Labels(unittest.TestCase):

    def test_names_of_packages_and_scripts(self):
        for cmd, want in (
            (MCP, "@modelcontextprotocol/server-memory"),
            ('cmd /d /s /c "npx -y @playwright/mcp@latest"', "@playwright/mcp"),
            ("node C:\\a\\node_modules\\vite\\bin\\vite.js --port 3000", "vite"),
            ("uvx --quiet my-mcp-server", "my-mcp-server"),
            ('"C:\\Program Files\\Python\\python.exe" E:\\x\\serve.py', "serve.py"),
            ("bash.exe", ""),
            ("uvx mcp-server-fetch@latest", "mcp-server-fetch"),
            ("uvx mcp-server-fetch==2025.1.1", "mcp-server-fetch"),
            ("cmd /c npx -y mcp-remote@latest https://h/sse", "mcp-remote"),
            ('bash -c "npx -y @playwright/mcp"', "@playwright/mcp"),
            ('"C:\\Program Files\\nodejs\\node.exe" "C:\\a b\\node_modules\\npm\\bin\\npx-cli.js" -y firecrawl-mcp', "firecrawl-mcp"),
            ("node --enable-source-maps server.js", "server.js"),
            ("python -m my_mcp", "my_mcp"),
        ):
            self.assertEqual(O.hint_from_cmdline(cmd), want, cmd)

    def test_nothing_that_could_be_a_secret_becomes_a_label(self):
        secret = "FAKE123SECRET"
        for cmd in ("tool.exe --token mcp_" + secret, "tool.exe --token=mcp_" + secret, "tool.exe MCP_KEY=" + secret,
                    "tool.exe postgres://u:p@%s/db" % secret, "tool.exe https://h/mcp?token=" + secret,
                    "tool.exe --password p@%s/db" % secret, "tool.exe -p @%s/db" % secret,
                    "tool.exe login mcp_a1b2c3d4e5f6a7b8c9%s" % secret,
                    'node x.js --header "Authorization: Bearer mcp%s"' % secret,
                    'node --header "Authorization: Bearer mcp%s' % secret,
                    'tool.exe --header="Authorization: Bearer mcp%s"' % secret,
                    'tool.exe --password "correct horse mcp-%s"' % secret,
                    'cmd /c npx -y tool --header "Authorization: Bearer mcp_%s"' % secret,
                    'cmd /d /s /c "npx -y tool ^"--header^" ^"Authorization: Bearer mcp_%s^""' % secret,
                    "bash -c \"tool --header 'Authorization: Bearer mcp_%s'\"" % secret,
                    'python -c "key = load( mcp%s )"' % secret, 'git commit -m "rotate mcp%s now"' % secret,
                    "tool.exe https://host/mcp-" + secret, "tool.exe DB=/srv/mcp-" + secret,
                    "tool.exe host/p?/mcp-" + secret, "tool.exe u:@host/mcp-" + secret):
            self.assertNotIn(secret, O.hint_from_cmdline(cmd), cmd)

    def test_a_headless_browser_label_has_nothing_from_its_command_line(self):
        found, _ = assign([proc(200, 999, "msedge.exe", cmd=HEADLESS + " http://localhost/tree?token=FAKE")])
        self.assertEqual(of_kind(found, "leftover")[0]["label"], "Microsoft Edge (headless)")

    def test_a_leftover_browser_with_a_window_is_not_called_headless(self):
        cmd = "chrome.exe --remote-debugging-port=1 --user-data-dir=C:\\Users\\x\\AppData\\Local\\Temp\\p"
        self.assertEqual(of_kind(assign([proc(200, 999, "chrome.exe", cmd=cmd)])[0], "leftover")[0]["label"], "Google Chrome (started by a script)")
        self.assertEqual(of_kind(assign([proc(200, 999, "chrome-headless-shell.exe")])[0], "leftover")[0]["label"], "chrome-headless-shell.exe (headless)")


class Order(unittest.TestCase):

    def test_a_session_started_by_the_desktop_app_is_a_session(self):
        s = proc(301, 200, "claude.exe")
        got = pids_by_owner([APP, s, proc(302, 301, "node.exe")], [session(s)])
        self.assertEqual((got["session", "s1"], got["claude-desktop", ""]), ([301, 302], [200]))

    def test_codex_started_by_the_desktop_app_is_codex(self):
        got = pids_by_owner([APP, proc(400, 200, "codex.exe")])
        self.assertEqual(got["claude-desktop", ""], [200])
        self.assertIn(400, [p for (k, _), v in got.items() if k == "codex" for p in v])


class Rejections(unittest.TestCase):

    def found(self, rows, files=(), **kw):
        out, _ = O.assign(table(*rows), list(files), NOW, **kw)
        return {(o["kind"], o["key"]): o for o in out}

    def kinds(self, rows):
        return sorted(o["kind"] for o in self.found(rows).values() if any(p in o["pids"] for p in [r["pid"] for r in rows]))

    def test_a_child_that_looks_slightly_older_keeps_its_parent(self):
        parent = proc(400, 100, "node.exe", start=NOW - HOUR)
        child = proc(401, 400, "node.exe", cmd=MCP, start=NOW - HOUR - SECOND // 2)
        self.assertIsNotNone(O.linked(table(parent, child), 401))

    def test_a_parent_number_reused_a_minute_later_is_not_the_parent(self):
        parent = proc(400, 100, "node.exe", start=NOW - HOUR)
        child = proc(401, 400, "node.exe", start=NOW - HOUR - 60 * SECOND)
        self.assertIsNone(O.linked(table(parent, child), 401))

    def test_only_a_real_session_command_is_a_session_without_a_file(self):
        for p in (proc(300, 100, "node.exe", cmd=SESSION_CMD),
                  proc(300, 100, "claude.exe", cmd="C:\\x\\claude-code\\2\\claude.exe mcp serve"),
                  proc(300, 100, "claude.exe", cmd="claude.exe --output-format stream-json")):
            self.assertEqual([k for k in self.found([p]) if k[0] == "session"], [], p["cmd"])

    def test_an_automated_browser_with_a_kept_profile_is_not_a_leftover(self):
        for cmd in ("chrome.exe --remote-debugging-port=1 --user-data-dir=C:\\Users\\x\\keep",
                    "chrome.exe --user-data-dir=C:\\Users\\x\\AppData\\Local\\Temp\\p"):
            self.assertEqual(self.kinds([proc(200, 999, "chrome.exe", cmd=cmd)]), ["browser"], cmd)

    def test_an_automated_browser_with_a_temp_profile_is(self):
        cmd = "chrome.exe --remote-debugging-port=1 --user-data-dir=C:\\Users\\x\\AppData\\Local\\Temp\\p"
        self.assertEqual(self.kinds([proc(200, 999, "chrome.exe", cmd=cmd)]), ["leftover"])

    def test_a_browser_that_a_script_runs_is_not_the_browser_of_a_person(self):
        temp = "chrome.exe --remote-debugging-port=1 --user-data-dir=C:\\Users\\x\\AppData\\Local\\Temp\\p"
        rows = [proc(200, 100, "chrome.exe", cmd="chrome.exe"), proc(201, 200, "chrome.exe", cmd="chrome.exe --type=renderer"),
                proc(300, 100, "node.exe"), proc(301, 300, "chrome.exe", cmd=HEADLESS), proc(302, 301, "chrome.exe", cmd="chrome.exe --type=renderer"),
                proc(303, 301, "notepad.exe"), proc(310, 300, "chrome.exe", cmd=temp),
                proc(320, 300, "chrome-headless-shell.exe"), proc(321, 320, "chrome-headless-shell.exe", cmd="x --type=gpu-process"),
                proc(330, 300, "firefox.exe", cmd="firefox.exe -no-remote -headless -profile C:\\t"), proc(331, 330, "firefox.exe", cmd="firefox.exe -contentproc 1"),
                proc(340, 100, "firefox.exe", cmd="firefox.exe"), proc(341, 340, "firefox.exe", cmd="firefox.exe -contentproc 1")]
        found = self.found([proc(100, 4, "explorer.exe"), *rows])
        self.assertEqual({k: sorted(o["pids"]) for k, o in found.items() if "browser" in k[0]}, {
            ("browser", "chrome.exe"): [200, 201], ("browser", "firefox.exe"): [340, 341],
            ("scripted-browser", "chrome.exe"): [301, 302, 310], ("scripted-browser", "chrome-headless-shell.exe"): [320, 321],
            ("scripted-browser", "firefox.exe"): [330, 331]})
        self.assertEqual(found["scripted-browser", "chrome.exe"]["label"], "Google Chrome, run by a script")
        self.assertEqual(found["program", "notepad.exe"]["pids"], [303])

    def test_a_scripted_browser_of_a_session_stays_with_the_session(self):
        root = proc(301, 100, "claude.exe", cmd=SESSION_CMD)
        found = pids_by_owner([proc(100, 4, "explorer.exe"), root, proc(302, 301, "chrome.exe", cmd=HEADLESS)], [session(root)])
        self.assertEqual(found["session", "s1"], [301, 302])

    def test_leftover_subkinds(self):
        def detail(rows):
            return [o["detail"] for o in self.found(rows).values() if o["kind"] == "leftover"]
        self.assertEqual(detail([proc(200, 999, "uvx.exe", cmd="uvx my-mcp-server")]), ["mcp-server"])
        self.assertEqual(detail([proc(200, 999, "bash.exe"), proc(201, 200, "codex.exe", cmd="codex.exe exec x")]), ["shell"])

    def test_leftover_at_31_minutes(self):
        self.assertEqual(self.kinds([proc(200, 999, "node.exe", 31 / 60)]), ["leftover"])

    def test_one_codex_owner_when_the_child_is_listed_first(self):
        found = self.found([proc(701, 702, "codex.exe", 1), proc(702, 100, "codex.exe", 2)])
        self.assertEqual([sorted(o["pids"]) for o in found.values() if o["kind"] == "codex"], [[701, 702]])

    def test_desktop_means_the_desktop_folders(self):
        cli_exe = proc(300, 100, "claude.exe", exe="C:\\Users\\x\\.local\\bin\\claude.exe")
        app = proc(301, 100, "claude.exe", exe="C:\\Users\\x\\AppData\\Local\\AnthropicClaude\\app\\claude.exe")
        found = self.found([cli_exe, app])
        self.assertEqual(found["claude-desktop", ""]["pids"], [301])


HOME = "C:\\Users\\x\\"
DRIVEN = "--enable-automation --remote-debugging-pipe"  # as Puppeteer starts a browser. Playwright sends the pipe only
GEMINI = HOME + ".gemini\\cli-browser-profile"
DEVTOOLS = HOME + ".cache\\chrome-devtools-mcp\\chrome-profile"
PLAYWRIGHT = HOME + "AppData\\Local\\ms-playwright-mcp\\mcp-chrome-0a1b2c3"


def browser(options="", folder=None, name="chrome.exe", after=""):
    """A row for the main process of a browser. after: what stands behind its options, such as an address."""
    profile = '"--user-data-dir=%s"' % folder if folder else ""
    return proc(200, 100, name, cmd=" ".join(w for w in ('"C:\\Program Files\\%s"' % name, options, profile, after) if w))


# Browsers that a script runs, and browsers of a person: {what it is: row}. Each of a person differs in one thing
# from one that a script runs, so a rule that forgets this thing makes a test fail.
SCRIPTED = {
    "Gemini CLI": browser(DRIVEN, GEMINI),
    "chrome-devtools-mcp": browser(DRIVEN, DEVTOOLS),
    "chrome-devtools-mcp with another Chrome": browser(DRIVEN, DEVTOOLS + "-canary"),
    "chrome-devtools-mcp from its command line": browser(DRIVEN, HOME + ".cache\\chrome-devtools-mcp-cli\\chrome-profile"),
    "Playwright MCP": browser("--remote-debugging-pipe", PLAYWRIGHT),
    "Playwright MCP before 1.61": browser("--remote-debugging-pipe", HOME + "AppData\\Local\\ms-playwright\\mcp-chrome-0a1b2c3"),
    "Playwright MCP with Edge": browser("--remote-debugging-pipe", HOME + "AppData\\Local\\ms-playwright-mcp\\mcp-msedge-beta-0a1b2c3", "msedge.exe"),
    "Playwright MCP with its own Chrome": browser("--remote-debugging-pipe", HOME + "AppData\\Local\\ms-playwright-mcp\\mcp-chrome-for-testing-0a1b2c3"),
    "--enable-automation alone": browser("--enable-automation --remote-debugging-port=0", GEMINI),
    "a folder with other slashes and capitals": browser(DRIVEN, "c:/users/X/.Gemini/CLI-browser-profile/"),
    "quotes around the folder only": browser(DRIVEN + ' --user-data-dir="%s"' % GEMINI),
    "a space in the folder": browser(DRIVEN, "C:\\Users\\x y\\.gemini\\cli-browser-profile"),
    "the last of two folders": browser(DRIVEN + " --user-data-dir=D:\\mine", GEMINI),
    "a page behind it": browser(DRIVEN, GEMINI, after="https://example.org/"),
    "headless": browser("--headless=new"),
    "headless with a folder of its own": browser("--headless=new", "D:\\mine"),
    "a temporary folder": browser("--remote-debugging-port=9222", HOME + "AppData\\Local\\Temp\\p"),
    "Chrome without a window": browser(name="chrome-headless-shell.exe"),
    "Firefox": browser("-headless", name="firefox.exe"), "Firefox with two dashes": browser("--headless", name="firefox.exe")}
PERSON = {
    "no options": browser(), "nothing is known": proc(200, 100, "chrome.exe"),
    "a port alone": browser("--remote-debugging-port=9222"),
    "a port and a folder of their own": browser("--remote-debugging-port=9222", "D:\\mine"),
    "a port and their default folder": browser("--remote-debugging-port=9222", HOME + "AppData\\Local\\Google\\Chrome\\User Data"),
    "a port and the folder of a tool": browser("--remote-debugging-port=9222", DEVTOOLS),
    "the folder of a tool alone": browser("", GEMINI),
    "a folder that no tool here uses": browser(DRIVEN, "D:\\mine"),
    "their default folder": browser(DRIVEN, HOME + "AppData\\Local\\Google\\Chrome\\User Data"),
    "no folder": browser(DRIVEN),
    "a name that begins like a known one": browser(DRIVEN, GEMINI + "-old"),
    "another that does": browser(DRIVEN, DEVTOOLS + "-of-mine"),
    "a third": browser(DRIVEN, PLAYWRIGHT + "4"),
    "a name that ends like a known one": browser(DRIVEN, HOME + "my.gemini\\cli-browser-profile"),
    "a folder inside a known one": browser(DRIVEN, GEMINI + "\\mine"),
    "a way out of a known one": browser(DRIVEN, GEMINI + "\\..\\mine"),
    "the first of two folders": browser(DRIVEN + " --user-data-dir=" + GEMINI, "D:\\mine"),
    "a browser of Playwright that is no profile": browser(DRIVEN, HOME + "AppData\\Local\\ms-playwright\\chromium-1200"),
    "a known folder in an address": browser(DRIVEN, "D:\\mine", after='"file:///C:/Users/x/?a=\\.gemini\\cli-browser-profile"'),
    "a known folder in a file name": browser(DRIVEN, "D:\\mine", after=GEMINI),
    "an option in an address": browser("", GEMINI, after='"https://example.org/?a= --remote-debugging-pipe"'),
    "the option for the folder in an address": browser(DRIVEN, after='"https://example.org/?a= --user-data-dir=%s"' % GEMINI),
    "an option in a file name": browser(after='"D:\\about --headless.html"'),
    "an option in a file that File Explorer opens": browser(after="--single-argument D:\\about --headless --user-data-dir=%s --enable-automation" % GEMINI),
    "an option after two dashes": browser("", GEMINI, after="-- --remote-debugging-pipe"),
    "a temporary folder in a file name": browser("--remote-debugging-port=9222", "D:\\mine", after=HOME + "AppData\\Local\\Temp\\report.html"),
    "a way out of a temporary folder": browser("--remote-debugging-port=9222", HOME + "AppData\\Local\\Temp\\..\\mine"),
    "a temporary folder alone": browser("", HOME + "AppData\\Local\\Temp\\p"),
    "a tab in a file name": browser(after='"D:\\about --type=renderer.html"'),
    "Vivaldi, which has no row for scripts": browser(DRIVEN, GEMINI, "vivaldi.exe"),
    "Firefox": browser(name="firefox.exe"), "Firefox with a file": browser("-osint -url", name="firefox.exe", after='"D:\\about -headless mode.html"'),
    "Firefox with a file about its parts": browser("-osint -url", name="firefox.exe", after='"D:\\about -contentproc.html"')}
PARTS = {"a tab": browser("--type=renderer", GEMINI), "a tab without a window": browser("--type=renderer --headless"),
         "a tab of Firefox": browser("-contentproc -headless", name="firefox.exe")}


class WhoRunsABrowser(unittest.TestCase):

    def rows(self, row, *more):
        """The rows of the list, by their processes, with this browser below a program that is running."""
        found = pids_by_owner([proc(150, 100, "node.exe"), dict(row, ppid=150), *more])
        return {pid: kind for (kind, _), pids in found.items() for pid in pids}

    def test_one_that_a_script_runs(self):
        for what, row in SCRIPTED.items():
            with self.subTest(what):
                self.assertEqual((O.is_scripted(row), O.is_own_app(row), self.rows(row)[200]), (True, False, "scripted-browser"))

    def test_one_of_a_person_never_counts_as_run_by_a_script(self):
        for what, row in PERSON.items():
            with self.subTest(what):
                self.assertEqual((O.is_scripted(row), O.is_own_app(row), self.rows(row)[200]), (False, True, "browser"))

    def test_a_part_of_a_browser_is_neither(self):
        for what, row in PARTS.items():
            with self.subTest(what):
                self.assertEqual((O.is_scripted(row), O.is_own_app(row)), (False, False))

    def test_never_both_in_any_browser(self):
        for name in sorted(O.CHROMIUM | O.BROWSERS.keys()):
            for main, table_ in ((True, SCRIPTED), (True, PERSON), (False, PARTS)):
                for what, row in table_.items():
                    with self.subTest(name + ": " + what):
                        row = dict(row, name=name)
                        self.assertFalse(O.is_scripted(row) and O.is_own_app(row))
                        if main and name in O.CHROMIUM:
                            self.assertTrue(O.is_scripted(row) or O.is_own_app(row), "a main process is one of the two")

    def test_what_a_session_ends_with_it(self):
        root, shell = proc(301, 100, "claude.exe", 5, cmd=SESSION_CMD), proc(302, 301, "bash.exe", 4)
        for what, row, stays in [(k, r, False) for k, r in SCRIPTED.items()] + [(k, r, True) for k, r in PERSON.items()]:
            with self.subTest(what):
                part = "x -contentproc" if row["name"] == "firefox.exe" else "x --type=renderer"
                procs = table(root, shell, proc(200, 9999, row["name"], 3, row["cmd"]), proc(201, 200, row["name"], 2, part))
                O.adopt(procs, {200: 302})  # only Git Bash knows who started it
                tree = O.tree_of(procs, O.children_map(procs), 301)
                self.assertEqual(sorted(tree), [301, 302] if stays else [200, 201, 301, 302])

    def test_one_that_was_left_behind(self):
        for what, row in SCRIPTED.items():
            if row["name"] in O.CHROMIUM:
                self.assertEqual(self.left(row), ["headless-browser"], what)
        for what, row in PERSON.items():
            self.assertEqual(self.left(row), [], what)
        self.assertEqual(of_kind(assign([dict(SCRIPTED["Gemini CLI"], ppid=999)])[0], "leftover")[0]["label"], "Google Chrome (started by a script)")

    def left(self, row):
        return [o["detail"] for o in of_kind(assign([dict(row, ppid=999)])[0], "leftover")]

    def test_one_of_a_person_below_one_that_a_script_runs(self):
        """A file that is opened out of the browser of a tool can start the browser of the person."""
        found = self.rows(SCRIPTED["Gemini CLI"], proc(201, 200, "chrome.exe", 2, "chrome.exe --type=renderer"), proc(210, 200, "chrome.exe", 1, "chrome.exe --single-argument D:\\a.html"),
                          proc(211, 210, "chrome.exe", 1, "chrome.exe --type=renderer"))
        self.assertEqual([found[p] for p in (200, 201, 210, 211)], ["scripted-browser", "scripted-browser", "browser", "browser"])

    def test_the_work_grows_in_step_with_the_number_of_browsers(self):
        """Counted by the command lines that are split, because time depends on how busy the PC is."""
        root, shell = proc(301, 100, "claude.exe", 9, cmd=SESSION_CMD), proc(302, 301, "bash.exe", 8)
        places = {"in a row of their own": (100, {}), "left behind": (9999, {}), "in a session": (302, {}), "in a session through Git Bash": (9999, {"bash": 302}), "in Codex": (303, {})}

        def splits(count, options, place):
            above, bash = places[place]
            rows = [root, shell, proc(303, 100, "codex.exe", 8), browser(), proc(201, 200, "chrome.exe", 5, "x --type=renderer")]
            for pid in range(1000, 1000 + 10 * count, 10):
                rows += [proc(pid, above, "chrome.exe", 5, browser(*options)["cmd"], **bash)] + [proc(pid + i, pid, "chrome.exe", 4, "x --type=renderer") for i in range(1, 9)]
            procs = table(*rows)
            with mock.patch.object(O, "arguments", side_effect=O.arguments) as split:
                owned = O.assign(procs, [session(root)], NOW)[0]
                assigned, now = split.call_count, stop.Now(procs, owned)
                for row in owned:  # what the page asks for each row
                    stop.identity(row, now)
                origins.find(procs, owned)
            return assigned, split.call_count - assigned
        for place in places:
            for options in (("--headless=new",), (DRIVEN, GEMINI)):
                with self.subTest(place + ": " + options[0]):
                    few, many = splits(10, options, place), splits(40, options, place)
                    self.assertGreater(sum(few), 10, "nothing was counted")
                    self.assertLessEqual(many[0], 4 * few[0], "the rows")
                    self.assertLessEqual(many[1], 4 * few[1], "the questions, and the part about Codex")

    def test_arguments_are_split_as_windows_does_it(self):
        split, free = ctypes.windll.shell32.CommandLineToArgvW, ctypes.windll.kernel32.LocalFree
        split.argtypes, split.restype, free.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)], ctypes.POINTER(wintypes.LPWSTR), [ctypes.c_void_p]
        rng, count = random.Random(5), ctypes.c_int()
        lines = [row["cmd"] for row in (*SCRIPTED.values(), *PERSON.values(), *PARTS.values()) if row["cmd"]]
        lines += [rng.choice(("a.exe ", '"C:\\a b\\c.exe" ')) + "".join(rng.choice('ab \t"\\-=') for _ in range(rng.randint(0, 14))) for _ in range(3000)]
        for cmd in lines:
            found = split(cmd.strip(), ctypes.byref(count))
            expected = [found[i] for i in range(1, count.value)]
            free(found)
            self.assertEqual(list(O.arguments(cmd)), expected, cmd)


class GitBash(unittest.TestCase):
    """Parents that only Git Bash's list knows."""

    ROOT = proc(301, 100, "claude.exe", 5, cmd=SESSION_CMD)
    SHELL = proc(302, 301, "bash.exe", 4)
    LOST = proc(303, 9999, "node.exe", 3, cmd="node watch.js")  # Windows names a parent that is gone

    def rows(self, claimed, *more):
        procs = table(*(dict(r) for r in (self.ROOT, self.SHELL, self.LOST, *more)))
        O.adopt(procs, claimed)
        return procs

    def owned(self, procs, **kw):
        return {(o["kind"], o["key"]): sorted(o["pids"]) for o in O.assign(procs, [session(self.ROOT)], NOW, **kw)[0]}

    def test_a_program_that_windows_lost_belongs_to_its_session(self):
        below = proc(304, 303, "esbuild.exe", 2)
        before = self.owned(self.rows({}, below))
        self.assertEqual((before["session", "s1"], [p for (k, _), p in before.items() if k == "leftover"]), ([301, 302], [[303, 304]]))
        after = self.rows({303: 302}, below)
        self.assertEqual(self.owned(after)["session", "s1"], [301, 302, 303, 304])
        self.assertNotIn("leftover", {k for k, _ in self.owned(after)})
        self.assertEqual((O.linked(after, 303)["pid"], O.ancestry(after, 304)), (302, {304, 303, 302, 301, 100}))

    def test_a_live_parent_of_windows_is_never_replaced(self):
        procs = self.rows({302: 100}, proc(305, 100, "bash.exe", 4.5))
        self.assertEqual((O.linked(procs, 302)["pid"], O.by_bash(procs, 302)), (301, False))
        O.adopt(procs, {302: 305})
        self.assertEqual(O.linked(procs, 302)["pid"], 301)

    def test_a_claim_that_cannot_be_right_is_left_out(self):
        for claimed, why in (({303: 777}, "the parent is not running"), ({777: 302}, "the child is not running"), ({303: 303}, "itself"),
                             ({303: 306}, "the parent is younger"), ({303: 307}, "it started at the same moment"), ({303: 308}, "nobody knows when it started")):
            procs = self.rows(claimed, proc(306, 301, "bash.exe", 1), proc(307, 301, "bash.exe", 3), proc(308, 301, "bash.exe", start=0))
            self.assertIsNone(O.linked(procs, 303), why)

    def test_a_circle_is_never_closed(self):
        # Windows takes 311 as the parent of 310 although it is half a second younger.
        old, young = proc(310, 311, "bash.exe", start=NOW - HOUR), proc(311, 9998, "bash.exe", start=NOW - HOUR + SECOND // 2)
        procs = self.rows({311: 310}, old, young)
        self.assertEqual((O.linked(procs, 310)["pid"], O.linked(procs, 311)), (311, None))
        self.assertEqual(O.subtree(O.children_map(procs), 311), [311, 310])

    def test_the_browser_of_a_person_keeps_its_own_row(self):
        app = "C:\\Program Files\\WindowsApps\\Claude_1\\claude.exe"
        rows = (proc(320, 9998, "chrome.exe", 2, cmd="chrome.exe https://x"), proc(321, 320, "chrome.exe", 2, cmd="chrome.exe --type=renderer"),
                proc(322, 303, "chrome.exe", 2, cmd="chrome.exe https://y"), proc(323, 9997, "claude.exe", 2, exe=app),
                proc(324, 9996, "chrome.exe", 2, cmd=HEADLESS), proc(325, 302, "chrome.exe", 2, cmd="chrome.exe https://z"))
        got = self.owned(self.rows({303: 302, 320: 302, 323: 302, 324: 302}, *rows))
        self.assertEqual(got["session", "s1"], [301, 302, 303, 324, 325], "one that a script runs belongs to it, and one that Windows ties to it as before")
        self.assertEqual((got["browser", "chrome.exe"], got["claude-desktop", ""]), ([320, 321, 322], [323]))

    def test_the_shell_of_an_open_window_is_no_leftover(self):
        window, shell = proc(330, 100, "mintty.exe", 6), proc(331, 9998, "bash.exe", 5)
        self.assertIn([331], [p for (k, _), p in self.owned(self.rows({}, window, shell)).items() if k == "leftover"])
        self.assertEqual(self.owned(self.rows({331: 330}, window, shell))["program", "bash.exe"], [331])


class Apps(unittest.TestCase):

    def test_every_owner_is_in_one_app(self):
        for kind, key, app in (("session", "s", "claude"), ("claude-desktop", "", "claude"), ("program", "claude.exe", "claude"), ("codex", "1-2", "codex"),
                               ("program", "codex-helper.exe", "codex"), ("program", "chatgpt.exe", "chatgpt"), ("browser", "msedge.exe", "browsers"), ("scripted-browser", "msedge.exe", "browsers"),
                               ("leftover", "1-2", "leftovers"), ("program", "msedgewebview2.exe", "other"), ("monitor", "", "other"), ("program", "not-codex.exe", "other")):
            self.assertEqual(O.app_of(kind, key), app, (kind, key))
            self.assertIn(app, O.APPS)


class TheInstalledApp(unittest.TestCase):
    """Which processes are the app of this installed copy, and so "This monitor". The numbers are those of the plan of the app."""

    APP = set(range(800, 809))  # everything of `app()`
    PYTHON = INSTALLED + "python\\python.exe"

    def rows(self, *rows, files=(), monitor_pid=801, shell=SHELL_EXE):
        found, _ = O.assign(table(*rows), list(files), NOW, monitor_pid=monitor_pid, shell=shell)
        keys = [(o["kind"], o["key"]) for o in found]
        self.assertEqual(len(set(keys)), len(keys), "there is one row of each kind and key")
        return {k: set(o["pids"]) for k, o in zip(keys, found)}

    def test_1_the_app_with_its_window(self):
        self.assertEqual(self.rows(*app()), {("monitor", ""): self.APP, ("program", "explorer.exe"): {100}, ("program", "system"): {4}})

    def test_2_the_app_alone(self):
        self.assertEqual(self.rows(app()[0])["monitor", ""], {800})

    def test_3_the_recorder_counts_itself_and_the_app_in_one_row(self):
        recorder = [proc(900, 7, "pythonw.exe", 0.001), proc(901, 900, "powershell.exe", 0.001)]
        self.assertEqual(self.rows(*app(), *recorder, monitor_pid=900)["monitor", ""], self.APP | {900, 901})

    def test_3b_the_page_shows_the_recorder_by_its_name(self):
        rows = self.rows(*app(), proc(900, 7, "pythonw.exe", 0.001, exe=INSTALLED + "python\\pythonw.exe"))
        self.assertEqual((rows["monitor", ""], rows["program", "pythonw.exe"]), (self.APP, {900}))

    def test_4_the_recorder_alone(self):
        self.assertEqual(self.rows(proc(900, 7, "pythonw.exe", 0.001), monitor_pid=900)["monitor", ""], {900})

    def test_5_and_6_a_screen_in_the_terminal_of_a_session(self):
        root = proc(301, 100, "claude.exe", cmd=SESSION_CMD)
        for shell, exe in ((None, "C:\\Python312\\python.exe"), (SHELL_EXE, self.PYTHON)):  # from a project folder, and the installed one
            rows = self.rows(root, proc(302, 301, "bash.exe"), proc(900, 302, "python.exe", 1, exe=exe), proc(901, 900, "powershell.exe", 0.001),
                             files=[session(root)], monitor_pid=900, shell=shell)
            self.assertEqual((rows["monitor", ""], rows["session", "s1"]), ({900, 901}, {301, 302}), exe)

    def test_6b_such_a_screen_beside_the_app(self):
        root = proc(301, 100, "claude.exe", cmd=SESSION_CMD)
        rows = self.rows(*app(), root, proc(302, 301, "bash.exe"), proc(900, 302, "python.exe", 1, exe=self.PYTHON), files=[session(root)], monitor_pid=900)
        self.assertEqual((rows["monitor", ""], rows["session", "s1"]), (self.APP | {900}, {301, 302}))

    def test_7_the_engine_of_another_program(self):
        other = [proc(700, 100, "widgets.exe"), proc(701, 700, "msedgewebview2.exe", cmd="msedgewebview2.exe --embedded-browser-webview=1"),
                 proc(702, 701, "msedgewebview2.exe", cmd="msedgewebview2.exe --type=renderer")]
        rows = self.rows(*app(), *other)
        self.assertEqual((rows["monitor", ""], rows["program", "msedgewebview2.exe"]), (self.APP, {701, 702}))

    def test_8_the_same_file_name_in_another_folder(self):
        for folder in ("C:\\Downloads\\", INSTALLED + "app\\", INSTALLED[:-1] + " 2\\"):
            rows = self.rows(*app(), proc(700, 100, "agent-resource-monitor.exe", exe=folder + "agent-resource-monitor.exe"))
            self.assertEqual((rows["monitor", ""], rows["program", "agent-resource-monitor.exe"]), (self.APP, {700}), folder)

    def test_9_the_test_copy(self):
        rows = self.rows(*app(), proc(700, 100, "agent-resource-monitor-test.exe", exe=INSTALLED + "agent-resource-monitor-test.exe"))
        self.assertEqual((rows["monitor", ""], rows["program", "agent-resource-monitor-test.exe"]), (self.APP, {700}))

    def test_10_and_11_the_browser_that_the_app_or_its_server_opened(self):
        for parent in (800, 801, 803):
            browser = [proc(700, parent, "chrome.exe", 1, "chrome.exe http://127.0.0.1"), proc(701, 700, "chrome.exe", 1, "chrome.exe --type=renderer")]
            rows = self.rows(*app(), *browser)
            self.assertEqual((rows["monitor", ""], rows["browser", "chrome.exe"]), (self.APP, {700, 701}), parent)

    def test_11b_a_default_browser_that_this_tool_does_not_know(self):
        """The app has File Explorer start it, see shell/src/browsers.rs. Started by the app itself it would lose its row."""
        browser = [proc(700, 100, "arc.exe", 1, "arc.exe http://127.0.0.1"), proc(701, 700, "arc.exe", 1, "arc.exe --type=renderer")]
        rows = self.rows(*app(), *browser)
        self.assertEqual((rows["monitor", ""], rows["program", "arc.exe"]), (self.APP, {700, 701}))
        browser[0]["ppid"] = 800
        self.assertEqual(self.rows(*app(), *browser)["monitor", ""], self.APP | {700, 701}, "the reason for the way through File Explorer")

    def test_12_file_explorer_of_the_server(self):
        self.assertEqual(self.rows(*app(), proc(810, 801, "explorer.exe", 1))["monitor", ""], self.APP | {810})

    def test_what_a_person_works_with_is_never_the_monitor(self):
        for top in (800, 801):
            for between in ("explorer.exe", "cmd.exe"):
                root = proc(820, 812, "claude.exe", 1, cmd=SESSION_CMD)
                below = [proc(810, top, between, 1), proc(812, 810, "windowsterminal.exe", 1), root, proc(821, 820, "node.exe", 1), proc(822, 810, "editor.exe", 1)]
                for files in ([session(root)], []):
                    for me in (801, 900):  # the page, and the recorder
                        rows = self.rows(*app(), *below, files=files, monitor_pid=me)
                        self.assertIn({820, 821}, rows.values(), (top, between, me))
                        inside = {810} if between == "explorer.exe" else {810, 812, 822}
                        self.assertEqual(rows["monitor", ""], self.APP | inside)

    def test_a_session_file_cannot_take_a_part_of_the_app(self):
        rows = {r["pid"]: r for r in app()}
        for pid in self.APP:
            for me in (801, 900):
                self.assertEqual(self.rows(*app(), files=[session(rows[pid], status="busy")], monitor_pid=me)["monitor", ""], self.APP, (pid, me))

    def test_13_the_letter_case_of_the_path(self):
        for shell in (SHELL_EXE, SHELL_EXE.upper(), INSTALLED + "agent-resource-monitor.exe"):
            self.assertEqual(self.rows(app()[0], monitor_pid=-1, shell=shell)["monitor", ""], {800}, shell)

    def test_14_an_unknown_path_is_not_the_app(self):
        hidden = [{**app()[0], "exe": ""}, *app()[1:]]
        for shell in (SHELL_EXE, "", None):
            rows = self.rows(*hidden, shell=shell)
            self.assertEqual((rows["monitor", ""], rows["program", "agent-resource-monitor.exe"]), ({801, 802}, {800}), shell)
            self.assertEqual(rows["program", "msedgewebview2.exe"], set(range(803, 809)))
            self.assertNotIn(("monitor", ""), self.rows(*hidden, monitor_pid=-1, shell=shell), "many programs have no path")

    def test_15_a_second_start_that_is_about_to_end(self):
        second = proc(700, 100, "agent-resource-monitor.exe", 0.001, exe=INSTALLED + "agent-resource-monitor.exe")
        self.assertEqual(self.rows(*app(), second)["monitor", ""], self.APP | {700})
        self.assertEqual(self.rows(*app(), {**second, "ppid": 800})["monitor", ""], self.APP | {700})

    def test_every_process_has_one_owner_on_random_tables_with_the_app(self):
        names, rng = ["claude.exe", "codex.exe", "node.exe", "msedge.exe", "bash.exe", "msedgewebview2.exe", "python.exe"], random.Random(11)
        for _ in range(200):
            rows = [proc(p, rng.randint(1, 40), rng.choice(names), rng.uniform(0, 9), rng.choice(["", SESSION_CMD, HEADLESS, MCP]),
                         exe=rng.choice(["", "", "C:\\x\\y.exe", SHELL_EXE])) for p in range(5, 35)]
            t, me = table(*rows), rng.randint(5, 40)
            found = self.rows(*rows, files=[session(r, "s%d" % r["pid"]) for r in rng.sample(rows, 3)], monitor_pid=me)
            self.assertEqual(sorted(p for pids in found.values() for p in pids), sorted(set(t) - {0}))
            self.assertLessEqual({p for p, r in t.items() if r["exe"] == SHELL_EXE} | {me} & set(t), found.get(("monitor", ""), set()))


if __name__ == "__main__":
    unittest.main()
