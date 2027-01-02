"""Checks a folder that scripts/bundle.py built, with the Python in it. CI runs it, and it starts no other program of the PC.

    python tests/check_bundle.py FOLDER
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

LIBRARIES = "import psutil, win32pdh, win32security, sys; print(psutil.__file__, win32pdh.__file__, win32security.__file__, *sys.path, sep='\\n')"


def files(folder):
    return {f.relative_to(folder).as_posix(): (f.stat().st_size, f.stat().st_mtime_ns) for f in folder.rglob("*")}


def main(folder):
    folder = Path(folder).resolve()
    python, before = folder / "python" / "python.exe", files(folder)
    with tempfile.TemporaryDirectory() as scratch:
        for name in ("json.py", "psutil.py", "agent_resource_monitor.py"):  # modules of this name have to come from the folder
            (Path(scratch) / name).write_text("raise SystemExit('a module from PYTHONPATH was used')")
        home = Path(scratch) / "history"
        env = {**os.environ, "PYTHONPATH": scratch, "PYTHONHOME": scratch, "AGENT_RESOURCE_MONITOR_HOME": str(Path(scratch) / "not this one")}

        def run(*words):
            # It starts in the folder with the planted modules, because Python often looks there as well.
            done = subprocess.run([str(python), "-B", *words], env=env, cwd=scratch, capture_output=True, text=True, timeout=120)
            if done.returncode:
                raise SystemExit("%s failed: %s%s" % (words, done.stdout, done.stderr))
            return done.stdout
        # Without these the tool goes on and only shows less, so their lack would not be noticed.
        outside = [line for line in run("-c", LIBRARIES).splitlines() if not Path(line).resolve().is_relative_to(folder)]
        if outside:
            raise SystemExit("Python looks outside of the folder: %s" % outside)
        tool = ("-m", "agent_resource_monitor", "--home", str(home))
        run(*tool, "settings", "warn_commit_pct", "100")
        print(run(*tool, "collect").strip())
        form = json.loads(run(*tool, "history-form"))
        if form["history"] != form["known"] or "1 samples stored" not in run(*tool, "status"):
            raise SystemExit("The sample is not in the history: %s" % form)
        if (Path(scratch) / "not this one").exists():
            raise SystemExit("--home was ignored.")
        if (home / "collector.log").exists():
            raise SystemExit((home / "collector.log").read_text("utf-8"))
    changed = {name for name, _ in before.items() ^ files(folder).items()}
    if changed:
        raise SystemExit("It wrote into its own folder: %s" % sorted(changed)[:5])
    for source in [*(folder / "app").rglob("*.py"), *(folder / "python" / "Lib").rglob("*.py")]:
        compiled = source.parent / "__pycache__" / (source.stem + ".cpython-314.pyc")
        if not compiled.exists() or compiled.read_bytes()[4:8] != b"\x01\0\0\0":  # compiled, and never compared with its source
            raise SystemExit("%s is not compiled as it has to be, and Python would do it again at each start." % source)
        if str(folder).encode() in compiled.read_bytes():
            raise SystemExit("%s names the folder that it was built in." % compiled)
    print("The folder brings all it needs, and nothing was written into it.")


if __name__ == "__main__":
    main(sys.argv[1])
