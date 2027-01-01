"""Fast loaders of demos: Bitfire, BoozeLoader, Sparkle and Spindle.

They do not use the directory of the disk, each has its own layout. The tests build such disks and
play the program on the computer, both from the files in doc.
"""

import itertools
import random

from boards import needs
from images import D64
from loader import ATN, CLOCK, DATA, Bits, LoaderTest, around, drive_code
from sd2iec import each

NEXT = 1
SECTORS = D64().sectors


def data(size, seed=1):
    return random.Random(seed).randbytes(size)


class Demo(LoaderTest):
    """ATN is the clock for two bits on CLOCK and DATA."""

    BITS = Bits(around((0, 1, 2, 3), 0), (0, 2, 4, 6), (1, 3, 5, 7), inverted=False)

    pause = 0       # ms, the computer does something else before it takes a block, ATN is low

    def clock_in(self, count, bits=BITS):
        """Receive bytes, ATN stays low after the last."""
        steps = []
        for level in (0, ATN) * 2:
            steps += [*self.step("p%d" % level), "r", "r"]
        return bits.decode(self.dev.bus(steps * count))

    def clock_steps(self, content, clock, line, low_is_1=True, start=0, hold=0, edge=30, pause=50):
        """Steps to send bytes, a bit with each edge of clock. start: it is low before, hold: a line that stays low."""
        steps = []
        for byte in content:
            for i in range(8):
                low = hold | (clock if (i % 2 == 0) != bool(start) else 0)
                steps += self.step("p%d" % (low | (line if (byte >> i & 1) == low_is_1 else 0)), us=edge)
            steps += self.step("p%d" % (hold | (clock if start else 0)), us=pause)
        return steps

    def clock_out(self, *args, **kwargs):
        self.dev.bus(self.clock_steps(*args, **kwargs))

    def insert(self, *images):
        """Start with these disks in a swap list, the first is in the drive."""
        names = ["DISK%d.D64" % i for i in range(len(images))]
        self.dev = self.start({**dict(zip(names, images)), "AUTOSWAP.LST": "\r\n".join([*names, ""]).encode()})
        self.dev.press(NEXT)

    def end(self, atn=0):
        """The loader ends now. It releases the bus, or answers ATN if it is low."""
        lines = self.dev.bus([*self.step("p%d" % (atn and ATN | CLOCK), us=300), "r"])
        self.assertEqual(lines[0], 0 if atn else ATN | DATA | CLOCK)
        self.assertStatus(self.dev.status(8), 0)            # ATN stays low until then

    STARTS = (False, False), (False, True), (True, True)    # C128, button: SYS 64738 or one of the computers

    def reset(self, c128, button, place, present=True):
        """The computer is reset and the KERNAL calls the drive, it must not wait forever.

        The times are from VICE. A C128 calls the drive when it starts, a C64 with the first LOAD.
        button: it pulls all lines, SYS 64738 does not. present: the first call must find the drive.
        """
        if button:
            self.dev.bus(["p%d" % (ATN | CLOCK | DATA)])
            self.dev.run(207 if c128 else 200)
        self.dev.bus(["p0", "m", "t66"])
        self.dev.run(949 if c128 else 0)
        self.dev.bus(["p%d" % CLOCK])
        self.dev.run(558 if c128 else 2500)
        answer = self.dev.bus(["p%d" % (ATN | CLOCK), "m", "t1100", "r", "p%d" % ATN])[0] & DATA == 0
        self.assertTrue(answer or c128 or not present, place)   # a C128 starts also without a drive
        for _ in range(40):                                 # the KERNAL has no limit here
            if self.dev.bus(["r"])[0] & DATA:
                break
            self.dev.run(100)
        else:
            self.fail("the %s waits forever, %s" % ("C128" if c128 else "C64", place))
        self.dev.bus(["p0"])
        self.dev.run(2600)
        self.assertStatus(self.dev.status(8), 0)

    def edges(self, count):
        """The computer changes ATN so many times and does not look at the data."""
        for i in range(count):
            self.dev.bus(self.step("p%d" % (ATN * (i % 2))))

    def reset_in_block(self, start, size):
        """The reset comes after each bit pair of a byte, also of the last. start() begins a block of this size."""
        for (c128, button), count in itertools.product(self.STARTS, (8, 9, 10, 11, *range(4 * size - 3, 4 * size + 1))):
            start()
            self.clock_in(count // 4)
            self.edges(count % 4)
            self.reset(c128, button, count)

    def abort(self):
        """The computer stops in the middle of a block, the drive ends the loader after a while."""
        self.clock_in(100)
        self.given_up()

    def given_up(self):
        """The computer releases the bus, and so does the drive after a while."""
        self.dev.bus(self.step("p0"))
        self.dev.run(5000)
        self.assertEqual(self.dev.bus(["r"])[0], ATN | DATA | CLOCK)
        self.finish()

    def start_code(self, address, crc, size, tail):
        """Send code of this size after M-E, the last bytes of it do not count for the CRC."""
        before = bytes(size - 2 - tail)
        self.execute(address, before + drive_code(crc, before=before) + b"\x01" * tail)


@needs("LOADER_BOOZE")
class Booze(Demo):
    """BoozeLoader."""

    FILES = data(254, 1), data(3, 2), data(5000, 3), data(1, 4)

    def disk(self, number, table):
        """A disk with the files, table: the sector with the start of each file."""
        image = D64()
        self.starts = [image.chain(content)[0] for content in self.FILES]
        image.sector(18, 0)[255] = number
        if table:
            for i, start in enumerate(self.starts):
                image.sector(18, table)[2 * i:2 * i + 2] = bytes(start)
        return image

    def request(self, *command):
        """Send bytes, ATN is the clock, CLOCK the data and DATA the answer."""
        steps = []
        for byte in command:
            for i in range(8):
                steps += [*self.step("p%d" % ATN), "h%d" % DATA]
                steps += [*self.step("p%d" % ((byte >> i & 1) * CLOCK)), "l%d" % DATA]
        self.dev.bus([*steps, "p%d" % ATN])

    def file(self):
        """Receive the sectors of a file with their links."""
        result, track = b"", 1
        while track:
            self.dev.bus(["p%d" % ATN, "h%d" % DATA])
            self.dev.run(self.pause)
            track, last = self.clock_in(2)
            result += self.clock_in(254 if track else last - 1)
            self.dev.bus(self.step("p0"))
        return result

    def test_booze_pause(self):
        """BoozeLoader waits for a computer that takes a block late."""
        self.pause = 3000
        self.insert(self.disk(1, 9))
        self.upload(0x0c48, 0x0373)
        self.dev.run(100)
        self.request(2)
        self.assertEqual(self.file(), self.FILES[2])

    def test_booze_reset(self):
        """A reset of the computer ends BoozeLoader, wherever it comes."""
        self.FILES = [bytes(len(content)) for content in self.FILES]    # the drive holds both lines
        self.insert(self.disk(1, 9))

        def start():
            self.upload(0x0c48, 0x0373)
            self.dev.run(100)
            self.request(2)
            self.dev.bus(["h%d" % DATA])

        self.reset_in_block(start, 256)

    @each(("the start code", 9), ("the start code", 12), ("an uploaded loader", 6))
    def test_booze(self, code, table):
        """Load files with BoozeLoader and {}, the table of files is in sector {}."""
        disks = [self.disk(number, table) for number in (1, 2)]
        if table == 6:
            for disk in disks:
                disk.sector(18, 6)[0] = 1
        self.insert(*disks)
        if code == "the start code":
            self.start_code(0x020b, *((0xe711, 0x24, 2) if table == 9 else (0xf674, 0x22, 2)))
        else:
            self.upload(0x0c48, 0x0373)
        self.dev.run(100)
        for number, content in [*enumerate(self.FILES), (0, self.FILES[0])]:
            self.request(number)
            self.assertEqual(self.file(), content)

        self.request(0x82)                                  # wait for disk 2
        self.dev.run(300)
        self.assertFalse(self.dev.bus(["r"])[0] & DATA)
        self.dev.press(NEXT)
        self.dev.bus(["h%d" % DATA, *self.step("p0")])
        self.request(2)
        self.assertEqual(self.file(), self.FILES[2])

        self.request(0xff)                                  # ignore the bus
        self.dev.bus(self.step("p0", us=100))
        for low in (CLOCK, DATA, ATN) * 20:
            self.dev.bus([*self.step("p%d" % low, us=60), *self.step("p0", us=60)])
        self.assertEqual(self.dev.bus(["r"])[0], ATN | DATA | CLOCK)
        self.dev.bus([*self.step("p%d" % ATN, us=18), *self.step("p0", us=18), *self.step("p%d" % ATN, us=18),
                      "p0", "l%d" % DATA, "h%d" % DATA, *self.step()])
        self.request(1)
        self.assertEqual(self.file(), self.FILES[1])
        self.request(2)
        self.dev.bus(["h%d" % DATA])
        self.abort()
        self.upload(0x0c48, 0x0373)
        self.dev.run(100)
        self.request(len(self.FILES))                       # no file ends it
        self.end(ATN)

    def test_booze_sector(self):
        """Load files by track and sector with BoozeLoader."""
        self.insert(self.disk(1, None), self.disk(2, None))
        self.start_code(0x020d, 0xf700, 0x21, 2)
        self.dev.run(100)

        def identify():
            self.request(0)
            self.dev.bus(["h%d" % DATA])
            number = self.clock_in(1)[0]
            self.dev.bus(self.step("p0"))
            return number

        self.assertEqual(identify(), 1)
        for start, content in zip(self.starts, self.FILES):
            self.request(*start)
            self.assertEqual(self.file(), content)
        self.assertEqual(identify(), 1)
        self.request(0)                                     # not the right disk
        self.dev.run(300)
        self.dev.press(NEXT)
        self.dev.bus(["h%d" % DATA])
        self.assertEqual(self.clock_in(1), b"\2")
        self.dev.bus(self.step("p0"))
        self.request(*self.starts[2])
        self.assertEqual(self.file(), self.FILES[2])
        self.dev.bus(self.step("p%d" % ATN))                # a reset of the computer
        self.dev.bus(self.step("p0"))
        self.dev.run(1500)
        self.finish()


def walk(track, step):
    """The sectors in the order of Bitfire, step gives the interleave of a track."""
    sector = 0
    while True:
        yield track, sector
        interleave = step(track)
        sector += interleave
        if sector >= SECTORS[track]:
            sector = sector % interleave + 1
            if sector == interleave:
                sector = 0
                track += 2 if track == 17 else 1


BITFIRE = {
    # version: CRC, clock of a command, a low line is a 1, the bytes before a block, first and next
    "0.1": (0x7cd6, DATA, False, "AH AL BI", "BI"),
    "0.3": (0x2b10, DATA, False, "00 AH AL BH", "00 BH"),
    "0.4": (0xb0f4, DATA, False, "BD AH AL BH", "BD BH"),
    "0.6": (0xaf44, DATA, True, "BD AL AH BH", "BD BH"),
    "0.7 (early)": (0x1f43, CLOCK, True, "BD AL AH BH", "BD BH"),
    "0.7 (debug)": (0x809f, CLOCK, True, "BD FN AL AH BH", "BD BH"),
    "0.7": (0x3046, CLOCK, True, "BD AL AH BR BH", "BD BR BH"),
    "1.0": (0xc83a, DATA, True, "00 BR BH BL", "80 BR BH BL"),
    "1.1": (0x0453, DATA, False, "00 BR BH BL", "80 BR BH BL"),
    "1.2 (early)": (0x8d3a, CLOCK, False, "00 BR BH BL", "80 BR BH BL"),
    "1.2 (second)": (0x4521, CLOCK, False, "00 BR BH BL", "80 BR BH BL"),
    "1.2": (0xc33e, CLOCK, False, "00 BR BH BL", "80 BR BH BL"),
    "1.3": (0x08de, CLOCK, True, "00 BR BH BL", "80 BR BH BL"),
}


@needs("LOADER_BITFIRE")
class Bitfire(Demo):
    """Bitfire."""

    FILES = [data(size, size) for size in (3, 256, 1000, 16000)] + [data(10, i) for i in range(70)]
    phase = 0                                               # us before the drive code

    def address(self, number):
        return 0x1080 + 0x101 * number

    def disk(self, number):
        """A disk with the files, from track 16 so that one goes past the directory."""
        image = D64()
        new = self.version >= "1.2"
        step = (lambda track: 3 if track > 17 else 4) if self.version in ("1.2", "1.3") else lambda track: 4
        places = walk(16, step)
        place, used, offset = next(places), 0, 0            # used: sectors of the track before this one
        entries = []
        for i, content in enumerate(self.FILES):
            entries.append((place, used, offset))
            for byte in content:
                if offset == 256:
                    last, place, offset = place, next(places), 0
                    used = used + 1 if place[0] == last[0] else 0
                image.sector(*place)[offset] = byte
                offset += 1
            if offset == 256 or self.version < "1":         # these begin each file in a new sector
                last, place, offset = place, next(places), 0
                used = used + 1 if place[0] == last[0] else 0
        count = 42 if self.version < "1" else 63
        for table in range(0, len(self.FILES), count):
            sector = image.sector(18, 18 - table // count)
            sector[3 if new else 255] = number
            (track, _), used, offset = entries[table]
            if self.version >= "1":
                start = 0 if new else 0xfc
                sector[start:start + 3] = bytes((track, used, offset))
            for i, content in enumerate(self.FILES[table:table + count]):
                address = self.address(table + i) - (0x100 if new else 0)
                entry = address.to_bytes(2, "little") + (len(content) - 1).to_bytes(2, "little")
                if self.version < "1":
                    sector[6 * i:6 * i + 6] = bytes(entries[table + i][0]) + entry
                elif new and self.version != "1.2 (early)":
                    sector[4 + i:256:63] = entry
                else:
                    start = 4 * i + (4 if new else 0)
                    sector[start:start + 4] = entry
        return image

    def install(self):
        """Send the loader, the drive code follows bit by bit."""
        crc, self.clock, self.low_is_1, *self.header = BITFIRE[self.version]
        self.line = CLOCK if self.clock == DATA else DATA
        address = 0x0600 if self.version == "1.3" else 0x0700
        self.upload(crc, address)
        self.dev.bus(["l%d" % CLOCK, "l%d" % DATA, *self.step("p%d" % ATN), *self.step("p0")])
        # times of real demos. A byte of 0.6 takes 181.9 us, so the timer interrupt, each 10 ms,
        # comes 4 us earlier in a byte than the last time
        edge, pause = (27, 31) if self.version >= "0.7" else (20, 21.9 if self.version == "0.6" else 5)
        steps = ["t%d" % self.phase]
        for i, byte in enumerate(data(2560)):
            if i and self.version < "0.6":
                steps += self.step("p%d" % ATN, us=27)     # up with the first bit
            steps += self.clock_steps((byte,), DATA, CLOCK, low_is_1=False, edge=edge, pause=pause)
        self.dev.bus(steps)
        if self.version >= "0.7":
            self.dev.bus(["p%d" % ATN])
        self.dev.run(5)
        self.dev.bus(["p0"])

    def command(self, byte):
        self.dev.bus(["h%d" % (CLOCK | DATA), "m", "t5"])    # as fast as a computer can be
        if self.version == "0.1":
            self.dev.bus(self.step("p%d" % ATN) + self.step("p0"))
        self.clock_out((byte,), self.clock, self.line, self.low_is_1)

    def load(self, number, command=None):
        """Load a file and compare it, its blocks are sent backwards."""
        self.command(number if command is None else command)
        content, address, index, count = b"", self.address(number), 0, 0
        while len(content) < len(self.FILES[number]):
            self.dev.bus(["l%d" % CLOCK, *self.step()])
            if self.version == "0.1":
                self.dev.bus(self.step("p%d" % ATN))
            now = address + len(content)
            for name in self.header[index > 0].split():
                value = self.clock_in(1)[0]
                if name == "BD":                            # how many blocks more are complete
                    self.assertEqual(value & 3, 0)
                    count = count + (value >> 2) & 0x3f
                    self.assertEqual(count, index or 0x3f)
                else:
                    self.assertEqual(value, {"00": 0, "80": 0x80, "AL": address & 255, "AH": address >> 8,
                                             "BL": now & 255, "BH": now >> 8, "BR": now >> 8,
                                             "BI": index, "FN": number}[name], name)
            size = self.clock_in(1)[0] or 256
            content += self.clock_in(size)[::-1]
            self.dev.bus(self.step("p0"))
            index += 1
        self.assertEqual(content, self.FILES[number])

    def change(self, number):
        """Ask for a disk."""
        self.command(0xf0 | number)
        self.dev.run(300)
        self.assertFalse(self.dev.bus(["r"])[0] & DATA)
        self.dev.press(NEXT)
        if self.version < "0.4":
            self.dev.bus(["l%d" % CLOCK])
            for _ in range(1 if self.version == "0.1" else 2):
                self.dev.bus(self.step("p%d" % ATN) + self.step("p0"))

    def test_bitfire_start(self):
        """Bitfire 0.6 starts wherever the timer interrupt comes in a byte of its drive code."""
        self.version = "0.6"
        for self.phase in range(0, 180, 23):
            self.insert(self.disk(0xf1), self.disk(0xf2))
            self.install()
            self.load(0)

    @each(*BITFIRE)
    def test_bitfire(self, version):
        """Load files from two disks with Bitfire {}."""
        self.version = version
        self.insert(self.disk(0xf1), self.disk(0xf2))
        self.install()
        self.load(0)
        for number in 1, 2, 3, 4:
            self.load(number, 0xef)                         # the next file
        for number in 3, 1, 72, 2, 73:
            self.load(number)
        if version >= "0.7":                                # ATN locks the bus
            self.dev.bus(["h%d" % (CLOCK | DATA), "p%d" % ATN])
            for _ in range(30):
                self.dev.run(100)
                self.dev.bus(self.step("p%d" % (ATN | CLOCK)) + self.step("p%d" % (ATN | DATA)) +
                             self.step("p%d" % ATN))
            self.dev.bus(["p0"])
            self.load(0)
        self.change(2)
        self.load(3)
        self.command(0xff)                                  # the end
        self.end()
        self.start_block()
        self.abort()

    def start_block(self):
        self.install()
        self.command(3)
        self.dev.bus(["l%d" % CLOCK, *self.step()])
        if self.version == "0.1":
            self.dev.bus(self.step("p%d" % ATN))

    @each(*BITFIRE)
    def test_bitfire_reset(self, version):
        """A reset of the computer ends Bitfire {}."""
        self.version = version
        self.FILES = [bytes(len(content)) for content in self.FILES]    # the drive holds both lines
        self.insert(self.disk(0xf1))
        size = 256 - (sum(map(len, self.FILES[:3])) % 256 if version >= "1" else 0)     # the rest of its first sector
        self.reset_in_block(self.start_block, len(BITFIRE[version][3].split()) + 1 + size)

    @each("0.1", "0.3")
    def test_bitfire_change_reset(self, version):
        """A reset of the computer ends Bitfire {} also when it has asked for a disk."""
        self.version = version
        for start, edges in itertools.product(self.STARTS, range(5)):
            self.insert(self.disk(0xf1), self.disk(0xf2))
            self.install()
            self.command(0xf2)
            self.dev.run(300)
            self.dev.press(NEXT)
            for i in range(edges):
                self.dev.bus(self.step("p%d" % (ATN * (1 - i % 2))))
            # if the reset looks like the last pulse, the device waits for a command until the KERNAL calls
            last = (1 if version == "0.1" else 3) - start[1]
            self.reset(*start, edges, present=edges not in (last, last + 1))


def swap(byte, *pairs):
    for a, b in pairs:
        if (byte >> a ^ byte >> b) & 1:
            byte ^= 1 << a | 1 << b
    return byte


SPARKLE = {
    # version: CRC and size of the start code, encoding, offsets of the parameters on track 18, sector 0
    "1.0": (0x656f, 0x23, lambda byte: byte, {"ID": 0xff, "NX": 0xfd, "BC": 0xfe}),
    "1.5": (0x36fe, 0x28, lambda byte: byte, {"ID": 0xff, "NX": 0xfd, "BC": 0xfe, "I": (0xf8, 0xfa, 0xfb, 0xfc)}),
    "2.0": (0x1874, 0x22, lambda byte: swap(byte, (0, 3), (4, 7)) ^ 0xff,
            {"ID": 0xff, "NX": 0xfe, "SV": 0xf4, "I": (0xf9, 0xfb, 0xfc, 0xfd), "P": 0xf1}),
    "2.1": (0x1874, 0x22, lambda byte: swap(byte, (0, 3)) ^ 0x7f,
            {"ID": 0xff, "NX": 0xfb, "SV": 0xf9, "I": (0xfa, 0xfc, 0xfd, 0xfe), "P": 0xf6}),
    "3.2": (0x6b82, 0x28, lambda byte: swap(byte, (0, 3)) ^ 0x7f,
            {"ID": 0xff, "NX": 0xfb, "I": (0xfa, 0xfc, 0xfd, 0xfe), "P": 0xf7}),
}
SPARKLE["2.0 (early)"] = SPARKLE["2.0"]
SPARKLE["3.3"] = (0x8ad2, 0x26, *SPARKLE["3.2"][2:])
SPARKLE["3.4"] = (0x284c, 0x25, *SPARKLE["3.2"][2:])


@needs("LOADER_SPARKLE")
class Sparkle(Demo):
    """Sparkle.

    Not as in doc: a byte to the drive starts with the lowest bit, 3.2 and later have the length of a bundle
    in the last byte, and only the early 3.3 of Aloft leaves out a sector on the tracks after 17.
    """

    # the bundles in blocks, the last ones are behind the directory
    BUNDLES = 1, 2, 5, 200, 170, 3
    empty = False                                           # with 0 the drive holds both lines

    def disk(self, number, following):
        """A disk with the bundles, following: the number of the next disk or None."""
        *_, self.code, offsets = SPARKLE[self.version]
        image, seed = D64(), random.Random(number)
        interleave = (4, 3, 3, 3) if self.version == "1.0" else (5, 4, 3, 2)
        for track in range(1, 36):
            if track != 18:
                for sector in range(SECTORS[track]):
                    image.sector(track, sector)[:] = bytes(256) if self.empty else seed.randbytes(256)
        blocks, places = [], []                             # places: track, first sector, sectors left
        for place in self.sectors(interleave):
            blocks.append(place[:2])
            places.append((place[0], *place[2:]))
        self.size_at = 0xff if self.version in ("1.0", "3.2", "3.3", "3.4") else 0x01
        self.starts, at = [], 0
        for size in self.bundles:
            self.starts.append(at)
            image.sector(*blocks[at])[self.size_at] = self.code(size)
            at += size
        if self.version != "1.0":                           # the block after the last bundle has the end
            image.sector(*blocks[at])[self.size_at] = self.code(0)
        self.blocks = blocks[:at + 1]

        header = image.sector(18, 0)
        shift = self.version in ("3.2", "3.3", "3.4")
        end = 0 if self.version < "2" else 0x80
        header[offsets["ID"]] = self.code(number << shift)
        header[offsets["NX"]] = self.code(following << shift if following else end)
        for offset, value in zip(offsets.get("I", ()), interleave):
            header[offset] = self.code(256 - value)
        if self.version == "1.0":
            header[0xf8:0xfa] = b"\0\0"
            header[offsets["BC"]] = len(self.bundles)
        elif self.version == "1.5":
            header[0xf9] = interleave[0]
            header[offsets["BC"]] = len(self.bundles) + 1
        else:
            header[offsets["P"]:offsets["P"] + 3] = b"\x11\x22\x33"
            if "SV" in offsets:
                header[offsets["SV"]] = self.code(2 if self.saver else 0)
            table = bytearray(512)
            entries = {i: places[at] for i, at in enumerate(self.starts)}
            if self.saver:
                entries[0x7e] = places[self.starts[-2]]
                entries[0x7f] = places[self.starts[-1]]
                if shift:
                    entries[0x7e] = (entries[0x7e][0] | 0x40, *entries[0x7e][1:])
            for i, entry in entries.items():
                table[4 * i:4 * i + 4] = bytes((*entry, 0x80 + i))
            for half in 0, 1:
                for i in range(256):
                    at = i if self.version == "2.0 (early)" else -i & 255
                    image.sector(18, 17 + half)[at] = self.code(table[256 * half + i])
        return image

    @staticmethod
    def sectors(interleave):
        """Yield track, sector, and the first sector and the sectors left as in the directory."""
        sector = 0
        for track in [*range(1, 18), *range(19, 36)]:
            count = SECTORS[track]
            step = interleave[(track > 17) + (track > 24) + (track > 30)]

            def add(sector, number, count=count, track=track):
                sector += number
                if sector >= count:
                    sector -= count
                    if sector and track < 18:
                        sector -= 1
                return sector

            first, used = sector, set()
            while True:
                yield track, sector, first, count - len(used)
                used.add(sector)
                sector = add(sector, step)
                if len(used) == count:
                    break
                while sector in used:
                    sector = add(sector, 1)
            if track == 17:
                sector += 2

    def install(self):
        crc, size, *_ = SPARKLE[self.version]
        self.start_code(0x0205, crc, size - 5, 0)
        self.dev.run(300)

    def block(self, low=ATN):
        """Receive a block, ATN is low before and after."""
        self.dev.bus([*self.step("p%d" % low), "l%d" % CLOCK])
        self.dev.run(self.pause)
        result = self.clock_in(256)
        self.dev.bus(self.step("p0") + self.step("p%d" % (ATN | (CLOCK | DATA if self.version >= "1.5" else 0))))
        return result

    def check(self, at, pointer=None):
        """Receive the block with this number, pointer: it is the first of a bundle that was asked for."""
        expected = bytearray(self.images[self.inserted].sector(*self.blocks[at]))
        if at in (*self.starts, len(self.blocks) - 1) and self.version != "1.0":
            expected[self.size_at] = 0
        if pointer:
            expected[0] = 0
            expected[0x100 - self.size_at] = self.code(pointer)
        self.assertEqual(self.block(), expected, "block %d" % at)

    def request(self, byte, pause=0):
        """Ask for a bundle, CLOCK stays low and is the clock then, ATN is the data. pause: ms before the first bit."""
        if self.version == "2.0 (early)":
            byte ^= 0xff
        self.dev.bus([*self.step("p%d" % (ATN | CLOCK)), "l%d" % DATA, *self.step()])
        self.dev.run(pause)
        self.clock_out((byte,), CLOCK, ATN, start=1)
        self.dev.bus(self.step("p%d" % (ATN | CLOCK)))

    def insert_disks(self, saver=False):
        self.saver = saver
        self.bundles = (*self.BUNDLES, 2, 3) if saver else self.BUNDLES
        if self.version == "1.0":
            self.bundles = self.BUNDLES[1:]
        self.images = [self.disk(1, 2), self.disk(2, None)]
        self.inserted = 0
        self.insert(*self.images)

    @each("1.0", "1.5", "2.0 (early)", "2.0", "2.1", "3.2", "3.3", "3.4")
    def test_sparkle(self, version):
        """Load all bundles of two disks in a row with Sparkle {}."""
        self.version = version
        self.insert_disks()
        self.install()
        last = len(self.blocks) - (version == "1.0")
        for at in range(last):
            self.check(at)
        self.dev.bus(self.step("p%d" % ATN))
        self.dev.run(300)
        self.dev.press(NEXT)
        self.inserted = 1
        for at in range(last):
            self.check(at)
        if version >= "2":
            self.dev.bus(self.step("p%d" % ATN))            # no more disks
        self.dev.run(5)
        self.finish()

    @each("2.0 (early)", "2.0", "2.1", "3.2", "3.3", "3.4")
    def test_sparkle_bundle(self, version):
        """Ask for bundles and a disk with Sparkle {}."""
        self.version = version
        self.insert_disks()
        self.install()
        self.check(0)
        for number in 3, 1, 5, 2, 4:
            self.request(number)
            start = self.starts[number]
            self.check(start, 0x80 + number)
            for at in range(start + 1, start + self.bundles[number] + 1):
                self.check(at)
        self.request(0x82)                                  # the other disk
        self.dev.bus(["p%d" % ATN])
        self.dev.run(300)
        self.dev.press(NEXT)
        self.inserted = 1
        self.check(0)
        self.check(1)
        self.request(0x81)                                  # CLOCK stays low, so the first bundle is not sent
        self.dev.run(300)
        self.dev.press(NEXT)
        self.inserted = 0
        self.request(3, pause=3000)                         # like Aloft, only this request may be late
        self.check(self.starts[3], 0x80 + 3)
        self.request(0xff)                                  # the end
        self.end(ATN)
        self.start_block()
        self.abort()

    def start_block(self):
        self.install()
        self.dev.bus([*self.step("p%d" % ATN), "l%d" % CLOCK])

    @each("1.0", "1.5", "2.0", "2.1", "3.2", "3.4")
    def test_sparkle_pause(self, version):
        """Sparkle {} waits for a computer that takes a block late."""
        self.version, self.pause = version, 3000
        self.insert_disks()
        self.install()
        for at in range(3):
            self.check(at)

    @each("1.0", "1.5", "2.0", "2.1", "3.2", "3.4")
    def test_sparkle_reset(self, version):
        """A reset of the computer ends Sparkle {}."""
        self.version, self.empty = version, True
        self.insert_disks()
        self.reset_in_block(self.start_block, 256)

    @each("2.0", "2.1", "3.2", "3.4")
    def test_sparkle_save_reset(self, version):
        """A reset of the computer ends Sparkle {} also after it has saved."""
        self.version = version
        for start, place in itertools.product(self.STARTS, ("saved", "idle", "request")):
            self.insert_disks(saver=True)
            self.install()
            self.check(0)
            self.request(0x7e)
            self.check(self.starts[-2], 0x80 + 0x7e)
            self.request(0)
            if place == "idle":
                self.dev.run(300)
            elif place == "request":
                self.dev.bus([*self.step("p%d" % (ATN | CLOCK)), "l%d" % DATA, *self.step()])
            self.reset(*start, place)

    @each("2.0", "2.1", "3.2", "3.4")
    def test_sparkle_save(self, version):
        """Save with Sparkle {}."""
        self.version = version
        self.insert_disks(saver=True)
        self.install()
        self.check(0)
        self.request(0x7e)                                  # the code for it
        self.check(self.starts[-2], 0x80 + 0x7e)
        content = [data(256, i) for i in range(3)]
        for block in content:
            self.request(1)
            self.dev.bus(["l%d" % DATA, *self.step()])
            order = block if version >= "3.2" else block[:1] + block[:0:-1]
            self.clock_out(order, CLOCK, ATN, start=1)
            self.dev.bus(["p%d" % (ATN | CLOCK), "h%d" % DATA])
        self.request(0)
        self.request(1)
        self.check(self.starts[1], 0x81)
        self.request(0xff)
        self.finish()
        image = self.card.image("DISK0.D64")
        first = self.starts[-1]
        for block, place in zip(content, self.blocks[first:]):
            self.assertEqual(bytes(image.sector(*place)), block)
        changed = [(track, sector) for track in range(1, 36) for sector in range(SECTORS[track])
                   if image.sector(track, sector) != self.images[0].sector(track, sector)]
        self.assertEqual(sorted(changed), sorted(self.blocks[first:first + 3]))


def command(flags, sectors):
    """A command of Spindle, a bit for each sector of the track."""
    return (flags << 16 | sum(1 << 20 - sector for sector in sectors)).to_bytes(3, "big")


@needs("LOADER_SPINDLE")
class Spindle2(Demo):
    """Spindle 2.x."""

    BITS2 = Bits(Demo.BITS.windows, (3, 2, 6, 7), (1, 0, 4, 5), inverted=True)
    START, TRACK, END = 0x40, 0x20, 0x20

    # parts of the stream: flags and sectors, the track after 17 is 19
    STREAM = [(START, (0, 3, 20)), (0, (5, 6)), *zip([TRACK] * 17, zip(range(17))), (START, (9, 10, 18)),
              (START | TRACK, (4,))]

    def disk(self, number, following):
        """A disk with the stream, following: the number of the next disk or None."""
        image, seed, track = D64(), random.Random(number), 1
        self.blocks = []                                    # (the first of a bundle, track, sector)
        for i, (flags, sectors) in enumerate(self.STREAM):
            if flags & self.TRACK:
                track += 2 if track == 17 else 1
            after = [command(*part) for part in self.STREAM[i + 1:i + 2]] or [
                command(0 if following else self.END, ())]
            for n, sector in enumerate(sectors):
                self.blocks.append((n == 0 and bool(flags & self.START), track, sector))
                content = bytearray(seed.randbytes(256))
                check = seed.randrange(128)                 # a checksum from 128 is a command
                if n == 0:
                    check = after[0][0] | 0x80
                    content[0:2] = after[0][1], after[0][1] ^ after[0][2]
                for byte in content[:255]:
                    check ^= byte
                content[255] = check
                image.sector(track, sector)[:] = content
        first = image.sector(18, 17)
        ids = [b"\1%c\3" % n for n in (number, following or 0)]
        if self.version == "2.3":
            ids[1] = ids[1][::-1]
        first[0xf5:0xf7] = drive_code(self.crc, before=bytes(0xf5))
        first[0xf7:] = b"".join(ids) + command(self.STREAM[0][0] & ~self.START, self.STREAM[0][1])
        return image

    def bundle(self, first=False, wait=0):
        """Wait for a new bundle: the drive has all blocks of the last, then it is ready for the next.

        The program on the computer pulls all lines for a moment, but only ATN for the first bundle. It may
        wait longer, while it asks for a disk.
        """
        if self.version == "2.1":
            self.dev.bus(["l%d" % CLOCK, "l%d" % DATA, *self.step(), *self.step("p%d" % ATN, us=21), *self.step("p0")])
        else:
            self.dev.bus(["l%d" % DATA, *self.step("p%d" % (ATN if first else ATN | CLOCK | DATA), us=750),
                          "p%d" % ATN, "l%d" % CLOCK])
            self.dev.run(wait)
            self.dev.bus([*self.step(), *self.step("p%d" % (CLOCK | DATA), us=27), *self.step("p0")])

    def block(self, good=True):
        """Receive a block and its checksum."""
        self.dev.bus(["l%d" % (DATA if self.version == "2.1" else CLOCK), *self.step("p%d" % ATN)])
        result = self.clock_in(257, self.BITS2)
        self.dev.bus((["p%d" % (CLOCK | DATA), "m", "t18"] if not good else []) + self.step("p0"))
        check = 0
        for byte in result[:256]:
            check ^= byte
        self.assertEqual(result[256], check)
        return result[:256]

    def test_spindle_checksum(self):
        """Spindle 2.x sends a block again only if it is bad, wherever the timer interrupt comes."""
        self.version, self.crc = "2.2", 0xd126
        image = self.disk(1, 2)
        self.insert(image)
        self.start_code(0x0205, 0xe438, 0x12, 2)
        self.dev.run(100)
        self.bundle(first=True)
        first, second = [image.sector(*place) for _, *place in self.blocks[:2]]
        for _ in range(2000):                               # the interrupt hits about one of 600
            self.dev.transfers = 0
            self.assertEqual(self.block(good=False), first)
        self.assertEqual(self.block(), first)
        self.assertEqual(self.block(), second)

    @each(("2.1", 0x889e), ("2.2", 0xd126), ("2.3", 0x7ee2))
    def test_spindle_reset(self, version, crc):
        """A reset of the computer ends Spindle {}, wherever it comes."""
        self.version, self.crc = version, crc
        image = self.disk(1, 2)
        starts = [i for i, (start, *_) in enumerate(self.blocks) if start]
        places = "bundle", "acknowledge", "pause", "block", 1, 2, 3, "last bit", "checksum"
        for start, place in itertools.product(self.STARTS, places):
            self.insert(image)
            self.start_code(0x0205, 0xe438, 0x12, 2)
            self.dev.run(100)
            if version != "2.1":
                self.bundle(first=True)
            for i, (_, *sector) in enumerate(self.blocks[:starts[2] - 1 if place == "last bit" else starts[1]]):
                if i == starts[1]:
                    self.bundle()
                self.assertEqual(self.block(), image.sector(*sector))
            if place == "pause":                            # the device waits for the next bundle
                self.dev.run(300)
            elif place == "acknowledge":                    # the computer has just seen the end of the bundle
                self.dev.bus(["l%d" % DATA, "p%d" % (ATN if version == "2.1" else ATN | CLOCK | DATA), "m", "t100"])
            elif place != "bundle":
                if place != "last bit":                    # of the last block before the device waits
                    self.bundle()
                self.dev.bus(["l%d" % (DATA if version == "2.1" else CLOCK), *self.step("p%d" % ATN)])
                self.clock_in(100 if place == "block" else 257 if isinstance(place, str) else 256, self.BITS2)
                self.edges(place if isinstance(place, int) else 0)
            if place == "checksum":                         # the reset comes while the computer tells if it is good
                self.dev.bus(self.step("p%d" % (CLOCK | DATA), us=18))
            # after a good block the device waits for the next, the first call of the KERNAL starts it
            self.reset(*start, place, present=place != "checksum" or start[1] or version == "2.1")
            self.dev.close(8, 2)

    @each(("2.1", 0x889e), ("2.2", 0xd126), ("2.3", 0x7ee2), ("2.3 (own code)", 0x7ee2))
    def test_spindle(self, version, crc):
        """Load all bundles of two disks with Spindle {}."""
        self.version, self.crc = version[:3], crc
        images = [self.disk(1, 2), self.disk(2, None)]
        self.insert(*images)
        self.start_code(0x0205, 0x2c76 if "own" in version else 0xe438, 0x12, 2)
        self.dev.run(100)
        for number, image in enumerate(images):
            for i, (start, *place) in enumerate(self.blocks):
                if start and (i or number or self.version != "2.1"):
                    self.bundle(first=not i and not number, wait=0 if i or not number else 3000)
                if i in (1, 7):                             # a bad checksum, it comes again
                    self.block(good=False)
                self.assertEqual(self.block(), image.sector(*place), place)
            if number == 0:
                self.bundle()
                self.dev.run(300)
                self.dev.press(NEXT)
        self.dev.bus(["l%d" % CLOCK, "l%d" % DATA])
        self.end(ATN)
        self.start_code(0x0205, 0xe438, 0x12, 2)
        self.dev.run(100)
        if self.version != "2.1":
            self.bundle(first=True)
        self.dev.bus(["l%d" % (DATA if self.version == "2.1" else CLOCK), *self.step("p%d" % ATN)])
        self.abort()


@needs("LOADER_SPINDLE")
class Spindle3(Demo):
    """Spindle 3.x."""

    BITS3 = Bits(Demo.BITS.windows, (3, 2, 4, 6), (1, 0, 5, 7), inverted=True)
    JOB, TRACK, CODE = 0x80, 0x40, 0x20

    # flags and sectors of each part, the first sector has the command of the next part
    STREAM = [(0, (3, 1, 2, 20)), *zip([TRACK] * 17, zip(range(17))), (JOB, (9, 10, 18)), (JOB | TRACK, (4, 5))]

    def disk(self, number, following):
        """A disk with the stream, self.parts has the units that each part of it sends."""
        image, seed, track = D64(), random.Random(number), 1
        self.parts, self.places = [], []

        def units(sector, top, parts):
            for part in parts:
                for byte in (len(part), *part):
                    sector[top] = byte
                    top -= 1

        for i, (flags, sectors) in enumerate(self.STREAM):
            if flags & self.TRACK:
                track += 2 if track == 17 else 1
            now, late = {}, []
            for n, place in enumerate(sectors):
                sector = image.sector(track, place)
                if n == 0:                                  # with a command and units for the end
                    late = [seed.randbytes(size) for size in ((2, 3, 4, 2) if i % 2 == 0 else ())]
                    now[place] = [seed.randbytes(size) for size in (5, 100, 40)]
                    sector[0] = 0x40 | place
                    sector[0xfd:] = command(*(self.STREAM[i + 1] if i + 1 < len(self.STREAM) else
                                              (self.JOB | self.CODE, (5,))))
                    units(sector, 0xfc, late + now[place])
                    self.places.append((track, place))
                elif n % 2:                                 # one unit
                    now[place] = [seed.randbytes(255)]
                    sector[:] = bytes((0x80 | place,)) + now[place][0][::-1]
                else:
                    now[place] = [seed.randbytes(size) for size in (1, 200, 3, 47)]
                    sector[0] = place
                    units(sector, 0xff, now[place])
            self.parts.append(([unit for place in sorted(now) for unit in now[place]], late))
        first = image.sector(18, 17)
        first[0] = 0x40 | 17
        first[0xf9:0xfc] = b"\1%c\3" % number
        first[0xfd:] = command(*self.STREAM[0])
        flip = image.sector(18, 5)
        flip[0:4] = b"\5\1%c\3" % (following or 99)
        flip[0x0b:0x0f] = command(self.JOB | self.CODE, (17,)) + b"\x40"
        table = image.sector(18, 6)
        table[0] = 6
        for job, (at, sector) in enumerate([(18, 17), *self.places[-3:-1]]):
            table[0x80 - job] = 2 * at
            table[0x40 - job] = sector
        return image

    def unit(self, chain=False):
        """Receive a unit, return it and the state: CLOCK is low (chain) and DATA is low (more follow)."""
        hold = DATA if chain else DATA | CLOCK
        self.dev.bus(["p%d" % (ATN | CLOCK), "h%d" % DATA, *self.step("p%d" % hold, us=48)])   # as in real demos
        size = self.clock_in(1)[0]
        result = bytes(byte ^ 0x80 for byte in self.clock_in(size, self.BITS3))
        lines = self.dev.bus([*self.step("p0"), "r", *self.step("p%d" % (ATN | CLOCK))])[0]
        return result, not lines & CLOCK, not lines & DATA

    def empty(self, more):
        """A part without units for its end has one that does not count."""
        result, chain, state = self.unit()
        self.assertEqual((len(result), chain, state), (3, False, more))

    def part(self, number, head=False):
        """Receive the units of this part of the stream."""
        now, late = self.parts[number]
        after = self.STREAM[number + 1][0] if number + 1 < len(self.STREAM) else self.JOB
        for unit in now:
            self.assertEqual(self.unit(chain=head), (unit, head, True))
        for i, unit in enumerate(late):
            last = i == len(late) - 1 and after & self.JOB
            self.assertEqual(self.unit(), (unit, len(unit) == 2, not last))
        if not late:
            self.empty(more=not after & self.JOB)

    def job(self, number):
        """Ask for a job instead of the next unit, seven bits from the highest."""
        self.dev.bus(["p%d" % (ATN | CLOCK), "h%d" % DATA, *self.step("p%d" % CLOCK), "l%d" % DATA])
        steps = []
        for i in range(6, -1, -1):
            steps += [*self.step("p%d" % ATN), "h%d" % DATA]
            steps += [*self.step("p%d" % ((number >> i & 1) * CLOCK)), "l%d" % DATA]
        self.dev.bus([*steps, "p%d" % (ATN | CLOCK)])
        self.empty(more=number > 0)                         # the first job of a disk begins with an empty one

    def test_spindle(self):
        """Load all jobs of two disks and ask for jobs with Spindle 3.x."""
        disks = [self.disk(1, 2), self.disk(2, None)]
        self.insert(*disks)
        self.start_code(0x0205, 0x6027, 0x12, 2)
        self.dev.bus(["p%d" % (ATN | CLOCK)])
        self.dev.run(100)
        self.disk(1, 2)                                     # what the first disk sends
        self.empty(more=True)
        last = len(self.STREAM) - 1
        for number in range(last):
            self.part(number, head=number == 2)
        self.job(2)
        self.part(last)
        self.empty(more=False)                              # the end of the disk
        self.dev.run(300)
        self.dev.press(NEXT)
        self.disk(2, None)
        self.empty(more=False)
        self.part(0)
        self.job(1)
        self.part(last - 1)
        self.job(0)
        self.part(0)
        self.dev.bus(["h%d" % DATA])                        # a reset of the computer
        self.end()

    def test_spindle3_reset(self):
        """A reset of the computer ends Spindle 3.x."""
        self.insert(self.disk(1, 2))

        def start():
            self.start_code(0x0205, 0x6027, 0x12, 2)
            self.dev.bus(["p%d" % (ATN | CLOCK)])
            self.dev.run(100)
            self.empty(more=True)
            self.unit()
            self.dev.bus(["p%d" % (ATN | CLOCK), "h%d" % DATA, *self.step("p%d" % (DATA | CLOCK), us=48)])

        self.reset_in_block(start, 1 + len(self.parts[0][0][1]))
