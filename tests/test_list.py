"""Runs the tests of the page's own logic, which is JavaScript."""

import shutil
import subprocess
import unittest
from pathlib import Path

from agent_resource_monitor import machine

NODE = shutil.which("node")


class TheList(unittest.TestCase):

    @unittest.skipUnless(NODE, "needs Node, which the tool itself does not")
    def test_the_logic_of_the_list(self):
        done = subprocess.run([NODE, str(Path(__file__).with_name("list_test.js"))], capture_output=True, text=True,
                              encoding="utf-8", timeout=30, creationflags=machine.NO_WINDOW)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertRegex(done.stdout, r"^\d+ tests ran")


if __name__ == "__main__":
    unittest.main()
