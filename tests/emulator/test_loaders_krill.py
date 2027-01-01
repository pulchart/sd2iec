"""The loader of Krill, used by many demos and games.

The emulator plays the program on the computer as in doc/krills-loader.txt. Not as there: the number of
bytes in a block is one less in the versions up to 146 and one more in the last block of the later ones.
"""

import itertools

from boards import needs
from images import D64
from loader import ATN, CLOCK, DATA, Bits, around, drive_code
from sd2iec import BusError, each
from test_loaders_demos import NEXT, Demo, data

SRQ = 8

VERSIONS = {
    # version: CRC, address of the start, CRC of the drive code and where it has the length of a name and the track
    "58 (early)": (0xf7aa, 0x05da, None),
    "58": (0x2fca, 0x05fc, (0x49e4, 0x318, 0x342)),
    "146": (0x2028, 0x056f, (0x0519, 0x3b4, 0x3da)),
    "146 (resend)": (0x03a5, 0x056f, (0x3e7a, 0x3c4, 0x3f9)),
    "159": (0xa905, 0x07a5, None),
    "164": (0x1eec, 0x06d8, (0xf4a2, 0x435, 0x1c5)),
    "184": (0x6264, 0x0758, (0x8ad2, 0x215, 0x384)),
    "186": (0xe300, 0x0770, (0x4a88, 0x216, 0x3a1)),
    "192": (None, 0x0209, None),
}


@needs("LOADER_KRILL")
class Krill(Demo):
    """Krill's loader."""

    c128 = False    # the program runs on a C128 and gets the bytes with the fast serial mode

    BITS58 = Bits(Demo.BITS.windows, (7, 6, 3, 2), (5, 4, 1, 0), inverted=True)
    RESEND = Bits(around((14, 22, 30, 38), 1), (0, 2, 4, 6), (1, 3, 5, 7), inverted=False)

    FILES = {"%c%d NAME" % (letter, size): data(size, size) for letter, size in zip("ABCD", (1, 253, 254, 255))}
    FILES["LONG"] = data(5000)

    def install(self, length=16, track=18, interrupt=None):
        """Start the loader and send the drive code. It has the length of a name and the track of the directory.

        interrupt: us from the start of the byte after which the drive looks for the code to the timer interrupt.
        """
        crc, address, known = VERSIONS[self.version]
        self.old = self.number <= 146
        # the line for a request, the line of the busy drive, clock and data for a name
        self.want = ATN if self.old or self.number == 164 else DATA
        self.busy = DATA if self.number == 164 else CLOCK
        self.clock, self.line = (CLOCK, DATA) if self.old else (CLOCK, ATN) if self.number == 164 else (DATA, CLOCK)
        self.idle = ATN if self.number == 164 else ATN | DATA
        self.length = 2 if self.version == "58 (early)" else length
        if crc:
            self.upload(crc, address)
        else:
            self.execute(address, b"KRILL\x00\x03\xc2\x00\x40\x29" + bytes((track, length, 1)))
        code = bytearray(data(0x450))
        if known:
            check, length_at, track_at = known
            code[238:240] = drive_code(check, before=bytes(code[:238]))
            code[length_at] = {146: length - 1, 164: 256 - length}.get(self.number, length)
            code[track_at] = track
            code[track_at + 1:track_at + 3] = b"\xa0\x02"    # and the sector that is like the BAM
        hold = DATA if self.old or self.number in (159, 164) else ATN
        self.dev.bus(["l%d" % CLOCK, *self.step("p%d" % hold), "h%d" % CLOCK, *self.step()])
        if self.old:
            # 46 us from the last edge of a byte to the next, the least of real demos on NTSC
            steps = [self.clock_steps(part, CLOCK, DATA, pause=16) for part in (code[:240], code[240:])]
            self.dev.bus(steps[0] + (["i%d" % interrupt] if interrupt else []) + steps[1])
        else:
            self.clock_out(code, DATA, CLOCK, start=hold == DATA, hold=ATN if hold == ATN else 0)
        self.dev.bus(["p%d" % self.idle])
        self.dev.run(150)

    def ask(self, name):
        """Send a name, all of it if it is shorter than the longest."""
        name = name.encode() if isinstance(name, str) else name
        low = self.idle & ~self.want
        start = self.number == 164
        steps = ["l%d" % self.busy, *self.step("p%d" % (low | (CLOCK if start else 0)))]
        self.dev.bus([*steps, "h%d" % self.busy, *self.step()])
        content = name[:self.length]
        if len(content) < self.length or self.number >= 190:
            content += b"\0"
        self.clock_out(content, self.clock, self.line, start=start, hold=0 if self.want == ATN else ATN)
        self.dev.bus(self.step("p%d" % (0 if self.want == ATN else ATN)) + ["l%d" % self.busy])
        if not self.old:
            self.dev.bus(["p%d" % ATN])

    def receive_bytes(self, count):
        if self.c128:
            return self.receive_fast(count)
        if self.version == "58 (early)":
            return self.clock_in(count, self.BITS58)
        if "resend" not in self.version:
            return self.clock_in(count)
        steps = []
        for i in range(count):
            if i % 50 == 1:                                 # too late for a byte, it comes again
                steps += ["p0", "m", "t45", "l%d" % CLOCK, "p%d" % ATN, "m", "t25"]
            steps += ["p0", "m", *self.RESEND.receive(), "p%d" % ATN, "m", "t25"]
        return self.RESEND.decode(self.dev.bus(steps))

    def receive_fast(self, count):
        """SRQ is the clock of the bits, the highest first. An edge of ATN confirms a byte, the first is low."""
        steps = []
        for _ in range(count):
            low = self.received % 2 == 0
            steps += ["l%d" % SRQ, "h%d" % SRQ, "r"] * 8
            steps += ["%s%d" % ("h" if low else "l", CLOCK), "m", "t20", "p%d" % (ATN if low else 0)]
            self.received += 1
        bits = "".join("1" if lines & DATA else "0" for lines in self.dev.bus(steps))
        return bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8))

    def file(self):
        """Receive a file, None if there is none."""
        result, index = b"", 0
        while True:
            self.dev.bus(["h%d" % self.busy, *self.step("p%d" % ATN)])
            self.dev.run(self.pause)
            if self.c128:
                self.received = 0
                self.dev.bus(["p0"])
            first = self.receive_bytes(1)[0]
            if first in (0xff, 0xfe if self.old else 0):
                self.dev.bus(self.step("p0") + self.step("p%d" % self.idle))
                return result if first != 0xff else None
            second = self.receive_bytes(1)[0]
            if self.old:
                self.assertEqual(first, index)
                size = second + 1
            elif self.number < 184:
                last = first & 1
                size = 256 - second if last else 254
                self.assertEqual(first, 0x81 if last else 0x82)
            else:
                if self.number >= 186:
                    first, second = second, first
                last = first & 1
                size = 255 - second if last else 254
                self.assertEqual(first >> 1, 1)
            if not self.old and not last:
                self.assertEqual(second, index + (2 if self.number < 186 else 1))
            result += self.receive_bytes(size)
            self.dev.bus(self.step("p0") + (self.step("p%d" % ATN) if not self.old else []))
            index += 1

    def check(self, name, expected=None):
        self.ask(name)
        self.assertEqual(self.file(), self.FILES.get(expected or name))

    def uninstall(self):
        """Both lines are released, the drive ends the loader."""
        self.dev.bus(["l%d" % self.busy, *self.step("p%d" % self.idle)])
        if self.number != 164:
            return self.end()
        self.dev.bus(["p0"])                                # it waits for a name first
        self.dev.run(2500)
        self.finish()

    @each(*VERSIONS)
    def test_krill(self, version):
        """Load files from the card with the loader of Krill, version {}."""
        self.version, self.number = version, int(version[:3])
        self.dev = self.start(self.FILES)
        self.install()
        for name in ["LONG", *self.FILES]:
            self.check(name[:self.length], name)
        self.check("NO")
        self.check("LONG"[:self.length], "LONG")
        self.uninstall()
        self.install()
        self.ask("LONG"[:self.length])
        self.dev.bus(["h%d" % self.busy, *self.step("p%d" % ATN)])
        self.receive_bytes(100)
        self.given_up()

    @needs("FAST_SERIAL")
    @each("184", "186", "192")
    def test_krill_c128(self, version):
        """Load files with Krill's loader {} on a C128, also if it takes a block late."""
        self.version, self.number, self.c128 = version, int(version), True
        self.dev = self.start(self.FILES)
        self.dev.c128()
        self.install()
        for name in self.FILES:
            self.check(name)
        self.pause = 3000
        self.check("LONG")

    @needs("FAST_SERIAL")
    @each("184", "186", "192")
    def test_krill_c128_reset(self, version):
        """A reset of a C128 ends Krill's loader {} in the fast serial mode."""
        self.version, self.number, self.c128 = version, int(version), True
        self.dev = self.start(self.FILES)
        self.dev.c128()
        for count in 0, 1, 2, 3, 100, 101, 254, 255, 256:
            self.install()
            self.ask("LONG"[:self.length])
            self.dev.bus(["h%d" % self.busy, *self.step("p%d" % ATN)])
            self.received = 0
            if count:
                self.dev.bus(["p0"])
                self.receive_bytes(count)
            self.reset(True, True, count)

    @each("58", "146", "146 (resend)", "159", "164", "184", "186", "192")
    def test_krill_pause(self, version):
        """Krill's loader {} waits for a computer that takes a block late."""
        self.version, self.number, self.pause = version, int(version[:3]), 3000
        self.dev = self.start(self.FILES)
        self.install()
        self.check("LONG")

    @each("58", "146", "146 (resend)", "159", "164", "184", "186", "192")
    def test_krill_reset(self, version):
        """A reset of the computer ends Krill's loader {}, wherever it comes."""
        self.FILES = {**self.FILES, "LONG": bytes(5000)}    # the drive holds both lines
        self.version, self.number = version, int(version[:3])
        self.dev = self.start(self.FILES)
        counts = (0, 0), (100, 0), (101, 0), (253, 0), (253, 1), (253, 2), (253, 3), (254, 0)
        for start, (count, edges) in itertools.product(self.STARTS, counts):    # bytes and edges of the next
            self.install()
            self.ask("LONG"[:self.length])
            self.dev.bus(["h%d" % self.busy, *self.step("p%d" % ATN)])
            self.receive_bytes(2 + count)
            self.edges(edges)
            self.reset(*start, (count, edges))

    @each("58", "146", "159", "164", "184", "186", "192")
    def test_krill_reset_end(self, version):
        """A reset at the end of a file ends Krill's loader {}, also in the status byte and after it."""
        self.version, self.number = version, int(version)
        self.dev = self.start(self.FILES)
        # edges of ATN in the status byte, the last two are for the end of the file and for the next request
        for start, edges in itertools.product(self.STARTS, range(8)):
            self.install()
            self.ask("A1 NAME")
            self.dev.bus(["h%d" % self.busy, *self.step("p%d" % ATN)])
            self.assertEqual(self.receive_bytes(3)[2:], self.FILES["A1 NAME"])
            self.dev.bus(self.step("p0") + (self.step("p%d" % ATN) if not self.old else []))
            self.dev.bus(["h%d" % self.busy, *self.step("p%d" % ATN)])
            self.edges(min(edges, 6))
            if edges > 5:
                self.dev.bus(["p%d" % (ATN | CLOCK | DATA)])        # it is idle
            if edges > 6:
                self.dev.run(3000)
            self.reset(*start, "%d edges" % edges)

    @each("58", "146", "164", "184", "186", "192")
    def test_krill_image(self, version):
        """Load files from a D64 with Krill's loader {}, with short names and another directory."""
        self.version, self.number = version, int(version)
        image = D64()
        for name, content in self.FILES.items():
            image.add(name, content)
        directory = image.sector(18, 1)
        image.sector(20, 2)[:2] = b"\x14\x05"              # like the BAM, it has the start of the directory
        other = image.sector(20, 5 if self.number <= 146 else 1)
        other[:] = directory
        directory[:] = bytes(256)
        self.dev = self.start({"DISK.D64": image})
        self.assertStatus(self.dev.command(8, "CD:DISK.D64"), 0)
        self.install(length=3, track=20)
        names = list(self.FILES)
        self.check("C25", names[2])
        self.check("", names[3])                            # the next file
        self.check("", names[4])
        self.check("LON", "LONG")
        self.check("XYZ")
        self.uninstall()

    @each("58", "146", "146 (resend)")
    def test_krill_install(self, version):
        """Krill's loader {} gets all of the drive code, also if the timer interrupt comes while it looks for it."""
        self.version, self.number = version, int(version[:3])
        image = D64()
        image.add("CD", self.FILES["B253 NAME"])
        image.sector(20, 2)[:2] = b"\x14\x05"
        image.sector(20, 5)[:] = image.sector(18, 1)
        image.sector(18, 1)[:] = bytes(256)
        self.dev = self.start({"DISK.D64": image})
        self.dev.command(8, "CD:DISK.D64")
        # the end of the bytes after which it looks, a byte takes 256 us
        for interrupt in [256 * byte + end for byte in (0, 1, 2, 7, 12) for end in range(200, 260, 5)]:
            self.dev.transfers = 0
            self.install(length=2, track=20, interrupt=interrupt)
            self.ask("CD")
            self.assertEqual(self.file(), self.FILES["B253 NAME"], interrupt)
            self.uninstall()

    @each("58", "146")
    def test_krill_sector(self, version):
        """Load files by track and sector with Krill's loader {}."""
        self.version, self.number = version, int(version)
        image = D64()
        starts = [image.chain(content)[0] for content in self.FILES.values()]
        self.dev = self.start({"DISK.D64": image})
        self.assertStatus(self.dev.command(8, "CD:DISK.D64"), 0)
        self.install()
        self.length = 2
        for start, content in [*zip(starts, self.FILES.values())][::-1]:
            self.ask(bytes(start))
            self.assertEqual(self.file(), content)
        self.uninstall()

    def test_krill_exists(self):
        """Ask if a file exists with Krill's loader 192."""
        self.version, self.number = "192", 192
        self.dev = self.start(self.FILES)
        self.install()
        for name, exists in ("LONG", True), ("NO", False), ("A1 NAME", True):
            self.ask(name)
            line = self.dev.bus(["h%d" % CLOCK, *self.step("p%d" % (ATN | CLOCK)), *self.step("p%d" % CLOCK), "r",
                                 "p%d" % self.idle])[0]
            self.assertEqual(bool(line & DATA), exists, name)
        self.check("LONG")
        self.uninstall()

    def drive_out(self, content):
        """Send bytes to code that was added to the drive."""
        self.dev.bus(["p%d" % ATN, "h%d" % (DATA | CLOCK), *self.step()])
        self.clock_out(content, DATA, CLOCK, hold=ATN)
        self.dev.bus(["p%d" % ATN])

    def drive_in(self, count):
        """Receive bytes on DATA, the highest bit first. The next bit follows an edge of CLOCK."""
        steps = []
        for i in range(8):
            steps += [*self.step(), "r", "p%d" % (ATN | (CLOCK if i % 2 == 0 else 0))]
        lines = self.dev.bus((steps + self.step()) * count)
        return bytes(sum((not lines[i + n] & DATA) << 7 - n for n in range(8)) for i in range(0, len(lines), 8))

    def write_file(self, content, blocks):
        """The save code tells the blocks of the old file and takes as many."""
        self.dev.bus(["h%d" % CLOCK, *self.step()])
        self.assertEqual(self.drive_in(1)[0], blocks)
        for i in range(0, len(content), 254):
            part = content[i:i + 254]
            self.drive_out(bytes((len(part),)) + part)
            self.dev.bus(["l%d" % CLOCK])

    @each("a directory", "a D64")
    def test_krill_save(self, place):
        """Save over a file in {} with Krill's loader 192."""
        self.version, self.number = "192", 192
        self.card_or_image(place)
        self.install()
        for name, size in ("LONG", 4900), ("B253 NAME", 100), ("D255 NAME", 508):
            new, blocks = data(size, 77), (len(self.FILES[name]) + 253) // 254
            self.dev.bus(["l%d" % CLOCK, "p%d" % ATN])
            self.drive_out(bytes(range(1, 200)))            # more than a name is code
            self.dev.run(150)
            self.dev.bus(["h%d" % CLOCK, *self.step("p%d" % (ATN | CLOCK)), *self.step("p%d" % ATN)])
            self.assertEqual(self.drive_in(100)[1:], b"\xff" * 99)      # the memory of the drive
            self.dev.run(150)
            self.drive_out(data(300) + name.encode().ljust(17, b"\0"))
            self.dev.bus(["l%d" % DATA, *self.step("p%d" % (ATN | CLOCK)), "h%d" % DATA, *self.step("p%d" % ATN)])
            self.write_file(new, blocks)
            self.drive_out(bytes(100))                      # and back
            self.dev.bus(["p%d" % self.idle])
            self.dev.run(150)
            self.ask(name)
            self.assertEqual(self.file(), new)
        self.uninstall()
        self.assertEqual(self.dev.load(8, "B253 NAME"), data(100, 77))
        self.assertEqual(self.dev.load(8, "C254 NAME"), self.FILES["C254 NAME"])

    def test_krill_save_reset(self):
        """A reset of the computer ends Krill's loader 186 also while it gets code to save."""
        self.version, self.number = "186", 186
        self.dev = self.start(self.FILES)
        start = bytes(0x25) + drive_code(0xf923, before=bytes(0x25))
        for reset, count in itertools.product(self.STARTS, range(37, 42)):
            self.install()
            self.dev.bus(["l%d" % CLOCK, *self.step("p%d" % (ATN | CLOCK)), "l%d" % DATA])
            self.drive_out((start + b"\x9c\xff")[:count])
            self.reset(*reset, count)

    @each("a directory", "a D64")
    def test_krill_save_old(self, place):
        """Save over a file in {} with Krill's loader 186."""
        self.version, self.number = "186", 186
        self.card_or_image(place)
        self.install()

        def code(crc, size, parameters):
            """Code of this size, the drive knows it by the first bytes."""
            start = bytes(0x25) + drive_code(crc, before=bytes(0x25))
            return start.ljust(size - len(parameters), b"\x11") + parameters

        def length(size):
            return (0x10000 - size).to_bytes(2, "little")

        new = data(20 * 254, 78)                            # the last block is full
        self.dev.bus(["l%d" % CLOCK, *self.step("p%d" % (ATN | CLOCK)), "l%d" % DATA])
        self.drive_out(code(0xf923, 0x29, length(100)))
        self.drive_out(code(0xab48, 100, bytes(5) + length(200)))
        self.drive_in(50)
        self.dev.run(150)
        self.drive_out(code(0x5e85, 200, b"LONG".ljust(17, b"\0")))
        self.write_file(new, 20)
        self.drive_out(bytes(50))
        self.dev.bus(["p%d" % self.idle])
        self.dev.run(150)
        self.ask("LONG")
        self.assertEqual(self.file(), new)
        self.uninstall()
        self.assertEqual(self.dev.load(8, "LONG"), new)

    def card_or_image(self, place):
        """Start with the files on the card or in an image."""
        if place == "a D64":
            image = D64()
            for name, content in self.FILES.items():
                image.add(name, content)
            self.dev = self.start({"DISK.D64": image})
            self.assertStatus(self.dev.command(8, "CD:DISK.D64"), 0)
        else:
            self.dev = self.start(self.FILES)


@needs("BUS_SILENCE_REQ")
class Silence(Demo):
    """A demo loads from another drive."""

    @each(("Krill, 164", 0x5088, 0x0205), ("Krill, 184", 0x40c3, 0x0205), ("Krill, 186", 0x607d, 0x0205),
          ("Krill, 192", None, 0x020b), ("Spindle", 0x1fdc, 0x0403), ("Bitfire", 0x955d, 0x0205),
          ("Transwarp", 0xb20a, 0x030d))
    def test_silence(self, loader, crc, address):
        """The device leaves the bus to another drive for {}, until NEXT is held down."""
        self.dev = self.start({"FILE": data(500)})
        if crc:
            self.upload(crc, address)
        else:
            self.execute(address, b"KRILL\x01\x02\x03")
        self.dev.run(100)
        with self.assertRaisesRegex(BusError, "not present"):
            self.dev.status(8)
        for low in (CLOCK, DATA, ATN) * 5:
            lines = self.dev.bus([*self.step("p%d" % low), "r", *self.step("p0"), "r"])
            self.assertEqual(lines, bytes(((ATN | DATA | CLOCK) & ~low, ATN | DATA | CLOCK)))
        self.dev.press(NEXT, 2600)
        self.assertEqual(self.dev.load(8, "FILE"), data(500))
