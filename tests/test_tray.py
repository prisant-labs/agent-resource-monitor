"""The tray program compiles, and it means the same scheduled task as the script that creates it.

It is only built, never started: a running one would take the call, and its switches change this PC.
"""

import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class Tray(unittest.TestCase):
    def test_it_compiles_without_a_warning(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder, "tray, test.exe")
            done = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-File", str(ROOT / "scripts/build-tray.ps1"), "-Python", sys.executable, "-Out", str(out)],
                capture_output=True, text=True, errors="replace", timeout=120)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertTrue(out.exists())

    def test_the_switch_and_the_script_name_the_same_task(self):
        script = (ROOT / "scripts/register-task.ps1").read_text(encoding="utf-8")
        program = (ROOT / "tray/Tray.cs").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"\[string\]\$Name = '(.+?)'", script), re.findall(r'static string task = "(.+?)"', program))


if __name__ == "__main__":
    unittest.main()
