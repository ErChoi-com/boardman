# make         build/firmware.elf
# make flash   write it to the board through an ST-Link on J2
# make fpga    put the FPGA's design into the flash, through the same probe (IMAGE=... for another)
# make test    the whole start-up and its faults on the simulated board (boardman and Renode)
CC = arm-none-eabi-gcc
CFLAGS = -mcpu=cortex-m0 -mthumb -Os -g -std=gnu11 -Wall -Wextra -Werror -ffreestanding -fno-tree-loop-distribute-patterns

build/firmware.elf: main.c stm32f072.h link.ld Makefile
	mkdir -p build
	$(CC) $(CFLAGS) main.c -nostdlib -T link.ld -lgcc -o $@

flash: build/firmware.elf
	openocd -f interface/stlink.cfg -f target/stm32f0x.cfg -c "program $< verify reset exit"

IMAGE = ../gateware/fpga/fpga_computer.fitted.bin
fpga: build/firmware.elf
	python load_flash.py $(IMAGE)

test:
	python -m pytest -q test_firmware.py

.PHONY: flash fpga test
