"""Disk images and containers, built and checked without the firmware.

A new format is a new subclass of Image and a line in FORMATS.
"""

PRG = 0x82
USR = 0x83

ZONES_1541 = [(17, 21), (7, 19), (6, 18), (5, 17)]
ZONES_8050 = [(39, 29), (14, 27), (11, 25), (13, 23)]


class Image:
    """Tracks and sectors of 256 bytes, a BAM and a directory."""

    ZONES = ()              # (number of tracks, sectors per track)
    HEADER = ()             # sector with the name of the disk
    DIRECTORY = ()          # first directory sector
    SYSTEM = ()             # sectors that are always used, without the directory
    COUNTS = True           # the BAM has the number of free sectors of a track

    def __init__(self, data=None):
        self.sectors = [0] + [n for tracks, n in self.ZONES for _ in range(tracks)]
        self.size = sum(self.sectors) * 256
        self.data = bytearray(self.size) if data is None else bytearray(data)
        assert len(self.data) == self.size, "wrong size of the image"

    def sector(self, track, sector):
        assert 0 < track < len(self.sectors) and sector < self.sectors[track], \
            "no sector %d/%d" % (track, sector)
        start = (sum(self.sectors[:track]) + sector) * 256
        return memoryview(self.data)[start:start + 256]

    def bam(self, track):
        """Return the byte with the free count and the bytes with the bits of a track."""
        raise NotImplementedError

    def _bit(self, sector):
        return 1 << sector % 8

    def is_free(self, track, sector):
        return bool(self.bam(track)[1][sector // 8] & self._bit(sector))

    def follow(self, start):
        """Return the sectors of a chain."""
        result = []
        track, sector = start
        while track:
            assert (track, sector) not in result, "chain is a circle"
            result.append((track, sector))
            track, sector = self.sector(track, sector)[0:2]
        return result

    def read(self, start):
        data = b""
        for ts in self.follow(start):
            sector = self.sector(*ts)
            data += bytes(sector[2:] if sector[0] else sector[2:sector[1] + 1])
        return data

    def entries(self):
        """Return {name: directory entry}."""
        result = {}
        for ts in self.follow(self.DIRECTORY):
            for i in range(0, 256, 32):
                entry = self.sector(*ts)[i:i + 32]
                if entry[2]:
                    name = bytes(entry[5:21]).rstrip(b"\xa0").decode("latin-1")
                    assert name not in result, "%s exists twice" % name
                    result[name] = entry
        return result

    def files(self):
        """Return {name: (type, start)}."""
        return {name: (entry[2], (entry[3], entry[4]))
                for name, entry in self.entries().items()}

    def file(self, name):
        return self.read(self.files()[name][1])

    def fill(self, name, leave):
        """Add a file that takes all free sectors but some."""
        free = [(t, s) for t in range(1, len(self.sectors)) for s in range(self.sectors[t])
                if self.is_free(t, s)]
        used = free[:len(free) - leave]
        for (track, sector), link in zip(used, used[1:] + [(0, 255)]):
            self.sector(track, sector)[0:2] = bytes(link)
            self.bam(track)[1][sector // 8] ^= self._bit(sector)
            if self.COUNTS:
                self.bam(track)[0][0] -= 1
        entry = self.sector(*self.DIRECTORY)[:32]
        assert not entry[2], "the image is not empty"
        entry[2:5] = bytes([PRG, *used[0]])
        entry[5:21] = name.encode().ljust(16, b"\xa0")
        entry[30:32] = len(used).to_bytes(2, "little")

    def check(self, lost_space=False):
        """Fail unless the BAM matches the files of an image without GEOS files.

        lost_space: sectors without a file may be allocated.
        """
        used = {*self.SYSTEM, *self.follow(self.DIRECTORY)}
        for name, (_, start) in self.files().items():
            chain = set(self.follow(start))
            assert not used & chain, "%s shares sectors" % name
            used |= chain
        for track in range(1, len(self.sectors)):
            free = 0
            for sector in range(self.sectors[track]):
                is_free = self.is_free(track, sector)
                free += is_free
                in_file = (track, sector) in used
                assert is_free != in_file or lost_space and not is_free, \
                    "wrong BAM bit for %d/%d" % (track, sector)
            if self.COUNTS:
                assert self.bam(track)[0][0] == free, "wrong free count for track %d" % track


class D64(Image):
    """1541, it can be built with files."""

    ZONES = ZONES_1541
    HEADER = 18, 0
    DIRECTORY = 18, 1
    SYSTEM = ((18, 0),)

    def __init__(self, name="TEST", data=None):
        super().__init__(data)
        if data is not None:
            return
        header = self.sector(18, 0)
        header[0:4] = bytes([18, 1, 0x41, 0])
        for track in range(1, 36):
            free = (1 << self.sectors[track]) - 1
            header[track * 4] = self.sectors[track]
            header[track * 4 + 1:track * 4 + 4] = free.to_bytes(3, "little")
        header[0x90:0xab] = b"\xa0" * 27
        header[0x90:0x90 + len(name)] = name.encode()
        header[0xa2:0xa4] = b"ID"
        header[0xa5:0xa7] = b"2A"
        self._use(18, 0)
        self._use(18, 1)
        self.sector(18, 1)[1] = 0xff

    def bam(self, track):
        entry = self.sector(18, 0)[track * 4:track * 4 + 4]
        return entry[:1], entry[1:]

    def _use(self, track, sector):
        assert self.is_free(track, sector)
        self.bam(track)[0][0] -= 1
        self.bam(track)[1][sector // 8] ^= self._bit(sector)

    def allocate(self):
        for track in range(1, 18):
            for sector in range(self.sectors[track]):
                if self.is_free(track, sector):
                    self._use(track, sector)
                    return track, sector
        raise AssertionError("image is full")

    def chain(self, data):
        """Store data in a chain of sectors, return its start and length."""
        parts = [data[i:i + 254] for i in range(0, len(data), 254)] or [b"\r"]
        used = [self.allocate() for _ in parts]
        for i, part in enumerate(parts):
            sector = self.sector(*used[i])
            sector[0:2] = bytes(used[i + 1] if i + 1 < len(used) else (0, len(part) + 1))
            sector[2:2 + len(part)] = part
        return used[0], len(used)

    def add(self, name, data, filetype=PRG):
        start, blocks = self.chain(data)
        self._entry(name, filetype, start, blocks)

    def add_vlir(self, name, records, shared=False):
        """Add a GEOS VLIR file, shared: the last record is also the next one."""
        chains = [self.chain(record) for record in records]
        info, _ = self.chain(b"\x03\x15\xbf" + bytes(251))
        index = self.allocate()
        entries = b"".join(bytes(start) for start, _ in chains)
        if shared:
            entries += entries[-2:]
        self.sector(*index)[0:256] = b"\x00\xff" + entries.ljust(254, b"\0")
        entry = self._entry(name, USR, index, 2 + sum(n for _, n in chains))
        entry[0x15:0x17] = bytes(info)
        entry[0x17:0x1e] = bytes([1, 7, 99, 1, 1, 12, 0])

    def _entry(self, name, filetype, start, blocks):
        directory = self.sector(18, 1)
        for i in range(0, 256, 32):
            if not directory[i + 2]:
                entry = directory[i:i + 32]
                entry[2] = filetype
                entry[3:5] = bytes(start)
                entry[5:21] = name.encode().ljust(16, b"\xa0")
                entry[30:32] = blocks.to_bytes(2, "little")
                return entry
        raise AssertionError("directory is full")


class D67(Image):
    """2040 and 3040 with DOS 1."""

    ZONES = [(17, 21), (7, 20), (6, 18), (5, 17)]
    HEADER = 18, 0
    DIRECTORY = 18, 1
    SYSTEM = ((18, 0),)
    bam = D64.bam


class D71(Image):
    """1571, the bits of the second side are on track 53."""

    ZONES = ZONES_1541 * 2
    HEADER = 18, 0
    DIRECTORY = 18, 1
    SYSTEM = ((18, 0), *((53, s) for s in range(19)))

    def bam(self, track):
        if track <= 35:
            return D64.bam(self, track)
        i = track - 36
        return self.sector(18, 0)[0xdd + i:0xde + i], self.sector(53, 0)[i * 3:i * 3 + 3]


class D81(Image):
    """1581."""

    ZONES = [(80, 40)]
    HEADER = 40, 0
    DIRECTORY = 40, 3
    SYSTEM = (40, 0), (40, 1), (40, 2)

    def bam(self, track):
        i = 16 + (track - 1) % 40 * 6
        entry = self.sector(40, 1 if track <= 40 else 2)[i:i + 6]
        return entry[:1], entry[1:]


class D80(Image):
    """8050."""

    ZONES = ZONES_8050
    HEADER = 39, 0
    DIRECTORY = 39, 1
    SYSTEM = (39, 0), (38, 0), (38, 3)

    def bam(self, track):
        i = 6 + (track - 1) % 50 * 5
        entry = self.sector(38, (track - 1) // 50 * 3)[i:i + 5]
        return entry[:1], entry[1:]


class D82(D80):
    """8250 and SFD-1001."""

    ZONES = ZONES_8050 * 2
    SYSTEM = (39, 0), (38, 0), (38, 3), (38, 6), (38, 9)


class DNP(Image):
    """CMD native partition, here with 3 tracks."""

    ZONES = [(3, 256)]
    HEADER = 1, 1
    DIRECTORY = 1, 34
    SYSTEM = tuple((1, s) for s in range(34))
    COUNTS = False

    def bam(self, track):
        return None, self.sector(1, 2 + track // 8)[track % 8 * 32:track % 8 * 32 + 32]

    def _bit(self, sector):
        return 0x80 >> sector % 8


FORMATS = [D64, D67, D71, D80, D81, D82, DNP]


# type of a partition in a container
PARTITIONS = {DNP: 1, D64: 2, D71: 3, D81: 4}


def dhd(*images):
    """A CMD HD image, the last partition starts at 16 MB."""
    system = 0x30000
    data, start = bytearray(0x1000000), 0x40000
    places = []
    for image in images:
        if image is images[-1]:
            start = len(data)
            data += bytes(len(image.data))
        data[start:start + len(image.data)] = image.data
        places.append(start)
        start += -(-len(image.data) // 512) * 512
    data += bytes(-len(data) % 512)
    data[system + 0x5e6:system + 0x5e8] = b"\x00\x08"   # the table is at 0x800
    data[system + 0x5f0:system + 0x600] = b"CMD HD  \x8d\x03\x88\x8e\x02\x88\xea\x60"
    _entry(data, system + 0x800, 0, 255, "SYSTEM")
    for i, image in enumerate(images):
        _entry(data, system + 0x800, i + 1, PARTITIONS[type(image)], "PART%d" % (i + 1),
               places[i] // 512, -(-len(image.data) // 512))
    return bytes(data), places


def _entry(data, table, number, filetype, name, start=0, size=0):
    e = memoryview(data)[table + number * 32:]
    e[2] = filetype
    e[5:21] = name.encode().ljust(16, b"\xa0")
    e[0x15:0x18] = start.to_bytes(3, "big")
    e[0x1e:0x20] = size.to_bytes(2, "big")


def container(kind, *images):
    """A D1M, D2M, D4M or RL image, partition 1 is the first image."""
    unit = 256 if kind == "RL" else 512
    data, places = bytearray(), []
    for image in images:
        places.append((len(data) // unit, -(-len(image.data) // unit)))
        data += image.data
        data += bytes(-len(data) % unit)
    if kind == "RL":
        table = len(data) + 0x800
        data += bytes(0x1000)
    else:
        table = int(kind[1]) * 0xc8000 + 0x800
        assert len(data) < table, "too much for a " + kind
        data += bytes(table + 0x1800 - len(data))

    _entry(data, table, 0, 255, "SYSTEM")
    for i, image in enumerate(images):
        _entry(data, table, i + 1, PARTITIONS[type(image)], "PART%d" % (i + 1), *places[i])
    return bytes(data)
