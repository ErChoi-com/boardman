#!/bin/sh
# Build the station's firmware: out/station.elf
set -e
cd "$(dirname "$0")"
mkdir -p out
arm-none-eabi-gcc -mcpu=cortex-m0 -mthumb -Os -g -Wall -Wextra -ffreestanding -nostdlib -fno-tree-loop-distribute-patterns \
  -T link.ld startup.c main.c -lgcc -o out/station.elf
arm-none-eabi-size out/station.elf
