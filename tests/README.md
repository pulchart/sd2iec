# Tests

| I want to | Test | I need |
|---|---|---|
| check a change of the firmware | [in the emulator](#test-in-the-emulator) | a PC |
| check my board, JiffyDOS or a fast loader | [on a C128](#test-on-a-c128) | a C128, an sd2iec and an SD card |

How the tests work inside is described in [For developers](#for-developers).

## Test in the emulator

1. Install the tools to [build the firmware](../README.md#build), and also a C compiler, Python 3.9 or newer, dosfstools, mtools and exfatprogs. On Fedora these are `gcc python3 dosfstools mtools exfatprogs`.
2. Run the tests:

   ```
   make test
   ```

3. The last lines show the result for each board. It must end with `OK`:

   ```
   board            passed     failed  known bug    skipped
   larsp-oled          171          0          0          0

   OK in 60 seconds
   ```

   A test that failed is shown above the table with its description and the reason. Skipped tests need something the board does not have, or they are slow and run only on `larsp-oled`.

Other ways to run them:

| Command | What it does |
|---|---|
| `make test TESTCONFIGS=larsp-oled` | tests only one board |
| `make test TESTS="-k load_star"` | runs only the tests with `load_star` in the name |
| `make test TESTS="--suite modes"` | runs only one suite: `commands`, `images`, `multidrive`, `modes`, `loaders`, `demos`, `boot`, `robust`, `card-read` or `card-write` |
| `make test TESTS="-v"` | shows each test when it is done |
| `make test TESTS="--coverage"` | shows how much of the firmware the tests ran |
| `make test-dist` | tests the firmware in `dist` and builds nothing |

The tests load and save with most of the fast loaders that have a description in `doc`, such as GEOS, Wheels, Epyx FastLoad, Final Cartridge III and the loaders of demos. The emulator plays the program on the C64 by that description. Where the firmware differs from it, the test follows the firmware and says so. The programs themselves are not run. The clock PCF8583 is emulated on `larsp`. JiffyDOS, the other clock chips and the parallel cable are not emulated. On `plus` the tests also load with Krill's loader over the fast serial bus of the C128, other programs that use this bus are not tested. Boards that are not wired like larsp, evo2 or plus can only be tested on real hardware.

## Test on a C128

The sd2iec must have address 8, and no other device may have address 9, 10 or 11. With a JiffyDOS ROM in the computer the programs use JiffyDOS for all transfers, and `@CD//SD2TEST` can be typed instead of the `OPEN` line.

### 1. Prepare the card on the PC

Put the card into the PC and run this with its mount point and the name of your board, the names are in the table of the [release builds](../README.md#builds). It needs `petcat` from VICE.

```
make test-card CARD=/run/media/user/CARD BOARD=larsp-oled
```

This builds the firmware, copies it to the card and writes the directory `SD2TEST`. The sd2iec takes the firmware from the card only if it has the [boot loader](../README.md#with-bootloader). Without `BOARD` only the directory is written, and the sd2iec keeps its firmware.

### 2. Run the first program on the C128

Put the card into the sd2iec and switch it on. When it is ready, type in C128 mode:

```
OPEN 1,8,15,"CD//SD2TEST":CLOSE 1
RUN"TEST"
```

The second line on the screen shows the version of the firmware. The last line must be `ALL OK`.

### 3. Run the second program

It tests two devices from `DRIVES.CFG` and a card change:

```
OPEN 1,8,15,"CD//SD2TEST":CLOSE 1
RUN"DRIVES"
```

Take the card out and put it back when the program asks for it, then press SPACE. The program shows the code of each key, SPACE is 32. The last line must be `ALL OK`. The program copies its own `DRIVES.CFG` to the card and deletes it at the end. If there is one already, it stops and changes nothing.

### 4. Try the rest by hand

| Do this | Expected |
|---|---|
| Hold NEXT until the red LED turns on | sd2iec sleeps, `DIRECTORY` gives `DEVICE NOT PRESENT` |
| Hold NEXT again | sd2iec wakes up, `DIRECTORY` works |
| Send `CD//SD2TEST/SWAP` and `XS:AUTOSWAP.LST` like the `CD` above, with JiffyDOS `@CD//SD2TEST/SWAP` and `@"XS:AUTOSWAP.LST"`, then press NEXT and PREV | `DIRECTORY` shows `SIDE 1` or `SIDE 2` in turn |
| Start a game or demo with its own fast loader | It loads and runs |

### 5. Clean up

Delete the directory `SD2TEST` from the card.

### If something fails

- A line with `FAIL` shows what was tested and the error message of the device. Please add it to a bug report, together with the version of the firmware.
- An error message of BASIC is a failure too.
- If you had to stop `DRIVES`, delete `DRIVES.CFG` from the root of the card.

## For developers

### Files

| File | Content |
|---|---|
| `emulator/test_basic.py` | files on FAT16 and FAT32, buttons, settings and card changes |
| `emulator/test_commands.py` | DOS commands, listings and files in the EEPROM |
| `emulator/test_modes.py` | the extension modes `XE0` to `XE5`: the name of a file on the card and on the C64 |
| `emulator/test_change.py` | changing between directories and disk images, swap lists and what the display shows |
| `emulator/test_images.py` | every disk image format and GEOS files |
| `emulator/test_multidrive.py` | several devices and drives, `DRIVES.CFG`, dual drives and containers |
| `emulator/test_loaders.py` | reading and writing sectors with the fast loaders of GEOS and Wheels |
| `emulator/test_loaders_timed.py` | fast loaders that send the bits at fixed times: ULoad, ELoad, GMA, TCS, Hypra-Load, Epyx FastLoad, Final Cartridge III, EXOS, Action Replay 6, Ultraboot and Wings of Fury |
| `emulator/test_loaders_clocked.py` | fast loaders that send the bits with the edges of a line: G.I. Joe, DreamLoad, Nippon, Sam's Journey and Another World |
| `emulator/test_loaders_demos.py` | fast loaders of demos with their own disk layout: Bitfire, BoozeLoader, Sparkle and Spindle |
| `emulator/test_loaders_krill.py` | the loader of Krill with its save code, and the code that keeps the device off the bus while another drive loads |
| `emulator/test_boot.py` | the boot loader: programming from cards with exFAT and FAT, power loss, damaged files |
| `emulator/test_robust.py` | full card, power cuts, writes that fail in a DOS command and damaged commands |
| `emulator/test_card_read.py` | reads that fail, the buttons after an error, and a card that is changed, does not answer or is missing |
| `emulator/test_card_write.py` | writes that fail in a directory, a disk image or on two partitions, and a card that is changed meanwhile |
| `emulator/test_c128.py` | the programs for the C128, followed in the emulator |
| `c128/test.bas`, `c128/drives.bas` | the programs for the C128 |
| `c128/card.py` | writes the card for the C128 |

`make test` follows the programs for the C128 too, so a wrong expectation is found before the card is used. `LOAD` in a program starts `test.bas` again from the first line, `X` tells it where to go on.

### Add a test

Write a method that starts with `test_` into one of the files above, it is found without any other change. A new `test_*.py` file also needs a place in `SUITES` of `run.py`, `make test` stops if it is missing there. The docstring is the text in the report, so every test needs one.

```python
def test_save_new(self):
    """Save a file next to another one."""
    dev = self.start({"OLD": b"\x01\x08old"})
    self.assertStatus(dev.save(8, "NEW", b"\x01\x08new"), 0)
    self.assertEqual(dev.load(8, "OLD"), b"\x01\x08old")
    self.assertEqual(self.card.read("NEW"), b"\x01\x08new")
```

`start` puts the files on a new card and switches the board on. The 8 is the device address, and `self.card` reads the files from the card without the firmware. Another `start()` without files switches the board off and on with the same card and EEPROM.

These helpers save a lot of code:

| Helper | Use |
|---|---|
| `@each(D64, D71)` | makes one test for each value, `{}` in the docstring shows it |
| `@needs("LCD_DISPLAY")` | skips the test on boards without this `CONFIG_` option |
| `@only_on("larsp-oled")` | runs a slow test on one board only |
| `with self.known_bug("text"):` | reports a bug of the firmware that is not fixed yet, and fails when it is fixed |

A new disk image format is a class in `emulator/images.py` with its tracks and its BAM. When it is in `FORMATS`, all tests of the image formats run with it. A new board that is wired like one of them is a name in `TESTCONFIGS` in the `Makefile`, its options are read from `configs`.

### The emulator

`emulator/emu.c` executes the instructions of an ATmega1284P at 8 MHz. It has an SD card, the EEPROM, an LCD, the two buttons and on `larsp` a PCF8583 clock whose time stands still, all wired like on the larsp board. With `-plus` it is the plus board at 16 MHz, without a display and with the fast serial bus. The computer on the other side of the bus uses the standard serial protocol, after `c128()` also the fast one.

The time in the emulator only runs while a command is executed. The result of a test therefore does not depend on the speed of the PC.

The emulator stops when the firmware does something it must not do, for example when it accesses an address behind the end of the RAM or sends an SD command with a wrong checksum. The test then fails and shows the reason with the address in the firmware. `avr-addr2line -e obj-m1284p-larsp-oled/sd2iec.elf <address>` finds the source line.

### CI

GitHub runs `make check-size` for every pull request and `make test-dist` for the suites that the change needs. Each suite of `SUITES` in `run.py` is a job with its own report, and a last job joins their coverage if the firmware was tested. `changes.py` chooses the suites by the changed files of the whole pull request:

| Change | Suites |
|---|---|
| only the boot loader, its version or its tests | `boot` |
| only the firmware or its tests | all except `boot` |
| something that both use, such as the emulator, the card driver, a header or the Makefile | all |
| only documents | none |

A push to `lcd` is chosen in the same way. It runs no tests if it is a merged pull request with the same files that passed. A pull request to another branch and a run started by hand do all. The page of the run shows

- the free flash and RAM of each firmware and boot loader,
- the result of each test on each board, with the output of the ones that failed,
- a table of the extension modes, with one column for each mode and all changes from one mode to another,
- the known bugs,
- the coverage with the functions that no test ran.

The firmware, the boot loaders and the `.elf` files can be downloaded there. The version of the firmware ends with the number of the pull request and the commit instead of `-JPU`, for example `V1.208.1-PR6.B15099C`, and the file names have it too. A build of `lcd` has `-LCD` and the commit.
