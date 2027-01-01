"""Fast loaders that send two bits at a time, at fixed times after a start signal.

The times come from the files in doc, the emulator plays the program on the computer.
"""

from functools import reduce
from operator import xor

from boards import needs
from images import D64, D71, D81
from loader import (ATN, CLOCK, CONTENT, DATA, Bits, Handshake, LoaderTest, around, between,
                    crc16, drive_code)
from sd2iec import each

OTHER = bytes(reversed(CONTENT))

HIGH_FIRST = (7, 6, 3, 2), (5, 4, 1, 0)                     # the bits on CLOCK and on DATA
LOW_FIRST = (0, 2, 4, 6), (1, 3, 5, 7)


class Uload(LoaderTest):
    """The bytes of ULoad Model 3, also used by ULoad Model 4 and ELoad."""

    TO_DRIVE = Handshake(DATA, CLOCK), Bits(around((14, 24, 38, 48)), *HIGH_FIRST, inverted=True)
    FROM_DRIVE = Handshake(CLOCK, DATA), Bits(between((14, 22, 30, 38, 48)), *LOW_FIRST, inverted=False)

    def put(self, *data):
        self.send(*self.TO_DRIVE, bytes(data))

    def get(self, size=1):
        return self.receive(*self.FROM_DRIVE, size)

    def chain(self):
        """Receive a file: the length and the data of each sector, 0 is the end."""
        data = b""
        while (size := self.get()[0]) != 0:
            self.assertLess(size, 255, "read error")
            data += self.get(size)
        return data

    def abort(self, crc, start, command, size, data=b""):
        """The computer gives up after these bytes, the next command follows at once."""
        self.upload(crc, start)
        self.put(*command)
        self.get(size)
        if data:
            self.put(*data)
        self.finish()


@needs("LOADER_ULOAD3")
class Uload3(Uload):
    """ULoad Model 3 (Ultima III Gold)."""

    VERSIONS = {"1541": (0xdd81, D64), "1571": (0xa5ae, D71), "1581": (0x18d3, D81)}

    @each(*VERSIONS)
    def test_uload3(self, version):
        """Read and replace files with ULoad Model 3 on a {}."""
        crc, kind = self.VERSIONS[version]
        contents = self.files(kind)
        self.upload(crc, 0x0336)
        for name, data in contents.items():
            self.put(1, *self.starts[name])
            self.assertEqual(self.chain(), data)
        self.put(0x24)                                      # $, the directory
        self.assertIn(b"FILE700", self.chain())
        self.put(7)                                         # no such command
        self.assertEqual(self.get(), b"\xff")
        for _ in range(10):                                 # the next command works again
            self.put(1, 100, 0)                             # no such track
            self.assertEqual(self.get(), b"\xff")

        self.put(2, *self.starts["FILE700"])
        position = 0
        while (size := self.get()[0]) != 0:
            if position == 0:
                self.assertEqual(self.get(2), CONTENT[:2])  # the load address stays
                position, size = 2, size - 2
            self.put(*OTHER[position:position + size])
            position += size
        self.assertEqual(position, 700)
        self.put(1, *self.starts["FILE700"])
        self.assertEqual(self.chain(), CONTENT[:2] + OTHER[2:700])
        self.finish(66)                                     # the track above
        for size in 1, 20, 255:                             # in a sector and between two
            self.abort(crc, 0x0336, (1, *self.starts["FILE700"]), size)
        self.abort(crc, 0x0336, (2, *self.starts["FILE700"]), 3, OTHER[2:254])
        self.assertEqual(self.card.image(self.image_name, kind).file("FILE700"), CONTENT[:2] + OTHER[2:700])

    def test_uload3_loop(self):
        """ATN ends ULoad Model 3 also in a file that never ends."""
        image = D64()
        image.sector(20, 0)[:] = bytes((20, 0)) + CONTENT[:254]
        self.dev = self.start({"DISK.D64": image})
        self.assertStatus(self.dev.command(8, "CD:DISK.D64"), 0)
        self.abort(0xdd81, 0x0336, (1, 20, 0), 600)

    def test_uload3_read_only(self):
        """ULoad Model 3 reports an error for a read-only image and can still read it."""
        contents = self.files(D64, read_only=True)
        self.upload(0xdd81, 0x0336)
        self.put(2, *self.starts["FILE700"])
        self.assertEqual(self.get(3), b"\xfe" + CONTENT[:2])
        self.put(*OTHER[2:254])
        self.assertEqual(self.get(), b"\xff")
        self.put(1, *self.starts["FILE700"])
        self.assertEqual(self.chain(), contents["FILE700"])


@needs("LOADER_ELOAD1")
class Eload(Uload):
    """ELoad (EasyProg)."""

    @each("a directory", "a D64")
    def test_eload(self, place):
        """Read files from {} with ELoad."""
        contents = self.files(D64 if place == "a D64" else None)
        for name, data in contents.items():
            self.dev.open(8, 0, name)
            self.upload(0x393e, 0x0300)
            self.put(1)
            self.assertEqual(self.chain(), data)
            self.put(2)                                     # no such command
            self.assertEqual(self.get(), b"\xff")
            self.finish()
            self.dev.close(8, 0)


@needs("LOADER_ULOAD4")
class Uload4(Uload):
    """ULoad Model 4 (Ultima IV Remastered)."""

    CRC, START = 0x2a3f, 0x0371

    def name(self, command, name):
        self.put(command, len(name), *name.encode())
        return self.get()

    @each(D64, D71, D81)
    def test_uload4(self, kind):
        """Read and replace files and read sectors with ULoad Model 4 in a {}."""
        contents = self.files(kind)
        self.upload(self.CRC, self.START)
        for name, data in contents.items():
            self.assertEqual(self.name(1, name), b"\0")
            self.assertEqual(self.chain(), data)
        self.assertEqual(self.name(1, "FILE"), b"\x81")
        self.assertEqual(self.name(2, "FILE"), b"\x81")
        self.assertEqual(self.name(2, "$"), b"\x81")         # only to read
        self.assertEqual(self.name(1, "$"), b"\0")
        self.assertIn(b"FILE700", self.chain())

        self.assertEqual(self.name(2, "FILE700"), b"\0")
        position = 0
        while (size := self.get()[0]) != 0:
            self.put(*OTHER[position:position + size])
            position += size
        self.assertEqual(position, 700)

        track, sector = self.starts["FILE700"]
        self.put(3, track, sector, 0)                       # all bytes of a sector
        self.assertEqual(self.get(), b"\0")
        first = self.get(256)
        self.assertEqual(first[2:], OTHER[:254])
        self.put(4)                                         # the next one
        self.assertEqual(self.get(257), b"\0" + self.links(*first[:2]) + OTHER[254:508])
        self.put(3, 100, 0, 0)
        self.assertEqual(self.get(), b"\xff")
        self.put(9)                                         # no such command
        self.assertEqual(self.get(), b"\x80")

        self.put(5, track)                                  # the links of a track
        last = 39 if kind is D81 else 20
        self.assertEqual(self.get()[0], last)
        links = self.get(2 * last + 2)
        image = self.card.image(self.image_name, kind)
        expected = [bytes(image.sector(track, i)[:2]) for i in range(image.sectors[track])]
        expected += [b"\0\0"] * (last + 1 - len(expected))
        self.assertEqual(links, b"".join(reversed(expected)))
        self.finish()
        for size in 1, 20, 256:                             # in a sector and between two
            self.abort(self.CRC, self.START, (1, 7, *b"FILE700"), size)
        self.abort(self.CRC, self.START, (2, 7, *b"FILE700"), 2, OTHER[:254])
        self.assertEqual(self.card.image(self.image_name, kind).file("FILE700"), OTHER[:700])

    def test_uload4_read_only(self):
        """ULoad Model 4 refuses to replace a file in a read-only image and can still read it."""
        contents = self.files(D64, read_only=True)
        self.upload(self.CRC, self.START)
        self.assertEqual(self.name(2, "FILE700"), b"\x81")
        self.assertEqual(self.name(1, "FILE700"), b"\0")
        self.assertEqual(self.chain(), contents["FILE700"])
        self.finish()

    def links(self, track, sector):
        return bytes(self.card.image(self.image_name, self.kind).sector(track, sector)[:2])

    def test_uload4_directory(self):
        """ULoad Model 4 ends with an error outside of a disk image."""
        self.files()
        self.upload(self.CRC, self.START)
        self.dev.run(50)
        self.assertStatus(self.dev.status(8), 79)


class Elite(LoaderTest):
    """What the loaders of Elite have in common."""

    HANDSHAKE = Handshake(ATN, DATA)

    def sectors(self, bits):
        """Receive the sectors of a file with their links."""
        data = b""
        while True:
            more, last = self.receive(self.HANDSHAKE, bits, 2)
            self.assertNotEqual(more, 0xff, "read error")
            if not more:
                return data + self.receive(self.HANDSHAKE, bits, (last or 256) - 2)
            data += self.receive(self.HANDSHAKE, bits, 254)

    def opened(self, place, crc, address, bits):
        """Receive files that the computer opened before."""
        contents = self.files(D64 if place == "a D64" else None)
        for name, data in contents.items():
            self.dev.open(8, 0, name)
            self.upload(crc, address)
            self.assertEqual(self.sectors(bits), data)
            self.finish()
            self.dev.close(8, 0)


@needs("LOADER_GMA")
class Gma(Elite):
    """GMA loader of Elite."""

    # the computer reads the bits at these times
    PAL = Bits(around([24.4 + 8.1 * i for i in range(4)], 1.5), *HIGH_FIRST, inverted=True)
    NTSC = Bits(around([25.4 + 9.8 * i for i in range(4)], 1.5), *HIGH_FIRST, inverted=True)

    def test_gma_pal(self):
        """Read files of a D64 with the PAL version of the GMA loader."""
        contents = self.files(D64)
        for name, data in contents.items():
            block = bytearray(32)
            block[0x16], block[0x1a] = self.starts[name]    # part of the drive code
            hidden = bytearray(32)
            hidden[0x16] = hidden[0x1a] = 0xff
            self.dev.write(8, 15, b"M-W\x00\x03\x02" + drive_code(0xfb02))
            self.dev.write(8, 15, b"M-W\xa0\x03\x20" + block)
            self.dev.write(8, 15, b"M-W\xc0\x03\x02" + drive_code(0x8c28, crc16(hidden, 0xfb02)))
            self.execute(0x03b2)
            stream = data.replace(b"\x01", b"\x01\x01") + b"\x01\x02"
            self.assertEqual(self.receive(self.HANDSHAKE, self.PAL, len(stream)), stream)
            self.finish()

    @each("a directory", "a D64")
    def test_gma_ntsc(self, place):
        """Read files from {} with the NTSC version of the GMA loader."""
        self.opened(place, 0x6e22, 0x079c, self.NTSC)


@needs("LOADER_TCS")
class Tcs(Elite):
    """TCS loader of Elite 64."""

    # read 32, 55, 75 and 97 cycles of a PAL C64 after the start
    BITS = Bits(around([n / 0.985 for n in (32, 55, 75, 97)], 1.5), (7, 5, 3, 1), (6, 4, 2, 0), inverted=True)

    @each("a directory", "a D64")
    def test_tcs(self, place):
        """Read files from {} with the TCS loader."""
        self.opened(place, 0x8f5c, 0x07b5, self.BITS)


@needs("LOADER_HYPRALOAD")
class Hypraload(LoaderTest):
    """Hypra-Load."""

    BITS = Bits(between((30, 55, 80, 105, 130)), *LOW_FIRST, inverted=True)
    # CRC, start address and the lines for the handshake
    VERSIONS = {"1.0": (0xd2f2, 0x0401, Handshake(ATN, DATA, busy=False, end=151)),
                "2.1": (0x5983, 0x048b, Handshake(DATA, CLOCK, end=151))}

    @each(*VERSIONS)
    def test_hypraload(self, version):
        """Read files with Hypra-Load {}."""
        crc, address, handshake = self.VERSIONS[version]
        for name, data in self.files().items():
            self.dev.open(8, 0, name)
            self.assertEqual(self.dev.read(8, 0, 2), data[:2])
            self.upload(crc, address)
            self.dev.run(30)                                # the screen of the computer goes off
            result, more = b"", True
            while more:
                self.assertNotEqual(self.receive(handshake, self.BITS, 1), b"\xff", "read error")
                more, last, *sector = self.receive(handshake, self.BITS, 256)
                result += bytes(sector if more else sector[:last - 1])
            self.assertEqual(result, data)
            self.finish()
            self.dev.close(8, 0)


@needs("LOADER_EPYXCART")
class Epyx(LoaderTest):
    """Epyx FastLoad cartridge."""

    # the computer pulls DATA after the last bits until it wants the next byte
    HANDSHAKE = Handshake(DATA, CLOCK, busy=False, pause=57)
    BITS = Bits(between((10, 20, 30, 40, 60)), *HIGH_FIRST, inverted=True)

    @each(0x91, 0x5b)
    def test_epyx(self, checksum):
        """Read files with the Epyx FastLoad cartridge, checksum {} of the drive code."""
        for name, data in self.files().items():
            self.upload(0x5a01, 0x01a9)
            self.greet()
            self.clock_out(bytes((checksum,)) + bytes(236) + b"junk".ljust(19))
            self.clock_out(bytes((len(name),)) + name[::-1].encode())
            self.dev.bus(["p%d" % DATA])
            result = b""
            while len(result) < len(data):
                size = self.receive(self.HANDSHAKE, self.BITS, 1)[0]
                result += self.receive(self.HANDSHAKE, self.BITS, size)
            self.assertEqual(result, data)
            lines = self.dev.bus(["p0", "m"] + [step for i in range(50, 5000, 10) for step in ("t%d" % i, "r")])
            self.assertEqual(set(lines), {ATN | DATA | CLOCK})  # nothing follows
            self.finish()


@needs("LOADER_FC3")
class Fc3(LoaderTest):
    """Final Cartridge III and EXOS."""

    # a PAL C64 reads the lines at these cycles, up to 6 us later because it waits in a loop
    CYCLES = [13 + 12 * i + 2 * (i // 4) for i in range(16)]
    WINDOWS = [(int(n / 0.985), int(n / 0.985) + 6) for n in CYCLES]
    BITS = Bits(WINDOWS[:4], *LOW_FIRST, inverted=False)

    GREETING = "l%d" % CLOCK, "p%d" % DATA, "h%d" % CLOCK, "p0"

    def tuples(self, count, greeting=()):
        steps = [*greeting, "l%d" % CLOCK, "m"]
        for start, end in self.WINDOWS:
            steps += ["t%d" % start, "r", "t%d" % end, "r"]
        steps += ["t214"] if greeting else ["t214", "h%d" % CLOCK]
        return self.BITS.decode(self.dev.bus(steps * count))

    # CRC and start address
    VERSIONS = {"the Final Cartridge III": (0xdab0, 0x059a), "EXOS V3": (0x7e38, 0x0400)}

    def opened(self, name, data, crc, address):
        self.dev.open(8, 0, name)
        self.assertEqual(self.dev.read(8, 0, 2), data[:2])
        self.upload(crc, address)

    @each(*VERSIONS)
    def test_fc3(self, version):
        """Read files with the loader of {}."""
        for name, data in self.files().items():
            self.opened(name, data, *self.VERSIONS[version])
            result, number, size = b"", 0, 0
            while not size:
                self.dev.bus(self.GREETING)
                _, block, size, *sector = self.tuples(65)
                self.assertEqual(block, number)
                result += bytes(sector[:size - 1 if size else 254])
                number += 1
            self.assertEqual(result, data)
            self.assertEqual(self.dev.bus(["l%d" % DATA, "r"])[0] & CLOCK, CLOCK)   # the end
            self.finish()
            self.dev.close(8, 0)

    def test_fc3_freezed(self):
        """Read files with the loader of programs freezed by the Final Cartridge III."""
        for name, data in self.files().items():
            self.opened(name, data, 0x9930, 0x0403)
            result = b""
            for _ in range(-(-len(data) // 254)):
                result += self.tuples(65, self.GREETING)[3:257]
            self.assertEqual(result[:len(data)], data)
            self.dev.bus(["l%d" % DATA])                    # the end
            self.finish()
            self.dev.close(8, 0)

    @each(("PAL", 0x0281, (14, 22, 30, 38, 46)), ("NTSC", 0xc196, (14, 24, 34, 44, 52)))
    def test_fc3_old_freezed(self, _, crc, times):
        """Read files with the loader of older freezed programs, {}."""
        handshake = Handshake(CLOCK, DATA, busy=False, pause=55)
        bits = Bits(between(times), *LOW_FIRST, inverted=True)
        for name, data in self.files().items():
            self.opened(name, data, crc, 0x057f)
            self.dev.bus(["p%d" % CLOCK])
            self.dev.run(20)                                # the drive may not be ready yet
            self.assertEqual(self.receive(handshake, bits, len(data)), data)
            self.finish()
            self.dev.close(8, 0)

    def test_fc3_save(self):
        """Write files with the saver of the Final Cartridge III."""
        self.dev = self.start({})
        # the middle of the time in which a PAL C64 has a pair on the lines
        handshake = Handshake(CLOCK, DATA, busy=False, pause=57)
        bits = Bits(around((17, 30, 42, 52)), *HIGH_FIRST, inverted=True)
        for size in 2, 253, 254, 255, 700:
            data, name = OTHER[:size], "NEW%d" % size
            self.dev.open(8, 1, name)
            self.upload(0x1b30, 0x059c)
            self.dev.bus(["p%d" % CLOCK])
            self.dev.run(20)
            for i in range(0, size, 254):
                part = data[i:i + 254]
                last = i + 254 >= size
                self.send(handshake, bits, bytes((len(part) + 1 if last else 0,)) + part)
            self.finish()
            self.dev.close(8, 1)
            self.assertEqual(self.dev.load(8, name), data)
            self.assertEqual(self.card.read(name), data)


@needs("LOADER_AR6")
class ActionReplay(LoaderTest):
    """Action Replay 6, the 1581 loader and saver."""

    def test_ar6_load(self):
        """Read files with the 1581 loader of the Action Replay 6."""
        handshake = Handshake(DATA, CLOCK, busy=False, pause=40)
        bits = Bits(between((5, 13, 21, 29, 37.5)), *LOW_FIRST, inverted=False)
        for name, data in self.files().items():
            self.dev.open(8, 0, name)
            self.assertEqual(self.dev.read(8, 0, 2), data[:2])
            self.upload(0x4870, 0x0500)
            self.dev.bus(["p%d" % DATA, "l%d" % CLOCK])     # the drive is busy
            result = b""
            while (size := self.receive(handshake, bits, 1)[0]) != 0:
                result += self.receive(handshake, bits, size)
            self.assertEqual(result, data)
            self.finish()
            self.dev.close(8, 0)

    def test_ar6_save(self):
        """Write files with the 1581 saver of the Action Replay 6."""
        self.dev = self.start({})
        handshake = Handshake(DATA, CLOCK, busy=False)
        bits = Bits(around((12, 22, 38, 48)), *HIGH_FIRST, inverted=True)
        for size in 2, 253, 254, 255, 700:
            data, name = OTHER[:size], "NEW%d" % size
            self.dev.open(8, 1, name)
            self.upload(0x2925, 0x05f4)
            self.dev.bus(["l%d" % CLOCK])                   # the drive is busy
            for i in range(0, size, 254):
                part = data[i:i + 254]
                last = i + 254 >= size
                link = (0, (len(part) + 2) & 0xff) if last else (1, 0)
                self.send(handshake, bits, bytes(link) + part.ljust(254, b"\0"))
            self.finish()
            self.dev.close(8, 1)
            self.assertEqual(self.dev.load(8, name), data)


class D41(D64):
    """A D64 with 42 tracks."""

    ZONES = D64.ZONES[:-1] + [(12, 17)]


@needs("LOADER_ULTRABOOT")
class Ultraboot(LoaderTest):
    """Ultraboot, Ultraboot Menue and Ultraboot Maker."""

    # The drive pulls DATA at the start, releases it for the first window and then sends the bits.
    WINDOWS = [(16, 18)] + between((19, 27, 35, 43, 51))
    BITS = Bits(WINDOWS[1:], *HIGH_FIRST, inverted=True)

    # Ultraboot has 21 sectors on the tracks 36 to 40: the data ends with the next sector and track
    SECTORS = {(36, 1): CONTENT[:254] + b"\x14\x24", (36, 20): OTHER[:254] + b"\x14\x28",
               (40, 20): CONTENT[300:554] + b"\x42\x00"}
    # the first sector has the drive code, 207 is the speed zone: 21 sectors on a track
    FIRST = (bytes(207) + b"\x60").ljust(254, b"\0") + b"\x01\x24"

    def boot(self, crc, track, sector):
        """Start the drive code, the CRC leaves out the track and the sector."""
        a, b = drive_code(crc, before=bytes(4))
        self.execute(0x0205, bytes((0, track, 0, 0, 0, a, sector, b)))

    def sectors(self, count):
        steps = ["p0", "l%d" % DATA, "m"]
        for start, end in self.WINDOWS:
            steps += ["t%d" % start, "r", "t%d" % end, "r"]
        steps += ["t53", "p%d" % DATA, "t80"]               # it must be low at 56 us
        lines = self.dev.bus(steps * (256 * count))
        bits = b""
        for i in range(0, len(lines), 10):
            self.assertTrue(lines[i] & lines[i + 1] & DATA, "DATA is not released")
            bits += lines[i + 2:i + 10]
        return self.BITS.decode(bits)

    def load(self):
        """Load everything with Ultraboot, then the last part with Ultraboot Menue."""
        self.boot(0xd75a, 0, 0)
        self.assertEqual(self.sectors(3), b"".join(self.SECTORS.values()))
        self.finish()
        self.boot(0x3e82, 36, 20)
        self.assertEqual(self.sectors(2), b"".join(list(self.SECTORS.values())[1:]))
        self.finish()

    def test_ultraboot(self):
        """Load from the additional tracks with Ultraboot and Ultraboot Menue."""
        image = D41()
        for (track, sector), data in {(36, 0): self.FIRST, **self.SECTORS}.items():
            more, sector = divmod((track - 36) * 21 + sector, 17)
            image.sector(36 + more, sector)[:] = data
        self.dev = self.start({"DISK.D64": image})
        self.assertStatus(self.dev.command(8, "CD:DISK.D64"), 0)
        self.load()

    def test_ultraboot_maker(self):
        """Add tracks to a D64 with Ultraboot Maker and load from them."""
        self.dev = self.start({"DISK.D64": D64()})
        self.assertStatus(self.dev.command(8, "CD:DISK.D64"), 0)
        for track in range(36, 41):
            self.dev.open(8, 2, "#")
            self.assertStatus(self.dev.command(8, "B-P 2 0"), 0)
            self.dev.write(8, 2, drive_code(0x60db) + b"\x60\x15")
            self.execute(0x0417, bytes((track,)))
            self.assertStatus(self.dev.status(8), 0)
            self.dev.close(8, 2)
        self.dev.open(8, 2, "#")
        for (track, sector), data in {(36, 0): self.FIRST, **self.SECTORS}.items():
            self.assertStatus(self.dev.command(8, "B-P 2 0"), 0)
            self.dev.write(8, 2, data)
            self.execute(0x0424, bytes((track, sector)))
            self.assertStatus(self.dev.status(8), 0)
        self.dev.close(8, 2)
        self.load()


@needs("LOADER_WINGSOFFURY")
class WingsOfFury(LoaderTest):
    """Wings of Fury."""

    # the bits start when the computer releases DATA, it pulls DATA again after the last ones
    TO_DRIVE = Bits(around((20, 31, 42, 53)), *LOW_FIRST, inverted=True)
    # read 16, 26, 40 and 52 cycles of a PAL C64 after the start
    FROM_DRIVE = Bits(around([n / 0.985 for n in (16, 26, 40, 52)], 1.5), *LOW_FIRST, inverted=True)

    # Not as in doc: it does not wait for DATA high, but the drive leaves the last bits on the lines.
    # The drive has to see DATA high, a C64 needs a few cycles before it pulls the line again
    SYNC = "h%d" % CLOCK, "p0", "h%d" % DATA, "m", "t10", "p%d" % DATA, "l%d" % CLOCK

    def bytes(self, bits, end):
        return ["h%d" % CLOCK, "m", "t10", "p0", "m", *bits, "t%d" % end, "p%d" % DATA, "t%d" % (end + 15)]

    def put(self, data, sync=True):
        steps = []
        for i, byte in enumerate(data):
            steps += self.SYNC if sync or not i else ()
            steps += self.bytes(self.TO_DRIVE.send(byte), 64)
        self.dev.bus(steps)

    def get(self, count=1):
        steps = self.bytes(self.FROM_DRIVE.receive(), 56) * count
        return self.FROM_DRIVE.decode(self.dev.bus([*self.SYNC, *steps]))

    def command(self, code, track, sector, change=0):
        self.put(bytes((code, track, sector, code ^ track ^ sector ^ change)))
        return self.get()

    def test_wingsoffury(self):
        """Read and write sectors with the loader of Wings of Fury."""
        image = D64()
        image.add("FILE", CONTENT[:700])
        chain = image.follow(image.files()["FILE"][1])
        sectors = [bytes(image.sector(*where)) for where in chain]
        self.dev = self.start({"DISK.D64": image})
        self.assertStatus(self.dev.command(8, "CD:DISK.D64"), 0)
        self.upload(0xc536, 0x0300)
        self.dev.bus(["p%d" % DATA])
        self.dev.run(20)
        for where, data in zip(chain, sectors):
            self.assertEqual(self.command(0, *where), b"\x89")
            self.assertEqual(self.get(), b"\x01")
            self.assertEqual(self.get(256), data)
        self.assertEqual(self.command(0, *chain[0], change=1), b"\xa1")    # wrong checksum
        self.assertEqual(self.command(2, *chain[0]), b"\x89")               # all sectors, not as in doc without a status
        for data in sectors:
            self.assertEqual(self.get(256), data)

        self.assertEqual(self.command(1, *chain[2]), b"\x89")               # write
        for answer in b"\xa1", b"\x89":                                      # once more, then right
            self.put(OTHER[:256], sync=False)
            self.assertEqual(self.get()[0], reduce(xor, OTHER[:256]))
            self.put(answer)
        self.assertEqual(self.get(), b"\x01")
        self.assertEqual(self.command(0, *chain[2]), b"\x89")
        self.assertEqual(self.get() + self.get(256), b"\x01" + OTHER[:256])
        self.assertEqual(self.command(0x80, 0, 0), b"\x89")                 # quit
        self.dev.bus(["p0"])
        self.dev.run(500)
        self.finish()
        self.assertEqual(bytes(self.card.image("DISK.D64").sector(*chain[2])), OTHER[:256])
