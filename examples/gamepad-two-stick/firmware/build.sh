#!/bin/sh
# Build the gamepad firmware: out/gamepad.elf (+ .bin for DFU / SWD flashing). gamepad.elf beside this file is such a build, kept so that
# the example runs without a compiler: copy the new one over it when the firmware changes (tests/test_example_play.py compares them)
set -e
cd "$(dirname "$0")"
mkdir -p out
# -flto lets the compiler inline across logic.c, hal.c and main.c, as it could when they were one file
arm-none-eabi-gcc -mcpu=cortex-m0 -mthumb -Os -flto -g -Wall -Wextra -ffreestanding -nostdlib -fno-tree-loop-distribute-patterns \
  -ffunction-sections -fdata-sections -Wl,--gc-sections -T link.ld \
  startup.c main.c hal.c logic.c usb.c -lgcc -o out/gamepad.elf
arm-none-eabi-objcopy -O binary out/gamepad.elf out/gamepad.bin
arm-none-eabi-size out/gamepad.elf
