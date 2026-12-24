"""Runs every test and fails when one was skipped. For CI, where a skipped test would look like a passed one.

`python -m unittest` is the usual way. It skips the tests that need Node when Node is missing.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main():
    sys.path.insert(0, str(ROOT))
    tests = unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    result = unittest.TextTestRunner(verbosity=1).run(tests)
    for test, why in result.skipped:
        print("Skipped: %s (%s)" % (test, why), file=sys.stderr)
    return 0 if result.wasSuccessful() and not result.skipped and result.testsRun else 1


if __name__ == "__main__":
    sys.exit(main())
