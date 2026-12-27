#!/bin/sh
# Build the flight controller firmware: out/flightcore.elf (+ .bin to flash over USB or SWD)
set -e
cd "$(dirname "$0")"
mkdir -p out
arm-none-eabi-gcc -mcpu=cortex-m4 -mthumb -mfpu=fpv4-sp-d16 -mfloat-abi=hard -O2 -g -Wall -Wextra -ffreestanding -nostdlib \
  -fno-tree-loop-distribute-patterns -ffunction-sections -fdata-sections -Wl,--gc-sections -T link.ld \
  startup.c main.c logic.c -lgcc -o out/flightcore.elf
arm-none-eabi-objcopy -O binary out/flightcore.elf out/flightcore.bin
arm-none-eabi-size out/flightcore.elf
