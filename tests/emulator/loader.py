"""The computer side of the fast loaders, built from the steps of the command bus in emu.c."""

import random

from sd2iec import TestCase

ATN, DATA, CLOCK = 1, 2, 4

# every byte value, then random ones, a file of each length is a case of its own:
# the last sector with a few bytes, nearly full, full, and one byte in a sector of its own
CONTENT = bytes(range(256)) + random.Random(5).randbytes(600)
LENGTHS = 3, 253, 254, 255, 700


def crc16(data, crc=0xffff):
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = crc >> 1 ^ (0xa001 if crc & 1 else 0)
    return crc


def drive_code(crc, start=0xffff, before=b"", after=b""):
    """Return two bytes with the CRC of the real drive code, sd2iec knows a loader by it.

    The CRC starts with start and also covers the bytes before and after the two.
    """
    start = crc16(before, start)
    return next(code for code in (n.to_bytes(2, "little") for n in range(65536))
                if crc16(after, crc16(code, start)) == crc)


def around(times, margin=3):
    """Windows of the bit pairs for the times at which they are read."""
    return [(time - margin, time + margin) for time in times]


def between(times, margin=3):
    """Windows of the bit pairs for the times at which the lines change."""
    return [(a + margin, b - margin) for a, b in zip(times, times[1:])]


class Bits:
    """Two bits at a time on CLOCK and DATA, at fixed times after a start signal.

    The windows are in us. A pair must not change in its window when it is received,
    and it is only right in its window when it is sent.
    """

    def __init__(self, windows, clock, data, inverted):
        self.windows = windows
        self.pairs = list(zip(clock, data))
        self.inverted = inverted                            # a low line is a 1

    def send(self, byte):
        if not self.inverted:
            byte ^= 0xff
        steps = ["t%g" % (self.windows[0][0] / 2)]
        for (start, end), (clock, data) in zip(self.windows, self.pairs):
            low = (byte >> clock & 1) * CLOCK | (byte >> data & 1) * DATA
            steps += ["p%d" % (low ^ (CLOCK | DATA)), "t%g" % start, "p%d" % low, "t%g" % end]
        return steps

    def receive(self):
        steps = []
        for start, end in self.windows:
            steps += ["t%g" % start, "r", "t%g" % end, "r"]
        return steps

    def decode(self, lines):
        """Return the bytes for the lines read by the steps of receive()."""
        size = 2 * len(self.pairs)
        result = bytearray()
        for i in range(0, len(lines), size):
            byte = 0
            for n, (clock, data) in enumerate(self.pairs):
                first, last = lines[i + 2 * n:i + 2 * n + 2]
                assert first == last, "byte %d, pair %d changes from %d to %d at the wrong time" % (
                    i // size, n, first, last)
                byte |= bool(first & CLOCK) << clock | bool(first & DATA) << data
            result.append(byte ^ (0xff if self.inverted else 0))
        return bytes(result)


class Handshake:
    """How the computer asks for the start of a byte.

    It pulls the line request, waits until the drive releases the line ready and releases
    request, the time starts then. busy: ready is low before. pause: when the computer pulls
    request again after a byte, it stays low between two bytes.
    """

    def __init__(self, request, ready, busy=True, pause=None, end=70):
        self.request, self.ready, self.busy, self.pause, self.end = request, ready, busy, pause, end

    def steps(self, bits):
        """Return the steps of one byte with the steps of its bits."""
        steps = ["l%d" % self.ready] if self.busy else []
        steps += ["p%d" % self.request, "h%d" % self.ready, "m", "t5", "p0", "m", *bits]
        if self.pause:
            steps += ["t%g" % self.pause, "p%d" % self.request]
        elif bits[-1] != "r":
            steps += ["t%g" % (float(bits[-1][1:]) + 1), "p0"]
        return steps + ["t%g" % self.end]


class LoaderTest(TestCase):
    """What the tests of all fast loaders have in common."""

    def upload(self, crc, address, data=None):
        """Send drive code with this CRC and start it."""
        data = data or drive_code(crc)
        self.dev.write(8, 15, b"M-W" + address.to_bytes(2, "little") + bytes((len(data),)) + data)
        self.execute(address)

    def execute(self, address, parameters=b""):
        self.dev.write(8, 15, b"M-E" + address.to_bytes(2, "little") + parameters)

    def receive(self, handshake, bits, size):
        steps = handshake.steps(bits.receive()) * size
        return bits.decode(self.dev.bus(steps))

    def send(self, handshake, bits, data):
        self.dev.bus(step for byte in data for step in handshake.steps(bits.send(byte)))

    # the protocol of G.I. Joe, also used by the Epyx FastLoad cartridge

    def greet(self):
        """The drive pulls CLOCK and the computer answers with DATA, both release them."""
        self.dev.bus(["l%d" % CLOCK, "p%d" % DATA, "h%d" % CLOCK, "p0", "m", "t50"])

    def clock_out(self, data):
        """Send bytes, a bit with each edge of CLOCK. doc does not tell the time between two."""
        steps = []
        for byte in data:
            for i in range(8):
                low = (byte >> i & 1) * DATA | (0 if i & 1 else CLOCK)
                steps += ["m", "p%d" % low, "t30"]
            steps += ["p0", "t50"]
        self.dev.bus(steps)

    def step(self, *steps, us=30):
        """Return steps and then the time until the drive has seen them."""
        return [*steps, "m", "t%g" % us]

    def finish(self, status=0):
        """The loader has ended, the device answers a command that follows soon."""
        self.dev.bus(self.step("p0", us=50))
        self.assertStatus(self.dev.status(8), status)

    def files(self, kind=None, read_only=False):
        """Start with files of all LENGTHS on the card, or in an image of this kind."""
        contents = {"FILE%d" % size: CONTENT[:size] for size in LENGTHS}
        if kind is None:
            self.dev = self.start(contents)
        else:
            self.image_name = "DISK." + kind.__name__
            image = kind()
            free = [(track, sector) for track in range(20, 26) for sector in range(0, 18, 4)]
            for name, data in contents.items():
                store(image, name, data, free)
            self.starts = {name: start for name, (_, start) in image.files().items()}
            self.kind = kind
            self.dev = self.start({self.image_name: image})
            if read_only:
                self.power_off()
                self.card.read_only(self.image_name)
                self.dev = self.start()
            self.assertStatus(self.dev.command(8, "CD:" + self.image_name), 0)
        return contents


def store(image, name, data, free):
    """Write a file to the next free sectors, any image with a CBM directory."""
    parts = [data[i:i + 254] for i in range(0, len(data), 254)]
    used = [free.pop(0) for _ in parts]
    for part, place, link in zip(parts, used, used[1:] + [None]):
        sector = image.sector(*place)
        sector[0:2] = bytes(link or (0, len(part) + 1))
        sector[2:2 + len(part)] = part
    directory = image.sector(*image.DIRECTORY)
    directory[0:2] = b"\x00\xff"
    entry = next(directory[i:i + 32] for i in range(0, 256, 32) if not directory[i + 2])
    entry[2:5] = bytes([0x82, *used[0]])
    entry[5:21] = name.encode().ljust(16, b"\xa0")
    entry[30:32] = len(parts).to_bytes(2, "little")
