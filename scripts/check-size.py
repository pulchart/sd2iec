#!/usr/bin/env python3
"""Check that the sd2iec builds stay inside their flash and RAM limits.

Usage: check-size.py obj-<suffix> [obj-<suffix> ...]
"""

import argparse
import os
import re
import subprocess
import sys

# Lowering any of these limits must be a deliberate decision.
# flash_margin: minimum free flash in bytes (BINARY_LENGTH - Program)
# ram_free: minimum free RAM in bytes (RAM size - RAM use), the room left for the stack
LIMITS = {
    "atmega1284p": {"flash_margin": 32, "ram_free": 896},
    "atmega1281":  {"flash_margin": 32, "ram_free": 1248},
}

# internal RAM size in bytes
RAM_SIZE = {
    "atmega1284p": 16384,
    "atmega1281": 8192,
}

# internal flash size in bytes, the boot loader has the part behind BINARY_LENGTH
FLASH_SIZE = 0x20000

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VARIABLES_MK = os.path.join(ROOT, "scripts", "avr", "variables.mk")


def flash_limits():
    """Return {mcu: BINARY_LENGTH} parsed from scripts/avr/variables.mk."""
    result = {}
    mcu = None
    with open(VARIABLES_MK) as f:
        for line in f:
            m = re.match(r"\s*(?:else\s+)?ifeq\s*\(\$\(MCU\),\s*(\w+)\)", line)
            if m:
                mcu = m.group(1)
                continue
            m = re.match(r"\s*BINARY_LENGTH\s*=\s*(0x[0-9a-fA-F]+|\d+)", line)
            if m and mcu:
                result[mcu] = int(m.group(1), 0)
    return result


def build_mcu(objdir):
    """Return CONFIG_MCU of a build from its make.inc."""
    with open(os.path.join(objdir, "make.inc")) as f:
        for line in f:
            m = re.match(r"CONFIG_MCU\s*=\s*(\w+)", line)
            if m:
                return m.group(1)
    raise SystemExit("%s: CONFIG_MCU not found in make.inc" % objdir)


def section_sizes(elf):
    """Return {section: size} from avr-size -A."""
    out = subprocess.run(["avr-size", "-A", elf], check=True,
                         stdout=subprocess.PIPE, universal_newlines=True).stdout
    sizes = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[1].isdigit():
            sizes[parts[0]] = int(parts[1])
    return sizes


def used(elf):
    """Return the bytes of flash and RAM that a program uses."""
    sec = section_sizes(elf)
    data = sec.get(".data", 0)
    return sec.get(".text", 0) + sec.get(".boot_version", 0) + data, data + sec.get(".bss", 0) + sec.get(".noinit", 0)


def report(title, header, rows):
    """Print a table, return it as Markdown."""
    table = [header] + [tuple(map(str, row)) for row in rows]
    width = [max(map(len, column)) for column in zip(*table)]
    for first, *rest in table:
        print("  ".join([first.ljust(width[0])] + [text.rjust(w) for text, w in zip(rest, width[1:])]))
    print()
    lines = ["| %s |" % " | ".join(row) for row in table]
    return "\n".join(["### " + title, "", lines[0], "|---" + "|---:" * (len(header) - 1) + "|"] + lines[1:]) + "\n\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("objdirs", nargs="+", help="obj-* build directories")
    ap.add_argument("--extra-flash-margin", type=int, default=0, metavar="N",
                    help="add N bytes to the minimum free flash (to test the check)")
    ap.add_argument("--extra-ram-margin", type=int, default=0, metavar="N",
                    help="add N bytes to the minimum free RAM (to test the check)")
    args = ap.parse_args()

    flash = flash_limits()
    rows = []
    loaders = {}        # boards with the same file are in one row
    violations = []
    for objdir in args.objdirs:
        name = os.path.basename(os.path.normpath(objdir))
        mcu = build_mcu(objdir)
        if mcu not in flash or mcu not in RAM_SIZE or mcu not in LIMITS:
            violations.append("%s: no limits for %s" % (name, mcu))
            continue
        program, ram = used(os.path.join(objdir, "sd2iec.elf"))
        free_flash = flash[mcu] - program
        free_ram = RAM_SIZE[mcu] - ram
        min_flash = LIMITS[mcu]["flash_margin"] + args.extra_flash_margin
        min_ram = LIMITS[mcu]["ram_free"] + args.extra_ram_margin
        rows.append((name, "%d / %d" % (program, flash[mcu]), free_flash, free_ram))
        if program > flash[mcu]:
            violations.append("%s: program %d exceeds flash limit %d by %d bytes"
                              % (name, program, flash[mcu], program - flash[mcu]))
        elif free_flash < min_flash:
            violations.append("%s: free flash %d is below minimum %d"
                              % (name, free_flash, min_flash))
        if free_ram < min_ram:
            violations.append("%s: free RAM %d is below minimum %d"
                              % (name, free_ram, min_ram))

        loader = os.path.join(objdir, "sd2iec-bootloader")
        if os.path.exists(loader + ".hex"):
            with open(loader + ".hex") as f:
                loaders.setdefault((mcu, f.read()), []).append((name.split("-", 2)[-1], loader + ".elf"))

    header = ("program / limit", "free flash", "free RAM")
    text = report("Firmware", ("build",) + header, rows)
    if loaders:
        rows = []
        for (mcu, _), boards in loaders.items():
            program, ram = used(boards[0][1])
            limit = FLASH_SIZE - flash[mcu]
            rows.append((", ".join(board for board, _ in boards), "%d / %d" % (program, limit),
                         limit - program, RAM_SIZE[mcu] - ram))
        text += report("Boot loaders", ("boards",) + header, rows)
    for v in violations:
        print("FAIL " + v)

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.writelines("**FAIL** %s\n\n" % v for v in violations)
            f.write(text)
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
