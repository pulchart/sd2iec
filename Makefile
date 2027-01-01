# Hey Emacs, this is a -*- makefile -*-

ifndef CONFIG
  CONFIG = config
  # targets like dist and test need no config
  QUIET  := 2>/dev/null
endif

CONFDATA     := $(shell scripts/configparser.pl --confdata $(CONFIG) $(QUIET))
CONFIGSUFFIX := $(word 1,$(CONFDATA))
OBJDIR       := obj-$(CONFIGSUFFIX)
CONFFILES    := $(wordlist 2,99,$(CONFDATA))

ifndef CONFFILES
.PHONY: missing_conf
missing_conf:
	@echo "ERROR: Please use $(MAKE) CONFIG=... to specify at least one config file."
	@echo "   (if you did, at least one file seems to be missing)"
endif

export CONFIGSUFFIX CONFIG OBJDIR

# Enable verbose compilation with "make V=1"
ifdef V
 Q :=
 E := @:
else
 Q := @
 E := @echo
endif

all: $(OBJDIR) $(OBJDIR)/make.inc
	$(Q)$(MAKE) --no-print-directory -f scripts/Makefile.main

$(OBJDIR)/make.inc: $(CONFFILES) | $(OBJDIR)
	$(E) "  CONFIG $(CONFFILES)"
	$(Q)scripts/configparser.pl --genfiles --makeinc $(OBJDIR)/make.inc --header $(OBJDIR)/autoconf.h $(CONFIG)

$(OBJDIR):
	$(E) "  MKDIR  $(OBJDIR)"
	-$(Q)mkdir $(OBJDIR)

copy clean fuses program delete-eeprom: FORCE | $(OBJDIR) $(OBJDIR)/make.inc
	$(Q)$(MAKE) --no-print-directory -f scripts/Makefile.main $@

FORCE: ;

# "make dist" builds every config in DISTCONFIGS into dist/ as
# sd2iec-<version>-<mcu>-<config>.bin, the version is set in version.mk
include version.mk

DISTCONFIGS ?= uIEC uIEC3 larsp plus sw1 sw2 evo2 larsp-lcd evo2-lcd larsp-oled evo2-oled petSD+ cbmSDmini
DISTNAME    := sd2iec-$(MAJOR).$(MINOR)$(if $(PATCHLEVEL),.$(PATCHLEVEL))$(shell echo '$(PRERELEASE)' | tr A-Z a-z)

.PHONY: dist
dist:
	$(Q)mkdir -p dist
	$(Q)for c in $(DISTCONFIGS); do \
	  cfg=configs/config-$$c; \
	  suffix=$$(scripts/configparser.pl --confdata $$cfg | cut -d' ' -f1); \
	  rm -rf obj-$$suffix; \
	  $(MAKE) --no-print-directory CONFIG=$$cfg || exit 1; \
	  cp obj-$$suffix/sd2iec.bin dist/$(DISTNAME)-$$suffix.bin || exit 1; \
	  echo "  DIST   dist/$(DISTNAME)-$$suffix.bin"; \
	done

# "make check-size" builds dist and fails when a build outgrows its flash or
# leaves too little RAM for the stack, the limits are in scripts/check-size.py
.PHONY: check-size
check-size: dist
	$(Q)dirs=""; \
	for c in $(DISTCONFIGS); do \
	  dirs="$$dirs obj-$$(scripts/configparser.pl --confdata configs/config-$$c | cut -d' ' -f1)"; \
	done; \
	scripts/check-size.py $$dirs

# "make test" runs the firmware of the TESTCONFIGS boards in an emulator, see
# tests/README.md. TESTS="-k name" runs only the tests with that name.
TESTCONFIGS := larsp larsp-lcd larsp-oled evo2 evo2-lcd evo2-oled plus
HOSTCC      ?= cc
PYTHON      ?= python3
RUNTESTS     = $(PYTHON) -B tests/run.py --boards $(TESTCONFIGS)

.PHONY: test
test: obj-emu/emu
	$(Q)for c in $(TESTCONFIGS); do \
	  $(MAKE) --no-print-directory CONFIG=configs/config-$$c || exit 1; \
	done
	$(Q)$(RUNTESTS) $(TESTS)

# "make test-dist" runs the same tests with the files in dist and builds nothing
.PHONY: test-dist
test-dist: obj-emu/emu
	$(Q)$(RUNTESTS) --firmware 'dist/$(DISTNAME)-m1284p-%s.bin' $(TESTS)

# "make test-coverage DIR=<directory>" joins the runs saved with --save-coverage
.PHONY: test-coverage
test-coverage:
	$(Q)$(PYTHON) -B tests/coverage.py $(DIR) --boards $(TESTCONFIGS) \
	  --firmware 'dist/$(DISTNAME)-m1284p-%s.bin'

# "make test-card CARD=<mount point> BOARD=<config>" writes the firmware and the
# test for the C128 to a card, without BOARD only the test, see tests/README.md
.PHONY: test-card
test-card:
	$(if $(CARD),,$(error CARD is not set, see tests/README.md))
ifdef BOARD
	$(if $(wildcard configs/config-$(BOARD)),,$(error there is no configs/config-$(BOARD)))
	$(Q)$(MAKE) --no-print-directory CONFIG=configs/config-$(BOARD)
	$(Q)suffix=$$(scripts/configparser.pl --confdata configs/config-$(BOARD) | cut -d' ' -f1); \
	$(PYTHON) -B tests/c128/card.py "$(CARD)" obj-$$suffix/sd2iec.bin $(DISTNAME)-$$suffix.bin
else
	$(Q)$(PYTHON) -B tests/c128/card.py "$(CARD)"
endif

obj-emu/emu: tests/emulator/emu.c
	$(E) "  HOSTCC $<"
	$(Q)mkdir -p obj-emu
	$(Q)$(HOSTCC) -O2 -Wall -Wextra -o $@ $<

# "make dist-bootloader" downloads the AVR bootloader hex files into dist/
BOOTLOADER_VERSION ?= 0.4.1
BOOTLOADER_URL     ?= https://sd2iec.de/bootloader/newboot-$(BOOTLOADER_VERSION)-binaries.zip

.PHONY: dist-bootloader
dist-bootloader:
	$(Q)mkdir -p dist
	$(E) "  GET    $(BOOTLOADER_URL)"
	$(Q)curl -fsSL -o dist/newboot.zip $(BOOTLOADER_URL)
	$(Q)unzip -o -q -j dist/newboot.zip '*.hex' -d dist
	$(Q)rm -f dist/newboot.zip
