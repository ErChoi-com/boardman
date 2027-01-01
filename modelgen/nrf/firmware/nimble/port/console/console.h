/*
 * SPDX-License-Identifier: Apache-2.0
 *
 * Text out on UART0 (UARTE0 with EasyDMA): 115200 baud, 8N1, TX on P0.06, which
 * the nRF52840 DK wires to its USB serial port. Nothing is read.
 */
#ifndef H_CONSOLE_
#define H_CONSOLE_

#include <stdarg.h>

void console_init(void);

/* printf into one buffer, then onto the wire; returns when the last byte has
 * left the chip. From tasks only, never from an interrupt. */
int console_printf(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
int console_vprintf(const char *fmt, va_list ap);

/* The same for a plain string, without an operating system: for faults. */
void console_panic(const char *text);

#endif
