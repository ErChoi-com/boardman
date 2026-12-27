# QDEC16: a counter for a rotary encoder

The two lines of a rotary encoder (a volume knob, a motor's shaft) change faster than firmware can always follow. QDEC16 counts them
and says so by an interrupt. A lesson more than a product: many microcontrollers have a timer that does this, and finished
parts such as the LS7366R exist.

| Pin | |
|---|---|
| CLK | clock, 12 MHz here |
| RST_N | reset, active low |
| SCK, MOSI, MISO, CS_N | SPI mode 0, highest bit first; SCK high and low for 4 clocks of CLK or more (at most CLK / 8) |
| A, B | the encoder; A leads B on the way up |
| IRQ_N | low while a flag chosen in CTRL is set |

A transfer is an address byte, 0x80 + register to read or the register to write, then any number of data bytes; the register goes up
by one with each.

| Register | | |
|---|---|---|
| 0 ID | read | 0x51 |
| 1 CTRL | read, write | bit 0 ENABLE, bit 1 REVERSE; bits 4, 5, 6: interrupt on MOVED, ERROR, WRAP |
| 2 FILTER | read, write | a level counts after FILTER + 1 clocks without a change |
| 3 STATUS | read; write 1 to clear | bit 0 MOVED; bit 1 ERROR: both lines changed at once, steps were missed; bit 2 WRAP: went past 0xFFFF or 0 |
| 4 COUNT_L | read, write | the position's low byte. Reading it holds the high byte for the next read |
| 5 COUNT_H | read, write | the high byte. Writing it sets the position, with the low byte written before |

From CS_N low to the first edge of SCK, and with CS_N high between two transfers: 2 clocks of CLK or more. MISO is driven all the time,
so it can't share a bus without a tri-state buffer.

The interrupt line falls once and stays low until every chosen flag is cleared. Clear the flags first and read the position after, and
go on until the line is high, or a step in between is missed (`firmware/main.c` does this).

The position moves by one on every edge, four for each cycle of the encoder. A step is seen up to 5 clocks after the pin, plus FILTER.

`firmware/` is a program for an STM32F072 that prints the position (CS PA4, SCK PA5, MISO PA6, MOSI PA7, IRQ_N PA3, serial output PA9):

```bash
arm-none-eabi-gcc -mcpu=cortex-m0 -mthumb -Os -ffreestanding -nostdlib -T link.ld main.c -lgcc -o qdec16.elf
```
