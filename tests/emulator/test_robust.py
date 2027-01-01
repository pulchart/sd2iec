"""Full cards, write errors, power cuts and wrong commands.

What must hold after each of them:
- the files that were not written are intact,
- the FAT has no damage, after a power cut only space without a file is allowed,
- the device starts and answers.
"""

import itertools
import os
import random
import struct

from boards import needs, only_on
from images import D64, D81
from sd2iec import WRITE_ERROR, WRITE_LOST, WRITE_OK, Card, TestCase, each

NEXT = 1

KEEP = b"\x01\x08" + random.Random(1).randbytes(1000)
DATA = b"\x01\x08" + random.Random(2).randbytes(2000)
OLD = b"\x01\x08" + random.Random(3).randbytes(1500)

# name of the action and what the computer does
ACTIONS = {
    "a SAVE": lambda dev: dev.save(8, "NEW", DATA),
    "a SAVE with replace": lambda dev: dev.save(8, "@:OLD", DATA),
    "a scratch": lambda dev: dev.command(8, "S:OLD"),
    "a rename": lambda dev: dev.command(8, "R:NEW=OLD"),
    "a copy": lambda dev: dev.command(8, "C:NEW=OLD"),
}

# these copy the file, because it loses or gets the header of an x00 file
HEADER = b"C64File\0OLD".ljust(26, b"\0")
CONVERSIONS = {
    "EC:OLD": ("old.S00", HEADER + OLD, 4),
    "EC:OLD=TMP1": ("tmp1.SEQ", OLD, 1),
}
ALL_ACTIONS = ACTIONS | {name: lambda dev, name=name: dev.command(8, name) for name in CONVERSIONS}


class Robust(TestCase):
    """Full cards, write errors, power cuts and wrong commands."""

    MEGABYTES = 8
    settings = ()

    def prepare(self, place):
        """Make the card once, each step starts with a copy of it."""
        files = {"KEEP": KEEP, "OLD": OLD}
        if place == "D64":
            image = D64()
            for name, data in files.items():
                image.add(name, data)
            files = {"DISK.D64": image}
        self.start(files)
        self.power_off()
        with open(self.card.path, "rb") as f:
            self.original = f.read()

    def enter(self, place):
        dev = self.start()
        if place == "D64":
            self.assertStatus(dev.command(8, "CD:DISK.D64"), 0)
        return dev

    def interrupt(self, action, place, mode, blocks):
        """Do the action, the writes stop after that many blocks.

        Return the status the computer gets and how many blocks were not written.
        """
        self.power_off()
        with open(self.card.path, "wb") as f:
            f.write(self.original)
        dev = self.enter(place)
        for command in self.settings:
            dev.command(8, command)
        dev.limit_writes(blocks, mode)
        status = ALL_ACTIONS[action](dev)
        dev.run(3000)
        failed = dev.limit_writes(0, WRITE_OK)
        self.power_off()
        return int(status[:2]), failed

    @only_on("larsp-oled")
    @each(*ACTIONS)
    def test_power_cut_on_card(self, action):
        """Cut the power after every written block of {} on the card."""
        self.power_cut(action, "card")

    @only_on("larsp-oled")
    @each(*ACTIONS)
    def test_power_cut_in_d64(self, action):
        """Cut the power after every written block of {} in a D64."""
        self.power_cut(action, "D64")

    def power_cut(self, action, place):
        self.prepare(place)
        for blocks in itertools.count():
            failed = 0          # stop after an exception
            with self.subTest(written_blocks=blocks):
                _, failed = self.interrupt(action, place, WRITE_LOST, blocks)
                self.card.check(power_cut=failed)
                dev = self.enter(place)
                kept = {"KEEP": KEEP}
                if action in ("a SAVE", "a copy"):
                    kept["OLD"] = OLD
                elif action == "a rename":
                    kept["OLD" if dev.load(8, "OLD") else "NEW"] = OLD
                for name, data in kept.items():
                    self.assertEqual(dev.load(8, name), data)
                if place == "D64":
                    self.assertAllocated(kept)
            if not failed:
                break

    @only_on("larsp-oled")
    @each(*CONVERSIONS)
    def test_power_cut_while_converting(self, action):
        """Cut the power after every written block of {}, one complete file is left."""
        file, data, mode = CONVERSIONS[action]
        self.start({"KEEP": KEEP, file: data})
        self.power_off()
        with open(self.card.path, "rb") as f:
            self.original = f.read()
        self.settings = ["XE%d" % mode, "XE+"]
        for blocks in itertools.count():
            failed = 0          # stop after an exception
            with self.subTest(written_blocks=blocks):
                _, failed = self.interrupt(action, "card", WRITE_LOST, blocks)
                self.card.check(power_cut=failed)
                self.assertEqual(self.card.read("KEEP"), KEEP)
                self.assertTrue({OLD, HEADER + OLD} & {self.card.read(name) for name in self.card.names()})
            if not failed:
                break

    def assertAllocated(self, names):
        """A later SAVE must not get the sectors of these files."""
        image = self.card.image("DISK.D64")
        for name in names:
            for track, sector in image.follow(image.files()[name][1]):
                self.assertFalse(image.is_free(track, sector),
                                 "%d/%d of %s is free" % (track, sector, name))

    @only_on("larsp-oled")
    @each(*ACTIONS)
    def test_write_error(self, action):
        """The card refuses a block of {}, the computer gets an error."""
        self.prepare("card")
        for blocks in itertools.count():
            failed = 0          # stop after an exception
            with self.subTest(written_blocks=blocks):
                status, failed = self.interrupt(action, "card", WRITE_ERROR, blocks)
                problems = self.card.check(power_cut=failed)
                dev = self.enter("card")
                self.assertEqual(dev.load(8, "KEEP"), KEEP)
                if action in ("a SAVE", "a copy"):
                    self.assertEqual(dev.load(8, "OLD"), OLD)
                self.assertStatus(dev.save(8, "AGAIN", DATA), 0)
                self.assertEqual(self.card.read("AGAIN"), DATA)
                # FatFs ignores an error of the second FAT, the first one counts
                second_fat = failed == 1 and "FATs differ" in problems
                if not second_fat:
                    self.assertEqual(status >= 20, failed > 0, "status %d" % status)
            if not failed:
                break

    def test_full_card(self):
        """A full card gives 72, the other files stay intact."""
        self.start({"KEEP": KEEP})
        self.power_off()
        self.card.fill(leave=2)
        dev = self.start()
        self.assertStatus(dev.save(8, "NEW", DATA), 72)
        self.assertEqual(dev.load(8, "KEEP"), KEEP)
        dev.command(8, "S:NEW")
        self.assertStatus(dev.save(8, "SMALL", b"\x01\x08small"), 0)
        self.assertEqual(self.card.read("SMALL"), b"\x01\x08small")
        self.power_off()
        self.card.check()

    @each(*range(8))
    def test_random_commands(self, seed):
        """Send 150 damaged commands and names, series {}."""
        rng = random.Random(seed)
        image = D64()
        image.add("KEEP", KEEP)
        dev = self.start({"KEEP": KEEP, "SUB/ONE": OLD, "DISK.D64": image})
        sent = []
        for _ in range(150):
            command = self.damaged(rng)
            sent.append(command)
            with self.subTest(commands=sent[-5:]):
                if rng.random() < 0.7:
                    dev.try_write(8, 15, command)
                else:
                    channel = rng.randrange(0, 15)
                    dev.open(8, channel, command)
                    dev.try_read(8, channel, 300)
                    dev.close(8, channel)
                if command.startswith((b"M-R", b"G-P")):
                    dev.status(8)       # the answer of these is no status
                self.assertRegex(dev.status(8), r"^\d\d,.*,\d+,\d+$")
        self.power_off()
        self.card.check()

    COMMANDS = [b"S:SUB", b"R:NEW=KEEP", b"C:NEW=KEEP,ONE", b"CD:SUB", b"CD//", b"CD:_",
                b"CD:DISK.D64", b"MD:NEW", b"RD:NEW", b"N:DISK,ID", b"V", b"I", b"$", b"$:K*=P",
                b"$=P", b"$=T", b"KEEP,P,R", b"NEW,S,W", b"NEW,L,\x20", b"#", b"##2", b"U1:2 0 18 0",
                b"U2:2 0 18 0", b"B-P:2 0", b"B-A 0 1 0", b"B-F 0 1 0", b"P\x02\x01\x00\x01",
                b"M-R\x00\x03\x10", b"G-P", b"CP1", b"E?:KEEP", b"ET:KEEP,S", b"EC:KEEP",
                b"EL:KEEP", b"A:H=KEEP", b"D:NAME,ID", b"X", b"XE5", b"XE1", b"XE+", b"XI1",
                b"XV+9:0=//SUB/", b"XV-", b"XS:KEEP", b"XS", b"D1=0", b"@:KEEP,P,W", b"T-RA"]

    def damaged(self, rng):
        """Return a command with a few wrong bytes, too short or too long."""
        command = bytearray(rng.choice(self.COMMANDS))
        for _ in range(rng.choice([0, 1, 1, 2, 5])):
            place = rng.randrange(len(command) + 1)
            change = rng.random()
            if change < 0.4:
                command[place:place + 1] = bytes([rng.randrange(256)])
            elif change < 0.6:
                command[place:place] = bytes([rng.choice(b":=,/*?@$_ ")])
            elif change < 0.8 and len(command) > 1:
                del command[place:place + 2]
            else:
                command[place:place] = bytes([rng.randrange(256)]) * rng.choice([20, 100, 250])
        command = bytes(command) or b"I"
        # these start code, restart the board or write to any sector of the card
        dangerous = b"M-E", b"M-W", b"DW", b"U", b"W"
        if command.startswith(dangerous) and not command.startswith((b"U1:", b"U2:")):
            return b"I"
        return command


class ReadError(TestCase):
    """The card fails for a moment."""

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

    @each("a D64", "a D81", "a directory")
    def test_write_error(self, place):
        """After a failed write in {} the next file goes there too, not to the root of the card."""
        name = "SUB" if place == "a directory" else "DISK." + place[2:]
        for loads in 0, 2:                                  # while the card still fails
            dev = self.start({"SUB/OTHER": b"x", "DISK.D64": D64()})
            if place == "a D81":
                self.assertStatus(dev.command(8, "N:DISK.D81,01"), 0)
            self.assertStatus(dev.command(8, "CD:" + name), 0)
            self.assertStatus(dev.save(8, "FILE", self.CONTENT), 0)
            root = [name for name in self.card.listing() if "/" not in name]
            for blocks in range(8):
                dev.limit_writes(blocks, WRITE_ERROR)
                self.assertNotEqual(dev.save(8, "LOST%d" % blocks, self.CONTENT)[:2], "00")
                for _ in range(loads):
                    dev.load(8, "FILE")
                dev.limit_writes(0, WRITE_OK)
                dev.load(8, "$")
                self.assertEqual(dev.load(8, "FILE"), self.CONTENT)
                self.assertStatus(dev.save(8, "NEW%d" % blocks, self.CONTENT), 0)
                self.assertEqual(dev.load(8, "NEW%d" % blocks), self.CONTENT)
                self.assertStatus(dev.command(8, "S:LOST%d" % blocks), 1)
                self.assertStatus(dev.save(8, "LAST%d" % blocks, self.CONTENT), 0)
                self.assertEqual(dev.load(8, "NEW%d" % blocks), self.CONTENT)
            self.assertEqual([name for name in self.card.listing() if "/" not in name], root)
            self.power_off()
            self.card.check(power_cut=True)                 # space without a file is allowed
            if place != "a directory":
                self.card.image(name, D81 if place == "a D81" else D64).check(lost_space=True)

    @each("a D64", "a D81")
    def test_write_error_bam(self, place):
        """The BAM of {} is written after an error, the image is not left before."""
        name = "DISK." + place[2:]
        for still_fails, blocks in itertools.product((False, True), range(8)):
            dev = self.start({"DISK.D64": D64()})
            if place == "a D81":
                self.assertStatus(dev.command(8, "N:DISK.D81,01"), 0)
            self.assertStatus(dev.command(8, "CD:" + name), 0)
            self.assertStatus(dev.save(8, "FILE", self.CONTENT), 0)
            dev.limit_writes(blocks, WRITE_ERROR)
            dev.save(8, "LOST", DATA)
            dev.load(8, "$")
            if still_fails:
                self.assertNotEqual(dev.command(8, "CD_")[:2], "00")
            dev.limit_writes(0, WRITE_OK)
            dev.load(8, "$")
            self.assertStatus(dev.command(8, "CD_"), 0)
            self.assertStatus(dev.command(8, "CD:" + name), 0)
            self.assertStatus(dev.save(8, "NEW", self.CONTENT), 0)
            dev.command(8, "S:LOST")
            self.assertStatus(dev.save(8, "LAST", self.CONTENT), 0)
            for file in "FILE", "NEW", "LAST":
                self.assertEqual(dev.load(8, file), self.CONTENT)
            self.power_off()
            self.card.image(name, D81 if place == "a D81" else D64).check(lost_space=True)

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

    def two_partitions(self):
        """Put a card with two partitions into the device, each has a file with its number."""
        image, table = bytearray(2048 * 512), 446
        for number in 1, 2:
            card = Card(os.path.join(self.directory, "part"), {"PART%d" % number: self.CONTENT}, 32, 16)
            with open(card.path, "rb") as f:
                content = f.read()
            image[table:table + 16] = struct.pack("<4xB3xII", 6, len(image) // 512, len(content) // 512)
            table += 16
            image += content
        image[510:512] = b"\x55\xaa"
        self.start({})
        self.power_off()
        with open(self.card.path, "wb") as f:
            f.write(image)

    @each(1, 2, 3)
    def test_two_partitions(self, reads):
        """The partitions of a card keep their numbers after {} reads that fail at power on."""
        self.two_partitions()
        for after in range(8):
            dev = self.start(fail=(reads, after))
            for number in 1, 2:
                self.assertEqual(dev.load(8, "%d:PART%d" % (number, number)), self.CONTENT)

    def test_change_while_writing(self):
        """Nothing of a file that is open on partition 2 goes to the next card."""
        self.two_partitions()
        for size in 100, 600, 5000:
            dev = self.start()
            dev.open(8, 2, "2:OPEN%d,P,W" % size)
            dev.write(8, 2, self.CONTENT[:size])
            dev.insert_card(False)
            with open(self.card.path, "rb") as f:
                before = f.read()
            dev.insert_card(True)
            self.assertEqual(dev.load(8, "1:PART1"), self.CONTENT)
            self.assertEqual(dev.load(8, "2:PART2"), self.CONTENT)
            with open(self.card.path, "rb") as f:
                self.assertTrue(f.read() == before, "the device has written to the new card")

    def test_write_error_two_partitions(self):
        """A file is complete or its close reports an error if another partition is read after a write that fails."""
        self.two_partitions()
        for size, loads in itertools.product((100, 600, 2000), (1, 2, 3)):
            dev = self.start()
            name = "F%d%d" % (size, loads)
            dev.open(8, 2, "1:%s,P,W" % name)
            dev.write(8, 2, self.CONTENT[:size])
            dev.limit_writes(0, WRITE_ERROR)
            for _ in range(loads):
                dev.load(8, "2:PART2")
            dev.limit_writes(0, WRITE_OK)
            dev.status(8)
            taken = dev.try_write(8, 2, self.CONTENT[size:])
            dev.close(8, 2)
            if taken and dev.status(8).startswith("00"):
                self.assertEqual(dev.load(8, "1:" + name), self.CONTENT)
            self.assertStatus(dev.save(8, "1:NEW" + name, self.CONTENT), 0)
            self.assertEqual(dev.load(8, "1:NEW" + name), self.CONTENT)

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
