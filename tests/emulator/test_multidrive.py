"""Several devices and drives, set up in DRIVES.CFG or with XV."""

import itertools
import re

from boards import needs, only_on
from images import D64, D71, D81, DNP, container, dhd
from sd2iec import WRITE_LOST, WRITE_OK, BusError, TestCase, each

ONE = b"\x01\x08" + b"one" * 300
TWO = b"\x01\x08" + b"two" * 300

# the address of one device is the parameter, the line ends differ on purpose
CONFIG = (b"# 9:0 = a comment\r\n\r\n  %s:0 = //A/   \r\n10:0 = //B/\n"
          b"; other text 9\r\n%s:1=//B/")


def disk(name, **files):
    image = D64(name)
    for filename, data in files.items():
        image.add(filename, data)
    return image


def named(kind, offset, name):
    """Return an empty image with the name at that offset of its header."""
    image = kind()
    image.sector(*kind.HEADER)[offset:offset + 16] = name.ljust(16, b"\xa0")
    return image


def config(*lines):
    return "".join(line + "\r\n" for line in lines).encode()


class Drives(TestCase):
    """Several devices from DRIVES.CFG and XV."""

    def test_two_devices(self):
        """A directory as device 8 and a D64 as device 9."""
        dev = self.start({"DRIVES.CFG": config("8:0 = //A/", "9:0 = //TWO.D64"),
                          "A/ONE": ONE, "TWO.D64": disk("DISK2", TWO=TWO)})
        self.assertEqual(dev.load(8, "ONE"), ONE)
        self.assertEqual(dev.directory(9), ("DISK2", {"TWO": "PRG"}))
        self.assertEqual(dev.load(9, "TWO"), TWO)
        self.assertIsNone(dev.load(8, "TWO"))

    def test_add_and_remove_a_device(self):
        """XV+ adds a device and XV- removes it."""
        dev = self.start({"DISK.D64": disk("DISK", TWO=TWO)})
        self.assertStatus(dev.command(8, "XV+9:0=//DISK.D64"), 0)
        self.assertEqual(dev.load(9, "TWO"), TWO)
        self.assertStatus(dev.command(8, "XV-9"), 0)
        with self.assertRaisesRegex(BusError, "not present"):
            dev.status(9)

    def test_load_star(self):
        """LOAD"*" loads the last file of the same device, like real drives."""
        dev = self.start({"DRIVES.CFG": config("8:0 = //A/", "9:0 = //B/"),
                          "A/FIRST": b"\x01\x08first", "A/ONE": ONE,
                          "B/FIRST": b"\x01\x08other", "B/TWO": TWO})
        self.assertEqual(dev.load(8, "ONE"), ONE)
        self.assertEqual(dev.load(9, "*"), b"\x01\x08other")
        self.assertEqual(dev.load(9, "TWO"), TWO)
        self.assertEqual(dev.load(8, "*"), ONE)
        self.assertEqual(dev.load(9, "*"), TWO)
        self.assertStatus(dev.command(9, "CD//"), 0)
        self.assertEqual(dev.load(9, "*"), b"\x01\x08other")
        self.assertEqual(dev.load(8, "*"), ONE)

    def test_load_star_of_a_deleted_device(self):
        """LOAD"*" on a new device ignores the last file of a removed one."""
        dev = self.start({"A/ONE": ONE, "B/TWO": TWO})
        self.assertStatus(dev.command(8, "XV+9:0=//A/"), 0)
        self.assertEqual(dev.load(9, "ONE"), ONE)
        self.assertStatus(dev.command(8, "XV-9"), 0)
        self.assertStatus(dev.command(8, "XV+9:0=//B/"), 0)
        self.assertEqual(dev.load(9, "*"), TWO)

    def test_address_above_255(self):
        """Address 264 in DRIVES.CFG is not taken for 8."""
        dev = self.start({"DRIVES.CFG": config("9:0 = //A/", "264:0 = //B/"),
                          "A/ONE": ONE, "B/TWO": TWO})
        self.assertEqual(dev.load(9, "ONE"), ONE)
        try:
            self.assertIsNone(dev.load(8, "TWO"))
        except BusError as error:
            self.assertEqual(str(error), "device not present")

    def test_mounted_image_is_protected(self):
        """An image another device uses cannot be deleted or renamed."""
        dev = self.start({"DRIVES.CFG": config("8:0 = //", "9:0 = //DISK.D64"),
                          "DISK.D64": disk("DISK", TWO=TWO), "FREE.D64": D64()})
        dev.command(8, "S:DISK.D64")
        self.assertIn("DISK.D64", self.card.listing())
        self.assertStatus(dev.command(8, "R:NEW.D64=DISK.D64"), 60)
        self.assertEqual(dev.load(9, "TWO"), TWO)
        self.assertStatus(dev.command(8, "S:FREE.D64"), 1)
        self.assertNotIn("FREE.D64", self.card.listing())

    def test_case_of_the_names(self):
        """Upper and lower case in the paths of DRIVES.CFG."""
        for path in "//SUB/TWO.D64", "//sub/two.d64", "//Sub/Two.D64":
            with self.subTest(path):
                dev = self.start({"DRIVES.CFG": config("9:0 = " + path),
                                  "SUB/TWO.D64": disk("DISK2", TWO=TWO)})
                self.assertEqual(dev.directory(9)[0], "DISK2")

    @needs("M2I")
    def test_m2i_in_a_directory(self):
        """Load from an M2I while another device uses the card."""
        m2i = b"M2I DISK        \r\n" + b"P:TWO.PRG     :SECOND          \r\n"
        dev = self.start({"DRIVES.CFG": config("8:0 = //", "9:0 = //SUB/DISK.M2I"),
                          "SUB/DISK.M2I": m2i, "SUB/TWO.PRG": TWO, "ONE": ONE})
        self.assertEqual(dev.load(8, "ONE"), ONE)
        self.assertEqual(dev.directory(9)[1], {"SECOND": "PRG"})
        self.assertEqual(dev.load(9, "SECOND"), TWO)

    def move(self, dev, old, new):
        """Change the address of a device and save it, return the status."""
        dev.write(old, 15, b"U0>" + bytes([new]))
        dev.status(new)
        return dev.command(new, "XW")

    def test_save_an_address(self):
        """XW writes a changed address to DRIVES.CFG, the rest stays the same."""
        dev = self.start({"DRIVES.CFG": CONFIG % (b"9", b"9"), "A/ONE": ONE, "B/TWO": TWO})
        self.assertStatus(self.move(dev, 9, 12), 3)
        self.assertEqual(self.card.read("DRIVES.CFG"), CONFIG % (b"12", b"12"))
        self.assertNotIn("DRIVES.TMP", self.card.listing())
        dev = self.start()
        self.assertEqual(dev.load(12, "ONE"), ONE)
        self.assertEqual(dev.load(12, "1:TWO"), TWO)
        self.assertEqual(dev.load(10, "TWO"), TWO)
        with self.assertRaisesRegex(BusError, "not present"):
            dev.status(9)

    def test_save_a_used_address(self):
        """XW does not write an address another line of DRIVES.CFG has."""
        text = config("9:0 = //A/", "10:0 = //B/")
        dev = self.start({"DRIVES.CFG": text, "A/ONE": ONE, "B/TWO": TWO})
        dev.write(10, 15, b"U0>\x0b")
        self.assertEqual(dev.load(11, "TWO"), TWO)
        self.assertStatus(self.move(dev, 9, 10), 30)
        self.assertEqual(self.card.read("DRIVES.CFG"), text)

    def test_other_devices_are_not_saved(self):
        """XW leaves DRIVES.CFG alone for a device of XV+ and with XVA-."""
        text = config("9:0 = //A/")
        dev = self.start({"DRIVES.CFG": text, "A/ONE": ONE, "B/TWO": TWO})
        self.assertStatus(dev.command(9, "XV+10:0=//B/"), 0)
        self.assertStatus(self.move(dev, 10, 11), 3)
        self.assertEqual(self.card.read("DRIVES.CFG"), text)
        self.assertStatus(dev.command(9, "XVA-"), 3)
        self.assertStatus(self.move(dev, 9, 12), 3)
        self.assertEqual(self.card.read("DRIVES.CFG"), text)

    @only_on("larsp-oled")
    def test_power_cut_while_saving(self):
        """Cut the power after every written block of XW, DRIVES.CFG stays usable."""
        for blocks in itertools.count():
            dev = self.start({"DRIVES.CFG": CONFIG % (b"9", b"9"), "A/ONE": ONE, "B/TWO": TWO})
            dev.limit_writes(blocks, WRITE_LOST)
            self.move(dev, 9, 12)
            dev.run(3000)
            failed = dev.limit_writes(0, WRITE_OK)
            with self.subTest(written_blocks=blocks):
                dev = self.start()
                self.assertEqual(dev.load(10, "TWO"), TWO)
                present = []
                for address in 9, 12:
                    try:
                        dev.status(address)
                        present.append(address)
                    except BusError:
                        pass
                self.assertEqual(len(present), 1)
                self.assertEqual(dev.load(present[0], "ONE"), ONE)
                if not failed:
                    self.assertEqual(present, [12])
            if not failed:
                break

    def test_partition_directory(self):
        """$=P lists the drives of a device, with a name and a type."""
        dev = self.start({"DRIVES.CFG": config("9:1 = //A/", "9:2 = //B.D64", "9:3 = //C.D71",
                                               "9:4 = //D.D81", "10:1 = //E.D64"),
                          "A/ONE": ONE, "B.D64": D64("BB"), "C.D71": named(D71, 0x90, b"CC"),
                          "D.D81": named(D81, 4, b"DD"), "E.D64": D64("EE")})
        images = {"BB": "41", "CC": "71", "DD": "81"}
        listing = dev.directory(9, "$=P")[1]
        self.assertEqual({name: listing.get(name) for name in images}, images)
        self.assertNotIn("EE", listing)
        for pattern, names in {"*=4": {"BB"}, "*=7": {"CC"}, "*=8": {"DD"}, "*=N": {"A"},
                               "B*": {"BB"}, "C*=4": set()}.items():
            with self.subTest(pattern):
                self.assertEqual(set(dev.directory(9, "$=P:" + pattern)[1]), names)

    def test_interrupted_save_of_the_configuration(self):
        """DRIVES.TMP of an interrupted save becomes DRIVES.CFG."""
        dev = self.start({"DRIVES.TMP": config("9:0 = //B/"), "B/TWO": TWO})
        self.assertEqual(dev.load(9, "TWO"), TWO)
        self.assertIn("DRIVES.CFG", self.card.listing())
        self.assertNotIn("DRIVES.TMP", self.card.listing())

    def test_card_error_with_an_open_file(self):
        """A file open during a card error does not get into another image."""
        other = disk("OTHER", TWO=TWO)
        dev = self.start({"DRIVES.CFG": config("8:0 = //", "9:0 = //OTHER.D64"),
                          "OTHER.D64": other, "DISK.D64": D64()})
        self.assertStatus(dev.command(8, "XV-9"), 0)
        self.assertStatus(dev.command(8, "XV+10:0=//DISK.D64"), 0)
        dev.open(10, 2, "OPEN,P,W")
        dev.write(10, 2, ONE)
        dev.fail_card(1)
        dev.command(8, "CD:NOTHING")
        dev.command(8, "I")
        for address in 9, 10:
            try:
                dev.close(address, 2)
                dev.status(address)
            except BusError:
                pass
        self.assertEqual(self.card.read("OTHER.D64"), bytes(other.data))


class DualDrive(TestCase):
    """A device with drive 0 and 1."""

    def setUp(self):
        super().setUp()
        self.first = disk("DISK0", ONE=ONE)
        self.second = disk("DISK1", TWO=TWO)
        self.dev = self.start({"DRIVES.CFG": config("9:0 = //D0.D64", "9:1 = //D1.D64"),
                               "D0.D64": self.first, "D1.D64": self.second})

    def test_duplicate(self):
        """D1=0 copies drive 0 to drive 1."""
        self.assertStatus(self.dev.command(9, "D1=0"), 0)
        self.assertEqual(self.card.read("D1.D64"), bytes(self.first.data))

    def test_duplicate_without_source(self):
        """D1= without a source gives 30 and copies nothing."""
        self.assertStatus(self.dev.command(9, "D1="), 30)
        self.assertEqual(self.card.read("D1.D64"), bytes(self.second.data))

    def test_block_write(self):
        """U2 writes to the drive of the command."""
        self.dev.open(9, 2, "#")
        self.dev.write(9, 2, b"block")
        self.assertStatus(self.dev.command(9, "U2:2 1 35 0"), 0)
        self.dev.close(9, 2)
        self.assertEqual(self.card.read("D0.D64"), bytes(self.first.data))
        self.assertIn(b"block", bytes(self.card.image("D1.D64").sector(35, 0)))

    def test_block_write_without_drive(self):
        """U2 with a drive that does not exist gives 74."""
        self.dev.open(9, 2, "#")
        self.assertStatus(self.dev.command(9, "U2:2 5 35 0"), 74)


@needs("MD_CONTAINERS")
class Containers(TestCase):
    """Containers with several partitions."""

    def setUp(self):
        super().setUp()
        self.disks = disk("DISK1", ONE=ONE), disk("DISK2", TWO=TWO)
        self.files = {"DISKS.D1M": container("D1M", *self.disks), "ONE": ONE}

    def partition(self, number):
        """Return the image inside the container."""
        start = (number - 1) * 342 * 512
        return self.card.read("DISKS.D1M")[start:start + 683 * 256]

    def test_all_partitions(self):
        """All partitions of a D1M as drives of a device."""
        self.files["DRIVES.CFG"] = config("10:* = //DISKS.D1M")
        dev = self.start(self.files)
        self.assertEqual(dev.directory(10, "$1")[0], "DISK1")
        self.assertEqual(dev.directory(10, "$2")[0], "DISK2")
        self.assertEqual(dev.load(10, "2:TWO"), TWO)

    def test_enter_and_leave(self):
        """Enter a partition with CD and leave it again."""
        dev = self.start(self.files)
        self.assertStatus(dev.command(8, "CD:DISKS.D1M"), 0)
        self.assertStatus(dev.command(8, "CD:2 PART2.D64"), 0)
        self.assertEqual(dev.load(8, "TWO"), TWO)
        self.assertStatus(dev.command(8, "CD_"), 0)
        self.assertIn("1 PART1.D64", dev.directory(8)[1])
        self.assertStatus(dev.command(8, "CD_"), 0)
        self.assertEqual(dev.directory(8)[0], "CARD")

    def test_failed_xv_keeps_the_partition(self):
        """A write after a failed XV+ goes to the entered partition."""
        dev = self.start(self.files)
        dev.command(8, "CD:DISKS.D1M")
        dev.command(8, "CD:2 PART2.D64")
        self.assertNotEqual(dev.command(8, "XV+9:0=//NOTHING.D64")[:2], "00")
        self.assertStatus(dev.save(8, "NEW", ONE), 0)
        self.assertEqual(self.partition(1), bytes(self.disks[0].data))
        image = D64(data=self.partition(2))
        image.check()
        self.assertEqual(image.read(image.files()["NEW"][1]), ONE)

    def test_leave_with_the_container_as_root(self):
        """Left arrow stops at the list of partitions of a drive."""
        self.files["DRIVES.CFG"] = config("9:0 = //DISKS.D1M")
        dev = self.start(self.files)
        self.assertIn("2 PART2.D64", dev.directory(9)[1])
        self.assertStatus(dev.command(9, "CD:2 PART2.D64"), 0)
        self.assertEqual(dev.load(9, "TWO"), TWO)
        for _ in range(2):
            self.assertStatus(dev.command(9, "CD_"), 0)
            self.assertIn("2 PART2.D64", dev.directory(9)[1])

    @each(("D1M", D64, D71), ("D2M", D64, D71, D81), ("D4M", D64, D81, DNP),
          ("RL", D64, D71, D81, DNP))
    def test_partitions_of(self, kind, *formats):
        """Format all partitions of a {} and save a file in each."""
        name = "DISKS." + kind
        dev = self.start({name: container(kind, *(image() for image in formats)),
                          "DRIVES.CFG": config("10:* = //" + name)})
        for number in range(1, len(formats) + 1):
            self.assertStatus(dev.command(10, "N%d:NAME%d,ID" % (number, number)), 0)
            self.assertStatus(dev.save(10, "%d:FILE%d" % (number, number), ONE), 0)
            self.assertEqual(dev.load(10, "%d:FILE%d" % (number, number)), ONE)
        data, start = self.card.read(name), 0
        for number, image in enumerate(formats, 1):
            size = image().size
            partition = image(data=data[start:start + size])
            partition.check()
            self.assertEqual(partition.file("FILE%d" % number), ONE)
            self.assertEqual(dev.directory(10, "$%d" % number)[0], "NAME%d" % number)
            start += -(-size // 512) * 512 if kind != "RL" else size

    @needs("MD_DHD")
    def test_cmd_hd(self):
        """Format all partitions of a DHD, the last one is behind 16 MB."""
        formats = D64, D71, DNP, D81
        data, places = dhd(*(image() for image in formats))
        dev = self.start({"DISKS.DHD": data, "DRIVES.CFG": config("10:* = //DISKS.DHD")})
        for number in range(1, len(formats) + 1):
            self.assertStatus(dev.command(10, "N%d:NAME%d,ID" % (number, number)), 0)
            self.assertStatus(dev.save(10, "%d:FILE%d" % (number, number), ONE), 0)
            self.assertEqual(dev.load(10, "%d:FILE%d" % (number, number)), ONE)
        written = self.card.read("DISKS.DHD")
        for number, (image, start) in enumerate(zip(formats, places), 1):
            partition = image(data=written[start:start + image().size])
            partition.check()
            self.assertEqual(partition.file("FILE%d" % number), ONE)
        self.assertEqual(written[0x30000:0x40000], data[0x30000:0x40000])

    @needs("MD_DHD")
    def test_enter_cmd_hd(self):
        """Enter the partitions of a DHD with CD and leave them again."""
        data, _ = dhd(*self.disks)
        dev = self.start({"DISKS.DHD": data})
        self.assertStatus(dev.command(8, "CD:DISKS.DHD"), 0)
        self.assertIn("2 PART2.D64", dev.directory(8)[1])
        self.assertStatus(dev.command(8, "CD:2 PART2.D64"), 0)
        self.assertEqual(set(dev.directory(8)[1]), set(self.disks[1].files()))
        dev.command(8, "CD:_")
        self.assertIn("1 PART1.D64", dev.directory(8)[1])


@needs("MD_LP")
class Recording(TestCase):
    """LP devices, they record like a printer."""

    START = b"\0\x05CPRT\x02"
    HELLO = b"\0\x67HELLO\r\0\xe7"

    def hello(self, dev):
        dev.write(4, 7, "HELLO\r")
        dev.close(4, 7)

    def recording(self, dev):
        dev.run(3000)
        return dev.load(8, "LOG,S")

    def test_example_of_the_format(self):
        """The example of doc/lp-format.txt without a clock."""
        dev = self.start({})
        self.assertStatus(dev.command(8, "XV+4:LP=LOG,S"), 0)
        self.hello(dev)
        dev.run(10000)
        dev.write(4, 7, b"\0A\r")
        dev.close(4, 7)
        self.assertEqual(self.recording(dev), self.START + self.HELLO +
                         b"\0\x01\0\x0a" b"\0\x67\0\0A\r\0\xe7")

    def test_open_with_a_name(self):
        """The name of an OPEN is recorded."""
        dev = self.start({})
        self.assertStatus(dev.command(8, "XV+4:LP=LOG"), 0)
        dev.open(4, 7, "TEXT")
        self.hello(dev)
        self.assertEqual(self.recording(dev), self.START + b"\0\xf7TEXT" + self.HELLO)

    def test_name_in_the_configuration(self):
        """Capital and small letters in DRIVES.CFG are the same in each XE mode."""
        for path, mode in itertools.product(("//PRINT/LOG", "//Print/Log", "//print/log"), range(6)):
            with self.subTest(path=path, mode=mode):
                dev = self.start({"DRIVES.CFG": config("8:0 = //", "4:LP = %s,S" % path),
                                  "print/other": ONE})
                self.assertStatus(dev.command(8, "XE%d" % mode), 3)
                self.hello(dev)
                self.assertStatus(dev.command(8, "CD//PRINT"), 0)
                self.assertEqual(self.recording(dev), self.START + self.HELLO)

    def test_append_after_power_on(self):
        """The recording goes on in the same file after power on."""
        dev = self.start({"DRIVES.CFG": config("8:0 = //", "4:LP = //LOG,S")})
        self.hello(dev)
        dev.run(3000)
        dev = self.start()
        self.hello(dev)
        self.assertEqual(self.recording(dev), self.START + self.HELLO + b"\0\x03" + self.HELLO)

    def test_drive_and_recording(self):
        """Load and save while an LP device records."""
        dev = self.start({"ONE": ONE})
        self.assertStatus(dev.command(8, "XV+4:LP=LOG"), 0)
        expected = self.START
        for i in range(4):
            line = bytes([65 + i]) * 300
            dev.write(4, 0, line)
            expected += b"\0\x60" + line
            self.assertEqual(dev.load(8, "ONE"), ONE)
            self.assertStatus(dev.save(8, "TWO%d" % i, TWO), 0)
        data = re.sub(rb"\x00\x01..", b"", self.recording(dev), flags=re.S)
        self.assertEqual(data, expected)
        self.assertEqual(self.card.read("TWO3"), TWO)
        self.card.check()

    def test_wrong_address_or_path(self):
        """Errors of XV+ with LP, and an LP device never talks."""
        dev = self.start({"ONE": ONE})
        self.assertStatus(dev.command(8, "XV+8:LP=LOG"), 30)
        self.assertStatus(dev.command(8, "XV+4:LP=//NODIR/LOG"), 39)
        self.assertStatus(dev.command(8, "XV+4:LP=LOG"), 0)
        with self.assertRaises(BusError):
            dev.status(4)
        self.assertStatus(dev.command(8, "XV-4"), 0)
        with self.assertRaisesRegex(BusError, "not present"):
            self.hello(dev)
