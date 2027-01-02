"""DOS commands."""

import os
import random

from boards import needs
from images import D64
from sd2iec import BusError, TestCase, each

DATA = b"\x01\x08" + random.Random(1).randbytes(3000)
SHORT = b"\x01\x08short"


class Commands(TestCase):
    """DOS commands."""

    def test_copy_joins_files(self):
        """C:ALL=ONE,TWO joins two files."""
        dev = self.start({"ONE": DATA, "TWO": SHORT})
        self.assertStatus(dev.command(8, "C:ALL=ONE,TWO"), 0)
        self.assertEqual(self.card.read("ALL"), DATA + SHORT)

    def test_copy_without_a_source(self):
        """C:ALL=ONE,MISSING gives 62 and creates nothing."""
        dev = self.start({"ONE": DATA})
        self.assertStatus(dev.command(8, "C:ALL=ONE,MISSING"), 62)
        self.assertEqual(self.card.listing(), ["ONE"])

    def test_copy_between_directories(self):
        """Copy a file into another directory."""
        dev = self.start({"ONE": DATA, "SUB/TWO": SHORT})
        self.assertStatus(dev.command(8, "C/SUB/:COPY=ONE"), 0)
        self.assertEqual(self.card.read("SUB/COPY"), DATA)

    def test_replace(self):
        """SAVE"@:NAME" replaces a file."""
        dev = self.start({"ONE": DATA})
        self.assertStatus(dev.save(8, "@:ONE", SHORT), 0)
        self.assertEqual(self.card.read("ONE"), SHORT)

    @needs("FAST_SERIAL")
    def test_fast_serial(self):
        """A C128 loads and saves, it gets the bytes over the fast serial bus."""
        dev = self.start({"ONE": DATA})
        dev.c128()
        self.assertEqual(dev.load(8, "ONE"), DATA)
        self.assertStatus(dev.save(8, "TWO", DATA), 0)
        self.assertEqual(dev.load(8, "TWO"), DATA)
        self.assertIn(b'"ONE"', dev.load(8, "$"))

    def test_append(self):
        """Append to a file with ,A."""
        dev = self.start({"ONE": SHORT})
        dev.open(8, 2, "ONE,P,A")
        dev.write(8, 2, b"more")
        dev.close(8, 2)
        self.assertStatus(dev.status(8), 0)
        self.assertEqual(self.card.read("ONE"), SHORT + b"more")

    def test_scratch_skips_an_open_file(self):
        """S with a pattern deletes all files but the one that is being written, and gives 60."""
        dev = self.start(dict.fromkeys(("T1", "T2", "T3", "OTHER"), SHORT))
        dev.open(8, 2, "T2,P,A")
        dev.write(8, 2, b"more")
        self.assertStatus(dev.command(8, "S:T*"), 60)
        dev.close(8, 2)
        self.assertEqual(set(dev.directory(8)[1]), {"T2", "OTHER"})
        self.assertEqual(dev.load(8, "T2"), SHORT + b"more")
        self.assertStatus(dev.command(8, "S:T*"), 1)

    @each("SEQ", "USR", "REL")
    def test_new_file_has_its_name_while_it_is_open(self, type):
        """A new {} file is found by its name before it is closed."""
        dev = self.start({"OTHER": SHORT})
        dev.open(8, 2, b"LOG,L,\x32" if type == "REL" else "LOG,%s,W" % type[0])
        dev.write(8, 2, b"HELLO")
        self.assertStatus(dev.status(8), 0)
        self.assertEqual(dev.directory(8)[1], {"OTHER": "PRG", "LOG": type})
        for command in "S:LOG", "R:NEW=LOG":
            self.assertStatus(dev.command(8, command), 60)
        self.assertStatus(dev.command(8, "C:LOG=OTHER"), 63)
        if type != "REL":
            for name, error in ("LOG,%s,W", 63), ("@:LOG,%s,W", 60), ("LOG,%s,A", 60):
                dev.open(8, 3, name % type[0])
                self.assertStatus(dev.status(8), error)
                dev.close(8, 3)
        dev.close(8, 2)
        self.assertEqual(set(self.card.listing()), {"LOG.%s00" % type[0], "OTHER"})
        if type != "REL":
            self.assertEqual(dev.load(8, "LOG,%s,R" % type[0]), b"HELLO")

    def test_position_in_a_file_for_writing(self):
        """P back in a file that is only open for writing ends it, the data stays."""
        dev = self.start({})
        dev.open(8, 2, "ONE,P,W")
        dev.write(8, 2, DATA)
        dev.command(8, b"P\x02" + bytes(4))
        dev.close(8, 2)
        self.power_off()
        self.assertEqual(self.card.read(self.card.names()[0]), DATA)

    def test_two_open_files(self):
        """Read one file while another one is written."""
        dev = self.start({"ONE": DATA})
        dev.open(8, 2, "ONE,P,R")
        dev.open(8, 3, "TWO,P,W")
        for i in range(0, len(DATA), 100):
            dev.write(8, 3, dev.read(8, 2, 100))
        dev.close(8, 3)
        dev.close(8, 2)
        self.assertEqual(self.card.read("TWO"), DATA)

    @each(1, 37)
    def test_read_in_parts(self, size):
        """Read a file in parts of {} bytes, no byte is lost or sent twice."""
        dev = self.start({"ONE": DATA})
        dev.open(8, 2, "ONE,P,R")
        data = b""
        while len(data) < len(DATA):
            data += dev.read(8, 2, min(size, len(DATA) - len(data)))
        dev.close(8, 2)
        self.assertEqual(data, DATA)

    def test_read_bytes_in_d64(self):
        """GET# reads a file in a D64 byte by byte, also while the device loads the next sector."""
        dev = self.start({"DISK.D64": D64()})
        self.assertStatus(dev.command(8, "CD:DISK.D64"), 0)
        self.assertStatus(dev.save(8, "FILE", DATA), 0)
        dev.open(8, 2, "FILE,P,R")
        self.assertEqual(b"".join(dev.read(8, 2, 1) for _ in DATA), DATA)

    def test_position(self):
        """P sets the position in a normal file."""
        dev = self.start({"ONE": DATA})
        dev.open(8, 2, "ONE,P,R")
        dev.write(8, 15, b"P\x02" + (1000).to_bytes(4, "little"))
        self.assertEqual(dev.read(8, 2, 50), DATA[1000:1050])
        dev.write(8, 15, b"P\x02" + (5).to_bytes(4, "little"))
        self.assertEqual(dev.read(8, 2, 50), DATA[5:55])

    def test_position_behind_the_end(self):
        """P behind the end gives 50 and one CR, and the file can be positioned again."""
        dev = self.start({"ONE": DATA})
        dev.open(8, 2, "ONE,P,R")
        self.assertStatus(dev.command(8, b"P\x02" + (len(DATA) + 600).to_bytes(4, "little")), 50)
        self.assertEqual(dev.read(8, 2), b"\r")
        self.assertIn(dev.try_read(8, 2, 20), (None, b"", b"\r"))
        self.assertStatus(dev.command(8, b"P\x02" + bytes(4)), 0)
        self.assertEqual(dev.read(8, 2, 20), DATA[:20])

    def test_position_in_d64(self):
        """P gives 31 for a file in a D64, reading goes on."""
        dev = self.start({"DISK.D64": self.disk(ONE=DATA)})
        self.assertStatus(dev.command(8, "CD:DISK.D64"), 0)
        dev.open(8, 2, "ONE,P,R")
        self.assertStatus(dev.command(8, b"P\x02" + (1000).to_bytes(4, "little")), 31)
        self.assertEqual(dev.read(8, 2), DATA)

    @each(0, 200, 253, 511, 2000)
    def test_modify(self, start):
        """Overwrite 600 bytes in the middle of a file with ,M, from byte {}."""
        dev = self.start({"ONE": DATA, "TWO": SHORT})
        new = bytes(600)
        dev.open(8, 2, "ONE,P,M")
        self.assertStatus(dev.command(8, b"P\x02" + start.to_bytes(4, "little")), 0)
        dev.write(8, 2, new)
        dev.close(8, 2)
        self.assertStatus(dev.status(8), 0)
        self.assertEqual(self.card.read("ONE"), DATA[:start] + new + DATA[start + 600:])
        self.assertEqual(self.card.read("TWO"), SHORT)

    def test_modify_reads_and_writes(self):
        """With ,M write, go back and read, then write at another place."""
        dev = self.start({"ONE": DATA})
        expected = bytearray(DATA)
        dev.open(8, 2, "ONE,P,M")
        for start in 700, 20, 1500:
            position = b"P\x02" + start.to_bytes(4, "little")
            expected[start:start + 5] = b"HELLO"
            self.assertStatus(dev.command(8, position), 0)
            dev.write(8, 2, "HELLO")
            self.assertStatus(dev.command(8, position), 0)
            self.assertEqual(dev.read(8, 2, 300), expected[start:start + 300])
        dev.close(8, 2)
        self.assertEqual(self.card.read("ONE"), bytes(expected))

    def test_modify_behind_the_end(self):
        """P behind the end gives 50, a write with ,M fills the gap with 0."""
        dev = self.start({"ONE": SHORT})
        dev.open(8, 2, "ONE,P,M")
        self.assertStatus(dev.command(8, b"P\x02" + (600).to_bytes(4, "little")), 50)
        dev.write(8, 2, "END")
        dev.close(8, 2)
        self.assertEqual(self.card.read("ONE"), SHORT.ljust(600, b"\0") + b"END")

    @each("card", "D64")
    def test_lock(self, place):
        """A file locked with EL cannot be scratched, on a {}."""
        dev = self.start({"ONE": SHORT} if place == "card" else
                         {"DISK.D64": self.disk(ONE=SHORT)})
        if place == "D64":
            dev.command(8, "CD:DISK.D64")
        dev.save(8, "TWO", SHORT)
        dev.command(8, "EL:ONE")
        status = dev.command(8, "S:ONE,TWO")
        self.assertEqual(status.split(",")[::2], ["01", "01"])
        self.assertEqual(dev.directory(8)[1], {"ONE": "PRG<"})
        dev.command(8, "EU:ONE")
        self.assertStatus(dev.command(8, "S:ONE"), 1)
        self.assertEqual(dev.directory(8)[1], {})

    def test_rename_on_another_drive(self):
        """R:NEW=1:OLD renames on drive 1, where NEW must not exist."""
        self.two_partitions(SHORT)
        dev = self.start()
        for command, status in ("R:NEW=2:PART2", 0), ("R:PART1=2:NEW", 0), ("R1:PART1=2:PART1", 63):
            self.assertStatus(dev.command(8, command), status)
        self.assertEqual(dev.directory(8, "$1")[1], {"PART1": "PRG"})
        self.assertEqual(dev.directory(8, "$2")[1], {"PART1": "PRG"})
        dev.command(8, "MD:SUB")
        dev.command(8, "CD:SUB")
        self.assertStatus(dev.command(8, "R:NEW=2:PART1"), 0)
        self.assertEqual(dev.directory(8, "$2")[1], {"NEW": "PRG"})

    def test_rename_with_one_path(self):
        """The path of the new name is also that of an old name without one, like on a CMD FD."""
        self.two_partitions(SHORT)
        dev = self.start()
        self.assertStatus(dev.command(8, "R2:NEW=PART2"), 0)
        self.assertEqual(dev.directory(8, "$2")[1], {"NEW": "PRG"})
        dev = self.start({"C": SHORT, "SUB/C": DATA})
        self.assertStatus(dev.command(8, "R/SUB/:D=C"), 0)
        self.assertEqual(dev.load(8, "C"), SHORT)
        self.assertEqual(dev.load(8, "/SUB/:D"), DATA)

    def test_lock_after_another_command(self):
        """L locks the named file, whatever command came before."""
        dev = self.start({"ONE": SHORT, "ONEE": SHORT})
        dev.command(8, "S:NONE")
        self.assertStatus(dev.command(8, "L:ONE"), 0)
        self.assertEqual(dev.directory(8)[1], {"ONE": "PRG<", "ONEE": "PRG"})
        dev.command(8, "S:NONE")
        self.assertStatus(dev.command(8, "L:ONE"), 0)
        self.assertEqual(dev.directory(8)[1], {"ONE": "PRG", "ONEE": "PRG"})

    def test_card_size(self):
        """DI gives the number of sectors of the card."""
        dev = self.start({})
        dev.open(8, 2, "#")
        dev.write(8, 15, b"DI\2\0\0")
        dev.write(8, 15, "B-P 2 4")
        self.assertEqual(int.from_bytes(dev.read(8, 2, 4), "little"), os.path.getsize(self.card.path) // 524288 * 1024)
        dev.close(8, 2)

    @staticmethod
    def disk(**files):
        image = D64("DISK")
        for name, data in files.items():
            image.add(name, data)
        return image

    def test_hidden(self):
        """A:H hides a file, $:*=H shows it."""
        dev = self.start({"ONE": SHORT, "TWO": SHORT})
        self.assertStatus(dev.command(8, "A:H=ONE"), 0)
        self.assertEqual(list(dev.directory(8)[1]), ["TWO"])
        self.assertEqual(set(dev.directory(8, "$:*=H")[1]), {"ONE", "TWO"})
        self.assertStatus(dev.command(8, "A:=ONE"), 0)
        self.assertEqual(set(dev.directory(8)[1]), {"ONE", "TWO"})

    def test_directory_filters(self):
        """$ with a pattern, a type and only directories."""
        dev = self.start({"GAME1": SHORT, "GAME2": SHORT, "TOOL": SHORT, "SUB/X": SHORT})
        dev.save(8, "TEXT,S", b"text")
        self.assertEqual(set(dev.directory(8, "$:GAME*")[1]), {"GAME1", "GAME2"})
        self.assertEqual(set(dev.directory(8, "$:GAME?")[1]), {"GAME1", "GAME2"})
        self.assertEqual(set(dev.directory(8, "$:*=S")[1]), {"TEXT"})
        self.assertEqual(set(dev.directory(8, "$:*=D")[1]), {"SUB"})

    def test_change_type(self):
        """ET changes the type of a file."""
        dev = self.start({"ONE.PRG": SHORT, "DISK.D64": self.disk(TWO=SHORT)})
        dev.command(8, "XE3")
        self.assertStatus(dev.command(8, "ET:ONE,S"), 0)
        self.assertEqual(dev.directory(8, "$:ONE")[1], {"ONE": "SEQ"})
        dev.command(8, "CD:DISK.D64")
        self.assertStatus(dev.command(8, "ET:TWO,U"), 0)
        self.assertEqual(dev.directory(8)[1], {"TWO": "USR"})

    def test_change_type_wrong_letter(self):
        """ET with an unknown type gives 30."""
        dev = self.start({"ONE.PRG": SHORT})
        self.assertStatus(dev.command(8, "ET:ONE,Q"), 30)

    def test_what_a_file_is(self):
        """E? tells how a file is stored."""
        x00 = b"C64File\0" + b"ONE".ljust(18, b"\0") + SHORT
        dev = self.start({"ONE.P00": x00, "TWO.PRG": SHORT, "SUB/X": SHORT,
                          "DISK.D64": self.disk(ONE=SHORT)})
        for name, kind in ("ONE", "X00"), ("TWO.PRG", "PRG"), ("SUB", "DIR"):
            self.assertRegex(dev.command(8, "E?:" + name), "^81,%s:" % kind)
        dev.command(8, "CD:DISK.D64")
        self.assertEqual(dev.command(8, "E?:ONE"), "81,CBM,0,0")

    def test_disk_name(self):
        """D:NEW,ID renames a disk."""
        dev = self.start({"DISK.D64": self.disk(ONE=SHORT)})
        dev.command(8, "CD:DISK.D64")
        self.assertStatus(dev.command(8, "D:NEW,XY"), 0)
        self.assertEqual(dev.directory(8), ("NEW", {"ONE": "PRG"}))
        image = self.card.image("DISK.D64")
        self.assertEqual(bytes(image.sector(18, 0)[0xa2:0xa4]), b"XY")

    def test_paths(self):
        """Enter directories by a path, from the root and with a wildcard."""
        dev = self.start({"ONE/TWO/FILE": SHORT, "THREE/X": SHORT})
        for path in "CD:ONE", "CD:TWO":
            self.assertStatus(dev.command(8, path), 0)
        self.assertEqual(dev.load(8, "FILE"), SHORT)
        self.assertStatus(dev.command(8, "CD//THREE"), 0)
        self.assertEqual(list(dev.directory(8)[1]), ["X"])
        self.assertStatus(dev.command(8, "CD//ONE/TWO"), 0)
        self.assertEqual(list(dev.directory(8)[1]), ["FILE"])
        self.assertStatus(dev.command(8, "CD//TH*"), 0)
        self.assertEqual(list(dev.directory(8)[1]), ["X"])
        self.assertStatus(dev.command(8, "MD//ONE/:NEW"), 0)
        self.assertIn("ONE/NEW", self.card.listing())

    def test_change_address(self):
        """U0> gives the device another address."""
        dev = self.start({"ONE": SHORT})
        dev.write(8, 15, b"U0>\x0a")
        self.assertEqual(dev.load(10, "ONE"), SHORT)
        with self.assertRaisesRegex(BusError, "not present"):
            dev.status(8)

    def test_errors(self):
        """Wrong commands give the documented error."""
        dev = self.start({"ONE": SHORT, "TWO": SHORT})
        for command, error in {"Q": 30, "R:TWO=ONE": 63, "R:NEW=MISSING": 62,
                               "N:A*,ID": 30, "S:MISSING": 1, "R:A*=ONE": 30, "MD:A*": 33}.items():
            with self.subTest(command):
                self.assertStatus(dev.command(8, command), error)
        self.assertEqual(set(self.card.listing()), {"ONE", "TWO"})

    def test_reset(self):
        """UI gives the start message, UJ closes files and keeps the directory."""
        dev = self.start({"SUB/ONE": SHORT})
        dev.command(8, "CD:SUB")
        self.assertRegex(dev.command(8, "UI"), "^73,SD2IEC ")
        dev.open(8, 2, "ONE,P,R")
        dev.command(8, "UJ")
        self.assertEqual(dev.load(8, "ONE"), SHORT)

    def test_images_as_directories(self):
        """XI1 lists disk images as directories."""
        dev = self.start({"DISK.D64": D64()})
        self.assertEqual(dev.directory(8)[1], {"DISK.D64": "PRG"})
        self.assertStatus(dev.command(8, "XI1"), 0)
        self.assertEqual(dev.directory(8)[1], {"DISK.D64": "DIR"})

    def test_missing_partition(self):
        """Commands for a partition that is not there give an error."""
        dev = self.start({"SUB/ONE": SHORT})
        for command in "RD9:SUB", "MD9:NEW", "CD9:SUB", "S9:ONE", "R9:TWO=ONE", "C9:TWO=ONE", "N9:X,01", "V9", "CP9":
            with self.subTest(command):
                self.assertGreaterEqual(int(dev.command(8, command)[:2]), 20)
                self.assertRegex(dev.command(8, "UI"), "^73,")
        self.assertEqual(self.card.listing(), ["SUB", "SUB/ONE"])

    def test_eeprom_replace(self):
        """SAVE"@!:NAME" replaces the file in the EEPROM and writes nothing to the card."""
        dev = self.start({"ONE": DATA})
        self.assertStatus(dev.save(8, "@!:ONE", SHORT), 0)
        self.assertEqual(dev.load(8, "!:ONE"), SHORT)
        self.assertStatus(dev.save(8, "@!:ONE", DATA[:600]), 0)
        self.assertEqual(dev.load(8, "!:ONE"), DATA[:600])
        dev.open(8, 2, "!:TWO,P,W")
        dev.open(8, 3, "@!:TWO,P,W")
        self.assertStatus(dev.status(8), 60)
        dev.close(8, 3)
        dev.write(8, 2, SHORT)
        dev.close(8, 2)
        self.assertEqual(dev.load(8, "!:TWO"), SHORT)
        self.assertEqual(self.card.listing(), ["ONE"])
        self.assertEqual(self.card.read("ONE"), DATA)

    def test_replace_by_an_unknown_type(self):
        """"@:ONE,L" keeps the old file where REL files cannot be stored, "@!:ONE,V,W" in the EEPROM."""
        dev = self.start({"DISK.D64": D64()})
        self.assertStatus(dev.command(8, "CD:DISK.D64"), 0)
        for place, types in ("", (b",L,\x32",)), ("!", (b",L,\x32", b",V,W")):
            self.assertStatus(dev.save(8, place + ":ONE", SHORT), 0)
            for filetype in types:
                with self.subTest(place + filetype.decode()):
                    dev.open(8, 2, b"@" + place.encode() + b":ONE" + filetype)
                    self.assertStatus(dev.status(8), 31)
                    dev.close(8, 2)
                    self.assertEqual(dev.load(8, place + ":ONE"), SHORT)

    def test_replace_by_rel_without_a_length(self):
        """"@:ONE,L" without a record length keeps the old file."""
        dev = self.start({"ONE": SHORT})
        for name in b"@:ONE,L", b"@:ONE,L,", b"@:ONE,L,\0":
            dev.open(8, 2, name)
            self.assertStatus(dev.status(8), 31)
            dev.close(8, 2)
            self.assertEqual(dev.load(8, "ONE"), SHORT)
        self.assertEqual(self.card.listing(), ["ONE"])

    def test_eeprom_files(self):
        """A file in the EEPROM survives a power off."""
        dev = self.start({})
        self.assertStatus(dev.save(8, "!:SMALL", SHORT), 0)
        dev = self.start()
        self.assertEqual(dev.load(8, "!:SMALL"), SHORT)
        self.assertEqual(self.card.listing(), [])

    def test_change_eeprom_files(self):
        """Rename and scratch files in the EEPROM."""
        dev = self.start({})
        for name in "ONE", "TWO", "THREE":
            self.assertStatus(dev.save(8, "!:" + name, SHORT + name.encode()), 0)
        self.assertStatus(dev.save(8, "!:TWO", SHORT), 63)
        self.assertStatus(dev.command(8, "R!:NEW=!:TWO"), 0)
        self.assertStatus(dev.command(8, "R!:NEW=!:ONE"), 63)
        self.assertStatus(dev.command(8, "S!:ONE"), 1)
        self.assertStatus(dev.save(8, "!:FOUR", DATA[:1000]), 0)
        dev = self.start()
        self.assertEqual(set(dev.directory(8, "$!")[1]), {"NEW", "THREE", "FOUR"})
        self.assertEqual(dev.load(8, "!:NEW"), SHORT + b"TWO")
        self.assertEqual(dev.load(8, "!:THREE"), SHORT + b"THREE")
        self.assertEqual(dev.load(8, "!:FOUR"), DATA[:1000])

    def test_scratch_many_eeprom_files(self):
        """Save and scratch in the EEPROM more often than it has places for files."""
        dev = self.start({})
        for _ in range(20):
            self.assertStatus(dev.save(8, "!:X", DATA[:900]), 0)
            self.assertStatus(dev.command(8, "S!:X"), 1)

    def test_scratch_an_open_eeprom_file(self):
        """A file in the EEPROM that is open for writing cannot be scratched."""
        dev = self.start({})
        dev.open(8, 2, "!:A,P,W")
        dev.write(8, 2, b"0123456789")
        self.assertStatus(dev.command(8, "S!:A"), 60)
        self.assertStatus(dev.save(8, "!:B", DATA[:300]), 0)
        dev.close(8, 2)
        dev = self.start()
        self.assertEqual(dev.load(8, "!:A"), b"0123456789")
        self.assertEqual(dev.load(8, "!:B"), DATA[:300])
        self.assertStatus(dev.command(8, "S!:A"), 1)

    def test_format_eeprom_with_an_open_file(self):
        """N!: ends a file that is being written, the next file is not changed."""
        dev = self.start({})
        dev.open(8, 2, "!:A,P,W")
        dev.write(8, 2, DATA[:300])
        self.assertStatus(dev.command(8, "N!:X"), 0)
        self.assertStatus(dev.save(8, "!:B", DATA[:500]), 0)
        dev.try_write(8, 2, SHORT * 30)
        dev.close(8, 2)
        self.assertEqual(dev.load(8, "!:B"), DATA[:500])
        self.assertEqual(set(dev.directory(8, "$!")[1]), {"B"})
        dev.open(8, 2, "!:C,P,W")
        dev.write(8, 2, SHORT)
        for i in range(20):
            if dev.save(8, "!:%d" % i, DATA[:1000])[:2] == "72":
                break
        else:
            self.fail("the EEPROM is not full")
        self.assertStatus(dev.command(8, "N!:X"), 0)
        self.assertEqual(dev.directory(8, "$!")[1], {})

    def test_second_append_to_an_eeprom_file(self):
        """A file in the EEPROM that is being written cannot be opened with ,A too."""
        dev = self.start({})
        dev.save(8, "!:X", SHORT)
        dev.open(8, 2, "!:X,P,A")
        dev.write(8, 2, DATA[:200])
        dev.open(8, 3, "!:X,P,A")
        self.assertStatus(dev.status(8), 60)
        dev.close(8, 3)
        dev.write(8, 2, DATA[200:300])
        dev.close(8, 2)
        self.assertStatus(dev.status(8), 0)
        self.assertEqual(dev.load(8, "!:X"), SHORT + DATA[:300])
        self.assertStatus(dev.command(8, "S!:X"), 1)

    def test_append_to_eeprom_files(self):
        """,A adds to files of several lengths in the EEPROM."""
        dev = self.start({})
        for size in 0, 1, 63, 64, 65, 300, 640, 900:
            with self.subTest(size):
                dev.save(8, "!:X", DATA[:size])
                start = len(dev.load(8, "!:X") or b"")
                for part in DATA[1000:1003], DATA[1100:1400]:
                    dev.open(8, 2, "!:X,P,A")
                    dev.write(8, 2, part)
                    dev.close(8, 2)
                    self.assertStatus(dev.status(8), 0)
                self.assertEqual(dev.load(8, "!:X")[start:], DATA[1000:1003] + DATA[1100:1400])
                self.assertEqual(dev.load(8, "!:X")[:size], DATA[:size])
                self.assertStatus(dev.command(8, "S!:X"), 1)

    def test_long_name_in_the_eeprom(self):
        """A new name with more than 16 letters is cut in the EEPROM."""
        dev = self.start({})
        self.assertStatus(dev.save(8, "!:X", SHORT), 0)
        self.assertStatus(dev.command(8, "R!:ABCDEFGHIJKLMNOPQRST=!:X"), 0)
        self.assertEqual(dev.directory(8, "$!")[1], {"ABCDEFGHIJKLMNOP": "PRG"})
        self.assertEqual(dev.load(8, "!:ABCDEFGHIJKLMNOP"), SHORT)

    def test_format_the_eeprom(self):
        """N!: deletes the files in the EEPROM and keeps the settings and the card."""
        dev = self.start({"ONE": SHORT})
        dev.command(8, "XE4")
        self.assertStatus(dev.command(8, "XW"), 3)
        self.assertStatus(dev.save(8, "!:SMALL", SHORT), 0)
        self.assertStatus(dev.command(8, "N!:X,01"), 0)
        dev = self.start()
        self.assertEqual(dev.directory(8, "$!")[1], {})
        self.assertIn("E04", dev.command(8, "X"))
        self.assertEqual(dev.load(8, "ONE"), SHORT)

    def test_full_eeprom(self):
        """A full EEPROM gives 72, the files in it stay intact."""
        dev = self.start({})
        self.assertStatus(dev.save(8, "!:KEEP", DATA[:1000]), 0)
        self.assertStatus(dev.save(8, "!:BIG", DATA + DATA), 72)
        dev = self.start()
        self.assertEqual(dev.load(8, "!:KEEP"), DATA[:1000])

    def test_partitions(self):
        """$=P lists the partitions, with a name and a type."""
        dev = self.start({})
        self.assertEqual(dev.directory(8, "$=P")[1].get("SYSTEM"), "SYS")
        self.assertEqual(set(dev.directory(8, "$=P:SYS*")[1]), {"SYSTEM"})
        self.assertNotIn("SYSTEM", dev.directory(8, "$=P:*=N")[1])
        self.assertEqual(set(dev.directory(8, "$=P:*=N")[1].values()), {"NAT"})
        self.assertEqual(dev.directory(8, "$=P:*=8")[1], {})

    def test_dates(self):
        """$=T lists only the files after or before a date, or between two."""
        dev = self.start({})
        for name, year in ("OLD", 2001), ("MIDDLE", 2011), ("NEW", 2021):
            self.card.write(name, SHORT, date=(year, 6, 15))
        dev = self.start()
        for dates, names in {">01/01/11": {"MIDDLE", "NEW"}, "<01/01/11": {"OLD"},
                             ">06/16/11": {"NEW"}, "<06/15/11 01:00 PM": {"OLD", "MIDDLE"},
                             "<06/15/11 11:00 AM": {"OLD"},
                             ">01/01/11,<01/01/12": {"MIDDLE"},
                             "P,>01/01/11,<01/01/12,L": {"MIDDLE"},
                             "S,>01/01/11": set()}.items():
            with self.subTest(dates):
                self.assertEqual(set(dev.directory(8, "$=T:*=" + dates)[1]), names)
        for options in "L", "P,L":
            self.assertRegex(dev.directory(8, "$=T:*=" + options)[1]["MIDDLE"],
                             r"06/15/11 +12\.00 PM")

    def test_directory_on_a_channel(self):
        """OPEN 2,8,2,"$,S,R" reads the directory like a file."""
        dev = self.start({"ONE": SHORT})
        data = []
        for name in "$", "$,S,R", "$0,P,R":
            dev.open(8, 2, name)
            data.append(dev.read(8, 2))
            dev.close(8, 2)
        self.assertIn(b"ONE\xa0", data[0])
        self.assertEqual(data[1:], [data[0]] * 2)

    def test_time_without_a_clock(self):
        """T-R gives 30 without a clock."""
        dev = self.start({})
        self.assertStatus(dev.command(8, "T-RA"), 30)

    @needs("RTC_PCF8583")
    def test_clock_that_is_not_set(self):
        """T-R gives 31 until the PCF8583 is set."""
        dev = self.start({}, clock=bytes(32))
        self.assertStatus(dev.command(8, "T-RI"), 31)

    @needs("RTC_PCF8583")
    def test_clock_keeps_the_time(self):
        """The PCF8583 still has the time after sd2iec was off, also in the next year."""
        dev = self.start({}, clock=bytes(32))
        self.assertStatus(dev.command(8, "T-WI2026-12-31T23:59:58 THU"), 0)
        clock = bytearray(dev.clock())
        self.assertEqual(clock[2:7].hex(), "585923b192")    # Thursday is 4, 2026 is 2
        self.assertEqual(clock[16:20].hex(), "ea0715f8")    # 2026 and its complement
        dev = self.start({}, clock=clock)
        self.assertEqual(dev.command(8, "T-RI"), "2026-12-31T23:59:58 THU")
        clock[2:7] = bytes.fromhex("020000c1a1")            # what the chip has 4 seconds later
        dev = self.start({}, clock=clock)
        self.assertEqual(dev.command(8, "T-RI"), "2027-01-01T00:00:02 FRI")
        self.assertEqual(dev.clock()[16:20].hex(), "eb0714f8")

    @needs("RTC_PCF8583")
    def test_clock_error(self):
        """The PCF8583 keeps its year when reading it fails once."""
        dev = self.start({}, clock=bytes(32))
        self.assertStatus(dev.command(8, "T-WI2026-12-31T23:59:58 THU"), 0)
        clock = dev.clock()
        dev.fail_clock(3)                                   # the first read is the time, the second one the year
        self.assertEqual(dev.command(8, "T-RI"), "1982-08-31T00:00:00 TUE")     # the default
        self.assertEqual(dev.clock(), clock)
        self.assertEqual(dev.command(8, "T-RI"), "2026-12-31T23:59:58 THU")

    @needs("LCD_DISPLAY")
    def test_display(self):
        """The display shows the directory, an error and own text."""
        dev = self.start({"SUB/ONE": SHORT})
        dev.command(8, "CD:SUB")
        self.assertIn("SUB", dev.lcd()[1])
        dev.open(8, 0, "MISSING")
        dev.run(300)
        self.assertIn("62,FILE NOT FO", dev.lcd()[2])
        dev.status(8)
        self.assertIn("READY:08", dev.lcd()[2])
        dev.close(8, 0)
        dev.command(8, "XT1HELLO")
        self.assertIn("HELLO", dev.lcd()[1])
        dev.write(8, 15, b"XTC\x01")                        # clear
        dev.run(50)
        self.assertEqual(dev.lcd()[2].strip(), "")
