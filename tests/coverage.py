#!/usr/bin/env python3
"""Show which lines and functions of the firmware the tests ran.

run.py --coverage calls it for one run. As a program it joins the runs that
were saved with run.py --save-coverage in one directory.

The emulator notes each executed address, avr-addr2line knows the source line
and the function of it. A line counts if one of its instructions ran on one of
the boards. A line the compiler removed is not counted at all.
"""

import argparse
import collections
import glob
import os
import subprocess


def source_lines(elf):
    """Return [(file, function, line)] for each word of the flash, None if unknown."""
    sizes = subprocess.run(["avr-size", "-A", elf], check=True, stdout=subprocess.PIPE,
                           universal_newlines=True).stdout
    size = next(int(line.split()[1]) for line in sizes.splitlines() if line.startswith(".text"))
    addresses = "".join("%x\n" % address for address in range(0, size, 2))
    done = subprocess.run(["avr-addr2line", "-f", "-e", elf], input=addresses, check=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True)
    if done.stderr:     # too old for this .elf, the lines would be wrong
        raise SystemExit(done.stderr.splitlines()[0])
    out = done.stdout.splitlines()
    result = []
    for function, place in zip(out[::2], out[1::2]):
        path, _, line = place.partition(":")
        line = line.split(" ")[0]
        _, found, name = path.rpartition("/src/")
        result.append((name, function, int(line)) if found and line.isdigit() else None)
    return result


def percent(rows):
    done, lines = sum(row[0] for row in rows), sum(row[1] for row in rows)
    return "%d%% (%d of %d lines)" % (100 * done // lines, done, lines)


def is_same_build(elf, firmware):
    code = subprocess.run(["avr-objcopy", "-O", "binary", "-j", ".text", elf, "/dev/stdout"],
                          check=True, stdout=subprocess.PIPE).stdout
    with open(firmware, "rb") as f:
        return f.read(len(code)) == code


def report(directory, boards, firmware):
    """Return the report as text and as markdown."""
    ran = collections.defaultdict(set)      # file: lines
    known = collections.defaultdict(set)
    functions = collections.defaultdict(lambda: collections.defaultdict(bool))
    for board in boards:
        elf = "obj-m1284p-%s/sd2iec.elf" % board
        if not os.path.exists(elf) or not is_same_build(elf, firmware % board):
            raise SystemExit("%s is not from the same build as %s" % (elf, firmware % board))
        executed = 0
        saved = glob.glob(os.path.join(glob.escape(directory), board + "-test_*.py"))
        if not saved:
            raise SystemExit("no coverage of " + board)
        for path in saved:
            with open(path, "rb") as f:
                executed |= int.from_bytes(f.read(), "big")
        executed = executed.to_bytes(0x10000, "big")
        for done, place in zip(executed, source_lines(elf)):
            if not place:
                continue
            name, function, line = place
            known[name].add(line)
            functions[name][function] |= bool(done)
            if done:
                ran[name].add(line)

    rows = sorted(((len(ran[name]), len(lines), name) for name, lines in known.items()),
                  key=lambda row: (row[0] / row[1], row[2]))
    others = [row for row in rows
              if not row[2].startswith(("fl-", "avr/fastloader", "fastloader"))]
    summary = "%s of the firmware ran, %s without the fast loaders" % (
        percent(rows), percent(others))
    markdown = ["## Coverage", "", "**%s**" % summary, "",
                "<details><summary>Files, the least tested first</summary>", "",
                "| file | lines that ran | of | | functions that never ran |",
                "|---|---:|---:|---:|---|"]
    for done, lines, name in rows:
        missing = sorted(f for f, hit in functions[name].items() if not hit)
        markdown.append("| %s | %d | %d | %d%% | %s |" % (
            name, done, lines, 100 * done // lines, ", ".join("`%s`" % f for f in missing)))
    markdown += ["", "</details>", ""]
    return summary, "\n".join(markdown)


def main():
    ap = argparse.ArgumentParser(description="Show which code the saved runs executed.")
    ap.add_argument("directory")
    ap.add_argument("--boards", nargs="+", required=True, metavar="BOARD")
    ap.add_argument("--firmware", required=True, metavar="PATH")
    args = ap.parse_args()
    text, markdown = report(args.directory, args.boards, args.firmware)
    print(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(markdown)


if __name__ == "__main__":
    main()
