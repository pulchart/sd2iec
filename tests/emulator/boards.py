"""The boards the emulator can run and what their firmware can do."""

import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# the board of this run, run.py starts one run for each board
BOARD = os.environ.get("EMU_BOARD", "larsp-oled")
FIRMWARE = os.environ.get("EMU_FIRMWARE", "obj-m1284p-%s/sd2iec.bin")

REASONS = {
    "LCD_DISPLAY": "no display",
    "LCD_WS0010": "no OLED",
    "FAST_SERIAL": "no fast serial bus",
    "CVT": "built without CVT",
    "XE5": "built without XE5",
    "XEB": "built without XEB",
    "MD_CONTAINERS": "built without containers",
}


def options(board):
    """Return the CONFIG_ options that are on, from the config and not the firmware."""
    with open(os.path.join(ROOT, "configs", "config-" + board)) as f:
        return set(re.findall(r"^CONFIG_(\w+)=y", f.read(), re.M))


OPTIONS = options(BOARD)


def only_on(board):
    """Run a slow test on one board, for code that is the same on all of them."""
    return unittest.skipUnless(BOARD == board, "slow tests run only on " + board)


def needs(option):
    """Skip a test or a class on boards without the option."""
    return unittest.skipUnless(option in OPTIONS,
                               REASONS.get(option, "built without CONFIG_" + option))
