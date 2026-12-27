/*
   SD2IEC LCD - SD/MMC to Commodore IEC bus controller with LCD support.
   Created 2008,2009 by Sascha Bader <sbader01@hotmail.com>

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

   display_lcd.h: lcd display routines and data
*/

#include "display_lcd.h"
#include <avr/pgmspace.h>

#include "errormsg.h"
#include "fatops.h"
#include "eeprom-conf.h"
#include "iec-bus.h"
#include "parser.h"
#include "timer.h"
#include "uart.h"
#include <util/delay.h>
#include <string.h>

static uint8_t lcdcontrast;  // andi6510: LCD contrast setting

/* Suppress directory, error and READY updates while an image is exchanged */
static uint8_t hold;

#ifdef CONFIG_LCD_WS0010
/* Seconds without a change until the display dims, 0 always off, 255 always on */
uint8_t oled_dim_time = OLED_DIM_DEFAULT;

static tick_t  dim_last;
static uint8_t dimmed;

/* Content changed: restart the dim timer and light the display */
static void lcd_activity(void)
{
	dim_last = getticks();
	if (dimmed && oled_dim_time) {
		dimmed = 0;
		lcd_command(LCD_DISP_ON);
	}
}

/* Returns 1 if the display was dimmed and is lit again, the key is consumed */
uint8_t lcd_wake(void)
{
	if (!dimmed || !oled_dim_time)
		return 0;
	lcd_activity();
	return 1;
}
#else
#define lcd_activity() do { } while (0)
#endif

#define SCROLL_PREFIX 2
#define SCROLL_WIDTH  (LCD_DISP_LENGTH - SCROLL_PREFIX)
#define SCROLL_MAX    32
#define SCROLL_GAP    3
#define SCROLL_START  MS_TO_TICKS(1500)
#ifdef CONFIG_LCD_WS0010
#define SCROLL_STEP   MS_TO_TICKS(300)
#else
#define SCROLL_STEP   MS_TO_TICKS(700)
#endif

static struct {
	uint8_t len;
	uint8_t off;
	uint8_t pos;
	tick_t  next;
	char    txt[SCROLL_MAX + 1];
} scroll[2];

/* A status below 20 is on line 2 until status_end, then READY returns */
static uint8_t status_shown;
static tick_t  status_end;


static const char  mychars[64] PROGMEM = {
			0x00, 0x01, 0x07, 0x0F, 0x0F, 0x1E, 0x1C, 0x1C,
			 0x1F, 0x1F, 0x1F, 0x11, 0x00, 0x00, 0x00, 0x00,
			 0x00, 0x00, 0x00, 0x00, 0x1F, 0x1E, 0x1C, 0x00,
			 0x1C, 0x1E, 0x0F, 0x0F, 0x07, 0x01, 0x00, 0x00,
			 0x00, 0x00, 0x00, 0x11, 0x1F, 0x1F, 0x1F, 0x00,
			 0x1C, 0x1E, 0x1F, 0x00, 0x00, 0x00, 0x00, 0x00,
			 0x00, 0x00, 0x00, 0x05, 0x07, 0x02, 0x00, 0x00,
			0x00, 0x1B, 0x1F, 0x1F, 0x0E, 0x04, 0x00, 0x00
	 };

#ifdef EEE
static const char eee1[16] PROGMEM  = {
 0x20, 0x06, 0x07, 0x06, 0x20, 0x20, 0x08, 0x01, 0x02, 0x06, 0x07, 0x06, 0x20, 0x07, 0x20, 0x20
};

static const char eee2[16] PROGMEM  = {
 0x20, 0x06, 0x20, 0x07, 0x06, 0x20, 0x03, 0x04, 0x05, 0x20, 0x06, 0x07, 0x06, 0x20, 0x06, 0x20
};
#endif

void lcd_clrline(int line)
{
	if (line == 1)
		status_shown = 0;

	if (line < 2)
		scroll[line].len = 0;

	if (lcd_controller_type() != 0)
	{
		lcd_gotoxy(0,line);

		for (int i=0; i < LCD_DISP_LENGTH; i++)
		{
    		lcd_putc(0x20);
		}
		lcd_gotoxy(0,line);
	}
}


static void lcd_cmdseq(char * cmdseq)
{
	if (lcd_controller_type() != 0)
	{
		lcd_command(cmdseq[0]);
		lcd_puts(cmdseq+1);
	}
}

static void lcd_setCustomChars(void)
{
	char * progmem_s;

	if (lcd_controller_type() != 0)
	{
		lcd_command(0x40);  // write to CGRAM
		progmem_s  = (char *) mychars;
		for (int i=0;i<64;i++)
		{
		  _delay_us(64);
		  lcd_data( pgm_read_byte(progmem_s++) );
		}
	}
}

static void lcd_eee(void)
{
#ifdef EEE
	char * progmem_s;
	if (lcd_controller_type() != 0)
	{
		lcd_setCustomChars();
		lcd_clrscr();
		lcd_gotoxy(0,0);
		progmem_s = (char *) eee1;
		for (int j=0;j<16;j++)
		{
		  lcd_putc( pgm_read_byte(progmem_s++) );
		}
		lcd_gotoxy(0,1);
		progmem_s = (char *) eee2;
		for (int j=0;j<16;j++)
		{
		  lcd_putc( pgm_read_byte(progmem_s++) );
		}
	}
#endif
}

static void lcd_logo(void)
{
	if (lcd_controller_type() != 0)
	{
		lcd_setCustomChars();
		lcd_clrscr();
		lcd_putc(0); // andi6510 - initally the character 8 was set but on my DOG-M display this was not the correct one...
		lcd_putc(1);
		lcd_putc(2);
		lcd_gotoxy(0,1);
		lcd_putc(3);
		lcd_putc(4);
		lcd_putc(5);
		lcd_gotoxy(4,0);
		lcd_puts_p(PSTR("Commodore"));
		lcd_gotoxy(4,1);
		lcd_puts_p(PSTR("never dies!"));
	}
}

void lcd_ready(uint8_t dev_addr)
{
	if (lcd_controller_type() != 0 && !hold)
	{
		lcd_activity();
		lcd_clrline(1);
		lcd_puts_p(PSTR("READY:"));
		lcd_putc('0' + dev_addr / 10);
		lcd_putc('0' + dev_addr % 10);
	}
}

/* Append a decimal number to a string, returns the end */
static char *lcd_number(char *p, uint8_t n)
{
	if (n >= 100)
		*p++ = '0' + n / 100;
	if (n >= 10)
		*p++ = '0' + n / 10 % 10;
	*p++ = '0' + n % 10;
	return p;
}

/* Show a status below 20 on line 2 for a while, value is the file or partition number */
void lcd_status(uint8_t num, uint8_t value, const uint8_t *msg)
{
	char buf[SCROLL_MAX + 1];
	char *p = buf;
	uint8_t len;

	if (lcd_controller_type() == 0 || hold)
		return;

	if (num == ERROR_SCRATCHED || num == ERROR_PARTITION_SELECTED) {
		strcpy_P(p, num == ERROR_SCRATCHED ? PSTR("SCRATCHED ") : PSTR("PARTITION "));
		p = lcd_number(p + 10, value);
	} else {
		/* skip the number and the comma */
		for (msg += 3; p < buf + SCROLL_MAX && *msg && *msg != 13; msg++)
			*p++ = *msg;
	}
	*p = 0;

	lcd_show_name(1, 'I', buf);
	len = p - buf;
	status_end = getticks() + (len > SCROLL_WIDTH
	                           ? SCROLL_START + 2 * (tick_t)(len + SCROLL_GAP) * SCROLL_STEP
	                           : MS_TO_TICKS(5000));
	status_shown = 1;
}

void lcd_show_name(uint8_t line, char tag, const char *name)
{
	uint8_t len = strlen(name);
	uint8_t i;

	if (lcd_controller_type() == 0)
		return;

	lcd_activity();
	lcd_clrline(line);
	lcd_putc(tag);
	lcd_putc(':');
	for (i = 0; i < len && i < SCROLL_WIDTH; i++)
		lcd_putc(name[i]);

	if (len > SCROLL_WIDTH && line < 2) {
		if (len > SCROLL_MAX)
			len = SCROLL_MAX;
		memcpy(scroll[line].txt, name, len);
		scroll[line].len  = len;
		scroll[line].off  = 0;
		scroll[line].pos  = SCROLL_WIDTH;
		scroll[line].next = getticks() + SCROLL_START;
	}
}

void lcd_path(const char *fs_path)
{
	lcd_show_name(0, 'D', fs_path);
}

void lcd_hold(uint8_t on)
{
	hold = on;
}

/* Show the current FAT directory, a mounted image keeps its name */
void lcd_cdir(path_t *path)
{
	uint8_t lbl[34];
	uint8_t n;

	if (hold)
		return;

	if (path->part != current_part || partition[path->part].fop != &fatops)
		return;

	memset(lbl, 0, sizeof(lbl));
	if (fat_getdirlabel(path, lbl))
		return;

	for (n = 0; lbl[n]; n++) {
		if (lbl[n] >= 0xc1 && lbl[n] <= 0xda)
			lbl[n] -= 0x80;
		else if (lbl[n] == 0xa0)
			lbl[n] = ' ';
	}
	while (n && lbl[n - 1] == ' ')
		lbl[--n] = 0;
	if (!n)
		lbl[0] = '/';

	lcd_path((char *)lbl);
}

/* Called from the bus idle loop */
void lcd_scroll_poll(void)
{
	uint8_t l;

#ifdef CONFIG_LCD_WS0010
	if (dimmed || lcd_controller_type() == 0)
		return;
	if (oled_dim_time != 255 &&
	    (!oled_dim_time ||
	     time_after(getticks(), dim_last + (tick_t)oled_dim_time * MS_TO_TICKS(1000)))) {
		dimmed = 1;
		lcd_command(LCD_DISP_OFF);
		return;
	}
#endif

	if (status_shown && time_after(getticks(), status_end))
		lcd_ready(device_address);

	for (l = 0; l < 2; l++) {
		uint8_t len = scroll[l].len;
		uint8_t idx;

		if (!len)
			continue;

		if (scroll[l].pos < SCROLL_WIDTH) {
			lcd_gotoxy(SCROLL_PREFIX + scroll[l].pos, l);
			while (scroll[l].pos < SCROLL_WIDTH && IEC_ATN) {
				idx = scroll[l].off + scroll[l].pos;
				idx %= len + SCROLL_GAP;
				lcd_putc(idx < len ? scroll[l].txt[idx] : ' ');
				scroll[l].pos++;
			}
		} else if (time_after(getticks(), scroll[l].next)) {
			scroll[l].off = (scroll[l].off + 1) % (len + SCROLL_GAP);
			scroll[l].pos = 0;
			scroll[l].next = getticks() + SCROLL_STEP;
		}
	}
}

static void lcd_contrast(uint8_t contrast)
{
	// andi6510: in case we have a st7036 LCD set contrast value by software
	if (lcd_controller_type() == 7)
	{
		lcdcontrast = contrast;
		lcd_command(0x29); // activate instruction table 1
		lcd_command(0x50 | ((0x30 & contrast) >> 4)); // icon off, booster off, contrast XX....
		lcd_command(0x70 |  (0x0F & contrast)      ); // contrast ...XXXX
		lcd_command(0x28); // activate instruction table 0
	}
}
static void lcd_title(void)
{
	lcd_clrline(0);
	lcd_puts_p(PSTR("SD2IEC " LCDVERSION));
}

void lcd_boot(void)
{
	uart_puts_P(PSTR("\r\nLCD: "));
	switch (lcd_controller_type()) {
	case 4:
		uart_puts_P(PSTR("HD44780"));
		break;
	case 7:
		uart_puts_P(PSTR("ST7036"));
		break;
#ifdef CONFIG_LCD_WS0010
	case 8:
		uart_puts_P(PSTR("WS0010"));
		break;
#endif
	default:
		uart_puts_P(PSTR("none"));
		break;
	}
	uart_putcrlf();

	lcd_clrscr();
	lcd_logo();
	_delay_ms(1000);
	lcd_title();
	lcd_ready(device_address);
	lcd_activity();
}

void lcd_error(const uint8_t *msg)
{
	char buf[SCROLL_MAX + 1];
	uint8_t i;

	if (hold)
		return;

	for (i = 0; i < SCROLL_MAX && msg[i] && msg[i] != 13; i++)
		buf[i] = msg[i];
	buf[i] = 0;
	lcd_show_name(1, 'E', buf);
}

/* X-commands XT, XA, XG, XX, XC; returns 1 on syntax error */
uint8_t lcd_xcommand(uint8_t *cmd)
{
	uint8_t *str;
	uint16_t num;

	lcd_activity();
	switch (cmd[1]) {
	case 'T':
		str = cmd + 3;
		if (cmd[2] == '1' || cmd[2] == '2') {
			lcd_clrline(cmd[2] - '1');
			lcd_puts((char *)str);
		} else if (cmd[2] == 'C') {
			lcd_cmdseq((char *)str);
		}
		break;

	case 'A':
		lcd_title();
		lcd_clrline(1);
		lcd_puts_p(PSTR("2009 by S. Bader"));
		break;

	case 'G':
		lcd_clrline(0);
		lcd_puts_p(PSTR("Credits 2 Unseen"));
		lcd_clrline(1);
		lcd_puts_p(PSTR(" and Shadowolf!"));
		break;

	case 'X':
		lcd_eee();
		break;

#ifdef CONFIG_LCD_WS0010
	case 'O':
		str = cmd + 2;
		if (*str < '0' || *str > '9')
			return 1;
		num = parse_number(&str);
		if (num > 255)
			return 1;
		oled_dim_time = num;
		if (!num && lcd_controller_type() != 0) {
			dimmed = 1;
			lcd_command(LCD_DISP_OFF);
		} else {
			lcd_activity();
		}
		break;
#endif

	case 'C':
		str = cmd + 2;
		num = parse_number(&str);
		if (num >= 64)
			return 1;
		lcd_clrline(1);
		lcd_puts_p(PSTR("Contrast: "));
		lcd_putc('0' + num / 10);
		lcd_putc('0' + num % 10);
		lcd_contrast(num);
		break;
	}
	return 0;
}
