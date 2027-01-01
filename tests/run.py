#!/usr/bin/env python3
"""Run the tests in tests/emulator for each board and report the results.

Each board and file of tests is a process, they run at the same time. GitHub shows the report as tables, their text
comes from the docstrings of the tests and their classes.
"""

import argparse
import concurrent.futures
import fnmatch
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
EMU = os.path.join(ROOT, "emulator")
MARKS = {"passed": ":white_check_mark:", "failed": ":x:", "known bug": ":warning:", "skipped": "-"}
# The suites with their title and files, each one is a job in .github/workflows/build.yml
SUITES = {
    "commands": ("Files, commands and settings", ["test_commands.py", "test_basic.py"]),
    "images": ("Disk images and swap lists", ["test_images.py", "test_change.py"]),
    "multidrive": ("Multiple drives", ["test_multidrive.py", "test_c128.py"]),
    "modes": ("Extension modes", ["test_modes.py"]),
    "loaders": ("Fast loaders", ["test_loaders.py", "test_loaders_timed.py", "test_loaders_clocked.py",
                                 "test_loaders_krill.py"]),
    "demos": ("Demo loaders", ["test_loaders_demos.py"]),
    "boot": ("Boot loader", ["test_boot.py"]),
    "robust": ("Power loss and full card", ["test_robust.py"]),
    "card-read": ("Card read errors and changes", ["test_card_read.py"]),
    "card-write": ("Card write errors", ["test_card_write.py"]),
}
WORST = [MARKS[r] for r in ("failed", "known bug", "passed", "skipped")]


class Result(unittest.TestResult):
    """Collects a dictionary for each test."""

    def __init__(self, verbose):
        super().__init__()
        self.verbose = verbose
        self.tests = {}
        self.started = 0

    def _get(self, test):
        return self.tests.setdefault(test.id(), {
            "text": (test.shortDescription() or test.id()).rstrip("."),
            "group": (type(test).__doc__ or type(test).__name__).splitlines()[0].rstrip("."),
            "each": getattr(getattr(test, getattr(test, "_testMethodName", ""), None), "each", None),
            "result": "passed", "details": [], "seconds": 0})

    def startTest(self, test):
        super().startTest(test)
        self.started = time.monotonic()
        self._get(test)

    def stopTest(self, test):
        super().stopTest(test)
        entry = self._get(test)
        entry["seconds"] = time.monotonic() - self.started
        if self.verbose:
            print("%-12s %-7s %s" % (os.environ["EMU_BOARD"], entry["result"], entry["text"]),
                  file=sys.stderr)

    def _failed(self, test, err):
        entry = self._get(test)
        entry["result"] = "failed"
        entry["details"].append(self._exc_info_to_string(err, test).rstrip())

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._failed(test, err)

    def addError(self, test, err):
        super().addError(test, err)
        self._failed(test, err)

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err:
            self._failed(test, err)
            self._get(test)["details"][-1] += "\n" + subtest._subDescription()

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        kind, found, text = reason.partition("known bug: ")
        if self._get(test)["result"] == "failed":       # in a subTest before
            return
        self._get(test).update(result="known bug" if found else "skipped",
                               details=[text or kind])


def run_file(name, patterns, verbose):
    """Run a file of tests for the board in EMU_BOARD, print the results as JSON."""
    loader = unittest.TestLoader()
    if patterns:
        loader.testNamePatterns = [p if "*" in p else "*%s*" % p for p in patterns]
    result = Result(verbose)
    loader.discover(EMU, pattern=name).run(result)
    json.dump(result.tests, sys.stdout)


def start_file(board, name, args, directory):
    """Run a file of tests for one board in a process of its own."""
    environment = {**os.environ, "EMU_BOARD": board, "EMU_FIRMWARE": args.firmware}
    if args.coverage or args.save_coverage:
        environment["EMU_COVERAGE"] = os.path.join(directory, "%s-%s" % (board, name))
        with open(environment["EMU_COVERAGE"], "wb") as f:
            f.truncate(0x10000)
    command = [sys.executable, "-B", os.path.abspath(__file__), "--child", name]
    command += ["-v"] * args.verbose + ["-k=" + p for p in args.k]
    done = subprocess.run(command, env=environment, stdout=subprocess.PIPE,
                          universal_newlines=True)
    if done.returncode:
        return {name: {"text": name + " did not run", "group": "Runner", "each": None,
                       "result": "failed", "details": ["see the output of the job"], "seconds": 0}}
    return json.loads(done.stdout)


def failures(results):
    """Return [(test, boards, output)], boards with the same output are together."""
    found = {}
    for board, tests in results.items():
        for test in tests.values():
            if test["result"] == "failed":
                name = "%s: %s" % (test["group"], test["text"])
                output = "\n\n".join(test["details"])
                found.setdefault((name, output), []).append(board)
    return [(name, boards, output) for (name, output), boards in found.items()]


def known_bugs(results):
    return sorted({test["details"][0] for tests in results.values()
                   for test in tests.values() if test["result"] == "known bug"})


def count(tests, result):
    return sum(test["result"] == result for test in tests)


def text_report(results, seconds):
    for name, boards, output in failures(results):
        print("\nFAILED %s (%s)\n%s" % (name, ", ".join(boards), output))
    for text in known_bugs(results):
        print("\nKNOWN BUG " + text)
    print(("\n%-12s" + "%11s" * len(MARKS)) % ("board", *MARKS))
    for board, tests in results.items():
        print(("%-12s" + "%11d" * len(MARKS))
              % (board, *(count(tests.values(), r) for r in MARKS)))
    print("\n%s in %.0f seconds" % ("FAILED" if failures(results) else "OK", seconds))


def markdown_report(results, seconds, title):
    boards = list(results)
    failed = failures(results)
    lines = ["## " + title, ""]
    lines += [":x: **%d of the tests failed**" % len(failed) if failed
              else ":white_check_mark: **All tests passed**", ""]
    lines += ["| board | %s |" % " | ".join(MARKS), "|---|" + "---:|" * len(MARKS)]
    lines += ["| %s | %s |" % (board, " | ".join(str(count(tests.values(), r)) for r in MARKS))
              for board, tests in results.items()]
    lines += ["", "The tests ran %.0f seconds." % seconds, ""]
    for name, on, output in failed:
        lines += ["<details open><summary>:x: <b>%s</b> (%s)</summary>" % (name, ", ".join(on)),
                  "", "```", output, "```", "</details>", ""]

    if known_bugs(results):
        lines += ["%s Known bugs of the firmware:" % MARKS["known bug"], ""]
        lines += ["- " + text for text in known_bugs(results)] + [""]

    lines += mode_tables(results)

    groups = {}
    reasons = set()
    for board, tests in results.items():
        for name, test in tests.items():
            if "shown" in test:
                continue
            row = groups.setdefault(test["group"], {}).setdefault(name, {"text": test["text"]})
            row[board] = MARKS[test["result"]]
            if test["result"] == "skipped":
                reasons.add("%s: %s" % (board, test["details"][0]))
    for group, rows in groups.items():
        marks = [mark for row in rows.values() for mark in row.values()]
        worst = next(mark for mark in WORST if mark in marks)
        lines += ["<details%s><summary>%s <b>%s</b> (%d)</summary>" % (
                      " open" if worst == MARKS["failed"] else "", worst, group, len(rows)),
                  "", "| test | %s |" % " | ".join(boards),
                  "|---|" + ":-:|" * len(boards)]
        lines += ["| %s | %s |" % (row["text"].replace("|", "\\|"),
                                   " | ".join(row.get(board, "-") for board in boards))
                  for row in rows.values()]
        lines += ["", "</details>", ""]
    if reasons:
        lines += ["<details><summary>Why tests were skipped</summary>", ""]
        lines += ["- " + reason for reason in sorted(reasons)] + ["", "</details>", ""]
    return "\n".join(lines) + "\n"


def mode_tables(results):
    """Return the tests of the extension modes with the modes in the columns.

    A cell has the worst result of all boards, the boards are in the list of failures.
    """
    tables = {"from": {}, "in": {}}
    for tests in results.values():
        for test in tests.values():
            text, label = test["each"] or ("", "")
            if text.startswith("XE{} "):
                table, row, column = "in", text[5:], label
            elif "from XE{}" in text and " to " in label:
                row, _, column = label.partition(" to ")
                table, row = "from", "%s: from `XE%s`" % (text.split(" from ")[0], row)
            else:
                continue
            cells = tables[table].setdefault(row.rstrip("."), {})
            cells.setdefault(column, set()).add(MARKS[test["result"]])
            test["shown"] = True
    lines = []
    for table, title in ("in", "In each mode"), ("from", "From one mode to another"):
        rows = tables[table]
        if not rows:
            continue
        columns = sorted({column for row in rows.values() for column in row})
        head = " | ".join(("to " if table == "from" else "") + "`XE%s`" % c for c in columns)
        lines += ["### " + title, "", "| | %s |" % head, "|---|" + ":-:|" * len(columns)]
        lines += ["| %s | %s |" % (row.replace("|", "\\|"), " | ".join(
                      next((mark for mark in WORST if mark in cells.get(c, ())), "")
                      for c in columns)) for row, cells in rows.items()]
        lines += [""]
    return lines


def write_summary(text):
    """Add the text to the page of the run on GitHub."""
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(text)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--boards", nargs="+", default=["larsp-oled"], metavar="BOARD")
    ap.add_argument("--firmware", default="obj-m1284p-%s/sd2iec.bin", metavar="PATH",
                    help="path of the firmware, %%s is the board")
    ap.add_argument("--coverage", action="store_true",
                    help="show which code ran, needs avr-addr2line and obj-*/sd2iec.elf")
    ap.add_argument("--save-coverage", metavar="DIR",
                    help="keep the coverage in DIR for tests/coverage.py")
    ap.add_argument("--suite", choices=SUITES, help="only the tests of this suite")
    ap.add_argument("-k", action="append", default=[], metavar="NAME",
                    help="only tests with NAME in their name")
    ap.add_argument("-v", dest="verbose", action="store_true", help="show each test")
    ap.add_argument("--child", metavar="FILE", help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.child:
        return run_file(args.child, args.k, args.verbose)

    for board in args.boards:
        if not os.path.exists(args.firmware % board):
            raise SystemExit("%s is missing" % (args.firmware % board))

    known = [name for suite in SUITES.values() for name in suite[1]]
    title, files = SUITES.get(args.suite, ("Tests", known))
    found = {f for f in os.listdir(EMU) if fnmatch.fnmatch(f, "test_*.py")}
    if found != set(known):
        raise SystemExit("not in SUITES or missing: " + " ".join(found ^ set(known)))

    started = time.monotonic()
    with tempfile.TemporaryDirectory() as directory:
        with concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as pool:
            jobs = {board: [pool.submit(start_file, board, name, args, directory)
                            for name in sorted(files)] for board in args.boards}
            results = {board: {test: result for job in parts for test, result in
                               job.result().items()} for board, parts in jobs.items()}
        seconds = time.monotonic() - started
        if not any(results.values()):
            raise SystemExit("no test has this name")
        text_report(results, seconds)
        write_summary(markdown_report(results, seconds, title))
        if args.save_coverage:
            shutil.copytree(directory, args.save_coverage, dirs_exist_ok=True)
        if args.coverage:
            import coverage
            text, markdown = coverage.report(directory, args.boards, args.firmware)
            print("\n" + text)
            write_summary(markdown)
    return 1 if failures(results) else 0


if __name__ == "__main__":
    sys.exit(main())
