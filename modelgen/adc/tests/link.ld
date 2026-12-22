/* Link script for the ADC test firmware: flash 0x08000000 (16 KiB), SRAM 0x20000000 (8 KiB).
   Results are written at RAM_BASE + 0x100, the DMA buffer at RAM_BASE + 0x800; .data/.bss are not used. */
MEMORY { FLASH (rx) : ORIGIN = 0x08000000, LENGTH = 0x4000
         RAM (rw)   : ORIGIN = 0x20000000, LENGTH = 0x2000 }
SECTIONS {
  .text : { KEEP(*(.vectors)) *(.text*) *(.rodata*) } > FLASH
  .data : { *(.data*) *(.bss*) *(COMMON) } > RAM
  __stack_top = ORIGIN(RAM) + LENGTH(RAM);
}
