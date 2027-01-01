"""Read and write an exFAT card without the file system code of the firmware."""

import struct

END = 0xffffffff


class Entry:
    """A file or a directory: its entries and where they are on the card."""

    def __init__(self, entries, places):
        self.entries = entries
        self.places = places
        count = entries[1][3]
        units = b"".join(bytes(entry[2:]) for entry in entries[2:] if entry[0] == 0xc1)
        self.name = units[:2 * count].decode("utf-16le")
        self.attributes, = struct.unpack_from("<H", entries[0], 4)
        self.modified, = struct.unpack_from("<I", entries[0], 12)
        self.contiguous = bool(entries[1][1] & 2)
        self.valid, self.cluster, self.size = struct.unpack_from("<Q4xIQ", entries[1], 8)

    @property
    def is_directory(self):
        return bool(self.attributes & 0x10)


class Root:
    """The root directory has no entry, its clusters are a chain in the FAT."""

    contiguous, size = False, None

    def __init__(self, cluster):
        self.cluster = cluster


def checksum(entries):
    total = 0
    for i, byte in enumerate(b"".join(bytes(entry) for entry in entries)):
        if i not in (2, 3):
            total = ((total << 15 | total >> 1) + byte) & 0xffff
    return total


def name_hash(name):
    total = 0
    for byte in name.upper().encode("utf-16le"):
        total = ((total << 15 | total >> 1) + byte) & 0xffff
    return total


class Volume:
    """A volume in an image file. Changes are written at once."""

    def __init__(self, path, start=0):
        self.file = open(path, "r+b")
        self.start = start
        boot = self._get(0, 512)
        assert boot[3:11] == b"EXFAT   ", "no exFAT volume"
        self.fat, _, self.heap, self.clusters, root = struct.unpack_from("<IIIII", boot, 80)
        assert boot[108] == 9, "the sectors do not have 512 bytes"
        self.cluster_size = 512 << boot[109]
        self.root = Root(root)
        for entry, _ in self._entries(self.root):
            if entry[0] == 0x81:
                self.bitmap = struct.unpack_from("<I", entry, 20)[0]
        self.next = 2

    def close(self):
        self.file.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _get(self, position, size):
        self.file.seek(self.start + position)
        return self.file.read(size)

    def _put(self, position, data):
        self.file.seek(self.start + position)
        self.file.write(data)

    def _place(self, cluster):
        return self.heap * 512 + (cluster - 2) * self.cluster_size

    def _chain(self, item):
        if item.contiguous:
            return list(range(item.cluster, item.cluster + -(-item.size // self.cluster_size)))
        chain, cluster = [], item.cluster
        while 2 <= cluster < self.clusters + 2:
            assert cluster not in chain, "the chain has a loop"
            chain.append(cluster)
            cluster, = struct.unpack("<I", self._get(self.fat * 512 + cluster * 4, 4))
        return chain

    # directories

    def _entries(self, directory):
        """Yield each entry and its place."""
        for cluster in self._chain(directory):
            data = self._get(self._place(cluster), self.cluster_size)
            for i in range(0, self.cluster_size, 32):
                yield bytearray(data[i:i + 32]), self._place(cluster) + i

    def files(self, directory=None, strict=True):
        """Yield the files and directories of a directory, fail on a damaged one or mark it."""
        source = self._entries(directory or self.root)
        for first, place in source:
            if first[0] == 0:
                return
            if first[0] != 0x85:
                continue
            entries, places = [first], [place]
            for _ in range(first[1]):
                entry, place = next(source)
                entries.append(entry)
                places.append(place)
            item = Entry(entries, places)
            item.damaged = struct.unpack_from("<H", first, 2)[0] != checksum(entries)
            assert not (strict and item.damaged), "wrong checksum"
            yield item

    def find(self, name, strict=True):
        """Return a file or a directory by its path, None if there is none."""
        item = None
        for part in name.split("/"):
            for item in self.files(item, strict):
                if item.name.upper() == part.upper():
                    break
            else:
                return None
        return item

    def update(self, item):
        """Write the entries of an item again."""
        struct.pack_into("<H", item.entries[0], 2, checksum(item.entries))
        for entry, place in zip(item.entries, item.places):
            self._put(place, entry)

    # clusters

    def _bitmap(self):
        return bytearray(self._get(self._place(self.bitmap), (self.clusters + 7) // 8))

    def _mark(self, clusters, used):
        bits = self._bitmap()
        for cluster in clusters:
            bit = cluster - 2
            assert bool(bits[bit // 8] >> bit % 8 & 1) != used, "the bitmap is wrong"
            bits[bit // 8] ^= 1 << bit % 8
        self._put(self._place(self.bitmap), bits)

    def _allocate(self, count, gap=0):
        """Return free clusters, with a free one after each if a gap is wanted."""
        bits, found, cluster = self._bitmap(), [], self.next
        while len(found) < count:
            assert cluster < self.clusters + 2, "the card is full"
            if not bits[(cluster - 2) // 8] >> (cluster - 2) % 8 & 1:
                found.append(cluster)
                cluster += gap
            elif found and not gap:
                found = []                              # one piece is enough for a test
            cluster += 1
        self._mark(found, True)
        if not gap:
            self.next = cluster
        return found

    def _link(self, clusters):
        for cluster, after in zip(clusters, clusters[1:] + [END]):
            self._put(self.fat * 512 + cluster * 4, struct.pack("<I", after))

    # files

    def remove(self, name):
        item = self.find(name)
        if item.size:
            self._mark(self._chain(item), False)
        for entry, place in zip(item.entries, item.places):
            entry[0] &= 0x7f
            self._put(place, entry)

    def _slot(self, directory, count):
        """Return the places of free entries, stretch the directory if it is full."""
        places = []
        for entry, place in self._entries(directory):
            places = places + [place] if entry[0] < 0x80 else []
            if len(places) == count:
                return places
        cluster, = self._allocate(1)
        self._put(self._place(cluster), bytes(self.cluster_size))
        chain = self._chain(directory)
        self._link(chain + [cluster])
        if directory is not self.root:
            directory.contiguous = False
            directory.size += self.cluster_size
            directory.entries[1][1] = 1
            struct.pack_into("<Q", directory.entries[1], 8, directory.size)
            struct.pack_into("<Q", directory.entries[1], 24, directory.size)
            self.update(directory)
        return self._slot(directory, count)

    def create(self, name, data, time, fragmented=False):
        """Create a file, or a directory if data is None. The time is the one of FAT."""
        path, _, last = name.rpartition("/")
        size = self.cluster_size if data is None else len(data)
        clusters = self._allocate(-(-size // self.cluster_size), fragmented) if size else []
        for i, cluster in enumerate(clusters):
            part = (data or b"")[i * self.cluster_size:(i + 1) * self.cluster_size]
            self._put(self._place(cluster), part.ljust(self.cluster_size, b"\0"))
        if fragmented:
            self._link(clusters)
        units = last.encode("utf-16le")
        file = bytearray(32)
        struct.pack_into("<BBHHHIII", file, 0, 0x85, 0, 0, 0x10 if data is None else 0x20, 0,
                         time, time, time)
        stream = bytearray(32)
        struct.pack_into("<BBxBHxxQ4xIQ", stream, 0, 0xc0, 3 if clusters and not fragmented else 1,
                         len(units) // 2, name_hash(last), size, clusters[0] if clusters else 0, size)
        entries = [file, stream]
        for i in range(0, len(units), 30):
            entries.append(bytearray(b"\xc1\0" + units[i:i + 30].ljust(30, b"\0")))
        file[1] = len(entries) - 1
        places = self._slot(self.find(path) if path else self.root, len(entries))
        self.update(Entry(entries, places))
