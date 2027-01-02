#!/usr/bin/env python3
"""Write the checksum of the first seven vectors into the eighth, the boot ROM of the LPC17xx checks it."""

import struct
import sys

if len(sys.argv) != 2:
    raise SystemExit("Usage: %s binfile" % sys.argv[0])
with open(sys.argv[1], "r+b") as f:
    vectors = f.read(4 * 7)
    if len(vectors) != 4 * 7:
        raise SystemExit("Short read from file")
    f.write(struct.pack("<I", -sum(struct.unpack("<7I", vectors)) & 0xffffffff))
