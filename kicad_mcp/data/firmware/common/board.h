/* What this board has, for the firmware on it. The names (PIN_..., BUS_..., CONSOLE) are in board_pins.h.
   boardman writes this file, board.c and board_pins.h; the rest of src/ is yours. */
#ifndef BOARD_H
#define BOARD_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "board_pins.h"

void board_init(void);              /* first thing in main: clock, pins, serial ports, buses */
uint32_t millis(void);              /* milliseconds since then */
void delay_ms(uint32_t ms);

void pin_write(int pin, bool on);   /* on: lit, or the level that the part at the far end calls active. Until
                                       the first call it is off, or where a resistor on the board holds it */
void pin_toggle(int pin);
bool pin_read(int pin);             /* true: pressed, or high where nothing says which level is active */

#if UART_COUNT
void uart_write(int uart, const char *text);
int uart_read(int uart);            /* the next byte that arrived, or -1 */
#endif

#if I2C_COUNT
/* Writes n_out bytes to a part, then reads n_in from it without letting go of the bus: 1 and 2 to read a 16-bit register.
   false: no answer. None of either only asks whether a part is there. At most 255 bytes each way. */
bool i2c_transfer(int i2c, uint8_t address, const uint8_t *out, size_t n_out, uint8_t *in, size_t n_in);
#endif

#if SPI_COUNT
/* Mode 0, highest bit first, 1 MHz at most unless settings say otherwise. out or in may be NULL. The chip select is a pin of its own.
   false: the port does not run. */
bool spi_transfer(int spi, const uint8_t *out, uint8_t *in, size_t n);
#endif
#endif
