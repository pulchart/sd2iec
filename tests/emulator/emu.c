/* sd2iec - SD/MMC to Commodore serial bus interface/controller

   This program is free software; you can redistribute it and/or modify
   it under the terms of the GNU General Public License as published by
   the Free Software Foundation; version 2 of the License only.

   This program is distributed in the hope that it will be useful,
   but WITHOUT ANY WARRANTY; without even the implied warranty of
   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
   GNU General Public License for more details.


   emu.c: Emulator of a larsp or plus board for the firmware tests

   Runs the sd2iec.bin of a larsp build (ATmega1284P at 8 MHz) with an SDHC
   card on SPI, the EEPROM, an HD44780 LCD, the two buttons and a computer
   on the IEC bus. The time stands still between two commands. With -plus it is
   a plus build at 16 MHz, without a display and with the fast serial bus.

   Usage: emu [-plus] [-boot] firmware.bin card.img eeprom.bin [coverage.bin]

   With -boot the first file is the whole flash with a boot loader. The CPU starts
   there, and what it programs is written to the file, page by page.

   coverage.bin has a byte for each word of the flash, it is set to 1 when
   the instruction there is executed.

   One command per line on stdin, one answer per line on stdout: "OK", "OK
   <hex data>", "ERR <text>" if the bus transfer failed. "DIE <text>" ends
   the emulator, the firmware did something it must not do.

     run <ms>             let the time pass
     buttons <mask>       1 NEXT held, 2 PREV held, 0 released
     card <0|1>           remove or insert the card
     sdfail <n> <after> <new>  n reads of the card fail, after so many that
                          work, new: because somebody changes the card
     sdbad <sector>       the card can never read this sector
     sdmute <n> <new>     the card does not answer the next n commands, new:
                          then somebody changes it
     sdwrite <n> <mode>   after n more written blocks the card reports an
                          error (1) or loses the data (2), 0: writes work.
                          Answers how many blocks were not written before.
     rtc <hex>            connect a PCF8583 with these registers, without data it
                          answers them. The clock does not run.
     rtcfail <n>          the clock does not answer the n-th time it is addressed
     badpage <page> <n>   programming this page of the flash fails n times
     pages                how many pages of the flash were programmed, 4 bytes
     cycles               clock cycles since the start, 8 bytes
     lcd                  display on flag, 2 lines of 20 characters
     listen <dev> <sa> <hex>   LISTEN, secondary address, data with EOI
     talk <dev> <sa> <max>     TALK, secondary address, read until EOI
     fast start           a fast loader begins, CLOCK low until DATA is low
     fast send <n> <hex>  a block with the timing n of fast_timings
     fast receive <n> <len>
     fast end             release the lines
     c128 <0|1>           the computer tells the device that it is fast
     bus <steps>          the lines one step at a time, for the other loaders.
                          A line is 1 ATN, 2 DATA, 4 CLOCK, 8 SRQ, or a sum:
                          p<lines> pull these and release the others, l<lines>
                          h<lines> wait until all are low or high, m start to
                          count the time, t<us> wait until then, i<us> wait
                          until so long before the timer interrupt, r read the lines
     quit
*/

#define _GNU_SOURCE
#include <fcntl.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <ucontext.h>
#include <unistd.h>

#define US(n)       ((n) * mhz)
#define FLASH_SIZE  0x20000
#define BOOT_START  0x1f000             /* boot loader of 4 KB, the BOOTSZ fuses */
#define NRWW_START  0x1e000             /* the CPU stops while this part is programmed */
#define PAGE_SIZE   256
#define EEPROM_SIZE 4096
#define RAMEND      0x40ff

/* I/O registers, data space addresses */
enum {
  PINA = 0x20, DDRA, PORTA, PINB, DDRB, PORTB,
  PINC, DDRC, PORTC, PIND, DDRD, PORTD,
  TIFR1 = 0x36, TIFR2 = 0x37, PCIFR = 0x3b, EIFR = 0x3c, EIMSK = 0x3d,
  EECR = 0x3f, EEDR = 0x40, EEARL = 0x41, EEARH = 0x42,
  SPCR = 0x4c, SPSR = 0x4d, SPDR = 0x4e, MCUSR = 0x54, SPMCSR = 0x57,
  RAMPZ = 0x5b, SPL = 0x5d, SREG = 0x5f, WDTCSR = 0x60,
  PCICR = 0x68, EICRA = 0x69, PCMSK2 = 0x6d, TIMSK1 = 0x6f,
  TCNT1H = 0x85, OCR1AL = 0x88, OCR1AH = 0x89,
  TCCR2B = 0xb1, TCNT2 = 0xb2, UCSR0A = 0xc0
};

/* SREG bits */
enum { C = 1, Z = 2, N = 4, V = 8, S = 16, H = 32, T = 64, I = 128 };

/* IEC lines, the first three are on port C. SRQ is the clock of the fast serial mode */
enum { ATN = 1, DATA = 2, CLK = 4, LINES = 7, SRQ = 8 };

static uint8_t  *flash;
static uint8_t  mem[0x10000];           /* registers, I/O and RAM */
static uint8_t  *eeprom;
static uint32_t pc;                     /* in words */
static uint64_t cycles;
static int      boot;                   /* the CPU starts in the boot loader */
static uint8_t  page[PAGE_SIZE];        /* page buffer of SPM */
static uint32_t pages_programmed;
static unsigned bad_page, bad_page_times;
static uint64_t spm_armed, spm_done, watchdog;

/* The board is a LarsP or evo2, or a plus: 16 MHz, IEC on port D, SRQ on PB2, */
/* SS on PC7, card detect on PC6, buttons on PC2 and PC3, no display           */
static int      plus;
static uint64_t mhz = 8;

static void die(const char *fmt, ...) {
  va_list ap;

  printf("DIE pc %05x: ", pc * 2);
  va_start(ap, fmt);
  vprintf(fmt, ap);
  va_end(ap);
  putchar('\n');
  exit(3);
}


/* ------------------------------------------------------------------------- */
/*  IEC lines: a line is low if one side pulls it                            */
/* ------------------------------------------------------------------------- */

static uint8_t host_low;                /* lines the computer pulls */

static uint8_t iec_lines(void) {
  uint8_t low;

  if (plus) {
    low = mem[DDRD] & ~mem[PORTD];
    low = (low >> 2 & ATN) | (low >> 3 & DATA) | (low >> 1 & CLK) |
          ((mem[DDRB] & ~mem[PORTB] & 4) << 1);
  } else {
    low = mem[DDRC] & ~mem[PORTC] & LINES;
  }
  return ~(host_low | low) & (LINES | SRQ);
}

/* 1 if INT@n is set for this change of its line, EICRA selects the edge */
static int edge(int n, uint8_t old, uint8_t now) {
  uint8_t sense = mem[EICRA] >> (2 * n) & 3;

  return (sense != 3 && old && !now) || ((sense & 1) && !old && now);
}

/* Set the interrupt flags, @old are the lines before the change */
static void iec_changed(uint8_t old) {
  uint8_t now = iec_lines();

  if (plus)
    mem[EIFR] |= edge(0, old & ATN, now & ATN) | edge(1, old & CLK, now & CLK) << 1 |
                 edge(2, old & SRQ, now & SRQ) << 2;
  else if ((old ^ now) & LINES & mem[PCMSK2])
    mem[PCIFR] |= 1 << 2;
}


/* ------------------------------------------------------------------------- */
/*  LCD: RS PB0, RW PB1, E PB2, data on PC4..PC7                             */
/* ------------------------------------------------------------------------- */

static uint8_t lcd_ddram[128], lcd_cgram[64];
static uint8_t lcd_addr, lcd_in_cgram, lcd_on, lcd_4bit;
static uint8_t lcd_second;              /* second nibble of a byte */
static uint8_t lcd_nibble, lcd_out;
static uint64_t lcd_ready;              /* busy until then */

static uint8_t *lcd_cell(void) {
  return lcd_in_cgram ? &lcd_cgram[lcd_addr & 63] : &lcd_ddram[lcd_addr & 127];
}

static void lcd_write(uint8_t rs, uint8_t data) {
  lcd_ready = cycles + US(!rs && data < 4 ? 1520 : 37);
  if (rs) {
    *lcd_cell() = data;
    lcd_addr = (lcd_addr + 1) & 127;
  } else if (data & 0x80) {             /* set DDRAM address */
    lcd_addr     = data & 127;
    lcd_in_cgram = 0;
  } else if (data & 0x40) {             /* set CGRAM address */
    lcd_addr     = data & 63;
    lcd_in_cgram = 1;
  } else if (data & 0x20) {             /* function set */
    lcd_4bit = !(data & 0x10);
  } else if (data & 0x10) {             /* shift, power of the WS0010 */
  } else if (data & 0x08) {
    lcd_on = !!(data & 0x04);
  } else if (data == 1) {
    memset(lcd_ddram, ' ', sizeof(lcd_ddram));
    lcd_addr     = 0;
    lcd_in_cgram = 0;
  } else if (data == 2 || data == 3) {
    lcd_addr = 0;
  }
}

static void lcd_enable(uint8_t e) {
  uint8_t rs = mem[PORTB] & 1, rw = mem[PORTB] & 2;
  uint8_t data = mem[PORTC] & 0xf0;

  if (rw) {
    if (e) {
      if (!lcd_second)
        lcd_out = rs ? *lcd_cell() : lcd_addr | (cycles < lcd_ready ? 0x80 : 0);
    } else {
      if (lcd_second && rs)
        lcd_addr = (lcd_addr + 1) & 127;
      lcd_second ^= 1;
    }
  } else if (!e) {
    if (!lcd_4bit) {
      lcd_write(rs, data);
      lcd_second = 0;
    } else if (!lcd_second) {
      lcd_nibble = data;
      lcd_second = 1;
    } else {
      lcd_write(rs, lcd_nibble | data >> 4);
      lcd_second = 0;
    }
  }
}


/* ------------------------------------------------------------------------- */
/*  SDHC card on SPI                                                         */
/* ------------------------------------------------------------------------- */

static void card_changed(void);

static uint8_t  *card;
static uint64_t card_size;
static uint8_t  card_present = 1;
static uint32_t card_fail;              /* reads that will fail */
static uint32_t card_mute;              /* commands without an answer */
static unsigned card_mute_new;          /* the card is changed after them */
static int      card_no_init;           /* the last initialisation failed */
static int      card_new;               /* changed and not initialised yet */
static uint32_t card_fail_after;        /* reads that work before them */
static unsigned card_fail_new;          /* they fail because of a new card */
static unsigned card_bad;               /* this sector can never be read */
static uint32_t card_writes;            /* writes that still work */
static uint32_t card_blocks_failed;     /* a retry of the same block is not counted */
static uint64_t card_failed_offset;
static uint8_t  card_write_mode;        /* 0: all, 1: then error, 2: then lost */

static uint8_t  sd_cmd[6], sd_answer[600], sd_block[514];
static int      sd_cmdlen, sd_answerlen, sd_answerpos;
static int      sd_idle = 1, sd_acmd, sd_blocklen;
static enum { SD_COMMAND, SD_TOKEN, SD_DATA } sd_state;
static uint64_t sd_offset;

static uint16_t crc16(const uint8_t *p, int n) {
  uint16_t crc = 0;

  while (n--) {
    crc ^= *p++ << 8;
    for (int i = 0; i < 8; i++)
      crc = crc & 0x8000 ? crc << 1 ^ 0x1021 : crc << 1;
  }
  return crc;
}

static uint8_t crc7(const uint8_t *p, int n) {
  uint8_t crc = 0;

  while (n--) {
    uint8_t d = *p++;
    for (int i = 0; i < 8; i++, d <<= 1)
      crc = (crc << 1) ^ ((d ^ crc << 1) & 0x80 ? 9 : 0);
  }
  return crc & 0x7f;
}

static void sd_put(uint8_t byte) {
  sd_answer[sd_answerlen++] = byte;
}

static void sd_put_data(const uint8_t *data, int len) {
  uint16_t crc = crc16(data, len);

  sd_put(0xff);
  sd_put(0xfe);
  memcpy(sd_answer + sd_answerlen, data, len);
  sd_answerlen += len;
  sd_put(crc >> 8);
  sd_put(crc);
}

static void sd_command(void) {
  static uint8_t reg[16];
  uint32_t arg = (uint32_t)sd_cmd[1] << 24 | sd_cmd[2] << 16 | sd_cmd[3] << 8 | sd_cmd[4];
  uint64_t offset = (uint64_t)arg * 512;
  int      acmd = sd_acmd;

  sd_acmd = 0;
  sd_answerlen = sd_answerpos = 0;
  sd_put(0xff);

  /* An old boot loader never switches the check on, then only CMD0 and CMD8 need it */
  if ((crc7(sd_cmd, 5) << 1 | 1) != sd_cmd[5] && (!boot || sd_cmd[0] == 0x40 || sd_cmd[0] == 0x48))
    die("wrong CRC of SD command %d", sd_cmd[0] & 63);

  if (card_mute) {
    card_no_init |= !(sd_cmd[0] & 63);
    if (!--card_mute && card_mute_new)
      card_changed();
    return;
  }
  if ((sd_cmd[0] & 63) == 17 || (sd_cmd[0] & 63) == 24) {
    if (card_no_init)
      die("the last initialisation of the card failed, it must not be used");
    if (card_new) {
      sd_put(0x40);
      return;
    }
  }

  switch (sd_cmd[0] & 63) {
  case 0:                               /* GO_IDLE_STATE */
    sd_idle = 1;
    card_no_init = card_new = 0;
    sd_put(1);
    break;
  case 1:                               /* SEND_OP_COND */
    sd_idle = 0;
    sd_put(0);
    break;
  case 8:                               /* SEND_IF_COND */
    sd_put(1);
    sd_put(0);
    sd_put(0);
    sd_put(sd_cmd[3] & 15);
    sd_put(sd_cmd[4]);
    break;
  case 9:                               /* SEND_CSD, the size in units of 512 KB */
    reg[7] = ((card_size >> 19) - 1) >> 16;
    reg[8] = ((card_size >> 19) - 1) >> 8;
    reg[9] = (card_size >> 19) - 1;
    /* fall through */
  case 10:                              /* SEND_CID */
    sd_put(0);
    sd_put_data(reg, 16);
    break;
  case 16:                              /* SET_BLOCKLEN */
  case 59:                              /* CRC_ON_OFF */
    sd_put(sd_idle);
    break;
  case 17:                              /* READ_SINGLE_BLOCK */
    if (card_bad && offset / 512 == card_bad) {
      sd_put(0x40);
      break;
    }
    if (card_fail && card_fail_after) {
      card_fail_after--;
    } else if (card_fail) {
      card_fail--;
      if (card_fail_new)
        card_changed();
      sd_put(0x40);
      break;
    }
    if (offset + 512 > card_size) {
      sd_put(0x40);
      break;
    }
    sd_put(0);
    sd_put_data(card + offset, 512);
    break;
  case 24:                              /* WRITE_BLOCK */
    if (offset + 512 > card_size) {
      sd_put(0x40);
      break;
    }
    sd_put(0);
    sd_offset   = offset;
    sd_blocklen = 0;
    sd_state    = SD_TOKEN;
    break;
  case 41:                              /* SD_SEND_OP_COND */
    if (acmd)
      sd_idle = 0;
    sd_put(acmd ? 0 : 4);
    break;
  case 55:                              /* APP_CMD */
    sd_acmd = 1;
    sd_put(sd_idle);
    break;
  case 58:                              /* READ_OCR, bit 30: SDHC */
    sd_put(sd_idle);
    sd_put(0xc0);
    sd_put(0xff);
    sd_put(0x80);
    sd_put(0);
    break;
  default:
    sd_put(4);
    break;
  }
}

static void sd_deselect(void) {
  sd_cmdlen = sd_answerlen = sd_answerpos = 0;
  sd_state  = SD_COMMAND;
}

static int sd_selected(void) {
  return plus ? mem[DDRC] & ~mem[PORTC] & 0x80 : !(mem[PORTB] & 0x10);
}

/* Exchange one byte */
static uint8_t sd_exchange(uint8_t out) {
  uint8_t in = 0xff;

  if (!card_present || !sd_selected())
    return 0xff;

  if (sd_answerpos < sd_answerlen)
    in = sd_answer[sd_answerpos++];
  else if (sd_state == SD_TOKEN) {
    if (out == 0xfe)
      sd_state = SD_DATA;
    return 0xff;
  } else if (sd_state == SD_DATA) {
    sd_block[sd_blocklen++] = out;
    if (sd_blocklen == 514) {
      uint16_t crc = crc16(sd_block, 512);

      if (sd_block[512] != crc >> 8 || sd_block[513] != (crc & 0xff))
        die("wrong CRC of a written block");
      sd_answerlen = sd_answerpos = 0;
      sd_state = SD_COMMAND;
      if (card_write_mode && !card_writes) {
        if (!card_blocks_failed || card_failed_offset != sd_offset)
          card_blocks_failed++;
        card_failed_offset = sd_offset;
        if (card_write_mode == 1) {
          sd_put(0x0d);                 /* write error */
          return 0xff;
        }
      } else {
        memcpy(card + sd_offset, sd_block, 512);
        if (card_write_mode)
          card_writes--;
      }
      sd_put(5);                        /* accepted, then busy */
      sd_put(0);
      sd_put(0);
      sd_put(0xff);
    }
    return 0xff;
  }

  if (sd_state == SD_COMMAND && (sd_cmdlen || (out & 0xc0) == 0x40)) {
    sd_cmd[sd_cmdlen++] = out;
    if (sd_cmdlen == 6) {
      sd_cmdlen = 0;
      sd_command();
    }
  }
  return in;
}


/* ------------------------------------------------------------------------- */
/*  PCF8583 clock of a larsp without a display: SCL PC6, SDA PC5             */
/* ------------------------------------------------------------------------- */

static uint8_t rtc[256], rtc_connected;
static uint8_t rtc_low;                 /* the clock pulls SDA */
static uint8_t rtc_byte, rtc_bits, rtc_reg;
static uint32_t rtc_fail;
static enum { RTC_IDLE, RTC_ADDRESS, RTC_REGISTER, RTC_WRITE, RTC_READ } rtc_state;

/* SCL and SDA as the port of the controller sets them, there are pull-ups */
static uint8_t rtc_lines(void) {
  return ~(mem[DDRC] & ~mem[PORTC]) & 0x60;
}

/* A byte from the controller is complete, answer with ACK if it is for the clock */
static void rtc_received(void) {
  rtc_low = 1;
  switch (rtc_state) {
  case RTC_ADDRESS:
    if ((rtc_byte & 0xfe) != 0xa0 || (rtc_fail && !--rtc_fail)) {
      rtc_state = RTC_IDLE;
      rtc_low   = 0;
    } else {
      rtc_state = rtc_byte & 1 ? RTC_READ : RTC_REGISTER;
    }
    break;
  case RTC_REGISTER:
    rtc_reg   = rtc_byte;
    rtc_state = RTC_WRITE;
    break;
  default:
    rtc[rtc_reg++] = rtc_byte;
    break;
  }
}

/* @old are the lines before the change */
static void rtc_changed(uint8_t old) {
  static uint8_t sending;
  uint8_t now = rtc_lines(), scl = now & 0x40, sda = now & 0x20;

  if (!rtc_connected || old == now)
    return;
  if (old & scl) {                      /* SDA changes while SCL is high: start or stop */
    rtc_state = sda ? RTC_IDLE : RTC_ADDRESS;
    rtc_bits  = rtc_low = sending = 0;
  } else if (scl) {
    if (++rtc_bits <= 8 && !sending)
      rtc_byte = rtc_byte << 1 | !!sda;
    else if (rtc_bits == 9 && sending && sda)
      rtc_state = RTC_IDLE;             /* no ACK, this was the last byte */
  } else if (old & 0x40 && rtc_state != RTC_IDLE) {
    if (rtc_bits == 8 && !sending) {
      rtc_received();
    } else {
      rtc_low = 0;
      if (rtc_bits == 9) {
        rtc_bits = 0;
        sending  = rtc_state == RTC_READ;
        if (sending)
          rtc_byte = rtc[rtc_reg++];
      }
      if (sending && rtc_bits < 8)
        rtc_low = !(rtc_byte << rtc_bits & 0x80);
    }
  }
}


/* ------------------------------------------------------------------------- */
/*  I/O registers                                                            */
/* ------------------------------------------------------------------------- */

static uint8_t  buttons;                /* held buttons, PA4 and PA5 */
static uint64_t spi_done, timer1_next, timer2_overflow, eeprom_done;
static uint8_t  spi_active, spi_in;

static uint64_t timer1_period(void) {
  return ((mem[OCR1AL] | mem[OCR1AH] << 8) + 1) * 64ULL;
}

/* Set the interrupt flag of the card detect switch, PD2 or PC6 */
static void card_changed(void) {
  if (plus)
    mem[PCIFR] |= mem[PCMSK2] >> 4 & 4;
  else
    mem[EIFR] |= 1 << 0;
  sd_deselect();
  sd_idle = 1;
  card_new = 1;
}

/* The watchdog, its time is 16 ms and more */
static void watchdog_restart(void) {
  uint8_t val = mem[WDTCSR];

  watchdog = val & 8 ? cycles + (US(16000) << ((val & 7) | (val >> 2 & 8))) : 0;
}

static void spm(uint16_t data, uint16_t z) {
  uint32_t addr = (mem[RAMPZ] & 1) << 16 | z, i;
  uint8_t  mode = mem[SPMCSR] & 0x3f;

  if (pc * 2 <= BOOT_START || cycles > spm_armed || cycles < spm_done)
    die("spm");
  switch (mode) {
  case 0x01:                            /* fill the buffer */
    page[addr & (PAGE_SIZE - 2)]       &= data;
    page[(addr & (PAGE_SIZE - 2)) + 1] &= data >> 8;
    mem[SPMCSR] &= ~1;
    return;
  case 0x03:                            /* erase, write */
  case 0x05:
    addr &= ~(PAGE_SIZE - 1);
    if (addr >= BOOT_START)
      die("the boot loader overwrites itself");
    for (i = 0; i < PAGE_SIZE; i++)
      flash[addr + i] = mode == 3 ? 0xff : flash[addr + i] & page[i];
    if (mode == 5 && addr == bad_page * PAGE_SIZE && bad_page_times) {
      bad_page_times--;
      for (i = PAGE_SIZE - 1; i && flash[addr + i] == 0xff; i--) ;
      flash[addr + i] = 0xff;
    }
    if (mode == 5) {
      memset(page, 0xff, sizeof(page));
      pages_programmed++;
    }
    if (addr >= NRWW_START) {
      cycles += US(4000);
      mem[SPMCSR] = 0;
    } else {
      spm_done = cycles + US(4000);
      mem[SPMCSR] = 0x40;
    }
    return;
  case 0x11:                            /* the flash can be read again */
    memset(page, 0xff, sizeof(page));
    mem[SPMCSR] = 0;
    return;
  }
  die("spm mode %02x", mode);
}

static uint8_t read_flash(uint32_t addr) {
  if (addr < NRWW_START && mem[SPMCSR] & 0x40)
    die("read of the flash at %05x while it is programmed", addr);
  return flash[addr];
}

/* lpm, also reads the low fuse byte after SPMCSR was set for it */
static uint8_t load_flash(uint32_t addr) {
  if ((mem[SPMCSR] & 0x3f) == 0x09) {
    mem[SPMCSR] &= ~0x09;
    return 0xff;                        /* a crystal */
  }
  return read_flash(addr);
}

static uint8_t read_mem(uint16_t addr) {
  uint8_t val;

  if (addr > RAMEND)
    die("read from %04x", addr);
  if (addr < 0x20 || addr > 0xff)
    return mem[addr];

  val = mem[addr];
  switch (addr) {
  case PINA:
    if (plus)                           /* parallel cable, nothing connected */
      return ~mem[DDRA] | mem[PORTA];
    return (mem[DDRA] & mem[PORTA]) | (~mem[DDRA] & ~(buttons << 4));

  case PINB:
    return plus ? ~mem[DDRB] | mem[PORTB] : mem[PORTB];

  case PINC:
    if (plus)
      return (mem[DDRC] & mem[PORTC]) |
             (~mem[DDRC] & ~(buttons << 2 | (card_present ? 0x40 : 0)));
    val = 0xf8;
    if ((mem[PORTB] & 6) == 6)          /* the LCD drives the bus */
      val = (lcd_second ? lcd_out << 4 : lcd_out & 0xf0) | 8;
    if (rtc_low)
      val &= ~0x20;
    return (val & ~mem[DDRC]) | (mem[DDRC] & mem[PORTC] & 0xf8) | (iec_lines() & LINES);

  case PIND:                            /* PD2: no card, PD6: protected */
    if (plus) {
      val = iec_lines();
      return (~mem[DDRD] & 0xe3) | (mem[DDRD] & mem[PORTD] & 0xe3) |
             (val & ATN) << 2 | (val & DATA) << 3 | (val & CLK) << 1;
    }
    val = ~mem[DDRD] & ~0x44;
    if (!card_present)
      val |= 0x04;
    return val | (mem[DDRD] & mem[PORTD]);

  case SPSR:
    return (val & 1) | (spi_active && cycles >= spi_done ? 0x80 : 0);

  case SPDR:
    if (cycles >= spi_done)
      spi_active = 0;
    return spi_in;

  case TIFR2:
    if (timer2_overflow && cycles >= timer2_overflow)
      val = mem[TIFR2] |= 1;
    return val;

  case SPMCSR:
    return val | (cycles < spm_done);

  case EECR:
    return val | (cycles < eeprom_done ? 2 : 0);

  case UCSR0A:                          /* always ready to send */
    return 0x60;
  }
  return val;
}

static uint8_t irq_delay;    /* no interrupt before the next instruction */

static void write_mem(uint16_t addr, uint8_t val) {
  static const uint16_t prescaler2[] = { 0, 1, 8, 32, 64, 128, 256, 1024 };
  uint8_t  old, old_rtc;
  uint16_t n;
  int      selected;

  if (addr > RAMEND)
    die("write to %04x", addr);
  if (addr < 0x20 || addr > 0xff) {
    mem[addr] = val;
    return;
  }

  switch (addr) {
  case SPMCSR:
    mem[addr] = (mem[addr] & 0x40) | (val & 0xbf);
    spm_armed = cycles + 4;
    break;

  case MCUSR:                           /* only 0 can be written */
    mem[addr] &= val;
    break;

  case WDTCSR:                          /* always on after its reset */
    mem[addr] = val & 0x2f;
    if (mem[MCUSR] & 8)
      mem[addr] |= 8;
    if ((val & 0x18) != 0x18)
      watchdog_restart();
    break;

  case SREG:                            /* like sei, gcc needs it to change SP */
    if (val & ~mem[SREG] & I)
      irq_delay = 1;
    mem[SREG] = val;
    break;

  case PINA:                            /* writing a pin toggles the port */
  case PIND:
    mem[addr + 2] ^= val;
    break;

  case DDRB:
  case DDRC:
  case DDRD:
  case PORTC:
  case PORTD:
    old      = iec_lines();
    old_rtc  = rtc_lines();
    selected = sd_selected();
    mem[addr] = val;
    iec_changed(old);
    rtc_changed(old_rtc);
    if (plus && selected && !sd_selected())
      sd_deselect();
    break;

  case PORTB:
    if (plus) {
      old = iec_lines();
      mem[PORTB] = val;
      iec_changed(old);
      break;
    }
    old = mem[PORTB];
    mem[PORTB] = val;
    if (~old & val & 0x10)
      sd_deselect();
    if ((old ^ val) & 4)
      lcd_enable(val & 4);
    break;

  case SPDR:
    if (!(mem[SPCR] & 0x40))
      die("SPI is off");
    if (spi_active && cycles < spi_done)
      die("SPI write collision");
    n = (mem[SPCR] & 3) == 3 ? 128 : 4 << 2 * (mem[SPCR] & 3);
    if (mem[SPSR] & 1)
      n /= 2;
    spi_in     = sd_exchange(val);
    spi_active = 1;
    spi_done   = cycles + 8 * n;
    break;

  case SPSR:
    mem[SPSR] = val & 1;
    break;

  case TIFR2:                           /* writing 1 clears a flag */
    if ((val & 1) && timer2_overflow && cycles >= timer2_overflow)
      timer2_overflow = 0;
    /* fall through */
  case TIFR1:
  case PCIFR:
  case EIFR:
    mem[addr] &= ~val;
    break;

  case TCCR2B:
    mem[addr] = val;
    if (!(val & 7))
      timer2_overflow = 0;
    break;

  case TCNT2:
    n = prescaler2[mem[TCCR2B] & 7];
    timer2_overflow = n ? cycles + (256 - val) * (uint64_t)n : 0;
    break;

  case OCR1AL:
    mem[addr] = val;
    timer1_next = cycles + timer1_period();
    break;

  case EECR:
    n = (mem[EEARL] | mem[EEARH] << 8) % EEPROM_SIZE;
    if (val & 1)
      mem[EEDR] = eeprom[n];
    if ((val & 2) && (mem[EECR] & 4)) {
      eeprom[n]   = mem[EEDR];
      eeprom_done = cycles + US(3400);
      val        &= ~4;
    }
    mem[EECR] = val & ~3;
    break;

  default:
    mem[addr] = val;
    break;
  }
}

/* sbi and cbi must not touch the other bits of a flag register */
static void change_bit(uint16_t addr, uint8_t bit, int set) {
  uint8_t val = mem[addr];

  if (addr == PINA || addr == PINC || addr == PIND ||
      (addr >= 0x35 && addr <= EIFR))
    val = 0;
  write_mem(addr, set ? val | bit : val & ~bit);
}


/* ------------------------------------------------------------------------- */
/*  CPU                                                                      */
/* ------------------------------------------------------------------------- */

static uint8_t sleeping;

static uint16_t reg16(int r) {
  return mem[r] | mem[r + 1] << 8;
}

static void set_reg16(int r, uint16_t val) {
  mem[r]     = val;
  mem[r + 1] = val >> 8;
}

static void push(uint8_t val) {
  uint16_t sp = reg16(SPL);

  if (sp < 0x100)
    die("stack overflow");
  mem[sp] = val;
  set_reg16(SPL, sp - 1);
}

static uint8_t pop(void) {
  uint16_t sp = reg16(SPL) + 1;

  if (sp > RAMEND)
    die("stack underflow");
  set_reg16(SPL, sp);
  return mem[sp];
}

static void jump(uint32_t target) {
  if (!target && pc < BOOT_START / 2)
    die("jump to the reset vector");
  pc = target;
}

static void call(uint32_t target) {
  push(pc);
  push(pc >> 8);
  jump(target);
}

static void ret(void) {
  uint32_t high = pop();

  jump(high << 8 | pop());
}

static uint16_t opcode(uint32_t addr) {
  if (addr >= FLASH_SIZE / 2)
    die("behind the flash");
  return read_flash(addr * 2) | read_flash(addr * 2 + 1) << 8;
}

static void skip(void) {
  uint16_t op = opcode(pc);
  int two = (op & 0xfc0f) == 0x9000 || (op & 0xfe0c) == 0x940c;

  pc     += 1 + two;
  cycles += 1 + two;
}

/* Set the flags in @mask, S is N xor V */
static void set_flags(uint8_t mask, uint8_t f) {
  if (!!(f & N) != !!(f & V))
    f |= S;
  mem[SREG] = (mem[SREG] & ~mask) | (f & mask);
}

static uint8_t flags_nz(uint8_t r) {
  return (r ? 0 : Z) | (r & 0x80 ? N : 0);
}

static uint8_t add(uint8_t a, uint8_t b, uint8_t carry) {
  uint8_t r = a + b + carry;
  uint8_t c = (a & b) | (b & ~r) | (~r & a);
  uint8_t v = (a & b & ~r) | (~a & ~b & r);

  set_flags(C | Z | N | V | S | H, flags_nz(r) | (c & 0x80 ? C : 0) |
            (c & 8 ? H : 0) | (v & 0x80 ? V : 0));
  return r;
}

/* @chain: with the carry, Z only stays set (cpc, sbc) */
static uint8_t sub(uint8_t a, uint8_t b, int chain) {
  uint8_t r = a - b - (chain ? mem[SREG] & C : 0);
  uint8_t c = (~a & b) | (b & r) | (r & ~a);
  uint8_t v = (a & ~b & ~r) | (~a & b & r);
  uint8_t f = flags_nz(r) | (c & 0x80 ? C : 0) | (c & 8 ? H : 0) | (v & 0x80 ? V : 0);

  if (chain && !(mem[SREG] & Z))
    f &= ~Z;
  set_flags(C | Z | N | V | S | H, f);
  return r;
}

static uint8_t logic(uint8_t r) {
  set_flags(Z | N | V | S, flags_nz(r));
  return r;
}

static uint8_t shift_right(uint8_t r, uint8_t carry) {
  uint8_t f = flags_nz(r) | (carry ? C : 0);

  if (!!(f & N) != carry)
    f |= V;
  set_flags(C | Z | N | V | S, f);
  return r;
}

static void mul_result(uint16_t r) {
  set_reg16(0, r);
  set_flags(C | Z, (r ? 0 : Z) | (r & 0x8000 ? C : 0));
  cycles++;
}

static void load_store(uint16_t op, uint16_t addr) {
  int d = op >> 4 & 31;

  if (op & 0x200)
    write_mem(addr, mem[d]);
  else
    mem[d] = read_mem(addr);
  cycles++;
}

/* ld, st, lpm, elpm, push, pop: 1001 00xd dddd xxxx */
static int op_memory(uint16_t op) {
  static const uint8_t pointer[4] = { 30, 0, 28, 26 };
  int      d = op >> 4 & 31, mode = op & 15, r = pointer[mode >> 2];
  uint16_t addr;
  uint32_t z;

  if (mode == 0) {                      /* lds, sts */
    load_store(op, opcode(pc++));
  } else if (mode == 15) {
    if (op & 0x200)
      push(mem[d]);
    else
      mem[d] = pop();
    cycles++;
  } else if (mode >= 4 && mode <= 7) {
    if (op & 0x200)
      return 0;
    z = reg16(30);
    if (mode & 2)
      z |= (mem[RAMPZ] & 1) << 16;
    mem[d] = load_flash(z);
    if (mode & 1) {
      set_reg16(30, ++z);
      if (mode & 2)
        mem[RAMPZ] = z >> 16;
    }
    cycles += 2;
  } else {
    if (!r || (mode & 3) == 3 || mode == 8)
      return 0;
    addr = reg16(r);
    if ((mode & 3) == 2)
      set_reg16(r, --addr);
    load_store(op, addr);
    if ((mode & 3) == 1)
      set_reg16(r, addr + 1);
  }
  return 1;
}

/* 1001 010x xxxx xxxx */
static int op_single(uint16_t op) {
  int      d = op >> 4 & 31;
  uint8_t  a = mem[d], bit = 1 << (op >> 4 & 7);
  uint32_t target;

  switch (op) {
  case 0x9508:                          /* ret */
    ret();
    cycles += 3;
    return 1;
  case 0x9518:                          /* reti */
    ret();
    mem[SREG] |= I;
    irq_delay  = 1;
    cycles    += 3;
    return 1;
  case 0x9588:
    sleeping = 1;
    return 1;
  case 0x95a8:                          /* wdr */
    watchdog_restart();
    return 1;
  case 0x95e8:                          /* spm */
    spm(reg16(0), reg16(30));
    return 1;
  case 0x95c8:                          /* lpm r0 */
    mem[0]  = read_flash(reg16(30));
    cycles += 2;
    return 1;
  case 0x95d8:                          /* elpm r0 */
    mem[0]  = read_flash((mem[RAMPZ] & 1) << 16 | reg16(30));
    cycles += 2;
    return 1;
  case 0x9409:                          /* ijmp */
    jump(reg16(30));
    cycles++;
    return 1;
  case 0x9509:                          /* icall */
    call(reg16(30));
    cycles += 2;
    return 1;
  }
  if ((op & 0xff8f) == 0x9408) {        /* set a flag */
    mem[SREG] |= bit;
    if (bit == I)
      irq_delay = 1;
    return 1;
  }
  if ((op & 0xff8f) == 0x9488) {        /* clear a flag */
    mem[SREG] &= ~bit;
    return 1;
  }
  if ((op & 0xfe0c) == 0x940c) {        /* jmp, call */
    target = (op & 1) << 16 | opcode(pc++);
    if (op & 2)
      call(target);
    else
      jump(target);
    cycles += op & 2 ? 3 : 2;
    return 1;
  }

  switch (op & 15) {
  case 0:                               /* com */
    mem[d] = logic(~a);
    mem[SREG] |= C;
    break;
  case 1:                               /* neg */
    mem[d] = sub(0, a, 0);
    break;
  case 2:                               /* swap */
    mem[d] = a << 4 | a >> 4;
    break;
  case 3:                               /* inc */
    mem[d] = a + 1;
    set_flags(Z | N | V | S, flags_nz(a + 1) | (a == 0x7f ? V : 0));
    break;
  case 5:                               /* asr */
    mem[d] = shift_right(a >> 1 | (a & 0x80), a & 1);
    break;
  case 6:                               /* lsr */
    mem[d] = shift_right(a >> 1, a & 1);
    break;
  case 7:                               /* ror */
    mem[d] = shift_right(a >> 1 | (mem[SREG] & C) << 7, a & 1);
    break;
  case 10:                              /* dec */
    mem[d] = a - 1;
    set_flags(Z | N | V | S, flags_nz(a - 1) | (a == 0x80 ? V : 0));
    break;
  default:
    return 0;
  }
  return 1;
}

/* adiw, sbiw */
static void op_word(uint16_t op) {
  int      r = 24 + (op >> 4 & 3) * 2;
  uint16_t k = (op & 15) | (op >> 2 & 0x30), a = reg16(r), res;
  uint8_t  f;

  if (op & 0x100) {
    res = a - k;
    f   = (res & ~a & 0x8000 ? C : 0) | (a & ~res & 0x8000 ? V : 0);
  } else {
    res = a + k;
    f   = (~res & a & 0x8000 ? C : 0) | (~a & res & 0x8000 ? V : 0);
  }
  set_reg16(r, res);
  set_flags(C | Z | N | V | S, f | (res ? 0 : Z) | (res & 0x8000 ? N : 0));
  cycles++;
}

static void execute(void) {
  uint32_t start = pc;
  uint16_t op = opcode(pc++);
  int      d = op >> 4 & 31, r = (op & 15) | (op >> 5 & 16);
  int      dh = 16 + (op >> 4 & 15), k = (op & 15) | (op >> 4 & 0xf0);
  int      rel = (int16_t)(op << 4) >> 4;
  uint8_t  bit = 1 << (op & 7);

  cycles++;
  switch (op >> 10) {
  case 0x00:
    if (op == 0)                        /* nop */
      return;
    if (op >> 8 == 1) {                 /* movw */
      set_reg16((op >> 4 & 15) * 2, reg16((op & 15) * 2));
      return;
    }
    if (op >> 8 == 2) {                 /* muls */
      mul_result((int8_t)mem[dh] * (int8_t)mem[16 + (op & 15)]);
      return;
    }
    if ((op & 0xff88) == 0x300) {       /* mulsu */
      mul_result((int8_t)mem[16 + (op >> 4 & 7)] * mem[16 + (op & 7)]);
      return;
    }
    break;
  case 0x01: sub(mem[d], mem[r], 1); return;                    /* cpc */
  case 0x02: mem[d] = sub(mem[d], mem[r], 1); return;           /* sbc */
  case 0x03: mem[d] = add(mem[d], mem[r], 0); return;           /* add */
  case 0x04: if (mem[d] == mem[r]) skip(); return;              /* cpse */
  case 0x05: sub(mem[d], mem[r], 0); return;                    /* cp */
  case 0x06: mem[d] = sub(mem[d], mem[r], 0); return;           /* sub */
  case 0x07: mem[d] = add(mem[d], mem[r], mem[SREG] & C); return; /* adc */
  case 0x08: mem[d] = logic(mem[d] & mem[r]); return;           /* and */
  case 0x09: mem[d] = logic(mem[d] ^ mem[r]); return;           /* eor */
  case 0x0a: mem[d] = logic(mem[d] | mem[r]); return;           /* or */
  case 0x0b: mem[d] = mem[r]; return;                           /* mov */
  case 0x27: mul_result(mem[d] * mem[r]); return;               /* mul */
  }

  switch (op >> 12) {
  case 0x3: sub(mem[dh], k, 0); return;                         /* cpi */
  case 0x4: mem[dh] = sub(mem[dh], k, 1); return;               /* sbci */
  case 0x5: mem[dh] = sub(mem[dh], k, 0); return;               /* subi */
  case 0x6: mem[dh] = logic(mem[dh] | k); return;               /* ori */
  case 0x7: mem[dh] = logic(mem[dh] & k); return;               /* andi */
  case 0xe: mem[dh] = k; return;                                /* ldi */

  case 0x8:                             /* ldd, std */
  case 0xa:
    load_store(op, reg16(op & 8 ? 28 : 30) +
               ((op & 7) | (op >> 7 & 0x18) | (op >> 8 & 0x20)));
    return;

  case 0xb:                             /* in, out */
    k = 0x20 + ((op & 15) | (op >> 5 & 0x30));
    if (op & 0x800)
      write_mem(k, mem[d]);
    else
      mem[d] = read_mem(k);
    return;

  case 0xc:
    jump((pc + rel) & 0xffff);
    cycles++;
    return;
  case 0xd:
    call((pc + rel) & 0xffff);
    cycles += 2;
    return;

  case 0xf:
    if (!(op & 0x800)) {                /* branches */
      if (!!(mem[SREG] & bit) == !(op & 0x400)) {
        pc += (int8_t)(op >> 2 & 0xfe) >> 1;
        cycles++;
      }
      return;
    }
    if (op & 8)
      break;
    if (op & 0x400) {                   /* sbrc, sbrs */
      if (!!(mem[d] & bit) == !!(op & 0x200))
        skip();
    } else if (op & 0x200) {            /* bst */
      set_flags(T, mem[d] & bit ? T : 0);
    } else {                            /* bld */
      mem[d] = (mem[d] & ~bit) | (mem[SREG] & T ? bit : 0);
    }
    return;

  case 0x9:
    switch (op >> 9 & 7) {
    case 0:
    case 1:
      if (op_memory(op))
        return;
      break;
    case 2:
      if (op_single(op))
        return;
      break;
    case 3:
      op_word(op);
      return;
    case 4:
    case 5:
      k = 0x20 + (op >> 3 & 31);
      if (op & 0x100) {                 /* sbic, sbis */
        if (!!(read_mem(k) & bit) == !!(op & 0x200))
          skip();
      } else {                          /* cbi, sbi */
        change_bit(k, bit, op & 0x200);
        cycles++;
      }
      return;
    }
    break;
  }

  pc = start;
  die("unknown opcode %04x", op);
}

static void interrupt(int vector, uint8_t flags, uint8_t bit) {
  mem[flags] &= ~bit;
  push(pc);
  push(pc >> 8);
  mem[SREG] &= ~I;
  pc        = vector * 2;
  cycles   += 5;
  sleeping  = 0;
}


/* ------------------------------------------------------------------------- */
/*  Computer on the bus: a coroutine that sleeps until a time or a line      */
/* ------------------------------------------------------------------------- */

static ucontext_t cpu_context, host_context;
static uint64_t   host_wakeup;
static uint8_t    host_mask, host_value; /* lines to wait for, mask 0: none */
static const char *bus_error;

static int host_ready(void) {
  return host_mask && (iec_lines() & host_mask) == host_value;
}

static void sleep_us(uint32_t us) {
  host_mask   = 0;
  host_wakeup = cycles + US((uint64_t)us);
  swapcontext(&host_context, &cpu_context);
}

/* Wait until a line is high or low, returns 0 after the timeout */
static int wait_line(uint8_t line, int high, uint32_t timeout_us) {
  int ok;

  host_mask   = line;
  host_value  = high ? line : 0;
  host_wakeup = cycles + US((uint64_t)timeout_us);
  if (!host_ready())
    swapcontext(&host_context, &cpu_context);
  ok = host_ready();
  host_mask = 0;
  return ok;
}

static void pull(uint8_t lines) {
  uint8_t old = iec_lines();

  host_low |= lines;
  iec_changed(old);
}

static void release(uint8_t lines) {
  uint8_t old = iec_lines();

  host_low &= ~lines;
  iec_changed(old);
}

static int fail(const char *text) {
  bus_error = text;
  release(LINES | SRQ);
  sleep_us(2000);
  return -1;
}

/* A command like N: can take long until the device is ready */
#define READY_TIMEOUT 60000000

static int send_byte(uint8_t byte, int eoi) {
  sleep_us(200);
  if (iec_lines() & DATA)               /* nobody listens */
    return fail("device not present");
  release(CLK);
  if (!wait_line(DATA, 1, READY_TIMEOUT))
    return fail("listener not ready");
  if (eoi) {
    if (!wait_line(DATA, 0, 20000) || !wait_line(DATA, 1, 20000))
      return fail("EOI not acknowledged");
    sleep_us(20);
  }
  sleep_us(40);
  pull(CLK);
  sleep_us(40);
  for (int i = 0; i < 8; i++, byte >>= 1) {
    if (!(iec_lines() & DATA))          /* $ED66 of the C64 KERNAL */
      return fail("framing error");
    if (!(byte & 1))
      pull(DATA);
    sleep_us(70);
    release(CLK);
    sleep_us(40);
    pull(CLK);
    release(DATA);
    sleep_us(10);
  }
  if (!wait_line(DATA, 0, 1000))
    return fail("byte not acknowledged");
  return 0;
}

static int host_fast;                   /* a C128: it sends a byte with SRQ before ATN */

static void attention(void) {
  release(DATA);
  for (int i = 0; host_fast && (iec_lines() & ATN) && i < 8; i++) {
    pull(SRQ);
    sleep_us(4);
    release(SRQ);
    sleep_us(4);
  }
  pull(CLK);
  pull(ATN);
  sleep_us(1000);
}

/* LISTEN or TALK and the secondary address, ATN stays low */
static int address(uint8_t cmd, uint8_t secondary) {
  attention();
  return send_byte(cmd, 0) || send_byte(secondary, 0) ? -1 : 0;
}

/* UNLISTEN or UNTALK, the KERNAL reports in ST if it fails */
static void end_transfer(uint8_t cmd) {
  const char *error = bus_error;

  attention();
  send_byte(cmd, 0);
  if (error)
    bus_error = error;
  sleep_us(40);
  release(ATN);
  sleep_us(20);
  release(CLK | DATA);
  sleep_us(300);
}

static void host_listen(uint8_t dev, uint8_t secondary, const uint8_t *data, int len) {
  if (address(0x20 | dev, secondary))
    return;
  sleep_us(40);
  release(ATN);
  if (!len)
    sleep_us(200);                      /* the KERNAL of the C128 waits before UNLISTEN */
  for (int i = 0; i < len; i++)
    if (send_byte(data[i], i == len - 1))
      return;
  end_transfer(0x3f);
}

/* Returns the byte or -1 */
static int receive_byte(int *eoi) {
  int byte = 0;

  if (!wait_line(CLK, 1, READY_TIMEOUT))
    return fail("talker not ready");
  release(DATA);
  if (!wait_line(CLK, 0, 250)) {
    *eoi = 1;
    pull(DATA);
    sleep_us(60);
    release(DATA);
    if (!wait_line(CLK, 0, 20000))
      return fail("no data");           /* no file on this channel */
  }
  for (int i = 0; host_fast && plus && i < 8; i++) {
    if (!wait_line(SRQ, 0, 5000) || !wait_line(SRQ, 1, 5000))
      return fail("no fast byte");
    byte = byte << 1 | !!(iec_lines() & DATA);
  }
  for (int i = 0; !(host_fast && plus) && i < 8; i++) {
    if (!wait_line(CLK, 1, 5000))
      return fail("clock stays low");
    sleep_us(5);
    byte = byte >> 1 | (iec_lines() & DATA ? 0x80 : 0);
    if (!wait_line(CLK, 0, 5000))
      return fail("clock stays high");
  }
  pull(DATA);
  if (*eoi) {
    sleep_us(107);                      /* $EE06 of the C64 KERNAL */
    release(CLK | DATA);
  }
  sleep_us(60);                         /* the least time until UNTALK */
  return byte;
}

static int host_talk(uint8_t dev, uint8_t secondary, uint8_t *data, int max) {
  int len = 0, eoi = 0, byte;

  if (address(0x40 | dev, secondary))
    return 0;
  pull(DATA);
  release(ATN);
  release(CLK);
  if (!wait_line(CLK, 0, 200000)) {
    fail("no talker");
    return 0;
  }
  while (len < max && !eoi) {
    byte = receive_byte(&eoi);
    if (byte < 0)
      return len;
    data[len++] = byte;
  }
  end_transfer(0x5f);
  return len;
}

/* The computer side of the loaders of GEOS and Wheels, see the files in doc. */
/* A byte starts with CLOCK low, then CLOCK and DATA have two bits at a time. */
struct fast_bits {
  uint8_t time[5];                      /* us, the last one is the end */
  uint8_t clock[4], data[4];            /* bit numbers */
  uint8_t inverted;                     /* mask of the bits with a low line for 1 */
  uint8_t clock_first;                  /* the drive waits for CLOCK before DATA low */
};

static const struct {
  struct fast_bits send, receive;       /* as the computer sees it */
} fast_timings[] = {
  /* 0: Wheels, 1541 */
  { { { 16, 26, 41, 54, 74 }, { 7, 6, 3, 2 }, { 5, 4, 1, 0 }, 0xff, 0 },
    { {  9, 23, 37, 51, 73 }, { 3, 2, 7, 6 }, { 1, 0, 5, 4 }, 0xff, 0 } },
  /* 1: Wheels, other drives, and GEOS, 1581 with Configure 2.1 */
  { { { 15, 29, 40, 51, 71 }, { 4, 6, 3, 2 }, { 5, 7, 1, 0 }, 0xff, 0 },
    { {  7, 14, 24, 33, 45 }, { 0, 2, 4, 6 }, { 1, 3, 5, 7 }, 0x00, 0 } },
  /* 2: Wheels 4.4, 1541 and 1571 */
  { { { 17, 28, 45, 61, 81 }, { 7, 6, 3, 2 }, { 5, 4, 1, 0 }, 0xff, 1 },
    { {  9, 23, 37, 51, 73 }, { 3, 2, 7, 6 }, { 1, 0, 5, 4 }, 0xff, 0 } },
  /* 3: Wheels 4.4, 1581 */
  { { { 15, 26, 37, 48, 60 }, { 0, 2, 4, 6 }, { 1, 3, 5, 7 }, 0xff, 1 },
    { {  7, 15, 26, 37, 52 }, { 0, 2, 4, 6 }, { 1, 3, 5, 7 }, 0x00, 1 } },
  /* 4: GEOS, 1541 */
  { { { 15, 29, 43, 59, 79 }, { 4, 6, 3, 2 }, { 5, 7, 1, 0 }, 0xff, 0 },
    { { 18, 28, 39, 51, 70 }, { 3, 2, 4, 6 }, { 1, 0, 5, 7 }, 0x0f, 0 } },
  /* 5: GEOS, 1571 and 1581 */
  { { { 15, 29, 40, 51, 71 }, { 4, 6, 3, 2 }, { 5, 7, 1, 0 }, 0xff, 0 },
    { {  9, 20, 32, 44, 66 }, { 3, 2, 4, 6 }, { 1, 0, 5, 7 }, 0x0f, 0 } },
};
#define FAST_TIMINGS (sizeof(fast_timings) / sizeof(*fast_timings))

/* CLOCK high, the device answers with DATA high when it is ready */
static int fast_block_start(void) {
  release(CLK | DATA);
  if (!wait_line(DATA, 1, 5000000))
    return fail("fast loader not ready");
  sleep_us(20);
  return 0;
}

/* A drive that waits for CLOCK must keep DATA high until then */
static int fast_block_end(const struct fast_bits *t) {
  if (t->clock_first) {
    sleep_us(30);
    if (!(iec_lines() & DATA))
      return fail("DATA low before CLOCK");
    pull(CLK);
  }
  if (!wait_line(DATA, 0, 20000))
    return fail("block not acknowledged");
  pull(CLK);
  sleep_us(100);                        /* the computer prepares the next one */
  return 0;
}

static void fast_lines(const struct fast_bits *t, uint8_t byte, int pair) {
  release(CLK | DATA);
  pull((byte >> t->clock[pair] & 1 ? CLK : 0) | (byte >> t->data[pair] & 1 ? DATA : 0));
}

/* The bits are only right from 3 us before to 3 us after their time */
static void fast_send(const struct fast_bits *t, const uint8_t *data, int len) {
  if (fast_block_start())
    return;
  while (len--) {
    uint8_t byte = data[len] ^ ~t->inverted;    /* 1: a low line */
    int     now  = 6;

    pull(CLK);
    sleep_us(now);
    for (int i = 0; i < 4; i++) {
      fast_lines(t, ~byte, i);
      sleep_us(t->time[i] - 3 - now);
      fast_lines(t, byte, i);
      sleep_us(6);
      now = t->time[i] + 3;
    }
    release(CLK | DATA);
    if (!len && !t->clock_first)
      pull(CLK);                        /* GEOS does not wait for it */
    sleep_us(t->time[4] + 15 - now);
  }
  fast_block_end(t);
}

/* The bits must be stable from 3 us after their time to 3 us before the next */
static int fast_receive(const struct fast_bits *t, uint8_t *data, int len) {
  if (fast_block_start())
    return 0;
  for (int n = len; n--; ) {
    int now = 3;

    data[n] = 0;
    pull(CLK);
    sleep_us(now);
    release(CLK);
    for (int i = 0; i < 4; i++) {
      uint8_t lines;

      sleep_us(t->time[i] + 3 - now);
      lines = iec_lines() & (CLK | DATA);
      now   = t->time[i + 1] - 3;
      sleep_us(now - t->time[i] - 3);
      if (lines != (iec_lines() & (CLK | DATA)))
        return fail("bits at the wrong time");
      data[n] |= !!(lines & CLK) << t->clock[i] | !!(lines & DATA) << t->data[i];
    }
    data[n] ^= t->inverted;
    sleep_us(t->time[4] + (n ? 15 : 5) - now);
  }
  fast_block_end(t);
  return len;
}

/* The steps of the command bus, see above. Returns the number of lines read */
static int host_bus(char *steps, uint8_t *data) {
  uint64_t start = cycles;
  int      len   = 0;

  for (char *step = strtok(steps, " \n"); step; step = strtok(NULL, " \n")) {
    double value = strtod(step + 1, NULL);
    int    lines = value;

    switch (*step) {
    case 'p':
      release((LINES | SRQ) & ~lines);
      pull(lines);
      break;
    case 'l':
    case 'h':
      if (!wait_line(lines, *step == 'h', 5000000)) {
        static char text[40];

        snprintf(text, sizeof(text), "%s%s%snot %s", lines & ATN ? "ATN " : "",
                 lines & DATA ? "DATA " : "", lines & CLK ? "CLOCK " : lines & SRQ ? "SRQ " : "", *step == 'h' ? "high" : "low");
        fail(text);
        return 0;
      }
      break;
    case 'm':
      start = cycles;
      break;
    case 't':
      host_wakeup = start + (uint64_t)(value * US(1));
      if (host_wakeup > cycles)
        swapcontext(&host_context, &cpu_context);
      break;
    case 'i':
      host_wakeup = timer1_next - (uint64_t)(value * US(1));
      while (host_wakeup <= cycles)
        host_wakeup += timer1_period();
      swapcontext(&host_context, &cpu_context);
      break;
    case 'r':
      data[len++] = iec_lines() & LINES;
      break;
    default:
      die("unknown step %s", step);
    }
  }
  return len;
}

static void answer(const uint8_t *data, int len) {
  if (bus_error) {
    printf("ERR %s\n", bus_error);
  } else {
    printf("OK ");
    for (int i = 0; i < len; i++)
      printf("%02x", data[i]);
    putchar('\n');
  }
  fflush(stdout);
}

static int parse_hex(const char *hex, uint8_t *data) {
  unsigned int byte;
  int len = 0;

  while (sscanf(hex + len * 2, "%2x", &byte) == 1)
    data[len++] = byte;
  return len;
}

static void host_main(void) {
  static char    line[0x40000], hex[0x40000];
  static uint8_t data[0x20000];
  unsigned int   a, b, c;
  int            len;

  while (fgets(line, sizeof(line), stdin)) {
    bus_error = NULL;
    hex[0]    = 0;
    len       = 0;
    if (sscanf(line, "run %u", &a) == 1) {
      sleep_us(a * 1000);
    } else if (sscanf(line, "buttons %u", &a) == 1) {
      buttons = a & 3;
    } else if (sscanf(line, "c128 %u", &a) == 1) {
      host_fast = a;
    } else if (sscanf(line, "card %u", &a) == 1) {
      if (card_present != !!a) {
        card_present = !!a;
        card_changed();
      }
    } else if (sscanf(line, "sdfail %u %u %u", &a, &b, &card_fail_new) == 3) {
      card_fail       = a;
      card_fail_after = b;
    } else if (sscanf(line, "sdbad %u", &card_bad) == 1) {
    } else if (sscanf(line, "sdmute %u %u", &a, &card_mute_new) == 2) {
      card_mute = a;
    } else if (sscanf(line, "sdwrite %u %u", &a, &b) == 2) {
      len = 4;
      memcpy(data, &card_blocks_failed, 4);
      card_blocks_failed = 0;
      card_writes     = a;
      card_write_mode = b;
    } else if (sscanf(line, "rtcfail %u", &rtc_fail) == 1) {
    } else if (sscanf(line, "badpage %u %u", &bad_page, &bad_page_times) == 2) {
    } else if (!strncmp(line, "pages", 5)) {
      memcpy(data, &pages_programmed, sizeof(pages_programmed));
      len = sizeof(pages_programmed);
    } else if (!strncmp(line, "cycles", 6)) {
      memcpy(data, &cycles, sizeof(cycles));
      len = sizeof(cycles);
    } else if (!strncmp(line, "rtc", 3)) {
      if (sscanf(line, "rtc %s", hex) == 1) {
        rtc_connected = 1;
        parse_hex(hex, rtc);
      }
      len = 32;
      memcpy(data, rtc, len);
    } else if (!strncmp(line, "lcd", 3)) {
      data[0] = lcd_on;
      memcpy(data + 1, lcd_ddram, 20);
      memcpy(data + 21, lcd_ddram + 64, 20);
      len = 41;
    } else if (!strncmp(line, "fast start", 10)) {
      pull(CLK);
      sleep_us(20000);                  /* DATA is still low from the command */
      if (!wait_line(DATA, 0, 1000000))
        fail("fast loader not started");
    } else if (sscanf(line, "fast send %u %s", &a, hex) == 2 && a < FAST_TIMINGS) {
      fast_send(&fast_timings[a].send, data, parse_hex(hex, data));
    } else if (sscanf(line, "fast receive %u %u", &a, &b) == 2 && a < FAST_TIMINGS) {
      len = fast_receive(&fast_timings[a].receive, data, b < sizeof(data) ? b : sizeof(data));
    } else if (!strncmp(line, "fast end", 8)) {
      release(LINES);
      sleep_us(20000);
    } else if (!strncmp(line, "bus ", 4)) {
      len = host_bus(line + 4, data);
    } else if (sscanf(line, "listen %u %u %s", &a, &b, hex) >= 2) {
      host_listen(a, b, data, parse_hex(hex, data));
    } else if (sscanf(line, "talk %u %u %u", &a, &b, &c) == 3) {
      len = host_talk(a, b, data, c < sizeof(data) ? c : sizeof(data));
    } else {
      break;
    }
    answer(data, len);
  }
  exit(0);
}

static uint8_t coverage_off[FLASH_SIZE / 2];
static uint8_t *coverage = coverage_off;

/* The watchdog resets the chip, the RAM stays */
static void watchdog_reset(void) {
  uint8_t old = iec_lines();

  memset(mem, 0, 0x100);
  mem[MCUSR]  = 8;
  mem[WDTCSR] = 8;
  watchdog_restart();
  set_reg16(SPL, RAMEND);
  timer1_next = timer2_overflow = spm_done = 0;
  spi_active  = sleeping = 0;
  sd_deselect();
  iec_changed(old);
  pc = boot ? BOOT_START / 2 : 0;
}

static void step(void) {
  if (watchdog && cycles >= watchdog)
    watchdog_reset();
  if (timer1_next && cycles >= timer1_next) {
    mem[TIFR1]  |= 1 << 1;
    timer1_next += timer1_period();
  }
  if (cycles >= host_wakeup || host_ready())
    swapcontext(&cpu_context, &host_context);

  if ((mem[SREG] & I) && !irq_delay) {
    if (mem[EIFR] & mem[EIMSK] & 1)
      interrupt(1, EIFR, 1);
    else if (mem[EIFR] & mem[EIMSK] & 2)
      interrupt(2, EIFR, 2);
    else if (mem[EIFR] & mem[EIMSK] & 4)
      interrupt(3, EIFR, 4);
    else if ((mem[PCIFR] & mem[PCICR]) & 4)
      interrupt(6, PCIFR, 4);
    else if (mem[TIFR1] & mem[TIMSK1] & 2)
      interrupt(13, TIFR1, 2);
  }
  irq_delay = 0;

  if (sleeping) {
    cycles += 4;
  } else {
    coverage[pc & (FLASH_SIZE / 2 - 1)] = 1;
    execute();
  }
}

static uint8_t *map_file(const char *name, uint64_t *size) {
  struct stat st;
  uint8_t *data;
  int      fd = open(name, O_RDWR);

  if (fd < 0 || fstat(fd, &st)) {
    perror(name);
    exit(1);
  }
  *size = st.st_size;
  data  = mmap(NULL, st.st_size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
  if (data == MAP_FAILED) {
    perror(name);
    exit(1);
  }
  close(fd);
  return data;
}

int main(int argc, char **argv) {
  static char stack[0x40000];
  uint64_t eeprom_size, coverage_size, flash_size;
  FILE    *f;

  if (argc > 1 && !strcmp(argv[1], "-plus")) {
    plus = 1;
    mhz  = 16;
    argv++;
    argc--;
  }
  if (argc > 1 && !strcmp(argv[1], "-boot")) {
    boot = 1;
    argv++;
    argc--;
  }
  if (argc < 4 || argc > 5 || !(f = fopen(argv[1], "rb"))) {
    fprintf(stderr, "usage: %s [-plus] [-boot] firmware.bin card.img eeprom.bin [coverage.bin]\n", argv[0]);
    return 1;
  }
  if (boot) {
    flash = map_file(argv[1], &flash_size);
    if (flash_size != FLASH_SIZE) {
      fprintf(stderr, "%s must have %d bytes\n", argv[1], FLASH_SIZE);
      return 1;
    }
    pc = BOOT_START / 2;
  } else {
    static uint8_t firmware[FLASH_SIZE];

    flash = firmware;
    memset(flash, 0xff, FLASH_SIZE);
    if (!fread(flash, 1, FLASH_SIZE, f)) {
      fprintf(stderr, "%s is empty\n", argv[1]);
      return 1;
    }
  }
  memset(page, 0xff, sizeof(page));
  fclose(f);
  card   = map_file(argv[2], &card_size);
  eeprom = map_file(argv[3], &eeprom_size);
  if (eeprom_size != EEPROM_SIZE) {
    fprintf(stderr, "%s must have %d bytes\n", argv[3], EEPROM_SIZE);
    return 1;
  }
  if (argc == 5) {
    coverage = map_file(argv[4], &coverage_size);
    if (coverage_size != FLASH_SIZE / 2) {
      fprintf(stderr, "%s must have %d bytes\n", argv[4], FLASH_SIZE / 2);
      return 1;
    }
  }

  /* RAM is random after power-on */
  memset(mem + 0x100, 0xaa, RAMEND + 1 - 0x100);
  set_reg16(SPL, RAMEND);

  getcontext(&host_context);
  host_context.uc_stack.ss_sp   = stack;
  host_context.uc_stack.ss_size = sizeof(stack);
  makecontext(&host_context, host_main, 0);
  for (;;)
    step();
}
