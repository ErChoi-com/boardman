The run01 gamepad: a board drawn with these tools (STM32F072CBT6, 12 buttons on PA2-5 / PB0-1,4-5,12-15,
a thumbstick on PA0 / PA1 with its push on PA7, a rumble motor driven from PA6 (TIM3 CH1) through Q1,
a status LED on PB8, USB-C) and its firmware. `firmware/gamepad.elf` is built from the sources beside
it by `build.sh` (arm-none-eabi-gcc), copied out of `out/`. The firmware prints its HID report on
USART1 (115200 baud): `HID <bytes> x=<adc> y=<adc> hat=<0-8> rumble=<%> btn=<names>`; START+SELECT
turns rumble on at 60%. Used by tests/test_bench.py.
