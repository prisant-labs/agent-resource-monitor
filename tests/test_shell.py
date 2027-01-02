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


def task(copy):
    """The name of the scheduled task in the half of names.rs that belongs to one copy."""
    halves = re.split(r'#\[cfg\((not\()?feature = "test-copy"\)?\)\]\nmod copy', text("src/names.rs"))
    return re.findall(r'pub const TASK: &str = "(.+?)";', halves[{"installed": 2, "test": 4}[copy]])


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

    def test_the_app_and_the_script_name_the_same_task(self):
        script = (ROOT / "scripts/register-task.ps1").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"\[string\]\$Name = '(.+?)'", script), task("installed"))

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
        for command in ("cargo build --release --locked", "cargo test --release --locked", "cargo test --release --locked --features test-copy", "cargo clippy --release --locked"):
            self.assertIn("run: " + command, ci)


if __name__ == "__main__":
    unittest.main()
