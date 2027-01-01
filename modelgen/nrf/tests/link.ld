/* Flash 1 MB at 0, RAM 256 KB at 0x20000000; the first 4 KB of RAM hold the result words (from +0x400). */
MEMORY { FLASH (rx) : ORIGIN = 0x00000000, LENGTH = 0x80000
         RAM (rwx)  : ORIGIN = 0x20001000, LENGTH = 0x1F000 }
SECTIONS {
  .text : { KEEP(*(.vectors)) *(.text*) *(.rodata*) } > FLASH
  .ram (NOLOAD) : { *(.data*) *(.bss*) *(COMMON) } > RAM
  __stack_top = ORIGIN(RAM) + LENGTH(RAM);
}
