"""Write the test for the C128 to an SD card, see tests/README.md."""

import glob
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "emulator"))
from images import D64  # noqa: E402

PROGRAMS = {"TEST": os.path.join(HERE, "test.bas"), "DRIVES": os.path.join(HERE, "drives.bas")}
DIRECTORY = "SD2TEST"
BIG = bytes((i * 7 + i // 256) & 255 for i in range(2048))


def program(data):
    """The data are loaded to a free area of the C128, the programs look at the first byte."""
    return b"\x00\x13" + data


def files():
    """Return {name: content} without the programs."""
    disk = D64("SD2TEST")
    disk.add("INSIDE", program(b"DISK"))
    return {
        "A/FIRST": program(b"FIRST"),
        "A/ONE": program(b"1"),
        "B/FIRST": program(b"B"),
        "B/TWO": program(b"2"),
        "BIG": program(BIG),
        "DISK.D64": bytes(disk.data),
        "DRIVES.CFG": b"8:0 = //\r\n9:0 = //SD2TEST/DISK.D64\r\n",
        "SWAP/AUTOSWAP.LST": b"SIDE1.D64\r\nSIDE2.D64\r\n",
        "SWAP/SIDE1.D64": bytes(D64("SIDE 1").data),
        "SWAP/SIDE2.D64": bytes(D64("SIDE 2").data),
    }


def copy_firmware(firmware, name, card):
    """The boot loader takes any .bin in the root, so there may be only one."""
    others = [path for path in glob.glob(os.path.join(glob.escape(card), "*.[bB][iI][nN]"))
              if os.path.basename(path) != name]
    if others:
        sys.exit("There is another firmware on the card, remove it first: " + ", ".join(others))
    shutil.copyfile(firmware, os.path.join(card, name))
    print("The firmware is " + os.path.join(card, name))


def main(card, firmware=None, name=None):
    if not os.path.isdir(card):
        sys.exit("%s is no directory" % card)
    if firmware:
        copy_firmware(firmware, name, card)
    target = os.path.join(card, DIRECTORY)
    for name, data in files().items():
        path = os.path.join(target, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
    for name, source in PROGRAMS.items():
        subprocess.run(["petcat", "-w70", "-o", os.path.join(target, name), "--", source], check=True)
    os.sync()
    print("The test is in %s" % target)


if __name__ == "__main__":
    main(*sys.argv[1:])
