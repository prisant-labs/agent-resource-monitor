"""The Windows app in shell/: what its configuration allows, and that its test copy shares no name with it.

Nothing is built here, because that takes minutes and loads the PC. The tests in Rust are in shell/tests/, and the
job `shell` of CI runs them.
"""

import json
import re
import tomllib
import unittest
from pathlib import Path

from agent_resource_monitor import __version__

ROOT = Path(__file__).resolve().parent.parent
SHELL = ROOT / "shell"


def text(name):
    return (SHELL / name).read_text(encoding="utf-8")


def half(copy):
    """The part of names.rs that belongs to one copy."""
    return re.split(r'#\[cfg\((not\()?feature = "test-copy"\)?\)\]\nmod copy', text("src/names.rs"))[{"installed": 2, "test": 4}[copy]]


def task(copy):
    """The name of the scheduled task of one copy."""
    return re.findall(r'pub const TASK: &str = "(.+?)";', half(copy))


def word(name, copy):
    """What a constant of one copy is, as it is written there."""
    found, = re.findall(r"pub const %s: [^=]+ = (.+?);" % name, half(copy))
    return found


class Shell(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app, cls.test = json.loads(text("tauri.conf.json")), json.loads(text("tauri.test.conf.json"))
        cls.cargo = tomllib.loads(text("Cargo.toml"))

    def test_the_page_can_call_nothing(self):
        # Tauri refuses every call of a page, unless a capability names its address. It also takes files from a folder.
        self.assertEqual(self.app["app"]["security"]["capabilities"], [])
        self.assertEqual([p.name for p in SHELL.glob("capabilities/**/*")] + [p.name for p in SHELL.glob("permissions/**/*")], [])
        self.assertIs(self.app["app"]["withGlobalTauri"], False)
        self.assertEqual(self.app["app"]["windows"], [], "a window of the configuration would open without the rules of window.rs")
        self.assertEqual(set(self.test), {"productName", "mainBinaryName", "identifier"}, "the test copy differs in its names only")
        for file in SHELL.glob("src/*.rs"):
            for word in ("invoke_handler", "add_capability", "tauri::command"):
                self.assertNotIn(word, file.read_text(encoding="utf-8"), file.name)

    def test_the_engine_is_set_up_by_the_app_alone(self):
        # WebView2 prefers what its environment says, and a debugging port from there would show the page to every program.
        first = re.search(r"pub fn run\(\) \{\n\s*(.+?);", text("src/lib.rs"))[1]
        self.assertEqual(first, "names::forget_settings_of_the_engine()", "before there is an engine or a second thread")

    def test_the_test_copy_shares_no_name(self):
        for name in self.test:
            self.assertNotEqual(self.test[name].lower(), self.app[name].lower(), name)
        self.assertEqual((len(task("installed")), len(task("test"))), (1, 1))
        self.assertNotEqual(task("installed"), task("test"))

    def test_the_names_are_those_of_the_programs(self):
        self.assertEqual([b["name"] for b in self.cargo["bin"]], [self.app["mainBinaryName"], self.test["mainBinaryName"]])
        self.assertEqual(self.cargo["bin"][1]["required-features"], ["test-copy"])
        self.assertNotIn("test-copy", self.cargo["features"].get("default", []))

    def test_the_app_the_script_and_the_tray_program_name_the_same_task(self):
        script = (ROOT / "scripts/register-task.ps1").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"\[string\]\$Name = '(.+?)'", script), task("installed"))
        tray = (ROOT / "tray/Tray.cs").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r'static string task = "(.+?)"', tray), task("installed"))
        link, = re.findall(r'const string Link = "(.+?)"', tray)
        self.assertEqual(word("SHORTCUT", "installed"), 'Some("%s")' % link)
        self.assertEqual(word("SHORTCUT", "test"), "None", "a test never touches the start of the real one")
        self.assertEqual(re.findall(r'^TASK, NAME, PROGRAM = "(.+?)", "(.+?)", "(.+?)"$', (ROOT / "tests/check_switches.py").read_text("utf-8"), re.M),
                         [(task("test")[0], self.test["productName"], self.test["mainBinaryName"] + ".exe")])

    def test_the_signal_of_a_running_setup_has_one_name(self):
        for copy, config in (("installed", self.app), ("test", self.test)):
            self.assertEqual(word("SETUP", copy), 'r"Local\\%s.setup"' % config["identifier"])
        self.assertIn('"Local\\${BUNDLEID}.setup"', text("windows/hooks.nsh"))
        self.assertIn("SETUP = %s\n" % word("SETUP", "test"), (ROOT / "tests/check_switches.py").read_text("utf-8"))

    def test_the_names_in_windows_are_those_of_the_configuration(self):
        # The uninstaller removes an entry for the start at sign-in that is named like the product.
        self.assertEqual(word("NAME", "installed"), '"%s"' % self.app["productName"])
        self.assertEqual(word("NAME", "test"), '"%s"' % self.test["productName"])

    def test_the_safety_model_says_what_the_app_changes(self):
        # A rule has to be there before the code that needs it.
        safety = (ROOT / "docs/safety-model.md").read_text(encoding="utf-8")
        self.assertTrue((SHELL / "src/recorder.rs").exists() and (SHELL / "src/startup.rs").exists())
        for sentence in ("the app asks first, names both places, and saves the old task as a file", "A silent installation never moves it",
                         "adds or removes one value in your part of the registry", "the recorder's scheduled task with the program that it runs"):
            self.assertIn(sentence, safety)

    def test_the_shell_ends_no_process(self):
        for file in SHELL.glob("src/*.rs"):
            for call in ("TerminateProcess", ".kill()", "taskkill", "PROCESS_TERMINATE"):
                self.assertNotIn(call, file.read_text(encoding="utf-8"), file.name)

    def test_the_task_of_the_app_has_the_settings_of_the_script(self):
        # tests/check_switches.py compares the whole definition on GitHub's PC. This one needs no Windows.
        script, app = (ROOT / "scripts/register-task.ps1").read_text(encoding="utf-8"), text("src/recorder.rs")
        for said, setting in (("-Priority 4", "<Priority>4<"), ("-MultipleInstances IgnoreNew", "<MultipleInstancesPolicy>IgnoreNew<"), ("-StartWhenAvailable", "<StartWhenAvailable>true<"),
                              ("New-TimeSpan -Minutes 2", "<ExecutionTimeLimit>PT2M<"), ("-AllowStartIfOnBatteries", "<DisallowStartIfOnBatteries>false<"),
                              ("-DontStopIfGoingOnBatteries", "<StopIfGoingOnBatteries>false<"), ("New-TimeSpan -Minutes 1", "<Interval>PT1M<")):
            self.assertIn(said, script)
            self.assertIn(setting, app)
        description, = re.findall(r"-Description '(.+?)'", script)
        self.assertIn("<Description>%s<" % description, app)

    def test_the_version_is_the_same(self):
        self.assertEqual(self.cargo["package"]["version"], re.sub(r"\.dev(\d+)$", r"-dev.\1", __version__))
        self.assertNotIn("version", self.app, "Tauri then takes it from Cargo.toml")
        locked = {p["name"]: p["version"] for p in tomllib.loads(text("Cargo.lock"))["package"]}
        self.assertEqual(locked["agent-resource-monitor"], self.cargo["package"]["version"])

    def test_tauris_parts_fit_together(self):
        # Cargo also takes a newer part beside an older Tauri, and nobody has built such a mix.
        locked = {p["name"]: p["version"] for p in tomllib.loads(text("Cargo.lock"))["package"]}
        self.assertEqual({n: locked[n] for n in ("tauri", "tauri-build", "tauri-codegen", "tauri-macros", "tauri-utils", "tauri-runtime", "tauri-runtime-wry", "wry")},
                         {"tauri": "2.11.3", "tauri-build": "2.6.3", "tauri-codegen": "2.6.3", "tauri-macros": "2.6.3", "tauri-utils": "2.9.3",
                          "tauri-runtime": "2.11.3", "tauri-runtime-wry": "2.11.3", "wry": "0.55.1"})

    def test_ci_runs_the_tests_in_rust(self):
        ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        for command in ("cargo build --release --locked", "cargo test --release --locked", "cargo test --release --locked --features test-copy", "cargo clippy --release --locked", "python ../tests/check_switches.py"):
            self.assertIn("run: " + command, ci)


if __name__ == "__main__":
    unittest.main()
