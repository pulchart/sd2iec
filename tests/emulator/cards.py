"""Cards with exFAT and FAT for the boot loader."""

import os
import re
import subprocess
import time

from exfat import Volume


class FatCard:
    """A card image with FAT16 or FAT32."""

    def __init__(self, path, files, megabytes, fat=16, sectors=1, fats=2):
        self.path = path
        with open(path, "wb") as f:
            f.truncate(megabytes << 20)
        self._run("mkfs.fat", "-F%d" % fat, "-s%d" % sectors, "-f%d" % fats, "-n", "CARD", path)
        for name, data in files.items():
            self.write(name, data)

    @staticmethod
    def _run(*args, **kwargs):
        return subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs).stdout

    def write(self, name, data, date=None, fragmented=False):
        """Write a file, date is (year, month, day), at noon."""
        if "/" in name:
            self._run("mmd", "-D", "s", "-i", self.path, "::/" + name.rpartition("/")[0])
        if fragmented:                  # only every second cluster is free for it
            with open(self.path, "rb") as f:
                size = f.read(14)[13] * 512
            directory = self.path + ".parts"
            os.mkdir(directory)
            names = ["%05d" % i for i in range(2 * -(-len(data) // size))]
            for part in names:
                with open(os.path.join(directory, part), "wb") as f:
                    f.write(b"x")
            self._run("mmd", "-i", self.path, "::/PARTS")
            self._run("mcopy", "-i", self.path, *(os.path.join(directory, part) for part in names), "::/PARTS")
            self._run("mdel", "-i", self.path, *("::/PARTS/" + part for part in names[::2]))
        moment = time.mktime((date or (2026, 1, 1)) + (12, 0, 0, 0, 0, -1))
        self._run("mcopy", "-o", "-i", self.path, "-", "::/" + name, input=bytes(data),
                  env=dict(os.environ, SOURCE_DATE_EPOCH=str(int(moment))))

    def pieces(self, name):
        """Return the number of pieces a file is in."""
        return len(re.findall(r"<", self._run("mshowfat", "-i", self.path, "::/" + name).decode()))

    def remove(self, name):
        self._run("mdel", "-i", self.path, "::/" + name)


class ExfatCard:
    """A card image with exFAT."""

    def __init__(self, path, files, megabytes):
        self.path = path
        with open(path, "wb") as f:
            f.truncate(megabytes << 20)
        subprocess.run(["mkfs.exfat", "-q", "-c", "512", "-L", "CARD", path], check=True, stdout=subprocess.PIPE)
        for name, data in files.items():
            self.write(name, data)

    def write(self, name, data, date=None, fragmented=False):
        """Write a file, date is (year, month, day), at noon."""
        year, month, day = date or (2026, 1, 1)
        when = (year - 1980) << 25 | month << 21 | day << 16 | 12 << 11
        with Volume(self.path) as volume:
            if "/" in name:
                volume.create(name.rpartition("/")[0], None, when)
            volume.create(name, bytes(data), when, fragmented)

    def remove(self, name):
        with Volume(self.path) as volume:
            volume.remove(name)
