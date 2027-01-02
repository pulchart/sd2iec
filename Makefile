# Hey Emacs, this is a -*- makefile -*-

ifndef CONFIG
  CONFIG = config
  # targets like dist and test need no config
  QUIET  := 2>/dev/null
endif

CONFDATA     := $(shell scripts/configparser.py --confdata $(CONFIG) $(QUIET))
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
	$(Q)scripts/configparser.py --genfiles --makeinc $(OBJDIR)/make.inc --header $(OBJDIR)/autoconf.h $(CONFIG)

$(OBJDIR):
	$(E) "  MKDIR  $(OBJDIR)"
	-$(Q)mkdir $(OBJDIR)

copy clean fuses program delete-eeprom bootloader: FORCE | $(OBJDIR) $(OBJDIR)/make.inc
	$(Q)$(MAKE) --no-print-directory -f scripts/Makefile.main $@

FORCE: ;

# "make dist" builds every config in DISTCONFIGS into dist/ as
# sd2iec-<version>-<mcu>-<config>.bin, the version is set in version.mk.
# The boot loader has its own version and is the same for all larsp and evo2 boards.
include version.mk

DISTCONFIGS ?= uIEC uIEC3 larsp plus sw1 sw2 evo2 larsp-lcd evo2-lcd larsp-oled evo2-oled petSD+ cbmSDmini
DISTNAME    := sd2iec-$(MAJOR).$(MINOR)$(if $(PATCHLEVEL),.$(PATCHLEVEL))$(shell echo '$(PRERELEASE)' | tr A-Z a-z)

# fails when two files differ
SAME = import filecmp, sys; assert filecmp.cmp(*sys.argv[1:], shallow=False), 'the files differ'

.PHONY: dist
dist:
	$(Q)mkdir -p dist
	$(Q)done=; \
	for c in $(DISTCONFIGS); do \
	  cfg=configs/config-$$c; \
	  suffix=$$(scripts/configparser.py --confdata $$cfg | cut -d' ' -f1); \
	  rm -rf obj-$$suffix; \
	  $(MAKE) --no-print-directory CONFIG=$$cfg || exit 1; \
	  cp obj-$$suffix/sd2iec.bin dist/$(DISTNAME)-$$suffix.bin || exit 1; \
	  echo "  DIST   dist/$(DISTNAME)-$$suffix.bin"; \
	  $(MAKE) --no-print-directory CONFIG=$$cfg bootloader || exit 1; \
	  hex=dist/sd2iec-bootloader-$(BOOTLOADER_VERSION)-$$(echo $$suffix | sed -e 's/evo2/larsp/' -e 's/-larsp-.*/-larsp/').hex; \
	  case "$$done " in \
	    *" $$hex "*) $(PYTHON) -c "$(SAME)" obj-$$suffix/sd2iec-bootloader.hex $$hex || exit 1 ;; \
	    *) cp obj-$$suffix/sd2iec-bootloader.hex $$hex || exit 1; echo "  DIST   $$hex" ;; \
	  esac; \
	  done="$$done $$hex"; \
	done

# "make check-size" builds dist and fails when a build outgrows its flash or
# leaves too little RAM for the stack, the limits are in scripts/check-size.py
.PHONY: check-size
check-size: dist
	$(Q)dirs=""; \
	for c in $(DISTCONFIGS); do \
	  dirs="$$dirs obj-$$(scripts/configparser.py --confdata configs/config-$$c | cut -d' ' -f1)"; \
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
	  $(MAKE) --no-print-directory CONFIG=configs/config-$$c bootloader || exit 1; \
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
	$(Q)suffix=$$(scripts/configparser.py --confdata configs/config-$(BOARD) | cut -d' ' -f1); \
	$(PYTHON) -B tests/c128/card.py "$(CARD)" obj-$$suffix/sd2iec.bin $(DISTNAME)-$$suffix.bin
else
	$(Q)$(PYTHON) -B tests/c128/card.py "$(CARD)"
endif

obj-emu/emu: tests/emulator/emu.c
	$(E) "  HOSTCC $<"
	$(Q)mkdir -p obj-emu
	$(Q)$(HOSTCC) -O2 -Wall -Wextra -o $@ $<
