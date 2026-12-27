/* Where the program and its variables go in the {chip}. */
ENTRY(Reset_Handler)
MEMORY
{{
  FLASH (rx)  : ORIGIN = 0x08000000, LENGTH = {flash_kb}K
  RAM   (rwx) : ORIGIN = {ram_at}, LENGTH = {ram_kb}K
}}
PHDRS {{ program PT_LOAD FLAGS(5); variables PT_LOAD FLAGS(6); }}      /* read and run; read and write */
_estack = ORIGIN(RAM) + LENGTH(RAM);
_Min_Stack_Size = {stack};    /* linking fails when less than this is left */

SECTIONS
{{
  .isr_vector : {{ KEEP(*(.isr_vector)) . = ALIGN(4); }} > FLASH :program
  .text : {{ *(.text .text*) *(.glue_7*) KEEP(*(.init)) KEEP(*(.fini)) . = ALIGN(4); _etext = .; }} > FLASH
  .rodata : {{ *(.rodata .rodata*) . = ALIGN(4); }} > FLASH
  .ARM.extab : {{ *(.ARM.extab* .gnu.linkonce.armextab.*) }} > FLASH
  .ARM.exidx : {{ __exidx_start = .; *(.ARM.exidx*) __exidx_end = .; }} > FLASH
  .init_arrays :
  {{
    . = ALIGN(4);
    __preinit_array_start = .; KEEP(*(.preinit_array*)) __preinit_array_end = .;
    __init_array_start = .; KEEP(*(SORT(.init_array.*))) KEEP(*(.init_array*)) __init_array_end = .;
    __fini_array_start = .; KEEP(*(SORT(.fini_array.*))) KEEP(*(.fini_array*)) __fini_array_end = .;
  }} > FLASH
  _sidata = LOADADDR(.data);
  .data : {{ . = ALIGN(4); _sdata = .; *(.data .data*) *(.RamFunc*) . = ALIGN(4); _edata = .; }} > RAM AT> FLASH :variables
  .bss (NOLOAD) : {{ . = ALIGN(4); _sbss = .; __bss_start__ = .; *(.bss .bss*) *(COMMON) . = ALIGN(4); _ebss = .; __bss_end__ = .; }} > RAM :variables
  end = .; _end = .;
  ASSERT(_estack - end >= _Min_Stack_Size, "RAM is full: too little is left for the stack")
}}
