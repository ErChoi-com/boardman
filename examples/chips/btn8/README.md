# BTN8: eight buttons without bounce

Reads eight buttons over SPI, so that a gamepad needs four pins for them instead of eight and no software against bounce.

| Pin | |
|---|---|
| CLK | clock, 1 MHz here |
| RST_N | reset, active low |
| BTN_N0 to BTN_N7 | one button each to ground, with a pull-up resistor |
| SCK, MISO, CS_N | SPI mode 3, highest bit first; SCK high and low for 4 clocks of CLK or more (at most CLK / 8) |
| MOSI | not used |
| IRQ_N | low from a change until it is read |

A transfer gives one byte: bit n is 1 while button n is pressed. More bytes are 0. A change counts once all eight pins have been
still for HOLD clocks (the parameter of the Verilog: 5000, which is 5 ms).

Between two transfers CS_N must be high for 2 clocks of CLK. MISO is driven all the time, so it can't share a bus without a tri-state
buffer.
