"""Fast loaders, the emulator plays the program on the computer."""

import random

from boards import needs
from images import D64, D71, D81, DNP
from sd2iec import TestCase, each

SECTOR = random.Random(3).randbytes(256)
OTHER = random.Random(4).randbytes(256)


def crc16(data, crc=0xffff):
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = crc >> 1 ^ (0xa001 if crc & 1 else 0)
    return crc


def drive_code(crc):
    """Return two bytes with the CRC of the real drive code, sd2iec knows a loader by it."""
    return next(code for code in (n.to_bytes(2, "little") for n in range(65536)) if crc16(code) == crc)


class Loader(TestCase):
    """What the loaders of GEOS and Wheels have in common."""

    def upload(self, version, prepare=None):
        crc, address, self.timing, self.kind, self.where, *self.special = self.VERSIONS[version]
        image = self.kind()
        image.sector(*self.where)[0:256] = SECTOR
        self.name = "DISK." + self.kind.__name__
        self.dev = self.start({self.name: image})
        self.assertStatus(self.dev.command(8, "CD:" + self.name), 0)
        if prepare:
            self.assertStatus(self.dev.command(8, prepare), 0)
        self.dev.write(8, 15, b"M-W" + address.to_bytes(2, "little") + b"\x02" + drive_code(crc))
        self.dev.write(8, 15, b"M-E" + address.to_bytes(2, "little"))
        self.dev.fast_start()

    def send(self, data):
        self.dev.fast_send(self.timing, data)

    def receive(self, size):
        return self.dev.fast_receive(self.timing, size)

    def finish(self, data):
        """The loader has ended, check the sector on the card."""
        self.dev.fast_end()
        self.assertStatus(self.dev.status(8), 0)
        self.assertEqual(bytes(self.card.image(self.name, self.kind).sector(*self.where)), data)


@needs("LOADER_GEOS")
class Geos(Loader):
    """Fast loader of GEOS.

    The part that runs after the boot (stage 3), as in doc/geos-protocol.txt.
    """

    # CRC, start address, timing in emu.c, image, a sector and the addresses of the functions
    VERSIONS = {
        "1541": (0xb272, 0x03e2, 4, D64, (3, 7), 0x058e, 0x0320, 0x057c, 0x0420),
        "1571": (0xdaed, 0x03ff, 5, D71, (40, 7), 0x04af, None, 0x05fe, 0x0475),
        "1581": (0x3f8d, 0x040f, 5, D81, (50, 30), 0x04cc, 0x031f, 0x047c, 0x0457),
        "1581 and Configure 2.1": (0xc947, 0x040f, 1, D81, (50, 30), 0x04cc, 0x031f, 0x047c, 0x0457),
    }

    def call(self, function, track=0, sector=0):
        self.send(b"\x04")
        self.send(function.to_bytes(2, "little") + bytes((track, sector)))

    def read(self, track, sector):
        """Return the data and the status."""
        function, transmit = self.special[:2]
        self.call(function, track, sector)
        if transmit:
            self.call(transmit)
        return self.receive(256), self.status()

    def status(self):
        self.assertEqual(self.receive(1), b"\x01")           # the length
        return self.receive(1)[0]

    @each(*VERSIONS)
    def test_geos(self, version):
        """Read and write sectors with GEOS on a {}."""
        self.upload(version)
        write, end = self.special[2:]
        track, sector = self.where
        for _ in range(3):
            self.assertEqual(self.read(track, sector), (SECTOR, 1))
        self.call(write, track, sector)
        if version == "1541":
            self.send(b"\0")                                # the length, 256
        self.send(OTHER)
        if version != "1541":
            self.assertEqual(self.status(), 1)
        self.assertEqual(self.read(track, sector + 1), (bytes(256), 1))
        self.assertEqual(self.read(track, sector), (OTHER, 1))
        self.assertNotEqual(self.read(100, 0)[1], 1)        # no such track
        self.assertEqual(self.read(track, sector), (OTHER, 1))
        self.call(end)
        self.finish(OTHER)


@needs("LOADER_WHEELS")
class Wheels(Loader):
    """Fast loader of Wheels.

    The part that runs after the boot (stage 2), as in doc/wheels-protocol.txt.
    """

    # CRC, start address, timing in emu.c, image, a sector and the answer of CHECK_CHANGE
    VERSIONS = {
        "1541": (0x755a, 0x0300, 0, D64, (3, 7), 0),
        "1571": (0x18e9, 0x0300, 1, D71, (40, 7), 0),
        "1581": (0x9804, 0x0300, 1, D81, (50, 30), 0),
        "4.4 on a 1541": (0xc26a, 0x0400, 2, D64, (3, 7), 0),
        "4.4 on a 1571": (0x550c, 0x0400, 2, D71, (40, 7), 0x80),
        "4.4 on a 1581": (0x825b, 0x0300, 3, D81, (50, 30), 0),
        "4.4 on a CMD FD": (0xf635, 0x0500, 3, DNP, (2, 200), 0),
    }

    def call(self, function, track=0, sector=0):
        table = self.VERSIONS[self.version][1]              # the jump table is at the start
        self.send((table + function).to_bytes(2, "little") + bytes((track, sector)))

    def read(self, track, sector, size=256):
        """Return the data and the status."""
        self.call(0x09 if size == 256 else 0x0c, track, sector)     # READ or READLINK
        return self.receive(size), self.receive(1)[0]

    @each(*VERSIONS)
    def test_wheels(self, version):
        """Read and write sectors with Wheels {}."""
        self.version = version
        self.upload(version)
        track, sector = self.where
        for changed in 3, self.special[0]:                  # the image was just mounted
            self.call(0x1b)                                 # CHECK_CHANGE
            self.assertEqual(self.receive(1)[0], changed)
        for _ in range(3):
            self.assertEqual(self.read(track, sector), (SECTOR, 1))
        self.assertEqual(self.read(track, sector, 2), (SECTOR[:2], 1))
        self.call(0x06, track, sector)                      # WRITE
        self.send(OTHER)
        self.assertEqual(self.receive(1)[0], 1)
        self.assertEqual(self.read(track, sector + 1), (bytes(256), 1))
        self.assertEqual(self.read(track, sector), (OTHER, 1))
        self.assertNotEqual(self.read(200, 0)[1], 1)        # no such track
        self.call(0x0f)                                     # STATUS
        self.assertNotEqual(self.receive(1)[0], 1)
        self.assertEqual(self.read(track, sector), (OTHER, 1))
        self.call(0x03)                                     # QUIT
        self.finish(OTHER)

    def test_native_partition(self):
        """The functions of Wheels for CMD native partitions."""
        self.version = "4.4 on a CMD FD"
        self.upload(self.version, "N:PARTITION,ID")
        for where in b"\x02\x05\x01", b"\x01\x01\x01":        # track, sector and partition
            self.call(0x18)                                 # SET_CURRENT_PART_DIR
            self.send(where)
            self.call(0x15)                                 # GET_CURRENT_PART_DIR
            self.assertEqual(self.receive(3), where)
        self.call(0x12)                                     # NATIVE_FREE
        free = self.receive(2)
        self.assertEqual(self.receive(1), b"\x01")
        self.call(0x03)                                     # QUIT
        self.dev.fast_end()
        self.assertIn(free + b"BLOCKS FREE", self.dev.load(8, "$"))
