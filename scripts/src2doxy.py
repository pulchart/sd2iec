#!/usr/bin/env python3

# src2doxy.py - create doxygen-compatible comments from readable C source
# Copyright (C) 2008  Ingo Korb <ingo@akana.de>
# Copyright (C) 2027  Jaroslav Pulchart <jaroslav.pulchart@gmail.com>
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; version 2 of the License only.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 59 Temple Place, Suite 330, Boston, MA  02111-1307  USA
#
# This script parses a subset of kernel-doc style comments and rewrites
# them as something doxygen will understand.
"""Rewrite the comments of C sources in place, for doxygen."""

import re
import sys


def convert(path):
    """Return the lines of a file with comments for doxygen."""
    name = re.escape(path.rpartition("/")[2])
    comment = special = False
    first = False
    description, out = [], []
    with open(path, encoding="latin-1", newline="") as f:
        lines = f.read().split("\n")
    if not lines[-1]:
        lines.pop()
    for line in lines:
        # doxygen does not understand comments behind a variable. This also changes strings!
        line = re.sub(r"([^ \t]\s+)/// ", r"\1///< ", line.rstrip(), count=1)
        after = []
        if line == "/**":
            comment = special = first = True
            out.append("")
            continue
        comment = comment or line.startswith("/*")
        if comment:
            brief = re.search(name + r":\s+(.*).?\s*$", line)
            if line.endswith("*/"):
                comment = special = False
                after, description = description, []
            elif brief:
                description.append("\n/*! \\file %s\n * \\brief %s. */\n" % (path, brief.group(1)))
            if special and first:
                first = False
                text = re.match(r"\s*\*\s*((struct |union )?[^: \t]+):?\s+-?\s*(.*)\s*$", line)
                line = "/*! \\brief %s\n *" % (text.group(3) if text else "")
            elif special:
                line = re.sub(r"@([^: \t]+)\s*:\s+(.*)\s*$", r"\\param \1 \2", line, count=1)
        out += [line] + after
    return out


for path in sys.argv[1:]:
    text = "".join(line + "\n" for line in convert(path))
    with open(path, "w", encoding="latin-1", newline="") as f:
        f.write(text)
