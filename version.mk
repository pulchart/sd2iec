# Version of this fork: <MAJOR>.<MINOR>[.<PATCHLEVEL>]<PRERELEASE>
# MINOR is the build number of the upstream tag this fork is based on,
# PATCHLEVEL is the revision (empty for now),
# +LCD is added to PRERELEASE for configs with CONFIG_LCD_DISPLAY, +OLED with CONFIG_LCD_WS0010.
# PRERELEASE must not be empty, the boot loader then flashes every build.
MAJOR = 1
MINOR = 208
PATCHLEVEL = 4
FIX =
PRERELEASE = -JPU

# Version of the boot loader, up to 4 characters. It changes only with the boot loader.
BOOTLOADER_VERSION = 1.0

# CI sets CI_SUFFIX (-pr<n>.<hash>, ...), it replaces -JPU. Capitals because
# the computer shows them as PETSCII, the file names in dist are small.
ifneq ($(CI_SUFFIX),)
PRERELEASE := $(shell echo '$(CI_SUFFIX)' | tr a-z A-Z)
endif
