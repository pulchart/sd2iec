#!/usr/bin/env python3
#
# Write the data for the boot loader into the firmware: device ID, version and CRC
#
#  Copyright (C) 2012-2022  Ingo Korb <ingo@akana.de>
#  Copyright (C) 2027  Jaroslav Pulchart <jaroslav.pulchart@gmail.com>
#  All rights reserved.
#
#  Redistribution and use in source and binary forms, with or without
#  modification, are permitted provided that the following conditions
#  are met:
#  1. Redistributions of source code must retain the above copyright
#     notice, this list of conditions and the following disclaimer.
#  2. Redistributions in binary form must reproduce the above copyright
#     notice, this list of conditions and the following disclaimer in the
#     documentation and/or other materials provided with the distribution.
#  3. Neither the name of the University nor the names of its contributors
#     may be used to endorse or promote products derived from this software
#     without specific prior written permission.
#
#  THIS SOFTWARE IS PROVIDED BY THE REGENTS AND CONTRIBUTORS ``AS IS'' AND
#  ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
#  IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
#  ARE DISCLAIMED.  IN NO EVENT SHALL THE REGENTS OR CONTRIBUTORS BE LIABLE
#  FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
#  DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS
#  OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION)
#  HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT
#  LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY
#  OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF
#  SUCH DAMAGE.
"""Fill a firmware up to its full length and write device ID, version and CRC for the boot loader into it."""

import argparse
import binascii
import os
import struct


def crc_avr(data):
    """Return the CRC that _crc_ccitt_update of avr-libc calculates."""
    crc = 0xffff
    for byte in data:
        byte ^= crc & 0xff
        byte = (byte ^ byte << 4) & 0xff
        crc = (byte << 8 | crc >> 8) ^ byte >> 4 ^ byte << 3
    return crc


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("arch", choices=("avr", "lpc17xx"))
    ap.add_argument("filename")
    ap.add_argument("length", type=lambda text: int(text, 0), help="full length of the firmware")
    ap.add_argument("devid", type=lambda text: int(text, 16), help="device ID, hexadecimal")
    ap.add_argument("version", type=lambda text: int(text, 16), help="hexadecimal, the lower 16 bits are used")
    args = ap.parse_args()

    if not os.path.exists(args.filename):
        raise SystemExit("ERROR: Input file >%s< does not exist" % args.filename)
    with open(args.filename, "rb") as f:
        data = bytearray(f.read())
    if len(data) > args.length:
        raise SystemExit("ERROR: Input file is longer than specified length")
    data = data.ljust(args.length, b"\xff")

    # places of the block, and the part of the firmware with a CRC
    if args.arch == "avr":
        places, start, end = [args.length - 8], 0, args.length - 2
    else:
        places, start, end = [0x100, 0x4100], 0x4000, args.length
    for place in places:
        struct.pack_into("<IHH", data, place, args.devid, args.version & 0xffff, 0)
    part = bytes(data[start:end])
    crc = crc_avr(part) if args.arch == "avr" else binascii.crc_hqx(part, 0xffff)
    for place in places:
        struct.pack_into("<H", data, place + 6, crc)

    with open(args.filename, "wb") as f:
        f.write(data)


if __name__ == "__main__":
    main()
