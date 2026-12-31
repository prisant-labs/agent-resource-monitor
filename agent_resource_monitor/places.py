"""Which folders and program files File Explorer may show, and what a program file says about itself.

docs/safety-model.md holds the rules, in the order in which they are checked here. The text of a path
comes first, because even the question whether a network path exists can make Windows sign in to
another computer. No refusal quotes a path, because an error text can end up in the log.
"""

import collections
import concurrent.futures
import os
import re
import stat
import threading
import time
import unicodedata

from . import machine, store

MAX_PATH = 259       # what File Explorer takes, in the units in which Windows counts
MAX_JUNCTIONS = 8    # on one way, with those on the way of each junction
MAX_TEXT = 120
MAX_MARKS = 2        # accents on one letter. More of them would be drawn over the lines above and below
ANSWER_S = 3         # how long a person waits for what the files of a row say
KEPT = 500           # descriptions in memory
# Every reason why something is not opened or read.
WHY = {
    "path": "Its path is not written as a place on a drive of this PC.",
    "network": "It is on another computer or on a network drive.",
    "name": "File Explorer or Windows could take a part of its path for something else.",
    "long": "Its path is too long for File Explorer.",
    "drive": "It is not on a fixed drive of this PC.",
    "link": "A link on the way leads to a place that this tool does not open.",
    "gone": "It is not there any more.",
    "closed": "Windows does not let this tool look at it.",
    "folder": "It is not a folder.",
    "file": "It is not an ordinary file.",
    "explorer": "File Explorer could not be started.",
}
# What some programs usually are, by their exact name. For most of them Windows gives this tool no path,
# so there is no file to ask. The page puts "Usually" before each, because a name alone proves nothing.
USUAL = {
    "system": "the core of Windows, with its drivers",
    "registry": "the part of Windows that keeps settings in memory",
    "memory compression": "memory that Windows has compressed to save RAM",
    "secure system": "a protected part of Windows",
    "smss.exe": "the part of Windows that starts the session of each user",
    "csrss.exe": "a core part of Windows that every session needs",
    "wininit.exe": "the part of Windows that starts its services",
    "winlogon.exe": "the part of Windows that signs you in and out",
    "services.exe": "the part of Windows that starts and stops services",
    "svchost.exe": "a service of Windows. Many of them run under this name",
    "lsass.exe": "the part of Windows that checks who signs in",
    "dwm.exe": "the part of Windows that draws all windows on the screen",
    "fontdrvhost.exe": "the part of Windows that reads fonts",
    "audiodg.exe": "the sound of Windows",
    "wudfhost.exe": "the drivers of some devices",
    "searchindexer.exe": "the search index of Windows",
    "msmpeng.exe": "Windows Defender, the virus protection of Windows",
    "mpdefendercoreservice.exe": "a part of Windows Defender",
    "nissrv.exe": "the part of Windows Defender that checks the network",
    "securityhealthservice.exe": "the service behind the Windows Security app",
    "vmmem": "the memory of a virtual machine, such as Linux in Windows or Docker",
    "vmmemwsl": "the memory of Linux in Windows (WSL)",
}

_ON_A_DRIVE = re.compile(r"[A-Za-z]:\\")
_SPECIAL = re.compile(r'[\x00-\x1f\x7f-\x9f"/:*?<>|]')
# Windows leaves a dot or a space at the end of a name out. A class number at its end, as in "x.{20D04FE0-...}",
# makes File Explorer show another place. For the file x.exe in such a folder it opened the documents.
# Before Windows 11, a name such as LPT1 means a device in every folder.
_MISREAD = re.compile(r"[. ]$|\.\{.*\}$|^(?:con|prn|aux|nul|(?:com|lpt)[0-9\u00b9\u00b2\u00b3]) *(?:\.|$)", re.I)
_HIDDEN = {"Cc", "Cf", "Cs", "Co", "Cn", "Me", "Zl", "Zp"}  # control characters, what changes the direction of writing, frames around letters, and line ends


def refused(why):
    return store.Refused(WHY[why])


def full(path):
    """The path as Windows would read it, from its text alone. Raises Refused for anything but a place on a drive."""
    if re.match(r"[\\/]{2}(?![?.][\\/](?!unc[\\/]))", path, re.I):  # \\?\C:\x is on this PC, and refused as an odd path below
        raise refused("network")
    if not _ON_A_DRIVE.match(path):
        raise refused("path")
    if _SPECIAL.search(path, 2):
        raise refused("name")
    path = os.path.normpath(path)
    if any(_MISREAD.search(part) for part in path[3:].split("\\")):
        raise refused("name")
    if len(path.encode("utf-16-le", "surrogatepass")) // 2 > MAX_PATH:
        raise refused("long")
    return path


def check(path, folder, drive_of, look, leads_to):
    """(path, its state) of a folder or an ordinary file that is really on this PC. Raises Refused otherwise.

    drive_of, look and leads_to are machine.drive_sort, os.lstat and os.readlink. None of them follows a link.
    """
    junctions = 0

    def ask(what, at):
        try:
            return what(at)
        except (FileNotFoundError, NotADirectoryError):
            raise refused("gone") from None
        except (OSError, ValueError):
            raise refused("closed") from None

    def walk(path):
        """Look at each part from the drive downwards, before anything looks behind it. Gives the state of the last one."""
        nonlocal junctions
        sort = drive_of(path[0])
        if sort != "fixed":
            raise refused("network" if sort == "network" else "drive")
        at = path[:3]
        state = ask(look, at)
        for part in path[3:].split("\\") if path[3:] else ():
            at = os.path.join(at, part)
            state = ask(look, at)
            if state.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                junctions += 1
                if state.st_reparse_tag != stat.IO_REPARSE_TAG_MOUNT_POINT or junctions > MAX_JUNCTIONS:
                    raise refused("link")
                try:  # a junction leads to a drive of this PC, but a symbolic link can stand on that way
                    walk(full(ask(leads_to, at).removeprefix("\\\\?\\")))
                except store.Refused:
                    raise refused("link") from None
        return state

    path = full(path)
    state = walk(path)
    if not (stat.S_ISDIR if folder else stat.S_ISREG)(state.st_mode):
        raise refused("folder" if folder else "file")
    return path, state


def _odd(text):
    """Each character, and whether it could change how the text around it looks."""
    marks = 0
    for c in text:
        sort = unicodedata.category(c)
        if sort == "Mn":
            marks += 1
        elif sort not in _HIDDEN:  # what is left out does not begin a new letter
            marks = 0
        yield c, sort in _HIDDEN or marks > MAX_MARKS


def plain(text, most=None):
    """A text of another program as one line, without characters that change how the text around it looks."""
    text = "".join(c for c, odd in _odd(" ".join(text.split())) if not odd)
    return text if most is None or len(text) <= most else text[:most - 1].rstrip() + "\u2026"


def visible(path):
    """A path as the page may show it. Such characters are marked and not left out, so that it is not taken for another path."""
    return "".join("\ufffd" if odd else c for c, odd in _odd(path))


class Files:
    """Folders and program files. What it needs from Windows is passed in, so that tests and the demo open nothing."""

    def __init__(self, drive_of=None, look=os.lstat, leads_to=os.readlink, describe=None, start=None):
        self.of_windows = drive_of or (lambda letter: machine.drive_sort(letter)), look, leads_to
        self.describe = describe or (lambda path: machine.file_description(path))
        self.start = start or (lambda path, select: machine.start_explorer(path, select))
        self.known, self.reading = collections.OrderedDict(), {}  # {(path, size, last change): description}, {path: what its thread will say}
        self.lock = threading.Lock()

    def open(self, path, folder):
        """Open a folder in File Explorer, or select a program file in its folder. Raises Refused."""
        path, _ = check(path, folder, *self.of_windows)
        try:
            self.start(path, select=not folder)
        except OSError:  # its text holds the path
            raise refused("explorer") from None

    def about(self, paths):
        """For each program file: (what it says about itself, or None; why it may not be shown, or None).

        Each file has a thread of its own, because a drive can take any time to answer, and another program can
        hold its file. What did not answer in time is not known for now. It is not read a second time meanwhile.
        """
        found, until = [self._begin(path) for path in paths], time.monotonic() + ANSWER_S
        out = []
        for one in found:
            try:
                out.append(one.result(max(0, until - time.monotonic())))
            except concurrent.futures.TimeoutError:
                out.append((None, None))
        return out

    def _begin(self, path):
        with self.lock:
            if path not in self.reading:
                answer = concurrent.futures.Future()
                threading.Thread(target=self._read, args=(path, answer), daemon=True).start()  # it ends no sooner than this lock does
                self.reading[path] = answer
            return self.reading[path]

    def _read(self, path, answer):
        try:
            answer.set_result(self._about(path))
        except BaseException as e:
            answer.set_exception(e)
        finally:
            with self.lock:
                del self.reading[path]

    def _about(self, path):
        try:
            path, state = check(path, False, *self.of_windows)
        except store.Refused as e:
            return None, str(e)
        key = path.lower(), state.st_size, state.st_mtime_ns
        with self.lock:
            if key in self.known:
                self.known.move_to_end(key)
                return self.known[key], None
        try:
            text = plain(self.describe(path) or "", MAX_TEXT) or None
        except OSError:  # another program holds it, or its drive failed. The next reading asks again
            return None, None
        with self.lock:
            self.known[key] = text
            while len(self.known) > KEPT:
                self.known.popitem(last=False)
        return text, None
