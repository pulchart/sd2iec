#!/usr/bin/env python3
#
#  sd2iec - SD/MMC to Commodore serial bus interface/controller
#  Copyright (C) 2007-2026  Ingo Korb <ingo@akana.de>
#  Copyright (C) 2027  Jaroslav Pulchart <jaroslav.pulchart@gmail.com>
#
#  Inspired by MMC2IEC by Lars Pontoppidan et al.
#
#  FAT filesystem access based on code from ChaN and Jim Brain, see ff.c|h.
#
#  This program is free software; you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation; either version 2 of the License, or
#  (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program; if not, write to the Free Software
#  Foundation, Inc., 59 Temple Place, Suite 330, Boston, MA  02111-1307  USA
"""Generate a Makefile include and autoconf.h from config files."""

import argparse
import os
import re
import sys
import time


def parse_config(files):
    """Return the name of the build and the dictionary of its settings."""
    name = prefix = ""
    items = {}
    for path in files:
        current = re.sub(r"^(add)?config-?", "", os.path.basename(path))
        with open(path, encoding="latin-1") as f:
            for number, line in enumerate(f, 1):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                key, found, value = (part.strip() for part in line.partition("="))
                if found and key == "NAME_OVERRIDE":
                    current = value.strip('"')
                elif found and key == "NAME_PREFIX":
                    prefix = value.strip('"')
                elif key.startswith("CONFIG_") and value.split("#")[0]:
                    items[key] = value.split("#")[0].strip()
                else:
                    print("Warning: Cannot parse line %d of file %s" % (number, path), file=sys.stderr)
        if current:
            name += "-" + current
    if prefix:
        name = "-" + prefix + name
    items["CONFFILES"] = " ".join(files)
    return name, items


def generate_files(files, header, makeinc):
    """Write the settings as C defines and as variables of make."""
    defines, variables = [], []
    for key, value in sorted(parse_config(files)[1].items()):
        if value.lower() == "n":
            continue
        if value.lower() == "y":
            defines.append("#define " + key)
            value = "y"
        else:
            defines.append("#define %s %s" % (key, '"%s"' % value if " " in value else value))
        variables.append(key + "=" + value)
    source = " generated from %s at %s" % (",".join(map(os.path.basename, files)), time.ctime())
    guard = re.sub(r"[^A-Z0-9]+", "_", os.path.basename(header).upper())
    with open(header, "w", encoding="latin-1") as f:
        f.write("// %s%s\n\n#ifndef %s\n#define %s\n\n" % (os.path.basename(header), source, guard, guard))
        f.write("\n".join(defines) + "\n\n#endif\n")
    with open(makeinc, "w", encoding="latin-1") as f:
        f.write("# %s%s\n\n" % (os.path.basename(makeinc), source))
        f.write("\n".join(variables) + "\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--confdata", action="store_true", help="print the name of the build and its config files")
    mode.add_argument("--genfiles", action="store_true", help="write the header and the include for make")
    ap.add_argument("--header", default="autoconf.h", metavar="FILE", help="name of the header")
    ap.add_argument("--makeinc", default="make.inc", metavar="FILE", help="name of the include for make")
    ap.add_argument("files", nargs="+", metavar="CONFIG", help="config files, a comma can separate them too")
    args = ap.parse_args()
    files = [name for names in args.files for name in names.split(",")]
    try:
        if args.genfiles:
            generate_files(files, args.header, args.makeinc)
        else:
            name, items = parse_config(files)
            print(items.get("CONFIG_MCU", "").replace("atmega", "m") + name, items["CONFFILES"])
    except OSError as error:
        raise SystemExit("Can't open %s: %s" % (error.filename, error.strerror))


if __name__ == "__main__":
    main()
