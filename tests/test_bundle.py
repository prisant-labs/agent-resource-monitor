"""The Python folder that the installed app brings. Nothing is downloaded here: the packages are made up."""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from agent_resource_monitor import __main__ as cli
from agent_resource_monitor import __version__, paths, store

from .test_shell import task

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("bundle", ROOT / "scripts" / "bundle.py")
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)

FILES = {  # a few files of each package, wanted and not
    "python": ("python.exe", "pythonw.exe", "python314.dll", "python314.zip", "python314._pth", "LICENSE.txt"),
    "psutil": ("psutil/__init__.py", "psutil/_psutil_windows.pyd", "psutil-7.2.2.dist-info/LICENSE", "psutil-7.2.2.dist-info/METADATA"),
    "pywin32": ("win32/win32pdh.pyd", "win32/win32security.pyd", "win32/win32api.pyd", "pywin32_system32/pywintypes314.dll", "pywin32_system32/pythoncom314.dll",
                "win32/License.txt", "win32com/License.txt", "pythonwin/Pythonwin.exe", "PyWin32.chm", "pywin32.pth", "win32/Demos/win32pdh.pyd"),
}


def package(names):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as file:
        for name in names:
            file.writestr(name, "of " + name)
    return out.getvalue()


class Folder(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.to, self.stored = Path(folder.name) / "out", Path(folder.name) / "parts"
        self.data, self.asked = {n: package(f) for n, f in FILES.items()}, []
        self.parts = {n: {**B.PARTS[n], "sha256": hashlib.sha256(d).hexdigest()} for n, d in self.data.items()}
        for name, new in (("PARTS", self.parts), ("compile_all", lambda folder: None)):
            change = mock.patch.object(B, name, new)
            change.start()
            self.addCleanup(change.stop)

    def load(self, url):
        self.asked.append(url)
        return next(self.data[n] for n, p in self.parts.items() if p["url"] == url)

    def build(self, **kw):
        with mock.patch.object(B, "fetch", lambda name, stored, offline, real=B.fetch: real(name, stored, offline, self.load)):
            B.build(self.to, stored=self.stored, **kw)
        return {f.relative_to(self.to).as_posix() for f in self.to.rglob("*") if f.is_file()}

    def test_what_is_in_it(self):
        files = self.build()
        self.assertEqual({f for f in files if not f.startswith("app/")}, {
            "python/python.exe", "python/pythonw.exe", "python/python314.dll", "python/python314.zip", "python/python314._pth", "python/pywintypes314.dll",
            "python/Lib/site-packages/psutil/__init__.py", "python/Lib/site-packages/psutil/_psutil_windows.pyd",
            "python/Lib/site-packages/win32pdh.pyd", "python/Lib/site-packages/win32security.pyd",
            "licenses/Python.txt", "licenses/psutil.txt", "licenses/pywin32.txt", "licenses/Agent Resource Monitor.txt"})
        package = {f.relative_to(ROOT).as_posix() for f in (ROOT / "agent_resource_monitor").rglob("*") if f.is_file() and "__pycache__" not in f.parts}
        self.assertEqual({f.removeprefix("app/") for f in files if f.startswith("app/")}, package | {"install.json"})
        self.assertEqual((self.to / "python/Lib/site-packages/win32pdh.pyd").read_text(), "of win32/win32pdh.pyd", "and not the one of the examples")

    def test_the_search_path_has_exactly_these_lines(self):
        self.build()
        # With `import site`, or with another folder, Python would also take modules from elsewhere on the PC.
        self.assertEqual((self.to / "python/python314._pth").read_bytes(), b"python314.zip\n.\nLib\\site-packages\n..\\app\n")

    def test_the_package_finds_its_app(self):
        for copy, program in (("installed", "agent-resource-monitor.exe"), ("test", "agent-resource-monitor-test.exe")):
            self.to = self.to.parent / copy
            self.build(copy=copy)
            place = str(self.to / "app" / "agent_resource_monitor")
            self.assertEqual(paths.shell_exe(place), os.path.realpath(self.to / program).lower())
            words = paths.installed(place)
            self.assertEqual(([words["task"]], words["version"]), (task(copy), __version__))

    def test_a_wrong_checksum_stops_it(self):
        self.parts["psutil"]["sha256"] = "0" * 64
        with self.assertRaisesRegex(SystemExit, "checksum"):
            self.build()
        self.assertFalse(self.to.exists(), "there is no half folder")
        self.assertFalse((self.stored / self.parts["psutil"]["url"].rsplit("/", 1)[1]).exists(), "it is not kept")

    def test_a_stored_package_is_checked_again(self):
        self.build()
        self.assertEqual(len(self.asked), 3)
        self.to = self.to.parent / "second"
        self.build(offline=True)
        self.assertEqual(len(self.asked), 3, "nothing is downloaded twice")
        file = self.stored / self.parts["pywin32"]["url"].rsplit("/", 1)[1]
        file.write_bytes(file.read_bytes() + b"x")
        self.to = self.to.parent / "third"
        with self.assertRaisesRegex(SystemExit, "checksum"):
            self.build(offline=True)

    def test_offline_downloads_nothing(self):
        with self.assertRaisesRegex(SystemExit, "missing"):
            self.build(offline=True)
        self.assertEqual(self.asked, [])

    def test_a_package_that_changed_its_form_stops_it(self):
        for name, files in (("pywin32", ("win32/win32pdh.pyd", "win32/License.txt")), ("psutil", (*FILES["psutil"], "psutil/../../../../x.py"))):
            with self.subTest(name):
                self.data = {n: package(f) for n, f in FILES.items()} | {name: package(files)}
                self.parts[name]["sha256"] = hashlib.sha256(self.data[name]).hexdigest()
                self.stored, self.to = self.stored.parent / (name + "-parts"), self.to.parent / name
                with self.assertRaises(SystemExit):
                    self.build()
        self.assertEqual([f.name for f in self.to.parent.rglob("x.py")], [])

    def test_a_folder_with_something_in_it_stays(self):
        self.to.mkdir()
        (self.to / "mine.txt").write_text("x")
        with self.assertRaisesRegex(SystemExit, "not empty"):
            self.build()
        self.assertEqual([f.name for f in self.to.iterdir()], ["mine.txt"])

    def test_the_size_has_a_limit(self):
        self.build()
        for limit, fits in ((B.LIMIT_MB, True), (B.APP_MB, False)):
            with mock.patch.object(B, "LIMIT_MB", limit), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(B.size(self.to), fits)


class Parts(unittest.TestCase):

    def test_each_comes_from_its_own_place_with_a_checksum(self):
        for name, start in (("python", "https://www.python.org/ftp/python/3.14."), ("psutil", "https://files.pythonhosted.org/packages/"), ("pywin32", "https://files.pythonhosted.org/packages/")):
            part = B.PARTS[name]
            self.assertTrue(part["url"].startswith(start), name)
            self.assertIn(part["version"], part["url"])
            self.assertRegex(part["sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(set(B.PARTS), set(B.TAKEN))


class CommandLine(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        keep = mock.patch.dict(os.environ, {paths.ENV_HOME: str(self.folder / "usual")})
        keep.start()
        self.addCleanup(keep.stop)

    def run_it(self, *words):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(list(words)), 0)
        return out.getvalue()

    def test_the_history_of_one_run_can_be_elsewhere(self):
        self.run_it("--home", str(self.folder / "other"), "settings", "warn_commit_pct", "100")
        self.assertEqual([f.name for f in self.folder.iterdir()], ["other"], "the usual folder was not touched")
        with contextlib.closing(store.connect(self.folder / "other" / "monitor.db")) as con:
            self.assertEqual(store.settings(con)["warn_commit_pct"], 100)
        for empty in ("", " "):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                cli.main(["--home", empty, "status"])

    def test_the_form_of_the_history_is_shown_and_never_changed(self):
        self.assertEqual(json.loads(self.run_it("history-form")), {"history": None, "known": store.SCHEMA_VERSION})
        self.assertEqual(list(self.folder.iterdir()), [], "asking makes no history")
        for form in (1, store.SCHEMA_VERSION + 5):  # one that every other command would upgrade, and one that it would refuse
            home = self.folder / ("form %d #%%" % form)
            home.mkdir()
            with contextlib.closing(store.sqlite3.connect(home / "monitor.db")) as con:
                con.execute("PRAGMA journal_mode = WAL")
                con.execute("PRAGMA user_version = %d" % form)
            before = (home / "monitor.db").read_bytes()
            self.assertEqual(json.loads(self.run_it("--home", str(home), "history-form")), {"history": form, "known": store.SCHEMA_VERSION})
            self.assertEqual((home / "monitor.db").read_bytes(), before)

    def test_it_sees_a_form_that_is_not_in_the_file_yet(self):
        path = self.folder / "usual" / "monitor.db"
        with contextlib.closing(store.connect(path)) as con:  # SQLite keeps the last changes beside the file while it is in use
            con.execute("PRAGMA user_version = 77")
            self.assertEqual(json.loads(self.run_it("history-form"))["history"], 77)


@unittest.skipUnless(sys.platform == "win32", "needs PowerShell")
class TaskScript(unittest.TestCase):
    """scripts/register-task.ps1, with the commands that would change this PC replaced. No task is looked at or changed."""

    FAKES = """
$ErrorActionPreference = 'Stop'
function Get-ScheduledTask { param($TaskName, $ErrorAction) if ($env:FAKE_RUNS) { [pscustomobject]@{ Actions = @([pscustomobject]@{ Execute = $env:FAKE_RUNS }) } } }
function New-ScheduledTaskAction { param($Execute, $Argument, $WorkingDirectory) @{ Execute = $Execute; Argument = $Argument; Folder = $WorkingDirectory } }
function New-ScheduledTaskTrigger { 1 }
function New-ScheduledTaskSettingsSet { 1 }
function Register-ScheduledTask { param($TaskName, $Action, $Trigger, $Settings, [switch]$Force, $Description) Write-Host ('REGISTERED ' + (@{ Name = $TaskName; Action = $Action } | ConvertTo-Json -Compress)) }
function Unregister-ScheduledTask { param($TaskName, $Confirm) Write-Host "REMOVED $TaskName" }
"""

    INSTALLED = (Path(sys.executable).parent.parent / "app" / "install.json").is_file()  # CI runs these tests with the bundled Python too

    def run_it(self, words, runs=""):
        command = self.FAKES + "& '%s' %s" % (ROOT / "scripts" / "register-task.ps1", words)
        done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", command], capture_output=True, text=True,
                              errors="replace", timeout=60, env={**os.environ, "FAKE_RUNS": runs})
        found = [json.loads(line.removeprefix("REGISTERED ")) for line in done.stdout.splitlines() if line.startswith("REGISTERED ")]
        return found[0] if found else None, done.stdout + done.stderr

    def test_what_it_registers(self):
        bare = "-B " if self.INSTALLED else ""  # an installed copy writes nothing into its own folder
        with tempfile.TemporaryDirectory() as folder:
            usual, said = self.run_it("-Python '%s'" % sys.executable)
            self.assertIsNotNone(usual, said)
            self.assertEqual((usual["Name"], usual["Action"]["Argument"]), ("AgentResourceMonitor-Collector", bare + "-m agent_resource_monitor collect --if-due"))
            self.assertEqual(Path(usual["Action"]["Folder"]), Path(sys.executable).parent.parent if self.INSTALLED else ROOT)
            test, said = self.run_it("-Python '%s' -Name AgentResourceMonitor-Test -HistoryFolder '%s\\a b\\'" % (sys.executable, folder))
            self.assertIsNotNone(test, said)
            self.assertEqual((test["Name"], test["Action"]["Argument"]), ("AgentResourceMonitor-Test", bare + '-m agent_resource_monitor --home "%s\\a b" collect --if-due' % folder))

    def test_it_leaves_the_task_of_an_installed_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "app").mkdir()
            (Path(folder) / "app" / "install.json").write_text("{}")
            installed = folder + "\\python\\pythonw.exe"
            for runs, more, may in ((installed, "", False), ('"%s"' % installed, "", False), (installed, " -TakeOver", True), (sys.executable, "", not self.INSTALLED), ("pythonw.exe", "", True)):
                found, said = self.run_it("-Python '%s'%s" % (sys.executable, more), runs)
                self.assertEqual(found is not None, may, (runs, more, said))
                self.assertEqual("TakeOver" in said, not may, said)

    def test_it_removes_the_named_task_only(self):
        self.assertIn("REMOVED AgentResourceMonitor-Test", self.run_it("-Unregister -Name AgentResourceMonitor-Test")[1])
        self.assertNotIn("REMOVED", self.run_it("-Unregister -Name 'Agent*'")[1])


if __name__ == "__main__":
    unittest.main()
