"""The card cannot be written for a moment, or it is changed. No file is lost and none goes to a wrong place."""

import itertools
import random

from images import D64, D81
from sd2iec import WRITE_ERROR, WRITE_OK, TestCase, each

DATA = b"\x01\x08" + random.Random(2).randbytes(2000)


class WriteError(TestCase):
    """The card cannot be written for a moment or is changed."""

    CONTENT = bytes(range(256)) * 20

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

    def test_change_while_writing(self):
        """Nothing of a file that is open on partition 2 goes to the next card."""
        self.two_partitions(self.CONTENT)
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
        self.two_partitions(self.CONTENT)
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
