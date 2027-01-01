/* sd2iec - SD/MMC to Commodore serial bus interface/controller
   Copyright (C) 2007-2026  Ingo Korb <ingo@akana.de>
   Final Cartridge III, DreamLoad, ELoad fastloader support:
   Copyright (C) 2008-2011  Thomas Giesel <skoe@directbox.com>
   Nippon Loader support:
   Copyright (C) 2010  Joerg Jungermann <abra@borkum.net>

   Inspired by MMC2IEC by Lars Pontoppidan et al.

   FAT filesystem access based on code from ChaN and Jim Brain, see ff.c|h.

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


   fastloader.c: High level handling of fastloader protocols

*/

#include <string.h>
#include "config.h"
#include "atomic.h"
#include "crc.h"
#include "diskchange.h"
#include "display_lcd.h"
#include "doscmd.h"
#include "fastloader-ll.h"
#include "iec-bus.h"
#include "iec.h"
#include "led.h"
#include "progmem.h"
#include "timer.h"
#include "fastloader.h"

fastloaderid_t detected_loader;

/* Function pointer to the current byte transmit/receive functions */
/* (to simplify loaders with multiple variations of these)         */
uint8_t (*fast_send_byte)(uint8_t byte);
uint8_t (*fast_get_byte)(void);

/* track to load, used as a kind of jobcode */
volatile uint8_t fl_track;

/* sector to load, used as a kind of jobcode */
volatile uint8_t fl_sector;

#ifdef PARALLEL_ENABLED
/* parallel byte received */
volatile uint8_t parallel_rxflag;
#endif

/* Small helper for fastloaders that need to detect disk changes */
#ifdef CONFIG_ONBOARD_DISPLAY
/* A long key press leaves the loader, the menu is not served meanwhile */
uint8_t check_keys(void) {
  return get_key_long(KEY_ANY) != 0;
}
#else
uint8_t check_keys(void) {
  /* check for IEC reset only if connected (BUTTON_RESET != 0) */
  if (BUTTON_RESET != 0 && key_pressed(KEY_RESET)) {
    return 1;
  }

  /* Check for disk changes etc. */
  if (key_pressed(KEY_NEXT | KEY_PREV | KEY_HOME)) {
    if (DS_WAKE())
      reset_key(KEY_NEXT | KEY_PREV | KEY_HOME);
    else
      change_disk();
  }
  if (key_pressed(KEY_SLEEP)) {
    reset_key(KEY_SLEEP);
    set_busy_led(0);
    set_dirty_led(1);

    /* wait for release */
    while (key_pressed(IGNORE_KEYS)) ;

    return 1;
  }

  return 0;
}
#endif

/* The end of a loader: release the bus, or answer if ATN is low already */
void loader_release_bus(void) {
  /* the ATN interrupt must not serve the loader anymore */
  detected_loader = FL_NONE;

  ATOMIC_BLOCK( ATOMIC_RESTORESTATE ) {
    set_atn_irq(1);
    set_clock(1);
    set_data(IEC_ATN);
  }
}

/* Visual cue that the loader is gone */
void loader_blink(void) {
  set_dirty_led(1);
  set_busy_led(1);
  delay_ms(200);
  set_dirty_led(0);
  set_busy_led(0);
}

#ifdef CONFIG_BUS_SILENCE_REQ
/* ATN silence */
bool bus_sleep(UNUSED_PARAMETER) {
  iec_data.bus_state = BUS_SLEEP;

  /* we don't want the detected ATN-responder to persist */
  detected_loader = FL_NONE;

  return true;
}
#endif

#if defined(CONFIG_BUS_SILENCE_REQ) || defined(CONFIG_LOADER_KRILL) || defined(CONFIG_LOADER_BOOZE) || defined(CONFIG_LOADER_SPINDLE) || defined(CONFIG_LOADER_SPARKLE)
/* Calculate crc16 of command_buffer between the specified offsets */
uint16_t command_crc(const uint8_t start_offset, const uint8_t end_offset) {
  uint8_t  i;
  uint16_t crc;

  crc = 0xffff;

  for (i = start_offset; i < command_length-end_offset; i++)
    crc = crc16_update(crc, command_buffer[i]);

  return crc;
}
#endif

#if defined(CONFIG_LOADER_KRILL) || defined(CONFIG_LOADER_BOOZE) || defined(CONFIG_LOADER_SPINDLE) || defined(CONFIG_LOADER_BITFIRE) || defined(CONFIG_LOADER_SPARKLE)
/* If set, the next wait_bus() has no timeout: for the start of a block if the */
/* host may be busy with something else before that. It ends when all of these  */
/* lines are low, that does only the KERNAL after a reset of the host.         */
iec_bus_t block_start;

/**
 * Wait while the bus lines have the given state, with a (not very precise)
 * timeout.
 *
 * @mask:  the lines to check
 * @state: the lines of them that are high
 * @to:    timeout in units of 10ms, not 0
 *
 * Returns != 0 if timed out, 0 otherwise.
 */
uint8_t wait_bus(iec_bus_t mask, iec_bus_t state, uint8_t to) {
  iec_bus_t bus, reset = block_start;

  block_start = 0;
  while (reset) {
    bus = iec_bus_read();
    if ((bus & mask) != state)
      return false;
    if (!(bus & reset))
      return true;
  }

  do {
    start_timeout(10000); // caution: max. duration on AVR is 16000 == 16ms!

    while (!has_timed_out())
      if ((iec_bus_read() & mask) != state)
        return false;
  } while (--to);

  return true; // timed out
}

uint8_t wait_atn_low(void) {
  return wait_bus(IEC_BIT_ATN, IEC_BIT_ATN, 100);
}

/* The KERNAL of the C128 calls the drive soon after a reset and it      */
/* holds ATN until the drive releases DATA, so this needs a timeout too. */
uint8_t wait_atn_high(void) {
  return wait_bus(IEC_BIT_ATN, 0, 100);
}

/**
 * Write a byte LSB first using CLK and DATA as data lines. ATN is the
 * clock line and is driven by the host.
 *
 * @to:  timeout for each ATN edge in units of 10ms, see wait_bus()
 * @enc: if != NULL, pointer to a bit shuffle table used while sending.
 *       The table must consist of 8 bitmasks. The resulting byte has a
 *       bit corresponding to a table index set, if the bit as indicated
 *       by the bitmask at that index is set in the original byte.
 *
 * Returns != 0 if timeout occured, 0 otherwise.
 */
uint8_t clocked_write_byte_10ms(uint8_t b, const uint8_t *enc, uint8_t to) {
  uint8_t i, o;
  for (i = 4; i > 0; i--) {
    if (enc != NULL) { // shuffle bits if an encoding has been specified
      o = 0;
      if (b & pgm_read_byte(enc++))
        o = 0x01;
      if (b & pgm_read_byte(enc++))
        o |= 0x02;
    } else {
      o = b;
      b >>= 2;
    }

    if (wait_bus(IEC_BIT_ATN, i&1 ? IEC_BIT_ATN : 0, to))
      return 1; // timeout

    set_clock(o&1);
    set_data(o&2);
  }

  return 0;
}
#endif

#if defined(CONFIG_LOADER_KRILL) || defined(CONFIG_LOADER_SPARKLE)
/**
 * Read a byte from the "data" line, clocked by the "clk" line.
 * Data is read on both clock edges, LSB first and with bit values
 * inverted (bit = 1 if data line low). The transfer starts at the
 * next transition of the clock line, so the caller has to make
 * sure it is in the correct state when calling this function.
 *
 * @to: the transfer is aborted if the clock line does not change for the
 *      specified time in units of 10ms. If it is 0 there is no limit for
 *      the first change and 90ms for each after it. The caller has to
 *      check for a possible timeout by calling has_timed_out()
 *      immediately (!) after clocked_read_byte() returned.
 *
 * Returns the byte read or 0, if the timeout occured.
 */
uint8_t clocked_read_byte_10ms(iec_bus_t clk, iec_bus_t data, uint8_t to)  {
  uint8_t   i, tc, b = 0;
  iec_bus_t bus;

  bus = iec_bus_read();

  for (i = 8; i != 0; i--) {
    tc = to;
timeout_loop:
    start_timeout(10000);  // caution: max. duration on AVR is 16000 == 16ms!

    /* wait for respective clock edge */
    while ((iec_bus_read() & clk) == (bus & clk)) {
      if (tc != 0 && has_timed_out()) {
        /* Abort if the clock line hasn't changed before the timeout */
        if (--tc == 0)
          return 0; // timed out

        goto timeout_loop;
      }
    }

    delay_us(2);
    bus = iec_bus_read();

    b = b >> 1 | (bus & data ? 0 : 0x80);
    if (to == 0)
      to = 9;
  }

  cancel_timeout();

  return b;
}
#endif

#if defined(CONFIG_LOADER_KRILL) || defined(CONFIG_LOADER_BOOZE) || defined(CONFIG_LOADER_SPINDLE) || defined(CONFIG_LOADER_BITFIRE)
/* Search a (loader-specfic) file quirks table for an entry with the given */
/* crc. Returns the pointer to the entry, if found, or NULL otherwise.     */
const file_quirks_t *get_file_quirks(const file_quirks_t *fq_table, uint16_t crc) {
  uint16_t c;

  while (true) {
    c = pgm_read_word(&fq_table->crc);

    if (c == 0)
      break;

    if (c == crc)
      return fq_table;

    fq_table++;
  }

  return NULL;
}
#endif

/*
 *
 *  GIJoe/EPYX common code
 *
 */
#if defined(CONFIG_LOADER_GIJOE) || defined(CONFIG_LOADER_EPYXCART)
/* Returns the byte read or <0 if the user aborts */
/* Aborting on ATN is not reliable for at least one version */
int16_t gijoe_read_byte(void) {
  uint8_t i;
  uint8_t value = 0;

  for (i=0;i<4;i++) {
    while (IEC_CLOCK)
      if (check_keys())
        return -1;

    value >>= 1;

    delay_us(3);
    if (!IEC_DATA)
      value |= 0x80;

    while (!IEC_CLOCK)
      if (check_keys())
        return -1;

    value >>= 1;

    delay_us(3);
    if (!IEC_DATA)
      value |= 0x80;
  }

  return value;
}
#endif


/*
 *
 *  Generic parallel speeder
 *
 */

#ifdef PARALLEL_ENABLED
/* parallel handshake interrupt handler */
PARALLEL_HANDLER {
  parallel_rxflag = 1;
}
#endif
