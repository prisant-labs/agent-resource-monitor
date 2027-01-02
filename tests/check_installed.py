"""Installs the test copy with its setup file, updates it, interrupts an update, and uninstalls it.

    python tests/check_installed.py SETUP NEWER FOLDER

SETUP and NEWER are two setup files of the test copy, the second one with a higher version. FOLDER is the folder that
scripts/build-app.ps1 put into both, build/setup. It installs things in Windows, so it runs on GitHub's PC only.
"""

import ctypes
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request
import winreg
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from check_switches import NAME, PROGRAM, ROOT, RUN, SETUP, entry, meaning  # noqa: E402

IDENTIFIER = json.loads((ROOT / "shell" / "tauri.test.conf.json").read_text("utf-8"))["identifier"]
LISTED = r"Software\Microsoft\Windows\CurrentVersion\Uninstall" + "\\" + NAME  # the entry under "Installed apps"
LIMIT_MB, GAP_S, UPDATES = 60, 180, 10
ENGINE_FOLDER = Path(os.environ["LOCALAPPDATA"]) / IDENTIFIER
START_MENU = Path(os.environ["APPDATA"]) / r"Microsoft\Windows\Start Menu\Programs"
DESKTOP = Path(os.environ["USERPROFILE"]) / "Desktop"
PLACE = ROOT / "build" / "an installed copy"  # with blanks, as the folder of a person can have them
HOME = ROOT / "build" / "its history"
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.OpenMutexW.restype = ctypes.c_void_p


def until(what, holds, seconds, every=0.2):
    end = time.monotonic() + seconds
    while not holds():
        if time.monotonic() > end:
            raise AssertionError("It took more than %d seconds: %s" % (seconds, what))
        time.sleep(every)


def setup_runs():
    """Whether a setup file or an uninstaller of the test copy is at work. Both hold this signal until they end."""
    handle = kernel32.OpenMutexW(0x100000, False, SETUP)
    if handle:
        kernel32.CloseHandle(ctypes.c_void_p(handle))
    return bool(handle)


def left():
    """What of the installed copy is in Windows now, as words. An empty list after uninstalling."""
    found = [str(p.relative_to(PLACE.parent)) for p in [PLACE, *PLACE.rglob("*")][:20] if p.exists()]
    found += [str(p) for place in (START_MENU, DESKTOP) for p in place.rglob(NAME + "*")]
    found += ["the entry under Installed apps"] * (entry(LISTED, name="DisplayName") is not None)
    found += ["the start at sign-in"] * (entry(RUN) is not None)
    found += [str(ENGINE_FOLDER)] * ENGINE_FOLDER.exists()
    for part in ("Software\\Prisant Labs\\" + NAME,):
        try:
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, part))
            found.append(part)
        except FileNotFoundError:
            pass
    return found


def main(setup, newer, folder):
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("This installs an app in Windows. It runs on GitHub's PC only.")
    setup, newer, folder = Path(setup).resolve(), Path(newer).resolve(), Path(folder).resolve()
    app, python, note = PLACE / PROGRAM, PLACE / "python" / "python.exe", HOME / "switches.json"
    assert setup != newer and not PLACE.exists() and not HOME.exists() and not left(), left()
    # No answer is given, so that a question would count as a no. The time limits would notice one that waits.
    env = {k: v for k, v in os.environ.items() if k != "AGENT_RESOURCE_MONITOR_TEST_ANSWER"} | {"AGENT_RESOURCE_MONITOR_HOME": str(HOME)}

    def install(file, place=PLACE, works=True):
        began = time.monotonic()
        # NSIS takes the folder from the last option only, and without quotation marks.
        done = subprocess.run('"%s" /S /D=%s' % (file, place), env=env, timeout=300)
        assert (done.returncode == 0) == works, done.returncode
        return time.monotonic() - began

    def uninstall(*words):
        """The uninstaller copies itself to another folder first and returns at once, so wait for the end of the copy."""
        subprocess.run([str(PLACE / "uninstall.exe"), "/S", *words], env=env, timeout=60, check=True)
        until("uninstalling", lambda: not app.exists(), 120)
        until("the end of the uninstaller", lambda: not setup_runs(), 120)

    def run(*words):
        done = subprocess.run([str(app), *words], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=290)
        assert done.returncode == 0, (words, done.stdout, done.stderr)
        return done

    def stands():
        now = json.loads(run("status").stdout)
        return now["whose"], now["recording"], now["startup"]

    def definition():
        return meaning(json.loads(run("status").stdout)["definition"])

    def samples():
        if not (HOME / "monitor.db").exists():
            return []
        con = sqlite3.connect((HOME / "monitor.db").as_uri() + "?mode=ro", uri=True)
        try:
            return [ts for ts, in con.execute("SELECT ts_ms FROM sample ORDER BY ts_ms")]
        finally:
            con.close()

    def version():
        return entry(LISTED, name="DisplayVersion")

    print("A folder that holds somebody else's Python", flush=True)
    theirs = PLACE / "python" / "python.exe"
    theirs.parent.mkdir(parents=True)
    theirs.write_bytes(b"not ours")
    install(setup, works=False)
    assert theirs.read_bytes() == b"not ours" and not app.exists(), "nothing was changed"
    shutil.rmtree(PLACE)

    print("A new installation", flush=True)
    print("  it took %.0f s" % install(setup))
    assert stands() == ("nobody", False, False), "a setup without a window registers nothing by itself"
    assert not note.exists()
    first = version()
    words = json.loads((PLACE / "app" / "install.json").read_text("utf-8"))
    assert re.sub(r"-dev\.(\d+)$", r".dev\1", first) == words["version"], (first, words)
    assert [p.name for p in START_MENU.rglob(NAME + "*")] == [NAME + ".lnk"]

    print("Its folder")
    files = {f.relative_to(PLACE).as_posix(): f.stat().st_size for f in PLACE.rglob("*") if f.is_file()}
    expected = {f.relative_to(folder).as_posix(): f.stat().st_size for f in folder.rglob("*") if f.is_file()}
    own = {PROGRAM: app.stat().st_size, "uninstall.exe": (PLACE / "uninstall.exe").stat().st_size}
    assert files == expected | own, sorted(files.items() ^ (expected | own).items())[:10]
    size = sum(files.values()) / 2 ** 20
    print("  %d files, %.1f MB. The setup file has %.1f MB" % (len(files), size, setup.stat().st_size / 2 ** 20))
    assert size <= LIMIT_MB, size
    assert {"Python.txt", "psutil.txt", "pywin32.txt"} <= {f.name for f in (PLACE / "licenses").iterdir()}

    print("A sample and the page, without another Python")
    planted = ROOT / "build" / "planted"
    planted.mkdir(parents=True, exist_ok=True)
    for name in ("json.py", "psutil.py", "agent_resource_monitor.py"):
        (planted / name).write_text("raise SystemExit('a module from PYTHONPATH was used')")
    bare = env | {"PATH": str(Path(os.environ["SystemRoot"]) / "System32"), "PYTHONPATH": str(planted), "PYTHONHOME": str(planted)}
    tool = [str(python), "-B", "-u", "-m", "agent_resource_monitor", "--home", str(HOME)]
    subprocess.run([*tool, "collect"], env=bare, cwd=planted, check=True, timeout=120)
    assert len(samples()) == 1
    server = subprocess.Popen([*tool, "screen", "--no-browser", "--until-input-closes"], env=bare, cwd=planted, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        line = server.stdout.readline()
        address = re.search(r"http://127\.0\.0\.1:\S+", line)
        assert address, line
        with urllib.request.urlopen(address[0], timeout=30) as answer:
            assert answer.status == 200 and b"Agent Resource Monitor" in answer.read()
    finally:
        server.stdin.close()
        server.wait(30)

    print("%d updates, while the recorder runs" % UPDATES, flush=True)
    run("recorder", "on")
    run("startup", "on")
    window = HOME / "window.json"
    window.write_text('{"x": 10, "y": 20, "width": 1200, "height": 800, "full": false}')
    kept, before = window.read_bytes(), definition()
    subprocess.run([*tool, "settings", "interval_min", "1"], env=env, check=True, timeout=60)
    until("the first sample of the task", lambda: len(samples()) > 1, 150, every=1)
    began, took = samples()[-1], []
    for i in range(UPDATES):
        shell = subprocess.Popen([str(app), "--quiet"], env=env)
        time.sleep(25)  # the task has to come to its turn in between, as it would with a person
        took.append(install(newer))
        assert shell.wait(5) == 0, "the app exits by itself"
        assert stands() == ("ours", True, True) and not note.exists() and definition() == before, i
        assert version() != first
    until("a sample after the last update", lambda: samples()[-1] > time.time() * 1000 - 20_000, 150, every=1)
    times = [ts for ts in samples() if ts >= began]
    gaps = [(b - a) / 1000 for a, b in zip(times, times[1:])]
    print("  an update took %.0f to %.0f s, the longest gap between two samples was %.0f s" % (min(took), max(took), max(gaps)))
    assert max(gaps) <= GAP_S, gaps
    assert not (HOME / "collector.log").exists(), (HOME / "collector.log").read_text("utf-8")
    assert window.read_bytes() == kept

    print("Setup stops, and changes nothing, beside another copy and for a second folder", flush=True)
    elsewhere = ROOT / "build" / "another copy"
    elsewhere.mkdir()
    shutil.copy(app, elsewhere)
    other = subprocess.Popen([str(elsewhere / PROGRAM), "--quiet"], env=env | {"AGENT_RESOURCE_MONITOR_HOME": str(elsewhere), "AGENT_RESOURCE_MONITOR_TEST_NUMBER": "2"})
    time.sleep(5)
    install(newer, works=False)
    assert other.poll() is None, "setup ends no program"
    assert stands() == ("ours", True, True) and python.exists() and not note.exists()
    other.kill()
    other.wait(30)
    install(newer, place=ROOT / "build" / "a second folder", works=False)
    assert not (ROOT / "build" / "a second folder" / PROGRAM).exists() and stands() == ("ours", True, True)

    print("Uninstalling the older copy first, as the setup file offers it", flush=True)
    count, entry_before = len(samples()), entry(RUN)
    install(setup)
    (python.parent / "a remnant.txt").write_text("Tauri does not know this file, as it would not delete one that was in use")
    uninstall()
    assert entry(RUN) is None and not PLACE.exists(), left()
    install(newer)
    assert stands() == ("ours", True, True) and definition() == before and entry(RUN) == entry_before
    assert window.read_bytes() == kept and len(samples()) >= count

    print("A setup file that is ended in the middle", flush=True)
    whole = app.stat().st_size
    cut, mark = subprocess.Popen('"%s" /S /D=%s' % (newer, PLACE), env=env), PLACE / "setup-not-finished"

    def half():
        return mark.exists() and not python.exists() and app.exists() and app.stat().st_size == whole
    until("the old files to go", half, 120, every=0.002)
    cut.kill()
    cut.wait(30)
    print("  Python is", "there" if python.exists() else "missing")
    assert note.exists() and mark.exists() and not setup_runs()
    shell = subprocess.Popen([str(app), "--quiet"], env=env, stderr=subprocess.PIPE, text=True)
    time.sleep(5)
    assert note.exists() and stands()[1] is False, "a recorder without its files would record nothing"
    run("quit")
    assert "files are missing" in shell.communicate(timeout=30)[1]
    install(newer)
    assert stands() == ("ours", True, True) and python.exists() and not note.exists() and not mark.exists()

    print("Uninstalling keeps the history", flush=True)
    ENGINE_FOLDER.mkdir(exist_ok=True)
    uninstall()
    print("  left in Windows:", left() or "nothing", "| in the history folder:", sorted(p.name for p in HOME.iterdir()))
    assert not left() and (HOME / "monitor.db").exists() and len(samples()) >= count
    install(newer)  # the note of the uninstaller is fresh, so both switches come back
    assert stands() == ("ours", True, True)

    print("Uninstalling with /HISTORY deletes it", flush=True)
    uninstall("/HISTORY")
    print("  left in Windows:", left() or "nothing")
    assert not left() and not HOME.exists()
    task = subprocess.run(["schtasks.exe", "/Query", "/TN", "AgentResourceMonitor-Test"], capture_output=True)
    assert task.returncode != 0, "the recorder's task is still there"
    print("The setup file works")


if __name__ == "__main__":
    main(*sys.argv[1:])
