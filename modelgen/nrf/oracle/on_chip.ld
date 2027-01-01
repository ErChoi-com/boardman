MEMORY { FLASH (rx) : ORIGIN = 0, LENGTH = 0x80000
         RAM (rwx) : ORIGIN = 0x20001000, LENGTH = 0x1F000 }
SECTIONS {
  .text : { KEEP(*(.vectors)) *(.text*) *(.rodata*) . = ALIGN(4); } > FLASH
  .data : { __data_start = .; *(.data*) . = ALIGN(4); __data_end = .; } > RAM AT > FLASH
  __data_load = LOADADDR(.data);
  .bss (NOLOAD) : { __bss_start = .; *(.bss*) *(COMMON) . = ALIGN(4); __bss_end = .; end = .; } > RAM
  __stack_top = ORIGIN(RAM) + LENGTH(RAM);
}
