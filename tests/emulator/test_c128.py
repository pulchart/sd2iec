"""Follow the programs of the test on a C128, see tests/README.md."""

import contextlib
import os
import re
import sys

from sd2iec import BusError, TestCase

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "c128"))
import card  # noqa: E402


class C128(TestCase):
    """The programs of the test on a C128."""

    def follow(self, source, files):
        self.dev = self.start(files)
        self.channels = {}
        self.memory = b""
        self.error = None
        self.created = False
        with open(source) as f:
            self.lines = [(int(number), text) for number, text in
                          (line.rstrip("\n").split(" ", 1) for line in f)]
        self.run_lines(0)

    def run_lines(self, start):
        """Run the lines from start to RETURN or END."""
        for number, text in self.lines:
            if number < start:
                continue
            with self.subTest(line=number):
                for statement in re.findall(r'(?:"[^"]*"|[^:"])+', text):
                    if match := re.match(r"if (e=63|e=30|e|c) then (.*)", statement):
                        if not {"e=63": self.error == 63, "e=30": self.error == 30, "e": self.error,
                                "c": self.created}[match[1]]:
                            break
                        statement = match[2]
                        if statement.isdigit():
                            self.run_lines(int(statement))
                            return
                    if match := re.match(r"goto (\d+)", statement):
                        self.run_lines(int(match[1]))
                        return
                    if statement in ("return", "end"):
                        return
                    self.run_statement(statement)

    def run_statement(self, text):
        """Only what the programs do with the device, the rest is ignored."""
        if match := re.match(r"open (\d+),(\d+),15", text):
            self.channels[match[1]] = int(match[2]), 15
        elif match := re.match(r'open (\d+),(\d+),(\d+)(?:,"(.*)")?', text):
            self.channels[match[1]] = int(match[2]), int(match[3])
            if match[4]:
                self.dev.open(*self.channels[match[1]], match[4].upper())
        elif match := re.match(r"print#(\d+),(.*)", text):
            parts = re.findall(r'"([^"]*)"|chr\$\((\d+)\)', match[2])
            self.dev.write(*self.channels[match[1]],
                           "".join(chr(int(n)) if n else s.upper() for s, n in parts) + "\r")
        elif match := re.match(r"input#(\d+)", text):
            self.error = int(self.dev.status(self.channels[match[1]][0]).split(",")[0])
        elif match := re.match(r"get#(\d+)", text):
            self.text = self.dev.read(*self.channels[match[1]])
        elif text.startswith("k=(left$(l$"):
            self.assertRegex(self.text, rb"(?s)^\0\x05CPRT\x02.*\0\x67HELLO\r\0\xe7$")
        elif match := re.match(r"close (\d+)", text):
            dev, channel = self.channels[match[1]]
            if channel != 15:
                self.dev.close(dev, channel)
        elif match := re.match(r"sleep (\d+)", text):
            self.dev.run(int(match[1]) * 1000)
        elif match := re.match(r'load"(.*)",(\d+),1|bload"(.*)",u(\d+)', text):
            self.memory = self.dev.load(int(match[2] or match[4]),
                                        (match[1] or match[3]).upper())[2:]
        elif match := re.match(r'bsave"(.*)",u(\d+)', text):
            dev = int(match[2])
            self.dev.open(dev, 1, match[1].upper())
            with contextlib.suppress(BusError):     # not accepted if the open failed
                self.dev.write(dev, 1, card.program(self.memory))
            self.dev.close(dev, 1)
        elif match := re.match(r"k=\(e=(\d+)\)", text):
            self.assertEqual(self.error, int(match[1]))
        elif match := re.match(r"k=\(peek\(m\)=(\d+)\)", text):
            self.assertEqual(self.memory[0], int(match[1]))
        elif text == "gosub 700":
            self.assertEqual(self.memory, card.BIG)
        elif match := re.match(r"gosub (\d+)", text):
            self.run_lines(int(match[1]))
        elif text == "c=1":
            self.created = True
        elif text.startswith("getkey"):
            self.dev.insert_card(False)
            self.dev.run(500)
            self.dev.insert_card(True)
            self.dev.run(2000)

    @staticmethod
    def files():
        return {"%s/%s" % (card.DIRECTORY, name): data for name, data in card.files().items()}

    def test_program(self):
        """Follow test.bas."""
        self.follow(card.PROGRAMS["TEST"], self.files())

    def test_drives_program(self):
        """Follow drives.bas, it copies DRIVES.CFG and deletes it again."""
        self.follow(card.PROGRAMS["DRIVES"], self.files())
        self.assertTrue(self.created)
        self.assertNotIn("DRIVES.CFG", self.card.listing())

    def test_drives_program_with_own_file(self):
        """drives.bas leaves a DRIVES.CFG that is already on the card."""
        own = b"8:0 = //\r\n"
        self.follow(card.PROGRAMS["DRIVES"], {**self.files(), "DRIVES.CFG": own})
        self.assertFalse(self.created)
        self.assertEqual(self.card.read("DRIVES.CFG"), own)
