"""Changing between directories and disk images, by command and by button."""

import random

from boards import needs
from images import D64, D71, D81
from sd2iec import TestCase, each

NEXT = 1
PREV = 2

SHORT = b"\x01\x08" + random.Random(1).randbytes(500)
LONG = b"\x01\x08" + random.Random(2).randbytes(2000)


def disk(title, **files):
    """Return a D64 with these files."""
    image = D64(title)
    for name, data in files.items():
        image.add(name, data)
    return image


class Change(TestCase):
    """Entering and leaving disk images."""

    def test_image_to_image(self):
        """Go from an image to another one, in the same and in another directory."""
        dev = self.start({"X/A.D64": disk("DISK A", ONE=SHORT), "X/B.D64": disk("DISK B"),
                          "Y/C.D64": disk("DISK C", ONE=LONG)})
        self.assertStatus(dev.command(8, "CD//X/A.D64"), 0)
        self.assertEqual(dev.load(8, "ONE"), SHORT)
        self.assertStatus(dev.command(8, "CD_"), 0)
        self.assertStatus(dev.command(8, "CD:B.D64"), 0)
        self.assertEqual(dev.directory(8), ("DISK B", {}))
        self.assertStatus(dev.command(8, "CD_"), 0)
        self.assertStatus(dev.command(8, "CD//Y/C.D64"), 0)
        self.assertEqual(dev.load(8, "ONE"), LONG)
        self.assertStatus(dev.command(8, "CD_"), 0)
        self.assertEqual(set(dev.directory(8)[1]), {"C.D64"})
        self.assertStatus(dev.command(8, "CD_"), 0)
        self.assertEqual(set(dev.directory(8)[1]), {"X", "Y"})

    def test_wrong_path(self):
        """A wrong path leaves the directory as it was."""
        dev = self.start({"X/A.D64": D64(), "Y/FILE": SHORT})
        self.assertStatus(dev.command(8, "CD:X"), 0)
        for path, status in {"CD:NO": 62, "CD//NO/A.D64": 39, "CD//Y/NO": 39}.items():
            with self.subTest(path):
                self.assertStatus(dev.command(8, path), status)
                self.assertEqual(set(dev.directory(8)[1]), {"A.D64"})

    def test_invalid_image(self):
        """An image with a wrong size gives 79 and is not entered."""
        dev = self.start({"BAD.D64": b"x" * 1000, "EMPTY.D81": b"", "FILE": SHORT})
        for name in "BAD.D64", "EMPTY.D81":
            with self.subTest(name):
                self.assertStatus(dev.command(8, "CD:" + name), 79)
                self.assertEqual(dev.load(8, "FILE"), SHORT)

    def test_read_only_image(self):
        """An image that is read-only on the card can be read but not changed."""
        self.start({"A.D64": disk("DISK A", ONE=SHORT)})
        self.power_off()
        self.card.read_only("A.D64")
        before = self.card.read("A.D64")
        dev = self.start()
        self.assertStatus(dev.command(8, "CD:A.D64"), 0)
        self.assertStatus(dev.save(8, "NEW", SHORT), 26)
        for command in "S:ONE", "R:NEW=ONE", "N:NEW,01", "V":
            with self.subTest(command):
                self.assertStatus(dev.command(8, command), 26)
        self.assertEqual(dev.load(8, "ONE"), SHORT)
        self.assertEqual(self.card.read("A.D64"), before)

    def test_last_file(self):
        """LOAD"*" loads from the new image, not the file of the one before."""
        dev = self.start({"A.D64": disk("DISK A", ONE=SHORT), "B.D64": disk("DISK B", TWO=LONG)})
        dev.command(8, "CD:A.D64")
        self.assertEqual(dev.load(8, "ONE"), SHORT)
        dev.command(8, "CD_")
        dev.command(8, "CD:B.D64")
        self.assertEqual(dev.load(8, "*"), LONG)

    def test_leave_with_open_file(self):
        """Leave an image while a file is written, both images stay intact."""
        self.change_while_writing(lambda dev: (dev.command(8, "CD_"), dev.command(8, "CD:B.D64")))

    def test_button_with_open_file(self):
        """Press NEXT while a file is written, both images stay intact."""
        self.change_while_writing(lambda dev: dev.press(NEXT))

    def change_while_writing(self, change):
        dev = self.start({"AUTOSWAP.LST": b"A.D64\r\nB.D64\r\n",
                          "A.D64": disk("DISK A", ONE=SHORT), "B.D64": disk("DISK B", TWO=LONG)})
        dev.press(NEXT)
        dev.open(8, 2, "NEW,P,W")
        dev.write(8, 2, LONG)
        change(dev)
        dev.try_write(8, 2, LONG)
        dev.close(8, 2)
        self.assertEqual(dev.directory(8), ("DISK B", {"TWO": "PRG"}))
        first, second = self.card.image("A.D64"), self.card.image("B.D64")
        first.check()
        second.check()
        self.assertEqual(first.file("ONE"), SHORT)
        self.assertEqual(second.file("TWO"), LONG)

    @each(D64, D71, D81)
    def test_names_and_locks(self, kind):
        """Names, wildcards and locked files in a {}."""
        name = "DISK." + kind.__name__
        dev = self.start({name: kind()})
        self.assertStatus(dev.command(8, "CD:" + name), 0)
        self.assertStatus(dev.command(8, "N:JPU,01"), 0)
        for file in "LOCKED", "FOO", "BAR":
            self.assertStatus(dev.save(8, file, SHORT), 0)
        self.assertStatus(dev.command(8, "EL:LOCKED"), 0)
        self.assertStatus(dev.save(8, "F*", SHORT), 33)
        self.assertStatus(dev.save(8, "@0:F*", LONG), 0)
        self.assertEqual(dev.load(8, "FOO"), LONG)
        self.assertStatus(dev.command(8, "C0:X=FOO,MISSING"), 62)
        self.assertNotIn("X", dev.directory(8)[1])
        self.assertStatus(dev.command(8, "C0:X=FOO,BAR"), 0)
        self.assertEqual(dev.load(8, "X"), LONG + SHORT)
        self.assertEqual(dev.command(8, "S0:LOCKED")[:21], "01,FILES SCRATCHED,00")
        self.assertStatus(dev.save(8, "@0:LOCKED", LONG), 26)
        self.assertEqual(dev.load(8, "LOCKED"), SHORT)
        for file, status in ("FOO\xa01", 0), ("FOO\xa02", 0), ("FOO\xa01", 63), \
                            ("TEST\xa0", 0), ("TEST", 63):
            self.assertStatus(dev.save(8, file, SHORT), status)
        self.assertStatus(dev.command(8, "EL:$"), 0)
        self.assertStatus(dev.command(8, "S0:FOO"), 26)
        self.assertStatus(dev.save(8, "NEW", SHORT), 26)
        self.assertStatus(dev.command(8, "EU:$"), 0)
        for wrong in "A*B", "A?B", "A=B":
            self.assertStatus(dev.command(8, "N:" + wrong + ",01"), 30)
        self.assertEqual(dev.directory(8)[0], "JPU")

    @needs("LCD_DISPLAY")
    def test_display(self):
        """Line 1 shows the directory or the image, also after a wrong path."""
        dev = self.start({"AUTOSWAP.LST": b"FIRST.D64\r\nSECOND.D64\r\n", "FIRST.D64": D64("ONE"),
                          "SECOND.D64": D64("TWO"), "SUB/THIRD.D64": D64("THREE")})
        for command, line in (("CD:FIRST.D64", "FIRST.D64"), ("CD//", "FIRST.D64"),
                              ("CD:NO", "FIRST.D64"), ("CD_", "CARD"), ("CD:SUB", "SUB"),
                              ("CD:THIRD.D64", "THIRD.D64"), ("CD_", "SUB"), ("CD//", "CARD")):
            with self.subTest(command):
                dev.command(8, command)
                self.assertEqual(dev.lcd()[1].strip(), "D:" + line)
        for line in "FIRST.D64", "SECOND.D64":
            dev.press(NEXT)
            self.assertEqual(dev.lcd()[1].strip(), "D:" + line)


class SwapLists(TestCase):
    """Changing the disk with the buttons."""

    def test_swap_list(self):
        """NEXT and PREV walk through AUTOSWAP.LST, both together go to its start."""
        dev = self.start({"AUTOSWAP.LST": b"A.D64\r\nB.D64\r\n",
                          "A.D64": D64("DISK A"), "B.D64": D64("DISK B")})
        for button, title in ((NEXT, "DISK A"), (NEXT, "DISK B"), (NEXT, "DISK A"),
                              (PREV, "DISK B"), (PREV, "DISK A"), (NEXT, "DISK B"),
                              (NEXT | PREV, "DISK A")):
            dev.press(button)
            self.assertEqual(dev.directory(8)[0], title)

    def test_created_swap_list(self):
        """NEXT and PREV together make a list of the images, NEXT walks through it."""
        dev = self.start({"A.D64": D64("DISK A"), "B.D64": D64("DISK B"), "GAME": SHORT})
        dev.press(NEXT | PREV)
        self.assertEqual(self.card.read("AUTOSWAP.GEN"), b"A.D64\r\nB.D64\r\n")
        self.assertEqual(dev.directory(8)[0], "DISK A")
        for title in "DISK B", "DISK A":
            dev.press(NEXT)
            self.assertEqual(dev.directory(8)[0], title)

    def test_swap_list_is_not_overwritten(self):
        """NEXT and PREV together use an AUTOSWAP.LST that is there."""
        dev = self.start({"AUTOSWAP.LST": b"B.D64\r\n",
                          "A.D64": D64("DISK A"), "B.D64": D64("DISK B")})
        dev.press(NEXT | PREV)
        self.assertEqual(dev.directory(8)[0], "DISK B")
        self.assertNotIn("AUTOSWAP.GEN", self.card.listing())

    def test_swap_list_without_an_image(self):
        """Lists with only a comment or a missing image change nothing, the drive works after many keys."""
        for line in b";nothing", b"MISSING.D64":
            with self.subTest(line):
                dev = self.start({"AUTOSWAP.LST": line + b"\r\n", "GAME": SHORT})
                for _ in range(20):
                    dev.press(NEXT)
                dev.status(8)
                self.assertEqual(dev.load(8, "GAME"), SHORT)
                self.assertStatus(dev.status(8), 0)

    def test_swap_list_with_zero_bytes(self):
        """A list with zero bytes, as in UTF-16, does not stop the device."""
        for swap in b";x\r\nA.D64\r\n\0", b";x\r\n\0\0A.D64\r\n", ";x\r\nA.D64\r\n".encode("utf-16"):
            for first in PREV, NEXT:
                with self.subTest(swap, first=first):
                    dev = self.start({"AUTOSWAP.LST": swap, "A.D64": D64("DISK A")})
                    for button in first, NEXT, NEXT, PREV, PREV:
                        dev.press(button)
                    dev.status(8)
                    if swap[0] == ord(";"):
                        self.assertEqual(dev.directory(8)[0], "DISK A")

    def test_swap_list_of_each_directory(self):
        """CD drops the list, the next button reads the one of the new directory."""
        swap = b"SIDE1.D64\r\nSIDE2.D64\r\n"
        files = {place + "/AUTOSWAP.LST": swap for place in "AB"}
        for place in "ABC":
            for side in "12":
                files["%s/SIDE%s.D64" % (place, side)] = D64(place + " SIDE " + side)
        dev = self.start(files)
        for place in "AB":
            self.assertStatus(dev.command(8, "CD//" + place), 0)
            for side in "121":
                dev.press(NEXT)
                self.assertEqual(dev.directory(8)[0], place + " SIDE " + side)
            self.assertStatus(dev.command(8, "CD_"), 0)
        self.assertStatus(dev.command(8, "CD//C"), 0)
        dev.press(NEXT)
        self.assertIn("SIDE1.D64", dev.directory(8)[1])
        self.assertStatus(dev.command(8, "CD//A/SIDE2.D64"), 0)
        dev.press(NEXT)
        self.assertEqual(dev.directory(8)[0], "A SIDE 1")

    def test_chosen_swap_list(self):
        """XS:name uses a list with paths and comments, CD keeps it and XS ends it."""
        dev = self.start({"GAME.LST": b"; disks\r\n//X/:A.D64\r\n\r\n//Y\r\n//X/B.D64\r\n",
                          "X/A.D64": D64("DISK A"), "X/B.D64": D64("DISK B"), "Y/ONE": SHORT})
        self.assertStatus(dev.command(8, "XS:GAME.LST"), 0)
        self.assertEqual(dev.directory(8)[0], "DISK A")
        dev.press(NEXT)
        self.assertEqual(set(dev.directory(8)[1]), {"ONE"})
        dev.press(NEXT)
        self.assertEqual(dev.directory(8)[0], "DISK B")
        self.assertStatus(dev.command(8, "CD_"), 0)
        self.assertStatus(dev.command(8, "CD//Y"), 0)
        dev.press(NEXT)
        self.assertEqual(dev.directory(8)[0], "DISK A")
        self.assertStatus(dev.command(8, "XS"), 0)
        dev.press(NEXT)
        self.assertEqual(dev.directory(8)[0], "DISK A")
