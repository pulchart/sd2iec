#!/usr/bin/env python3
"""Choose the suites for the changes since a commit, for the matrix in .github/workflows/build.yml.

The boot loader and the firmware are tested apart. A file that belongs to both or is not known here selects all suites.
"""

import json
import os
import re
import subprocess
import sys

from run import SUITES

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOOT, FIRMWARE = {"boot"}, set(SUITES) - {"boot"}
DOCUMENTS = r"doc/.*|.*\.md|README|NEWS|COPYING"


def git(*args):
    return subprocess.run(("git", "-C", ROOT) + args, check=True, stdout=subprocess.PIPE, text=True,
                          errors="replace").stdout


def loader_sources():
    """Return the sources of the boot loader without their suffix, from the Makefile."""
    with open(os.path.join(ROOT, "scripts/Makefile.main")) as f:
        names = re.search(r"^BOOTOBJ := \$\(patsubst [^,]*,[^,]*,(.*)\)$", f.read(), re.M).group(1)
    return {"src/" + name for name in names.split()}


def suites_of(path, lines):
    """Return the suites for a changed file, lines are the changed ones."""
    name, suffix = os.path.splitext(path)
    if re.fullmatch(DOCUMENTS, path):
        return set()
    if path in ("src/avr/bootloader.c", "tests/emulator/test_boot.py"):
        return BOOT
    if path == "version.mk" and lines and all("BOOTLOADER_VERSION" in line for line in lines):
        return BOOT
    if path.startswith("src/") and suffix in (".c", ".S") and name not in loader_sources():
        return FIRMWARE
    if re.fullmatch(r"tests/emulator/test_\w+\.py", path):
        return FIRMWARE
    return BOOT | FIRMWARE


def choose(base):
    """Return the suites for the changes from this commit to HEAD, all without a commit."""
    try:
        paths = git("diff", "--name-only", "--no-renames", "-z", base, "HEAD", "--").split("\0")[:-1]
    except subprocess.CalledProcessError:
        return set(SUITES)
    found = set()
    for path in paths:
        diff = git("diff", "--no-renames", "-U0", base, "HEAD", "--", path)
        found |= suites_of(path, re.findall(r"^[-+](?!--|\+\+)(.+)", diff, re.M))
    return found


if __name__ == "__main__":
    chosen = choose(sys.argv[1]) if sys.argv[1:] and sys.argv[1] else set(SUITES)
    print(json.dumps([{"suite": suite, "name": title} for suite, (title, _) in SUITES.items() if suite in chosen]))
