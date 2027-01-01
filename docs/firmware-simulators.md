# Chips boardman can't run firmware for yet

What simulators exist for them, what each lacks, and what is recommended. This is from reading their source, not from
running them, except where it says so. Written December 2026.

What boardman runs today: STM32 and the other chips Renode has a platform for, ATmega328P and ATtiny85 (avr8js), RP2040
(rp2040js). A new backend has to load firmware, run for an exact time, give and take pin levels, take ADC volts, pass
UART bytes, and say what it doesn't simulate (`kicad_mcp/sim/fwsim.py`).

Every simulator below except Renode is under the GPL. It would run as a separate program, fetched at setup, never copied
into this repository or linked with it.

| Chip | Best candidate | Would work | Missing | Recommendation |
|---|---|---|---|---|
| 8051 | ucsim | CPU, pins, timers, UART | SPI, I2C, ADC; its PCA's PWM output has a bug (`pca.cc:283-290`) | worth building when a board needs one |
| STM8 | ucsim | CPU, some timers and UART | too many of the peripherals ordinary firmware sets up | not now |
| ESP32 family | Espressif's QEMU 9.2 | CPU, flash, UART: ESP-IDF programs boot (its own claim, not tried) | pins stop at a stub (`hw/gpio/esp32_gpio.c`), no ADC, no radio | not now: without pins there is no board |
| ESP32, second choice | lcgamboa's QEMU fork (used by PICSimLab) | also brings pins out | one maintainer's fork, no radio | the one to try first if ESP32 is wanted |
| PIC, 8 bit | picsim | CPU, pins, ADC, UART behind a C interface | 16- and 32-bit PICs | worth building when a board needs one |
| PIC, 8 bit, others | gpsim, SimulIDE | wider set of chips | no plain programming interface | second choice |

ucsim opens its TCP console on every network interface: drive it through its standard input instead.

## Why AVR runs on avr8js and not simavr

`python benchmarks/avr_sims.py` runs one ATmega328P program on both. With simavr at 13d4ed32 and avr8js 0.21.1:

| | Fast PWM, OCR0A = 63 | Fast PWM, OCR0B = 255 | Phase-correct PWM, OCR2A = 128 | One ADC conversion |
|---|---|---|---|---|
| Datasheet's formulas | 976.6 Hz, 0.250 | always high | 490.2 Hz, 0.502 | 1664 cycles |
| avr8js | 976.6 Hz, 0.250 | always high | 490.2 Hz, 0.502 | 1675 cycles |
| simavr | 976.6 Hz, 0.250 | low | low, no edges | 266 cycles |

The program times the conversion itself, so its count includes the loop that waits. Arduino's analogWrite uses
phase-correct PWM on four of an Uno's six PWM pins. The script runs simavr's own `run_avr`, and nothing in boardman links
with it.

## Radio

boardman has Bluetooth Low Energy on Nordic's nRF52840, nRF52833 and nRF54L15: models of its own, made from Nordic's register data, with every bit on a
shared air ([modelgen/nrf](../modelgen/nrf/README.md)). Renode's own radios pass whole packets that take no time, and two nRF52840 of Renode's lose each other soon.

- `run_firmware`, the bench and `cosimulate` put a simulated computer beside the board (`peer="ble_hid_host"`) that pairs with a gamepad, keyboard or mouse; or a second chip with any program.
- Packets can be lost on purpose (`{"at": 3, "air": 30}`).
- What it can't show: anything about the antenna, matching network, output power, interference or range on a real board.
- Renode has radios for the CC2538, CC2520, CC1200, AT86RF233 and Silicon Labs xG22, xG24 and xG301 too. Not tried here.
- No Wi-Fi: neither Espressif's QEMU nor Renode simulates the ESP32's radio. A Bluetooth program for an ESP32 can't be run here either.

## USB on other chips

boardman models three USB devices: the STM32F0's full-speed peripheral (STM32F042 and F072), the nRF52840's and nRF52833's, and the RP2040's
(`rp2040_usb.mjs`, on rp2040js). The RP2040's has no quick host of its own: it is offered to a Linux over USB/IP, see
[usb-real-drivers.md](usb-real-drivers.md). The host side only needs a device that answers SETUP, IN and OUT packets, so
another chip needs a new device model and nothing else.
