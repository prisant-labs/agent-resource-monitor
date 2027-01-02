"""Tries the switches of the test copy on a real Windows: the scheduled task, its move, and the start at sign-in.

    python tests/check_switches.py FOLDER

FOLDER is what `scripts/bundle.py build FOLDER --copy test` built, with agent-resource-monitor-test.exe put into it.
It registers things in Windows, so it runs on GitHub's PC only. Everything has the names of the test copy.
"""

import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
import winreg
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TASK, NAME, PROGRAM = "AgentResourceMonitor-Test", "Agent Resource Monitor Test", "agent-resource-monitor-test.exe"
SETUP = r"Local\com.prisantlabs.agent-resource-monitor.test.setup"
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
ALLOWED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"


def powershell(*words):
    done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", *words],
                          capture_output=True, text=True, errors="replace", timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout.strip()


def script(python, home, *more):
    powershell("-File", str(ROOT / "scripts/register-task.ps1"), "-Python", str(python), "-Name", TASK, "-HistoryFolder", str(home), *more)


def remove_task():
    powershell("-Command", "Unregister-ScheduledTask -TaskName %s -Confirm:$false" % TASK)


def meaning(definition):
    """The definition of a task as {place: text}, without its times and what Windows adds by itself."""
    found = {}

    def walk(part, place):
        name = place + "/" + part.tag.split("}")[1]
        if part.text and part.text.strip():
            found[name] = part.text.strip()
        for below in part:
            walk(below, name)
    walk(ET.fromstring(definition.split("?>", 1)[-1].strip()), "")
    return {k: v for k, v in found.items() if k.rsplit("/", 1)[1] not in ("StartBoundary", "URI", "Date", "Author")
            and "IdleSettings" not in k and (k, v) != ("/Task/Settings/Enabled", "true")}


def entry(path, value=None, kind=winreg.REG_BINARY, name=NAME):
    """Read a value of the registry, or write it."""
    if value is not None:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.SetValueEx(key, name, 0, kind, value)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except FileNotFoundError:
        return None


def main(folder):
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("This registers a task and a start at sign-in. It runs on GitHub's PC only.")
    app, own = Path(folder).resolve() / PROGRAM, Path(folder).resolve() / "python" / "python.exe"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch:
        home = Path(scratch) / "my history"  # with a blank, as the folder of a person can have one
        note = home / "switches.json"

        def run(*words, answer="no", fails=False):
            env = {**os.environ, "AGENT_RESOURCE_MONITOR_HOME": str(home), "AGENT_RESOURCE_MONITOR_TEST_ANSWER": answer}
            done = subprocess.run([str(app), *words], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=290)
            print("  %s (%s): %d %s" % (" ".join(words), answer, done.returncode, done.stderr.strip().replace("\n", " ")[:300]), flush=True)
            assert (done.returncode != 0) == fails, done.stdout + done.stderr
            return done

        def status():
            return json.loads(run("status").stdout)

        def stands(whose, recording, startup):
            now = status()
            assert (now["whose"], now["recording"], now["startup"]) == (whose, recording, startup), now
            return now["definition"]

        print("A new task is the one that the script makes")
        stands("nobody", False, False)
        script(own, home)
        scripted = stands("ours", True, False)
        remove_task()
        run("recorder", "on")
        made = stands("ours", True, False)
        assert meaning(made) == meaning(scripted), (meaning(made), meaning(scripted))
        assert meaning(made)["/Task/Settings/Priority"] == "4", "or it gets no processor time on a busy PC"

        print("The switch")
        for state in ("off", "on"):
            run("recorder", state)
            stands("ours", state == "on", False)

        print("Another copy keeps its task without a yes")
        remove_task()
        script(sys.executable, home)
        theirs = stands("other", True, False)
        for words, answer in ((("setup", "--silent"), "yes"), (("setup",), "no"), (("recorder", "on"), "no"), (("before-update",), "yes"), (("before-uninstall",), "yes")):
            run(*words, answer=answer)
            assert stands("other", True, False) == theirs, words
        note.unlink()

        print("Moving it")
        run("recorder", "on", answer="yes")
        assert meaning(stands("ours", True, False)) == meaning(scripted)
        kept, = home.glob("recorder-task-before-*.xml")
        assert kept.read_text("utf-16").split() == theirs.split()

        print("The way back, with the file that was kept")
        powershell("-Command", "Register-ScheduledTask -TaskName %s -Force -Xml (Get-Content -Raw -LiteralPath '%s') | Out-Null" % (TASK, kept))
        assert meaning(stands("other", True, False)) == meaning(theirs)
        run("recorder", "on", answer="yes")

        print("The start at sign-in")
        run("startup", "on")
        stands("ours", True, True)
        assert entry(RUN) == '"%s" --quiet' % app
        entry(ALLOWED, bytes([3] + [0] * 11))  # as Task Manager notes it
        stands("ours", True, False)
        assert "Task Manager" in run("startup", "on").stderr
        entry(ALLOWED, bytes([2] + [0] * 11))
        stands("ours", True, True)

        print("Updating over the older copy, with the app running")
        shell = subprocess.Popen([str(app), "--quiet"], env={**os.environ, "AGENT_RESOURCE_MONITOR_HOME": str(home)}, stderr=subprocess.PIPE)
        time.sleep(5)
        assert shell.poll() is None, shell.stderr.read()
        run("before-update", "--silent")
        assert shell.wait(5) == 0, "it exits by itself"
        stands("ours", False, True)
        assert set(json.loads(note.read_text())) == {"recording", "startup", "left_off", "at_ms"}
        run("setup", "--silent")
        stands("ours", True, True)
        assert not note.exists()

        print("Uninstalling before installing")
        run("before-uninstall")
        stands("nobody", False, False)
        assert entry(RUN) is None
        run("setup", "--silent")
        assert meaning(stands("ours", True, True)) == meaning(scripted)

        print("An interrupted update, found by the app")
        run("before-update", "--silent")
        shell = subprocess.Popen([str(app), "--quiet"], env={**os.environ, "AGENT_RESOURCE_MONITOR_HOME": str(home)}, stderr=subprocess.PIPE)
        time.sleep(5)
        stands("ours", True, True)
        run("quit")
        assert shell.wait(30) == 0 and b"was interrupted" in shell.stderr.read()

        print("The app during an update")
        run("before-update", "--silent")
        signal = ctypes.windll.kernel32.CreateMutexW(None, False, SETUP)
        started = subprocess.run([str(app), "--quiet"], env={**os.environ, "AGENT_RESOURCE_MONITOR_HOME": str(home)}, timeout=30)
        assert started.returncode == 0
        stands("ours", False, True)
        ctypes.windll.kernel32.CloseHandle(signal)
        run("setup", "--silent")
        stands("ours", True, True)

        print("A sample of the task")
        powershell("-Command", "Start-ScheduledTask -TaskName %s" % TASK)
        until = time.monotonic() + 90
        while not (home / "monitor.db").exists() and time.monotonic() < until:
            time.sleep(1)
        # A task like this runs only while its user is signed in, and GitHub does not promise that.
        print("  the history is", "there" if (home / "monitor.db").exists() else "not there: this PC ran no task")

        run("before-uninstall")
        stands("nobody", False, False)
        said = (home / "app.log").read_text("utf-8")
        assert "started by the sign-in" in said and "ended" in said, said
        assert str(app) not in said and "--home" not in said, "no command line"
    print("The switches work")


if __name__ == "__main__":
    main(sys.argv[1])
