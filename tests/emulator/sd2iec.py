"""Drive the emulated sd2iec: the card, the board and a computer on the bus."""

import contextlib
import os
import re
import struct
import subprocess
import tempfile
import time
import unittest

from boards import BOARD, FIRMWARE
from images import D64, Image

EMULATOR = os.path.join("obj-emu", "emu")
COVERAGE = os.environ.get("EMU_COVERAGE")

WRITE_OK, WRITE_ERROR, WRITE_LOST = range(3)


class BusError(Exception):
    """The device did not take part in a transfer."""


class Card:
    """A FAT formatted card image."""

    def __init__(self, path, files, megabytes, fat):
        self.path = path
        with open(path, "wb") as f:
            f.truncate(megabytes << 20)
        self._run("mkfs.fat", "-F%d" % fat, "-s1" if megabytes < 64 else "-s4", "-n", "CARD", path)
        for name, data in files.items():
            self.write(name, data)

    @staticmethod
    def _run(*args, **kwargs):
        return subprocess.run(args, check=True, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, **kwargs).stdout

    def write(self, name, data, date=None):
        """Write a file, date is (year, month, day), at noon."""
        parts = name.split("/")[:-1]
        for i in range(len(parts)):
            directory = "/".join(parts[:i + 1])
            if directory not in self.listing():
                self._run("mmd", "-i", self.path, "::/" + directory)
        if isinstance(data, Image):
            data = bytes(data.data)
        environment = dict(os.environ)
        if date:
            noon = time.mktime(date + (12, 0, 0, 0, 0, -1))
            environment["SOURCE_DATE_EPOCH"] = str(int(noon))
        self._run("mcopy", "-o", "-i", self.path, "-", "::/" + name, input=data, env=environment)

    def read_only(self, name):
        """Set the read-only attribute of a file."""
        self._run("mattrib", "+r", "-i", self.path, "::/" + name)

    def read(self, name):
        return self._run("mcopy", "-i", self.path, "::/" + name, "-")

    def date(self, name):
        """Return the date and time of a file as mdir shows them."""
        out = self._run("mdir", "-i", self.path, "::/" + name).decode()
        return re.search(r"\d{4}-\d\d-\d\d +\d+:\d\d", out).group()

    def image(self, name, kind=D64):
        return kind(data=self.read(name))

    def check(self, power_cut=False):
        """Fail if the FAT is damaged. A power cut may leave space without
        a file and an old second FAT, the first one is used."""
        done = subprocess.run(["fsck.fat", "-n", self.path], stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, universal_newlines=True)
        harmless = r"fsck\.fat |.*: \d+ files, |Leaving filesystem unchanged"
        if power_cut:
            harmless += r"|Reclaimed |Free cluster summary |FATs differ but appear to be intact|\s+Using first FAT|\s+Auto-correcting"
        problems = [line for line in done.stdout.splitlines()
                    if line.strip() and not re.match(harmless, line)]
        assert not problems, "\n".join(problems)
        return done.stdout

    def fill(self, leave):
        """Add a file that takes all clusters but some."""
        out = subprocess.run(["fsck.fat", "-n", "-v", self.path], stdout=subprocess.PIPE,
                             universal_newlines=True).stdout
        used, total = re.search(r"(\d+)/(\d+) clusters", out).groups()
        size = int(re.search(r"(\d+) bytes per cluster", out).group(1))
        self.write("FILLER", bytes((int(total) - int(used) - leave) * size))

    def listing(self):
        """Return the names in capitals, PETSCII has them where ASCII has small letters."""
        return [name.upper() for name in self.names()]

    def names(self):
        """Return the names as they are on the card."""
        out = self._run("mdir", "-b", "-/", "-i", self.path, "::").decode()
        return [line[3:].rstrip("/") for line in out.splitlines()]


class EmulatorStopped(Exception):
    """The firmware did something it must not do, never a known bug."""


class Device:
    """The sd2iec and the computer. The time stands still between two calls."""

    def __init__(self, card, eeprom, board, fail=(0,), bad_sector=0, card_present=True,
                 clock=None, flash=None, wait=6000):
        self.process = subprocess.Popen(
            [EMULATOR, *(["-plus"] if board == "plus" else []), *(["-boot"] if flash else []),
             flash or FIRMWARE % board, card.path, eeprom] +
            ([COVERAGE] if COVERAGE and board == BOARD else []),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, universal_newlines=True)
        self.transfers = 0
        self.fail_card(*fail)
        self.bad_sector(bad_sector)
        if not card_present:
            self._do("card 0")
        if clock:
            self._do("rtc " + clock.hex())
        self.run(wait)

    def close_power(self):
        self.process.stdin.close()
        self.process.wait()
        self.process.stdout.close()

    def _do(self, line):
        self.process.stdin.write(line + "\n")
        self.process.stdin.flush()
        kind, _, rest = self.process.stdout.readline().rstrip("\n").partition(" ")
        if kind == "ERR":
            raise BusError(rest)
        if kind != "OK":
            raise EmulatorStopped("emulator stopped after '%.60s': %s %s" % (line, kind, rest))
        return bytes.fromhex(rest)

    # the board

    def run(self, ms):
        self._do("run %d" % ms)

    def seconds(self):
        """Return the time since the power is on, the clock of the boards without -plus."""
        return int.from_bytes(self._do("cycles"), "little") / 8e6

    def bad_page(self, page, times):
        """Programming a page of the flash fails some times."""
        self._do("badpage %d %d" % (page, times))

    def pages(self):
        """Return how many pages of the flash the boot loader has programmed since the start."""
        return int.from_bytes(self._do("pages"), "little")

    def press(self, mask, ms=200):
        """Hold buttons: 1 NEXT, 2 PREV."""
        self._do("buttons %d" % mask)
        self.run(ms)
        self._do("buttons 0")
        self.run(500)

    def insert_card(self, present):
        self._do("card %d" % present)
        self.run(1000)

    def fail_card(self, reads, after=0, new_card=False):
        """These reads of the card fail, after some that work, or because somebody changes the card."""
        self._do("sdfail %d %d %d" % (reads, after, new_card))

    def bad_sector(self, sector):
        """The card can never read this sector."""
        self._do("sdbad %d" % sector)

    def mute_card(self, commands, new_card=False):
        """The card does not answer these commands, then somebody may change it."""
        self._do("sdmute %d %d" % (commands, new_card))

    def limit_writes(self, blocks, mode):
        """After that many blocks: WRITE_ERROR, WRITE_LOST or WRITE_OK.

        Return how many blocks were not written before.
        """
        failed = self._do("sdwrite %d %d" % (blocks, mode))
        return int.from_bytes(failed, "little")

    def lcd(self):
        """Return (display on, line 1, line 2)."""
        data = self._do("lcd")
        return bool(data[0]), data[1:21].decode("latin-1"), data[21:].decode("latin-1")

    def clock(self):
        """Return the first 32 registers of the PCF8583."""
        return self._do("rtc")

    def fail_clock(self, number):
        """The PCF8583 does not answer the n-th time it is addressed, a read addresses it twice."""
        self._do("rtcfail %d" % number)

    # the bus, names and commands are str (one character per byte) or bytes

    @staticmethod
    def _bytes(text):
        return text if isinstance(text, bytes) else text.encode("latin-1")

    def open(self, dev, channel, name):
        self._do("listen %d %d %s" % (dev, 0xf0 | channel, self._bytes(name).hex()))

    def close(self, dev, channel):
        self._do("listen %d %d" % (dev, 0xe0 | channel))

    def write(self, dev, channel, data):
        self._do("listen %d %d %s" % (dev, 0x60 | channel, self._bytes(data).hex()))

    def try_write(self, dev, channel, data):
        """Return False if the device does not take all of the data."""
        try:
            self.write(dev, channel, data)
        except BusError:
            return False
        return True

    def read(self, dev, channel, size=65536):
        return self._do("talk %d %d %d" % (dev, 0x60 | channel, size))

    def try_read(self, dev, channel, size):
        """Return None if there is nothing to read."""
        try:
            return self.read(dev, channel, size)
        except BusError:
            return None

    def status(self, dev):
        return self.read(dev, 15).decode("latin-1").rstrip("\r")

    def command(self, dev, text):
        """Send a DOS command and return the status."""
        self.write(dev, 15, text)
        return self.status(dev)

    def c128(self, on=True):
        """The computer is a C128 and says so with each ATN."""
        self._do("c128 %d" % on)

    # a fast loader, the timing is a number in fast_timings of emu.c

    def fast_start(self):
        self._do("fast start")

    def fast_send(self, timing, data):
        self._do("fast send %d %s" % (timing, data.hex()))

    def fast_receive(self, timing, size):
        return self._do("fast receive %d %d" % (timing, size))

    def fast_end(self):
        self._do("fast end")

    def bus(self, steps):
        """Do the steps of the command bus in emu.c, return the lines that were read."""
        self.transfers += 1
        if self.transfers > 3000:                           # a test may wait for the end of a file
            raise BusError("the transfer does not end")
        return self._do("bus " + " ".join(steps))

    def load(self, dev, name):
        """Return the data of a file, None if there is none."""
        self.open(dev, 0, name)
        try:
            data = self.read(dev, 0)
        except BusError:
            data = None
        self.close(dev, 0)
        return data

    def save(self, dev, name, data):
        """Return the status, the data is not accepted if the open failed."""
        self.open(dev, 1, name)
        self.try_write(dev, 1, data)
        self.close(dev, 1)
        return self.status(dev)

    def directory(self, dev, pattern="$"):
        """Return (title, {name: type}) of a directory listing."""
        data = self.load(dev, pattern)
        title, files, pos = None, {}, 2
        while data[pos] or data[pos + 1]:
            end = data.index(0, pos + 4)
            parts = data[pos + 4:end].decode("latin-1").split('"')
            if len(parts) == 3:
                if title is None:
                    title = parts[1].rstrip()
                else:
                    files[parts[1]] = parts[2].strip()
            pos = end + 1
        return title, files


def each(*values):
    """Make one test for each value, {} in its description is the value.

    A value is a string, a number or a class. For (value, more, ...) the test
    gets all of them, only the first one is shown.
    """
    def mark(function):
        function.each = values
        return function
    return mark


def _expand(cls):
    for name, function in list(vars(cls).items()):
        for value in getattr(function, "each", ()):
            args = value if isinstance(value, tuple) else (value,)
            label = getattr(args[0], "__name__", str(args[0]))

            def test(self, function=function, args=args):
                function(self, *args)
            test.__doc__ = function.__doc__.replace("{}", label)
            test.each = (function.__doc__, label)
            for skip in "__unittest_skip__", "__unittest_skip_why__":
                if hasattr(function, skip):
                    setattr(test, skip, getattr(function, skip))
            setattr(cls, "%s_%s" % (name, re.sub(r"\W+", "_", label).lower()), test)
        if hasattr(function, "each"):
            delattr(cls, name)


class TestCase(unittest.TestCase):
    """Gives each test its own card and EEPROM."""

    # the card, clusters of one sector up to 63 MB
    MEGABYTES = 64
    FAT = 16

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        _expand(cls)
        for name, function in vars(cls).items():
            assert not name.startswith("test_") or function.__doc__, name + " has no description"

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.eeprom = os.path.join(self.directory, "eeprom.bin")
        with open(self.eeprom, "wb") as f:
            f.write(b"\xff" * 4096)
        self.device = None
        self.addCleanup(self.power_off)

    def power_off(self):
        if self.device:
            self.device.close_power()
            self.device = None

    def two_partitions(self, content):
        """Put a card with two partitions into the device, each has a file with its number."""
        image, table = bytearray(2048 * 512), 446
        for number in 1, 2:
            card = Card(os.path.join(self.directory, "part"), {"PART%d" % number: content}, 32, 16)
            with open(card.path, "rb") as f:
                partition = f.read()
            image[table:table + 16] = struct.pack("<4xB3xII", 6, len(image) // 512, len(partition) // 512)
            table += 16
            image += partition
        image[510:512] = b"\x55\xaa"
        self.start({})
        self.power_off()
        with open(self.card.path, "wb") as f:
            f.write(image)

    def new_card(self, name, files):
        return Card(os.path.join(self.directory, name), files, self.MEGABYTES, self.FAT)

    def start(self, files=None, board=BOARD, **options):
        """Power on, with a new card if files are given: {name: content}.

        Options: fail=(reads, after) as for fail_card, bad_sector as for that, card_present=False,
        clock=registers of a PCF8583, flash=file with the whole flash to start the boot loader in it,
        wait=milliseconds to run.
        """
        self.power_off()
        if board != BOARD and not os.path.exists(FIRMWARE % board):
            self.skipTest("there is no firmware for " + board)
        if files is not None:
            self.card = self.new_card("card.img", files)
        self.device = Device(self.card, self.eeprom, board, **options)
        return self.device

    @contextlib.contextmanager
    def known_bug(self, text):
        """The report shows the text as long as the checks in the block fail."""
        try:
            yield
        except (AssertionError, BusError) as error:
            raise unittest.SkipTest("known bug: " + text) from error
        self.fail("fixed, remove the mark: " + text)

    def assertStatus(self, status, number):
        self.assertEqual(status.split(",")[0], "%02d" % number, status)
