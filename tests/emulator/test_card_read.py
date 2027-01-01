"""The card fails for a moment or it is changed. The next command finds the files, the buttons change the disk."""

from boards import needs
from images import D64
from sd2iec import WRITE_ERROR, WRITE_OK, TestCase, each

NEXT = 1


class ReadError(TestCase):
    """The card fails for a moment or is changed."""

    CONTENT = bytes(range(256)) * 20

    @each("a directory", "a D64", "a D81")
    def test_read_error(self, place):
        """A file in {} can be read and written again after an error of the card."""
        dev = self.start({"SUB/OTHER": b"x", "DISK.D64": D64()})
        if place == "a D81":
            self.assertStatus(dev.command(8, "N:DISK.D81,01"), 0)
        name = "SUB" if place == "a directory" else "DISK." + place[2:]
        self.assertStatus(dev.command(8, "CD:" + name), 0)
        self.assertStatus(dev.save(8, "FILE", self.CONTENT), 0)
        for reads, after in (1, 0), (2, 0), (5, 0), (1, 1), (1, 2), (1, 3), (1, 7):
            dev.fail_card(reads, after)
            loads = [dev.load(8, "FILE") for _ in range(reads + 1)]
            self.assertNotEqual(loads[0], self.CONTENT)
            self.assertEqual(loads[-1], self.CONTENT)
            self.assertStatus(dev.status(8), 0)
            dev.fail_card(reads)
            for _ in range(reads):
                dev.load(8, "$")
            name = "NEW%d%d" % (reads, after)
            self.assertStatus(dev.save(8, name, self.CONTENT), 0)
            self.assertEqual(dev.load(8, name), self.CONTENT)
        self.assertEqual(dev.load(8, "FILE"), self.CONTENT)

    @each("is inserted", "is in the device at power on")
    def test_new_card(self, when):
        """The card fails when it {}, a later command finds the files."""
        for reads in 1, 2, 3, 20:
            image = D64()
            image.add("FILE", self.CONTENT)
            files = {"DISK.D64": image}
            if when == "is inserted":
                dev = self.start(files)
                dev.insert_card(False)
                dev.fail_card(reads)
                dev.insert_card(True)
            else:
                dev = self.start(files, fail=(reads,))
            for _ in range(reads):
                dev.load(8, "$")
            self.assertStatus(dev.command(8, "CD:DISK.D64"), 0)
            self.assertEqual(dev.load(8, "FILE"), self.CONTENT)
            dev.fail_card(1)                                # the image stays in the drive now
            dev.load(8, "FILE")
            self.assertEqual(dev.load(8, "FILE"), self.CONTENT)

    def test_change_while_reading(self):
        """A card changed while the device reads is a new card, no image of the old one stays."""
        dev = self.start({"OTHER": self.CONTENT, "DISK.D64": D64()})
        self.assertStatus(dev.command(8, "CD:DISK.D64"), 0)
        self.assertStatus(dev.save(8, "FILE", self.CONTENT), 0)
        dev.fail_card(1, after=3, new_card=True)
        dev.load(8, "FILE")
        self.assertEqual(dev.load(8, "OTHER"), self.CONTENT)

    def test_no_answer(self):
        """The device does not write to a card before it is initialised again."""
        for commands in 10, 15, 20, 25, 40, 50:
            dev = self.start({"OTHER": self.CONTENT})
            dev.mute_card(commands)
            dev.load(8, "OTHER")
            dev.save(8, "FILE", self.CONTENT)
            dev.mute_card(0)
            self.assertEqual(dev.load(8, "OTHER"), self.CONTENT)
            self.assertStatus(dev.save(8, "NEW", self.CONTENT), 0)
            self.power_off()
            self.assertEqual(self.card.read("NEW"), self.CONTENT)
            self.card.check()

    @each(0, 1, 5)
    def test_change_while_recovering(self, commands):
        """A card changed after {} commands of the initialisation is a new card for the next command."""
        dev = self.start({"OTHER": self.CONTENT, "DISK.D64": D64()})
        self.assertStatus(dev.command(8, "CD:DISK.D64"), 0)
        dev.fail_card(1)
        dev.load(8, "$")
        dev.mute_card(commands + 1, new_card=True)
        self.assertEqual(dev.load(8, "OTHER"), self.CONTENT)

    def test_change_while_mounting(self):
        """A card changed while the device mounts it is mounted again before the command."""
        for after in range(2):                              # more reads belong to the command
            dev = self.start({"OTHER": self.CONTENT}, fail=(60,))
            dev.fail_card(1, after, new_card=True)
            self.assertEqual(dev.load(8, "OTHER"), self.CONTENT)

    def test_no_card(self):
        """I reports an error without a card, also after power on, and a new card is found."""
        dev = self.start({"OTHER": self.CONTENT}, card_present=False)
        for _ in range(2):
            self.assertStatus(dev.command(8, "I"), 21)
            self.assertStatus(dev.command(8, "I"), 21)
            dev.insert_card(True)
            self.assertStatus(dev.command(8, "I"), 0)
            self.assertEqual(dev.load(8, "OTHER"), self.CONTENT)
            dev.insert_card(False)

    def test_buttons_new_mount(self):
        """NEXT mounts the first image of the list again if the card had to be mounted again after an error."""
        dev = self.start({"A.D64": D64("A"), "B.D64": D64("B"), "AUTOSWAP.LST": b"A.D64\r\nB.D64\r\n"})
        dev.press(NEXT)
        self.assertEqual(dev.directory(8)[0], "A")
        dev.mute_card(30)
        dev.load(8, "$")
        dev.load(8, "$")
        dev.mute_card(0)
        self.assertEqual(dev.directory(8)[0], "CARD")
        for title in "A", "B", "A":
            dev.press(NEXT)
            self.assertEqual(dev.directory(8)[0], title)

    def test_rel_gap(self):
        """A record behind the end of a REL file is written with all before it, or there is an error."""
        content = b"".join((b"REC%d" % record).ljust(100, b"\0") for record in range(1, 81))
        complete = content + (b"\xff" + bytes(99)) * 39 + b"FAR".ljust(100, b"\0")

        def position(record):
            return b"P\x02" + record.to_bytes(2, "little") + b"\x01"

        for after in range(12):
            dev = self.start({})
            dev.command(8, "XE1")                           # an x00 file
            dev.open(8, 2, b"REC,L,\x64")
            for record in range(1, 81):
                dev.command(8, position(record))
                dev.write(8, 2, b"REC%d" % record)
            dev.close(8, 2)
            dev.status(8)
            dev.open(8, 2, b"REC,L,\x64")
            dev.command(8, position(120))
            dev.fail_card(1, after)
            dev.try_write(8, 2, b"FAR")
            errors = [dev.status(8)[:2]]
            dev.close(8, 2)
            errors.append(dev.status(8)[:2])
            dev.fail_card(0)
            dev.load(8, "$")
            if errors == ["00", "00"]:
                self.power_off()
                self.assertEqual(self.card.read(self.card.names()[0])[26:], complete)

    @each("read", "write")
    def test_buttons(self, access):
        """The buttons change the disk after a {} that fails, also if it failed at the button before."""
        for pressed in False, True:
            names = ["A.D64", "B.D64", "C.D64"]
            dev = self.start({**{name: D64(name[0]) for name in names}, "AUTOSWAP.LST": "\r\n".join([*names, ""]).encode()})
            dev.press(NEXT)
            if access == "read":
                dev.fail_card(1)
                dev.load(8, "$")
                dev.fail_card(5 * pressed)
            else:
                dev.limit_writes(0, WRITE_ERROR)
                dev.save(8, "FILE", self.CONTENT)
            if pressed:
                dev.press(NEXT)
            dev.fail_card(0)
            dev.limit_writes(0, WRITE_OK)
            titles = []
            for _ in range(3):
                dev.press(NEXT)
                titles.append(dev.directory(8)[0])
            self.assertEqual(sorted(titles), ["A", "B", "C"])

    @needs("MULTIDRIVE")
    def test_bad_drives(self):
        """A DRIVES.CFG that can never be read does not take the image out of the drive."""
        drives = b"8:0 = //\r\n9:0 = //B/\r\n"
        self.start({"DRIVES.CFG": drives, "B/OTHER": b"x", "DISK.D64": D64()})
        self.power_off()
        with open(self.card.path, "rb") as f:
            sector = f.read().index(drives) // 512
        dev = self.start(bad_sector=sector)
        self.assertStatus(dev.command(8, "CD:DISK.D64"), 0)
        self.assertStatus(dev.save(8, "FILE", self.CONTENT), 0)
        self.assertEqual(dev.load(8, "FILE"), self.CONTENT)
        self.assertNotIn("FILE", self.card.listing())

    @each(1, 2, 3)
    def test_two_partitions(self, reads):
        """The partitions of a card keep their numbers after {} reads that fail at power on."""
        self.two_partitions(self.CONTENT)
        for after in range(8):
            dev = self.start(fail=(reads, after))
            for number in 1, 2:
                self.assertEqual(dev.load(8, "%d:PART%d" % (number, number)), self.CONTENT)

    @needs("MULTIDRIVE")
    def test_drives(self):
        """The drives of DRIVES.CFG are there after a read that fails at power on."""
        for after in range(8):
            dev = self.start({"DRIVES.CFG": b"8:0 = //\r\n9:0 = //B/\r\n", "B/OTHER": self.CONTENT}, fail=(1, after))
            dev.load(8, "$")
            self.assertEqual(dev.load(9, "OTHER"), self.CONTENT)

    @needs("MULTIDRIVE")
    def test_drives_of_new_card(self):
        """DRIVES.CFG of a card that is changed while the device mounts it is used."""
        for after in range(14):
            dev = self.start({"DRIVES.CFG": b"8:0 = //\r\n9:0 = //B/\r\n", "B/OTHER": self.CONTENT}, fail=(1, after, 1))
            dev.load(8, "$")
            self.assertEqual(dev.load(9, "OTHER"), self.CONTENT)
