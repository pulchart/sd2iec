# Notes for changes in this repository

## Build and test
- `make CONFIG=configs/config-<board>` builds one board.
- `make test` runs the tests in the emulator, `make test TESTS="-k name"` only some of them.
- `make check-size` builds all release boards and rewrites `dist/`. Run it after every change in `src/`, some boards have only a few hundred bytes of flash left.

## Firmware
- Variables shared with an interrupt must be `volatile`, the builds use link time optimisation.
- The EEPROM settings keep their offsets in every build, new ones go to the end of the struct in `src/eeprom-conf.c`.
- An error must set the error channel with `set_error`. A return value alone looks like success to the computer.
- A new feature gets its own `CONFIG_` option, described in `configs/config-example`.

## Working rules
- Do not guess. Check a claim in the code, in `doc` or with a run before you write it down, and say what was not checked.
- Fix the cause of a bug, not its effect. If that is not possible, say why.
- Fix a bug you find now, with a test. If the fix looks too large, try a small version before you ask.

## Tests
- The tests must be reliable enough that nobody has to repeat them by hand. Fix a test that proves nothing, fails at random or passes without the code it is for.
- A bug fix comes with a test that fails without it.
- Take the expected result from the README, from `doc` or from a real drive, not from what the firmware does. If a fast loader works differently from its description in `doc`, say so in the test.
- How to add a test is described in `tests/README.md`.

## Documentation
- A new command or option is described in `README.md` and `README`.
- An option turned on or off in a release config also changes the table of the release builds in `README.md`.
- Source files are ASCII only.

## Pull requests and release notes
- Show each change the user can see with a short example, the command and its answer `before:` and `after:`. A new feature needs only the result.
- Take both answers from a real run, the old one from the target branch or the last release.
- Release notes list only what changed since the last release, not the bugs of features that were never released.
