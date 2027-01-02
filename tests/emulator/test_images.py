"""Disk images of all formats and GEOS files."""

import random

from boards import needs
from images import D64, D67, D71, D80, D81, D82, DNP, FORMATS
from sd2iec import TestCase, each

DATA = b"\x01\x08" + random.Random(1).randbytes(9000)
SHORT = b"\x01\x08" + random.Random(2).randbytes(700)


class Formats(TestCase):
    """Every disk image format."""

    def enter(self, kind):
        """Mount an empty image and format it."""
        self.name = "DISK." + kind.__name__
        self.dev = self.start({self.name: kind()})
        self.assertStatus(self.dev.command(8, "CD:" + self.name), 0)
        self.assertStatus(self.dev.command(8, "N:NAME,ID"), 0)

    def image(self, kind):
        image = self.card.image(self.name, kind)
        image.check()
        return image

    @each(*FORMATS)
    def test_files(self, kind):
        """Format a {}, save, load and scratch files in it."""
        self.enter(kind)
        self.assertEqual(self.dev.directory(8), ("NAME", {}))
        self.assertStatus(self.dev.save(8, "ONE", DATA), 0)
        self.assertStatus(self.dev.save(8, "TWO", SHORT), 0)
        image = self.image(kind)
        self.assertEqual(image.file("ONE"), DATA)
        self.assertEqual(image.file("TWO"), SHORT)
        self.assertEqual(self.dev.load(8, "ONE"), DATA)
        self.assertStatus(self.dev.command(8, "S:ONE"), 1)
        self.assertEqual(list(self.image(kind).files()), ["TWO"])
        self.assertEqual(self.dev.load(8, "TWO"), SHORT)

    @each((D80, [(38, 3), (39, 1)], [1, 51, 78]),
          (D82, [(38, 3), (38, 6), (38, 9), (39, 1)], [1, 51, 101, 151, 155]))
    def test_bam_chain(self, kind, links, tracks):
        """N writes the links and track ranges of the BAM sectors of a {}."""
        self.enter(kind)
        image = self.image(kind)
        self.assertEqual(image.sector(39, 0)[:4], bytes([38, 0, 0x43, 0]))
        here = 38, 0
        for link, first, last in zip(links, tracks, tracks[1:]):
            self.assertEqual(image.sector(*here)[:6], bytes([*link, 0x43, 0, first, last]))
            here = link
        self.assertEqual(image.sector(39, 1)[:2], bytes([0, 0xff]))

    @each(*FORMATS)
    def test_format_without_an_id(self, kind):
        """N with only a name clears a {}."""
        self.enter(kind)
        self.assertStatus(self.dev.save(8, "ONE", DATA), 0)
        for command in "N:EMPTY,", "N:EMPTY":
            self.assertStatus(self.dev.command(8, command), 0)
            self.assertEqual(self.dev.directory(8), ("EMPTY", {}))
        self.assertEqual(list(self.image(kind).files()), [])

    @each(*FORMATS)
    def test_full(self, kind):
        """A full {} gives 72, the files in it stay intact."""
        self.enter(kind)
        image = self.image(kind)
        image.fill("FIRST", leave=20)
        first = image.file("FIRST")
        self.card.write(self.name, image)
        dev = self.start()
        self.assertStatus(dev.command(8, "CD:" + self.name), 0)
        status = dev.save(8, "BIG", DATA)
        self.assertStatus(status, 72)
        self.assertEqual(self.card.image(self.name, kind).file("FIRST"), first)
        self.assertStatus(dev.command(8, "V"), 0)
        self.assertStatus(dev.save(8, "SMALL", SHORT), 0)
        image = self.image(kind)
        self.assertEqual(image.file("FIRST"), first)
        self.assertEqual(image.file("SMALL"), SHORT)

    @each(*FORMATS)
    def test_nothing_free(self, kind):
        """SAVE to a {} without a free sector gives 72."""
        self.enter(kind)
        image = self.image(kind)
        image.fill("FIRST", leave=0)
        first = image.file("FIRST")
        self.card.write(self.name, image)
        dev = self.start()
        self.assertStatus(dev.command(8, "CD:" + self.name), 0)
        self.assertStatus(dev.save(8, "MORE", SHORT), 72)
        self.assertEqual(self.card.image(self.name, kind).file("FIRST"), first)

    @each(*FORMATS)
    def test_many_files(self, kind):
        """Save 20 files in a {}, the directory needs more than one sector."""
        self.enter(kind)
        names = ["FILE%d" % i for i in range(20)]
        for name in names:
            self.assertStatus(self.dev.save(8, name, name.encode()), 0)
        self.assertEqual(list(self.dev.directory(8)[1]), names)
        image = self.image(kind)
        for name in names:
            self.assertEqual(image.file(name), name.encode())

    @each(*FORMATS)
    def test_validate(self, kind):
        """V repairs the damaged BAM of a {}."""
        self.enter(kind)
        self.assertStatus(self.dev.save(8, "ONE", DATA), 0)
        good = self.image(kind)
        broken = self.card.image(self.name, kind)
        for track in 1, 2, 3:
            broken.bam(track)[1][:] = bytes(len(broken.bam(track)[1]))
        self.card.write(self.name, broken)
        dev = self.start()
        self.assertStatus(dev.command(8, "CD:" + self.name), 0)
        self.assertStatus(dev.command(8, "V"), 0)
        self.assertEqual(self.image(kind).data, good.data)

    @each(*FORMATS)
    def test_blocks(self, kind):
        """Read and write a sector of a {} with U1 and U2."""
        self.enter(kind)
        dev = self.dev
        track, sector = kind.HEADER
        dev.open(8, 2, "#")
        self.assertStatus(dev.command(8, "U1:2 0 %d %d" % (track, sector)), 0)
        self.assertEqual(dev.read(8, 2, 256), bytes(self.image(kind).sector(track, sector)))
        self.assertStatus(dev.command(8, "B-P:2 0"), 0)
        block = random.Random(4).randbytes(256)
        dev.write(8, 2, block)
        self.assertStatus(dev.command(8, "U2:2 0 2 3"), 0)
        self.assertEqual(bytes(self.card.image(self.name, kind).sector(2, 3)), block)
        self.assertStatus(dev.command(8, "U1:2 0 200 0"), 66)

    def test_boot_sector(self):
        """Outside an image U1 and U2 use bootsect.128 of the current directory as track 1, sector 0."""
        sectors = {"": b"R", "SUB/": b"S", "SUB/DEEP/": b"D"}
        dev = self.start({name + "bootsect.128": data * 256 for name, data in sectors.items()})
        dev.open(8, 2, "#")
        for command, data in ("CD//", b"R"), ("CD:SUB", b"S"), ("CD:DEEP", b"D"), ("CD:_", b"S"):
            self.assertStatus(dev.command(8, command), 0)
            self.assertStatus(dev.command(8, "U1:2 0 1 0"), 0)
            self.assertEqual(dev.read(8, 2, 256), data * 256)
        self.assertStatus(dev.command(8, "B-P:2 0"), 0)
        dev.write(8, 2, b"N" * 256)
        self.assertStatus(dev.command(8, "U2:2 0 1 0"), 0)
        self.assertEqual(self.card.read("SUB/bootsect.128"), b"N" * 256)
        self.assertEqual(self.card.read("bootsect.128"), b"R" * 256)

    @each((D64, 0xa2), (D67, 0xa2), (D71, 0xa2), (D80, 0x18), (D81, 0x16), (D82, 0x18))
    def test_create(self, kind, position):
        """N creates a new {} on the card."""
        dev = self.start({})
        name = "NEW." + kind.__name__
        self.assertStatus(dev.command(8, "N:%s,XY" % name), 0)
        image = self.card.image(name, kind)
        image.check()
        self.assertEqual(image.sector(*kind.HEADER)[position:position + 2], b"XY")
        self.assertStatus(dev.command(8, "CD:" + name), 0)
        self.assertEqual(dev.directory(8), ("NEW", {}))

    def test_create_dnp(self):
        """N:NAME.DNP,003 creates a DNP with 3 tracks, it has to be formatted."""
        dev = self.start({})
        self.assertStatus(dev.command(8, "N:NEW.DNP,003"), 0)
        self.assertStatus(dev.command(8, "N:NEW.DNP,003"), 63)
        self.assertStatus(dev.command(8, "CD:NEW.DNP"), 0)
        self.assertStatus(dev.command(8, "N:NATIVE,ID"), 0)
        self.card.image("NEW.DNP", DNP).check()

    def test_dnp_directories(self):
        """Subdirectories in a DNP."""
        self.enter(DNP)
        dev = self.dev
        self.assertStatus(dev.command(8, "MD:SUB"), 0)
        self.assertStatus(dev.command(8, "CD:SUB"), 0)
        self.assertStatus(dev.save(8, "INSIDE", SHORT), 0)
        self.assertEqual(dev.directory(8)[1], {"INSIDE": "PRG"})
        self.assertStatus(dev.command(8, "CD:_"), 0)
        self.assertEqual(dev.directory(8)[1], {"SUB": "DIR"})
        self.assertStatus(dev.command(8, "V"), 0)
        self.assertStatus(dev.command(8, "CD:SUB"), 0)
        self.assertEqual(dev.load(8, "INSIDE"), SHORT)

    def test_dnp_one_track(self):
        """Fill the smallest DNP, it has only one track."""
        dev = self.start({})
        self.assertStatus(dev.command(8, "N:NEW.DNP,001"), 0)
        self.assertStatus(dev.command(8, "CD:NEW.DNP"), 0)
        self.assertStatus(dev.command(8, "N:SMALL,ID"), 0)
        self.assertStatus(dev.save(8, "ONE", SHORT), 0)
        self.assertStatus(dev.save(8, "BIG", b"\x01\x08" + bytes(70000)), 72)
        self.assertStatus(dev.save(8, "MORE", SHORT), 72)
        self.assertEqual(dev.load(8, "ONE"), SHORT)

    def test_dnp_last_track(self):
        """Save a file when only the last track of a DNP is free."""
        self.enter(DNP)
        image = self.image(DNP)
        image.fill("FIRST", leave=20)
        self.card.write(self.name, image)
        dev = self.start()
        dev.command(8, "CD:" + self.name)
        self.assertStatus(dev.save(8, "SMALL", SHORT), 0)
        self.assertEqual(list(self.image(DNP).files()), ["FIRST", "SMALL"])

    @each((D64, "1541", 0xe5c4), (D71, "1571", 0xe5c4), (D81, "1581", 0xa6e7))
    def test_identity(self, kind, drive, address):
        """M-R answers like the drive of a {}."""
        self.enter(kind)
        self.dev.write(8, 15, b"M-R" + address.to_bytes(2, "little") + b"\x04")
        answer = self.dev.read(8, 15)
        self.assertEqual(bytes(c & 0x7f for c in answer[:4]).decode(), drive)

    @each(D64, D71, D81, DNP)
    def test_locked(self, kind):
        """EL:$ protects a {} from writing, EU:$ ends it."""
        self.enter(kind)
        self.assertStatus(self.dev.save(8, "ONE", SHORT), 0)
        self.dev.command(8, "EL:$")
        self.assertStatus(self.dev.save(8, "TWO", SHORT), 26)
        self.assertStatus(self.dev.command(8, "S:ONE"), 26)
        self.dev.command(8, "EU:$")
        self.assertStatus(self.dev.save(8, "TWO", SHORT), 0)
        self.assertEqual(set(self.image(kind).files()), {"ONE", "TWO"})

    @each(*FORMATS)
    def test_change_an_open_file(self, kind):
        """S, @ and ,A leave a file alone that is being written in a {}, the other files are complete."""
        self.enter(kind)
        dev = self.dev
        self.assertStatus(dev.save(8, "ONE", SHORT), 0)
        dev.open(8, 2, "ONE,P,A")
        dev.open(8, 3, "NEW,P,W")
        for channel in 2, 3:
            dev.write(8, channel, DATA[:600])
        for name in "ONE", "NEW":
            self.assertStatus(dev.command(8, "S:" + name), 60)
            dev.open(8, 4, name + ",P,A")
            self.assertStatus(dev.status(8), 60)
            dev.close(8, 4)
            self.assertStatus(dev.save(8, "@:" + name, SHORT), 60)
        # M only reads in an image
        dev.open(8, 4, "ONE,P,M")
        self.assertStatus(dev.status(8), 0)
        dev.close(8, 4)
        self.assertStatus(dev.save(8, "THIRD", DATA[:900]), 0)
        for channel in 2, 3:
            dev.write(8, channel, DATA[600:1200])
            dev.close(8, channel)
            self.assertStatus(dev.status(8), 0)
        self.assertEqual(dev.load(8, "ONE"), SHORT + DATA[:1200])
        self.assertEqual(dev.load(8, "NEW"), DATA[:1200])
        self.assertEqual(dev.load(8, "THIRD"), DATA[:900])
        self.assertStatus(dev.command(8, "S:NEW"), 1)
        self.assertEqual(set(self.image(kind).files()), {"ONE", "THIRD"})

    @each(*FORMATS)
    def test_format_with_an_open_file(self, kind):
        """N of a {} closes the open files first, the new disk has only what is saved later."""
        self.enter(kind)
        dev = self.dev
        dev.open(8, 2, "NEW,P,W")
        dev.write(8, 2, DATA[:600])
        self.assertStatus(dev.command(8, "N:EMPTY"), 0)
        self.assertStatus(dev.save(8, "THIRD", DATA[:900]), 0)
        self.assertFalse(dev.try_write(8, 2, DATA[:600]))
        dev.close(8, 2)
        self.assertEqual(dev.load(8, "THIRD"), DATA[:900])
        self.assertEqual(list(self.image(kind).files()), ["THIRD"])


class Create(TestCase):
    """Create disk images on the card with N."""

    def test_default_extension(self):
        """N:NAME,ID creates a D64, a second one gives 63 and keeps the first."""
        dev = self.start({})
        self.assertStatus(dev.command(8, "N:NEW,ID"), 0)
        self.assertEqual(self.card.listing(), ["NEW.D64"])
        self.assertStatus(dev.command(8, "CD:NEW.D64"), 0)
        self.assertStatus(dev.save(8, "ONE", SHORT), 0)
        self.assertStatus(dev.command(8, "CD_"), 0)
        self.assertStatus(dev.command(8, "N:NEW,ID"), 63)
        image = self.card.image("NEW.D64")
        image.check()
        self.assertEqual(image.file("ONE"), SHORT)

    def test_d41(self):
        """The extension D41 is a D64."""
        dev = self.start({})
        self.assertStatus(dev.command(8, "N:NEW.D41,ID"), 0)
        self.assertEqual(self.card.listing(), ["NEW.D41"])
        self.card.image("NEW.D41").check()

    @each("NEW.D64", "NEW.D64,A", "NEW.D64,ABC", "NEW.DNP", "NEW.DNP,99", "NEW.DNP,000", "NEW.DNP,256", "NEW.DNP,1A0")
    def test_wrong_id(self, name):
        """N:{} gives 30 and creates nothing."""
        dev = self.start({})
        self.assertStatus(dev.command(8, "N:" + name), 30)
        self.assertEqual(self.card.names(), [])

    def test_dnp_most_tracks(self):
        """A DNP has up to 255 tracks of 64 KB."""
        dev = self.start({})
        self.assertStatus(dev.command(8, "N:NEW.DNP,255"), 0)
        self.assertEqual(len(self.card.read("NEW.DNP")), 255 * 65536)

    @each("OLD.D64", "OLD.D64,ID")
    def test_existing(self, name):
        """N:{} formats an image that exists, the size stays."""
        disk = D64("GAMES")
        disk.add("ONE", SHORT)
        dev = self.start({"OLD.D64": disk})
        self.assertStatus(dev.command(8, "N:" + name), 0)
        image = self.card.image("OLD.D64")
        image.check()
        self.assertEqual(dict(image.files()), {})
        self.assertStatus(dev.command(8, "CD:OLD.D64"), 0)
        self.assertEqual(dev.directory(8), ("OLD", {}))

    def test_path(self):
        """N//SUB:NEW.D64,XX creates the image in the directory."""
        dev = self.start({"SUB/ONE": DATA})
        self.assertStatus(dev.command(8, "N//SUB:NEW.D64,XX"), 0)
        self.assertEqual(sorted(self.card.listing()), ["SUB", "SUB/NEW.D64", "SUB/ONE"])
        self.card.image("SUB/NEW.D64").check()

    def test_card_full(self):
        """Without room for the image N gives 72 and leaves no file."""
        self.start({})
        self.card.fill(leave=100)
        dev = self.start()
        self.assertStatus(dev.command(8, "N:NEW.D81,ID"), 72)
        self.assertEqual(self.card.names(), ["FILLER"])
        self.card.check()

    def test_card_full_big_clusters(self):
        """The room for the image is checked with clusters of 64 KB too, a full card gives 72."""
        self.start({})
        self.power_off()
        self.card._run("mkfs.fat", "-F12", "-s128", "-n", "CARD", self.card.path)
        self.card.fill(leave=4)
        dev = self.start()
        self.assertStatus(dev.command(8, "N:NEW.D81,ID"), 72)
        self.assertEqual(self.card.names(), ["FILLER"])
        self.assertStatus(dev.command(8, "N:NEW.D64,ID"), 0)
        self.card.image("NEW.D64").check()

    @needs("XE5")
    @each(0, 1, 2, 3, 4, 5)
    def test_mode(self, mode):
        """In XE{} N names the image, only XE5 takes names FAT can't store."""
        dev = self.start({})
        self.assertStatus(dev.command(8, "XE%d" % mode), 3)
        self.assertStatus(dev.command(8, "N:NEW,ID"), 0)
        self.assertStatus(dev.command(8, "N:A<B.D64,ID"), 0 if mode == 5 else 33)
        names = ["A{3C}B.D64", "NEW.D64"] if mode == 5 else ["NEW.D64"]
        self.assertEqual(sorted(self.card.listing()), names)


class Images(TestCase):
    """Disk images."""

    def test_format_and_save(self):
        """Create a D64 with N and save a file in it."""
        dev = self.start({})
        self.assertStatus(dev.command(8, "N:DISK.D64,AB"), 0)
        self.assertStatus(dev.command(8, "CD:DISK.D64"), 0)
        self.assertStatus(dev.save(8, "FILE", DATA), 0)
        self.assertEqual(dev.load(8, "FILE"), DATA)
        image = self.card.image("DISK.D64")
        image.check()
        self.assertEqual(image.file("FILE"), DATA)

    def test_read_and_scratch(self):
        """List, load and scratch files of a D64."""
        disk = D64("GAMES")
        disk.add("ONE", DATA)
        disk.add("TWO", SHORT)
        dev = self.start({"DISK.D64": disk})
        dev.command(8, "CD:DISK.D64")
        self.assertEqual(dev.directory(8), ("GAMES", {"ONE": "PRG", "TWO": "PRG"}))
        self.assertEqual(dev.load(8, "TWO"), SHORT)
        self.assertStatus(dev.command(8, "S:ONE"), 1)
        image = self.card.image("DISK.D64")
        image.check()
        self.assertEqual(list(image.files()), ["TWO"])

    def test_long_names(self):
        """A new name with more than 16 letters is cut, the rest of the entry stays."""
        letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ" * 4
        for size in 17, 24, 100:
            disk = D64()
            disk.add("ONE", SHORT)
            with self.subTest(size):
                dev = self.start({"DISK.D64": disk})
                dev.command(8, "CD:DISK.D64")
                before = self.card.image("DISK.D64").sector(18, 1)[:32]
                self.assertStatus(dev.command(8, "R:%s=ONE" % letters[:size]), 0)
                after = self.card.image("DISK.D64").sector(18, 1)[:32]
                self.assertEqual(bytes(after), bytes(before[:5]) + letters[:16].encode() + bytes(before[21:]))

    def test_long_directory_name(self):
        """MD in a DNP with a name of more than 16 letters does the same as with the first 16."""
        letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ" * 3
        images = []
        for size in 16, 17, 24, 70:
            dev = self.start({})
            self.assertStatus(dev.command(8, "N:DISK.DNP,003"), 0)
            self.assertStatus(dev.command(8, "CD:DISK.DNP"), 0)
            self.assertStatus(dev.command(8, "N:NAME,AB"), 0)
            self.assertStatus(dev.command(8, "MD:" + letters[:size]), 0)
            image = self.card.image("DISK.DNP", DNP)
            image.check()
            images.append(bytes(image.data))
        for image in images[1:]:
            self.assertTrue(image == images[0])

    def test_wrong_block_counters(self):
        """SAVE gives 72 if the BAM counts free blocks that are not there, no file changes."""
        data = (DATA * 40)[:356 * 254]
        disk = D64()
        disk.add("ONE", data)
        for track in range(1, 36):
            if track != 18:
                counter, bits = disk.bam(track)
                counter[0] = 5
                bits[:] = b"\0\0\x10" if track == 17 else bytes(3)
        dev = self.start({"DISK.D64": disk})
        dev.command(8, "CD:DISK.D64")
        self.assertStatus(dev.save(8, "NEW", DATA[:3000]), 72)
        self.assertEqual(self.card.image("DISK.D64").file("ONE"), data)

    def test_name_of_a_dnp(self):
        """$=P shows the name of a DNP without the characters that fill it."""
        dev = self.start({})
        self.assertStatus(dev.command(8, "N:NATIVE.DNP,001"), 0)
        self.assertStatus(dev.command(8, "CD:NATIVE.DNP"), 0)
        self.assertStatus(dev.command(8, "N:NAME,AB"), 0)
        self.assertIn("NAME", dev.directory(8, "$=P")[1])

    def test_path_with_shifted_letters(self):
        """Enter an image by a path with a shifted letter in the extension."""
        dev = self.start({"SUB/DISK.D64": D64("GAMES")})
        self.assertStatus(dev.command(8, b"CD//SUB/DISK.\xc464"), 0)
        self.assertEqual(dev.directory(8)[0], "GAMES")

    @each(D64, D71, D81)
    def test_path_inside(self, kind):
        """A path inside a {} starts at the image, a wrong one gives 39."""
        name = "A." + kind.__name__
        dev = self.start({"X/" + name: kind(), "X/B.D64": D64("OTHER"), "ONE": DATA})
        self.assertStatus(dev.command(8, "CD//X/" + name), 0)
        self.assertStatus(dev.command(8, "N:INNER,01"), 0)
        self.assertStatus(dev.save(8, "ONE", SHORT), 0)
        for path in "CD//X/B.D64", "CD//X/:B.D64", "CD//X", "CD/X", "CD:ONE":
            with self.subTest(path):
                self.assertStatus(dev.command(8, path), 39)
        self.assertStatus(dev.command(8, "CD:B.D64"), 62)
        for path in "CD//", "CD/":
            self.assertStatus(dev.command(8, path), 0)
            self.assertEqual(dev.load(8, "ONE"), SHORT)
        self.assertEqual(dev.load(8, "//:ONE"), SHORT)
        self.assertStatus(dev.command(8, "CD_"), 0)
        self.assertEqual(set(dev.directory(8)[1]), {name, "B.D64"})

    def test_date_without_clock(self):
        """Without a clock new files get the default date, on the card and in an image."""
        dev = self.start({"DISK.D64": D64("GAMES")})
        self.assertStatus(dev.save(8, "ONE", SHORT), 0)
        self.assertEqual(self.card.date("ONE").split(), ["1982-08-31", "0:00"])
        self.assertStatus(dev.command(8, "CD:DISK.D64"), 0)
        self.assertStatus(dev.save(8, "TWO", SHORT), 0)
        entry = self.card.image("DISK.D64").entries()["TWO"]
        self.assertEqual(list(entry[0x19:0x1e]), [82, 8, 31, 0, 0])

    def test_validate_with_open_file(self):
        """V closes a file that is open for writing and rebuilds the BAM."""
        dev = self.start({"DISK.D64": D64()})
        dev.command(8, "CD:DISK.D64")
        dev.open(8, 2, "OPEN,P,W")
        dev.write(8, 2, SHORT)
        self.assertStatus(dev.command(8, "V"), 0)
        self.assertStatus(dev.save(8, "OTHER", DATA), 0)
        dev.close(8, 2)
        image = self.card.image("DISK.D64")
        image.check()
        self.assertEqual(image.file("OPEN"), SHORT)
        self.assertEqual(image.file("OTHER"), DATA)


@needs("CVT")
class Geos(TestCase):
    """GEOS files and CVT."""

    RECORDS = (b"first" * 80, b"second" * 90, b"third")

    def geos_disk(self, **kwargs):
        disk = D64()
        disk.add_vlir("DOC", self.RECORDS, **kwargs)
        return disk

    def test_convert_to_cvt_and_back(self):
        """Convert a GEOS file in an image to CVT and back."""
        dev = self.start({"DISK.D64": self.geos_disk()})
        dev.command(8, "CD:DISK.D64")
        self.assertStatus(dev.command(8, "EC:DOC,C"), 0)
        image = self.card.image("DISK.D64")
        image.check()
        self.assertStatus(dev.command(8, "EC:DOC,G"), 0)
        image = self.card.image("DISK.D64")
        index = image.sector(*image.files()["DOC"][1])
        for i, record in enumerate(self.RECORDS):
            self.assertEqual(image.read(tuple(index[2 + i * 2:4 + i * 2])), record)

    def test_convert_shared_records(self):
        """A GEOS file with shared sectors is refused and not changed."""
        disk = self.geos_disk(shared=True)
        dev = self.start({"DISK.D64": disk})
        dev.command(8, "CD:DISK.D64")
        self.assertStatus(dev.command(8, "EC:DOC,C"), 64)
        self.assertEqual(self.card.read("DISK.D64"), bytes(disk.data))

    def test_convert_to_existing_name(self):
        """Convert a CVT when another file has the name inside it."""
        dev = self.start({"DISK.D64": self.geos_disk()})
        dev.command(8, "CD:DISK.D64")
        dev.command(8, "EC:DOC,C")
        dev.command(8, "R:OTHER=DOC")
        dev.save(8, "DOC", SHORT)
        self.assertStatus(dev.command(8, "EC:OTHER,G"), 63)
        self.assertEqual(set(self.card.image("DISK.D64").files()), {"DOC", "OTHER"})

    def test_format_with_an_open_cvt(self):
        """N closes a file that is being written with ,W,V, which is no CVT yet."""
        dev = self.start({"DISK.D64": D64()})
        self.assertStatus(dev.command(8, "CD:DISK.D64"), 0)
        dev.open(8, 2, "FILE,P,W,V")
        dev.write(8, 2, DATA[:600])
        self.assertStatus(dev.command(8, "N:EMPTY,A"), 0)
        self.assertEqual(dev.directory(8), ("EMPTY", {}))

    def test_copy_missing_record(self):
        """Copy one VLIR record, a missing record gives 50."""
        dev = self.start({"DISK.D64": self.geos_disk()})
        dev.command(8, "CD:DISK.D64")
        dev.open(8, 2, "DOC,V")
        cvt = dev.read(8, 2)
        dev.close(8, 2)
        dev = self.start({"DOC.CVT": cvt})
        dev.write(8, 15, b"P\x0f\x01\r")
        self.assertStatus(dev.command(8, "C:COPY=DOC"), 0)
        self.assertEqual(dev.load(8, "COPY"), self.RECORDS[1])
        dev.write(8, 15, b"P\x0f\x09\r")
        self.assertStatus(dev.command(8, "C:COPY2=DOC"), 50)
