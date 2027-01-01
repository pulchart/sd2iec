/* sd2iec - SD/MMC to Commodore serial bus interface/controller
   Copyright (C) 2026-2027  Jaroslav Pulchart <jaroslav.pulchart@gmail.com>

   This program is free software; you can redistribute it and/or modify
   it under the terms of the GNU General Public License as published by
   the Free Software Foundation; version 2 of the License only.

   This program is distributed in the hope that it will be useful,
   but WITHOUT ANY WARRANTY; without even the implied warranty of
   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
   GNU General Public License for more details.

   You should have received a copy of the GNU General Public License
   along with this program; if not, write to the Free Software
   Foundation, Inc., 59 Temple Place, Suite 330, Boston, MA  02111-1307  USA


   bootloader.c: Boot loader that programs the firmware from a card with exFAT, FAT32 or FAT16

   It takes a .bin for this board from the root directory and programs it if
   it is not the firmware in the flash. With several files the highest version
   wins, then the newest date. The card is never written.

   Page 0 is erased first and programmed last, after the rest is verified.
   So an interrupted update leaves no firmware that starts, and the boot
   loader tries again until there is a card with a good file.

*/

#include "config.h"
#include <avr/boot.h>
#include <avr/interrupt.h>
#include <avr/pgmspace.h>
#include <avr/wdt.h>
#include <string.h>
#include <util/crc16.h>
#ifdef CLOCK_PRESCALE
#  include <avr/power.h>
#endif
#include "bus.h"
#include "diskio.h"
#include "sdcard.h"
#include "spi.h"
#include "timer.h"
#include "uart.h"

#define SECTOR_SIZE   512
#define FILE_SECTORS  (BINARY_LENGTH / SECTOR_SIZE)

/* End of the firmware, written by crcgen-avr.pl */
typedef struct {
  uint32_t devid;
  uint16_t version;
  uint16_t crc;
} footer_t;

/* Reads the sectors of a file or directory one after the other */
typedef struct {
  uint32_t cluster;
  uint32_t sector;
  uint32_t left;                /* sectors in this cluster */
  uint8_t  contiguous;
} chain_t;

/* The boot sector of an exFAT volume */
typedef struct {
  uint8_t  jump[3];
  uint8_t  name[8];
  uint8_t  zero[69];
  uint32_t fat_offset;
  uint32_t fat_length;
  uint32_t heap_offset;
  uint32_t clusters;
  uint32_t root;
  uint8_t  unused[8];
  uint8_t  sector_shift;
  uint8_t  cluster_shift;
} volume_t;

/* The boot sector of a FAT volume */
typedef struct {
  uint8_t  jump[11];
  uint16_t sector_size;
  uint8_t  cluster_size;
  uint16_t reserved;
  uint8_t  fats;
  uint16_t root_entries;        /* 0: FAT32 */
  uint16_t sectors;
  uint8_t  media;
  uint16_t fat_length;
  uint8_t  unused[8];
  uint32_t sectors_long;
  uint32_t fat_length_long;
  uint8_t  unused2[4];
  uint32_t root;
} fat_volume_t;

/* Directory entries: file (0x85), stream (0xc0) and name (0xc1) */
typedef union {
  uint8_t type;
  struct {
    uint8_t  type, secondary;
    uint16_t checksum, attributes, reserved;
    uint32_t created, modified;
  } file;
  struct {
    uint8_t  type, flags, reserved, name_length;
    uint16_t hash, reserved2;
    uint32_t valid_length, valid_length_high, reserved3, cluster, length, length_high;
  } stream;
  struct {
    uint8_t  type, flags;
    uint16_t name[15];
  } name;
  struct {
    uint8_t  name[8], extension[3], attributes, unused[8];
    uint16_t cluster_high;
    uint32_t modified;
    uint16_t cluster;
    uint32_t length;
  } fat;
} entry_t;

/* The last 16 bytes of the flash */
const char boot_version[16] __attribute__((used, section(".boot_version"))) = "SD2IEC BOOT " BOOTLOADER_VERSION;

static uint8_t  data[SECTOR_SIZE], dir[SECTOR_SIZE], fat[SECTOR_SIZE];
static uint32_t fat_sector;             /* sector in fat, 0: none */
static uint32_t fat_start, heap_start, clusters;
static uint8_t  cluster_shift, fat_type; /* 0: exFAT, else the bytes of an entry of the FAT */
static int16_t  budget;                 /* ends the search in a directory that is a loop */
static tick_t   ticks;

enum { NEW = 1, CURRENT };

static struct {
  chain_t  chain;
  footer_t footer;
  uint32_t modified;
  uint8_t  found;                /* CURRENT: it is the one in the flash */
} best;

/* Parts of the firmware that the card driver and the timer use */
#ifdef IEC_SLOW_IEEE_FAST
uint8_t active_bus = IEC;
#endif
#ifdef CONFIG_UART_DEBUG
void uart_putc(char c) {
  (void)c;
}
#endif

#ifdef SINGLE_LED
#  define toggle_dirty_led() toggle_led()
#  define set_busy_led(x)    set_led(x)
#  define set_dirty_led(x)   do {} while (0)
#endif

static inline __attribute__((always_inline)) uint8_t is_programmed(void) {
  return pgm_read_word_near(0) != 0xffff;
}

/* No interrupt is used, so this replaces the startup code with its table of all vectors */
void boot_vector(void) __attribute__((naked, used, section(".vectors")));
void boot_vector(void) {
  asm volatile("rjmp boot_init");
}

void boot_init(void) __attribute__((naked, used, section(".init2")));
void boot_init(void) {
  asm volatile("clr r1");
  SREG = 0;
  SP   = RAMEND;
}

void boot_main(void) __attribute__((naked, used, section(".init9")));
void boot_main(void) {
  asm volatile("rjmp main");
}

/* The watchdog resets the chip before the firmware starts, so all registers have their reset values */
void start_firmware(void) __attribute__((naked, used, section(".init3")));
void start_firmware(void) {
  uint8_t cause = MCUSR;

  MCUSR = 0;
  wdt_disable();
  if (cause & _BV(WDRF) && is_programmed())
    asm volatile("jmp 0");
}

/* The interrupts are off, so the timer is polled */
tick_t getticks(void) {
  if (TIFR1 & _BV(OCF1A)) {
    TIFR1 = _BV(OCF1A);
    ticks++;
  }
  return ticks;
}

static uint8_t read_sector(uint8_t *buffer, uint32_t sector) {
  return sd_read(0, buffer, sector, 1) == RES_OK;
}

/* Put the next sector into @buffer, NULL: skip it. Returns 0 at the end or for an error */
static uint8_t chain_read(chain_t *c, uint8_t *buffer) {
  if (c->left == 0) {
    if (c->sector) {                    /* not the first cluster */
      if (!c->contiguous) {
        uint32_t sector = fat_start + (fat_type == 2 ? (uint16_t)c->cluster >> 8 : c->cluster >> 7);

        if (sector != fat_sector) {
          fat_sector = 0;
          if (!read_sector(fat, sector))
            return 0;
          fat_sector = sector;
        }
        if (fat_type == 2)
          c->cluster = ((uint16_t *)fat)[(uint8_t)c->cluster];
        else {
          c->cluster = ((uint32_t *)fat)[(uint8_t)c->cluster % (SECTOR_SIZE / 4)];
          if (fat_type)                 /* FAT32 has 28 bits */
            c->cluster &= 0x0fffffff;
        }
      } else
        c->cluster++;
    }
    if (c->cluster - 2 >= clusters)
      return 0;
    c->sector = heap_start + ((c->cluster - 2) << cluster_shift);
    c->left   = 1UL << cluster_shift;
  }
  c->left--;
  c->sector++;
  return buffer == NULL || read_sector(buffer, c->sector - 1);
}

/* The CRC of a file together with the one in its footer is 0 */
static uint16_t update_crc(uint16_t crc, uint8_t *buffer, uint16_t length) {
  while (length--)
    crc = _crc_ccitt_update(crc, *buffer++);
  return crc;
}

static void read_flash(uint8_t *buffer, uint32_t address, uint16_t length) {
  while (length--)
    *buffer++ = pgm_read_byte_far(address++);
}

/* Update a CRC with the flash from address to the end of the firmware */
static uint16_t flash_crc(uint16_t crc, uint32_t address) {
  for (; address < BINARY_LENGTH; address += SPM_PAGESIZE) {
    read_flash(data, address, SPM_PAGESIZE);
    crc = update_crc(crc, data, SPM_PAGESIZE);
  }
  return crc;
}

/* Returns 1 if the firmware with this footer is complete in the flash, a power loss can leave a part of page 0 */
static uint8_t is_current(footer_t *footer) {
  footer_t current;

  read_flash((uint8_t *)&current, BINARY_LENGTH - sizeof(current), sizeof(current));
  return is_programmed() && !memcmp(&current, footer, sizeof(current)) && !flash_crc(0xffff, 0);
}

/* Compare a file with the best one until now, a file that is damaged is no candidate */
static void check_file(chain_t *file, uint32_t modified) {
  chain_t  c = *file;
  uint16_t i, crc = 0xffff;
  footer_t *footer = (footer_t *)(data + SECTOR_SIZE) - 1, current;
  uint8_t  found = CURRENT;

  budget -= 16;
  for (i = 0; i < FILE_SECTORS - 1; i++)
    if (!chain_read(&c, NULL))
      return;
  if (!chain_read(&c, data) || footer->devid != CONFIG_BOOT_DEVID)
    return;
  if (best.found && (footer->version < best.footer.version ||
                     (footer->version == best.footer.version && modified <= best.modified)))
    return;

  current = *footer;
  c       = *file;
  if (!is_current(&current)) {
    found   = NEW;
    budget -= 256;                      /* a damaged file takes a second each time */
    for (i = 0; i < FILE_SECTORS; i++) {
      if (!chain_read(&c, data))
        return;
      crc = update_crc(crc, data, SECTOR_SIZE);
    }
    if (crc)
      return;
    budget += 256;
  }

  best.chain    = *file;
  best.footer   = current;
  best.modified = modified;
  best.found    = found;
}

static void search_root(chain_t c) {
  chain_t  file;
  uint32_t modified = 0;
  uint8_t  rest = 0, match = 0, i;
  entry_t  *e;

  memset(&file, 0, sizeof(file));

  budget = 4096;                        /* sectors, 2 MB like the firmware */
  while (budget-- > 0 && chain_read(&c, dir)) {
    for (e = (entry_t *)dir; e < (entry_t *)(dir + SECTOR_SIZE); e++) {
      if (e->type == 0)
        return;

      if (fat_type) {
        /* not a deleted file, a directory or a part of a long name */
        if (e->type != 0xe5 && !(e->fat.attributes & 0x18) &&
            !memcmp(e->fat.extension, "BIN", 3) && e->fat.length == BINARY_LENGTH) {
          file.cluster = e->fat.cluster;
          if (fat_type == 4)
            file.cluster |= (uint32_t)e->fat.cluster_high << 16;
          check_file(&file, e->fat.modified);
        }
        continue;
      }

      switch (e->type) {
      case 0x85:
        modified = e->file.modified;
        rest     = 0;
        break;

      case 0xc0:
        file.cluster    = e->stream.cluster;
        file.contiguous = e->stream.flags & 2;
        match           = 0;
        if (e->stream.length == BINARY_LENGTH && !e->stream.length_high &&
            e->stream.valid_length == BINARY_LENGTH)
          rest = e->stream.name_length;
        break;

      case 0xc1:
        for (i = 0; i < 15 && rest; i++, rest--) {
          if (rest <= 4 && (e->name.name[i] | 0x20) == (uint8_t)("nib."[rest - 1]))
            match++;
          if (rest == 1 && match == 4)
            check_file(&file, modified);
        }
        break;
      }
    }
  }
}

/* Search the volume that starts at @start, returns 0 if it has no file system */
static uint8_t search_volume(uint32_t start) {
  volume_t     *v = (volume_t *)data;
  fat_volume_t *f = (fat_volume_t *)data;
  chain_t      root;

  if (!read_sector(data, start))
    return 0;
  memset(&root, 0, sizeof(root));
  fat_sector = 0;

  if (!memcmp(v->name, "EXFAT   ", 8) && v->sector_shift == 9) {
    fat_type      = 0;
    fat_start     = start + v->fat_offset;
    heap_start    = start + v->heap_offset;
    clusters      = v->clusters;
    cluster_shift = v->cluster_shift;
    root.cluster  = v->root;
  } else {
    uint32_t sectors = f->sectors     ? f->sectors    : f->sectors_long;
    uint32_t length  = f->fat_length  ? f->fat_length : f->fat_length_long;
    uint8_t  size    = f->cluster_size;

    if ((f->jump[0] != 0xeb && f->jump[0] != 0xe9) || f->sector_size != SECTOR_SIZE ||
        !size || (uint8_t)(f->fats - 1) > 1)
      return 0;
    fat_start  = start + f->reserved;
    heap_start = fat_start + length;
    if (f->fats == 2)
      heap_start += length;

    fat_type     = 4;
    root.cluster = f->root;
    if (f->root_entries) {              /* in front of the clusters */
      fat_type        = 2;
      root.cluster    = 0;
      root.contiguous = 1;
      root.sector     = heap_start;
      root.left       = f->root_entries / (SECTOR_SIZE / sizeof(entry_t));
      heap_start     += root.left;
    }
    clusters      = sectors - (heap_start - start);
    cluster_shift = 0;
    while (size >>= 1) {
      cluster_shift++;
      clusters >>= 1;
    }
    if (fat_type == 2 && clusters < 4085) /* FAT12 */
      return 0;
  }

  search_root(root);
  return 1;
}

static void search_card(void) {
  uint32_t start;
  uint8_t  i, volumes = 0;

  best.found = 0;
  if (sd_initialize(0) & (STA_NOINIT | STA_NODISK))
    return;
  /* partitions first, a card that got them later can still have its old file system in sector 0 */
  for (i = 0; i < 4 && !best.found; i++) {
    if (!read_sector(data, 0))
      return;
    start = *(uint32_t *)(data + 454 + 16 * i);
    if (data[450 + 16 * i] && start)    /* the type is 0 in an entry that is not used */
      volumes |= search_volume(start);
  }
  if (!volumes)
    search_volume(0);
}

static void program_page(uint32_t address, uint8_t *buffer) {
  uint16_t i;

  boot_page_erase(address);
  boot_spm_busy_wait();
  if (buffer) {
    for (i = 0; i < SPM_PAGESIZE; i += 2)
      boot_page_fill(address + i, *(uint16_t *)(buffer + i));
    boot_page_write(address);
    boot_spm_busy_wait();
  }
  boot_rww_enable();
}

static void program_file(void) {
  chain_t  c = best.chain;
  uint32_t address;
  uint16_t i, crc;

  program_page(0, NULL);
  for (address = 0; address < BINARY_LENGTH; ) {
    if (!chain_read(&c, data))
      return;
    toggle_dirty_led();
    for (i = 0; i < SECTOR_SIZE; i += SPM_PAGESIZE, address += SPM_PAGESIZE)
      if (address)
        program_page(address, data + i);
  }

  /* page 0 from the card, the rest as it is in the flash now */
  c = best.chain;
  if (!chain_read(&c, dir))
    return;
  crc = update_crc(0xffff, dir, SPM_PAGESIZE);
  if (flash_crc(crc, SPM_PAGESIZE))
    return;

  program_page(0, dir);
  read_flash(data, 0, SPM_PAGESIZE);
  if (memcmp(data, dir, SPM_PAGESIZE))
    program_page(0, NULL);
}

int __attribute__((used)) main(void) {
  tick_t timeout;

#ifdef CLOCK_PRESCALE
  clock_prescale_set(CLOCK_PRESCALE);
#endif
  timer_init();
  TIMSK1 = 0;
  leds_init();
  set_busy_led(1);
  set_dirty_led(0);
  sd_init();
#ifndef SPI_LATE_INIT
  spi_init(SPI_SPEED_SLOW);
#endif

  while (1) {
    search_card();
    if (best.found == NEW)
      program_file();

    if (is_programmed()) {
      wdt_enable(WDTO_15MS);
      while (1) ;
    }

    /* no firmware: wait for a card that has one */
    timeout = getticks() + HZ / 2;
    while (time_before(getticks(), timeout)) ;
    toggle_dirty_led();
  }
}
