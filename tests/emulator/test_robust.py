"""Full cards, write errors, power cuts and wrong commands.

What must hold after each of them:
- the files that were not written are intact,
- the FAT has no damage, after a power cut only space without a file is allowed,
- the device starts and answers.
"""

import itertools
import random

from boards import only_on
from images import D64
from sd2iec import WRITE_ERROR, WRITE_LOST, WRITE_OK, TestCase, each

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
