"""What an installed copy knows about itself. tests/test_places.py has the folders that the screen may open."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from agent_resource_monitor import paths

if sys.platform == "win32":
    import _winapi

WORDS = {"shell": "agent-resource-monitor.exe", "identifier": "com.prisantlabs.agent-resource-monitor", "task": "AgentResourceMonitor-Collector", "version": "0.9.0.dev0"}


class Installed(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = Path(folder.name) / "app"
        self.app.mkdir()
        self.package = str(self.app / "agent_resource_monitor")

    def write(self, data):
        (self.app / "install.json").write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())

    def test_the_app_is_two_folders_above_the_package(self):
        self.write(WORDS)
        self.assertEqual(paths.installed(self.package), WORDS)
        expected = os.path.realpath(self.app.parent / "agent-resource-monitor.exe").lower()
        for package in (self.package, self.package + "\\", str(self.app.parent / "python" / ".." / "app" / "agent_resource_monitor")):
            self.assertEqual(paths.shell_exe(package), expected, "the search path of the installed Python has a `..` in it")

    def test_a_project_folder_has_no_app(self):
        self.assertIsNone(paths.installed(self.package))
        self.assertIsNone(paths.shell_exe(self.package))
        self.assertIsNone(paths.shell_exe(), "these tests run from a project folder")

    def test_a_file_that_does_not_fit_counts_as_none(self):
        for data in (b"", b"{", b"\xff\xfe", b"[" * 100_000, b"null", b"[]", b'"x"', {}, {k: WORDS[k] for k in ("shell", "task")}, {**WORDS, "more": "x"}):
            self.write(data)
            self.assertIsNone(paths.installed(self.package), str(data)[:60])

    def test_only_a_plain_file_name_can_name_the_app(self):
        # Whatever this names can never be stopped, with everything below it.
        for name in ("..\\explorer.exe", "../explorer.exe", "C:\\Windows\\explorer.exe", "C:explorer.exe", "\\explorer.exe", "python\\python.exe", "..", ".", "",
                     "x.exe:stream", "x.exe.", "x.exe ", "x.exe\n", " x.exe", ".exe", "x", "x.cmd", "a..exe", "\u0445.exe", 5, None, ["x.exe"]):
            self.write({**WORDS, "shell": name})
            self.assertIsNone(paths.shell_exe(self.package), repr(name))

    def test_the_other_words_are_plain_too(self):
        for word in ("identifier", "task", "version"):
            for text in ("a\\b", "a/b", "..", "", "a b", "1\n", None, 1):
                self.write({**WORDS, word: text})
                self.assertIsNone(paths.installed(self.package), (word, text))

    @unittest.skipUnless(sys.platform == "win32", "needs a junction")
    def test_a_link_on_the_way_is_followed(self):
        # Windows gives the real place of a running program, and the app would not be recognised by any other.
        self.write(WORDS)
        link = self.app.parent / "link"
        _winapi.CreateJunction(str(self.app.parent), str(link))
        self.addCleanup(os.rmdir, link)
        self.assertEqual(paths.shell_exe(str(link / "app" / "agent_resource_monitor")), os.path.realpath(self.app.parent / WORDS["shell"]).lower())


if __name__ == "__main__":
    unittest.main()
