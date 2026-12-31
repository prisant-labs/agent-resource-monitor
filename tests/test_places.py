"""What File Explorer may show and what a program file says. No test here opens a window."""

import _winapi
import builtins
import collections
import contextlib
import ctypes
import io
import os
import random
import stat
import struct
import subprocess
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

from agent_resource_monitor import fileinfo, machine, paths, places, store


def fail(*args, **kwargs):
    raise AssertionError("This must not be called: %r" % (args,))


def state(mode=stat.S_IFDIR, tag=0, size=1, changed=1):
    return types.SimpleNamespace(st_mode=mode, st_reparse_tag=tag, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT if tag else 0,
                                 st_size=size, st_mtime_ns=changed)


class Asked:
    """A PC that is made up: {path: state}. Remembers what was looked at, and what was opened."""

    def __init__(self, there=(), links=(), drives=()):
        self.there, self.links, self.drives = dict(there), dict(links), dict(drives)
        self.looked, self.opened = [], []

    def look(self, at):
        self.looked.append(at)
        if isinstance(self.there.get(at), Exception):
            raise self.there[at]
        return self.there.get(at) or state()

    def files(self, **more):
        return places.Files(**{"drive_of": lambda letter: self.drives.get(letter, "fixed"), "look": self.look, "leads_to": self.links.__getitem__, "describe": fail,
                               "start": lambda path, select: self.opened.append((path, select)), **more})


class Case(unittest.TestCase):

    def refused(self, why, files, path, folder=True):
        with self.assertRaises(store.Refused) as caught:
            files.open(path, folder)
        self.assertEqual(str(caught.exception), places.WHY[why], path)


class NothingTouchesTheNetwork(Case):
    """AC-3 of the plan. Even asking whether a network path exists can make Windows sign in to another computer."""

    def said(self, work):
        """What this work says while no function may look at a file. It is judged afterwards, because unittest itself needs these functions to report a failure."""
        with contextlib.ExitStack() as blocked:
            for of, name in ((os, "stat"), (os, "lstat"), (os, "readlink"), (os, "scandir"), (os, "listdir"), (os, "open"), (os.path, "exists"), (os.path, "isdir"), (os.path, "isfile"),
                             (os.path, "realpath"), (os.path, "abspath"), (builtins, "open"), (subprocess, "Popen")):
                blocked.enter_context(mock.patch.object(of, name, fail))
            try:
                return work()
            except (store.Refused, AssertionError) as e:
                return str(e)

    def files(self, drive_of=fail):
        return places.Files(drive_of=drive_of, look=fail, leads_to=fail, describe=fail, start=fail)

    def test_no_file_function_and_no_opener_is_called_for_a_refused_text(self):
        for path, why in (
                ("\\\\server\\share\\x", "network"), ("//server/share/x", "network"), ("\\/server\\share", "network"), ("/\\server\\share", "network"),
                ("\\\\?\\C:\\x", "path"), ("\\\\?\\UNC\\server\\share", "network"), ("//?/unc/server/share", "network"), ("\\\\.\\UNC\\server\\share", "network"),
                ("\\\\.\\C:\\x", "path"), ("\\\\.\\pipe\\x", "path"), ("//?/C:/x", "path"), ("\\\\?\\GLOBALROOT\\Device\\Mup\\server\\share", "path"), ("\\\\?", "network"),
                ("\\??\\UNC\\server\\share", "path"), ("x", "path"), ("x\\y", "path"), ("..\\x", "path"), ("\\x", "path"), ("/x", "path"), ("", "path"), (" C:\\x", "path"),
                ("C:", "path"), ("C:x", "path"), ("C:x\\y", "path"), ("C:/x", "path"), ("CC:\\x", "path"), ("1:\\x", "path"), ("\u00c4:\\x", "path"),
                ("shell:startup", "path"), ("::{20D04FE0-3AEA-1069-A2D8-08002B30309D}", "path"), ("file:///C:/x", "path"), ("https://example.com", "path"),
                ("C:\\x:y", "name"), ("C:\\x\\C:\\y", "name"), ("C:\\x\" /root,\\\\server\\share", "name"), ("C:\\x/y", "name"), ("C:\\x\\/select,y", "name"),
                ("C:\\x\ny", "name"), ("C:\\x\0y", "name"), ("C:\\x\x7f", "name"), ("C:\\x\x85", "name"), ("C:\\x*", "name"), ("C:\\x?", "name"), ("C:\\x|y", "name"), ("C:\\x<y", "name"),
                ("C:\\x.", "name"), ("C:\\x \\y", "name"), ("C:\\...\\y", "name"), ("C:\\x.{20D04FE0-3AEA-1069-A2D8-08002B30309D}", "name"),
                ("C:\\x.{20D04FE0-3AEA-1069-A2D8-08002B30309D}\\y.exe", "name"),
                ("C:\\x\\LPT1", "name"), ("C:\\x\\nul.txt\\y", "name"), ("C:\\Con .exe", "name"), ("C:\\com\u00b9", "name"),
                ("C:\\" + "x" * 257, "long"), ("C:\\" + "\U0001f600" * 129, "long")):
            for folder in (True, False):
                self.assertEqual(self.said(lambda: self.files().open(path, folder)), places.WHY[why], path)
            self.assertEqual(self.said(lambda: self.files().about([path])), [(None, places.WHY[why])], path)

    def test_a_drive_of_another_computer_is_not_looked_at(self):
        for sort, why in (("network", "network"), ("other", "drive"), ("new word", "drive")):
            asked = []
            self.assertEqual(self.said(lambda: self.files(lambda letter: asked.append(letter) or sort).open("Z:\\x\\y", True)), places.WHY[why])
            self.assertEqual(asked, ["Z"])
            self.assertEqual(self.said(lambda: self.files(lambda letter: sort).about(["Z:\\x\\y.exe"])), [(None, places.WHY[why])])

    def test_a_refusal_quotes_no_path(self):
        self.assertFalse([text for text in places.WHY.values() if "%" in text or "\\" in text])


class Checks(Case):

    def test_an_ordinary_folder_and_a_program(self):
        pc = Asked({"C:\\a\\b.exe": state(stat.S_IFREG)})
        pc.files().open("C:\\a\\x", True)
        pc.files().open("C:\\a\\b.exe", False)
        self.assertEqual(pc.opened, [("C:\\a\\x", False), ("C:\\a\\b.exe", True)])
        self.assertEqual(pc.looked, ["C:\\", "C:\\a", "C:\\a\\x", "C:\\", "C:\\a", "C:\\a\\b.exe"], "from the drive downwards")

    def test_names_that_are_odd_and_harmless_arrive_unchanged(self):
        for name in ("a,b", "a, b,c", "a b", "a & b", "100%", "%TEMP%", "^caret^", "caf\u00e9 \u00f1", "\u65e5\u672c", "a;b", "a=b", "it's (x) [y] {z} + ~ # @ !", "-root", ",root,x", ".git", "a.b.c", "console", "lpt", "x.con", "\U0001f600" * 127,
                     "x" * 255):
            pc = Asked()
            pc.files().open("E:\\" + name, True)
            self.assertEqual(pc.opened, [("E:\\" + name, False)])

    def test_the_top_of_a_drive_and_a_way_up(self):
        for path, opened in (("E:\\", "E:\\"), ("E:\\a\\", "E:\\a"), ("e:\\a\\..\\b\\.\\c", "e:\\b\\c"), ("E:\\..\\..\\a", "E:\\a")):
            pc = Asked()
            pc.files().open(path, True)
            self.assertEqual(pc.opened, [(opened, False)])

    def test_what_is_there_has_to_be_of_the_right_sort(self):
        pc = Asked({"C:\\f": state(stat.S_IFREG), "C:\\odd": state(0), "C:\\gone": FileNotFoundError(2, "no", "C:\\gone"), "C:\\not": NotADirectoryError(20, "no"),
                    "C:\\shut": PermissionError(13, "no", "C:\\shut"), "C:\\slow": OSError(121, "no", "C:\\slow")})
        for path, folder, why in (("C:\\f", True, "folder"), ("C:\\d", False, "file"), ("C:\\odd", True, "folder"), ("C:\\odd", False, "file"), ("C:\\gone", True, "gone"),
                                  ("C:\\not\\x", False, "gone"), ("C:\\shut\\x", True, "closed"), ("C:\\slow", True, "closed")):
            self.refused(why, pc.files(), path, folder)
        self.assertEqual(pc.opened, [])
        self.assertNotIn("C:\\shut\\x", pc.looked, "what is behind a part that was refused is not looked at")

    def test_an_explorer_that_does_not_start(self):
        def start(path, select):
            raise FileNotFoundError(2, "no", path)
        self.refused("explorer", Asked().files(start=start), "C:\\ZZMARKERZZ")

    def test_a_reason_of_the_opener_reaches_the_person(self):
        def start(path, select):
            raise store.Refused("Not here.")
        with self.assertRaisesRegex(store.Refused, "Not here."):
            Asked().files(start=start).open("C:\\x", True)


class Descriptions(Case):

    def about(self, said, **more):
        return Asked({"C:\\a.exe": state(stat.S_IFREG)}).files(describe=lambda path: said, **more).about(["C:\\a.exe"])[0]

    def test_a_text_of_another_program_becomes_one_short_plain_line(self):
        for said, shown in (("Node.js JavaScript Runtime", "Node.js JavaScript Runtime"), ("  a \t b\r\nc\u2028d\u00a0e ", "a b c d e"), ("<img src=x onerror=alert(1)>", "<img src=x onerror=alert(1)>"),
                            ("a\0b\x07c\x1b[31md\x7fe\x9ff", "abc[31mdef"), ("\u202egnp.exe\u202c \u2066x\u2069\u200f\u200e\u061c\u200b\ufeff", "gnp.exe x"), ("\ud800x\ue000", "x"),
                            ("Caf\u00e9 \u65e5\u672c \u05d0\u05d1", "Caf\u00e9 \u65e5\u672c \u05d0\u05d1"), ("", None), (None, None), (" \n\u202e ", None)):
            self.assertEqual(self.about(said), (shown, None), repr(said))
        text, _ = self.about("word " * 2000)
        self.assertEqual((len(text) <= places.MAX_TEXT, text[-6:]), (True, " word\u2026"[-6:]))
        self.assertEqual(self.about("x" * 120)[0], "x" * 120)
        self.assertEqual(self.about("x" * 10_000)[0], "x" * 119 + "\u2026")

    def test_accents_do_not_cover_the_lines_above_and_below(self):
        for said, shown in (("a" + "\u0301" * 50 + "b\u0302", "a\u0301\u0301b\u0302"), ("a" + "\u0301\u200d" * 50, "a\u0301\u0301"), ("\u0301" * 9, "\u0301\u0301"), ("a\u20dd\u20deb", "ab"),
                            ("Vie\u0323\u0302t \u0e01\u0e34\u0e48", "Vie\u0323\u0302t \u0e01\u0e34\u0e48")):
            self.assertEqual(self.about(said)[0], shown, ascii(said))

    def test_a_path_is_shown_as_it_is_and_what_would_mislead_is_marked(self):
        for path, shown in (("C:\\My  Tools\\caf\u00e9 x.exe", "C:\\My  Tools\\caf\u00e9 x.exe"), ("C:\\x\u202egnp.exe", "C:\\x\ufffdgnp.exe"), ("C:\\a\u200db", "C:\\a\ufffdb"),
                            ("C:\\a\u0301\u0301\u0301", "C:\\a\u0301\u0301\ufffd"), ("C:\\a\u2028b", "C:\\a\ufffdb")):
            self.assertEqual(places.visible(path), shown)

    def test_a_file_is_read_once_until_it_changes(self):
        pc, read = Asked({"C:\\a.exe": state(stat.S_IFREG)}), []
        files = pc.files(describe=lambda path: read.append(path) or "text %d" % len(read))
        self.assertEqual([files.about([p]) for p in ("C:\\a.exe", "C:\\a.exe")], [[("text 1", None)]] * 2)
        for change in ({"size": 2}, {"size": 2, "changed": 2}):
            pc.there["C:\\a.exe"] = state(stat.S_IFREG, **change)
            files.about(["C:\\a.exe"])
        self.assertEqual(len(read), 3)
        pc.there["C:\\a.exe"] = state(stat.S_IFREG, places.stat.IO_REPARSE_TAG_SYMLINK)
        self.assertEqual(files.about(["C:\\a.exe"]), [(None, places.WHY["link"])], "what is remembered does not replace the checks")

    def test_a_file_that_could_not_be_read_is_read_again(self):
        said = [PermissionError(13, "no", "C:\\a.exe"), "A tool"]

        def describe(path):
            one = said.pop(0)
            if isinstance(one, Exception):
                raise one
            return one
        files = Asked({"C:\\a.exe": state(stat.S_IFREG)}).files(describe=describe)
        self.assertEqual([files.about(["C:\\a.exe"]) for _ in range(3)], [[(None, None)], [("A tool", None)], [("A tool", None)]])

    def test_a_file_that_never_answers_holds_up_nothing_else(self):
        """Another program can hold its own file for ever, and a drive can hang."""
        go, read = threading.Event(), []

        def describe(path):
            read.append(path)
            if "held" in path:
                go.wait(20)
            return "It is " + path[3:]
        files = Asked({"C:\\%s.exe" % n: state(stat.S_IFREG) for n in ("a", "held", "b")}).files(describe=describe)
        with mock.patch.object(places, "ANSWER_S", 1):
            for _ in range(2):
                self.assertEqual(files.about(["C:\\a.exe", "C:\\held.exe", "C:\\b.exe"]), [("It is a.exe", None), (None, None), ("It is b.exe", None)])
            self.assertEqual(read.count("C:\\held.exe"), 1, "no second thread for a file that is being read")
            go.set()
        self.assertEqual(files.about(["C:\\held.exe"]), [("It is held.exe", None)])
        self.assertEqual(files.reading, {})

    def test_only_so_many_are_remembered(self):
        files = places.Files(drive_of=lambda letter: "fixed", look=lambda at: state(stat.S_IFREG), describe=lambda path: path)
        with mock.patch.object(places, "KEPT", 3):
            for name in "abcad":
                files.about(["C:\\%s.exe" % name])
        self.assertEqual([path for path, _, _ in files.known], ["c:\\c.exe", "c:\\a.exe", "c:\\d.exe"], "the one that was used longest ago goes first")

    def test_the_built_in_list(self):
        for name, text in places.USUAL.items():
            self.assertEqual((name, places.plain(text, places.MAX_TEXT)), (name.lower(), text))
            self.assertNotRegex(text, r"^[A-Z](?!indows )|\.$", "it stands behind the word Usually and before a full stop")
        self.assertIn("Windows Defender", places.USUAL["msmpeng.exe"])


SYMLINK, JUNCTION = stat.IO_REPARSE_TAG_SYMLINK, stat.IO_REPARSE_TAG_MOUNT_POINT


class Links(Case):
    """AC-4 of the plan, first on a PC that is made up, so that it never depends on what Windows allows a test."""

    def test_a_symbolic_link_is_refused_before_anything_looks_behind_it(self):
        for mode in (stat.S_IFLNK, stat.S_IFDIR, stat.S_IFREG):
            pc = Asked({"C:\\a\\link": state(mode, SYMLINK)})
            for path, folder in (("C:\\a\\link", True), ("C:\\a\\link", False), ("C:\\a\\link\\b\\c", True)):
                pc.looked.clear()
                self.refused("link", pc.files(leads_to=fail), path, folder)
                self.assertEqual(pc.looked, ["C:\\", "C:\\a", "C:\\a\\link"])
        self.assertEqual(pc.opened, [])

    def test_every_other_redirection_is_refused(self):
        # An app's alias, a link of Linux, a cloud file, another server, not known. Windows hides a cloud folder such as OneDrive's from this tool, which then takes it for an ordinary one.
        for tag in (0x8000001B, 0xA000001D, 0x9000001A, 0x8000000A, 1):
            self.refused("link", Asked({"C:\\x": state(tag=tag)}).files(leads_to=fail), "C:\\x")

    def test_a_junction_counts_as_the_place_that_it_leads_to(self):
        there = {"C:\\j": state(tag=JUNCTION)}
        pc = Asked(there, {"C:\\j": "\\\\?\\D:\\real\\deep"})
        pc.files().open("C:\\j\\x", True)
        self.assertEqual(pc.opened, [("C:\\j\\x", False)], "File Explorer shows the path that the page showed")
        self.assertEqual(pc.looked, ["C:\\", "C:\\j", "D:\\", "D:\\real", "D:\\real\\deep", "C:\\j\\x"])
        for leads_to in ("\\\\?\\UNC\\server\\share", "\\\\server\\share", "\\\\?\\Volume{0a}\\", "relative", "D:\\x:y"):
            pc = Asked(there, {"C:\\j": leads_to})
            self.refused("link", pc.files(), "C:\\j\\x")
            self.assertEqual(pc.looked, ["C:\\", "C:\\j"])

    def test_a_junction_does_not_hide_a_link_or_a_drive(self):
        pc = Asked({"C:\\j": state(tag=JUNCTION), "C:\\a\\s": state(stat.S_IFLNK, SYMLINK)}, {"C:\\j": "\\\\?\\C:\\a\\s\\deep"})
        self.refused("link", pc.files(), "C:\\j\\x")
        self.assertEqual(pc.looked[-1], "C:\\a\\s", "nothing went through the link")
        for sort in ("network", "other"):
            pc = Asked({"C:\\j": state(tag=JUNCTION)}, {"C:\\j": "\\\\?\\Z:\\x"}, {"Z": sort})
            self.refused("link", pc.files(), "C:\\j")
            self.assertNotIn("Z:\\", pc.looked)

    def test_junctions_in_a_circle_or_without_end(self):
        pc = Asked({"C:\\j": state(tag=JUNCTION)}, {"C:\\j": "\\\\?\\C:\\j\\x"})
        self.refused("link", pc.files(), "C:\\j")
        self.assertLess(len(pc.looked), 40)
        many = ["C:\\" + "\\".join("j%d" % i for i in range(n + 1)) for n in range(places.MAX_JUNCTIONS + 1)]  # one below the other
        pc = Asked({j: state(tag=JUNCTION) for j in many}, dict.fromkeys(many, "\\\\?\\D:\\x"))
        pc.files().open(many[-2], True)
        self.refused("link", pc.files(), many[-1])

    def test_real_links(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            real, opened = Path(d, "real", "deep"), []
            real.mkdir(parents=True)
            Path(real, "x.exe").write_bytes(b"")
            _winapi.CreateJunction(str(real), d + "\\junction")
            Path(d, "way").mkdir()
            linked = True
            try:
                os.symlink(Path(d, "real"), d + "\\way\\link", target_is_directory=True)
                os.symlink(real / "x.exe", d + "\\way\\x.exe")
            except OSError as e:  # Windows gives this right to few accounts. The tests above need none, and CI has it
                if e.winerror != 1314 or os.environ.get("CI"):
                    raise
                linked = False
            files = places.Files(describe=fail, start=lambda path, select: opened.append(path))
            files.open(d + "\\junction", True)
            files.open(d + "\\junction\\x.exe", False)
            self.assertEqual(opened, [d + "\\junction", d + "\\junction\\x.exe"])
            if linked:
                _winapi.CreateJunction(d + "\\way\\link\\deep", d + "\\hidden")
                self.assertTrue(os.path.isfile(d + "\\hidden\\x.exe"), "Windows itself goes through both")
                for path, folder in (("way\\link", True), ("way\\link\\deep", True), ("way\\link\\deep\\x.exe", False), ("way\\x.exe", False), ("hidden", True), ("hidden\\x.exe", False)):
                    self.refused("link", files, d + "\\" + path, folder)
                os.rmdir(d + "\\hidden")
            os.rmdir(d + "\\junction")
            self.assertEqual(len(opened), 2)


class Kernel:
    """What Windows says about drive letters. {letter: (what it stands for, its type)}"""

    def __init__(self, **drives):
        self.drives, self.typed = drives, []
        self.QueryDosDeviceW = lambda name, out, size: self._name(name, out)
        self.GetDriveTypeW = lambda root: self.typed.append(root) or self.drives[root[0]][1]

    def _name(self, name, out):
        if name[0] not in self.drives:
            return 0
        out.value = self.drives[name[0]][0]
        return len(out.value) + 2


def block(name, value=b"", inside=(), units=None):
    """One block of version information, as a compiler writes it."""
    out = name.encode("utf-16-le") + b"\0\0"
    out = b"\0" * 6 + out + b"\0" * (-(6 + len(out)) % 4) + value
    for one in inside:
        out += b"\0" * (-len(out) % 4) + one
    return struct.pack("<3H", len(out), len(value) if units is None else units, 1) + out[6:]


def text(name, said):
    return block(name, said.encode("utf-16-le") + b"\0\0", units=len(said) + 1)


def version(**tables):
    """{language and code page: {name: text}}"""
    return block("VS_VERSION_INFO", b"\xbd\x04\xef\xfe" + b"\0" * 48, [
        block("VarFileInfo", inside=[block("Translation", b"\x07\x04\xb0\x04")]),
        block("StringFileInfo", inside=[block(name[1:], inside=[text(k, v) for k, v in of.items()]) for name, of in tables.items()])])


def program(*versions, bits=64, sort=16, empty=0):
    """The smallest program that holds this version information. versions: (language, its bytes). empty: how many parts without content it has as well"""
    at, more = 0x1000, 240 if bits == 64 else 224
    tree = struct.pack("<12x2H2I", 0, 1, sort, 0x80000018) + struct.pack("<12x2H2I", 0, 1, 1, 0x80000030) + struct.pack("<12x2H", 0, len(versions))
    first = 0x30 + 16 + 8 * len(versions)
    places_, data, held = b"", b"", first + 16 * len(versions)
    for i, (language, of) in enumerate(versions):
        tree += struct.pack("<2I", language, first + 16 * i)
        places_ += struct.pack("<4I", at + held + len(data), len(of), 0, 0)
        data += of + b"\0" * (-len(of) % 4)
    whole = tree + places_ + data
    head = b"MZ" + b"\0" * 58 + struct.pack("<I", 64) + struct.pack("<4s2H12x2H", b"PE\0\0", 0x8664, 1 + empty, more, 0)
    options = bytearray(more)
    struct.pack_into("<H", options, 0, 0x20B if bits == 64 else 0x10B)
    struct.pack_into("<2I", options, (112 if bits == 64 else 96) + 16, at, len(whole))
    start = len(head) + more + 40 * (1 + empty)
    return head + bytes(options) + b"\0" * 40 * empty + struct.pack("<8s4I16x", b".rsrc", len(whole), at, len(whole), start) + whole


class WhatAFileSays(unittest.TestCase):

    @staticmethod
    def said(data):
        return fileinfo.description(io.BytesIO(data))

    def test_what_stands_in_a_program(self):
        good = version(_040904B0={"CompanyName": "Somebody", "FileDescription": "A small tool", "FileVersion": "1"})
        for bits in (32, 64):
            self.assertEqual(self.said(program((0x409, good), bits=bits)), "A small tool")
        self.assertEqual(self.said(program((0x407, version(_040704B0={"FileDescription": "Ein Werkzeug"})))), "Ein Werkzeug")
        self.assertEqual(self.said(program((0x407, version(_040704B0={"FileDescription": "Ein Werkzeug"})), (0x409, good))), "A small tool", "English first, like the page")
        self.assertEqual(self.said(program((0x409, version(_040904B0={"FileDescription": "Box"})), (0, good))), "A small tool", "a setup program can hold both, and Windows takes this one")
        self.assertEqual(self.said(program((0, version(_040704B0={"FileDescription": "Ein Werkzeug"}, _040904E4={"FileDescription": "A tool"})))), "A tool")
        self.assertEqual(self.said(program((0x409, version(_040904B0={"FileDescription": "  "})), (0x407, version(_040704B0={"FileDescription": "Etwas"})))), "Etwas", "not an empty one")
        self.assertEqual(self.said(program((0x409, version(_040904B0={"FileDescription": "Caf\u00e9 \u65e5\u672c \U0001f600"})))), "Caf\u00e9 \u65e5\u672c \U0001f600")

    def test_a_file_that_says_nothing(self):
        silent = version(_040904B0={"CompanyName": "Somebody"})
        for data in (b"", b"MZ", b"MZ" + b"x" * 5000, b"\0" * 5000, b"\xff" * 5000, program(), program((0x409, silent)), program((0x409, b"")), program((0x409, b"\xff" * 900)),
                     program((0x409, version()), sort=3)):
            self.assertIsNone(self.said(data))

    def test_a_file_that_is_cut_off_or_changed_ends_nothing(self):
        """Whatever stands in a file, it says something or nothing, soon, and never an error. The random numbers are fixed."""
        good = program((0x409, version(_040904B0={"FileDescription": "A small tool", "FileVersion": "1"})))
        for end in range(len(good)):
            self.assertIn(self.said(good[:end]), (None, "A small tool", *("A small tool"[:n] for n in range(12))))
        chance = random.Random(5)
        for _ in range(3000):
            data = bytearray(good)
            for _ in range(chance.randint(1, 4)):
                at = chance.randrange(len(data) - 4)
                data[at:at + 4] = chance.choice((b"\0\0\0\0", b"\xff\xff\xff\xff", b"\xff\xff\xff\x7f", b"\1\0\0\x80", chance.randbytes(4)))
            said = self.said(bytes(data))
            self.assertTrue(said is None or isinstance(said, str))

    def test_a_file_cannot_keep_it_busy(self):
        """Every reading and every stop would wait for it, because Python does one thing at a time."""
        good, silent = version(_040904B0={"FileDescription": "A small tool"}), version(_040704B0={"CompanyName": "Somebody"})
        self.assertEqual(self.said(program((0x409, good), empty=fileinfo.MOST_SECTIONS - 1)), "A small tool")
        self.assertIsNone(self.said(program((0x409, good), empty=fileinfo.MOST_SECTIONS)))
        many = [(0x407, silent)] * 300
        with mock.patch.object(fileinfo, "_said", side_effect=fileinfo._said) as looked:
            self.assertIsNone(self.said(program(*many)))
        self.assertEqual(looked.call_count, fileinfo.MOST_LANGUAGES)
        self.assertEqual(self.said(program(*many, (0x409, good))), "A small tool", "English is found among any number")

    def test_a_drive_that_fails_is_not_a_file_that_says_nothing(self):
        class Broken(io.BytesIO):
            def read(self, size=-1):
                raise OSError(121, "no")
        with self.assertRaises(OSError):
            fileinfo.description(Broken())


class OfWindows(unittest.TestCase):

    def test_the_own_files_are_full_paths(self):
        with mock.patch.dict(os.environ, {paths.ENV_HOME: "some\\..\\folder"}):
            folder = os.path.join(os.getcwd(), "folder")
            self.assertEqual(paths.own_files(), {"folder": folder, "database": folder + "\\monitor.db", "log": folder + "\\collector.log"})

    def test_what_a_drive_letter_stands_for(self):
        kernel = Kernel(C=("\\Device\\HarddiskVolume3", 3), G=("\\Device\\Volume{0a}", 3), U=("\\Device\\HarddiskVolume9", 2), D=("\\Device\\CdRom0", 5), N=("\\Device\\Odd", 4),
                        Z=("\\Device\\LanmanRedirector\\;Z:000\\server\\share", 3), W=("\\Device\\Mup\\server\\share", 3), Y=("\\??\\UNC\\server\\share", 3), S=("\\??\\C:\\x", 3))
        with mock.patch.object(machine, "_kernel32", lambda: kernel):
            self.assertEqual({d: machine.drive_sort(d) for d in "CGUDNZWYSQ"},
                             {"C": "fixed", "G": "fixed", "U": "other", "D": "other", "N": "network", "Z": "network", "W": "network", "Y": "network", "S": "other", "Q": "other"})
        self.assertEqual(kernel.typed, ["C:\\", "G:\\", "U:\\", "D:\\", "N:\\"], "a network place and a letter for a folder are not asked at all")

    def test_the_real_drive_of_windows(self):
        self.assertEqual(machine.drive_sort(self.windows()[0]), "fixed")

    @staticmethod
    def windows():
        out = ctypes.create_unicode_buffer(260)
        ctypes.WinDLL("kernel32").GetSystemWindowsDirectoryW(out, 260)
        return out.value

    def test_the_description_of_a_real_program(self):
        path = self.windows() + "\\explorer.exe"
        text = machine.file_description(path)
        self.assertTrue(text and "xplorer" in text, text)
        self.assertEqual(places.Files(start=fail).about([path]), [(text, None)], "through all checks, with the real functions")
        self.assertTrue(machine.file_description(self.windows() + "\\System32\\cmd.exe"))

    def test_no_other_file_is_opened_for_it(self):
        """Windows' own function also opens a language file in a folder beside the program. A link there could lead to another computer."""
        path, opened = self.windows() + "\\System32\\cmd.exe", []
        real = open
        with mock.patch.object(builtins, "open", lambda *args, **more: opened.append(args) or real(*args, **more)):
            self.assertTrue(machine.file_description(path))
        self.assertEqual(opened, [(path, "rb")])
        code = Path(machine.__file__).read_text(encoding="utf-8")
        self.assertNotRegex(code, "GetFileVersionInfo|LoadLibrary", "both can open a language file")

    def started(self, path, select):
        run = collections.namedtuple("Run", "wait")(lambda: 1)
        with mock.patch.object(machine.subprocess, "Popen", return_value=run) as made, mock.patch.dict(os.environ, {"SystemRoot": "C:\\elsewhere", "windir": "C:\\elsewhere", "PATH": ""}):
            machine.start_explorer(path, select)
        return made.call_args

    def test_the_command_that_starts_file_explorer(self):
        program = self.windows() + "\\explorer.exe"
        self.assertTrue(os.path.isfile(program))
        for path in ("C:\\", "C:\\a,b", "C:\\a, b,c\\x y.exe", "C:\\a & b\\100%\\%TEMP%\\^x^", "C:\\caf\u00e9 \u00f1\\\u65e5\u672c", "C:\\-x\\,root,y"):
            for select in (False, True):
                call = self.started(path, select)
                self.assertEqual(call.args, ('"%s" %s"%s"' % (program, "/select," if select else "", path),))
                self.assertEqual({k: call.kwargs.get(k) for k in ("executable", "cwd", "shell", "env")}, {"executable": program, "cwd": self.windows(), "shell": None, "env": None})
                self.assertEqual([call.kwargs[k] for k in ("stdin", "stdout", "stderr")], [subprocess.DEVNULL] * 3, "or it would hold the input of the tray program open")

    def test_a_windows_that_does_not_name_its_folder(self):
        for answer in (0, 260, 400):
            with mock.patch.object(machine, "_kernel32", lambda: types.SimpleNamespace(GetSystemWindowsDirectoryW=lambda out, size: answer)), mock.patch.object(machine.subprocess, "Popen", fail):
                with self.assertRaises(OSError):
                    machine.start_explorer("C:\\x")


if __name__ == "__main__":
    unittest.main()
