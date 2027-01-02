"""Fast loaders that send the bits with the edges of a line, the time between two does not matter.

The protocols come from the files in doc, the emulator plays the program on the computer.
"""

from functools import reduce
from operator import xor

from boards import needs
from images import D64
from loader import ATN, CLOCK, CONTENT, DATA, Bits, LoaderTest, around, drive_code
from sd2iec import each

OTHER = bytes(reversed(CONTENT))
SECTOR = CONTENT[:256]
NEXT, NEXT_WHERE = OTHER[:256], (2, 5)
WHERE = 2, 4


class Clocked(LoaderTest):
    """Bytes as edges of a line."""

    def disk(self):
        """Start in a D64 with two sectors."""
        image = D64()
        image.sector(*WHERE)[:] = SECTOR
        image.sector(*NEXT_WHERE)[:] = NEXT
        self.dev = self.start({"DISK.D64": image})
        self.assertStatus(self.dev.command(8, "CD:DISK.D64"), 0)

    def on_card(self, where):
        return bytes(self.card.image("DISK.D64").sector(*where))

    def bits(self, lines, order, low_is_1=True):
        """Return the bytes for the DATA lines read, order has the number of each bit."""
        result = bytearray()
        for i in range(0, len(lines), 8):
            result.append(sum((bool(line & DATA) != low_is_1) << bit
                              for line, bit in zip(lines[i:i + 8], order)))
        return bytes(result)


@needs("LOADER_GIJOE")
class GiJoe(Clocked):
    """G.I. Joe."""

    def clock_in(self, count):
        """Receive bytes, a bit after each edge of CLOCK."""
        edge = ["p0", "h%d" % CLOCK, *self.step(), "r", *self.step("p%d" % CLOCK), "r"]
        lines = self.dev.bus((edge * 4 + self.step(us=100)) * count)
        return self.bits(lines, range(8), low_is_1=False)

    def file(self):
        """Receive a file, $AC starts a mark."""
        data = b""
        while True:
            byte = self.clock_in(1)
            if byte == b"\xac":
                byte = self.clock_in(1)
                if byte == b"\xff":
                    return data
                if byte == b"\xf7":
                    self.assertEqual(data, b"\xfe\xfe")
                    return None
                if byte == b"\xc3":                         # another sector follows
                    continue
            data += byte

    @each("a directory", "a D64")
    def test_gijoe(self, place):
        """Read files from {} with the loader of G.I. Joe."""
        contents = {"%02d REST OF NAME" % size: CONTENT[:size] for size in (3, 98)}
        contents["70 REST OF NAME"] = CONTENT[:700]
        if place == "a D64":
            image = D64()
            for name, data in contents.items():
                image.add(name, data)
            self.dev = self.start({"DISK.D64": image})
            self.assertStatus(self.dev.command(8, "CD:DISK.D64"), 0)
        else:
            self.dev = self.start(contents)
        # the code ends with an RTS, the rest of a block does not count
        self.upload(0, 0x0500, drive_code(0x38a2, after=b"\x60") + b"\x60\x00")
        for name, data in contents.items():
            self.dev.bus(["p0"])
            self.greet()
            self.clock_out(b"\0" + name[:2].encode())
            self.assertEqual(self.file(), data)
        self.dev.bus(["p0"])
        self.greet()
        self.clock_out(b"\0XY")                             # no such file
        self.assertIsNone(self.file())
        self.dev.bus(["p0"])
        self.dev.press(1, 3000)                             # only a long key press ends it
        self.assertEqual(self.dev.load(8, "70*"), CONTENT[:700])


@needs("LOADER_DREAMLOAD")
class Dreamload(Clocked):
    """DreamLoad."""

    BITS = Bits(around((0, 1, 2, 3), 0), (0, 2, 4, 6), (1, 3, 5, 7), inverted=False)

    def clock_out(self, data):
        steps = []
        for byte in data:
            for i in range(8):
                low = (byte >> (7 - i) & 1) * DATA | (0 if i & 1 else CLOCK)
                steps += self.step("p%d" % low)
        self.dev.bus(steps + ["p0"])

    def command(self, *data):
        """Send the track and the sector, the old version uses ATN as the clock."""
        if not self.old:
            return self.clock_out(bytes(data))
        steps = []
        for byte in data:
            for level, clock, line in (ATN, 7, 5), (0, 6, 4), (ATN, 3, 1), (0, 2, 0):
                low = level | (byte >> clock & 1) * CLOCK | (byte >> line & 1) * DATA
                steps += self.step("p%d" % low)
        return self.dev.bus(steps + ["p0"])

    def sector(self):
        """Receive the status, a sector and its checksum."""
        steps = ["l%d" % DATA]
        for level in (ATN, 0) * 2:
            steps += [*self.step(), "r", "r", "p%d" % level]
        start = self.dev.bus(steps)
        lines = self.dev.bus(steps[1:] * 257)
        status, *data, checksum = self.BITS.decode(start + lines)
        self.assertEqual(status, 0)
        self.assertEqual(checksum, reduce(xor, data))
        return bytes(data)

    @each(("new", 0x48), ("new, 2006", 0xbf), ("old", 0xac), ("old, 2004", 0xdc))
    def test_dreamload(self, version, checksum):
        """Read sectors with DreamLoad, {} version."""
        self.old = "old" in version
        self.disk()
        self.upload(0x2e69, 0x0700)
        self.dev.run(20)
        self.clock_out(bytes((checksum,)) + bytes(1023))
        self.dev.run(20)
        for _ in range(2):
            self.command(*WHERE)
            self.assertEqual(self.sector(), SECTOR)
            self.dev.run(5)
            self.command(*NEXT_WHERE)
            self.assertEqual(self.sector(), NEXT)
            self.dev.run(5)
        self.command(0, 1)                                  # the start of the directory
        self.assertEqual(self.sector(), self.on_card((18, 1)))
        self.dev.run(5)
        self.command(0, 2)                                  # only the LED
        self.dev.run(5)
        self.command(0, 0)                                  # quit
        self.finish()


@needs("LOADER_NIPPON")
class Nippon(Clocked):
    """Nippon."""

    def start_command(self):
        self.dev.bus(["h%d" % CLOCK, "p%d" % ATN, "l%d" % CLOCK, "p0"])

    def clock_out(self, data):
        steps = []
        for byte in data:
            steps += [*self.step(), "h%d" % CLOCK]
            for i in range(8):
                low = (byte >> i & 1) * DATA
                steps += self.step("p%d" % low) + self.step("p%d" % (low | CLOCK)) + ["p%d" % low]
            steps += [*self.step(us=5), "p0"]
        self.dev.bus(steps)

    def clock_in(self, count):
        steps = [*self.step(), "h%d" % CLOCK]
        for _ in range(8):
            steps += [*self.step("p%d" % CLOCK), "r", *self.step("p0", us=5)]
        return self.bits(self.dev.bus(steps * count), range(8), low_is_1=False)

    def test_nippon(self):
        """Read and write sectors with the loader of Nippon."""
        self.disk()
        self.upload(0x43c1, 0x0300)
        self.dev.run(20)
        for where, data in (WHERE, SECTOR), (NEXT_WHERE, NEXT):
            self.start_command()
            self.clock_out(bytes((where[0], where[1] | 0x80)))
            self.assertEqual(self.clock_in(256), data)
        self.start_command()
        self.clock_out(bytes(WHERE) + OTHER[100:356])
        self.start_command()
        self.clock_out(bytes((WHERE[0], WHERE[1] | 0x80)))
        self.assertEqual(self.clock_in(256), OTHER[100:356])
        self.start_command()
        self.clock_out(b"\xff")                             # quit
        self.assertEqual(self.dev.bus(self.step("p0", us=50) + ["r"]), bytes((ATN | DATA | CLOCK,)))
        self.finish()
        self.assertEqual(self.on_card(WHERE), OTHER[100:356])
        self.assertEqual(self.on_card(NEXT_WHERE), NEXT)


@needs("LOADER_SAMSJOURNEY")
class SamsJourney(Clocked):
    """Sam's Journey."""

    def clock_out(self, data):
        """Send bytes, a bit pulls DATA or CLOCK and the drive answers with the other line."""
        steps = []
        for byte in data:
            for i in range(8):
                line, answer = (DATA, CLOCK) if byte >> i & 1 else (CLOCK, DATA)
                steps += ["h%d" % (CLOCK | DATA), "p%d" % line, "l%d" % answer, "p0"]
        self.dev.bus(steps)

    def block(self):
        """Receive the mark and the data of a block."""
        def receive(count):
            steps = []
            for level in (0, ATN) * 2:
                steps += [*self.step("p%d" % level), "r", "r"]
            return self.BITS.decode(self.dev.bus(steps * count))

        self.dev.bus(["h%d" % (CLOCK | DATA), "p%d" % ATN, "l%d" % (CLOCK | DATA)])
        size = receive(1)[0] or 256
        mark, *data = receive(size - 1)
        self.dev.bus(self.step("p0"))
        return mark, bytes(data)

    BITS = Bits(around((0, 1, 2, 3), 0), (7, 6, 3, 2), (5, 4, 1, 0), inverted=True)

    def command(self, number, *parameters):
        self.clock_out(bytes((number, len(parameters), *parameters)))

    def file(self):
        result, last = b"", 0
        while not last:
            last, data = self.block()
            self.assertLess(last, 2, "error")
            result += data
        return result

    @each("a directory", "a D64")
    def test_samsjourney(self, place):
        """Read and write files in {} with the loader of Sam's Journey."""
        contents = {"%02X" % size: CONTENT[:size] for size in (0x03, 0x1A, 0xFD)}
        contents["7B"] = CONTENT[:700]
        contents["8C"] = CONTENT[:254]
        if place == "a D64":
            image = D64()
            for name, data in contents.items():
                image.add(name, data)
            self.dev = self.start({"DISK.D64": image})
            self.assertStatus(self.dev.command(8, "CD:DISK.D64"), 0)
        else:
            self.dev = self.start(contents)
        self.upload(0x6af4, 0x0400)

        self.command(1)                                     # the directory
        listing = self.file()
        places = {listing[i]: listing[i + 1:i + 3] for i in range(0, len(listing), 3)}
        self.assertEqual(set(places), {int(name, 16) for name in contents})
        for name, data in contents.items():
            self.command(2, int(name, 16))
            self.assertEqual(self.file(), data)
            self.command(0x82, *places[int(name, 16)])
            self.assertEqual(self.file(), data)
        self.command(2, 0x55)                               # no such file
        self.assertEqual(self.block(), (0xff, b""))
        self.command(7)                                     # no such command
        self.assertEqual(self.block(), (0xff, b""))

        for command, where, data in (3, b"\x7b", OTHER[:700]), (0x83, places[0x1A], OTHER[50:76]):
            self.command(command, *where)
            self.assertEqual(self.block(), (0, b""))
            for i in range(0, len(data), 200):
                part = data[i:i + 200]
                self.clock_out(bytes((len(part),)) + part)
            self.clock_out(b"\0")
        self.command(2, 0x7b)
        self.assertEqual(self.file(), OTHER[:700])
        self.command(2, 0x1a)
        self.assertEqual(self.file(), OTHER[50:76])
        self.dev.bus(self.step("p%d" % ATN, us=2000))       # ATN ends it
        self.finish()
        self.assertEqual(self.dev.load(8, "7B"), OTHER[:700])

        self.upload(0x6af4, 0x0400)
        self.dev.fail_card(100000)
        self.command(1)
        self.assertEqual(self.block(), (0xff, b""))         # one error, then it waits for a command
        self.dev.fail_card(0)
        self.command(7)
        self.assertEqual(self.block(), (0xff, b""))
        self.dev.bus(self.step("p%d" % ATN, us=2000))
        self.finish(20)

        for size in 1, 20, 254, 255:                        # ATN ends it while it saves
            self.upload(0x6af4, 0x0400)
            self.command(3, 0x1a)
            self.assertEqual(self.block(), (0, b""))
            self.clock_out(bytes((255,)) + OTHER[:size])
            self.finish()
            self.assertEqual(self.dev.load(8, "1A"), OTHER[:size])


@needs("LOADER_ANOTHERWORLD")
class AnotherWorld(Clocked):
    """Another World.

    Not as in doc: the first bit is taken when CLOCK goes low, and the next track follows a sector of a file.
    """

    def command(self, a, b, code, data=b""):
        """Wait until DATA moves, then send three bytes and the data."""
        self.dev.bus(["l%d" % DATA, "h%d" % DATA, *self.step("p%d" % CLOCK, us=100)])
        self.clock_out(bytes((a, b, code)) + data)

    def clock_out(self, data):
        steps = self.step("p0")
        for byte in data:
            for i in range(8):
                low = (byte >> (7 - i) & 1) * DATA
                old, new = (CLOCK, 0) if i & 1 else (0, CLOCK)
                steps += self.step("p%d" % (low | old)) + self.step("p%d" % (low | new))
        self.dev.bus(steps + ["p0"])

    def clock_in(self, count):
        steps = [*self.step(), "h%d" % CLOCK]
        pair = [*self.step(), "r", *self.step("p%d" % CLOCK), "r", "p0"]
        return self.bits(self.dev.bus((steps + pair * 4) * count), range(7, -1, -1))

    def page(self, number):
        self.command(0, number, 0x0e)
        return self.clock_in(256)

    def test_anotherworld(self):
        """Read and write sectors with the loader of Another World."""
        self.disk()
        self.upload(0xa018, 0x0500)
        self.dev.run(600)
        self.command(*WHERE, 0x02)                          # read a sector
        self.assertEqual(self.page(7), SECTOR)
        self.command(0, 5, 0x04)                            # copy it
        self.command(*NEXT_WHERE, 0x02)
        self.assertEqual(self.page(7), NEXT)
        self.assertEqual(self.page(5), SECTOR)
        self.command(0, 0, 0x08)                            # move the head
        self.command(0, 0, 0x0a)                            # read the BAM
        self.command(0, 0, 0x10)                            # not write protected
        self.assertEqual(self.clock_in(1), b"\x10")
        self.command(0, 0, 0x0c, OTHER[100:356])            # send a page and write it
        self.command(*WHERE, 0x06)
        self.command(*NEXT_WHERE, 0x02)
        self.command(*WHERE, 0x02)
        self.assertEqual(self.page(7), OTHER[100:356])
        self.command(0, 0, 0x12)                            # quit
        self.dev.run(500)
        self.finish()
        self.assertEqual(self.on_card(WHERE), OTHER[100:356])

    def test_anotherworld_file(self):
        """Read a file with the loader of Another World."""
        image = D64()
        image.add("FILE", CONTENT[:700])
        start = image.files()["FILE"][1]
        self.dev = self.start({"DISK.D64": image})
        self.assertStatus(self.dev.command(8, "CD:DISK.D64"), 0)
        self.upload(0xa018, 0x0500)
        self.dev.run(600)
        self.command(*start, 0x00)
        data, track = b"", 1
        while track:                                        # the next track follows a sector
            *sector, track = self.clock_in(255)
            data += bytes(sector)
        self.assertEqual(len(data), 3 * 254)
        self.assertEqual(data[:700], CONTENT[:700])
        self.command(0, 0, 0x12)
        self.dev.run(500)
        self.finish()
