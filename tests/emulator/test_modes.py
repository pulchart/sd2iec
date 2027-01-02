"""The extension modes: how a file is named on the card and what the C64 sees.

The tables hold the rules of README.md. Change them together with the firmware.
"""

import itertools
import random

from boards import needs
from images import D64
from sd2iec import TestCase, each

OLD = b"\x01\x08" + random.Random(1).randbytes(60)
NEW = b"\x01\x08" + random.Random(2).randbytes(30)

TYPES = {"P": "PRG", "S": "SEQ", "U": "USR", "L": "REL"}

# A file saved on the C64: name, type and its name on the card in XE0 to XE5
SAVED = [
    ("FOO", "P", "foo", "foo", "foo.P00", "foo", "foo.PRG", "FOO.PRG"),
    ("FOO", "S", "foo", "foo.S00", "foo.S00", "foo.SEQ", "foo.SEQ", "FOO.SEQ"),
    ("FOO", "U", "foo", "foo.U00", "foo.U00", "foo.USR", "foo.USR", "FOO.USR"),
    ("A.B", "P", "a.b", "a.b", "a_b.P00", "a.b", "a.b.PRG", "A.B.PRG"),
    ("A.B", "S", "a.b", "a_b.S00", "a_b.S00", "a.b.SEQ", "a.b.SEQ", "A.B.SEQ"),
    ("SIXTEEN LETTERS!", "P", "sixteen letters!", "sixteen letters!", "sixteen letters!.P00",
     "sixteen letters!", "sixteen letters!.PRG", "SIXTEEN LETTERS!.PRG"),
    # FAT can't store these, they need a header or an escape in every mode
    ("A<B", "P") + 5 * ("a_b.P00",) + ("A{3C}B.PRG",),
    ("A/B", "S") + 5 * ("a_b.S00",) + ("A{2F}B.SEQ",),
    ("END.", "P") + 5 * ("end_.P00",) + ("END{2E}.PRG",),
    ("CON", "P") + 5 * ("_on.P00",) + ("{}CON.PRG",),
    # shifted letters
    ("\xc1BC", "P", "Abc", "Abc", "Abc.P00", "Abc", "Abc.PRG", "{C1}BC.PRG"),
    # disk images keep their name
    ("DISK.D64", "P") + 5 * ("disk.d64",) + ("DISK.D64",),
]

# R:new=old: name, type, new name and the file on the card. A header stays, 33
# means that the plain file can't have this name.
RENAMED = [
    ("FOO", "P", "BAR", "bar", "bar", "bar.P00", "bar", "bar.PRG", "BAR.PRG"),
    ("FOO", "S", "BAR", "bar", "bar.S00", "bar.S00", "bar.SEQ", "bar.SEQ", "BAR.SEQ"),
    ("A<B", "S", "BAR") + 5 * ("bar.S00",) + ("BAR.SEQ",),
    ("FOO", "P", "A<B", 33, 33, "a_b.P00", 33, "a_b.P00", "A{3C}B.PRG"),
    ("FOO", "S", "A<B", 33, "a_b.S00", "a_b.S00", "a_b.S00", "a_b.S00", "A{3C}B.SEQ"),
]

# A file that is on the card, from a PC or from another mode, and what the
# C64 sees with XE-, with XE+ and in XE5.
SEEN = [
    ("foo", "FOO,P", "FOO,P", "FOO,P"),
    ("FOO", "FOO,P", "FOO,P", "FOO,P"),
    ("FOO.PRG", "FOO.PRG,P", "FOO,P", "FOO,P"),
    ("foo.prg", "FOO.PRG,P", "FOO,P", "FOO,P"),
    ("foo.PRG", "FOO.\xd0\xd2\xc7,P", "FOO,P", "FOO,P"),
    ("foo.seq", "FOO.SEQ,P", "FOO,S", "FOO,S"),
    ("foo.usr", "FOO.USR,P", "FOO,U", "FOO,U"),
    ("Game.prg", "\xc7AME.PRG,P", "\xc7AME,P", "GAME,P"),
    ("readme.txt", "README.TXT,P", "README.TXT,P", "README.TXT,P"),
    ("a.b.c", "A.B.C,P", "A.B.C,P", "A.B.C,P"),
    ("two words.prg", "TWO WORDS.PRG,P", "TWO WORDS,P", "TWO WORDS,P"),
    ("disk.d64", "DISK.D64,P", "DISK.D64,P", "DISK.D64,P"),
    ("A{3C}B.PRG", "A{3C}B.PRG,P", "A{3C}B,P", "A<B,P"),
    ("{}CON.SEQ", "{}CON.SEQ,P", "{}CON,S", "CON,S"),
    # more than 16 letters: the short name of FAT, \xff is the pi for ~
    ("a name of a readme.txt", "ANAMEO\xff1.TXT,P", "ANAMEO\xff1.TXT,P", "ANAMEO\xff1.TXT,P"),
    # the name and the type come from the header
    ("a_b.P00", "A<B,P", "A<B,P", "A<B,P"),
    ("other.s00", "A<B,S", "A<B,S", "A<B,S"),
]


def x00(name, data):
    """Return the data with the header of an x00 file."""
    return b"C64File\0" + name.encode("latin-1").ljust(18, b"\0") + data


def shown(file, filetype):
    """Return the type in the listing, a plain file has no place for it."""
    return TYPES[filetype] if file[-4:-3] == "." and file[-3:].lower() != "d64" else "PRG"


@needs("XE5")
class Names(TestCase):
    """How XE0 to XE5 name the files on the card."""

    def mode(self, mode, files=None):
        dev = self.start({} if files is None else files)
        self.assertStatus(dev.command(8, "XE%d" % mode), 3)
        return dev

    def assertFile(self, file, name, data):
        """Check the only file on the card, name is the one for the header."""
        self.assertEqual(self.card.names(), [file])
        if file.endswith("00"):
            data = x00(name, data)
        self.assertEqual(self.card.read(file), data)

    @each(0, 1, 2, 3, 4, 5)
    def test_save(self, mode):
        """XE{} saves files with the names of the table and reads them again."""
        for name, filetype, *files in SAVED:
            with self.subTest(name=name, type=filetype):
                dev = self.mode(mode)
                full = name + "," + filetype
                self.assertStatus(dev.save(8, full, OLD), 0)
                self.assertFile(files[mode], name, OLD)
                self.assertEqual(dev.directory(8)[1], {name: shown(files[mode], filetype)})
                self.assertEqual(dev.load(8, full), OLD)

    @each(0, 1, 2, 3, 4, 5)
    def test_change(self, mode):
        """XE{} overwrites, appends to and scratches a file and leaves no second one."""
        for name, filetype, *files in SAVED:
            with self.subTest(name=name, type=filetype):
                dev = self.mode(mode)
                full = name + "," + filetype
                dev.save(8, full, OLD)
                self.assertStatus(dev.save(8, full, NEW), 63)
                self.assertFile(files[mode], name, OLD)
                self.assertStatus(dev.save(8, "@:" + full, NEW), 0)
                self.assertFile(files[mode], name, NEW)
                dev.open(8, 2, full + ",A")
                dev.write(8, 2, OLD)
                dev.close(8, 2)
                self.assertFile(files[mode], name, NEW + OLD)
                self.assertStatus(dev.command(8, "S:" + name), 1)
                self.assertEqual(self.card.names(), [])

    @each(0, 1, 2, 3, 4, 5)
    def test_copy(self, mode):
        """XE{} names a copy like a saved file."""
        for name, filetype, *files in SAVED:
            if mode == 0 and filetype != "P":
                continue    # the source has no type to copy
            with self.subTest(name=name, type=filetype):
                dev = self.mode(mode)
                dev.save(8, "FROM," + filetype, OLD)
                self.assertStatus(dev.command(8, "C:%s=FROM" % name), 0)
                self.assertStatus(dev.command(8, "S:FROM"), 1)
                self.assertFile(files[mode], name, OLD)

    @each(0, 1, 2, 3, 4, 5)
    def test_rename(self, mode):
        """XE{} renames files as in the table."""
        for old, filetype, new, *files in RENAMED:
            with self.subTest(old=old, type=filetype, new=new):
                dev = self.mode(mode)
                dev.save(8, old + "," + filetype, OLD)
                before = self.card.names()
                dev.save(8, "TAKEN", NEW)
                self.assertStatus(dev.command(8, "R:TAKEN=" + old), 63)
                self.assertStatus(dev.command(8, "S:TAKEN"), 1)
                self.assertFile(before[0], old, OLD)
                if files[mode] == 33:
                    self.assertStatus(dev.command(8, "R:%s=%s" % (new, old)), 33)
                    self.assertFile(before[0], old, OLD)
                    continue
                self.assertStatus(dev.command(8, "R:%s=%s" % (new, old)), 0)
                self.assertFile(files[mode], new, OLD)
                self.assertEqual(dev.load(8, new + "," + filetype), OLD)

    def test_relative_file(self):
        """A REL file keeps its record length and its type, except in XE0."""
        for mode, file in enumerate(["rec", "rec.R00", "rec.R00", "rec.REL", "rec.REL",
                                     "REC.REL"]):
            with self.subTest(mode=mode):
                dev = self.mode(mode)
                dev.open(8, 2, "REC,L,\x14")
                self.assertStatus(dev.status(8), 0)
                dev.write(8, 2, "HELLO")
                dev.close(8, 2)
                self.assertEqual(self.card.names(), [file])
                stored = self.card.read(file)
                if mode in (1, 2):
                    self.assertEqual(stored[:26], b"C64File\0REC".ljust(25, b"\0") + b"\x14")
                    stored = stored[26:]
                else:
                    self.assertEqual(stored[:1], b"\x14")
                    stored = stored[1:]
                self.assertEqual(stored, b"HELLO".ljust(20, b"\0"))
                self.assertEqual(dev.directory(8)[1], {"REC": shown(file, "L")})

    @each(0, 1, 2, 3, 4, 5)
    def test_load_after_save(self, mode):
        """LOAD"*" after SAVE gives the saved file in XE{}."""
        dev = self.mode(mode, {"OTHER": OLD})
        for name in "FILE", "A/B", "CON", "\xc1b":
            self.assertStatus(dev.save(8, ":" + name, NEW), 0)
            self.assertEqual(dev.load(8, "*"), NEW)
            self.assertEqual(dev.load(8, "*"), NEW)
            self.assertStatus(dev.status(8), 0)

    @each("XE0", "XE3", "XE4")
    def test_load_after_save_with_an_extension(self, mode):
        """LOAD"*" finds FOO.PRG after SAVE also if {} hides the extension."""
        dev = self.start({"AAA": OLD})
        dev.command(8, mode)
        self.assertStatus(dev.save(8, "FOO.PRG", NEW), 0)
        self.assertEqual(dev.load(8, "*"), NEW)

    @each(0, 1, 2, 3, 4, 5)
    def test_load_after_scratch(self, mode):
        """LOAD"*" after the saved file was deleted gives 62 in XE{}, not another file."""
        dev = self.mode(mode, {"AAA": OLD})
        self.assertStatus(dev.save(8, "FILE", NEW), 0)
        self.assertStatus(dev.command(8, "S:FILE"), 1)
        self.assertIsNone(dev.load(8, "*"))
        self.assertStatus(dev.status(8), 62)

    def test_load_after_replace(self):
        """LOAD"*" after SAVE"@:FOO*" gives the new file, which has no extension here."""
        dev = self.start({"AAA": OLD, "FOOBAR.PRG": OLD})
        for command in "XE4", "XE+", "XE0", "XE+":
            dev.command(8, command)
        self.assertStatus(dev.save(8, "@:FOO*", NEW), 0)
        self.assertEqual(dev.load(8, "*"), NEW)

    @each(0, 1, 2, 3, 4, 5)
    def test_change_an_open_file(self, mode):
        """A file cannot be renamed, deleted or get a type while it is written in XE{}."""
        dev = self.mode(mode, {"OTHER": OLD, "FILE": OLD})
        names = "FILE", "NEW"
        dev.open(8, 2, "FILE,P,A")
        dev.open(8, 3, "NEW,P,W")
        for channel in 2, 3:
            dev.write(8, channel, NEW)
        for name in names:
            for command in "ET:%s,S", "R:SIXTEENCHARNAMEX=%s", "S:%s":
                # a new x00 file has no header yet, so this name is not found
                self.assertStatus(dev.command(8, command % name), 62 if (mode, name, command[0]) in
                                  ((2, "NEW", "E"), (2, "NEW", "R")) else 1 if (mode, name) == (2, "NEW") else 60)
            for how in "A", "M":
                dev.open(8, 4, name + ",P," + how)
                self.assertStatus(dev.status(8), 62 if (mode, name) == (2, "NEW") else 60)
                dev.close(8, 4)
        self.assertStatus(dev.command(8, "R:RENAMED=OTHER"), 0)
        self.assertStatus(dev.save(8, "THIRD", b"third"), 0)
        for channel in 2, 3:
            dev.close(8, channel)
            self.assertStatus(dev.status(8), 0)
        for name, data in ("FILE", OLD + NEW), ("NEW", NEW), ("THIRD", b"third"), ("RENAMED", OLD):
            self.assertEqual(dev.load(8, name), data)
        self.assertStatus(dev.command(8, "R:SIXTEENCHARNAMEX=NEW"), 0)

    @each(1, 2, 3, 4, 5)
    def test_load_and_save_over_a_rel_file(self, mode):
        """LOAD and SAVE with replace refuse a REL file and leave the card alone in XE{}."""
        dev = self.mode(mode)
        self.write_rel(dev, 2)
        before = {name: self.card.read(name) for name in self.card.names()}
        for name in "REC", "REC,L":
            self.assertIsNone(dev.load(8, name))
            self.assertStatus(dev.status(8), 64)
        self.assertStatus(dev.save(8, "@:REC", NEW), 64)
        self.power_off()
        self.assertEqual({name: self.card.read(name) for name in self.card.names()}, before)

    @each(1, 2, 3, 4, 5)
    def test_locked_rel(self, mode):
        """A locked REL file can be read in XE{}, but not written."""
        self.write_rel(self.mode(mode), 3)
        self.power_off()
        file, = self.card.names()
        self.card.read_only(file)
        before = self.card.read(file)
        dev = self.start()
        dev.command(8, "XE%d" % mode)
        dev.open(8, 2, "REC,L")
        self.assertStatus(dev.status(8), 0)
        for record in 3, 1, 2:
            dev.write(8, 15, b"P\x62" + bytes([record, 0, 1]))
            self.assertEqual(dev.read(8, 2), b"RECORD %d" % record)
        self.assertFalse(dev.try_write(8, 2, "NEW"))
        dev.close(8, 2)
        self.power_off()
        self.assertEqual(self.card.read(file), before)

    @each(1, 2, 3, 4, 5)
    def test_copy_rel(self, mode):
        """C copies one or more REL files in XE{}, the records stay the same."""
        dev = self.mode(mode, {"DATA": OLD})
        self.write_rel(dev, 40)
        self.assertStatus(dev.command(8, "C:COPY=REC"), 0)
        dev.open(8, 2, b"EMPTY,L,\x14")
        dev.close(8, 2)
        self.assertStatus(dev.command(8, "C:TWICE=EMPTY,REC,EMPTY,REC"), 0)
        self.assertStatus(dev.command(8, "C:MIXED=REC,DATA"), 64)
        self.assertEqual({n: t for n, t in dev.directory(8)[1].items() if n in ("COPY", "TWICE")}, {"COPY": "REL", "TWICE": "REL"})
        for name, records in ("COPY", 40), ("TWICE", 80):
            dev.open(8, 2, name + ",L")
            for record in 1, 2, records // 2 + 1, records:
                dev.write(8, 15, b"P\x62" + bytes([record, 0, 1]))
                self.assertEqual(dev.read(8, 2), b"RECORD %d" % ((record - 1) % 40 + 1))
            dev.write(8, 15, b"P\x62" + bytes([records + 2, 0, 1]))
            self.assertStatus(dev.status(8), 50)
            dev.close(8, 2)

    def write_rel(self, dev, records):
        dev.open(8, 2, "REC,L,\x14")
        for record in range(1, records + 1):
            dev.write(8, 15, b"P\x62" + bytes([record, 0, 1]))
            dev.write(8, 2, b"RECORD %d" % record)
        dev.close(8, 2)
        self.assertStatus(dev.status(8), 0)

    def test_record_length(self):
        """The longest record has 254 bytes, a file with another length is no REL file."""
        dev = self.start({"LONG.REL": b"\xff" * 600, "NONE.REL": b"\0" * 600, "An empty one.REL": b""})
        dev.command(8, "XE4")
        for name in "LONG", "NONE", "\xc1N EMPTY ONE":
            dev.open(8, 2, name + ",L")
            self.assertStatus(dev.status(8), 64)
            dev.close(8, 2)
        dev.open(8, 2, b"REC,L,\xff")
        self.assertStatus(dev.status(8), 31)
        dev.close(8, 2)
        dev.open(8, 2, b"REC,L,\xfe")
        dev.write(8, 15, b"P\x62\3\0\1")
        dev.write(8, 2, bytes(range(1, 255)))
        dev.close(8, 2)
        self.assertStatus(dev.status(8), 0)
        self.assertEqual(self.card.read("rec.REL")[1 + 508:], bytes(range(1, 255)))

    @each(0, 1, 2, 3, 4, 5)
    def test_directory(self, mode):
        """XE{} makes directories, only XE5 takes names FAT can't store."""
        dev = self.mode(mode)
        for name in "SUB", "D.PRG":
            self.assertStatus(dev.command(8, "MD:" + name), 0)
        self.assertStatus(dev.command(8, "MD:A<B"), 0 if mode == 5 else 33)
        names = ["SUB", "D.PRG{}", "A{3C}B"] if mode == 5 else ["sub", "d.prg"]
        self.assertEqual(self.card.names(), names)
        seen = {"SUB", "D.PRG", "A<B"} if mode == 5 else {"SUB", "D.PRG"}
        self.assertEqual(dev.directory(8)[1], dict.fromkeys(seen, "DIR"))
        for name in seen:
            self.assertStatus(dev.command(8, "CD:" + name), 0)
            self.assertStatus(dev.command(8, "CD_"), 0)
            self.assertStatus(dev.command(8, "RD:" + name), 1)

    @each(0, 1, 2, 3, 4, 5)
    def test_seen(self, mode):
        """XE{} shows the files of a PC and of the other modes as in the table."""
        for file, plain, hidden, escaped in SEEN:
            with self.subTest(file):
                header = file[-2:] == "00"
                dev = self.mode(mode, {file: x00("A<B", OLD) if header else OLD})
                expected = escaped if mode == 5 else hidden if mode > 2 else plain
                self.check_seen(dev, expected)
                if mode < 5:
                    dev.command(8, "XE+")
                    self.check_seen(dev, hidden)
                    dev.command(8, "XE-")
                    self.check_seen(dev, plain)

    def check_seen(self, dev, expected):
        name, filetype = expected.split(",")
        self.assertEqual(dev.directory(8)[1], {name: TYPES[filetype]})
        self.assertEqual(dev.load(8, expected), OLD)

    @each(0, 1, 2, 3, 4, 5)
    def test_file_of_another_mode(self, mode):
        """XE{} overwrites, renames and scratches the files of the other modes."""
        for other in range(6):
            with self.subTest(other=other):
                dev = self.mode(other)
                dev.save(8, "FOO,S", OLD)
                dev.command(8, "XE%d" % mode)
                dev.command(8, "XE+" if mode > 2 else "XE-")
                (name, filetype), = dev.directory(8)[1].items()
                self.assertStatus(dev.save(8, "@:%s,%s" % (name, filetype[0]), NEW), 0)
                self.assertEqual(dev.directory(8)[1], {name: "PRG" if mode == 0 else filetype})
                self.assertStatus(dev.command(8, "R:BAR=" + name), 0)
                self.assertEqual(dev.directory(8)[1], {"BAR": "PRG" if mode == 0 else filetype})
                self.assertEqual(dev.load(8, "BAR," + filetype[0]), NEW)
                self.assertStatus(dev.command(8, "S:BAR"), 1)
                self.assertEqual(self.card.names(), [])

    @each(0, 1, 2, 3, 4, 5)
    def test_two_files_with_one_name(self, mode):
        """XE{} changes only the first of two files that have the same name on the C64."""
        files = {"foo": OLD, "foo.PRG": OLD[:9]}
        dev = self.mode(mode, files)
        self.assertEqual(dev.load(8, "FOO"), OLD)
        self.assertStatus(dev.save(8, "FOO", NEW), 63)
        self.assertStatus(dev.command(8, "R:BAR=FOO"), 0)
        self.assertEqual(self.card.read("BAR"), OLD)
        self.assertEqual(self.card.read("foo.PRG"), OLD[:9])
        dev = self.mode(mode, files)
        status = dev.save(8, "@:FOO", NEW)
        self.assertEqual(self.card.read("foo.PRG"), OLD[:9])
        if mode < 4:
            self.assertStatus(status, 0)
            self.assertEqual(dev.load(8, "FOO"), NEW)
        else:       # the new file would be foo.PRG
            self.assertStatus(status, 63)
            self.assertEqual(dev.load(8, "FOO"), OLD)

    def test_hiding_stays_on(self):
        """XE3 to XE5 turn XE+ on, it stays on in the other modes until XE-."""
        dev = self.mode(1, {"foo.seq": OLD})
        for command, seen in (("XE1", {"FOO.SEQ": "PRG"}), ("XE3", {"FOO": "SEQ"}),
                              ("XE1", {"FOO": "SEQ"}), ("XE-", {"FOO.SEQ": "PRG"}),
                              ("XE4", {"FOO": "SEQ"}), ("XE-", {"FOO.SEQ": "PRG"}),
                              ("XE5", {"FOO": "SEQ"})):
            dev.command(8, command)
            self.assertEqual(dev.directory(8)[1], seen, command)

    @each(0, 1, 2, 3, 4, 5)
    def test_save_with_an_extension(self, mode):
        """XE{} saves GAME.PRG, only in XE3 it lists as GAME."""
        dev = self.mode(mode)
        self.assertStatus(dev.save(8, "GAME.PRG", OLD), 0)
        self.assertEqual(dev.directory(8)[1], {"GAME" if mode == 3 else "GAME.PRG": "PRG"})

    def test_file_without_header(self):
        """A .p00 file without the header is a normal file."""
        for file, data in (("FAKE.P00", OLD), ("fake.p00", OLD), ("fake.p00", b"\x01\x08HI"),
                           ("fake.s00", OLD), ("fake.r00", OLD),
                           ("fake.p00", b"C64File\0SHORT")):
            with self.subTest(file=file, size=len(data)):
                dev = self.start({"a_b.P00": x00("A<B", NEW), file: data})
                self.assertEqual(dev.directory(8)[1], {"A<B": "PRG", file.upper(): "PRG"})
                self.assertEqual(dev.load(8, file.upper()), data)

    def test_replace_an_invalid_name(self):
        """@: keeps the old file if FAT can't store the name of the new one."""
        for mode in 2, 4:
            with self.subTest(mode=mode):
                dev = self.mode(2)
                dev.save(8, "FOO", OLD)
                self.assertStatus(dev.command(8, "R:A<B.D64=FOO"), 0)
                dev.command(8, "XE%d" % mode)
                before = self.tree()
                self.assertStatus(dev.save(8, "@:A<B.D64", NEW), 33)
                self.assertEqual(self.tree(), before)
        dev = self.mode(5, {"{}.PRG": OLD})
        self.assertStatus(dev.save(8, "@:*", NEW), 33)
        self.assertEqual(self.tree(), {"{}.PRG": OLD})

    def test_long_name(self):
        """R with a name of any length gives a status and keeps the file."""
        for length in 17, 45, 46, 60, 100:
            with self.subTest(length=length):
                dev = self.start({"foo": OLD})
                dev.command(8, "R:%s=FOO" % ("A" * length))
                self.assertStatus(dev.status(8), 0)
                self.assertEqual(list(self.tree().values()), [OLD])

    def test_type_of_a_disk_image(self):
        """ET does not make a disk image of an x00 file."""
        files = {"a.s00": x00("DSK.D64", OLD)}
        for more in {}, {"dsk.d64": NEW}:
            dev = self.start({**files, **more})
            self.assertStatus(dev.command(8, "ET:DSK.D64,P"), 64)
            self.assertEqual(self.tree(), {**files, **more})

    def test_x00_names(self):
        """Names that differ only in letters FAT can't store get P00, P01 and P02."""
        dev = self.mode(1)
        for name in "A<B", "A>B", "A?B":
            self.assertStatus(dev.save(8, name.replace("?", "/"), name.encode()), 0)
        self.assertEqual(self.card.names(), ["a_b.P00", "a_b.P01", "a_b.P02"])
        for name in "A<B", "A>B":
            self.assertEqual(dev.load(8, name), name.encode())

    def test_x00_numbers(self):
        """P10 follows P09 for a saved, a renamed and a converted file, after P99 it is 63."""
        taken = {"a_b.P%02d" % number: x00("X%d" % number, OLD) for number in range(10)}
        dev = self.mode(2, taken)
        self.assertStatus(dev.save(8, "A<B", NEW), 0)
        self.assertStatus(dev.save(8, "FOO", NEW), 0)
        self.assertStatus(dev.command(8, "R:A>B=FOO"), 0)
        self.assertStatus(dev.save(8, "A/B,S", NEW), 0)
        self.assertStatus(dev.command(8, "ET:A/B,P"), 0)
        self.card.write("tmp1.prg", NEW)
        dev = self.start()
        dev.command(8, "XE2")
        dev.command(8, "XE+")
        self.assertStatus(dev.command(8, "EC:A;B=TMP1"), 0)
        for file, name in ("a_b.P10", "A<B"), ("a_b.P11", "A>B"), ("a_b.P12", "A/B"), \
                          ("a_b.P13", "A;B"):
            self.assertEqual(self.card.read(file), x00(name, NEW), file)
        dev = self.mode(2, {"a_b.P%02d" % number: x00("X%d" % number, OLD) for number in range(100)})
        self.assertStatus(dev.save(8, "A<B", NEW), 63)
        self.assertEqual(len(self.card.names()), 100)

    def test_locked_mode(self):
        """XEL keeps the mode until XEU."""
        dev = self.mode(2)
        dev.command(8, "XEL")
        dev.command(8, "XE4")
        dev.save(8, "ONE", OLD)
        dev.command(8, "XEU")
        dev.command(8, "XE4")
        dev.save(8, "TWO", OLD)
        self.assertEqual(self.card.names(), ["one.P00", "two.PRG"])

    @needs("MD_CONTAINERS")
    def test_images_in_the_directory(self):
        """XI0 to XI4 show disk images and containers as files or as directories."""
        dev = self.start({"disk.d64": D64(), "disks.d1m": bytes(819200)})
        for mode, disk, container, count in ((0, "PRG", "PRG", 1), (1, "DIR", "PRG", 1),
                                             (2, "DIR", "PRG", 2), (3, "PRG", "DIR", 1),
                                             (4, "DIR", "DIR", 1)):
            with self.subTest(mode=mode):
                self.assertStatus(dev.command(8, "XI%d" % mode), 0)
                self.assertEqual(dev.directory(8)[1], {"DISK.D64": disk, "DISKS.D1M": container})
                self.assertEqual(dev.load(8, "$").count(b'"DISK.D64"'), count)

    @needs("XEB")
    def test_marked_names(self):
        """XEB+ reads the names of XE5 in the other modes, XEB1 marks them all."""
        dev = self.mode(5)
        dev.command(8, "XEB1")
        dev.save(8, "A<B,S", OLD)
        dev.save(8, "FOO,S", NEW)
        self.assertEqual(self.card.names(), ["A{3C}B.SEQ", "{}FOO.SEQ"])
        for mode in range(5):
            with self.subTest(mode=mode):
                dev.command(8, "XE%d" % mode)
                dev.command(8, "XE-")
                self.assertEqual(dev.directory(8)[1], {"A<B": "SEQ", "FOO": "SEQ"})
                self.assertEqual(dev.load(8, "A<B,S"), OLD)
                self.assertEqual(dev.load(8, "FOO,S"), NEW)

    def fill(self, dev, typed=True):
        """Save a tree of files in the current mode, plain ones only as PRG if not typed."""
        dev.save(8, "FOO", OLD)
        dev.save(8, "A<B,S", NEW)
        dev.save(8, "DISK.D64", OLD)
        dev.command(8, "MD:SUB")
        dev.command(8, "CD:SUB")
        dev.save(8, "A.B," + ("U" if typed else "P"), OLD)
        dev.save(8, "CON", NEW)
        dev.command(8, "CD_")

    def tree(self):
        """Return {name: content} of the files of fill."""
        names = self.card.names()
        folders = {name.rpartition("/")[0] for name in names}
        return {name: None if name in folders else self.card.read(name) for name in names}

    def convert(self, dev, source, target):
        """Convert the current directory with EC, in the steps of README.md."""
        dev.command(8, "XE%d" % source)
        files = dev.directory(8)[1]
        for name, filetype in files.items():
            if filetype == "DIR":
                self.assertStatus(dev.command(8, "CD:" + name), 0)
                self.convert(dev, source, target)
                self.assertStatus(dev.command(8, "CD_"), 0)
        moved = {}
        for name in files:
            status = dev.command(8, "EC:" + name)
            self.assertStatus(status, 80)
            moved[name] = status.split(",")[1]
        dev.command(8, "XE%d" % target)
        dev.command(8, "XE+")
        for name, temporary in moved.items():
            self.assertStatus(dev.command(8, "EC:%s=%s" % (name, temporary)), 0)
        dev.command(8, "XE%d" % source)

    @each(*("%d to %d" % pair for pair in itertools.permutations(range(6), 2)))
    def test_convert(self, modes):
        """EC converts directories from XE{}, as if they were saved in that mode."""
        first, second = int(modes[0]), int(modes[-1])
        self.fill(self.mode(second), typed=first != 0)
        expected = self.tree()
        if second in (4, 5):        # a PRG without extension gets none
            if first in (0, 1, 3):
                name, = {"foo.PRG", "FOO.PRG"} & set(expected)
                expected[name[:3]] = expected.pop(name)
            if first == 0:
                name, = {"sub/a.b.PRG", "SUB/A.B.PRG"} & set(expected)
                expected[name[:7]] = expected.pop(name)
        dev = self.mode(first)
        self.fill(dev, typed=first != 0)
        self.convert(dev, 5 if first == 5 else 4, second)
        self.assertEqual(self.tree(), expected)

    @each(*("%d to %d" % (a, b) for a in range(1, 6) for b in range(6) if a != b))
    def test_convert_relative_file(self, modes):
        """EC keeps the record length of a REL file from XE{}."""
        first, second = int(modes[0]), int(modes[-1])
        files = []
        for mode in second, first:
            dev = self.mode(mode)
            dev.open(8, 2, "REC,L,\x14")
            dev.write(8, 2, "HELLO")
            dev.close(8, 2)
            files.append(self.tree())
        self.convert(dev, 5 if first == 5 else 4, second)
        self.assertEqual(self.tree(), files[0])

    def convert_file(self, dev, name, first, second):
        """Convert one file or directory of XE<first>, return the last status."""
        dev.command(8, "XE%d" % (5 if first == 5 else 4))
        self.assertEqual(dev.command(8, "EC:" + name), "80,TMP1,0,0")
        dev.command(8, "XE%d" % second)
        dev.command(8, "XE+")
        return dev.command(8, "EC:%s=TMP1" % name)

    def test_convert_shifted_letters(self):
        """EC keeps shifted letters in a name between all modes."""
        for first, second in itertools.permutations(range(6), 2):
            with self.subTest(first=first, second=second):
                filetype = "S" if first else "P"
                files = []
                for mode in second, first:
                    dev = self.mode(mode)
                    dev.save(8, "\xc1BC," + filetype, OLD)
                    files.append(self.tree())
                self.assertStatus(self.convert_file(dev, "\xc1BC", first, second), 0)
                if first == 0 and second > 3:   # a PRG without extension gets none
                    files[0] = {"Abc" if second == 4 else "{C1}BC": OLD}
                self.assertEqual(self.tree(), files[0])

    @needs("CVT")
    def test_convert_geos_file(self):
        """EC changes only the name of a CVT, between all modes."""
        disk = D64()
        disk.add_vlir("DOC", (b"first" * 80, b"second" * 90))
        dev = self.start({"DISK.D64": disk})
        dev.command(8, "CD:DISK.D64")
        dev.open(8, 2, "DOC,V")
        cvt = dev.read(8, 2)
        dev.close(8, 2)
        for first, second in itertools.permutations(range(6), 2):
            with self.subTest(first=first, second=second):
                dev = self.mode(first, {"doc.cvt": cvt})
                self.assertStatus(self.convert_file(dev, "DOC", first, second), 0)
                self.assertEqual(self.tree(), {"DOC.CVT" if second == 5 else "doc.CVT": cvt})
                self.assertEqual(dev.directory(8)[1], {"DOC": "USR"})

    def test_convert_directory_name(self):
        """EC on a directory of XE5, it stays TMP1 with 33 if FAT can't store the name."""
        for name, file in ("SUB", "sub"), ("\xc1BC", "Abc"), ("D.PRG", "d.prg"), \
                          ("A<B", None), ("END.", None):
            for second in range(5):
                with self.subTest(name=name, second=second):
                    dev = self.mode(5)
                    dev.command(8, "MD:" + name)
                    dev.command(8, "CD:" + name)
                    dev.save(8, "IN", OLD)
                    dev.command(8, "CD_")
                    self.assertStatus(self.convert_file(dev, name, 5, second), 0 if file else 33)
                    folder = file or "TMP1"
                    self.assertEqual(self.tree(), {folder: None, folder + "/IN.PRG": OLD})

    def test_directory_with_extension(self):
        """A directory with the name D.PRG is renamed and converted like any other."""
        dev = self.mode(4)
        dev.command(8, "MD:D.PRG")
        self.assertStatus(dev.command(8, "R:E.PRG=D.PRG"), 0)
        self.assertEqual(self.card.names(), ["e.prg"])
        self.assertStatus(self.convert_file(dev, "E.PRG", 4, 5), 0)
        self.assertEqual(self.card.names(), ["E.PRG{}"])

    @each("locked", "hidden")
    def test_convert_attributes(self, attribute):
        """A {} file has this attribute after EC too."""
        flag, mark = ("R", "SEQ<") if attribute == "locked" else ("H", "SEQ H")
        for first, second in (3, 5), (4, 3), (1, 4), (2, 5), (4, 1), (5, 2):
            dev = self.mode(first)
            dev.save(8, "FOO,S", OLD)
            self.assertStatus(dev.command(8, "A:%s=FOO" % flag), 0)
            self.assertStatus(self.convert_file(dev, "FOO", first, second), 0)
            self.assertEqual(dev.directory(8, "$*=H")[1], {"FOO": mark})
            self.assertEqual(dev.load(8, "FOO,S"), OLD)

    @needs("XEB")
    def test_convert_marked_names(self):
        """EC converts from XE5 with XEB1, a directory with A<B keeps the braces."""
        for second in range(5):
            with self.subTest(second=second):
                dev = self.mode(second)
                self.fill(dev)
                dev.command(8, "XE+")
                expected = self.tree()
                dev = self.mode(5)
                dev.command(8, "XEB1")
                self.fill(dev)
                self.convert(dev, 5, second)
                self.assertEqual(self.tree(), expected)
                dev = self.mode(5)
                dev.command(8, "XEB1")
                dev.command(8, "MD:A<B")
                self.assertStatus(self.convert_file(dev, "A<B", 5, second), 0)
                self.assertEqual(self.card.names(), ["A{3C}B"])
                self.assertEqual(dev.directory(8)[1], {"A<B": "DIR"})

    def test_convert_to_a_name_in_use(self):
        """EC returns 63 if there is a file with the name, both files stay."""
        for second in range(6):
            for filetype in "PRG", "SEQ":
                with self.subTest(second=second, type=filetype):
                    dev = self.mode(second)
                    dev.save(8, "FOO," + filetype[0], NEW)
                    self.card.write("tmp1." + filetype, OLD)
                    before = self.tree()
                    dev = self.start()
                    dev.command(8, "XE%d" % second)
                    dev.command(8, "XE+")
                    self.assertStatus(dev.command(8, "EC:FOO=TMP1"), 63)
                    self.assertEqual(self.tree(), before)

    def test_convert_refused(self):
        """EC does not convert in XE1 and XE2 and keeps a file with the new name."""
        for mode in 1, 2:
            dev = self.mode(mode, {"foo": OLD})
            self.assertStatus(dev.command(8, "EC:FOO"), 31)
        dev = self.mode(4, {"tmp1.PRG": NEW, "foo.PRG": OLD})
        self.assertStatus(dev.command(8, "EC:FOO=TMP1"), 63)
        self.assertEqual(self.tree(), {"tmp1.PRG": NEW, "foo.PRG": OLD})
        self.assertEqual(dev.command(8, "EC:FOO"), "80,TMP2,0,0")

    def test_convert_reports_the_name(self):
        """EC reports the temporary name of a file and of a directory."""
        dev = self.mode(4, {"foo.PRG": OLD, "SUB/ONE": OLD})
        self.assertEqual(dev.command(8, "EC:FOO"), "80,TMP1,0,0")
        self.assertEqual(dev.command(8, "EC:SUB"), "80,TMP2,0,0")
