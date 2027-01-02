"""Builds the folder that the installed app brings: its own Python, this package, and their licences.

    python scripts/bundle.py build FOLDER            a new folder, for the app
    python scripts/bundle.py build FOLDER --copy test    the same with the names of the test copy
    python scripts/bundle.py size FOLDER             how large it is. Fails above the limit

The three packages come from python.org and pypi.org. scripts/bundle-parts.json has their addresses and checksums,
and a file with another checksum stops the build. They are kept in build/parts, and --offline takes them only from there.

    FOLDER/python/                  Python as python.org packs it for other programs, and two libraries
    FOLDER/app/agent_resource_monitor/    the package
    FOLDER/app/install.json         says that this is an installed copy, see agent_resource_monitor/paths.py
    FOLDER/licenses/
"""

import argparse
import hashlib
import io
import json
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "agent_resource_monitor"
PARTS = json.loads((ROOT / "scripts" / "bundle-parts.json").read_text("utf-8"))
STORED = ROOT / "build" / "parts"
LIMIT_MB, APP_MB = 60, 8  # of the whole installed folder, and what is kept free in it for the app and its uninstaller
# The configuration that names a copy, and its scheduled task. shell/src/names.rs has the same two names.
COPIES = {"installed": ("tauri.conf.json", "AgentResourceMonitor-Collector"), "test": ("tauri.test.conf.json", "AgentResourceMonitor-Test")}
# Where Python looks for modules, and nowhere else: this file turns off PYTHONPATH and the packages of the user.
SEARCH_PATH = ("python314.zip", ".", "Lib\\site-packages", "..\\app")
LIBRARIES = "Lib/site-packages/"
# {part: {start of a name in its package: where it goes in the folder}}. A name that ends in / takes everything below it.
# Of pywin32, the tool needs the performance counters and the security of a file, and both need pywintypes.
TAKEN = {
    "python": {"": "python/", "LICENSE.txt": "licenses/Python.txt"},
    "psutil": {"psutil/": "python/" + LIBRARIES + "psutil/", "psutil-7.2.2.dist-info/LICENSE": "licenses/psutil.txt"},
    "pywin32": {"win32/win32pdh.pyd": "python/" + LIBRARIES + "win32pdh.pyd", "win32/win32security.pyd": "python/" + LIBRARIES + "win32security.pyd",
                "pywin32_system32/pywintypes314.dll": "python/pywintypes314.dll", "win32/License.txt": "licenses/pywin32.txt"},
}


def download(url):
    with urllib.request.urlopen(url, timeout=60) as answer:
        return answer.read()


def fetch(name, stored=STORED, offline=False, load=download):
    """The package of one part, as bytes. What does not have the stored checksum is never used, and never kept."""
    part = PARTS[name]
    file = stored / part["url"].rsplit("/", 1)[1]
    there = file.is_file()
    if not there and offline:
        raise SystemExit("%s is missing, and --offline was given." % file)
    data = file.read_bytes() if there else load(part["url"])
    found = hashlib.sha256(data).hexdigest()
    if found != part["sha256"]:
        raise SystemExit("%s has the checksum %s, and not %s. Nothing was built." % (file if there else part["url"], found, part["sha256"]))
    if not there:
        stored.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
    return data


def place(name, taken):
    """Where a file of a package goes, or None when it is left out. The longest start that fits counts."""
    for start in sorted(taken, key=len, reverse=True):
        if name == start or (start == "" or start.endswith("/")) and name.startswith(start):
            return taken[start] + name[len(start):]
    return None


def unpack(data, taken, folder):
    """Put the wanted files of a package into the folder."""
    found = set()
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        for item in package.infolist():
            to = place(item.filename, taken)
            if to is None or item.is_dir():
                continue
            file = folder / to
            if ".." in Path(to).parts or not file.resolve().is_relative_to(folder.resolve()):
                raise SystemExit("A package has a file outside of its folder: %s" % item.filename)
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(package.read(item))
            found |= {start for start in taken if item.filename.startswith(start)}
    if found != set(taken):
        raise SystemExit("A package lacks %s." % ", ".join(sorted(set(taken) - found)))


def names(copy):
    """What install.json says about a copy."""
    config, task = COPIES[copy]
    app = json.loads((ROOT / "shell" / config).read_text("utf-8"))
    version = {}
    exec((PACKAGE / "__init__.py").read_text("utf-8"), version)
    return {"shell": app["mainBinaryName"] + ".exe", "identifier": app["identifier"], "task": task, "version": version["__version__"]}


def compile_all(folder):
    """Compile everything once, because the installed copy writes no file into its own folder.

    The compiled files do not look at the times of their sources, which a setup file may change. They name their
    sources from this folder on, and not by the place on the PC that built them.
    """
    subprocess.run([str(folder / "python" / "python.exe"), "-m", "compileall", "-q", "--invalidation-mode", "unchecked-hash", "-s", str(folder),
                    str(folder / "app"), str(folder / "python" / "Lib")], check=True)


def build(folder, copy="installed", offline=False, stored=STORED):
    if folder.exists() and any(folder.iterdir()):
        raise SystemExit("%s is not empty. Give another folder, or delete it." % folder)
    packages = {name: fetch(name, stored, offline) for name in PARTS}  # all of them first, so that a wrong one leaves no half folder
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in packages.items():
        unpack(data, TAKEN[name], folder)
    (folder / "python" / "python314._pth").write_text("\n".join(SEARCH_PATH) + "\n", "utf-8", newline="\n")
    shutil.copytree(PACKAGE, folder / "app" / PACKAGE.name, ignore=shutil.ignore_patterns("__pycache__"))
    (folder / "app" / "install.json").write_text(json.dumps(names(copy), indent=2) + "\n", "utf-8", newline="\n")
    shutil.copy(ROOT / "LICENSE", folder / "licenses" / "Agent Resource Monitor.txt")
    compile_all(folder)


def size(folder):
    """Say how large the folder is. Returns whether the app still fits beside it."""
    files = [(f.stat().st_size, f) for f in folder.rglob("*") if f.is_file()]
    mb = sum(n for n, _ in files) / 2 ** 20
    print("%d files, %.1f MB. The limit is %d MB, and %d MB of it are for the app." % (len(files), mb, LIMIT_MB, APP_MB))
    for n, file in sorted(files, reverse=True)[:5]:
        print("%6.1f MB  %s" % (n / 2 ** 20, file.relative_to(folder)))
    return bool(files) and mb <= LIMIT_MB - APP_MB


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("do", choices=("build", "size"))
    parser.add_argument("folder", type=Path)
    parser.add_argument("--copy", choices=sorted(COPIES), default="installed", help="whose names install.json has")
    parser.add_argument("--offline", action="store_true", help="download nothing, and fail when a package is missing")
    args = parser.parse_args(argv)
    if args.do == "build":
        build(args.folder.resolve(), args.copy, args.offline)
    return 0 if size(args.folder) else 1


if __name__ == "__main__":
    sys.exit(main())
