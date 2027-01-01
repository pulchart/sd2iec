"""The boot loader takes the firmware from the card."""

import os
import random
import re
import struct
import unittest

from boards import BOARD
from cards import ExfatCard, FatCard
from exfat import Volume
from sd2iec import FIRMWARE, BusError, TestCase, each

BOOT_START, FLASH_SIZE, PAGES = 0x1f000, 0x20000, 0x1f000 // 256
FILE = FIRMWARE % BOARD
LOADER = FILE[:-4] + "-bootloader.hex"
with open(os.path.join(os.path.dirname(__file__), "../../version.mk")) as version:
    VERSION = re.search(r"^BOOTLOADER_VERSION = (\S+)", version.read(), re.M).group(1)
if not os.path.exists(LOADER):          # in dist larsp and evo2 share one
    LOADER = os.path.join(os.path.dirname(FILE), "sd2iec-bootloader-%s-m1284p-%s.hex" %
                          (VERSION, BOARD.split("-")[0].replace("evo2", "larsp")))
OLD, NEW = (2026, 5, 1), (2026, 6, 1)


def crc(data):
    total = 0xffff
    for byte in data:
        byte ^= total & 0xff
        byte = (byte ^ byte << 4) & 0xff
        total = (byte << 8 | total >> 8) ^ byte >> 4 ^ byte << 3
    return total & 0xffff


def read_hex(path, start):
    """Return the data of an Intel hex file that begins at this address, gaps are empty flash."""
    data, base = b"", 0
    with open(path) as f:
        for line in f:
            size, address, kind, *content = struct.unpack_from(">BHB%ds" % (len(line) // 2 - 5), bytes.fromhex(line[1:]))
            if kind == 0:
                assert base + address >= start + len(data) and (data or base + address == start), "wrong address"
                data = data.ljust(base + address - start, b"\xff") + content[0][:size]
            elif kind in (2, 4):
                base = int.from_bytes(content[0][:2]) << (4 if kind == 2 else 16)
    return data


def changed(firmware, number, version=0, devid=None):
    """Return the firmware with other bytes in its unused part and a new footer."""
    data = bytearray(firmware)
    assert data[-32:-8] == b"\xff" * 24, "the firmware leaves no unused bytes"
    data[-32] = number
    data[-8:-2] = (devid or bytes(data[-8:-4])) + struct.pack("<H", version)
    data[-2:] = struct.pack("<H", crc(data[:-2]))
    return bytes(data)


def damaged(firmware):
    """Return another firmware with a wrong CRC."""
    data = bytearray(changed(firmware, 1))
    data[50000] ^= 4
    return bytes(data)


@unittest.skipUnless(os.path.exists(LOADER), "there is no boot loader for " + BOARD)
class Loader(TestCase):
    """Boot loader."""

    MEGABYTES = 8

    @classmethod
    def setUpClass(cls):
        cls.loader = read_hex(LOADER, BOOT_START)
        with open(FILE, "rb") as f:
            cls.firmware = f.read()

    def setUp(self):
        super().setUp()
        self.flash = os.path.join(self.directory, "flash.bin")
        self.program(b"")

    def program(self, firmware):
        """Write firmware and boot loader with a programmer."""
        with open(self.flash, "wb") as f:
            f.write(firmware.ljust(BOOT_START, b"\xff") + self.loader.ljust(FLASH_SIZE - BOOT_START, b"\xff"))

    def put(self, name, data, **options):
        self.card.write(name, data, options.pop("date", OLD), **options)

    def boot(self, wait=15000, **options):
        return self.start(flash=self.flash, wait=wait, **options)

    def assertStarted(self, dev):
        """The firmware works, it cannot read exFAT."""
        self.assertStatus(dev.status(8), 73)

    def assertFlash(self, firmware):
        with open(self.flash, "rb") as f:
            data = f.read()
        self.assertEqual(data[BOOT_START:].rstrip(b"\xff"), self.loader.rstrip(b"\xff"))
        self.assertTrue(data[:BOOT_START] == firmware, "the flash has other data")


class Boot(Loader):
    """Boot loader with an exFAT card."""

    def new_card(self, name, files):
        return ExfatCard(os.path.join(self.directory, name), files, self.MEGABYTES)

    def test_size(self):
        """The boot loader fits into 4 KB."""
        self.assertLessEqual(len(self.loader), FLASH_SIZE - BOOT_START)

    def test_version(self):
        """The last 16 bytes of the flash contain the version of the boot loader."""
        self.assertEqual(self.loader[4080:], b"SD2IEC BOOT " + VERSION.encode().ljust(4, b"\0"))

    @each("in one piece", "in many pieces")
    def test_empty_chip(self, kind):
        """The firmware {} gets into an empty chip and starts, the next start programs nothing."""
        self.start({"FILE": b"\x01\x08data"})
        self.put("Sd2iec firmware with a long name.Bin", self.firmware, fragmented=kind == "in many pieces")
        dev = self.boot()
        self.assertFlash(self.firmware)
        self.assertEqual(dev.pages(), PAGES)
        self.assertStarted(dev)
        dev = self.boot(6000)
        self.assertEqual(dev.pages(), 0)
        self.assertStarted(dev)

    def answer(self, **options):
        """Return the seconds from the start to the first answer."""
        dev = self.start(wait=100, **options)
        for _ in range(60):
            try:
                dev.status(8)
                return dev.seconds()
            except BusError:
                dev.run(100)
        self.fail("no answer")

    def test_delay(self):
        """The firmware starts at most 1.5 seconds later if the file is still on the card."""
        self.start({})
        self.put("fw.bin", self.firmware)
        self.program(self.firmware)
        self.assertLess(self.answer(flash=self.flash) - self.answer(), 1.5)

    def test_update(self):
        """Another firmware replaces the one in the flash, also an older one."""
        other = changed(self.firmware, 1)
        self.start({})
        self.program(self.firmware)
        self.put("new.bin", other)
        self.boot()
        self.assertFlash(other)
        self.start({})
        self.put("old.bin", self.firmware, date=(2020, 1, 1))
        self.boot()
        self.assertFlash(self.firmware)

    def test_newest_file(self):
        """The highest version wins, then the newest date, wherever the files are in the directory."""
        files = [("a.bin", 1, 0, NEW), ("b.bin", 2, 5, OLD), ("c.bin", 3, 5, NEW), ("d.bin", 4, 5, OLD),
                 ("e.bin", 5, 4, NEW)]
        for seed in range(3):
            self.start({"FILE%d" % i: b"x" for i in range(40)})
            for name, number, version, date in random.Random(seed).sample(files, len(files)):
                self.put(name, changed(self.firmware, number, version), date=date)
            dev = self.boot(20000)
            self.assertFlash(changed(self.firmware, 3, 5))
            self.assertEqual(dev.pages(), PAGES)
            self.assertEqual(self.boot().pages(), 0)
            self.program(b"")

    def test_files_that_are_not_for_this_board(self):
        """Files for another board, damaged, too short, not named .bin, deleted or in a directory are left alone."""
        other = changed(self.firmware, 1)
        self.start({})
        self.program(self.firmware)
        self.put("board.bin", changed(self.firmware, 2, devid=b"XXXX"))
        self.put("damaged.bin", damaged(self.firmware))
        self.put("short.bin", other[:-512])
        self.put("long.bin", other + bytes(512))
        self.put("name.bi", other)
        self.put("name.bin.old", other)
        self.put("bin", other)
        self.put("dir.bin/other.bin", other)
        self.put("deleted.bin", other)
        self.card.remove("deleted.bin")
        self.put("empty.bin", b"")
        dev = self.boot()
        self.assertEqual(dev.pages(), 0)
        self.assertFlash(self.firmware)
        self.assertStatus(dev.status(8), 73)
        self.put("good.bin", changed(self.firmware, 3))
        self.boot()
        self.assertFlash(changed(self.firmware, 3))

    def partitions(self, *contents, before=b""):
        """Put a card with these files on its partitions into the device, before is what sector 0 had."""
        images = []
        for files in contents:
            with open(self.new_card("part", files).path, "rb") as f:
                images.append(f.read())
        table = bytearray(before[:446].ljust(512 * 2048, b"\0"))
        for i, image in enumerate(images):
            struct.pack_into("<4xB3xII", table, 446 + 16 * i, 7, 2048 + i * (len(image) // 512), len(image) // 512)
        table[510:512] = b"\x55\xaa"
        self.start({})
        self.power_off()
        with open(self.card.path, "wb") as f:
            f.write(table + b"".join(images))

    @each("first", "second")
    def test_partitions(self, which):
        """The firmware can be on the {} partition of a card."""
        files = [{"FW.BIN": self.firmware}, {"FILE": b"x"}]
        self.partitions(*(files if which == "first" else files[::-1]), before=b"\xeb\x63\x90")
        self.boot()
        self.assertFlash(self.firmware)

    def test_unused_entry(self):
        """A partition that was deleted from the table is left alone."""
        self.partitions({"OLD.BIN": changed(self.firmware, 1)}, {"NEW.BIN": changed(self.firmware, 2)})
        with open(self.card.path, "r+b") as f:
            f.seek(450)
            f.write(b"\0")
        self.boot()
        self.assertFlash(changed(self.firmware, 2))

    def test_code_in_place_of_the_table(self):
        """A card without partitions can have code where others have the partition table."""
        self.start({})
        self.put("fw.bin", self.firmware)
        self.power_off()
        with open(self.card.path, "r+b") as f:
            f.seek(446)
            f.write(random.Random(1).randbytes(32) + b"\xff" * 32 + b"\x55\xaa")
        self.boot()
        self.assertFlash(self.firmware)

    @each("FAT16", "FAT32")
    def test_old_format(self, kind):
        """The rest of an old {} in sector 0 does not hide the partition, nor is its firmware taken."""
        old = FatCard(os.path.join(self.directory, "old"), {"OLD.BIN": changed(self.firmware, 1)},
                      16 if kind == "FAT16" else 40, int(kind[3:]))
        with open(old.path, "rb") as f:
            data = f.read()
        self.partitions({"NEW.BIN": changed(self.firmware, 2)}, before=data)
        self.boot()
        self.assertFlash(changed(self.firmware, 2))
        # without a file in the partition the old one stays what it is, deleted
        self.partitions({"FILE": b"x"}, before=data)
        with open(self.card.path, "r+b") as f:
            f.seek(512)
            f.write(data[512:2048 * 512])
        self.assertEqual(self.boot().pages(), 0)

    def test_no_firmware_at_all(self):
        """An empty chip waits for a card with a firmware."""
        self.start({})
        self.put("fw.bin", self.firmware)
        dev = self.boot(3000, card_present=False)
        self.assertEqual(dev.pages(), 0)
        dev.insert_card(True)
        dev.run(15000)
        self.assertFlash(self.firmware)
        self.assertStatus(dev.status(8), 73)

    @each("no card", "a card without a file system", "a card that cannot be read")
    def test_start_without(self, kind):
        """The firmware in the flash starts with {}."""
        self.start({})
        self.program(self.firmware)
        options = {}
        if kind == "no card":
            options["card_present"] = False
        elif kind == "a card without a file system":
            with open(self.card.path, "r+b") as f:
                f.write(os.urandom(1 << 20))
        else:
            options["fail"] = (1000, 0)
        dev = self.boot(6000, **options)
        self.assertEqual(dev.pages(), 0)
        self.assertTrue(dev.directory if kind == "no card" else dev.status(8))

    def test_power_loss(self):
        """After a power loss at any time the next start finishes the update."""
        new = changed(self.firmware, 1)
        self.start({})
        self.put("new.bin", new)
        for wait in [*range(500, 6500, 500), *range(6500, 7000, 25)]:
            self.program(self.firmware)
            self.boot(wait)
            self.power_off()
            with open(self.flash, "rb") as f:
                start = f.read(2)
                f.seek(0)
                complete = f.read(BOOT_START) in (self.firmware, new)
            self.assertTrue(complete or start == b"\xff\xff", "a broken firmware would start")
            self.boot()
            self.assertFlash(new)

    @each(2, 128, 254)
    def test_partial_first_page(self, size):
        """After a power loss with {} bytes of page 0 written the next start programs it again."""
        self.start({})
        self.put("fw.bin", self.firmware)
        self.program(self.firmware[:size] + b"\xff" * (256 - size) + self.firmware[256:])
        self.boot()
        self.assertFlash(self.firmware)
        self.assertStatus(self.device.status(8), 73)

    @each("0", "1", "300", "495")
    def test_bad_page(self, page):
        """The loader programs everything again if page {} is wrong, until it is right."""
        self.start({})
        self.put("fw.bin", self.firmware)
        dev = self.boot(0)
        dev.bad_page(int(page), 2)
        dev.run(25000)
        self.assertFlash(self.firmware)
        self.assertGreater(dev.pages(), 2 * PAGES)
        self.assertStatus(dev.status(8), 73)

    @each("100", "300", "500", "700")
    def test_read_error(self, reads):
        """A read error after {} reads of the card, only from 300 to 500 the flash is half done and it tries again."""
        new = changed(self.firmware, 1)
        self.start({})
        self.program(self.firmware)
        self.put("new.bin", new)
        self.boot(25000, fail=(3, int(reads)))
        self.power_off()
        with open(self.flash, "rb") as f:
            data = f.read(BOOT_START)
        self.assertTrue(data == new or (data == self.firmware and reads == "100"))

    def test_directory_that_is_a_loop(self):
        """A damaged root directory that never ends, with a damaged firmware, does not stop the start."""
        self.start({"FILE%d" % i: b"" for i in range(40)})
        self.put("bad.bin", damaged(self.firmware))
        self.program(self.firmware)
        with Volume(self.card.path) as volume:
            chain = volume._chain(volume.root)
            volume._put(volume.fat * 512 + chain[-1] * 4, struct.pack("<I", chain[0]))
            for entry, place in volume._entries(type("All", (), {"cluster": chain[-1], "contiguous": True,
                                                                 "size": volume.cluster_size})):
                if entry[0] == 0:
                    volume._put(place, b"\x05" + bytes(31))
        dev = self.boot(40000)
        self.assertEqual(dev.pages(), 0)
        self.assertFlash(self.firmware)
        dev.status(8)


class BootFat16(Boot):
    """Boot loader with a FAT16 card."""

    FAT = 16

    def new_card(self, name, files):
        return FatCard(os.path.join(self.directory, name), files, self.MEGABYTES, self.FAT)

    def assertStarted(self, dev):
        self.assertEqual(dev.load(8, "FILE"), b"\x01\x08data")

    test_directory_that_is_a_loop = None        # the root directory has a fixed place


class BootFat32(BootFat16):
    """Boot loader with a FAT32 card."""

    FAT = 32
    MEGABYTES = 40

    def test_directory_that_is_a_loop(self):
        """A damaged root directory that never ends, with a damaged firmware, does not stop the start."""
        self.card = self.new_card("card", {"BAD.BIN": damaged(self.firmware),
                                            **{"FILE%d.TXT" % i: b"" for i in range(14)}})
        self.program(self.firmware)
        with open(self.card.path, "r+b") as f:
            boot = f.read(512)
            reserved, root = struct.unpack_from("<H", boot, 14)[0], struct.unpack_from("<I", boot, 44)[0]
            f.seek(reserved * 512 + 4 * root)
            f.write(struct.pack("<I", root))
        dev = self.boot(90000)              # most of it is the firmware, it reads the loop too
        self.assertEqual(dev.pages(), 0)
        self.assertFlash(self.firmware)
        dev.status(8)


class BootFatCards(Loader):
    """Boot loader with other FAT cards."""

    @each("FAT16-1-2-8", "FAT16-64-2-300", "FAT16-128-1-300", "FAT32-1-1-40", "FAT32-8-2-600", "FAT32-64-2-2200")
    def test_cards(self, kind):
        """Cards of several sizes, the numbers are sectors in a cluster, FATs and MB: {}."""
        fat, sectors, fats, megabytes = (int(number) for number in kind[3:].split("-"))
        self.card = FatCard(os.path.join(self.directory, "card"), {"FILE%d" % i: b"x" for i in range(40)},
                            megabytes, fat, sectors, fats)
        self.put("a.bin", changed(self.firmware, 1), fragmented=sectors == 1)
        self.put("b.bin", changed(self.firmware, 2), date=NEW)
        self.boot(20000)
        self.assertFlash(changed(self.firmware, 2))

    def test_pieces(self):
        """The file in many pieces of the other tests really is in many pieces."""
        self.card = FatCard(os.path.join(self.directory, "card"), {}, 8)
        self.put("a.bin", self.firmware, fragmented=True)
        self.assertGreater(self.card.pieces("a.bin"), 200)

    def test_high_cluster(self):
        """In FAT16 the upper half of the cluster number in a directory entry means nothing."""
        self.card = FatCard(os.path.join(self.directory, "card"), {"FW.BIN": self.firmware}, 8)
        with open(self.card.path, "r+b") as f:
            data = f.read(1 << 20)
            f.seek(data.index(b"FW      BIN") + 20)
            f.write(b"\x01\x02")
        self.boot()
        self.assertFlash(self.firmware)

    def patch(self, place, data):
        with open(self.card.path, "r+b") as f:
            f.seek(place)
            f.write(data)

    def image(self):
        with open(self.card.path, "rb") as f:
            return f.read()

    def test_fat12(self):
        """A card with FAT12 is left alone, also if its FAT looks like FAT16."""
        self.card = FatCard(os.path.join(self.directory, "card"), {"FW.BIN": changed(self.firmware, 1)}, 8)
        self.patch(19, struct.pack("<H", 4200))         # the number of sectors, fewer than 4085 clusters
        self.program(self.firmware)
        dev = self.boot(6000)
        self.assertEqual(dev.pages(), 0)
        self.assertStatus(dev.status(8), 73)

    def test_fat32_numbers(self):
        """A file in FAT32 behind cluster 65535, the upper 4 bits of its FAT entries mean nothing."""
        self.card = FatCard(os.path.join(self.directory, "card"), {"FILLER": bytes(34 << 20)}, 40, 32)
        self.put("fw.bin", self.firmware)
        data = self.image()
        entry = data.index(b"FW      BIN")
        cluster = struct.unpack_from("<H", data, entry + 20)[0] << 16 | struct.unpack_from("<H", data, entry + 26)[0]
        self.assertGreater(cluster, 0xffff)
        place = struct.unpack_from("<H", data, 14)[0] * 512 + 4 * cluster
        chain = struct.unpack_from("<%dI" % (len(self.firmware) // 512), data, place)
        self.patch(place, struct.pack("<%dI" % len(chain), *(number | 0xa0000000 for number in chain)))
        self.boot()
        self.assertFlash(self.firmware)

    @each("deleted", "a directory", "a volume label")
    def test_entry(self, kind):
        """A directory entry that is {} is no firmware, even if everything else is right."""
        self.card = FatCard(os.path.join(self.directory, "card"), {"FW.BIN": changed(self.firmware, 1)}, 8)
        entry = self.image().index(b"FW      BIN")
        if kind == "deleted":
            self.patch(entry, b"\xe5")
        else:
            self.patch(entry + 11, b"\x10" if kind == "a directory" else b"\x08")
        self.program(self.firmware)
        self.assertEqual(self.boot().pages(), 0)

    def test_many_files(self):
        """All of many files are compared, each is newer than the one before."""
        self.card = FatCard(os.path.join(self.directory, "card"), {}, 8)
        for i in range(40):
            self.put("fw%d.bin" % i, changed(self.firmware, i), date=(2000 + i, 5, 1))
        self.boot(90000)
        self.assertFlash(changed(self.firmware, 39))

    def test_exfat_numbers(self):
        """A file in exFAT behind cluster 2^28."""
        high = 1 << 28
        self.card = ExfatCard(os.path.join(self.directory, "card"), {}, 8)
        self.put("fw.bin", self.firmware, fragmented=True)
        with Volume(self.card.path) as volume:
            item = volume.find("fw.bin")
            chain = volume._chain(item)
            fat, heap, root = volume.fat * 512, volume._place(2), volume._chain(volume.root)
            moved = (volume.clusters + high + 1000) * 512 + heap + 512 & -512      # a new FAT behind the clusters
            for cluster, after in zip(root, root[1:] + [0xffffffff]):
                volume._put(moved + 4 * cluster, struct.pack("<I", after))
            for cluster, after in zip(chain, chain[1:] + [0xffffffff - high]):
                volume._put(moved + 4 * (cluster + high), struct.pack("<I", after + high))
                volume._put(volume._place(cluster + high), volume._get(volume._place(cluster), 512))
            struct.pack_into("<I", item.entries[1], 20, chain[0] + high)
            volume.update(item)
            volume._put(80, struct.pack("<I", moved // 512))
            volume._put(92, struct.pack("<I", volume.clusters + high))
        self.boot()
        self.assertFlash(self.firmware)
