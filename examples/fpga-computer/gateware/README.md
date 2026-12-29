# FPGACOMPUTER: the first design for the FPGA computer

It shows that the board works: a picture on HDMI, a test of the SDRAM, a line on the serial port, and registers for the microcontroller.

```
python pins.py                                            # after a change of ../design/pins.json
check(own_chip={'path': 'examples/fpga-computer/gateware'})                 # the tests, on the Verilog
check(own_chip={'path': 'examples/fpga-computer/gateware', 'stage': 'fpga'})    # fitted; the same tests on the bitstream
```

| File | What it is |
|---|---|
| `fpga_computer.v` | the whole chip: what is joined to what |
| `video.v` | 640 x 480 timing, the picture, the TFP410's pins |
| `sdram.v`, `memtest.v` | one word at a time to and from the SDRAM; the test that uses it |
| `spi_registers.v`, `uart_line.v` | the microcontroller's side |
| `pads.v` | registers in the pins' own cells, and the delay of `DVI_CLK` |

## What you see

- **Picture:** eight colour bars, a box that moves one dot in each picture, slopes that move every wire of the TFP410's bus, and a strip at the
  bottom: blue while the SDRAM is tested, then green or red.
- **LEDs:** LED0 the test passed, LED1 it failed, LED2 blinks about once a second. `FPGA_IRQ` is high once the test is over.
- **UART_TX:** `RAM ok ` or `RAM bad`, 115200 baud, after the test and then about once a second.

## Registers

SPI mode 0, up to 3 MHz, highest bit first: a command (`0xA0` write, `0xA1` read), a register, then data, the next register with each byte.

| Register | | |
|---|---|---|
| 0 | read | `0xFC` |
| 1 | read | version, 1 |
| 2 | read | bit 0: the test is over, bit 1: it passed |
| 3, 4 | read | data lines that were wrong, D7-0 and D15-8 |
| 5 | read, write | the box's colour: 3 bits red, 3 green, 2 blue |
| 6 | read, write | LEDs: with bit 7 set they show bits 2-0 |

The flash memory has the same chip select. Neither command is one of its own, as far as known (below), and this design stays off MISO after
any other first byte. To be sure, put the flash into power-down (`0xB9`) before you use the registers and wake it (`0xAB`) afterwards.

## Why it is safe on real hardware

- **DVI_CLK:** the TFP410 takes half a dot at each edge of `DVI_CLK`, and the data must stand 0.9 ns before and 1 ns after it. Both halves leave from
  the pins' own registers (DDR) at the edges of the 25 MHz clock, 20 ns apart. `DVI_CLK` is the same clock through eight logic cells. nextpnr
  gives them 11.5 ns with the slow figures it has (`fpga/fpga_computer.fitted.timing.json`, the path from `<async>` to `<async>`), and the data's own way out takes a few ns
  of that. Anything from 1 ns to 19 ns later than the data works, so a chip four times as fast, or another placement, still does. A PLL would do this
  too, but it can't be read back from the bitstream, so not be tested.
- **SDRAM:** its clock rises 20 ns after its inputs change and 20 ns before the pins' registers take what it sends. Those 20 ns have to hold the
  way of the clock out, the SDRAM's 6 to 7.5 ns, and the way in.
- **USB chip:** `ULPI_STP` is high and the FPGA lets go of the data, which the USB3343 takes for "not ready yet" (its data sheet, 6.5.4.1). I2S clocks
  and data and the card's clock are low; the card's other lines, `UART_RX` and `EXP` are inputs whose buffers are off.

## Not checked

- **The SDRAM's figures are from memory**, since the maker's data sheet could not be had: tRCD and tRP 20 ns, tRC and tRFC 66 ns, tRAS 44 ns, tWR 15 ns, tMRD 2 clocks,
  8192 refreshes in 64 ms, 100 us before the first command, 8 refreshes and then the mode register `0x020`, data 6 to 7.5 ns after the clock at CAS latency 2.
  The design keeps every wait at 2 clocks (80 ns) or more except tRCD, which has 1 (40 ns).
- That the W25Q128JV has no commands `0xA0` and `0xA1`: also from memory.
- The TFP410 wants 25 MHz or more: an oscillator that is 50 ppm slow is just below it.
- The delays outside the FPGA, and anything on a real board.
