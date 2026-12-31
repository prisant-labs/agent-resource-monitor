"""What a program file says about itself, read from its own bytes and from no other file.

Windows has functions for this, and they can also open the language file of the program, in a folder
beside it. A link there can lead to another computer, and nobody looked at it. So this reads the one
file that places.py has checked. The file can hold anything: every place in it is checked against its
end, nothing here goes in circles, and a file that makes no sense simply says nothing. The work has a
limit too, because every reading and every stop would wait for a file that keeps this busy.
"""

import struct

VERSION = 16        # the number of this sort of resource
FIRST = (0, 0x409)  # no language in particular, which Windows prefers too, and English, the language of the page
BELOW = 0x80000000  # marks a folder in the tree of resources, and not data
MOST_SECTIONS = 96  # of a file. Programs have a handful, and older versions of Windows allow no more than this
MOST_LANGUAGES = 16  # of which the text is looked for


def description(f):
    """The FileDescription of a program that is open for reading, or None. A drive that fails raises OSError."""
    try:
        for data in _versions(f):
            said = _said(data)
            if said:
                return said
    except (struct.error, ValueError, KeyError):  # no program of Windows, without this information, or cut off
        pass
    return None


def _read(f, at, size):
    f.seek(at)
    data = f.read(size)
    if len(data) < size:
        raise ValueError("cut off")
    return data


def _versions(f):
    """The version information in each language that the file has."""
    start = _read(f, 0, 64)
    if start[:2] != b"MZ":
        raise ValueError("no program")
    head = struct.unpack_from("<I", start, 60)[0]
    mark, sections, size = struct.unpack("<4s2xH12xH2x", _read(f, head, 24))
    if mark != b"PE\0\0" or sections > MOST_SECTIONS:
        raise ValueError("no program")
    more = _read(f, head + 24, size)
    # The third of the folders after the first part, which is longer in a program for 64 bit.
    tree = struct.unpack_from("<I", more, {0x10B: 96, 0x20B: 112}[struct.unpack_from("<H", more)[0]] + 16)[0]
    table = [struct.unpack_from("<4I", _read(f, head + 24 + size + 40 * i, 40), 8) for i in range(sections)]

    def place(address):
        """Where in the file something is that Windows would load at this address."""
        for length, first, held, at in table:
            if first <= address < first + max(length, held):
                return at + address - first
        raise ValueError("in no part of the file")

    root = place(tree)

    def entries(at):
        named, numbered = struct.unpack("<12x2H", _read(f, root + at, 16))
        return list(struct.iter_unpack("<2I", _read(f, root + at + 16, 8 * (named + numbered))))

    def below(at):
        if not at & BELOW:
            raise ValueError("data in place of a folder")
        return entries(at - BELOW)

    names = below(dict(entries(0))[VERSION])
    for _, at in sorted(below(names[0][1]) if names else (), key=lambda entry: FIRST.index(entry[0]) if entry[0] in FIRST else len(FIRST))[:MOST_LANGUAGES]:
        address, length = struct.unpack("<2I", _read(f, root + at, 8))
        yield _read(f, place(address), min(length, 0xFFFF))  # it states its own length in 16 bits


def _blocks(data, at, end):
    """The blocks one after the other: (name, where its value starts, how long that is, where the block ends)."""
    while at + 6 <= end:
        length, value, _ = struct.unpack_from("<3H", data, at)
        stop = min(at + length, end)
        if length < 6:
            return
        name = after = at + 6
        while after + 2 <= stop and data[after:after + 2] != b"\0\0":
            after += 2
        yield data[name:after].decode("utf-16-le", "replace"), after + 5 & ~3, value, stop
        at = at + length + 3 & ~3


def _said(data):
    tables = [(name, at, end) for _, start, length, stop in list(_blocks(data, 0, len(data)))[:1]
              for part, first, _, last in _blocks(data, start + length + 3 & ~3, stop) if part == "StringFileInfo"
              for name, at, _, end in _blocks(data, first, last)]
    for _, first, last in sorted(tables, key=lambda table: not table[0].startswith("0409")):
        for name, at, _, end in _blocks(data, first, last):
            text = data[at:max(at, end)].decode("utf-16-le", "replace").split("\0")[0].strip()
            if name == "FileDescription" and text:
                return text
    return None
