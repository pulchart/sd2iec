"""Files on the card, buttons, settings and card changes."""

import random

import loader
from boards import OPTIONS, needs
from sd2iec import BusError, TestCase

NEXT = 1

DATA = b"\x01\x08" + random.Random(1).randbytes(9000)
SHORT = b"\x01\x08" + random.Random(2).randbytes(700)


class Files(TestCase):
    """Files and directories on the card."""

    def test_power_on(self):
        """The start message and the display after power on."""
        dev = self.start({})
        self.assertRegex(dev.status(8), "^73,SD2IEC ")
        self.assertStatus(dev.status(8), 0)
        if "LCD_DISPLAY" in OPTIONS:
            display, _, line = dev.lcd()
            self.assertTrue(display)
            self.assertIn("READY:08", line)

    def test_other_address_is_silent(self):
        """No answer on another device address."""
        dev = self.start({})
        with self.assertRaisesRegex(BusError, "not present"):
            dev.status(9)

    def test_directory(self):
        """The directory shows a file and a subdirectory."""
        dev = self.start({"GAME.PRG": DATA, "SUB/OTHER.PRG": SHORT})
        title, files = dev.directory(8)
        self.assertEqual(title, "CARD")
        self.assertEqual(files, {"GAME.PRG": "PRG", "SUB": "DIR"})

    def test_directory_with_a_long_name(self):
        """The header of a directory shows the first 16 letters of its name."""
        for size in 16, 17, 20, 24, 32, 40:
            with self.subTest(size):
                name = ("LONGDIRECTORYNAME" * 3)[:size]
                dev = self.start({name + "/ONE.PRG": SHORT})
                dev.command(8, "CD:LONG*")
                data = dev.load(8, "$")
                self.assertEqual(data[6:30], b'\x12"%-16s" ' % data[8:24].rstrip() + data[26:30])
                self.assertEqual(list(dev.directory(8)[1]), ["ONE.PRG"])

    def test_load(self):
        """LOAD a file by its name and with *."""
        dev = self.start({"GAME.PRG": DATA})
        self.assertEqual(dev.load(8, "GAME.PRG"), DATA)
        self.assertStatus(dev.status(8), 0)
        self.assertEqual(dev.load(8, "*"), DATA)

    def test_file_not_found(self):
        """A missing file gives 62."""
        dev = self.start({})
        self.assertIsNone(dev.load(8, "NOTHING"))
        self.assertStatus(dev.status(8), 62)

    def test_save(self):
        """SAVE a file, an existing one is not overwritten."""
        dev = self.start({})
        self.assertStatus(dev.save(8, "NEW", DATA), 0)
        self.assertStatus(dev.save(8, "NEW", SHORT), 63)
        self.assertEqual(dev.load(8, "NEW"), DATA)
        self.assertEqual(self.card.read("NEW"), DATA)

    def test_attention_in_a_byte(self):
        """The computer pulls ATN when a byte has begun, it does not get into the file."""
        atn, clock, low = loader.ATN, loader.CLOCK, loader.DATA

        def send(byte, lines=0):
            steps = ["p%d" % lines, "h%d" % low, "m", "t40", "p%d" % (lines | clock), "m", "t40"]
            for i in range(8):
                data = 0 if byte >> i & 1 else low
                steps += ["p%d" % (lines | clock | data), "m", "t70", "p%d" % (lines | data), "m", "t70"]
            return steps + ["p%d" % (lines | clock), "l%d" % low, "m", "t120"]

        dev = self.start({})
        dev.open(8, 2, "NEW,S,W")
        dev.bus(["p%d" % (atn | clock), "l%d" % low, "m", "t200"] + send(0x28, atn) + send(0x62, atn)
                + ["p%d" % clock, "m", "t200"] + send(65) + send(66)
                + ["p0", "h%d" % low, "m", "t60", "p%d" % (atn | clock), "m", "t300", "l%d" % low] + send(0x3f, atn)
                + ["p0", "m", "t3000"])
        dev.close(8, 2)
        self.assertEqual(dev.load(8, "NEW"), b"AB")

    def test_scratch_rename_copy(self):
        """Rename, copy and scratch a file."""
        dev = self.start({"A": SHORT})
        self.assertStatus(dev.command(8, "R:B=A"), 0)
        self.assertStatus(dev.command(8, "C:C=B"), 0)
        self.assertStatus(dev.command(8, "S:B"), 1)
        self.assertEqual(self.card.listing(), ["C"])
        self.assertEqual(self.card.read("C"), SHORT)

    def test_directories(self):
        """Make, enter, leave and remove a directory."""
        dev = self.start({})
        self.assertStatus(dev.command(8, "MD:SUB"), 0)
        self.assertStatus(dev.command(8, "CD:SUB"), 0)
        self.assertStatus(dev.save(8, "NEW", SHORT), 0)
        self.assertStatus(dev.command(8, "CD:_"), 0)
        self.assertEqual(self.card.read("SUB/NEW"), SHORT)
        self.assertStatus(dev.command(8, "CD:SUB"), 0)
        self.assertStatus(dev.command(8, "S:NEW"), 1)
        self.assertStatus(dev.command(8, "CD:_"), 0)
        self.assertStatus(dev.command(8, "RD:SUB"), 1)
        self.assertEqual(self.card.listing(), [])

    def test_rename_x00(self):
        """Rename an x00 file when its name on the card is taken."""
        def x00(name, data):
            return b"C64File\0" + name.encode().ljust(18, b"\0") + data
        dev = self.start({"ONE.P00": x00("ONE", SHORT), "TWO.P00": x00("OTHER", DATA)})
        self.assertStatus(dev.command(8, "R:TWO=ONE"), 0)
        self.assertEqual(set(self.card.listing()), {"TWO.P00", "TWO.P01"})
        self.assertEqual(dev.load(8, "TWO"), SHORT)
        self.assertEqual(dev.load(8, "OTHER"), DATA)

    def test_rel_position_13(self):
        """Position to byte 13 of a REL record, sent without CR."""
        dev = self.start({})
        dev.open(8, 2, "REL,L,\x1e")
        dev.write(8, 15, b"P\x62\x01\x00\x01")
        dev.write(8, 2, "ABCDEFGHIJKLMNOPQRST")
        dev.write(8, 15, b"P\x62\x01\x00\x0d")
        dev.write(8, 2, "x")
        dev.write(8, 15, b"P\x62\x01\x00\x01")
        self.assertEqual(dev.read(8, 2, 13), b"ABCDEFGHIJKLx")
        dev.close(8, 2)


class FilesOnFat32(Files):
    """Files and directories on a FAT32 card."""

    MEGABYTES = 40
    FAT = 32


class Board(TestCase):
    """Buttons, settings and card changes."""

    def test_sleep_and_wake_up(self):
        """NEXT held down puts the device to sleep and wakes it up."""
        dev = self.start({"GAME.PRG": DATA})
        dev.press(NEXT, 2600)
        with self.assertRaisesRegex(BusError, "not present"):
            dev.status(8)
        dev.press(NEXT, 2600)
        self.assertEqual(dev.load(8, "GAME.PRG"), DATA)

    def test_short_attention(self):
        """The bus is free after a short ATN, also if it comes just before the device sleeps."""
        dev = self.start({})
        for us in range(0, 150, 3):                         # after the timer interrupt, which ends the sleep
            dev.bus(["i%d" % (10000 - us), "p5", "m", "t1300", "p0"])
            dev.run(25)
            self.assertEqual(dev.bus(["r"])[0], 7, us)
        self.assertStatus(dev.status(8), 73)

    def test_card_change(self):
        """Take the card out and put it back."""
        dev = self.start({"GAME.PRG": DATA})
        self.assertEqual(dev.load(8, "GAME.PRG"), DATA)
        dev.insert_card(False)
        self.assertIsNone(dev.load(8, "GAME.PRG"))
        dev.insert_card(True)
        self.assertEqual(dev.load(8, "GAME.PRG"), DATA)

    def test_settings_survive_power_off(self):
        """XW keeps the settings over a power off."""
        dev = self.start({})
        before = dev.command(8, "X")
        dev.command(8, "XE3")
        changed = dev.command(8, "X")
        self.assertNotEqual(before, changed)
        self.assertStatus(dev.command(8, "XW"), 3)
        self.assertEqual(self.start().command(8, "X"), changed)

    @needs("LCD_WS0010")
    def test_settings_of_another_build(self):
        """Settings saved by a build without OLED leave the OLED on."""
        dev = self.start({}, board="larsp")
        self.assertStatus(dev.command(8, "XW"), 3)
        dev = self.start()
        self.assertIn("O45", dev.command(8, "X"))
        self.assertTrue(dev.lcd()[0])
